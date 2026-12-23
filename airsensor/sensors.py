"""Read and manage the Enviro+, SCD41 and PMS5003 sensors."""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, TypedDict

logger = logging.getLogger(__name__)

# All acquisition times and expiry checks use the monotonic clock.
BOARD_VALID_SECONDS = 5
INPUT_VALID_SECONDS = 1
SCD41_VALID_SECONDS = 12


@dataclass
class SCD41Data:
    """One CO₂ sample with temperature and humidity available after settling."""

    co2: int  # ppm
    temperature: float | None  # °C
    humidity: float | None  # %
    acquired_at: float

    def is_current(self, now: float) -> bool:
        """Allow one missed five-second cycle plus two seconds for polling delays."""
        return now - self.acquired_at < SCD41_VALID_SECONDS


@dataclass
class EnviroData:
    """Readings from the onboard Enviro+ sensors."""

    # Temperature, humidity and pressure (BME280)
    temperature: float | None = None  # °C
    humidity: float | None = None  # %
    pressure: float | None = None  # hPa

    # Gas channel resistances in Ω (MICS6814)
    oxidising: float | None = None
    reducing: float | None = None
    nh3: float | None = None

    # Light (LTR559)
    lux: float | None = None
    proximity: int | None = None
    acquired_at: float | None = None
    lux_acquired_at: float | None = None


@dataclass
class PMS5003Data:
    """One particulate matter frame in µg/m³."""

    pm1: float | None = None
    pm25: float | None = None
    pm10: float | None = None
    acquired_at: float | None = None


class Readings(TypedDict, total=False):
    """An omitted group has no update. None explicitly marks an unavailable add-on."""

    enviro: EnviroData
    scd41: SCD41Data | None
    pms5003: PMS5003Data | None


def current_readings(latest: Readings, inputs: EnviroData | None, now: float) -> Readings:
    """Combine independently timed samples without modifying the originals."""
    board = latest.get("enviro")
    if board is None or board.acquired_at is None or now - board.acquired_at >= BOARD_VALID_SECONDS:
        board = EnviroData()

    if inputs is not None and inputs.acquired_at is not None and now - inputs.acquired_at < INPUT_VALID_SECONDS:
        board = replace(board, lux=inputs.lux, proximity=inputs.proximity, lux_acquired_at=inputs.acquired_at)

    scd = latest.get("scd41")
    return {"enviro": board, "scd41": scd if scd and scd.is_current(now) else None}


class ManagedSensor:
    """Recreate a failed driver on the first read after its retry deadline."""

    RETRY_SECONDS = 60

    def __init__(self, name: str, sensor_factory: Callable[[], Any]):
        self.name = name
        self.sensor_factory = sensor_factory
        self._sensor = None
        self.retry_at = 0
        self._initialise()

    def _initialise(self):
        try:
            self._sensor = self.sensor_factory()
        except Exception as exc:
            self._failed("initialise", exc)
        else:
            logger.info("%s %s", self.name, "reinitialised" if self.retry_at else "initialised")
            self.retry_at = 0

    def _failed(self, operation: str, exc: Exception):
        self.close()
        self.retry_at = time.monotonic() + self.RETRY_SECONDS
        logger.warning("Failed to %s %s: %s. Retrying in %ds",
                       operation, self.name, exc, self.RETRY_SECONDS,
                       exc_info=logger.isEnabledFor(logging.DEBUG))

    @property
    def initialised(self) -> bool:
        """A driver exists even while it is waiting for a measurement."""
        return self._sensor is not None

    def _ensure_driver(self) -> bool:
        """Retry a failed driver on the first read at or after its deadline."""
        if not self.initialised and time.monotonic() >= self.retry_at:
            logger.debug("Retrying %s initialisation", self.name)
            self._initialise()
        return self.initialised

    def read(self, **kwargs):
        """Return an independent sample, or None while waiting or offline."""
        if not self._ensure_driver():
            return None

        try:
            return self._sensor.read(**kwargs)
        except Exception as exc:
            self._failed("read", exc)
            return None

    def read_into(self, data: EnviroData) -> None:
        """Keep fields already written to the board sample if a later read fails."""
        if not self._ensure_driver():
            return

        try:
            self._sensor.read_into(data)
        except Exception as exc:
            self._failed("read", exc)

    def close(self):
        """Release the driver even when the disconnected device cannot respond."""
        close = getattr(self._sensor, "close", None)
        self._sensor = None
        if close is not None:
            try:
                close()
            except Exception as exc:
                logger.warning("Error closing %s: %s", self.name, exc)


class SCD41Sensor:
    """SCD41 CO2 sensor interface."""

    MEASUREMENT_TIMEOUT_SECONDS = 20
    SETTLING_SECONDS = 180

    def __init__(self, config: dict[str, Any]):
        from scd4x import SCD4X

        temperature_offset = config["temperature_offset"]
        self.latest = None
        self.expired = False
        self.last_pressure = None
        self.sensor = SCD4X(quiet=False)
        try:
            # The pinned driver does not wait for these compensation commands to finish.
            self.sensor.set_temperature_offset(temperature_offset)
            time.sleep(0.001)
            self.sensor.set_altitude(config["altitude"])
            time.sleep(0.001)
            logger.debug("SCD41 temperature offset %s°C, altitude %sm", temperature_offset, config["altitude"])
            self._log_asc()
            self.sensor.start_periodic_measurement()
            started_at = time.monotonic()
            self.measurement_deadline = started_at + self.MEASUREMENT_TIMEOUT_SECONDS
            self.settled_at = started_at + self.SETTLING_SECONDS
            logger.info("SCD41 periodic measurement started, settling for %ds", self.SETTLING_SECONDS)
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
                logger.debug("SCD41 ambient pressure updated to %d hPa", pressure_hpa)

        sample = self.sensor.measure(blocking=False)
        now = time.monotonic()
        if sample is None:
            if now >= self.measurement_deadline:
                raise TimeoutError(f"No new SCD41 measurement for {self.MEASUREMENT_TIMEOUT_SECONDS} seconds")
            if self.latest is not None and not self.latest.is_current(now):
                logger.warning("SCD41 measurement expired after %ds", SCD41_VALID_SECONDS)
                self.latest = None
                self.expired = True
            return self.latest

        co2, temperature, humidity, _ = sample
        if self.expired:
            logger.info("SCD41 measurements resumed")
            self.expired = False
        elif self.latest is None:
            logger.debug("First SCD41 CO2 measurement received")
        if self.settled_at is not None and now >= self.settled_at:
            logger.info("SCD41 thermal settling complete")
            self.settled_at = None
        settled = self.settled_at is None
        self.latest = SCD41Data(
            co2=int(co2),
            temperature=temperature if settled else None,
            humidity=humidity if settled else None,
            acquired_at=now,
        )
        self.measurement_deadline = now + self.MEASUREMENT_TIMEOUT_SECONDS
        return self.latest

    def close(self):
        """Stop periodic measurements."""
        try:
            self.sensor.stop_periodic_measurement()
        finally:
            self.sensor.bus.close()


class PMS5003Sensor:
    """Read one new frame per cycle when the sensor is ready."""

    def __init__(self, config: dict[str, Any]):
        from pms5003 import PMS5003

        self.sleep_enabled = config["pm_sleep_enabled"]
        self.warmup_seconds = config["pm_warmup_time"]
        self.sleep_seconds = config["pm_sleep_duration"]
        self.driver = PMS5003(device=config["serialport"])
        # pms5003 1.0.1 owns both pins and the UART but has no public sleep or flush methods.
        self.port = self.driver._serial
        self.enable_pin = self.driver._pin_enable
        self.wake_at = None
        self.ready_at = time.monotonic() + self.warmup_seconds
        logger.debug("PMS5003 warming up for %ss", self.warmup_seconds)

    def read(self) -> PMS5003Data | None:
        """Wait for sleep and warm-up deadlines without pausing the application."""
        now = time.monotonic()
        if self.wake_at is not None:
            if now < self.wake_at:
                return None
            self.driver.set_pin(self.enable_pin, True)
            self.wake_at = None
            self.ready_at = now + self.warmup_seconds
            logger.debug("PMS5003 waking, warming up for %ss", self.warmup_seconds)

        if now < self.ready_at:
            return None

        # Discard earlier cycles and warm-up frames before the driver validates the next frame.
        logger.debug("PMS5003 reading a fresh frame")
        self.port.reset_input_buffer()
        frame = self.driver.read()
        sample = PMS5003Data(
            pm1=frame.pm_ug_per_m3(1.0),
            pm25=frame.pm_ug_per_m3(2.5),
            pm10=frame.pm_ug_per_m3(10),
            acquired_at=time.monotonic(),
        )
        if self.sleep_enabled:
            self.driver.set_pin(self.enable_pin, False)
            self.wake_at = time.monotonic() + self.sleep_seconds
            logger.debug("PMS5003 sleeping for %ss", self.sleep_seconds)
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

    def read(self) -> EnviroData:
        """Count time spent waiting on any onboard driver towards the sample age."""
        data = EnviroData(acquired_at=time.monotonic())
        for sensor in self.sensors:
            sensor.read_into(data)
        return data

    def close(self):
        """Release all onboard drivers."""
        for sensor in self.sensors:
            sensor.close()


class SensorManager:
    """Coordinate the configured sensor groups."""

    def __init__(self, *, bme280: dict, scd41: dict, pms5003: dict, fast_inputs: bool):
        bme_offset = bme280["temperature_offset"]
        self.scd41 = None
        self.pms5003 = None
        if scd41["enabled"]:
            self.scd41 = ManagedSensor("SCD41", partial(SCD41Sensor, scd41))
        if pms5003["enabled"]:
            self.pms5003 = ManagedSensor("PMS5003", partial(PMS5003Sensor, pms5003))

        board = [
            ManagedSensor("BME280", partial(BME280Sensor, bme_offset)),
            ManagedSensor("MICS6814", MICS6814Sensor),
        ]
        light = ManagedSensor("LTR559", LTR559Sensor)
        self.inputs = None
        if fast_inputs:
            self.inputs = EnviroSensor(light)
        else:
            board.append(light)
        self.enviro = EnviroSensor(*board)

    def read_inputs(self) -> EnviroData:
        """Read light and proximity independently of the slower board sensors."""
        return self.inputs.read()

    def read_environment(self) -> Readings:
        """Read the board and check whether the SCD41 has a new sample."""
        enviro = self.enviro.read()
        return {
            "enviro": enviro,
            "scd41": self.scd41.read(pressure=enviro.pressure) if self.scd41 else None,
        }

    def read_particles(self) -> Readings:
        """Omit the update while waiting. An explicit None reports a sensor outage."""
        if self.pms5003 is None:
            return {"pms5003": None}
        sample = self.pms5003.read()
        if sample is None and self.pms5003.initialised:
            return {}
        return {"pms5003": sample}

    def read_all(self) -> Readings:
        """Read each group once and apply the same expiry rules as the main loop."""
        environment = self.read_environment()
        particles = self.read_particles()
        inputs = self.read_inputs() if self.inputs else None
        return current_readings(environment, inputs, time.monotonic()) | particles

    def close(self):
        """Release each configured sensor group."""
        for sensor in (self.scd41, self.pms5003, self.inputs, self.enviro):
            if sensor is not None:
                sensor.close()
        logger.info("All sensors closed")
