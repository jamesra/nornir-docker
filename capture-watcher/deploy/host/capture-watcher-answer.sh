#!/bin/bash
# Host wrapper for the Slack bot session: runs `capture-watcher answer ...` inside the running watcher container,
# which owns the state folder. Arguments pass through unchanged, e.g.
#   capture-watcher-answer.sh <id> --by <slack user_id> --org <org_id>
# Exit code and output are the CLI's.
set -euo pipefail
exec docker exec capture-watcher capture-watcher answer "$@"
