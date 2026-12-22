#!/bin/bash
# usage: notify_session.sh "<session name>" "<text>"
# Sends <text> to a Claude session by name via a one-shot headless claude run (host side, no polling).
# Logs to $NORNIR_NOTIFY_LOG, else $NORNIR_DOCKER_USER_ROOT (default /srv/docker)/Logs/nornir-build/notify.log.
# Exit 0 when the headless run replied OK.
S=$1; T=$2; LOG=${NORNIR_NOTIFY_LOG:-${NORNIR_DOCKER_USER_ROOT:-/srv/docker}/Logs/nornir-build/notify.log}
mkdir -p "$(dirname "$LOG")"
[ -n "$S" ] && [ -n "$T" ] || { echo "usage: $0 <session> <text>" >&2; exit 2; }
cd /tmp || exit 1
# tmux sessions started after a reboot lack ~/.local/bin (where claude lives): every notice failed with
# "timeout: failed to execute process" and no watcher alert arrived for hours (srv, 2026-11-21).
export PATH="$PATH:$HOME/.local/bin"
# Seconds the headless claude run may take. PROVISIONAL: settle by timing sends.
SEND_TIMEOUT_S=300
out=$(timeout "$SEND_TIMEOUT_S" claude -p "Use the SendMessage tool to send this exact text to the session named \"$S\" (run ListAgents first if the name doesn't resolve). Text:
$T
Reply with only OK or the error." --allowedTools 'SendMessage,ListAgents,ToolSearch' 2>&1)
printf '%s\t%s\t%s\t%s\n' "$(date '+%F %T')" "$S" "${T//$'\n'/ }" "${out//$'\n'/ }" >> "$LOG"
echo "$out" | grep -q '^OK' 
