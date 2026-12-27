"""Windows wave input for the USB 2861 line, with independent local monitoring."""
import ctypes as c
from ctypes import wintypes as w
from collections import deque
from contextlib import contextmanager
import re
import queue
import struct
import threading
import time

import numpy as np
from roxio_probe import control

mm = c.WinDLL("winmm")
HZ = 48000
COUNT = 960
BLOCK = COUNT * 4
FMT = struct.pack("<HHIIHHH", 1, 2, HZ, HZ*4, 4, 16, 0)


def codec_ready(bridge):
    for _ in range(20):
        if not bridge.read(0x43) & 1:
            return
        time.sleep(.002)
    raise OSError("AC97 busy")


def codec_read(bridge, reg):
    codec_ready(bridge)
    bridge.write(0x42, reg | 128)
    codec_ready(bridge)
    return int.from_bytes(control(bridge.usb, bridge.handle, 0, 0x40, length=2), "little")


def codec_write(bridge, reg, value):
    codec_ready(bridge)
    control(bridge.usb, bridge.handle, 0, 0x40, data=value.to_bytes(2, "little"))
    bridge.write(0x42, reg)
    codec_ready(bridge)


def input_pad(bridge, enabled):
    # The EM202 direct line path bypasses mixer attenuation. Use the chip's
    # internal stereo mix with attenuated line volume for hot RCA sources.
    if enabled:
        codec_write(bridge, 0x10, 0x1818)
        codec_write(bridge, 0x1a, 0x0505)
    else:
        codec_write(bridge, 0x1a, 0x0404)
        codec_write(bridge, 0x10, 0x0808)
    if codec_read(bridge, 0x1a) != (0x0505 if enabled else 0x0404):
        raise OSError("Input selection failed")


@contextmanager
def line_input(bridge, pad=False):
    """Enable only the ADC and line recording path. Restore the device on exit."""
    if (codec_read(bridge, 0x7c), codec_read(bridge, 0x7e)) != (0x8384, 0x7650):
        raise OSError("Unrecognized AC97 codec")
    old = {r: codec_read(bridge, r) for r in (0x10, 0x1a, 0x1c)}
    source, clock = bridge.read(14), bridge.read(15)
    try:
        bridge.write(15, clock | 0x80)
        bridge.write(14, (source & 0x3f) | 0x80)
        input_pad(bridge, pad)
        codec_write(bridge, 0x1c, 0)
        yield
    finally:
        for addr, value in reversed(old.items()):
            codec_write(bridge, addr, value)
        bridge.write(14, source)
        bridge.write(15, clock)


def device_index():
    ids = []
    for i in range(mm.waveInGetNumDevs()):
        caps = c.create_string_buffer(80)
        if not mm.waveInGetDevCapsW(i, caps, len(caps)):
            name = c.wstring_at(c.addressof(caps)+8, 32).split("\0")[0]
            if re.fullmatch(r"Line \((?:\d+- )?USB 2861 Device\)", name, re.I):
                ids.append(i)
    if len(ids) != 1:
        raise OSError("Expected one USB 2861 line input")
    return ids[0]


class Header(c.Structure):
    _fields_ = [("data", c.c_void_p), ("length", w.DWORD), ("recorded", w.DWORD),
                ("user", c.c_size_t), ("flags", w.DWORD), ("loops", w.DWORD),
                ("next", c.c_void_p), ("reserved", c.c_size_t)]


def check(result):
    if result:
        raise OSError(f"Windows wave device error {result}")


class Wave:
    def __init__(self, output=False):
        self.handle = w.HANDLE()
        self.prefix = "waveOut" if output else "waveIn"
        self.queue = deque()
        check(getattr(mm, self.prefix+"Open")(c.byref(self.handle),
              -1 if output else device_index(), FMT, 0, 0, 0))
        try:
            for _ in range(5 if output else 64):
                data = c.create_string_buffer(BLOCK)
                header = Header(c.addressof(data), BLOCK)
                self.call("PrepareHeader", header)
                self.queue.append((data, header))
                if not output:
                    self.call("AddBuffer", header)
            if not output:
                self.call("Start")
        except Exception:
            self.close()
            raise

    def call(self, name, header=None):
        args = () if header is None else (c.byref(header), c.sizeof(header))
        check(getattr(mm, self.prefix+name)(self.handle, *args))

    def read(self):
        buf, header = self.queue[0]
        if not header.flags & 1:  # WHDR_DONE
            return None
        pcm = buf[:header.recorded]
        self.call("AddBuffer", header)
        self.queue.rotate(-1)
        return pcm

    def play(self, pcm):
        buf, header = self.queue[0]
        if header.flags & 16:  # WHDR_INQUEUE
            return
        buf.raw = pcm
        self.call("Write", header)
        self.queue.rotate(-1)

    def close(self):
        self.call("Reset")
        for _, header in self.queue:
            self.call("UnprepareHeader", header)
        self.call("Close")


def route(pcm, mono):
    if not mono:
        return pcm
    samples = np.frombuffer(pcm, "<i2").reshape(-1, 2)
    return samples[:, 0].repeat(2).tobytes()


class Meters:
    def __init__(self):
        self.history = deque(maxlen=15)
        self.peaks = np.zeros(2)

    def measure(self, pcm):
        x = np.frombuffer(pcm, "<i2").reshape(-1, 2).astype(np.float32)/32768
        self.history.append(np.mean(x*x, axis=0))
        self.peaks = np.maximum(self.peaks*.96, np.max(np.abs(x), axis=0))
        rms = np.sqrt(np.mean(self.history, axis=0))
        return tuple(20*np.log10(np.maximum(v, .00001)) for v in (rms, self.peaks))


class Audio:
    """A rolling PCM buffer lets video recording align to the first field."""
    def __init__(self):
        self.mono = True
        self.listen = False
        self.levels = None
        self.error = ""
        self.monitor_error = ""
        self.lock = threading.Lock()
        self.blocks = deque(maxlen=250)
        self.sequence = 0
        self.playback = queue.Queue(maxsize=6)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="Roxio line input")

    @property
    def active(self):
        return self.levels is not None and not self.error

    def since(self, sequence):
        with self.lock:
            return [b for b in self.blocks if b[0] > sequence]

    def run(self):
        # On this host, waveOutOpen interrupts existing WinMM input for ~230 ms.
        # Open once before capture, then toggle writes without reopening the device.
        try:
            monitor = Wave(output=True)
        except OSError as exc:
            self.monitor_error = str(exc)
            monitor = None
        player = threading.Thread(target=self.monitor, args=(monitor,), name="Local playback")
        player.start()
        try:
            while not self.stop.is_set():
                try:
                    self.pump()
                except Exception as exc:
                    self.error = str(exc)
                finally:
                    self.levels = None
                self.stop.wait(2)
        finally:
            self.stop.set()
            player.join()

    def monitor(self, monitor):
        if monitor is None:
            return
        playing = False
        try:
            while not self.stop.is_set():
                if not self.listen or not self.active:
                    if playing:
                        monitor.call("Reset")
                        playing = False
                    self.stop.wait(.01)
                    continue
                if not playing:
                    playing = True
                    while not self.playback.empty():
                        self.playback.get_nowait()
                try:
                    pcm = self.playback.get(timeout=.025)
                except queue.Empty:
                    continue
                if self.listen:
                    monitor.play(route(pcm, self.mono))
        except OSError as exc:
            self.listen = False
            self.monitor_error = str(exc)
        finally:
            monitor.close()

    def pump(self):
        source = Wave()
        meter = Meters()
        last = time.monotonic()
        try:
            while not self.stop.is_set():
                pcm = source.read()
                now = time.monotonic()
                if not pcm:
                    if now - last > 1:
                        raise OSError("No samples from Roxio line")
                    self.stop.wait(.003)
                    continue
                last = now
                if len(pcm) != BLOCK:
                    raise OSError("Short audio buffer")
                with self.lock:
                    self.sequence += 1
                    self.blocks.append((self.sequence, now, pcm))
                self.levels = meter.measure(pcm)
                self.error = ""
                if self.listen:
                    try:
                        self.playback.put_nowait(pcm)
                    except queue.Full:
                        pass
        finally:
            source.close()


class AudioTrack:
    def __init__(self, audio, file, start):
        self.audio, self.file, self.start = audio, file, start
        self.sequence = self.count = 0
        self.mono = audio.mono

    def drain(self, end):
        for seq, timestamp, pcm in self.audio.since(self.sequence):
            if timestamp - COUNT/HZ >= end:
                break
            if self.sequence and seq != self.sequence + 1:
                raise OSError("Audio queue overflow")
            self.sequence = seq
            if timestamp <= self.start and not self.count:
                continue
            if not self.count:
                keep = min(COUNT, max(1, round((timestamp-self.start)*HZ)))
                pcm = pcm[-keep*4:]
            routed = route(pcm, self.mono)
            self.file.write(routed)
            self.count += len(routed)//4

    def complete(self, duration):
        target = round(duration*HZ)
        end = self.start + duration
        deadline = time.monotonic() + .3
        self.drain(end)
        while self.count < target and time.monotonic() < deadline:
            time.sleep(.01)
            self.drain(end + .02)
        if not self.count or abs(self.count - target) > max(HZ*.10, target*.005):
            raise OSError(f"Audio timing error ({self.count} of {target} samples)")
        self.file.truncate(min(target, self.count)*4)
        self.file.close()
        return round(min(self.count, target)/duration)
