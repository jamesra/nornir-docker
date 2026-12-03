<#
.SYNOPSIS
  Tell Claude sessions about James's answers on the review site: one message per session per burst of answers.
.DESCRIPTION
  Every -IntervalSeconds, reads GET <Server>/api/answers?since=<cursor>. New answers wait until James has paused for
  -QuietSeconds (or the oldest has waited 10 minutes), then each question's owner session and the -Dispatcher get ONE
  message listing their answers, notes verbatim, through Notify-Session.ps1. The cursor is saved after each send
  (<NORNIR_DOCKER_USER_ROOT>\Logs\review-kit\watch-cursor.txt), so a restart resends nothing. On the first start
  without a cursor file it begins at the newest answer (old answers are not replayed).
  Runs on the host (it calls claude). It exits once no question is open and every answer has been sent (James,
  2026-12-01: "If nothing is open have it turn off the watcher. Restart when a question is open."). The per-user
  scheduled task "Nornir review watcher starter" (Start-ReviewWatcher.ps1, every 5 minutes and at logon) starts it
  again when a question is open. Only one copy runs (named mutex Local\NornirReviewWatcher).
.PARAMETER Server
  Review service URL (default http://192.168.0.6:8097).
.PARAMETER Dispatcher
  Session that tracks James's queue (default 'Dispatcher RC'). It gets every answer through
  <NORNIR_DOCKER_USER_ROOT>\Logs\review-kit\dispatcher-inbox.log (one block per burst; it reads the file each turn,
  because headless runs can't message Remote Control sessions) and relays to owners the notifier can't reach.
  Owners: a Remote Control session can only be reached by address. <NORNIR_DOCKER_USER_ROOT>\Logs\review-kit\
  owner-addresses.json maps session names to "bridge:session_..." addresses (a session's id is the one in its
  Claude-Session line); it is re-read every round. The dispatcher gets a short wake-up message at its address too,
  because it reads the inbox file only when it takes a turn.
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
$inboxFile = Join-Path $stateDir 'dispatcher-inbox.log'
$addressFile = Join-Path $stateDir 'owner-addresses.json'

function Get-Address([string]$name) {
    if (Test-Path $addressFile) {
        $map = Get-Content $addressFile -Raw | ConvertFrom-Json -AsHashtable
        if ($map.ContainsKey($name)) { return $map[$name] }
    }
    $name
}
$Host.UI.RawUI.WindowTitle = 'review answers watcher'

$createdNew = $false
$mutex = [System.Threading.Mutex]::new($true, 'Local\NornirReviewWatcher', [ref]$createdNew)
if (-not $createdNew) { Write-Host 'another watcher is running; exiting'; exit 0 }

function Get-OpenCount {
    @((Invoke-RestMethod -Uri "$Server/api/questions?status=open" -TimeoutSec 30).questions).Count
}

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
$delivered = [System.Collections.Generic.HashSet[string]]::new()  # owners already sent the current pending answers
$retryAfter = $null

function Format-Answer($a) {
    $where = "$($a.subject.volume)"
    if ($a.subject.sections) { $where += ' ' + ($a.subject.sections -join '-') }
    if ($a.subject.items) {
        # tile items name up to 200 tiles: give the other items and a count (the question itself has the list)
        $tiles = @($a.subject.items | Where-Object { $_ -match '^tile \d+$' })
        $other = @($a.subject.items | Where-Object { $_ -notmatch '^tile \d+$' })
        $where += ' ' + (($other + $(if ($tiles.Count) { "$($tiles.Count) tiles" } else { @() })) -join ', ')
    }
    $item = if ($null -ne $a.dispatcher_item) { " #$($a.dispatcher_item)" } else { '' }
    $data = ''
    if ($a.data) {
        $json = $a.data | ConvertTo-Json -Compress -Depth 10
        if ($json.Length -gt 800) {
            $json = $json.Substring(0, 800) + "... (truncated; full: review_client.py answers --since $($a.cursor - 1) --owner `"$($a.owner)`")"
        }
        $data = ' ' + $json
    }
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
        if ($pending.Count -and $readyAt -le 0 -and (-not $retryAfter -or (Get-Date) -ge $retryAfter)) {
            # Owners first. The headless notifier can't see Remote Control sessions (2026-12-01: "no session named ..."),
            # so an owner it can't reach is named in the dispatcher's message for the dispatcher to relay.
            $byOwner = @{}
            foreach ($a in $pending) {
                if ($a.owner -and $a.owner -ne $Dispatcher) {
                    if (-not $byOwner.ContainsKey($a.owner)) { $byOwner[$a.owner] = [System.Collections.Generic.List[string]]::new() }
                    $byOwner[$a.owner].Add((Format-Answer $a))
                }
            }
            $unreached = [System.Collections.Generic.List[string]]::new()
            foreach ($t in $byOwner.Keys) {
                if ($delivered.Contains($t)) { continue }
                $text = "James answered $($byOwner[$t].Count) review question(s) on $Server :`n" + ($byOwner[$t] -join "`n") +
                    "`nFull answers: GET $Server/api/answers?since=$cursor"
                & $notify -Session (Get-Address $t) -Text $text
                $ok = $LASTEXITCODE -eq 0
                Write-Host "$(Get-Date -Format s) $($byOwner[$t].Count) answer(s) to $t : $(if ($ok) { 'sent' } else { 'NOT reachable' })"
                if ($ok) { [void]$delivered.Add($t) } else { $unreached.Add($t) }
            }
            $all = $pending | ForEach-Object { Format-Answer $_ }
            $text = "James answered $($pending.Count) review question(s) on $Server :`n" + ($all -join "`n") +
                "`nFull answers: GET $Server/api/answers?since=$cursor"
            if ($unreached.Count) {
                $text += "`nNOT delivered to (the headless notifier can't reach them): $($unreached -join ', '). " +
                    "Please relay each one its answers above."
            }
            $written = $false
            try {
                Add-Content -Path $inboxFile -Value "===== $(Get-Date -Format s) for $Dispatcher`n$text`n" -Encoding utf8
                $written = $true
            }
            catch { Write-Host "$(Get-Date -Format s) could not write $inboxFile : $($_.Exception.Message)" }
            if ($written) {
                $address = Get-Address $Dispatcher
                if ($address -ne $Dispatcher) {
                    & $notify -Session $address -Text ("$($pending.Count) new review answer(s) are in $inboxFile" +
                        $(if ($unreached.Count) { "; relay needed for: $($unreached -join ', ')" } else { '' }) + '.')
                }
                Write-Host "$(Get-Date -Format s) $($pending.Count) answer(s) to $Dispatcher : written to the inbox file (relay for: $($unreached -join ', '))"
                $cursor = $fetched
                Set-Content -Path $cursorFile -Value $cursor
                $pending.Clear(); $delivered.Clear(); $firstSeen = $null; $lastSeen = $null; $retryAfter = $null
            }
            else {
                # Keep the answers and the cursor; owners already reached are not sent them again.
                $retryAfter = (Get-Date).AddMinutes(5)
                Write-Host "$(Get-Date -Format s) dispatcher inbox not written; retrying after $($retryAfter.ToString('s'))"
            }
        }
        elseif (-not $pending.Count) {
            $cursor = $fetched
        }
        if (-not $pending.Count -and (Get-OpenCount) -eq 0) {
            Set-Content -Path $cursorFile -Value $fetched
            Write-Host "$(Get-Date -Format s) no open questions and nothing to send; exiting"
            $mutex.ReleaseMutex()
            exit 0
        }
    }
    catch {
        Write-Host "$(Get-Date -Format s) $($_.Exception.Message)"
    }
    Start-Sleep -Seconds $IntervalSeconds
}
