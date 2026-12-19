# Start the local server in the background and open the browser.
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
if ($Port -lt 1 -or $Port -gt 65535) { throw 'Invalid port in config.json.' }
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

# Prevent concurrent launches from starting a second server.
$mutex = New-Object System.Threading.Mutex($false, "Local\AgentLogsSearch.Start.$Port")
$acquired = $false
try {
    try { $acquired = $mutex.WaitOne(45000) }
    catch [System.Threading.AbandonedMutexException] { $acquired = $true }
    if (-not $acquired) { throw 'Startup is already in progress. Try again in a few seconds.' }

    if (Test-AgentLogsServer) {
        Write-Host "Server already running at $url"
    }
    else {
        if (Test-OccupiedPort) { throw "Port $Port is busy. Try .\scripts\start.ps1 -Port 8766." }
        $environment = if ($config.vectors.device -eq 'cuda') { '.venv-gpu' } else { '.venv' }
        $python = Join-Path $projectRoot "$environment\Scripts\python.exe"
        if (-not (Test-Path -LiteralPath $python)) { throw "Python not found at $python. Follow the setup instructions in README.md." }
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
            if ($server.HasExited) { throw "Server exited with code $($server.ExitCode). See $errorLog" }
            if ([DateTime]::UtcNow -ge $deadline) { throw "Server not responding yet (PID $($server.Id)). See $errorLog" }
            Start-Sleep -Milliseconds 250
        }
        Write-Host "Server running in the background at $url"
    }
}
finally {
    if ($acquired) { [void]$mutex.ReleaseMutex() }
    $mutex.Dispose()
}

if (-not $NoBrowser) { Start-Process -FilePath $url }
