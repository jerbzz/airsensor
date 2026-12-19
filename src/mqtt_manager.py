#!/usr/bin/env python3
"""
MQTT Manager - Handles Home Assistant MQTT integration
Includes auto-discovery and clean data publishing
"""

import json
import logging
from threading import Lock
from typing import Any

import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)


class MQTTManager:
    """Manages MQTT publishing to Home Assistant"""

    def __init__(self, settings: dict[str, Any], sensor_report, version: str = "unknown"):
        self.version = version
        self.sensor_report = sensor_report
        self.base_topic = settings.get("base_topic", "airsensor")
        self.discovery_enabled = settings.get("discovery", True)
        self.discovery_prefix = settings.get("discovery_prefix", "homeassistant")
        self.device_info = settings.get("device", {})
        self.availability_topic = f"{self.base_topic}/availability"
        self._publish_lock = Lock()
        # None until the connection callback finishes, then True until the first report.
        self._first_report_pending: bool | None = None

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_connect = self._on_connect
        self.client.on_connect_fail = self._on_connect_fail
        self.client.on_disconnect = self._on_disconnect
        self.client.will_set(self.availability_topic, "offline", qos=1, retain=True)
        if settings.get("username"):
            self.client.username_pw_set(settings["username"], settings.get("password"))

        broker = settings.get("broker", "homeassistant.local")
        port = settings.get("port", 1883)
        self.client.reconnect_delay_set(min_delay=1, max_delay=120)
        self.client.connect_async(broker, port)
        self.client.loop_start()

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties):
        """Restore discovery and keep the device offline until readings are sent."""
        if reason_code.is_failure:
            logger.error("MQTT connection rejected: %s", reason_code)
            return

        logger.info("Connected to MQTT broker")
        with self._publish_lock:
            client.publish(self.availability_topic, "offline", retain=True)
            for topic in self.sensor_report.availability_topics:
                client.publish(f"{self.base_topic}/{topic}", "offline", retain=True)
            client.publish(f"{self.base_topic}/version", self.version, qos=1, retain=True)
            if self.discovery_enabled:
                self._send_discovery()
            self._first_report_pending = True

    @staticmethod
    def _on_connect_fail(_client, _userdata):
        logger.warning("MQTT broker unreachable, retrying")

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties):
        with self._publish_lock:
            self._first_report_pending = None
        if reason_code.is_failure:
            logger.warning("MQTT disconnected: %s, retrying", reason_code)

    def _send_discovery(self):
        """Publish one retained configuration per enabled measurement."""
        device = {
            "identifiers": [self.device_info.get("identifier", "airsensor_01")],
            "name": self.device_info.get("name", "Air Quality Sensor"),
            "manufacturer": self.device_info.get("manufacturer", "artyzan.net"),
            "sw_version": self.version,
        }

        def availability(topic):
            return {"topic": topic, "payload_available": "online", "payload_not_available": "offline"}

        online = availability(self.availability_topic)
        for sensor in self.sensor_report.measurements:
            unique_id = sensor.diagnostic_id or f"airsensor_{sensor.key}"
            payload = {
                "name": sensor.name,
                "unique_id": unique_id,
                "state_topic": f"{self.base_topic}/{sensor.key}",
                "unit_of_measurement": sensor.unit,
            }
            if sensor.device_class:
                payload["device_class"] = sensor.device_class
            payload["state_class"] = "measurement"
            if sensor.display_precision is not None:
                payload["suggested_display_precision"] = sensor.display_precision
            if sensor.icon:
                payload["icon"] = sensor.icon
            if sensor.diagnostic_id:
                payload["entity_category"] = "diagnostic"
            if sensor.availability:
                payload["availability"] = [online, availability(f"{self.base_topic}/{sensor.availability}")]
                payload["availability_mode"] = "all"
            else:
                payload["availability"] = online
            payload["device"] = device

            topic = f"{self.discovery_prefix}/sensor/{unique_id}/config"
            self.client.publish(topic, json.dumps(payload), retain=True)
            logger.debug("Sent discovery: %s", sensor.name)

    def _publish_current(self, topic, payload, **options):
        """Queue a message for this connection only and stop the batch on failure."""
        if self.client.publish(topic, payload, **options).rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"Could not publish {topic}")

    def publish_data(self, data: dict[str, Any]):
        """Send current state before announcing availability."""
        with self._publish_lock:
            if self._first_report_pending is None or not self.client.is_connected():
                return

            try:
                values, availability = self.sensor_report.prepare(data)
                for sensor, value in values.items():
                    topic = f"{self.base_topic}/{sensor.key}"
                    will_be_online = availability.get(sensor.availability, self._first_report_pending)
                    if value is not None:
                        self._publish_current(topic, value)
                    elif will_be_online:
                        # Clear missing values before HA can display a previous one.
                        self._publish_current(topic, "None")
                for topic, ready in availability.items():
                    self._publish_current(f"{self.base_topic}/{topic}", "online" if ready else "offline", retain=True)
                if self._first_report_pending and any(value is not None for value in values.values()):
                    # QoS 0 keeps a queued online announcement from replaying on a later connection.
                    self._publish_current(self.availability_topic, "online", retain=True)
                    self._first_report_pending = False
            except Exception as exc:
                logger.error("Error publishing to MQTT: %s", exc)

    def close(self):
        """Wait briefly for the broker to acknowledge the retained offline status."""
        try:
            if self.client.is_connected():
                for topic in self.sensor_report.availability_topics:
                    self.client.publish(f"{self.base_topic}/{topic}", "offline", qos=1, retain=True)
                status = self.client.publish(self.availability_topic, "offline", qos=1, retain=True)
                status.wait_for_publish(timeout=2)
                if not status.is_published():
                    logger.warning("MQTT offline acknowledgement timed out")
        except (RuntimeError, ValueError) as error:
            logger.warning("Could not confirm MQTT shutdown: %s", error)
        finally:
            self.client.disconnect()
            self.client.loop_stop()


if __name__ == "__main__":
    print("Don't run this directly; use main.py.")
