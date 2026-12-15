#!/usr/bin/env bash
# Start (or resume) a Claude Code bot session with its own Slack channel server. Run it as the command of a tmux
# window (the srv launcher's SESSIONS entry); when claude exits, so does this script.
#
#   start-slack-session.sh --bot nornir-captures --dir ~/sessions/captures-bot --session-id <uuid> \
#       --rc-name "Nornir Captures" [--state-root ~/.claude/channels] \
#       [--server ~/.local/share/slack-channel/claude-code-slack-channel/server.ts] [--auto-accept] [-- <extra claude args>]
#
# - Writes <state-root>/<bot>/mcp.json (this session alone loads the server: one Slack app per session, or Slack
#   splits the app's events between connections) and passes
#   --name <rc-name> --mcp-config <it> --dangerously-load-development-channels server:<bot> --remote-control <rc-name>.
# - The first start creates the session with --session-id; later starts --resume it (same id, same history).
# - Claude Code shows "WARNING: Loading development channels" on every start. With --auto-accept (only with James's
#   approval) a background watcher presses Enter once that dialog's text is on this tmux pane; without it, answer
#   it in the pane.
set -euo pipefail

bot="" ; dir="" ; sid="" ; rc="" ; root="$HOME/.claude/channels"
server="$HOME/.local/share/slack-channel/claude-code-slack-channel/server.ts"
bun="$HOME/.bun/bin/bun" ; auto=0 ; extra=()
while [ $# -gt 0 ]; do
  case "$1" in
    --bot) bot="$2"; shift 2 ;;
    --dir) dir="$2"; shift 2 ;;
    --session-id) sid="$2"; shift 2 ;;
    --rc-name) rc="$2"; shift 2 ;;
    --state-root) root="$2"; shift 2 ;;
    --server) server="$2"; shift 2 ;;
    --auto-accept) auto=1; shift ;;
    --) shift; extra=("$@"); break ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done
[ -n "$bot" ] && [ -n "$dir" ] && [ -n "$sid" ] && [ -n "$rc" ] || { echo "--bot, --dir, --session-id and --rc-name are required" >&2; exit 2; }

state="$root/$bot"
grep -q '^SLACK_APP_TOKEN=xapp-' "$state/.env" 2>/dev/null || { echo "$state/.env has no SLACK_APP_TOKEN; run new-slack-bot.sh first" >&2; exit 1; }
[ -f "$server" ] && [ -x "$bun" ] || { echo "Channel server not installed; run install-channel-server.sh" >&2; exit 1; }
mkdir -p "$dir"

python3 - "$state/mcp.json" "$bot" "$bun" "$server" "$state" <<'EOF'
import json, sys
path, bot, bun, server, state = sys.argv[1:]
with open(path, "w", encoding="utf-8") as f:
    json.dump({"mcpServers": {bot: {"command": bun, "args": [server, "--no-audit-signing"], "env": {"SLACK_STATE_DIR": state, "SLACK_AUDIT_LOG": state + "/audit.log"}}}}, f, indent=2)
    f.write("\n")
EOF

# Claude Code keeps a session at ~/.claude/projects/<dir with every non-alphanumeric as '-'>/<id>.jsonl
proj="$(printf '%s' "$(cd "$dir" && pwd)" | sed 's/[^A-Za-z0-9]/-/g')"
if [ -f "$HOME/.claude/projects/$proj/$sid.jsonl" ]; then session=(--resume "$sid"); else session=(--session-id "$sid"); fi

if [ "$auto" = 1 ] && [ -n "${TMUX_PANE:-}" ]; then
  (
    for _ in $(seq 1 90); do
      sleep 2
      if tmux capture-pane -p -t "$TMUX_PANE" 2>/dev/null | grep -q 'Loading development channels'; then
        sleep 1
        tmux send-keys -t "$TMUX_PANE" Enter
        echo "$(date '+%F %T') accepted the development-channels dialog for $bot" >> "$state/launch.log"
        exit 0
      fi
    done
    echo "$(date '+%F %T') development-channels dialog not seen within 180 s for $bot" >> "$state/launch.log"
  ) &
fi

cd "$dir"
echo "$(date '+%F %T') starting $bot: claude ${session[*]} (channel server:$bot, rc '$rc')" >> "$state/launch.log"
# --name gives the session the same display name locally (what SendMessage/ListAgents on this host match) as
# --remote-control does on claude.ai; without it the local name is derived from the folder (e.g. captures-bot-ac).
exec claude "${session[@]}" --name "$rc" --mcp-config "$state/mcp.json" \
  --dangerously-load-development-channels "server:$bot" --remote-control "$rc" "${extra[@]}"
