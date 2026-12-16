"""Progressive satellite images shared by the watcher and the dashboard.

Only the recorder starts decoders. Clients always read the last *complete*
frame, even while a later frame or the final archive is being written.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import json
import logging
import os
import re
import secrets
import select
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterator, Optional

if TYPE_CHECKING:
    from PIL import Image

log = logging.getLogger("sattrack.pass_image")
PREVIEW = "live-preview.jpg"
# A soft, rate-1/2 coded 1024-byte CADU. Used to describe reception only,
# never as a minimum image quality or decoder input length.
LRPT_FRAME_BYTES = 16_384
_FORMATS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
_MAX_IMAGE_BYTES = 96 * 1024 * 1024
_MAX_AUDIO_BYTES = 64 * 1024 * 1024
_MAX_REPLAY_FRAMES = 160
_MAX_FRAME_BYTES = 200 * 1024
_FRAME_NAME = re.compile(r"[0-9]{12}\.jpg")


def image_files(pass_dir: Path) -> Iterator[Path]:
    """Walk visible decoder products only. Never descend into replay storage."""
    if pass_dir.name.startswith(".") or pass_dir.is_symlink() or not pass_dir.is_dir():
        return
    root = pass_dir.resolve()
    for parent, dirs, files in os.walk(pass_dir):
        folder = Path(parent)
        dirs[:] = [d for d in dirs if not d.startswith(".") and not (folder / d).is_symlink()]
        for name in files:
            path = folder / name
            if name.startswith(".") or path.suffix.lower() not in _FORMATS or path.is_symlink():
                continue
            if path.is_file() and path.resolve().is_relative_to(root):
                yield path


def preview_rgb(image: Image.Image, max_size: tuple[int, int] = (2560, 2560)) -> Image.Image:
    """Fit a display image and map 10/12/16-bit instrument values into RGB."""
    from PIL import Image

    if image.width * image.height > 48_000_000:
        raise ValueError("image exceeds preview pixel limit")
    if image.mode.startswith("I;16") or image.mode == "I":
        # Direct conversion to RGB clips every value above 255 to white.
        # Some instruments use only the low ten bits of a 16-bit container.
        channel = image.convert("I")
        low, high = channel.getextrema()
        channel.thumbnail(max_size, Image.Resampling.LANCZOS)
        if high > low:
            scale = 255.0 / (high - low)
            channel = channel.point(lambda value: (value - low) * scale)
        elif high > 255:
            channel = channel.point(lambda value: value / 257.0)
        image = channel.convert("L")
    image.thumbnail(max_size, Image.Resampling.LANCZOS)
    return image.convert("RGB")


@functools.lru_cache(maxsize=128)
def _dimensions(path: Path, size: int, modified: int) -> tuple[int, int]:
    """Validate each file revision once, including its final scanlines."""
    from PIL import Image

    with Image.open(path) as image:
        if image.width * image.height > 48_000_000:
            raise ValueError("image exceeds preview pixel limit")
        image.load()
        return image.size


def best_image(pass_dir: Path) -> Optional[Path]:
    """Pick a complete composite, then a channel, then the last live frame."""
    if not pass_dir.is_dir() or pass_dir.is_symlink():
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    best, rank = None, ()
    for path in image_files(pass_dir):
        try:
            stat = path.stat()
            if not 0 < stat.st_size <= _MAX_IMAGE_BYTES:
                continue
            width, height = _dimensions(path, stat.st_size, stat.st_mtime_ns)
            name = path.stem.lower()
            composite = any(key in name for key in ("rgb", "composite", "natural", "false_color"))
            score = (path.name != PREVIEW, composite, width * height, stat.st_mtime_ns)
            if score > rank:
                best, rank = path, score
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            # A native decoder may be part-way through writing the next frame.
            continue
    return best


class _ReplayArchive:
    """One writer per pass, with at most 31.25 MiB of replay JPEGs."""

    def __init__(self, out: Path):
        self.folder = out / ".replay"
        self.started = time.monotonic()
        self.last_ms = -1
        self.count = 0
        self.seen: set[bytes] = set()
        self.disabled = False

    def _resume(self) -> None:
        # A watcher restart can return to the same pass. Preserve any frames
        # already on disk and count them against the original space budget.
        for path in self.folder.iterdir():
            if not _FRAME_NAME.fullmatch(path.name) or path.is_symlink() or not path.is_file():
                continue
            self.count += 1
            if self.count >= _MAX_REPLAY_FRAMES or path.stat().st_size > _MAX_FRAME_BYTES:
                self.disabled = True
                return
            self.last_ms = max(self.last_ms, int(path.stem))
            self.seen.add(hashlib.sha256(path.read_bytes()).digest())

    def append(self, image: Image.Image) -> None:
        if self.disabled or self.count >= _MAX_REPLAY_FRAMES:
            return
        try:
            self.folder.mkdir(exist_ok=True)
            if self.folder.is_symlink() or self.folder.resolve().parent != self.folder.parent.resolve():
                raise OSError("unsafe replay directory")
            if not self.count:
                self._resume()
                if self.disabled:
                    return
            elapsed_ms = max(self.last_ms + 1, int((time.monotonic() - self.started) * 1000))
            # Smaller rasters keep high-noise swaths within a strict per-frame
            # budget. The displayed preview and the science product are intact.
            from PIL import Image
            frame = image.copy()
            for side, quality in ((1152, 85), (896, 77), (640, 71), (448, 64)):
                frame.thumbnail((side, side), Image.Resampling.LANCZOS)
                buffer = io.BytesIO()
                frame.save(buffer, "JPEG", quality=quality, optimize=True)
                if buffer.tell() <= _MAX_FRAME_BYTES:
                    break
            else:
                return
            data = buffer.getvalue()
            digest = hashlib.sha256(data).digest()
            if digest in self.seen or elapsed_ms >= 10**12:
                return
            target = self.folder / f"{elapsed_ms:012d}.jpg"
            tmp = self.folder / f".{secrets.token_hex(8)}.part"
            try:
                with tmp.open("xb") as out:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
            self.seen.add(digest)
            self.count += 1
            self.last_ms = elapsed_ms
        except Exception as exc:
            # Storage or JPEG errors cannot take down the radio or live image.
            self.disabled = True
            log.warning("Replay recording disabled for this pass: %s", exc)


def _publish(source: Path, target: Path, replay: Optional[_ReplayArchive] = None) -> None:
    """Write only complete frames. Temporary files stay on the target volume."""
    from PIL import Image

    tmp = target.with_name(f".{target.name}.part")
    try:
        with Image.open(source) as image:
            if image.width * image.height > 48_000_000:
                raise ValueError("image exceeds preview pixel limit")
            if target.suffix == ".jpg":
                frame = preview_rgb(image, (1600, 1600))
                frame.save(tmp, "JPEG", quality=91)
            else:
                image.save(tmp, "PNG")
        os.replace(tmp, target)
        if target.suffix == ".jpg" and replay is not None:
            replay.append(frame)
    finally:
        tmp.unlink(missing_ok=True)


def _audio_snapshot(source: Path, dest: Path) -> None:
    """SoX may leave RIFF/data lengths at zero or placeholders until close."""
    with source.open("rb") as stream, wave.open(stream, "rb") as audio:
        # wave locates the first data byte, including extra RIFF chunks.
        size = os.fstat(stream.fileno()).st_size - stream.tell()
        if size <= 0 or size > _MAX_AUDIO_BYTES:
            raise ValueError("invalid size for a satellite audio snapshot")
        with wave.open(str(dest), "wb") as snapshot:
            snapshot.setnchannels(audio.getnchannels())
            snapshot.setsampwidth(audio.getsampwidth())
            snapshot.setframerate(audio.getframerate())
            snapshot.writeframes(stream.read(size))


def meteor_command(source: Path, dest: Path, differential: bool) -> list[str]:
    # BMP is always supported, even when meteor_decode was built without libpng.
    args = ["meteor_decode", "-B", "-q"]
    if differential:
        args.append("--diff")
    return [*args, "-o", str(dest / "composite.bmp"), str(source)]


def finish_meteor(symbols: Path, out: Path, differential: bool) -> Optional[Path]:
    """Decode the final stream at native resolution, after releasing the SDR."""
    if not symbols.stat().st_size:
        return None
    with tempfile.TemporaryDirectory(prefix="sattrack-final-") as workspace:
        scratch = Path(workspace)
        with (out / "meteor_live.log").open("ab") as log_file:
            cmd = meteor_command(symbols, scratch, differential)
            result = subprocess.run(cmd, timeout=180, stdout=log_file, stderr=subprocess.STDOUT)
            product = best_image(scratch)
            if product is None and result.returncode >= 0:
                # A damaged stream can still have a usable individual instrument channel.
                subprocess.run([cmd[0], "--split", *cmd[1:]], timeout=180,
                               stdout=log_file, stderr=subprocess.STDOUT)
                product = best_image(scratch)
        if product:
            target = out / "meteor_rgb.png"
            if product.name != "composite.bmp" or result.returncode:
                target = out / "meteor_partial.png"
            try:
                _publish(product, target)
            except ImportError:
                # Legacy installations can still archive the native BMP until
                # the Python requirements have been refreshed.
                import shutil
                target = out / "meteor_rgb.bmp"
                shutil.copyfile(product, target)
            return target
    return None


def _snapshot(
    source: Path, out: Path, command: Callable[[Path, Path], list[str]],
    stop: threading.Event, replay: Optional[_ReplayArchive] = None,
) -> bool:
    with tempfile.TemporaryDirectory(prefix="sattrack-preview-") as workspace:
        scratch = Path(workspace)
        if source.suffix == ".wav":
            _audio_snapshot(source, scratch / "input.wav")
            source = scratch / "input.wav"
        elif source.suffix == ".cadu":
            # SatDump's instrument reader expects an EOF and complete CADUs.
            size = source.stat().st_size
            if size > 32 * 1024 * 1024:
                return False
            with source.open("rb") as src, (scratch / "input.cadu").open("wb") as dst:
                dst.write(src.read(size - size % 1024))
            source = scratch / "input.cadu"
        with subprocess.Popen(
            command(source, scratch), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ) as proc:
            # One preview at a time, with prompt cancellation at LOS. Native
            # symbol decoders can read the growing stream directly, up to EOF.
            for _ in range(120):
                if proc.poll() is not None:
                    break
                if stop.wait(0.25):
                    break
            if proc.poll() is None:
                proc.kill()
                return False
            if proc.returncode and not best_image(scratch):
                if proc.returncode in (-6, -11, 134, 139):
                    log.warning("Live preview decoder crashed, disabling it for this pass")
                    stop.set()
                return False
        frame = best_image(scratch)
        if frame and not stop.is_set():
            _publish(frame, out / PREVIEW, replay)
            return True
    return False


@contextlib.contextmanager
def preview_images(
    source: Optional[Path], out: Path, command: Callable[[Path, Path], list[str]],
    *, interval: float = 8.0, alternate: Optional[Path] = None,
    on_select: Optional[Callable[[Path], None]] = None,
) -> Iterator[list[Path]]:
    """Follow a growing source without ever blocking acquisition on a decode.

    With no source path, follow the CADU file created by SatDump live.
    Decoder workspaces are outside the archive and disposable on all exits.
    """
    stop = threading.Event()
    replay = _ReplayArchive(out)
    selected: list[Path] = []

    def worker() -> None:
        sizes = {}
        while not stop.wait(interval):
            try:
                # Prefer the configured channel. Once an image has decoded,
                # never splice frames from a different satellite into its pass.
                for path in selected or (source or next(out.glob("*.cadu"), None), alternate):
                    if path is None or not path.is_file() or stop.is_set():
                        continue
                    size = path.stat().st_size
                    if size <= sizes.get(path, 0) or (size < 4096 and path.suffix != ".s"):
                        continue
                    sizes[path] = size
                    if _snapshot(path, out, command, stop, replay):
                        first = not selected
                        selected[:] = [path]
                        if first and on_select:
                            on_select(path)
                        break
            except Exception as exc:
                log.debug("Live image not ready: %s", exc)

    out.mkdir(parents=True, exist_ok=True)
    thread = threading.Thread(target=worker, name="image-preview", daemon=True)
    thread.start()
    try:
        yield selected
    finally:
        stop.set()
        thread.join(timeout=2)


class SignalAudio:
    """Audible amplitude envelope of digital LRPT, independent of packet lock."""
    def __init__(self, stream, rate):
        self.stream = stream
        self.factor = max(1, round(rate / 16000))
        self.pending = b""
        stream.setparams((1, 2, round(rate / self.factor), 0, "NONE", "NONE"))

    def push(self, raw):
        import numpy as np
        raw = self.pending + raw
        width = self.factor * 2
        size = len(raw) // width * width
        self.pending = raw[size:]
        if not size:
            return
        iq = (np.frombuffer(raw, dtype=np.uint8, count=size).astype("f") - 127.5).view("F")
        envelope = np.abs(iq).reshape(-1, self.factor).mean(axis=1)
        pcm = np.clip((envelope - envelope.mean()) * 1200, -32767, 32767)
        self.stream.writeframesraw(pcm.astype("<i2").tobytes())


def _relay_iq(receiver, inputs, output: Path, deadline: float, splitter=None,
              excerpts=(), audio=None) -> None:
    """Feed the demodulator without accumulating raw IQ. Linux SDRs only."""
    from .radio_waterfall import HISTORY, add_row

    last_sample = 0.0
    middle = (time.monotonic() + deadline) / 2
    # A hung decoder or dongle must not hold up the handoff to Kismet.
    for pipe in inputs:
        os.set_blocking(pipe.fileno(), False)
    while time.monotonic() < deadline:
        if not select.select([receiver], [], [], 0.25)[0]:
            continue
        data = os.read(receiver.fileno(), 65536)
        if not data:
            raise OSError("rtl_sdr ended before loss of signal")
        if time.monotonic() - last_sample >= 0.25:
            tmp = output / ".live-iq.part"
            try:
                tmp.write_bytes(data)
                tmp.replace(output / "live-iq.cu8")
                add_row(output / HISTORY, data)
            except OSError as exc:
                log.debug("Unable to publish live IQ: %s", exc)
            last_sample = time.monotonic()
        streams = splitter.split(data) if splitter else (data,)
        if audio:
            try:
                audio.push(streams[0])
            except Exception as exc:
                log.warning("Signal audio disabled: %s", exc)
                audio = None
        # Keep a short, continuous section near the middle of a pass so a
        # different symbol rate can be tested after the SDR has been released.
        # Never block an SDR read on a second disk writer.
        if excerpts and abs(time.monotonic() - middle) <= 6:
            for buf, samples in zip(excerpts, streams):
                remaining = 12 * 256000 * 2 - len(buf)
                if remaining > 0:
                    buf.extend(samples[:remaining])
        for pipe, samples in zip(inputs, streams):
            pending = memoryview(samples)
            while pending and time.monotonic() < deadline:
                if select.select([], [pipe], [], 0.25)[1]:
                    pending = pending[os.write(pipe.fileno(), pending):]


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def retry_interleaved(out: Path) -> tuple[Optional[Path], Optional[int]]:
    """Try the 80 ksym/s interleaved mode on actual, channelized station IQ."""
    from .meteor_channels import CHANNELS

    with tempfile.TemporaryDirectory(prefix="sattrack-retry-") as workspace:
        scratch = Path(workspace)
        for hz in CHANNELS:
            raw = out / f"midpass-{hz}.cu8"
            if raw.is_symlink() or not raw.is_file() or not 0 < raw.stat().st_size <= 6144000:
                continue
            sym = scratch / f"{hz}.s"
            with (out / "meteor_live.log").open("ab") as diagnostics:
                subprocess.run(["meteor_demod", "--bps", "8", "-s", "256000", "-m", "oqpsk",
                                "-r", "80000", "-B", "-q", "-o", str(sym), str(raw)],
                               stdout=diagnostics, stderr=subprocess.STDOUT, timeout=25)
                if not sym.exists() or not sym.stat().st_size:
                    continue
                cmd = meteor_command(sym, scratch, True)
                subprocess.run([cmd[0], "--int", *cmd[1:]], stdout=diagnostics,
                               stderr=subprocess.STDOUT, timeout=25)
            frame = best_image(scratch)
            if frame:
                target = out / "meteor_partial.png"
                _publish(frame, target)
                return target, hz
    return None, None


def record_meteor(
    receiver: list[str], symbols: Path, rate: int, mode: str, duration: float,
    *, primary_hz: Optional[int] = None,
) -> Optional[int]:
    """One SDR, with optional independent demodulators for both LRPT channels."""
    from .meteor_channels import CENTER, DECIMATION, Channelizer

    out = symbols.parent
    out.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + duration
    splitter = Channelizer(primary_hz) if primary_hz else None
    alternate = out / ".alternate-symbols.s" if splitter else None
    channels = {symbols: primary_hz or (int(receiver[receiver.index("-f")+1]) if "-f" in receiver else None)}
    if alternate:
        channels[alternate] = 2*CENTER - primary_hz
        rate //= DECIMATION
    demod = [
        "meteor_demod", "--bps", "8", "-s", str(rate), "-m", mode,
        "-r", "72000", "-B", "-q", "-o",
    ]
    report = out / "lrpt.json"
    def publish(sizes, selected):
        tmp = out / ".lrpt.part"
        tmp.write_text(json.dumps({"channels_hz": list(channels.values()),
                                   "symbol_bytes": sizes, "selected_hz": selected}), encoding="utf-8")
        tmp.replace(report)

    with (out / "meteor_live.log").open("wb") as diagnostics, contextlib.ExitStack() as stack:
        def start(command, **kwargs):
            proc = stack.enter_context(subprocess.Popen(command, stderr=diagnostics, **kwargs))
            stack.callback(_stop, proc)
            return proc

        if alternate:
            stack.callback(alternate.unlink, missing_ok=True)
        publish([], None)
        decoders = [start([*demod, str(path), "-"], stdin=subprocess.PIPE,
                          stdout=subprocess.DEVNULL) for path in channels]
        radio = start(receiver, stdout=subprocess.PIPE)
        command = lambda src, dest: meteor_command(src, dest, mode == "oqpsk")
        with preview_images(symbols, out, command, alternate=alternate,
                            on_select=lambda p: publish([], channels[p])) as selected:
            excerpts = [bytearray() for _ in channels] if splitter and mode == "oqpsk" else []
            with contextlib.ExitStack() as sound:
                audio = None
                path = out / ".monitor.wav"
                try:
                    path.unlink(missing_ok=True)
                    handle = sound.enter_context(path.open("xb"))
                    audio = SignalAudio(sound.enter_context(wave.open(handle, "wb")), rate)
                except OSError as exc:
                    log.warning("Signal audio unavailable: %s", exc)
                try:
                    _relay_iq(radio.stdout, [d.stdin for d in decoders], out, deadline, splitter, excerpts, audio)
                finally:
                    if audio:
                        with contextlib.suppress(OSError, wave.Error):
                            sound.close()
                        with contextlib.suppress(OSError):
                            path.unlink(missing_ok=True)
            _stop(radio)
            for decoder in decoders:
                decoder.stdin.close()
                if decoder.wait(timeout=5) != 0:
                    raise OSError("meteor_demod failed, see meteor_live.log")
        sizes = {p: p.stat().st_size for p in channels}
        winner = selected[0] if selected else max(sizes, key=sizes.get)
        # If both receivers locked very late, verify the preferred stream
        # before discarding the other one. Noise can also trigger the PLL.
        if alternate and not selected and min(sizes.values()) > 0:
            for path in channels:
                if _snapshot(path, out, command, threading.Event()):
                    winner = path
                    break
        if winner != symbols:
            winner.replace(symbols)
        frequency = channels[winner] if selected or sizes[winner] >= LRPT_FRAME_BYTES else None
        publish(list(sizes.values()), frequency)
        if not selected:
            for hz, buf in zip(channels.values(), excerpts):
                if buf:
                    try:
                        with (out / f"midpass-{hz}.cu8").open("xb") as sample:
                            sample.write(buf)
                    except OSError as exc:
                        log.warning("Cannot retain the mid-pass sample: %s", exc)
        return frequency
