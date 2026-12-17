"""Conservative signal activity gate, independent of song recognition results."""

import array
import math
import subprocess
import sys
import threading
import time


def classify(raw, threshold=-45, rate=16000):
    samples = array.array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return dict(phase="unavailable", dbfs=-100, variation_db=0)
    # A capture adapter can emit a DC offset even with no record playing.
    mean = sum(samples) / len(samples)
    values = [value - mean for value in samples]
    rms = math.sqrt(sum(value * value for value in values) / len(values))
    dbfs = 20 * math.log10(rms / 32768) if rms else -100
    blocks = [values[i : i + rate // 10] for i in range(0, len(values), rate // 10)]
    levels = sorted(math.sqrt(sum(v * v for v in block) / len(block)) for block in blocks)
    low, high = levels[len(levels) // 10], levels[min(len(levels) - 1, len(levels) * 9 // 10)]
    variation = 20 * math.log10(max(high, 1e-9) / max(low, 1e-9))
    crossings = sum((a >= 0) != (b >= 0) for a, b in zip(values, values[1:])) / len(values)
    noise = variation < 1.4 and crossings > 0.20
    hum = False
    if variation < 1.4 and crossings < 0.025 and rms:
        # Periodic low-frequency mains hum. Do not reject steady pitched music
        # at higher frequencies merely because its volume stays constant.
        segment = values[:rate]
        energy = sum(v * v for v in segment)
        for frequency in (50, 60, 100, 120):
            lag = round(rate / frequency)
            correlation = sum(a * b for a, b in zip(segment[lag:], segment[:-lag])) / energy
            if correlation > 0.94:
                hum = True
                break
    phase = "quiet" if dbfs < threshold else "noise" if noise or hum else "playing"
    return dict(phase=phase, dbfs=round(max(-100, dbfs), 2), variation_db=round(variation, 2))


class ActivityMonitor:
    """Unprivileged short PCM samples from the existing HTTP stream, never ALSA."""

    def __init__(self):
        self.value = dict(phase="checking", updated_at=time.time())
        self.stop = threading.Event()

    def run(self, source):
        while not self.stop.is_set():
            try:
                settings = source()
                origin = f"http://127.0.0.1:{settings['port']}/{settings['mount']}"
                raw = subprocess.run(
                    [
                        "/usr/bin/ffmpeg",
                        "-nostdin",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-rw_timeout",
                        "4000000",
                        "-i",
                        origin,
                        "-t",
                        "2",
                        "-ac",
                        "1",
                        "-ar",
                        "16000",
                        "-f",
                        "s16le",
                        "-",
                    ],
                    capture_output=True,
                    check=True,
                    timeout=9,
                ).stdout
                self.value = dict(classify(raw), updated_at=time.time())
            except (OSError, ValueError, subprocess.SubprocessError):
                self.value = dict(phase="unavailable", updated_at=time.time())
            self.stop.wait(1)
