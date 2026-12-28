# Enviro+ Airsensor

[![Unit tests](https://github.com/jerbzz/airsensor/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/jerbzz/airsensor/actions/workflows/tests.yml?query=branch%3Amain)
[![Pylint](https://github.com/jerbzz/airsensor/actions/workflows/pylint.yml/badge.svg?branch=main)](https://github.com/jerbzz/airsensor/actions/workflows/pylint.yml?query=branch%3Amain)

Airsensor turns a Raspberry Pi and Pimoroni Enviro+ into a standalone air
quality monitor. Readings appear on the LCD and can also be sent to Home
Assistant over MQTT.

## Hardware

- Raspberry Pi Zero 2 W, microSD card and power supply
- [Pimoroni Enviro+](https://shop.pimoroni.com/products/enviro?variant=31155658457171) for temperature, humidity, pressure, light and gas resistance
- Optional [SCD41](https://shop.pimoroni.com/products/scd41-co2-sensor-breakout?variant=39652270833747) for CO₂
- Optional [PMS5003](https://shop.pimoroni.com/products/pms5003-particulate-matter-sensor-with-cable?variant=29075640352851) for particulate matter

I connected my Pimoroni SCD41 breakout by soldering a pin header to the
Enviro+ auxiliary GPIO breakout and a matching pin socket to the SCD41.

Gas resistance readings show changes over time. They cannot identify individual
gases or tell you whether the air is safe. Airsensor is no substitute for a
carbon monoxide alarm.

## Installation

Already running Airsensor? [Record the current release path before updating](docs/maintenance.md#updates-and-rollback).

**Upgrading to v2.3.0?** In `display.screens`, `baro` now always shows
Pressure. If that slot previously showed Light, replace `baro` with `light`
to keep the same rotation. See the [screen settings](docs/display.md#screen-settings).

**Upgrading from v2.1.0 or earlier with MQTT enabled?** Since v2.2.0,
[Safe shutdown](#safe-shutdown) is enabled by default, even during SSH
sessions. Before upgrading, restrict publishing to the shutdown topic or
set `allow_shutdown: false` under `mqtt`.

1. With the Pi powered off, fit the Enviro+ to the GPIO header. Connect any
   SCD41 via I²C and plug the PMS5003 into the Enviro+ socket if fitted.
2. Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/) to install
   Raspberry Pi OS Lite (64-bit). Configure Wi-Fi and enable SSH.
3. Boot the Pi, connect over SSH and run the following as your usual Pi user.

```bash
curl -fsSL https://raw.githubusercontent.com/jerbzz/airsensor/refs/tags/v2.3.0/install.sh -o airsensor-install.sh &&
bash airsensor-install.sh
```

Select the sensors you connected and reboot if prompted. Enabling the PMS5003
disables the serial login console.

Airsensor starts automatically. The LCD cycles through available readings.
Hold your hand over the light sensor to pause rotation and move it away
to advance one screen. See the [display guide](docs/display.md) for trend
arrows, graphs and colours.

## Configuration

For local use, the installer handles setup. To customise Airsensor, run
`sudoedit /etc/airsensor/config.yaml` and copy the settings you need from
the [full example](config/config.yaml.example). Replace `{}` if present
and edit existing sections in place.

Set [`display.screens`](docs/display.md#screen-settings) to choose the LCD
rotation order. The default includes Light (`light`). Add `baro` for a
standalone Pressure screen, even when Climate (`temp`) is also selected.

Apply changes with `sudo systemctl restart airsensor`.

## Home Assistant

Set up an MQTT broker and the MQTT integration in Home Assistant. Add the
following to `/etc/airsensor/config.yaml`, using your broker's address.

```yaml
mqtt:
  enabled: true
  broker: homeassistant.local
```

If required, add `username` and `password` under `mqtt`. Restart Airsensor.
Home Assistant discovers the device automatically. Local sensing and the LCD
keep working if the broker goes offline.

With multiple screens configured, **Display screen** holds a chosen screen
or resumes automatic rotation. **Screen interval** sets the time between
screens in seconds. With discovery enabled, disabling the display or
configuring fewer than two screens removes both controls on the next
connection to Home Assistant's MQTT broker.

### Safe shutdown

**Safe shutdown** powers off the whole Pi. It is enabled by default whenever
MQTT is enabled, including on upgrade. Before upgrading, restrict
publishing to `<base_topic>/shutdown/set` to Home Assistant at the MQTT
broker. Give Airsensor permission to subscribe. Use separate credentials
and a unique base topic for each Pi. Anyone who can publish to this topic
can shut down the Pi, even without access to Home Assistant.

To disable it, set `allow_shutdown: false` in the existing `mqtt` section of
`/etc/airsensor/config.yaml` and restart Airsensor. This stops the shutdown
subscription and tells Home Assistant to remove the button when discovery
is active. Other MQTT controls keep working. Turning discovery off alone
does not disable shutdown commands.

The installer grants the `airsensor` account permission to power off the Pi
even when other users are logged in. Shutdown disconnects SSH sessions.
The Polkit rule does not grant permission to override shutdown inhibitors.
The YAML option controls MQTT access to that permission.

Find the button under **Configuration** on the Airsensor device. If you
add it to a dashboard, enable confirmation on the card. Pressing the button
sends a one-off command. The LCD shows **Shutting down…** for two seconds
when the system accepts it. A blank LCD or offline status does **not**
confirm the Pi has finished shutting down. Wait for the Pi to halt before
disconnecting power. Power it back on locally to resume sensing.

## Troubleshooting

```bash
sudo systemctl status airsensor --no-pager
sudo journalctl -u airsensor -n 50 --no-pager
```

- **Missing temperature or humidity?** The SCD41 takes three minutes to
  settle after startup. CO₂ readings appear sooner.
- **Missing particulate readings?** By default, the PMS5003 takes a reading
  every few minutes and sleeps in between to prolong its life. After MQTT
  reconnects, Home Assistant waits for the next reading.
- **No device in Home Assistant?** Check the broker address, credentials
  and Home Assistant MQTT integration.

See [Maintenance](docs/maintenance.md) for upgrades, sensor setup and diagnostics
or [Development](docs/development.md) for running from source and testing.

## Licence

[BSD 2-Clause](LICENSE)
