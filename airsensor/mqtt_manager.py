"""Publish Airsensor readings and Home Assistant MQTT discovery."""

import json
import logging
from enum import Enum, auto
from pathlib import Path
from re import fullmatch
from threading import Event, Lock
from time import monotonic
from typing import TYPE_CHECKING, Any

import paho.mqtt.client as mqtt

from airsensor.rotation import MAX_INTERVAL, MIN_INTERVAL, RotationControl

if TYPE_CHECKING:
    from airsensor.sensors import Readings

logger = logging.getLogger(__name__)

PI_SERIAL_PATHS = (
    Path("/proc/device-tree/chosen/rpi-serial64"),
    Path("/proc/device-tree/serial-number"),
)


def _hardware_identifier() -> str | None:
    """Prefer the full Raspberry Pi board serial when firmware exposes it."""
    for path in PI_SERIAL_PATHS:
        try:
            serial = path.read_bytes().rstrip(b"\0").lower()
        except OSError:
            continue
        if fullmatch(rb"(?:[0-9a-f]{8}|[0-9a-f]{16})", serial) and int(serial, 16):
            return f"airsensor_{serial.decode('ascii')}"
    return None


class MQTTSetupError(ValueError):
    """MQTT cannot start, but local sensing can continue."""


class _Session(Enum):
    """Progress from broker connection to the first complete report."""

    DISCONNECTED = auto()
    RESTORING = auto()
    AWAITING_REPORT = auto()
    ONLINE = auto()


class MQTTManager:
    """Publish readings and handle Home Assistant commands."""

    def __init__(self, settings: dict[str, Any], sensor_report, version: str = "unknown",
                 *, rotation: RotationControl | None = None, shutdown_request: Event | None = None):
        self.version = version
        self.sensor_report = sensor_report
        self.discovery_prefix = settings["discovery_prefix"]
        self.device_info = settings["device"]
        discovery = settings["discovery"]
        base_topic = settings["base_topic"]
        identifier = self.device_info["identifier"]
        if not identifier and (discovery or not base_topic):
            identifier = _hardware_identifier()
        if not base_topic and not identifier:
            raise MQTTSetupError("Pi serial unavailable. Set mqtt.base_topic or mqtt.device.identifier.")
        self.base_topic = base_topic or f"{identifier}/readings"
        self.device_identifier = identifier if discovery else None
        if discovery and not self.device_identifier:
            logger.warning("MQTT discovery disabled: Pi serial unavailable. Set mqtt.device.identifier.")
        self.availability_topic = f"{self.base_topic}/availability"
        self.allow_shutdown = settings["allow_shutdown"]
        self.shutdown_request = shutdown_request if self.allow_shutdown else None
        self.shutdown_topic = f"{self.base_topic}/shutdown/set"
        self.rotation = rotation
        self.display_topics = {f"{self.base_topic}/display/{key}/set": key
                               for key in ("interval", "screen")} if rotation else {}
        self._publish_lock = Lock()
        self._connected_at = 0.0
        self._session = _Session.DISCONNECTED
        self._connection_rejected = False

        try:
            result = self._start_client(settings)
        except (OSError, ValueError) as exc:
            # Client exceptions may include credentials or other configuration values.
            raise MQTTSetupError(f"Client setup failed ({type(exc).__name__})") from None
        if result != mqtt.MQTT_ERR_SUCCESS:
            raise MQTTSetupError(f"Could not start network loop: {mqtt.error_string(result)}")

    def _start_client(self, settings):
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_connect = self._on_connect
        self.client.on_connect_fail = self._on_connect_fail
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_command
        self.client.will_set(self.availability_topic, "offline", qos=1, retain=True)
        if settings["username"]:
            self.client.username_pw_set(settings["username"], settings["password"])

        self.client.reconnect_delay_set(min_delay=1, max_delay=120)
        logger.debug("Starting MQTT connection")
        self.client.connect_async(settings["broker"], settings["port"])
        return self.client.loop_start()

    def _on_connect(self, _client, _userdata, _flags, reason_code, _properties):
        """Restore discovery and keep the device offline until readings are sent."""
        if reason_code.is_failure:
            with self._publish_lock:
                self._session = _Session.DISCONNECTED
                self._connection_rejected = True
            logger.error("MQTT connection rejected: %s", reason_code)
            return

        logger.info("Connected to MQTT broker")
        with self._publish_lock:
            self._connection_rejected = False
            self._connected_at = monotonic()
            self._session = _Session.RESTORING
            try:
                self._restore_session()
            except RuntimeError as exc:
                logger.error("MQTT setup incomplete, retrying at next report: %s", exc)

    def _restore_session(self):
        """Under the publish lock, finish setup before allowing the first report."""
        self._publish_current(self.availability_topic, "offline", retain=True)
        for topic in self.sensor_report.availability_topics:
            self._publish_current(f"{self.base_topic}/{topic}", "offline", retain=True)
        self._publish_current(f"{self.base_topic}/version", self.version, qos=1, retain=True)
        if self.device_identifier:
            self._send_discovery()
        if self.shutdown_request is not None:
            self._subscribe(self.shutdown_topic)
        for topic, key in self.display_topics.items():
            self._subscribe(topic)
            self._publish_display_state(key)
        self._session = _Session.AWAITING_REPORT

    def _subscribe(self, topic):
        try:
            result, _ = self.client.subscribe(topic)
        except (OSError, ValueError, RuntimeError) as exc:
            raise RuntimeError(f"Could not subscribe to {topic}: {type(exc).__name__}") from exc
        if result != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"Could not subscribe to {topic}: {mqtt.error_string(result)}")

    def _publish_display_state(self, key):
        state = self.rotation.state
        value = state.seconds if key == "interval" else state.selection
        self._publish_current(f"{self.base_topic}/display/{key}", value, retain=True)

    def _on_command(self, _client, _userdata, message):
        """Ignore broker replays and invalid commands. LCD drawing stays on the main thread."""
        if message.retain:
            return
        if message.topic == self.shutdown_topic and self.shutdown_request is not None:
            if message.payload == b"SHUTDOWN":
                self.shutdown_request.set()
            return
        key = self.display_topics.get(message.topic)
        if key and self.rotation.command(key, message.payload):
            # A report retry may also be publishing the retained control state.
            with self._publish_lock:
                try:
                    self._publish_display_state(key)
                except RuntimeError as exc:
                    logger.error("MQTT display feedback failed: %s", exc)

    @staticmethod
    def _on_connect_fail(_client, _userdata):
        logger.warning("MQTT broker unreachable, retrying")

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties):
        with self._publish_lock:
            self._session = _Session.DISCONNECTED
            rejected = self._connection_rejected
            self._connection_rejected = False
        # Paho closes the socket after a rejected CONNACK. The rejection already has the broker's reason.
        if reason_code.is_failure and not rejected:
            logger.warning("MQTT disconnected: %s, retrying", reason_code)

    def _discovery_payload(self) -> dict:
        """Build the current Home Assistant configuration without publishing it."""
        identifier = self.device_identifier
        device = {
            "identifiers": [identifier],
            "name": self.device_info["name"],
            "manufacturer": self.device_info["manufacturer"],
            "model": self.device_info["model"],
            "sw_version": self.version,
        }
        online = {"topic": self.availability_topic}
        components = {}
        for sensor in self.sensor_report.measurements:
            component = {
                "platform": "sensor",
                "name": sensor.name,
                "unique_id": f"{identifier}-{sensor.key}",
                "state_topic": f"{self.base_topic}/{sensor.key}",
                "state_class": "measurement",
                "unit_of_measurement": sensor.unit,
            }
            if sensor.device_class:
                component["device_class"] = sensor.device_class
            if sensor.display_precision is not None:
                component["suggested_display_precision"] = sensor.display_precision
            if sensor.icon:
                component["icon"] = sensor.icon
            if sensor.diagnostic:
                component["entity_category"] = "diagnostic"
            if sensor.availability:
                component["availability"] = [online, {"topic": f"{self.base_topic}/{sensor.availability}"}]
                component["availability_mode"] = "all"
            components[sensor.key] = component

        for topic, key in self.display_topics.items():
            component = {
                "unique_id": f"{identifier}-display-{key}",
                "command_topic": topic,
                "state_topic": f"{self.base_topic}/display/{key}",
                "entity_category": "config",
            }
            if key == "screen":
                component.update(platform="select", name="Display screen", options=self.rotation.options)
            else:
                component.update(platform="number", name="Screen interval", min=MIN_INTERVAL,
                                 max=MAX_INTERVAL, step=1, mode="box", unit_of_measurement="s")
            components[f"display_{key}"] = component

        if self.shutdown_request is not None:
            components["shutdown"] = {
                "platform": "button",
                "name": "Safe shutdown",
                "unique_id": f"{identifier}-shutdown",
                "icon": "mdi:power",
                "entity_category": "config",
                "command_topic": self.shutdown_topic,
                "payload_press": "SHUTDOWN",
                "retain": False,
                "qos": 0,
            }

        return {
            "device": device,
            "origin": {"name": "Airsensor", "sw_version": self.version},
            "availability": [online],
            "components": components,
        }

    def _send_discovery(self):
        """Remove inactive controls before retaining the current configuration."""
        topic = f"{self.discovery_prefix}/device/{self.device_identifier}/config"
        payload = self._discovery_payload()
        # Home Assistant removes a component when only its platform is supplied.
        removals = {}
        if not self.display_topics:
            removals["display_screen"] = {"platform": "select"}
            removals["display_interval"] = {"platform": "number"}
        if not self.allow_shutdown:
            removals["shutdown"] = {"platform": "button"}
        if removals:
            components = payload["components"] | removals
            self._publish_current(topic, json.dumps(payload | {"components": components}))
        self._publish_current(topic, json.dumps(payload), retain=True)
        logger.debug("Queued device discovery to %s", topic)

    def _publish_current(self, topic, payload, **options):
        """Stop the batch if Paho cannot queue a message."""
        try:
            message = self.client.publish(topic, payload, **options)
        except (OSError, ValueError, RuntimeError) as exc:
            raise RuntimeError(f"Could not publish {topic}: {type(exc).__name__}") from exc
        if message.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"Could not publish {topic}: {mqtt.error_string(message.rc)}")
        return message

    def publish_data(self, data: "Readings"):
        """Send current state before announcing availability."""
        with self._publish_lock:
            if self._session is _Session.DISCONNECTED or not self.client.is_connected():
                return

            try:
                if self._session is _Session.RESTORING:
                    self._restore_session()
                pm = data.get("pms5003")
                if pm is not None and (pm.acquired_at is None or pm.acquired_at < self._connected_at):
                    # Omit the old frame just as we do during sleep. Leave local readings intact.
                    logger.debug("Waiting for a PMS5003 frame from this MQTT connection")
                    data = data.copy()
                    del data["pms5003"]

                values, availability = self.sensor_report.prepare(data)
                count = 0
                for sensor, value in values.items():
                    topic = f"{self.base_topic}/{sensor.key}"
                    if value is not None:
                        self._publish_current(topic, value)
                        count += 1
                    elif sensor.availability is None or availability[sensor.availability]:
                        # Numeric MQTT sensors interpret the literal "None" as unknown.
                        self._publish_current(topic, "None")
                for topic, ready in availability.items():
                    self._publish_current(f"{self.base_topic}/{topic}", "online" if ready else "offline", retain=True)
                logger.debug("Queued %d MQTT measurements", count)
                if self._session is _Session.AWAITING_REPORT and count:
                    # QoS 0 keeps a queued online announcement from replaying on a later connection.
                    self._publish_current(self.availability_topic, "online", retain=True)
                    self._session = _Session.ONLINE
                    logger.info("First MQTT report and online status queued")
            except Exception as exc:
                logger.error("Error publishing to MQTT: %s", exc)

    def close(self):
        """Wait briefly for the broker to acknowledge the retained offline status."""
        try:
            if self.client.is_connected():
                for topic in self.sensor_report.availability_topics:
                    try:
                        self._publish_current(f"{self.base_topic}/{topic}", "offline", qos=1, retain=True)
                    except RuntimeError as exc:
                        logger.warning("MQTT group shutdown failed: %s", exc)
                status = self._publish_current(self.availability_topic, "offline", qos=1, retain=True)
                status.wait_for_publish(timeout=2)
                if not status.is_published():
                    logger.warning("MQTT offline acknowledgement timed out")
        except (RuntimeError, ValueError) as error:
            logger.warning("Could not confirm MQTT shutdown: %s", error)
        finally:
            self.client.disconnect()
            self.client.loop_stop()
