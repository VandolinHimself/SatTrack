import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from sattrack.traffic import TrafficHistory, WEEK


class TrafficTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = TrafficHistory(Path(tmp.name) / "history.db")
        self.base = 1780000000000

    def add(self, offset, online=True, count=1):
        stamp = (self.base + offset) / 1000
        self.store.record(dict(
            online=online, updated_at=datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
            aircraft=[dict(icao=str(i), position_ts=stamp - 2) for i in range(count)]
            + [dict(icao="expired", position_ts=stamp - 60)],
            gui_url="not stored",
        ))

    def test_gaps_empty_frames_and_expiration(self):
        t = self.base
        self.assertEqual(self.store.sessions(), [])
        self.add(0)
        self.add(2000, count=0)
        self.add(4000, online=False)
        self.add(20000, count=4)
        self.assertEqual(self.store.sessions(), [(t, t + 2000), (t + 20000, t + 20000)])
        frames = self.store.frames(t)
        self.assertEqual(frames[0][1], [dict(icao="0", position_ts=t / 1000 - 2, fix_age_s=2)])
        self.assertEqual(frames[1][1], [])
        self.assertEqual(max(self.store.activity(t, t + 20000)), 4)
        self.assertEqual(max(self.store.activity(t, t)), 1)
        self.assertEqual(self.store.frames(t + 60000), [])
        self.add(WEEK + 60000)
        self.assertEqual(self.store.frames(t), [])

    def test_restart_and_duplicate_samples(self):
        self.add(0)
        self.add(0)
        other = TrafficHistory(self.store.path)
        self.assertEqual(len(other.frames(self.base)), 1)
        self.assertEqual(other.sessions(), self.store.sessions())

    def test_paths_follow_fixes_without_crossing_gaps_or_revealing_future_points(self):
        t = self.base

        def record(offset, **locations):
            stamp = datetime.fromtimestamp((t + offset) / 1000, timezone.utc)
            self.store.record(dict(online=True, updated_at=stamp.isoformat(), aircraft=[
                dict(icao=key, lon=lon, lat=30, alt_m=1000) for key, lon in locations.items()
            ]))

        record(0, A=1, B=2)
        record(2000, A=1)
        record(4000, A=3, B=4)
        record(6000, A=5, B=6)
        paths = self.store.paths(t + 4900)
        self.assertEqual(paths["at"], t + 4000)
        self.assertEqual(paths["paths"]["A"]["points"], [[3, 30, 1000], [1, 30, 1000]])
        self.assertEqual(paths["paths"]["B"]["points"], [[4, 30, 1000], [2, 30, 1000]])
        delta = self.store.paths(t + 6000, t + 4000)["paths"]["A"]
        self.assertEqual(delta, {"join": True, "points": [[5, 30, 1000]]})
        record(14000, A=7)
        record(20000, A=8, B=9)
        paths = self.store.paths(t + 20000, t + 6000)["paths"]
        self.assertTrue(paths["A"]["join"])
        self.assertEqual(paths["B"], {"join": False, "points": [[9, 30, 1000]]})
        record(40000, A=10)
        self.assertEqual(self.store.paths(t + 40000)["paths"]["A"]["points"], [[10, 30, 1000]])
        self.assertEqual(self.store.paths(t - 1)["paths"], {})
