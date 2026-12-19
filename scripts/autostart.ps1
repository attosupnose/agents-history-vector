# Start the web server when the current user signs in to Windows.
[CmdletBinding()]
param([ValidateSet('status','install','remove')][string]$Action='status')
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$name = 'AgentsHistoryVector-Web'
$owner = "Agents History Vector | $projectRoot"
$task = Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue
if ($task -and $task.Description -ne $owner) { throw 'Another installation owns this task name.' }
if ($Action -eq 'remove') {
    if ($task) { Unregister-ScheduledTask -InputObject $task -Confirm:$false }
    return
}
if ($Action -eq 'install') {
    $script = Join-Path $PSScriptRoot 'start.ps1'
    if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'config.json'))) { throw 'Run install.ps1 first.' }
    $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $argsText = '-NoProfile -NonInteractive -WindowStyle Hidden -File "' + $script + '" -NoBrowser'
    $job = New-ScheduledTaskAction -Execute 'powershell.exe' -WorkingDirectory $projectRoot -Argument $argsText
    $task = Register-ScheduledTask -TaskName $name -TaskPath '\' -Action $job -Trigger $trigger -Principal $principal -Description $owner -Force
}
if ($task) { $task | Select-Object TaskName,State,Description }
else { Write-Host 'Web startup is not installed.' }
