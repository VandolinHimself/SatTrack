"""Replays of watcher transitions, without SDR hardware, files or a network."""

import io
import json
import os
import struct
import tempfile
import unittest
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from sattrack.config import Config, Satellite
from sattrack.live import ground_track, satellite_now
from sattrack.predict import Pass
from sattrack.registry import RegistryEntry
from sattrack.status_store import normalize_watcher_status, read_status, watcher_lease, write_status
from sattrack.tle import TLE
from sattrack.watcher import Watcher
from sattrack.web.pass_monitor import PassMonitor, waveform


class MonitorTests(unittest.TestCase):
    def test_live_audio(self):
        path = self.folder.with_suffix(".wav")
        self.audio(path)
        with patch("sattrack.web.pass_monitor.read_status", return_value=dict(self.status, backend="rtl_fm")) as status:
            read = lambda cursor: self.monitor.audio(self.capture_id, cursor)
            data, rate, cursor, signal = read(-1)
            self.assertEqual((len(data), rate, cursor, signal), (11024, 11025, 22050, False))
            self.assertIsNone(read(cursor))
            with path.open("ab") as stream:
                stream.write(b"\x01\x02")
            self.assertEqual(read(cursor)[0], b"\x01\x02")
            for change in (dict(phase="complete"), dict(capture_id="another"), dict(dry_run=True)):
                status.return_value = dict(self.status, **change)
                self.assertIsNone(read(-1))

    def test_live_signal(self):
        from sattrack.pass_image import SignalAudio
        self.folder.mkdir(exist_ok=True)
        with wave.open(str(self.folder / ".monitor.wav"), "wb") as stream:
            audio = SignalAudio(stream, 256000)
            audio.push((b"\x90\x80" * 16 + b"\xa0\x80" * 16) * 4096)
            with patch("sattrack.web.pass_monitor.read_status", return_value=dict(self.status, backend="meteor_live")):
                data, rate, _, signal = self.monitor.audio(self.capture_id, -1)
                self.assertEqual((rate, signal), (16000, True))
                self.assertTrue(any(data))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fm = Satellite(27607, "SO-50", 436.795, "fm")
        self.met = Satellite(57166, "METEOR-M2 3", 137.9, "satdump", samplerate=1024000)
        self.cfg = Config(satellites=[self.fm, self.met])
        self.cfg.capture.output_dir = str(self.root)
        self.cfg.capture.dry_run = False
        self.monitor = PassMonitor(self.cfg)
        self.capture_id = "20260101T235900Z_METEOR_M2_3_33deg"
        self.metadata = {
            "aos": "2026-01-01T23:59:00+00:00", "satellite": self.met.name,
            "freq_mhz": self.met.freq_mhz, "decoder": "satdump", "max_elevation_deg": 33.0,
        }
        self.status = {"phase": "recording", "active_pass": self.metadata,
                       "capture_id": self.capture_id}
        self.folder = self.root / self.capture_id

    def read(self, status=None):
        with patch("sattrack.web.pass_monitor.read_status", return_value=status):
            self.monitor._next = 0  # step past the per-client debounce
            return self.monitor.snapshot()

    @staticmethod
    def audio(path, frames=22050):
        with wave.open(str(path), "wb") as f:
            f.setparams((1, 2, 11025, 0, "NONE", "not compressed"))
            f.writeframes(struct.pack("<hh", -16384, 16384) * (frames // 2))

    def test_sox_header_is_still_open_and_waveform_advances(self):
        path = self.root / "audio.wav"
        self.audio(path)
        with path.open("r+b") as f:
            f.seek(4)
            f.write(b"\0" * 4)
            f.seek(40)
            f.write(b"\0" * 4)
        first = waveform(path)
        self.assertEqual(first["peaks"], [-512, 512] * 360)
        self.assertAlmostEqual(first["dbfs"], -6.0)
        with path.open("ab") as f:
            f.write(b"\0\0" * 44100 + b"\0")
        second = waveform(path)
        self.assertGreater(second["offset"], first["offset"])
        self.assertLessEqual(second["seconds"], 3)
        self.assertEqual(set(second["peaks"]), {0})
        self.assertEqual(second["dbfs"], -120.0)

    def test_partial_headers_and_stubs_do_not_invent_a_signal(self):
        path = self.root / "broken.wav"
        for raw in (b"", b"RIFF", b"DRY-RUN", b"RIFF\0\0\0\0WAVEfmt "):
            path.write_bytes(raw)
            self.assertIsNone(waveform(path))
        self.audio(path, 0)
        self.assertIsNone(waveform(path))

    def test_preview_final_hold_and_new_pass(self):
        self.folder.mkdir()
        raw = self.folder / "live-iq.cu8"
        raw.write_bytes(bytes([0, 128, 255, 128]) * 2048)
        first = self.read(self.status)
        self.assertIsNone(first["image"])
        diagnostic = self.monitor.image(first["waterfall"])
        self.assertEqual(Image.open(io.BytesIO(diagnostic)).size, (512, 220))
        self.assertEqual(first["wave"]["rate"], 1024000)
        self.assertEqual(first["wave"]["peaks"][:2], [-1024, 1016])
        preview = self.folder / "live-preview.jpg"
        Image.new("RGB", (256, 20), "blue").save(preview)
        rev = self.read(self.status)["image"]
        self.assertIsNone(self.read(self.status)["waterfall"])
        self.assertIsNone(self.monitor.image(first["waterfall"]))
        self.assertIsNotNone(rev)
        self.assertIsNone(self.monitor.image("../config.json"))
        self.assertEqual(Image.open(io.BytesIO(self.monitor.image(rev))).size, (256, 20))
        preview.write_bytes(b"partial")
        self.assertEqual(self.read(self.status)["image"], rev)
        final = self.folder / "meteor_rgb.png"
        Image.new("RGB", (256, 100), "red").save(final)
        done = self.read({**self.status, "phase": "decoding"})
        self.assertNotEqual(done["image"], rev)
        self.assertIsNone(done["wave"])
        self.assertIsNone(self.monitor.image(rev))
        for phase in ("handoff", "waiting", "idle", "offline"):
            held = self.read({"phase": phase, "active_pass": {"satellite": self.fm.name}})
            self.assertEqual(held["image"], done["image"])
            self.assertEqual(held["phase"], "complete")
        self.monitor = PassMonitor(self.cfg)
        self.assertEqual(self.read()["image"], done["image"])
        new = "20260102T010000Z_SO_50_17deg"
        current = {"phase": "recording", "capture_id": new,
                   "active_pass": {"decoder": "fm", "satellite": self.fm.name}}
        self.assertIsNone(self.read(current)["image"])
        self.assertIsNone(self.monitor.image(done["image"]))
        self.audio(self.root / f"{new}.wav")
        self.assertIsNotNone(self.read(current)["wave"])

    def test_empty_archive_dry_run_and_invalid_id(self):
        self.folder.mkdir()
        (self.folder / "decoded_DRYRUN.txt").write_text("stub")
        self.folder.with_suffix(".wav").write_text("DRY-RUN")
        self.assertIsNone(self.read())
        self.assertIsNone(self.read({**self.status, "dry_run": True}))
        self.assertIsNone(self.read({**self.status, "capture_id": "../other"}))

    def test_single_recorder_and_legacy_status_conflict(self):
        with patch("sattrack.status_store.data_dir", return_value=self.root):
            with watcher_lease(self.root) as owner:
                self.assertTrue(owner)
                with watcher_lease(self.root) as duplicate:
                    self.assertFalse(duplicate)
                write_status(self.status)
                (self.root / "status.json").write_text('{"phase":"waiting"}')
                self.assertEqual(read_status()["phase"], "recording")
                self.assertEqual(read_status()["watcher_pid"], os.getpid())
                write_status({"phase": "handoff", "last_capture": self.metadata})
                self.assertEqual(read_status()["phase"], "handoff")
            with watcher_lease(self.root) as replacement:
                self.assertTrue(replacement)

    def test_lrpt_reception_tracks_real_symbols_and_final_result(self):
        self.folder.mkdir()
        report = self.folder / "lrpt.json"
        info = {"channels_hz": [137900000, 137100000], "symbol_bytes": []}
        report.write_text(json.dumps(info))
        first = self.read(self.status)["lrpt"]
        self.assertEqual(first["state"], "acquiring")
        self.assertEqual(first["channels_mhz"], [137.9, 137.1])
        alt = self.folder / ".alternate-symbols.s"
        alt.write_bytes(bytes(65536))
        self.assertEqual(self.read(self.status)["lrpt"]["state"], "symbols")
        alt.unlink()
        for sizes, state in [([], "failed"), ([0, 0], "no_lock"), ([0, 65536], "no_packets")]:
            report.write_text(json.dumps(dict(info, symbol_bytes=sizes)))
            self.assertEqual(self.read()["lrpt"]["state"], state)
        report.write_text(json.dumps(dict(info, selected_hz=137100000)))
        Image.new("RGB", (128, 64), "blue").save(self.folder / "live-preview.jpg")
        received = self.read(self.status)["lrpt"]
        self.assertEqual(received["selected_mhz"], 137.1)
        self.assertEqual(received["state"], "image")

    def test_exact_file_id_not_recomputed_from_rounded_elevation(self):
        watcher = Watcher(self.cfg, self.root / "test.db")
        now = datetime.now(timezone.utc)
        sat = self.fm
        p = Pass(sat.name, sat.norad_id, sat.freq_mhz, sat.decoder, now,
                 now + timedelta(minutes=10), now + timedelta(minutes=5), 32.51, 0, 180)
        watcher._phase = "recording"
        watcher._active_pass = p
        watcher._record_started = now
        state = watcher._status_payload()
        self.assertEqual(state["active_pass"]["max_elevation_deg"], 32.5)
        self.assertTrue(state["capture_id"].endswith("_33deg"))
        self.audio(self.root / (state["capture_id"] + ".wav"))
        self.assertEqual(self.read(state)["wave"]["channel"], "Audio")

    def test_los_does_not_override_active_decoder_but_heartbeat_expiry_does(self):
        now = datetime.now(timezone.utc)
        for phase in ("recording", "decoding"):
            state = {"active_pass": {"los": (now - timedelta(seconds=5)).isoformat()},
                     "phase": phase, "updated_at": now.isoformat()}
            self.assertEqual(normalize_watcher_status(state)["phase"], phase)
            state["updated_at"] = (now - timedelta(minutes=2)).isoformat()
            self.assertIsNone(normalize_watcher_status(state))

    def test_globe_tracks_use_orbital_height(self):
        tle = TLE(57166, self.met.name,
                  "1 57166U 23091A   26349.58519571 -.00000019  00000+0  10357-4 0  9995",
                  "2 57166  98.5851  40.6187 0004090  19.1039 341.0293 14.24058613180336",
                  "2026-12-16T00:00:00+00:00")
        entry = RegistryEntry(self.met, tle)
        now = datetime(2026, 12, 16, tzinfo=timezone.utc)
        position = satellite_now(entry, self.cfg, now)
        path = ground_track(entry, minutes_past=0, minutes_future=2, at=now)
        self.assertGreater(position["alt_km"], 700)
        self.assertTrue(0 <= position["heading_deg"] < 360)
        self.assertAlmostEqual(path[0]["alt_km"], position["alt_km"])
        self.assertTrue(all(700 < point["alt_km"] < 1000 for point in path))


if __name__ == "__main__":
    unittest.main()
