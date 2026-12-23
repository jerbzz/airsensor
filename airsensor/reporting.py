"""Define Home Assistant measurements and prepare readings for MQTT publication."""

from dataclasses import dataclass
from math import isfinite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from airsensor.sensors import Readings


@dataclass(frozen=True)
class Measurement:
    """Describe a reported field and the sample that supplies it."""

    key: str
    name: str
    unit: str
    device_class: str | None = None
    icon: str | None = None
    availability: str | None = None
    diagnostic: bool = False
    source: str = "enviro"
    field: str | None = None
    digits: int | None = 2
    display_precision: int | None = None
    enabled: bool = True


class SensorReport:
    """Select and prepare the configured sensor measurements for reporting."""

    def __init__(self, *, scd41_enabled: bool, pms5003_enabled: bool):
        definitions = tuple(self._measurements(scd41_enabled, pms5003_enabled))
        self.measurements = tuple(item for item in definitions if item.enabled)
        # Include disabled groups so previously discovered entities still go offline.
        self.availability_topics = tuple(dict.fromkeys(item.availability for item in definitions if item.availability))
        self._enabled_groups = {item.availability: item.source for item in self.measurements if item.availability}

    @staticmethod
    def _measurements(scd41, pms5003):
        """Define the stable measurement keys, metadata and reporting order."""
        yield Measurement("co2", "CO2", "ppm", device_class="carbon_dioxide", icon="mdi:molecule-co2",
                          availability="scd41/availability", source="scd41", enabled=scd41)

        for key, name, unit in (("temperature", "Temperature", "°C"), ("humidity", "Humidity", "%")):
            yield Measurement(key, name, unit, device_class=key, source="scd41",
                              availability=f"scd41/{key}/availability", display_precision=1, enabled=scd41)
            yield Measurement(key, name, unit, device_class=key, display_precision=1, enabled=not scd41)

        if scd41:
            yield Measurement("temperature_diagnostic", "Temperature (BME280)", "°C", device_class="temperature",
                              field="temperature", diagnostic=True, display_precision=1)
            yield Measurement("humidity_diagnostic", "Humidity (BME280)", "%", device_class="humidity",
                              field="humidity", diagnostic=True, display_precision=1)

        yield Measurement("pressure", "Pressure", "hPa", device_class="pressure", display_precision=1)
        for key, name in (("pm1", "PM1"), ("pm25", "PM2.5"), ("pm10", "PM10")):
            yield Measurement(key, name, "μg/m³", device_class=key, icon="mdi:smoke",
                              availability="pms5003/availability", source="pms5003", enabled=pms5003)

        yield Measurement("lux", "Light Level", "lx", device_class="illuminance", digits=1)
        yield Measurement("oxi", "Oxidising Gases", "Ω", icon="mdi:molecule", field="oxidising", digits=None)
        yield Measurement("red", "Reducing Gases", "Ω", icon="mdi:molecule", field="reducing", digits=None)
        yield Measurement("nh3", "Ammonia", "Ω", icon="mdi:molecule", digits=None)

    def prepare(self, data: "Readings"):
        """Return measurements and readiness, omitting groups still waiting for a new sample."""
        availability = {
            topic: False for topic in self.availability_topics
            if topic not in self._enabled_groups or self._enabled_groups[topic] in data
        }

        values = {}
        for measurement in self.measurements:
            topic = measurement.availability
            if topic and topic not in availability:
                continue
            value = getattr(data.get(measurement.source), measurement.field or measurement.key, None)
            if value is None or not isfinite(value):
                values[measurement] = None
            else:
                values[measurement] = round(value, measurement.digits)
                if topic:
                    availability[topic] = True
        return values, availability
