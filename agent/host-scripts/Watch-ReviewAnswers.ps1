<#
.SYNOPSIS
  Tell Claude sessions about James's answers on the review site: one message per session per burst of answers.
.DESCRIPTION
  Every -IntervalSeconds, reads GET <Server>/api/answers?since=<cursor>. New answers wait until James has paused for
  -QuietSeconds (or the oldest has waited 10 minutes), then each question's owner session and the -Dispatcher get ONE
  message listing their answers, notes verbatim, through Notify-Session.ps1. The cursor is saved after each send
  (<NORNIR_DOCKER_USER_ROOT>\Logs\review-kit\watch-cursor.txt), so a restart resends nothing. On the first start
  without a cursor file it begins at the newest answer (old answers are not replayed).
  Runs on the host (it calls claude); start it in its own console and re-start it after a reboot.
.PARAMETER Server
  Review service URL (default http://192.168.0.6:8097).
.PARAMETER Dispatcher
  Session that tracks James's queue; it gets every answer (default 'Dispatcher RC').
.EXAMPLE
  Start-Process pwsh -ArgumentList '-NoProfile','-File','D:\src\git\nornir\nornir-docker\agent\host-scripts\Watch-ReviewAnswers.ps1'
#>
[CmdletBinding()]
param(
    [string]$Server = 'http://192.168.0.6:8097',
    [string]$Dispatcher = 'Dispatcher RC',
    [int]$IntervalSeconds = 60,
    [int]$QuietSeconds = 120
)
$ErrorActionPreference = 'Stop'
$notify = Join-Path $PSScriptRoot 'Notify-Session.ps1'
$root = if ($env:NORNIR_DOCKER_USER_ROOT) { $env:NORNIR_DOCKER_USER_ROOT } else { 'D:\Docker' }
$stateDir = Join-Path $root 'Logs\review-kit'
$null = New-Item -ItemType Directory -Force -Path $stateDir
$cursorFile = Join-Path $stateDir 'watch-cursor.txt'
$Host.UI.RawUI.WindowTitle = 'review answers watcher'

function Get-Answers([int]$since) {
    Invoke-RestMethod -Uri "$Server/api/answers?since=$since&limit=1000" -TimeoutSec 30
}

if (Test-Path $cursorFile) { $cursor = [int](Get-Content $cursorFile -Raw) }
else {
    $cursor = 0
    do { $r = Get-Answers $cursor; $cursor = [int]$r.cursor } while ($r.answers.Count -ge 1000)
    Set-Content -Path $cursorFile -Value $cursor
}
Write-Host "watching $Server/api/answers from cursor $cursor"
$fetched = $cursor  # read up to here; $cursor (saved) moves only when the messages are sent
$pending = [System.Collections.Generic.List[object]]::new()
$firstSeen = $null
$lastSeen = $null

function Format-Answer($a) {
    $where = "$($a.subject.volume)"
    if ($a.subject.sections) { $where += ' ' + ($a.subject.sections -join '-') }
    if ($a.subject.items) { $where += ' ' + ($a.subject.items -join ', ') }
    $item = if ($null -ne $a.dispatcher_item) { " #$($a.dispatcher_item)" } else { '' }
    $data = if ($a.data) { ' ' + ($a.data | ConvertTo-Json -Compress -Depth 10) } else { '' }
    $note = if ($a.note) { "`n  note (verbatim): $($a.note)" } else { '' }
    "- $($a.id)$item [$where] `"$($a.prompt)`": $($a.answer)$data ($($a.status), owner $($a.owner), batch $($a.batch))$note"
}

while ($true) {
    try {
        $r = Get-Answers $fetched
        $fetched = [int]$r.cursor
        if ($r.answers.Count) {
            $now = Get-Date
            if (-not $firstSeen) { $firstSeen = $now }
            $lastSeen = $now
            $pending.AddRange([object[]]$r.answers)
        }
        $readyAt = if ($lastSeen) { [Math]::Min(($lastSeen.AddSeconds($QuietSeconds) - (Get-Date)).TotalSeconds, ($firstSeen.AddMinutes(10) - (Get-Date)).TotalSeconds) } else { 1 }
        if ($pending.Count -and $readyAt -le 0) {
            $byTarget = @{}
            foreach ($a in $pending) {
                foreach ($t in @($Dispatcher, $a.owner) | Where-Object { $_ } | Select-Object -Unique) {
                    if (-not $byTarget.ContainsKey($t)) { $byTarget[$t] = [System.Collections.Generic.List[string]]::new() }
                    $byTarget[$t].Add((Format-Answer $a))
                }
            }
            foreach ($t in $byTarget.Keys) {
                $text = "James answered $($byTarget[$t].Count) review question(s) on $Server :`n" + ($byTarget[$t] -join "`n") +
                    "`nFull answers: GET $Server/api/answers?since=$cursor"
                & $notify -Session $t -Text $text
                Write-Host "$(Get-Date -Format s) sent $($byTarget[$t].Count) answer(s) to $t (exit $LASTEXITCODE)"
            }
            $cursor = $fetched
            Set-Content -Path $cursorFile -Value $cursor
            $pending.Clear(); $firstSeen = $null; $lastSeen = $null
        }
        elseif (-not $pending.Count) {
            $cursor = $fetched
        }
    }
    catch {
        Write-Host "$(Get-Date -Format s) $($_.Exception.Message)"
    }
    Start-Sleep -Seconds $IntervalSeconds
}
