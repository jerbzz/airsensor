"""Check handover of partial measurements between application components."""

import json
import logging
import subprocess
import sys
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, redirect_stdout
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from airsensor import mqtt_manager, settings
from tests.mqtt_support import connect_client, make_mqtt, mock_client, published_messages, start_reporting
from tests.sensor_support import SensorTestCase, sensors

with patch.dict(sys.modules, {"PIL": Mock(), "ST7735": Mock()}):
    from airsensor import application


@dataclass(frozen=True)
class SensorCase:
    """Pair a simulated driver fault with a representative reading."""

    driver: Mock
    method: str
    group: str
    field: str
    topic: str
    expected: float


class ApplicationTestCase(SensorTestCase):
    """Set up the application and step its main loop through simulated time."""

    def setUp(self):
        super().setUp()
        self.client = mock_client(self)
        self.app = application.Airsensor(self.config)
        self.now = 0
        self.clock.monotonic.side_effect = lambda: self.now
        with patch.object(application.DisplayManager, "_initialise"):
            self.app.display = application.DisplayManager(self.config["display"])
        self.app.display.update = Mock()
        self.app.display.close = Mock()
        self.app.mqtt = start_reporting(make_mqtt(), self.client, sensors.EnviroData(lux=0))
        self.scd.return_value.measure.return_value = (701, 24, 48, 987)

    def run_at(self, times):
        """Step the real loop through selected times, allowing a read to stay pending."""
        self.app.stopping.clear()
        ticks = iter(times)
        self.now = next(ticks)

        def advance(_):
            try:
                self.now = next(ticks)
            except StopIteration:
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
        clock = SimpleNamespace(monotonic=lambda: self.now)
        with (patch.object(application, "time", clock),
              patch.object(self.app.stopping, "wait", advance)):
            self.app._run_loop(executor)


class StartupTests(ApplicationTestCase):
    """Check configuration, logging and startup with or without MQTT."""

    def test_application_uses_the_same_package_modules_as_the_tests(self):
        self.assertIs(application.SensorManager, sensors.SensorManager)
        self.assertIs(application.ConfigError, settings.ConfigError)
        self.assertIs(application.MQTTManager, mqtt_manager.MQTTManager)

    def test_explicit_config_path_reaches_loader_before_startup(self):
        path = "/etc/airsensor/config.yaml"
        with (patch.object(application, "load_config", side_effect=settings.ConfigError("invalid")) as load,
              self.assertRaisesRegex(SystemExit, "invalid")):
            application.main(["--config", path])
        load.assert_called_once_with(path)

    def test_logging_uses_stdout_only_at_the_configured_level(self):
        """Use an isolated root logger so the test runner keeps its own handlers."""
        root = logging.RootLogger(logging.WARNING)
        with patch.object(logging, "root", root), redirect_stdout(StringIO()) as output:
            application.setup_logging("INFO")
            self.assertEqual(len(root.handlers), 1)
            root.debug("hidden")
            root.info("ready")
        self.assertEqual(output.getvalue(), "root - INFO - ready\n")

    def test_startup_announces_version_at_warning_level(self):
        """The service journal should get one version line even with INFO disabled."""
        self.app.config["display"]["enabled"] = False
        with (patch.object(application, "software_version", return_value="v2.0.0"),
              patch.object(application, "SensorManager"),
              self.assertNoLogs(application.logger, level="WARNING"),
              redirect_stdout(StringIO()) as output):
            self.app.initialise()
        self.assertEqual(output.getvalue(), "Starting Airsensor v2.0.0\n")

    def test_fresh_install_config_reaches_components(self):
        """Start with the real v2 template and pass only the sensor settings it needs."""
        template = Path(__file__).resolve().parents[1] / "config" / "config.yaml.default"
        with (patch.object(application, "software_version", return_value="v2.0.0"),
              patch.object(application, "DisplayManager") as display,
              patch.object(application, "SensorManager") as manager,
              patch.object(application, "MQTTManager") as mqtt, redirect_stdout(StringIO())):
            app = application.Airsensor(application.load_config(template))
            app.initialise()

        self.assertEqual(app.update_interval, 20)
        display.assert_called_once_with(app.config["display"], version="v2.0.0",
                                        scd41_enabled=app.config["scd41"]["enabled"],
                                        pms5003_enabled=app.config["pms5003"]["enabled"])
        manager.assert_called_once_with(
            bme280=app.config["bme280"], scd41=app.config["scd41"], pms5003=app.config["pms5003"], fast_inputs=True,
        )
        mqtt.assert_not_called()

    def test_headless_mqtt_startup(self):
        """Report only the selected add-on when the LCD is off."""
        self.config["display"]["enabled"] = False
        self.config["mqtt"]["enabled"] = True
        self.config["scd41"]["enabled"] = True
        app = application.Airsensor(self.config)
        with (patch.object(application, "software_version", return_value="test"),
              patch.object(application, "DisplayManager") as display,
              patch.object(application, "MQTTManager") as mqtt, redirect_stdout(StringIO())):
            app.initialise()
        display.assert_not_called()
        self.assertIsNone(mqtt.call_args.kwargs["rotation"])
        self.scd.assert_called_once()
        self.pm.assert_not_called()
        report = mqtt.call_args.args[1]
        keys = {field.key for field in report.measurements}
        self.assertIn("co2", keys)
        self.assertNotIn("pm25", keys)
        app.stop()

    def test_mqtt_startup_errors_leave_sensing_and_display_running(self):
        """Bad client settings or unavailable sockets must not stop local updates."""
        self.config["mqtt"].update(enabled=True, discovery=False, base_topic="test/pi", username="test")
        for method, error in (("username_pw_set", ValueError("private detail")),
                              ("loop_start", OSError("private detail"))):
            self.app = application.Airsensor(self.config)
            with (self.subTest(method=method), patch.object(self.client, method, side_effect=error),
                  patch.object(application, "software_version", return_value="test"),
                  patch.object(application.DisplayManager, "_initialise"), redirect_stdout(StringIO()),
                  self.assertLogs(application.logger, "WARNING") as logs):
                self.app.initialise()
                self.assertIsNone(self.app.mqtt)
                self.assertIn("MQTT disabled", logs.output[0])
                self.assertNotIn("private detail", logs.output[0])
                self.app.display.update = Mock()
                self.run_at(i / 10 for i in range(111))
                self.assertGreater(self.app.display.update.call_count, 1)
                self.assertEqual(self.app.display.update.call_args.args[0]["enviro"].lux, 18)
                self.app.stop()

    def test_missing_mqtt_identity_leaves_local_components_running(self):
        """A missing board serial must not stop sensing or the display."""
        self.app.config["mqtt"]["enabled"] = True
        self.app.mqtt = None
        self.client.reset_mock()
        with (patch.object(mqtt_manager, "_hardware_identifier", return_value=None),
              patch.object(application, "SensorManager") as sensors_manager,
              patch.object(application, "DisplayManager") as display,
              self.assertLogs(application.logger, level="WARNING") as logs,
              redirect_stdout(StringIO())):
            self.app.initialise()
        self.assertIn("Set mqtt.base_topic or mqtt.device.identifier", logs.output[0])
        self.assertIsNone(self.app.mqtt)
        self.assertIs(self.app.sensors, sensors_manager.return_value)
        self.assertIs(self.app.display, display.return_value)
        self.client.connect_async.assert_not_called()
        sensors_manager.return_value.close.assert_not_called()
        display.return_value.close.assert_not_called()


class ControlTests(ApplicationTestCase):
    """Exercise display gestures, discovery and MQTT commands."""

    def test_rotation_controls_and_fast_inputs_share_one_condition(self):
        """Only an enabled display with multiple configured screens needs both."""
        self.config["mqtt"]["enabled"] = True
        cases = ((False, ["temp", "light"], False), (True, [], False),
                 (True, ["baro"], False), (True, ["temp", "light"], True))
        for enabled, screens, rotating in cases:
            with (self.subTest(enabled=enabled, screens=screens),
                  patch.object(application, "DisplayManager") as display,
                  patch.object(application, "MQTTManager") as mqtt,
                  patch.object(application, "software_version", return_value="test"),
                  redirect_stdout(StringIO())):
                self.config["display"].update(enabled=enabled, screens=screens)
                app = application.Airsensor(self.config)
                app.initialise()
                self.assertEqual(display.called, enabled)
                self.assertEqual(app.sensors.inputs is not None, rotating)
                self.assertIs(mqtt.call_args.kwargs["rotation"], display.return_value.rotation if rotating else None)
                self.assertEqual(app.sensors.read_environment()["enviro"].lux, None if rotating else 18)
                app.stop()

    def _display_discovery(self, screens):
        """Collect device discovery messages from a fresh start with these screens."""
        self.client.reset_mock()
        self.config["mqtt"].update(enabled=True, base_topic="test/pi", discovery=True)
        self.config["mqtt"]["device"]["identifier"] = "test"
        self.config["display"]["screens"] = screens
        app = application.Airsensor(self.config)
        with (patch.object(application.DisplayManager, "_initialise"),
              patch.object(application, "software_version", return_value="test"), redirect_stdout(StringIO())):
            app.initialise()
        connect_client(self.client)
        app.stop()
        return [c for c in self.client.publish.call_args_list if c.args[0] == "homeassistant/device/test/config"]

    def test_shorter_rotation_only_changes_screen_options(self):
        """Removing Gas from a six-screen rotation keeps both controls and all sensors."""
        self.config["scd41"]["enabled"] = True
        self.config["pms5003"]["enabled"] = True
        initial, = self._display_discovery(["co2", "temp", "pm", "gas", "light", "summary"])
        updated, = self._display_discovery(["co2", "temp", "pm", "light", "summary"])
        self.assertTrue(initial.kwargs["retain"])
        self.assertTrue(updated.kwargs["retain"])
        expected = json.loads(initial.args[1])
        components = expected["components"]
        self.assertIn("display_interval", components)
        self.assertTrue({"oxi", "red", "nh3"} <= components.keys())
        options = components["display_screen"]["options"]
        self.assertEqual(options, ["Automatic", "CO₂", "Climate", "Particulates", "Gas", "Light", "Summary"])
        options.remove("Gas")
        self.assertEqual(json.loads(updated.args[1]), expected)

    def test_display_discovery_removes_and_restores_controls(self):
        """Keep the same device, sensors and shutdown button across rotation changes."""
        rotating = ["temp", "light"]
        initial, = self._display_discovery(rotating)
        self.assertTrue(initial.kwargs["retain"])
        expected = json.loads(initial.args[1])
        components = expected["components"]
        self.assertIn("shutdown", components)
        self.assertEqual(components.pop("display_screen")["platform"], "select")
        self.assertEqual(components.pop("display_interval")["platform"], "number")
        for screens in ([], ["summary"]):
            with self.subTest(screens=screens):
                removal, current = self._display_discovery(screens)
                self.assertFalse(removal.kwargs.get("retain", False))
                before = json.loads(removal.args[1])
                self.assertEqual(before["components"].pop("display_screen"), {"platform": "select"})
                self.assertEqual(before["components"].pop("display_interval"), {"platform": "number"})
                self.assertEqual(before, expected)
                self.assertTrue(current.kwargs["retain"])
                self.assertEqual(json.loads(current.args[1]), expected)
                self.assertEqual(self._display_discovery(rotating), [initial])

    def test_disabled_shutdown_removes_button_and_rejects_commands(self):
        self.config["mqtt"].update(enabled=True, base_topic="test/pi", discovery=True, allow_shutdown=False)
        self.config["mqtt"]["device"]["identifier"] = "test"
        self.config["display"]["enabled"] = False
        app = application.Airsensor(self.config)
        with patch.object(application, "software_version", return_value="test"), redirect_stdout(StringIO()):
            app.initialise()
        self.addCleanup(app.stop)
        connect_client(self.client)
        self.client.subscribe.assert_not_called()
        removal, current = [entry for entry in self.client.publish.call_args_list
                            if entry.args[0] == "homeassistant/device/test/config"]
        before = json.loads(removal.args[1])
        self.assertEqual(before["components"].pop("shutdown"), {"platform": "button"})
        self.assertEqual(before["components"].pop("display_screen"), {"platform": "select"})
        self.assertEqual(before["components"].pop("display_interval"), {"platform": "number"})
        self.assertEqual(before, json.loads(current.args[1]))
        self.assertTrue(current.kwargs["retain"])
        message = SimpleNamespace(topic="test/pi/shutdown/set", payload=b"SHUTDOWN", retain=False)
        self.client.on_message(None, None, message)
        self.assertFalse(app.shutdown_request.is_set())

    def test_headless_shutdown_button_requires_live_exact_command(self):
        """Use actual discovery and callbacks without a real broker or power-off."""
        self.config["display"]["enabled"] = False
        self.config["mqtt"].update(enabled=True, base_topic="test/pi", discovery=True)
        self.config["mqtt"]["device"]["identifier"] = "test"
        app = application.Airsensor(self.config)
        with (patch.object(application, "software_version", return_value="test"), redirect_stdout(StringIO()),
              patch.object(application.subprocess, "run") as power):
            app.initialise()
            self.addCleanup(app.stop)
            connect_client(self.client)
            topic = "test/pi/shutdown/set"
            config = json.loads(published_messages(self.client)["homeassistant/device/test/config"])
            button = config["components"]["shutdown"]
            self.assertEqual(button["platform"], "button")
            self.assertEqual(button["command_topic"], topic)
            self.assertFalse(button["retain"])
            self.assertEqual(button["payload_press"], "SHUTDOWN")
            connect_client(self.client)
            self.assertEqual(self.client.subscribe.call_count, 2)
            self.client.subscribe.assert_called_with(topic)
            for path, body, retained in ((topic, b"SHUTDOWN", True), (topic, b"shutdown", False),
                                         (topic + "/other", b"SHUTDOWN", False), (topic, b"SHUTDOWN\n", False)):
                self.client.on_message(None, None, SimpleNamespace(topic=path, payload=body, retain=retained))
                self.assertFalse(app.shutdown_request.is_set())
            for _ in range(2):
                self.client.on_message(None, None, SimpleNamespace(topic=topic, payload=b"SHUTDOWN", retain=False))
            power.assert_not_called()
            self.assertTrue(app.shutdown_request.is_set())
            with patch.object(app.stopping, "wait", side_effect=lambda _: self.fail("Missed shutdown request")):
                app._run_loop(Mock())
            power.assert_called_once_with(["/usr/bin/systemctl", "--no-ask-password", "poweroff"],
                                          check=True, timeout=5)
            self.assertTrue(app.stopping.is_set())

    def test_local_rotation_continues_with_new_interval_while_disconnected(self):
        """A real display manager and MQTT manager share the same runtime settings."""
        self.config["mqtt"].update(enabled=True, base_topic="test/display", discovery=False)
        with (patch.object(application.DisplayManager, "_initialise"),
              patch.object(application, "software_version", return_value="test"),
              redirect_stdout(StringIO())):
            self.app.initialise()
        self.app.display.close = Mock()
        self.addCleanup(self.app.stop)
        connect_client(self.client)
        lcd = self.app.display
        lcd.poll_refresh(0, None)
        message = SimpleNamespace(topic="test/display/display/interval/set", payload=b"3", retain=False)
        self.client.on_message(self.client, None, message)
        lcd.poll_refresh(1, None)
        self.client.is_connected.return_value = False
        self.client.on_disconnect(self.client, None, None, SimpleNamespace(is_failure=True), None)
        self.assertTrue(lcd.poll_refresh(2, None))
        self.assertEqual(lcd.current_screen, 0)
        self.assertTrue(lcd.poll_refresh(4, None))
        self.assertEqual(lcd.current_screen, 1)

    def test_shutdown_subscription_failure_keeps_lcd_live_until_retry(self):
        """Recover setup on the next report without interrupting local sampling."""
        self.config["mqtt"].update(enabled=True, discovery=False, base_topic="test/pi")
        self.app = application.Airsensor(self.config)
        with (patch.object(application, "software_version", return_value="test"),
              patch.object(application.DisplayManager, "_initialise"), redirect_stdout(StringIO())):
            self.app.initialise()
        self.addCleanup(self.app.stop)
        self.app.display.update = Mock()
        with (patch.object(self.client, "subscribe", side_effect=OSError("socket closed")),
              self.assertLogs(mqtt_manager.logger, "ERROR") as logs):
            connect_client(self.client)
        self.assertIn("test/pi/shutdown/set", logs.output[0])
        self.client.publish.reset_mock()
        self.run_at(i / 10 for i in range(111))
        self.assertGreater(self.app.display.update.call_count, 1)
        self.client.subscribe.assert_any_call("test/pi/shutdown/set")
        self.client.publish.assert_any_call("test/pi/lux", 18)
        self.client.publish.assert_called_with("test/pi/availability", "online", retain=True)
        self.assertFalse(self.app.shutdown_request.is_set())

    def test_hold_past_deadline_then_advance_on_withdrawal(self):
        """Keep refreshing the held page without advancing or sending extra messages."""
        self.app.sensors = self.manager()
        self.app.sensors.inputs = Mock()
        self.app.sensors.read_inputs = lambda: sensors.EnviroData(
            proximity=1800 if 2 <= self.now < 8 else 0, acquired_at=self.now)
        self.app.display.rotation.command("interval", b"5")
        self.app.mqtt = Mock()
        turns = []
        self.app.display.next_screen = Mock(side_effect=lambda: turns.append(self.now))
        refreshes = []
        self.app.display.update.side_effect = lambda data: refreshes.append(self.now)
        self.run_at(i / 10 for i in range(141))
        self.assertEqual(turns, [8.1, 13.1])
        self.assertEqual(refreshes, [0.1, *range(1, 9), 8.1, 9.1, 10.1, 11.1, 12.1, 13.1])
        self.app.mqtt.publish_data.assert_called_once()


class OutputTests(ApplicationTestCase):
    """Check how readings reach the display, logs and MQTT."""

    def cycle(self):
        """Capture display input and MQTT output for just one update."""
        self.client.publish.reset_mock()
        self.app.display.update.reset_mock()
        self.run_at(range(self.now, self.now + 11))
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
                        if case.group == "enviro":
                            self.assertEqual(published[case.topic], "None")
                        else:
                            self.assertNotIn(case.topic, published)
                    else:
                        self.assertEqual(value, case.expected, name)
                        self.assertEqual(published.get(case.topic), case.expected, name)
                if len(failed) == len(devices):
                    self.assertEqual(set(published.values()), {"None"})

    def test_partial_bme280_read_does_not_block_display_or_mqtt(self):
        """Invalid humidity should leave temperature, pressure and light available."""
        self.app.sensors = self.manager(scd=True, pm=True)
        self.bme.humidity = float("nan")
        data, published = self.cycle()
        self.assertAlmostEqual(data["enviro"].temperature, 11.8)
        self.assertEqual(data["enviro"].lux, 18)
        self.assertEqual(published["temperature_diagnostic"], 11.8)
        self.assertEqual(published["pressure"], 1001)
        self.assertEqual(published["humidity_diagnostic"], "None")
        self.assertEqual(published.get("lux"), 18)

    def test_scd41_settling_reaches_both_outputs_without_delaying_reports(self):
        """Regular reporting and LCD refresh continue during thermal settling."""
        self.app.sensors = self.manager(scd=True)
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
        with self.assertLogs(application.logger, level="INFO") as logs:
            self.app._log_readings(data)
        self.assertIn("CO2 = 701 ppm, T = 21.88 °C, RH = 48.33 %", logs.output[0])
        self.assertIn("T = 20.23 °C, RH = 49.88 %, P = 1001.78 hPa, L = 18.1 lux", logs.output[1])
        self.assertIn("Oxi = 84.961 kΩ, Red = --, NH3 = 3.001 kΩ", logs.output[2])

    def test_light_publication_resumes_after_failure(self):
        """An outage should neither repeat a stale reading nor suppress a later zero."""
        self.app.sensors = self.manager(scd=True, pm=True)
        _, healthy = self.cycle()
        self.assertEqual(healthy["lux"], 18)
        self.light.get_lux.side_effect = OSError("I2C failure")
        _, failed = self.cycle()
        self.assertEqual(failed["lux"], "None")
        self.light.get_lux.side_effect = None
        self.light.get_lux.return_value = 0
        self.now = 70
        data, published = self.cycle()
        self.assertEqual(data["enviro"].lux, 0)
        self.assertEqual(published["lux"], 0)

    def test_pm_sleep_outage_and_fresh_zero_across_outputs(self):
        """Keep cached zeros on the LCD, publishing each new frame or fault once."""
        self.app.sensors = self.manager(pm=True)
        first = sensors.PMS5003Data(pm25=0, acquired_at=0)
        recovered = sensors.PMS5003Data(pm25=0, acquired_at=80)
        self.app.sensors.read_particles = Mock(side_effect=[
            {"pms5003": first}, {}, {"pms5003": None}, {}, {"pms5003": recovered}, {},
        ])
        frames = {}

        def capture_frame(data):
            frames[self.now] = data["pms5003"]

        self.app.display.update.side_effect = capture_frame
        with self.assertLogs(application.logger, "INFO") as logs:
            self.run_at(range(111))
        self.assertEqual([frames[t] for t in (10, 30, 50, 70, 90, 110)],
                         [first, first, None, None, recovered, recovered])
        self.assertEqual(sum("PMS5003:" in line for line in logs.output), 2)
        messages = [c.args[1] for c in self.client.publish.call_args_list
                    if c.args[0].endswith(("/pm25", "/pms5003/availability"))]
        self.assertEqual(messages, [0, "online", "offline", 0, "online"])

    def test_sleeping_particles_stay_on_display_only(self):
        """Publish a fresh zero once per wake, even if the value never changes."""
        self.config["pms5003"]["enabled"] = True
        self.app.sensors = self.configured_manager(fast_inputs=True)
        self.pm.return_value.read.return_value.pm_ug_per_m3.side_effect = lambda size: 0
        self.run_at(range(291))
        pm_frames = [entry.args[0]["pms5003"] for entry in self.app.display.update.call_args_list
                     if entry.args[0].get("pms5003") is not None]
        self.assertEqual({sample.acquired_at for sample in pm_frames}, {40, 260})
        self.assertGreater(sum(sample.acquired_at == 40 for sample in pm_frames), 100)
        self.assertEqual([entry.args[1] for entry in self.client.publish.call_args_list
                          if entry.args[0].endswith("/pm25")], [0, 0])
        self.assertEqual([entry.args[1] for entry in self.client.publish.call_args_list
                          if entry.args[0].endswith("/pms5003/availability")], ["online", "online"])

    def test_reconnect_during_pm_sleep_preserves_local_frame_and_log(self):
        """A reconnect between acquisition and reporting only affects MQTT."""
        self.config["pms5003"].update(enabled=True, pm_warmup_time=0)
        self.app.sensors = self.configured_manager()

        def reconnect(_frame):
            if self.now == 7:
                with patch("airsensor.mqtt_manager.monotonic", return_value=self.now):
                    connect_client(self.client)

        self.app.display.update.side_effect = reconnect
        with self.assertLogs(application.logger, level="INFO") as logs:
            self.run_at(range(31))
        self.assertEqual(self.app.display.update.call_args.args[0]["pms5003"].pm25, 7)
        self.assertEqual(sum("PMS5003:" in line for line in logs.output), 1)
        report = published_messages(self.client)
        self.assertEqual(report["pms5003/availability"], "offline")
        self.assertNotIn("pm25", report)
        self.assertEqual(report["pressure"], 1001)


class SchedulingTests(ApplicationTestCase):
    """Check sampling, report deadlines and worker responsiveness."""

    def test_first_report_waits_ten_seconds_from_start(self):
        """The initial settling delay is independent of the configured cadence."""
        self.app.sensors = self.manager()
        self.app.update_interval = 4
        self.app.mqtt = Mock()
        reports = []
        self.app.mqtt.publish_data.side_effect = lambda data: reports.append(self.now)
        self.run_at([100, 101, 104, 109.9, 110, 111, 113.9, 114])
        self.assertEqual(reports, [110, 114])

    def test_first_pm_sample_survives_startup_and_is_not_repeated(self):
        """Preserve a fresh sample taken before the first reporting deadline."""
        self.config["pms5003"].update(enabled=True, pm_warmup_time=0)
        self.app.sensors = self.configured_manager(fast_inputs=True)
        self.run_at(range(31))
        self.assertEqual(sum(c.args[0].endswith("/pm25") for c in self.client.publish.call_args_list), 1)
        self.pm.return_value.read.assert_called_once()

    def test_continuous_pm_reports_stay_in_step(self):
        """A 103 ms tick must not accumulate enough drift to skip a frame in an hour."""
        self.app.display = None
        self.app.sensors = self.manager(pm=True)
        self.app.sensors.read_environment = dict
        self.app.mqtt = Mock()
        frames = iter(range(1, 181))

        def read_particles():
            return {"pms5003": sensors.PMS5003Data(pm25=next(frames), acquired_at=self.now)}

        self.app.sensors.read_particles = read_particles
        self.run_at(ms / 1000 for ms in range(0, 3_600_000, 103))
        reports = self.app.mqtt.publish_data.call_args_list
        self.assertEqual([c.args[0]["pms5003"].pm25 for c in reports], list(range(1, 181)))

    def test_reports_skip_missed_intervals_after_pause(self):
        """Resume with one report and wait a full interval after a long pause."""
        self.app.sensors = self.manager()
        self.app.mqtt = Mock()
        reports = []
        self.app.mqtt.publish_data.side_effect = lambda data: reports.append(self.now)
        self.run_at([0, 10, 95, 96, 97, 110, 114, 115])
        self.assertEqual(reports, [10, 95, 115])

    def test_disabled_particles_stay_offline_without_reads(self):
        """Disabled PM entities still receive retained offline status at each report."""
        self.app.sensors = self.manager()
        self.app.sensors.read_particles = Mock(return_value={})
        self.app.mqtt = start_reporting(make_mqtt(pm=False), self.client, sensors.EnviroData(lux=0))
        self.run_at(range(31))
        self.app.sensors.read_particles.assert_not_called()
        statuses = [c for c in self.client.publish.call_args_list if c.args[0].endswith("/pms5003/availability")]
        self.assertEqual([(c.args[1], c.kwargs["retain"]) for c in statuses], [("offline", True)] * 2)

    def test_pm_arriving_between_reports_is_published_once(self):
        """A fresh zero must survive local redraws until the next MQTT interval."""
        self.app.sensors = self.manager(pm=True)
        self.app.mqtt = Mock()
        fresh = sensors.PMS5003Data(pm25=0, acquired_at=20)
        self.app.sensors.read_particles = Mock(side_effect=[{}, {"pms5003": fresh}, {}])
        self.run_at(range(51))
        reports = [c.args[0].get("pms5003") for c in self.app.mqtt.publish_data.call_args_list]
        self.assertEqual(reports, [None, fresh, None])
        self.assertEqual(self.app.display.update.call_args.args[0]["pms5003"], fresh)
        self.assertEqual(self.app.sensors.read_particles.call_count, 3)

    def test_overdue_read_warns_once_and_resets_after_completion(self):
        """Measure time since submission, independently of the polling interval."""
        first, second = Future(), Future()
        executor = Mock()
        executor.submit.side_effect = [first, second]
        with patch.object(application, "time") as clock:
            clock.monotonic.return_value = 0
            schedule = application.SamplingSchedule("Environment", Mock(), interval=1, warn_after=5)
        with self.assertNoLogs(application.logger, level="INFO"):
            schedule.poll(executor, 0)
            schedule.poll(executor, 4.9)
        with self.assertLogs(application.logger, level="INFO") as logs:
            for now in (5, 6, 7):
                schedule.poll(executor, now)
            first.set_result({})
            self.assertEqual(schedule.poll(executor, 8), {})
            schedule.poll(executor, 13)
        self.assertEqual([(r.levelname, r.getMessage()) for r in logs.records], [
            ("WARNING", "Environment read pending for 5.0s"),
            ("INFO", "Environment read completed after 8.0s"),
            ("WARNING", "Environment read pending for 5.0s"),
        ])
        self.assertEqual(executor.submit.call_count, 2)

    def test_pending_groups_warn_independently_before_any_results(self):
        self.config["pms5003"]["enabled"] = True
        self.app.sensors = self.configured_manager(fast_inputs=True)
        self.app.sensors.read_inputs = Mock(return_value=Future())
        self.app.sensors.read_environment = Mock(return_value=Future())
        self.app.sensors.read_particles = Mock(return_value=Future())
        with self.assertLogs(application.logger, level="WARNING") as logs:
            self.run_at(range(31))
        self.assertEqual([r.getMessage() for r in logs.records], [
            "Light and proximity read pending for 1.0s",
            "Environment read pending for 5.0s",
            "PMS5003 read pending for 10.0s",
        ])

    def test_inputs_continue_while_environment_and_particles_block(self):
        """Use the real worker pool to check repeated input reads during two stalls."""
        self.config["pms5003"]["enabled"] = True
        self.app.sensors = self.configured_manager(fast_inputs=True)
        environment, particles, release = Event(), Event(), Event()
        sampled_twice = Event()
        samples = []

        def block(started):
            started.set()
            release.wait()
            return {}

        def read_inputs():
            if environment.is_set() and particles.is_set():
                samples.append(True)
                if len(samples) == 2:
                    sampled_twice.set()
            return sensors.EnviroData()

        self.app.sensors.read_environment = lambda: block(environment)
        self.app.sensors.read_particles = lambda: block(particles)
        self.app.sensors.read_inputs = read_inputs
        with ThreadPoolExecutor(max_workers=1) as runner:
            running = runner.submit(self.app.run)
            try:
                self.assertTrue(sampled_twice.wait(timeout=3))
            finally:
                self.app.stopping.set()
                release.set()
            running.result()

    def test_slow_pm_does_not_delay_light_rotation_or_reporting(self):
        """A pending serial read leaves all other schedules independent."""
        self.app.sensors = self.manager(scd=True, pm=True)
        self.app.sensors.read_particles = Mock(return_value=Future())
        self.app.display.rotation.command("interval", b"5")
        self.light.get_lux.side_effect = lambda **kwargs: self.now
        self.app.mqtt = Mock()
        reports, frames, turns = [], [], []
        self.app.mqtt.publish_data.side_effect = lambda data: reports.append(self.now)
        self.app.display.update.side_effect = lambda data: frames.append((self.now, data["enviro"].lux))
        self.app.display.next_screen = Mock(side_effect=lambda: turns.append(self.now))
        self.run_at(range(32))
        self.assertEqual(frames, [(t, t - 1) for t in range(1, 32)])
        self.assertEqual(turns, [6, 11, 16, 21, 26, 31])
        self.assertEqual(reports, [10, 30])
        self.app.sensors.read_particles.assert_called_once()
        self.assertEqual(self.bme.update_sensor.call_count, 32)
        self.assertEqual(self.gas.get_voltage.call_count, 32 * 3)
        self.assertEqual(self.scd.return_value.measure.call_count, 32)


class FreshnessTests(ApplicationTestCase):
    """Check expiry and recovery when sensor readings are delayed or missing."""

    def test_stalled_environment_expires_board_then_scd41_and_recovers(self):
        """A pending worker must not keep either cached sample alive."""
        self.app.sensors = self.manager(scd=True)
        read = self.app.sensors.read_environment
        first = read()
        self.app.update_interval = 2
        stalled = Future()
        self.app.sensors.read_environment = Mock(side_effect=[first, stalled, Future()])
        self.app.mqtt = Mock()
        frames = {}

        def capture(data):
            frames[self.now] = data
            if self.now == 12:
                self.light.get_lux.return_value = 0
                stalled.set_result(read())

        self.app.display.update.side_effect = capture
        self.run_at(range(14))
        self.assertEqual(frames[4]["enviro"].lux, 18)
        self.assertIsNone(frames[5]["enviro"].lux)
        self.assertEqual(frames[11]["scd41"].co2, 701)
        self.assertIsNone(frames[12]["scd41"])
        report = self.app.mqtt.publish_data.call_args.args[0]
        self.assertIsNone(report["enviro"].pressure)
        self.assertIsNone(report["scd41"])
        self.assertEqual(frames[13]["enviro"].lux, 0)

    def test_missed_scd41_cycle_keeps_display_and_ten_second_report_valid(self):
        """The replacement may arrive a poll after the second five-second cycle."""
        self.app.sensors = self.manager(scd=True)
        samples = {0: (701, 24, 48, 987), 11: (702, 24, 48, 998)}
        self.scd.return_value.measure.side_effect = lambda **_: samples.get(self.now)
        self.run_at(i / 10 for i in range(122))
        self.assertEqual(published_messages(self.client)["co2"], 701)
        frames = [call.args[0]["scd41"] for call in self.app.display.update.call_args_list]
        self.assertTrue(all(frames))
        self.assertEqual(frames[-1].co2, 702)

    def test_repeated_reports_do_not_refresh_scd41_age(self):
        """Report the same sample while valid, then expire it even with fresh board data."""
        self.app.sensors = self.manager(scd=True)
        self.app.update_interval = 2
        self.scd.return_value.measure.side_effect = lambda **_: (701, 24, 48, 987) if self.now == 4 else None
        self.app.mqtt = Mock()
        self.run_at(range(17))
        reports = [call.args[0]["scd41"] for call in self.app.mqtt.publish_data.call_args_list]
        self.assertEqual([sample.acquired_at if sample else None for sample in reports], [4, 4, 4, None])

    def test_first_environment_read_stalls_but_pm_reaches_all_outputs(self):
        """A PM frame can arrive before the first board snapshot."""
        self.app.sensors = self.manager(pm=True)
        self.app.sensors.read_environment = Mock(return_value=Future())
        self.pm.return_value.read.return_value.pm_ug_per_m3.side_effect = lambda size: 0
        with self.assertLogs(application.logger, level="INFO") as logs:
            self.run_at(range(12))
        self.assertEqual(self.app.display.update.call_args.args[0]["pms5003"].pm25, 0)
        self.assertEqual(published_messages(self.client)["pm25"], 0)
        self.assertEqual(sum("PMS5003:" in line for line in logs.output), 1)
        self.app.sensors.read_environment.assert_called_once()

    def test_fast_inputs_expire_during_a_hold_and_recover(self):
        """A missing proximity update releases the hold without signalling withdrawal."""
        self.app.sensors = self.configured_manager(fast_inputs=True)
        self.config["display"]["cycle_time"] = 10
        held = sensors.EnviroData(lux=18, proximity=1800, acquired_at=0)
        stalled = Future()
        self.app.sensors.read_inputs = Mock(side_effect=[held, stalled, Future()])
        self.app.mqtt = Mock()
        frames = {}

        def capture(data):
            frames[self.now] = (data["enviro"].lux, self.app.display.hand_near)
            if self.now == 10:
                stalled.set_result(sensors.EnviroData(lux=0, proximity=0, acquired_at=self.now))

        self.app.display.update.side_effect = capture
        self.run_at(i / 10 for i in range(111))
        self.assertEqual(frames[0.1], (18, True))
        self.assertEqual(frames[1], (None, False))
        report = self.app.mqtt.publish_data.call_args.args[0]["enviro"]
        self.assertIsNone(report.lux)
        self.assertEqual(report.pressure, 1001)
        self.assertEqual(frames[10.1], (0, False))

    def test_fast_inputs_survive_a_stalled_board(self):
        """Fresh light must not give an old pressure reading a new timestamp."""
        self.app.sensors = self.configured_manager(fast_inputs=True)
        first = self.app.sensors.read_environment()
        self.app.sensors.read_environment = Mock(side_effect=[first, Future()])
        self.run_at(i / 10 for i in range(101))
        frame = self.app.display.update.call_args.args[0]["enviro"]
        self.assertEqual(frame.lux, 18)
        self.assertIsNone(frame.pressure)
        report = published_messages(self.client)
        self.assertEqual(report["lux"], 18)
        self.assertEqual(report["pressure"], "None")

    def test_no_initial_readings_leave_startup_at_first_report(self):
        """With all workers waiting, the LCD can still show No data."""
        self.app.sensors = self.manager()
        self.app.sensors.read_environment = Mock(return_value=Future())
        self.run_at(range(11))
        self.app.display.update.assert_called_once()
        self.assertEqual(self.app.display.update.call_args.args[0]["enviro"], sensors.EnviroData())

    def test_pm_fault_clears_display_and_reports_offline_until_recovery(self):
        """A failure clears the frame even when the next poll has no update."""
        self.app.sensors = self.manager(pm=True)
        frame = self.pm.return_value.read.return_value
        self.pm.return_value.read.side_effect = [frame, OSError("serial failure"), frame]
        with self.assertLogs(application.logger, level="INFO") as logs:
            self.run_at(range(91))
        frames = [entry.args[0]["pms5003"] for entry in self.app.display.update.call_args_list]
        self.assertEqual(frames[19].pm25, 7)
        self.assertIsNone(frames[20])
        self.assertEqual(frames[-1].pm25, 7)
        self.assertEqual(sum("PMS5003:" in line for line in logs.output), 2)
        self.assertEqual([entry.args[1] for entry in self.client.publish.call_args_list
                          if entry.args[0].endswith("/pms5003/availability")],
                         ["online", "offline", "offline", "offline", "online"])


class ShutdownTests(ApplicationTestCase):
    """Check signal handling, power-off requests and cleanup after failures."""

    def test_entry_point_registers_shutdown_handlers(self):
        """Both service stop and Ctrl+C request a graceful stop."""
        with (patch.object(application, "load_config", return_value=self.config) as load,
              patch.object(application, "setup_logging") as logging_setup,
              patch.object(application.signal, "signal") as register,
              patch.object(application, "Airsensor", return_value=self.app),
              patch.object(self.app, "initialise"),
              patch.object(self.app, "run")):
            application.main([])
        load.assert_called_once_with(settings.DEFAULT_CONFIG_PATH)
        logging_setup.assert_called_once_with(self.config["general"]["log_level"])
        handlers = dict(call.args for call in register.call_args_list)
        for signum in (application.signal.SIGINT, application.signal.SIGTERM):
            self.app.stopping.clear()
            with self.assertNoLogs(application.logger, "INFO"):
                handlers[signum](signum, None)
            self.assertTrue(self.app.stopping.is_set())

    def test_shutdown_success_leaves_message_visible_before_cleanup(self):
        self.app.display = Mock()
        with patch.object(application.subprocess, "run"), patch.object(application.time, "sleep") as wait:
            self.assertTrue(self.app._power_off())
        self.app.display.show_shutdown.assert_called_once()
        wait.assert_called_once_with(2)
        self.assertTrue(self.app.stopping.is_set())

    def test_denied_shutdown_keeps_running_without_retry(self):
        self.app.display = Mock()
        self.app.shutdown_request.set()
        with (patch.object(application.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "systemctl")),
              self.assertLogs(application.logger, level="ERROR")):
            self.assertFalse(self.app._power_off())
        self.assertFalse(self.app.shutdown_request.is_set())
        self.assertFalse(self.app.stopping.is_set())
        self.app.display.show_shutdown.assert_not_called()

    def test_signal_waits_for_active_read_before_closing_hardware(self):
        """Exercise real workers with the handler invoked during a blocked read."""
        for signum in (application.signal.SIGINT, application.signal.SIGTERM):
            with self.subTest(signum=signum):
                self._check_shutdown_order(signum)

    def _check_shutdown_order(self, signum):
        app = application.Airsensor(self.config)
        app.sensors = Mock(inputs=None, pms5003=None)
        started, release = Event(), Event()
        order = []

        def read():
            started.set()
            release.wait()
            order.append("read finished")
            return {}

        app.sensors.read_environment = read
        app.sensors.close.side_effect = lambda: order.append("closed")
        with ThreadPoolExecutor(max_workers=1) as runner:
            running = runner.submit(app.run)
            try:
                self.assertTrue(started.wait(timeout=3))
                app.handle_signal(signum, None)
                self.assertTrue(app.stopping.is_set())
                app.sensors.close.assert_not_called()
            finally:
                app.stopping.set()
                release.set()
            running.result()
        self.assertEqual(order, ["read finished", "closed"])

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
        with (patch.object(application, "DisplayManager") as display,
              patch.object(application, "SensorManager") as manager,
              patch.object(application, "MQTTManager", side_effect=fatal),
              redirect_stdout(StringIO()), self.assertLogs(application.logger, level="ERROR") as logs):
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
        with (patch.object(application, "load_config", return_value=self.config),
              patch.object(application, "setup_logging"),
              patch.object(application.signal, "signal"),
              patch.object(application, "Airsensor", return_value=self.app),
              patch.object(self.app, "initialise"),
              patch.object(self.app, "_run_loop", side_effect=fatal),
              self.assertLogs(application.logger, level="ERROR") as logs,
              self.assertRaises(SystemExit) as caught):
            application.main([])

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
              self.assertLogs(application.logger, level="ERROR"),
              self.assertRaises(OSError) as caught):
            self.app.run()

        self.assertIs(caught.exception, failure)
        self.app.sensors.close.assert_called_once_with()
        self.app.mqtt.close.assert_called_once_with()
