# Phase 7 display trial

Each screen shows its position along the bottom. HOLD means a hand is near.
PAUSE means automatic rotation is off. Withdrawal still advances one screen.
A screen with no usable readings is skipped unless held by proximity.

The standard rotation shows CO₂, Climate, particulate matter, gas resistance,
light and a summary. Climate uses the same primary temperature and humidity
source as MQTT, plus BME280 pressure. Gas readings use kΩ on the LCD and
remain in Ω over MQTT. Summary pairs temperature with humidity, pressure
with light and CO₂ with PM2.5. Missing values keep their positions.

## Colours and trends

The CO₂ reading and its caption share a colour. Below 800 ppm is green.
Moderate (800–999) and poor (1000–1499) use amber with different captions.
At 1500 ppm the display changes to red. Each particulate column changes
independently. PM1 and PM2.5 turn amber at 12 and red at 35 µg/m³.
PM10 turns amber at 50 and red at 80 µg/m³. These are provisional visual
cues for individual readings. They do not measure exposure or implement an
air quality index. The PM1 bands reuse the PM2.5 convention.

Grey arrows compare the average of the newest third of samples with the
oldest third. A horizontal arrow means little change, a diagonal arrow
means a change of at least the amount below and a vertical arrow means
at least three times that change. The summary has no arrows.

| Reading | History | Minimum change |
| --- | ---: | ---: |
| CO₂ | 5 min | 30 ppm |
| Light | 1 min | Larger of 2 lx or 10% |
| Temperature | 15 min | 0.2 °C |
| Humidity | 15 min | 1 percentage point |
| Pressure | 3 h | 0.5 hPa |
| Gas resistance | 15 min | Larger of 1 Ω or 3% |
| Particulates | 20 min | 2 µg/m³ |

Arrows need three samples spanning at least half the window. The CO₂ and
light graphs start after two samples and scale vertically to the data.
Only the most recent 61 points per reading are kept, in memory. Missing
readings clear their own histories. Cached frames do not add samples.
Restarting the application clears all history.

## Screen settings

For existing lists containing both `temp` and `baro`, Climate (`temp`) now
includes pressure and the old `baro` slot shows light. A custom list without
`temp` keeps `baro` as pressure alone. To specify both separately, include
`light` and `baro` explicitly. No settings file is rewritten.

With MQTT discovery and multiple configured screens, the existing device
gains three configuration entities. [Automatic rotation](https://www.home-assistant.io/integrations/switch.mqtt/)
accepts ON or OFF. [Screen interval](https://www.home-assistant.io/integrations/number.mqtt/)
accepts whole seconds from 1 to 3600. A change starts a full interval.
Existing YAML intervals remain unchanged, including fractional values.
A service restart restores automatic rotation and the YAML interval.
A broker outage preserves the current choices and local operation.

[Display screen](https://www.home-assistant.io/integrations/select.mqtt/)
shows the selected mode. Pick a named screen to turn automatic rotation
off and hold that screen. HOLD stays on the LCD and hand gestures cannot
advance it. If its readings disappear, the LCD shows the screen name and
“No data” until they return. The options follow the configured order and
omit disabled add-ons.

Choose **Automatic** or turn the rotation switch on to release the hold and
start a full interval. Choose **Paused** to release the hold while keeping
timed rotation off and allowing gestures. Switching rotation off during
automatic rotation also selects **Paused**.

The following topics are relative to the existing base topic. With discovery
off the same topics work manually. Only trusted publishers should have
permission to write command topics.

| Command (send without retain) | Retained feedback |
| --- | --- |
| `display/rotation/set` | `display/rotation` |
| `display/interval/set` | `display/interval` |
| `display/screen/set` | `display/screen` |

The client ignores retained replays on subscription and malformed values.
A broker may forward a newly published retained command live, so keep
command retention off. Empty and single-screen lists expose no controls.

## Trial on an installed v2.0.0 Pi

Use the local preview archive, not the release installer. This restarts the
service, so record the time and exclude settling from calibration. The trial
uses a separate working directory and a temporary systemd drop-in under
`/run`. The installed package, virtual environment and YAML stay in place.
The preview reports version `unknown` because it has no commit stamp.

Copy `airsensor-display.tar.gz` into your home directory on the Pi.
Run the following as the normal Pi user. The checks stop if the service
already has a different working directory or the trial paths exist.

```bash
(
  set -eu
  trial=/opt/airsensor-display-trial
  drop=/run/systemd/system/airsensor.service.d/90-display-trial.conf
  test "$(systemctl show airsensor -p WorkingDirectory --value)" = /opt/airsensor-v2/current
  test ! -e "$drop"
  sudo mkdir -m 0755 "$trial"
  sudo tar --no-same-owner -xzf "$HOME/airsensor-display.tar.gz" -C "$trial"
  cmp "$trial/requirements.txt" /opt/airsensor-v2/current/requirements.txt
  sudo -u airsensor sh -c 'cd /opt/airsensor-display-trial && /opt/airsensor-v2/current/venv/bin/python -m airsensor --help'
  sudo install -Dm644 "$trial/display-trial.conf" "$drop"
  sudo systemctl daemon-reload
  sudo systemctl restart airsensor
  systemctl show airsensor -p WorkingDirectory -p ActiveState -p NRestarts
)
```

Check LCD alignment and all original entities after settling. Set a five-second
interval, pause for at least ten seconds, check live readings and advance by
hand. Select Climate, verify HOLD and check that withdrawal leaves it visible.
Resume and time a full interval. Verify all three controls reflect state.
Check the journal for subscription or discovery problems. Broker access rules
may need to allow all three subscriptions.

## Return to the release

Rebooting removes the runtime override. To revert without rebooting, remove
only the trial drop-in, then restart and verify the working directory.

```bash
sudo rm -- /run/systemd/system/airsensor.service.d/90-display-trial.conf &&
sudo systemctl daemon-reload &&
sudo systemctl restart airsensor &&
systemctl show airsensor -p WorkingDirectory -p ActiveState -p NRestarts
```

The trial directory remains unused. The release will publish its original
discovery payload again. Confirm the original entities and release version.
