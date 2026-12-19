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

The Phase 5 installer declares the drivers directly so it can drop the
`enviroplus` bundle and its unused font, audio and time/solar libraries. Verify
the direct dependency set on a clean install and measure the heater's thermal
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
6. **Phase 2.4e** - Measure gas warm-up and restart repeatability before evaluating relative response. Local tests verify that the LTR559 releases its I2C handle. Check light and proximity recovery on the Pi and verify the direct driver dependencies on a clean install.
7. **Phase 2.6 — verified on the Pi at `798f230` (2026-12-19).** A normal service stop returned status 0 and left the gas heater GPIO low. With a controlled pause in a PMS5003 read, SIGTERM waited for the read to return before closing the sensors and turning off the LCD. systemd completed the stop in 17.4 seconds. A deliberate application exception in a temporary unit preserved the original traceback, exited with status 1, and triggered one automatic restart. Home Assistant received fresh measurements after that restart and again after the regular service was restored.

## Later phases

- **3** - Review package layout, shared readings and configuration handling across the application. The app and installer share a dictionary-based YAML loader. Local tests cover the shipped defaults, partial v2 files, invalid settings and application startup with mocked hardware. **Existing Pi installation verified on `e66e556` (2026-12-19).** After restart, the development checkout accepted the existing settings, connected to the MQTT broker and logged fresh Enviro+, SCD41 and PMS5003 readings. The LCD was visually confirmed working. The fresh SD-card install is planned for Phase 5.
- **4 — verified on the Pi at `87934d8` (2026-12-19).** Home Assistant registered all 13 entities from one retained device discovery message, with BME280 comparisons in Diagnostics. With `device.identifier: airsensor` and the base topic omitted, discovery and live readings used `airsensor/readings`. After an Airsensor service restart, fresh state preceded device availability at 17:28:06 GMT. PM returned at 17:28:46, and SCD41 temperature and humidity at 17:31:06. A separate Pi check with MQTT networking mocked verified board serial lookup and an explicit base topic override. All 114 unit tests and GitHub Actions lint passed. The new discovery format creates new Home Assistant entities.
- **5** - Test fresh installs, repeat runs and upgrades on the Pi Zero 2 W. Check hardware detection, prompts, UART setup, pip cache permissions and preservation of settings and previous installs.
  - Test a completely clean installation on the latest Raspberry Pi OS, starting from a freshly imaged SD card. Verify that the installer configures GPIO, SPI and UART correctly, installs all dependencies and starts Airsensor successfully after a cold boot, without manual workarounds.
  - The fresh card failed to start the LCD on kernel `6.18.65+rpt-rpi-v8`. `pinctrl` confirmed that standard SPI setup assigned GPIO9 to SPI0 MISO. The installer now appends `dtoverlay=spi0-2cs,no_miso` under `[all]` when needed and defers the Airsensor restart when GPIO9 needs a reboot. All 131 unit tests passed, including the overlay and repeat-run checks. Verify installer-driven setup and a repeat run on the Pi.
  - **Verified locally.** All 120 unit tests passed. Installer tests cover opt-in PMS5003 UART setup, pip with its cache disabled, settings migration and preservation, and keeping the previous release when a candidate fails. Still to verify on the Pi Zero 2 W are dependency installation, the LCD and sensors after cold boot, fresh PMS5003 frames, a repeat run and an upgrade.
  - **First-install wizard verified locally.** Both add-ons default to No. Explicit flags support unattended setup, and repeat runs and migrations preserve saved YAML. All 125 unit tests passed. Verify the prompts and UART setup on a fresh card.
  - **Prebuilt dependencies verified locally.** All 126 unit tests passed. Cross-platform resolution found wheels for Python 3.11 and 3.13 on both ARM64 and armhf, with SPI supplied by the OS and Pillow and NumPy also supplied by the OS on armhf. Verify the package installation and driver operation on a fresh Pi image.
  - The fresh Pi install resolved and installed the wheels, then failed when `pip check` reported unrelated OS packages visible through system site-packages. The installer now uses pip's resolver and the Airsensor import and settings preflight. All 132 unit tests passed, including a check that a failed preflight leaves the previous release in place. Retry on the Pi.
  - **Fresh Pi install and LCD verified.** The installer completed and the LCD displayed after reboot. Pip still reported unrelated OS packages during installation. The installer now exposes only the required OS Python packages and runs dependency checks inside the isolated environment. Verify the install output and repeat run on the Pi.
  - **Repeat install verified on `13f1dc2`.** The installer completed without the PyYAML or seaborn messages, and the LCD worked without a reboot. The completion message now requests a reboot only when SPI0 or the requested PMS5003 UART setup still needs one. All 136 unit tests passed.
- **6** - Follow the documented install, upgrade and rollback steps using tagged versions. Verify cold boot and fresh readings before release.
- **6.5** - clean up documentation - "less is more"
- **7 — Display improvements**
  - Improve the appearance of the LCD screens.
  - Let Home Assistant enable or pause automatic screen rotation and set the interval between screens. Test valid and invalid commands and continued local operation during broker outages.
- **8 (long-term, after the core v2 release)** - Add optional noise monitoring using the Enviro+ I2S microphone via ALSA and standalone audio libraries. Evaluate calibration, frequency weighting and CPU overhead; expose noise levels on the LCD and in Home Assistant without storing or transmitting recordings.
