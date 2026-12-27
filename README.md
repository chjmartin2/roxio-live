# Roxio Live

Roxio Live is a Windows 11 capture app for the Roxio Video Capture USB adapter. Preview NTSC composite video, monitor RCA audio and record to MP4.

Connect video to the yellow jack and audio to white and red. Adjust the picture in the live preview and choose stereo, mono or video only. The two level meters stay active even when you mute local playback.

[Download the Windows x64 ZIP and checksum](https://github.com/chjmartin2/roxio-live/releases/tag/v0.1.0) · [Capture notes](docs/DIRECT_CAPTURE.md) · [CGA Diagnostics](docs/CGA_DIAGNOSTICS.md)

## Check the adapter first

This experimental build targets **one** Roxio Video Capture USB variant. Tested on Windows 11 x64 with USB 2861 Device, ID `1B80:E302`, revision 0100, EM2860 bridge and SAA7113 decoder. Look under **Device Manager → Properties → Details → Hardware Ids** for the video interface.

```text
USB\VID_1B80&PID_E302&MI_00
```

Other devices sold under the Roxio name may use different hardware. Leave the composite parent and the MI_01 audio driver alone. Close other capture software and connect only one adapter.

1. Extract the entire ZIP to a writable folder. The build is unsigned. Check the ZIP with `Get-FileHash .\Roxio-Live-0.1.0-win-x64.zip` and compare the SHA-256 with the release checksum.
2. Open PowerShell in the extracted **Roxio Live** folder and run `.\RoxioSetup\RoxioSetup.exe`. This check makes no changes. If it reports **winusb** and **Problem code 0**, skip the next step.
3. Only for an **unbound** video interface with **Problem code 28**, review the [setup code](https://github.com/chjmartin2/roxio-live/blob/v0.1.0/bind_video.py) and run `.\RoxioSetup\RoxioSetup.exe --install` from an administrator PowerShell in that folder. This associates the Windows WinUSB driver with MI_00 and can restart that interface. Restart Windows if requested, then repeat the check. Stop if a different driver is installed or the ID does not match.
4. For recording, install FFmpeg with libx264 and AAC support separately. Make sure `ffmpeg -version` works in a new PowerShell window. The ZIP includes Python and the app dependencies.
5. Connect an active NTSC signal to the yellow RCA jack. Run **Roxio Live.exe** as a normal user.

To undo the association, uninstall only the matching MI_00 child in Device Manager and scan for hardware changes. Keep the shared Windows driver package installed. Changing USB ports may require a new check.

## Record

- Choose **Mono · White** to send one white RCA input to both channels, **Stereo** for white and red, or **Video only**. **Listen** controls playback independently. The meters show the physical inputs. The app looks for the Windows line input named “Line (USB 2861 Device)” with an optional device number.
- Use **Record** and **Stop** or **Ctrl+R**. Allow time and disk space for audio finalization. **Open captures** opens the folder next to the app.
- Files use H.264 at 720 × 480 with a 4:3 display aspect ratio and a 59.94 fps time base. Audio uses 48 kHz AAC. Preview speed depends on the PC and signal. Picture adjustments affect both preview and recording.
- For vintage computer capture, try **Sharp text** on a DOS screen or **Picture → Softer blend** on color graphics.
- **Ctrl+D** opens optional CGA Diagnostics. This can save local field measurements, stills and silent clips. Scene recognition targets The Ninth Light.

Testing used a non-interlaced 60 Hz computer signal. True interlaced video, long recording sync and monitoring latency still need testing. The app supports NTSC composite only. It is an independent project and does not install a system-wide webcam.

## Run or build from source

Use 64-bit Python 3.14 with Tcl/Tk on Windows. Install FFmpeg and ffprobe on PATH for the recording tests. The source equivalent of the read-only check is `python -I bind_video.py`.

```powershell
python -m venv .release-env
.\.release-env\Scripts\python.exe -m pip install -r requirements.txt pyinstaller==6.22.3
.\.release-env\Scripts\python.exe -B -m unittest discover
.\.release-env\Scripts\python.exe -B roxio_live.py
.\.release-env\Scripts\python.exe build_release.py
```

The build writes a ZIP and SHA-256 file in `dist`. The [hardware notes](docs/DIRECT_CAPTURE.md) link to the Linux em28xx driver and the decoder data sheet used as references.
