#!/usr/bin/env python3
"""
MQTT Manager - Handles Home Assistant MQTT integration
Includes auto-discovery and clean data publishing
"""

import json
import logging
from dataclasses import dataclass
from math import isfinite
from typing import Any

import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)


def _mqtt_value(key, value):
    """Round only at publication, preserving integer measurements."""
    if key in {"oxi", "red", "nh3"}:
        return round(value)
    if key == "lux":
        return round(value, 1)
    return round(value, 2)


@dataclass(frozen=True)
class Sensor:
    """Home Assistant discovery metadata for one measurement."""

    key: str
    name: str
    unit: str
    device_class: str | None = None
    icon: str | None = None
    availability: str | None = None
    diagnostic_id: str | None = None


class MQTTManager:
    """Manages MQTT publishing to Home Assistant"""

    def __init__(self, config: dict[str, Any], version: str = "unknown"):
        self.version = version
        settings = config["mqtt"]
        self.base_topic = settings.get("base_topic", "airsensor")
        self.discovery_enabled = settings.get("discovery", True)
        self.discovery_prefix = settings.get("discovery_prefix", "homeassistant")
        self.device_info = settings.get("device", {})
        self.scd41_enabled = config["scd41"]["enabled"]
        self.pms5003_enabled = config["pms5003"]["enabled"]

        self.availability_topic = f"{self.base_topic}/availability"
        self.scd41_availability = {
            "co2": f"{self.base_topic}/scd41/availability",
            "temperature": f"{self.base_topic}/scd41/temperature/availability",
            "humidity": f"{self.base_topic}/scd41/humidity/availability",
        }
        self.pms5003_availability = f"{self.base_topic}/pms5003/availability"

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
        """Restore availability and discovery after every successful connection."""
        if reason_code.is_failure:
            logger.error("MQTT connection rejected: %s", reason_code)
            return

        logger.info("Connected to MQTT broker")
        if self.scd41_enabled:
            # Clear retained availability before making the device online again.
            for topic in self.scd41_availability.values():
                client.publish(topic, "offline", qos=1, retain=True)
        client.publish(self.availability_topic, "online", qos=1, retain=True)
        client.publish(f"{self.base_topic}/version", self.version, qos=1, retain=True)
        if self.discovery_enabled:
            self._send_discovery()

    @staticmethod
    def _on_connect_fail(_client, _userdata):
        logger.warning("MQTT broker unreachable, retrying")

    @staticmethod
    def _on_disconnect(_client, _userdata, _flags, reason_code, _properties):
        if reason_code.is_failure:
            logger.warning("MQTT disconnected: %s, retrying", reason_code)

    def _sensors(self):
        """Declare sensors in the original discovery order."""
        scd = self.scd41_availability if self.scd41_enabled else {}
        if scd:
            yield Sensor("co2", "CO2", "ppm", "carbon_dioxide", "mdi:molecule-co2", availability=scd["co2"])

        yield Sensor("temperature", "Temperature", "°C", "temperature", availability=scd.get("temperature"))
        yield Sensor("humidity", "Humidity", "%", "humidity", availability=scd.get("humidity"))
        if scd:
            # The existing unique ID uses "temp", but its state topic uses "temperature".
            yield Sensor("temperature_diagnostic", "Temperature (BME280)", "°C", "temperature",
                         diagnostic_id="airsensor_temp_diagnostic")
            yield Sensor("humidity_diagnostic", "Humidity (BME280)", "%", "humidity",
                         diagnostic_id="airsensor_humidity_diagnostic")

        yield Sensor("pressure", "Pressure", "hPa", "pressure")
        if self.pms5003_enabled:
            for key, name in (("pm1", "PM1"), ("pm25", "PM2.5"), ("pm10", "PM10")):
                yield Sensor(key, name, "μg/m³", key, "mdi:smoke", availability=self.pms5003_availability)

        yield Sensor("lux", "Light Level", "lx", "illuminance")
        yield Sensor("oxi", "Oxidising Gases", "Ω", icon="mdi:molecule")
        yield Sensor("red", "Reducing Gases", "Ω", icon="mdi:molecule")
        yield Sensor("nh3", "Ammonia", "Ω", icon="mdi:molecule")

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
        for sensor in self._sensors():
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
            if sensor.device_class in {"temperature", "humidity", "pressure"}:
                payload["suggested_display_precision"] = 1
            if sensor.icon:
                payload["icon"] = sensor.icon
            if sensor.diagnostic_id:
                payload["entity_category"] = "diagnostic"
            if sensor.availability:
                payload["availability"] = [online, availability(sensor.availability)]
                payload["availability_mode"] = "all"
            else:
                payload["availability"] = online
            payload["device"] = device

            topic = f"{self.discovery_prefix}/sensor/{unique_id}/config"
            self.client.publish(topic, json.dumps(payload), retain=True)
            logger.debug("Sent discovery: %s", sensor.name)

    def _publish_values(self, values, availability=None):
        """Publish valid fields independently and report availability for the group."""
        valid = {key: value for key, value in values.items() if value is not None and isfinite(value)}
        for key, value in valid.items():
            self.client.publish(f"{self.base_topic}/{key}", _mqtt_value(key, value))
        if availability:
            status = "online" if valid else "offline"
            self.client.publish(availability, status, qos=1, retain=True)

    def publish_data(self, data: dict[str, Any]):
        """Keep the configured temperature source even during an outage."""
        if not self.client.is_connected():
            return

        try:
            self.client.publish(self.availability_topic, "online", qos=1, retain=True)

            scd = data.get("scd41")
            for key, topic in self.scd41_availability.items():
                value = getattr(scd, key) if self.scd41_enabled and scd else None
                self._publish_values({key: value}, topic)

            pm = data.get("pms5003")
            if not self.pms5003_enabled or pm is None:
                self.client.publish(self.pms5003_availability, "offline", qos=1, retain=True)
            elif not pm.cached:
                particles = {"pm1": pm.pm1, "pm25": pm.pm25, "pm10": pm.pm10}
                # Leave availability unchanged while the PMS5003 is warming up.
                if any(value is not None for value in particles.values()):
                    self._publish_values(particles, self.pms5003_availability)

            env = data.get("enviro")
            if env:
                suffix = "_diagnostic" if self.scd41_enabled else ""
                self._publish_values({
                    f"temperature{suffix}": env.temperature,
                    f"humidity{suffix}": env.humidity,
                    "pressure": env.pressure,
                    "lux": env.lux,
                    "oxi": env.oxidising,
                    "red": env.reducing,
                    "nh3": env.nh3,
                })
        except Exception as exc:
            logger.error("Error publishing to MQTT: %s", exc)

    def close(self):
        """Wait briefly for the broker to acknowledge the retained offline status."""
        try:
            if self.client.is_connected():
                for topic in (*self.scd41_availability.values(), self.pms5003_availability):
                    self.client.publish(topic, "offline", qos=1, retain=True)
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
