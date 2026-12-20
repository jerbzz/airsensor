"""Shared hardware substitutes for tests that use the real SensorManager."""

import sys
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from airsensor import sensors
from airsensor.settings import DEFAULTS


class SensorTestCase(unittest.TestCase):
    """Replace the drivers, keeping sensor selection and error handling under test."""

    def setUp(self):
        self.config = deepcopy(DEFAULTS)
        self.bme = Mock(temperature=21.5, humidity=50, pressure=1001)
        self.light = Mock()
        self.light.get_lux.return_value = 18
        self.light.get_proximity.return_value = 42
        self.gas = Mock()
        self.gas.detect_chip_type.return_value = "ADS1015"
        self.gas.get_voltage.side_effect = self.gas_voltage
        self.resistances = {"in0/gnd": 1000, "in1/gnd": 2000, "in2/gnd": 3000}
        self.heater = Mock()
        self.gpio_values = SimpleNamespace(ACTIVE=1, INACTIVE=0)
        self.scd = Mock()
        self.scd.return_value.measure.return_value = None
        self.pm = Mock()
        particles = {1.0: 3, 2.5: 7, 10: 12}
        reading = self.pm.return_value.read.return_value
        reading.pm_ug_per_m3.side_effect = particles.__getitem__

        drivers = {
            "smbus2": SimpleNamespace(SMBus=Mock(side_effect=lambda _: Mock())),
            "bme280": SimpleNamespace(BME280=Mock(return_value=self.bme)),
            "ltr559": SimpleNamespace(LTR559=Mock(return_value=self.light)),
            "ads1015": SimpleNamespace(ADS1015=Mock(return_value=self.gas)),
            "gpiod": SimpleNamespace(LineSettings=Mock()),
            "gpiod.line": SimpleNamespace(Direction=SimpleNamespace(OUTPUT=1), Value=self.gpio_values),
            "gpiodevice": SimpleNamespace(get_pin=Mock(return_value=(self.heater, 24))),
            "scd4x": SimpleNamespace(SCD4X=self.scd),
            "pms5003": SimpleNamespace(PMS5003=self.pm, ReadTimeoutError=TimeoutError,
                                       SerialTimeoutError=TimeoutError),
        }
        self.enterContext(patch.dict(sys.modules, drivers))
        self.clock = self.enterContext(patch.object(sensors, "time"))
        self.clock.monotonic.return_value = 0
        self.clock.time.return_value = 1000

    def gas_voltage(self, channel):
        """Simulate the voltage divider for a test resistance."""
        resistance = self.resistances[channel]
        return 3.3 * resistance / (56000 + resistance)

    def configured_manager(self, *, fast_inputs=False):
        """Use this test's sensor settings, including the normal PM timings."""
        return sensors.SensorManager(
            bme280=self.config["bme280"], scd41=self.config["scd41"],
            pms5003=self.config["pms5003"], fast_inputs=fast_inputs,
        )

    def manager(self, *, scd=False, pm=False):
        """Read synchronously without PM sleep or warm-up between test reads."""
        return sensors.SensorManager(
            bme280=self.config["bme280"],
            scd41=self.config["scd41"] | {"enabled": scd},
            pms5003=self.config["pms5003"] | {"enabled": pm, "pm_sleep_enabled": False, "pm_warmup_time": 0},
            fast_inputs=False,
        )
