"""Check handover of partial measurements between application components."""

import sys
from concurrent.futures import Future
from contextlib import ExitStack, redirect_stdout
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from src import mqtt_manager
from tests.mqtt_support import make_mqtt, mock_client, published_messages, start_reporting
from tests.sensor_support import SensorTestCase, sensors


@dataclass(frozen=True)
class SensorCase:
    """Pair a simulated driver fault with a representative reading."""

    driver: Mock
    method: str
    group: str
    field: str
    topic: str
    expected: float


class ApplicationTests(SensorTestCase):
    """Healthy readings should still reach the display and MQTT."""

    def setUp(self):
        super().setUp()
        # main.py imports these modules by their unqualified names and edits sys.path.
        modules = {"sensors": sensors, "mqtt_manager": mqtt_manager, "display": Mock()}
        with patch.dict(sys.modules, modules), patch.object(sys, "path", sys.path.copy()):
            from src import main

        self.main = main
        self.client = mock_client(self)
        self.app = main.Airsensor(self.config)
        self.now = 0
        self.app.display = Mock(hand_near=False)
        self.app.mqtt = start_reporting(make_mqtt(), self.client, sensors.EnviroData(lux=0))
        self.scd.return_value.measure.return_value = (701, 24, 48, 987)

    def test_entry_point_registers_shutdown_handlers(self):
        """Both service stop and Ctrl+C request a graceful stop."""
        with (patch.object(self.main, "load_config", return_value=self.config),
              patch.object(self.main, "setup_logging") as logging_setup,
              patch.object(self.main.signal, "signal") as register,
              patch.object(self.main, "Airsensor", return_value=self.app),
              patch.object(self.app, "initialise"),
              patch.object(self.app, "run")):
            self.main.main()
        logging_setup.assert_called_once_with(self.config["general"]["log_level"])
        handlers = dict(call.args for call in register.call_args_list)
        for signum in (self.main.signal.SIGINT, self.main.signal.SIGTERM):
            self.app.stopping.clear()
            handlers[signum](signum, None)
            self.assertTrue(self.app.stopping.is_set())

    def test_startup_announces_version_at_warning_level(self):
        """The service journal should get one version line even with INFO disabled."""
        self.app.config["display"]["enabled"] = False
        with (patch.object(self.main, "software_version", return_value="v2.0.0"),
              patch.object(self.main, "SensorManager"),
              self.assertNoLogs(self.main.logger, level="WARNING"),
              redirect_stdout(StringIO()) as output):
            self.app.initialise()
        self.assertEqual(output.getvalue(), "Starting Airsensor v2.0.0\n")

    def test_fresh_install_config_reaches_components(self):
        """Start with the real v2 template and pass only the sensor settings it needs."""
        template = Path(__file__).resolve().parents[1] / "config" / "config.yaml.default"
        with (patch.object(self.main, "software_version", return_value="v2.0.0"),
              patch.object(self.main, "DisplayManager") as display,
              patch.object(self.main, "SensorManager") as manager,
              patch.object(self.main, "MQTTManager") as mqtt, redirect_stdout(StringIO())):
            app = self.main.Airsensor(self.main.load_config(template))
            app.initialise()

        self.assertEqual(app.update_interval, 20)
        display.assert_called_once_with(app.config["display"])
        manager.assert_called_once_with(
            bme280=app.config["bme280"], scd41=app.config["scd41"], pms5003=app.config["pms5003"], fast_inputs=True,
        )
        mqtt.assert_not_called()

    def test_no_fast_polling_without_screen_rotation(self):
        """Headless and single-screen installations still sample light with the board."""
        for enabled, screens in ((False, ["co2", "baro"]), (True, ["baro"]), (True, [])):
            with (self.subTest(enabled=enabled, screens=screens),
                  patch.object(self.main, "DisplayManager") as display,
                  patch.object(self.main, "software_version", return_value="test"),
                  redirect_stdout(StringIO())):
                self.config["display"].update(enabled=enabled, screens=screens)
                app = self.main.Airsensor(self.config)
                app.initialise()
                self.assertEqual(display.called, enabled)
                self.assertIsNone(app.sensors.inputs)
                self.assertEqual(app.sensors.read_environment()["enviro"].lux, 18)
                app.stop()

    def test_headless_mqtt_startup(self):
        """Report only the selected add-on when the LCD is off."""
        self.config["display"]["enabled"] = False
        self.config["mqtt"]["enabled"] = True
        self.config["scd41"]["enabled"] = True
        app = self.main.Airsensor(self.config)
        with (patch.object(self.main, "software_version", return_value="test"),
              patch.object(self.main, "DisplayManager") as display,
              patch.object(self.main, "MQTTManager") as mqtt, redirect_stdout(StringIO())):
            app.initialise()
        display.assert_not_called()
        self.scd.assert_called_once()
        self.pm.assert_not_called()
        report = mqtt.call_args.args[1]
        keys = {field.key for field in report.measurements}
        self.assertIn("co2", keys)
        self.assertNotIn("pm25", keys)
        app.stop()

    def test_missing_mqtt_identity_leaves_local_components_running(self):
        """A missing board serial must not stop sensing or the display."""
        self.app.config["mqtt"]["enabled"] = True
        self.app.mqtt = None
        self.client.reset_mock()
        with (patch.object(mqtt_manager, "_hardware_identifier", return_value=None),
              patch.object(self.main, "SensorManager") as sensors_manager,
              patch.object(self.main, "DisplayManager") as display,
              self.assertLogs(self.main.logger, level="WARNING") as logs,
              redirect_stdout(StringIO())):
            self.app.initialise()
        self.assertIn("Set mqtt.base_topic or mqtt.device.identifier", logs.output[0])
        self.assertIsNone(self.app.mqtt)
        self.assertIs(self.app.sensors, sensors_manager.return_value)
        self.assertIs(self.app.display, display.return_value)
        self.client.connect_async.assert_not_called()
        sensors_manager.return_value.close.assert_not_called()
        display.return_value.close.assert_not_called()

    def run_at(self, times):
        """Step the real loop through selected times, allowing a read to stay pending."""
        self.app.stopping.clear()
        ticks = iter(times)
        self.now = next(ticks)

        def advance(_):
            self.now = next(ticks, None)
            if self.now is None:
                self.app.stopping.set()

        def submit(read):
            value = read()
            if isinstance(value, Future):
                return value
            result = Future()
            result.set_result(value)
            return result

        executor = Mock()
        executor.submit.side_effect = submit
        with (patch.object(self.main, "time") as clock,
              patch.object(self.app.stopping, "wait", side_effect=advance)):
            clock.monotonic.side_effect = lambda: self.now
            self.app._run_loop(executor)

    def cycle(self):
        """Capture display input and MQTT output for just one update."""
        self.client.publish.reset_mock()
        self.app.display.update.reset_mock()
        self.run_at([0, 10])
        self.app.display.update.assert_called_once()
        data = self.app.display.update.call_args.args[0]
        messages = published_messages(self.client)
        readings = {key: value for key, value in messages.items() if key.split("/")[-1] != "availability"}
        return data, readings

    def cycle_with_failures(self, devices, failed):
        """Start fresh drivers and limit each simulated fault to one cycle."""
        self.app.sensors = self.manager(scd=True, pm=True)
        with ExitStack() as stack:
            for name in failed:
                case = devices[name]
                stack.enter_context(patch.object(case.driver, case.method, side_effect=OSError(name)))
            return self.cycle()

    def test_sensor_failures_leave_healthy_readings_on_both_outputs(self):
        """Check one representative measurement from each driver, including simultaneous faults."""
        devices = {
            "BME280": SensorCase(self.bme, "update_sensor", "enviro", "temperature", "temperature_diagnostic", 11.8),
            "LTR559": SensorCase(self.light, "get_lux", "enviro", "lux", "lux", 18),
            "MICS6814": SensorCase(self.gas, "get_voltage", "enviro", "oxidising", "oxi", 1000),
            "SCD41": SensorCase(self.scd.return_value, "measure", "scd41", "co2", "co2", 701),
            "PMS5003": SensorCase(self.pm.return_value, "read", "pms5003", "pm25", "pm25", 7),
        }
        cases = [()]  # Healthy control
        cases.extend((name,) for name in devices)
        cases.extend([("LTR559", "SCD41"), tuple(devices)])

        for failed in cases:
            with self.subTest(failed=failed):
                data, published = self.cycle_with_failures(devices, failed)

                for name, case in devices.items():
                    value = getattr(data[case.group], case.field, None)
                    if name in failed:
                        self.assertIsNone(value, name)
                        self.assertNotIn(case.topic, published)
                    else:
                        self.assertEqual(value, case.expected, name)
                        self.assertEqual(published.get(case.topic), case.expected, name)
                if len(failed) == len(devices):
                    self.assertEqual(published, {})

    def test_partial_bme280_read_does_not_block_display_or_mqtt(self):
        """Invalid humidity should leave temperature, pressure and light available."""
        self.app.sensors = self.manager(scd=True, pm=True)
        self.bme.humidity = float("nan")
        data, published = self.cycle()
        self.assertAlmostEqual(data["enviro"].temperature, 11.8)
        self.assertEqual(data["enviro"].lux, 18)
        self.assertEqual(published["temperature_diagnostic"], 11.8)
        self.assertEqual(published["pressure"], 1001)
        self.assertNotIn("humidity_diagnostic", published)
        self.assertEqual(published.get("lux"), 18)

    def test_scd41_settling_reaches_both_outputs_without_delaying_reports(self):
        """Regular reporting and LCD refresh continue during thermal settling."""
        self.app.sensors = self.manager(scd=True)
        self.clock.monotonic.side_effect = lambda: self.now
        self.scd.return_value.measure.side_effect = lambda **_: (
            (701, 23.5, 48, 1000 + self.now) if self.now % 5 == 0 else None)
        reports = []
        publish = self.app.mqtt.publish_data

        def capture(data):
            self.client.publish.reset_mock()
            publish(data)
            reports.append(published_messages(self.client))

        with patch.object(self.app.mqtt, "publish_data", side_effect=capture):
            self.run_at(range(191))
        self.assertEqual(len(reports), 10)
        for report in reports[:-1]:
            self.assertEqual(report["co2"], 701)
            self.assertNotIn("temperature", report)
            self.assertEqual(report["scd41/temperature/availability"], "offline")
            self.assertEqual(report["temperature_diagnostic"], 11.8)
        self.assertEqual(reports[-1]["temperature"], 23.5)
        self.assertEqual(reports[-1]["humidity"], 48)
        frames = self.app.display.update.call_args_list
        self.assertIsNone(frames[0].args[0]["scd41"].temperature)
        self.assertEqual(frames[-1].args[0]["scd41"].temperature, 23.5)

    def test_log_measurement_precision(self):
        """The journal should report the same precision as MQTT, with gas in kilohms."""
        data = {
            "scd41": sensors.SCD41Data(701, 21.876, 48.327, 987),
            "enviro": sensors.EnviroData(temperature=20.234, humidity=49.876, pressure=1001.784, lux=18.123,
                                         oxidising=84961.43, reducing=None, nh3=3000.789),
        }
        with self.assertLogs(self.main.logger, level="INFO") as logs:
            self.app._log_readings(data)
        self.assertIn("CO2 = 701 ppm, T = 21.88 °C, RH = 48.33 %", logs.output[0])
        self.assertIn("T = 20.23 °C, RH = 49.88 %, P = 1001.78 hPa, L = 18.1 lux", logs.output[1])
        self.assertIn("Oxi = 84.961 kΩ, Red = --, NH3 = 3.001 kΩ", logs.output[2])

    def test_light_publication_resumes_after_failure(self):
        """An outage should neither repeat a stale reading nor suppress a later zero."""
        self.app.sensors = self.manager(scd=True, pm=True)
        self.light.get_lux.side_effect = [18, OSError("I2C failure"), 0]
        _, healthy = self.cycle()
        self.assertEqual(healthy["lux"], 18)
        _, failed = self.cycle()
        self.assertNotIn("lux", failed)
        self.clock.monotonic.return_value = 60
        data, published = self.cycle()
        self.assertEqual(data["enviro"].lux, 0)
        self.assertEqual(published["lux"], 0)

    def test_sleeping_particles_stay_on_display_only(self):
        """Publish a fresh zero once per wake, even if the value never changes."""
        self.config["pms5003"]["enabled"] = True
        self.app.sensors = self.configured_manager(fast_inputs=True)
        self.pm.return_value.read.return_value.pm_ug_per_m3.side_effect = lambda size: 0
        self.clock.monotonic.side_effect = lambda: self.now
        self.clock.time.side_effect = lambda: 1000 + self.now
        self.run_at(range(291))
        pm_frames = [entry.args[0]["pms5003"] for entry in self.app.display.update.call_args_list
                     if "pms5003" in entry.args[0]]
        self.assertEqual({sample.pm_timestamp for sample in pm_frames}, {1040, 1260})
        self.assertGreater(sum(sample.pm_timestamp == 1040 for sample in pm_frames), 100)
        self.assertEqual([entry.args[1] for entry in self.client.publish.call_args_list
                          if entry.args[0].endswith("/pm25")], [0, 0])
        self.assertEqual([entry.args[1] for entry in self.client.publish.call_args_list
                          if entry.args[0].endswith("/pms5003/availability")], ["online", "online"])

    def test_first_pm_sample_survives_startup_and_is_not_repeated(self):
        """Preserve a fresh sample taken before the first reporting deadline."""
        self.config["pms5003"].update(enabled=True, pm_warmup_time=0)
        self.app.sensors = self.configured_manager(fast_inputs=True)
        self.run_at(range(31))
        self.assertEqual(sum(c.args[0].endswith("/pm25") for c in self.client.publish.call_args_list), 1)
        self.pm.return_value.read.assert_called_once()

    def test_pm_arriving_between_reports_is_published_once(self):
        """A fresh zero must survive local redraws until the next MQTT interval."""
        self.app.sensors = self.manager()
        self.app.mqtt = Mock()
        fresh = sensors.PMS5003Data(pm25=0, pm_timestamp=20)
        self.app.sensors.read_particles = Mock(side_effect=[{}, {"pms5003": fresh}, {}])
        self.run_at(range(51))
        reports = [c.args[0].get("pms5003") for c in self.app.mqtt.publish_data.call_args_list]
        self.assertEqual(reports, [None, fresh, None])
        self.assertEqual(self.app.display.update.call_args.args[0]["pms5003"], fresh)
        self.assertEqual(self.app.sensors.read_particles.call_count, 3)

    def test_slow_pm_does_not_delay_light_rotation_or_reporting(self):
        """A pending serial read leaves all other schedules independent."""
        self.app.sensors = self.manager(scd=True)
        self.app.sensors.read_particles = Mock(return_value=Future())
        self.app.display_cycle_time = 5
        self.light.get_lux.side_effect = lambda **kwargs: self.now
        self.app.mqtt = Mock()
        reports, frames, turns = [], [], []
        self.app.mqtt.publish_data.side_effect = lambda data: reports.append(self.now)
        self.app.display.update.side_effect = lambda data: frames.append((self.now, data["enviro"].lux))
        self.app.display.next_screen.side_effect = lambda: turns.append(self.now)
        self.run_at(range(32))
        self.assertEqual(frames, [(t, t - 1) for t in range(1, 32)])
        self.assertEqual(turns, [6, 11, 16, 21, 26, 31])
        self.assertEqual(reports, [10, 30])
        self.app.sensors.read_particles.assert_called_once()
        self.assertEqual(self.bme.update_sensor.call_count, 32)
        self.assertEqual(self.gas.get_voltage.call_count, 32 * 3)
        self.assertEqual(self.scd.return_value.measure.call_count, 32)

    def test_shutdown_during_warmup_leaves_outputs_alone(self):
        """Stop the real workers before the first report."""
        self.app.sensors = Mock(inputs=None)
        self.app.mqtt = Mock()

        def shutdown():
            self.app.stopping.set()
            return {"enviro": sensors.EnviroData()}

        self.app.sensors.read_environment.side_effect = shutdown
        self.app.run()
        self.app.sensors.close.assert_called_once()
        self.app.mqtt.publish_data.assert_not_called()
        self.app.display.update.assert_not_called()

    def test_partial_startup_failure_closes_started_components(self):
        """Failure to start MQTT must close the display and sensors already running."""
        self.app.config["mqtt"]["enabled"] = True
        self.app.mqtt = None
        fatal = RuntimeError("MQTT startup failed")
        with (patch.object(self.main, "DisplayManager") as display,
              patch.object(self.main, "SensorManager") as manager,
              patch.object(self.main, "MQTTManager", side_effect=fatal),
              redirect_stdout(StringIO()), self.assertLogs(self.main.logger, level="ERROR") as logs):
            manager.return_value.close.side_effect = OSError("sensor cleanup failed")
            with self.assertRaises(RuntimeError) as caught:
                self.app.initialise()

        self.assertIs(caught.exception, fatal)
        self.assertIn("Error closing sensors: sensor cleanup failed", logs.output[0])
        manager.return_value.close.assert_called_once_with()
        display.return_value.close.assert_called_once_with()

    def test_cleanup_failure_preserves_original_fatal_error(self):
        """A failed LCD close must leave MQTT cleanup and the fatal exit intact."""
        self.app.sensors = Mock()
        self.app.mqtt = Mock()
        self.app.display.close.side_effect = OSError("LCD cleanup failed")
        fatal = RuntimeError("sampling failed")
        with (patch.object(self.main, "load_config", return_value=self.config),
              patch.object(self.main, "setup_logging"),
              patch.object(self.main.signal, "signal"),
              patch.object(self.main, "Airsensor", return_value=self.app),
              patch.object(self.app, "initialise"),
              patch.object(self.app, "_run_loop", side_effect=fatal),
              self.assertLogs(self.main.logger, level="ERROR") as logs,
              self.assertRaises(SystemExit) as caught):
            self.main.main()

        self.assertEqual(caught.exception.code, 1)
        self.assertIs(caught.exception.__context__, fatal)
        self.assertIn("Fatal error: sampling failed", logs.output[-1])
        self.app.sensors.close.assert_called_once_with()
        self.app.mqtt.close.assert_called_once_with()

    def test_cleanup_failure_on_normal_stop_still_raises(self):
        """A cleanup failure remains fatal when there was no earlier error."""
        self.app.sensors = Mock()
        self.app.mqtt = Mock()
        failure = OSError("LCD cleanup failed")
        self.app.display.close.side_effect = failure
        with (patch.object(self.app, "_run_loop"),
              self.assertLogs(self.main.logger, level="ERROR"),
              self.assertRaises(OSError) as caught):
            self.app.run()

        self.assertIs(caught.exception, failure)
        self.app.sensors.close.assert_called_once_with()
        self.app.mqtt.close.assert_called_once_with()

    def test_hold_past_deadline_then_advance_on_withdrawal(self):
        """Keep refreshing the held page without advancing or sending extra messages."""
        self.app.sensors = self.manager()
        self.app.sensors.inputs = Mock()
        self.app.sensors.read_inputs = lambda: sensors.EnviroData(proximity=1800 if 2 <= self.now < 8 else 0)
        self.app.display_cycle_time = 5
        self.app.mqtt = Mock()
        with patch.dict(sys.modules, {"PIL": Mock(), "ST7735": Mock()}):
            from src.display import DisplayManager

        with patch.object(DisplayManager, "_initialise"):
            self.app.display = DisplayManager(self.config["display"] | {"screens": ["co2", "baro"]})
        self.app.display.update = Mock()
        turns = []
        self.app.display.next_screen = Mock(side_effect=lambda: turns.append(self.now))
        self.run_at(range(15))
        self.assertEqual(turns, [9, 14])
        self.assertEqual(self.app.display.update.call_count, 14)
        self.app.mqtt.publish_data.assert_called_once()
