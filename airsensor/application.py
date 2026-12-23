"""Coordinate Airsensor startup, sampling, reporting and shutdown."""

import argparse
import sys
import time
import signal
import logging
import subprocess
from collections.abc import Callable
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from math import isfinite
from threading import Event

from airsensor.display import DisplayManager
from airsensor.mqtt_manager import MQTTManager, MQTTSetupError
from airsensor.reporting import SensorReport
from airsensor.sensors import BOARD_VALID_SECONDS, INPUT_VALID_SECONDS, Readings, SensorManager, current_readings
from airsensor.settings import DEFAULT_CONFIG_PATH, ConfigError, load_config
from airsensor.version import software_version

logger = logging.getLogger(__name__)


def next_deadline(previous: float, interval: float, now: float) -> float:
    """Keep a steady cadence without replaying missed cycles after a delay."""
    due = previous + interval
    return due if due > now else now + interval


class SamplingSchedule:
    """Keep at most one read in flight for a group of sensors."""

    def __init__(self, name: str, read: Callable, interval: float, warn_after: float):
        self.name = name
        self.warn_after = warn_after
        self.warned = False
        self.submitted_at = 0.0
        self.read = read
        self.interval = interval
        self.next_read = time.monotonic()
        self.pending: Future | None = None

    def poll(self, executor: Executor, now: float):
        """Return a completed sample once, without waiting for hardware."""
        sample = None
        if self.pending is not None:
            elapsed = now - self.submitted_at
            if not self.pending.done():
                if not self.warned and elapsed >= self.warn_after:
                    logger.warning("%s read pending for %.1fs", self.name, elapsed)
                    self.warned = True
                return None

            sample = self.pending.result()
            self.pending = None
            if self.warned:
                logger.info("%s read completed after %.1fs", self.name, elapsed)
                self.warned = False

        if now >= self.next_read:
            self.submitted_at = now
            self.pending = executor.submit(self.read)
            self.next_read = next_deadline(self.next_read, self.interval, now)
        return sample


class Airsensor:
    """Coordinate sensing and outputs using validated settings."""

    INPUT_INTERVAL = 0.1
    ENVIRONMENT_INTERVAL = 1.0
    PM_READ_WARNING_SECONDS = 10

    def __init__(self, config: dict):
        self.config = config
        self.stopping = Event()
        self.shutdown_request = Event()

        # Components
        self.sensors: SensorManager | None = None
        self.display: DisplayManager | None = None
        self.mqtt: MQTTManager | None = None

        self.update_interval = config["general"]["update_interval"]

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
            scd41 = self.config["scd41"]
            pms5003 = self.config["pms5003"]
            if display_settings["enabled"]:
                self.display = DisplayManager(display_settings, version=version, scd41_enabled=scd41["enabled"],
                                              pms5003_enabled=pms5003["enabled"])

            self.sensors = SensorManager(
                bme280=self.config["bme280"],
                scd41=scd41,
                pms5003=pms5003,
                fast_inputs=display_settings["enabled"] and len(display_settings["screens"]) > 1,
            )

            mqtt = self.config["mqtt"]
            if mqtt["enabled"]:
                report = SensorReport(scd41_enabled=scd41["enabled"], pms5003_enabled=pms5003["enabled"])
                try:
                    rotation = self.display.rotation if self.display and len(display_settings["screens"]) > 1 else None
                    self.mqtt = MQTTManager(mqtt, report, version, rotation=rotation,
                                            shutdown_request=self.shutdown_request)
                except MQTTSetupError as error:
                    logger.warning("MQTT disabled: %s", error)

            logger.info("Initialisation complete")

        except BaseException:
            self.stop(raise_errors=False)
            raise

    def run(self):
        """Finish any active read before closing the hardware."""
        logger.info("Reporting every %ss", self.update_interval)
        try:
            # One worker per sampling group keeps fast inputs responsive during two slow reads.
            with ThreadPoolExecutor(max_workers=3) as executor:
                self._run_loop(executor)
        except KeyboardInterrupt:
            logger.info("Keyboard interrupt received")
        except BaseException:
            self.stop(raise_errors=False)
            raise
        self.stop()

    def _run_loop(self, executor: Executor):
        """Refresh the LCD independently of rotation, serial reads and reporting."""
        readings = SamplingSchedule("Environment", self.sensors.read_environment,
                                    self.ENVIRONMENT_INTERVAL, BOARD_VALID_SECONDS)
        particles = None
        if self.sensors.pms5003 is not None:
            particles = SamplingSchedule("PMS5003", self.sensors.read_particles,
                                         self.update_interval, self.PM_READ_WARNING_SECONDS)
        inputs = None
        if self.sensors.inputs:
            inputs = SamplingSchedule("Light and proximity", self.sensors.read_inputs,
                                      self.INPUT_INTERVAL, INPUT_VALID_SECONDS)

        latest: Readings = {}
        latest_inputs = None
        latest_pm = None
        pm_pending = False
        display_ready = False
        if self.display:
            self.display.start_refresh(time.monotonic())
        next_report = time.monotonic() + 10  # Let the sensors settle before the first publication.
        while not self.stopping.is_set():
            if self.shutdown_request.is_set() and self._power_off():
                return
            now = time.monotonic()
            new_inputs = inputs.poll(executor, now) if inputs else None
            sample = readings.poll(executor, now)
            pm = particles.poll(executor, now) if particles else None
            if new_inputs is not None:
                latest_inputs = new_inputs
            if sample is not None:
                latest = sample
            if pm is not None and "pms5003" in pm:
                latest_pm = pm["pms5003"]
                pm_pending = True

            current = current_readings(latest, latest_inputs, now)
            # Leave the startup screen on the first result or at the first report deadline.
            if latest or latest_inputs is not None or latest_pm is not None or now >= next_report:
                display_ready = True
            controls = current["enviro"] if inputs else None
            if self.display and display_ready and self.display.poll_refresh(now, controls):
                self.display.update(current | {"pms5003": latest_pm})

            if now >= next_report:
                if pm_pending:
                    current["pms5003"] = latest_pm
                self._publish(current)
                next_report = next_deadline(next_report, self.update_interval, now)
                pm_pending = False

            self.stopping.wait(self.INPUT_INTERVAL)

    def _power_off(self) -> bool:
        """Request an orderly shutdown on the main thread. Keep sensing if denied."""
        logger.info("Received MQTT power-off request")
        try:
            subprocess.run(["/usr/bin/systemctl", "--no-ask-password", "poweroff"], check=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as error:
            logger.error("Power-off failed: %s", error)
            self.shutdown_request.clear()
            return False

        self.stopping.set()
        if self.display:
            try:
                self.display.show_shutdown()
                time.sleep(2)  # Keep the message visible before close() blanks the LCD.
            except Exception:
                logger.exception("Failed to display shutdown message")
        return True

    def _publish(self, data: Readings):
        """Log and publish only at the configured reporting interval."""
        self._log_readings(data)

        if self.mqtt:
            self.mqtt.publish_data(data)

    @staticmethod
    def _log_readings(data: Readings):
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
    """Send diagnostics to stdout for the journal or an interactive terminal."""
    logging.basicConfig(level=level, format="%(name)s - %(levelname)s - %(message)s", stream=sys.stdout)


def main(argv=None):
    """Start the monitor using the selected YAML settings."""
    parser = argparse.ArgumentParser(prog="python -m airsensor", description=__doc__)
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="YAML settings file (default: %(default)s)")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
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
        logger.exception("Fatal error: %s", e)
        sys.exit(1)
