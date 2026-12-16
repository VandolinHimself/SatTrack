"""Measured RF power over time. Never a decoder product or an archive photo."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import Image

BINS = 512
HISTORY = ".rf-power"
_WINDOW = np.hanning(BINS).astype(np.float32)


def power(data: bytes) -> np.ndarray:
    n = len(data) // (2 * BINS)
    samples = np.frombuffer(data, np.uint8, count=n * BINS * 2).astype(np.float32) - 127.5
    iq = samples.view(np.complex64).reshape(n, BINS)
    fft = np.fft.fftshift(np.fft.fft(iq * _WINDOW, axis=1), axes=1)
    return np.square(np.abs(fft))


def add_row(path: Path, data: bytes) -> None:
    """Append one averaged spectrum at each sample tick, under 2 MiB/pass."""
    if len(data) < 2 * BINS or path.is_symlink():
        return
    if path.exists() and path.stat().st_size >= 4096 * BINS:
        return
    row = 30 * np.log10(power(data).mean(axis=0) + 1)
    with path.open("ab") as stream:
        stream.write(row.clip(0, 255).astype(np.uint8).tobytes())


def waterfall(source: Path) -> bytes | None:
    with source.open("rb") as stream:
        if source.name == HISTORY:
            data = stream.read(BINS * 4096)
            n = len(data) // BINS
            if not n:
                return None
            values = np.frombuffer(data, np.uint8, count=n * BINS).reshape(n, BINS)
        else:
            # Old recorders kept just the final fraction of a second.
            stream.seek(max(0, source.stat().st_size - 262144))
            raw = stream.read(262144)
            if len(raw) < 2 * BINS:
                return None
            values = 30 * np.log10(power(raw) + 1)
    low, high = np.percentile(values, (5, 99.5))
    level = ((values.astype(float) - low) / max(20, high-low)).clip(0, 1)
    stops = [0, .27, .56, .80, 1]
    palette = [(4, 13, 32), (17, 54, 107), (12, 143, 172), (97, 233, 218), (255, 219, 122)]
    rgb = np.stack([np.interp(level, stops, channel) for channel in zip(*palette)], axis=-1)
    image = Image.fromarray(rgb.astype(np.uint8)).resize((BINS, 220), Image.Resampling.BOX)
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=90)
    return buf.getvalue()
