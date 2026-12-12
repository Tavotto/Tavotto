# #2741：Playwright worker 退出后收集本次首跑的 Windows Application Error。
param([Parameter(Mandatory)] [string]$Directory)

if (!(Test-Path -LiteralPath $directory)) { return }
$phaseFiles = @(Get-ChildItem -LiteralPath $directory -Filter 'phases-*.jsonl' -File)
if (!$phaseFiles.Count) { return }
$attempts = @{}
foreach ($file in $phaseFiles) {
  $phases = @(Get-Content -LiteralPath $file.FullName -Encoding utf8 | ForEach-Object {
    try { ConvertFrom-Json -InputObject $_ -ErrorAction Stop } catch {
      # worker 可能在写最后一行时被终止，已完整写下的阶段仍可用于归因。
      Write-Warning "[t11] 无法读取 $($file.Name) 中的一条阶段记录"
    }
  })
  if (!$phases.Count) { continue }
  $first = $phases[0]
  $last = $phases[-1]
  $attempts[[int]$first.pid] = @{
    firstAt = ([datetimeoffset]$first.at).UtcDateTime
    lastAt = ([datetimeoffset]$last.at).UtcDateTime
    lastPhase = $last.step
    retry = $first.retry
    finished = $last.finished
  }
  Write-Host "[t11] pid=$($first.pid) retry=$($first.retry) last=$($last.step)"
}
if (!$attempts.Count) { return }
$start = ($attempts.Values | Sort-Object { $_.firstAt } | Select-Object -First 1).firstAt
# Windows fail-fast 可绕过 Node 的报告处理器。从父进程之外按时间与 PID 取 Application Error，
# 只保留故障相关字段，不上传整段系统日志、环境变量或进程内存。重试转绿也要留证据。
$events = @()
try {
  $events = @(Get-WinEvent -FilterHashtable @{
    LogName = 'Application'; ProviderName = 'Application Error'; Id = 1000; StartTime = $start
  } -ErrorAction Stop)
} catch {
  if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') { throw }
}
$crashes = @(foreach ($event in $events) {
  $fields = @{}
  foreach ($field in ([xml]$event.ToXml()).Event.EventData.Data) {
    $fields[$field.GetAttribute('Name')] = $field.InnerText
  }
  if ($fields.AppName -ine 'node.exe' -or $fields.ProcessId -notmatch '^0x[0-9a-f]+$') { continue }
  $workerPid = [Convert]::ToInt32($fields.ProcessId.Substring(2), 16)
  if (!$attempts.ContainsKey($workerPid)) { continue }
  $attempt = $attempts[$workerPid]
  $at = $event.TimeCreated.ToUniversalTime()
  if ($at -lt $attempt.firstAt -or ($attempt.finished -and $at -gt $attempt.lastAt)) { continue }
  [pscustomobject]@{
    at = $at.ToString('o')
    pid = $workerPid
    retry = $attempt.retry
    lastPhase = $attempt.lastPhase
    eventRecordId = $event.RecordId
    module = $fields.ModuleName
    exceptionCode = $fields.ExceptionCode
    faultOffset = $fields.FaultingOffset
    reportId = $fields.IntegratorReportId
  }
})
ConvertTo-Json -InputObject $crashes -Depth 3 | Set-Content -LiteralPath (Join-Path $directory 'windows-events.json') -Encoding utf8
Write-Host "[t11] Windows crash events matched: $($crashes.Count)"
