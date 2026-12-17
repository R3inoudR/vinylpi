import math
import random
import struct
import unittest

from vinylpi.activity import classify


def pcm(values):
    return b"".join(struct.pack("<h", max(-32768, min(32767, round(v)))) for v in values)


class ActivityTests(unittest.TestCase):
    def test_silence_and_dc_offset_are_idle(self):
        for level in (0, 260, 12000):
            self.assertEqual(classify(pcm([level] * 32000))["phase"], "quiet")

    def test_quiet_realistic_offset_noise_is_idle(self):
        rng = random.Random(5)
        self.assertEqual(classify(pcm(260 + rng.gauss(0, 40) for _ in range(32000)))["phase"], "quiet")

    def test_stationary_white_noise_is_not_music(self):
        rng = random.Random(4)
        self.assertEqual(classify(pcm(rng.gauss(0, 2200) for _ in range(32000)))["phase"], "noise")

    def test_steady_mains_hum_is_not_music(self):
        for hz in (50, 60, 100, 120):
            self.assertEqual(
                classify(pcm(3000 * math.sin(2 * math.pi * hz * i / 16000) for i in range(32000)))["phase"],
                "noise",
            )

    def test_modulated_music_and_quiet_music_remain_active(self):
        for volume in (500, 5000):
            raw = pcm(
                volume
                * (0.55 + 0.45 * math.sin(2 * math.pi * 2 * i / 16000))
                * math.sin(2 * math.pi * 440 * i / 16000)
                for i in range(32000)
            )
            self.assertEqual(classify(raw)["phase"], "playing")

    def test_empty_capture_is_unavailable(self):
        self.assertEqual(classify(b"")["phase"], "unavailable")


if __name__ == "__main__":
    unittest.main()
