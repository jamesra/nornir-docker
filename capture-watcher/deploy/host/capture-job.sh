#!/bin/bash
# One capture import, started by capture-runner.sh in tmux session "capture-<sha1(id)[:12]>":
#   capture-job.sh <id> <host log path>
#   capture-job.sh --interrupted <id>      (write a result with exit -1 for a job lost to a host restart)
# Waits for the build lock (one capture import at a time), then runs the request's "command" argv inside nornir-build
# with MAX_PYTHON_THREADS and nice lowered, so RC jobs keep priority, and writes <state>/jobs/<id>.result.json
# atomically: {"exit", "log", "started", "finished"}.
set -uo pipefail

ROOT=${NORNIR_DOCKER_USER_ROOT:-/srv/docker}
STATE=${CAPTURE_WATCHER_STATE:-$ROOT/Data/capture-watcher}
LOCK=$ROOT/Logs/nornir-build/capture-watcher.build.lock
THREADS=${CAPTURE_WATCHER_THREADS:-16}
NICE=${CAPTURE_WATCHER_NICE:-15}

now() { date -u +%FT%TZ; }
result() {  # id exit log started
  python3 - "$STATE/jobs/$1.result.json" "$2" "$3" "$4" "$(now)" <<'EOF'
import json, os, sys
path, code, log, started, finished = sys.argv[1:6]
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump({"exit": int(code), "log": log, "started": started, "finished": finished}, f)
os.replace(tmp, path)
EOF
}

if [ "${1:-}" = "--interrupted" ]; then
  id=$2; log=$(sed -n 2p "$STATE/runner/$id.launched" 2>/dev/null)
  result "$id" -1 "${log:-}" ""
  exit 0
fi

id=$1; joblog=$2
req="$STATE/jobs/$id.json"
cmd=$(python3 -c 'import json,shlex,sys; print(shlex.join(json.load(open(sys.argv[1]))["command"]))' "$req") || {
  echo "capture-job: FAILED: cannot read command from $req" >>"$joblog"; result "$id" 2 "$joblog" "$(now)"; exit 2; }
# The log is written on the host side; inside nornir-build it is /var/log/nornir/<name>.
inlog="/var/log/nornir/$(basename "$joblog")"
run_id="capture-$id-$(date +%Y%m%d-%H%M%S)"

exec 9>"$LOCK"
echo "$(now) capture-job $id: waiting for the build lock" >>"$joblog"
flock 9
started=$(now)
touch "$STATE/runner/$id.started"   # part A: status importing
echo "$started capture-job $id: running: $cmd" >>"$joblog"
docker exec nornir-build bash -c "set -o pipefail; NORNIR_RUN_ID=$(printf %q "$run_id") MAX_PYTHON_THREADS=$THREADS nice -n $NICE $cmd 2>&1 | tee -a $(printf %q "$inlog")"
code=$?
echo "$(now) capture-job $id: EXIT $code" >>"$joblog"
result "$id" "$code" "$joblog" "$started"
exit "$code"
