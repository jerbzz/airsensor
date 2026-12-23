"""Shared MQTT setup and message capture for tests."""

from copy import deepcopy
from unittest.mock import patch

from paho.mqtt.client import MQTT_ERR_SUCCESS
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from airsensor.mqtt_manager import MQTTManager
from airsensor.reporting import SensorReport
from airsensor.settings import DEFAULTS

BASE_TOPIC = "test/airsensor"


def mock_client(test):
    """Replace the network client until this test finishes."""
    # Simulated sensor clocks start at zero, as does the first MQTT connection.
    test.enterContext(patch("airsensor.mqtt_manager.monotonic", return_value=0))
    client = test.enterContext(patch("airsensor.mqtt_manager.mqtt.Client", autospec=True)).return_value
    client.is_connected.return_value = True
    client.loop_start.return_value = MQTT_ERR_SUCCESS
    client.subscribe.return_value = (MQTT_ERR_SUCCESS, 1)
    client.publish.return_value.rc = MQTT_ERR_SUCCESS
    return client


def make_mqtt(scd=True, pm=True, version="v2-dev (abc1234)", **settings):
    """Build a real manager with the selected add-ons."""
    report = SensorReport(scd41_enabled=scd, pms5003_enabled=pm)
    config = deepcopy(DEFAULTS["mqtt"])
    config["base_topic"] = BASE_TOPIC
    config["device"].update(settings.pop("device", {"identifier": "airsensor_01"}))
    return MQTTManager(config | settings, report, version)


def connect_client(client, failed=False):
    """Deliver a Paho connection result without a network connection."""
    reason = ReasonCode(PacketTypes.CONNACK, "Not authorized" if failed else "Success")
    client.on_connect(client, None, None, reason, None)


def start_reporting(manager, client, env):
    """Complete the first report before testing changes within a connected session."""
    connect_client(client)
    manager.publish_data({"enviro": env})
    client.publish.reset_mock()
    return manager


def published_messages(client):
    """Collect the latest value for each relative topic since the last reset."""
    return {msg.args[0].removeprefix(f"{BASE_TOPIC}/"): msg.args[1]
            for msg in client.publish.call_args_list}
