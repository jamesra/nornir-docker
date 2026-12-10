#!/usr/bin/env bash
# Create the state folder for a new Slack bot's channel server on Linux: .env, access.json, token check.
# Linux counterpart of New-SlackBot.ps1 (README "Add a bot", step 5).
#
#   new-slack-bot.sh --name nornir-captures --channel C0123456789 [--channel ...] \
#       --allow-file /srv/docker/Data/capture-watcher/authorized.json --dm-allow-file ~/.config/slack-bot/dm-allow.json \
#       [--state-root ~/.claude/channels]
#
# Asks for the bot (xoxb-) and app-level (xapp-) tokens with hidden input, checks both with Slack, then writes the
# two files below. If .env already exists it is kept (no tokens asked) and only access.json is (re)written:
#   <state-root>/<name>/.env          SLACK_BOT_TOKEN, SLACK_APP_TOKEN   (mode 600, folder 700)
#   <state-root>/<name>/access.json   each --channel delivers every message (requireMention false) from the
#                                     --allow-file users; DMs from those channels' members (dmChannelMembers) and
#                                     from --dm-allow-file; permission-prompt approvals from --dm-allow-file only.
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
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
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

read_token() {   # $1 label, $2 prefix
  local t
  printf '\e[?2004l' >&2   # bracketed paste off, so a paste arrives without ESC[200~ ... ESC[201~
  read -r -s -p "$1 ($2...): " t; echo >&2
  t="${t//$'\e[200~'/}"; t="${t//$'\e[201~'/}"
  t="$(printf '%s' "$t" | LC_ALL=C tr -cd '[:graph:]')"   # drop whitespace and any other non-printable byte
  [ -n "$t" ] || { echo "$1: nothing was read." >&2; exit 1; }
  [[ "$t" == "$2"* ]] ||
    { echo "$1: the value read (${#t} characters) does not start with $2. Copy the token again from the Slack app page." >&2; exit 1; }
  printf '%s' "$t"
}

slack_api() {    # $1 method, $2 token; prints the JSON reply
  printf 'header = "Authorization: Bearer %s"\n' "$2" |
    curl -sS -X POST --config - "https://slack.com/api/$1"
}

json_field() { python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get(sys.argv[1]) or "")' "$1"; }

check() {        # $1 method, $2 token, $3 label; prints the JSON reply
  local r
  r="$(slack_api "$1" "$2")"
  [ "$(printf '%s' "$r" | json_field ok)" = "True" ] ||
    { echo "$3: Slack $1 failed: $(printf '%s' "$r" | json_field error)" >&2; exit 1; }
  printf '%s' "$r"
}

umask 077
if [ -e "$dir/.env" ]; then
  # Keep the existing tokens; only (re)write access.json. Rotate tokens by editing .env by hand.
  echo "$dir/.env exists: keeping it (no tokens asked). Writing access.json only."
  bot="$(sed -n 's/^SLACK_BOT_TOKEN=//p' "$dir/.env")"
  auth="$(check auth.test "$bot" 'Bot token in .env')"
else
  bot="$(read_token 'Bot User OAuth Token' xoxb-)"
  app="$(read_token 'App-level token' xapp-)"
  auth="$(check auth.test "$bot" 'Bot token')"
  check apps.connections.open "$app" 'App-level token' >/dev/null
  mkdir -p "$dir"
  chmod 700 "$dir"
  printf 'SLACK_BOT_TOKEN=%s\nSLACK_APP_TOKEN=%s\n' "$bot" "$app" > "$dir/.env"
  chmod 600 "$dir/.env"
fi
unset bot app
user="$(printf '%s' "$auth" | json_field user)"
user_id="$(printf '%s' "$auth" | json_field user_id)"
echo "Tokens OK: bot $user (user ID $user_id), team $(printf '%s' "$auth" | json_field team_id)."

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
    "dmChannelMembers": channels,
    "channels": {c: {"requireMention": False, "allowFrom": ids(allow_file)} for c in channels},
    "ackReaction": "eyes",
}
with open(path, "w", encoding="utf-8") as f:
    json.dump(access, f, indent=2)
    f.write("\n")
EOF
chmod 600 "$dir/access.json"

echo "Wrote $dir/access.json (.env: $dir/.env)."
echo
echo "Still to do:"
echo "  1. Invite the bot to its channel(s) in Slack (/invite @$user)."
echo "  2. Install the channel server (install-channel-server.sh) and start the session (start-slack-session.sh)."
echo "  3. Registry ACK in the #ai ONBOARDING thread: Bot user ID: $user_id"
