#!/usr/bin/env bash
# SatTrack one-stop installer.
#
# Installs everything needed on a fresh Linux box with an RTL-SDR dongle:
#   - System packages (rtl-sdr, sox, decoders, Kismet, Python)
#   - Python virtualenv + pip deps
#   - Observer location (interactive geocoding)
#   - Kismet + SDR-sharing config
#   - systemd services (watcher + web dashboard)
#
# Works on Debian, Ubuntu, Kali, Raspberry Pi OS, Fedora, Arch, openSUSE.
#
# Usage (from repo root, dongle plugged in):
#   bash scripts/install.sh
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

banner() {
  echo
  echo "============================================"
  echo " SatTrack v$(cat "$REPO_DIR/VERSION" 2>/dev/null || echo '?') — install"
  echo "============================================"
  echo "  Repo : $REPO_DIR"
  echo
}

require_linux() {
  if [[ "$(uname -s)" != "Linux" ]]; then
    echo "[!] This installer targets Linux."
    echo "    On Windows/macOS for dev only:"
    echo "      pip install -r requirements.txt"
    echo "      cp config.example.json config.json"
    echo "      python scripts/set_observer_location.py"
    echo "      python run.py serve"
    exit 1
  fi
}

seed_config() {
  if [[ ! -f "$REPO_DIR/config.json" ]]; then
    log "Creating config.json from config.example.json ..."
    cp "$REPO_DIR/config.example.json" "$REPO_DIR/config.json"
  fi
}

install_system() {
  log "Step 1/5 — Installing system dependencies (RTL-SDR, Kismet, decoders, Python) ..."
  bash "$SCRIPT_DIR/lib/install_system_deps.sh"
}

set_location() {
  echo
  log "Step 2/5 — Setting your observation location ..."
  python3 "$SCRIPT_DIR/set_observer_location.py"
}

configure_kismet() {
  echo
  log "Step 3/5 — Configuring Kismet (ADS-B aircraft map + SDR sharing) ..."
  # shellcheck source=lib/configure_kismet.sh
  source "$SCRIPT_DIR/lib/configure_kismet.sh"
  prompt_kismet_credentials
}

install_services() {
  if ! command -v systemctl >/dev/null 2>&1; then
    warn "systemd not found — skipping service install."
    warn "Start manually with: bash scripts/start.sh"
    return 0
  fi

  echo
  log "Step 4/5 — Installing systemd services (satellite watcher + web dashboard) ..."
  bash "$SCRIPT_DIR/install_service.sh"
  bash "$SCRIPT_DIR/install_serve_service.sh"
}

run_doctor() {
  echo
  log "Step 5/5 — Running readiness check ..."
  # shellcheck disable=SC1091
  source "$REPO_DIR/.venv/bin/activate"
  python "$REPO_DIR/run.py" doctor || true
}

print_next_steps() {
  local ip port url
  ip="$(local_ip)"
  port="${SATTRACK_PORT:-8082}"
  url="http://${ip}:${port}/"

  echo
  ok "Install complete."
  echo
  echo "  Open your browser to:"
  echo
  echo "      $url"
  echo
  echo "  Or start everything now:"
  echo "      bash scripts/start.sh"
  echo
  echo "  Kismet ADS-B UI: http://${ip}:2501/"
  echo
  echo "  Useful logs:"
  echo "      journalctl -u satwatch -f"
  echo "      journalctl -u sattrack-serve -f"
  echo "      journalctl -u kismet -f"
  echo
  if id -nG "$USER" 2>/dev/null | grep -qE 'plugdev|kismet'; then
    echo "  Note: if Kismet or the SDR don't work yet, log out and back in"
    echo "  (group membership for plugdev/kismet), then replug the dongle."
  fi
}

main() {
  banner
  require_linux
  seed_config
  install_system
  set_location
  configure_kismet
  install_services
  run_doctor
  print_next_steps
}

main "$@"
