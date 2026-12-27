"""MQTT behaviour without a Pi, broker or Home Assistant instance."""

import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import call, patch

from paho.mqtt.client import MQTT_ERR_NO_CONN
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from airsensor.mqtt_manager import MQTTManager, MQTTSetupError
from airsensor.reporting import Measurement
from airsensor.settings import DEFAULTS
from tests.mqtt_support import BASE_TOPIC, connect_client, make_mqtt, mock_client, published_messages, start_reporting
from tests.sensor_support import sensors


class MQTTTestCase(unittest.TestCase):
    """Exercise the real manager with only Paho's network client replaced."""

    def setUp(self):
        self.client = mock_client(self)

    def connect(self, failed=False):
        """Simulate a Paho connection response."""
        connect_client(self.client, failed)

    def discovery(self, topic="homeassistant/device/airsensor_01/config"):
        """Return the single retained device payload from this connection."""
        self.connect()
        messages = [message for message in self.client.publish.call_args_list
                    if message.args[0].endswith("/config") and message.kwargs.get("retain")]
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].args[0], topic)
        return json.loads(messages[0].args[1])

    def publish(self, manager, **data):
        """Return only the messages from this reading cycle, keyed by relative topic."""
        self.client.publish.reset_mock()
        manager.publish_data(data)
        return published_messages(self.client)


class DiscoveryTests(MQTTTestCase):
    """Check device identity, topics and Home Assistant discovery updates."""

    def test_hardware_combinations(self):
        """Only configured hardware should contribute entities."""
        base = {"temperature", "humidity", "pressure", "lux", "oxi", "red", "nh3"}
        for scd in (False, True):
            for pm in (False, True):
                with self.subTest(scd=scd, pm=pm):
                    self.client.reset_mock()
                    make_mqtt(scd, pm)
                    expected = base.copy()
                    if scd:
                        expected.update(("co2", "temperature_diagnostic", "humidity_diagnostic"))
                    if pm:
                        expected.update(("pm1", "pm25", "pm10"))
                    payload = self.discovery()
                    self.assertEqual(payload["device"]["identifiers"], ["airsensor_01"])
                    self.assertEqual(payload["device"]["sw_version"], "v2-dev (abc1234)")
                    self.assertEqual(payload["origin"], {"name": "Airsensor", "sw_version": "v2-dev (abc1234)"})
                    entities = payload["components"]
                    self.assertEqual(set(entities), expected)
                    for gas in ("oxi", "red", "nh3"):
                        self.assertEqual(entities[gas]["unit_of_measurement"], "Ω")
                    for key, entity in entities.items():
                        self.assertEqual(entity["platform"], "sensor")
                        self.assertEqual(entity["unique_id"], f"airsensor_01-{key}")
                        self.assertEqual(entity["state_topic"], f"{BASE_TOPIC}/{key}")
                        self.assertEqual(entity["state_class"], "measurement")
                        if entity.get("device_class") in {"temperature", "humidity", "pressure"}:
                            self.assertEqual(entity["suggested_display_precision"], 1)
                        else:
                            self.assertNotIn("suggested_display_precision", entity)
                        self.assertNotIn("device", entity)

    def test_diagnostics_and_device_metadata(self):
        """Keep the BME280 comparisons in the device's diagnostic section."""
        make_mqtt(device={"identifier": "pi", "name": "Example sensor", "manufacturer": "Example", "model": "Test"},
                  discovery_prefix="ha")
        payload = self.discovery("ha/device/pi/config")
        self.assertEqual(payload["device"], {"identifiers": ["pi"], "name": "Example sensor",
                                             "manufacturer": "Example", "model": "Test",
                                             "sw_version": "v2-dev (abc1234)"})
        components = payload["components"]
        for key in ("temperature", "humidity"):
            self.assertEqual(components[f"{key}_diagnostic"]["entity_category"], "diagnostic")
            self.assertNotIn("entity_category", components[key])

    def test_monitors_have_distinct_discovery_topics_and_unique_ids(self):
        """Two monitors can share a broker when configured with separate identities and topics."""
        unique_ids = set()
        for name in ("kitchen", "hallway"):
            self.client.publish.reset_mock()
            make_mqtt(device={"identifier": name}, base_topic=f"readings/{name}")
            payload = self.discovery(f"homeassistant/device/{name}/config")
            components = payload["components"]
            ids = {sensor["unique_id"] for sensor in components.values()}
            self.assertTrue(unique_ids.isdisjoint(ids))
            unique_ids.update(ids)
            self.assertEqual(payload["device"]["identifiers"], [name])
            self.assertEqual(payload["availability"], [{"topic": f"readings/{name}/availability"}])
            self.assertEqual(components["lux"]["state_topic"], f"readings/{name}/lux")

    def test_automatic_ids_use_the_full_pi_serial(self):
        """Different boards get separate IDs even if their shorter serials match."""
        for serial in ("01234567abcdef01", "76543210abcdef01"):
            with self.subTest(serial=serial):
                self.client.reset_mock()
                raw = serial.upper().encode() + b"\0"
                with patch("airsensor.mqtt_manager.Path.read_bytes", return_value=raw) as read:
                    make_mqtt(device={}, base_topic="")
                    identifier = f"airsensor_{serial}"
                    payload = self.discovery(f"homeassistant/device/{identifier}/config")
                    self.assertEqual(payload["device"]["identifiers"], [identifier])
                    self.assertEqual(payload["components"]["lux"]["unique_id"], f"{identifier}-lux")
                    self.assertEqual(payload["components"]["lux"]["state_topic"], f"{identifier}/readings/lux")
                    self.client.will_set.assert_called_once_with(
                        f"{identifier}/readings/availability", "offline", qos=1, retain=True)
                    read.assert_called_once_with()

    def test_automatic_id_can_use_the_standard_serial_property(self):
        """Earlier firmware can supply the default device-tree serial instead."""
        with patch("airsensor.mqtt_manager.Path.read_bytes", side_effect=[FileNotFoundError(), b"abcdef01\0"]):
            make_mqtt(device={"identifier": ""})
        self.discovery("homeassistant/device/airsensor_abcdef01/config")

    def test_explicit_id_needs_no_serial_lookup(self):
        """A configured identity can follow the monitor to another board."""
        with patch("airsensor.mqtt_manager.Path.read_bytes") as read:
            make_mqtt(device={"identifier": "hallway"})
            self.discovery("homeassistant/device/hallway/config")
        read.assert_not_called()

    def test_missing_serial_skips_discovery_and_keeps_manual_mqtt(self):
        """Avoid a shared discovery ID if the device tree has no usable value."""
        with patch("airsensor.mqtt_manager.Path.read_bytes", side_effect=[b"0000000000000000\0", b"invalid\0"]):
            with self.assertLogs("airsensor.mqtt_manager", level="WARNING") as logs:
                manager = make_mqtt(device={})
        self.assertIn("Set mqtt.device.identifier", logs.output[0])
        self.connect()
        self.assertFalse(any(message.args[0].endswith("/config") for message in self.client.publish.call_args_list))
        messages = self.publish(manager, enviro=sensors.EnviroData(lux=10))
        self.assertEqual(messages["lux"], 10)
        self.assertEqual(messages["availability"], "online")

    def test_availability_depends_on_measurement_source(self):
        """Optional sensors require both device and sensor availability."""
        make_mqtt()
        payload = self.discovery()
        self.assertEqual(payload["availability"], [{"topic": f"{BASE_TOPIC}/availability"}])
        entities = payload["components"]
        self.assertNotIn("availability", entities["lux"])
        for key, source in (("temperature", "scd41/temperature"), ("humidity", "scd41/humidity"),
                            ("co2", "scd41"), ("pm25", "pms5003")):
            sensor = entities[key]
            self.assertEqual(sensor["availability_mode"], "all")
            self.assertEqual([item["topic"] for item in sensor["availability"]],
                             [f"{BASE_TOPIC}/availability", f"{BASE_TOPIC}/{source}/availability"])
        self.assertEqual(entities["pm25"]["unit_of_measurement"], "μg/m³")
        self.assertEqual(entities["oxi"]["unit_of_measurement"], "Ω")

    def test_default_base_topic(self):
        """An explicit device identifier can also supply the default topic."""
        make_mqtt(scd=False, pm=False, base_topic="")
        payload = self.discovery()
        self.assertEqual(payload["device"]["manufacturer"], "Pimoroni")
        sensor = payload["components"]["lux"]
        self.assertEqual(sensor["state_topic"], "airsensor_01/readings/lux")

    def test_explicit_base_topic_is_kept_with_automatic_discovery_id(self):
        """A configured topic takes precedence even when it is the previous default."""
        with patch("airsensor.mqtt_manager.Path.read_bytes", return_value=b"0123456789abcdef\0"):
            manager = make_mqtt(device={}, base_topic="airsensor/readings")
        payload = self.discovery("homeassistant/device/airsensor_0123456789abcdef/config")
        self.assertEqual(payload["components"]["lux"]["state_topic"], "airsensor/readings/lux")
        manager.publish_data({"enviro": sensors.EnviroData(lux=10)})
        self.client.publish.assert_any_call("airsensor/readings/lux", 10)
        self.client.publish.assert_any_call("airsensor/readings/availability", "online", retain=True)

    def test_automatic_base_topic_also_works_without_discovery(self):
        """Manual MQTT consumers can use the serial-based default topic."""
        with patch("airsensor.mqtt_manager.Path.read_bytes", return_value=b"0123456789abcdef\0"):
            manager = make_mqtt(device={}, base_topic="", discovery=False)
        self.connect()
        self.assertEqual(manager.base_topic, "airsensor_0123456789abcdef/readings")
        self.client.publish.assert_any_call(f"{manager.base_topic}/version", manager.version, qos=1, retain=True)
        self.assertFalse(any(message.args[0].endswith("/config") for message in self.client.publish.call_args_list))

    def test_control_removal_preserves_retained_discovery_on_reconnect(self):
        """Send a temporary removal followed by the same clean payload on each connection."""
        make_mqtt(allow_shutdown=False)
        self.connect()
        self.connect()
        configs = [c for c in self.client.publish.call_args_list if c.args[0].endswith("/config")]
        self.assertEqual(len(configs), 4)
        self.assertEqual(configs[:2], configs[2:])
        removal, retained = configs[:2]
        self.assertFalse(removal.kwargs.get("retain", False))
        self.assertTrue(retained.kwargs["retain"])
        payload = json.loads(removal.args[1])
        self.assertEqual(payload["components"].pop("shutdown"), {"platform": "button"})
        self.assertEqual(payload["components"].pop("display_screen"), {"platform": "select"})
        self.assertEqual(payload["components"].pop("display_interval"), {"platform": "number"})
        self.assertEqual(payload, json.loads(retained.args[1]))

    def test_reconnect_repeats_discovery(self):
        """A restarted broker needs a complete set of discovery messages."""
        make_mqtt()
        self.connect()
        first = self.client.publish.call_args_list.copy()
        self.assertEqual(len(first), 8)
        self.assertEqual(first[:5], [call(f"{BASE_TOPIC}/availability", "offline", retain=True)] + [
            call(f"{BASE_TOPIC}/{source}/availability", "offline", retain=True)
            for source in ("scd41", "scd41/temperature", "scd41/humidity", "pms5003")
        ])
        self.assertIn(call(f"{BASE_TOPIC}/version", "v2-dev (abc1234)", qos=1, retain=True), first)
        self.client.publish.reset_mock()
        self.connect()
        self.assertEqual(self.client.publish.call_args_list, first)

    def test_manual_configuration_still_publishes(self):
        """Disabling discovery must leave state publishing active."""
        manager = make_mqtt(discovery=False, version="v2.0.0")
        self.connect()
        self.assertEqual(self.client.publish.call_args_list, [
            call(f"{BASE_TOPIC}/availability", "offline", retain=True),
            call(f"{BASE_TOPIC}/scd41/availability", "offline", retain=True),
            call(f"{BASE_TOPIC}/scd41/temperature/availability", "offline", retain=True),
            call(f"{BASE_TOPIC}/scd41/humidity/availability", "offline", retain=True),
            call(f"{BASE_TOPIC}/pms5003/availability", "offline", retain=True),
            call(f"{BASE_TOPIC}/version", "v2.0.0", qos=1, retain=True),
        ])
        manager.publish_data({"scd41": SimpleNamespace(co2=700, temperature=21.23, humidity=45)})
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/co2", 700)
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/temperature", 21.23)


class SessionTests(MQTTTestCase):
    """Check connection, recovery, availability ordering and shutdown."""

    def test_connection_setup(self):
        """Start asynchronously with backoff and a retained Last Will."""
        make_mqtt(broker="example.local", port=1884, username="pi", password="test")
        self.client.connect_async.assert_called_once_with("example.local", 1884)
        self.client.loop_start.assert_called_once()
        self.client.reconnect_delay_set.assert_called_once_with(min_delay=1, max_delay=120)
        self.client.username_pw_set.assert_called_once_with("pi", "test")
        self.client.will_set.assert_called_once_with(f"{BASE_TOPIC}/availability", "offline", qos=1, retain=True)

    def test_network_loop_start_result_and_unexpected_error(self):
        """Handle Paho failure codes while leaving programming errors visible."""
        self.client.loop_start.return_value = MQTT_ERR_NO_CONN
        with self.assertRaisesRegex(MQTTSetupError, "network loop"):
            make_mqtt()
        self.client.connect_async.side_effect = TypeError("unexpected")
        with self.assertRaisesRegex(TypeError, "unexpected"):
            make_mqtt()

    def test_failed_connection_publications_retry_before_online(self):
        """A partial connection must not leave the device online with stale data."""
        topics = (f"{BASE_TOPIC}/availability", f"{BASE_TOPIC}/pms5003/availability",
                  f"{BASE_TOPIC}/version", "homeassistant/device/airsensor_01/config")
        for topic in topics:
            with self.subTest(topic=topic):
                manager = make_mqtt()

                def publish(name, _payload, failed_topic=topic, **_options):
                    if name == failed_topic:
                        return SimpleNamespace(rc=MQTT_ERR_NO_CONN)
                    return self.client.publish.return_value

                self.client.publish.side_effect = publish
                with self.assertLogs("airsensor.mqtt_manager", "ERROR") as logs:
                    self.connect()
                    failed = self.publish(manager, enviro=sensors.EnviroData(lux=7))
                self.client.publish.side_effect = None
                self.assertIn(topic, logs.output[0])
                self.assertNotEqual(failed.get("availability"), "online")
                self.assertNotIn("lux", failed)
                recovered = self.publish(manager, enviro=sensors.EnviroData(lux=8))
                self.assertEqual(recovered["lux"], 8)
                self.assertEqual(recovered["availability"], "online")
                self.assertTrue(any(c.args[0] == topic for c in self.client.publish.call_args_list))

    def test_reconnect_publishes_fresh_measurements_before_device_is_online(self):
        """Invalidate missing readings and hold waiting PM and unsettled SCD41 fields offline."""
        manager = start_reporting(make_mqtt(), self.client, sensors.EnviroData(oxidising=1100, reducing=2000))
        self.client.on_disconnect(self.client, None, None, SimpleNamespace(is_failure=False), None)
        manager.publish_data({"enviro": sensors.EnviroData(oxidising=1200)})
        self.client.publish.assert_not_called()

        self.connect()
        online = call(f"{BASE_TOPIC}/availability", "online", retain=True)
        self.assertNotIn(online, self.client.publish.call_args_list)
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/pms5003/availability", "offline", retain=True)

        self.publish(manager)
        self.assertNotIn(online, self.client.publish.call_args_list)

        report = self.publish(manager, enviro=sensors.EnviroData(oxidising=1300),
                              scd41=sensors.SCD41Data(701, None, None, 987))
        self.assertEqual(report["oxi"], 1300)
        self.assertEqual(report["red"], "None")
        self.assertEqual(report["co2"], 701)
        for key in ("temperature", "humidity"):
            self.assertNotIn(key, report)
            self.assertEqual(report[f"scd41/{key}/availability"], "offline")
        self.assertNotIn("pm25", report)
        self.assertNotIn("pms5003/availability", report)
        self.assertEqual(self.client.publish.call_args_list[-1], online)

        self.publish(manager, pms5003=sensors.PMS5003Data(acquired_at=0, pm1=0, pm25=0, pm10=0))
        messages = self.client.publish.call_args_list
        self.assertLess(messages.index(call(f"{BASE_TOPIC}/pm25", 0)),
                        messages.index(call(f"{BASE_TOPIC}/pms5003/availability", "online", retain=True)))

    def test_reconnect_requires_a_new_pm_frame_even_after_other_sensors_report(self):
        manager = make_mqtt()
        self.connect()
        pending = sensors.PMS5003Data(pm25=7, acquired_at=9)
        with patch("airsensor.mqtt_manager.monotonic", return_value=10):
            self.connect()
        data = {"enviro": sensors.EnviroData(lux=18), "pms5003": pending}
        self.client.publish.reset_mock()
        manager.publish_data(data)
        self.assertIs(data["pms5003"], pending)
        report = published_messages(self.client)
        self.assertEqual(report["lux"], 18)
        self.assertEqual(report["availability"], "online")
        self.assertNotIn("pm25", report)
        self.assertNotIn("pms5003/availability", report)
        for old in (pending, sensors.PMS5003Data(pm25=7)):
            report = self.publish(manager, pms5003=old)
            self.assertNotIn("pm25", report)
            self.assertNotIn("pms5003/availability", report)
        report = self.publish(manager, pms5003=sensors.PMS5003Data(pm25=0, acquired_at=10))
        self.assertEqual(report["pm25"], 0)
        self.assertEqual(report["pms5003/availability"], "online")

    def test_online_status_logged_once_per_connection_with_measurements(self):
        manager = make_mqtt()
        with self.assertLogs("airsensor.mqtt_manager", level="INFO") as logs:
            for _ in range(2):
                self.connect()
                self.publish(manager)
                self.publish(manager, enviro=sensors.EnviroData(lux=0))
                self.publish(manager, enviro=sensors.EnviroData(lux=1))
        self.assertEqual([r.getMessage() for r in logs.records], [
            "Connected to MQTT broker", "First MQTT report and online status queued",
        ] * 2)

    def test_failed_publish_leaves_first_report_pending(self):
        """Retry on the next report if the network drops before the batch is sent."""
        manager = make_mqtt(scd=False, pm=False)
        self.connect()
        env = sensors.EnviroData(lux=10)
        successful = self.client.publish.return_value

        def fail_light(topic, _payload, **_options):
            return SimpleNamespace(rc=MQTT_ERR_NO_CONN) if topic == f"{BASE_TOPIC}/lux" else successful

        self.client.publish.side_effect = fail_light
        with self.assertLogs("airsensor.mqtt_manager", level="ERROR") as messages:
            failed = self.publish(manager, enviro=env)
        self.assertIn(f"Could not publish {BASE_TOPIC}/lux", messages.output[0])
        self.assertNotIn("availability", failed)
        self.client.publish.side_effect = None
        retried = self.publish(manager, enviro=env)
        self.assertEqual(retried["lux"], 10)
        self.assertEqual(retried["availability"], "online")

    def test_rejected_connection_does_not_announce_online(self):
        """Log the broker's reason once per attempt and leave the device offline."""
        make_mqtt()
        disconnect = ReasonCode(PacketTypes.DISCONNECT, "Unspecified error")
        with self.assertLogs("airsensor.mqtt_manager", level="WARNING") as logs:
            for _ in range(2):
                self.connect(failed=True)
                self.client.on_disconnect(self.client, None, None, disconnect, None)
        self.assertEqual(logs.output, ["ERROR:airsensor.mqtt_manager:MQTT connection rejected: Not authorized"] * 2)
        self.client.publish.assert_not_called()

    def test_disconnect_without_rejection_still_warns(self):
        """Keep transport warnings before a CONNACK and after a successful reconnect."""
        make_mqtt()
        disconnect = ReasonCode(PacketTypes.DISCONNECT, "Unspecified error")
        with self.assertLogs("airsensor.mqtt_manager", level="WARNING") as logs:
            self.client.on_disconnect(self.client, None, None, disconnect, None)
            self.connect(failed=True)
            self.client.on_disconnect(self.client, None, None, disconnect, None)
            self.connect()
            self.client.on_disconnect(self.client, None, None, disconnect, None)
        self.assertEqual(logs.output, [
            "WARNING:airsensor.mqtt_manager:MQTT disconnected: Unspecified error, retrying",
            "ERROR:airsensor.mqtt_manager:MQTT connection rejected: Not authorized",
            "WARNING:airsensor.mqtt_manager:MQTT disconnected: Unspecified error, retrying",
        ])

    def test_offline_skips_measurements(self):
        """Skip stale readings during outages."""
        self.client.is_connected.return_value = False
        make_mqtt().publish_data({})
        self.client.publish.assert_not_called()

    def test_shutdown_waits_for_offline_acknowledgement(self):
        """Give the broker time to acknowledge the final retained state."""
        make_mqtt().close()
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/availability", "offline", qos=1, retain=True)
        for source in ("scd41", "scd41/temperature", "scd41/humidity"):
            self.client.publish.assert_any_call(f"{BASE_TOPIC}/{source}/availability", "offline", qos=1, retain=True)
        self.client.publish.return_value.wait_for_publish.assert_called_once_with(timeout=2)
        self.client.disconnect.assert_called_once()
        self.client.loop_stop.assert_called_once()

    def test_failed_group_shutdown_still_queues_device_offline(self):
        """One failed group must not suppress the retained device status."""
        manager = make_mqtt()
        success = self.client.publish.return_value
        self.client.publish.side_effect = [SimpleNamespace(rc=MQTT_ERR_NO_CONN)] + [success] * 4
        with self.assertLogs("airsensor.mqtt_manager", "WARNING") as logs:
            manager.close()
        self.assertIn("scd41/availability", logs.output[0])
        self.client.publish.assert_called_with(f"{BASE_TOPIC}/availability", "offline", qos=1, retain=True)
        success.wait_for_publish.assert_called_once_with(timeout=2)

    def test_shutdown_handles_lost_connection(self):
        """Always release the network loop if the broker drops during shutdown."""
        self.client.publish.return_value.wait_for_publish.side_effect = RuntimeError("disconnected")
        with self.assertLogs("airsensor.mqtt_manager", level="WARNING"):
            make_mqtt().close()
        self.client.disconnect.assert_called_once()
        self.client.loop_stop.assert_called_once()


class MeasurementTests(MQTTTestCase):
    """Check published values, precision and availability for each measurement."""

    def test_disabled_groups_stay_offline(self):
        """Keep previously discovered optional entities offline after disabling their source."""
        manager = make_mqtt(scd=False, pm=False)
        self.connect()
        topics = ("scd41/availability", "scd41/temperature/availability", "scd41/humidity/availability",
                  "pms5003/availability")
        for topic in topics:
            self.client.publish.assert_any_call(f"{BASE_TOPIC}/{topic}", "offline", retain=True)
        report = self.publish(manager, enviro=sensors.EnviroData(temperature=20),
                              scd41=sensors.SCD41Data(700, 22, 50, 1000),
                              pms5003=sensors.PMS5003Data(acquired_at=0, pm25=5))
        self.assertEqual({topic: report[topic] for topic in topics}, dict.fromkeys(topics, "offline"))
        self.assertEqual(report["temperature"], 20)
        self.assertNotIn("co2", report)
        self.assertNotIn("pm25", report)

    def test_publish_order_uses_the_report_without_sensor_specific_rules(self):
        """State, group readiness and device readiness are sent in that order for any measurement."""
        measurement = Measurement("example", "Example", "lx", availability="example/availability")
        report = SimpleNamespace(
            measurements=(measurement,),
            availability_topics=(measurement.availability,),
            prepare=lambda _data: ({measurement: 12}, {measurement.availability: True}),
        )
        config = deepcopy(DEFAULTS["mqtt"])
        config.update(base_topic=BASE_TOPIC, discovery=False)
        manager = MQTTManager(config, report)
        self.connect()
        self.publish(manager)
        self.assertEqual(self.client.publish.call_args_list, [
            call(f"{BASE_TOPIC}/example", 12),
            call(f"{BASE_TOPIC}/example/availability", "online", retain=True),
            call(f"{BASE_TOPIC}/availability", "online", retain=True),
        ])

    def test_bme280_is_primary_without_scd41(self):
        """Use the onboard sensor when the CO2 breakout is absent."""
        manager = make_mqtt(scd=False)
        payload = self.discovery()
        sensor = payload["components"]["temperature"]
        self.assertNotIn("availability", sensor)
        self.assertEqual(payload["availability"], [{"topic": f"{BASE_TOPIC}/availability"}])
        env = SimpleNamespace(temperature=20, humidity=50, pressure=1001, lux=0, oxidising=1, reducing=2, nh3=3)
        manager.publish_data({"enviro": env})
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/temperature", 20)
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/humidity", 50)

    def test_measurement_precision(self):
        """Round only the MQTT payload, including primary and diagnostic temperatures."""
        env = sensors.EnviroData(temperature=-3.456, humidity=48.327, pressure=1001.784,
                                 lux=18.123, oxidising=1000.123, reducing=2000.678, nh3=3000.456)
        scd = sensors.SCD41Data(co2=701, temperature=21.876, humidity=50.234, acquired_at=987)
        pm = sensors.PMS5003Data(acquired_at=0, pm1=0, pm25=7, pm10=12)
        for enabled in (False, True):
            with self.subTest(scd41=enabled):
                manager = make_mqtt(scd=enabled)
                self.connect()
                messages = self.publish(manager, enviro=env, scd41=scd, pms5003=pm)
                suffix = "_diagnostic" if enabled else ""
                expected = {
                    f"temperature{suffix}": -3.46, f"humidity{suffix}": 48.33,
                    "pressure": 1001.78, "lux": 18.1, "oxi": 1000, "red": 2001,
                    "nh3": 3000, "pm1": 0, "pm25": 7, "pm10": 12,
                }
                if enabled:
                    expected.update(co2=701, temperature=21.88, humidity=50.23)
                for key, value in expected.items():
                    self.assertEqual(messages[key], value, key)
                    self.assertIs(type(messages[key]), type(value), key)

    def test_zero_particulates_are_valid(self):
        """Distinguish clean air from missing measurements."""
        manager = make_mqtt()
        self.connect()
        manager.publish_data({"pms5003": sensors.PMS5003Data(acquired_at=0, pm1=0, pm25=0, pm10=0)})
        for key in ("pm1", "pm25", "pm10"):
            self.client.publish.assert_any_call(f"{BASE_TOPIC}/{key}", 0)

    def test_offline_scd41_keeps_bme280_diagnostic(self):
        """Do not switch temperature sources during an outage."""
        manager = make_mqtt()
        self.connect()
        env = sensors.EnviroData(temperature=30, humidity=35)
        offline = self.publish(manager, enviro=env, scd41=None, pms5003=None)
        self.assertEqual(offline["availability"], "online")
        for sensor in ("scd41", "scd41/temperature", "scd41/humidity", "pms5003"):
            self.assertEqual(offline[f"{sensor}/availability"], "offline")
        self.assertEqual(offline["temperature_diagnostic"], 30)
        self.assertEqual(offline["humidity_diagnostic"], 35)
        for topic in ("temperature", "humidity", "co2", "pm1", "pm25", "pm10"):
            self.assertNotIn(topic, offline)

        scd = SimpleNamespace(co2=701, temperature=21, humidity=48)
        recovered = self.publish(manager, enviro=env, scd41=scd)
        self.assertEqual(recovered["scd41/availability"], "online")
        self.assertEqual(recovered["temperature"], 21)
        self.assertEqual(recovered["humidity"], 48)
        self.assertEqual(recovered["co2"], 701)

    def test_scd41_thermal_availability_tracks_each_measurement(self):
        """CO2 remains online during settling; publish fresh values before availability."""
        manager = make_mqtt()
        self.connect()
        settling = self.publish(manager, scd41=sensors.SCD41Data(701, None, None, 987))
        self.assertEqual(settling["co2"], 701)
        self.assertEqual(settling["scd41/availability"], "online")
        for key in ("temperature", "humidity"):
            self.assertNotIn(key, settling)
            self.assertEqual(settling[f"scd41/{key}/availability"], "offline")
        partial = self.publish(manager, scd41=sensors.SCD41Data(702, 21.5, None, 1168))
        self.assertEqual(partial["scd41/temperature/availability"], "online")
        self.assertEqual(partial["scd41/humidity/availability"], "offline")
        self.assertLess(self.client.publish.call_args_list.index(call(f"{BASE_TOPIC}/temperature", 21.5)),
                        self.client.publish.call_args_list.index(call(
                            f"{BASE_TOPIC}/scd41/temperature/availability", "online", retain=True)))
        ready = self.publish(manager, scd41=sensors.SCD41Data(703, 21.5, 48, 1173))
        self.assertEqual(ready["scd41/humidity/availability"], "online")
        self.assertEqual(ready["humidity"], 48)

    def test_zero_and_subzero_readings(self):
        """Zero is a measurement and temperatures may be negative."""
        manager = make_mqtt(scd=False)
        self.connect()
        for temperature in (0, -3.5):
            with self.subTest(temperature=temperature):
                env = sensors.EnviroData(temperature=temperature, humidity=0, lux=0)
                messages = self.publish(manager, enviro=env)
                self.assertEqual(messages["temperature"], temperature)
                self.assertEqual(messages["humidity"], 0)
                self.assertEqual(messages["lux"], 0)

    def test_invalid_light_is_cleared_on_every_report(self):
        """Clear missing and non-finite values while continuing to publish gas readings."""
        manager = start_reporting(make_mqtt(), self.client, sensors.EnviroData(lux=0))
        for lux in (None, float("nan"), float("inf"), float("-inf")):
            with self.subTest(lux=lux):
                messages = self.publish(manager, enviro=sensors.EnviroData(lux=lux, oxidising=1000))
                self.assertEqual(messages["lux"], "None")
                self.assertEqual(messages["oxi"], 1000)

    def test_partial_readings_keep_valid_measurements(self):
        """A missing field should not suppress its neighbours."""
        cases = [
            ("enviro", sensors.EnviroData(humidity=50), "temperature", "humidity", 50),
            ("enviro", sensors.EnviroData(temperature=20), "humidity", "temperature", 20),
            ("enviro", sensors.EnviroData(oxidising=1000, nh3=3000), "red", "nh3", 3000),
            ("scd41", SimpleNamespace(co2=701, temperature=None, humidity=48), "temperature", "humidity", 48),
            ("pms5003", sensors.PMS5003Data(acquired_at=0, pm1=None, pm25=7, pm10=12), "pm1", "pm10", 12),
            ("pms5003", sensors.PMS5003Data(acquired_at=0, pm1=0, pm25=None, pm10=12), "pm25", "pm1", 0),
        ]
        for source, reading, missing, valid, expected in cases:
            with self.subTest(source=source, missing=missing):
                manager = start_reporting(make_mqtt(scd=source == "scd41"), self.client, sensors.EnviroData(lux=0))
                messages = self.publish(manager, **{source: reading})
                if source in ("enviro", "pms5003"):
                    self.assertEqual(messages[missing], "None")
                else:
                    self.assertNotIn(missing, messages)
                self.assertEqual(messages.get(valid), expected)

    def test_warmup_and_invalid_samples_have_different_availability(self):
        """Waiting leaves PM availability alone, while an unusable sample marks it offline."""
        manager = make_mqtt()
        self.connect()
        warming = self.publish(manager)
        self.assertNotIn("pms5003/availability", warming)
        invalid = self.publish(manager, pms5003=sensors.PMS5003Data(acquired_at=0, pm25=float("inf")),
                               scd41=SimpleNamespace(co2=None, temperature=float("nan"), humidity=None))
        self.assertEqual(invalid["pms5003/availability"], "offline")
        self.assertEqual(invalid["scd41/availability"], "offline")
        self.assertNotIn("pm25", invalid)
        self.assertNotIn("temperature", invalid)
