#!/usr/bin/env python3
"""Coordinate Airsensor startup, sampling, reporting and shutdown."""

import sys
import time
import signal
import logging
from collections.abc import Callable
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from dataclasses import replace
from math import isfinite
from pathlib import Path
from threading import Event

# Add src to path
sys.path.insert(0, str(Path(__file__).parent))

from display import DisplayManager
from mqtt_manager import MQTTManager, MQTTSetupError
from reporting import SensorReport
from sensors import SensorManager
from settings import ConfigError, load_config
from version import software_version

logger = logging.getLogger(__name__)


def next_deadline(previous: float, interval: float, now: float) -> float:
    """Keep a steady cadence without replaying missed cycles after a delay."""
    due = previous + interval
    return due if due > now else now + interval


class SamplingSchedule:
    """Keep at most one read in flight for a group of sensors."""

    def __init__(self, read: Callable, interval: float):
        self.read = read
        self.interval = interval
        self.next_read = time.monotonic()
        self.pending: Future | None = None

    def poll(self, executor: Executor, now: float):
        """Return a completed sample once, without waiting for hardware."""
        sample = None
        if self.pending is not None and self.pending.done():
            sample = self.pending.result()
            self.pending = None
        if self.pending is None and now >= self.next_read:
            self.pending = executor.submit(self.read)
            self.next_read = next_deadline(self.next_read, self.interval, now)
        return sample


class Airsensor:
    """Coordinate sensing and outputs using validated settings."""

    INPUT_INTERVAL = 0.1
    REFRESH_INTERVAL = 1.0

    def __init__(self, config: dict):
        self.config = config
        self.stopping = Event()

        # Components
        self.sensors: SensorManager | None = None
        self.display: DisplayManager | None = None
        self.mqtt: MQTTManager | None = None

        # Timing
        self.update_interval = config["general"]["update_interval"]
        self.display_cycle_time = config["display"]["cycle_time"]

    def handle_signal(self, signum, _frame):
        """Handle shutdown signals"""
        logger.info("Received signal %s, shutting down...", signum)
        self.stopping.set()

    def initialise(self):
        """Initialise all components"""
        version = software_version()
        print(f"Starting Airsensor {version}", flush=True)

        try:
            display_settings = self.config["display"]
            if display_settings["enabled"]:
                logger.info("Initialising display...")
                self.display = DisplayManager(display_settings)

            logger.info("Initialising sensors...")
            scd41 = self.config["scd41"]
            pms5003 = self.config["pms5003"]
            self.sensors = SensorManager(
                bme280=self.config["bme280"],
                scd41=scd41,
                pms5003=pms5003,
                fast_inputs=display_settings["enabled"] and len(display_settings["screens"]) > 1,
            )

            mqtt = self.config["mqtt"]
            if mqtt["enabled"]:
                logger.info("Initialising MQTT...")
                report = SensorReport(scd41_enabled=scd41["enabled"], pms5003_enabled=pms5003["enabled"])
                try:
                    self.mqtt = MQTTManager(mqtt, report, version)
                except MQTTSetupError as error:
                    logger.warning("MQTT disabled: %s", error)

            logger.info("Initialisation complete!")

        except BaseException:
            self.stop(raise_errors=False)
            raise

    def run(self):
        """Finish any active read before closing the hardware."""
        logger.info("Reporting every %ss, rotating the LCD every %ss",
                    self.update_interval, self.display_cycle_time)
        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                self._run_loop(executor)
        except KeyboardInterrupt:
            logger.info("Keyboard interrupt received")
        except BaseException:
            self.stop(raise_errors=False)
            raise
        self.stop()

    def _run_loop(self, executor: Executor):
        """Refresh the LCD independently of rotation, serial reads and reporting."""
        readings = SamplingSchedule(self.sensors.read_environment, self.REFRESH_INTERVAL)
        particles = SamplingSchedule(self.sensors.read_particles, self.update_interval)
        inputs = None
        if self.sensors.inputs:
            inputs = SamplingSchedule(self.sensors.read_inputs, self.INPUT_INTERVAL)

        latest = {}
        last_particles = {}
        pending_particles = {}
        next_screen = None
        next_refresh = time.monotonic()
        next_report = time.monotonic() + 10  # Let the sensors settle before the first publication.
        while not self.stopping.is_set():
            now = time.monotonic()
            controls = inputs.poll(executor, now) if inputs else None
            sample = readings.poll(executor, now)
            pm = particles.poll(executor, now)
            if sample is not None:
                latest.update(sample)
                if self.display and next_screen is None:
                    next_screen = now + self.display_cycle_time
            if pm:
                last_particles = pending_particles = pm

            if next_screen is not None:
                withdrawn = controls is not None and self.display.hand_withdrawn(controls.proximity)
                if withdrawn or (not self.display.hand_near and now >= next_screen):
                    self.display.next_screen()
                    next_screen = now + self.display_cycle_time
                    next_refresh = now
                if now >= next_refresh:
                    frame = latest | last_particles
                    if controls is not None:
                        frame["enviro"] = replace(frame["enviro"], lux=controls.lux)
                    self.display.update(frame)
                    next_refresh = next_deadline(next_refresh, self.REFRESH_INTERVAL, now)

            if now >= next_report and "enviro" in latest:
                self._publish(latest | pending_particles)
                next_report = now + self.update_interval
                pending_particles = {}

            self.stopping.wait(self.INPUT_INTERVAL)

    def _publish(self, data):
        """Log and publish only at the configured reporting interval."""
        self._log_readings(data)

        if self.mqtt:
            self.mqtt.publish_data(data)

    @staticmethod
    def _log_readings(data: dict):
        """Log available measurements, keeping gas resistance in kilohms."""
        def value(number, unit, decimals=0, scale=1):
            if number is None or not isfinite(number):
                return "--"
            return f"{number / scale:.{decimals}f} {unit}"

        scd = data.get("scd41")
        if scd:
            logger.info("SCD41: CO2 = %s, T = %s, RH = %s",
                        value(scd.co2, "ppm"), value(scd.temperature, "°C", 2), value(scd.humidity, "%", 2))

        pm = data.get("pms5003")
        if pm:
            logger.info("PMS5003: PM1 = %s, PM2.5 = %s, PM10 = %s",
                        value(pm.pm1, "µg/m³"), value(pm.pm25, "µg/m³"), value(pm.pm10, "µg/m³"))

        env = data.get("enviro")
        if env:
            logger.info("Enviro+: T = %s, RH = %s, P = %s, L = %s",
                        value(env.temperature, "°C", 2), value(env.humidity, "%", 2),
                        value(env.pressure, "hPa", 2), value(env.lux, "lux", 1))
            logger.info("MICS6814: Oxi = %s, Red = %s, NH3 = %s",
                        value(env.oxidising, "kΩ", 3, scale=1000), value(env.reducing, "kΩ", 3, scale=1000),
                        value(env.nh3, "kΩ", 3, scale=1000))

    def stop(self, *, raise_errors=True):
        """Attempt every close, then raise the first cleanup error if requested."""
        logger.info("Shutting down...")
        self.stopping.set()

        first_error = None
        for name, component in (("sensors", self.sensors), ("display", self.display), ("MQTT", self.mqtt)):
            if component is None:
                continue
            try:
                component.close()
            except Exception as error:
                logger.error("Error closing %s: %s", name, error)
                if first_error is None:
                    first_error = error

        if first_error is None:
            logger.info("Shutdown complete")
        elif raise_errors:
            raise first_error


def setup_logging(level: str):
    """Send diagnostics to the local log file and stdout."""
    Path("logs").mkdir(exist_ok=True)

    logging.basicConfig(
        level=level,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler('logs/co2_monitor.log'),
            logging.StreamHandler(sys.stdout)
        ]
    )


def main():
    """Entry point"""

    try:
        config = load_config()
    except ConfigError as error:
        sys.exit(str(error))

    setup_logging(config["general"]["log_level"])
    app = Airsensor(config)
    signal.signal(signal.SIGINT, app.handle_signal)
    signal.signal(signal.SIGTERM, app.handle_signal)

    try:
        app.initialise()
        app.run()
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
