"""Field-level visual fingerprints and edit cues for The Ninth Light.

Fingerprints contain row and column statistics only, with no images or audio.
The clock disambiguates the shared river plate and the moving geometric shots.
"""
from pathlib import Path

import numpy as np


NAMES = (
    "Unknown", "The Ninth Light", "First Bow", "Vigil", "Across the Strings",
    "Carillon", "Rose Window", "The Flying V", "Sound Rings", "Power Chord",
    "Midnight Piano", "Ivory", "Reflections", "Cut Glass", "Snow Crystal",
    "Nine plus Two", "Midnight on the River", "Spiral", "Christmas Square",
    "The Christmas Card", "DOS exit report",
)
CUES = tuple(t / 20 for t in (
    0, 175, 379, 566, 769, 943, 1117, 1271, 1426, 1574, 1729, 1883, 2198,
    2526, 2855, 3184, 3512, 3667, 3821, 4108,
))


def _features(grid):
    """Marginal profiles discard the joint horizontal/vertical pixel layout."""
    a = np.asarray(grid, np.float32)
    if a.shape[-2:] != (24, 60):
        raise ValueError("Expected a 24 x 60 brightness grid")
    x = a - a.mean(axis=(-2, -1), keepdims=True)
    power = np.sqrt((x*x).mean(axis=(-2, -1), keepdims=True))
    x /= np.maximum(2., power)
    rows, cols = x.mean(-1), x.mean(-2)
    # Weight horizontal and vertical profiles equally. Intensity-invariant.
    deviations = np.abs(x)
    mid = deviations.mean((-2, -1))[..., None]
    f = np.concatenate((rows * 1.58, cols,
                        (deviations.mean(-1) - mid) * .82,
                        (deviations.mean(-2) - mid) * .52), axis=-1)
    return f / np.maximum(1e-6, np.linalg.norm(f, axis=-1, keepdims=True))


class SceneMatcher:
    """Recognize actual pictures. Use time to resolve ambiguous fields only.

    Call with capture time in seconds and the unscaled 720 x 240 luma plane.
    The score is similarity, not a calibrated probability. 0 means unknown.
    """
    def __init__(self):
        with np.load(Path(__file__).with_suffix(".npz"), allow_pickle=False) as data:
            self.ids = data["ids"]
            self.signatures = data["vectors"].astype(np.float32)
        self.signatures /= np.linalg.norm(self.signatures, axis=1, keepdims=True)
        self.reset()

    def reset(self):
        self.origin = None
        self.last_t = self.last_seen = None
        self.last = self.pending = 0

    def _label(self, t, idx, score):
        if self.last and self.last + 1 == idx and idx < 20:
            # The previous plate need not have been seen from its start.
            # Each observed cut gives a fresh estimate, including USB latency.
            self.origin = t - CUES[idx - 1] - .18
        elif self.last != idx and idx == 1:
            self.origin = t + .15
        self.last = idx
        self.last_seen = t
        self.pending = 0
        return idx, NAMES[idx], min(1., float(score))

    def update(self, t, y):
        if self.last_t is not None and (t < self.last_t or t - self.last_t > 4):
            self.reset()
        self.last_t = t
        grid = np.asarray(y).reshape(24, 10, 60, 12).mean((1, 3), dtype=np.float32)
        return self._match(t, grid)

    def _match(self, t, grid):
        best = np.zeros(21, np.float32)
        if grid.std() >= 4:
            np.maximum.at(best, self.ids, self.signatures @ _features(grid))
        idx = int(best.argmax())
        score = float(best[idx])
        if idx in (12, 16):
            # Reflections and Midnight on the River share a photograph.
            # Starting midway through this plate gives no reliable ID.
            if self.last in (11, 12):
                idx = 12
            elif self.last in (15, 16):
                idx = 16
            elif self.origin is not None:
                idx = min((12, 16), key=lambda k: abs(t - self.origin - CUES[k - 1]))
            else:
                idx = 0
        # A dark meter bank can momentarily resemble the tree. Require
        # stronger evidence for a jump than for the next expected picture.
        if (self.last and idx not in (1, 20, self.last, self.last + 1)
                and t - self.last_seen < .6 and score < .94):
            idx = 0
        if idx and score >= .75:
            if idx == self.last or idx == self.pending or score >= .94:
                return self._label(t, idx, score)
        self.pending = idx if score >= .75 else 0
        # Moving rings have relatively weak fixed row/column structure.
        if self.last in (7, 8) and self.origin is not None:
            if CUES[7] < t - self.origin < CUES[8] + .15 and best[8] > .46:
                return self._label(t, 8, best[8])
        # Bridge brief mode changes only. Never pretend a frozen or missing
        # signal progressed merely because the song clock advanced.
        if self.last and t - self.last_seen < .43:
            return self.last, NAMES[self.last], .40
        if self.last and t - self.last_seen > 2:
            self.last = 0
            self.origin = None
        return 0, NAMES[0], 0.
