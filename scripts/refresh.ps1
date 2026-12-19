# Run a manual refresh outside the scheduled time window.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$exitCode = 0
Push-Location -LiteralPath $projectRoot
try {
    $config = Get-Content -LiteralPath (Join-Path $projectRoot 'config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $folder = if ($config.vectors.device -eq 'cuda') { '.venv-gpu' } else { '.venv' }
    $python = Join-Path $projectRoot ($folder + '\Scripts\python.exe')
    if (-not (Test-Path -LiteralPath $python)) { throw "Python not found at $python. Follow the setup instructions in README.md." }
    Write-Host 'Manual import and vector indexing. The schedule does not apply.' -ForegroundColor Cyan
    Write-Host ('Device: ' + $config.vectors.device + '. Time limit per refresh: 240 seconds.')
    Write-Host ('Log: ' + (Join-Path $projectRoot 'data\manual-refresh.log'))
    & $python -m scripts --log-file data\manual-refresh.log refresh --text --max-seconds 240
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) { Write-Host ('Refresh failed with exit code ' + $exitCode) -ForegroundColor Red }
    else { Write-Host 'Refresh complete.' -ForegroundColor Green }
}
catch {
    $exitCode = 1
    Write-Host $_.Exception.Message -ForegroundColor Red
}
finally {
    Pop-Location
    if ([Environment]::UserInteractive -and $Host.Name -eq 'ConsoleHost' -and -not [Console]::IsInputRedirected) {
        [void](Read-Host 'Press Enter to close this window')
    }
}
exit $exitCode
