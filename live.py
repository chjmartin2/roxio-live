"""Roxio preview and recording. No UI calls on worker threads."""
from contextlib import closing, ExitStack
from datetime import datetime
from itertools import chain
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import tempfile
import time

from capture import Bridge, PICTURE, fields, streaming
from isochronous import stream
from roxio_probe import open_video
from roxio_audio import Audio, AudioTrack, input_pad, line_input

APP_PATH = Path(sys.executable if getattr(sys, "frozen", False) else __file__)
CAPTURES = APP_PATH.resolve().parent / "captures"
RATE = "60000/1001"


def has_sync(status):
    # Accept 60 Hz horizontal/vertical lock even when the decoder's other
    # loops haven't all settled (0x20 also produced usable retro video).
    return status & 0x60 == 0x20


def frame_index(elapsed_ticks):
    # 8000 USB microframes/sec, rounded to the output time base.
    return (elapsed_ticks * 15 + 1001) // 2002


class Movie:
    """Encode on a separate thread. Never block USB on an encoder or disk stall."""
    def __init__(self, folder, interlaced, events, audio=None):
        self.audio = audio
        self.events = events
        self.frames = queue.Queue(maxsize=120)
        self.end = threading.Event()
        self.path = folder / datetime.now().strftime("Roxio-%Y%m%d-%H%M%S-%f.mp4")
        self.interlaced = interlaced
        self.origin = None
        self.reason = ""
        self.thread = threading.Thread(target=self.encode, name="MP4 writer")

    def finish(self, reason=""):
        self.reason = reason
        self.end.set()

    def push(self, tick, header, pixels):
        if self.interlaced and self.origin is None and header[2] & 1:
            return
        try:
            self.frames.put_nowait((tick, time.monotonic(), pixels))
            if self.origin is None:
                self.origin = tick
        except queue.Full:
            self.finish("Encoder fell behind")

    def encode(self):
        error = ""
        process = None
        filename = self.path
        track = None
        work = ExitStack()
        audio_error = ""
        frames = repeats = 0
        first = last = None
        try:
            filename.parent.mkdir(parents=True, exist_ok=True)
            if self.audio:
                tmp = Path(work.enter_context(tempfile.TemporaryDirectory(dir=filename.parent)))
                pcm = tmp / "line.pcm"
                merged = tmp / "with-audio.mp4"
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                raise OSError("FFmpeg is missing from PATH")
            filters = ("weave=first_field=top,bwdif=mode=send_field:parity=tff"
                       if self.interlaced else "scale=720:480:flags=neighbor")
            args = [ffmpeg, "-nostdin", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuyv422",
                    "-video_size", "720x240", "-framerate", RATE, "-i", "pipe:0",
                    "-map", "0:v:0", "-an", "-vf", filters + ",setsar=8/9", "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "15", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", "-n", str(filename)]
            while not self.end.is_set() or not self.frames.empty():
                try:
                    tick, arrived, pixels = self.frames.get(timeout=.05)
                except queue.Empty:
                    continue
                if first is None:
                    first = tick
                    if self.audio:
                        track = AudioTrack(self.audio, work.enter_context(pcm.open("wb")), arrived-.022)
                    process = subprocess.Popen(args, stdin=subprocess.PIPE,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                               creationflags=subprocess.CREATE_NO_WINDOW)
                if track:
                    try:
                        track.drain(arrived)
                    except OSError as exc:
                        track = None
                        audio_error = str(exc)
                target = frame_index(tick - first)
                if target < frames:
                    continue
                while frames < target:
                    process.stdin.write(last)
                    frames += 1
                    repeats += 1
                process.stdin.write(pixels)
                frames += 1
                last = pixels
            if self.interlaced and frames % 2:
                process.stdin.write(last)
                frames += 1
            if not frames:
                raise OSError("Recording stopped before the first frame")
            if track:
                try:
                    audio_rate = track.complete(frames*1001/60000)
                except OSError as exc:
                    track = None
                    audio_error = str(exc)
        except Exception as exc:
            error = str(exc)
        finally:
            if process:
                try:
                    process.stdin.close()
                except OSError as exc:
                    error = str(exc)
                try:
                    if process.wait(timeout=30):
                        error = "FFmpeg failed to save video. Check free disk space."
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    error = "FFmpeg timed out while saving"
            if track and not error:
                try:
                    # Keep the completed silent video until the A/V mux succeeds.
                    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(filename),
                                    "-f", "s16le", "-ar", str(audio_rate), "-ac", "2", "-i", str(pcm),
                                    "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                                    "-c:a", "aac", "-ar", "48000", "-b:a", "192k",
                                    "-movflags", "+faststart", "-n", str(merged)],
                                   check=True, creationflags=subprocess.CREATE_NO_WINDOW)
                    merged.replace(filename)
                except (OSError, subprocess.SubprocessError) as exc:
                    audio_error = str(exc)
            try:
                work.close()
            except OSError as exc:
                self.reason = "Temporary file cleanup failed"
            self.end.set()
            message = error or f"Saved {filename.name}"
            if audio_error:
                print("Audio finalization:", audio_error)
                message = "Video only • " + audio_error[:65]
            elif not error and self.audio:
                message += "  •  AAC"
            if self.reason:
                message += "  •  " + self.reason
            if repeats:
                message += f"  •  {repeats} repeated frames"
            self.events.put(("finished", message, None if error else filename))


class Feed:
    """One owner of MI_00 supplies the latest preview and the full-rate encoder."""
    def __init__(self, folder=CAPTURES):
        self.folder = folder
        self.events = queue.SimpleQueue()
        self.commands = queue.SimpleQueue()
        self.shutdown = threading.Event()
        self.latest = None
        self.status = None
        self.comb = True
        self.sharp = False
        self.picture = {}
        self.audio = Audio()
        self.include_audio = True
        self.pad = True
        self.total_fields = 0
        self.diagnostics = None
        self.movie = None
        self.thread = threading.Thread(target=self.run, name="Roxio USB")

    def stop_movie(self, reason=""):
        if self.movie and not self.movie.end.is_set():
            self.movie.finish(reason)
            self.events.put(("saving",))

    def commands_for(self, bridge):
        while not self.commands.empty():
            action, value = self.commands.get()
            if action == "comb":
                bridge.set_comb_filter(value)
                self.comb = value
                self.events.put(("comb", value))
            elif action == "sharp":
                bridge.set_trap(not value)
                self.sharp = value
                self.events.put(("sharp", value))
            elif action == "pad":
                input_pad(bridge, value)
                self.pad = value
            elif action == "picture":
                for key, setting in value.items():
                    bridge.picture(key, setting)
                    self.picture[key] = setting
            elif action == "record":
                if not has_sync(self.status):
                    self.events.put(("finished", "Waiting for a 60 Hz signal", None))
                elif not self.movie or not self.movie.thread.is_alive():
                    if self.include_audio and not self.audio.active:
                        self.events.put(("finished", "Audio unavailable. Select Video only to continue.", None))
                        continue
                    self.movie = Movie(self.folder, bool(self.status & 0x80), self.events,
                                       self.audio if self.include_audio else None)
                    self.movie.thread.start()
                    self.events.put(("recording", time.monotonic()))
            elif action == "stop":
                self.stop_movie()

    def packets(self, bridge, reads):
        poll = last_good = time.monotonic()
        for block in reads:
            if self.shutdown.is_set():
                break
            now = time.monotonic()
            if now >= poll:
                self.status = bridge.get(0x25, 0x1f)
                poll = now + .35
                if has_sync(self.status):
                    last_good = now
                elif now - last_good > 1.5:
                    self.stop_movie("Signal lost")
            self.commands_for(bridge)
            yield from block

    def deliver(self, tick, header, pixels):
        self.total_fields += 1
        self.latest = (time.monotonic(), pixels)
        movie = self.movie
        if movie and not movie.end.is_set():
            movie.push(tick, header, pixels)
        else:
            movie = None
        diag = self.diagnostics
        if diag is not None:
            try:
                diag.push(tick, header[2], pixels, self.status,
                          movie.path.name if movie else None, movie.origin if movie else None)
            except Exception as exc:
                # Never let optional instrumentation stop USB or a running MP4.
                self.diagnostics = None
                self.events.put(("diagnostics_error", str(exc)))

    def session(self):
        with open_video() as (usb, handle, file), ExitStack() as setup:
            bridge = Bridge(usb, handle)
            bridge.identify()
            bridge.composite()
            try:
                setup.enter_context(line_input(bridge, self.pad))
            except OSError as exc:
                self.audio.error = str(exc)
            else:
                if self.audio.thread.ident is not None:
                    mono = self.audio.mono
                    self.audio = Audio()
                    self.audio.mono = mono
                self.audio.thread.start()
                setup.callback(self.audio.thread.join)
                setup.callback(self.audio.stop.set)
            try:
                bridge.set_comb_filter(self.comb)
                bridge.set_trap(not self.sharp)
                for key, setting in self.picture.items():
                    bridge.picture(key, setting)
                self.events.put(("comb", self.comb))
                self.events.put(("sharp", self.sharp))
                with streaming(bridge, 6) as self.status:
                    with closing(stream(usb, handle, file, 6, 2**31, 80)) as reads:
                        for tick, header, pixels in fields(self.packets(bridge, reads)):
                            self.deliver(tick, header, pixels)
            finally:
                # Keep the input running until the encoder has the final PCM block.
                self.stop_movie("Video disconnected" if not self.shutdown.is_set() else "")
                if self.movie:
                    self.movie.thread.join()
                if not self.comb:
                    bridge.set_comb_filter(True)
                if self.sharp:
                    bridge.set_trap(True)
                for key in self.picture:
                    bridge.picture(key, PICTURE[key][-1])

    def run(self):
        while not self.shutdown.is_set():
            try:
                self.session()
            except Exception as exc:
                self.events.put(("offline", str(exc)))
            finally:
                self.latest = self.status = None
                self.stop_movie("Video disconnected" if not self.shutdown.is_set() else "")
            if self.shutdown.wait(2):
                break
        if self.movie:
            self.movie.thread.join()
