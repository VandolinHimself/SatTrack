#!/usr/bin/env bash
# Copy web dashboard files to the Kali ground-station repo.
# Usage (from repo root on a machine that can ssh to lucius):
#   bash scripts/sync_dashboard_to_kali.sh
#   REMOTE=root@lucius DEST=/home/jellyboy/MCP-Kali/SatTrack bash scripts/sync_dashboard_to_kali.sh

set -euo pipefail
REMOTE="${REMOTE:-root@lucius}"
DEST="${DEST:-/home/jellyboy/MCP-Kali/SatTrack}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "Syncing dashboard from $ROOT -> $REMOTE:$DEST"

rsync -av --relative --exclude='__pycache__/' --exclude='*.pyc' \
  "$ROOT/./sattrack/" \
  "$ROOT/./scripts/update_aircraft_registry.py" \
  "$ROOT/./scripts/build_aircraft_models.py" \
  "$ROOT/./scripts/build_satellite_models.py" \
  "$ROOT/./scripts/install_meteor_demod.sh" \
  "$ROOT/./scripts/satdump.sh" \
  "$ROOT/./scripts/lib/" \
  "$ROOT/./VERSION" \
  "$ROOT/./CHANGELOG.md" \
  "$ROOT/./scripts/bump_version.py" \
  "$ROOT/./run.py" \
  "$ROOT/./requirements.txt" \
  "$ROOT/./README.md" \
  "$REMOTE:$DEST/"

echo "Done. On lucius run:"
echo "  cd $DEST && .venv/bin/python -m pip install -r requirements.txt"
echo "  bash scripts/install_meteor_demod.sh"
echo "  # Between passes, restart both services to load the new recorder and dashboard."
echo "  sudo systemctl restart satwatch sattrack-serve"
