# Restarts the collector daemon: waits for a graceful exit, force-stops whatever hangs (for example after a VPN change), then starts the Task Scheduler task again.
param(
    [string]$TaskName = "GameChatCollectorDaemon",
    [int]$GraceSeconds = 120
)

function Get-DaemonProcess {
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "collector(\.exe)?`"? daemon" }
}

# the tray has already asked the daemon to stop after the current video, so give it time to exit cleanly
$deadline = (Get-Date).AddSeconds($GraceSeconds)
while ((Get-DaemonProcess) -and (Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
}

# a stage stuck on a dead connection never finishes, so end the rest by force
& (Join-Path $PSScriptRoot "StopCollector.ps1") -TaskName $TaskName

$taskDeadline = (Get-Date).AddSeconds(30)
while ((Get-ScheduledTask -TaskName $TaskName).State -eq "Running" -and (Get-Date) -lt $taskDeadline) {
    Start-Sleep -Seconds 1
}
Start-ScheduledTask -TaskName $TaskName
