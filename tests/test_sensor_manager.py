"""Check which drivers start and how their failures interact."""

from unittest.mock import PropertyMock

from tests.sensor_support import SensorTestCase


class SensorManagerTests(SensorTestCase):
    """Test sensor combinations, isolation and retry behaviour."""

    def test_hardware_combinations(self):
        """The base board works with either, both or neither add-on."""
        for scd in (False, True):
            for pm in (False, True):
                with self.subTest(scd=scd, pm=pm):
                    driver = self.scd.return_value
                    driver.data_ready = True
                    driver.measure.return_value = (701, 23.5, 48, 987)
                    manager = self.manager(scd=scd, pm=pm)
                    data = manager.read_all()
                    self.assertEqual(data["enviro"].temperature, 21.5)
                    self.assertEqual(data["enviro"].oxidising, 1000)
                    self.assertEqual(data["enviro"].lux, 18)
                    self.assertEqual(data["scd41"] is not None, scd)
                    self.assertEqual(data["pms5003"] is not None, pm)
                    manager.close()

    def test_disabled_sensors_are_never_started(self):
        """A disabled add-on must stay disabled even after a retry interval."""
        manager = self.manager()
        self.clock.monotonic.return_value = 120
        manager.read_all()
        self.scd.assert_not_called()
        self.pm.assert_not_called()

    def test_gas_failure_preserves_other_readings(self):
        """A gas sensor fault must leave pressure and light available."""
        self.gas.read_all.side_effect = OSError("I2C failure")
        env = self.manager().read_all()["enviro"]
        self.assertIsNone(env.oxidising)
        self.assertEqual(env.pressure, 1001)
        self.assertEqual(env.lux, 18)

    def test_light_recovers_after_read_error(self):
        """A later reading of zero lux is valid after an outage."""
        self.light.get_lux.side_effect = [OSError("I2C failure"), 0]
        manager = self.manager()
        self.assertIsNone(manager.read_all()["enviro"].lux)
        self.clock.monotonic.return_value = 60
        self.assertEqual(manager.read_all()["enviro"].lux, 0)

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
        type(self.scd.return_value).data_ready = PropertyMock(side_effect=OSError("I2C failure"))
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
