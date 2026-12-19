#!/usr/bin/env python3
"""
CO2 Monitor - Main Application
Clean, modern environmental monitoring system
Hardware: Raspberry Pi Zero 2 W + Enviro+ + SCD41
"""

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

from sensors import SensorManager, SensorReport
from display import DisplayManager
from mqtt_manager import MQTTManager, MQTTSetupError
from settings import ConfigError, DEFAULT_CONFIG_PATH, load_config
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
    """Main application class"""

    INPUT_INTERVAL = 0.1
    REFRESH_INTERVAL = 1.0

    def __init__(self, config_path: str = DEFAULT_CONFIG_PATH):
        self.config = load_config(config_path)
        self.stopping = Event()

        # Components
        self.sensors: SensorManager | None = None
        self.display: DisplayManager | None = None
        self.mqtt: MQTTManager | None = None

        # Timing
        self.update_interval = self.config['general']['update_interval']
        self.display_cycle_time = self.config['display']['cycle_time']

        # Setup logging
        self._setup_logging()

        # Register signal handlers
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

    def _setup_logging(self):
        """Setup logging configuration"""
        log_level = getattr(logging, self.config['general']['log_level'])

        # Create logs directory if it doesn't exist
        Path("logs").mkdir(exist_ok=True)

        # Configure logging
        logging.basicConfig(
            level=log_level,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler('logs/co2_monitor.log'),
                logging.StreamHandler(sys.stdout)
            ]
        )

    def _signal_handler(self, signum, frame):
        """Handle shutdown signals"""
        logger.info(f"Received signal {signum}, shutting down...")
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

            # Initialise sensors
            logger.info("Initialising sensors...")
            addons = {name: self.config[name] for name in ("scd41", "pms5003")}
            self.sensors = SensorManager({
                **addons,
                "bme280": self.config["bme280"],
                "display": {key: display_settings[key] for key in ("enabled", "screens")},
            })

            # Initialise MQTT
            if self.config['mqtt']['enabled']:
                logger.info("Initialising MQTT...")
                report_settings = {name: {"enabled": section["enabled"]} for name, section in addons.items()}
                try:
                    self.mqtt = MQTTManager(self.config["mqtt"], SensorReport(report_settings), version)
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

        # Publish to MQTT
        if self.mqtt:
            self.mqtt.publish_data(data)

        # Optional: Log to file
        if self.config['logging']['enabled']:
            self._log_data(data)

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

    def _log_data(self, data: dict):
        """Log sensor data to file"""
        # TODO: Implement CSV or JSON logging if needed
        pass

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


def main():
    """Entry point"""

    try:
        app = Airsensor()
    except ConfigError as error:
        sys.exit(str(error))

    try:
        app.initialise()
        app.run()
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
