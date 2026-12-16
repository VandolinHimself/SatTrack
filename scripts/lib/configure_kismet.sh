#!/usr/bin/env bash
# Write Kismet + SDR-sharing settings into config.json and kismet_site.conf.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
source "$SCRIPT_DIR/common.sh"

REPO_DIR="${SATTRACK_REPO_DIR:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
CONFIG="$REPO_DIR/config.json"
KISMET_URL="${KISMET_URL:-}"

apply_kismet_config() {
  local user="${1:-kismet}"
  local pass="${2:-}"

  python3 - "$CONFIG" "$KISMET_URL" "$user" "$pass" <<'PY'
import json, sys
path, url, user, pw = sys.argv[1:5]
cfg = json.loads(open(path, encoding="utf-8").read())
kismet_enabled = __import__("shutil").which("kismet") is not None
cfg.setdefault("kismet", {})
url = url or cfg["kismet"].get("url") or "http://127.0.0.1:2501"
cfg["kismet"].update({
    "enabled": kismet_enabled,
    "url": url,
    "username": user,
    "password": pw,
})
cfg.setdefault("sdr_sharing", {})
cfg["sdr_sharing"].update({
    "enabled": kismet_enabled,
    "release_command": "systemctl stop kismet",
    "reacquire_command": "systemctl start kismet",
    "settle_seconds": 3,
    "watchdog": kismet_enabled,
    "status_command": "systemctl is-active --quiet kismet",
    "watchdog_interval_seconds": 30,
})
open(path, "w", encoding="utf-8").write(json.dumps(cfg, indent=2) + "\n")
print(f"    kismet.enabled = {kismet_enabled}")
print(f"    kismet.url     = {url}")
PY

  if command -v kismet >/dev/null 2>&1; then
    # shellcheck source=install_kismet.sh
    source "$SCRIPT_DIR/install_kismet.sh"
    write_kismet_site_conf "$user" "$pass"
    setup_kismet_users_and_service
  fi
}

prompt_kismet_credentials() {
  if ! command -v kismet >/dev/null 2>&1; then
    warn "Kismet not installed — skipping credential prompt."
    apply_kismet_config "kismet" ""
    return 0
  fi

  echo
  echo "  Kismet web UI login (used by SatTrack for the ADS-B aircraft map)"
  echo "  Press Enter to accept defaults, or type your own."
  read -r -p "  Username [kismet]: " KM_USER
  KM_USER="${KM_USER:-kismet}"

  local default_pass
  default_pass="$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))' 2>/dev/null || echo "changeme")"
  read -r -s -p "  Password [auto-generate]: " KM_PASS
  echo
  if [[ -z "$KM_PASS" ]]; then
    KM_PASS="$default_pass"
    echo "  Generated Kismet password: $KM_PASS"
    echo "  (saved to config.json and /etc/kismet/kismet_site.conf)"
  fi

  apply_kismet_config "$KM_USER" "$KM_PASS"
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  [[ -f "$CONFIG" ]] || die "config.json not found — run install.sh first."
  prompt_kismet_credentials
fi
