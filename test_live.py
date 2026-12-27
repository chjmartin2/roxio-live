"""Offline checks for decoder controls, level display and recording routes."""
import io
import unittest
from unittest.mock import Mock
import numpy as np

from capture import Bridge
from roxio_audio import Audio, AudioTrack, Meters, route, BLOCK


class SoundTests(unittest.TestCase):
    def test_white_only_does_not_change_meter_input(self):
        samples = np.array([[16384, 0], [-16384, 0]], dtype="<i2")
        pcm = samples.tobytes()
        pair = np.frombuffer(route(pcm, True), "<i2").reshape(-1, 2)
        np.testing.assert_array_equal(pair[:, 0], pair[:, 1])
        np.testing.assert_array_equal(pair[:, 0], samples[:, 0])
        self.assertEqual(route(pcm, False), pcm)
        rms, peak = Meters().measure(pcm)
        for values in (rms, peak):
            self.assertAlmostEqual(float(values[0]), -6.02, places=2)
            self.assertLess(values[1], -90)

    def test_monitor_switch_does_not_change_capture(self):
        audio = Audio()
        pcm = bytes([1, 0, 2, 0]) * (BLOCK//4)
        file = io.BytesIO()
        track = AudioTrack(audio, file, 0)
        for n, listen in enumerate((False, True, False), 1):
            audio.listen = listen
            audio.blocks.append((n, .02*n, pcm))
            track.drain(.02*n)
        self.assertEqual(file.getvalue(), route(pcm, True) * 3)

    def test_dropouts_detected(self):
        audio = Audio()
        track = AudioTrack(audio, io.BytesIO(), 1)
        audio.blocks.extend([(1, 1.02, bytes(BLOCK)), (4, 1.08, bytes(BLOCK))])
        with self.assertRaises(OSError):
            track.drain(2)


class PictureTests(unittest.TestCase):
    def test_bandwidth_and_peaking_preserve_filter_bits(self):
        b = Bridge.__new__(Bridge)
        b.get = Mock(side_effect=[0x0f, 0x0c, 0x81, 0x80, 0, 255])
        b.i2c = Mock()
        b.picture("Color bandwidth", 0)
        b.picture("Luma peaking", 0)
        b.picture("Hue", -1)
        self.assertEqual([c.args[1] for c in b.i2c.call_args_list],
                         [b"\x0e\x0c", b"\x09\x80", b"\x0d\xff"])
        with self.assertRaises(ValueError):
            b.picture("Brightness", 256)
