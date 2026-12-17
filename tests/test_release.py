import tempfile
import unittest
from pathlib import Path

from scripts.bump_version import ROOT, release
from sattrack import __version__


class ReleaseTests(unittest.TestCase):
    def test_project_version(self):
        self.assertEqual(release(ROOT), __version__)

    def test_bumps_preserve_history_and_reset_lower_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "VERSION").write_text("1.2.9\n", encoding="utf-8")
            (root / "README.md").write_text("# SatTrack v1.2.9\n", encoding="utf-8")
            log = root / "CHANGELOG.md"
            log.write_text("## v1.2.9 — 2026-01-01\n\n- Initial entry.\n", encoding="utf-8")
            for level, expected in (("patch", "1.2.10"), ("minor", "1.3.0"), ("major", "2.0.0")):
                self.assertEqual(release(root, level, "Test " + level), expected)
                self.assertEqual(release(root), expected)
            self.assertIn("Initial entry.", log.read_text(encoding="utf-8"))
            before = log.read_bytes()
            with self.assertRaises(ValueError):
                release(root, "patch", " ")
            (root / "VERSION").write_text("2.0.1", encoding="utf-8")
            with self.assertRaises(ValueError):
                release(root, "patch", "Example")
            self.assertEqual(log.read_bytes(), before)
