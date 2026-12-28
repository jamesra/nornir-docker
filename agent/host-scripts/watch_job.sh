#!/bin/bash
# usage: watch_job.sh [-m MARKER -n COUNT] [-s] [-t NOTE] "<session>" "<label>" "<done-check cmd>|-" [<log or 'glob'> ...]
# Run in tmux on the HOST. Every 60 s:
#  - a failure signature in any log -> ONE message: FAILED, with up to 3 matching lines (file: line), then exit 1;
#  - done -> ONE message: ENDED, with each log's last line and NOTE, then exit 0.
# Done = the done-check command succeeds, or (-m/-n) MARKER lines across all logs reach COUNT
# (e.g. -m LANE-DONE -n 4: every lane prints LANE-DONE when finished). Use "-" as the done-check with -m.
# Logs: files or quoted globs, re-expanded each pass (lane logs created later are picked up).
# By default only lines written after start count; -s scans whole files (fresh logs; catches failures
# that happened before the watcher started). Don't use -s on logs appended across runs.
MARK=""; CNT=0; FROMSTART=0; NOTE=""
POLL_S=60       # seconds between passes over the logs
HIT_LINES=3     # failure lines quoted per log and per message
# Message length limits (characters). PROVISIONAL: display sizes, settle from what a session message shows whole.
HIT_LINE_CHARS=250; LAST_LINE_CHARS=150; ENDED_CHARS=800
while getopts "m:n:st:" o; do case $o in m) MARK=$OPTARG;; n) CNT=$OPTARG;; s) FROMSTART=1;; t) NOTE=$OPTARG;; *) exit 2;; esac; done
shift $((OPTIND-1))
S=$1; L=$2; DONE=$3; shift 3; PATTERNS=("$@")
[ -n "$S" ] && [ -n "$L" ] && [ -n "$DONE" ] || { echo "usage: see header" >&2; exit 2; }
FAIL='STOPPED|FAILED|Traceback|OCI runtime|Error response|No such container|Killed|MemoryError'
# Recovered GPU OOMs (StosBrute pair retry / NumPy fallback, AssembleTiles strip retry) quote MemoryError but are
# warnings, not failures (false FAILED on RC1, 2026-11-21). A real failure still ends in a Traceback or FAILED line.
NOTFAIL='GPU (still )?out of memory'
N="$(cd "$(dirname "$0")" && pwd)/notify_session.sh"
# Send the notice; if it can't be delivered, save it as FAILED-NOTICE-<label>-<time>.txt in the job's folder (the
# first log's folder, else the watcher's) and tell the Dispatcher where it is, so a lost FAILED is still seen.
tell(){
  "$N" "$S" "$1" && return
  local d f; d=$(dirname "$(logs | head -n 1)"); [ -d "$d" ] && [ -w "$d" ] || d=$PWD
  f="$d/FAILED-NOTICE-${L//[^A-Za-z0-9._-]/_}-$(date +%Y%m%d-%H%M%S).txt"
  printf 'Undelivered to: %s\n%s\n' "$S" "$1" > "$f"
  "$N" "Dispatcher" "Undelivered watcher notice for session \"$S\", saved in $f: $1"
}
declare -A pos
logs(){ local p f; for p in "${PATTERNS[@]}"; do for f in $p; do [ -f "$f" ] && echo "$f"; done; done | sort -u; }
[ $FROMSTART = 1 ] || while IFS= read -r f; do pos[$f]=$(stat -c %s "$f"); done < <(logs)
done_now(){
  if [ -n "$MARK" ]; then
    local c=0 f; while IFS= read -r f; do c=$((c + $(grep -c -- "$MARK" "$f"))); done < <(logs)
    [ "$c" -ge "$CNT" ]
  else bash -c "$DONE" >/dev/null 2>&1; fi
}
while true; do
  hits=""
  while IFS= read -r f; do
    h=$(tail -c +$(( ${pos[$f]:-0} + 1 )) "$f" | grep -E "$FAIL" | grep -v -E "$NOTFAIL" | head -n "$HIT_LINES" | sed "s|^|$(basename "$f"): |")
    pos[$f]=$(stat -c %s "$f"); [ -n "$h" ] && hits+="$h"$'\n'
  done < <(logs)
  if [ -n "$hits" ]; then
    tell "[watch $L] FAILED at $(date +%T): $(echo "$hits" | head -n "$HIT_LINES" | cut -c1-"$HIT_LINE_CHARS" | tr '\n' ' ')"; exit 1
  fi
  if done_now; then
    t=""; while IFS= read -r f; do t+=" | $(basename "$f"): $(tail -1 "$f" | cut -c1-"$LAST_LINE_CHARS")"; done < <(logs)
    tell "[watch $L] ENDED at $(date +%T).${t:0:$ENDED_CHARS}${NOTE:+ Next: $NOTE}"; exit 0
  fi
  sleep "$POLL_S"
done
