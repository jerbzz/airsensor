# Airsensor roadmap

**Released [v2.3.0](https://github.com/jerbzz/airsensor/releases/tag/v2.3.0)**
at `4f32a52` — Display flexibility and improved reliability.
See the [development history](docs/v2-history.md) for earlier milestones.

## Current work

### v2.3.0 release and upgrade verification

- [x] Show the running version on Summary and complete Phase 7.5.
  GitHub Actions passed unit tests and Pylint on `94ce65e`.
- [x] Update the installer and document the change to `baro` for upgrades.
- [x] Check the local archive preview against all 50 tracked files. The
  v2.2.0 archive reported its tag and a simulated v2.3.0 stamp reported
  `v2.3.0`. All 235 tests passed locally with no skips. Pylint scored 9.56/10.
- [x] GitHub Actions passed unit tests and Pylint on the release preparation
  commit and again on the annotated `v2.3.0` tag.
- [x] Verified the public installer and all 50 files in the GitHub archive.
  The extracted application reported `v2.3.0` without a Git checkout.
  All 235 tests passed from the archive with no skips.
- [x] Published v2.3.0 and confirmed GitHub marked it as Latest.
- [x] On 28 December 2026, upgraded the test Pi from v2.2.0 using the public
  installer. No systemd override was active. The configuration matched its
  backup byte for byte. No reboot was needed. The service ran with zero
  automatic restarts.
- [x] All six screens rotated in order. Summary showed `v2.3.0`. Readings
  refreshed and brightness and rendering were normal. Proximity
  HOLD paused rotation and withdrawing a hand advanced the screen.
- [x] Home Assistant reported `v2.3.0` and all 16 entities were available.
  After the service went offline, CO₂ and display controls returned in
  15 seconds, particle readings in 55 seconds and primary temperature and
  humidity in 3 minutes 15 seconds. Rotation was Automatic at 10 seconds.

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
  The Pi reported the test table absent, PID 1858 active and zero restarts.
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
- [x] On the Pi, proximity gestures and live refresh worked during normal
  sampling. See the four-screen trial in 7.5D.
- [ ] Verify responsiveness during deliberately overlapping slow sensor
  reads on the Pi. So far this case has only been simulated.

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
the shutdown message and a final black frame. See 7.5D and 7.5E for the
physical LCD checks. Backlight failures were simulated.

#### 7.5C — MQTT reliability

- [x] Handle expected MQTT client setup failures through `MQTTSetupError`.
  Simulated failures left local sensing and LCD refresh running without
  logging private error details. Unexpected programming errors still propagate.
- [x] Check queueing results for availability, version, discovery, display
  feedback and subscriptions. Use named session states to retry incomplete
  setup at the next report or reconnect before announcing online status.
  Verified local screen selection survives failed feedback and reconnect.
- [x] Repeat the Phase 7 broker interruption on the Pi at `1c7677e`.
  On 23 December 2026 (GMT), Home Assistant recorded all 16 entities
  unavailable at 22:36:26. At 22:39:36, ten environmental sensors, both
  display controls and the shutdown button returned. Light and the five-second
  interval survived. All three PM entities remained unavailable at that point.
  At 22:42:36, PM1, PM2.5 and PM10 returned together at 0, 0 and 1 µg/m³.
  PM2.5 had been 1 µg/m³ before the outage.
  The Pi logged a failed publish during disconnection at 22:35:16 and
  seven failed reconnect attempts through 22:37:23. After recovery the
  temporary firewall table was gone and PID 2240 was active with zero
  restarts. At 19 min 33 s uptime, the process used 47.9 MiB RSS and
  eight threads, with 4.7% average CPU use.
- [ ] Verify the order of readings and online announcements from an MQTT
  message trace. Home Assistant history records the resulting entity states.

**Overnight Pi trial at `1c7677e`, 23–24 December 2026 (GMT).** From
22:42:37 to 07:54:00, Home Assistant recorded no unknown or unavailable
states across all 16 entities. At least one environmental reading changed
in each of 1,654 expected 20-second intervals. The selector returned to
Automatic at 22:47:14 and the interval stayed at five seconds. Unchanged
values can be absent from history, so individual PM frames remain unverified.
At 9 h 31 min 06 s uptime, PID 2240 remained active with zero restarts
and eight threads. RSS rose by 56 KiB (49,076 to 49,132 KiB), virtual
memory stayed at 739,964 KiB and lifetime average CPU use rose from
4.7% to 5.3%. The service journal had no entries since 22:42:37.

**Verified locally.** All 217 tests passed on Windows, including seven new
tests with a simulated MQTT client. Pylint scored 9.50/10.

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
DejaVu Sans Bold.

**Four-screen Pi trial at `1c7677e`.** The LCD rotated through Summary,
Climate (`temp`), Pressure and Light in order. Climate included pressure.
Proximity held the screen with live updates and withdrawal advanced it.
Home Assistant updated the selector to Automatic and those four screens.
Selecting Pressure ignored gestures. Returning to Automatic allowed a full
five seconds before advancing. Before the broker interruption, the user
confirmed Light and five seconds on the retained MQTT state topics.

**7.5D follow-up — Empty screen lists**

On the Pi trial at `1c7677e`, a bare `screens:` failed validation before
MQTT could start. The user confirmed that publishing resumed with `screens: []`.

- [x] Treat a bare `display.screens` key, a list with every entry commented
  out and explicit `null` like `screens: []`. Keep the default rotation when
  the key is omitted. Continue rejecting strings, numbers and unknown names.
- [x] Add regression tests for these YAML cases. Document the distinction in
  the display guide and example configuration, recommending `screens: []`.
- [x] On the Pi at `fcb91c9`, a bare `screens:` started with zero automatic
  restarts. The LCD stayed blank, the backlight stayed off and gestures had
  no effect. Home Assistant received fresh sensor readings.
- [x] On the same build, `screens: []` matched the bare key. Physical checks
  passed and Home Assistant kept the same 13 sensors and shutdown button.
  Both display controls disappeared and fresh MQTT readings continued.
- [x] Omitting the display section after `screens: []` restored all six
  screens on the Pi. Home Assistant showed the original 16 entity IDs
  without duplicates. Both controls returned at 16:30:22 GMT on 24 December.
  The selector listed Automatic followed by the six screens in order.
  The interval changed from 10 to 2 seconds and back to 10.
  All 16 entities were available when SCD41 temperature and humidity
  returned at 16:33:22 GMT.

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

**Pi trial at `1c7677e` with `screens: []` (7.5B and 7.5E).** The LCD
stayed blank with the backlight off, including during proximity gestures.
Home Assistant continued receiving environmental and light updates, CO₂
remained available and particle readings continued across sleep/wake cycles.

**Single-screen trial at `1c7677e` with `screens: [summary]`.** Summary
stayed lit and refreshed without HOLD or any response to proximity gestures.
Home Assistant readings continued updating. The service was active with zero
automatic restarts and no journal entries in the three-minute check.
Discovery again contained 13 sensors and the shutdown button. Home Assistant
still offered the full screen list. In both trials, changing the interval
produced no new MQTT state response from the Pi.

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
- [x] Establish the four-screen baseline on the Pi at `fcb91c9`. Rotation,
  proximity and refresh passed with zero restarts. Home Assistant retained
  all 16 entity IDs and showed Automatic, Summary, Climate, Pressure and
  Light in order, with a ten-second interval.
- [x] Switching from four screens to a bare `screens:` removed only the
  selector and interval control. Home Assistant kept all 13 sensor entity
  IDs and the shutdown button.
- [x] With Summary alone on `fcb91c9`, physical checks passed and Home
  Assistant kept the same 14 entity IDs. Both controls remained absent.
- [x] Omitting the display section on `fcb91c9` restored the six default
  screens. Home Assistant showed the original 16 entity IDs with no duplicates,
  Automatic followed by the six screens in order and a ten-second interval.
- [x] After reducing six screens to five on `fcb91c9`, Home Assistant kept
  all 16 entity IDs. Only Gas disappeared from the selector. All three gas
  measurements updated at 16:23:11 and again at 16:23:31 GMT on 24 December.

**Verified locally.** All 227 tests passed on Windows. Pylint scored 9.51/10.

**Graceful service stop on the Pi at `1c7677e`, 24 December 2026 (GMT).**
`systemctl stop airsensor` took 1.054 s. Systemd reported success, exit
status 0 and an inactive service at 07:57:56. The journal showed no cleanup
errors or MQTT acknowledgement warnings. Home Assistant recorded all 16
entities becoming unavailable between 07:57:56.402 and 07:57:56.409.
This tested SIGTERM while the Pi remained powered on.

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

- [x] 7.5G.1 — Group the 50 application tests into six classes. Each class
  passed independently. Against `7b19a0e`, only the 50 planned test IDs
  changed. All 235 test method syntax trees matched and all six application
  helpers kept their original bodies. All 235 tests passed with no skips.
  Pylint scored 9.53/10 with one fewer warning about class size.
- [x] 7.5G.2 — Group the 38 MQTT tests by discovery, session and measurement.
  All three classes passed independently (14, 13 and 11 tests). The 38 tests
  and four helpers retained their original bodies. All 235 tests passed
  without skips and matched the planned IDs. Pylint scored 9.54/10.
- [x] 7.5G.3 — Check the text drawn for each frame using real renderers and
  a simulated LCD. All 40 display tests passed independently and all 235
  suite tests passed with the same IDs as 7.5G.2. Five simulated rendering
  and selection faults triggered the expected failures. Pylint scored 9.56/10.
- [x] 7.5G.4 — Update the [Windows fallback](AGENTS.md#windows-powershell-fallback-for-codex)
  for the local test dependencies, Git Bash and bundled Node.js. In a fresh
  PowerShell session without a profile, all 235 tests passed with no skips,
  including both Bash installer tests and the Node.js Polkit check.
- [x] 7.5G.5 — Compare the final inventory at `866fe3e` with `7b19a0e`.
  All 235 tests passed without skips, and all ten modules passed independently.
  The 88 planned class moves accounted for every ID change. Only the 16
  reviewed display tests changed their bodies. Both runs executed 211
  subtests with matching counts per method. Pylint rose from 9.53 to 9.56/10.
  Production code remained unchanged.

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
