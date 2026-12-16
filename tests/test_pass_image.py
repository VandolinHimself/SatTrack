"""Offline tests. No test tunes the radio or edits the capture archive."""

import os
import shlex
import shutil
import sys
import tempfile
import threading
import time
import unittest
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from sattrack import capture, pass_image
from sattrack.config import Config


class PassImageTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.config = Config()
        self.config.capture.output_dir = str(self.root)
        self.sat = SimpleNamespace(
            satellite="METEOR-M2 3", freq_mhz=137.9, decoder="satdump", mode="fm",
            pipeline="meteor_m2-x_lrpt", satdump_satellite_number="M2-3",
            aos=datetime.now(timezone.utc), max_elevation_deg=54.5, samplerate=1024000,
        )
        self.folder = self.root / capture._basename(self.sat)
        self.folder.mkdir()
        self.preview = self.folder / pass_image.PREVIEW

    def test_last_complete_preview_then_final_composite(self):
        Image.new("RGB", (400, 24)).save(self.preview)
        channel = self.folder / "MSU-MR" / "channel.png"
        channel.parent.mkdir()
        channel.write_bytes(b"partial PNG")
        (self.folder / "packets.txt").write_text("not an image")
        self.assertEqual(pass_image.best_image(self.folder), self.preview)
        self.assertNotIn(self.preview, capture._find_images(self.folder))
        Image.new("L", (512, 32)).save(channel)
        self.assertEqual(pass_image.best_image(self.folder), channel)
        final = channel.with_name("RGB-123.png")
        Image.new("RGB", (400, 32)).save(final)
        self.assertEqual(pass_image.best_image(self.folder), final)

    def test_instrument_channels_are_scaled_before_conversion(self):
        channel = Image.new("I;16", (3, 1))
        channel.putdata([256, 512, 768])
        frame = pass_image.preview_rgb(channel)
        self.assertEqual(frame.mode, "RGB")
        self.assertEqual(frame.getpixel((0, 0)), (0, 0, 0))
        self.assertAlmostEqual(frame.getpixel((1, 0))[0], 128, delta=1)
        self.assertEqual(frame.getpixel((2, 0)), (255, 255, 255))
        frame = pass_image.preview_rgb(Image.new("I;16", (2048, 1024), 32768), (64, 64))
        self.assertEqual(frame.size, (64, 32))
        self.assertAlmostEqual(frame.getpixel((0, 0))[0], 128, delta=1)

    def test_satdump_crash_is_not_probed_again(self):
        failed = SimpleNamespace(
            stdout="Starting SatDump v2.0.0", stderr="std::out_of_range", returncode=-6,
        )
        with (patch.object(capture, "have", return_value=True),
              patch.object(capture, "is_linux", return_value=True),
              patch.object(capture, "_satdump_ver", None),
              patch.object(capture, "_satdump_start_error", None),
              patch.object(capture.subprocess, "run", return_value=failed) as run):
            self.assertEqual(capture.satdump_version(), (2, 0, 0))
            self.assertFalse(capture.satdump_smoke_test()[0])
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][0], "bash")

    @unittest.skipUnless(sys.platform == "linux", "Linux SDR process groups")
    def test_chatty_recorder_does_not_stall_on_stderr(self):
        output = self.root / "recorder.wav"
        result = capture.CaptureResult(sat_pass=self.sat)
        command = shlex.join([
            sys.executable, "-c",
            "import sys,time,pathlib; sys.stderr.write('x'*1048576); "
            "pathlib.Path(sys.argv[1]).write_bytes(b'a'*2048); time.sleep(10)",
            str(output),
        ])
        stop_at = datetime.now(timezone.utc) + timedelta(seconds=1)
        capture._run_until(command, stop_at, result, output, "replay")
        self.assertTrue(result.ok, result.error)

    def test_does_not_serve_a_link_out_of_the_pass(self):
        secret = self.root / "outside.png"
        Image.new("RGB", (64, 32)).save(secret)
        try:
            (self.folder / "image.png").symlink_to(secret)
        except OSError:
            self.skipTest("symlink creation unavailable")
        self.assertIsNone(pass_image.best_image(self.folder))

    def test_recovers_sox_wav_with_placeholder_length(self):
        source = self.root / "still-growing.wav"
        target = self.root / "snapshot.wav"
        with wave.open(str(source), "wb") as stream:
            stream.setparams((1, 2, 11025, 0, "NONE", "not compressed"))
            stream.writeframes(b"\x01\x03" * 16000)
        with source.open("r+b") as stream:
            stream.seek(40)
            stream.write(b"\x00" * 4)
        pass_image._audio_snapshot(source, target)
        with wave.open(str(target), "rb") as stream:
            self.assertEqual(stream.getnframes(), 16000)
            self.assertEqual(stream.readframes(1), b"\x01\x03")

    def test_worker_updates_after_more_symbols_and_stops_at_los(self):
        source = self.folder / "test.s"
        source.write_bytes(b"x" * 8192)

        def command(src, dest):
            # Exercise a real subprocess and atomic publication with an
            # isolated stand-in that produces one row per KiB received.
            return [sys.executable, "-c",
                    "from PIL import Image; import pathlib,sys; "
                    "h=pathlib.Path(sys.argv[1]).stat().st_size//1024; "
                    "Image.new('RGB',(128,h)).save(sys.argv[2])",
                    str(src), str(dest / "frame.bmp")]

        def wait_for_height(expected):
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                if self.preview.exists():
                    with Image.open(self.preview) as frame:
                        if frame.height == expected:
                            return
                time.sleep(0.05)
            self.fail("preview did not advance")

        with pass_image.preview_images(source, self.folder, command, interval=0.03):
            wait_for_height(8)
            source.write_bytes(b"x" * 16384)
            wait_for_height(16)
        self.assertFalse(any(t.name == "image-preview" for t in threading.enumerate()))
        self.assertEqual(pass_image.best_image(self.folder), self.preview)
        self.assertEqual(capture._find_images(self.folder), [])

    def test_auto_prefers_meteor_tools_without_starting_satdump(self):
        with (patch.object(capture, "have", return_value=True),
              patch.object(capture, "satdump_version", side_effect=AssertionError),
              patch.object(capture, "record_meteor") as record):
            result = capture.record_pass(
                self.config, self.sat, self.sat.aos + timedelta(seconds=900), dry_run=False,
            )
        self.assertEqual(result.backend, "meteor_live")
        self.assertEqual(record.call_args.args[0][-1], "-")
        self.assertIn("137500000", record.call_args.args[0])
        self.assertEqual(record.call_args.kwargs["primary_hz"], 137900000)
        self.assertEqual(record.call_args.args[2:4], (1024000, "oqpsk"))
        self.assertIn("--diff", pass_image.meteor_command(result.symbol_path, self.folder, True))
        self.assertNotIn("--diff", pass_image.meteor_command(result.symbol_path, self.folder, False))

    def test_dual_channel_separation_and_usb_boundaries(self):
        import numpy as np
        from sattrack.meteor_channels import Channelizer, RATE

        for side in (-1, 1):
            t = np.arange(16384) / RATE
            z = 80 * np.exp(2j*np.pi*(side*400000 + 9000)*t)
            raw = np.rint(z.astype(np.complex64).view(np.float32) + 127.5).astype(np.uint8).tobytes()
            splitter = Channelizer(137900000)
            pieces = [splitter.split(raw[i:i+2081]) for i in range(0,len(raw),2081)]
            channels = [b"".join(x) for x in zip(*pieces)]
            self.assertEqual(tuple(channels), Channelizer(137900000).split(raw))
            power = [np.std(np.frombuffer(ch, np.uint8)[128:]) for ch in channels]
            self.assertGreater(power[int(side < 0)], 45)
            self.assertLess(power[int(side > 0)], 2)

    @unittest.skipUnless(
        sys.platform == "linux" and os.getenv("SATTRACK_TEST_WIDEBAND")
        and os.getenv("SATTRACK_TEST_LRPT_WAV") and shutil.which("meteor_demod")
        and shutil.which("meteor_decode"), "optional wideband test needs SciPy and the Meteor replay",
    )
    def test_native_alternate_channel(self):
        # Shift a real pass onto the other channel with a continuously phased
        # 1.024 MS/s source. Exercise both demodulators and the final image.
        player = """
import sys, time, wave, numpy as np
from scipy.signal import resample_poly
with wave.open(sys.argv[1], 'rb') as stream:
    assert stream.getframerate() == 187500
    tone = np.exp(-2j*np.pi*25*np.arange(64)/64)
    for n in range(80):
        x = np.frombuffer(stream.readframes(187500), '<i2').astype('f').view('F') / 256
        z = resample_poly(x, 2048, 375).reshape(-1,64)*tone
        data = np.clip(z.astype('F').view('f')+128,0,255).astype('B')
        sys.stdout.buffer.write(data.tobytes())
time.sleep(90)
"""
        symbols = self.folder / ".live-symbols.s"
        freq = pass_image.record_meteor(
            [sys.executable, "-c", player, os.environ["SATTRACK_TEST_LRPT_WAV"]],
            symbols, 1024000, "qpsk", 27, primary_hz=137900000,
        )
        self.assertEqual(freq, 137100000)
        self.assertFalse((self.folder / ".alternate-symbols.s").exists())
        self.assertTrue(self.preview.is_file())
        self.assertTrue(pass_image.finish_meteor(symbols, self.folder, False).is_file())

    def test_decode_failure_preserves_preview_and_cleans_symbols(self):
        Image.new("RGB", (128, 16)).save(self.preview)
        symbols = self.folder / ".live-symbols.s"
        symbols.write_bytes(b"no lock")
        result = capture.CaptureResult(
            sat_pass=self.sat, backend="meteor_live", ok=True, symbol_path=symbols,
        )
        capture.decode(self.config, result)
        self.assertFalse(symbols.exists())
        self.assertEqual(result.image_paths, [self.preview])
        self.assertEqual(pass_image.best_image(self.folder), self.preview)
        self.assertIsNotNone(result.error)

    def test_short_stream_and_nonzero_exit_still_keep_decoded_lines(self):
        symbols = self.folder / ".live-symbols.s"
        symbols.write_bytes(bytes(17000))
        def partial(cmd, **kwargs):
            Image.new("RGB", (1568, 8), "blue").save(cmd[cmd.index("-o")+1])
            return SimpleNamespace(returncode=1)
        with patch.object(pass_image.subprocess, "run", side_effect=partial):
            product = pass_image.finish_meteor(symbols, self.folder, True)
        self.assertEqual(product.name, "meteor_partial.png")
        with Image.open(product) as img:
            self.assertEqual(img.size, (1568, 8))

    def test_midpass_retry_records_correct_channel_and_interleaving(self):
        (self.folder / "midpass-137100000.cu8").write_bytes(bytes(65536))
        def run(cmd, **kwargs):
            target = Path(cmd[cmd.index("-o")+1])
            if cmd[0] == "meteor_demod":
                self.assertIn("80000", cmd)
                self.assertIn("256000", cmd)
                target.write_bytes(bytes(19000))
            else:
                self.assertIn("--int", cmd)
                self.assertIn("--diff", cmd)
                Image.new("RGB", (1568, 8), "red").save(target)
            return SimpleNamespace(returncode=0)
        with patch.object(pass_image.subprocess, "run", side_effect=run):
            product, hz = pass_image.retry_interleaved(self.folder)
        self.assertEqual(hz, 137100000)
        self.assertEqual(product.name, "meteor_partial.png")

    def test_cadu_snapshot_discards_a_partial_frame(self):
        src = self.folder / "incoming.cadu"
        src.write_bytes(b"x" * 8500)
        sizes = []

        def command(source, dest):
            sizes.append(source.stat().st_size)
            return [sys.executable, "-c", "pass"]

        pass_image._snapshot(src, self.folder, command, threading.Event())
        self.assertEqual(sizes, [8192])
        self.assertEqual(src.stat().st_size, 8500)

    @unittest.skipUnless(
        os.getenv("SATTRACK_TEST_APT_WAV") and shutil.which("noaa-apt"),
        "optional native test needs noaa-apt and an APT recording",
    )
    def test_native_apt_replay(self):
        """Feed two partial recordings through noaa-apt before the WAV closes."""
        recording = Path(os.environ["SATTRACK_TEST_APT_WAV"])
        path = self.root / "growing.wav"
        heights = []
        with recording.open("rb") as audio, path.open("wb") as live:
            for _ in range(2):
                live.write(audio.read(1_102_500))
                live.flush()
                pass_image._snapshot(
                    path, self.folder,
                    lambda src, dest: ["noaa-apt", str(src), "-o", str(dest / "test.png")],
                    threading.Event(),
                )
                with Image.open(self.preview) as frame:
                    heights.append(frame.height)
        self.assertGreater(heights[1], heights[0])

    @unittest.skipUnless(
        sys.platform == "linux" and os.getenv("SATTRACK_TEST_LRPT_WAV")
        and shutil.which("meteor_demod") and shutil.which("meteor_decode"),
        "optional native test needs Meteor tools and an M2 QPSK 16-bit stereo WAV",
    )
    def test_native_lrpt_replay(self):
        """Replay a good M2 recording at ~8x speed with no SDR attached."""
        recording = os.environ["SATTRACK_TEST_LRPT_WAV"]
        with wave.open(recording, "rb") as source:
            rate = source.getframerate()
            self.assertEqual((source.getnchannels(), source.getsampwidth()), (2, 2))
            duration = source.getnframes() / rate / 8 + 1
        symbols = self.folder / ".live-symbols.s"
        player = """
import sys, time, wave
lut = bytes((i + 128) & 255 for i in range(256))
with wave.open(sys.argv[1], 'rb') as stream:
    started = time.monotonic()
    while data := stream.readframes(32768):
        sys.stdout.buffer.write(data[1::2].translate(lut))
        deadline = started + stream.tell() / stream.getframerate() / 8
        time.sleep(max(0, deadline - time.monotonic()))
time.sleep(60)
"""
        pass_image.record_meteor(
            [sys.executable, "-c", player, recording], symbols, rate, "qpsk", duration,
        )
        with Image.open(self.preview) as preview:
            height = preview.height
        self.assertTrue(list((self.folder / ".replay").glob("*.jpg")))
        self.assertEqual(capture._find_images(self.folder), [])
        self.assertGreater(height, 0)
        self.assertLessEqual((self.folder / "live-iq.cu8").stat().st_size, 65536)
        product = pass_image.finish_meteor(symbols, self.folder, False)
        with Image.open(product) as final:
            self.assertGreater(final.height, height)
        self.assertEqual(pass_image.best_image(self.folder), product)


if __name__ == "__main__":
    unittest.main()
