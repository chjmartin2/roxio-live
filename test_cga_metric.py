"""Offline controls for CGA field analysis. No USB capture required."""
import unittest

import numpy as np

from cga_metric import measure


class CGAMetricTest(unittest.TestCase):
    def setUp(self):
        self.y = np.full((240, 1440), 70, dtype=np.uint8)[:, ::2]

    def test_static_and_repeated(self):
        self.assertEqual(measure(self.y, self.y, self.y), ([], False, False, 0.0))
        frame = self.y.copy()
        frame[20:30, 80:120] = 230
        self.assertEqual(measure(frame, frame, self.y), ([], False, False, 0.0))

    def test_transient_streak(self):
        frame = self.y.copy()
        for start in (52, 82, 203, 233, 354, 384, 520, 550):
            frame[110:114, start:start + 6] = 180
        rows, motion, cut, strength = measure(self.y, frame, self.y)
        self.assertEqual(rows, list(range(110, 114)))
        self.assertFalse(motion or cut)
        self.assertEqual(strength, 48.0)
        self.assertEqual(measure(frame, self.y, self.y), ([], False, False, 0.0))

    def test_cut(self):
        self.assertEqual(measure(self.y, self.y + 100, self.y + 100), ([], False, True, 0.0))

    def test_motion_alongside_interference(self):
        frame = self.y.copy()
        frame[90:110, 120:160] = 200
        noisy = frame.copy()
        for start in (52, 82, 203, 233, 354, 384, 520, 550):
            noisy[77, start:start + 7] = 20
        self.assertEqual(measure(self.y, noisy, frame), ([77], True, False, 56.0))

    def test_stationary_noise_and_overlay(self):
        r = np.random.default_rng(2026)
        a, b, c = r.integers(64, 77, (3, 240, 720), dtype="u1")
        b[75:78, 203:390] = 200
        self.assertEqual(measure(a, b, c), ([], False, False, 0.0))


if __name__ == "__main__":
    unittest.main()
