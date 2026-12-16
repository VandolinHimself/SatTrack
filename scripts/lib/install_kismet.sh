#!/usr/bin/env bash
# Install and configure Kismet + RTL-ADS-B capture for SatTrack.
#
# Called from install_system_deps.sh on Linux. Handles:
#   - Official Kismet apt repo (Debian/Ubuntu/Raspberry Pi OS)
#   - kismet + kismet-capture-rtladsb packages
#   - /etc/kismet/kismet_site.conf (RTL-SDR ADS-B source + optional login)
#   - kismet systemd service + user group membership
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
source "$SCRIPT_DIR/common.sh"

SATTRACK_KISMET_MARKER="# --- SatTrack managed config ---"

kismet_config_dir() {
  if [[ -d /etc/kismet ]]; then
    echo /etc/kismet
  elif [[ -d /usr/local/etc ]]; then
    echo /usr/local/etc
  else
    echo /etc/kismet
  fi
}

kismet_site_conf() {
  echo "$(kismet_config_dir)/kismet_site.conf"
}

distro_codename() {
  if command -v lsb_release >/dev/null 2>&1; then
    lsb_release -cs 2>/dev/null && return 0
  fi
  if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    echo "${VERSION_CODENAME:-${UBUNTU_CODENAME:-${DEBIAN_CODENAME:-}}}"
    return 0
  fi
  return 1
}

is_raspberry_pi_os() {
  [[ -f /etc/rpi-issue ]] || grep -qiE 'raspbian|raspberry' /etc/os-release 2>/dev/null
}

kismet_repo_configured() {
  [[ -f /etc/apt/sources.list.d/kismet.list ]] && grep -q kismetwireless /etc/apt/sources.list.d/kismet.list 2>/dev/null
}

kismet_capture_rtladsb_installed() {
  command -v kismet_cap_sdr_rtladsb >/dev/null 2>&1 \
    || dpkg -l kismet-capture-rtladsb >/dev/null 2>&1 \
    || rpm -q kismet-capture-rtladsb >/dev/null 2>&1 \
    || pacman -Q kismet-capture-rtladsb >/dev/null 2>&1
}

add_kismet_apt_repo() {
  local codename="$1"
  [[ -n "$codename" ]] || {
    warn "Could not detect distro codename for Kismet apt repo."
    return 1
  }

  if kismet_repo_configured; then
    log "Kismet apt repo already configured."
    return 0
  fi

  log "Adding official Kismet apt repository (${codename}) ..."
  pkg_try_install gnupg ca-certificates wget curl lsb-release

  local keyring="/usr/share/keyrings/kismet-archive-keyring.gpg"
  local list="/etc/apt/sources.list.d/kismet.list"
  local repo_base="https://www.kismetwireless.net/repos/apt/release"

  wget -qO- https://www.kismetwireless.net/repos/kismet-release.gpg.key \
    | gpg --dearmor \
    | run_as_root tee "$keyring" >/dev/null

  if is_raspberry_pi_os; then
    echo "deb [signed-by=${keyring}] ${repo_base}/raspbian/${codename} ${codename} main" \
      | run_as_root tee "$list" >/dev/null
  else
    echo "deb [signed-by=${keyring}] ${repo_base}/${codename} ${codename} main" \
      | run_as_root tee "$list" >/dev/null
  fi

  pkg_update
}

install_kismet_apt() {
  log "Installing Kismet + RTL-ADS-B capture (RTL-SDR aircraft tracking) ..."

  if command -v kismet >/dev/null 2>&1 && kismet_capture_rtladsb_installed; then
    ok "Kismet + rtladsb capture already installed."
    return 0
  fi

  # Prefer the official Kismet repo — many distros ship a stale 2016 build or omit rtladsb.
  local codename
  codename="$(distro_codename || true)"
  if [[ -n "$codename" ]]; then
    add_kismet_apt_repo "$codename" || true
  fi

  if pkg_install kismet kismet-capture-rtladsb 2>/dev/null; then
    ok "Kismet installed from repository."
    return 0
  fi

  # Fallback: try whatever the distro has, then add rtladsb capture separately.
  if pkg_install kismet 2>/dev/null; then
    pkg_try_install kismet-capture-rtladsb python3-kismetcapturertladsb
    if kismet_capture_rtladsb_installed; then
      ok "Kismet installed (rtladsb capture present)."
      return 0
    fi
    warn "Kismet installed but rtladsb capture helper missing."
    warn "Try: sudo apt install kismet-capture-rtladsb"
    return 0
  fi

  warn "Could not install Kismet on this distro."
  warn "See https://www.kismetwireless.net/packages/ — ADS-B overlay will be disabled."
  return 1
}

install_kismet_dnf() {
  log "Installing Kismet (Fedora/RHEL family) ..."
  if pkg_try_install kismet kismet-capture-rtladsb; then
    return 0
  fi
  warn "kismet not in default dnf repos."
  warn "Enable RPM Fusion (free) or install from https://www.kismetwireless.net/packages/"
  return 1
}

install_kismet_pacman() {
  log "Installing Kismet (Arch) ..."
  if pkg_try_install kismet kismet-capture-rtladsb; then
    return 0
  fi
  warn "Install manually: sudo pacman -S kismet kismet-capture-rtladsb"
  return 1
}

install_kismet_zypper() {
  log "Installing Kismet (openSUSE) ..."
  if pkg_try_install kismet; then
    pkg_try_install kismet-capture-rtladsb
    return 0
  fi
  warn "Install from https://www.kismetwireless.net/packages/"
  return 1
}

# Write / refresh the SatTrack-managed block in kismet_site.conf.
# Args: username password  (empty password = skip httpd login lines)
write_kismet_site_conf() {
  local user="${1:-kismet}"
  local pass="${2:-}"
  local site
  site="$(kismet_site_conf)"

  if ! command -v kismet >/dev/null 2>&1; then
    warn "Kismet not installed — skipping site config."
    return 0
  fi

  log "Configuring Kismet ADS-B source at $site ..."

  run_as_root mkdir -p "$(dirname "$site")"

  local tmp
  tmp="$(mktemp)"

  if [[ -f "$site" ]] && grep -qF "$SATTRACK_KISMET_MARKER" "$site"; then
    awk -v marker="$SATTRACK_KISMET_MARKER" '
      $0 == marker { skip=1; next }
      skip && /^# --- end SatTrack managed config ---/ { skip=0; next }
      !skip { print }
    ' "$site" > "$tmp"
  elif [[ -f "$site" ]]; then
    cp "$site" "$tmp"
  fi

  {
    echo "$SATTRACK_KISMET_MARKER"
    echo "# RTL-SDR ADS-B — shared with SatTrack (stopped during satellite passes)"
    echo "source=rtladsb-0:type=rtladsb,name=SatTrack-ADSB"
    if [[ -n "$pass" ]]; then
      echo "httpd_username=${user}"
      echo "httpd_password=${pass}"
    fi
    echo "# --- end SatTrack managed config ---"
  } >> "$tmp"

  run_as_root cp "$tmp" "$site"
  run_as_root chmod 644 "$site"
  rm -f "$tmp"
  ok "Kismet site config written."
}

setup_kismet_users_and_service() {
  if ! command -v kismet >/dev/null 2>&1; then
    return 0
  fi

  log "Configuring Kismet permissions and service ..."

  if getent group kismet >/dev/null 2>&1; then
    run_as_root usermod -aG kismet "$USER" 2>/dev/null || true
  fi
  if getent group plugdev >/dev/null 2>&1; then
    run_as_root usermod -aG plugdev "$USER" 2>/dev/null || true
  fi

  run_as_root systemctl enable kismet 2>/dev/null || true
  run_as_root systemctl restart kismet 2>/dev/null \
    || warn "Kismet service did not start — check: journalctl -u kismet -n 30"
}

install_and_configure_kismet() {
  local user="${1:-kismet}"
  local pass="${2:-}"

  detect_os
  case "$PKG_MGR" in
    apt)    install_kismet_apt || true ;;
    dnf|yum) install_kismet_dnf || true ;;
    pacman) install_kismet_pacman || true ;;
    zypper) install_kismet_zypper || true ;;
    *)      warn "No Kismet auto-install for package manager: ${PKG_MGR:-unknown}" ;;
  esac

  write_kismet_site_conf "$user" "$pass"
  setup_kismet_users_and_service
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  install_and_configure_kismet "${1:-kismet}" "${2:-}"
fi
