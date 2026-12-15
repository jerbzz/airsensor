"""Shared hardware substitutes for tests that use the real SensorManager."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

# The application imports GPIO at module level, even when the PMS5003 is disabled.
gpio = Mock()
with patch.dict(sys.modules, {"RPi": SimpleNamespace(GPIO=gpio), "RPi.GPIO": gpio}):
    from src import sensors


class SensorTestCase(unittest.TestCase):
    """Replace the drivers, keeping sensor selection and error handling under test."""

    def setUp(self):
        self.bme = Mock()
        self.bme.get_temperature.return_value = 21.5
        self.bme.get_humidity.return_value = 50
        self.bme.get_pressure.return_value = 1001
        self.light = Mock()
        self.light.get_lux.return_value = 18
        self.light.get_proximity.return_value = 42
        self.gas = Mock()
        self.gas.read_all.return_value = SimpleNamespace(oxidising=1000, reducing=2000, nh3=3000)
        self.scd = Mock()
        self.scd.return_value.measure.return_value = None
        self.pm = Mock()
        particles = {1.0: 3, 2.5: 7, 10: 12}
        reading = self.pm.return_value.read.return_value
        reading.pm_ug_per_m3.side_effect = particles.__getitem__

        drivers = {
            "smbus2": Mock(),
            "bme280": SimpleNamespace(BME280=Mock(return_value=self.bme)),
            "ltr559": SimpleNamespace(LTR559=Mock(return_value=self.light)),
            "enviroplus": SimpleNamespace(gas=self.gas),
            "scd4x": SimpleNamespace(SCD4X=self.scd),
            "pms5003": SimpleNamespace(PMS5003=self.pm, ReadTimeoutError=TimeoutError,
                                       SerialTimeoutError=TimeoutError),
        }
        self.enterContext(patch.dict(sys.modules, drivers))
        self.clock = self.enterContext(patch.object(sensors, "time"))
        self.clock.monotonic.return_value = 0
        self.clock.time.return_value = 1000

    def manager(self, *, scd=False, pm=False):
        """Use normal configuration switches, without PM sleep between test reads."""
        return sensors.SensorManager({
            "scd41": {"enabled": scd, "temperature_offset": 2},
            "pms5003": {"enabled": pm, "pm_sleep_enabled": False},
        })
