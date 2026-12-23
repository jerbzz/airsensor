"""Exercise display commands through Paho's callbacks without network access."""

import json
import unittest
from types import SimpleNamespace

from airsensor.mqtt_manager import MQTTManager
from airsensor.reporting import SensorReport
from airsensor.rotation import Rotation, RotationControl
from airsensor.settings import DEFAULTS
from tests.mqtt_support import BASE_TOPIC, connect_client, mock_client, published_messages


class RotationTests(unittest.TestCase):
    """Verify discovery, validation and reconnection."""

    def setUp(self):
        self.client = mock_client(self)
        self.control = RotationControl(10, ["co2", "temp", "light", "temp"])
        settings = DEFAULTS["mqtt"] | {"base_topic": BASE_TOPIC, "device": DEFAULTS["mqtt"]["device"] |
                                     {"identifier": "test"}}
        report = SensorReport(scd41_enabled=True, pms5003_enabled=True)
        self.manager = MQTTManager(settings, report, rotation=self.control)
        connect_client(self.client)

    def send(self, key, payload, retain=False):
        """Deliver a broker message to the registered handler."""
        message = SimpleNamespace(topic=f"{BASE_TOPIC}/display/{key}/set", payload=payload, retain=retain)
        self.client.on_message(self.client, None, message)

    def test_discovery_and_initial_state(self):
        """Both controls share the existing device and have feedback topics."""
        messages = published_messages(self.client)
        components = json.loads(messages["homeassistant/device/test/config"])["components"]
        self.assertEqual(len(components), 15)
        self.assertEqual(components["display_screen"]["options"],
                         ["Automatic", "CO₂", "Climate", "Light"])
        for key, platform, value in (("interval", "number", 10), ("screen", "select", "Automatic")):
            topic = f"{BASE_TOPIC}/display/{key}"
            entry = components[f"display_{key}"]
            self.assertEqual(entry["platform"], platform)
            self.assertEqual(entry["state_topic"], topic)
            self.assertEqual(entry["command_topic"], topic + "/set")
            self.client.subscribe.assert_any_call(topic + "/set")
            self.assertEqual(messages[f"display/{key}"], value)

    def test_remove_only_the_legacy_switch(self):
        """Remove the switch explicitly before retaining the two-control payload."""
        topic = "homeassistant/device/test/config"
        updates = [call for call in self.client.publish.call_args_list if call.args[0] == topic]
        migration, current = updates
        before = json.loads(migration.args[1])
        after = json.loads(current.args[1])
        self.assertEqual(before["components"].pop("display_rotation"), {"platform": "switch"})
        self.assertEqual(before, after)
        self.assertTrue(current.kwargs["retain"])
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/display/rotation", "", retain=True)
        self.assertEqual(self.client.subscribe.call_count, 2)

    def test_reconnect_republishes_runtime_state(self):
        """A reconnect preserves the selected screen and interval."""
        self.send("screen", b"Climate")
        for value in (b"1", b"3600", b"7.0"):
            self.send("interval", value)
            self.assertEqual(self.control.state, Rotation(int(float(value)), "temp"))
        self.client.publish.reset_mock()
        self.client.on_disconnect(self.client, None, None, SimpleNamespace(is_failure=True), None)
        connect_client(self.client)
        self.assertEqual(self.client.subscribe.call_count, 4)
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/display/screen", "Climate", retain=True)
        self.client.publish.assert_any_call(f"{BASE_TOPIC}/display/interval", 7, retain=True)

    def test_only_automatic_releases_a_selection(self):
        """Superseded commands must not release a hold."""
        self.send("screen", "CO₂".encode())
        self.assertEqual(self.control.state, Rotation(10, "co2"))
        self.send("rotation", b"ON")
        self.send("screen", b"Paused")
        self.assertEqual(self.control.state, Rotation(10, "co2"))
        self.send("screen", b"Automatic")
        self.assertEqual(self.control.state, Rotation(10))
        self.assertEqual(published_messages(self.client)["display/screen"], "Automatic")

    def test_ignore_bad_payloads_unknown_topics_and_replays(self):
        """Only valid live commands may affect rotation."""
        self.client.publish.reset_mock()
        for payload in (b"", b"0", b"-1", b"3.5", b"3601", b"nan", b"1e2", b"9"*5000, b"\xff"):
            self.send("interval", payload)
        self.send("rotation", b"OFF")
        self.send("screen", b"Paused")
        self.send("rotation", b"OFF", retain=True)
        self.send("screen", b"Gas")
        self.send("screen", b"\xff")
        self.send("screen", b"Climate", retain=True)
        self.send("other", b"OFF")
        self.assertEqual(self.control.state, Rotation(10))
        self.client.publish.assert_not_called()
