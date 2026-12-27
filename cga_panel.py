"""Companion window for live CGA measurements. Only the Tk thread draws here."""
from pathlib import Path
import os
import tkinter as tk
from tkinter import messagebox
from PIL import Image, ImageTk
from cga_diagnostics import Diagnostics

BG, PANEL, LINE = "#11161e", "#1b2430", "#303e50"
TEXT, MUTED, GREEN, GOLD, RED = "#f3f6fa", "#a9b9ce", "#62e6b5", "#ffd583", "#ff8477"


def clock(t):
    return f"{int(t)//60:02d}:{int(t)%60:02d}"


class Panel:
    def __init__(self, app, preview):
        self.app, self.preview = app, preview
        self.job = None
        self.data = {}
        self.px = px = app.px
        self.win = w = tk.Toplevel(app.root)
        w.title("CGA Diagnostics  ·  Roxio Live")
        w.configure(bg=BG)
        w.protocol("WM_DELETE_WINDOW", self.hide)
        w.bind("<Escape>", lambda e:self.hide())
        w.bind("<Control-d>", lambda e:self.hide())
        w.bind("<Control-r>", lambda e:app.toggle_record())
        header = tk.Frame(w,bg=BG)
        header.pack(fill="x",padx=px(16),pady=(px(13),px(8)))
        self.state = self.label(header,"●  Starting",GREEN,10,True)
        self.state.pack(side="left")
        self.elapsed = self.label(header,"00:00",TEXT,12,mono=True)
        self.elapsed.pack(side="right")
        self.scene = self.label(w, "Waiting for video",TEXT,16,True)
        self.scene.pack(anchor="w",padx=px(16),pady=(0,px(11)))
        cards = tk.Frame(w,bg=BG)
        cards.pack(fill="x",padx=px(16))
        self.values = []
        for i,name in enumerate(("Suspect fields / s","Changes / s","Drift · lines/s")):
            cards.columnconfigure(i,weight=1,uniform="cols")
            card = tk.Frame(cards,bg=PANEL)
            card.grid(row=0,column=i,sticky="ew",padx=(0,px(5) if i!=2 else 0))
            self.label(card,name,MUTED,9).pack(anchor="w",padx=px(11),pady=(px(7),0))
            value = self.label(card,"—",TEXT,17,True)
            value.pack(anchor="w",padx=px(11),pady=(0,px(7)))
            self.values.append(value)
        mid = tk.Frame(w,bg=BG)
        mid.pack(fill="x",padx=px(16),pady=(px(13),px(5)))
        self.label(mid,"SCANLINES   /   LAST 60 SECONDS",MUTED,9,True).pack(side="left")
        self.row_info = self.label(mid,"No streaks",GREEN,9)
        self.row_info.pack(side="right")
        self.canvas = tk.Canvas(w,width=px(475),height=px(153),bg=BG,highlightthickness=0,bd=0)
        self.canvas.pack(fill="both",expand=True,padx=px(16))
        self.legend = self.label(w,"Amber • suspect lines      Mint • affected fields      Blue • field gap",MUTED,9)
        self.legend.pack(anchor="w",padx=px(16),pady=(0,px(10)))
        foot = tk.Frame(w,bg=PANEL)
        foot.pack(fill="x",padx=px(16))
        self.details=[]
        for i in range(4):
            v=self.label(foot,"—",MUTED if i else TEXT,10 if i < 2 else 9)
            v.pack(anchor="w",padx=px(11),pady=(px(6 if not i else 2),px(7 if i==3 else 0)))
            self.details.append(v)
        self.status = self.label(w,"",MUTED,9)
        self.status.pack(anchor="w",padx=px(16),pady=(px(8),0))
        controls=tk.Frame(w,bg=BG)
        controls.pack(fill="x",padx=px(16),pady=(px(9),px(16)))
        self.toggle = self.button(controls,"Stop analysis",self.switch)
        self.mark = self.button(controls,"Save 5 s clip",self.bookmark)
        self.folder = self.button(controls,"Open results",self.open_folder)
        self.button(controls,"Hide",self.hide,right=True)
        w.update_idletasks()
        width = max(w.winfo_reqwidth(), px(505))
        height = min(max(px(574),w.winfo_reqheight()), w.winfo_screenheight()-px(85))
        w.minsize(width, min(height,px(505)))
        a = app.root
        x = a.winfo_rootx()+a.winfo_width()+px(12)
        if x+width > a.winfo_screenwidth()-px(5):
            x = max(0,a.winfo_rootx()-width-px(12))
        y = max(px(15),min(a.winfo_screenheight()-height-px(85),a.winfo_rooty()))
        w.geometry(f"{width}x{height}+{x}+{y}")
        self.start()
        self.refresh()

    def label(self,parent,text,fg,size,bold=False,mono=False):
        family="Consolas" if mono else ("Segoe UI Semibold" if bold else "Segoe UI")
        return tk.Label(parent,text=text,bg=parent["bg"],fg=fg,bd=0,font=(family,size))

    def button(self,parent,text,cmd,right=False):
        btn=tk.Button(parent,text=text,command=cmd,bd=0,bg=LINE,fg=TEXT,
                      activebackground="#455b75",activeforeground=TEXT,disabledforeground="#8492a3",
                      font=("Segoe UI Semibold",10),cursor="hand2",padx=self.px(10),pady=self.px(6))
        btn.pack(side="right" if right else "left",padx=0 if right else (0,self.px(6)))
        return btn

    def start(self):
        self.job=Diagnostics(self.app.feed.folder,self.preview)
        self.data={}
        self.app.feed.diagnostics=self.job
        self.app.diagnostic_button.configure(text="● CGA Diagnostics",fg=GREEN)
        self.toggle.configure(text="Stop analysis")

    def stop(self):
        self.app.feed.diagnostics=None
        self.job.stop()
        self.app.diagnostic_button.configure(text="CGA Diagnostics",fg=GREEN)

    def fail(self,error):
        self.stop()
        self.job.error=error

    def busy(self):
        return self.job.thread.is_alive()

    def switch(self):
        if self.busy():
            self.stop()
        elif not self.app.closing:
            self.start()

    def hide(self):
        self.win.withdraw()

    def show(self):
        self.win.deiconify()
        self.win.lift()

    def bookmark(self):
        self.job.mark.set()
        self.mark.configure(state="disabled")

    def open_folder(self):
        try:
            os.startfile(self.data["folder"])
        except (OSError, KeyError) as exc:
            messagebox.showerror("CGA Diagnostics",str(exc),parent=self.win)

    def plot(self,d):
        p = self.px
        c = self.canvas
        w,h = c.winfo_width(),c.winfo_height()
        if w<100 or h<80:
            return
        left, right = p(34),w-p(3)
        top, base = p(9),h-p(46)
        end = int(d.get("seconds",0)*4)
        im=Image.new("RGB",(240,240),"#0a1018")
        for stamp,rows in d.get("raster",()):
            for row,n in rows.items():
                im.putpixel((239+stamp-end,int(row)), (244, min(230,130+20*n),min(146,58+9*n)))
        self.image=ImageTk.PhotoImage(im.resize((right-left,base-top),Image.Resampling.NEAREST))
        c.delete("all")
        c.create_image(left,top,image=self.image,anchor="nw")
        def caption(x,y,text,anchor):
            c.create_text(x,y,text=text,anchor=anchor,fill=MUTED,font=("Consolas",8))
        for row in (0,120,239):
            y=top+(base-top)*row/239
            caption(left-p(6),y,str(row),"e")
            if row==120:
                c.create_line(left,y,right,y,fill=LINE,dash=(2,6))
        for tick in range(5):
            x = left+(right-left)*tick/4
            c.create_line(x,top,x,base,fill="#243141",dash=(2,5))
            caption(x,h-p(9),("now" if tick==4 else f"−{60-15*tick}s"),
                    "w" if not tick else "e" if tick==4 else "center")
        bottom=h-p(22)
        c.create_line(left,bottom,right,bottom,fill=LINE)
        for t,_,hits,fields,loss in d.get("timeline",())[-121:]:
            x=right+(t-d.get("seconds",0))*(right-left)/60
            if x < left:
                continue
            if loss or hits:
                c.create_line(x,bottom,x,bottom-(bottom-base-2)*(1 if loss else hits/max(fields,1)),
                              fill="#84baff" if loss else GREEN,width=max(1,(right-left)/120))
        c.create_line(right,top,right,base,fill="#9eb2ca")

    def refresh(self):
        d=self.job.snapshot
        self.data=d
        alive=self.busy()
        live=alive and not self.job.done.is_set()
        if self.job.error:
            self.app.diagnostic_button.configure(text="CGA Diagnostics !",fg=RED)
        state = ("Stopped" if not alive else "Finishing" if not live else
                 "Recording" if d.get("recording_active") and d.get("state")=="Live"
                 else d.get("state","Waiting for input"))
        if self.win.state()!="withdrawn":
            self.state.configure(text="●  "+state,fg=GREEN if state in ("Live","Recording") else GOLD)
            self.elapsed.configure(text=clock(d.get("seconds",0)))
            n=d.get("scene",0)
            self.scene.configure(text=(f"{n:02d}    " if 0<n<20 else "")+
                                 (d["name"] if n else "Looking for The Ninth Light" if d else "Waiting for video"))
            hits=d.get("recent_hits",0)
            drift=d.get("drift_lines_per_sec")
            self.values[0].configure(text=str(hits) if d else "—",fg=GOLD if hits else GREEN)
            self.values[1].configure(text=str(d.get("changes_per_second","—")))
            self.values[2].configure(text=f"{drift:+.2f}" if drift is not None else "—")
            rows=d.get("recent_rows",{})
            self.row_info.configure(text=f"Rows {min(rows)}–{max(rows)}" if rows else ("No streaks" if d.get("recent_fields") else "Waiting"),
                                    fg=GOLD if rows else GREEN)
            self.plot(d)
            tot=d.get("totals",{})
            a,b=tot.get("hits",0),tot.get("fields",0)
            clips=d.get("clips_queued",0)
            info=[f"{a:,} of {b:,} fields flagged    ·    {a/max(1,b):.2%}    ·    {clips} clip{'s' if clips!=1 else ''} queued",
                  f"Input gaps ≈ {tot.get('missing',0)}     Analysis skips {tot.get('skipped',0)}     Signal losses {tot.get('signal_losses',0)}"]
            report=d.get("report",{})
            if report:
                for keys in (("NO_LOCK","FREE","PIT","HLD"),("MOTION","CAP","SB_IRQ","MIX_MISSES")):
                    info.append("   ".join(f"{key} {report[key]:04X}" for key in keys if key in report))
            else:
                info.extend(["Motion counts visible changes. Isolated flags can be picture changes.",
                             "Leave the DOS report visible for two seconds to read the counters."])
            for line,value in zip(self.details,info):
                line.configure(text=value)
            warning=self.job.error or d.get("warning")
            note = ("Saving evidence…" if d.get("clip_pending") or self.job.mark.is_set()
                    else f"{d['clips_skipped']} evidence clips skipped" if d.get("clips_skipped")
                    else d.get("recording") or "Preview only   ·   Record starts a new results folder")
            if state == "Capture ended":
                note = "Results frozen   ·   Record starts a new analysis"
            self.status.configure(text=(warning or note)[:69],fg=RED if warning else MUTED)
            self.mark.configure(state="normal" if live and d.get("state")=="Live" and
                                not d.get("clip_pending") and not self.job.mark.is_set() else "disabled")
            self.folder.configure(state="normal" if d.get("folder") else "disabled")
            self.toggle.configure(text="Stop analysis" if alive else "Start analysis",
                                  state="disabled" if alive and not live else "normal")
        self.win.after(245,self.refresh)
