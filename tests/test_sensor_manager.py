"""Check which drivers start and how their failures interact."""

import sys
from itertools import product
from unittest.mock import Mock, call

from tests.sensor_support import SensorTestCase, sensors


class ManagedSensorTests(SensorTestCase):
    """Exercise retry timing without waiting for real hardware."""

    def test_repeated_startup_failure_then_recovery(self):
        """Log once per failed attempt and measure each delay from that attempt."""
        driver = Mock()
        driver.read.return_value = 0
        factory = Mock(side_effect=[OSError("missing"), OSError("busy"), driver])
        with self.assertLogs("airsensor.sensors", level="WARNING") as logs:
            sensor = sensors.ManagedSensor("example", factory)
            for now in (0, 59, 60, 61, 119):
                self.clock.monotonic.return_value = now
                self.assertIsNone(sensor.read())
                self.assertEqual(factory.call_count, 1 if now < 60 else 2)
        self.assertEqual(len(logs.records), 2)
        self.assertFalse(logs.records[0].exc_info)
        self.clock.monotonic.return_value = 120
        with self.assertLogs("airsensor.sensors", level="INFO") as recovery:
            self.assertEqual(sensor.read(), 0)
            self.assertEqual(sensor.read(), 0)
        self.assertEqual(recovery.output, ["INFO:airsensor.sensors:example reinitialised"])
        self.assertEqual(factory.call_count, 3)
        self.clock.sleep.assert_not_called()

    def test_debug_includes_driver_traceback(self):
        factory = Mock(side_effect=OSError("missing"))
        with self.assertLogs("airsensor.sensors", level="DEBUG") as logs:
            sensors.ManagedSensor("example", factory)
        self.assertIs(logs.records[0].exc_info[0], OSError)

    def test_waiting_for_a_sample_keeps_the_driver_initialised(self):
        driver = Mock()
        driver.read.side_effect = [None, 0]
        sensor = sensors.ManagedSensor("example", Mock(return_value=driver))

        self.assertIsNone(sensor.read())
        self.assertTrue(sensor.initialised)
        driver.close.assert_not_called()
        self.assertEqual(sensor.read(), 0)
        sensor.close()
        self.assertFalse(sensor.initialised)

    def test_read_into_keeps_partial_data_and_retries_at_deadline(self):
        def partial_read(data):
            data.oxidising = 1000
            raise OSError("second channel failed")

        first, second = Mock(), Mock()
        first.read_into.side_effect = partial_read
        factory = Mock(side_effect=[first, second])
        sensor = sensors.ManagedSensor("gas", factory)
        sample = sensors.EnviroData()
        with self.assertLogs("airsensor.sensors", level="WARNING"):
            sensor.read_into(sample)
        self.assertEqual(sample.oxidising, 1000)
        self.assertIsNone(sample.reducing)
        self.assertFalse(sensor.initialised)
        first.close.assert_called_once_with()

        self.clock.monotonic.return_value = 59
        sensor.read_into(sensors.EnviroData())
        factory.assert_called_once_with()
        self.clock.monotonic.return_value = 60
        fresh = sensors.EnviroData()
        sensor.read_into(fresh)
        self.assertTrue(sensor.initialised)
        second.read_into.assert_called_once_with(fresh)

    def test_read_failure_replaces_only_the_failed_instance(self):
        """Release a failed driver before reopening it, even if cleanup fails."""
        first, second = Mock(), Mock()
        first.read.side_effect = [12, OSError("disconnected")]
        first.close.side_effect = OSError("already disconnected")
        second.read.return_value = 15
        sensor = sensors.ManagedSensor("example", Mock(side_effect=[first, second]))
        self.assertEqual(sensor.read(), 12)
        self.clock.monotonic.return_value = 10
        self.assertIsNone(sensor.read())
        first.close.assert_called_once()
        self.clock.monotonic.return_value = 69
        self.assertIsNone(sensor.read())
        self.clock.monotonic.return_value = 70
        self.assertEqual(sensor.read(), 15)
        sensor.close()
        second.close.assert_called_once()


class SensorManagerTests(SensorTestCase):
    """Test sensor combinations, isolation and retry behaviour."""

    def test_default_addons_stay_off(self):
        """A fresh install must not try to open either optional device."""
        self.configured_manager()
        self.scd.assert_not_called()
        self.pm.assert_not_called()

    def test_read_all_collects_fast_inputs_once(self):
        """Only one group reads the light driver, even during recovery."""
        manager = self.configured_manager(fast_inputs=True)
        first = manager.read_all()["enviro"]
        self.assertEqual(first.proximity, 42)
        self.assertIsNone(manager.read_environment()["enviro"].lux)
        self.assertEqual(first.lux, 18)
        self.light.update_sensor.assert_called_once()
        self.light.get_lux.assert_called_once_with(passive=True)
        self.light.get_proximity.assert_called_once_with(passive=True)
        self.light.update_sensor.side_effect = OSError("I2C failure")
        self.assertIsNone(manager.read_inputs().proximity)
        self.assertIsNone(manager.read_all()["enviro"].lux)
        self.assertEqual(first.lux, 18)
        self.light.update_sensor.side_effect = None
        self.clock.monotonic.return_value = 60
        self.assertEqual(manager.read_inputs().proximity, 42)
        self.assertEqual(manager.read_all()["enviro"].lux, 18)

    def test_hardware_combinations(self):
        """The base board works with either, both or neither add-on."""
        for scd in (False, True):
            for pm in (False, True):
                with self.subTest(scd=scd, pm=pm):
                    driver = self.scd.return_value
                    driver.measure.return_value = (701, 23.5, 48, 987)
                    manager = self.manager(scd=scd, pm=pm)
                    data = manager.read_all()
                    self.assertAlmostEqual(data["enviro"].temperature, 11.8)
                    self.assertAlmostEqual(data["enviro"].oxidising, 1000)
                    self.assertEqual(data["enviro"].lux, 18)
                    self.assertEqual(data["scd41"] is not None, scd)
                    self.assertEqual(data["pms5003"] is not None, pm)
                    manager.close()

    def test_close_releases_each_enabled_sensor_once(self):
        """Close the light driver whether it belongs to the board or fast inputs."""
        for scd, pm, fast in product((False, True), repeat=3):
            with self.subTest(scd=scd, pm=pm, fast=fast):
                self.config["scd41"]["enabled"] = scd
                self.config["pms5003"]["enabled"] = pm
                port = Mock()
                self.pm.return_value.configure_mock(_serial=port)
                self.scd.reset_mock()
                self.heater.reset_mock()
                manager = self.configured_manager(fast_inputs=fast)
                manager.close()
                self.assertEqual(self.scd.return_value.bus.close.call_count, int(scd))
                self.assertEqual(port.close.call_count, int(pm))
                self.heater.release.assert_called_once_with()
                for driver in (sys.modules["bme280"].BME280, sys.modules["ltr559"].LTR559):
                    driver.call_args.kwargs["i2c_dev"].close.assert_called_once_with()

    def test_disabled_sensors_are_never_started(self):
        """A disabled add-on must stay disabled even after a retry interval."""
        manager = self.manager()
        self.clock.monotonic.return_value = 120
        manager.read_all()
        self.scd.assert_not_called()
        self.pm.assert_not_called()

    def test_gas_failure_preserves_other_readings(self):
        """A gas sensor fault must leave pressure and light available."""
        self.gas.get_voltage.side_effect = OSError("I2C failure")
        env = self.manager().read_all()["enviro"]
        self.assertIsNone(env.oxidising)
        self.assertEqual(env.pressure, 1001)
        self.assertEqual(env.lux, 18)

    def test_missing_gas_at_startup_can_recover(self):
        """A missing ADC is reconstructed after the usual retry interval."""
        self.gas.detect_chip_type.side_effect = [OSError("missing ADC"), "ADS1015"]
        manager = self.manager()
        self.assertIsNone(manager.read_all()["enviro"].oxidising)
        self.gas.get_voltage.assert_not_called()
        self.clock.monotonic.return_value = 60
        self.assertAlmostEqual(manager.read_all()["enviro"].oxidising, 1000)

    def test_gas_read_failure_releases_heater_and_retries(self):
        """Keep completed channels, release the heater, and reopen after a minute."""
        manager = self.manager()
        self.gas.get_voltage.side_effect = [1.65, OSError("I2C failure")]
        env = manager.read_all()["enviro"]
        self.assertAlmostEqual(env.oxidising, 56000)
        self.assertIsNone(env.reducing)
        self.heater.release.assert_called_once()
        self.gas.get_voltage.side_effect = self.gas_voltage
        self.clock.monotonic.return_value = 59
        self.assertIsNone(manager.read_all()["enviro"].oxidising)
        self.clock.monotonic.return_value = 60
        self.assertAlmostEqual(manager.read_all()["enviro"].oxidising, 1000)
        self.assertEqual(sys.modules["ads1015"].ADS1015.call_count, 2)

    def test_failed_bme280_update_does_not_reuse_previous_values(self):
        """A failed hardware read leaves the other onboard sensors available."""
        manager = self.manager()
        self.assertAlmostEqual(manager.read_all()["enviro"].temperature, 11.8)
        self.bme.update_sensor.side_effect = OSError("I2C failure")
        env = manager.read_all()["enviro"]
        self.assertEqual((env.temperature, env.humidity, env.pressure), (None, None, None))
        self.assertEqual(env.lux, 18)
        self.assertAlmostEqual(env.nh3, 3000)

    def test_light_recovers_after_read_error(self):
        """A later reading of zero lux is valid after an outage."""
        self.light.get_lux.side_effect = [OSError("I2C failure"), 0]
        manager = self.manager()
        self.assertIsNone(manager.read_all()["enviro"].lux)
        self.clock.monotonic.return_value = 60
        self.assertEqual(manager.read_all()["enviro"].lux, 0)

    def test_onboard_startup_retry_leaves_other_drivers_running(self):
        """Only the missing light sensor should be constructed again."""
        light = sys.modules["ltr559"].LTR559
        light.side_effect = [OSError("I2C failure"), self.light]
        self.scd.return_value.measure.return_value = (701, 23.5, 48, 987)
        manager = self.manager(scd=True, pm=True)
        for now in (0, 59, 60):
            self.clock.monotonic.return_value = now
            data = manager.read_all()
            self.assertEqual(data["enviro"].lux, 18 if now == 60 else None)
            self.assertEqual(data["enviro"].pressure, 1001)
            self.assertEqual(data["pms5003"].pm25, 7)
        self.assertEqual(light.call_count, 2)
        sys.modules["bme280"].BME280.assert_called_once()
        self.pm.assert_called_once()
        self.scd.assert_called_once()
        self.assertEqual(self.clock.sleep.call_args_list, [call(0.001)] * 3)

    def test_scd41_first_measurement_timeout_recovers(self):
        """A responsive driver that never produces data must still be retried."""
        manager = self.manager(scd=True, pm=True)
        driver = self.scd.return_value
        for now in (0, 19, 20, 79):
            self.clock.monotonic.return_value = now
            data = manager.read_all()
            self.assertIsNone(data["scd41"])
            self.assertEqual(data["enviro"].pressure, 1001)
            self.assertEqual(data["pms5003"].pm25, 7)
        driver.stop_periodic_measurement.assert_called_once()
        driver.bus.close.assert_called_once()
        self.scd.assert_called_once()
        self.clock.monotonic.return_value = 80
        self.assertIsNone(manager.read_all()["scd41"])
        self.assertEqual(self.scd.call_count, 2)
        self.clock.monotonic.return_value = 85
        driver.measure.return_value = (701, 23.5, 48, 987)
        self.assertEqual(manager.read_all()["scd41"].co2, 701)

    def test_scd41_read_failure_then_not_ready(self):
        """A recovering SCD41 keeps its offset and waits for a fresh sample."""
        manager = self.manager(scd=True)
        driver = self.scd.return_value
        driver.measure.side_effect = [OSError("I2C failure"), None, (701, 23.5, 48, 987)]
        self.assertIsNone(manager.read_all()["scd41"])
        driver.stop_periodic_measurement.assert_called_once()
        driver.bus.close.assert_called_once()
        self.clock.monotonic.return_value = 60
        self.assertIsNone(manager.read_all()["scd41"])
        self.assertEqual(self.scd.call_count, 2)
        self.assertIsNone(manager.read_all()["scd41"].temperature)
        driver.measure.side_effect = None
        driver.measure.return_value = (701, 23.5, 48, 1200)
        for now in range(65, 240, 5):
            self.clock.monotonic.return_value = now
            self.assertIsNone(manager.read_all()["scd41"].temperature)
        self.clock.monotonic.return_value = 240
        self.assertEqual(manager.read_all()["scd41"].temperature, 23.5)
        self.assertEqual(self.scd.call_count, 2)
        self.assertEqual(driver.set_ambient_pressure.call_args_list, [call(1001), call(1001)])
        self.assertEqual(self.clock.sleep.call_args_list, [call(0.001)] * 6)

    def test_scd41_continues_during_bme280_outage(self):
        """Retain the last compensation until the board supplies valid pressure again."""
        manager = self.manager(scd=True)
        driver = self.scd.return_value
        driver.measure.return_value = (701, 23.5, 48, 987)
        manager.read_all()
        self.bme.update_sensor.side_effect = OSError("I2C failure")
        data = manager.read_all()
        self.assertIsNone(data["enviro"].pressure)
        self.assertEqual(data["scd41"].co2, 701)
        driver.set_ambient_pressure.assert_called_once_with(1001)
        self.bme.update_sensor.side_effect = None
        self.bme.pressure = 990.1
        self.clock.monotonic.return_value = 60
        self.assertEqual(manager.read_all()["scd41"].co2, 701)
        self.assertEqual(driver.set_ambient_pressure.call_args_list, [call(1001), call(990)])

    def test_pm_timeout_discards_old_sample_and_reopens_port(self):
        """One timeout should schedule a retry without sleeping in the update loop."""
        read = self.pm.return_value.read
        read.side_effect = [read.return_value, TimeoutError(), read.return_value]
        manager = self.manager(pm=True)
        self.assertEqual(manager.read_all()["pms5003"].pm25, 7)
        self.assertIsNone(manager.read_all()["pms5003"])
        self.assertIsNone(manager.read_all()["pms5003"])
        self.clock.monotonic.return_value = 60
        self.assertEqual(manager.read_all()["pms5003"].pm25, 7)
        self.assertEqual(self.pm.call_args_list, [call(device="/dev/serial0")] * 2)
        self.clock.sleep.assert_not_called()

    def test_missing_scd41_at_startup(self):
        """A missing CO2 sensor must not prevent other drivers starting."""
        self.scd.side_effect = OSError("No SCD41")
        data = self.manager(scd=True, pm=True).read_all()
        self.assertIsNone(data["scd41"])
        self.assertEqual(data["enviro"].pressure, 1001)
        self.assertEqual(data["pms5003"].pm25, 7)

    def test_scd41_ready_check_failure(self):
        """Even checking whether the SCD41 is ready can fail over I2C."""
        manager = self.manager(scd=True, pm=True)
        self.scd.return_value.measure.side_effect = OSError("I2C failure")
        data = manager.read_all()
        self.assertIsNone(data["scd41"])
        self.assertEqual(data["pms5003"].pm25, 7)

    def test_pm_retries_after_one_minute(self):
        """Recover a missing serial port without retrying on every cycle."""
        self.pm.side_effect = [OSError("Port unavailable"), self.pm.return_value]
        manager = self.manager(pm=True)
        self.assertEqual(manager.read_all()["enviro"].lux, 18)
        self.clock.monotonic.return_value = 59
        manager.read_all()
        self.pm.assert_called_once()
        self.clock.monotonic.return_value = 60
        data = manager.read_all()
        self.assertEqual(self.pm.call_count, 2)
        self.assertEqual(data["pms5003"].pm25, 7)
