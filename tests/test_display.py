"""Test screen selection without a display or graphics libraries."""

import sys
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from airsensor.settings import DEFAULTS


class DisplayTests(unittest.TestCase):
    """Observe the selected renderer without comparing pixels."""

    def setUp(self):
        with patch.dict(sys.modules, {"PIL": Mock(), "ST7735": Mock()}):
            from airsensor import display

        self.lcd = display

        self.config = deepcopy(DEFAULTS["display"])
        with patch.object(display.DisplayManager, "_initialise"):
            self.display = display.DisplayManager(self.config | {"screens": ["co2", "pm", "baro"]})
        self.display.disp = Mock()
        self.display.draw = Mock()
        self.display.fonts = {"small": Mock(), "medium": Mock(), "tiny": Mock()}
        self.display._render_co2 = Mock()
        self.display._render_pm = Mock()
        self.display._render_baro = Mock()

    def test_rotation_and_backlight_reach_the_driver(self):
        """Apply the fresh LCD defaults and preserve explicit zero settings."""
        for overrides, rotation, backlight in (({}, 270, 255), ({"rotation": 0, "brightness": 0}, 0, 0)):
            with self.subTest(overrides=overrides), patch.object(self.lcd, "ST7735") as driver:
                self.lcd.DisplayManager(self.config | overrides)
                self.assertEqual(driver.call_args.kwargs["rotation"], rotation)
                driver.return_value.set_backlight.assert_called_once_with(backlight)

    def test_co2_thresholds(self):
        """Keep labels and colours aligned on either side of each boundary."""
        del self.display._render_co2
        self.display.fonts["huge"] = Mock()
        for ppm, label, colour in (
            (799, "GOOD", (0, 255, 0)),
            (800, "MODERATE", (255, 255, 0)),
            (999, "MODERATE", (255, 255, 0)),
            (1000, "POOR", (255, 165, 0)),
            (1499, "POOR", (255, 165, 0)),
            (1500, "UNHEALTHY", (255, 0, 0)),
        ):
            sample = SimpleNamespace(co2=ppm, temperature=None, humidity=None)
            self.check_colours("co2", {"scd41": sample}, {label: colour, str(ppm): colour})
            self.check_colours("summary", {"scd41": sample}, {f"CO2: {ppm}ppm": colour})

    def check_colours(self, screen, data, expected):
        """Compare rendered text colours without relying on draw order."""
        with self.subTest(screen=screen, expected=expected):
            self.display.screens = [screen]
            self.display.draw.text.reset_mock()
            self.display.update(data)
            colours = {c.args[1]: c.kwargs["fill"] for c in self.display.draw.text.call_args_list}
            for text, colour in expected.items():
                self.assertEqual(colours[text], colour)

    def test_pm_thresholds(self):
        """Use the same PM colours on the detail and summary screens."""
        del self.display._render_pm
        self.display.fonts["large"] = Mock()
        for value, colour in ((11, (0, 255, 0)), (12, (255, 255, 0)), (34, (255, 255, 0)), (35, (255, 0, 0))):
            sample = SimpleNamespace(pm1=None, pm25=value, pm10=None, acquired_at=None)
            self.check_colours("pm", {"pms5003": sample}, {str(value): colour})
            self.check_colours("summary", {"pms5003": sample}, {f"PM2.5: {value} μg/m³": colour})

    def test_gas_and_weather_colours(self):
        """Keep adjacent values distinct on the gas and weather screens."""
        env = SimpleNamespace(oxidising=1000, reducing=2000, nh3=3000, pressure=1013, lux=45)
        self.check_colours("gas", {"enviro": env}, {
            "Oxidising: 1000 Ω": self.lcd.ORANGE,
            "Reducing: 2000 Ω": self.lcd.LIGHT_BLUE,
            "NH3: 3000 Ω": self.lcd.GREEN,
        })
        del self.display._render_baro
        self.display.fonts["large"] = Mock()
        self.check_colours("baro", {"enviro": env}, {
            "1013.0": self.lcd.WHITE,
            "Light: 45.0 lux": self.lcd.YELLOW,
        })

    def test_missing_font_uses_fallback_for_all_sizes(self):
        """Pillow can raise OSError when it cannot open a font."""
        with (patch.object(self.lcd.ImageFont, "truetype", side_effect=OSError("cannot open resource")),
              patch.object(self.lcd.ImageFont, "load_default") as fallback,
              self.assertLogs(self.lcd.logger, level="WARNING")):
            display = self.lcd.DisplayManager(self.config)
        fallback.assert_called_once_with()
        self.assertEqual(set(display.fonts), {"tiny", "small", "medium", "large", "huge"})
        self.assertTrue(all(font is fallback.return_value for font in display.fonts.values()))

    def test_pm_age_advances_in_seconds(self):
        """Inspect the LCD text without comparing fonts or pixels."""
        del self.display._render_pm  # Use the real renderer for this test.
        self.display.fonts["large"] = Mock()
        sample = SimpleNamespace(pm1=0, pm25=0, pm10=0, acquired_at=1000)
        for age, expected in ((0, "Live"), (2.9, "Live"), (3, "3s"), (10, "10s"), (181, "3:01")):
            with self.subTest(age=age), patch("time.monotonic", return_value=1000 + age):
                self.display.draw.text.reset_mock()
                self.display.update({"pms5003": sample})
                labels = [call.args[1] for call in self.display.draw.text.call_args_list]
                self.assertIn(expected, labels)

    def test_refresh_skips_missed_frames_and_starts_rotation_with_data(self):
        """A slow first sample still gets a full turn on screen."""
        self.display.start_refresh(0)
        self.assertTrue(self.display.poll_refresh(12, None))
        self.assertFalse(self.display.poll_refresh(12.1, None))
        self.assertTrue(self.display.poll_refresh(13, None))
        self.assertEqual(self.display.current_screen, 0)
        self.assertTrue(self.display.poll_refresh(22, None))
        self.assertEqual(self.display.current_screen, 1)

    def test_withdrawal_redraws_between_refreshes_and_restarts_rotation(self):
        self.display.start_refresh(0)
        self.display.poll_refresh(0, None)
        self.assertFalse(self.display.poll_refresh(0.1, SimpleNamespace(proximity=1800)))
        self.assertTrue(self.display.poll_refresh(0.3, SimpleNamespace(proximity=0)))
        self.assertEqual(self.display.current_screen, 1)
        self.assertFalse(self.display.poll_refresh(1, None))
        self.assertTrue(self.display.poll_refresh(1.3, None))
        self.display.poll_refresh(10, None)
        self.assertEqual(self.display.current_screen, 1)
        self.assertTrue(self.display.poll_refresh(10.3, None))
        self.assertEqual(self.display.current_screen, 2)

    def test_failed_input_releases_overdue_rotation(self):
        self.display.start_refresh(0)
        self.display.poll_refresh(0, SimpleNamespace(proximity=1800))
        self.assertTrue(self.display.poll_refresh(10, None))
        self.assertEqual(self.display.current_screen, 0)
        self.assertTrue(self.display.poll_refresh(10.1, SimpleNamespace(proximity=None)))
        self.assertEqual(self.display.current_screen, 1)

    def test_zero_and_one_screen_refresh(self):
        self.display.start_refresh(0)
        self.display.screens = []
        self.assertFalse(self.display.poll_refresh(0, None))
        self.display.screens = ["baro"]
        self.assertTrue(self.display.poll_refresh(0, None))
        self.assertFalse(self.display.poll_refresh(0.9, None))
        self.assertTrue(self.display.poll_refresh(1, None))
        self.assertTrue(self.display.poll_refresh(10, None))
        self.assertEqual(self.display.current_screen, 0)

    def test_one_advance_per_withdrawal(self):
        """Ignore a held hand and readings between the two thresholds."""
        values = [0, 1600, 1800, 1400, 600, 300, 0, 1600, 0]
        with self.assertLogs(self.lcd.logger, level="DEBUG") as logs:
            turns = [i for i, value in enumerate(values) if self.display.hand_withdrawn(value)]
        self.assertEqual(turns, [5, 8])
        self.assertEqual(len(logs.records), 4)  # Two approaches and two withdrawals.

    def test_failed_proximity_read_cancels_hold_without_a_gesture(self):
        """Automatic rotation must remain usable if the light sensor fails."""
        self.display.hand_withdrawn(1800)
        self.assertTrue(self.display.hand_near)
        self.assertFalse(self.display.hand_withdrawn(None))
        self.assertFalse(self.display.hand_near)
        self.assertFalse(self.display.hand_withdrawn(0))

    def test_held_screen_keeps_its_place_when_data_disappears(self):
        """Do not jump to the barometer if the held CO2 screen loses data."""
        self.display.hand_withdrawn(1800)
        self.display.update({"enviro": SimpleNamespace(pressure=1001)})
        self.assertEqual(self.display.current_screen, 0)
        self.display._render_baro.assert_not_called()
        self.display.update({"scd41": SimpleNamespace(co2=701)})
        self.display._render_co2.assert_called_once()

    def test_available_screen_is_shown(self):
        """A valid CO2 reading should keep the first screen selected."""
        data = {"scd41": SimpleNamespace(co2=701)}
        self.display.update(data)
        self.display._render_co2.assert_called_once_with(data)
        self.display.draw.rectangle.assert_called_once()
        self.display.disp.display.assert_called_once()

    def test_display_skips_two_unavailable_screens(self):
        """Skip missing CO2 and warming-up PM to display a healthy barometer."""
        data = {
            "scd41": None,
            "pms5003": SimpleNamespace(pm25=None),
            "enviro": SimpleNamespace(pressure=1001),
        }
        self.display.update(data)
        self.display._render_baro.assert_called_once_with(data)
        self.display._render_pm.assert_not_called()

    def test_recovered_screen_rejoins_rotation(self):
        """Skip missing CO2 once, then show it on the next rotation."""
        self.display.screens = ["co2", "baro"]
        data = {"enviro": SimpleNamespace(pressure=1001)}
        self.display.update(data)
        self.display._render_baro.assert_called_once_with(data)
        self.display.next_screen()
        recovered = {**data, "scd41": SimpleNamespace(co2=701)}
        self.display.update(recovered)
        self.display._render_co2.assert_called_once_with(recovered)

    def test_no_available_screen(self):
        """Bound the search so a broken rotation cannot hang the suite."""
        self.display.screens = ["co2", "pm"]
        with patch.object(self.display, "_is_screen_available",
                          side_effect=[False, False, AssertionError("Repeated screen search")]):
            self.display.update({})
        self.display.draw.rectangle.assert_called_once()
        self.assertEqual(self.display.draw.text.call_args.args[1], "No data")
        self.display.disp.display.assert_called_once()
        self.display._render_co2.assert_not_called()
        self.display._render_pm.assert_not_called()

    def test_empty_screen_list(self):
        """An empty list should leave the LCD alone."""
        self.display.screens = []
        self.display.next_screen()
        self.display.update({})
        self.display.disp.display.assert_not_called()

    def test_environmental_display_precision(self):
        """Keep one decimal place on the temperature, weather and summary screens."""
        del self.display._render_baro
        self.display.fonts["large"] = Mock()
        env = SimpleNamespace(temperature=21.876, humidity=48.327, pressure=1001.784, lux=18.123)
        scd = SimpleNamespace(co2=701, temperature=20.234, humidity=50.678)
        for screen, expected in (
            ("temp", ("21.9°C", "48.3%", "20.2°C", "50.7%")),
            ("baro", ("1001.8", "Light: 18.1 lux")),
            ("summary", ("Temp: 20.2°C", "RH: 50.7%")),
        ):
            with self.subTest(screen=screen):
                self.display.screens = [screen]
                self.display.draw.text.reset_mock()
                self.display.update({"enviro": env, "scd41": scd})
                labels = [message.args[1] for message in self.display.draw.text.call_args_list]
                for label in expected:
                    self.assertIn(label, labels)

    def test_partial_readings_keep_valid_text(self):
        """Exercise actual format strings without needing an LCD."""
        cases = [
            ("temp", SimpleNamespace(temperature=21.5, humidity=None), "21.5"),
            ("temp", SimpleNamespace(temperature=float("nan"), humidity=0), "0.0%"),
            ("gas", SimpleNamespace(oxidising=1000, reducing=None, nh3=3000), "3000"),
            ("gas", SimpleNamespace(oxidising=None, reducing=2000, nh3=float("inf")), "2000"),
        ]
        for screen, env, expected in cases:
            with self.subTest(screen=screen):
                self.display.screens = [screen]
                self.display.draw.text.reset_mock()
                self.display.update({"enviro": env})
                labels = [message.args[1] for message in self.display.draw.text.call_args_list]
                self.assertTrue(any(expected in label for label in labels), labels)
                self.assertNotRegex(" ".join(labels).lower(), "nan|inf|none")

    def test_scd41_settling_shows_placeholders(self):
        """Keep CO2 and both temperature sources visible without a thermal spike."""
        del self.display._render_co2
        self.display.fonts["huge"] = Mock()
        scd = SimpleNamespace(co2=701, temperature=None, humidity=None)
        env = SimpleNamespace(temperature=21.5, humidity=48)
        for screen, expected in (("co2", ("701", "--  --")), ("temp", ("SCD41:", "--", "48.0%"))):
            with self.subTest(screen=screen):
                self.display.screens = [screen]
                self.display.draw.text.reset_mock()
                self.display.update({"enviro": env, "scd41": scd})
                labels = [message.args[1] for message in self.display.draw.text.call_args_list]
                for label in expected:
                    self.assertIn(label, labels)
