"""Field-rate test for transient CGA interference in a 720 x 240 NTSC feed.

Only luma is needed. The three fields must be consecutive, in capture order.
This is optical evidence, not a measurement of accesses to the CGA bus.
"""

import numpy as np

# On this decoder the 80-column fetch pattern repeats every two character
# cells. Estimate coherence independent of the left edge or subpixel phase.
# 16 CGA dots at 14.31818 MHz sampled by the decoder at 13.5 MHz.
_PERIOD = 16 * 13.5 / (315.0 / 22.0)
_PHASE = 2 * np.pi / _PERIOD * np.arange(720)
_COS = np.cos(_PHASE).astype(np.float32)
_SIN = np.sin(_PHASE).astype(np.float32)


def _comb(mask):
    """Rows with widely separated transient groups on the CGA fetch grid."""
    # A row with too many changing pixels is likely a pan or a flash.
    counts = np.count_nonzero(mask, axis=1)
    idx = np.flatnonzero((counts >= 18) & (counts <= 150))
    if not idx.size:
        return idx, counts
    bits = mask[idx]
    spread = np.count_nonzero(bits.reshape(-1, 9, 80).any(axis=2), axis=1)
    groups = np.count_nonzero(bits[:, 1:] & ~bits[:, :-1], axis=1)
    # Avoid launching a BLAS thread pool on every field.
    a = np.einsum("ij,j->i", bits, _COS)
    b = np.einsum("ij,j->i", bits, _SIN)
    coherent = (a*a + b*b) >= (.37 * counts[idx])**2
    return idx[(spread >= 4) & (groups >= 4) & coherent], counts


def measure(prev, cur, next):
    """Return suspect scanlines, sustained change, cut, strongest row count.

    Inputs are 240 x 720 studio-range uint8 arrays. A repeated field gives no
    evidence for a one-field pulse. Motion is measured from prev to cur.
    """
    delta = np.subtract(cur, prev, dtype=np.int16)
    changed = np.abs(delta) >= 35
    n = np.count_nonzero(changed)
    if n < 18:
        return [], False, False, 0.0
    if n > 45000:
        return [], False, True, 0.0
    after = np.subtract(cur, next, dtype=np.int16)
    stable = np.abs(after) < 20
    following = np.count_nonzero(~stable)
    if following > 62000:
        return [], False, False, 0.0

    # A transient must be darker than both neighbors or brighter than both.
    pulse = ((delta >= 40) & (after >= 40)) | ((delta <= -40) & (after <= -40))
    rows, counts = _comb(pulse)
    if rows.size:
        # Isolated one-line coincidences can be a moving character. The
        # hardware recordings show strong paired bursts about 30 samples apart.
        isolated = np.ones(rows.size, dtype=bool)
        neighbor = np.diff(rows) <= 2
        isolated[:-1] &= ~neighbor
        isolated[1:] &= ~neighbor
        single = pulse[rows[isolated]]
        isolated[isolated] = np.count_nonzero(single[:, :-30] & single[:, 30:], axis=1) < 5
        rows = rows[~isolated]
    # During text scrolling, the moving ornament and the metal pipes,
    # legitimate CGA cell edges can briefly line up on this same grid.
    # A lone line in a quiet region is still useful on the opening plate.
    if 0 < rows.size <= 2:
        if max(n, following) > 5500:
            rows = rows[:0]
        else:
            # Alternating one-pixel boundaries are an animated pattern,
            # unlike the short blocks typical of the observed interference.
            runs = np.count_nonzero(pulse[rows, 1:] & ~pulse[rows, :-1], axis=1)
            rows = rows[counts[rows] >= 2 * runs]
    if rows.size and min(n, following) > 20000:
        rows = rows[:0]
    strength = float(counts[rows].max()) if rows.size else 0.0

    # Exclude both arrivals and departures of interference. Require coherent
    # 2-row by 3-column motion that persists into the next field. This counts
    # visible changes, not animation poses, DOS ticks or refreshes.
    changed[rows] = False
    departing, _ = _comb(changed)
    changed[departing] = False
    changed &= stable
    vertical = changed[:-1] & changed[1:]
    motion = np.count_nonzero(vertical[:, :-2] & vertical[:, 2:]) >= 16
    return rows.tolist(), bool(motion), False, strength
