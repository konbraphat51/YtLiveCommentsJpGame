# Registers a Windows Task Scheduler task that starts `uv run collector daemon` at logon, from this repository.
param(
    [string]$TaskName = "GameChatCollectorDaemon",
    [string]$RepositoryPath = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path,
    [string]$DaemonArguments = ""
)

$ErrorActionPreference = "Stop"

$uv = (Get-Command uv).Source
$argument = "run collector daemon $DaemonArguments".Trim()
$action = New-ScheduledTaskAction -Execute $uv -Argument $argument -WorkingDirectory $RepositoryPath
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
# Run on battery, restart after a crash, never stop for running too long
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description "Collects YouTube game-stream chat (collector daemon)" -Force | Out-Null
Write-Host "Registered task '$TaskName': $uv $argument (working directory: $RepositoryPath)"
Write-Host "Start it now with: Start-ScheduledTask -TaskName $TaskName"
