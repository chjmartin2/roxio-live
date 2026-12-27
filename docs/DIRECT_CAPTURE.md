# Direct video capture on Windows

## Roxio Live

Extract the Windows ZIP and open **Roxio Live.exe**. Keep its **_internal** folder beside it.
See the [setup guide](../README.md) for driver checks and FFmpeg.
From source, run `python -B roxio_live.py`. Close the app before using the capture CLI.

**Record** and **Stop** share a button and the shortcut **Ctrl+R**. **Open captures** shows the
timestamped MP4 files. The app encodes while recording and finalizes on Stop or normal window close.
Unlike the short-clip command below, it uses a fixed 60000/1001 fps time base, tracks USB
timestamps and repeats or drops frames to preserve elapsed time. The separate preview and
input counters show new frames drawn and USB fields received, averaged over about 1.5 seconds.
It accepts a 60 Hz loop lock even when the decoder's ready flag is clear (observed status 0x20).
If sync is lost for over 1.5 seconds the app stops recording. USB disconnection also ends the clip.

### Audio and meters

Choose **Mono · White**, **Stereo** or **Video only** before recording. Mono copies white to
both output channels. The horizontal meters always show the independent physical inputs.
Bars and numbers show 300 ms RMS in dBFS. Markers show peaks and decay over time.
**Listen** routes sound to the Windows default output selected on launch. It starts off.
It never mutes the file. Monitoring and capture use separate queues. No system volume changes are made.
The playback device opens before the line input because opening it mid-recording interrupted WinMM here.
**Input pad** starts on for hot sources. It uses the capture codec's attenuated stereo mixer
instead of direct line selection. Turn it off for quiet sources. Watch for peaks near 0 dBFS.

The app selects only the USB 2861 line via WinMM. It captures 48 kHz 16-bit stereo and
keeps a five-second rolling buffer. During recording, temporary PCM needs about 11.5 MB/minute.
Stop or close normally to combine the MP4 and AAC tracks. Allow space for another copy of the video.
If audio finalization fails the app reports video-only output. USB field and audio arrival times
estimate alignment. Matching stream durations do not establish absolute synchronization.

### Picture

**Picture…** changes brightness, contrast, saturation, hue, luma peaking and color bandwidth
in hardware. **Softer blend** keeps the comb filter on, disables Sharp text and luma peaking,
and selects 620 kHz color bandwidth. Compare it with **Reset defaults** on colored graphics.
These controls affect both preview and recording.

| Control | Default | Hardware behavior |
| --- | --- | --- |
| Comb filter | On | Clear DCCF in 0x0E. Uncheck to disable vertical chroma filtering. |
| Sharp text | Off | Check to set BYPS in 0x09 and bypass the chroma trap in the brightness path. |

The [SAA7113H data sheet, pp. 42–44](https://datasheet.octopart.com/SAA7113H-NXP-Semiconductors-datasheet-64967.pdf#page=42)
defines both settings. Sharp text helped monochrome DOS text. With composite color it can
also expose carrier dots, so compare both positions. The default configuration is restored on normal exit.

`python -B smoke_live.py` opens a test window, exercises picture controls and Listen, and
checks two temporary A/V clips. The test sends silence to the playback device while recording
real line input. It saves the window image as `captures/live-test.png`.

## First hardware capture

The connected 1B80:E302 device exposes a high-speed isochronous video input.
WinUSB on MI_00 receives video packets from the EM2860 bridge and SAA7113 decoder.
With the cable disconnected, the decoder supplied black pixels. After connection the decoder
locked at 60 Hz (status 0x21, interlace flag clear). Setting 6 yielded three complete 720×480
frames in one burst. The saved frame showed The Ninth Light title screen in color.
Captures stay local.


## Record a video-only clip

Run `python -B record.py --seconds 10` for an H.264 MP4 in `captures/`. The duration
can be 1 to 60 seconds. The recorder opens only the video interface. It buffers YUYV
in a temporary file (about 21 MB per second) and encodes after USB capture stops.
Five pending 40 ms reads keep endpoint 0x82 active. The field counter wraps from
0x7f to zero. The recorder checks field spacing and estimates cadence from USB
microframes. For this non-interlaced source each 240-line update becomes one
line-doubled frame. True interlaced input uses a separate, untested deinterlacing path.

## Capture an NTSC composite frame

With a known-good yellow RCA signal, run the following from this directory.
Python uses WinUSB directly. FFmpeg on PATH converts the saved YUYV frame to PNG.

```powershell
python -B capture.py --capture --wait 60
```

This waits up to 60 seconds for two consecutive ready readings before a 128 ms burst.
Without `--wait`, the program also saves diagnostic frames when the decoder has no lock.
Files go into `captures/`. The `unlocked-` prefix indicates missing 60 Hz readiness at capture time.
For status alone run `python -B capture.py`. Register 0x1F uses the
[SAA7113H status layout](https://datasheet.octopart.com/SAA7113H-NXP-Semiconductors-datasheet-64967.pdf#page=50)
with OLDSB clear. The interlace flag is reported separately for retro sources.

## Reproduce the inspection

The probe uses only the standard library. For the test suite, install the dependencies in the README.

```powershell
python -B roxio_probe.py
python -B -m unittest -v
```

The probe locates the device's parent hub, verifies the port's VID and PID, and
[reads the configuration descriptor](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/usbioctl/ni-usbioctl-ioctl_usb_get_descriptor_from_node_connection).
It does not switch settings, change drivers or start a recording.

## Measurements

The 555-byte configuration descriptor lists these capacities for IN endpoint 0x82
on interface 0. At high speed with bInterval 1 the interval is 125 microseconds.

| Alternate setting | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Bytes per interval | 0 | 0 | 1448 | 2048 | 2304 | 2580 | 2892 | 3072 |

For 720-pixel full-height capture, [Linux's selection rule](https://github.com/torvalds/linux/blob/v6.12/drivers/media/usb/em28xx/em28xx-video.c#L329-L361)
asks for at least (720 × 2 + 4) × 2 = 2,888 bytes. Setting 6 is the first match.
Its advertised capacity is 23.136 MB/s including headers. Active YUYV pixels
need approximately 20.72 MB/s at 720×480 and 30000/1001 fps or 20.736 MB/s
at 720×576 and 25 fps. Short bursts worked on settings 6 and 7. The desktop app uses setting 6.
Endpoint 0x83 on interface 2 carries audio under the existing MI_01 audio function.

## Hardware and implementation notes

1. [Microsoft WinUSB](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/winusb-installation)
   is bound to **only** `USB\VID_1B80&PID_E302&MI_00`. The composite parent and USB audio kept their drivers.
   `python -I bind_video.py` is a dry run. The elevated `--install` mode is scoped to this
   single connected video interface and registers an app GUID if needed. Recheck after changing ports.
   To remove the association, uninstall only the MI_00 child in Device Manager and scan for
   hardware changes. Leave the shared system driver package installed.
2. Run `python -B roxio_probe.py --chip-id`. With one matching video device bound, this
   issues a single [vendor read](https://github.com/torvalds/linux/blob/v6.12/drivers/media/usb/em28xx/em28xx-core.c#L59-L117)
   of [bridge register 0x0A](https://github.com/torvalds/linux/blob/v6.12/drivers/media/usb/em28xx/em28xx-cards.c#L3488-L3494).
   The measured value was 0x22 (EM2860).
3. Linux maps [this USB ID](https://github.com/torvalds/linux/blob/v6.12/drivers/media/usb/em28xx/em28xx-cards.c#L2696-L2699)
   to a [shared board profile](https://github.com/torvalds/linux/blob/v6.12/drivers/media/usb/em28xx/em28xx-cards.c#L1654-L1667)
   that expects an SAA711x-family decoder, composite input 0 and S-Video input 3.
   At I²C address 0x25 the [decoder signature](https://github.com/torvalds/linux/blob/v6.12/drivers/media/i2c/saa7115.c#L1715-L1747) matched SAA7113.
4. The capture command selects the video alternate setting, checks pipe capacity and uses
   [capture enable and stop](https://github.com/torvalds/linux/blob/v6.12/drivers/media/usb/em28xx/em28xx-core.c#L617-L644)
   and [WinUSB isochronous reads](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/getting-set-up-to-use-windows-devices-usb).
   The program stops streaming, releases buffers and restores alternate setting 0.
5. WinUSB reset offsets at packet indices 400 and 800. The burst reader adjusts the base
   for each subrequest. The parser checks consecutive [EM28xx field markers](https://github.com/torvalds/linux/blob/v6.12/drivers/media/usb/em28xx/em28xx-video.c)
   and accepts up to four extra lines and four trailing bytes. The first 240 rows of each
   field are woven together. Unlocked fields measured 351,364 and 349,924 bytes.
   Locked fields on the first visible source were 351,364 bytes each. Test motion and cropping
   with a known pattern when evaluating a new source.
