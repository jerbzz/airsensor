#!/usr/bin/env python3
"""
Sensor Manager - Handles all sensor interactions
Clean interface to read from SCD41 and Enviro+ sensors
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from importlib import reload
from typing import Any

import RPi.GPIO as GPIO

logger = logging.getLogger(__name__)

# GPIO pins for PM sensor on Enviro+
PM_ENABLE_PIN = 22  # Controls sleep/wake
PM_RESET_PIN = 27   # Reset pin

@dataclass
class SCD41Data:
    co2: int  # ppm
    temperature: float  # °C
    humidity: float  # %
    timestamp: int


@dataclass
class EnviroData:
    """Data from Enviro+ sensors"""
    # Temperature & Humidity (BME280)
    temperature: float | None = None  # °C
    humidity: float | None = None  # %
    pressure: float | None = None  # hPa

    # Gas Sensors (MICS6814)
    oxidising: float | None = None  # Ohms
    reducing: float | None = None  # Ohms
    nh3: float | None = None  # Ohms

    # Light (LTR559)
    lux: float | None = None
    proximity: int | None = None

    # Noise
    noise_level: float | None = None  # dB

@dataclass
class PMS5003Data:

    # Particulate Matter
    pm1: float | None = None  # μg/m³
    pm25: float | None = None  # μg/m³
    pm10: float | None = None  # μg/m³
    pm_timestamp: float | None = None  # When PM data was last updated


class ManagedSensor:
    """Recreate a failed driver on the first read after its retry deadline."""

    RETRY_SECONDS = 60

    def __init__(self, name: str, sensor_factory: Callable[[], Any]):
        self.name = name
        self.sensor_factory = sensor_factory
        self.sensor = None
        self.retry_at = 0
        self._initialise()

    def _initialise(self):
        try:
            self.sensor = self.sensor_factory()
        except Exception as exc:
            self._failed("initialise", exc)

    def _failed(self, operation: str, exc: Exception):
        self.close()
        self.retry_at = time.monotonic() + self.RETRY_SECONDS
        logger.warning("Failed to %s %s: %s. Retrying in %ds",
                       operation, self.name, exc, self.RETRY_SECONDS)

    def read(self, data: EnviroData | None = None):
        """Fill a shared board sample or return an optional sensor's own reading."""
        if self.sensor is None:
            if time.monotonic() < self.retry_at:
                return None
            self._initialise()
            if self.sensor is None:
                return None

        try:
            if data is None:
                return self.sensor.read()
            self.sensor.read_into(data)
        except Exception as exc:
            self._failed("read", exc)
        return None

    def close(self):
        """Release the driver even when the disconnected device cannot respond."""
        close = getattr(self.sensor, "close", None)
        self.sensor = None
        if close is not None:
            try:
                close()
            except Exception as exc:
                logger.warning("Error closing %s: %s", self.name, exc)


class SCD41Sensor:
    """SCD41 CO2 sensor interface."""

    def __init__(self, config: dict[str, Any]):
        from scd4x import SCD4X

        self.config = config
        self.sensor = SCD4X(quiet=False)
        try:
            self.sensor.set_ambient_pressure(config.get("altitude", 0))
            self.sensor.start_periodic_measurement()
        except Exception:
            self.sensor.bus.close()
            raise

    def read(self) -> SCD41Data | None:
        """Wait for the next cycle if the sensor is still preparing a sample."""
        sample = self.sensor.measure(blocking=False)
        if sample is None:
            return None

        co2, temperature, humidity, timestamp = sample
        return SCD41Data(
            co2=int(co2),
            temperature=round(temperature - self.config.get("temperature_offset", 4.0), 1),
            humidity=round(humidity, 1),
            timestamp=timestamp,
        )

    def close(self):
        """Stop periodic measurements."""
        try:
            self.sensor.stop_periodic_measurement()
        finally:
            self.sensor.bus.close()


class PMS5003Sensor:
    """PMS5003 Particulate Sensor Interface with Sleep/Wake Management"""

    def __init__(self, config: dict[str, Any]):
        from pms5003 import PMS5003

        self.gpio_enabled = False

        # Sleep/wake configuration
        self.sleep_enabled = config.get('pm_sleep_enabled', True)
        self.warmup_seconds = config.get('pm_warmup_time', 30)
        self.sleep_seconds = config.get('pm_sleep_duration', 180)

        # State tracking
        self.last_wake_time = 0  # When we last woke the sensor
        self.last_read_time = 0  # When we last successfully read
        self.is_awake = False

        # Cached values (returned when sleeping)
        self.cached_pm1 = None
        self.cached_pm25 = None
        self.cached_pm10 = None

        if self.sleep_enabled:
            try:
                GPIO.setmode(GPIO.BCM)
                GPIO.setwarnings(False)
                GPIO.setup(PM_ENABLE_PIN, GPIO.OUT)
                GPIO.output(PM_ENABLE_PIN, GPIO.HIGH)
                self.gpio_enabled = True
                self.is_awake = True
                self.last_wake_time = time.time()
            except Exception as exc:
                logger.warning("PM power control unavailable: %s", exc)

        try:
            self.pms5003 = PMS5003(device=config.get("serialport", "/dev/ttyS0"))
        except Exception:
            self._sleep()
            raise

    def read(self) -> PMS5003Data:
        """
        Read PM sensor data.
        Returns cached values if sensor is sleeping or warming up.
        """
        data = PMS5003Data()

        # Always return cached values initially
        data.pm1 = self.cached_pm1
        data.pm25 = self.cached_pm25
        data.pm10 = self.cached_pm10
        data.pm_timestamp = self.last_read_time if self.last_read_time > 0 else None

        # If sleep management disabled, always try to read
        if not self.sleep_enabled:
            return self._attempt_read(data)

        # Sleep management enabled - check if we should read
        current_time = time.time()

        # Determine if it's time to wake and read
        if self.last_read_time == 0:
            # Never read before - read now
            should_read = True
        else:
            # Check if enough time has passed since last read
            time_since_read = current_time - self.last_read_time
            should_read = time_since_read >= self.sleep_seconds

        if not should_read:
            # Not time yet - keep sleeping, return cached values
            if self.gpio_enabled and self.last_read_time > 0:
                time_until_wake = self.sleep_seconds - (current_time - self.last_read_time)
                logger.debug(f"PM sensor sleeping ({time_until_wake:.0f}s until wake)")
            return data

        # Time to read - ensure sensor is awake and warmed up
        if not self._ensure_awake():
            # Still warming up - return cached values
            return data

        # Sensor is ready - attempt read
        result = self._attempt_read(data)

        # Put sensor back to sleep
        self._sleep()
        return result

    def _ensure_awake(self) -> bool:
        """
        Ensure sensor is awake and warmed up.
        Returns True if ready to read, False if still warming up.
        """
        if not self.gpio_enabled:
            # No GPIO control - always ready
            return True

        current_time = time.time()

        # Check if already awake
        if self.is_awake:
            # Check if warmup complete
            time_awake = current_time - self.last_wake_time
            if time_awake < self.warmup_seconds:
                logger.debug(f"PM sensor warming up ({time_awake:.0f}/{self.warmup_seconds}s)")
                return False
            # Warmup complete
            return True

        GPIO.output(PM_ENABLE_PIN, GPIO.HIGH)
        self.is_awake = True
        self.last_wake_time = current_time
        return False

    def _attempt_read(self, data: PMS5003Data) -> PMS5003Data:
        """Let the manager handle a failed read without delaying other sensors."""
        pm_data = self.pms5003.read()
        self.cached_pm1 = data.pm1 = pm_data.pm_ug_per_m3(1.0)
        self.cached_pm25 = data.pm25 = pm_data.pm_ug_per_m3(2.5)
        self.cached_pm10 = data.pm10 = pm_data.pm_ug_per_m3(10)
        self.last_read_time = data.pm_timestamp = time.time()
        return data

    def _sleep(self):
        """Put sensor to sleep to save power."""
        if self.gpio_enabled and self.is_awake:
            GPIO.output(PM_ENABLE_PIN, GPIO.LOW)
            self.is_awake = False

    def close(self):
        """Put the sensor to sleep if power control is enabled."""
        self._sleep()


class BME280Sensor:
    """Temperature, humidity and pressure on the Enviro+."""

    def __init__(self):
        from bme280 import BME280
        from smbus2 import SMBus

        self.bus = SMBus(1)
        try:
            self.sensor = BME280(i2c_dev=self.bus)
        except Exception:
            self.bus.close()
            raise

    def close(self):
        """Release this driver's I2C handle before a retry."""
        self.bus.close()

    def read_into(self, data: EnviroData) -> None:
        """Keep completed measurements if a later read fails."""
        data.temperature = round(self.sensor.get_temperature(), 1)
        data.humidity = round(self.sensor.get_humidity(), 1)
        data.pressure = round(self.sensor.get_pressure(), 1)


class MICS6814Sensor:
    """Gas resistance channels on the Enviro+."""

    def __init__(self):
        from enviroplus import gas

        if not gas.available():
            # Enviro+ 1.0.2 caches failed setup at module level. Reset it for the next retry.
            reload(gas)
            raise OSError("Gas sensor unavailable")
        self.sensor = gas

    def read_into(self, data: EnviroData) -> None:
        """Record each resistance in ohms."""
        gas = self.sensor.read_all()
        data.oxidising = round(gas.oxidising, 0)
        data.reducing = round(gas.reducing, 0)
        data.nh3 = round(gas.nh3, 0)


class LTR559Sensor:
    """Ambient light and proximity on the Enviro+."""

    def __init__(self):
        from ltr559 import LTR559

        self.sensor = LTR559()

    def read_into(self, data: EnviroData) -> None:
        """Record light in lux and the raw proximity value."""
        data.lux = round(self.sensor.get_lux(), 1)
        data.proximity = self.sensor.get_proximity()


class EnviroSensor:
    """Collect independent onboard readings into one Enviro+ sample."""

    def __init__(self):
        self.sensors = (
            ManagedSensor("BME280", BME280Sensor),
            ManagedSensor("MICS6814", MICS6814Sensor),
            ManagedSensor("LTR559", LTR559Sensor),
        )

    def read(self) -> EnviroData:
        """Start a fresh sample so failed readings never reuse old values."""
        data = EnviroData()
        for sensor in self.sensors:
            sensor.read(data)
        return data

    def close(self):
        """Release all onboard drivers."""
        for sensor in self.sensors:
            sensor.close()


class SensorManager:
    """Manages all sensors"""

    def __init__(self, config: dict[str, Any]):
        scd = config.get("scd41", {})
        pm = config.get("pms5003", {})
        self.scd41 = None
        self.pms5003 = None
        if scd.get("enabled", True):
            self.scd41 = ManagedSensor("SCD41", partial(SCD41Sensor, scd))
        if pm.get("enabled", True):
            self.pms5003 = ManagedSensor("PMS5003", partial(PMS5003Sensor, pm))
        self.enviro = EnviroSensor()

    def read_all(self) -> dict[str, Any]:
        """Read all sensors and return combined data"""
        data = {
            'scd41': None,
            'pms5003': None,
            'enviro': None,
            'timestamp': time.time()
        }

        data['enviro'] = self.enviro.read()

        if self.scd41:
            data['scd41'] = self.scd41.read()

        if self.pms5003:
            data['pms5003'] = self.pms5003.read()

        return data

    def close(self):
        """Clean shutdown of all sensors"""
        if self.scd41:
            self.scd41.close()

        if self.pms5003:
            self.pms5003.close()

        self.enviro.close()
        logger.info("All sensors closed")


if __name__ == "__main__":
    print("Don't run this directly; use main.py.")
