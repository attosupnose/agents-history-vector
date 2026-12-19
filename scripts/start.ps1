# Запускает локальный сервер в фоне и открывает интерфейс в браузере.
[CmdletBinding()]
param(
    [ValidateRange(0, 65535)]
    [int]$Port = 0,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$configPath = Join-Path $projectRoot 'config.json'
$config = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($Port -eq 0) {
    $Port = if ($config.port) { [int]$config.port } else { 8765 }
}
if ($Port -lt 1 -or $Port -gt 65535) { throw 'В config.json указан некорректный порт.' }
$url = "http://127.0.0.1:$Port"

function Test-AgentLogsServer {
    try {
        $info = Invoke-RestMethod -Uri "$url/api/help" -TimeoutSec 2
        if ($info.description -notlike 'Local agent-log search.*') { return $false }
        $project = Invoke-RestMethod -Uri "$url/api/project" -TimeoutSec 2
        return ($project.path -eq $projectRoot)
    }
    catch { return $false }
}

function Test-OccupiedPort {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $connecting = $client.ConnectAsync('127.0.0.1', $Port)
        return ($connecting.Wait(1000) -and $client.Connected)
    }
    catch { return $false }
    finally { $client.Dispose() }
}

# Повторное нажатие во время старта не должно создавать второй сервер.
$mutex = New-Object System.Threading.Mutex($false, "Local\AgentLogsSearch.Start.$Port")
$acquired = $false
try {
    try { $acquired = $mutex.WaitOne(45000) }
    catch [System.Threading.AbandonedMutexException] { $acquired = $true }
    if (-not $acquired) { throw 'Предыдущий запуск ещё выполняется. Повтори через несколько секунд.' }

    if (Test-AgentLogsServer) {
        Write-Host "Сервер уже работает: $url"
    }
    else {
        if (Test-OccupiedPort) { throw "Порт $Port занят другим приложением. Используй .\scripts\start.ps1 -Port 8766." }
        $environment = if ($config.vectors.device -eq 'cuda') { '.venv-gpu' } else { '.venv' }
        $python = Join-Path $projectRoot "$environment\Scripts\python.exe"
        if (-not (Test-Path -LiteralPath $python)) { throw "Не найден Python: $python. Настрой окружение по README.md." }
        $logFolder = Join-Path $projectRoot 'data'
        [void](New-Item -ItemType Directory -Path $logFolder -Force)
        $outputLog = Join-Path $logFolder "server-start-$Port.out.log"
        $errorLog = Join-Path $logFolder "server-start-$Port.err.log"
        $server = Start-Process -FilePath $python -WorkingDirectory $projectRoot `
            -ArgumentList @('-m', 'scripts.agents_hub', '--config', ('"' + $configPath + '"'), 'serve', '--port', $Port) `
            -WindowStyle Hidden -RedirectStandardOutput $outputLog -RedirectStandardError $errorLog -PassThru
        $deadline = [DateTime]::UtcNow.AddSeconds(45)
        while (-not (Test-AgentLogsServer)) {
            $server.Refresh()
            if ($server.HasExited) { throw "Сервер завершился с кодом $($server.ExitCode). Подробности: $errorLog" }
            if ([DateTime]::UtcNow -ge $deadline) { throw "Сервер ещё не ответил (PID $($server.Id)). Подробности: $errorLog" }
            Start-Sleep -Milliseconds 250
        }
        Write-Host "Сервер запущен в фоне: $url"
    }
}
finally {
    if ($acquired) { [void]$mutex.ReleaseMutex() }
    $mutex.Dispose()
}

if (-not $NoBrowser) { Start-Process -FilePath $url }
