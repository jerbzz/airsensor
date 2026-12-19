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
from math import isfinite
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


@dataclass(frozen=True)
class Measurement:
    """Describe a reported field and the sample that supplies it."""

    key: str
    name: str
    unit: str
    device_class: str | None = None
    icon: str | None = None
    availability: str | None = None
    diagnostic_id: str | None = None
    source: str = "enviro"
    field: str | None = None
    digits: int | None = 2
    display_precision: int | None = None
    enabled: bool = True


class SensorReport:
    """Select and prepare the configured sensor measurements for reporting."""

    def __init__(self, config: dict[str, Any]):
        definitions = tuple(self._measurements(config["scd41"]["enabled"], config["pms5003"]["enabled"]))
        self.measurements = tuple(item for item in definitions if item.enabled)
        # Include disabled groups so previously discovered entities still go offline.
        self.availability_topics = tuple(dict.fromkeys(item.availability for item in definitions if item.availability))
        self._enabled_groups = {item.availability: item.source for item in self.measurements if item.availability}

    @staticmethod
    def _measurements(scd41, pms5003):
        """Keep the existing entity identifiers, topics and discovery order."""
        yield Measurement("co2", "CO2", "ppm", "carbon_dioxide", "mdi:molecule-co2",
                          availability="scd41/availability", source="scd41", enabled=scd41)

        for key, name, unit in (("temperature", "Temperature", "°C"), ("humidity", "Humidity", "%")):
            yield Measurement(key, name, unit, key, source="scd41", availability=f"scd41/{key}/availability",
                              display_precision=1, enabled=scd41)
            yield Measurement(key, name, unit, key, display_precision=1, enabled=not scd41)

        if scd41:
            yield Measurement("temperature_diagnostic", "Temperature (BME280)", "°C", "temperature",
                              field="temperature", diagnostic_id="airsensor_temp_diagnostic", display_precision=1)
            yield Measurement("humidity_diagnostic", "Humidity (BME280)", "%", "humidity",
                              field="humidity", diagnostic_id="airsensor_humidity_diagnostic", display_precision=1)

        yield Measurement("pressure", "Pressure", "hPa", "pressure", display_precision=1)
        for key, name in (("pm1", "PM1"), ("pm25", "PM2.5"), ("pm10", "PM10")):
            yield Measurement(key, name, "μg/m³", key, "mdi:smoke",
                              availability="pms5003/availability", source="pms5003", enabled=pms5003)

        yield Measurement("lux", "Light Level", "lx", "illuminance", digits=1)
        yield Measurement("oxi", "Oxidising Gases", "Ω", icon="mdi:molecule", field="oxidising", digits=None)
        yield Measurement("red", "Reducing Gases", "Ω", icon="mdi:molecule", field="reducing", digits=None)
        yield Measurement("nh3", "Ammonia", "Ω", icon="mdi:molecule", digits=None)

    def prepare(self, data):
        """Return measurements and readiness, omitting groups still waiting for a new sample."""
        availability = {
            topic: False for topic in self.availability_topics
            if topic not in self._enabled_groups or self._enabled_groups[topic] in data
        }

        pm = data.get("pms5003")
        if pm is not None and (pm.cached or (pm.pm1 is None and pm.pm25 is None and pm.pm10 is None)):
            for topic, source in self._enabled_groups.items():
                if source == "pms5003":
                    availability.pop(topic, None)

        values = {}
        for measurement in self.measurements:
            topic = measurement.availability
            if topic and topic not in availability:
                continue
            value = getattr(data.get(measurement.source), measurement.field or measurement.key, None)
            if value is None or not isfinite(value):
                values[measurement] = None
            else:
                values[measurement] = round(value, measurement.digits)
                if topic:
                    availability[topic] = True
        return values, availability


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

        temperature_offset = config.get("temperature_offset", 6.5)
        self.latest = None
        self.valid_until = 0
        self.last_pressure = None
        self.sensor = SCD4X(quiet=False)
        try:
            # The pinned driver does not wait for these compensation commands to finish.
            self.sensor.set_temperature_offset(temperature_offset)
            time.sleep(0.001)
            self.sensor.set_altitude(config.get("altitude", 0))
            time.sleep(0.001)
            self._log_asc()
            self.sensor.start_periodic_measurement()
            started_at = time.monotonic()
            self.measurement_deadline = started_at + self.MEASUREMENT_TIMEOUT_SECONDS
            self.settled_at = started_at + self.SETTLING_SECONDS
        except Exception:
            self.sensor.bus.close()
            raise

    def _log_asc(self):
        """Read automatic self-calibration status while the sensor is idle."""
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
            temperature=temperature if settled else None,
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

    def __init__(self, temperature_offset: float):
        from bme280 import BME280
        from smbus2 import SMBus

        self.temperature_offset = temperature_offset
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
        temperature = self.sensor.temperature
        data.temperature = temperature - self.temperature_offset if temperature is not None else None
        data.humidity = self.sensor.humidity
        data.pressure = self.sensor.pressure


class MICS6814Sensor:
    """Gas resistance channels on the Enviro+."""

    SUPPLY_VOLTAGE = 3.3
    LOAD_RESISTANCE = 56000

    def __init__(self):
        from ads1015 import ADS1015
        from gpiod import LineSettings
        from gpiod.line import Direction, Value
        from gpiodevice import get_pin
        from smbus2 import SMBus

        self.bus = SMBus(1)
        try:
            self.adc = ADS1015(i2c_addr=0x49, i2c_dev=self.bus)
            chip = self.adc.detect_chip_type()
            self.adc.set_mode("single")
            self.adc.set_programmable_gain(6.144)
            self.adc.set_sample_rate(128 if chip == "ADS1115" else 1600)
            settings = LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE)
            try:
                self.heater, self.heater_offset = get_pin("GPIO24", "Airsensor gas", settings)
            except SystemExit as exc:
                # gpiodevice exits if the pin cannot be found; allow ManagedSensor to retry.
                raise OSError(f"Gas heater unavailable: {exc}") from exc
        except Exception:
            self.bus.close()
            raise

    def _resistance(self, channel: str) -> float | None:
        voltage = self.adc.get_voltage(channel)
        if not 0 < voltage < self.SUPPLY_VOLTAGE:
            return None
        # The sensor and 56 kOhm load form a potential divider.
        return self.LOAD_RESISTANCE * voltage / (self.SUPPLY_VOLTAGE - voltage)

    def read_into(self, data: EnviroData) -> None:
        """Record each resistance in ohms."""
        data.oxidising = self._resistance("in0/gnd")
        data.reducing = self._resistance("in1/gnd")
        data.nh3 = self._resistance("in2/gnd")

    def close(self):
        """Switch off the heater and release the GPIO and I2C handles."""
        from gpiod.line import Value

        try:
            try:
                self.heater.set_value(self.heater_offset, Value.INACTIVE)
            finally:
                self.heater.release()
        finally:
            self.bus.close()


class LTR559Sensor:
    """Ambient light and proximity on the Enviro+."""

    def __init__(self):
        from ltr559 import LTR559
        from smbus2 import SMBus

        self.bus = SMBus(1)
        try:
            self.sensor = LTR559(i2c_dev=self.bus)
        except Exception:
            self.bus.close()
            raise

    def close(self):
        """Release this driver's I2C handle before a retry."""
        self.bus.close()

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
        bme_offset = config.get("bme280", {}).get("temperature_offset", 9.7)
        self.scd41 = None
        self.pms5003 = None
        if scd.get("enabled", True):
            self.scd41 = ManagedSensor("SCD41", partial(SCD41Sensor, scd))
        if pm.get("enabled", True):
            self.pms5003 = ManagedSensor("PMS5003", partial(PMS5003Sensor, pm))

        board = [
            ManagedSensor("BME280", partial(BME280Sensor, bme_offset)),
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
