"""Offline scene matcher tests. No capture device, FFmpeg or saved video needed."""
import unittest
from unittest.mock import patch

import numpy as np

import cga_scenes as scenes


class TestScenes(unittest.TestCase):
    def setUp(self):
        self.matcher = scenes.SceneMatcher()
        self.y = np.arange(240 * 720 * 2, dtype="u1").reshape(240, 720, 2)[:, :, 0]

    def picture(self, index, t):
        q = self.matcher
        feature = q.signatures[q.ids == index][0]
        with patch.object(scenes, "_features", return_value=feature):
            return q.update(t, self.y)

    def test_catalog_and_sequence(self):
        self.assertEqual(set(self.matcher.ids), set(range(1, 21)))
        self.assertEqual(len(scenes.CUES), 20)
        self.assertEqual(tuple(sorted(scenes.CUES)), scenes.CUES)
        for i in range(1, 21):
            index, label, score = self.picture(i, i / 6)
            self.assertEqual((index, label), (i, scenes.NAMES[i]))
            self.assertGreater(score, .98)

    def test_clock_does_not_advance_frozen_picture(self):
        for t in range(45):
            self.assertEqual(self.picture(1, t)[0], 1)
        self.assertEqual(self.picture(2, 45)[0], 2)

    def test_river_needs_context(self):
        self.assertEqual(self.picture(12, 10)[0], 0)
        self.assertEqual(self.picture(15, 11)[0], 15)
        self.assertEqual(self.picture(12, 12)[0], 16)
        self.matcher.reset()
        self.assertEqual(self.picture(11, 14)[0], 11)
        self.assertEqual(self.picture(16, 15)[0], 12)

    def test_blank_gap_and_restart(self):
        blank = np.zeros_like(self.y)
        self.assertEqual(self.matcher.update(1, blank)[0], 0)
        self.assertEqual(self.picture(20, 3)[0], 20)
        self.assertEqual(self.matcher.update(3.1, blank)[0], 20)
        self.assertEqual(self.matcher.update(3.6, blank)[0], 0)
        self.assertEqual(self.picture(1, 4)[0], 1)
        self.assertEqual(self.matcher.update(.1, blank)[0], 0)

    def test_unknown_fields_are_not_matches(self):
        rng = np.random.default_rng(34)
        for i in range(24):
            y = rng.integers(16, 236, self.y.shape, dtype=np.uint8)
            self.assertEqual(self.matcher.update(i / 6, y)[0], 0)


if __name__ == "__main__":
    unittest.main()
