param([Parameter(Mandatory)][string]$SourceProject, [Parameter(Mandatory)][string]$ResultProject)
$ErrorActionPreference = 'Stop'
# Application creates a separate automation-owned Origin process.
$app = New-Object -ComObject Origin.Application
try {
    if (-not $app.Load($SourceProject)) { throw 'Origin could not load the iris fixture.' }
    if (-not $app.Execute('win -a Graph1;')) { throw 'Graph1 was not available in the candidate.' }
    if ($app.GetLTVar('layer.x.from') -ne 4 -or $app.GetLTVar('layer.x.to') -ne 9) {
        throw 'Origin did not read the native axis edit from the candidate.'
    }
    if (-not $app.Save($ResultProject)) { throw 'Origin could not save the edited project.' }
} finally {
    $app.Exit()
    [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($app)
}
$cold = New-Object -ComObject Origin.Application
try {
    if (-not $cold.Load($ResultProject, $true)) { throw 'Origin could not reopen its edited OPJU.' }
    if (-not $cold.Execute('win -a Graph1;')) { throw 'Graph1 was not available after reopening.' }
    if ($cold.GetLTVar('layer.x.from') -ne 4 -or $cold.GetLTVar('layer.x.to') -ne 9) {
        throw 'Origin did not restore the edited X range.'
    }
} finally {
    $cold.Exit()
    [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($cold)
}
