#!/usr/bin/env bash
# Re-configure SatTrack after install (Kismet credentials, services, location).
# All dependencies are installed by install.sh — this is for tweaks only.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

echo "============================================"
echo " SatTrack — configure (optional)"
echo "============================================"

if [[ ! -f "$REPO_DIR/config.json" ]]; then
  die "config.json not found. Run: bash scripts/install.sh"
fi

if [[ "$(uname -s)" != "Linux" ]]; then
  die "configure.sh targets Linux."
fi

LOCAL_IP="$(local_ip)"
PORT="${SATTRACK_PORT:-8082}"

echo
echo "What would you like to change?"
echo "  1) Kismet credentials"
echo "  2) Observation location"
echo "  3) Reinstall systemd services"
echo "  4) All of the above"
echo
read -r -p "Choice [1/2/3/4]: " CHOICE
CHOICE="${CHOICE:-4}"

case "$CHOICE" in
  1|4)
    # shellcheck source=lib/configure_kismet.sh
    source "$SCRIPT_DIR/lib/configure_kismet.sh"
    prompt_kismet_credentials
    ;;
esac

case "$CHOICE" in
  2|4)
    python3 "$SCRIPT_DIR/set_observer_location.py"
    ;;
esac

case "$CHOICE" in
  3|4)
    if command -v systemctl >/dev/null 2>&1; then
      bash "$SCRIPT_DIR/install_service.sh"
      bash "$SCRIPT_DIR/install_serve_service.sh"
    else
      warn "systemd not available."
    fi
    ;;
esac

echo
ok "Configure complete."
echo
echo "  Dashboard : http://${LOCAL_IP}:${PORT}/"
echo "  Kismet UI : http://${LOCAL_IP}:2501/"
echo
echo "  Start: bash scripts/start.sh"
