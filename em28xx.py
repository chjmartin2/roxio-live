"""Experimental EM28xx isochronous packet decoder for interlaced YUYV, VBI off."""


class FrameAssembler:
    """Feed one USB packet at a time, in order. A lost packet invalidates the pair."""

    def __init__(self, width=720, height=480):
        if width <= 0 or height <= 0 or width % 2 or height % 2:
            raise ValueError("Interlaced YUYV requires positive even dimensions")
        self.stride = width * 2
        self.field_size = self.stride * (height // 2)
        self.reset()

    def reset(self):
        self.top = None
        self.field = None

    def feed(self, packet: bytes | None) -> bytes | None:
        """Return a woven frame when ready. Pass None on USB error, b'' on idle."""
        if packet is None:
            self.reset()
            return None
        if not packet:
            return None
        if len(packet) >= 4 and packet.startswith(b"\x22\x5a"):
            if packet[2] & 1:
                # A bottom field is useful only immediately after a complete top.
                if self.top is None or self.field is not None:
                    self.reset()
                    return None
            else:
                self.reset()
            self.field = bytearray()
        elif not packet.startswith(b"\x88" * 4):
            # Unknown framing or VBI mode. Wait for the next known top field.
            self.reset()
            return None

        if self.field is None:
            if len(packet) > 4:
                self.reset()
            return None
        self.field.extend(packet[4:])
        if len(self.field) > self.field_size:
            self.reset()
            return None
        if len(self.field) < self.field_size:
            return None
        if self.top is None:
            self.top, self.field = self.field, None
            return None

        stride = self.stride
        frame = b"".join(field[i:i + stride]
                         for i in range(0, self.field_size, stride)
                         for field in (self.top, self.field))
        self.reset()
        return frame
