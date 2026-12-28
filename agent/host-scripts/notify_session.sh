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
# A local session's listed name changes: its launch name ("Build2 RC RC3") or an automatic "<folder>-<code>" name
# ("srv-2f"). A send to a name no longer listed is lost (RC3 on srv: 51 notices, 2026-12-11 to 12-28). Send to the
# name the session is listed under now, from ~/.claude/sessions/<pid>.json, when exactly one live local session
# matches: its current name, its --name/--remote-control launch name, or (for "<folder>-<code>") its folder.
L=$(python3 - "$S" <<'EOF'
import glob, json, os, re, sys
s = sys.argv[1]; auto = re.fullmatch(r'(.+)-[0-9a-f]+', s); now = set()
for f in glob.glob(os.path.expanduser('~/.claude/sessions/*.json')):
    try:
        d = json.load(open(f)); os.kill(d['pid'], 0)
        a = open('/proc/%d/cmdline' % d['pid'], 'rb').read().decode(errors='replace').split('\0')
    except (OSError, ValueError, KeyError):
        continue
    names = {d.get('name')} | {a[i + 1] for i, x in enumerate(a[:-1]) if x in ('--name', '--remote-control')}
    if d.get('name') and (s in names or (auto and os.path.basename(d.get('cwd', '').rstrip('/')) == auto.group(1))):
        now.add(d['name'])
print(now.pop() if len(now) == 1 else s)
EOF
)
[ -n "$L" ] && [ "$L" != "$S" ] && S=$L
# Seconds the headless claude run may take. PROVISIONAL: settle by timing sends.
SEND_TIMEOUT_S=300
out=$(timeout "$SEND_TIMEOUT_S" claude -p "Use the SendMessage tool to send this exact text to the session named \"$S\" (run ListAgents first if the name doesn't resolve). Text:
$T
Reply with only OK or the error." --allowedTools 'SendMessage,ListAgents,ToolSearch' < /dev/null 2>&1)
printf '%s\t%s\t%s\t%s\n' "$(date '+%F %T')" "$S" "${T//$'\n'/ }" "${out//$'\n'/ }" >> "$LOG"
echo "$out" | grep -q '^OK' 
