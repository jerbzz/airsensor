"""Shared MQTT setup and message capture for tests."""

from unittest.mock import patch

from src.mqtt_manager import MQTTManager

BASE_TOPIC = "test/airsensor"


def mock_client(test):
    """Replace the network client until this test finishes."""
    client = test.enterContext(patch("src.mqtt_manager.mqtt.Client", autospec=True)).return_value
    client.is_connected.return_value = True
    return client


def make_mqtt(scd=True, pm=True, version="v2-dev (abc1234)", **settings):
    """Build a real manager with the selected add-ons."""
    return MQTTManager({
        "mqtt": {"base_topic": BASE_TOPIC, **settings},
        "scd41": {"enabled": scd},
        "pms5003": {"enabled": pm},
    }, version)


def published_messages(client):
    """Collect the latest value for each relative topic since the last reset."""
    return {msg.args[0].removeprefix(f"{BASE_TOPIC}/"): msg.args[1]
            for msg in client.publish.call_args_list}
