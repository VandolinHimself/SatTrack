#!/usr/bin/env bash
# Download SatTrack from GitHub into ~/SatTrack (or SATTRACK_INSTALL_DIR).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

REPO_URL="${SATTRACK_REPO_URL:-https://github.com/luciuswayne/SatTrack.git}"
INSTALL_DIR="${SATTRACK_INSTALL_DIR:-$HOME/SatTrack}"

echo "============================================"
echo " SatTrack — download"
echo "============================================"
echo "  Repo : $REPO_URL"
echo "  Into : $INSTALL_DIR"
echo

ensure_git

if [[ -d "$INSTALL_DIR/.git" ]]; then
  log "Already cloned at $INSTALL_DIR — pulling latest ..."
  git -C "$INSTALL_DIR" pull --ff-only
else
  if [[ -e "$INSTALL_DIR" ]]; then
    die "$INSTALL_DIR exists but is not a git repo. Remove it or set SATTRACK_INSTALL_DIR."
  fi
  git clone "$REPO_URL" "$INSTALL_DIR"
fi

echo
ok "Download complete."
echo
echo "Next (plug in your RTL-SDR dongle first):"
echo "  cd \"$INSTALL_DIR\""
echo "  bash scripts/install.sh"
echo "  bash scripts/start.sh"
echo
echo "Or do it all in one shot from anywhere:"
echo "  bash \"$INSTALL_DIR/scripts/bootstrap.sh\""
