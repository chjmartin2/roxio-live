"""Roxio 1B80:E302 video diagnostics and NTSC composite capture."""
import argparse
import subprocess
import time
from contextlib import contextmanager
from collections import Counter
from datetime import datetime
from pathlib import Path
from em28xx import FrameAssembler
from isochronous import burst, check
from roxio_probe import control, open_video

# SAA7113H subaddress, bit mask, minimum, maximum, composite default.
PICTURE = {
    "Brightness": (10, 255, 0, 255, 128),
    "Contrast": (11, 255, 0, 127, 71),
    "Saturation": (12, 255, 0, 127, 64),
    "Hue": (13, 255, -128, 127, 0),
    "Luma peaking": (9, 3, 0, 3, 1),
    "Color bandwidth": (14, 3, 0, 3, 3),
}


def ready(status):
    # SAA7113 with OLDSB=0: loop unlocked (6), 60 Hz (5), ready (0).
    # Don't require interlace (7) for vintage computer video sources.
    return status & 0x61 == 0x21


class Bridge:
    def __init__(self, usb, handle):
        self.usb = usb
        self.handle = handle
        if self.read(0x0A) != 0x22:
            raise OSError("Unexpected bridge ID, expected EM2860")

    def read(self, reg):
        return control(self.usb, self.handle, 0, reg)[0]

    def write(self, reg, value):
        control(self.usb, self.handle, 0, reg, data=bytes([value]))
        time.sleep(.005)

    def i2c(self, address, data=None, length=1, request=2):
        result = control(self.usb, self.handle, request, address << 1, data=data, length=length)
        for _ in range(10):
            status = self.read(5)
            if status == 0:
                return result
            if status == 0x10:
                break
            time.sleep(.005)
        raise OSError(f"I2C addr {address:02x}, status {status:02x}")

    def get(self, address, reg):
        self.i2c(address, bytes([reg]), request=3)
        return self.i2c(address)[0]

    def identify(self):
        version = []
        for i in range(6):
            self.i2c(0x25, bytes([0, i]))
            version.append(self.get(0x25, 0) & 15)
        if version[1:] != [15, 7, 1, 1, 3]:
            raise OSError(f"Unknown decoder signature {version}")
        print("EM2860 and SAA7113 detected")

    def signal(self):
        status = self.get(0x25, 0x1f)
        print(f"Decoder 0x1F = {status:02x}, ready={ready(status)}, "
              f"60Hz={bool(status & 0x20)}, interlace flag={bool(status & 0x80)}")
        return status

    def set_comb_filter(self, enabled):
        """SAA7113H DCCF, 0x0E bit 3. Preserve standard and color bandwidth."""
        return self._set_filter(0x0e, 8, enabled)

    def set_trap(self, enabled):
        """SAA7113H BYPS, 0x09 bit 7. Use the default 4.1 MHz peaking band."""
        return self._set_filter(0x09, 0x80, enabled)

    def _set_filter(self, reg, mask, enabled):
        return self.set_bits(reg, mask, 0 if enabled else mask)

    def picture(self, key, value):
        reg, mask, low, high, _ = PICTURE[key]
        if not low <= value <= high:
            raise ValueError(key)
        return self.set_bits(reg, mask, value)

    def set_bits(self, reg, mask, value):
        before = self.get(0x25, reg)
        target = (before & ~mask) | (value & mask)
        if target != before:
            self.i2c(0x25, bytes([reg, target]))
        actual = self.get(0x25, reg)
        if actual != target:
            raise OSError(f"Filter readback was {actual:02x}, expected {target:02x}")
        return actual

    def wait_ready(self, seconds):
        end = time.monotonic() + seconds
        consecutive = 0
        while time.monotonic() < end:
            consecutive = consecutive + 1 if ready(self.get(0x25, 0x1f)) else 0
            if consecutive >= 2:
                return
            time.sleep(.2)
        self.signal()
        raise SystemExit("Timed out waiting for stable 60 Hz video. No frame saved.")

    def composite(self):
        # SAA7113 composite 0, 525/60, NTSC-M, ITU-R BT.656 output.
        groups = {
            0x01: "08 c0 30 00 00 89 0d 68 01",
            0x0a: "80 47 40 00 07 2a 08 0c 07 00",
            0x15: "03 11 9c",
        }
        for first, values in groups.items():
            for reg, value in enumerate(bytes.fromhex(values), first):
                self.i2c(0x25, bytes([reg, value]))
        time.sleep(.4)
        return self.signal()

    def format_ntsc(self):
        # BT.656 interlaced in, full size YUYV out. No VBI or scaling.
        groups = {
            0x27: "34", 0x10: "10 11", 0x28: "01 b3 01 77",
            0x1b: "00 00 00 b4 78", 0x30: "00 00 00 00", 0x26: "00",
            0x14: "20 20 20 20 00 00 00", 0x20: "10 00 10 00 00 00"
        }
        for first, values in groups.items():
            for reg, value in enumerate(bytes.fromhex(values), first):
                self.write(reg, value)


def fields(packets):
    """Validate complete fields between markers. Crop trailing blanking lines."""
    start = None
    payload = bytearray()
    stride = 1440
    size = 240 * stride
    sizes = {size + extra * stride + tail for extra in range(5) for tail in (0, 4)}
    tick = 0
    for i, packet in enumerate(packets):
        if packet == b"":
            continue
        if packet and len(packet) >= 4 and packet.startswith(b"\x22\x5a"):
            if start is not None:
                # This EM2860 rolls over from 0x7f to 0x00 every 128 fields.
                if (packet[2] - start[2]) % 128 == 1 and len(payload) in sizes:
                    yield tick, start, bytes(payload[:size])
            tick = i
            start, payload = packet[:4], bytearray(packet[4:])
        elif packet and packet.startswith(b"\x88"*4) and start is not None:
            payload.extend(packet[4:])
        else:
            start = None


def extract(packets):
    decoder = FrameAssembler()
    previous = None
    for tick, header, pixels in fields(packets):
        if previous is not None and tick - previous > 160:
            decoder.reset()
        previous = tick
        frame = decoder.feed(header + pixels)
        if frame is not None:
            yield frame


@contextmanager
def streaming(bridge, alt):
    usb, h = bridge.usb, bridge.handle
    bridge.format_ntsc()
    suspension = bridge.read(0x0c)
    check(usb.WinUsb_SetCurrentAlternateSetting(h, alt))
    try:
        bridge.write(0x0c, suspension | 0x10)
        bridge.write(0x48, 0)
        bridge.write(0x12, 0x67)
        time.sleep(.25)
        yield bridge.signal()
    finally:
        try:
            bridge.write(0x12, 0x27)
            bridge.write(0x0c, suspension)
        finally:
            check(usb.WinUsb_SetCurrentAlternateSetting(h, 0))


def capture(bridge, file, alt):
    with streaming(bridge, alt) as status:
        packets = burst(bridge.usb, bridge.handle, file, alt)
    print("Lengths", Counter(-1 if p is None else len(p) for p in packets).most_common(8))
    print("Headers", Counter(p[:4].hex() for p in packets if p).most_common(10))
    frames = list(extract(packets))
    print("Complete frames", len(frames))
    if not frames:
        raise SystemExit("No complete fields received")
    frame = frames[-1]
    output = Path("captures")
    output.mkdir(exist_ok=True)
    prefix = "ntsc" if ready(status) else "unlocked"
    raw = output / datetime.now().strftime(prefix + "-%Y%m%d-%H%M%S-%f.yuyv")
    raw.write_bytes(frame)
    print(raw, "Y range", min(frame[::2]), max(frame[::2]))
    subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt",
                    "yuyv422", "-s", "720x480", "-i", str(raw), "-frames:v", "1",
                    str(raw.with_suffix(".png"))], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configure", action="store_true")
    parser.add_argument("--capture", action="store_true")
    parser.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                        help="wait for 60 Hz signal before --capture")
    parser.add_argument("--alt", type=int, choices=(6,7), default=6)
    args = parser.parse_args()
    if args.wait < 0 or (args.wait and not args.capture):
        parser.error("--wait requires --capture and a nonnegative timeout")
    with open_video() as (usb, handle, file):
        bridge = Bridge(usb, handle)
        bridge.identify()
        if args.configure or args.capture:
            bridge.composite()
            if args.capture:
                if args.wait:
                    bridge.wait_ready(args.wait)
                capture(bridge, file, args.alt)
        else:
            bridge.signal()
