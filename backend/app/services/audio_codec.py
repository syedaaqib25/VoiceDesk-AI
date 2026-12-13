"""Streaming signed little-endian PCM16. Use one converter per direction per call."""

from math import gcd

import numpy as np
from scipy.signal import firwin, lfilter


class PCMResampler:
    def __init__(self, input_rate: int, output_rate: int):
        if (input_rate, output_rate) not in {(8000, 16000), (16000, 8000), (24000, 8000)}:
            raise ValueError("Unsupported voice sample rates")
        common = gcd(input_rate, output_rate)
        self.up = output_rate // common
        self.down = input_rate // common
        factor = max(self.up, self.down)
        self.taps = self.up * firwin(32 * factor + 1, 1 / factor, window=("kaiser", 8))
        self.history = np.zeros(len(self.taps) - 1)
        self.phase = 0

    def convert(self, pcm: bytes) -> bytes:
        if len(pcm) % 2:
            raise ValueError("PCM16 frames must contain whole samples")
        if not pcm:
            return b""
        samples = np.frombuffer(pcm, dtype="<i2")
        expanded = np.zeros(len(samples) * self.up)
        expanded[:: self.up] = samples
        filtered, self.history = lfilter(self.taps, [1.0], expanded, zi=self.history)
        output = filtered[self.phase :: self.down]
        self.phase = (self.phase - len(expanded)) % self.down
        return np.clip(np.rint(output), -32768, 32767).astype("<i2").tobytes()
