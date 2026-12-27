"""Record a short video-only 60 Hz clip from Roxio composite input 0."""
import argparse
from contextlib import closing
from datetime import datetime
from fractions import Fraction
from itertools import chain
from pathlib import Path
import subprocess
import tempfile

from capture import Bridge, fields, ready, streaming
from isochronous import stream
from roxio_probe import open_video


def record(raw, seconds):
    ticks = []
    with open_video() as (usb, handle, file):
        bridge = Bridge(usb, handle)
        bridge.identify()
        bridge.composite()
        bridge.wait_ready(10)
        with streaming(bridge, 6) as status:
            if not ready(status):
                raise RuntimeError("Lost composite signal")
            interlaced = bool(status & 0x80)
            # Each 320-microframe read spans 40 ms. Allow for partial fields.
            with closing(stream(usb, handle, file, 6, 25*seconds + 4)) as reads:
                for tick, header, pixels in fields(chain.from_iterable(reads)):
                    if not ticks and interlaced and header[2] & 1:
                        continue
                    if ticks and tick - ticks[0] >= seconds * 8000:
                        break
                    ticks.append(tick)
                    raw.write(pixels)
        if not ready(bridge.signal()):
            raise RuntimeError("Lost signal during recording")
    gaps = [b-a for a,b in zip(ticks, ticks[1:]) if not 120 <= b-a <= 148]
    print(f"{len(ticks)} fields, irregular intervals: {gaps[:10]}")
    if gaps or len(ticks) < seconds * 58:
        raise RuntimeError("Incomplete capture. Check the source and USB bandwidth.")
    return interlaced, Fraction(8000 * (len(ticks)-1), ticks[-1]-ticks[0]).limit_denominator(1001)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=10, choices=range(1, 61), metavar="1-60")
    seconds = parser.parse_args().seconds
    folder = Path("captures")
    folder.mkdir(exist_ok=True)
    output = folder / datetime.now().strftime("roxio-%Y%m%d-%H%M%S-%f.mp4")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / "fields.yuyv"
        with path.open("wb") as raw:
            interlaced, rate = record(raw, seconds)
        print(f"Measured {float(rate):.4f} fields/s")
        # Preserve each 240p update without blending adjacent moments.
        video_filter = ("weave=first_field=top,bwdif=mode=send_field:parity=tff"
                        if interlaced else "scale=720:480:flags=neighbor")
        subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-f", "rawvideo", "-pix_fmt", "yuyv422",
            "-video_size", "720x240", "-framerate", str(rate), "-i", str(path),
            "-map", "0:v:0", "-an", "-vf", video_filter + ",setsar=8/9",
            "-t", str(seconds), "-c:v", "libx264", "-preset", "veryfast", "-crf", "15",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-n", str(output)
        ], check=True)
    print(output.resolve())


if __name__ == "__main__":
    main()
