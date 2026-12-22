#!/bin/bash
# usage: install_image.sh <sha256:digest>  — pull nornir:cupy, verify digest, rebuild nornir-build when idle, report.
W=$1
# Seconds mosquitto_sub may run, and seconds it waits for retained run/meta messages, when listing MQTT runs.
# PROVISIONAL: settle by timing the retained-meta read.
MQTT_READ_TIMEOUT_S=5
MQTT_READ_WAIT_S=4
# Rebuild attempts. Source: 7 recorded installs on the build host (1.7.66-1.7.73); 2 needed a second try, none a third.
REBUILD_TRIES=2
# Seconds between container status checks.
POLL_S=5
# Seconds a rebuilt container gets to run on the new image. PROVISIONAL: settle from the rebuild-to-running time.
START_WAIT_S=120
# Seconds to wait for the network mounts (drop_sys_admin in the log). PROVISIONAL: settle from the time to drop_sys_admin.
MOUNT_WAIT_S=180
# Busy = any python or nornir-build process in the container (pipelines run as `nornir-build ...`,
# `python -m nornir_buildmanager ...` or ad-hoc scripts). show_jobs also lists MQTT runs still "running" on this container.
busy(){ docker exec nornir-build bash -c 'ps -eo args | grep -qE "^([^ ]*/)?(python[0-9.]*|nornir-build) "'; }
show_jobs(){
  docker exec nornir-build bash -c 'ps -eo pid,etime,args | grep -E "^ *[0-9]+ +[-0-9:]+ ([^ ]*/)?(python[0-9.]*|nornir-build) " | grep -v forkserver | cut -c1-170'
  # forkserver trees whose parent died (PPID 1) also count as busy; list their roots so they can be checked for 0% CPU and killed by PID
  docker exec nornir-build bash -c 'r=$(ps -eo ppid,pid,etime,args | awk "\$1==1 && /[f]orkserver import main/ {print \$2\" (\"\$3\")\"}" | tr "\n" " "); [ -n "$r" ] && echo "orphan forkserver roots (PPID 1; kill -9 root and children if idle): $r"'
  h=$(docker inspect nornir-build --format '{{.Config.Hostname}}')
  docker exec nornir-dashboard-mosquitto-1 sh -c "timeout $MQTT_READ_TIMEOUT_S mosquitto_sub -h localhost -t 'nornir/run/+/meta' -W $MQTT_READ_WAIT_S 2>/dev/null" |
    H="$h" python3 -c 'import json,os,sys
for l in sys.stdin:
    try: d=json.loads(l)
    except Exception: continue
    if d.get("status")=="running" and d.get("host")==os.environ["H"]: print("mqtt running:", d.get("run_id"), d.get("pipeline"), d.get("volumepath"))'
}
busy && { echo "ABORT busy (ask the owning sessions first):"; show_jobs; exit 2; }
pwsh -NoLogo -NoProfile -File /srv/docker/stack.ps1 nornir-build pull 2>&1 | tail -1
d=$(docker image inspect nornir:cupy --format '{{index .Config.Labels "org.opencontainers.image.revision"}} {{.RepoDigests}}'); echo "$d"
echo "$d" | grep -q "$W" || { echo "ABORT digest mismatch"; exit 3; }
# No docker exec between tries: the container is being replaced, and an exec into it fails (runc setns on the old pid).
# Wait for the new container to be running on the new image before deciding a try failed.
for i in $(seq "$REBUILD_TRIES"); do
  pwsh -NoLogo -NoProfile -File /srv/docker/stack.ps1 nornir-build rebuild 2>&1 | tail -1
  for _ in $(seq $((START_WAIT_S / POLL_S))); do
    img=$(docker inspect nornir-build --format '{{.Image}} {{.State.Status}}' 2>/dev/null)
    [ "$img" = "$W running" ] && break; sleep "$POLL_S"; done
  img=${img%% *}; echo "try $i: $img"; [ "$img" = "$W" ] && break; done
[ "$img" = "$W" ] || { echo "ABORT rebuild failed"; exit 4; }
timeout "$MOUNT_WAIT_S" bash -c "until docker logs nornir-build 2>&1 | grep -q drop_sys_admin; do sleep $POLL_S; done"
docker inspect nornir-build --format '{{.State.Status}} {{range .Mounts}}{{if eq .Destination "/workspace"}}{{.Source}}{{end}}{{end}}'
docker exec nornir-build bash -c 'echo "offline: $(cat /run/nornir-offline-mounts | tr "\n" " ")"; echo "cifs: $(awk "\$3==\"cifs\"{print \$2}" /proc/mounts | tr "\n" " ")"; nvidia-smi -L | cut -c1-40; echo "forkservers: $(ps -eo args | grep -c "[f]orkserver")"'; true
