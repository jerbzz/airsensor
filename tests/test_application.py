"""Check handover of partial measurements between application components."""

import sys
from concurrent.futures import Future
from contextlib import ExitStack, redirect_stdout
from dataclasses import dataclass
from io import StringIO
from threading import Event
from unittest.mock import Mock, call, patch

from src import mqtt_manager
from tests.mqtt_support import make_mqtt, mock_client, published_messages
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
        modules = {"sensors": sensors, "mqtt_manager": mqtt_manager, "display": Mock(), "yaml": Mock()}
        with patch.dict(sys.modules, modules), patch.object(sys, "path", sys.path.copy()):
            from src import main

        self.main = main
        self.client = mock_client(self)
        self.app = main.Airsensor.__new__(main.Airsensor)
        self.app.config = {}
        self.app.firstcycle = False
        self.app.stopping = Event()
        self.app.display = Mock(hand_near=False)
        self.app.mqtt = make_mqtt()
        self.scd.return_value.measure.return_value = (701, 24, 48, 987)

    def test_startup_announces_version_at_warning_level(self):
        """The service journal should get one version line even with INFO disabled."""
        self.app.config = {"display": {"enabled": False}, "mqtt": {"enabled": False}}
        with (patch.object(self.main, "software_version", return_value="v2.0.0"),
              patch.object(self.main, "SensorManager"),
              self.assertNoLogs(self.main.logger, level="WARNING"),
              redirect_stdout(StringIO()) as output):
            self.app.initialise()
        self.assertEqual(output.getvalue(), "Starting Airsensor v2.0.0\n")

    def cycle(self):
        """Capture display input and MQTT output for just one update."""
        self.client.publish.reset_mock()
        self.app.display.update.reset_mock()
        self.app._update_cycle(self.app._read_sensors())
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
            "BME280": SensorCase(self.bme, "get_temperature", "enviro", "temperature", "temperature_diagnostic", 21.5),
            "LTR559": SensorCase(self.light, "get_lux", "enviro", "lux", "lux", 18),
            "MICS6814": SensorCase(self.gas, "read_all", "enviro", "oxidising", "oxi", 1000),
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
        """A missing humidity value should leave temperature and light available."""
        self.app.sensors = self.manager(scd=True, pm=True)
        self.bme.get_humidity.side_effect = OSError("Humidity unavailable")
        data, published = self.cycle()
        self.assertEqual(data["enviro"].temperature, 21.5)
        self.assertEqual(data["enviro"].lux, 18)
        self.assertEqual(published["temperature_diagnostic"], 21.5)
        self.assertNotIn("humidity_diagnostic", published)
        self.assertEqual(published.get("lux"), 18)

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
        self.app.sensors = sensors.SensorManager({})
        self.pm.return_value.read.return_value.pm_ug_per_m3.side_effect = lambda size: 0
        for second in (30, 40, 210, 240):
            self.clock.monotonic.return_value = second
            self.clock.time.return_value = 1000 + second
            data, published = self.cycle()
            self.assertEqual(data["pms5003"].pm25, 0)
            if second in (30, 240):
                self.assertEqual(published["pm25"], 0)
            else:
                self.assertNotIn("pm25", published)
                self.assertNotIn("pms5003/availability", published_messages(self.client))

    def test_startup_keeps_first_sample_when_pm_already_asleep(self):
        """The second startup read can arrive during the first sleep period."""
        self.app.firstcycle = True
        self.app.sensors = sensors.SensorManager({"pms5003": {"pm_warmup_time": 0}})
        with patch.object(self.app.stopping, "wait", return_value=False):
            _, published = self.cycle()
        self.assertEqual(published["pm25"], 7)
        self.assertNotIn("pm25", self.cycle()[1])

    def test_rotation_continues_during_slow_read(self):
        """A slow second sample must not stall the LCD or repeat MQTT messages."""
        self.app.update_interval = 20
        self.app.display_cycle_time = 5
        self.app.sensors = self.manager()
        self.app.mqtt = Mock()
        first, slow = Future(), Future()
        first.set_result({"timestamp": 0})
        now = 0

        def advance(_):
            nonlocal now
            now += 1
            if now == 27:
                slow.set_result({"timestamp": 27})
            if now == 32:
                self.app.stopping.set()

        frames = []
        self.app.display.update.side_effect = lambda data: frames.append((now, data["timestamp"]))
        executor = Mock()
        executor.submit.side_effect = [first, slow]
        with (patch.object(self.main.time, "monotonic", side_effect=lambda: now),
              patch.object(self.app.stopping, "wait", side_effect=advance)):
            self.app._run_loop(executor)

        self.assertEqual(frames, [(1, 0), (6, 0), (11, 0), (16, 0), (21, 0), (26, 0), (27, 27), (31, 27)])
        self.assertEqual(self.app.display.next_screen.call_count, 6)
        self.assertEqual(executor.submit.call_count, 2)
        self.assertEqual(self.app.mqtt.publish_data.call_args_list, [call(first.result()), call(slow.result())])

    def test_shutdown_during_warmup_leaves_outputs_alone(self):
        """Stop the real worker after the initial read without waiting ten seconds."""
        self.app.firstcycle = True
        self.app.update_interval = 20
        self.app.display_cycle_time = 10
        self.app.sensors = Mock(inputs=None)
        self.app.mqtt = Mock()

        def shutdown():
            self.app.stopping.set()
            return {"pms5003": None}

        self.app.sensors.read_all.side_effect = shutdown
        self.app.run()
        self.app.sensors.read_all.assert_called_once()
        self.app.sensors.close.assert_called_once()
        self.app.mqtt.publish_data.assert_not_called()
        self.app.display.update.assert_not_called()

    def test_hold_past_deadline_then_advance_on_withdrawal(self):
        """Advance during a pending read and allow a full interval on the new screen."""
        self.app.sensors = Mock()
        self.app.display_cycle_time = 5
        self.app.update_interval = 4
        self.app.mqtt = Mock()
        with patch.dict(sys.modules, {"PIL": Mock(), "ST7735": Mock()}):
            from src.display import DisplayManager

        with patch.object(DisplayManager, "_initialise"):
            self.app.display = DisplayManager({"screens": ["co2", "baro"]})
        self.app.display.update = Mock()
        self.app.display.next_screen = Mock()
        now = 0
        blocked = Future()

        def submit(read):
            result = Future()
            if read == self.app.sensors.read_inputs:
                result.set_result(sensors.EnviroData(proximity=1800 if 2 <= now < 8 else 0))
            elif now == 0:
                result.set_result({"timestamp": 0})
            else:
                return blocked
            return result

        def advance(_):
            nonlocal now
            now += 1
            if now == 15:
                self.app.stopping.set()

        turns = []
        self.app.display.next_screen.side_effect = lambda: turns.append(now)
        executor = Mock()
        executor.submit.side_effect = submit
        with (patch.object(self.main.time, "monotonic", side_effect=lambda: now),
              patch.object(self.app.stopping, "wait", side_effect=advance)):
            self.app._run_loop(executor)
        self.assertEqual(turns, [9, 14])
        self.app.mqtt.publish_data.assert_called_once_with({"timestamp": 0})
        self.assertEqual(executor.submit.call_args_list.count(call(self.app._read_sensors)), 2)
