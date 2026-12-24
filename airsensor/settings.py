"""Load and validate Airsensor's YAML settings before starting components."""

from copy import deepcopy
from logging import getLevelNamesMapping
from math import isfinite
from pathlib import Path
from re import fullmatch

import yaml

from airsensor.rotation import SCREEN_NAMES

DEFAULT_CONFIG_PATH = "config/config.yaml"
DEFAULTS = {
    "general": {"log_level": "WARNING", "update_interval": 20},
    "bme280": {"temperature_offset": 9.7},
    "scd41": {"enabled": False, "altitude": 0, "temperature_offset": 6.5},
    "pms5003": {
        "enabled": False, "serialport": "/dev/serial0", "pm_sleep_enabled": True,
        "pm_sleep_duration": 180, "pm_warmup_time": 30,
    },
    "display": {
        "enabled": True, "brightness": 1.0, "rotation": 270, "cycle_time": 10,
        "screens": ["co2", "temp", "pm", "gas", "light", "summary"],
    },
    "mqtt": {
        "enabled": False, "broker": "homeassistant.local", "port": 1883,
        "username": "", "password": "", "discovery": True, "allow_shutdown": True,
        "discovery_prefix": "homeassistant", "base_topic": "",
        "device": {
            "name": "Air Quality Sensor", "manufacturer": "Pimoroni",
            "model": "Enviro+", "identifier": "",
        },
    },
}


class ConfigError(ValueError):
    """A settings file could not be read or contains an invalid value."""


def _with_defaults(values, defaults, prefix=""):
    """Fill omitted keys and check mapping, switch and text values."""
    if not isinstance(values, dict):
        raise ConfigError(f"{prefix or 'YAML document'} must be a mapping")
    merged = values.copy()
    for key, default in defaults.items():
        field = f"{prefix}.{key}" if prefix else key
        if key not in values:
            merged[key] = deepcopy(default)
        elif isinstance(default, dict):
            merged[key] = _with_defaults(values[key], default, field)
        elif isinstance(default, bool):
            _require(isinstance(values[key], bool), field, "true or false")
        elif isinstance(default, str):
            _require(isinstance(values[key], str), field, "a string")
    return merged


def _require(condition, field, description):
    if not condition:
        raise ConfigError(f"{field} must be {description}")


def _finite_number(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_general_and_display(general, display):
    """Validate logging, timing and LCD settings."""
    _require(general["log_level"] in getLevelNamesMapping(),
             "general.log_level", "a Python logging level name")
    for field, value in (("general.update_interval", general["update_interval"]),
                         ("display.cycle_time", display["cycle_time"])):
        _require(_finite_number(value) and value > 0, field, "a finite number greater than zero")
    brightness = display["brightness"]
    _require(_finite_number(brightness) and 0 <= brightness <= 1,
             "display.brightness", "a number from 0 to 1")
    rotation = display["rotation"]
    _require(_integer(rotation) and rotation in (0, 90, 180, 270),
             "display.rotation", "0, 90, 180 or 270")
    screens = display["screens"]
    _require(isinstance(screens, list) and all(isinstance(name, str) and name in SCREEN_NAMES for name in screens),
             "display.screens", "a list of known screen names")


def _validate_sensors(config):
    """Check calibration offsets, altitude and particle sensor timings."""
    for section in ("bme280", "scd41"):
        _require(_finite_number(config[section]["temperature_offset"]),
                 f"{section}.temperature_offset", "a finite number")
    altitude = config["scd41"]["altitude"]
    _require(_integer(altitude) and 0 <= altitude <= 3000,
             "scd41.altitude", "a whole number of metres from 0 to 3000")

    pm = config["pms5003"]
    for key in ("pm_sleep_duration", "pm_warmup_time"):
        _require(_finite_number(pm[key]) and pm[key] >= 0, f"pms5003.{key}", "a finite, non-negative number")


def _validate_mqtt(mqtt):
    """Check broker settings, device identity and topic names."""
    _require(_integer(mqtt["port"]) and 1 <= mqtt["port"] <= 65535,
             "mqtt.port", "a whole number from 1 to 65535")
    _require(mqtt["broker"].strip(), "mqtt.broker", "a non-empty string")
    identifier = mqtt["device"]["identifier"]
    if identifier and (mqtt["discovery"] or not mqtt["base_topic"]):
        _require(fullmatch(r"[a-zA-Z0-9_-]+", identifier),
                 "mqtt.device.identifier", "empty or a string of ASCII letters, digits, underscores or hyphens")
    for key in ("base_topic", "discovery_prefix"):
        value = mqtt[key]
        if key == "base_topic" and not value:
            continue
        _require(value.strip() and not any(char in value for char in ("#", "+", "\0")),
                 f"mqtt.{key}", "a non-empty topic without wildcards or null characters")


def load_config(path=DEFAULT_CONFIG_PATH):
    """Return validated settings with v2 defaults for omitted fields."""
    try:
        with Path(path).open(encoding="utf-8") as file:
            values = yaml.safe_load(file)
    except FileNotFoundError:
        raise ConfigError(f"Config file not found: {path}") from None
    except (OSError, UnicodeError):
        raise ConfigError(f"Could not read config file: {path}") from None
    except (yaml.YAMLError, ValueError, LookupError) as error:
        mark = getattr(error, "problem_mark", None)
        location = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        raise ConfigError(f"Invalid YAML in {path}{location}") from None

    try:
        config = _with_defaults({} if values is None else values, DEFAULTS)
        # YAML gives a bare screens: key the value None, even with commented-out entries.
        if config["display"]["screens"] is None:
            config["display"]["screens"] = []
        _validate_general_and_display(config["general"], config["display"])
        _validate_sensors(config)
        _validate_mqtt(config["mqtt"])
    except ConfigError as error:
        raise ConfigError(f"{path}: {error}") from None
    return config
