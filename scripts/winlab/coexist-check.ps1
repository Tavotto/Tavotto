# Stable + Beta side by side on one machine (ADR 0234, phase 2). One script, two callers:
#   .github/workflows/nightly.yml job "beta-coexist" (hosted, every night) and the Windows Lab task "coexist".
# Two rounds, because the order matters: stable first then beta (the beta is removed first), and the reverse.
# Real per-user locations on purpose: a redirected data dir would point both apps at the same place and prove nothing.
# ASCII only. One JSON object per step on stdout, 'finished' last (same record format as installer-check.ps1).
param(
  [Parameter(Mandatory = $true)][string]$Stable,
  [Parameter(Mandatory = $true)][string]$Beta,
  [Parameter(Mandatory = $true)][string]$Evidence,
  # HKCU Uninstall key names the Lab's ownership ledger vouches for; anything else already installed stops the run.
  [string]$OwnedKeys = ''
)
$ErrorActionPreference = 'Stop'
foreach ($v in 'TAVOTTO_DATA_DIR', 'TAVOTTO_CONFIG_DIR') { Remove-Item "Env:$v" -EA SilentlyContinue }
$env:TAVOTTO_NO_UPDATE_CHECK = '1'
$env:TAVOTTO_NO_TELEMETRY = '1'

$script:EmitCount = 0
$script:Failed = 0
function Emit($step, $ok, $detail) {
  $script:EmitCount++
  if (-not $ok) { $script:Failed++ }
  [Console]::Out.WriteLine(([pscustomobject]@{ step = $step; ok = [bool]$ok; detail = "$detail"; cause = '' } | ConvertTo-Json -Compress))
}
function Wait-Until([scriptblock]$cond, [int]$seconds) {
  $limit = [DateTime]::UtcNow.AddSeconds($seconds)
  while ([DateTime]::UtcNow -lt $limit) { if (& $cond) { return $true }; Start-Sleep -Milliseconds 500 }
  return [bool](& $cond)
}

$Uninst = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall'
$Link = 'HKCU:\Software\Classes\tavotto\shell\open\command'
$local = [Environment]::GetFolderPath('LocalApplicationData')
$roaming = [Environment]::GetFolderPath('ApplicationData')
function New-App([string]$id, [string]$name, [string]$bundle, [string]$setup) {
  # The default install dir is also the data dir on Windows: %LOCALAPPDATA%\<name>
  $dir = Join-Path $local $name
  return @{
    id = $id; name = $name; setup = $setup; dir = $dir; shell = Join-Path $dir "$name.exe"
    side = Join-Path $dir "sidecar\Tavotto\$name.exe"; cli = Join-Path $dir 'sidecar\Tavotto\tavotto-cli.exe'
    key = Join-Path $Uninst $name; config = Join-Path $roaming $name; bundle = $bundle
    log = Join-Path $dir 'cache\app.log'
    links = @((Join-Path ([Environment]::GetFolderPath('Desktop')) "$name.lnk"), (Join-Path ([Environment]::GetFolderPath('Programs')) "$name.lnk"))
  }
}
$S = New-App 'stable' 'Tavotto' 'com.tavotto.tavotto' $Stable
$B = New-App 'beta' 'Tavotto Beta' 'com.tavotto.tavotto.beta' $Beta
$manifest = Join-Path $S.config 'install.json'
$license = Join-Path $S.dir 'license\coexist-marker.txt'
$licenseDirExisted = Test-Path (Split-Path $license)
$marks = @(($S.config, $B.config) | ForEach-Object { Join-Path $_ 'coexist-marker.txt' })

function Get-Installs { @(Get-ChildItem $Uninst -EA SilentlyContinue | Where-Object { "$($_.PSChildName) $((Get-ItemProperty $_.PSPath).DisplayName)" -like '*Tavotto*' }) }
function Get-Ours { @(Get-Process -EA SilentlyContinue | Where-Object { $_.Name -in 'Tavotto', 'Tavotto Beta', 'tavotto-cli', 'tavotto-workerd' }) }

# Path + size + write time of everything in the app's install / data dir and config dir. The shared licence dir is judged on its own.
function Get-Snapshot($app) {
  $rows = foreach ($root in $app.dir, $app.config) {
    Get-ChildItem $root -Recurse -File -Force -EA SilentlyContinue |
      Where-Object { $_.FullName -notlike "$($app.dir)\license\*" } |
      ForEach-Object { "$($_.FullName)|$($_.Length)|$($_.LastWriteTimeUtc.Ticks)" }
  }
  return @($rows)
}
function Test-Untouched([string]$step, $app, $before) {
  $diff = @(Compare-Object @($before) @(Get-Snapshot $app) | ForEach-Object { "$($_.SideIndicator)$($_.InputObject)" })
  Emit $step ($diff.Count -eq 0) "$($app.name): $(@($before).Count) entries, $($diff.Count) changed $(@($diff | Select-Object -First 5) -join ' ; ')"
}

function Install([string]$round, $app) {
  $p = Start-Process -Wait -PassThru $app.setup -ArgumentList '/S'
  $loc = if (Test-Path $app.key) { (Get-ItemProperty $app.key).InstallLocation -replace '^"|"$', '' } else { '' }
  $missing = @(@($app.shell, $app.side, $app.cli) + $app.links | Where-Object { -not (Test-Path -LiteralPath $_) })
  Emit "${round}:install:$($app.id)" ($p.ExitCode -eq 0 -and $loc -ieq $app.dir -and $missing.Count -eq 0) "exit=$($p.ExitCode) location=$loc missing=$($missing -join ', ')"
  $said = (& $app.cli --product-channel-selftest | Select-Object -Last 1)
  Emit "${round}:identity:$($app.id)" ($LASTEXITCODE -eq 0 -and $said -eq "$($app.id) $($app.bundle)") "said=$said"
}
function Uninstall([string]$round, $app) {
  $u = Join-Path $app.dir 'uninstall.exe'
  Start-Process -Wait $u -ArgumentList '/S'
  # the uninstaller re-runs itself from %TEMP%: -Wait only covers the outer process
  $gone = Wait-Until { -not (Test-Path $app.key) -and -not (@(@($u, $app.shell, $app.side) + $app.links | Where-Object { Test-Path -LiteralPath $_ })) } 120
  Emit "${round}:uninstall:$($app.id)" $gone "key=$(Test-Path $app.key) shell=$(Test-Path -LiteralPath $app.shell)"
}

# A shell is up when its own sidecar is its child (parent + exact path) and that sidecar wrote its log in its own data dir.
function Get-Side($run) { Get-Process -EA SilentlyContinue | Where-Object { $_.Parent -and $_.Parent.Id -eq $run.proc.Id -and $_.Path -ieq $run.app.side } | Select-Object -First 1 }
function Start-App([string]$step, $app) {
  $since = [DateTime]::UtcNow
  $tag = $step -replace ':', '-'
  $p = Start-Process -PassThru $app.shell -RedirectStandardOutput (Join-Path $Evidence "$tag.out.log") -RedirectStandardError (Join-Path $Evidence "$tag.err.log")
  $run = @{ app = $app; proc = $p; side = $null }
  $null = Wait-Until { $run.side = Get-Side $run; $run.side -or $p.HasExited } 60
  $logged = $run.side -and (Wait-Until { (Test-Path $app.log) -and (Get-Item $app.log).LastWriteTimeUtc -ge $since } 60)
  Emit $step ([bool]$logged) "shell_alive=$(-not $p.HasExited) sidecar=$([bool]$run.side) own_log=$([bool]$logged)"
  return $run
}
function Test-Alive($run) { return -not $run.proc.HasExited -and $run.side -and -not $run.side.HasExited }
function Stop-App([string]$step, $run) {
  Stop-Process -Id $run.proc.Id -Force -EA SilentlyContinue
  $gone = Wait-Until { -not $run.side -or $run.side.HasExited } 20
  # children of the sidecar (workerd, webview helpers) follow it; the next snapshot must not race them
  $quiet = Wait-Until { -not (Get-Process -EA SilentlyContinue | Where-Object { $_.Path -like "$($run.app.dir)\*" }) } 20
  Emit $step ($gone -and $quiet) "sidecar_gone=$gone quiet=$quiet"
}

# tavotto:// and the install manifest belong to the stable app whenever it is installed, and to nobody otherwise.
function Test-StableOwns([string]$step, [bool]$installed) {
  $cmd = if (Test-Path $Link) { (Get-Item $Link).GetValue('') } else { '' }
  $cli = if (Test-Path $manifest) { (Get-Content $manifest -Raw | ConvertFrom-Json).cli } else { '' }
  $ok = if ($installed) { $cmd -ieq "`"$($S.shell)`" `"%1`"" -and $cli -ieq $S.cli } else { -not $cmd -and -not $cli }
  Emit $step $ok "stable_installed=$installed link=$cmd manifest_cli=$cli"
}
function Test-License([string]$step) {
  $body = if (Test-Path $license) { (Get-Content $license -Raw).Trim() } else { '' }
  Emit $step ($body -eq 'shared-licence') 'the licence folder both apps share (file-level: no real activation here)'
}

New-Item -ItemType Directory -Force $Evidence | Out-Null
$mine = $false
$editor = $null
try {
  $owned = @($OwnedKeys -split ',' | Where-Object { $_ })
  $unknown = @(Get-Installs | Where-Object { $owned -notcontains $_.PSChildName })
  $running = @(Get-Ours)
  Emit 'preflight:identity' ($unknown.Count -eq 0 -and $running.Count -eq 0) "unknown_installs=$(@($unknown | ForEach-Object PSChildName) -join ', ') running=$($running.Count)"
  if ($unknown.Count -or $running.Count) { throw 'unknown install or process: stopped before any change' }
  $mine = $true
  foreach ($a in $S, $B) {
    if (Test-Path $a.key) { Uninstall 'before' $a }
    # the installer reuses the last chosen folder; clear it so both land in their default places
    $mem = "HKCU:\Software\Tavotto\$($a.name)"
    if (Test-Path $mem) { Set-Item $mem '' }
  }
  foreach ($m in $marks) { New-Item -ItemType Directory -Force (Split-Path $m) | Out-Null; Set-Content $m 'config' -Encoding ascii }

  # ---- Round 1: the stable app is in daily use, the beta comes and goes ----
  Install 'r1' $S
  New-Item -ItemType Directory -Force (Split-Path $license) | Out-Null
  Set-Content $license 'shared-licence' -Encoding ascii
  $rs = Start-App 'r1:start:stable' $S
  # an AI editor connected to the stable app: an installer that ends tavotto-cli.exe by name would cut it off
  $psi = [Diagnostics.ProcessStartInfo]::new($S.cli, 'mcp')
  $psi.RedirectStandardInput = $true; $psi.RedirectStandardOutput = $true; $psi.UseShellExecute = $false
  $editor = [Diagnostics.Process]::Start($psi)
  Start-Sleep -Seconds 5
  Emit 'r1:editor-connected' (-not $editor.HasExited) "pid=$($editor.Id)"
  Install 'r1' $B
  Emit 'r1:stable-running:beta-installed' ((Test-Alive $rs) -and -not $editor.HasExited) "app=$(Test-Alive $rs) editor=$(-not $editor.HasExited)"
  Test-StableOwns 'r1:stable-owns:beta-installed' $true
  $rb = Start-App 'r1:start:beta-alongside' $B
  Emit 'r1:both-running' ((Test-Alive $rs) -and (Test-Alive $rb)) "stable=$(Test-Alive $rs) beta=$(Test-Alive $rb)"
  Stop-App 'r1:stop:beta' $rb
  Emit 'r1:stable-running:beta-closed' ((Test-Alive $rs) -and -not $editor.HasExited) "app=$(Test-Alive $rs)"
  # the beta is removed while the stable app and editor are in use: the very same processes must survive it
  Uninstall 'r1-inuse' $B
  Emit 'r1-inuse:stable-running:beta-uninstalled' ((Test-Alive $rs) -and -not $editor.HasExited) "app=$(Test-Alive $rs) editor=$(-not $editor.HasExited)"
  Install 'r1-inuse' $B
  $editor.Kill($true); $editor.WaitForExit(10000) | Out-Null
  Stop-App 'r1:stop:stable' $rs

  # each one alone: running it must not write into the other one's folders
  $snap = Get-Snapshot $S
  $rb = Start-App 'r1:start:beta-alone' $B; Stop-App 'r1:stop:beta-alone' $rb
  Test-Untouched 'r1:data:stable-untouched-by-beta' $S $snap
  $snap = Get-Snapshot $B
  $rs = Start-App 'r1:start:stable-alone' $S; Stop-App 'r1:stop:stable-alone' $rs
  Test-Untouched 'r1:data:beta-untouched-by-stable' $B $snap

  $snap = Get-Snapshot $S
  Uninstall 'r1' $B
  Test-Untouched 'r1:data:stable-untouched-by-beta-uninstall' $S $snap
  Test-StableOwns 'r1:stable-owns:beta-uninstalled' $true
  Test-License 'r1:license-kept'
  $rs = Start-App 'r1:start:stable-after' $S; Stop-App 'r1:stop:stable-after' $rs
  Uninstall 'r1' $S
  Test-StableOwns 'r1:stable-owns:stable-uninstalled' $false

  # ---- Round 2: the reverse order, and the stable app leaves first ----
  Install 'r2' $B
  Test-StableOwns 'r2:stable-owns:beta-only' $false
  Install 'r2' $S
  Test-StableOwns 'r2:stable-owns:stable-installed' $true
  $rb = Start-App 'r2:start:beta' $B
  $rs = Start-App 'r2:start:stable' $S
  Emit 'r2:both-running' ((Test-Alive $rs) -and (Test-Alive $rb)) "stable=$(Test-Alive $rs) beta=$(Test-Alive $rb)"
  Stop-App 'r2:stop:stable' $rs
  Uninstall 'r2' $S
  Emit 'r2:beta-running:stable-uninstalled' (Test-Alive $rb) "beta=$(Test-Alive $rb)"
  Stop-App 'r2:stop:beta' $rb
  Test-StableOwns 'r2:stable-owns:stable-uninstalled' $false
  Test-License 'r2:license-kept'
  $rb = Start-App 'r2:start:beta-after' $B; Stop-App 'r2:stop:beta-after' $rb
  Uninstall 'r2' $B
  Emit 'config-kept' (@($marks | Where-Object { -not (Test-Path $_) }).Count -eq 0) 'uninstalling keeps both config folders'
  Emit 'registry-clean' (@(Get-Installs).Count -eq 0) "left: $(@(Get-Installs | ForEach-Object PSChildName) -join ', ')"
} catch {
  Emit 'aborted' $false "$($_.Exception.Message) at line $($_.InvocationInfo.ScriptLineNumber)"
} finally {
  if ($editor -and -not $editor.HasExited) { $editor.Kill($true) }
  if ($mine) {
    # identity was confirmed before the first change: whatever runs from these two folders now was started here
    Get-Process -EA SilentlyContinue | Where-Object { $_.Path -like "$($S.dir)\*" -or $_.Path -like "$($B.dir)\*" } | Stop-Process -Force -EA SilentlyContinue
    Remove-Item (@($marks) + $license) -Force -EA SilentlyContinue
    if (-not $licenseDirExisted) { Remove-Item (Split-Path $license) -EA SilentlyContinue }
  }
}
Emit 'finished' $true "steps=$($script:EmitCount)"
exit $(if ($script:Failed) { 1 } else { 0 })
