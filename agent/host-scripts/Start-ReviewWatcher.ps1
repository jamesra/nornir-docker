<#
.SYNOPSIS
  Start the review answers watcher when a review question is open and no watcher is running.
.DESCRIPTION
  James (2026-12-01): "If nothing is open have it turn off the watcher. Restart when a question is open."
  Watch-ReviewAnswers.ps1 exits when no question is open. This script is the restart: the per-user scheduled task
  "Nornir review watcher starter" runs it every 5 minutes and at logon. It makes one HTTP request (no AI) and, when a
  question is open and the watcher's mutex (Local\NornirReviewWatcher) is free, starts the watcher in a minimized
  console. -Register creates or updates that scheduled task (per user, no admin, runs only while logged on so the
  watcher can use claude).
.PARAMETER Server
  Review service URL (default http://192.168.0.6:8097).
.PARAMETER Register
  Create or update the scheduled task instead of checking.
.EXAMPLE
  pwsh -NoProfile -File Start-ReviewWatcher.ps1 -Register
#>
[CmdletBinding()]
param(
    [string]$Server = 'http://192.168.0.6:8097',
    [switch]$Register
)
$ErrorActionPreference = 'Stop'
$taskName = 'Nornir review watcher starter'
$pwsh = (Get-Command pwsh).Source

if ($Register) {
    $action = New-ScheduledTaskAction -Execute $pwsh -Argument "-NoProfile -WindowStyle Hidden -File `"$PSCommandPath`""
    $every = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2) `
        -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($every, $logon) -Settings $settings `
        -Principal $principal -Description 'Starts Watch-ReviewAnswers.ps1 when a review question is open.' -Force | Out-Null
    Write-Host "registered '$taskName'"
    exit 0
}

$existing = $null
if ([System.Threading.Mutex]::TryOpenExisting('Local\NornirReviewWatcher', [ref]$existing)) {
    $existing.Dispose()
    exit 0   # a watcher is running
}
try {
    $open = @((Invoke-RestMethod -Uri "$Server/api/questions?status=open" -TimeoutSec 20).questions).Count
}
catch {
    exit 0   # site down: try again next run
}
if ($open -gt 0) {
    $watcher = Join-Path $PSScriptRoot 'Watch-ReviewAnswers.ps1'
    Start-Process -FilePath $pwsh -ArgumentList '-NoProfile', '-File', "`"$watcher`"" -WindowStyle Minimized
}
