"""Check conversion of driver responses into application readings."""

from tests.sensor_support import SensorTestCase


class SensorTests(SensorTestCase):
    """Each driver has its own units, field mapping and precision."""

    def test_bme280_rounding(self):
        """Round all three weather measurements to one decimal place."""
        self.bme.get_temperature.return_value = 21.56
        self.bme.get_humidity.return_value = 48.32
        self.bme.get_pressure.return_value = 1001.78
        env = self.manager().read_all()["enviro"]
        self.assertEqual(env.temperature, 21.6)
        self.assertEqual(env.humidity, 48.3)
        self.assertEqual(env.pressure, 1001.8)

    def test_ltr559_light_and_proximity(self):
        """Zero lux is a valid reading in darkness."""
        manager = self.manager()
        for lux in (18, 0):
            with self.subTest(lux=lux):
                self.light.get_lux.return_value = lux
                env = manager.read_all()["enviro"]
                self.assertEqual(env.lux, lux)
                self.assertEqual(env.proximity, 42)

    def test_mics6814_resistances(self):
        """Keep the three resistance channels distinct."""
        env = self.manager().read_all()["enviro"]
        self.assertEqual(env.oxidising, 1000)
        self.assertEqual(env.reducing, 2000)
        self.assertEqual(env.nh3, 3000)

    def test_scd41_measurement(self):
        """Apply the configured 2 degree offset and retain the sensor timestamp."""
        manager = self.manager(scd=True)
        driver = self.scd.return_value
        driver.data_ready = True
        driver.measure.return_value = (701, 23.56, 48.32, 987)
        sample = manager.read_all()["scd41"]
        self.assertEqual(sample.co2, 701)
        self.assertEqual(sample.temperature, 21.6)
        self.assertEqual(sample.humidity, 48.3)
        self.assertEqual(sample.timestamp, 987)

    def test_pms5003_particle_sizes(self):
        """Map each particle size to its own field and timestamp the sample."""
        sample = self.manager(pm=True).read_all()["pms5003"]
        self.assertEqual(sample.pm1, 3)
        self.assertEqual(sample.pm25, 7)
        self.assertEqual(sample.pm10, 12)
        self.assertEqual(sample.pm_timestamp, 1000)

    def test_scd41_not_ready_then_ready(self):
        """Waiting for the first sample must not trigger a restart."""
        manager = self.manager(scd=True)
        self.assertIsNone(manager.read_all()["scd41"])
        driver = self.scd.return_value
        driver.data_ready = True
        driver.measure.return_value = (700, 23.5, 48, 1000)
        sample = manager.read_all()["scd41"]
        self.assertEqual(sample.co2, 700)
        self.assertEqual(sample.temperature, 21.5)
        self.scd.assert_called_once()
