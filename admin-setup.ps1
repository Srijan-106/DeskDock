# Run once (as administrator) by setup.bat: lets the phone reach the laptop, and starts the station at sign-in.
param([int]$Auto = 0)
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$port = 8765
$https = 0
$cf = Join-Path $dir 'config.json'; if (-not (Test-Path $cf)) { $cf = Join-Path $dir 'config.example.json' }
try { $cfg = Get-Content $cf -Raw | ConvertFrom-Json; if ($cfg.port) { $port = [int]$cfg.port }; if ($cfg.https_port) { $https = [int]$cfg.https_port } } catch {}
if ($https -eq 0) { $https = $port + 1 }
# the station itself only answers devices on your own network (home Wi-Fi, the laptop's hotspot)
netsh advfirewall firewall delete rule name=DeskStation | Out-Null
netsh advfirewall firewall add rule name=DeskStation dir=in action=allow protocol=TCP localport="$port,$https" profile=any | Out-Null
if ($Auto -eq 1) { & (Join-Path $dir 'autostart.ps1') }
