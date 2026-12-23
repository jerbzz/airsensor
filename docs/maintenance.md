# Maintaining Airsensor

## Updates and rollback

Before updating v2, save the path printed by the following command.

```bash
readlink -e /opt/airsensor-v2/current
```

Run the [installation command](../README.md#installation) for the release you
want. The URL pins a specific version. Running the same command again reinstalls
that version. The installer keeps `/etc/airsensor/config.yaml` and previous
release directories. Reboot if prompted.

On migration from a legacy installation, the installer copies the old
`/opt/airsensor/config/config.yaml` if no installed settings exist. It saves
the original service unit as `/opt/airsensor-v2/original.service`.

### Restore a previous v2 release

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


## Adding sensors

Power down before connecting hardware. Edit `/etc/airsensor/config.yaml` with
`sudoedit`. Replace `{}` if present or update the relevant section in place.
See the [configuration example](../config/config.yaml.example) for all options.

### SCD41

Connect the breakout via I²C, boot the Pi and set `scd41.enabled` to `true`.
Run `sudo systemctl restart airsensor`. The sensor uses the configured altitude
until it receives live pressure from the BME280.

With the SCD41 enabled, Home Assistant shows its temperature and humidity as
the primary readings after three minutes. BME280 readings appear under
Diagnostics. With the SCD41 disabled, the BME280 supplies the primary readings.

### PMS5003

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

## MQTT and Home Assistant

By default, Airsensor derives the device identifier from the Pi's serial
number and publishes under `<identifier>/readings`. To keep the same identity
when replacing a Pi, set `mqtt.device.identifier` to the previous identifier.
Use distinct identifiers and topics for multiple monitors.

When migrating from older discovery formats, Home Assistant may create new
entities with separate history. Check for old retained discovery messages.
To keep the legacy topic, set `mqtt.base_topic` to `airsensor/readings`.

If the serial is unavailable, set an explicit identifier for discovery.
An explicit base topic alone allows publishing without discovery.

- **Unknown** means an onboard measurement was missing or invalid when
  Airsensor sent `None`. Other readings can still update.
- **Unavailable PM readings** after reconnecting clear once Airsensor reports
  a new frame. The LCD can still show the previous frame and its age.
- **Version** appears in Home Assistant device information and on the retained
  `<base_topic>/version` topic. Check availability separately.

## Diagnostics

### Display and sensors

If the LCD stays blank, check the header connection with the Pi powered off.
Confirm the installer finished and reboot if requested. The LCD needs GPIO9.
If the installer flags a conflicting SPI0 overlay, review it before retrying.

To check the I²C bus, install the optional diagnostic tools.

```bash
sudo apt-get install --no-install-recommends i2c-tools
i2cdetect -y 1
```

Look for the LTR559 at `0x23`, BME280 at `0x76` or `0x77` and optional SCD41
at `0x62`. The PMS5003 uses the serial port and won't appear here.

### Temperature offsets

The SCD41 applies `scd41.temperature_offset` on the sensor. Review this value
when migrating from an older software offset. Airsensor subtracts
`bme280.temperature_offset` in software.

### Diagnostic logging

The service writes to the systemd journal. The Pi's journal settings control
retention and whether messages survive a reboot. A manual run writes to the
terminal. Existing log files under `/var/log/airsensor/` are left untouched.

Set `general.log_level` in the installed configuration and restart the service
to change verbosity. The old `logging.enabled` setting has no effect.

- `WARNING` (default) shows faults and errors. Startup always prints the version.
- `INFO` adds measurements, driver initialisation and recovery messages.
- `DEBUG` adds driver tracebacks, PM timing, gesture and MQTT diagnostics.

The LCD and journal show gas resistance in kΩ. MQTT reports whole ohms (Ω),
so a journal reading of 82.427 kΩ corresponds to 82,427 Ω over MQTT.

Review recent messages with `sudo journalctl -u airsensor --since "2 hours ago"`.
Return to `WARNING` after troubleshooting to limit log volume.
