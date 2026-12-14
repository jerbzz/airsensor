"""MQTT behaviour without a Pi, broker or Home Assistant instance."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import call, patch

from src.mqtt_manager import MQTTManager


class MQTTTests(unittest.TestCase):
    """Exercise the real manager with only Paho's network client replaced."""

    def setUp(self):
        patcher = patch("src.mqtt_manager.mqtt.Client", autospec=True)
        self.client = patcher.start().return_value
        self.addCleanup(patcher.stop)
        self.client.is_connected.return_value = True

    def manager(self, scd=True, pm=True, **settings):
        """Build the manager with the selected add-ons and MQTT settings."""
        return MQTTManager({
            "mqtt": {"base_topic": "hall", **settings},
            "scd41": {"enabled": scd},
            "pms5003": {"enabled": pm},
        })

    def connect(self, failed=False):
        """Simulate a Paho connection response."""
        reason = SimpleNamespace(is_failure=failed)
        self.client.on_connect(self.client, None, None, reason, None)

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
                    self.manager(scd, pm)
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
                        self.assertEqual(entity["device"]["identifiers"], ["airsensor_01"])

    def test_diagnostic_id_and_custom_topics(self):
        """Keep the original BME280 ID even though its topic uses a longer name."""
        device = {"identifier": "pi", "name": "Hallway", "manufacturer": "Example"}
        self.manager(device=device, discovery_prefix="ha")
        sensor = self.discovery()["ha/sensor/airsensor_temp_diagnostic/config"]
        self.assertEqual(sensor["state_topic"], "hall/temperature_diagnostic")
        self.assertEqual(sensor["entity_category"], "diagnostic")
        self.assertEqual(sensor["device"], {"identifiers": ["pi"], "name": "Hallway", "manufacturer": "Example"})

    def test_availability_depends_on_measurement_source(self):
        """Optional sensors require both device and sensor availability."""
        self.manager()
        entities = self.discovery()
        for key, source in (("temperature", "scd41"), ("co2", "scd41"), ("pm25", "pms5003")):
            sensor = entities[f"homeassistant/sensor/airsensor_{key}/config"]
            self.assertEqual(sensor["availability_mode"], "all")
            self.assertEqual([item["topic"] for item in sensor["availability"]],
                             ["hall/availability", f"hall/{source}/availability"])
        self.assertEqual(entities["homeassistant/sensor/airsensor_pm25/config"]["unit_of_measurement"], "μg/m³")
        self.assertEqual(entities["homeassistant/sensor/airsensor_oxi/config"]["unit_of_measurement"], "Ω")

    def test_connection_setup(self):
        """Start asynchronously with backoff and a retained Last Will."""
        self.manager(broker="example.local", port=1884, username="pi", password="test")
        self.client.connect_async.assert_called_once_with("example.local", 1884)
        self.client.loop_start.assert_called_once()
        self.client.reconnect_delay_set.assert_called_once_with(min_delay=1, max_delay=120)
        self.client.username_pw_set.assert_called_once_with("pi", "test")
        self.client.will_set.assert_called_once_with("hall/availability", "offline", qos=1, retain=True)

    def test_reconnect_repeats_discovery(self):
        """A restarted broker needs a complete set of discovery messages."""
        self.manager()
        self.connect()
        first = self.client.publish.call_args_list.copy()
        self.assertEqual(len(first), 14)
        self.assertEqual(first[0], call("hall/availability", "online", qos=1, retain=True))
        self.client.publish.reset_mock()
        self.connect()
        self.assertEqual(self.client.publish.call_args_list, first)

    def test_rejected_connection_does_not_announce_online(self):
        """Rejected credentials must leave the device offline."""
        self.manager()
        with self.assertLogs("src.mqtt_manager", level="ERROR"):
            self.connect(failed=True)
        self.client.publish.assert_not_called()

    def test_offline_skips_measurements(self):
        """Skip stale readings during outages."""
        self.client.is_connected.return_value = False
        self.manager().publish_data({})
        self.client.publish.assert_not_called()

    def test_manual_configuration_still_publishes(self):
        """Disabling discovery must leave state publishing active."""
        manager = self.manager(discovery=False)
        self.connect()
        self.client.publish.assert_called_once_with("hall/availability", "online", qos=1, retain=True)
        manager.publish_data({"scd41": SimpleNamespace(co2=700, temperature=21.23, humidity=45)})
        self.client.publish.assert_any_call("hall/co2", 700)
        self.client.publish.assert_any_call("hall/temperature", 21.2)

    def test_bme280_is_primary_without_scd41(self):
        """Use the onboard sensor when the CO2 breakout is absent."""
        manager = self.manager(scd=False)
        sensor = self.discovery()["homeassistant/sensor/airsensor_temperature/config"]
        self.assertEqual(sensor["availability"]["topic"], "hall/availability")
        env = SimpleNamespace(temperature=20, humidity=50, pressure=1001, lux=0, oxidising=1, reducing=2, nh3=3)
        manager.publish_data({"enviro": env})
        self.client.publish.assert_any_call("hall/temperature", 20)
        self.client.publish.assert_any_call("hall/humidity", 50)

    def test_zero_particulates_are_valid(self):
        """Distinguish clean air from missing measurements."""
        self.manager().publish_data({"pms5003": SimpleNamespace(pm1=0, pm25=0, pm10=0)})
        for key in ("pm1", "pm25", "pm10"):
            self.client.publish.assert_any_call(f"hall/{key}", 0)

    def test_shutdown_waits_for_offline_acknowledgement(self):
        """Give the broker time to acknowledge the final retained state."""
        self.manager().close()
        self.client.publish.assert_any_call("hall/availability", "offline", qos=1, retain=True)
        self.client.publish.return_value.wait_for_publish.assert_called_once_with(timeout=2)
        self.client.disconnect.assert_called_once()
        self.client.loop_stop.assert_called_once()

    def test_shutdown_handles_lost_connection(self):
        """Always release the network loop if the broker drops during shutdown."""
        self.client.publish.return_value.wait_for_publish.side_effect = RuntimeError("disconnected")
        with self.assertLogs("src.mqtt_manager", level="WARNING"):
            self.manager().close()
        self.client.disconnect.assert_called_once()
        self.client.loop_stop.assert_called_once()
