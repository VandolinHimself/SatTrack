"""Rolling history of received ADS-B snapshots. All times are Unix milliseconds."""

import json
import logging
import sqlite3
import zlib
from contextlib import closing
from datetime import datetime

log = logging.getLogger(__name__)
WEEK = 7 * 86400000
GAP = 12000


class TrafficHistory:
    def __init__(self, path):
        self.path = path
        self.cleaned = 0

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=1)
        db.execute("CREATE TABLE IF NOT EXISTS traffic (ms INTEGER PRIMARY KEY, planes INTEGER, body BLOB NOT NULL)")
        # Separate compact time index for browsing without scanning payloads.
        db.execute("CREATE INDEX IF NOT EXISTS timeline ON traffic(ms, planes)")
        return db

    def record(self, feed):
        if not feed.get("enabled", True):
            return
        try:
            stamp = int(datetime.fromisoformat(feed["updated_at"]).timestamp() * 1000)
            clean = stamp - self.cleaned >= 60000
            online = feed.get("online")
            if not online and not clean:
                return
            planes = []
            if online:
                for ac in feed["aircraft"]:
                    age = max(0, stamp / 1000 - (ac.get("position_ts") or stamp / 1000))
                    if age < 60:
                        planes.append(dict(ac, fix_age_s=round(age, 2)))
                body = zlib.compress(json.dumps(planes, separators=(",", ":"), allow_nan=False).encode(), 2)
            with closing(self._connect()) as db, db:
                if clean:
                    db.execute("DELETE FROM traffic WHERE ms < ?", (stamp - WEEK,))
                if online:
                    db.execute("INSERT OR IGNORE INTO traffic VALUES (?, ?, ?)", (stamp, len(planes), body))
            if clean:
                self.cleaned = stamp
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
            log.warning("Could not save traffic history: %s", exc)

    def sessions(self):
        with closing(self._connect()) as db:
            rows = db.execute("""
                WITH gaps AS (
                  SELECT ms, ms - lag(ms) OVER (ORDER BY ms) AS gap FROM traffic INDEXED BY timeline
                ), runs AS (
                  SELECT ms, sum(CASE WHEN gap > ? THEN 1 ELSE 0 END) OVER (ORDER BY ms) AS run FROM gaps
                )
                SELECT min(ms), max(ms) FROM runs GROUP BY run ORDER BY min(ms)
            """, (GAP,))
            return list(rows)

    def activity(self, start, end):
        peaks = [0] * 72
        with closing(self._connect()) as db:
            for bucket, peak in db.execute("""
                SELECT (ms - ?) * 72 / ? AS bucket, max(planes)
                FROM traffic INDEXED BY timeline WHERE ms BETWEEN ? AND ? GROUP BY bucket
            """, (start, end - start + 1, start, end)):
                peaks[bucket] = peak
        return peaks

    def frames(self, start):
        # Include neighboring fixes for interpolation across window boundaries.
        with closing(self._connect()) as db:
            rows = db.execute("SELECT ms, body FROM traffic WHERE ms BETWEEN ? AND ? ORDER BY ms",
                              (start - 30000, start + 150000))
            return [[ms, json.loads(zlib.decompress(body))] for ms, body in rows]
