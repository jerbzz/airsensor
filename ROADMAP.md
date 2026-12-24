# Airsensor roadmap

A standalone Raspberry Pi Zero 2 W monitor with a Pimoroni Enviro+, optional SCD41 and PMS5003, and native Home Assistant MQTT discovery.

## Safe shutdown

- [x] Implement MQTT shutdown by default with a YAML opt-out, restricted power-off permission and
  the LCD shutdown message with simulated tests.
- [x] Verified all 16 entities in Home Assistant on `fd4da5b`. Power-off
  required authentication with SSH connected and succeeded after logout.
- [x] On 23 December 2026 the user verified the `8275924` trial with SSH
  connected. The LCD showed “Shutting down…” and switched off. SSH disconnected,
  the Pi powered off and the next boot restored v2.1.0 without repeating shutdown.
- [ ] Verify that the broker rejects unauthorised publishers on the shutdown topic.

## Verified baseline

- **Phase 1 complete.** Tag `v1.0.0` at `47b17e7` passed a cold boot on the Pi. All 13 Home Assistant entities reported. The installer preserves configuration in `/etc/airsensor/config.yaml`, builds a fresh virtual environment and runs systemd as `airsensor`.
- **Phase 2.1 and 2.1b complete in code.** Paho handles asynchronous reconnects. Discovery uses sensor definitions. Local tests matched the previous discovery payloads across all four hardware combinations.
- **GitHub Actions.** At `ffc7843`, 50 tests passed and Pylint scored 9.22/10 against a 9.0 threshold. Both workflows use Node.js 24. The README badges track `v2`. Weekly Dependabot checks for Actions will start when the configuration reaches `main`.

## Phase 2.2a — tests before fixes

**Complete.** Local Python 3.12 and GitHub Actions (Python 3.13) agreed on 28 of 39 test methods passing. The other 11 produced 9 assertion failures and 7 errors, counting individual subtests. Normal readings passed for all five sensors and all four hardware combinations. These tests simulate hardware and the MQTT client. Separate local TCP tests exercised Paho reconnects.

- Sensor manager — missing SCD41 at startup, failed readiness check and PMS5003 retry timing.
- Application - missing gas values interrupt logging before either output updates, including when all sensors fail.
- MQTT - missing humidity can stop later publications. Missing temperature suppresses valid humidity. Non-finite light readings reach MQTT.
- Display - screen selection fails with consecutive unavailable screens, no available screen or an empty list. Missing humidity or gas values break formatting.

Keep the failing tests active during the fixes. Preserve zero readings, negative temperatures and the distinction between a disabled SCD41 and an offline one. When configured, the SCD41 remains the primary source even during an outage.

## Phase 2.2b - onboard drivers

**Verified locally and on GitHub at `21799b4`.** The BME280, MICS6814 and LTR559 drivers each initialise independently and write into a fresh `EnviroData` sample per cycle. Completed readings survive a later failure. All 39 test methods and their subtests matched 2.2a.

## Phase 2.2c - shared sensor recovery

`ManagedSensor` calls its `sensor_factory` (a class or configured `partial`) at startup and on retry. After an exception it releases the driver and retries on the first read at least 60 seconds later. A sensor waiting for data stays initialised. Disabled add-ons never start.

**Verified locally.** All 19 sensor tests passed, with 37 of 45 passing overall. Separate checks used the real SCD41, PMS5003 and Enviro+ libraries with simulated hardware. Verify actual I/O delays and recovery on the Pi after 2.2d-e.

## Phase 2.2d-e - partial readings

**Verified locally and on GitHub at `4424e91`.** All 46 tests passed and GitHub Pylint scored 9.20/10. Logging and the LCD use placeholders for missing or non-finite values. MQTT omits invalid measurements while publishing valid neighbours. The LCD searches at most one rotation before showing "No data". A separate Pillow check rendered 30 frames across six screens with a simulated LCD.

## Phase 2.2f - software version reporting

Home Assistant confirmed `v2-dev (ffc7843)` and all 13 entities after a fast-forward update of the [development checkout](docs/development.md#development-checkout-on-the-pi). The startup version appeared in the journal. MQTT publishes it on each connection as retained `<base_topic>/version` and Home Assistant `sw_version`.

## Phase 2.5 - PMS5003 reliability (brought forward)

One wake cycle received 1,248 bytes, equivalent to 39 frames. The application read one frame. The byte count alone cannot establish its age.

**Verified on the Pi at `3e90e5b`.** The Pimoroni driver owns the UART and GPIO. Clear the input queue after warm-up and before each read, including continuous mode. Cached values keep their age on the LCD and stay out of MQTT and the log. Tests cover timing, zero readings, timeouts and recovery. A simulated UART with `pms5003` 1.0.1 discarded 39 queued frames and returned a fresh zero.

Home Assistant recorded varying readings four minutes apart. Interrupting UART reception made only the three PM entities unavailable. They recovered in 116 seconds without restarting Airsensor. Check LCD age and rotation during a slow read in 2.3. Verify duplicate-free publication at the broker separately, as unchanged values can be invisible in Home Assistant history.

## Phase 2.3 - independent display rotation

**Verified locally.** The LCD rotates between measurements, including during slow reads. All 58 tests passed. Reviewed six Pillow previews using substitute fonts and adjusted the temperature screen to fit the bottom row.

## Phase 2.3b - sensor scheduling and proximity

**Verified locally.** Two schedules share a worker pool. With multiple screens, light and proximity are sampled together about every 100 ms. Approach holds the current screen while readings refresh. Withdrawal advances once and restarts the timer. Publishing stays on the normal measurement interval. All 64 tests passed. A simulated serial stall with real threads allowed a gesture while the PMS5003 was waiting.

## Phase 2.3c - one-second local refresh

**Verified locally.** Poll environmental sensors and redraw the LCD every second. Keep the last SCD41 sample for up to ten seconds between measurements. MQTT, logging and PMS5003 checks retain the configured interval. All 66 tests passed. A four-second simulated serial delay left the display responsive with real threads.

## Phase 2.4a - BME280 acquisition

**Verified locally.** One driver update supplies temperature, humidity and pressure. All 67 tests passed. With simulated hardware, Pimoroni's 1.0.0 driver read the data register once per sample, down from three times. Confirm all three readings on the Pi.

## Phase 2.4a.1 - measurement precision

**Verified locally.** Preserve driver precision during acquisition. Publish temperature, humidity and pressure to two decimal places, lux to one and gas resistance to whole ohms. CO2 and PM remain integers. Suggest one decimal place in Home Assistant for temperature, humidity and pressure. Use one decimal place on the LCD where space permits. All 70 tests passed. Confirm the LCD, journal and MQTT values on the Pi.

## Phase 2.4b - SCD41 pressure compensation

**Verified locally.** Set configured altitude in metres before starting periodic measurements. Supply live BME280 pressure in whole hPa (700–1200), only when it changes at that resolution. Ignore missing or invalid pressure, retaining the previous compensation and continuing CO2 measurements. All 74 tests passed. A simulated command check with the pinned `scd4x` driver confirmed the command order and units. Verify compensation on the Pi, including after an SCD41 restart and a BME280 outage.

## Phase 2.4c - SCD41 lifecycle

**Verified locally.** Poll readiness every second; retain a fresh sample for ten seconds and trigger normal 60-second driver recovery after twenty seconds without a measurement, including at startup. Withhold temperature and humidity for the first 180 seconds of each periodic measurement session; continue CO2 and BME280 readings. Advertise measurement-specific MQTT availability while retaining entity IDs and state topics. Report native and software temperature offsets without modifying compensation; log BME280 temperature and humidity for comparison. All 82 tests passed. Verify the settling interval, recovery and MQTT discovery/availability on the Pi and HA, including broker reconnects. The 180-second settling interval is provisional, based on the observed restart transient, not a manufacturer's warm-up requirement.

## Phase 2.4d.1 - SCD41 calibration diagnostics

**Verified locally.** Log automatic self-calibration (ASC) status independently of the temperature offsets. A failed diagnostic leaves measurements running. All 84 tests passed. The pinned driver reported both ASC states on a simulated bus. Confirm the actual ASC state and offsets in the Pi journal.

## Phase 2.4d.2–3 - temperature compensation

**Verified locally.** The SCD41 uses a single native offset, and the BME280 uses a
software offset. The defaults are 6.5 °C and 9.7 °C respectively. All 82 tests passed.
Verify both offsets on the Pi.

## Phase 2.4e.1 - direct gas driver

**Verified with local unit tests.** Use the ADS1015 driver directly at address 0x49,
preserving the Enviro+ 1.0.2 ADC settings, channel mapping and resistance conversion.
Own the GPIO24 heater and the I2C handles explicitly; release them on failure and
shutdown. Reject invalid ADC voltages without hiding healthy channels.
Existing MQTT entities and display units are unchanged.

**Partial Pi verification (2026-12-17).** GPIO24 went low after each close and
high on reopening in the same process. All three A/B/A runs recorded 60 valid
comparison samples per channel. The adapter's oxidising median was between the
two legacy medians. Its reducing and ammonia medians were 14.7% and 5.4% higher
than the mean of the two legacy medians, with ranges above both legacy runs.
The channels were still drifting during the comparison windows. A separate
voltage replay on the Pi matched all 30 resistances exactly across 10 samples.
This verifies channel mapping and resistance conversion for the captured inputs.

The Phase 5 installer declares the drivers directly and omits the `enviroplus`
bundle and its font, audio and time/solar libraries. The fresh install completed
and started the LCD. Confirm gas readings and measure the heater's thermal
effect on the temperature offsets.

## Phase 2.4e.2 - relative gas response (proposed)

Preserve raw resistances. Evaluate relative change against separate, stable reference
resistances for each channel: R/R0 for oxidising, R0/R for reducing and ammonia.
Both ratios increase in the usual response direction and equal 1 at baseline.
Measure how long the readings take to settle after a cold boot and a service
restart. Repeat across restarts to see whether the settled baselines return to
their previous ranges. Record typical indoor/outdoor variation, including
temperature and humidity. Evaluate baseline drift before selecting baseline
storage, smoothing or event thresholds. Do not infer gas-specific ppm, TVOC, AQI or
safety categories from these cross-sensitive channels.

## Next steps

1. Check rollback and the GitHub archive stamp on the next full install.
2. Cold boot on `a00c68f` restored the LCD and fresh gas, CO2, light, pressure and PM readings in Home Assistant. During a two-minute Pi Wi-Fi outage, local sensing and LCD rotation continued. Home Assistant held the last readings for about 90 seconds, marked the checked entities unavailable for 35 seconds, then briefly showed the previous values on reconnect. Fresh readings resumed on the next reporting cycle.
   **Reconnect fix verified on `9d22d01` (2026-12-19).** Home Assistant marked the entities unavailable at 13:03:40 GMT. Gas, CO2, temperature, humidity, light and pressure returned with fresh values at 13:04:50. The PM entities stayed unavailable until a fresh frame at 13:05:30. Home Assistant history showed no return of pre-outage values.
3. **Display on the Pi** - Proximity control worked after cold boot on `a00c68f`. Check the temperature row, one-second PM age and display responsiveness during a UART timeout. Confirm MQTT frequency at the broker.
4. **Phase 2.4c hardware verification** - Home Assistant recorded CO2 during settling after cold boot and service restart on `a00c68f`. Temperature and humidity resumed together after the settling window. A previous 80-second SCD41 outage recovered while other sensors continued reporting. Check for transient stale readings on MQTT reconnect during settling.
5. **Phase 2.4d.2–3** - Verify the native SCD41 and software BME280 offsets on the Pi and compare humidity against both references.
6. **Phase 2.4e** - Measure gas warm-up and restart repeatability before evaluating relative response. Local tests verify that the LTR559 releases its I2C handle. Check light and proximity recovery on the Pi with the direct dependencies installed.
7. **Phase 2.6 — verified on the Pi at `798f230` (2026-12-19).** A normal service stop returned status 0 and left the gas heater GPIO low. With a controlled pause in a PMS5003 read, SIGTERM waited for the read to return before closing the sensors and turning off the LCD. systemd completed the stop in 17.4 seconds. A deliberate application exception in a temporary unit preserved the original traceback, exited with status 1, and triggered one automatic restart. Home Assistant received fresh measurements after that restart and again after the regular service was restored.

## Later phases

- **3** - Review package layout, shared readings and configuration handling across the application. The app and installer share a dictionary-based YAML loader. Local tests cover the shipped defaults, partial v2 files, invalid settings and application startup with mocked hardware. **Existing Pi installation verified on `e66e556` (2026-12-19).** After restart, the development checkout accepted the existing settings, connected to the MQTT broker and logged fresh Enviro+, SCD41 and PMS5003 readings. The LCD was visually confirmed working. See Phase 5 for fresh SD-card verification.
- **4 — verified on the Pi at `87934d8` (2026-12-19).** Home Assistant registered all 13 entities from one retained device discovery message, with BME280 comparisons in Diagnostics. With `device.identifier: airsensor` and the base topic omitted, discovery and live readings used `airsensor/readings`. After an Airsensor service restart, fresh state preceded device availability at 17:28:06 GMT. PM returned at 17:28:46, and SCD41 temperature and humidity at 17:31:06. A separate Pi check with MQTT networking mocked verified board serial lookup and an explicit base topic override. All 114 unit tests and GitHub Actions lint passed. The new discovery format creates new Home Assistant entities.
- **5 — Installer and Pi verification.**
  - **Fresh SD-card install verified on the Pi Zero 2 W.** The installer completed and the LCD worked after reboot. On kernel `6.18.65+rpt-rpi-v8`, standard SPI setup had assigned GPIO9 to SPI0 MISO. The installer adds `dtoverlay=spi0-2cs,no_miso` when needed and defers service startup until reboot when that change is pending.
  - **Repeat install verified on `13f1dc2`.** The installer exposed only the required OS Python packages to the venv. The run completed without the PyYAML or `types-seaborn` messages, and the LCD worked without a reboot.
  - **Verified locally and in GitHub Actions.** At `600a183`, all 136 local unit tests passed and GitHub Actions unit tests and lint passed. Installer coverage includes the first-install wizard, unattended flags, preserved and migrated YAML, and failure before switching releases. Wheel resolution was verified for Python 3.11 and 3.13 on ARM64 and armhf. The OS supplies SPI on both architectures and also Pillow and NumPy on armhf.
  - **Pi follow-up.** See 5.5j for the installed upgrade results and the checks carried forward to Phase 6.
## Phase 5.5 — Simplification and maintainability

**Completed 21 December 2026.** The review began at `4d2e6ee` with 137 passing
tests. The stage notes record results at each revision. See 5.5j for the
consolidated verification at `d90f6ae` and Phase 6 for the release checks.

### 5.5a — Remove unused code

- [x] Removed `noise_level`, the empty `_log_data()` call and method, and the
  unused environmental timestamp. Kept the SCD41 driver timestamp and PM age.
- [x] Updated module descriptions and removed redundant comments. Kept
  `read_all()` because moving a one-line helper would affect 61 test calls.
  Revisit it with the reading interfaces in 5.5g.

**Verified locally.** All 137 tests passed, including partial readings, PM age
and log precision. A separate check confirmed identical measurement logs with
`logging.enabled` set to true and false. Logging policy remains open for 5.5h.
Local Pylint stayed at 9.38/10 with Pi driver imports unresolved on Windows.
Pi checks remain pending for 5.5j.

### 5.5b — Define configuration defaults once

- [x] Sensors, LCD and MQTT now use the settings supplied by `load_config()`.
  Only `settings.DEFAULTS` defines what omitted YAML keys mean.
- [x] Test fixtures copy the defaults and explicitly enable the devices they use.

**Verified locally.** All 139 tests passed. A separate startup check with
simulated hardware exercised the fresh template, full example and partial YAML.
It confirmed both add-ons stayed off, the LCD used 270° by default, explicit
zeros and an empty screen list survived, and MQTT inherited Pimoroni as the
manufacturer. Local Pylint scored 9.39/10 with Pi driver imports unresolved
on Windows. Physical checks remain pending for 5.5j.

### 5.5c — Simplify LCD rendering

- [x] Shared CO2 labels and colours, PM2.5 colours, title drawing and font
  loading. Clear and send each frame once, including the no-data message.
- [x] Kept explicit screen selection so each of the six renderers is easy
  to find. Visual redesign remains in Phase 7.

- [x] Used named colours throughout. NH3 now uses green alongside orange
  and light blue. Light uses yellow alongside white pressure.

**Verified locally.** All 143 tests passed, including colour boundaries, partial
data, held screens and missing fonts. Against `2002a88`, only the NH3 and light
rows changed across startup and 54 Pillow frames. Previews used DejaVu Sans
and substituted Arial Bold for DejaVu Sans Bold. All six screens also rendered with Pillow's
fallback font. Local Pylint scored 9.40/10 with Pi driver imports unresolved
on Windows. Physical checks remain pending for 5.5j.

### 5.5d — Separate reporting from sensor acquisition

- [x] Moved `Measurement` and `SensorReport` unchanged into `reporting.py`.
  Hardware acquisition stays in `sensors.py` and MQTT connections in `mqtt_manager.py`.

**Verified locally.** All 143 tests passed, including disabled groups and
BME280 diagnostic readings during SCD41 outages. Across all four add-on
combinations, 256 simulated MQTT publish calls matched `4960f8a` in order,
topics, payloads and options through discovery, readings, outages and reconnect.
Local Pylint scored 9.40/10 with Pi driver imports unresolved on Windows.
Physical and live broker checks remain pending for 5.5j.

### 5.5e — Simplify application startup

- [x] Pass validated sensor sections and a fast-input flag to `SensorManager`.
  The application decides when to sample proximity. Reporting receives only
  the two add-on enable flags.
- [x] Load configuration, set up logging and register shutdown handlers in
  `main()`. Tests now construct `Airsensor` with validated settings.

**Verified locally.** All 145 tests passed, including independent LCD and MQTT
startup, missing MQTT identity and cleanup after failures. A separate entry-point
check with simulated hardware verified invalid settings, file and stdout logs,
headless sensing and both registered shutdown callbacks. Local Pylint scored
9.41/10 with Pi driver imports unresolved on Windows. Physical service and
signal delivery checks remain pending for 5.5j.

### Interim Pi check after 5.5e

**User verified on the Pi at `cfaebfd`.** The interim check of Phases 5.5a–e
looked good, with no issues reported. The detailed hardware and broker checks
in 5.5j remain open.

### 5.5f — Give display timing one owner

- [x] Moved refresh and rotation deadlines into `DisplayManager` alongside
  gesture handling. The application still schedules reads, assembles frames
  and reports measurements. The worker pool and pending read limits are unchanged.

**Verified locally.** All 149 tests passed, including zero, one and multiple
screens, one-second refresh, missed frames, hold, withdrawal and proximity
failure. With a simulated clock and a pending PM read, one- and three-screen
runs matched `cfaebfd` for frame times, light values, rotation and MQTT reports
at 10, 30 and 50 seconds. Local Pylint stayed at 9.41/10 with Pi driver imports
unresolved on Windows. Pi verification of 5.5f remains pending.

### 5.5g — Clarify sensor interfaces and reading freshness

#### 5.5g.1 — Make sensor operations explicit

- [x] Use `ManagedSensor.read_into()` for shared board samples and `read()` for
  independent readings. Both share retry and cleanup logic. The read-only
  `initialised` property reports whether the driver exists.

**Verified locally.** All 151 tests passed. Waiting kept the driver open,
failures released it, both paths retried at 60 seconds and partial gas readings
survived. Across the four add-on combinations, 32 simulated snapshots matched
`c242f8a`, including SCD41 settling and PM sleep, wake and zero readings.
Local Pylint stayed at 9.41/10 with Pi driver imports unresolved on Windows.
Physical checks remain pending for 5.5j.

#### 5.5g.2 — Agree freshness rules for each sensor group

**Agreed for implementation in 5.5g.4.** Simulations at `5298e2d` showed that
a stalled environmental read could leave old values on both outputs. A stall
before the first sample also blocked a healthy PM reading from reaching them.

- [x] Show the latest valid Enviro+ and SCD41 readings on the LCD. At each
  configured reporting interval, log and publish the latest valid state, even
  if the SCD41 sample was already reported. Reusing it never resets its age.
- [x] Use monotonic time for expiry. Start with **5 seconds** for the onboard
  environmental sample and **1 second** for independently polled light and
  proximity. Expired fast inputs withhold lux and release any screen hold.
  See the post-release Pi checks for verification with stalled reads.
- [x] Expire SCD41 readings **12 seconds** after acquisition, even if polling
  stalls. Allow one missed five-second cycle and two seconds for polling
  delays. Retain the 20-second measurement timeout,
  180-second thermal settling period and BME280 diagnostic role when configured.
- [x] During normal PM sleep and warm-up, keep the last frame and its age on
  the LCD. Only a fresh frame goes to the log and MQTT, once at the next
  reporting attempt. Clear the cached frame and report PM offline on failure.
  Defer any extra expiry rule for indefinitely blocked PM reads.
- [x] Exclude expired values before display, logging and MQTT. Keep healthy
  independent readings flowing even before the first environmental sample.
  Preserve partial readings, zero and new samples equal to previous ones.
  Reconnect and stale Home Assistant state policy remain in 5.5h.

#### 5.5g.3 — Choose a reading representation

- [x] Choose `Readings(TypedDict, total=False)` to document the existing dictionary
  keys. An absent key means no update. An explicit `None` means unavailable.
  A new sample can contain zero or equal the previous one.
- [x] Store monotonic `acquired_at` on each sample. The SCD41 driver's wall
  clock timestamp is unsuitable for elapsed time. Keep the latest PM frame
  and its pending report flag in the loop. Retain synchronous `read_all()`.

#### 5.5g.4 — Implement and verify the agreed lifecycle

- [x] Filter the board, independent inputs and SCD41 together before output.
  Preserve PM through sleep and warm-up. Clear it on failure. Start the LCD
  on the first result or show No data at the first report if nothing arrives.
- [x] Verify locally with a simulated clock. All four add-on combinations
  reported at 10, 30 and 50 seconds through a stalled read, recovery and
  invalid humidity. Tests cover expiry, SCD41 settling, screen hold release,
  PM sleep, repeated zero readings, offline reporting and recovery.

**Verified locally.** All 158 tests passed. Pylint scored 9.43/10 with Pi
driver imports unresolved on Windows. Confirm timing on the Pi in 5.5j.

### 5.5h — Decide logging and stale-reading behaviour

#### 5.5h.1a — Use the systemd journal

- [x] Send diagnostics to stdout and let the journal manage retention. Keep
  the startup version and default WARNING level. Remove the file handler,
  installer log link and service log directory directive. Retire the unused
  YAML switch in the defaults and example. Accept older settings and leave
  historical logs alone.
- [x] Update troubleshooting instructions and test logging setup and installer links.

#### 5.5h.1b — Improve diagnostic coverage

- [x] Consolidate startup messages. At INFO record driver initialisation and
  retries that succeed, SCD41 settling and the first MQTT report per connection.
- [x] At DEBUG explain sensor timing, compensation, PM sleep and wake, gestures
  and MQTT activity. Include driver tracebacks for debugging. Keep credentials
  out of logs and avoid messages on every poll.

#### 5.5h.1c — Report silent sampling delays

- [x] Warn once when an outstanding read takes too long and report completion
  at INFO. Cover the first read, SCD41 expiry and recovery. Keep normal sleep,
  warm-up and settling quiet. Preserve sampling and reporting intervals.

**Verified locally.** All 167 tests passed. With a missed SCD41 cycle and a
replacement at 11 seconds, the LCD retained CO2 and the 10-second MQTT report
included it. The sample expires at 12 seconds if no replacement arrives.
Pending reads warn once after
1 second for fast inputs, 5 seconds for the environment and 10 seconds for
PM. These warnings do not cancel reads. All four add-on combinations produced
15 reports in 290 simulated seconds without warnings. Pylint stayed at 9.43/10
with Pi driver imports unresolved on Windows. In 5.5j confirm journal output,
retention and the delay thresholds on the Pi.

#### 5.5h.2 — Clear missing onboard measurements

- [x] Send the literal "None" on every affected report so Home Assistant can
  show unknown. Keep valid neighbouring values, including zero, and preserve
  existing add-on availability topics.

#### 5.5h.3 — Require a new PM frame after MQTT connects

- [x] Keep PM offline until a frame acquired on the current connection is
  available. Keep local logging and the LCD independent of MQTT.

**Verified locally.** A loopback MQTT listener captured Paho sending lux 18,
then "None", then zero while pressure remained available. After reconnect,
the previous PM frame was omitted and a fresh zero preceded PM going online.
With MQTT disconnected, the LCD and measurement logs continued normally.
All 169 tests passed. Pylint scored 9.44/10 with Pi driver imports unresolved
on Windows. Confirm the resulting entity states and history on the Pi and in
Home Assistant during 5.5j.

### 5.5i — Standardise imports and the entry point

- [x] **5.5i.1 — Package.** Use absolute `airsensor.*` imports throughout.
  Move the application to `airsensor/application.py` and launch it via
  `python -m airsensor`. Remove path edits and application aliases in tests.
- [x] **5.5i.2 — Launch.** Use the same service command and installed YAML
  in both modes. The development override changes only the working directory.
  Update the installer, preflight, revision path and Pi upgrade instructions.
- [x] **5.5i.3 — Local verification.** All 171 tests passed. Pylint scored
  9.45/10 with Pi driver imports unresolved on Windows. Separate processes
  loaded each application module once from the expected checkout or simulated
  release. Verified preflight, default and explicit settings, dirty checkout
  version and simulated tagged and untagged revision files.
- [x] Verified `git archive` stamped `airsensor/REVISION` at `d90f6ae`. The Pi
  upgraded from `cfaebfd` using the standard installer. The settings checksum
  stayed identical. Both systemd and Home Assistant reported the new revision.
- [ ] Verify the development override on a Pi if a checkout is used. The
  current Pi runs the installed release. Development mode was simulated locally.

### 5.5j — Verify the consolidated application

- [x] **Unit tests at `d90f6ae`.** All 171 passed locally on Windows using
  `python -m unittest discover -s tests -v`. Installer tests needed permission
  to create hard links in temporary directories.
- [x] **Lint.** Pylint scored 9.45/10 across tracked Python files, above
  the 9.0 threshold. Pi hardware imports remain unresolved on Windows.

**Pi verification on 20–21 December 2026, installed revision `d90f6ae`.**

- [x] Confirmed LCD rotation, hold, withdrawal and refresh. Covering the light
  sensor produced zero lux in Home Assistant. Other measurements continued.
- [x] Verified all 13 entities, including both BME280 diagnostics. A nine-minute
  MQTT capture contained 27 reports per environmental measurement and three
  PM frames. Each frame appeared once, with all values before PM availability.
- [x] During a 150-second MQTT interruption, the LCD kept working and the
  service did not restart. All 13 entities became unavailable. Ten recovered
  at 13:41:09 GMT and the three PM entities followed at 13:43:09.
- [x] A normal stop exited with status 0, switched off the LCD backlight and
  left GPIO24 low. All entities became unavailable immediately. Restarting
  the service drove GPIO24 high and launched the same installed revision.
- [x] After the 13:48:37 GMT restart, Home Assistant received CO2 and seven
  onboard readings at 13:48:51, all three PM readings at 13:49:31 and SCD41
  temperature and humidity at 13:51:51 after thermal settling.
- [x] Cold boot started the service automatically with zero restarts, the LCD
  on and GPIO24 high. Home Assistant received eight entities at 13:53:51 GMT,
  all three PM readings at 13:54:31 and SCD41 temperature and humidity at
  13:56:52. All 13 entities recovered without intervention.
- [x] During a 25-second PMS5003 delay, the LCD refreshed and gestures worked.
  Home Assistant recorded all ten other measurements at 14:20:11 GMT. All
  entities stayed available. Airsensor warned once at 10.1 seconds, completed
  the read in 25.1 seconds and queued the fresh frame with the 14:20:31
  report. PM2.5 and PM10 both fell from 1 to 0 µg/m³. PM1 stayed at zero.
  The normal service resumed automatically after the test. All 13 entities
  were available again by 14:25:32 after SCD41 thermal settling.
- [x] Injected one empty PMS5003 serial read at 14:38:51 GMT. Only the three
  PM entities became unavailable in Home Assistant, from 14:39:02 to 14:40:42.
  All ten other measurements continued updating. LCD refresh and gestures
  worked throughout. Airsensor reinitialised the driver after 60 seconds,
  received a fresh frame at 14:40:32 and reported it ten seconds later.
  After the normal service resumed, all 13 entities were back by 14:46:22.
- [x] Monitored 24 hours from 16:08:26 GMT on 20 December. All 289 samples
  showed the same active process, zero restarts, seven threads and 21 open
  file descriptors. RSS stayed within 48,440–48,444 KiB, CPU averaged 5.28%
  of one core and swap usage stayed at zero. The Airsensor journal was empty
  at WARNING level.
- [x] The only availability gap coincided with Home Assistant restarting on
  21 December. Home Assistant started at 09:54:27 GMT, recorded all ten
  environmental readings at 09:54:28 and all three PM readings at 09:58:09.
- [x] After 24 hours the LCD rotated normally and readings refreshed while
  held for over 30 seconds. Withdrawal advanced the screen and rotation resumed.

**Phase 5 review.** The installed upgrade preserved the YAML checksum and
produced fresh PM frames on `/dev/serial0`.

## Phase 6 — Airsensor v2.0.0

**Complete.** [Airsensor v2.0.0](https://github.com/jerbzz/airsensor/releases/tag/v2.0.0)
is available at `5991136` on `main`.

- [x] **6a — Installation.** Implemented tagged downloads in `install.sh` and
  documented manual rollback between compatible v2 releases. Before each
  release, match the embedded version and the README download URL to the new tag.

### 6b — Release candidate verification

- [x] Installed `v2.0.0-rc.1` on a fresh Raspberry Pi OS Lite 64-bit card
  with both optional sensors. After the requested reboot, the LCD rotated,
  proximity worked and all sensors reported locally with MQTT off. The
  PMS5003 used the default `/dev/serial0`. Enabling MQTT restored all 13
  original Home Assistant entities without duplicates.
- [x] Reinstalling the same tag skipped the wizard, preserved the YAML checksum
  and retained the previous installation. The service restarted without a
  reboot prompt. All 13 entities reported again.
- [x] On 23 December 2026, manual rollback between the two RC1 installations
  restored the original directory for both `current` and the running process.
  The YAML checksum was unchanged. After the 00:25:53 GMT restart, Home
  Assistant received eight readings at 00:26:07, all three PM readings at
  00:26:47 and SCD41 temperature and humidity at 00:29:08.

- [x] The Pi and Home Assistant both reported `v2.0.0-rc.1` at `3e84401`.
  After a full power cycle on 23 December 2026, systemd started Airsensor at
  00:30:57 GMT with zero restarts. GPIO9 and GPIO24 were high. Home Assistant
  recorded eight readings at 00:31:58, all three PM readings at 00:32:38 and
  SCD41 temperature and humidity at 00:34:59. All 13 entities recovered.

### 6c — Stable release

- [x] Merged [PR #3](https://github.com/jerbzz/airsensor/pull/3) into `main`,
  published the `v2.0.0` tag and verified the archive against `5991136`.
- [x] Verified the stable upgrade on the Pi.
  On 23 December 2026 the Pi upgraded from RC1 with the YAML checksum
  unchanged. The journal and Home Assistant both reported `v2.0.0`.
  After startup at 01:06:21 GMT, Home Assistant recorded eight readings at
  01:06:50, all three PM readings at 01:07:30 and SCD41 temperature and
  humidity at 01:09:51. All 13 original entity IDs were preserved.

## Phase 6.5 — Simplify the documentation

**Complete.** Shortened the [README](README.md) and moved detailed instructions
into the [maintenance](docs/maintenance.md) and [development](docs/development.md)
guides. The [example YAML](config/config.yaml.example) lists all settings.

## Next steps

### Post-release Pi checks

- [ ] **Onboard sensors.** Stall an environmental read and verify that the
  LCD and Home Assistant stop showing stale values after the five-second
  expiry, allowing for the MQTT reporting interval.
- [ ] **Light and proximity.** Stall polling while holding a screen. Verify
  that after one second Airsensor withholds stale lux readings and releases
  the screen hold.
- [ ] **SCD41 failure and recovery.** Simulate a
  missed reading and a sustained outage. Check the 12-second freshness limit
  and 20-second timeout, LCD and Home Assistant behaviour, and continued
  operation of the other sensors. Confirm CO₂ returns automatically and
  temperature and humidity resume after thermal settling.

### Phase 7 — Display improvements

**Complete.** Merged [PR #6](https://github.com/jerbzz/airsensor/pull/6)
into `main` at `fcfbad9`. GitHub Actions passed unit tests and Pylint
on both the feature branch and the merge commit. The PR unit tests also passed.

- [x] Redesign all six screens and preview them locally with Pillow. Verify
  the primary climate source, separate light screen, three PM columns,
  gas readings in kΩ and six-value summary with partial readings.
- [x] Implement the [LCD colour and trend design](docs/display.md). Verify
  bounded histories, independent particle colours, matching CO₂ caption,
  gas units in the header and the arrow-free summary locally.
- [x] Add Home Assistant controls for automatic rotation and screen interval.
  Test valid and invalid commands, gestures, disconnects and reconnects locally.
  All 188 tests passed on Windows. Pylint scored 9.47/10 with Pi driver
  imports unresolved. The six previews used Arial Bold in place of DejaVu Sans Bold.
- [x] At 02:40:42 GMT on 23 December, Home Assistant reported all 13
  original sensors and both rotation controls on the Pi trial at `ba33114`.
  Automatic rotation was on and the interval was 10 seconds.
- [x] Add the Display screen selector and hold behaviour locally. All 191
  tests passed and Pylint scored 9.48/10 on Windows.
- [x] Simplify rotation to Automatic or a selected screen. Verify the MQTT
  switch removal sequence and retained 15-component discovery payload locally
  with both optional sensors. All 192 tests passed and Pylint scored 9.48/10.
- [x] On 23 December at 02:54 GMT, Home Assistant confirmed the switch
  was gone on `a02622b`. All 13 sensors, Display screen and Screen interval
  were available after settling. Removed the trial migration and verified
  one retained discovery message locally. All 192 tests passed. Pylint 9.48/10.
- [x] User verified all six LCD layouts, subscripts, trends, sparklines,
  HOLD and live refresh on the Pi trial at `a02622b`.
- [x] User verified Home Assistant screen selection, gesture handling while
  held, return to Automatic, five-second rotation and proximity gestures.
- [x] Home Assistant reported `99fa828` with all 15 entities available at
  03:12:33 GMT on 23 December. The selector showed Automatic and the
  interval was 10 seconds before the MQTT interruption test.
- [x] MQTT resilience on the Pi trial at `99fa828`,
  23 December 2026 (GMT). The user confirmed the LCD stayed on Light and
  kept updating. Home Assistant marked all 15 entities unavailable at 03:16:03.
  Ten environmental sensors and both controls returned at 03:19:13 with
  Light and the five-second interval preserved. All three PM entities
  returned together at 03:22:14, each reporting 0 µg/m³.
  The temporary firewall table was gone and the service remained active with zero restarts.
  The journal showed MQTT retries at 03:15:24, 03:15:56 and 03:17:00.

### Phase 7.5 — Reliability and maintainability

Keep the current architecture, settings, MQTT topics and Home Assistant entity
IDs. Work locally in small stages. For each stage, add regression tests for
changed behaviour, run `python -m unittest discover -s tests -v` and Pylint,
and review the diff. Record Pi and broker checks separately after approval.

#### 7.5A — Scheduling reliability

- [x] Use `next_deadline()` for reports. With 103 ms ticks over one simulated
  hour, all 180 continuous PM frames reached reports in order, including
  frame 119 previously skipped. A long pause produced no catch-up burst.
- [x] Allow three workers. With environmental and particle reads blocked
  by events in real threads, light and proximity polling continued.
- [x] Skip particle scheduling when the PMS5003 is disabled. Verified zero
  reads and retained offline status on both simulated MQTT reports.
- [ ] Verify responsiveness and concurrent sensor reads on the Pi.

**Verified locally.** All 205 tests passed on Windows with Python 3.12.14.
Pylint scored 9.48/10 with Pi driver imports and Linux-specific checks
unresolved on Windows.

#### 7.5B — Display reliability

- [x] Account for floating-point rounding at both trend thresholds. Verified
  rising and falling temperatures at and just below 0.2 °C and 0.6 °C changes.
- [x] Keep an empty rotation blank with the backlight off during startup and
  refresh. Preserve the shutdown message at the configured brightness.
- [x] Attempt backlight shutdown after partial startup or a failed final
  redraw. Verified that a second failure is logged, the first error reaches
  the caller and application cleanup still closes the other components.

**Verified locally.** All 210 tests passed on Windows. Pylint scored 9.48/10.
Pillow with its fallback font and a simulated LCD driver showed a black frame,
the shutdown message and a final black frame. Physical LCD checks remain open.

#### 7.5C — MQTT reliability

- [x] Handle expected MQTT client setup failures through `MQTTSetupError`.
  Simulated failures left local sensing and LCD refresh running without
  logging private error details. Unexpected programming errors still propagate.
- [x] Check queueing results for availability, version, discovery, display
  feedback and subscriptions. Use named session states to retry incomplete
  setup at the next report or reconnect before announcing online status.
  Verified local screen selection survives failed feedback and reconnect.
- [ ] Repeat the Phase 7 broker interruption check on the Pi. Confirm the
  held screen and interval survive, readings precede online status and
  PM entities wait for a fresh frame.

**Verified locally.** All 217 tests passed on Windows, including seven new
tests with a simulated MQTT client. Pylint scored 9.50/10. Broker acceptance
and delivery remain unverified on the Pi.

#### 7.5D — Display simplification

- [x] Validate against `SCREEN_NAMES` independently of defaults. Removed the
  legacy conversion. The default rotation lists `light` directly and `baro`
  always selects Pressure. Verified custom order, repeated screens, invalid
  YAML entries and the Pressure selector alongside Climate.
- [x] Give Light its own renderer, name optional widths and define graph
  bounds in the display module. Kept explicit calls because only PM needs
  the timestamp. Verified sparkline endpoints and the arrow-free summary.
- [x] Share `next_deadline()` across sampling, reporting and LCD refresh.
  Trends and PM age use one frame timestamp. Verified jitter, missed frames,
  age boundaries, withdrawal and a full interval after returning to Automatic.

**Verified locally.** All 224 tests passed on Windows. Pylint scored 9.51/10.
All 14 Pillow previews matched pixel for pixel across seven screens with
full readings and partial readings under HOLD. Used Arial Bold in place of
DejaVu Sans Bold. Physical LCD verification remains open.

**7.5D follow-up — Empty screen lists**

On the Pi trial at `1c7677e`, a bare `screens:` failed validation before
MQTT could start. The user confirmed that publishing resumed with `screens: []`.

- [x] Treat a bare `display.screens` key, a list with every entry commented
  out and explicit `null` like `screens: []`. Keep the default rotation when
  the key is omitted. Continue rejecting strings, numbers and unknown names.
- [x] Add regression tests for these YAML cases. Document the distinction in
  the display guide and example configuration, recommending `screens: []`.
- [ ] On the Pi, compare a bare `screens:` with `screens: []`. Verify that
  the LCD stays blank with the backlight off and MQTT readings continue
  in both cases. Omit the key and confirm the default rotation returns.

#### 7.5E — Application cleanup

- [x] Share one condition for fast inputs and rotation controls. Verified
  headless, empty, single and multiple screen setups. Named the three-worker
  limit and verified the ten-second first report with a four-second interval.
- [x] Keep the LCD cache local and use the pending PM update directly in
  reports. Verified LCD, log and MQTT behaviour through sleep, an explicit
  outage and recovery with a second fresh zero reading.
- [x] Limit the signal handler to requesting shutdown. Invoked the SIGINT
  and SIGTERM handlers during blocked reads and verified that real workers
  finished before the simulated hardware closed.

- [x] Check discovery after switching to an empty list. Home Assistant still
  showed both controls. The retained payload contained 13 sensors and the
  shutdown button, with neither `display_screen` nor `display_interval`.
  Both `a98071e` and `1c7677e` omit the controls without sending an explicit
  removal update.
- [x] Extend the shutdown button's removal logic to inactive display controls.
  Simulated connections verified the temporary platform-only update, the
  retained configuration, combined removals, reconnects and restoration.
  Changing six screens to five updated only the selector options and
  preserved the gas sensors. All 235 tests passed locally. Pylint scored 9.53/10.
- [ ] Verify in Home Assistant that switching from multiple screens to zero
  or one removes both controls and restoring multiple screens brings them
  back without duplicates.

**Verified locally.** All 227 tests passed on Windows. Pylint scored 9.51/10.
OS signal delivery and physical shutdown on the Pi remain unverified for this change.

#### 7.5F — General maintenance

- [x] Separate discovery construction from publishing and name optional
  measurement arguments. Verified shared MQTT interval limits of 1–3600
  seconds and preserved fractional and longer YAML intervals.
- [x] Group validation by section and simplify sensor shutdown. Verified
  field-specific errors, credential redaction, independent defaults and
  cleanup across all eight combinations of add-ons and fast polling.
- [x] Rename the installer flag to `defer_restart`. Simulated pending SPI
  changes deferred restart while UART-only changes allowed startup.
- [x] Tidy imports, names and docstrings. Documented kΩ on the LCD and in
  the journal and verified that MQTT retains Ω for all three gas channels.

**Verified locally.** All 231 tests passed on Windows. Pylint scored 9.52/10.
Discovery messages matched before and after the changes on connection and
reconnection in all 16 combinations of sensors, display controls and shutdown.
The broker, hardware and installer system commands were simulated.

### Future features

- **8 (long-term, after the core v2 release)** - Add optional noise monitoring using the Enviro+ I2S microphone via ALSA and standalone audio libraries. Evaluate calibration, frequency weighting and CPU overhead; expose noise levels on the LCD and in Home Assistant without storing or transmitting recordings.
