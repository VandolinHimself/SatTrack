"""Exercise the real frame writer, archive index and image endpoints together."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from sattrack.config import Config, Satellite
from sattrack.capture import _find_images
from sattrack.pass_image import PREVIEW, _ReplayArchive, best_image
from sattrack.web.pass_archive import PassArchive


class PassArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.config = Config(satellites=[Satellite(57166, "METEOR-M2 3", 137.9, "satdump")])
        self.config.capture.output_dir = str(self.root)
        self.archive = PassArchive(self.config)
        self.folder = self.root / "20261215T120102Z_METEOR_M2_3_39deg"
        self.folder.mkdir()
        self.frame = Image.new("RGB", (1000, 312), "red")
        self.final = self.folder / "meteor_rgb.png"
        status = patch("sattrack.web.pass_archive.read_status", return_value=None)
        self.status = status.start()
        self.addCleanup(status.stop)

    def test_replay_is_bounded_deduplicated_and_not_a_product(self):
        replay = _ReplayArchive(self.folder)
        with patch("sattrack.pass_image._MAX_REPLAY_FRAMES", 2):
            replay.append(self.frame)
            replay.append(self.frame.copy())
            replay.append(Image.new("RGB", (1000, 452), "blue"))
            _ReplayArchive(self.folder).append(Image.new("RGB", (1000, 522), "green"))
        paths = sorted((self.folder / ".replay").glob("*.jpg"))
        self.assertEqual(len(paths), 2)
        self.assertLess(int(paths[0].stem), int(paths[1].stem))
        self.assertTrue(all(0 < p.stat().st_size <= 204800 for p in paths))
        self.assertIsNone(best_image(self.folder))
        self.assertEqual(_find_images(self.folder), [])
        self.frame.save(self.final)
        self.frame.save(self.folder / PREVIEW)
        self.frame.save(self.folder / "waterfall.png")
        detail = self.archive.get_pass(self.folder.name)
        self.assertEqual(detail["image_count"], 1)
        self.assertEqual(detail["frame_count"], 2)
        self.assertEqual(detail["frames"][1]["elapsed_ms"], int(paths[1].stem))
        self.assertEqual(self.archive.list_passes(replays_only=True)["total"], 1)
        for kind, index, size in [("frame", 1, (1000, 452)), ("product", 0, (1000, 312)),
                                  ("thumb", 0, (256, 80))]:
            data = self.archive.image(self.folder.name, kind, index)
            with Image.open(io.BytesIO(data)) as im:
                self.assertEqual(im.size, size)
                self.assertEqual(im.format, "JPEG")

    def test_partial_preview_survives_final_decode_failure_and_respects_live_status(self):
        self.frame.save(self.folder / PREVIEW)
        self.final.write_bytes(b"truncated")
        self.frame.save(self.folder / "spectrum.png")
        self.frame.save(self.folder / ".scratch.png")
        entry = self.archive.get_pass(self.folder.name)
        self.assertTrue(entry["partial"])
        self.assertEqual(entry["image_count"], 1)
        self.assertEqual(entry["products"][0]["label"], "live-preview")
        self.frame.save(self.final)
        self.status.return_value = {"capture_id": self.folder.name, "phase": "decoding"}
        self.assertIsNone(self.archive.get_pass(self.folder.name))
        self.status.return_value = {"phase": "waiting"}
        self.assertEqual(self.archive.list_passes()["total"], 1)
        self.assertFalse(self.archive.get_pass(self.folder.name)["partial"])
        self.assertEqual(self.archive.list_passes(replays_only=True)["total"], 0)
        self.assertIsNone(self.archive.image("../" + self.folder.name, "product", 0))
        for kind, i in [("frame", 0), ("product", -1), ("product", 1), ("../config", 0)]:
            self.assertIsNone(self.archive.image(self.folder.name, kind, i))
        self.final.unlink()
        self.assertIsNone(self.archive.image(self.folder.name, "product", 0))

    def test_old_satellites_filter_sort_and_pagination(self):
        self.frame.save(self.final)
        for name in ("20240607T060000Z_NOAA_19_5deg", "wrong_name", "20240230T231000Z_NOAA_18_22deg"):
            folder = self.root / name
            folder.mkdir()
            self.frame.save(folder / "apt.png")
        self.assertEqual(self.archive.list_passes()["total"], 2)
        self.assertEqual(self.archive.list_passes(limit=1)["items"][0]["id"], self.folder.name)
        self.assertEqual(self.archive.list_passes(offset=1)["items"][0]["satellite"], "NOAA 19")
        for query in ("meteor", "2024-06-07"):
            self.assertEqual(self.archive.list_passes(query=query)["total"], 1)

    def test_separate_recovery_directory_and_unverified_label(self):
        recovered = self.root / "recovered"
        folder = recovered / "20260629T005327Z_NOAA_15_88deg"
        folder.mkdir(parents=True)
        self.frame.save(folder / "APT_unverified.png")
        self.assertEqual(self.archive.list_passes()["total"], 0)
        self.config.capture.recovered_dir = str(recovered)
        archive = PassArchive(self.config)
        self.assertTrue(archive.get_pass(folder.name)["noisy"])
        self.assertIsNotNone(archive.image(folder.name, "thumb", 0))

    def test_writer_failure_does_not_interrupt_capture(self):
        replay = _ReplayArchive(self.folder)
        (self.folder / ".replay").write_bytes(b"not a directory")
        with self.assertLogs("sattrack.pass_image", level="WARNING"):
            replay.append(self.frame)
        self.assertTrue(replay.disabled)
        self.assertFalse(self.final.exists())
