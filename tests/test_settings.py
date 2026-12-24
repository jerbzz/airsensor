"""Exercise the shared YAML loader with fresh v2 configurations."""

import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import yaml

from airsensor.settings import DEFAULTS, ConfigError, load_config


class SettingsTests(TestCase):
    """Use actual YAML files without Pi or MQTT dependencies."""

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "config.yaml"

    def load(self, yaml_text):
        """Load a temporary settings file as the app and installer would."""
        self.path.write_text(yaml_text, encoding="utf-8")
        return load_config(self.path)

    def test_defaults_match_the_fresh_install_template(self):
        """An empty file and the shipped file should give equivalent settings."""
        template = Path(__file__).resolve().parents[1] / "config" / "config.yaml.default"
        config = self.load("# Use v2 defaults\n")

        self.assertEqual(config, load_config(template))
        self.assertEqual(config["display"]["screens"], ["co2", "temp", "pm", "gas", "light", "summary"])
        self.assertEqual(config["mqtt"]["base_topic"], "")
        self.assertEqual(config["pms5003"]["serialport"], "/dev/serial0")
        for section in ("mqtt", "scd41", "pms5003"):
            self.assertIs(config[section]["enabled"], False)
        self.assertIs(config["display"]["enabled"], True)

    def test_existing_mqtt_settings_allow_shutdown_unless_disabled(self):
        self.assertTrue(self.load("mqtt: {enabled: true}")["mqtt"]["allow_shutdown"])
        self.assertFalse(self.load("mqtt: {enabled: true, allow_shutdown: false}")["mqtt"]["allow_shutdown"])
        with self.assertRaisesRegex(ConfigError, "mqtt.allow_shutdown"):
            self.load("mqtt: {allow_shutdown: 'false'}")

    def test_custom_screens_are_independent_of_default_rotation(self):
        """A supported screen remains valid even when omitted from the defaults."""
        with patch.dict(DEFAULTS["display"], screens=["summary"]):
            config = self.load("display: {screens: [baro, temp, light]}")
        self.assertEqual(config["display"]["screens"], ["baro", "temp", "light"])

    def test_empty_screen_settings_match_an_explicit_empty_list(self):
        """A bare key, including a commented-out rotation, keeps MQTT enabled."""
        prefix = "mqtt: {enabled: true}\ndisplay:\n  screens:"
        expected = self.load(prefix + " []")
        self.assertEqual(expected["display"]["screens"], [])
        self.assertTrue(expected["mqtt"]["enabled"])
        for value in ("", " null", "\n    # - temp\n    # - pm"):
            with self.subTest(value=value):
                self.assertEqual(self.load(prefix + value), expected)

    def test_omitted_screens_keep_the_default_rotation(self):
        """Other display settings do not override an omitted screen list."""
        config = self.load("display: {brightness: 0.5}")
        self.assertEqual(config["display"]["screens"], DEFAULTS["display"]["screens"])

    def test_invalid_screen_entries_report_the_field(self):
        """Unhashable YAML entries should also produce a normal settings error."""
        for entry in ("unknown", "null", "[temp]", "{key: light}"):
            with self.subTest(entry=entry), self.assertRaisesRegex(ConfigError, r"display\.screens"):
                self.load(f"display: {{screens: [{entry}]}}")

    def test_yaml_cycle_time_keeps_values_outside_mqtt_limits(self):
        """Local intervals may be fractional or longer than one hour."""
        for seconds in (0.5, 3601):
            with self.subTest(seconds=seconds):
                config = self.load(f"display: {{cycle_time: {seconds}}}")
                self.assertEqual(config["display"]["cycle_time"], seconds)

    def test_light_can_be_selected_independently(self):
        """Custom lists may request light without the pressure screen."""
        config = self.load("display: {screens: [light]}")
        self.assertEqual(config["display"]["screens"], ["light"])

    def test_legacy_logging_switch_is_accepted(self):
        self.assertNotIn("logging", self.load("{}"))
        config = self.load("logging: {enabled: true}")
        self.assertEqual(config["general"]["log_level"], "WARNING")

    def test_full_example_lists_every_default(self):
        """Compare the example before merging so an omitted setting fails the test."""
        config_dir = Path(__file__).resolve().parents[1] / "config"
        example = config_dir / "config.yaml.example"
        defaults = load_config(config_dir / "config.yaml.default")
        self.assertEqual(yaml.safe_load(example.read_text(encoding="utf-8")), defaults)
        self.assertEqual(load_config(example), defaults)

    def test_partial_v2_file_keeps_explicit_values(self):
        """Fill omitted fields at any depth without overwriting false, zero or empty lists."""
        config = self.load("""
general:
  update_interval: 2.5
display:
  enabled: false
  brightness: 0
  rotation: 0
  screens: []
scd41:
  enabled: true
  temperature_offset: 0
pms5003:
  serialport: /dev/ttyS0
mqtt:
  base_topic: node/readings
  device:
    name: Hallway
""")
        self.assertEqual(config["general"], {"update_interval": 2.5, "log_level": "WARNING"})
        self.assertEqual(config["display"], {
            "enabled": False, "brightness": 0, "rotation": 0, "screens": [], "cycle_time": 10,
        })
        self.assertEqual(config["scd41"], {"enabled": True, "temperature_offset": 0, "altitude": 0})
        self.assertEqual(config["pms5003"]["serialport"], "/dev/ttyS0")
        self.assertEqual(config["mqtt"]["base_topic"], "node/readings")
        self.assertEqual(config["mqtt"]["device"]["name"], "Hallway")
        self.assertEqual(config["mqtt"]["device"]["identifier"], "")

    def test_loaded_defaults_are_independent(self):
        """Editing one result should never alter the defaults for a later load."""
        config = self.load("{}")
        config["display"]["screens"].clear()
        config["mqtt"]["device"]["name"] = "Another room"
        fresh = load_config(self.path)
        self.assertIn("temp", fresh["display"]["screens"])
        self.assertEqual(fresh["mqtt"]["device"]["name"], "Air Quality Sensor")

    def test_invalid_values_name_the_field(self):
        """Reject values that could fail at startup or change behavior through truthiness."""
        cases = (
            ("- mqtt", "YAML document"),
            ("display: false", "display"),
            ("mqtt: {device: []}", "mqtt.device"),
            ("mqtt: {enabled: 'false'}", "mqtt.enabled"),
            ("mqtt: {discovery: 'false'}", "mqtt.discovery"),
            ("mqtt: {broker: []}", "mqtt.broker"),
            ("mqtt: {port: true}", "mqtt.port"),
            ("mqtt: {port: 65536}", "mqtt.port"),
            ("mqtt: {base_topic: 'node/#'}", "mqtt.base_topic"),
            ("mqtt: {base_topic: '  '}", "mqtt.base_topic"),
            ("general: {log_level: nonsense}", "general.log_level"),
            ("general: {update_interval: .inf}", "general.update_interval"),
            ("display: {cycle_time: 0}", "display.cycle_time"),
            ("display: {cycle_time: true}", "display.cycle_time"),
            ("display: {brightness: .nan}", "display.brightness"),
            ("display: {rotation: 45}", "display.rotation"),
            ("display: {screens: temp}", "display.screens"),
            ("display: {screens: ''}", "display.screens"),
            ("display: {screens: 0}", "display.screens"),
            ("display: {screens: false}", "display.screens"),
            ("display: {screens: [12]}", "display.screens"),
            ("display: {screens: [temperatue]}", "display.screens"),
            ("bme280: {temperature_offset: .nan}", "bme280.temperature_offset"),
            ("scd41: {altitude: 3.5}", "scd41.altitude"),
            ("pms5003: {pm_sleep_enabled: 'false'}", "pms5003.pm_sleep_enabled"),
            ("pms5003: {serialport: 1}", "pms5003.serialport"),
            ("pms5003: {pm_warmup_time: -1}", "pms5003.pm_warmup_time"),
        )
        for document, field in cases:
            with self.subTest(field=field), self.assertRaisesRegex(ConfigError, re.escape(field) + " must be"):
                self.load(document)

    def test_scd41_altitude_accepts_both_supported_limits(self):
        """The SCD41 accepts whole metres from sea level through 3000 m."""
        for altitude in (0, 3000):
            with self.subTest(altitude=altitude):
                self.assertEqual(self.load(f"scd41: {{altitude: {altitude}}}")["scd41"]["altitude"], altitude)

    def test_mqtt_discovery_identifier_must_be_a_valid_topic_segment(self):
        """Home Assistant restricts the device discovery object's topic segment."""
        for identifier in ("two words", "hall/sensor", "hall+", "café"):
            with self.subTest(identifier=identifier), self.assertRaisesRegex(ConfigError, "mqtt.device.identifier"):
                self.load(f"mqtt: {{device: {{identifier: '{identifier}'}}}}")
        self.load("mqtt: {device: {identifier: 'Hall-2_sensor'}}")
        self.load("mqtt: {device: {identifier: ''}}")
        self.load("mqtt: {discovery: false, base_topic: manual/readings, device: {identifier: 'unused identifier'}}")
        with self.assertRaisesRegex(ConfigError, "mqtt.device.identifier"):
            self.load("mqtt: {discovery: false, device: {identifier: 'invalid/identifier'}}")

    def test_scd41_altitude_rejects_values_outside_its_range(self):
        """Reject elevations the SCD41 cannot use for altitude compensation."""
        for altitude in (-1, 3001, 65535):
            with self.subTest(altitude=altitude), self.assertRaisesRegex(ConfigError, "scd41.altitude.*0 to 3000"):
                self.load(f"scd41: {{altitude: {altitude}}}")

    def test_errors_omit_credentials(self):
        """Syntax and validation errors should identify the issue without showing YAML values."""
        for document, message in (("mqtt: {password: [sensitive}", "Invalid YAML"),
                                  ("mqtt: {password: !!int sensitive}", "Invalid YAML"),
                                  ("mqtt: {password: !!bool sensitive}", "Invalid YAML"),
                                  ("mqtt: {password: [sensitive]}", "mqtt.password")):
            with self.subTest(message=message), self.assertRaisesRegex(ConfigError, message) as caught:
                self.load(document)
            self.assertNotIn("sensitive", str(caught.exception))

    def test_missing_file_reports_path(self):
        """A missing file differs from an existing file with omitted settings."""
        with self.assertRaisesRegex(ConfigError, "Config file not found") as caught:
            load_config(self.path)
        self.assertIn(str(self.path), str(caught.exception))
