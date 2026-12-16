#!/usr/bin/env bash
# SatTrack — one-shot setup (legacy name; calls the generic system deps installer).
# Prefer: bash scripts/install.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "[*] setup_kali.sh is deprecated — use: bash scripts/install.sh"
echo "[*] Running system dependency installer ..."
exec bash "$SCRIPT_DIR/lib/install_system_deps.sh"
