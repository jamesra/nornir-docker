# capture-watcher Slack bot ("Nornir Captures")

A Claude Code session on srv that holds the Nornir Captures Slack app through
[claude-code-slack-channel](https://github.com/jeremylongshore/claude-code-slack-channel) (Socket Mode). The watcher's
events are forwarded into it; it posts them to Slack and turns channel members' answers into
`capture-watcher answer` calls. Same wiring as the Viking Server and Viking Client Slack bots (master setup and
patches: `D:\src\git\slack-channels` on James's workstation; `claude-code-slack-channel.patch` here is a copy of its
`vendor-local.patch`).

| File | Purpose |
|---|---|
| `install-channel-server.sh` | bun (pinned) under `~/.bun`, upstream server at the pinned commit + the patch, runtime deps. No sudo. |
| `new-slack-bot.sh` | Asks for the two tokens (hidden), checks them with Slack, writes `~/.claude/channels/<bot>/.env` and `access.json`. |
| `start-slack-session.sh` | The tmux window's command: writes the bot's `mcp.json` and starts/resumes claude with the channel. |
| `CLAUDE.md` | The bot session's instructions; copied into the session folder. |
| `claude-code-slack-channel.patch` | Local patch to the upstream server (`"*"` channel and bot fallbacks). |

No tokens or Slack user ids live in this repo. Anyone in the captures channel may answer: `access.json` marks the
channel `membersOnly` (local patch 4), so the server delivers its messages and clicks only from current members,
checked live. The only id list is a local
`~/.config/slack-bot/dm-allow.json` (who may approve the bot's permission prompts, and DM it: James). Members of the
captures channel may also DM the bot: `access.json` lists the channel in `dmChannelMembers` (local patch 3; checked
live with `conversations.members`), which admits DMs only, never approvals.

## Setup on srv (user jamesan)

1. **Slack app** (James): create it from the slack-channels `slack-app-manifest.json` (app "Nornir Captures", bot
   "nornir-captures"), install it, make an app-level token with `connections:write`, invite the bot to the captures
   channel. Its bot scopes must include `users:read` and `usergroups:read` (names in events, `lookup_users`; never
   `users:read.email`) and `channels:read` /
   `groups:read` (membership checks).
2. `bash install-channel-server.sh`
3. `mkdir -p ~/.config/slack-bot && printf '["<James user id>"]\n' > ~/.config/slack-bot/dm-allow.json` (mode 600)
4. James runs:
   `bash new-slack-bot.sh --name nornir-captures --channel <captures channel id> --dm-allow-file ~/.config/slack-bot/dm-allow.json`
5. Session folder: `mkdir -p ~/sessions/captures-bot`, copy `CLAUDE.md` there, and write `~/sessions/captures-bot/bot.env`:
   `CAPTURES_CHANNEL=<channel id>`, `CAPTURE_STATE=/srv/docker/Data/capture-watcher`, `ANSWER_CMD=/srv/src/nornir/nornir-docker/capture-watcher/deploy/host/capture-watcher-answer.sh`
   (Build2: Host's wrapper; works while the capture-watcher container runs). Build2: Host sets
   `CAPTURE_WATCHER_BOT_SESSION="Nornir Captures"` so watcher events reach this session.
6. Launcher (Build2: Host): a tmux window `captures` running
   `bash <this folder>/start-slack-session.sh --bot nornir-captures --dir /home/jamesan/sessions/captures-bot --session-id <new uuid> --rc-name "Nornir Captures"`
   (add `--auto-accept` only with James's approval; without it, answer the "Loading development channels" dialog
   in the pane after each start). The startup notice "server:nornir-captures · no MCP server configured with that
   name" is expected and harmless: Claude Code's check for it reads only the settings scopes (user, project,
   local, managed), not `--mcp-config`, and the channel works anyway (the Viking bots on Windows start the same way).
   Don't add the server to a `.mcp.json` or `claude mcp add` to silence it: any other session started in that
   folder would then open a second Socket Mode connection for the same app.
7. Test: DM the bot (James) and drop a test event; the bot adds 👀 and posts.

The channel server re-reads `access.json` on every event, so edits to it need no restart.

**Connected but no events** (log shows "Channel notifications registered", DMs get no 👀): check the Slack app
against `slack-app-manifest.json` at api.slack.com/apps → the app:
- *Socket Mode* on, and *Event Subscriptions* on with bot events `message.im`, `message.channels` (and
  `message.groups` for a private channel), `app_mention`. Without these Slack sends nothing over the socket. After
  adding events Slack asks to reinstall the app; do it, and restart the session if the bot token changed.
- *App Home* → *Messages Tab* on, with "Allow users to send Slash commands and messages from the messages tab".
- *Interactivity & Shortcuts* on (button clicks).
- No other running process uses the same app-level token: Slack splits events between Socket Mode connections.
