"""NORAD / Celestrak TLE ingestion.

A cross-platform, importable evolution of the original ``tle_gen.py``:

* fetches GP/TLE data for a list of NORAD catalog IDs from Celestrak
* caches by content hash so we only log "real" updates
* persists TLEs locally so prediction still works if Celestrak is unreachable
* stores everything under a platform-appropriate data directory

The public entry point is :func:`update_tles`, which returns a
``{norad_id: TLE}`` map ready for the registry layer.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import requests

log = logging.getLogger("sattrack.tle")

CELESTRAK_GP_URL = "https://celestrak.org/NORAD/elements/gp.php"
TLE_MIRROR_URL = "https://tle.ivanstanojevic.me/api/tle/{cat}"
USER_AGENT = "SatTrack/3.0 (+https://github.com; tle@local)"


def data_dir() -> Path:
    """Cross-platform writable data directory for caches + TLEs."""
    env = os.environ.get("SATTRACK_DATA")
    if env:
        base = Path(env)
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SatTrack"
    else:
        # Prefer the FHS path if writable (matches the original script), else ~/.
        fhs = Path("/var/lib/sattracker")
        try:
            fhs.mkdir(parents=True, exist_ok=True)
            base = fhs
        except PermissionError:
            base = Path.home() / ".local" / "share" / "sattrack"
    base.mkdir(parents=True, exist_ok=True)
    return base


@dataclass
class TLE:
    norad_id: int
    name: str
    line1: str
    line2: str
    fetched_at: str  # ISO8601 UTC

    @property
    def lines(self) -> List[str]:
        return [self.line1, self.line2]

    @property
    def epoch(self) -> Optional[datetime]:
        """Decode the TLE epoch (cols 19-32 of line 1) into a UTC datetime."""
        try:
            field = self.line1[18:32].strip()
            yy = int(field[0:2])
            day = float(field[2:])
            year = 2000 + yy if yy < 57 else 1900 + yy
            base = datetime(year, 1, 1, tzinfo=timezone.utc)
            from datetime import timedelta

            return base + timedelta(days=day - 1)
        except Exception:
            return None

    @property
    def age_hours(self) -> Optional[float]:
        ep = self.epoch
        if ep is None:
            return None
        return (datetime.now(timezone.utc) - ep).total_seconds() / 3600.0


def _cache_paths(cat: int) -> tuple[Path, Path]:
    d = data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{cat}.hash", d / f"{cat}.tle"


def _hash(lines: Iterable[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _tle_from_lines(cat: int, name: str, line1: str, line2: str) -> Optional[TLE]:
    line1, line2 = line1.strip(), line2.strip()
    if not line1.startswith("1 ") or not line2.startswith("2 "):
        return None
    return TLE(
        norad_id=cat,
        name=name.strip() or f"NORAD {cat}",
        line1=line1,
        line2=line2,
        fetched_at=datetime.now(timezone.utc).isoformat(),
    )


def _download_celestrak_tle(cat: int, timeout: float) -> Optional[TLE]:
    url = f"{CELESTRAK_GP_URL}?CATNR={cat}&FORMAT=TLE"
    connect = min(4.0, timeout)
    r = requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=(connect, timeout),
    )
    r.raise_for_status()
    lines = [ln.strip() for ln in r.text.splitlines() if ln.strip()]
    if len(lines) < 3 or not lines[1].startswith("1 ") or not lines[2].startswith("2 "):
        if lines and "no gp data" in lines[0].lower():
            log.warning("Celestrak has no GP data for %s", cat)
        else:
            log.warning("no valid TLE from Celestrak for %s (got %d lines)", cat, len(lines))
        return None
    return _tle_from_lines(cat, lines[0], lines[1], lines[2])


def _download_mirror_json(cat: int, timeout: float) -> Optional[TLE]:
    url = TLE_MIRROR_URL.format(cat=cat)
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    line1 = data.get("line1") or ""
    line2 = data.get("line2") or ""
    name = data.get("name") or f"NORAD {cat}"
    tle = _tle_from_lines(cat, name, line1, line2)
    if tle is None:
        log.warning("mirror returned invalid TLE for %s", cat)
    else:
        log.info("fetched TLE for %s from mirror (%s)", cat, name)
    return tle


def _download(cat: int, timeout: float = 12.0) -> Optional[TLE]:
    """Prefer the fast mirror; fall back to Celestrak gp.php when needed."""
    sources = (
        ("mirror", lambda: _download_mirror_json(cat, timeout)),
        ("Celestrak", lambda: _download_celestrak_tle(cat, timeout)),
    )
    for source, fetch in sources:
        try:
            tle = fetch()
            if tle is not None:
                return tle
        except Exception as exc:  # noqa: BLE001 - network errors are expected/loggable
            log.warning("fetch failed for %s (%s): %s", cat, source, exc)
    return None


def _load_cached_tle(cat: int) -> Optional[TLE]:
    _, tle_path = _cache_paths(cat)
    if not tle_path.exists():
        return None
    try:
        return TLE(**json.loads(tle_path.read_text(encoding="utf-8")))
    except Exception:
        return None


def _save_cached_tle(tle: TLE) -> None:
    hash_path, tle_path = _cache_paths(tle.norad_id)
    tle_path.write_text(json.dumps(asdict(tle)), encoding="utf-8")
    hash_path.write_text(_hash(tle.lines), encoding="utf-8")


def _fetch_one(cat: int) -> Optional[TLE]:
    fresh = _download(cat)
    if fresh is None:
        cached = _load_cached_tle(cat)
        if cached is not None:
            log.info("using cached TLE for %s (age %.1fh)", cat, cached.age_hours or -1)
        return cached

    hash_path, _ = _cache_paths(cat)
    old_hash = hash_path.read_text(encoding="utf-8").strip() if hash_path.exists() else None
    if old_hash != _hash(fresh.lines):
        log.info("updated TLE: %s (%s)", cat, fresh.name)
    _save_cached_tle(fresh)
    return fresh


def update_tles(norad_ids: Iterable[int], max_workers: int = 8) -> Dict[int, TLE]:
    """Fetch (or fall back to cached) TLEs for ``norad_ids``.

    Returns a ``{norad_id: TLE}`` dict. IDs that have neither a fresh nor a
    cached TLE are omitted (and warned about).
    """
    ids = list(dict.fromkeys(int(x) for x in norad_ids))  # de-dupe, keep order
    out: Dict[int, TLE] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for cat, tle in zip(ids, ex.map(_fetch_one, ids)):
            if tle is not None:
                out[cat] = tle
            else:
                log.error("no TLE available for %s", cat)

    _write_combined_tle(out.values())
    _stamp_update()
    return out


def _write_combined_tle(tles: Iterable[TLE]) -> None:
    out_file = data_dir() / "custom.tle"
    with open(out_file, "w", encoding="utf-8", newline="\r\n") as f:
        for tle in tles:
            f.write(f"{tle.name}\n{tle.line1}\n{tle.line2}\n")


def _stamp_update() -> None:
    stamp = data_dir() / "last_update.txt"
    stamp.write_text(datetime.now(timezone.utc).isoformat() + "\n", encoding="utf-8")


def read_satellites_file(file_path: str | os.PathLike) -> List[int]:
    """Parse a plain ``satellites.txt`` of NORAD IDs (compat with tle_gen.py)."""
    p = Path(file_path)
    if not p.exists():
        raise FileNotFoundError(f"File not found: {p}")
    ids: List[int] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line.isdigit():
            ids.append(int(line))
    return ids
