"""Small, independent histories for the LCD. Times are monotonic seconds."""

from collections import deque
from math import isclose, isfinite
from statistics import mean


class Trend:
    """Keep at most one sample per sixtieth of a window."""

    def __init__(self, seconds, minimum, fraction=0):
        self.seconds = seconds
        self.minimum = minimum
        self.fraction = fraction
        self.samples = deque(maxlen=61)

    def record(self, timestamp, value, now):
        """Ignore repeated frames and start over after an outage."""
        if (timestamp is None or value is None or not isfinite(value)
                or now - timestamp >= self.seconds):
            self.samples.clear()
            return
        if self.samples and timestamp - self.samples[-1][0] < self.seconds / 60:
            return
        while self.samples and timestamp - self.samples[0][0] > self.seconds:
            self.samples.popleft()
        self.samples.append((timestamp, value))

    def arrow(self):
        """Compare the outer thirds, waiting for at least half a window."""
        if len(self.samples) < 3 or self.samples[-1][0] - self.samples[0][0] < self.seconds / 2:
            return ""
        count = len(self.samples) // 3
        values = [value for _, value in self.samples]
        start = mean(values[:count])
        change = mean(values[-count:]) - start
        threshold = max(self.minimum, abs(start) * self.fraction)
        # Decimal readings such as 20.2 - 20.0 can fall just short of a boundary.
        magnitude = abs(change)
        if magnitude < threshold and not isclose(magnitude, threshold):
            return "→"
        if magnitude >= 3 * threshold or isclose(magnitude, 3 * threshold):
            return "↑" if change > 0 else "↓"
        return "↗" if change > 0 else "↘"

    def points(self, *, left, right, centre, height):
        """Right-align the sparkline and avoid magnifying tiny fluctuations."""
        if len(self.samples) < 2:
            return []
        values = [value for _, value in self.samples]
        low, high = min(values), max(values)
        span = max(high - low, 2 * self.minimum)
        middle = (high + low) / 2
        end = self.samples[-1][0]
        width = right - left
        return [
            (right - round(width * (end - stamp) / self.seconds),
             centre - round(height * (value - middle) / span))
            for stamp, value in self.samples
        ]


class DisplayTrends:
    """Sample every channel even while another screen is visible."""

    def __init__(self, climate_source):
        self.climate_source = climate_source
        self.channels = {
            "co2": Trend(300, 30), "lux": Trend(60, 2, 0.10),
            "temperature": Trend(900, 0.2), "humidity": Trend(900, 1), "pressure": Trend(10800, 0.5),
            "oxidising": Trend(900, 1, 0.03), "reducing": Trend(900, 1, 0.03), "nh3": Trend(900, 1, 0.03),
            "pm1": Trend(1200, 2), "pm25": Trend(1200, 2), "pm10": Trend(1200, 2),
        }

    def update(self, data, now):
        """Use acquisition times so a cached particle or CO₂ reading counts once."""
        for source, fields in (
            ("scd41", ("co2",)),
            (self.climate_source, ("temperature", "humidity")),
            ("enviro", ("pressure", "oxidising", "reducing", "nh3")),
            ("pms5003", ("pm1", "pm25", "pm10")),
        ):
            sample = data.get(source)
            stamp = getattr(sample, "acquired_at", None)
            for field in fields:
                self.channels[field].record(stamp, getattr(sample, field, None), now)

        # A single-screen installation reads light with the board.
        env = data.get("enviro")
        stamp = getattr(env, "lux_acquired_at", None)
        if stamp is None:
            stamp = getattr(env, "acquired_at", None)
        self.channels["lux"].record(stamp, getattr(env, "lux", None), now)
