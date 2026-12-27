"""Interactive hardware smoke test. Opens the window and records to a temporary folder."""
import ctypes
import json
import subprocess
import tempfile
import time
import tkinter as tk
from pathlib import Path
from PIL import ImageGrab

from live import Feed
from roxio_live import App
from roxio_audio import Wave

# Exercise the physical output queue without making the test audible.
play = Wave.play
submitted = []
def muted_send(self, pcm):
    submitted.append(len(pcm))
    play(self, bytes(len(pcm)))
Wave.play = muted_send

ctypes.windll.user32.SetProcessDPIAware()
with tempfile.TemporaryDirectory() as temp:
    root = tk.Tk()
    app = App(root, Feed(Path(temp)))
    deadline = time.monotonic() + 25
    saved = []
    failed = []
    steps = iter(["live", "first", "comb", "picture", "stop", "restart", "close"])

    def step(stage=None):
        try:
            stage = stage or next(steps)
            if time.monotonic() > deadline:
                raise TimeoutError(stage)
            if stage == "live":
                if not app.live or not app.drawn or not app.feed.audio.active:
                    root.after(100, step, stage)
                    return
                app.listen_button.invoke()
                app.record.invoke()
            elif stage == "first":
                assert app.mode == "recording", app.note["text"]
                assert app.feed.audio.listen and submitted
                app.listen_button.invoke()
                print("Meter", app.feed.audio.levels, "Y range", min(app.feed.latest[1][::2]), max(app.feed.latest[1][::2]))
                app.switch.invoke()
                app.text_switch.invoke()
            elif stage == "comb":
                assert app.feed.comb is False and app.feed.sharp and app.live
                assert not app.feed.audio.listen
                print("Meter", app.feed.audio.levels, "Y range", min(app.feed.latest[1][::2]), max(app.feed.latest[1][::2]))
                app.settings_button.invoke()
                next(btn for btn in app.panel.winfo_children() if isinstance(btn,tk.Button)
                     and btn.cget("text") == "Softer blend").invoke()
                app.panel.destroy()
            elif stage == "picture":
                assert app.feed.picture["Color bandwidth"] == app.feed.picture["Luma peaking"] == 0
                hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
                Path("captures").mkdir(exist_ok=True)
                ImageGrab.grab(window=hwnd).save("captures/live-test.png")
                app.listen_button.invoke()
            elif stage == "stop":
                assert app.feed.comb and not app.feed.sharp and app.live
                assert app.feed.audio.listen
                app.listen_button.invoke()
                app.record.invoke()
            elif stage == "restart":
                if app.mode == "saving":
                    root.after(100, step, stage)
                    return
                assert app.last_path, app.note["text"]
                data = app.feed.audio.since(0)
                elapsed = data[-1][1]-data[0][1]
                assert abs(elapsed-(len(data)-1)*.02) < .08
                saved.append(app.last_path)
                app.record.invoke()
            elif stage == "close":
                assert app.mode == "recording"
                app.close()
                return
            print(stage, app.mode, app.feed.status, app.feed.comb, app.fps)
            root.after(1100, step)
        except Exception as exc:
            failed.append(exc)
            app.close()

    root.after(250, step)
    root.mainloop()
    if failed:
        raise failed[0]
    saved.append(app.last_path)
    assert len(set(saved)) == 2 and all(saved)
    for clip in saved:
        streams = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-of", "json",
                    "-show_entries", "stream=codec_type,width,height,duration,nb_frames,channels,sample_rate",
                    str(clip)]))["streams"]
        print(streams)
        assert [s["codec_type"] for s in streams] == ["video", "audio"]
        assert streams[1]["channels"] == 2 and streams[1]["sample_rate"] == "48000"
        assert abs(float(streams[0]["duration"])-float(streams[1]["duration"])) < .025
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(clip), "-f", "null", "-"],
                       check=True)
