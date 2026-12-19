import json
import os
import subprocess
import sys
from pathlib import Path
from .night_schedule import window_hours,next_boundary,zone

TASK_NAME = "AgentsHistoryVector-Index"


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def schedule(config, operation="install"):
    if os.name != "nt":
        raise RuntimeError("Планировщик поддерживается только на Windows")
    root = Path(__file__).resolve().parent.parent
    owner = "AgentLogsSearch managed task: " + config["config_path"]
    log_path=root/'data/scheduled-index.log'
    start_hour,end_hour=window_hours(config)
    description = owner+f'\nОдин запуск в {start_hour:02d}:00 {zone(config)}. Импорт и векторизация до пустой очереди либо {end_hour:02d}:00; скрытый pythonw.exe. Дневные пропуски не догоняются.\nРучной запуск днём: '+str(root/'Обновить-индекс.ps1')+'\nЛог: '+str(log_path)+'\nПоследние 10 строк: старт, итог, длительности импорта/векторов, устройство, расчёт и ошибки.\nREADME: '+str(root/'README.md')
    common = f"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$taskName = {literal(TASK_NAME)}
$description = {literal(description)}
$owner = {literal(owner)}
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing -and $existing.Description.Split([char]10)[0].TrimEnd([char]13) -ne $owner) {{ throw 'Task name is already used by another task; no changes made.' }}
"""
    if operation == "install":
        executable=Path(sys.executable).with_name('pythonw.exe')
        if not executable.exists():raise RuntimeError('pythonw.exe отсутствует в выбранном окружении')
        arguments = subprocess.list2cmdline(["-m", "agent_logs", "--config", config["config_path"], "refresh", "--max-seconds", str((end_hour-start_hour)*3600),'--scheduled-log',str(log_path)])
        body = f"""
$action = New-ScheduledTaskAction -Execute {literal(executable)} -Argument {literal(arguments)} -WorkingDirectory {literal(root)}
$trigger = New-ScheduledTaskTrigger -Daily -At '{start_hour:02d}:00'
$trigger.StartBoundary = {literal(next_boundary(config))}
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes {(end_hour-start_hour)*60+5})
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Description $description -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
"""
    elif operation == "remove":
        body = "if ($existing) { Unregister-ScheduledTask -TaskName $taskName -Confirm:$false }; @{removed=$true;task=$taskName} | ConvertTo-Json -Compress; exit 0"
    elif operation == "run":
        body = "if (-not $existing) { throw 'Task does not exist' }; Start-ScheduledTask -TaskName $taskName"
    elif operation == "status":
        body = ""
    else:
        raise ValueError(operation)
    output = """
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if (-not $task) { @{installed=$false;task=$taskName} | ConvertTo-Json -Compress; exit 0 }
$info = Get-ScheduledTaskInfo -TaskName $taskName
@{installed=$true;task=$taskName;state=[string]$task.State;execute=$task.Actions.Execute;arguments=$task.Actions.Arguments;working_directory=$task.Actions.WorkingDirectory;last_result=$info.LastTaskResult;last_run=$info.LastRunTime.ToString('o');next_run=$info.NextRunTime.ToString('o')} | ConvertTo-Json -Compress
"""
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", common + body + output],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=45,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Ошибка Планировщика Windows")
    return json.loads(result.stdout.strip().lstrip("\ufeff"))
