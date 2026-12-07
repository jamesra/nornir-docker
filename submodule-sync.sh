#!/usr/bin/env bash
# Shared submodule sync for cursor-dev and cursor-worker entry scripts.
# Sourced, not executed directly.
#
# Mounted workspace (bind-mount of the host checkout):
#   - Default: init missing submodules only; do not move existing checkouts.
#   - Warn when a submodule is ahead of the umbrella pointer (+ in git submodule status).
#   - NORNIR_SUBMODULE_UPDATE=1: full update --init --recursive (checkout recorded SHAs).
#
# Clone / first-time empty workspace:
#   - Always use submodule_sync_full (umbrella pointers are authoritative).

#
# GITHUB_TOKEN / GH_TOKEN is only for fetching private repos. It is never written to a file: _submodule_sync_git
# hands it to one git command at a time through GIT_CONFIG_* environment variables naming a credential helper that
# reads the token from the environment (so it is not on a command line either). The container pushes nothing; the
# host pushes (nornir-commit-push skill).

_submodule_sync_configure_git() {
  # Older versions of this script stored the token in the global config as a URL rewrite; remove exactly those.
  local key
  while IFS= read -r key; do
    [[ -n "${key}" ]] || continue
    git config --global --remove-section "${key%.insteadof}" 2>/dev/null || true
  done < <(git config --global --name-only --get-regexp '^url\.https://x-access-token:.*@github\.com/\.insteadof$' 2>/dev/null | sort -u || true)
  # SSH submodule URLs (git@github.com:) fetch over HTTPS; this rewrite holds no secret.
  git config --global url."https://github.com/".insteadOf "git@github.com:" 2>/dev/null || true
}

# Run git with the fetch token available to it (and its child git processes) only for this command.
_submodule_sync_git() {
  if [[ -z "${GITHUB_TOKEN:-${GH_TOKEN:-}}" ]]; then
    git "$@"
    return
  fi
  # credential.helper= first clears any configured helper, so no helper can store the token.
  GIT_CONFIG_COUNT=2 \
    GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0= \
    GIT_CONFIG_KEY_1=credential.https://github.com.helper \
    GIT_CONFIG_VALUE_1='!f() { test "$1" = get || exit 0; echo username=x-access-token; echo "password=${GITHUB_TOKEN:-${GH_TOKEN}}"; }; f' \
    git "$@"
}

submodule_sync_full() {
  _submodule_sync_configure_git
  git submodule sync --recursive 2>/dev/null || true
  if ! _submodule_sync_git submodule update --init --recursive 2>/dev/null; then
    echo "nornir-docker: warning: submodule update had errors (private repos may need GITHUB_TOKEN in the container env)." >&2
  fi
}

submodule_sync_mounted() {
  _submodule_sync_configure_git
  git submodule sync --recursive 2>/dev/null || true
  git submodule init --recursive 2>/dev/null || true

  if [[ "${NORNIR_SUBMODULE_UPDATE:-}" == "1" ]]; then
    echo "nornir-docker: NORNIR_SUBMODULE_UPDATE=1 — checking out umbrella-recorded submodule pointers." >&2
    if ! _submodule_sync_git submodule update --init --recursive 2>/dev/null; then
      echo "nornir-docker: warning: submodule update had errors (private repos may need GITHUB_TOKEN in the container env)." >&2
    fi
    return 0
  fi

  local had_ahead=0
  local line path
  while IFS= read -r line; do
    [[ "${line}" == +* ]] || continue
    had_ahead=1
    path="$(printf '%s\n' "${line#+}" | awk '{print $1}')"
    [[ -n "${path}" ]] || continue
    echo "nornir-docker: submodule checkout ahead of umbrella pointer: ${path}" >&2
  done < <(git submodule status 2>/dev/null || true)

  if [[ "${had_ahead}" -eq 1 ]]; then
    echo "nornir-docker: skipping submodule update to preserve local commits. Commit in each submodule, bump the umbrella pointer, then set NORNIR_SUBMODULE_UPDATE=1 on recreate if checkouts must match recorded SHAs." >&2
  fi

  while IFS= read -r line; do
    [[ "${line}" == -* ]] || continue
    path="$(printf '%s\n' "${line#-}" | awk '{print $1}')"
    [[ -n "${path}" ]] || continue
    echo "nornir-docker: initializing missing submodule ${path}" >&2
    if ! _submodule_sync_git submodule update --init "${path}" 2>/dev/null; then
      echo "nornir-docker: warning: failed to init submodule ${path} (private repos may need GITHUB_TOKEN)." >&2
    fi
  done < <(git submodule status 2>/dev/null || true)
}
