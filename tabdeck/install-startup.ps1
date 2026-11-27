# Keeps TabDeck running: a "TabDeck" scheduled task starts it at sign-in, checks every
# 5 minutes that it's still alive, and a supervisor (run.pyw) restarts the server within
# 5 seconds if it ever stops. Runs on battery, no time limit, never two copies.
#
#   Install:    powershell -ExecutionPolicy Bypass -File install-startup.ps1
#   Uninstall:  powershell -ExecutionPolicy Bypass -File install-startup.ps1 -Remove
param([switch]$Remove)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$taskName = 'TabDeck'
$oldLink = Join-Path ([Environment]::GetFolderPath('Startup')) 'TabDeck.lnk'

function Stop-TabDeck {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.CommandLine -like "*$root*run.pyw*" -or $_.CommandLine -like "*$root*server.py*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; "Stopped TabDeck process $($_.ProcessId)." }
}

# The old Startup-folder shortcut is replaced by the scheduled task.
if (Test-Path $oldLink) { Remove-Item $oldLink; 'Removed the old Startup-folder shortcut.' }

if ($Remove) {
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        'Removed the TabDeck scheduled task.'
    }
    Stop-TabDeck
    return
}

# A virtual environment can't be moved between folders, so create one here if needed.
$pyw = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pyw)) {
    'Setting up Python environment...'
    python -m venv (Join-Path $root '.venv')
    & (Join-Path $root '.venv\Scripts\python.exe') -m pip install -q -r (Join-Path $root 'requirements.txt')
}

$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $pyw -Argument ('"' + (Join-Path $root 'run.pyw') + '"') -WorkingDirectory $root
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $user
$every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $atLogon, $every5 -Settings $settings `
    -Principal $principal -Description 'Keeps the TabDeck tablet server running.' -Force | Out-Null
'Registered the TabDeck scheduled task (starts at sign-in, checks every 5 minutes).'

# Hand over from any copy started some other way, then start under the task.
Stop-TabDeck
Start-Sleep -Seconds 1
Start-ScheduledTask -TaskName $taskName
"TabDeck started. Log: $root\tabdeck.log"
