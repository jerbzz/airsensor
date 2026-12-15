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

**Verified locally.** The BME280, MICS6814 and LTR559 drivers each initialise independently and write into a fresh `EnviroData` sample per cycle. Completed readings survive a later failure. All 39 test methods and their subtests matched 2.2a. Simulating each missing driver in turn confirmed that the other two kept reporting across two cycles. Hardware verification is pending.

## Next steps

1. Confirm which revision is on the Pi. The last confirmed hardware test used the baseline. With approval, test the newer MQTT code during a broker outage and recovery. Check fresh timestamps, availability, discovery and uninterrupted LCD operation. The current `install.sh` downloads the tip of `v2`, even from a tagged checkout.
2. **Phase 2.2c-e - sensor failure isolation.** Add shared recovery handling and make logging, display and MQTT tolerate missing values. Rerun the suite and review the diff.
   - In **2.2c**, pass `sensor_factory` to `ManagedSensor` and call it without arguments at startup and on retry. Test both a plain driver class and a driver with settings supplied in advance, for example with `functools.partial`.
   - Test initialisation, reads, repeated failures and recovery. Use a fake monotonic clock to check the 60-second retry boundary and limit repeated logs.
   - Verify that retries neither block nor restart healthy drivers. Distinguish disabled, not ready and failed sensors.
3. **Phase 2.3** - Test display rotation independently of measurement timing with a fake clock. Review rendered image previews and check the LCD.
4. **Phase 2.4** - Test SCD41 pressure compensation units and missing or invalid BME280 pressure. Measure temperature bias on hardware before deciding whether to add a configurable BME280 offset.
5. **Phase 2.5** - Test PMS5003 sleep, warm-up, first fresh sample and recovery. Check that stale readings are never sent as fresh.
6. **Phase 2.6** - Test normal shutdown and exceptions. Verify resource cleanup and a non-zero exit status for systemd on fatal errors.

## Later phases

- **3** - Review package layout, shared readings and configuration handling across the application. Pass each component only the settings it needs. Test defaults, missing or invalid settings and compatibility with existing configurations.
- **4** - Evaluate MQTT device discovery, per-device identifiers and diagnostics. Check availability after reconnect and verify that migration preserves Home Assistant entities and history.
- **5** - Test fresh installs, repeat runs and upgrades on the Pi Zero 2 W. Check hardware detection, prompts, UART setup, pip cache permissions and preservation of settings and previous installs.
- **6** - Follow the documented install, upgrade and rollback steps using tagged versions. Verify cold boot and fresh readings before release.
- **7** - If Home Assistant display controls are added, test valid and invalid commands and continued local operation during broker outages.
