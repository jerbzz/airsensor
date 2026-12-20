"""Check conversion of driver responses into application readings."""

import sys
from unittest.mock import Mock, call

from tests.sensor_support import SensorTestCase, sensors


class SensorTests(SensorTestCase):
    """Each driver has its own units, field mapping and precision."""

    def test_bme280_applies_software_offset(self):
        """Subtract the software offset from temperature in one driver update."""
        self.bme.temperature = 21.56
        self.bme.humidity = 48.32
        self.bme.pressure = 1001.78
        env = self.manager().read_all()["enviro"]
        self.bme.update_sensor.assert_called_once_with()
        self.assertAlmostEqual(env.temperature, 11.86)
        self.assertEqual(env.humidity, 48.32)
        self.assertEqual(env.pressure, 1001.78)

    def test_ltr559_light_and_proximity(self):
        """Zero lux is a valid reading in darkness."""
        manager = self.manager()
        for lux in (18.123, 0):
            with self.subTest(lux=lux):
                self.light.get_lux.return_value = lux
                env = manager.read_all()["enviro"]
                self.assertEqual(env.lux, lux)
                self.assertEqual(env.proximity, 42)

    def test_mics6814_resistances(self):
        """Keep the three resistance channels distinct and unrounded."""
        self.resistances = {"in0/gnd": 1000.123, "in1/gnd": 2000.456, "in2/gnd": 3000.789}
        env = self.manager().read_all()["enviro"]
        self.assertAlmostEqual(env.oxidising, 1000.123)
        self.assertAlmostEqual(env.reducing, 2000.456)
        self.assertAlmostEqual(env.nh3, 3000.789)

    def test_mics6814_adc_setup_and_cleanup(self):
        """Match the board's ADC settings and release the heater and bus."""
        for chip, rate in (("ADS1015", 1600), ("ADS1115", 128)):
            with self.subTest(chip=chip):
                self.gas.detect_chip_type.return_value = chip
                sensor = sensors.MICS6814Sensor()
                sys.modules["ads1015"].ADS1015.assert_called_with(i2c_addr=0x49, i2c_dev=sensor.bus)
                self.gas.set_mode.assert_called_with("single")
                self.gas.set_programmable_gain.assert_called_with(6.144)
                self.gas.set_sample_rate.assert_called_with(rate)
                sys.modules["gpiod"].LineSettings.assert_called_with(direction=1, output_value=1)
                sys.modules["gpiodevice"].get_pin.assert_called_with(
                    "GPIO24", "Airsensor gas", sys.modules["gpiod"].LineSettings.return_value)
                sensor.close()
                self.heater.set_value.assert_called_with(24, 0)
                self.heater.release.assert_called()
                sensor.bus.close.assert_called_once()

    def test_mics6814_invalid_voltage_does_not_hide_other_channels(self):
        """Reject readings at or beyond the supply rails and retain valid neighbours."""
        sensor = sensors.MICS6814Sensor()
        for invalid in (0, -0.01, 3.3, 3.4, float("nan"), float("inf")):
            with self.subTest(voltage=invalid):
                self.gas.get_voltage.side_effect = [invalid, 1.65, 1.1]
                env = sensors.EnviroData()
                sensor.read_into(env)
                self.assertIsNone(env.oxidising)
                self.assertAlmostEqual(env.reducing, 56000)
                self.assertAlmostEqual(env.nh3, 28000)

    def test_mics6814_cleanup_releases_resources_after_heater_error(self):
        """A failed GPIO write must not prevent release of the remaining resources."""
        sensor = sensors.MICS6814Sensor()
        self.heater.set_value.side_effect = OSError("heater failed")
        with self.assertRaises(OSError):
            sensor.close()
        self.heater.release.assert_called_once()
        sensor.bus.close.assert_called_once()

    def test_mics6814_missing_heater_is_a_recoverable_error(self):
        """A driver-level SystemExit must not terminate the application."""
        gpio = sys.modules["gpiodevice"]
        gpio.get_pin.side_effect = SystemExit("pin unavailable")
        with self.assertRaisesRegex(OSError, "Gas heater unavailable"):
            sensors.MICS6814Sensor()
        bus = sys.modules["ads1015"].ADS1015.call_args.kwargs["i2c_dev"]
        bus.close.assert_called_once()

    def test_ltr559_releases_bus(self):
        """The dedicated light driver uses an explicitly owned I2C bus."""
        sensor = sensors.LTR559Sensor()
        sys.modules["ltr559"].LTR559.assert_called_with(i2c_dev=sensor.bus)
        sensor.close()
        sensor.bus.close.assert_called_once()

    def test_scd41_measurement(self):
        """Use the driver's temperature directly and record monotonic acquisition time."""
        manager = self.manager(scd=True)
        driver = self.scd.return_value
        driver.measure.return_value = (701, 23.56, 48.32, 987)
        self.clock.monotonic.return_value = 180
        sample = manager.read_all()["scd41"]
        self.assertEqual(sample.co2, 701)
        self.assertEqual(sample.temperature, 23.56)
        self.assertEqual(sample.humidity, 48.32)
        self.assertEqual(sample.acquired_at, 180)

    def test_scd41_applies_native_offset_before_starting(self):
        """Set the native temperature offset and altitude before sampling."""
        sensors.SCD41Sensor(self.config["scd41"] | {"altitude": 123})
        driver = self.scd.return_value
        self.assertEqual(driver.method_calls, [
            call.set_temperature_offset(6.5),
            call.set_altitude(123),
            call.get_automatic_self_calibration_enabled(),
            call.start_periodic_measurement(),
        ])
        self.assertEqual(self.clock.sleep.call_args_list, [call(0.001)] * 2)

    def test_scd41_reports_asc_without_changing_it(self):
        driver = self.scd.return_value
        for enabled, status in ((True, "enabled"), (False, "disabled")):
            with self.subTest(enabled=enabled):
                driver.get_automatic_self_calibration_enabled.return_value = enabled
                with self.assertLogs("airsensor.sensors", level="INFO") as logs:
                    sensors.SCD41Sensor(self.config["scd41"])
                self.assertTrue(any(f"(ASC): {status}" in line for line in logs.output))
        driver.set_automatic_self_calibration_enabled.assert_not_called()
        driver.persist_settings.assert_not_called()

    def test_scd41_asc_failure_preserves_measurements(self):
        driver = self.scd.return_value
        driver.get_automatic_self_calibration_enabled.side_effect = ValueError("Invalid CRC")
        driver.measure.return_value = (701, 23.5, 48, 987)
        with self.assertLogs("airsensor.sensors", level="WARNING") as logs:
            sensor = sensors.SCD41Sensor(self.config["scd41"])
        self.assertIn("(ASC): Invalid CRC", logs.output[0])
        self.clock.monotonic.return_value = 180
        self.assertEqual(sensor.read().temperature, 23.5)

    def test_scd41_uses_live_pressure_in_whole_hpa(self):
        """Only send a compensation command when the rounded pressure changes."""
        manager = self.manager(scd=True)
        driver = self.scd.return_value
        for pressure in (1001.78, 1002.1, 998.2):
            self.bme.pressure = pressure
            data = manager.read_all()
            self.assertEqual(data["enviro"].pressure, pressure)
        self.assertEqual(driver.set_ambient_pressure.call_args_list, [call(1002), call(998)])
        self.assertEqual(driver.measure.call_count, 3)
        self.assertEqual(self.clock.sleep.call_args_list, [call(0.001)] * 4)

    def test_scd41_skips_missing_and_invalid_pressure(self):
        """Bad pressure cannot prevent CO2 measurements or change compensation."""
        manager = self.manager(scd=True)
        driver = self.scd.return_value
        driver.measure.return_value = (700, 23.5, 48, 1000)
        for pressure in (None, 0, 699.9, 1200.1, float("nan"), float("inf"), float("-inf")):
            with self.subTest(pressure=pressure):
                self.bme.pressure = pressure
                self.assertEqual(manager.read_all()["scd41"].co2, 700)
        driver.set_ambient_pressure.assert_not_called()
        self.bme.pressure = 700
        manager.read_all()
        self.bme.pressure = None
        manager.read_all()
        self.bme.pressure = 700
        manager.read_all()
        self.bme.pressure = 1200
        manager.read_all()
        self.assertEqual(driver.set_ambient_pressure.call_args_list, [call(700), call(1200)])

    def test_pms5003_particle_sizes(self):
        """Map each particle size to its own field and timestamp the sample."""
        sample = self.manager(pm=True).read_all()["pms5003"]
        self.assertEqual(sample.pm1, 3)
        self.assertEqual(sample.pm25, 7)
        self.assertEqual(sample.pm10, 12)
        self.assertEqual(sample.acquired_at, 0)

    def test_scd41_retains_a_sample_only_while_waiting_for_the_next_one(self):
        """One-second polling must neither flicker nor hide a stalled sensor."""
        manager = self.manager(scd=True)
        driver = self.scd.return_value
        driver.measure.side_effect = [(700, 23, 45, 1000), None, None, (720, 24, 46, 1011), OSError()]
        first = manager.read_all()["scd41"]
        self.clock.monotonic.return_value = 11.9
        self.assertEqual(manager.read_all()["scd41"], first)
        self.clock.monotonic.return_value = 12
        self.assertIsNone(manager.read_all()["scd41"])
        self.assertEqual(manager.read_all()["scd41"].co2, 720)
        self.assertIsNone(manager.read_all()["scd41"])

    def test_scd41_not_ready_then_ready(self):
        """Waiting for the first sample must not trigger a restart."""
        manager = self.manager(scd=True)
        self.assertIsNone(manager.read_all()["scd41"])
        driver = self.scd.return_value
        driver.measure.assert_called_once_with(blocking=False)
        driver.measure.return_value = (700, 23.5, 48, 1000)
        sample = manager.read_all()["scd41"]
        self.assertEqual(sample.co2, 700)
        self.assertIsNone(sample.temperature)
        self.scd.assert_called_once()

    def test_scd41_settling_only_withholds_temperature_and_humidity(self):
        """Do not expose a cached pre-settling sample even after the deadline passes."""
        manager = self.manager(scd=True)
        driver = self.scd.return_value
        driver.measure.return_value = (701, 23.5, 48, 987)
        for now in (*range(5, 180, 5), 179):
            self.clock.monotonic.return_value = now
            data = manager.read_all()
            self.assertEqual(data["scd41"].co2, 701)
            self.assertIsNone(data["scd41"].temperature)
            self.assertIsNone(data["scd41"].humidity)
            self.assertAlmostEqual(data["enviro"].temperature, 11.8)
        self.clock.monotonic.return_value = 180
        driver.measure.return_value = None
        self.assertIsNone(manager.read_all()["scd41"].temperature)
        self.clock.monotonic.return_value = 181
        driver.measure.return_value = (702, 23.5, 48, 1168)
        sample = manager.read_all()["scd41"]
        self.assertEqual((sample.co2, sample.temperature, sample.humidity), (702, 23.5, 48))

    def test_scd41_logs_only_changes_during_settling_and_expiry(self):
        sensor = sensors.SCD41Sensor(self.config["scd41"])
        sample = (701, 23.5, 48, 987)
        self.scd.return_value.measure.return_value = sample
        with self.assertLogs("airsensor.sensors", level="INFO") as logs:
            for now in range(5, 170, 5):
                self.clock.monotonic.return_value = now
                sensor.read()
            self.scd.return_value.measure.side_effect = [None, None, None, sample, sample]
            for now in (176, 177, 178, 180, 181):
                self.clock.monotonic.return_value = now
                sensor.read()
        self.assertEqual(logs.output, [
            "WARNING:airsensor.sensors:SCD41 measurement expired after 12s",
            "INFO:airsensor.sensors:SCD41 measurements resumed",
            "INFO:airsensor.sensors:SCD41 thermal settling complete",
        ])

    def test_scd41_watchdog_is_renewed_by_fresh_measurements(self):
        """Expire the cache and use the watchdog's configured duration in the error."""
        sensor = sensors.SCD41Sensor(self.config["scd41"])
        driver = self.scd.return_value
        sensor.MEASUREMENT_TIMEOUT_SECONDS = 23
        driver.measure.return_value = (701, 23.5, 48, 987)
        self.clock.monotonic.return_value = 15
        first = sensor.read()
        driver.measure.return_value = None
        self.clock.monotonic.return_value = 26
        self.assertEqual(sensor.read(), first)
        self.clock.monotonic.return_value = 27
        self.assertIsNone(sensor.read())
        self.clock.monotonic.return_value = 37
        self.assertIsNone(sensor.read())
        self.clock.monotonic.return_value = 38
        with self.assertRaisesRegex(TimeoutError, "No new SCD41 measurement for 23 seconds"):
            sensor.read()


class PMS5003Tests(SensorTestCase):
    """Exercise the real sleep schedule without waiting for the fan."""

    def test_discard_backlog_before_each_continuous_read(self):
        """Only a frame arriving after the flush should reach the application."""
        driver = self.pm.return_value
        stale = Mock()
        stale.pm_ug_per_m3.return_value = 99
        queue = []
        driver._serial.reset_input_buffer.side_effect = queue.clear
        driver.read.side_effect = lambda: queue.pop() if queue else driver.read.return_value
        self.config["pms5003"].update(pm_sleep_enabled=False, serialport="/dev/ttyAMA0")
        sensor = sensors.PMS5003Sensor(self.config["pms5003"])
        self.pm.assert_called_once_with(device="/dev/ttyAMA0")
        self.assertIsNone(sensor.read())
        for second in (30, 40):
            queue.extend([stale] * 39)
            self.clock.monotonic.return_value = second
            self.assertEqual(sensor.read().pm25, 7)
        driver.set_pin.assert_not_called()

    def test_sleep_and_warm_up_return_no_new_sample(self):
        """Only report new frames. A wall clock correction leaves the schedule unchanged."""
        sensor = sensors.PMS5003Sensor(self.config["pms5003"])
        driver = self.pm.return_value
        self.clock.monotonic.return_value = 29
        self.assertIsNone(sensor.read())
        driver.read.assert_not_called()
        self.clock.monotonic.return_value = 30
        first = sensor.read()
        self.assertEqual(first.pm25, 7)
        self.clock.time.return_value = 9000
        for second in (209, 210, 239):
            self.clock.monotonic.return_value = second
            self.assertIsNone(sensor.read())
        driver.read.assert_called_once()
        self.clock.monotonic.return_value = 240
        self.assertEqual(sensor.read().acquired_at, 240)
        pin = driver._pin_enable
        self.assertEqual(driver.set_pin.call_args_list, [call(pin, False), call(pin, True), call(pin, False)])

    def test_pm_waiting_polls_are_quiet(self):
        with self.assertLogs("airsensor.sensors", level="DEBUG") as logs:
            sensor = sensors.PMS5003Sensor(self.config["pms5003"])
            for second in (0, 10, 29, 30, 60, 209, 210, 239):
                self.clock.monotonic.return_value = second
                sensor.read()
        self.assertEqual([r.getMessage() for r in logs.records], [
            "PMS5003 warming up for 30s",
            "PMS5003 reading a fresh frame",
            "PMS5003 sleeping for 180s",
            "PMS5003 waking, warming up for 30s",
        ])

    def test_timeout_closes_port_and_retry_warms_up_again(self):
        """A replacement driver needs a complete warm-up after the retry delay."""
        self.config["pms5003"]["enabled"] = True
        manager = self.configured_manager()
        driver = self.pm.return_value
        driver.read.side_effect = [TimeoutError(), driver.read.return_value]
        self.clock.monotonic.return_value = 30
        self.assertIsNone(manager.read_all()["pms5003"])
        driver._serial.close.assert_called_once()
        self.clock.monotonic.return_value = 90
        self.assertNotIn("pms5003", manager.read_all())
        self.clock.monotonic.return_value = 120
        self.assertEqual(manager.read_all()["pms5003"].pm25, 7)
