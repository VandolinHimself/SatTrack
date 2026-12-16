#!/usr/bin/env bash
# Run on the SAME host as cloudflared, or on the SatTrack box — tells you why the public URL 502s.
set -euo pipefail

ORIGIN="${SATTRACK_ORIGIN:-http://127.0.0.1:8082}"
PUBLIC="${SATTRACK_PUBLIC_URL:-https://sattracker.luciuswayne.com}"

echo "=== Origin (must work first) ==="
if curl -sf --max-time 3 "${ORIGIN}/api/health" | tee /tmp/sattrack-health.json; then
  echo "  OK  ${ORIGIN}/api/health"
else
  echo "  FAIL  nothing at ${ORIGIN} — start: python run.py serve --host 0.0.0.0 --port 8082"
  exit 1
fi

echo
echo "=== cloudflared (tunnel connector) ==="
if systemctl is-active --quiet cloudflared 2>/dev/null; then
  echo "  OK  cloudflared is running"
else
  echo "  WARN  cloudflared not running on this machine"
  echo "        If the tunnel runs on another host, run this script THERE instead."
fi

echo
echo "=== Public URL (through Cloudflare) ==="
code=$(curl -sS -o /tmp/sattrack-pub.json -w "%{http_code}" --max-time 15 "${PUBLIC}/api/health" || echo "000")
echo "  HTTP ${code} from ${PUBLIC}/api/health"
head -c 200 /tmp/sattrack-pub.json 2>/dev/null; echo

if [[ "${code}" == "200" ]] && grep -q '"ok"' /tmp/sattrack-pub.json 2>/dev/null; then
  echo "  OK  tunnel reaches SatTrack"
  exit 0
fi

if [[ "${code}" == "502" ]] || [[ "${code}" == "503" ]]; then
  echo
  echo "  FAIL  Cloudflare cannot reach your origin (502/503)."
  echo "        In Zero Trust → Networks → Tunnels → Public Hostname, set:"
  echo "          Hostname : sattracker.luciuswayne.com  (or sattrack.luciuswayne.com)"
  echo "          Service  : HTTP → ${ORIGIN#http://}"
  echo "        The Service URL must match where 'curl ${ORIGIN}/api/health' succeeds."
  echo "        Typical fixes:"
  echo "          • cloudflared on SatTrack box → http://127.0.0.1:8082"
  echo "          • cloudflared on gateway      → http://<SatTrack-LAN-IP>:8082"
  echo "          • open host firewall for :8082 from the tunnel host"
  exit 1
fi

echo "  WARN  unexpected HTTP ${code} — check DNS, Access policies, and tunnel logs:"
echo "        journalctl -u cloudflared -n 50 --no-pager"
