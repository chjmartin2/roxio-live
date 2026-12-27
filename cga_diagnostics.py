"""Optional receiver for Roxio Live's immutable NTSC fields. No USB or audio ownership."""
import csv
import json
import queue
import shutil
import subprocess
import threading
import time
from collections import Counter, deque
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from cga_metric import measure
from cga_report import read_report
from cga_scenes import SceneMatcher, NAMES


def write_json(path, data):
    temp = path.with_suffix(".part")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf8")
    temp.replace(path)


def picture(path, raw, preview):
    temp = path.with_suffix(".part" + path.suffix)
    preview(raw, (720, 480)).save(temp, quality=94, subsampling=0)
    temp.replace(path)


def slope(points):
    """Only fit a sustained band. Sparse flashes or scattered snow have no velocity."""
    if len(points) < 15 or points[-1][0] - points[0][0] < 3:
        return None
    t, y = np.asarray(points, dtype=float).T
    t -= t.mean()
    y -= y.mean()
    num, den = t @ y, t @ t
    if den <= 0 or num * num < .75**2 * den * max(1., y @ y):
        return None
    return round(float(num / den), 2)


def save_clip(path, frames):
    """Silent 4:3 field replay. Duplicate only within the saved clip to preserve timestamps."""
    ff = shutil.which("ffmpeg")
    if not ff:
        raise OSError("FFmpeg unavailable for evidence clips")
    tmp = path.with_suffix(".part.mp4")
    args = [ff, "-v", "error", "-nostdin", "-n", "-f", "rawvideo", "-pix_fmt", "yuyv422",
            "-s", "720x240", "-framerate", "60000/1001", "-i", "pipe:0", "-an",
            "-vf", "scale=720:480:flags=neighbor,setsar=8/9", "-c:v", "libx264",
            "-preset", "veryfast", "-threads", "2", "-crf", "14", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(tmp)]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW |
                          subprocess.BELOW_NORMAL_PRIORITY_CLASS) as proc:
        try:
            i = 0
            for n in range(min(300, round((frames[-1][0]-frames[0][0])*60000/1001)+1)):
                t = frames[0][0] + n*1001/60000
                while i+1 < len(frames) and frames[i+1][0] <= t+.008:
                    i += 1
                proc.stdin.write(frames[i][1])
            proc.stdin.close()
            if proc.wait(timeout=12):
                raise OSError("FFmpeg failed while writing an evidence clip")
        except BaseException:
            proc.kill()
            raise
    tmp.replace(path)


class Evidence:
    def __init__(self):
        self.work = queue.Queue(maxsize=1)
        self.stop = threading.Event()
        self.error = ""
        self.thread = threading.Thread(target=self.run, daemon=True, name="CGA evidence")
        self.thread.start()

    def run(self):
        while not self.stop.is_set() or not self.work.empty():
            try:
                path, frames = self.work.get(timeout=.15)
            except queue.Empty:
                continue
            try:
                save_clip(path, frames)
            except Exception as exc:
                self.error = str(exc)
            finally:
                del frames
                self.work.task_done()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=8)


class Analysis:
    """State for one preview or recording. Written exclusively on the analysis worker."""
    def __init__(self, folder, movie, preview, writer, evidence=True):
        self.folder = Path(folder)
        name = Path(movie).stem if movie else datetime.now().strftime("Preview-%Y%m%d-%H%M%S-%f")
        self.path = self.folder / name
        if self.path.exists():
            self.path = self.folder / (name + datetime.now().strftime("-%H%M%S-%f"))
        self.path.mkdir(parents=True)
        self.movie = movie
        self.recording_active = bool(movie)
        self.preview = preview
        self.writer = writer
        self.evidence = evidence
        self.matcher = SceneMatcher()
        self.frames = deque(maxlen=3)
        self.ring = deque(maxlen=302)
        self.points = deque(maxlen=600)
        self.recent = deque()
        self.timeline = deque(maxlen=960)
        self.scan_columns = deque(maxlen=240)
        self.hist = np.zeros(240, np.int64)
        self.bucket = Counter()
        self.scenes = {}
        self.counts = Counter(fields=0,hits=0,lines=0,motion=0,cuts=0,missing=0,skipped=0,signal_losses=0)
        self.reports = {}
        self.scene, self.label, self.match = 0, NAMES[0], 0.
        self.t = self.bucket_start = 0.
        self.last_scene = self.last_report = self.last_picture = -2.
        self.raw = self.peak = None
        self.worst = self.pending = None
        self.auto_scene = {}
        self.clips = self.skipped_clips = 0
        self.last_trigger = -10.
        self.log = (self.path / "timeline.csv").open("w", newline="", encoding="utf8")
        self.events = (self.path / "streaks.csv").open("w", newline="", encoding="utf8")
        self.chart = csv.writer(self.log)
        self.hits = csv.writer(self.events)
        self.chart.writerow(["from_s","to_s","scene","analyzed","suspect_fields","lines",
                             "visible_changes","estimated_input_loss","analysis_skips","cuts"])
        self.hits.writerow(["seconds","scene","strength","rows_0_to_239"])

    def gap(self, missing=0, skipped=0, sync_loss=False):
        for key, value in (("missing", missing), ("skipped", skipped), ("signal_losses",int(sync_loss))):
            self.counts[key] += value
            self.bucket[key] += value
        self.frames.clear()
        self.points.clear()
        self.recent.clear()
        if sync_loss:
            self.flush_clip()
            self.ring.clear()
            self.raw = None
            self.matcher.reset()
            self.scene, self.label, self.match = 0, NAMES[0], 0.

    def finish_bucket(self):
        b = self.bucket
        self.chart.writerow([round(self.bucket_start,3),round(self.t,3),self.scene,b["fields"],
                             b["hits"],b["lines"],b["motion"],b["missing"],b["skipped"],b["cuts"]])
        self.timeline.append((round(self.t,2), self.scene, b["hits"], b["fields"],
                              b["missing"]+b["skipped"]))
        self.bucket.clear()
        self.bucket_start = self.t

    def inspect_report(self, t, raw, y):
        if t - self.last_report < .65:
            return
        self.last_report = t
        report = read_report(y)
        if report and len(report) > len(self.reports):
            self.reports = report
            write_json(self.path/"counters.json", report)
            picture(self.path/"exit.png", raw, self.preview)

    def feed(self, t, raw):
        self.t = t
        self.raw = raw
        y = np.frombuffer(raw, "u1").reshape(240, 720, 2)[:,:,0]
        self.frames.append((t, raw, y))
        if self.evidence:
            self.ring.append((t, raw))
            if self.pending and t >= self.pending[0]:
                self.flush_clip()
        if t - self.last_scene >= .16:
            self.last_scene = t
            idx, label, conf = self.matcher.update(t, y)
            if self.scene != idx:
                if self.bucket:
                    self.finish_bucket()
            self.scene, self.label, self.match = idx, label, conf
        if self.scene in (0,20) or (not self.reports and t-self.last_report > 1.5):
            self.inspect_report(t, raw, y)
        if len(self.frames) < 3:
            return
        tc, cur, luma = self.frames[1]
        rows, motion, cut, strength = measure(self.frames[0][2], luma, y)
        sc = self.scenes.setdefault(self.scene,Counter())
        for item in (self.counts, self.bucket, sc):
            item.update(fields=1, hits=int(bool(rows)), lines=len(rows), motion=int(motion), cuts=int(cut))
        sc["peak"] = max(sc["peak"],strength)
        if cut:
            self.points.clear()
            self.recent.clear()
        if rows:
            stamp = int(tc*4)
            if not self.scan_columns or self.scan_columns[-1][0] != stamp:
                self.scan_columns.append((stamp, Counter()))
            self.scan_columns[-1][1].update(rows)
            self.hist[rows] += 1
            self.hits.writerow([round(tc,4),self.scene,int(strength)," ".join(map(str,rows))])
            self.points.append((tc, float(np.median(rows))))
            if not self.worst or strength > self.worst["strength"]:
                self.worst = dict(seconds=round(tc,3),scene=self.scene,rows=rows,strength=strength)
                self.peak = cur
            if (self.evidence and not self.pending and self.clips < 24 and
                    tc-self.last_trigger > 5.1 and tc-self.auto_scene.get(self.scene,-30) > 12
                    and any(f[1] and tc-f[0] < .40 for f in self.recent)):
                self.trigger(tc, "S%02d" % self.scene)
        self.recent.append((tc, bool(rows), int(motion), rows))
        while self.recent and tc-self.recent[0][0] >= 1.0:
            self.recent.popleft()
        while self.points and tc-self.points[0][0] > 8:
            self.points.popleft()
        if t-self.bucket_start >= .499:
            self.finish_bucket()

    def trigger(self, tc, tag):
        if self.pending or not self.ring:
            return
        self.last_trigger = tc
        self.auto_scene[self.scene] = tc
        self.pending = (tc+1, self.path / f"{tag}-{tc:08.3f}s.mp4")

    def flush_clip(self):
        if self.pending:
            end, path = self.pending
            frames = [(t, raw) for t,raw in self.ring if end-5.009 <= t <= end+.009]
            self.pending = None
            if frames:
                try:
                    self.writer.work.put_nowait((path,frames))
                    self.clips += 1
                except queue.Full:
                    self.skipped_clips += 1

    def publish(self, state, final=False):
        if final:
            self.flush_clip()
            if self.bucket:
                self.finish_bucket()
        self.log.flush()
        self.events.flush()
        if self.peak is not None:
            picture(self.path/"worst.png",self.peak,self.preview)
            self.peak = None
        if self.raw and (final or self.t-self.last_picture >= 1):
            picture(self.path/"latest.jpg",self.raw,self.preview)
            self.last_picture = self.t
        recent = Counter(r for _,_,_,rows in self.recent for r in rows)
        data = dict(state=state, updated=datetime.now().isoformat(timespec="seconds"),
                    folder=str(self.path), recording=self.movie,
                    recording_active=self.recording_active and not final, seconds=round(self.t,3),
                    scene=self.scene, name=self.label, similarity=round(float(self.match),3),
                    recent_hits=sum(int(f[1]) for f in self.recent),
                    recent_fields=len(self.recent), changes_per_second=sum(f[2] for f in self.recent),
                    recent_rows=dict(recent), histogram=self.hist.tolist(),
                    drift_lines_per_sec=slope(self.points), worst=self.worst,
                    clips_queued=self.clips, clips_skipped=self.skipped_clips,
                    clip_pending=bool(self.pending), warning=self.writer.error,
                    totals=dict(self.counts), report=self.reports,
                    scenes={k:dict(v,name=NAMES[k]) for k,v in self.scenes.items()})
        for path in (self.path/"summary.json", self.folder/"live.json"):
            try:
                write_json(path,data)
            except PermissionError:
                # A Windows reader may still have the old snapshot open.
                pass
        data["timeline"] = tuple(self.timeline)
        data["raster"] = tuple((q,dict(v)) for q,v in self.scan_columns if q > int(self.t*4)-240)
        return data

    def close(self):
        self.log.close()
        self.events.close()


class Diagnostics:
    """Single producer on the USB thread. Only references cross the bounded queue."""
    def __init__(self, folder, preview, evidence=True):
        self.folder = Path(folder)/"CGA Diagnostics"
        self.preview = preview
        self.evidence = evidence
        self.inbox = queue.Queue(maxsize=24)
        self.done = threading.Event()
        self.mark = threading.Event()
        self.snapshot = {}
        self.serial = 0
        self.error = ""
        self.thread = threading.Thread(target=self.run, name="CGA analysis",daemon=True)
        self.thread.start()

    def push(self, tick, seq, pixels, status, movie, origin):
        if not self.done.is_set():
            self.serial += 1
            try:
                self.inbox.put_nowait((self.serial,tick,seq,pixels,status,movie,origin))
            except queue.Full:
                pass  # count the missing serials on the next successful offer

    def stop(self):
        self.done.set()

    def run(self):
        writer = Evidence()
        run = previous = None
        first = 0
        last_write = last_input = 0.
        state = "Waiting for input"
        try:
            while not self.done.is_set() or not self.inbox.empty():
                try:
                    serial, tick, seq, pixels, status, movie, origin = self.inbox.get(timeout=.12)
                except queue.Empty:
                    if run and state == "Live" and time.monotonic()-last_input > .8:
                        state = "Signal lost"
                        run.gap(sync_loss=True)
                        self.snapshot = run.publish(state)
                    continue
                last_input = time.monotonic()
                # Freeze the measurement with its recording. A new recording
                # automatically starts a separate diagnostic session.
                if run and run.movie and movie is None:
                    if run.recording_active:
                        run.recording_active = False
                        self.mark.clear()
                        self.snapshot = run.publish("Capture ended",True)
                        run.ring.clear()
                        state = "Waiting"
                    continue
                if not run or (movie is not None and movie != run.movie):
                    if run:
                        self.snapshot = run.publish("Finished", True)
                        run.close()
                    run = Analysis(self.folder,movie,self.preview,writer,self.evidence)
                    first = tick if origin is None else origin
                    run.bucket_start = max(0.,(tick-first)/8000)
                    previous = None
                    state = "Waiting for input"
                    last_write = 0.
                if status is None or status & 0x60 != 0x20:
                    if state != "Signal lost":
                        state = "Signal lost"
                        run.gap(sync_loss=True)
                        self.snapshot = run.publish(state)
                    previous = None
                    continue
                if movie and not run.frames and run.t == 0 and origin is not None:
                    first = origin
                if previous:
                    old_serial, old_tick, old_seq = previous
                    skipped = serial-old_serial-1
                    delta = tick-old_tick
                    estimated = round(delta * 60000/(8000*1001))
                    diff = (seq-old_seq)%128
                    missing = max(0,estimated-1-skipped)
                    if 0 < diff < 64:
                        missing = max(missing,diff-1-skipped)
                    if delta <= 0 or delta > 8000:
                        first = tick-round(run.t*8000)
                        run.gap(skipped=skipped,sync_loss=(state=="Live"))
                    elif skipped or diff != 1 or estimated != 1:
                        run.gap(missing=missing,skipped=skipped)
                elif run.frames or (run.t > 0 and (tick-first)/8000 < run.t):
                    first = tick-round(run.t*8000)
                previous = serial,tick,seq
                state = "Live"
                if origin is None and movie is not None:
                    continue  # The interlaced writer has not accepted field zero yet.
                run.feed((tick-first)/8000, pixels)
                if self.mark.is_set():
                    self.mark.clear()
                    run.trigger(run.t, "Marked")
                if last_input-last_write >= .25:
                    state = "Live"
                    self.snapshot = run.publish(state)
                    last_write = last_input
            if run:
                if (not run.movie or run.recording_active) and previous and self.serial > previous[0]:
                    run.gap(skipped=self.serial-previous[0])
                run.flush_clip()
                writer.close()
                self.snapshot = run.publish("Finished",True)
        except Exception as exc:
            self.error = f"{type(exc).__name__}  {exc}"
            self.done.set()
        finally:
            if run:
                run.close()
            writer.stop.set()
