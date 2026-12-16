#!/usr/bin/env bash
# Shared helpers for SatTrack install scripts.
set -euo pipefail

SATTRACK_REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

log()  { echo "[*] $*"; }
warn() { echo "[!] $*" >&2; }
ok()   { echo "[✓] $*"; }
die()  { echo "[✗] $*" >&2; exit 1; }

need_root_for() {
  if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    if command -v sudo >/dev/null 2>&1; then
      SUDO="sudo"
    else
      die "Need root for: $* (re-run as root or install sudo)"
    fi
  else
    SUDO=""
  fi
}

run_as_root() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    die "Need root privileges for: $*"
  fi
}

detect_os() {
  PKG_MGR=""
  DISTRO_ID=""
  DISTRO_LIKE=""

  if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    DISTRO_ID="${ID:-unknown}"
    DISTRO_LIKE="${ID_LIKE:-}"
  fi

  if command -v apt-get >/dev/null 2>&1; then
    PKG_MGR="apt"
  elif command -v dnf >/dev/null 2>&1; then
    PKG_MGR="dnf"
  elif command -v yum >/dev/null 2>&1; then
    PKG_MGR="yum"
  elif command -v pacman >/dev/null 2>&1; then
    PKG_MGR="pacman"
  elif command -v zypper >/dev/null 2>&1; then
    PKG_MGR="zypper"
  fi

  export PKG_MGR DISTRO_ID DISTRO_LIKE
}

pkg_update() {
  case "$PKG_MGR" in
    apt)  run_as_root apt-get update -qq ;;
    dnf)  run_as_root dnf check-update -q || true ;;
    yum)  run_as_root yum check-update -q || true ;;
    pacman) run_as_root pacman -Sy --noconfirm ;;
    zypper) run_as_root zypper -n ref ;;
    *) die "Unsupported package manager on this system." ;;
  esac
}

pkg_install() {
  local pkgs=("$@")
  [[ ${#pkgs[@]} -gt 0 ]] || return 0

  case "$PKG_MGR" in
    apt)
      run_as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y "${pkgs[@]}"
      ;;
    dnf)
      run_as_root dnf install -y "${pkgs[@]}"
      ;;
    yum)
      run_as_root yum install -y "${pkgs[@]}"
      ;;
    pacman)
      run_as_root pacman -S --noconfirm --needed "${pkgs[@]}"
      ;;
    zypper)
      run_as_root zypper -n install "${pkgs[@]}"
      ;;
    *)
      die "Cannot install packages: unsupported distro."
      ;;
  esac
}

pkg_try_install() {
  pkg_install "$@" 2>/dev/null || warn "Optional packages not available: $*"
}

local_ip() {
  hostname -I 2>/dev/null | awk '{print $1}' || echo "127.0.0.1"
}

ensure_git() {
  if command -v git >/dev/null 2>&1; then
    return 0
  fi
  log "Installing git ..."
  detect_os
  pkg_update
  case "$PKG_MGR" in
    apt)    pkg_install git ;;
    dnf)    pkg_install git ;;
    yum)    pkg_install git ;;
    pacman) pkg_install git ;;
    zypper) pkg_install git ;;
    *)      die "git is required. Install git, then re-run." ;;
  esac
}
