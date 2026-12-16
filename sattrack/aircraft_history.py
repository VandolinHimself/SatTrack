"""Summarize ADS-B type counts from SatTrack, retained Kismet devices or .kismet files."""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import threading
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Iterable, Iterator, Optional

from .aircraft_registry import type_catalog
from .tle import data_dir

log = logging.getLogger("sattrack.aircraft")
_lock = threading.Lock()
_last_sample = -1
_DATABASE = "aircraft-types.db"


def record_sample(codes: Iterable[Optional[str]]) -> None:
    """Count one map snapshot per minute. No addresses, positions or flight logs."""
    global _last_sample
    minute = int(time.time() // 60)
    with _lock:
        if minute == _last_sample:
            return
        counts = Counter(code or "UNKNOWN" for code in codes)
        if not counts:
            return
        _last_sample = minute
        try:
            with closing(sqlite3.connect(data_dir() / _DATABASE, timeout=0.1)) as db, db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS type_counts "
                    "(type_code TEXT PRIMARY KEY, observations INTEGER NOT NULL)"
                )
                db.executemany(
                    "INSERT INTO type_counts VALUES (?, ?) ON CONFLICT(type_code) "
                    "DO UPDATE SET observations = observations + excluded.observations",
                    counts.items(),
                )
        except (OSError, sqlite3.Error) as exc:
            # Read-only installations should still receive live tracks.
            log.warning("Could not save aircraft counts: %s", exc)


def saved_counts() -> Counter:
    path = data_dir() / _DATABASE
    if not path.is_file():
        return Counter()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return Counter(dict(db.execute("SELECT type_code, observations FROM type_counts")))


def _archive_devices(path: Path) -> Iterator[dict]:
    # Only open completed captures. Immutable mode also avoids sidecar files.
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute(
            "SELECT device FROM devices WHERE upper(phyname) IN ('ADSB', 'ADS-B')"
        )
        for (raw,) in rows:
            try:
                dev = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if isinstance(dev, dict):
                yield dev


def _retained_devices(config: Optional[Path]) -> list:
    """Kismet's read-only device view supports field selection via POST."""
    from .config import load_config
    from .kismet_adsb import _auth_params, _http_session

    cfg = load_config(config).kismet
    if not cfg.enabled or not cfg.url:
        raise ValueError("Kismet is disabled in this configuration")
    session = _http_session(cfg)
    auth, cookies = _auth_params(cfg)
    fields = ["adsb.device/adsb.device.icao"]
    # Give the two schema versions distinct aliases. Missing Kismet fields
    # otherwise overwrite a valid model with 0 when the leaf names coincide.
    for alias, path in (("legacy", "kismet.adsb.icao_record"), ("current", "adsb.device.icao_record")):
        for field in ("type", "model"):
            fields.append([f"adsb.device/{path}/adsb.icao.{field}", f"{alias}_{field}"])
    response = session.post(
        cfg.url.rstrip("/") + "/devices/views/phy-ADSB/devices.json",
        json={"fields": fields}, auth=auth, cookies=cookies, timeout=cfg.timeout_seconds,
        allow_redirects=False,
    )
    response.raise_for_status()
    devices = response.json()
    if not isinstance(devices, list):
        raise ValueError("Expected a Kismet ADS-B device list")
    return [
        {
            "adsb.device.icao": dev.get("adsb.device.icao"),
            "adsb.icao.type": dev.get("current_type") or dev.get("legacy_type"),
            "adsb.icao.model": dev.get("current_model") or dev.get("legacy_model"),
        }
        for dev in devices if isinstance(dev, dict)
    ]


def count_devices(devices: Iterable[dict]) -> Counter:
    from .kismet_adsb import _aircraft_identity

    counts = Counter()
    for dev in devices:
        if isinstance(dev, dict):
            _, info, _, _ = _aircraft_identity(dev)
            counts[info.code or "UNKNOWN"] += 1
    return counts


def main() -> None:
    import requests

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, nargs="*", help="Closed .kismet files or log directories")
    parser.add_argument("--kismet", action="store_true", help="Read the configured server's retained devices")
    parser.add_argument("--config", type=Path, help="SatTrack config file for --kismet")
    args = parser.parse_args()
    if args.kismet and args.logs:
        parser.error("Select one source, --kismet or archived logs.")
    try:
        if args.kismet:
            counts = count_devices(_retained_devices(args.config))
            label = "retained ADS-B devices"
        elif args.logs:
            paths = {p.resolve() for path in args.logs
                     for p in (path.rglob("*.kismet") if path.is_dir() else [path])}
            if not paths:
                parser.error("No .kismet files found.")
            counts = count_devices(dev for path in sorted(paths) for dev in _archive_devices(path))
            label = "ADS-B device records across logs"
        else:
            counts = saved_counts()
            label = "aircraft observations in one-minute map samples"
    except requests.RequestException as exc:
        # Request URLs can include Kismet credentials.
        parser.error(f"Kismet request failed ({type(exc).__name__}).")
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))

    print(f"{sum(counts.values())} {label}")
    for code, count in counts.most_common():
        name = type_catalog().get(code, [""])[0]
        print(f"{count:7}  {code:7}  {name}")
    print("Aircraft types (c) Mictronics, ODC-By 1.0 - https://github.com/Mictronics/aircraft-database")


if __name__ == "__main__":
    main()
