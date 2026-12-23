"""Test LCD history with monotonic timestamps and no hardware."""

import unittest

from airsensor.sensors import EnviroData, PMS5003Data, SCD41Data
from airsensor.trends import DisplayTrends, Trend


class TrendTests(unittest.TestCase):
    """Use short, deterministic windows to check trend decisions."""

    def test_directions_and_warmup(self):
        """Require enough history and distinguish small changes from rapid ones."""
        for change, arrow in ((0, "→"), (2, "↗"), (-2, "↘"), (6, "↑"), (-6, "↓")):
            with self.subTest(change=change):
                trend = Trend(60, 2)
                trend.record(0, 10, 0)
                trend.record(10, 10, 10)
                trend.record(20, 10, 20)
                self.assertEqual(trend.arrow(), "")
                trend.record(30, 10 + change, 30)
                self.assertEqual(trend.arrow(), arrow)

    def test_temperature_arrow_boundaries(self):
        """Decimal subtraction can fall just short of either arrow threshold."""
        cases = (
            (20, 20.1999, "→"), (20, 20.2, "↗"),
            (20, 19.8001, "→"), (20, 19.8, "↘"),
            (20.1, 20.6999, "↗"), (20.1, 20.7, "↑"),
            (20.9, 20.3001, "↘"), (20.9, 20.3, "↓"),
        )
        for start, end, expected in cases:
            with self.subTest(start=start, end=end):
                trend = DisplayTrends("enviro").channels["temperature"]
                trend.record(0, start, 0)
                trend.record(225, start, 225)
                trend.record(450, end, 450)
                self.assertEqual(trend.arrow(), expected)

    def test_bounded_sparkline_and_gaps(self):
        """Long runs stay bounded. Bad readings break the line."""
        trend = Trend(60, 2)
        for stamp in range(500):
            trend.record(stamp, 0, stamp)
        self.assertEqual(len(trend.samples), 61)
        bounds = {"left": 10, "right": 130, "centre": 40, "height": 8}
        points = trend.points(**bounds)
        self.assertEqual(points[0], (10, 40))
        self.assertEqual(points[-1], (130, 40))
        for value in (None, float("nan"), float("inf")):
            trend.record(500, value, 500)
            self.assertFalse(trend.points(**bounds))
            self.assertEqual(trend.arrow(), "")
            trend.record(501, 100, 501)

    def test_cached_and_expired_frames(self):
        """Repainting cannot create a new particle or SCD41 observation."""
        trends = DisplayTrends("scd41")
        data = {"scd41": SCD41Data(800, None, None, 0), "pms5003": PMS5003Data(1, 2, 3, 0),
                "enviro": EnviroData(20, 50, lux=0, acquired_at=0)}
        for now in range(10):
            trends.update(data, now)
        for key in ("co2", "pm1", "pm25", "pm10", "lux"):
            self.assertEqual(len(trends.channels[key].samples), 1)
        for key in ("temperature", "humidity"):
            self.assertFalse(trends.channels[key].samples)
        trends.update(data, 1200)
        self.assertFalse(trends.channels["pm1"].samples)
        trends.update({}, 1201)
        self.assertFalse(trends.channels["lux"].samples)

    def test_relative_noise_floor(self):
        """Ignore small changes relative to a bright room or high resistance."""
        trend = Trend(60, 2, 0.1)
        for stamp in range(61):
            trend.record(stamp, 1000 + stamp, stamp)
        self.assertEqual(trend.arrow(), "→")
