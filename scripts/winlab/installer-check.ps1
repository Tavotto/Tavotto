# Windows Lab installer acceptance (docs/rules/ci/windows-lab.md, task "installer").
#
# Mirrors the checks of .github/workflows/nightly.yml job "windows-install" (that
# workflow is the authority; keep this in step with it): install location from the
# registry, sidecar + bundled runtime + workerd + LICENSE present, shell -> sidecar ->
# follow-exit, smoke_app.py with the bundled runtime, reinstall smoke. Adds what the
# nightly cannot do on a throwaway runner: upgrade from an older package keeping user
# data, and a clean uninstall. Runs as the non-admin tavotto-lab user (installMode is
# currentUser). ASCII only. Emits one JSON object per step on stdout; the agent judges.
param(
  [Parameter(Mandatory = $true)][string]$Setup,
  [string]$From = '',
  [Parameter(Mandatory = $true)][string]$Repo,
  [Parameter(Mandatory = $true)][string]$Python,
  [Parameter(Mandatory = $true)][string]$Evidence,
  # Registry key names (HKCU Uninstall child names) the agent's ownership ledger vouches for: only these may be
  # uninstalled before the run. Any other Tavotto* entry = unknown identity = the task stops without touching it.
  [string]$OwnedKeys = '',
  # Resolved by the agent (agent.pick_user_data_dir), never by wildcard: exact %APPDATA%\Tavotto and %LOCALAPPDATA%\Tavotto.
  [string]$ConfigDir = '',
  [string]$DataDir = '',
  # Same two dirs for the beta channel (ADR 0234: %APPDATA% / %LOCALAPPDATA% "Tavotto Beta").
  [string]$BetaConfigDir = '',
  [string]$BetaDataDir = '',
  # Version the new package must report (agent reads it from the checked-out tauri.conf.json); empty = not checked.
  [string]$ExpectVersion = '',
  [string]$RunId = 'norun',
  [switch]$KeepInstalled
)
$ErrorActionPreference = 'Stop'
$Uninst = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall'
# Per-channel names (ADR 0234), keyed by the DisplayName the installed package registered.
$Channels = @{
  'Tavotto'      = @{ id = 'stable'; stateKey = 'HKCU:\Software\Tavotto\Tavotto'; marker = 'Tavotto\reinstall-marker' }
  'Tavotto Beta' = @{ id = 'beta'; stateKey = 'HKCU:\Software\Tavotto\Tavotto Beta'; marker = 'Tavotto Beta\reinstall-marker' }
}

# Write straight to the console stream: functions below also return values, and anything
# put on the pipeline inside them would be swallowed into those return values.
# Every step line is counted: the final 'finished' step carries steps=N so the agent can tell a complete record from
# one cut short (stdout truncated, script killed after the last success). A run without it never counts as passed.
$script:EmitCount = 0
function Emit($step, $ok, $detail, $cause = '') {
  $script:EmitCount++
  [Console]::Out.WriteLine(([pscustomobject]@{ step = $step; ok = [bool]$ok; detail = "$detail"; cause = "$cause" } | ConvertTo-Json -Compress))
}

# Last lines of a log, ASCII only and short, so the agent can classify a failure from the step line alone.
function Log-Tail([string]$path) {
  if (-not (Test-Path $path)) { return 'no-log' }
  $t = (Get-Content $path -Tail 12 -EA SilentlyContinue) -join ' / '
  $t = $t -replace '[^\x20-\x7E]', '?'
  if ($t.Length -gt 500) { $t = $t.Substring($t.Length - 500) }
  return $t
}

# Child processes without WMI: Win32_Process (CIM) is denied to a non-admin SSH session;
# PowerShell 7's Get-Process exposes Parent and CommandLine directly.
function Get-Children([int]$parentId, [string]$exePath) {
  # By parent + executable path only: Process.CommandLine also goes through WMI in PS 7.
  @(Get-Process -EA SilentlyContinue | Where-Object {
      $_.Parent -and $_.Parent.Id -eq $parentId -and $_.Path -and ($_.Path -ieq $exePath) })
}

function Get-Installs {
  if (-not (Test-Path $Uninst)) { return @() }
  @(Get-ChildItem $Uninst | ForEach-Object { Get-ItemProperty $_.PSPath } |
    Where-Object { $_.DisplayName -like 'Tavotto*' })
}

function Find-Install([string]$exeName) {
  $hits = Get-Installs
  foreach ($h in $hits) {
    $loc = ($h.InstallLocation -replace '^"|"$', '')
    if ($loc -and (Test-Path (Join-Path $loc $exeName))) { return @{ loc = $loc; reg = $h } }
  }
  return $null
}

function Install-Package([string]$path, [string]$label) {
  $p = Start-Process -Wait -PassThru $path -ArgumentList '/S'
  Emit "install:$label" ($p.ExitCode -eq 0) "exit=$($p.ExitCode) $(Split-Path $path -Leaf)"
  $found = $null
  foreach ($h in Get-Installs) {
    $loc = ($h.InstallLocation -replace '^"|"$', '')
    if ($loc -and (Get-ChildItem $loc -Filter *.exe -EA SilentlyContinue | Where-Object { $_.Name -like 'Tavotto*.exe' })) { $found = @{ loc = $loc; reg = $h } }
  }
  if (-not $found) { Emit "registry:$label" $false 'no Tavotto* entry with an InstallLocation in HKCU Uninstall'; throw 'install not found' }
  Emit "registry:$label" $true "DisplayName=$($found.reg.DisplayName) DisplayVersion=$($found.reg.DisplayVersion)"
  return $found
}

# Licence layout (TVM-VCKA): since 1.0.2 the AGPL full text sits in the install root as LICENSE.txt, and the old
# LICENSE file must be gone - the install root is also the data dir, NTFS ignores case, and a LICENSE file blocks
# the engine's license\ dir. An older package under test as the -From baseline still ships LICENSE: accept either
# name there only. Same function in .github/workflows/nightly.yml; tests/test_windows_regressions.py runs both.
function Test-LicenseLayout([string]$loc, [string]$label) {
  $txt = Join-Path $loc 'LICENSE.txt'
  $old = Join-Path $loc 'LICENSE'
  $txtOk = (Test-Path -LiteralPath $txt -PathType Leaf) -and [bool](Select-String -LiteralPath $txt -Pattern 'GNU AFFERO' -Quiet)
  $oldFile = Test-Path -LiteralPath $old -PathType Leaf
  $oldOk = $oldFile -and [bool](Select-String -LiteralPath $old -Pattern 'GNU AFFERO' -Quiet)
  if ($label -eq 'from') { $ok = $txtOk -or $oldOk } else { $ok = $txtOk -and -not $oldFile }
  return [pscustomobject]@{ ok = [bool]$ok; detail = "LICENSE.txt AGPL=$txtOk; old LICENSE file present=$oldFile" }
}

# The channel is what the installed package says it is. A release file name (Tavotto-<ver>-... / Tavotto-Beta-...) has
# to agree with it, so a stable-named package that installs as the beta is red instead of being judged as a beta.
function Resolve-Channel($inst, [string]$package, [string]$label) {
  $name = "$($inst.reg.DisplayName)"
  $leaf = Split-Path $package -Leaf
  $named = if ($leaf -match '^Tavotto-Beta-') { 'beta' } elseif ($leaf -match '^Tavotto-\d') { 'stable' } else { '' }
  $ch = $Channels[$name]
  if (-not $ch) { Emit "channel:$label" $false "unknown DisplayName=$name package=$leaf"; throw 'unknown product channel' }
  Emit "channel:$label" ((-not $named) -or $named -eq $ch.id) "channel=$($ch.id) DisplayName=$name package=$leaf"
  return $ch
}

# A beta package is the source version, stamped -beta.N by the release run (ADR 0234). Stable must match exactly.
function Test-TargetVersion([string]$registry, [string]$expected, [string]$channelId) {
  if ($channelId -eq 'beta') { return $registry -match ('^' + [regex]::Escape($expected) + '(-beta\.[0-9]+)?$') }
  return $registry -eq $expected
}

function Check-Layout($inst, [string]$label) {
  $shell = Get-ChildItem $inst.loc -Filter *.exe | Where-Object { $_.Name -like 'Tavotto*.exe' } | Select-Object -First 1
  $side = Get-ChildItem $inst.loc -Recurse -Filter $shell.Name -EA SilentlyContinue |
          Where-Object { $_.FullName -ne $shell.FullName } | Select-Object -First 1
  if (-not $side) { $side = Get-ChildItem $inst.loc -Recurse -Filter 'Tavotto.exe' -EA SilentlyContinue | Where-Object { $_.FullName -ne $shell.FullName } | Select-Object -First 1 }
  Emit "sidecar:$label" ([bool]$side) "$(if ($side) { $side.FullName.Replace($inst.loc, '<install>') } else { 'missing' })"
  if (-not $side) { throw 'no sidecar' }
  $internal = Join-Path $side.Directory.FullName '_internal'
  foreach ($rel in 'runtime\python.exe', 'runtime\runtime-manifest.json', 'tavotto-workerd.exe') {
    Emit "bundled:${rel}:$label" (Test-Path (Join-Path $internal $rel)) $label
  }
  $licence = Test-LicenseLayout $inst.loc $label
  Emit "license:$label" $licence.ok $licence.detail
  return @{ shell = $shell.FullName; side = $side.FullName }
}

function Probe-Shell($paths, [string]$label) {
  $out = Join-Path $Evidence "shell-$label.stdout.log"; $err = Join-Path $Evidence "shell-$label.stderr.log"
  $p = Start-Process -FilePath $paths.shell -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
  $child = $null
  foreach ($i in 1..60) {
    Start-Sleep -Milliseconds 500
    $child = Get-Children $p.Id $paths.side | Select-Object -First 1
    if ($child) { break }
  }
  $alive = $null -ne (Get-Process -Id $p.Id -EA SilentlyContinue)
  Emit "shell-starts-sidecar:$label" ([bool]$child) "shell_pid=$($p.Id) alive=$alive sidecar_pid=$(if ($child) { $child.Id } else { 'none' })"
  $killed = $true
  try { Stop-Process -Id $p.Id -Force -ErrorAction Stop } catch { $killed = $false; Emit "kill-shell:$label" $false $_.Exception.Message }
  if ($killed) {
    $shellGone = $false
    foreach ($i in 1..20) { Start-Sleep -Milliseconds 250; if (-not (Get-Process -Id $p.Id -EA SilentlyContinue)) { $shellGone = $true; break } }
    Emit "kill-shell:$label" $shellGone "TerminateProcess on pid $($p.Id)"
  }
  if ($child) {
    $gone = $false
    foreach ($i in 1..30) { Start-Sleep -Milliseconds 500; if (-not (Get-Process -Id $child.Id -EA SilentlyContinue)) { $gone = $true; break } }
    Emit "sidecar-follows-shell-exit:$label" $gone "no orphan within 15 s after the shell is killed"
    if (-not $gone) { Stop-Process -Id $child.Id -Force -EA SilentlyContinue }
  }
}

function Smoke($paths, [string]$label, [string[]]$extra) {
  $log = Join-Path $Evidence "smoke-$label.log"
  Push-Location $Repo
  try {
    $env:TAVOTTO_WORKER_PYTHON = $null
    & $Python scripts\smoke_app.py --exe $paths.side --figures examples\runtime_check --expect-source bundled --expect-control-plane workerd @extra *> $log
    $code = $LASTEXITCODE
  } finally { Pop-Location }
  Emit "smoke:$label" ($code -eq 0) "exit=$code$(if ($code -ne 0) { ' log_tail=' + (Log-Tail $log) })"
}

# $onlyOwned: the 'before' pass removes only entries the ledger vouches for; the 'after' pass removes what this run installed
# (anything still there then was put there by this run, because the identity check stopped the run otherwise).
function Uninstall-All([string]$label, [bool]$onlyOwned = $false) {
  $owned = @($OwnedKeys -split ',' | Where-Object { $_ })
  foreach ($h in Get-Installs) {
    if ($onlyOwned -and ($owned -notcontains $h.PSChildName)) { continue }
    $loc = ($h.InstallLocation -replace '^"|"$', '')
    $u = Join-Path $loc 'uninstall.exe'
    if (Test-Path $u) {
      $p = Start-Process -Wait -PassThru $u -ArgumentList '/S'
      # the NSIS uninstaller re-spawns itself from %TEMP%; wait for the directory to go
      foreach ($i in 1..60) { if (-not (Test-Path (Join-Path $loc 'uninstall.exe'))) { break }; Start-Sleep -Milliseconds 500 }
      Emit "uninstall:$label" ((-not (Test-Path (Join-Path $loc 'uninstall.exe'))) -and $p.ExitCode -eq 0) "exit=$($p.ExitCode) $($h.DisplayName)"
    }
  }
  Emit "registry-clean:$label" (@(Get-Installs).Count -eq 0) "Tavotto* entries left in HKCU Uninstall: $(@(Get-Installs | ForEach-Object { "$($_.DisplayName) [$($_.PSChildName)] $($_.InstallLocation)" }) -join '; ')"
}

# ADR 0237: a real uninstall disconnects the AI editors, an in-place upgrade does not. /P (passive) takes the same
# path as a manual upgrade: the installer runs the old uninstaller first, without /UPDATE. The user profile is
# redirected so no real editor config on this machine is touched.
# The beta never writes an editor config (ADR 0234): connect answers error_code=beta_channel and every later step
# expects the file byte for byte as it was.
function Check-Hosts([string]$side, [string]$loc, $channel) {
  $cli = Join-Path (Split-Path $side -Parent) 'tavotto-cli.exe'
  $fake = Join-Path ([IO.Path]::GetTempPath()) "winlab-hosts-$PID"; $cfg = Join-Path $fake '.cursor\mcp.json'
  # NSIS resolves $APPDATA through the redirected profile, so the marker normally lands under $fake
  $ran = @((Join-Path $fake 'AppData\Roaming'), [Environment]::GetFolderPath('ApplicationData')) | ForEach-Object { Join-Path $_ $channel.marker }
  New-Item -ItemType Directory -Force (Split-Path $cfg -Parent) | Out-Null
  Set-Content $cfg '{"mcpServers":{"other":{"command":"x"}}}' -Encoding ascii
  $real = $env:USERPROFILE
  $beta = $channel.id -eq 'beta'
  $seeded = (Get-FileHash $cfg -Algorithm SHA256).Hash
  $untouched = { (Get-FileHash $cfg -Algorithm SHA256).Hash -eq $seeded }
  $want = if ($beta) { 'other' } else { 'other,tavotto' }
  $servers = { (Get-Content $cfg -Raw | ConvertFrom-Json).mcpServers.PSObject.Properties.Name -join ',' }
  try {
    $env:USERPROFILE = $fake
    & $cli hosts connect cursor --json *> (Join-Path $Evidence 'hosts-connect.log')
    if ($beta) {
      # Not ConvertFrom-Json: a zh-CN console decodes the UTF-8 detail text as cp936 and can swallow its closing quote
      $said = Get-Content (Join-Path $Evidence 'hosts-connect.log') -EA SilentlyContinue | Where-Object { $_ -like '{*' } | Select-Object -Last 1
      $code = if ("$said" -match '"error_code": "([a-z_]+)"\}\s*$') { $Matches[1] } else { 'unreadable' }
      Emit 'hosts-connected' (($code -eq 'beta_channel') -and (& $untouched)) "beta: error_code=$code config_untouched=$(& $untouched)"
    } else {
      Emit 'hosts-connected' ((& $servers) -eq 'other,tavotto') "servers=$(& $servers)"
    }
    Remove-Item $ran -Force -EA SilentlyContinue
    $p = Start-Process -PassThru $Setup -ArgumentList '/P'
    $done = $p.WaitForExit(600000)
    if (-not $done) {
      Stop-Process -Id $p.Id -Force -EA SilentlyContinue
      Get-Process uninstall -EA SilentlyContinue | Where-Object { $_.Path -eq (Join-Path $loc 'uninstall.exe') } | Stop-Process -Force -EA SilentlyContinue
    }
    # the marker is written by the uninstaller: without it this step proves nothing
    Emit 'hosts-kept:manual-upgrade' ($done -and ((Test-Path $ran) -contains $true) -and ((& $servers) -eq $want) -and ((-not $beta) -or (& $untouched))) "finished=$done old_uninstaller_ran=$((Test-Path $ran) -contains $true) servers=$(& $servers)"
    $u = Join-Path $loc 'uninstall.exe'
    Start-Process -Wait $u -ArgumentList '/S'
    foreach ($i in 1..240) { if (-not (Test-Path $u)) { break }; Start-Sleep -Milliseconds 500 }
    Emit 'hosts-removed:uninstall' ((-not (Test-Path $u)) -and ((& $servers) -eq 'other') -and ((-not $beta) -or (& $untouched))) "servers=$(& $servers)"
  } finally {
    $env:USERPROFILE = $real
    Remove-Item $ran -Force -EA SilentlyContinue
    Remove-Item $fake -Recurse -Force -EA SilentlyContinue
  }
}

New-Item -ItemType Directory -Force $Evidence | Out-Null
# Identity gate (before anything is changed): an existing Tavotto* install the agent's ledger does not vouch for, or a
# Tavotto process we did not start, means the machine is not in a state this run owns. Stop; touch nothing.
function Test-Identity {
  $owned = @($OwnedKeys -split ',' | Where-Object { $_ })
  $unknown = @(Get-Installs | Where-Object { $owned -notcontains $_.PSChildName })
  $procs = @(Get-Process -EA SilentlyContinue | Where-Object { $_.Name -like 'Tavotto*' -or $_.Name -like 'tavotto*' })
  $ok = ($unknown.Count -eq 0) -and ($procs.Count -eq 0)
  Emit 'preflight:identity' $ok "unknown_installs=$($unknown.Count) running_tavotto_processes=$($procs.Count) owned_keys=$($owned.Count) $(@($unknown | ForEach-Object { "$($_.DisplayName) [$($_.PSChildName)]" }) -join '; ')"
  if (-not $ok) { throw 'unknown install identity: stopped before any change' }
}

# Real user-data dirs come from the agent (exact names derived from engine/config.py rules). They must not sit inside
# the install dir: by default the install dir IS %LOCALAPPDATA%\Tavotto, and a marker there proves nothing about user data.
$states = @()
function Place-State([string]$dir, [string]$name, [string]$installLoc) {
  $inside = $installLoc -and ($dir.TrimEnd('\') -ieq $installLoc.TrimEnd('\') -or $dir.StartsWith($installLoc.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase))
  if (-not $dir -or $inside) {
    # cause 'noted': recorded in the report as unverified, but does not by itself stop a pass (the default install dir IS
    # %LOCALAPPDATA%\Tavotto, so the data-dir marker is routinely impossible; the config-dir marker still has to hold)
    Emit "user-data-dir:$name" $false "dir=$dir overlaps the install dir or is unresolved: no marker placed (state stays unverified)" 'noted'
    return $null
  }
  New-Item -ItemType Directory -Force $dir | Out-Null
  $file = Join-Path $dir 'winlab-upgrade-marker.txt'
  $content = "kept-across-upgrade:${RunId}:${name}"
  Set-Content $file $content -Encoding ascii
  $hash = (Get-FileHash $file -Algorithm SHA256).Hash
  Emit "user-data-dir:$name" $true "marker placed run=$RunId sha256=$hash (file-level state; NOT proof the old version used this dir)"
  return @{ name = $name; file = $file; hash = $hash }
}

try {
  Test-Identity
  Uninstall-All 'before' $true
  # the installer remembers the last directory even after an uninstall: a test's deep temp directory would push
  # files past MAX_PATH, which a windowed install reports in a dialog nobody can see here
  # a windowed install stores its language; without it the old uninstaller asks for one and /P never finishes
  foreach ($mem in $Channels.Values.stateKey) {
    if (-not (Test-Path $mem)) { New-Item $mem -Force | Out-Null }
    Set-Item $mem ''
    Set-ItemProperty $mem 'Installer Language' '2052'
  }
  $pkgs = 'numpy,pandas,scipy,seaborn,PIL,matplotlib'
  if ($From) {
    $old = Install-Package $From 'from'
    $oldChannel = Resolve-Channel $old $From 'from'
    $oldPaths = Check-Layout $old 'from'
    Smoke $oldPaths 'from' @('--expect-packages', $pkgs)
    # Two synthetic states (file-level): one in the config dir, one in the data dir (each only if it is outside the install dir).
    $userDirs = if ($oldChannel.id -eq 'beta') { @($BetaConfigDir, $BetaDataDir) } else { @($ConfigDir, $DataDir) }
    foreach ($pair in @(@('config', $userDirs[0]), @('data', $userDirs[1]))) {
      $st = Place-State $pair[1] $pair[0] $old.loc
      if ($st) { $states += ,$st }
    }
    Emit 'user-data-before-upgrade' ($states.Count -gt 0) "$($states.Count) marker(s) placed"
  }
  $new = Install-Package $Setup 'new'
  $channel = Resolve-Channel $new $Setup 'new'
  $paths = Check-Layout $new 'new'
  if ($From) {
    Emit 'version-changed' ($new.reg.DisplayVersion -ne $old.reg.DisplayVersion) "$($old.reg.DisplayVersion) -> $($new.reg.DisplayVersion)"
    if ($ExpectVersion) { Emit 'target-version' (Test-TargetVersion $new.reg.DisplayVersion $ExpectVersion $channel.id) "expected=$ExpectVersion channel=$($channel.id) registry=$($new.reg.DisplayVersion)" }
    else { Emit 'target-version' $false 'no expected version supplied: target version NOT verified' 'unverified' }
    # The upgrade must take over the old install, not sit beside it: exactly one Tavotto* uninstall entry.
    $entries = @(Get-Installs)
    $sameLoc = ($entries.Count -eq 1) -and ((($entries[0].InstallLocation -replace '^"|"$', '').TrimEnd('\')) -ieq $new.loc.TrimEnd('\'))
    Emit 'uninstall-entry-single' (($entries.Count -eq 1) -and $sameLoc) "$($entries.Count) Tavotto* entr(y/ies): $(($entries | ForEach-Object { $_.DisplayName }) -join ', ')"
    # The installer state key HKCU\Software\<publisher>\<product> keeps working across a publisher change
    # (bundle.publisher was unset = 'tavotto' before 1.0, 'Tavotto' after; registry keys ignore case).
    # Its default value is the install folder (installer.nsi: WriteRegStr SHCTX MANUPRODUCTKEY "" INSTDIR).
    $stateKey = $channel.stateKey
    $stateLoc = $null
    if (Test-Path $stateKey) { $stateLoc = (Get-Item $stateKey).GetValue('') }
    $stateOk = $stateLoc -and ((($stateLoc -replace '^"|"$', '').TrimEnd('\')) -ieq ($new.loc.TrimEnd('\')))
    Emit 'state-key-kept' ([bool]$stateOk) "$stateKey default=$stateLoc install=$($new.loc)"
    foreach ($st in $states) {
      $kept = (Test-Path $st.file) -and ((Get-FileHash $st.file -Algorithm SHA256).Hash -eq $st.hash)
      Emit "user-data-kept:$($st.name)" $kept "marker survived the upgrade with the same sha256 (file-level; old-version read-back and product-interface state NOT verified)"
      Remove-Item $st.file -Force -EA SilentlyContinue
      Emit "cleanup:marker:$($st.name)" (-not (Test-Path $st.file)) $st.file.Replace($env:USERPROFILE, '<profile>')
    }
  }
  Probe-Shell $paths 'new'
  Smoke $paths 'new' @('--expect-packages', $pkgs)
  $p = Start-Process -Wait -PassThru $Setup -ArgumentList '/S'
  Emit 'reinstall' ($p.ExitCode -eq 0) "exit=$($p.ExitCode)"
  $paths = Check-Layout (Find-Install (Split-Path $paths.shell -Leaf)) 'reinstall'
  Smoke $paths 'reinstall' @()
  if (-not $KeepInstalled) { Check-Hosts $paths.side (Split-Path $paths.shell -Parent) $channel; Uninstall-All 'after' }
} catch {
  Emit 'aborted' $false $_.Exception.Message
}
# The record is complete only if this line is the last one and its count matches what the agent parsed.
Emit 'finished' $true "steps=$($script:EmitCount)"
exit 0
