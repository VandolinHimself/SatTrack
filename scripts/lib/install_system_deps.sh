#!/usr/bin/env bash
# Install all SatTrack system dependencies for the detected Linux distro.
# Includes: RTL-SDR, decoders, Kismet, Python tooling, udev rules.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
source "$SCRIPT_DIR/common.sh"

REPO_DIR="${SATTRACK_REPO_DIR:-$(cd "$SCRIPT_DIR/../.." && pwd)}"

install_apt_packages() {
  pkg_update
  pkg_install \
    git curl wget unzip ca-certificates gnupg lsb-release \
    rtl-sdr sox \
    python3 python3-pip python3-venv python3-dev \
    libsndfile1 libpng16-16 \
    build-essential cmake pkg-config \
    usbutils

  pkg_try_install direwolf
  pkg_try_install gnuradio gnuradio-dev pybind11-dev libsndfile1-dev

  # Kismet (ADS-B) — see lib/install_kismet.sh
  bash "$SCRIPT_DIR/install_kismet.sh" || warn "Kismet install incomplete — ADS-B overlay disabled."

  # satdump: try apt first, build from source if missing (common on vanilla Debian/Ubuntu)
  if ! command -v satdump >/dev/null 2>&1; then
    if ! pkg_try_install satdump; then
      log "satdump not in apt — building from source (Meteor LRPT, ~5 min) ..."
      bash "$REPO_DIR/scripts/build_satdump.sh" 2>/dev/null \
        || warn "satdump build failed — Meteor LRPT decode unavailable. See scripts/build_satdump.sh"
    fi
  fi
}

install_dnf_packages() {
  pkg_update
  pkg_install \
    git curl wget unzip ca-certificates \
    rtl-sdr sox \
    python3 python3-pip python3-devel \
    libsndfile libpng \
    gcc gcc-c++ make cmake pkgconfig \
    usbutils

  pkg_try_install direwolf
  pkg_try_install satdump
  pkg_try_install gnuradio gnuradio-devel

  bash "$SCRIPT_DIR/install_kismet.sh" || warn "Kismet install incomplete — ADS-B overlay disabled."
}

install_pacman_packages() {
  pkg_update
  pkg_install \
    git curl wget unzip ca-certificates \
    rtl-sdr sox \
    python python-pip \
    libsndfile libpng \
    base-devel cmake pkgconf \
    usbutils

  pkg_try_install direwolf
  pkg_try_install satdump
  pkg_try_install gnuradio

  bash "$SCRIPT_DIR/install_kismet.sh" || warn "Kismet install incomplete — ADS-B overlay disabled."
}

install_zypper_packages() {
  pkg_update
  pkg_install \
    git curl wget unzip ca-certificates \
    rtl-sdr sox \
    python3 python3-pip python3-devel \
    libsndfile1 libpng16-16 \
    gcc gcc-c++ make cmake pkg-config \
    usbutils

  pkg_try_install direwolf
  pkg_try_install satdump
  pkg_try_install gnuradio

  bash "$SCRIPT_DIR/install_kismet.sh" || warn "Kismet install incomplete — ADS-B overlay disabled."
}

setup_rtlsdr_access() {
  log "Configuring RTL-SDR USB access and blacklisting DVB driver ..."

  run_as_root bash -c 'cat > /etc/modprobe.d/blacklist-rtl.conf <<EOF
# SatTrack — let rtl_fm claim the dongle instead of the DVB-T driver
blacklist dvb_usb_rtl28xxu
EOF'

  if [[ ! -f /etc/udev/rules.d/20-rtlsdr.rules ]]; then
    run_as_root bash -c 'cat > /etc/udev/rules.d/20-rtlsdr.rules <<EOF
# RTL-SDR dongles — allow non-root access
SUBSYSTEM=="usb", ATTRS{idVendor}=="0bda", ATTRS{idProduct}=="2838", MODE="0666", GROUP="plugdev"
SUBSYSTEM=="usb", ATTRS{idVendor}=="0bda", ATTRS{idProduct}=="2832", MODE="0666", GROUP="plugdev"
EOF'
    run_as_root udevadm control --reload-rules 2>/dev/null || true
    run_as_root udevadm trigger 2>/dev/null || true
  fi

  if getent group plugdev >/dev/null 2>&1; then
    run_as_root usermod -aG plugdev "$USER" 2>/dev/null || true
  fi
}

setup_kismet_access() {
  # Kismet install + site config handled by install_kismet.sh during package install.
  if command -v kismet >/dev/null 2>&1; then
    ok "Kismet: $(kismet --version 2>/dev/null | head -1 || echo installed)"
  else
    warn "Kismet not installed — ADS-B aircraft overlay disabled until you install it."
  fi
}

install_noaa_apt() {
  if command -v noaa-apt >/dev/null 2>&1; then
    return 0
  fi

  local arch NOAA_ZIP
  arch="$(uname -m)"
  case "$arch" in
    x86_64)  NOAA_ZIP="noaa-apt-1.4.1-x86_64-linux-gnu-nogui.zip" ;;
    aarch64) NOAA_ZIP="noaa-apt-1.4.1-aarch64-linux-gnu-nogui.zip" ;;
    armv7l)  NOAA_ZIP="noaa-apt-1.4.1-armv7-linux-gnueabihf-nogui.zip" ;;
    *)       warn "noaa-apt: unknown arch ($arch) — skip"; return 0 ;;
  esac

  log "Installing noaa-apt CLI decoder ($arch) ..."
  (
    cd /tmp
    wget -q -O "$NOAA_ZIP" "https://github.com/martinber/noaa-apt/releases/download/v1.4.1/$NOAA_ZIP"
    rm -rf noaa-apt-nogui
    unzip -o "$NOAA_ZIP" -d noaa-apt-nogui
    run_as_root install -m755 noaa-apt-nogui/noaa-apt /usr/local/bin/noaa-apt
  ) || warn "noaa-apt install failed — NOAA APT wav decode may be unavailable."
}

install_gr_satellites() {
  if gr_satellites --list_satellites >/dev/null 2>&1; then
    ok "gr-satellites already available."
    return 0
  fi

  if [[ "$PKG_MGR" != "apt" ]]; then
    warn "gr-satellites auto-build only supported on Debian/Ubuntu family."
    warn "Some amateur telemetry decoders will record audio only."
    return 0
  fi

  if ! command -v gnuradio-config-info >/dev/null 2>&1; then
    warn "GNU Radio not installed — skipping gr-satellites build."
    return 0
  fi

  log "Building gr-satellites from source (optional, for amateur telemetry) ..."
  (
    cd /tmp
    rm -rf gr-satellites
    git clone --depth 1 https://github.com/daniestevez/gr-satellites
    cd gr-satellites
    mkdir -p build && cd build
    cmake -DCMAKE_INSTALL_PREFIX="$(gnuradio-config-info --prefix)" ..
    make -j"$(nproc)"
    run_as_root make install
    run_as_root ldconfig
  ) || {
    warn "gr-satellites build failed — AO-91/FUNcube telemetry decode unavailable."
    return 0
  }

  bash "$REPO_DIR/scripts/fix_gr_satellites.sh" 2>/dev/null || \
    warn "Run: bash scripts/fix_gr_satellites.sh after fixing GNU Radio."
}

install_python_venv() {
  log "Creating Python virtualenv at $REPO_DIR/.venv ..."
  python3 -m venv "$REPO_DIR/.venv"
  # shellcheck disable=SC1091
  source "$REPO_DIR/.venv/bin/activate"
  pip install --upgrade pip
  pip install -r "$REPO_DIR/requirements.txt"
  pip install sstv 2>/dev/null || warn "sstv (pysstv) not installed — SSTV decode unavailable."
}

verify_rtlsdr() {
  log "Checking for RTL-SDR dongle ..."
  if rtl_test -t 2>&1 | grep -qi "Found"; then
    ok "RTL-SDR dongle detected."
    return 0
  fi
  warn "No RTL-SDR detected yet."
  warn "Plug in your dongle, then unplug/replug after install (udev rules need a replug)."
  warn "SatTrack will run in dry-run mode until the dongle is seen."
}

main() {
  if [[ "$(uname -s)" != "Linux" ]]; then
    die "System dependency install requires Linux."
  fi

  detect_os
  log "Detected: ${DISTRO_ID:-unknown} (package manager: ${PKG_MGR:-none})"

  case "$PKG_MGR" in
    apt)    install_apt_packages ;;
    dnf)    install_dnf_packages ;;
    yum)    install_dnf_packages ;;
    pacman) install_pacman_packages ;;
    zypper) install_zypper_packages ;;
    *)
      die "Unsupported Linux distro (${DISTRO_ID:-unknown}).

SatTrack supports Debian, Ubuntu, Kali, Raspberry Pi OS, Fedora, Arch, and openSUSE.
Install manually: git, python3, rtl-sdr, sox, kismet, then re-run install.sh."
      ;;
  esac

  setup_rtlsdr_access
  setup_kismet_access
  install_noaa_apt
  bash "$REPO_DIR/scripts/install_meteor_demod.sh" --deps-installed \
    || warn "Meteor live tools unavailable. SatDump will be used if installed."
  install_gr_satellites
  install_python_venv
  verify_rtlsdr
}

main "$@"
