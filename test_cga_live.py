"""No USB access. Drive the real frame delivery, recording and diagnostic code."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock

import numpy as np
from cga_diagnostics import Diagnostics, slope
from live import Feed, Movie
from roxio_live import preview


def field(n, noise=False):
    a = np.empty((240,720,2),dtype='u1')
    a[:,:,1]=128
    a[:,:,0]=65
    if noise:
        for x in (52,82,203,233,354,384,520,550):
            a[102:105,x:x+6,0] = 201
    return a.tobytes()


def check_done(job):
    job.stop()
    job.thread.join(12)
    assert not job.thread.is_alive() and not job.error, job.error
    return job.snapshot


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.feed = Feed(Path(folder.name))
        self.feed.status = 0x20

    def start(self):
        d = self.feed.diagnostics = Diagnostics(self.feed.folder, preview)
        self.addCleanup(lambda: check_done(d) if d.thread.is_alive() else None)
        return d

    def send(self,n,raw):
        self.feed.deliver(round(n*8000*1001/60000),bytes((34,90,n%128,0)),raw)

    def test_wrap_gap_and_input_signal(self):
        d = self.start()
        raw=field(0)
        for n in (126,127,128,129,131,132,133):
            self.send(n,raw)
        self.feed.status = 0
        self.send(134,raw)
        self.send(135,raw)
        self.feed.status = 0x20
        self.send(136,raw)
        s=check_done(d)
        self.assertEqual(s["totals"]["signal_losses"],1)
        self.assertEqual(s["totals"]["missing"],1)
        self.assertEqual(s["totals"]["skipped"],0)
        self.assertEqual(s["totals"]["fields"],3)
        self.assertEqual(s["totals"]["hits"],0)

    def test_pressure(self):
        d=self.start()
        raw=field(0)
        for n in range(1200):
            self.send(n,raw)
        s=check_done(d)
        self.assertEqual(self.feed.total_fields,1200)
        self.assertGreater(s["totals"]["skipped"],0)
        self.assertEqual(s["totals"]["missing"],0)

    def test_diagnostics_error_does_not_preempt_recording(self):
        self.feed.diagnostics=Mock()
        self.feed.diagnostics.push.side_effect=RuntimeError("no disk")
        self.feed.movie=Mock()
        self.feed.movie.end.is_set.return_value=False
        self.send(0,field(0))
        self.feed.movie.push.assert_called_once()
        self.assertIsNone(self.feed.diagnostics)
        self.assertEqual(self.feed.events.get_nowait()[0],"diagnostics_error")

    def test_drift(self):
        self.assertEqual(slope([(i/10, 30+i*.86) for i in range(60)]),8.6)
        self.assertIsNone(slope([(i, 20+i%2*120) for i in range(40)]))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"Needs FFmpeg")
    def test_live_movie_and_silent_evidence(self):
        d=self.start()
        raw,streak=field(0),field(0,True)
        self.send(0,raw)
        movie=self.feed.movie=Movie(self.feed.folder,False,self.feed.events)
        movie.thread.start()
        try:
            for n in range(1,332):
                self.send(n,streak if n in (248,252) else raw)
                time.sleep(.006)
        finally:
            movie.finish()
            movie.thread.join(20)
        self.assertEqual(movie.path,self.feed.events.get(timeout=2)[2])
        self.send(332,raw)
        s=check_done(d)
        self.assertEqual(s["totals"]["hits"],2)
        self.assertEqual(s["totals"]["missing"]+s["totals"]["skipped"],0)
        self.assertEqual(s["recording"],movie.path.name)
        self.assertEqual(s["warning"],"")
        root = Path(s["folder"])
        self.assertTrue((root/"worst.png").exists())
        self.assertTrue((root/"latest.jpg").exists())
        self.assertEqual(len(list(root.glob("*.mp4"))),1)
        for path, count in ((movie.path,331),(next(root.glob("*.mp4")),300)):
            stream=json.loads(subprocess.check_output(["ffprobe","-v","error","-of","json",
                              "-show_entries","stream=width,height,nb_frames",str(path)]))["streams"]
            self.assertEqual(len(stream),1)
            self.assertEqual(int(stream[0]["nb_frames"]),count)
            self.assertEqual(stream[0]["width"],720)
            self.assertEqual(stream[0]["height"],480)


if __name__ == "__main__":
    unittest.main()
