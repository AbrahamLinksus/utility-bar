# Makes TabDeck start by itself when you sign in to Windows, with no console window.
#   Install:    powershell -ExecutionPolicy Bypass -File install-startup.ps1
#   Uninstall:  powershell -ExecutionPolicy Bypass -File install-startup.ps1 -Remove
param([switch]$Remove)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$link = Join-Path ([Environment]::GetFolderPath('Startup')) 'TabDeck.lnk'

if ($Remove) {
    if (Test-Path $link) { Remove-Item $link; 'Removed TabDeck from startup.' } else { 'TabDeck was not set to start with Windows.' }
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -like "*$root*server.py*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId; "Stopped running TabDeck (PID $($_.ProcessId))." }
    return
}

# A virtual environment can't be moved between folders, so create one here if needed.
$pyw = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pyw)) {
    'Setting up Python environment...'
    python -m venv (Join-Path $root '.venv')
    & (Join-Path $root '.venv\Scripts\python.exe') -m pip install -q -r (Join-Path $root 'requirements.txt')
}

$shell = New-Object -ComObject WScript.Shell
$s = $shell.CreateShortcut($link)
$s.TargetPath = $pyw
$s.Arguments = '"' + (Join-Path $root 'server.py') + '"'
$s.WorkingDirectory = $root
$s.Description = 'TabDeck server'
$s.WindowStyle = 7
$s.Save()
"TabDeck will now start when you sign in to Windows."

# Start it now too, unless something is already using the port.
$busy = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if ($busy) { "Port 8765 is already in use, so not starting a second copy now." }
else { Start-Process -FilePath $pyw -ArgumentList $s.Arguments -WorkingDirectory $root -WindowStyle Hidden; "TabDeck started in the background. Log: $root\tabdeck.log" }
