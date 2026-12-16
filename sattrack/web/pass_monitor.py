"""Last-pass media, shared by all web clients without exposing the capture tree."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import re
import struct
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..capture import _slug
from ..config import Config
from ..pass_image import LRPT_FRAME_BYTES, best_image
from ..radio_waterfall import HISTORY, waterfall
from ..status_store import read_status

log = logging.getLogger("sattrack.monitor")
_CAPTURE = re.compile(r"(?P<stamp>\d{8}T\d{6}Z)_(?P<name>\w+)_\d{1,2}deg")
_BINS = 360
_MAX_READ = 512 * 1024


def _pcm_format(f):
    """Find PCM samples even before SoX patches the RIFF and data lengths."""
    head = f.read(12)
    if head[:4] != b"RIFF" or head[8:] != b"WAVE":
        return None
    fmt = None
    while f.tell() < 65536:
        chunk = f.read(8)
        if len(chunk) != 8:
            return None
        kind, size = struct.unpack("<4sI", chunk)
        start = f.tell()
        if kind == b"data":
            return (start, *fmt) if fmt else None
        if kind == b"fmt " and size >= 16:
            encoding, channels, rate, _, _, bits = struct.unpack("<HHIIHH", f.read(16))
            if encoding != 1 or bits != 16 or channels not in (1, 2) or not 0 < rate <= 8_000_000:
                return None
            fmt = (channels, rate)
        f.seek(start + size + size % 2)
    return None


def waveform(path: Path, raw_rate: int | None = None) -> dict | None:
    """Min/max bins from a bounded tail. Never ship audio or raw I/Q to the UI."""
    with path.open("rb") as f:
        if raw_rate:
            start, channels, rate, width = 0, 2, raw_rate, 1
        else:
            fmt = _pcm_format(f)
            if not fmt:
                return None
            start, channels, rate = fmt
            width = 2
        frame_size = width * channels
        frames = (f.seek(0, 2) - start) // frame_size
        count = min(frames, rate * 3, _MAX_READ // frame_size)
        if count < _BINS:
            return None
        count -= count % _BINS
        f.seek(start + (frames - count) * frame_size)
        raw = f.read(count * frame_size)
    if len(raw) != count * frame_size:
        return None
    if raw_rate:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.int16) - 128) * 256
    else:
        samples = np.frombuffer(raw, dtype="<i2")
    # Keep both polarities of narrow peaks. For I/Q use the in-phase channel
    # instead of interleaving unrelated points or averaging opposite phases.
    bins = samples[::channels].reshape(_BINS, -1)
    peaks = np.column_stack((bins.min(axis=1), bins.max(axis=1)))
    rms = float(np.sqrt(np.mean(np.square(bins.astype(np.float32))))) / 32768
    return {
        "peaks": (peaks.astype(np.int32) >> 5).ravel().tolist(),
        "dbfs": round(20 * math.log10(max(rms, 1e-6)), 1),
        "rate": rate,
        "seconds": round(count / rate, 3),
        "offset": frames,
        "channel": "I/Q · I" if channels == 2 else "Audio",
    }


class PassMonitor:
    """Read just the active or most recent pass, independent of Kismet latency."""

    def __init__(self, config: Config):
        self.config = config
        self.root = config.resolve_output_dir().resolve()
        self._lock = threading.Lock()
        self._last = None
        self._snapshot = None
        self._next = 0.0
        self._scan_at = 0.0
        self._image = self._wave = None
        self._image_key = self._wave_key = None
        self._signal = self._signal_key = None

    def _discover(self) -> dict | None:
        # Older watchers have no last_capture. A single shallow listing also
        # restores the latest pass when both services restart between passes.
        self._scan_at = time.monotonic() + 30
        names = {_slug(s.name): s for s in self.config.satellites}
        for p in sorted(self.root.iterdir(), reverse=True, key=lambda p: p.name):
            base = p.name.removesuffix(".wav").removesuffix("_iq")
            m = _CAPTURE.fullmatch(base)
            if not m or m["name"] not in names or p.is_symlink():
                continue
            if p.suffix == ".wav":
                with p.open("rb") as f:
                    if f.read(4) != b"RIFF":  # also skip dry-run stubs
                        continue
            elif not p.is_dir() or (p / "decoded_DRYRUN.txt").exists():
                continue
            sat = names[m["name"]]
            try:
                aos = datetime.strptime(m["stamp"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            return {"capture_id": base, "satellite": sat.name, "freq_mhz": sat.freq_mhz,
                    "aos": aos.isoformat(), "decoder": sat.decoder}
        return None

    def _capture(self, status: dict):
        live = status.get("phase") in ("recording", "decoding") and status.get("active_pass")
        if live and not status.get("dry_run"):
            current = dict(status["active_pass"])
            if status.get("capture_id"):
                current["capture_id"] = status["capture_id"]
            else:  # older watcher
                stamp = datetime.fromisoformat(current["aos"].replace("Z", "+00:00"))
                stamp = stamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                current["capture_id"] = (
                    f"{stamp}_{_slug(current['satellite'])}_{round(current['max_elevation_deg'])}deg"
                )
            self._last = current
            return current, status["phase"]
        if status.get("last_capture"):
            self._last = status["last_capture"]
        elif time.monotonic() >= self._scan_at:
            # A read-only dashboard on a shared archive may not have access
            # to the remote watcher's heartbeat. Pick up later passes too.
            newest = self._discover()
            if newest and (not self._last or newest["capture_id"] > self._last["capture_id"]):
                self._last = newest
        return self._last, "complete"

    def _allowed(self, path: Path) -> bool:
        return path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(self.root)

    def _read_image(self, folder: Path):
        if not folder.is_dir() or folder.is_symlink() or not folder.resolve().is_relative_to(self.root):
            return
        try:
            from PIL import Image
            from ..pass_image import preview_rgb
        except ImportError:
            return
        path = best_image(folder)
        if not path or not self._allowed(path):
            return
        st = path.stat()
        key = (path, st.st_mtime_ns, st.st_size)
        if key == self._image_key:
            return
        # Serve only a verified raster, never arbitrary files or their metadata.
        # Keep the last good frame while the decoder is replacing its output.
        try:
            with Image.open(path) as src:
                if src.width * src.height > 48_000_000:
                    return
                buf = io.BytesIO()
                preview_rgb(src).save(buf, "JPEG", quality=93, subsampling=0)
        except (OSError, Image.DecompressionBombError, ValueError):
            return
        frame = buf.getvalue()
        revision = hashlib.sha256(frame).hexdigest()[:24]
        self._image = (revision, frame, path.name in ("live-preview.jpg", "meteor_partial.png"))
        self._image_key = key

    def _read_signal(self, folder: Path):
        for path in (folder / HISTORY, folder / "live-iq.cu8", folder / (folder.name + ".cu8")):
            if not self._allowed(path):
                continue
            st = path.stat()
            key = (path, st.st_size, st.st_mtime_ns)
            if key == self._signal_key:
                return
            frame = waterfall(path)
            if frame:
                self._signal = (hashlib.sha256(frame).hexdigest()[:24], frame)
                self._signal_key = key
                return

    def _read_wave(self, folder: Path, rate: int):
        for path in (folder.with_suffix(".wav"), self.root / f"{folder.name}_iq.wav",
                     folder / "live-iq.cu8", folder / f"{folder.name}.cu8"):
            if not self._allowed(path):
                continue
            stat = path.stat()
            key = (path, stat.st_mtime_ns, stat.st_size)
            if key != self._wave_key:
                self._wave = waveform(path, rate if path.suffix == ".cu8" else None)
                self._wave_key = key
            if self._wave:
                return

    def _lrpt(self, folder: Path, phase: str, cap: dict):
        report = folder / "lrpt.json"
        if not self._allowed(report) or report.stat().st_size > 1024:
            return None
        try:
            info = json.loads(report.read_text(encoding="utf-8"))
            freqs = [float(f) / 1e6 for f in info["channels_hz"] if f]
            sizes = list(info["symbol_bytes"])
            if phase != "complete" and not sizes:
                for name in (".live-symbols.s", ".alternate-symbols.s"):
                    path = folder / name
                    sizes.append(path.stat().st_size if self._allowed(path) else 0)
            received = max(sizes + [cap.get("symbol_bytes") or 0])
            if self._image:
                state = "image"
            elif phase == "complete":
                state = "failed" if not sizes else ("no_lock" if received < LRPT_FRAME_BYTES else "no_packets")
            else:
                state = "symbols" if received >= LRPT_FRAME_BYTES else "acquiring"
            selected = info["selected_hz"] / 1e6 if info.get("selected_hz") else None
            if phase == "complete" and cap.get("ok") and self._image:
                selected = cap.get("freq_mhz") or selected
            return {"channels_mhz": freqs, "symbol_bytes": received, "state": state,
                    "selected_mhz": selected}
        except (OSError, TypeError, ValueError, KeyError):
            return None

    def _refresh(self):
        status = read_status() or {}
        cap, phase = self._capture(status)
        if not cap or not _CAPTURE.fullmatch(cap.get("capture_id", "")):
            self._image = self._wave = self._image_key = self._wave_key = None
            self._signal = self._signal_key = None
            return None
        name = cap["capture_id"]
        if name != (self._snapshot or {}).get("id"):
            self._image = self._wave = self._image_key = self._wave_key = None
            self._signal = self._signal_key = None
        folder = self.root / name
        sat = self.config.satellite_by_name(cap["satellite"])
        rate = (sat.samplerate if sat else None) or self.config.capture.live_sample_rate
        imaging = cap.get("decoder") in ("satdump", "noaa_apt", "sstv")
        if imaging:
            self._read_image(folder)
        if not self._image:
            self._read_wave(folder, rate)
            if imaging:
                self._read_signal(folder)
        else:
            self._signal = self._signal_key = None
        return {
            "id": name, "phase": phase, "satellite": cap["satellite"], "aos": cap.get("aos"),
            "freq_mhz": cap.get("freq_mhz"), "decoder": cap.get("decoder"), "imaging": imaging,
            "ok": cap.get("ok"), "recording": status.get("recording") if phase == "recording" else None,
            "image": self._image[0] if self._image else None,
            "waterfall": self._signal[0] if self._signal else None,
            "preview": self._image[2] if self._image else False,
            "lrpt": self._lrpt(folder, phase, cap) if imaging else None,
            "wave": None if self._image else self._wave,
        }

    def snapshot(self) -> dict | None:
        with self._lock:
            if time.monotonic() >= self._next:
                try:
                    self._snapshot = self._refresh()
                except (OSError, ValueError, KeyError, TypeError, struct.error):
                    log.debug("capture media not ready", exc_info=True)
                self._next = time.monotonic() + 0.2
            return self._snapshot

    def audio(self, capture_id: str, cursor: int):
        """Bounded mono PCM at the live edge. Never serve archive audio."""
        state = read_status() or {}
        if (state.get("phase") != "recording" or state.get("dry_run")
                or state.get("capture_id") != capture_id or not _CAPTURE.fullmatch(capture_id)):
            return None
        folder = self.root / capture_id
        signal = state.get("backend") == "meteor_live"
        path = folder / ".monitor.wav" if signal else folder.with_suffix(".wav")
        try:
            if not self._allowed(path):
                return None
            with path.open("rb") as stream:
                fmt = _pcm_format(stream)
                if not fmt:
                    return None
                start, channels, rate = fmt
                if channels != 1 or not 8000 <= rate <= 96000:
                    return None
                end = (stream.seek(0, 2) - start) // 2
                if end <= 0 or end == cursor:
                    return None
                if cursor < 0 or cursor > end or end - cursor > rate * 2:
                    cursor = max(0, end - rate // 2)
                stream.seek(start + 2 * cursor)
                data = stream.read(2 * (end - cursor))
                if len(data) == 2 * (end - cursor):
                    return data, rate, end, signal
        except (OSError, struct.error):
            return None

    def image(self, revision: str) -> bytes | None:
        with self._lock:
            if self._image and self._image[0] == revision:
                return self._image[1]
            if self._signal and self._signal[0] == revision:
                return self._signal[1]
            return None
