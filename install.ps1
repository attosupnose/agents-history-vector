# Установка в отдельное окружение. Индексация и автозапуск включаются отдельно.
[CmdletBinding()]
param([switch]$NoStart)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $python = '.\.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        python -m venv .venv
        if ($LASTEXITCODE) { throw 'Не удалось создать окружение Python.' }
    }
    & $python -m pip install -r scripts\requirements.txt
    if ($LASTEXITCODE) { throw 'Не удалось установить зависимости.' }
    if (-not (Test-Path -LiteralPath config.json)) {
        Copy-Item -LiteralPath scripts\config.example.json -Destination config.json
    }
    Write-Host 'Проверьте источники в config.json и запустите индексацию на вкладке синхронизации.'
    if (-not $NoStart) { & .\scripts\start.ps1 }
} finally { Pop-Location }
