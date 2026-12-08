# Registers a Windows Task Scheduler task that starts `uv run collector daemon` at logon, from this repository, without a console window (uvw); a tray icon shows its state.
param(
    [string]$TaskName = "GameChatCollectorDaemon",
    [string]$RepositoryPath = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path,
    [string]$DaemonArguments = ""
)

$ErrorActionPreference = "Stop"

# uvw is uv without a console window; the daemon's tray icon is the visible sign that it runs
$uvDirectory = Split-Path (Get-Command uv).Source
$uv = Join-Path $uvDirectory "uvw.exe"
if (-not (Test-Path $uv)) { $uv = Join-Path $uvDirectory "uv.exe" }
$argument = "run collector daemon $DaemonArguments".Trim()
$action = New-ScheduledTaskAction -Execute $uv -Argument $argument -WorkingDirectory $RepositoryPath
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
# Run on battery, restart after a crash, never stop for running too long
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description "Collects YouTube game-stream chat (collector daemon)" -Force | Out-Null
Write-Host "Registered task '$TaskName': $uv $argument (working directory: $RepositoryPath)"
Write-Host "Start it now with: Start-ScheduledTask -TaskName $TaskName (stop it from the tray icon or with Scripts/StopCollector.ps1)"
