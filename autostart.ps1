# Starts Desk Dock right after you sign in to Windows (Task Scheduler, no delay).
# Run with -Remove to stop it starting by itself.
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$startupBat = Join-Path ([Environment]::GetFolderPath('Startup')) 'DeskStation.bat'
try {
  if ($Remove) {
    Unregister-ScheduledTask -TaskName 'DeskStation' -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item $startupBat -ErrorAction SilentlyContinue
    exit 0
  }
  $py   = Join-Path $dir '.venv\Scripts\pythonw.exe'
  $srv  = Join-Path $dir 'server.py'
  $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
  $action    = New-ScheduledTaskAction -Execute $py -Argument ('"' + $srv + '"') -WorkingDirectory $dir
  $trigger   = New-ScheduledTaskTrigger -AtLogOn -User $user
  $settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                 -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable -Priority 4
  $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
  Register-ScheduledTask -TaskName 'DeskStation' -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Force | Out-Null
  Remove-Item $startupBat -ErrorAction SilentlyContinue   # the old, slower way
  exit 0
} catch {
  exit 1
}
