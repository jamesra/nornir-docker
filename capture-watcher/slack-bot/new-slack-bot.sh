#!/usr/bin/env bash
# Create the state folder for a new Slack bot's channel server on Linux: .env, access.json, token check.
# Linux counterpart of New-SlackBot.ps1 (README "Add a bot", step 5).
#
#   new-slack-bot.sh --name nornir-captures --channel C0123456789 [--channel ...] \
#       --allow-file /srv/docker/Data/capture-watcher/authorized.json --dm-allow-file ~/.config/slack-bot/dm-allow.json \
#       [--state-root ~/.claude/channels]
#
# Asks for the bot (xoxb-) and app-level (xapp-) tokens with hidden input, checks both with Slack, then writes
#   <state-root>/<name>/.env          SLACK_BOT_TOKEN, SLACK_APP_TOKEN   (mode 600, folder 700)
#   <state-root>/<name>/access.json   each --channel delivers every message (requireMention false) from the
#                                     --allow-file users; DMs and permission-prompt approvals from --dm-allow-file only.
# The two files hold Slack user ids, kept out of this (public) repo: a JSON list ["U..."], an object whose keys are
# user ids, or {"authorized": [...]}. Tokens never appear on a command line (curl reads its auth header from stdin)
# or in output.
set -euo pipefail

name="" ; channels=() ; allow_file="" ; dm_file="" ; root="$HOME/.claude/channels"
while [ $# -gt 0 ]; do
  case "$1" in
    --name) name="$2"; shift 2 ;;
    --channel) channels+=("$2"); shift 2 ;;
    --allow-file) allow_file="$2"; shift 2 ;;
    --dm-allow-file) dm_file="$2"; shift 2 ;;
    --state-root) root="$2"; shift 2 ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ "$name" =~ ^[a-z0-9-]+$ ]] || { echo "--name must be lowercase letters, digits and dashes" >&2; exit 2; }
[ ${#channels[@]} -gt 0 ] || { echo "Give at least one --channel <C...> id" >&2; exit 2; }
for c in "${channels[@]}"; do [[ "$c" =~ ^[CG][A-Z0-9]+$ ]] || { echo "Not a channel id: $c" >&2; exit 2; }; done
for t in curl python3; do command -v "$t" >/dev/null || { echo "$t is required" >&2; exit 2; }; done
for f in "$allow_file" "$dm_file"; do
  [ -n "$f" ] && [ -r "$f" ] || { echo "--allow-file and --dm-allow-file must name readable files" >&2; exit 2; }
done

dir="$root/$name"
[ -e "$dir/.env" ] && { echo "$dir/.env already exists. Edit it by hand instead." >&2; exit 1; }

read_token() {   # $1 prompt, $2 prefix
  local t
  read -r -s -p "$1: " t; echo >&2
  t="$(printf '%s' "$t" | tr -d '[:space:]')"
  [[ "$t" == "$2"* ]] || { echo "That token does not start with $2" >&2; exit 1; }
  printf '%s' "$t"
}

slack_api() {    # $1 method, $2 token; prints the JSON reply
  printf 'header = "Authorization: Bearer %s"\n' "$2" |
    curl -sS -X POST --config - "https://slack.com/api/$1"
}

json_field() { python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get(sys.argv[1]) or "")' "$1"; }

bot="$(read_token 'Bot User OAuth Token (xoxb-...)' xoxb-)"
app="$(read_token 'App-level token (xapp-...)' xapp-)"

auth="$(slack_api auth.test "$bot")"
[ "$(printf '%s' "$auth" | json_field ok)" = "True" ] ||
  { echo "Slack auth.test failed: $(printf '%s' "$auth" | json_field error)" >&2; exit 1; }
conn="$(slack_api apps.connections.open "$app")"
[ "$(printf '%s' "$conn" | json_field ok)" = "True" ] ||
  { echo "Slack apps.connections.open failed: $(printf '%s' "$conn" | json_field error)" >&2; exit 1; }
user="$(printf '%s' "$auth" | json_field user)"
user_id="$(printf '%s' "$auth" | json_field user_id)"
echo "Tokens OK: bot $user (user ID $user_id), team $(printf '%s' "$auth" | json_field team_id)."

umask 077
mkdir -p "$dir"
chmod 700 "$dir"
printf 'SLACK_BOT_TOKEN=%s\nSLACK_APP_TOKEN=%s\n' "$bot" "$app" > "$dir/.env"
chmod 600 "$dir/.env"
unset bot app

python3 - "$dir/access.json" "$allow_file" "$dm_file" "${channels[@]}" <<'EOF'
import json, re, sys
path, allow_file, dm_file, *channels = sys.argv[1:]

def ids(f):
    d = json.load(open(f, encoding="utf-8"))
    if isinstance(d, dict):
        d = d.get("authorized", list(d.keys()))
    out = [x for x in d if isinstance(x, str) and re.fullmatch(r"[UW][A-Z0-9]+", x)]
    if not out:
        sys.exit(f"No Slack user ids in {f}")
    return out

access = {
    "dmPolicy": "allowlist",
    "allowFrom": ids(dm_file),
    "channels": {c: {"requireMention": False, "allowFrom": ids(allow_file)} for c in channels},
    "ackReaction": "eyes",
}
with open(path, "w", encoding="utf-8") as f:
    json.dump(access, f, indent=2)
    f.write("\n")
EOF
chmod 600 "$dir/access.json"

echo "Wrote $dir/.env and $dir/access.json."
echo
echo "Still to do:"
echo "  1. Invite the bot to its channel(s) in Slack (/invite @$user)."
echo "  2. Install the channel server (install-channel-server.sh) and start the session (start-slack-session.sh)."
echo "  3. Registry ACK in the #ai ONBOARDING thread: Bot user ID: $user_id"
