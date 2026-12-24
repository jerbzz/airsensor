# Airsensor roadmap

**Tagged** [v2.1.0](https://github.com/jerbzz/airsensor/tree/v2.1.0) at
`c1a51cb` on 23 December 2026. Verified the public installer, archive
contents and version stamp. GitHub Actions passed unit tests and Pylint.
The user confirmed publication and the return to v2.1.0 after the shutdown trial.
See the [development history](docs/v2-history.md) for earlier milestones.

## Current work

### Safe shutdown

- [x] Implement MQTT shutdown by default with a YAML opt-out, restricted power-off permission and
  the LCD shutdown message with simulated tests.
- [x] Verified all 16 entities in Home Assistant on `fd4da5b`. Power-off
  required authentication with SSH connected and succeeded after logout.
- [x] On 23 December 2026 the user verified the `8275924` trial with SSH
  connected. The LCD showed “Shutting down…” and switched off. SSH disconnected,
  the Pi powered off and the next boot restored v2.1.0 without repeating shutdown.
- [ ] Verify that the broker rejects unauthorised publishers on the shutdown topic.

### Calibration and reliability

- [x] Review [initial Home Assistant observations](docs/calibration.md).
- [ ] Check the installed SCD41 and BME280 offsets and compare both sensors
  with co-located references across stable periods. Check humidity separately.
- [ ] Compare gas warm-up after cold boots and service restarts, heater effects
  on temperature and drift under comparable conditions. Keep raw resistances.
  Evaluate [relative response](docs/v2-history.md#phase-24e2---relative-gas-response-proposed)
  only after establishing repeatable baselines.
- [ ] Track delays, missing readings and recovery times in normal use. Compare
  Pi journal events with Home Assistant and broker interruptions.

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
- [x] MQTT resilience on the [display trial](docs/display.md) at `99fa828`,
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

#### 7.5G — Test organisation and development instructions

- [ ] Group application and MQTT tests by responsibility. Prefer visible
  display behaviour over private renderer calls where practical. Compare
  discovered tests before and after regrouping and run each group independently.
- [ ] Update the Windows fallback for the local dependencies in
  `build/check-deps` and `build/test-deps` and Git Bash. Run it from a fresh
  PowerShell session and confirm both shell installer tests execute.

### Phase 8 — Optional noise monitoring

- [x] Complete the [research and design](docs/noise-design.md) for local
  level measurement without saving or transmitting recordings.
- [ ] Future work, pending approval. Verify wiring, prototype capture,
  measure Pi overhead and validate calibration before adding LCD and MQTT outputs.

### Deferred Pi failure tests

Revisit these tests after reviewing the calibration and reliability data.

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

### Conditional checks

- [ ] Verify the development override on a Pi when using a checkout again.
