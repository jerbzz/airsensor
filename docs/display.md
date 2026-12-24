# LCD screens and Home Assistant controls

Each screen shows its position along the bottom. In Automatic mode,
approaching the sensor holds the screen and withdrawing advances it.
Selecting a specific screen holds it until you choose Automatic again.
The LCD shows HOLD in either case. Automatic rotation skips screens
without usable readings.

The standard rotation shows CO₂, Climate, particulate matter, gas resistance,
light and a summary. Climate uses the same primary temperature and humidity
source as MQTT, plus BME280 pressure. Gas readings use kΩ on the LCD and
remain in Ω over MQTT. Summary pairs temperature with humidity, pressure
with light and CO₂ with PM2.5. Missing values keep their positions.
The Summary header shows the running software version on the right.
HOLD appears to its left. Development builds omit the commit hash if space is tight.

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

Set `display.screens` in YAML to choose the rotation order. Omitting it uses
the first six entries below. Add `baro` anywhere for a separate pressure
reading, including alongside Climate.

Use `screens: []` to keep the LCD blank and the backlight off while sensing
and any enabled MQTT reporting continue. A bare `screens:`, a list with every
entry commented out and `screens: null` have the same effect. To restore
the default rotation, omit the entire `screens` setting.

| YAML key | Screen | Readings |
| --- | --- | --- |
| `co2` | CO₂ | SCD41 CO₂ in ppm, status and graph |
| `temp` | Climate | Temperature, relative humidity and pressure |
| `pm` | Particulates | PMS5003 PM1, PM2.5, PM10 and sample age |
| `gas` | Gas | Oxidising, reducing and ammonia channel resistances in kΩ |
| `light` | Light | Illuminance in lux and graph |
| `summary` | Summary | Temperature, humidity, pressure, light, CO₂ and PM2.5 |
| `baro` | Pressure (optional) | Atmospheric pressure in hPa |

**Upgrading an existing configuration.** Earlier versions could show Light
in the `baro` slot when `temp` was present and `light` was absent. That slot
now shows Pressure. Replace `baro` with `light` to keep Light in that position.
Airsensor leaves your YAML file unchanged.

With MQTT discovery and multiple configured screens, the device exposes
two configuration entities.

- [Display screen](https://www.home-assistant.io/integrations/select.mqtt/)
  lists **Automatic** followed by the configured screens in order, omitting
  disabled add-ons. Selecting a screen keeps readings live and ignores gestures.
  If readings disappear, the LCD shows the screen name and “No data” until
  they return. Choose **Automatic** to release the hold and start a full interval.
- [Screen interval](https://www.home-assistant.io/integrations/number.mqtt/)
  accepts whole seconds from 1 to 3600. Changing it during a hold takes
  effect when rotation resumes. Existing YAML intervals remain unchanged.

A service restart restores Automatic and the YAML interval. A broker outage
preserves current choices and local operation.

With MQTT discovery enabled, disabling the display or configuring fewer
than two screens tells Home Assistant to remove both controls. Airsensor
sends the [removal update](https://www.home-assistant.io/integrations/mqtt/)
on each connection, then retains the current device configuration. If
Home Assistant was offline during removal, restart Airsensor once Home
Assistant is connected to the broker. Re-enabling rotation restores both
controls with their original unique IDs.

The following topics are relative to the existing base topic. With discovery
off the same topics work manually. Only trusted publishers should have
permission to write command topics.

| Command (send without retain) | Retained feedback |
| --- | --- |
| `display/interval/set` | `display/interval` |
| `display/screen/set` | `display/screen` |

The client ignores retained replays on subscription and malformed values.
A broker may forward a newly published retained command live, so keep
command retention off. Empty and single-screen lists expose no controls.
