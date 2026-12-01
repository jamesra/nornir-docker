<#
.SYNOPSIS
  Send text to a Claude session by name through a one-shot headless claude run (host side, no polling).
.DESCRIPTION
  Runs `claude -p` limited to SendMessage, ListAgents and ToolSearch, asks it to send -Text to -Session, and appends a
  line to the notify log. Exits 0 when the headless run replied OK.
  Log: $env:NORNIR_NOTIFY_LOG, else <NORNIR_DOCKER_USER_ROOT>\Logs\nornir-build\notify.log (D:\Docker by default).
.PARAMETER Session
  Name of the session to message, or its address. A Remote Control session is reachable only by its
  "bridge:session_..." address, and only with the interactive sign-in (the setup-token gets HTTP 401 there; tested
  2026-12-01), so for bridge: addresses the token is left out.
.PARAMETER Text
  The message.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position = 0)][string]$Session,
    [Parameter(Mandatory, Position = 1)][string]$Text
)
$ErrorActionPreference = 'Stop'
$root = if ($env:NORNIR_DOCKER_USER_ROOT) { $env:NORNIR_DOCKER_USER_ROOT } else { 'D:\Docker' }
$log = if ($env:NORNIR_NOTIFY_LOG) { $env:NORNIR_NOTIFY_LOG } else { Join-Path $root 'Logs\nornir-build\notify.log' }
$null = New-Item -ItemType Directory -Force -Path (Split-Path $log)

# Unattended runs use the long-lived token from `claude setup-token` (James set it as a system variable,
# 2026-12-01). Processes started before it was set don't have it, so read it from the registry.
if ($Session.StartsWith('bridge:')) {
    Remove-Item Env:CLAUDE_CODE_OAUTH_TOKEN -ErrorAction SilentlyContinue
}
elseif (-not $env:CLAUDE_CODE_OAUTH_TOKEN) {
    $env:CLAUDE_CODE_OAUTH_TOKEN = [Environment]::GetEnvironmentVariable('CLAUDE_CODE_OAUTH_TOKEN', 'User')
    if (-not $env:CLAUDE_CODE_OAUTH_TOKEN) {
        $env:CLAUDE_CODE_OAUTH_TOKEN = [Environment]::GetEnvironmentVariable('CLAUDE_CODE_OAUTH_TOKEN', 'Machine')
    }
}

$to = if ($Session.StartsWith('bridge:')) { "the address `"$Session`"" } else { "the session named `"$Session`" (run ListAgents first if the name does not resolve)" }
$prompt = "Use the SendMessage tool to send this exact text to $to. Text:`n$Text`nReply with only OK or the error."
Push-Location ([System.IO.Path]::GetTempPath())
try {
    $job = Start-Job { param($p) & claude -p $p --allowedTools 'SendMessage,ListAgents,ToolSearch' 2>&1 | Out-String } -ArgumentList $prompt
    if (-not (Wait-Job $job -Timeout 300)) { Stop-Job $job; $out = 'timeout after 300 s' }
    else { $out = (Receive-Job $job) -join ' ' }
    Remove-Job $job -Force
}
finally { Pop-Location }
$line = "{0}`t{1}`t{2}`t{3}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Session, ($Text -replace "`n", ' '), ($out -replace "`r?`n", ' ')
Add-Content -Path $log -Value $line
# claude may print notices (e.g. a sign-in expiry warning) before the reply, so look for OK on a line of its own.
if ($out -match '(?m)^\s*OK\s*$' -or $out.TrimStart().StartsWith('OK')) { exit 0 } else { exit 1 }
