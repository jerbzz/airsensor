# Enviro+ Airsensor

[![Unit tests](https://github.com/jerbzz/airsensor/actions/workflows/tests.yml/badge.svg?branch=v2)](https://github.com/jerbzz/airsensor/actions/workflows/tests.yml?query=branch%3Av2)
[![Pylint](https://github.com/jerbzz/airsensor/actions/workflows/pylint.yml/badge.svg?branch=v2)](https://github.com/jerbzz/airsensor/actions/workflows/pylint.yml?query=branch%3Av2)

A system to collect data from the Pimoroni Enviro+ and deliver it to HomeAssistant.

## Features

✅ **Home Assistant integration** - MQTT with auto-discovery, zero HA configuration required  
✅ **LCD display** - Cycling screens showing all sensor data  
✅ **Easy installation** - Installs with one command, including to run automatically at startup  
✅ **Easy configuration** - Single YAML config file, human-readable with sane defaults  
✅ **Supports Enviro+ sensor suite** - Temperature, humidity, pressure, light level, pollutant gases  
✅ **Particulate matter monitoring (optional)** - Support for PMS5003  
✅ **True CO2 monitoring (optional)** - Support for SCD41 photoacoustic sensor (400-5000 ppm)  

## Hardware Requirements

**Minimum (Basic Setup):**
- Raspberry Pi Zero 2 W (or any Raspberry Pi)
- [Pimoroni Enviro+ HAT](https://shop.pimoroni.com/products/enviro?variant=31155658457171)
- microSD card (8GB+)
- Power supply

**Optional Add-ons:**
- [PMS5003 Particulate Matter sensor](https://shop.pimoroni.com/products/pms5003-particulate-matter-sensor-with-cable?variant=29075640352851) dedicated connector available on Enviro+)
- [Pimoroni SCD41 CO2 Sensor Breakout](https://shop.pimoroni.com/products/scd41-co2-sensor-breakout?variant=39652270833747) requires soldering or another method of connection to Enviro+ GPIO headers)

## Quick Start

### 1. Hardware Setup

1. Attach Enviro+ HAT to Raspberry Pi GPIO header
2. Optionally connect the SCD41 via I²C and the PMS5003 to its Enviro+ socket.
3. Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/) to download and install Raspberry Pi OS Lite 64-bit on the micro-SD card.
4. Power on the Pi
5. Connect to the Pi over SSH, or using Raspberry Pi Connect

### 2. Install or update Airsensor

Run as your usual Pi user. Before upgrading v2, [record the current release path](#manual-rollback).
Use the installer from the [v2 tag](https://github.com/jerbzz/airsensor/tags) you want.
The example uses the planned first release candidate and will work once that tag is published.
Review [install.sh](install.sh) and [install.py](install.py) for your chosen version first.

```bash
curl -fsSL https://raw.githubusercontent.com/jerbzz/airsensor/refs/tags/v2.0.0-rc.1/install.sh -o airsensor-install.sh &&
bash airsensor-install.sh
```

This downloads the selected release and enables I²C and SPI. It configures
SPI0 with `no_miso` so the Enviro+ LCD can use GPIO9. If that overlay was just
added or GPIO9 is still assigned to SPI0 MISO, the installer enables Airsensor
to start on the next boot. It asks you to reboot when the SPI0 overlay or
PMS5003 UART setup still needs to take effect. Otherwise Airsensor restarts
during installation.
If the installer flags an existing SPI0 overlay, review that entry before retrying.

The installer uses Raspberry Pi OS's prebuilt SPI package and requires wheels
for Python packages installed by pip. On 32-bit images it also uses the OS
builds of Pillow and NumPy, and uses Raspberry Pi OS's piwheels configuration
for other 32-bit wheels. Only the required OS packages are exposed to the
Airsensor virtual environment.

On a fresh install the installer asks whether to enable a PMS5003 and an SCD41.
Press Enter to answer No to either question. Choosing the PMS5003 enables the
GPIO UART and disables the serial login console, so run that setup over SSH
or from a local terminal.

### 3. Check settings

The installer keeps `/etc/airsensor/config.yaml` on repeat runs. It copies
`/opt/airsensor/config/config.yaml` when migrating a legacy install. For a fresh
configuration it records any selected sensors, or uses the
[minimal default file](config/config.yaml.default) when neither is selected.
The built-in defaults run the Enviro+ sensors and LCD with MQTT off. See the
[full example](config/config.yaml.example) for every setting and its default value.

```bash
sudoedit /etc/airsensor/config.yaml
sudo systemctl restart airsensor
sudo journalctl -u airsensor -f
```

Set `mqtt.enabled`, `scd41.enabled` and `pms5003.enabled` as needed.
Home Assistant requires an MQTT broker and its MQTT integration.

## Configuration

### Adding a PMS5003 later

You can use the Enviro+ socket without reinstalling Airsensor.

1. Power down the Pi, connect the PMS5003 and start the Pi again.
2. Over SSH or from a local terminal, run `sudo raspi-config` and select
   **Interface Options → Serial Port**. Answer **No** to serial login and
   **Yes** to enabling the serial port hardware. Finish and reboot.
3. Run `sudoedit /etc/airsensor/config.yaml`. Set `enabled: true` in the
   existing `pms5003` section or add the section below. Omit `serialport`
   to use the default `/dev/serial0`.

   ```yaml
   pms5003:
     enabled: true
   ```

4. Run `sudo systemctl restart airsensor` and check for fresh PM readings after warm-up.

### SCD41 Settings

```yaml
scd41:
  enabled: true
  altitude: 0  # Whole metres above sea level, from 0 to 3000
  temperature_offset: 6.5  # Native sensor offset in °C
```

The SCD41 uses live BME280 pressure when available, overriding altitude-based compensation.
If the pressure becomes unavailable, the SCD41 continues using the last valid compensation.

After starting or restarting the SCD41, CO2 is reported as soon as a measurement is ready.
Its temperature and humidity remain unavailable for the first 180 seconds, while BME280
readings continue normally. The last SCD41 reading expires after 12 seconds, allowing
one missed five-second cycle and two seconds for polling delays. After 20 seconds
without a new sample, the driver is reopened following the normal
60-second retry delay.

At startup, the INFO log reports whether automatic CO2 self-calibration (ASC) is enabled.
The journal also includes BME280 temperature and humidity for comparison. For manually configured MQTT sensors,
the SCD41 temperature and humidity availability topics are now respectively
`<base_topic>/scd41/temperature/availability` and `<base_topic>/scd41/humidity/availability`.
CO2 availability and all measurement topics are unchanged; MQTT discovery updates automatically.

### Display Settings

```yaml
display:
  enabled: true
  brightness: 1.0  # 0.0 to 1.0
  screens:
    - co2      # Large CO2 display
    - temp   # Temperature & humidity
    - pm     # Particulate matter
    - summary       # All-in-one
```

### MQTT / Home Assistant

```yaml
mqtt:
  enabled: true
  broker: homeassistant.local  # MQTT broker address
  discovery: true  # Auto-discovery in Home Assistant
  device:
    name: Air Quality Sensor
```

Home Assistant receives one retained discovery message at
`<discovery_prefix>/device/<identifier>/config`. With `device.identifier`
omitted or empty, Airsensor uses the Raspberry Pi board serial. For example,
the light sensor could have the unique ID `airsensor_0123456789abcdef-lux`.
Set an explicit identifier to keep the same identity when replacing the Pi.
Use ASCII letters, digits, underscores or hyphens.

With `base_topic` omitted or empty, Airsensor uses `<identifier>/readings`,
for example `airsensor_0123456789abcdef/readings`. An explicit `base_topic`
is used as written. To keep using the previous default, set it explicitly
to `airsensor/readings`. Use distinct topics if you configure multiple monitors.

If the serial is unavailable and no identifier is set, automatic discovery
is disabled. An explicit base topic still lets Airsensor publish MQTT readings.
Without one, Airsensor logs a warning and the local sensors and display keep running.

This discovery format gives existing installations new Home Assistant entities
with separate history. The broker can still hold the old discovery messages.

**Software version**

At startup Airsensor prints its version to standard output so it appears in
the systemd journal even at the default `WARNING` level. On each MQTT connection it publishes
the same value to `<base_topic>/version` (retained) and includes it in Home
Assistant device information when discovery is enabled. Check availability
alongside the version because retained messages survive a disconnect.

An exact release tag appears as `v2.0.0`. Otherwise the version includes the
commit, for example `v2-dev (4424e91)`. Tracked local changes add `-dirty`.
Git stamps `airsensor/REVISION` when creating the source archive. If the revision
cannot be determined, Airsensor reports `unknown` and continues running.

**Temperature and humidity**

With the SCD41 enabled, Home Assistant shows its temperature and humidity as
the primary readings and the onboard BME280 readings under Diagnostics.
With the SCD41 disabled, the BME280 supplies the primary readings.

**Missing readings and reconnections**

If an onboard measurement is missing or invalid, Airsensor sends the text
`None` on its state topic at each affected report. Home Assistant shows
`unknown` until a valid reading arrives. Other measurements continue normally.

Each time MQTT connects, PM entities stay unavailable until Airsensor reports
a frame acquired during that connection. If the PMS5003 is asleep, this can
take several minutes. The LCD keeps showing the last frame and its age, and
local measurement logging continues independently of MQTT.

**MQTT Broker Setup:**

The `broker` address is your **MQTT broker**, which could be:

1. **Home Assistant Mosquitto addon**: Use Home Assistant's IP/hostname
   - `homeassistant.local` (if mDNS works)
   - `192.168.1.100` (Home Assistant IP address)

2. **Separate MQTT broker**: Use that broker's IP/hostname
   - `mqtt.local`
   - `192.168.1.50`

3. **External MQTT service**: Use the service hostname
   - `test.mosquitto.org` (public test broker)

**Authentication:**
- If your MQTT broker requires credentials, add them:
  ```yaml
  mqtt:
    username: mqtt_user
    password: mqtt_password
  ```
- Home Assistant Mosquitto addon users: Create a user in Home Assistant for MQTT access

## Display Screens

The LCD refreshes once a second. Airsensor reads the onboard sensors and checks for new SCD41 measurements each second. With gestures enabled, the LTR559 also supplies light and proximity about every 100 ms. MQTT, measurement logs and PMS5003 checks use `general.update_interval` (default 20 seconds). The PM sensor keeps its own sleep and warm-up times.

The LCD advances every `display.cycle_time` seconds (default 10). With multiple screens configured, hold a hand over the LTR559 to keep the current screen visible. Move your hand away to advance one screen and restart the timer.

The LCD skips screens without usable readings:

1. **CO2 Main** - Large CO2 reading with color-coded status
2. **Temperature** - Temp/humidity from both SCD41 and Enviro+
3. **Particulate Matter** - PM1, PM2.5, PM10 levels
4. **Gas Sensors** - Oxidising, reducing, NH3
5. **Weather** - Pressure and light level
6. **Summary** - All key metrics at once

### Interpreting the gas sensors

The MiCS-6814 measures three gas-sensitive resistances in ohms, not concentrations.
Oxidising gases such as nitrogen dioxide generally increase the oxidising channel's
resistance; reducing gases such as carbon monoxide and alcohol vapour generally
decrease the reducing channel's resistance. The ammonia-sensitive channel also
responds to other gases, usually with a decrease in resistance.

Use the readings to compare changes over time, not to identify individual gases or
judge whether the air is safe. Temperature, humidity, heater warm-up, sensor ageing
and mixtures of gases can all affect the readings. This is not a replacement for a
certified carbon monoxide alarm or a calibrated gas monitor.

See the [MiCS-6814 datasheet](https://www.sgxsensortech.com/content/uploads/2015/02/1143_Datasheet-MiCS-6814-rev-8.pdf)
for the sensitivity curves and test conditions.

## Home Assistant Integration

The monitor automatically creates entities in Home Assistant via MQTT discovery:

- `sensor.co2` - CO2 level (ppm)
- `sensor.temperature_scd41` - Temperature from SCD41
- `sensor.humidity_scd41` - Humidity from SCD41
- `sensor.temperature_enviro` - Temperature from Enviro+
- `sensor.pm25` - PM2.5 particulate matter
- `sensor.pressure` - Atmospheric pressure
- And more...

### Example Home Assistant Card

```yaml
type: entities
title: CO2 Monitor
entities:
  - entity: sensor.co2
  - entity: sensor.temperature_scd41
  - entity: sensor.humidity_scd41
  - entity: sensor.pm25
  - entity: sensor.pressure
```

## CO2 Levels Guide

| CO2 (ppm) | Status | Color | Action |
|-----------|--------|-------|--------|
| < 800 | Good | Green | Normal ventilation |
| 800-1000 | Moderate | Yellow | Consider ventilation |
| 1000-1500 | Poor | Orange | Increase ventilation |
| > 1500 | Unhealthy | Red | Immediate ventilation needed |

## Troubleshooting

### Sensors Not Detected

```bash
# Install the optional diagnostic tools and check I2C devices
sudo apt-get install --no-install-recommends i2c-tools
i2cdetect -y 1

# Should show:
# 0x62 - SCD41
# 0x76 or 0x77 - BME280
# 0x23 - LTR559
```

### High Temperature Readings

The defaults come from measurements on real hardware. `scd41.temperature_offset`
(6.5 °C) sets the sensor's native offset at startup. `bme280.temperature_offset`
(9.7 °C) is subtracted from the BME280 temperature in software. When upgrading,
review any existing `scd41.temperature_offset` because it now sets the native offset.

### MQTT Not Connecting

1. **Check MQTT broker is running**
   - If using Home Assistant Mosquitto addon:
     - Go to Settings → Add-ons → Mosquitto broker
     - Verify it's started
   
2. **Verify broker address**
   ```bash
   ping homeassistant.local
   # Or
   ping 192.168.1.100
   ```

3. **Check MQTT authentication**
   - If Mosquitto addon requires auth, create user in HA:
     - Settings → People → Users → Add user
     - Or use Home Assistant user credentials
   
4. **Test MQTT connection**
   ```bash
   # Install mosquitto-clients
   sudo apt-get install mosquitto-clients
   
   # Test publish (no auth)
   mosquitto_pub -h 192.168.1.100 -t test -m "hello"
   
   # Test publish (with auth)
   mosquitto_pub -h 192.168.1.100 -u username -P password -t test -m "hello"
   ```

5. **Check logs**
   ```bash
   sudo journalctl -u airsensor -f
   # Look for "Connected to MQTT broker" or error messages
   ```

6. **Common broker addresses:**
   - `homeassistant.local` - If mDNS/Avahi works
   - `192.168.1.X` - Home Assistant IP
   - `localhost` - If running on same machine (rare)
   - `core-mosquitto` - Docker internal (won't work from Pi)

### Display Not Working

1. Check SPI is enabled: `sudo raspi-config`
2. Verify connections
3. Check logs for errors

## Maintenance

Rerun the installation command to update. Each run builds a fresh virtual
environment under `/opt/airsensor-v2`. Previous releases remain on disk.
The installer checks imports and settings before switching `current`.
It keeps the original installation in place and saves the previous systemd
unit as `/opt/airsensor-v2/original.service` on migration.

```bash
sudo systemctl status airsensor --no-pager
sudo journalctl -u airsensor -n 50 --no-pager
```

### Manual rollback

Before upgrading v2, record the path printed by this command.

```bash
readlink -e /opt/airsensor-v2/current
```

To return to a compatible v2 release, replace the example path below with the
recorded path. This restores the application and its Python environment.
The service file, shared YAML and Pi hardware settings stay unchanged.

```bash
previous=/opt/airsensor-v2/release-EXAMPLE
test -x "$previous/venv/bin/python" &&
sudo systemctl stop airsensor &&
sudo ln -sfnT "$previous" /opt/airsensor-v2/current &&
sudo systemctl start airsensor &&
sudo systemctl status airsensor --no-pager
```

Check the journal and confirm fresh readings on the LCD and in Home Assistant.

### Diagnostic logging

The service writes to the systemd journal. The Pi's journal settings control
retention and whether messages survive a reboot. A manual run writes to the
terminal. Existing log files under `/var/log/airsensor/` are left untouched.

Set `general.log_level` in the installed configuration and restart the service
to change verbosity. The old `logging.enabled` setting has no effect.

- `WARNING` (default) shows faults and errors. Startup always prints the version.
- `INFO` adds measurements, driver initialisation and recovery messages.
- `DEBUG` adds driver tracebacks, PM timing, gesture and MQTT diagnostics.

Review recent messages with `sudo journalctl -u airsensor --since "2 hours ago"`.
Return to `WARNING` after troubleshooting to limit log volume.

### Optional development checkout on the Pi

For frequent Python changes, run the same service from a Git checkout.
First let the normal v2 installer finish and verify that the service works.
The [systemd override](installer/development.conf) changes only the working
directory. Python loads the `airsensor` package from that directory. Both
modes use the installed virtual environment, `airsensor` service account and
`--config /etc/airsensor/config.yaml`. Only trusted users should edit the checkout
because its code can read the MQTT credentials.

**Upgrading from the old development launcher.** If the override still runs
`src/main.py`, follow **Return to the installed release** below before pulling.
Check that the installed service works. Rerun the normal v2 installer to get
the new service command and check it starts. Then update the checkout with
`git -C /opt/airsensor-dev pull --ff-only` and enable development mode again.
The old override points to a file that has moved.

**Set up once** as your normal Pi user. Install Git with `sudo apt install git`
if needed. Start with an unused `/opt/airsensor-dev` path.

```bash
sudo mkdir -m 0755 /opt/airsensor-dev &&
sudo chown "$(id -u):$(id -g)" /opt/airsensor-dev &&
cd /opt/airsensor-dev &&
(umask 022 && git clone --branch v2 --single-branch https://github.com/jerbzz/airsensor.git .)
```

**Enable development mode** on a new or existing checkout.

```bash
cd /opt/airsensor-dev &&
cmp requirements.txt /opt/airsensor-v2/current/requirements.txt &&
sudo install -Dm644 installer/development.conf /etc/systemd/system/airsensor.service.d/development.conf &&
sudo systemctl daemon-reload &&
sudo systemctl restart airsensor
```

**Update after a push** with these commands.

```bash
cd /opt/airsensor-dev &&
(umask 022 && git pull --ff-only) &&
cmp requirements.txt /opt/airsensor-v2/current/requirements.txt &&
sudo systemctl restart airsensor
```

If `cmp` reports a difference, the restart is skipped. Disable the override
below and rerun the normal installer before re-enabling development mode.
Do the same for service or installer changes.

**Verify** that the working directory is `/opt/airsensor-dev` and the service
command includes `-m airsensor --config /etc/airsensor/config.yaml`.
Compare the short commit ID with the startup log or Home Assistant device
information. A `-dirty` suffix indicates tracked changes at startup.

```bash
git -C /opt/airsensor-dev log -1 --oneline
sudo systemctl show airsensor -p WorkingDirectory -p ExecStart
sudo systemctl status airsensor --no-pager
sudo journalctl -u airsensor -g 'Starting Airsensor' -n 1 --no-pager
```

**Return to the installed release** by removing only this override.
The checkout stays in place. The override survives reboots and reinstalls
until you remove it.

```bash
sudo rm /etc/systemd/system/airsensor.service.d/development.conf &&
sudo systemctl daemon-reload &&
sudo systemctl restart airsensor
```

### Running the package manually on the Pi

From the checkout or release root, `python -m airsensor` reads
`config/config.yaml` by default. Use `--config PATH` to select another file.
To check the command without opening the hardware, run
`/opt/airsensor-v2/current/venv/bin/python -m airsensor --help`.
Stop the service before starting a second copy that would access the HAT.

## Advanced Configuration

### Custom Display Rotation

```yaml
display:
  rotation: 90  # 0, 90, 180, or 270
```

## Unit tests

Run from the repository root with Python 3.13 and the PyYAML and Paho MQTT
versions in `requirements.txt`. The tests need no Pi or broker.

```bash
python -m unittest discover -s tests -v
```

## License

[BSD 2-Clause](LICENSE)

## Support

- Follow service messages with `sudo journalctl -u airsensor -f`.
- Pimoroni support: https://forums.pimoroni.com/
- SCD41 info: https://github.com/pimoroni/scd4x-python

## Credits

Built with:
- Pimoroni Enviro+ libraries
- Pimoroni SCD4X library
- paho-mqtt for Home Assistant integration

