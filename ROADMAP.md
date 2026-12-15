# Airsensor roadmap

A standalone Raspberry Pi Zero 2 W monitor with a Pimoroni Enviro+, optional SCD41 and PMS5003, and native Home Assistant MQTT discovery.

## Verified baseline

- **Phase 1 complete.** Tag `v1.0.0` at `47b17e7` passed a cold boot on the Pi. All 13 Home Assistant entities reported. The installer preserves configuration in `/etc/airsensor/config.yaml`, builds a fresh virtual environment and runs systemd as `airsensor`.
- **Phase 2.1 and 2.1b complete in code.** Paho handles asynchronous reconnects. Discovery uses sensor definitions. Local tests matched the previous discovery payloads across all four hardware combinations.
- **GitHub Actions.** At `e1abbca`, both workflows ran on Node.js 24 without deprecation warnings. Pylint scored 8.84/10 against a 9.0 threshold. The README badges track `v2`. Weekly Dependabot checks for Actions will start when the configuration reaches `main`.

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

Home Assistant reported `v2-dev (5d2b00c)` and all 13 sensor entities from the Pi. The startup announcement now uses standard output so the journal can capture it at any log level. MQTT publishes the version on each connection as retained `<base_topic>/version` and Home Assistant `sw_version`.

## Next steps

1. Verify a fast-forward update of the [development checkout](README.md#optional-development-checkout-on-the-pi) on the Pi. Compare the journal announcement with Home Assistant. Check rollback and the GitHub archive stamp on the next full install.
2. Test cold boot, sensor recovery and a broker outage on the Pi. Check fresh Home Assistant readings, availability, discovery and uninterrupted LCD operation.
3. **Phase 2.3** - Test display rotation independently of measurement timing with a fake clock. Review rendered image previews and check the LCD.
4. **Phase 2.4** - Review `SCD41Sensor` and `BME280Sensor` in detail. Check startup, readiness, timing, altitude versus pressure units and missing or invalid pressure. Measure temperature bias before deciding whether to add a BME280 offset.
5. **Phase 2.4b** - Review `LTR559Sensor` and `MICS6814Sensor`. Evaluate reading the gas channels through `ads1015` while retaining dedicated chip drivers. Check heater control, invalid voltages, cleanup and recovery. Compare readings with the existing implementation on the Pi. Audit direct and indirect dependencies and compare clean installs before deciding whether to remove `enviroplus`.
6. **Phase 2.5** - Review `PMS5003Sensor` in detail. Check serial and GPIO ownership, timeouts, sleep, warm-up, first fresh sample and recovery. Verify that cached readings are never sent as fresh.
7. **Phase 2.6** - Test normal shutdown and exceptions. Verify resource cleanup and a non-zero exit status for systemd on fatal errors.

## Later phases

- **3** - Review package layout, shared readings and configuration handling across the application. Pass each component only the settings it needs. Test defaults, missing or invalid settings and compatibility with existing configurations.
- **4** - Evaluate MQTT device discovery, per-device identifiers and diagnostics. Check availability after reconnect and verify that migration preserves Home Assistant entities and history.
- **5** - Test fresh installs, repeat runs and upgrades on the Pi Zero 2 W. Check hardware detection, prompts, UART setup, pip cache permissions and preservation of settings and previous installs.
- **6** - Follow the documented install, upgrade and rollback steps using tagged versions. Verify cold boot and fresh readings before release.
- **7** - If Home Assistant display controls are added, test valid and invalid commands and continued local operation during broker outages.
