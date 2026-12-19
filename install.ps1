# Install into an isolated environment. Indexing and startup are separate options.
[CmdletBinding()]
param([switch]$NoStart)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $python = '.\.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        python -m venv .venv
        if ($LASTEXITCODE) { throw 'Could not create the Python environment.' }
    }
    & $python -m pip install -r scripts\requirements.txt
    if ($LASTEXITCODE) { throw 'Could not install dependencies.' }
    if (-not (Test-Path -LiteralPath config.json)) {
        Copy-Item -LiteralPath scripts\config.example.json -Destination config.json
    }
    Write-Host 'Review the sources in config.json, then select Sync and Start sync.'
    if (-not $NoStart) { & .\scripts\start.ps1 }
} finally { Pop-Location }
