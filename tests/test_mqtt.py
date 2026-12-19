"""MQTT behaviour without a Pi, broker or Home Assistant instance."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import call

from paho.mqtt.client import MQTT_ERR_NO_CONN

from src.mqtt_manager import MQTTManager
from tests.mqtt_support import BASE_TOPIC, connect_client, make_mqtt, mock_client, published_messages, start_reporting
from tests.sensor_support import sensors


class MQTTTests(unittest.TestCase):
    """Exercise the real manager with only Paho's network client replaced."""

    def setUp(self):
        self.client = mock_client(self)

    def connect(self, failed=False):
        """Simulate a Paho connection response."""
        connect_client(self.client, failed)

    def discovery(self):
        """Collect retained discovery messages and reject duplicate topics."""
        self.connect()
        entities = {}
        for message in self.client.publish.call_args_list:
            topic, body = message.args
            if topic.endswith("/config"):
                self.assertTrue(message.kwargs["retain"])
                self.assertNotIn(topic, entities)
                entities[topic] = json.loads(body)
        return entities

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
                        expected.update(("co2", "temp_diagnostic", "humidity_diagnostic"))
                    if pm:
                        expected.update(("pm1", "pm25", "pm10"))
                    entities = self.discovery()
                    self.assertEqual(set(entities), {f"homeassistant/sensor/airsensor_{k}/config" for k in expected})
                    for topic, entity in entities.items():
                        self.assertEqual(entity["unique_id"], topic.split("/")[2])
                        self.assertEqual(entity["state_class"], "measurement")
                        if entity.get("device_class") in {"temperature", "humidity", "pressure"}:
                            self.assertEqual(entity["suggested_display_precision"], 1)
                        else:
                            self.assertNotIn("suggested_display_precision", entity)
                        self.assertEqual(entity["device"]["identifiers"], ["airsensor_01"])
                        self.assertEqual(entity["device"]["sw_version"], "v2-dev (abc1234)")

    def test_diagnostic_id_and_custom_topics(self):
        """Keep the original BME280 ID even though its topic uses a longer name."""
        device = {"identifier": "pi", "name": "Example sensor", "manufacturer": "Example"}
        make_mqtt(device=device, discovery_prefix="ha")
        sensor = self.discovery()["ha/sensor/airsensor_temp_diagnostic/config"]
        self.assertEqual(sensor["state_topic"], f"{BASE_TOPIC}/temperature_diagnostic")
        self.assertEqual(sensor["entity_category"], "diagnostic")
        self.assertEqual(sensor["device_class"], "temperature")
        self.assertEqual(sensor["suggested_display_precision"], 1)
        self.assertEqual(sensor["device"], {"identifiers": ["pi"], "name": "Example sensor",
                                            "manufacturer": "Example", "sw_version": "v2-dev (abc1234)"})

    def test_availability_depends_on_measurement_source(self):
        """Optional sensors require both device and sensor availability."""
        make_mqtt()
        entities = self.discovery()
        for key, source in (("temperature", "scd41/temperature"), ("humidity", "scd41/humidity"),
                            ("co2", "scd41"), ("pm25", "pms5003")):
            sensor = entities[f"homeassistant/sensor/airsensor_{key}/config"]
            self.assertEqual(sensor["availability_mode"], "all")
            self.assertEqual([item["topic"] for item in sensor["availability"]],
                             [f"{BASE_TOPIC}/availability", f"{BASE_TOPIC}/{source}/availability"])
        self.assertEqual(entities["homeassistant/sensor/airsensor_pm25/config"]["unit_of_measurement"], "μg/m³")
        self.assertEqual(entities["homeassistant/sensor/airsensor_oxi/config"]["unit_of_measurement"], "Ω")

    def test_disabled_groups_stay_offline(self):
        """Keep previously discovered optional entities offline after disabling their source."""
        manager = make_mqtt(scd=False, pm=False)
        self.connect()
        topics = ("scd41/availability", "scd41/temperature/availability", "scd41/humidity/availability",
                  "pms5003/availability")
        for topic in topics:
            self.client.publish.assert_any_call(f"{BASE_TOPIC}/{topic}", "offline", retain=True)
        report = self.publish(manager, enviro=sensors.EnviroData(temperature=20),
                              scd41=sensors.SCD41Data(700, 22, 50, 1000), pms5003=sensors.PMS5003Data(pm25=5))
        self.assertEqual({topic: report[topic] for topic in topics}, dict.fromkeys(topics, "offline"))
        self.assertEqual(report["temperature"], 20)
        self.assertNotIn("co2", report)
        self.assertNotIn("pm25", report)

    def test_default_base_topic(self):
        """Omitting base_topic uses the application fallback."""
        MQTTManager({}, sensors.SensorReport({"scd41": {"enabled": False}, "pms5003": {"enabled": False}}))
        sensor = self.discovery()["homeassistant/sensor/airsensor_lux/config"]
        self.assertEqual(sensor["state_topic"], "airsensor/lux")

    def test_connection_setup(self):
        """Start asynchronously with backoff and a retained Last Will."""
        make_mqtt(broker="example.local", port=1884, username="pi", password="test")
        self.client.connect_async.assert_called_once_with("example.local", 1884)
        self.client.loop_start.assert_called_once()
        self.client.reconnect_delay_set.assert_called_once_with(min_delay=1, max_delay=120)
        self.client.username_pw_set.assert_called_once_with("pi", "test")
        self.client.will_set.assert_called_once_with(f"{BASE_TOPIC}/availability", "offline", qos=1, retain=True)

    def test_reconnect_repeats_discovery(self):
        """A restarted broker needs a complete set of discovery messages."""
        make_mqtt()
        self.connect()
        first = self.client.publish.call_args_list.copy()
        self.assertEqual(len(first), 19)
        self.assertEqual(first[:5], [call(f"{BASE_TOPIC}/availability", "offline", retain=True)] + [
            call(f"{BASE_TOPIC}/{source}/availability", "offline", retain=True)
            for source in ("scd41", "scd41/temperature", "scd41/humidity", "pms5003")
        ])
        self.assertIn(call(f"{BASE_TOPIC}/version", "v2-dev (abc1234)", qos=1, retain=True), first)
        self.client.publish.reset_mock()
        self.connect()
        self.assertEqual(self.client.publish.call_args_list, first)

    def test_reconnect_publishes_fresh_measurements_before_device_is_online(self):
        """Invalidate missing readings and hold cached PM and unsettled SCD41 fields offline."""
        manager = start_reporting(make_mqtt(), self.client, sensors.EnviroData(oxidising=1100, reducing=2000))
        self.client.on_disconnect(self.client, None, None, SimpleNamespace(is_failure=False), None)
        manager.publish_data({"enviro": sensors.EnviroData(oxidising=1200)})
        self.client.publish.assert_not_called()

        self.connect()
        online = call(f"{BASE_TOPIC}/availability", "online", retain=True)
        self.assertNotIn(online, self.client.publish.call_args_list)
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/pms5003/availability", "offline", retain=True)

        self.publish(manager, pms5003=sensors.PMS5003Data(pm25=7, cached=True))
        self.assertNotIn(online, self.client.publish.call_args_list)

        report = self.publish(manager, enviro=sensors.EnviroData(oxidising=1300),
                              scd41=sensors.SCD41Data(701, None, None, 987),
                              pms5003=sensors.PMS5003Data(pm25=7, cached=True))
        self.assertEqual(report["oxi"], 1300)
        self.assertEqual(report["red"], "None")
        self.assertEqual(report["co2"], 701)
        for key in ("temperature", "humidity"):
            self.assertNotIn(key, report)
            self.assertEqual(report[f"scd41/{key}/availability"], "offline")
        self.assertNotIn("pm25", report)
        self.assertNotIn("pms5003/availability", report)
        self.assertEqual(self.client.publish.call_args_list[-1], online)

        self.publish(manager, pms5003=sensors.PMS5003Data(pm1=0, pm25=0, pm10=0))
        messages = self.client.publish.call_args_list
        self.assertLess(messages.index(call(f"{BASE_TOPIC}/pm25", 0)),
                        messages.index(call(f"{BASE_TOPIC}/pms5003/availability", "online", retain=True)))

    def test_failed_publish_leaves_first_report_pending(self):
        """Retry on the next report if the network drops before the batch is sent."""
        manager = make_mqtt(scd=False, pm=False)
        self.connect()
        env = sensors.EnviroData(lux=10)
        successful = self.client.publish.return_value

        def fail_light(topic, _payload, **_options):
            return SimpleNamespace(rc=MQTT_ERR_NO_CONN) if topic == f"{BASE_TOPIC}/lux" else successful

        self.client.publish.side_effect = fail_light
        with self.assertLogs("src.mqtt_manager", level="ERROR") as messages:
            failed = self.publish(manager, enviro=env)
        self.assertIn(f"Could not publish {BASE_TOPIC}/lux", messages.output[0])
        self.assertNotIn("availability", failed)
        self.client.publish.side_effect = None
        retried = self.publish(manager, enviro=env)
        self.assertEqual(retried["lux"], 10)
        self.assertEqual(retried["availability"], "online")

    def test_publish_order_uses_the_report_without_sensor_specific_rules(self):
        """State, group readiness and device readiness are sent in that order for any measurement."""
        measurement = sensors.Measurement("example", "Example", "lx", availability="example/availability")
        report = SimpleNamespace(
            measurements=(measurement,),
            availability_topics=(measurement.availability,),
            prepare=lambda _data: ({measurement: 12}, {measurement.availability: True}),
        )
        manager = MQTTManager({"base_topic": BASE_TOPIC}, report)
        self.connect()
        self.publish(manager)
        self.assertEqual(self.client.publish.call_args_list, [
            call(f"{BASE_TOPIC}/example", 12),
            call(f"{BASE_TOPIC}/example/availability", "online", retain=True),
            call(f"{BASE_TOPIC}/availability", "online", retain=True),
        ])

    def test_rejected_connection_does_not_announce_online(self):
        """Rejected credentials must leave the device offline."""
        make_mqtt()
        with self.assertLogs("src.mqtt_manager", level="ERROR"):
            self.connect(failed=True)
        self.client.publish.assert_not_called()

    def test_offline_skips_measurements(self):
        """Skip stale readings during outages."""
        self.client.is_connected.return_value = False
        make_mqtt().publish_data({})
        self.client.publish.assert_not_called()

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

    def test_bme280_is_primary_without_scd41(self):
        """Use the onboard sensor when the CO2 breakout is absent."""
        manager = make_mqtt(scd=False)
        sensor = self.discovery()["homeassistant/sensor/airsensor_temperature/config"]
        self.assertEqual(sensor["availability"]["topic"], f"{BASE_TOPIC}/availability")
        env = SimpleNamespace(temperature=20, humidity=50, pressure=1001, lux=0, oxidising=1, reducing=2, nh3=3)
        manager.publish_data({"enviro": env})
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/temperature", 20)
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/humidity", 50)

    def test_measurement_precision(self):
        """Round only the MQTT payload, including primary and diagnostic temperatures."""
        env = sensors.EnviroData(temperature=-3.456, humidity=48.327, pressure=1001.784,
                                 lux=18.123, oxidising=1000.123, reducing=2000.678, nh3=3000.456)
        scd = sensors.SCD41Data(co2=701, temperature=21.876, humidity=50.234, timestamp=987)
        pm = sensors.PMS5003Data(pm1=0, pm25=7, pm10=12)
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
        manager.publish_data({"pms5003": sensors.PMS5003Data(pm1=0, pm25=0, pm10=0)})
        for key in ("pm1", "pm25", "pm10"):
            self.client.publish.assert_any_call(f"{BASE_TOPIC}/{key}", 0)

    def publish(self, manager, **data):
        """Return only the messages from this reading cycle, keyed by relative topic."""
        self.client.publish.reset_mock()
        manager.publish_data(data)
        return published_messages(self.client)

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

    def test_invalid_light_is_omitted(self):
        """Skip missing and non-finite values while continuing to publish gas readings."""
        manager = start_reporting(make_mqtt(), self.client, sensors.EnviroData(lux=0))
        for lux in (None, float("nan"), float("inf"), float("-inf")):
            with self.subTest(lux=lux):
                messages = self.publish(manager, enviro=sensors.EnviroData(lux=lux, oxidising=1000))
                self.assertNotIn("lux", messages)
                self.assertEqual(messages["oxi"], 1000)

    def test_partial_readings_keep_valid_measurements(self):
        """A missing field should not suppress its neighbours."""
        cases = [
            ("enviro", sensors.EnviroData(humidity=50), "temperature", "humidity", 50),
            ("enviro", sensors.EnviroData(temperature=20), "humidity", "temperature", 20),
            ("enviro", sensors.EnviroData(oxidising=1000, nh3=3000), "red", "nh3", 3000),
            ("scd41", SimpleNamespace(co2=701, temperature=None, humidity=48), "temperature", "humidity", 48),
            ("pms5003", sensors.PMS5003Data(pm1=None, pm25=7, pm10=12), "pm1", "pm10", 12),
            ("pms5003", sensors.PMS5003Data(pm1=0, pm25=None, pm10=12), "pm25", "pm1", 0),
        ]
        for source, reading, missing, valid, expected in cases:
            with self.subTest(source=source, missing=missing):
                manager = start_reporting(make_mqtt(scd=source == "scd41"), self.client, sensors.EnviroData(lux=0))
                messages = self.publish(manager, **{source: reading})
                if source == "pms5003":
                    self.assertEqual(messages[missing], "None")
                else:
                    self.assertNotIn(missing, messages)
                self.assertEqual(messages.get(valid), expected)

    def test_warmup_and_invalid_samples_have_different_availability(self):
        """An empty PM sample is expected during warm-up. Invalid samples are unusable."""
        manager = make_mqtt()
        self.connect()
        warming = self.publish(manager, pms5003=sensors.PMS5003Data())
        self.assertNotIn("pms5003/availability", warming)
        invalid = self.publish(manager, pms5003=sensors.PMS5003Data(pm25=float("inf")),
                               scd41=SimpleNamespace(co2=None, temperature=float("nan"), humidity=None))
        self.assertEqual(invalid["pms5003/availability"], "offline")
        self.assertEqual(invalid["scd41/availability"], "offline")
        self.assertNotIn("pm25", invalid)
        self.assertNotIn("temperature", invalid)

    def test_shutdown_waits_for_offline_acknowledgement(self):
        """Give the broker time to acknowledge the final retained state."""
        make_mqtt().close()
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/availability", "offline", qos=1, retain=True)
        for source in ("scd41", "scd41/temperature", "scd41/humidity"):
            self.client.publish.assert_any_call(f"{BASE_TOPIC}/{source}/availability", "offline", qos=1, retain=True)
        self.client.publish.return_value.wait_for_publish.assert_called_once_with(timeout=2)
        self.client.disconnect.assert_called_once()
        self.client.loop_stop.assert_called_once()

    def test_shutdown_handles_lost_connection(self):
        """Always release the network loop if the broker drops during shutdown."""
        self.client.publish.return_value.wait_for_publish.side_effect = RuntimeError("disconnected")
        with self.assertLogs("src.mqtt_manager", level="WARNING"):
            make_mqtt().close()
        self.client.disconnect.assert_called_once()
        self.client.loop_stop.assert_called_once()
