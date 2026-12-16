"""Separate both Meteor LRPT channels from one 1.024 MS/s RTL-SDR stream."""
from __future__ import annotations

import numpy as np

CENTER = 137_500_000
OFFSET = 400_000
RATE = 1_024_000
DECIMATION = 4
CHANNELS = (CENTER - OFFSET, CENTER + OFFSET)


class Channelizer:
    """Continuous complex mixing and antialias filtering across USB reads."""

    def __init__(self, primary_hz: int):
        if primary_hz not in CHANNELS:
            raise ValueError("unsupported Meteor channel")
        # 400/1024 = 25/64, so the oscillator repeats every 64 samples.
        self.osc = np.exp(-2j*np.pi*(primary_hz-CENTER)*np.arange(64)/RATE).astype(np.complex64)
        t = np.arange(-32, 33)
        taps = np.sinc(2*84000*t/RATE)*np.kaiser(len(t), 7.0)
        self.taps = (taps/taps.sum()).astype(np.complex64)
        self.tail = [np.zeros(len(t)-1, np.complex64) for _ in CHANNELS]
        self.pending = b""

    def split(self, data: bytes) -> tuple[bytes, bytes]:
        data = self.pending + data
        end = len(data) // 128 * 128
        self.pending = data[end:]
        if not end:
            return b"", b""
        values = np.frombuffer(data, np.uint8, count=end).astype(np.float32) - 127.5
        iq = values.view(np.complex64).reshape(-1, 64)
        output = []
        for i, osc in enumerate((self.osc, self.osc.conj())):
            block = np.concatenate((self.tail[i], (iq*osc).ravel()))
            self.tail[i] = block[1-len(self.taps):].copy()
            filtered = np.convolve(block, self.taps, mode="valid")[::DECIMATION].copy()
            # Return unsigned, interleaved I/Q in the format meteor_demod accepts.
            samples = filtered.view(np.float32)
            output.append(np.clip(np.rint(samples+127.5), 0, 255).astype(np.uint8).tobytes())
        return tuple(output)
