#!/usr/bin/env bash
# Start SatTrack services and print the dashboard URL.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

LOCAL_IP="$(local_ip)"
PORT="${SATTRACK_PORT:-8082}"
URL="http://${LOCAL_IP}:${PORT}/"

start_foreground() {
  if [[ ! -x "$REPO_DIR/.venv/bin/python" ]]; then
    die "Run bash scripts/install.sh first."
  fi
  # shellcheck disable=SC1091
  source "$REPO_DIR/.venv/bin/activate"
  cd "$REPO_DIR"
  log "Starting SatTrack in foreground (Ctrl-C to stop) ..."
  exec python run.py
}

echo "============================================"
echo " SatTrack — start"
echo "============================================"

if [[ "$(uname -s)" == "Linux" ]] && command -v systemctl >/dev/null 2>&1; then
  if systemctl list-unit-files satwatch.service >/dev/null 2>&1; then
    log "Starting systemd services ..."
    run_as_root systemctl start kismet 2>/dev/null || warn "Kismet not running — ADS-B overlay disabled."
    run_as_root systemctl start satwatch sattrack-serve
    sleep 2
    run_as_root systemctl --no-pager status satwatch sattrack-serve --lines=3 || true
  else
    warn "Services not installed yet. Run: bash scripts/install.sh"
    start_foreground
  fi
else
  start_foreground
fi

echo
ok "Open your browser to:"
echo
echo "      $URL"
echo
echo "  Local only: http://127.0.0.1:${PORT}/"
echo "  Kismet UI : http://${LOCAL_IP}:2501/"
