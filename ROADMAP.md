# Airsensor roadmap

A standalone Raspberry Pi Zero 2 W monitor with a Pimoroni Enviro+, optional SCD41 and PMS5003, and native Home Assistant MQTT discovery.

## Verified baseline

- **Phase 1 complete.** Tag `v1.0.0` at `47b17e7` passed a cold boot on the Pi. All 13 Home Assistant entities reported. The installer preserves configuration in `/etc/airsensor/config.yaml`, builds a fresh virtual environment and runs systemd as `airsensor`.
- **Phase 2.1 and 2.1b complete in code.** Paho handles asynchronous reconnects. Discovery uses sensor definitions. Local tests matched the previous discovery payloads across all four hardware combinations.
- **Testing brought forward from Phase 3.** At `95a7d28`, 12 MQTT unit tests passed on GitHub Actions. Pylint scored 8.58/10 against a 9.0 threshold. These tests mock the MQTT client. Separate local TCP tests exercised Paho reconnects.

## Next steps

1. Confirm which revision is on the Pi. The last confirmed hardware test used the baseline. With approval, test the newer MQTT code during a broker outage and recovery. Check fresh timestamps, availability, discovery and uninterrupted LCD operation. The current `install.sh` downloads the tip of `v2`, even from a tagged checkout.
2. **Phase 2.2 — sensor failure isolation.** Start with tests for a missing or failing sensor. Keep healthy readings and display screens working, handle missing values in logging and recover when readings resume.
3. **Phase 2.3** — Schedule display rotation independently of measurements using monotonic time.
4. **Phase 2.4** — Check SCD41 compensation units, use validated BME280 pressure and investigate temperature bias.
5. **Phase 2.5** — Test PMS5003 sleep, warm-up and recovery. Distinguish stale readings from fresh samples.
6. **Phase 2.6** — Ensure clean shutdown and propagate fatal errors to systemd.

## Later phases

- **3** — Review package layout, configuration validation and shared readings. Extend the test suite as responsibilities move.
- **4** — Evaluate MQTT device discovery, per-device identifiers and diagnostics. Plan migration without losing Home Assistant history.
- **5** — Simplify setup with hardware detection and prompts. Address UART configuration, pip cache warnings and retention of previous installs.
- **6** — Verify installation and upgrade instructions, document rollback and prepare a tested release.
- **7** — Consider optional Home Assistant display controls.
