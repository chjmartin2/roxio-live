"""Roxio Live — Windows preview and recording for the 1B80:E302 adapter."""
import ctypes
import os
import sys
import time
import tkinter as tk
from tkinter import messagebox

import numpy as np
from PIL import Image
from monitor import Meters, display, picture_dialog

from live import Feed, has_sync

BG, PANEL, EDGE = "#13161b", "#1b2027", "#343b46"
WHITE, MUTED, GREEN, RED = "#f0f3f6", "#a8b4c3", "#5de2b5", "#ff605e"
LUMA = np.clip(np.rint((np.arange(256)-16)*255/219), 0, 255).astype("uint8")
CHROMA = np.clip(np.rint((np.arange(256)-128)*255/224+128), 0, 255).astype("uint8")


def preview(pixels, size=None):
    # Expand studio-range YUYV to full-range YCbCr for Pillow's RGB conversion.
    src = np.frombuffer(pixels, dtype="uint8").reshape(240, 360, 4)
    out = np.empty((240, 720, 3), dtype="uint8")
    out[:, :, 0] = LUMA[src.reshape(240, 720, 2)[:, :, 0]]
    out[:, 0::2, 1:] = CHROMA[src[:, :, 1::2]]
    out[:, 1::2, 1:] = out[:, 0::2, 1:]
    rgb = Image.frombytes("YCbCr", (720, 240), out.tobytes()).convert("RGB")
    if size is None:
        return rgb
    return rgb.resize((size[0], 240), Image.Resampling.BILINEAR).resize(
        size, Image.Resampling.NEAREST)


def label(parent, text, color=WHITE, font=("Segoe UI", 10), **kw):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=font, bd=0, **kw)


class App:
    def __init__(self, root, feed=None):
        self.root = root
        self.feed = feed or Feed()
        self.mode = "idle"
        self.started = 0
        self.last_path = None
        self.closing = False
        self.diagnostic_panel = None
        self.drawn = None
        self.draws = 0
        self.rates = (time.monotonic(), 0, 0)
        self.fps = (0, 0)
        self.last_ui = 0
        self.error = ""
        self.pending_comb = False
        self.pending_sharp = False
        root.title("Roxio Live")
        root.configure(bg=EDGE)
        try:
            dark = ctypes.c_int(1)
            window = ctypes.windll.user32.GetParent(root.winfo_id())
            ctypes.windll.dwmapi.DwmSetWindowAttribute(window, 20, ctypes.byref(dark), 4)
        except (AttributeError, OSError):
            pass
        self.scale = max(1, root.winfo_fpixels("1i")/96)
        self.px = lambda n: int(n*self.scale)
        px = self.px
        height = min(px(600), root.winfo_screenheight()-px(300),
                     int(root.winfo_screenwidth()*.65))
        height = max(300, height)
        root.geometry(f"{max(px(700),height*4//3)}x{height+px(213)}")
        root.minsize(px(700), px(500))
        root.protocol("WM_DELETE_WINDOW", self.close)
        header = tk.Frame(root, bg=PANEL)
        header.pack(fill="x", pady=(0, 1))
        self.status = label(header, "●  Connecting", MUTED, ("Segoe UI Semibold", 10))
        self.status.pack(side="left", padx=px(18), pady=px(12))
        label(header, "NTSC   /   4:3", MUTED).pack(side="left")
        self.settings_button = tk.Button(header, text="Picture…", command=lambda: picture_dialog(self),
                                         bg=EDGE, fg=WHITE, bd=0, padx=px(10), pady=px(4),
                                         cursor="hand2", font=("Segoe UI", 10))
        self.settings_button.pack(side="right", padx=(0,px(16)))
        self.comb = tk.BooleanVar(value=True)
        self.switch = tk.Checkbutton(header, text="Comb filter", variable=self.comb,
                                     command=self.toggle_comb, bg=PANEL, fg=WHITE,
                                     activebackground=PANEL, activeforeground=GREEN,
                                     selectcolor="#36404d", disabledforeground=MUTED,
                                     font=("Segoe UI", 10), cursor="hand2", state="disabled",
                                     highlightthickness=0, padx=px(5))
        self.sharp = tk.BooleanVar(value=False)
        self.text_switch = tk.Checkbutton(header, text="Sharp text", variable=self.sharp,
                                          command=self.toggle_sharp, bg=PANEL, fg=WHITE,
                                          activebackground=PANEL, activeforeground=GREEN,
                                          selectcolor="#36404d", disabledforeground=MUTED,
                                          font=("Segoe UI", 10), cursor="hand2", state="disabled",
                                          highlightthickness=0, padx=px(5))
        self.text_switch.pack(side="right", padx=(px(5), px(15)))
        self.switch.pack(side="right", padx=px(5))

        bottom = tk.Frame(root, bg=PANEL)
        bottom.pack(side="bottom", fill="x", pady=(1, 0))
        sound = tk.Frame(bottom, bg=PANEL)
        sound.pack(fill="x", padx=px(18), pady=px(7))
        self.source = tk.StringVar(value="Mono · White")
        self.input = tk.OptionMenu(sound, self.source, "Mono · White", "Stereo", "Video only",
                                   command=self.set_source)
        self.input.configure(bg=EDGE, fg=WHITE, activebackground="#475362",
                             activeforeground=WHITE, bd=0, highlightthickness=0,
                             font=("Segoe UI",10), width=13)
        self.input.pack(side="left", padx=(0,px(16)))
        self.listen = tk.BooleanVar(value=False)
        self.listen_button = tk.Checkbutton(sound, text="Listen", variable=self.listen,
                                command=self.toggle_listen, bg=PANEL, fg=WHITE, selectcolor=EDGE,
                                activebackground=PANEL, activeforeground=GREEN, disabledforeground=MUTED,
                                font=("Segoe UI",10), cursor="hand2", highlightthickness=0)
        self.listen_button.pack(side="right", padx=(px(12),0))
        self.pad = tk.BooleanVar(value=self.feed.pad)
        self.pad_button = tk.Checkbutton(sound, text="Input pad", variable=self.pad,
                                command=lambda: self.feed.commands.put(("pad", self.pad.get())),
                                bg=PANEL, fg=WHITE, selectcolor=EDGE, activebackground=PANEL,
                                activeforeground=GREEN, disabledforeground=MUTED, font=("Segoe UI",10),
                                cursor="hand2", highlightthickness=0)
        self.pad_button.pack(side="right", padx=(px(10),0))
        self.meters = Meters(sound, px)
        self.meters.pack(side="left", fill="x", expand=True)
        tk.Frame(bottom, bg=EDGE, height=1).pack(fill="x")
        bar = tk.Frame(bottom, bg=PANEL)
        bar.pack(fill="x", padx=px(18), pady=(px(14), px(9)))
        self.record = tk.Button(bar, command=self.toggle_record, text="●   Record",
                                font=("Segoe UI Semibold", 11), width=13, bd=0,
                                pady=px(8), bg=RED, fg="#241013", cursor="hand2",
                                activebackground="#ff8885", activeforeground="#211316",
                                disabledforeground=MUTED, state="disabled")
        self.record.pack(side="left")
        self.timer = label(bar, "00:00:00", WHITE, ("Consolas", 15))
        self.timer.pack(side="left", padx=px(15))
        self.speed = label(bar, "Preview  —\nInput  —", MUTED, ("Segoe UI",9), justify="left")
        self.speed.pack(side="left")
        self.folder = tk.Button(bar, command=self.open_folder, text="Open captures",
                                bg=EDGE, fg=WHITE, activebackground="#475362",
                                activeforeground=WHITE, font=("Segoe UI", 10), bd=0,
                                padx=px(15), pady=px(8), cursor="hand2")
        self.folder.pack(side="right")
        self.diagnostic_button = tk.Button(bar, command=self.diagnostics, text="CGA Diagnostics",
                                           bg="#24433f", fg=GREEN, activebackground="#326158",
                                           activeforeground=WHITE, font=("Segoe UI Semibold",10),
                                           bd=0, padx=px(11), pady=px(8), cursor="hand2")
        self.diagnostic_button.pack(side="right", padx=(px(4),px(9)))
        root.bind("<Control-d>", lambda e: self.diagnostics())
        self.note = label(bottom, "Connecting to Roxio Video Capture USB…", MUTED,
                          ("Segoe UI", 9), anchor="w")
        self.note.pack(fill="x", padx=px(18), pady=(0, px(12)))
        self.screen = tk.Canvas(root, bg="black", highlightthickness=0, bd=0)
        self.screen.pack(fill="both", expand=True)
        self.picture = tk.Frame(self.screen, bg="black", bd=0)
        self.window = self.picture.winfo_id()
        self.message = self.screen.create_text(0, 0, fill=MUTED, font=("Segoe UI", 12),
                                               text="Connecting…", justify="center")
        root.bind("<Control-r>", lambda e: self.toggle_record())
        self.high_res = ctypes.windll.winmm.timeBeginPeriod(1) == 0
        self.feed.thread.start()
        root.after(25, self.update)

    def diagnostics(self):
        if self.closing:
            return
        if self.diagnostic_panel:
            self.diagnostic_panel.show()
            return
        try:
            from cga_panel import Panel
            self.diagnostic_panel = Panel(self, preview)
        except Exception as exc:
            messagebox.showerror("CGA Diagnostics", str(exc), parent=self.root)

    def set_source(self, value):
        self.feed.include_audio = value != "Video only"
        self.feed.audio.mono = value != "Stereo"
        if not self.feed.include_audio:
            self.listen.set(False)
            self.toggle_listen()

    def toggle_listen(self):
        self.feed.audio.monitor_error = ""
        self.feed.audio.listen = self.listen.get()

    def open_folder(self):
        try:
            self.feed.folder.mkdir(parents=True, exist_ok=True)
            os.startfile(self.feed.folder)
        except OSError as exc:
            messagebox.showerror("Captures", str(exc), parent=self.root)

    def toggle_comb(self):
        self.pending_comb = True
        self.switch.configure(state="disabled")
        self.feed.commands.put(("comb", self.comb.get()))

    def toggle_sharp(self):
        self.pending_sharp = True
        self.text_switch.configure(state="disabled")
        self.feed.commands.put(("sharp", self.sharp.get()))

    def toggle_record(self):
        if self.closing:
            return
        if self.mode == "recording":
            self.mode = "saving"
            self.feed.commands.put(("stop", None))
        elif self.mode == "idle" and self.live:
            self.mode = "starting"
            self.last_path = None
            self.feed.commands.put(("record", None))
        self.controls()

    @property
    def live(self):
        latest = self.feed.latest
        status = self.feed.status
        return bool(status is not None and has_sync(status) and latest
                    and time.monotonic()-latest[0] < .8)

    def controls(self):
        recording = self.mode == "recording"
        enabled = (recording or (self.mode == "idle" and self.live and
                  (not self.feed.include_audio or self.feed.audio.active))) and not self.closing
        self.record.configure(text={"idle": "●   Record", "starting": "Starting…",
                                    "recording": "■   Stop", "saving": "Saving…"}[self.mode],
                              state="normal" if enabled else "disabled",
                              bg=(WHITE if recording else RED) if enabled else EDGE)
        self.switch.configure(state="normal" if self.feed.status is not None
                              and not self.pending_comb and not self.closing else "disabled")
        self.text_switch.configure(state="normal" if self.feed.status is not None
                                   and not self.pending_sharp and not self.closing else "disabled")
        self.input.configure(state="normal" if self.mode == "idle" else "disabled")
        audio = self.feed.audio
        self.listen_button.configure(state="normal" if audio.active and not audio.monitor_error and self.feed.include_audio
                                     else "disabled")
        self.pad_button.configure(state="normal" if audio.active else "disabled")
        if self.listen.get() and not audio.listen:
            self.listen.set(False)
        self.meters.show(audio.levels)
        if audio.monitor_error:
            self.note.configure(text="Monitor unavailable  •  " + audio.monitor_error, fg=RED)
        elif self.feed.include_audio and audio.error:
            self.note.configure(text="Audio unavailable  •  "+audio.error, fg=RED)
        elif self.mode == "idle" and not self.last_path and self.live and self.note.cget("fg") != RED:
            self.note.configure(text="720 × 480    •    H.264 MP4    •    " +
                                ("48 kHz AAC    •    Listen only affects playback"
                                 if self.feed.include_audio else "Video only"))

    def handle_events(self):
        while not self.feed.events.empty():
            event = self.feed.events.get()
            if event[0] == "diagnostics_error":
                if self.diagnostic_panel:
                    self.diagnostic_panel.fail(event[1])
            elif event[0] == "offline":
                self.error = event[1]
                self.pending_comb = False
                self.pending_sharp = False
                if self.mode == "starting":
                    self.mode = "idle"
            elif event[0] == "comb":
                self.comb.set(event[1])
                self.pending_comb = False
                self.error = ""
            elif event[0] == "sharp":
                self.sharp.set(event[1])
                self.pending_sharp = False
            elif event[0] == "recording":
                self.mode, self.started = "recording", event[1]
                self.note.configure(text="Recording   •   H.264 MP4   •   " +
                    (self.source.get() + "   •   48 kHz AAC" if self.feed.include_audio else "Video only"), fg=WHITE)
            elif event[0] == "saving":
                self.mode = "saving"
            elif event[0] == "finished":
                self.mode = "idle"
                self.last_path = event[2]
                self.note.configure(text=event[1], fg=GREEN if self.last_path and
                                    not event[1].startswith("Video only") else RED)
                if self.closing and (not self.last_path or event[1].startswith("Video only")):
                    messagebox.showerror("Recording", event[1], parent=self.root)

    def update(self):
        self.handle_events()
        if self.closing and not self.feed.thread.is_alive():
            self.handle_events()
            if self.diagnostic_panel and self.diagnostic_panel.busy():
                self.root.after(80, self.update)
                return
            if self.high_res:
                ctypes.windll.winmm.timeEndPeriod(1)
            self.root.destroy()
            return
        w, h = self.screen.winfo_width(), self.screen.winfo_height()
        latest = self.feed.latest
        live = self.live
        recording = self.mode == "recording"
        now = time.monotonic()
        if live and latest and not self.closing:
            unit = max(1, min(w//4, h//3))
            size = (unit*4, unit*3)
            if not self.drawn or self.drawn[1] != size:
                self.picture.place(relx=.5, rely=.5, width=size[0], height=size[1], anchor="center")
            if self.drawn != (latest[0], size):
                display(self.window, preview(latest[1]), *size)
                self.draws += 1
                self.drawn = (latest[0], size)
        if now - self.last_ui < .05:
            self.root.after(2, self.update)
            return
        self.last_ui = now
        prev, draws, total = self.rates
        if now - prev >= 1.5:
            self.fps = ((self.draws-draws)/(now-prev), (self.feed.total_fields-total)/(now-prev))
            self.rates = now, self.draws, self.feed.total_fields
            self.speed.configure(text=f"Preview  {self.fps[0]:.1f} fps\nInput  {self.fps[1]:.1f} Hz   •   MP4  59.94 fps")
        if self.closing:
            self.status.configure(text="Closing…", fg=MUTED)
        elif live and latest:
            self.status.configure(text="●  Recording" if recording else "●  Live",
                                  fg=RED if recording else GREEN)
            self.screen.itemconfigure(self.message, text="")
        else:
            self.picture.place_forget()
            self.drawn = None
            offline = self.feed.status is None
            self.status.configure(text="●  Connecting" if offline else "●  No signal", fg="#f1b867")
            self.screen.coords(self.message, w//2, h//2)
            msg = ("Waiting for Roxio USB\n"+self.error if offline else
                   "Waiting for 60 Hz video\nCheck the yellow composite input")
            self.screen.itemconfigure(self.message, width=max(1, w-40), text=msg)
        self.controls()
        elapsed = int(time.monotonic()-self.started) if recording else 0
        self.timer.configure(text=f"{elapsed//3600:02d}:{elapsed//60%60:02d}:{elapsed%60:02d}",
                             fg=RED if recording else WHITE)
        self.root.after(2 if live else 90, self.update)

    def close(self):
        self.closing = True
        if self.diagnostic_panel:
            self.diagnostic_panel.stop()
        self.diagnostic_button.configure(state="disabled")
        self.feed.shutdown.set()
        self.controls()


def main():
    ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    app = App(root)
    if "--diagnostics" in sys.argv:
        root.after(300, app.diagnostics)
    try:
        root.mainloop()
    finally:
        app.feed.shutdown.set()
        app.feed.thread.join()


if __name__ == "__main__":
    main()
