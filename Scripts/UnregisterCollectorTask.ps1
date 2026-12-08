# Removes the Task Scheduler task created by RegisterCollectorTask.ps1.
param(
    [string]$TaskName = "GameChatCollectorDaemon"
)

$ErrorActionPreference = "Stop"

& (Join-Path $PSScriptRoot "StopCollector.ps1") -TaskName $TaskName
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
Write-Host "Removed task '$TaskName'"
