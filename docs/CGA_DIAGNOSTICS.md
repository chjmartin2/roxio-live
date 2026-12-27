# CGA Diagnostics in Roxio Live

**CGA Diagnostics** or **Ctrl+D** opens the live monitor and enables analysis. Keep the same video and audio settings you normally use. **Hide** and the window's X keep analysis running. Use **Stop analysis** to turn it off. Recording works with the panel open, hidden or disabled. The usual launcher starts with diagnostics off. To start with analysis on, run `pythonw -B roxio_live.py --diagnostics` from the source folder.

For a hardware run, enable diagnostics first. Press **Record** and start SOLSTICE.COM on the XT. Keep the exit report on screen for at least two seconds before pressing **Stop**. **Open results** takes you to the current run. Each new recording starts a fresh analysis. The last recording's results stay on screen until the next recording. Stop and restart analysis to go back to preview measurements.

## What the display measures

- Amber streaks are short-lived brightness changes aligned with the repeating CGA character pattern. Scanline zero is the top of the 720×240 input field, including overscan. The graph covers 60 seconds. The mint strip shows the share of suspect fields and blue marks gaps. The detector can miss weak or repeated interference and flag intentionally animated pixels.
- Drift is fitted over up to eight seconds of line positions. Positive values travel downward. A result needs at least 15 observations spanning three seconds with an absolute correlation of 0.75 or more. A dash means there isn't a consistent moving band.
- Changes per second counts visible picture changes that persist into another field. The DOS MOTION counter measures the pianist directly. The optical change rate includes partial updates, moving overlays and display noise.
- The scene matcher estimates the 19 Ninth Light scenes from picture statistics, their order and cut timing. Starting midway through a reused river background may leave it unidentified. Other programs still get generic interference and motion analysis. LOCK and TRACK text reports use a layout-specific digit reader. Verify uncertain results against exit.png. The panels show hexadecimal DOS values. JSON stores decimal integers.
- Input gaps are estimates from the adapter's wrapping field counter and USB microframe timestamps. Analysis skips mean the optional queue filled. Decoder sync loss is counted separately. None is proof of a CGA bus collision. Interlaced television footage can produce misleading motion measurements. Tune this tool with the actual progressive XT signal.

## Files

Under `captures\CGA Diagnostics`, **live.json** points to the current directory and carries the latest snapshot, refreshed about four times a second while input is active. All outputs stay local. The worker creates a timestamped preview directory or one matching the recording name.

- **summary.json**, **timeline.csv** and **streaks.csv** store session totals, per-scene counts, time bins and suspect row numbers. Time starts at the first recording field or the first preview field.
- **latest.jpg**, **worst.png**, **exit.png** and **counters.json** appear as matching evidence becomes available. The first two are snapshots of the raw input path with normal preview color conversion. The movie has no added overlays.
- **Save 5 s clip** marks an event manually. Two suspect fields within 400 ms also trigger an automatic silent clip, typically four seconds before and one after the event. Start, signal loss and stop can shorten it. Automatic clips are limited to 24 per session with a 5.1 s global and 12 s per-scene cooldown. The timestamp in each filename marks the trigger. Evidence clips use a separate low-priority FFmpeg writer and may skip clips if busy. The rolling buffer holds about 100 MiB in memory, independent of the MP4 writer.

## Verification

Run `python -B -m unittest discover` from the application folder. Tests use synthetic fields and temporary files. No USB device is required. A recording with the adapter and the physical XT is the final check.
