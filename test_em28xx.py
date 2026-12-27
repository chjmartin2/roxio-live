import unittest
from capture import Bridge, extract, ready
from live import frame_index, has_sync
from unittest.mock import Mock
from isochronous import Packet, unpack

from em28xx import FrameAssembler
from roxio_probe import endpoints

TOP = b"\x22\x5a\x00\x00"
BOTTOM = b"\x22\x5a\x01\x00"
MORE = b"\x88" * 4


class ProbeTests(unittest.TestCase):
    def test_high_bandwidth_multiplier(self):
        # Interface 0, alt 6, 3 transactions of 964 bytes per microframe.
        config = bytes.fromhex("09 04 00 06 01 ff 00 ff 00 07 05 82 01 c4 13 01")
        self.assertEqual(list(endpoints(config)), [(0, 6, 255, 0x82, 1, 2892, 1)])

    def test_invalid_length(self):
        for config in (b"\0\0", b"\x09\x04"):
            with self.assertRaises(ValueError):
                list(endpoints(config))


class BurstTests(unittest.TestCase):
    def test_live_60hz(self):
        self.assertTrue(has_sync(0x20))
        self.assertTrue(has_sync(0xa1))
        self.assertFalse(has_sync(0xd0))
        self.assertFalse(has_sync(0x60))
        self.assertEqual([frame_index(t) for t in (0, 133, 267, 534, 8008)],
                         [0, 1, 2, 4, 60])

    def test_independent_filters(self):
        b = Bridge.__new__(Bridge)
        b.get = Mock(side_effect=[7, 15, 1, 129, 15, 7, 129, 1])
        b.i2c = Mock()
        for enabled in (False, True):
            b.set_comb_filter(enabled)
            b.set_trap(enabled)
        self.assertEqual([call.args for call in b.i2c.call_args_list],
                         [(0x25, bytes(pair)) for pair in
                          [(14, 15), (9, 129), (14, 7), (9, 1)]])

    def test_reject_bad_filter_readback(self):
        b = Bridge.__new__(Bridge)
        b.get = Mock(return_value=7)
        b.i2c = Mock()
        with self.assertRaises(OSError):
            b.set_comb_filter(False)

    def test_offsets_restart_at_subrequest(self):
        desc = [Packet(0, 3, 0), Packet(4, 2, 0), Packet(0, 4, 0),
                Packet(4, 1, 1), Packet(8, 5, 0)]
        self.assertEqual(unpack(b"abcXdeXXfghi12345678", desc, 4),
                         [b"abc", b"de", b"fghi", None, None])

    def test_observed_field_sizes_and_counter_wrap(self):
        top = bytes.fromhex("225a7e88") + b"a" * 351364
        bottom = bytes.fromhex("225a7f88") + b"b" * 349924
        frames = list(extract([top, b"", bottom, TOP]))
        self.assertEqual(frames, [(b"a"*1440 + b"b"*1440)*240])
        for packets in ([top, None, bottom, TOP], [top, bottom[:-10], TOP],
                        [top, BOTTOM + bottom[4:], TOP]):
            self.assertFalse(list(extract(packets)))

    def test_signal_status(self):
        for status in (0xd0, 0xc0, 0xc8, 0x81, 0xa0):
            self.assertFalse(ready(status))
        for status in (0x21, 0xa1):
            self.assertTrue(ready(status))


class FrameTests(unittest.TestCase):
    def test_full_size(self):
        for height in (480, 576):
            with self.subTest(height=height):
                decoder = FrameAssembler(720, height)
                rows = [bytes([i % 256, 128, i // 256, 128]) * 360 for i in range(height)]
                frames = []
                for parity, header in enumerate((TOP, BOTTOM)):
                    field = b"".join(rows[parity::2])
                    for pos in range(0, len(field), 2888):
                        packet = (MORE if pos else header) + field[pos:pos + 2888]
                        frame = decoder.feed(packet)
                        if frame is not None:
                            frames.append(frame)
                self.assertEqual(frames, [b"".join(rows)])

    def test_recover_from_damage(self):
        for damage in (None, b"\x22", b"\x33\x95\0\0", MORE + b"overflow",
                       TOP + b"short", TOP + b"way too long"):
            with self.subTest(damage=damage):
                decoder = FrameAssembler(2, 4)
                for packet in (TOP + b"aaaacccc", damage, BOTTOM + b"bbbbdddd",
                               TOP + b"111", b"", MORE + b"13333"):
                    self.assertIsNone(decoder.feed(packet))
                self.assertEqual(decoder.feed(BOTTOM + b"22224444"), b"1111222233334444")


if __name__ == "__main__":
    unittest.main()
