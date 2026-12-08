# Removes the Task Scheduler task created by RegisterCollectorTask.ps1.
param(
    [string]$TaskName = "GameChatCollectorDaemon"
)

$ErrorActionPreference = "Stop"

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
Write-Host "Removed task '$TaskName'"
