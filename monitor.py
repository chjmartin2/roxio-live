"""Preview rendering, metering and picture controls for the Roxio Live window."""
import ctypes as c
import struct
import tkinter as tk
from capture import PICTURE

user = c.windll.user32
gdi = c.windll.gdi32
user.GetDC.argtypes = (c.c_void_p,)
user.GetDC.restype = c.c_void_p
user.ReleaseDC.argtypes = (c.c_void_p, c.c_void_p)
gdi.StretchDIBits.argtypes = (c.c_void_p,) + (c.c_int,)*8 + (c.c_void_p, c.c_void_p, c.c_uint, c.c_ulong)
DIB = struct.pack("<IiiHHIIiiII", 40, 720, -240, 1, 24, 0, 0, 0, 0, 0, 0)


def display(window, rgb, width, height):
    """Scale a single progressive update in GDI, avoiding large Tk photo allocations."""
    dc = user.GetDC(window)
    if not dc:
        return
    try:
        # Top-down 24-bit DIB. 720 RGB triplets are already DWORD aligned.
        gdi.StretchDIBits(dc, 0, 0, width, height, 0, 0, 720, 240,
                          rgb.tobytes("raw", "BGR"), DIB, 0, 0x00cc0020)
    finally:
        user.ReleaseDC(window, dc)


class Meters(tk.Canvas):
    def __init__(self, parent, px):
        super().__init__(parent, width=px(235), height=px(51), bg=parent["bg"],
                         bd=0, highlightthickness=0)
        self.px = px
        self.cache = None

    def show(self, levels):
        width = self.winfo_width()
        if levels is None:
            levels = ((-100, -100), (-100, -100))
        values = tuple(round(float(v), 1) for pair in levels for v in pair)
        if self.cache == (width, values):
            return
        self.cache = width, values
        self.delete("all")
        px = self.px
        left, right = px(17), width-px(47)
        if right <= left:
            return

        def x(db):
            return left + (max(-60, min(0, db))+60)/60 * (right-left)

        for db in (-60, -36, -18, -6, 0):
            self.create_text(x(db), px(7), text=str(db), fill="#a8b4c3", font=("Segoe UI", 8))
        self.create_text(width-px(2), px(7), anchor="e", text="dBFS",
                         fill="#a8b4c3", font=("Segoe UI", 8))
        for i, name in enumerate("LR"):
            rms, peak = values[i], values[i+2]
            y = px(23+17*i)
            self.create_text(0, y, anchor="w", text=name, fill="#dce4ed", font=("Segoe UI", 9))
            self.create_rectangle(left, y-px(4), right, y+px(4), fill="#333d48", width=0)
            for a, b, color in ((-60,-18,"#5de2b5"),(-18,-6,"#f2c260"),(-6,0,"#ff605e")):
                if rms > a:
                    self.create_rectangle(x(a), y-px(4), x(min(rms, b)), y+px(4), fill=color, width=0)
            if peak > -60:
                self.create_line(x(peak), y-px(5), x(peak), y+px(5), width=px(2),
                                 fill="#ff605e" if peak >= -.5 else "white")
            self.create_text(width-px(1), y, anchor="e", text=f"{rms:.1f}" if rms > -90 else "–",
                             fill="#ff605e" if peak >= -.5 else "#dce4ed", font=("Consolas", 9))


def picture_dialog(app):
    if getattr(app, "panel", None) and app.panel.winfo_exists():
        app.panel.lift()
        return
    panel = app.panel = tk.Toplevel(app.root)
    panel.title("Picture controls")
    panel.transient(app.root)
    panel.resizable(False, False)
    bg, text, px = "#1b2027", "#f0f3f6", app.px
    panel.configure(bg=bg, padx=px(18), pady=px(16))
    values, labels = {}, {}
    app.settings = getattr(app, "settings", {k: v[-1] for k, v in PICTURE.items()})

    def show(name):
        value = values[name].get()
        if name == "Color bandwidth":
            value = ("620 kHz", "800 kHz", "920 kHz", "1 MHz")[value]
        elif name == "Luma peaking":
            value = ("Off", "Low", "Medium", "High")[value]
        elif name == "Hue":
            value = f"{round(value*180/128)}°"
        labels[name].configure(text=value)

    def send():
        changed = {k: v.get() for k,v in values.items() if app.settings[k] != v.get()}
        if changed:
            app.settings.update(changed)
            app.feed.commands.put(("picture", changed))

    def change(name):
        show(name)
        if getattr(app, "debounce", None):
            app.root.after_cancel(app.debounce)
        app.debounce = app.root.after(65, send)

    for i, (name, (_, _, low, high, _)) in enumerate(PICTURE.items()):
        values[name] = tk.IntVar(value=app.settings[name])
        tk.Label(panel, text=name, bg=bg, fg=text, font=("Segoe UI", 10)).grid(row=i, column=0, sticky="w")
        tk.Scale(panel, variable=values[name], from_=low, to=high, resolution=1,
                 orient="horizontal", showvalue=0, bg=bg, troughcolor="#374351",
                 highlightthickness=0, sliderrelief="flat", sliderlength=px(18),
                 length=px(200), width=px(14), activebackground="#5de2b5",
                 command=lambda _, n=name: change(n)).grid(row=i, column=1, padx=px(12), pady=px(8))
        labels[name] = tk.Label(panel, bg=bg, fg="#5de2b5", font=("Segoe UI",10), width=8, anchor="e")
        labels[name].grid(row=i, column=2)
        show(name)

    def preset(soft):
        for name in values:
            if not soft:
                values[name].set(PICTURE[name][-1])
            elif name in ("Luma peaking", "Color bandwidth"):
                values[name].set(0)
            show(name)
        if not app.comb.get():
            app.comb.set(True)
            app.toggle_comb()
        if app.sharp.get():
            app.sharp.set(False)
            app.toggle_sharp()
        send()

    tk.Label(panel, text="Changes affect the preview and recording.", bg=bg,
             fg="#a8b4c3", font=("Segoe UI", 9)).grid(row=6, columnspan=3, sticky="w", pady=px(8))
    for i, (caption, action) in enumerate([("Softer blend", lambda: preset(True)),
                                           ("Reset defaults", lambda: preset(False)), ("Done", panel.destroy)]):
        tk.Button(panel, text=caption, command=action, bg="#35404d", fg=text,
                  font=("Segoe UI", 10), bd=0, padx=px(10), pady=px(6)).grid(row=7, column=i)
