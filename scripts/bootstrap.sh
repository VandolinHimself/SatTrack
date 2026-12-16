#!/usr/bin/env bash
# One-command SatTrack bootstrap: clone + install + start.
#
# Copy/paste on any supported Linux box (RTL-SDR plugged in):
#
#   curl -fsSL https://raw.githubusercontent.com/luciuswayne/SatTrack/main/scripts/bootstrap.sh | bash
#
# Or with a custom install path:
#
#   SATTRACK_INSTALL_DIR=~/my-station bash bootstrap.sh
#
set -euo pipefail

REPO_URL="${SATTRACK_REPO_URL:-https://github.com/luciuswayne/SatTrack.git}"
INSTALL_DIR="${SATTRACK_INSTALL_DIR:-$HOME/SatTrack}"
BRANCH="${SATTRACK_BRANCH:-main}"

echo "============================================"
echo " SatTrack — bootstrap"
echo "============================================"
echo "  Repo : $REPO_URL"
echo "  Into : $INSTALL_DIR"
echo

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "[!] Bootstrap requires Linux."
  exit 1
fi

# Minimal git bootstrap for curl|bash (full deps come in install.sh).
if ! command -v git >/dev/null 2>&1; then
  echo "[*] Installing git ..."
  if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update -qq
    sudo apt-get install -y git curl
  elif command -v dnf >/dev/null 2>&1; then
    sudo dnf install -y git curl
  elif command -v pacman >/dev/null 2>&1; then
    sudo pacman -Sy --noconfirm git curl
  else
    echo "[!] Install git and curl, then re-run."
    exit 1
  fi
fi

if [[ -d "$INSTALL_DIR/.git" ]]; then
  echo "[*] Updating existing install at $INSTALL_DIR ..."
  git -C "$INSTALL_DIR" fetch origin "$BRANCH"
  git -C "$INSTALL_DIR" checkout "$BRANCH"
  git -C "$INSTALL_DIR" pull --ff-only origin "$BRANCH" || true
else
  if [[ -e "$INSTALL_DIR" ]]; then
    echo "[!] $INSTALL_DIR exists but is not a git repo."
    echo "    Remove it or set SATTRACK_INSTALL_DIR to a different path."
    exit 1
  fi
  git clone --branch "$BRANCH" --depth 1 "$REPO_URL" "$INSTALL_DIR"
fi

cd "$INSTALL_DIR"
bash scripts/install.sh
bash scripts/start.sh
