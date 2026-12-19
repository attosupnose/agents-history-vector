# Ручное обновление без параметров: видимая консоль, обход ночного расписания.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$exitCode = 0
Push-Location -LiteralPath $projectRoot
try {
    $config = Get-Content -LiteralPath (Join-Path $projectRoot 'config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $folder = if ($config.vectors.device -eq 'cuda') { '.venv-gpu' } else { '.venv' }
    $python = Join-Path $projectRoot ($folder + '\Scripts\python.exe')
    if (-not (Test-Path -LiteralPath $python)) { throw "Не найден Python: $python. Настрой окружение по README.md." }
    Write-Host 'Ручной импорт и векторизация. Ночное ограничение не применяется.' -ForegroundColor Cyan
    Write-Host ('Устройство: ' + $config.vectors.device + '. Лимит одного обновления: 240 секунд.')
    Write-Host ('Журнал: ' + (Join-Path $projectRoot 'data\manual-refresh.log'))
    & $python -m scripts --log-file data\manual-refresh.log refresh --text --max-seconds 240
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) { Write-Host ('Ошибка обновления, код ' + $exitCode) -ForegroundColor Red }
    else { Write-Host 'Обновление завершено.' -ForegroundColor Green }
}
catch {
    $exitCode = 1
    Write-Host $_.Exception.Message -ForegroundColor Red
}
finally {
    Pop-Location
    if ([Environment]::UserInteractive -and $Host.Name -eq 'ConsoleHost' -and -not [Console]::IsInputRedirected) {
        [void](Read-Host 'Нажми Enter, чтобы закрыть окно')
    }
}
exit $exitCode
