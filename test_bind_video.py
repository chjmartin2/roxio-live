"""Test setup selection with simulated Windows device lists. No hardware writes."""
import ctypes
from unittest import TestCase
from unittest.mock import patch

import bind_video as setup


class BindingTests(TestCase):
    def enumerate(self, *ids):
        devices = "\0".join(ids) + "\0\0"

        def count(size, _, flags):
            self.assertEqual(flags, 0x100)
            size._obj.value = len(devices)
            return 0

        def fill(_, buf, size, flags):
            self.assertEqual(flags, 0x100)
            self.assertEqual(size.value, len(devices))
            buf[:] = devices
            return 0

        with patch.object(ctypes.windll, "cfgmgr32") as cfg:
            cfg.CM_Get_Device_ID_List_SizeW.side_effect = count
            cfg.CM_Get_Device_ID_ListW.side_effect = fill
            return setup.video_instance()

    def test_only_video_on_another_port(self):
        video = setup.ID.lower() + r"\test-port"
        self.assertEqual(self.enumerate(r"USB\VID_1B80&PID_E302\parent",
                                        r"USB\VID_1B80&PID_E302&MI_01\audio", video), video)

    def test_similar_ids_do_not_match(self):
        with self.assertRaisesRegex(RuntimeError, "found 0"):
            self.enumerate(setup.ID + r"1\other", r"USB\VID_1B80&PID_E303&MI_00\other")

    def test_two_devices_are_ambiguous(self):
        with self.assertRaisesRegex(RuntimeError, "found 2"):
            self.enumerate(setup.ID + r"\first", setup.ID + r"\second")

    def test_other_driver_blocks_setup(self):
        with patch.object(setup, "video_instance", return_value=setup.ID + r"\test"), \
                patch.object(setup, "current", return_value="vendor"), \
                patch.object(setup, "api") as api, patch("builtins.print"):
            with self.assertRaisesRegex(RuntimeError, "Refusing to replace"):
                setup.main(False)
            api.SetupDiCreateDeviceInfoList.assert_not_called()
