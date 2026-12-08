# Stops the collector daemon started by the Task Scheduler task, including the Python processes that Stop-ScheduledTask leaves behind.
param(
    [string]$TaskName = "GameChatCollectorDaemon"
)

Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$daemons = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "collector(\.exe)?`"? daemon" }
foreach ($process in $daemons) {
    Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
}
Write-Host "Stopped $($daemons.Count) collector daemon process(es). Prefer the tray icon's Stop item, which finishes the current stage first."
