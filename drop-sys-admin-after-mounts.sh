#!/usr/bin/env bash
# Drop CAP_SYS_ADMIN and CAP_DAC_READ_SEARCH after Path-B mounts succeed, then exec the remaining arguments.
# Both are needed only to mount CIFS; DAC_READ_SEARCH also allows open_by_handle_at, a known container escape.
# Usage: drop_sys_admin_after_mounts [--] cmd [args...]
# Prefer setpriv (util-linux); fall back to capsh (libcap2-bin); else warn and exec unchanged.
set -euo pipefail

drop_sys_admin_after_mounts() {
  if [[ "${1:-}" == "--" ]]; then
    shift
  fi
  if [[ $# -eq 0 ]]; then
    echo "drop_sys_admin_after_mounts: missing command to exec" >&2
    return 1
  fi

  if command -v setpriv >/dev/null 2>&1; then
    echo "drop_sys_admin_after_mounts: dropping CAP_SYS_ADMIN and CAP_DAC_READ_SEARCH via setpriv" >&2
    # setpriv wants names without the CAP_ prefix (capabilities(7)).
    exec setpriv \
      --bounding-set=-sys_admin,-dac_read_search \
      --inh-caps=-sys_admin,-dac_read_search \
      --ambient-caps=-sys_admin,-dac_read_search \
      -- "$@"
  fi

  if command -v capsh >/dev/null 2>&1; then
    echo "drop_sys_admin_after_mounts: dropping CAP_SYS_ADMIN and CAP_DAC_READ_SEARCH via capsh" >&2
    # After --, capsh runs a login shell with the remaining args.
    exec capsh --drop=cap_sys_admin,cap_dac_read_search -- -c 'exec "$@"' -- "$@"
  fi

  echo "drop_sys_admin_after_mounts: warning: setpriv/capsh not found; retaining CAP_SYS_ADMIN" >&2
  exec "$@"
}

if [[ "${BASH_SOURCE[0]:-}" == "$0" ]]; then
  drop_sys_admin_after_mounts "$@"
fi
