# Airsensor roadmap

A standalone Raspberry Pi Zero 2 W monitor with a Pimoroni Enviro+, optional SCD41 and PMS5003, and native Home Assistant MQTT discovery.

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

Home Assistant confirmed `v2-dev (ffc7843)` and all 13 entities after a fast-forward update of the [development checkout](README.md#optional-development-checkout-on-the-pi). The startup version appeared in the journal. MQTT publishes it on each connection as retained `<base_topic>/version` and Home Assistant `sw_version`.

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
  - **Pi checks pending.** At `600a183`, confirm that a repeat install with the hardware ready omits the reboot prompt. Enable the PMS5003 with `pms5003.serialport` omitted and confirm fresh frames via `/dev/serial0`. Verify the wizard with both optional sensors on a fresh card, then verify that an upgrade from a previous release preserves the saved YAML and keeps the previous release available.
## Phase 5.5 — Simplification and maintainability

**In progress.** Work through one stage at a time. The review baseline is `4d2e6ee`
with 137 local unit tests passing. Keep existing YAML, entity IDs, topics and
local operation during MQTT outages. Agree any change in behaviour separately.

For each stage, review the diff, add regression tests for changed behaviour and
run `python -m unittest discover -s tests -v`. Record unit tests, lint and Pi
checks separately, including anything still pending. Where a stage compares
designs, keeping the current approach is a valid outcome. Record why.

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
  Verify these starting limits on the Pi before release.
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
- [ ] After commit, check `git archive` stamps `airsensor/REVISION`. After push,
  return the Pi to installed mode before updating the old development checkout.
  Run the installer and verify startup, settings and revision in both modes
  before the full hardware checks in 5.5j.

### 5.5j — Verify the consolidated application

- [ ] Record the revision, full unit suite and lint results. Review outstanding
  Phase 5 Pi checks and list any remaining gaps before tagged release testing.
- [ ] On the Pi, check cold boot, LCD rotation and gestures during a slow PM
  read, sensor recovery, SCD41 settling, clean shutdown and service restart.
- [ ] Interrupt MQTT and confirm local operation. On reconnect, check all 13
  entities with both add-ons enabled, availability order and one publication
  per fresh PM frame at the broker. Record observations against the revision.

## Phase 6 and beyond

- **6** - Follow the documented install, upgrade and rollback steps using tagged versions. Verify cold boot and fresh readings before release.
- **6.5** - clean up documentation - "less is more"
- **7 — Display improvements**
  - Improve the appearance of the LCD screens.
  - Let Home Assistant enable or pause automatic screen rotation and set the interval between screens. Test valid and invalid commands and continued local operation during broker outages.
- **8 (long-term, after the core v2 release)** - Add optional noise monitoring using the Enviro+ I2S microphone via ALSA and standalone audio libraries. Evaluate calibration, frequency weighting and CPU overhead; expose noise levels on the LCD and in Home Assistant without storing or transmitting recordings.
