"""Read the Ninth Light DOS exit screen from a single 720 x 240 Roxio luma field.

The known print layout locates values. Values always come from the image.
Ambiguous digits discard the corresponding number, never substitute zero.
"""
import numpy as np

# Seven visible rows of the CGA 8x8 font. The unused right edge is omitted
# in the matcher to avoid bleed from the next character on composite video.
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ="
_BITMAP = """
7cc6cedef6e67c 307030303030fc 78cc0c3860ccfc 78cc0c380ccc78
1c3c6cccfe0c1e fcc0f80c0ccc78 3860c0f8cccc78 fccc0c18303030
78cccc78cccc78 78cccc7c0c1870 3078ccccfccccc fc66667c6666fc
3c66c0c0c0663c f86c6666666cf8 fe6268786862fe fe6268786860f0
3c66c0c0ce663e ccccccfccccccc 78303030303078 1e0c0c0ccccc78
e6666c786c66e6 f06060606266fe c6eefefed6c6c6 c6e6f6decec6c6
386cc6c6c66c38 fc66667c6060f0 78ccccccdc781c fc66667c6c66e6
78cc603018cc78 fcb43030303078 ccccccccccccfc cccccccccc7830
c6c6c6d6feeec6 c6c66c38386cc6 cccccc78303078 fec68c183266fe
0000fc0000fc00
"""
_FONT = np.unpackbits(np.frombuffer(bytes.fromhex(_BITMAP), "u1")).reshape(-1, 7, 8)
_PITCH = 7.526
_X = np.arange(640, dtype="f") * (_PITCH / 8)
_ROWS = {
    2: "WRITES MAX_GROUP_LATE_PIT EXIT VISITS SCENES",
    3: "FRAMES EFFECTS LIGHTS SKIP RIVER FIR PRISM",
    4: "CUTS MIX_JOBS MIX_MISSES MIX_BLOCKS",
    5: "POLL_TIMEOUT BURSTS NO_LOCK",
    6: "PHOTO_LATE ICE_LATE POSES MOTION",
    7: "BELL_FIELDS SHORT",
    18: "SB_TRIGGERS SB_IRQ DSP_VERSION MIX_STATE",
    19: "DUETS",
}
_SYNC = ("PEN VSYNC EDGE FF_OK SIGNALS FREE PIT",
         "REF VSYNC EDGE CAP SIGNALS FREE PIT HLD")


def _norm(x):
    a = x - x.mean(-1, keepdims=True)
    return a / np.maximum(np.sqrt(np.sum(a*a, axis=-1, keepdims=True)), 50.0)


def _templates():
    padded = np.pad(_FONT, ((0, 0), (0, 0), (2, 2)))
    taps = np.lib.stride_tricks.sliding_window_view(padded, 5, axis=2)
    soft = np.einsum("ijkl,l->ijk", taps, np.array([23, 53, 78, 53, 23], "f"))
    return _norm(soft[:, :, :7].reshape(-1, 49))


_REF = _templates()
_HEAD = _REF[[_CHARS.index(c) for c in "WRITES=FRAMES=CUTS=POLLSCENES=PRISM=VISITS=MOTION="]]
_CELLS = (np.repeat([2, 3, 4, 5, 2, 3, 2, 6], [7, 7, 5, 4, 7, 6, 7, 7]),
          np.r_[0:7, 0:7, 0:5, 0:4, 66:73, 67:73, 50:57, 41:48])


def _align(y):
    # CGA borders move a little between boots. Search for two dense rows
    # followed by seven lines of counters and the expected text baselines.
    floor, peak = np.percentile(y[::2, ::4], [15, 96])
    if peak - floor < 40:
        return
    ink = y > floor + (peak - floor) * .32
    area = ink.sum(1)
    top = np.arange(41)
    levels = area[top[:, None, None] + 8*np.arange(1, 9)[None, :, None]
                  + np.arange(8)[None, None, :]]
    metric = levels[:, :, :7].mean((1, 2)) - levels[:, :, 7].mean(1)
    # The header is shorter than the columns below it. Require the
    # first two dense lines at WRITES and FRAMES, not the header or CUTS.
    metric += levels[:, 1:3, :7].mean((1, 2)) - .35*levels[:, 0, :7].mean(1)
    if metric.max() < 170:
        return
    row = int(top[metric.argmax()])
    # Estimate left border at the first two lines of fixed-width fields.
    lines = ink[row+16:row+31]
    start = np.flatnonzero(lines.sum(0) >= 7)
    if not len(start) or not 0 < start[0] <= 110:
        return
    yy = y[row:row+20*8].reshape(20, 8, 720)
    best = .70
    found = None
    for delta in (-1.25, -.75, -.25, .25, .75, 1.25, 1.75):
        xp = _X + int(start[0]) + delta
        i = xp.astype("i")
        u = xp - i.astype("f")
        cells = yy[:, :7, i] * (1-u) + yy[:, :7, i+1] * u
        cells = cells.reshape(20, 7, 80, 8).transpose(0, 2, 1, 3)[..., :7]
        h = _norm(cells[_CELLS].reshape(-1, 49))
        score = (h * _HEAD).sum() / len(h)
        if score > best:
            best = score
            found = cells
    if found is not None:
        return _norm(found.reshape(20, 80, 49))


def read_report(y):
    """Return confident hex fields as integers. Scene keys use 01 through 19."""
    if np.shape(y) != (240, 720):
        return {}
    cells = _align(np.asarray(y))
    if cells is None:
        return {}

    def match(row, offset, text):
        pairs = [(i, _CHARS.index(c)) for i, c in enumerate(text) if c in _CHARS]
        return np.mean([cells[row, offset+i] @ _REF[k] for i, k in pairs])

    version = [min(match(1, 0, "V8 " + name), match(8, 0, key[:4]))
               for name, key in zip(("LOCK", "TRACK"), ("PEN=", "REF="))]
    if max(version) < .69:
        return {}
    result = {}
    values = np.einsum("ijk,lk->ijl", cells, _REF[:16])
    digits = values.argmax(2)
    top = np.partition(values, -2, axis=2)[:, :, -2:]
    valid = (top[:, :, 1] > .73) & ((top[:, :, 1] - top[:, :, 0]) > .075)

    def read(name, row, pos, width=4):
        if valid[row, pos:pos+width].all():
            n = 0
            for v in digits[row, pos:pos+width]:
                n = 16 * n + int(v)
            result[name] = n

    for row, labels in {**_ROWS, 8: _SYNC[int(np.argmax(version))]}.items():
        col = 23 if row == 19 else 0
        for key in labels.split():
            width = 8 if key in ("WRITES", "VISITS") else 4
            at = col + len(key) + 1
            if match(row, col, key + "=") >= .69:
                read(key, row, at, width)
            col = at + width + 1
    if len(result) < 12:
        return {}
    for prefix, base in (("LIVE", 10), ("UNSYNC", 13), ("ANIM", 16)):
        for n in range(19):
            read(f"{prefix}_{n+1:02d}", base + n//10, n%10 * 5)
    return result
