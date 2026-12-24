# Phase 8 · Optional noise monitoring

**Design only.** The microphone stays unused. No new software, account
permissions or boot settings are required for the current release.

## Capture

[Pimoroni's Enviro+ guide](https://cdn.learn.pimoroni.com/article/getting-started-with-enviro-plus)
describes the onboard MEMS microphone. Before a prototype, check that the
new cable carries I²S clock, frame sync and microphone data as well as the
lines already used for sensing. Identify the board revision and confirm
the matching capture overlay and pin assignments. Inspect ALSA devices,
supported formats and the active channel under the service account.
The existing unit requests GPIO, I²C, SPI and dialout groups. Verify actual
sound-device permissions before considering any additional group.

Prefer [pyalsaaudio](https://larsimmisch.github.io/pyalsaaudio/libalsaaudio.html)
for direct, nonblocking ALSA access with a short poll timeout. This keeps
capture and cleanup in one process but adds a native dependency. Check
installation on armhf and arm64 first. An alternative is a long-lived
`arecord` process writing raw PCM to a private pipe. That avoids the
Python binding but needs child supervision, bounded reads and reliable
shutdown. Neither dependency belongs in the base installation.

- Require explicit opt-in and a named input. Never fall back to another mic.
- Start with 48 kHz if supported. Check signedness, valid bits, alignment,
  channel selection and gain. Disable automatic gain changes. At 48 kHz,
  two 32-bit channels need 384 kB/s, or 7,680 bytes per 20 ms block.
- Use a dedicated worker so capture cannot block the sensor workers.
  Read bounded blocks, process in memory and immediately discard PCM.
  Keep only filter state, energy sums, counts and timestamps. No files,
  waveform logs, audio uploads or recording endpoints.
- On [ALSA overruns](https://www.alsa-project.org/alsa-doc/alsa-lib/group___p_c_m.html),
  missing input or a stale worker, invalidate the affected window. Retry
  independently of the LCD, MQTT and environmental sensors. Stop and close
  capture before shutdown.

## Measurement and calibration

First measure **relative level in dBFS**. Select the active channel, remove
DC and normalise by the peak digital full scale. Accumulate squared samples
in floating point. For N valid samples compute
`10 log10(sum(x²) / N)`. A full-scale sine gives about −3.01 dBFS with
this convention. Suppress empty, all-zero and clipped calibration windows.
Average energy across blocks before taking the logarithm.

Compare unweighted results with a stateful A-weighting filter at the
negotiated sample rate. Preserve filter history across blocks. Verify the
response against standard test frequencies and check the enclosure's
frequency response. A single offset cannot correct frequency-dependent error.
Use a calibrated sound level meter at the same position, time windows and
weighting. Compare several levels and spectra, and repeat with the PMS5003
fan asleep and awake. Record residuals on separate validation windows.
Reserve [LAeq](https://www.nti-audio.com/en/support/know-how/what-are-laeq-and-lafmax)
for validated A-weighted equivalent levels. No hearing-safety claims.

## Outputs and acceptance

Show one-second levels on an optional LCD screen. Publish one energy average
per reporting interval. Keep relative dBFS and calibrated dBA in distinct
entities so their histories never mix. Use Home Assistant's
[sound pressure class](https://www.home-assistant.io/integrations/sensor/#device-class)
only for calibrated sound pressure. Use independent availability and discard
partial intervals across disconnects.

Compare identical 30-minute runs on the Pi Zero 2 W with capture off,
unweighted and A-weighted. Measure CPU as process CPU seconds divided by
elapsed seconds, plus peak RSS, overruns, missed refreshes, gesture latency,
report timing and board temperature. Include PM fan cycles and MQTT loss.
Require bounded memory, no lost sensor reports and responsive controls.
Choose the filter implementation after measuring CPU cost. No Pi benchmark
or acoustic calibration has been performed.
