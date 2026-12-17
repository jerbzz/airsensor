#!/usr/bin/env python3
"""
Sensor Manager - Handles all sensor interactions
Clean interface to read from SCD41 and Enviro+ sensors
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from importlib import reload
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class SCD41Data:
    co2: int  # ppm
    temperature: float | None  # °C
    humidity: float | None  # %
    timestamp: float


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
    cached: bool = False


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

    def read(self, data: EnviroData | None = None, **kwargs):
        """Fill a shared board sample or return an optional sensor's own reading."""
        if self.sensor is None:
            if time.monotonic() < self.retry_at:
                return None
            self._initialise()
            if self.sensor is None:
                return None

        try:
            if data is None:
                return self.sensor.read(**kwargs)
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

    SAMPLE_VALID_SECONDS = 10
    MEASUREMENT_TIMEOUT_SECONDS = 20
    SETTLING_SECONDS = 180

    def __init__(self, config: dict[str, Any]):
        from scd4x import SCD4X

        self.software_offset = config.get("temperature_offset", 4.0)
        self.latest = None
        self.valid_until = 0
        self.last_pressure = None
        self.sensor = SCD4X(quiet=False)
        try:
            self._log_calibration()
            self.sensor.set_altitude(config.get("altitude", 0))
            # The pinned driver does not wait for these compensation commands to finish.
            time.sleep(0.001)
            self.sensor.start_periodic_measurement()
            started_at = time.monotonic()
            self.measurement_deadline = started_at + self.MEASUREMENT_TIMEOUT_SECONDS
            self.settled_at = started_at + self.SETTLING_SECONDS
        except Exception:
            self.sensor.bus.close()
            raise

    def _log_calibration(self):
        """Read each setting independently while the sensor is idle."""
        try:
            offset = self.sensor.get_temperature_offset()
        except (OSError, ValueError) as error:
            logger.warning("Could not read SCD41 native temperature offset: %s", error)
        else:
            logger.info("SCD41 temperature offsets: native %.2f C, software %.2f C",
                        offset, self.software_offset)

        try:
            enabled = self.sensor.get_automatic_self_calibration_enabled()
        except (OSError, ValueError) as error:
            logger.warning("Could not read SCD41 automatic self-calibration (ASC): %s", error)
        else:
            logger.info("SCD41 automatic self-calibration (ASC): %s", "enabled" if enabled else "disabled")

    def read(self, *, pressure: float | None = None) -> SCD41Data | None:
        """Wait for the next cycle if the sensor is still preparing a sample."""
        # The SCD41 accepts whole hPa (Pa / 100), between 700 and 1200.
        # Missing and out-of-range readings leave the previous compensation intact.
        if pressure is not None and 700 <= pressure <= 1200:
            pressure_hpa = round(pressure)
            if pressure_hpa != self.last_pressure:
                self.sensor.set_ambient_pressure(pressure_hpa)
                time.sleep(0.001)
                self.last_pressure = pressure_hpa

        sample = self.sensor.measure(blocking=False)
        now = time.monotonic()
        if sample is None:
            if now >= self.measurement_deadline:
                raise TimeoutError(f"No new SCD41 measurement for {self.MEASUREMENT_TIMEOUT_SECONDS} seconds")
            return self.latest if now < self.valid_until else None

        co2, temperature, humidity, timestamp = sample
        settled = now >= self.settled_at
        self.latest = SCD41Data(
            co2=int(co2),
            temperature=temperature - self.software_offset if settled else None,
            humidity=humidity if settled else None,
            timestamp=timestamp,
        )
        # Allow two normal five-second cycles before discarding a stalled reading.
        self.valid_until = now + self.SAMPLE_VALID_SECONDS
        self.measurement_deadline = now + self.MEASUREMENT_TIMEOUT_SECONDS
        return self.latest

    def close(self):
        """Stop periodic measurements."""
        try:
            self.sensor.stop_periodic_measurement()
        finally:
            self.sensor.bus.close()


class PMS5003Sensor:
    """Read one new frame per cycle and keep the last sample for the LCD."""

    def __init__(self, config: dict[str, Any]):
        from pms5003 import PMS5003

        self.sleep_enabled = config.get("pm_sleep_enabled", True)
        self.warmup_seconds = config.get("pm_warmup_time", 30)
        self.sleep_seconds = config.get("pm_sleep_duration", 180)
        self.cached = PMS5003Data(cached=True)
        self.driver = PMS5003(device=config.get("serialport", "/dev/ttyS0"))
        # pms5003 1.0.1 owns both pins and the UART but has no public sleep or flush methods.
        self.port = self.driver._serial
        self.enable_pin = self.driver._pin_enable
        self.wake_at = None
        self.ready_at = time.monotonic() + self.warmup_seconds

    def read(self) -> PMS5003Data:
        """Wait for sleep and warm-up deadlines without pausing the application."""
        now = time.monotonic()
        if self.wake_at is not None:
            if now < self.wake_at:
                return self.cached
            self.driver.set_pin(self.enable_pin, True)
            self.wake_at = None
            self.ready_at = now + self.warmup_seconds

        if now < self.ready_at:
            return self.cached

        # Discard earlier cycles and warm-up frames before the driver validates the next frame.
        self.port.reset_input_buffer()
        frame = self.driver.read()
        sample = PMS5003Data(
            pm1=frame.pm_ug_per_m3(1.0),
            pm25=frame.pm_ug_per_m3(2.5),
            pm10=frame.pm_ug_per_m3(10),
            pm_timestamp=time.time(),
        )
        if self.sleep_enabled:
            self.driver.set_pin(self.enable_pin, False)
            self.wake_at = time.monotonic() + self.sleep_seconds
            self.cached = replace(sample, cached=True)
        return sample

    def close(self):
        """Release the UART even if the enable pin fails."""
        try:
            if self.sleep_enabled and self.wake_at is None:
                self.driver.set_pin(self.enable_pin, False)
        finally:
            self.port.close()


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
        """Refresh once because each Pimoroni getter would repeat the hardware read."""
        self.sensor.update_sensor()
        data.temperature = self.sensor.temperature
        data.humidity = self.sensor.humidity
        data.pressure = self.sensor.pressure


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
        data.oxidising = gas.oxidising
        data.reducing = gas.reducing
        data.nh3 = gas.nh3


class LTR559Sensor:
    """Ambient light and proximity on the Enviro+."""

    def __init__(self):
        from ltr559 import LTR559

        self.sensor = LTR559()

    def read_into(self, data: EnviroData) -> None:
        """Record light in lux and the raw proximity value."""
        self.sensor.update_sensor()
        data.lux = self.sensor.get_lux(passive=True)
        data.proximity = self.sensor.get_proximity(passive=True)


class EnviroSensor:
    """Collect independent onboard readings into one Enviro+ sample."""

    def __init__(self, *sensors: ManagedSensor):
        self.sensors = sensors

    def read(self, inputs: EnviroData | None = None) -> EnviroData:
        """Copy the last completed input sample before adding slower measurements."""
        data = replace(inputs) if inputs is not None else EnviroData()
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

        board = [
            ManagedSensor("BME280", BME280Sensor),
            ManagedSensor("MICS6814", MICS6814Sensor),
        ]
        light = ManagedSensor("LTR559", LTR559Sensor)
        display = config.get("display", {})
        self.inputs = None
        self.latest_inputs = None
        if display.get("enabled") and len(display.get("screens") or []) > 1:
            self.inputs = EnviroSensor(light)
        else:
            board.append(light)
        self.enviro = EnviroSensor(*board)

    def read_inputs(self) -> EnviroData:
        """Publish a whole snapshot so a simultaneous board read never sees half a sample."""
        self.latest_inputs = self.inputs.read()
        return self.latest_inputs

    def read_environment(self) -> dict[str, Any]:
        """Read the board and check whether the SCD41 has a new sample."""
        timestamp = time.time()
        enviro = self.enviro.read(self.latest_inputs)
        return {
            "timestamp": timestamp,
            "enviro": enviro,
            "scd41": self.scd41.read(pressure=enviro.pressure) if self.scd41 else None,
        }

    def read_particles(self) -> dict[str, PMS5003Data | None]:
        """A completed read with a missing sensor is distinct from a pending read."""
        return {"pms5003": self.pms5003.read() if self.pms5003 else None}

    def read_all(self) -> dict[str, Any]:
        """Collect both groups synchronously."""
        return self.read_environment() | self.read_particles()

    def close(self):
        """Clean shutdown of all sensors"""
        if self.scd41:
            self.scd41.close()

        if self.pms5003:
            self.pms5003.close()

        if self.inputs:
            self.inputs.close()
        self.enviro.close()
        logger.info("All sensors closed")


if __name__ == "__main__":
    print("Don't run this directly; use main.py.")
