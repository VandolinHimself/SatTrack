#!/usr/bin/env bash
# Build meteor_demod + meteor_decode — METEOR LRPT decode without SatDump.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "$SCRIPT_DIR/lib/common.sh"
if command -v meteor_demod >/dev/null && command -v meteor_decode >/dev/null; then
  echo "[*] Meteor live tools already installed"
  exit 0
fi
if [[ "${1:-}" != --deps-installed ]]; then
  detect_os
  pkg_install gcc make cmake git
fi

base="${METEOR_BUILD_DIR:-/tmp}"
mkdir -p "$base"
build="$(mktemp -d "$base/sattrack-meteor.XXXXXXXX")"
trap 'rm -rf -- "$build"' EXIT

build_tool() {
  local name="$1" revision="$2" options="$3"
  command -v "$name" >/dev/null && return 0
  echo "[*] Building $name ..."
  git init -q "$build/$name"
  git -C "$build/$name" fetch --depth 1 "https://github.com/dbdexter-dev/$name.git" "$revision"
  git -C "$build/$name" checkout --detach FETCH_HEAD
  cmake -S "$build/$name" -B "$build/$name/build" -DCMAKE_BUILD_TYPE=Release "$options"
  cmake --build "$build/$name/build" --target "$name" -j"$(nproc)"
  run_as_root install -m755 "$build/$name/build/$name" "/usr/local/bin/$name"
}

# Native BMP is always supported. SatTrack converts the final composite to PNG.
build_tool meteor_demod bf8f6eb14b1abd952c7ec46b4a9b6e64d4d4d885 -DENABLE_TUI=OFF
build_tool meteor_decode e7ca456ea969dc4834b5544c3789de1dd5d2f663 -DUSE_PNG=OFF

echo "[✓] meteor_demod:  $(meteor_demod --version 2>&1 | head -1 || true)"
echo "[✓] meteor_decode: $(meteor_decode --version 2>&1 | head -1 || true)"
echo "    Decode: python run.py decode-meteor captures/<METEOR_folder>/"
