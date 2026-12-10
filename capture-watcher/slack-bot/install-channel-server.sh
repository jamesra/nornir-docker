#!/usr/bin/env bash
# Install the Slack channel server for a Claude Code bot session on Linux, user-level (no sudo).
#
#   install-channel-server.sh [--prefix ~/.local/share/slack-channel]
#
# 1. bun (pinned version) under ~/.bun, from the release zip checked against SHASUMS256.txt, if it is missing.
# 2. jeremylongshore/claude-code-slack-channel at the pinned commit, cloned into <prefix>/claude-code-slack-channel.
# 3. The local patch (claude-code-slack-channel.patch beside this script; the master copy is
#    D:\src\git\slack-channels\vendor-local.patch with PATCHES.md on James's workstation).
# 4. Runtime dependencies only: bun install --frozen-lockfile --production --ignore-scripts.
# Safe to re-run: an existing checkout is reset to the pin and patched again.
set -euo pipefail

BUN_VERSION="bun-v1.3.10"
REPO="https://github.com/jeremylongshore/claude-code-slack-channel"
PIN="c2199d653c1c0d6c029ceb67be7c2c34b8155734"   # tag v0.13.0
here="$(cd "$(dirname "$0")" && pwd)"
prefix="$HOME/.local/share/slack-channel"
[ "${1:-}" = "--prefix" ] && prefix="$2"

bun="$HOME/.bun/bin/bun"
if [ ! -x "$bun" ]; then
  # The release zip, checked against the release's SHASUMS256.txt and unpacked with python3 (Bun's own installer
  # needs unzip, which a host may lack without sudo).
  case "$(uname -m)" in
    x86_64) asset="bun-linux-x64" ;;
    aarch64|arm64) asset="bun-linux-aarch64" ;;
    *) echo "No bun build for $(uname -m)" >&2; exit 1 ;;
  esac
  echo "Installing $BUN_VERSION ($asset) under ~/.bun"
  url="https://github.com/oven-sh/bun/releases/download/$BUN_VERSION"
  tmp="$(mktemp -d)"
  trap 'rm -rf -- "${tmp:?}"' EXIT
  curl -fsSL -o "$tmp/$asset.zip" "$url/$asset.zip"
  curl -fsSL -o "$tmp/SHASUMS256.txt" "$url/SHASUMS256.txt"
  want="$(awk -v f="$asset.zip" '$2 == f {print $1}' "$tmp/SHASUMS256.txt")"
  have="$(sha256sum "$tmp/$asset.zip" | awk '{print $1}')"
  [ -n "$want" ] && [ "$want" = "$have" ] || { echo "Checksum mismatch for $asset.zip" >&2; exit 1; }
  python3 -I -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract(sys.argv[2] + "/bun", sys.argv[3])' \
    "$tmp/$asset.zip" "$asset" "$tmp"
  mkdir -p "$HOME/.bun/bin"
  install -m 755 "$tmp/$asset/bun" "$bun"
fi
"$bun" --version

src="$prefix/claude-code-slack-channel"
mkdir -p "$prefix"
if [ ! -d "$src/.git" ]; then
  git clone --quiet "$REPO" "$src"
fi
git -C "$src" fetch --quiet origin "$PIN" 2>/dev/null || git -C "$src" fetch --quiet origin
git -C "$src" checkout --quiet --force "$PIN"
git -C "$src" reset --quiet --hard "$PIN"
git -C "$src" apply --check "$here/claude-code-slack-channel.patch"
git -C "$src" apply "$here/claude-code-slack-channel.patch"

(cd "$src" && "$bun" install --frozen-lockfile --production --ignore-scripts)
echo "Channel server ready: $bun $src/server.ts"
