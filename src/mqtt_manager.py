#!/usr/bin/env python3
"""
MQTT Manager - Handles Home Assistant MQTT integration
Includes auto-discovery and clean data publishing
"""

import json
import logging
from dataclasses import dataclass
from typing import Any, Dict

import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)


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

    def __init__(self, config: Dict[str, Any]):
        settings = config["mqtt"]
        self.base_topic = settings.get("base_topic", "airsensor")
        self.discovery_enabled = settings.get("discovery", True)
        self.discovery_prefix = settings.get("discovery_prefix", "homeassistant")
        self.device_info = settings.get("device", {})
        self.scd41_enabled = config["scd41"]["enabled"]
        self.pms5003_enabled = config["pms5003"]["enabled"]

        self.availability_topic = f"{self.base_topic}/availability"
        self.scd41_availability = f"{self.base_topic}/scd41/availability"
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
        client.publish(self.availability_topic, "online", qos=1, retain=True)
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
        scd = self.scd41_availability if self.scd41_enabled else None
        if scd:
            yield Sensor("co2", "CO2", "ppm", "carbon_dioxide", "mdi:molecule-co2", availability=scd)

        yield Sensor("temperature", "Temperature", "°C", "temperature", availability=scd)
        yield Sensor("humidity", "Humidity", "%", "humidity", availability=scd)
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

    def publish_data(self, data: Dict[str, Any]):
        """Publish sensor data to MQTT"""
        if not self.client.is_connected():
            logger.debug("Not connected to MQTT broker - skipping publish")
            return

        try:
            # Publish device-level online status heartbeat
            self.client.publish(self.availability_topic, "online", qos=1, retain=True)

            # CO2 (only if SCD41 enabled and available)
            scd41 = data.get('scd41')
            if scd41 and scd41.co2 is not None:
                # SCD41 is working - publish availability and data
                self.client.publish(self.scd41_availability, "online", qos=1, retain=True)
                self.client.publish(f"{self.base_topic}/co2", scd41.co2)

                if self.scd41_enabled:
                    # SCD41 is primary source for temp/humidity
                    self.client.publish(f"{self.base_topic}/temperature", round(scd41.temperature, 1))
                    self.client.publish(f"{self.base_topic}/humidity", round(scd41.humidity, 1))
            else:
                # SCD41 not working or not available
                self.client.publish(self.scd41_availability, "offline", qos=1, retain=True)

            # PMS5003 sensor group
            # Only mark as unavailable if sensor actually failed to read (not just sleeping)
            pms = data.get('pms5003')
            if pms:
                # We got a PMS5003Data object - check if it has actual data or is just empty (sleeping)
                if pms.pm25 is not None:
                    # PM sensor successfully read data - publish availability and data
                    self.client.publish(self.pms5003_availability, "online", qos=1, retain=True)
                    if pms.pm1 is not None:
                        self.client.publish(f"{self.base_topic}/pm1", round(pms.pm1, 1))
                    if pms.pm25 is not None:
                        self.client.publish(f"{self.base_topic}/pm25", round(pms.pm25, 1))
                    if pms.pm10 is not None:
                        self.client.publish(f"{self.base_topic}/pm10", round(pms.pm10, 1))
                # If pms.pm25 is None, sensor is sleeping or warming up - don't change availability status
                # This prevents "Unavailable" flashing during normal sleep cycles
            else:
                # No PMS5003Data object at all - sensor initialisation failed
                self.client.publish(self.pms5003_availability, "offline", qos=1, retain=True)

            # Enviro+ sensors (no separate availability - always available if device is online)
            enviro = data.get('enviro')
            if enviro:
                # Temperature and humidity (if SCD41 not primary)
                if not self.scd41_enabled and enviro.temperature is not None:
                    self.client.publish(f"{self.base_topic}/temperature", round(enviro.temperature, 1))
                    self.client.publish(f"{self.base_topic}/humidity", round(enviro.humidity, 1))
                elif self.scd41_enabled and enviro.temperature is not None:
                    # Publish as diagnostic sensors
                    self.client.publish(f"{self.base_topic}/temperature_diagnostic", round(enviro.temperature, 1))
                    self.client.publish(f"{self.base_topic}/humidity_diagnostic", round(enviro.humidity, 1))

                # Other Enviro+ sensors
                if enviro.pressure is not None:
                    self.client.publish(f"{self.base_topic}/pressure", round(enviro.pressure, 1))
                if enviro.lux is not None:
                    self.client.publish(f"{self.base_topic}/lux", round(enviro.lux, 1))
                if enviro.oxidising is not None:
                    self.client.publish(f"{self.base_topic}/oxi", enviro.oxidising)
                if enviro.reducing is not None:
                    self.client.publish(f"{self.base_topic}/red", enviro.reducing)
                if enviro.nh3 is not None:
                    self.client.publish(f"{self.base_topic}/nh3", enviro.nh3)

            logger.debug("Published sensor data to MQTT")

        except Exception as e:
            logger.error(f"Error publishing to MQTT: {e}")

    def close(self):
        """Wait briefly for the broker to acknowledge the retained offline status."""
        try:
            if self.client.is_connected():
                for topic in (self.scd41_availability, self.pms5003_availability):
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
