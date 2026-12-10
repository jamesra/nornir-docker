#!/bin/bash
# Capture watcher host runner (part B of nornir/.cursor/plans/capture_watcher.plan.md). Run by the host user's cron
# every minute:
#   * * * * * /srv/src/nornir/nornir-docker/capture-watcher/deploy/host/capture-runner.sh
# Each pass (one at a time, flock):
#  1. Job requests: for every <state>/jobs/<id>.json without <id>.result.json and not yet launched, start
#     capture-job.sh <id> in its own tmux session "capture-<sha1(id)[:12]>" (it waits for the build lock, then runs the import
#     inside nornir-build), plus watch_job.sh, which messages the host session on failure or when it ends.
#     A started job whose tmux session is gone without a result (host restart) gets a result with exit -1.
#  2. Slack events: every <state>/outbox/*.json, oldest first, goes to the bot session with notify_session.sh, then
#     moves to outbox/sent/. Nothing is sent while CAPTURE_WATCHER_BOT_SESSION is unset (the files wait).
# The runner never stops, restarts or signals containers or other jobs.
set -uo pipefail

ROOT=${NORNIR_DOCKER_USER_ROOT:-/srv/docker}
STATE=${CAPTURE_WATCHER_STATE:-$ROOT/Data/capture-watcher}
RUN_ENV=$ROOT/Run/capture-watcher/capture-watcher.run.env
SCRIPTS=$ROOT/Logs/nornir-build/scripts
HERE=$(cd "$(dirname "$0")" && pwd)
LOG=$ROOT/Logs/capture-watcher/runner.log

envval() { [ -r "$RUN_ENV" ] && sed -n "s/^$1=//p" "$RUN_ENV" | tail -n 1; }
log() { echo "$(date -u +%FT%TZ) $*" >>"$LOG"; }

mkdir -p "$(dirname "$LOG")"
[ -d "$STATE" ] || exit 0
mkdir -p "$STATE/runner" "$STATE/outbox/sent"
exec 9>"$STATE/runner/runner.lock"
flock -n 9 || exit 0

BOT=$(envval CAPTURE_WATCHER_BOT_SESSION)
HOST_SESSION=$(envval CAPTURE_WATCHER_HOST_SESSION); HOST_SESSION=${HOST_SESSION:-Build2: Host}

# 1. Job requests. Ids come from operators' folder names (any character but '/'), so every use is quoted, and tmux
#    sessions and log files use key = first 12 hex of sha1(id). The real id stays in the job's files.
#    runner/<id>.launched = this runner started it (stamp, host log, key); runner/<id>.started = capture-job.sh holds
#    the build lock and is running (part A shows `importing` from it).
for req in "$STATE"/jobs/*.json; do
  [ -e "$req" ] || continue
  case "$req" in *.result.json|*.tmp) continue ;; esac
  id=$(basename "$req" .json)
  [ -e "$STATE/jobs/$id.result.json" ] && continue
  launched="$STATE/runner/$id.launched"
  key=$(printf '%s' "$id" | sha1sum | cut -c1-12)
  tm="capture-$key"
  if [ -e "$launched" ]; then
    if ! tmux has-session -t "=$tm" 2>/dev/null; then
      NORNIR_DOCKER_USER_ROOT=$ROOT CAPTURE_WATCHER_STATE=$STATE "$HERE/capture-job.sh" --interrupted "$id"
      log "$id: tmux session $tm gone without a result; wrote exit -1"
    fi
    continue
  fi
  stamp=$(date +%Y%m%d-%H%M%S)
  joblog="$ROOT/Logs/nornir-build/capture-$key-$stamp.log"
  printf '%s\n' "$stamp" "$joblog" "$key" >"$launched"
  done_check="test -e $(printf %q "$STATE/jobs/$id.result.json")"
  # tmux sessions take the tmux server's environment, not ours: pass the paths explicitly.
  tmux new-session -d -s "$tm" "env NORNIR_DOCKER_USER_ROOT=$(printf %q "$ROOT") CAPTURE_WATCHER_STATE=$(printf %q "$STATE") $(printf %q "$HERE/capture-job.sh") $(printf %q "$id") $(printf %q "$joblog")"
  tmux new-session -d -s "$tm-watch" "$(printf %q "$SCRIPTS/watch_job.sh") -s -t 'capture watcher import' $(printf %q "$HOST_SESSION") $(printf %q "capture $id") $(printf %q "$done_check") $(printf %q "$joblog")"
  log "$id: started in tmux $tm, log $joblog"
done

# 2. Slack events.
if [ -n "$BOT" ]; then
  # Glob expansion is sorted, so events go oldest first (<seq>-<id>.json); names may hold spaces.
  for ev in "$STATE"/outbox/*.json; do
    [ -e "$ev" ] || continue
    name=$(basename "$ev")
    if "$SCRIPTS/notify_session.sh" "$BOT" "capture-watcher event $name: $(cat "$ev")" >/dev/null 2>&1; then
      mv -- "$ev" "$STATE/outbox/sent/$name"
      log "outbox: sent $name to $BOT"
    else
      log "outbox: sending $name to $BOT failed; retry next pass"
      break
    fi
  done
fi
