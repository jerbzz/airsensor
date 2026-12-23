"""Test screen selection without a display or graphics libraries."""

import sys
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from airsensor.settings import DEFAULTS
from airsensor.sensors import EnviroData, PMS5003Data, SCD41Data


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
        self.display.draw.textlength.return_value = 30
        self.display.fonts = {key: Mock() for key in ("tiny", "small", "medium", "large", "huge")}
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

    def test_empty_rotation_stays_dark_until_shutdown(self):
        """No startup text or refresh, but keep the power-off message available."""
        with patch.object(self.lcd, "ST7735") as driver, patch.object(self.lcd, "ImageDraw"):
            lcd = self.lcd.DisplayManager(self.config | {"screens": [], "brightness": 0.5})
        panel = driver.return_value
        panel.set_backlight.assert_called_once_with(0)
        lcd.draw.text.assert_not_called()
        self.assertFalse(lcd.poll_refresh(10, None))
        lcd.update({})
        panel.display.assert_called_once_with(lcd.img)

        lcd.draw.textlength.return_value = 80
        lcd.show_shutdown()
        self.assertEqual(lcd.draw.text.call_args.args[1], "Shutting down…")
        panel.set_backlight.assert_called_with(127)

    def test_failed_startup_switches_off_backlight(self):
        """A partially constructed display cannot rely on application cleanup."""
        failure = OSError("Startup redraw failed")
        with patch.object(self.lcd, "ST7735") as driver, self.assertLogs(self.lcd.logger, "ERROR"):
            panel = driver.return_value
            panel.display.side_effect = failure
            with self.assertRaises(OSError) as caught:
                self.lcd.DisplayManager(self.config)
        self.assertIs(caught.exception, failure)
        panel.set_backlight.assert_called_with(0)

    def test_failed_final_redraw_preserves_first_error(self):
        """Attempt backlight shutdown even if both hardware operations fail."""
        failure = OSError("Final redraw failed")
        self.display.disp.display.side_effect = failure
        self.display.disp.set_backlight.side_effect = OSError("Backlight failed")
        with self.assertLogs(self.lcd.logger, "WARNING") as logs, self.assertRaises(OSError) as caught:
            self.display.close()
        self.assertIs(caught.exception, failure)
        self.assertIn("Backlight failed", logs.output[0])
        self.display.disp.set_backlight.assert_called_once_with(0)

    def test_backlight_failure_alone_reaches_caller(self):
        """Normal shutdown must still report a failed backlight switch."""
        self.display.disp.set_backlight.side_effect = OSError("Backlight failed")
        with self.assertRaisesRegex(OSError, "Backlight failed"):
            self.display.close()

    def test_shutdown_replaces_the_current_frame(self):
        self.display.show_shutdown()
        self.display.draw.rectangle.assert_called_once()
        self.display.draw.text.assert_called_once_with(
            (80, 40), "Shutting down…", font=self.display.fonts["medium"], fill=self.lcd.WHITE, anchor="mm")
        self.display.disp.display.assert_called_once_with(self.display.img)

    def test_co2_thresholds(self):
        """Keep labels and colours aligned on either side of each boundary."""
        del self.display._render_co2
        self.display.fonts["huge"] = Mock()
        for ppm, label, colour in (
            (799, "GOOD", (86, 230, 141)),
            (800, "MODERATE", (255, 184, 52)),
            (999, "MODERATE", (255, 184, 52)),
            (1000, "POOR", (255, 184, 52)),
            (1499, "POOR", (255, 184, 52)),
            (1500, "UNHEALTHY", (255, 89, 81)),
        ):
            sample = SimpleNamespace(co2=ppm, temperature=None, humidity=None)
            self.check_colours("co2", {"scd41": sample}, {label: colour, str(ppm): colour})
            self.check_colours("summary", {"scd41": sample}, {f"{ppm} ppm": colour})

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
        for value, colour in ((11, (86, 230, 141)), (12, (255, 184, 52)), (34, (255, 184, 52)), (35, (255, 89, 81))):
            sample = SimpleNamespace(pm1=None, pm25=value, pm10=None, acquired_at=None)
            self.check_colours("pm", {"pms5003": sample}, {str(value): colour})
            self.check_colours("summary", {"pms5003": sample}, {f"{value} μg/m³": colour})

    def test_gas_and_light_colours(self):
        """Round the LCD only and keep raw resistance for reporting."""
        env = EnviroData(oxidising=82427, reducing=180923, nh3=123070, pressure=1013, lux=45)
        self.check_colours("gas", {"enviro": env}, {
            "82.4": self.lcd.WHITE, "181": self.lcd.WHITE,
            "123": self.lcd.WHITE, "Gas  /  kΩ": self.lcd.MINT, "NH₃": self.lcd.GREY,
        })
        self.assertEqual(env.reducing, 180923)
        self.check_colours("light", {"enviro": env}, {"45.0": self.lcd.WHITE})

    def test_standalone_pressure(self):
        """The pressure screen shows hPa even when light is available."""
        del self.display._render_baro
        self.assertEqual(self.labels("baro", {"enviro": EnviroData(pressure=1001, lux=42)}),
                         ["Pressure  /  hPa", "1001.0"])

    def test_custom_rotation_preserves_order_and_source_settings(self):
        """Keep explicit screen names and repetitions in their original slots."""
        for names in (["baro", "temp", "temp"], ["baro", "temp", "light"], ["gas", "baro"]):
            with self.subTest(names=names), patch.object(self.lcd.DisplayManager, "_initialise"):
                config = self.config | {"screens": names.copy()}
                lcd = self.lcd.DisplayManager(config)
                self.assertEqual(lcd.screens, names)
                self.assertEqual(config["screens"], names)
                self.assertIsNot(lcd.screens, config["screens"])

    def labels(self, screen, data):
        """Render one screen and return the text in drawing order."""
        self.display.screens = [screen]
        self.display.draw.text.reset_mock()
        self.display.update(data)
        return [call.args[1] for call in self.display.draw.text.call_args_list]

    def test_summary_version_is_right_aligned_and_leaves_room_for_hold(self):
        lcd = self.display
        lcd.version = "v2.2.0"
        data = {"enviro": EnviroData(pressure=1013)}
        self.assertEqual(self.labels("summary", data)[:2], ["Summary", "v2.2.0"])
        self.assertEqual(lcd.draw.text.call_args_list[1].args[0], (125, 1))
        lcd.hand_near = True
        self.assertEqual(self.labels("summary", data)[:3], ["Summary", "v2.2.0", "HOLD"])
        self.assertEqual(lcd.draw.text.call_args_list[2].args[0], (89, 1))
        self.assertNotIn("v2.2.0", self.labels("temp", data))

    def test_summary_shortens_development_version_only_when_needed(self):
        lcd = self.display
        lcd.version = "v2-dev (1234567)"
        lcd.draw.textlength.side_effect = lambda text, **_: len(text) * 6
        data = {"enviro": EnviroData(pressure=1013)}
        self.assertIn(lcd.version, self.labels("summary", data))
        lcd.hand_near = True
        self.assertEqual(self.labels("summary", data)[:3], ["Summary", "v2-dev", "HOLD"])

    def test_selected_screen_survives_gestures_and_missing_data(self):
        """A pin overrides a proximity hold and keeps its place through an outage."""
        lcd = self.display
        self.assertEqual(lcd.rotation.options, ["Automatic", "Pressure"])
        lcd.poll_refresh(0, SimpleNamespace(proximity=1800))
        self.assertTrue(lcd.rotation.command("screen", b"Pressure"))
        self.assertTrue(lcd.poll_refresh(0.2, SimpleNamespace(proximity=0)))
        self.assertEqual(lcd.current_screen, 2)
        lcd.update({"scd41": SimpleNamespace(co2=801)})
        labels = [call.args[1] for call in lcd.draw.text.call_args_list]
        self.assertEqual(labels, ["Pressure", "HOLD", "No data"])
        lcd.poll_refresh(12, SimpleNamespace(proximity=1800))
        self.assertTrue(lcd.poll_refresh(13, SimpleNamespace(proximity=0)))
        lcd.update({"enviro": EnviroData(pressure=1000)})
        lcd._render_baro.assert_called_once()
        self.assertEqual(lcd.current_screen, 2)
        lcd.rotation.command("screen", b"Automatic")
        lcd.poll_refresh(14, None)
        lcd.poll_refresh(23, None)
        self.assertEqual(lcd.current_screen, 2)
        lcd.poll_refresh(24, None)
        self.assertEqual(lcd.current_screen, 0)

    def test_pressure_selectable_alongside_climate(self):
        """Climate must not replace the Pressure option with Light."""
        with patch.object(self.lcd.DisplayManager, "_initialise"):
            lcd = self.lcd.DisplayManager(self.config | {"screens": ["temp", "baro"]})
        self.assertEqual(lcd.rotation.options, ["Automatic", "Climate", "Pressure"])
        self.assertTrue(lcd.rotation.command("screen", b"Pressure"))
        lcd.poll_refresh(0, None)
        self.assertEqual(lcd.screens[lcd.current_screen], "baro")

    def test_selector_uses_default_screen_order(self):
        """Offer Light in the default rotation with both optional sensors enabled."""
        with patch.object(self.lcd.DisplayManager, "_initialise"):
            lcd = self.lcd.DisplayManager(self.config, scd41_enabled=True, pms5003_enabled=True)
        self.assertEqual(lcd.rotation.options, ["Automatic", "CO₂", "Climate",
                                                "Particulates", "Gas", "Light", "Summary"])

    def test_partial_pm_uses_three_columns(self):
        """A missing PM2.5 sample leaves both neighbours on screen."""
        del self.display._render_pm
        labels = self.labels("pm", {"pms5003": PMS5003Data(0, None, 123)})
        self.assertEqual(labels[1:], ["PM1", "0", "PM2.5", "--", "PM10", "123"])
        positions = [call.args[0] for call in self.display.draw.text.call_args_list[2::2]]
        self.assertEqual(positions, [(27, 48), (80, 48), (133, 48)])

    def test_independent_particle_colours(self):
        """Each column responds to its own reading."""
        del self.display._render_pm
        self.check_colours("pm", {"pms5003": PMS5003Data(6, 22, 84)}, {
            "6": self.lcd.GREEN, "22": self.lcd.AMBER, "84": self.lcd.RED,
        })
        self.check_colours("pm", {"pms5003": PMS5003Data(12, 35, 50)}, {
            "12": self.lcd.AMBER, "35": self.lcd.RED, "50": self.lcd.AMBER,
        })

    def test_arrows_stay_out_of_headers_and_summary(self):
        """A cached reading must not move the arrow or alter summary content."""
        del self.display._render_co2
        data = {"scd41": SCD41Data(1600, 22, 44, 300), "enviro": EnviroData(lux=60, acquired_at=300)}
        for name in ("co2", "lux"):
            trend = self.display.trends.channels[name]
            start = 300 - trend.seconds
            for stamp in range(start, 301, 5):
                trend.record(stamp, stamp - start, stamp)
        with patch("time.monotonic", return_value=300):
            for name, y in (("co2", 50), ("light", 39)):
                labels = self.labels(name, data)
                calls = self.display.draw.text.call_args_list
                self.assertEqual(calls[labels.index("↑")].args[0], (147, y))
                if name == "co2":
                    status = calls[labels.index("UNHEALTHY")]
                    self.assertEqual(status.kwargs["font"], self.display.fonts["medium"])
                    self.assertEqual(status.kwargs["fill"], self.lcd.RED)
            self.assertNotIn("↑", self.labels("summary", data))

    def test_light_sparkline_spans_the_lcd_margins(self):
        """The full history runs from the lower left to the upper right."""
        with patch("time.monotonic", return_value=60):
            self.display.trends.channels["lux"].record(0, 0, 0)
            labels = self.labels("light", {"enviro": EnviroData(lux=50, acquired_at=60)})
        self.assertEqual(labels, ["Light  /  lux", "50.0"])
        self.display.draw.line.assert_called_once_with([(5, 73), (155, 61)], self.lcd.GREY)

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
        for age, expected in ((0, "Live"), (2.9, "Live"), (3, "3s"), (10, "10s"),
                              (179.9, "179s"), (180, "3:00"), (181, "3:01")):
            with self.subTest(age=age), patch("time.monotonic", return_value=1000 + age):
                self.display.draw.text.reset_mock()
                self.display.update({"pms5003": sample})
                labels = [call.args[1] for call in self.display.draw.text.call_args_list]
                self.assertIn(expected, labels)

    def test_particle_age_uses_the_trend_timestamp(self):
        """Crossing the three-second boundary during drawing must not change the frame."""
        del self.display._render_pm
        data = {"pms5003": PMS5003Data(pm25=7, acquired_at=1000)}
        with patch("time.monotonic", side_effect=[1002.99, 1003]) as clock:
            self.assertIn("Live", self.labels("pm", data))
            clock.assert_called_once_with()

    def test_refresh_recovers_from_small_delays_without_catch_up(self):
        """Keep the cadence after jitter and skip a whole missed interval."""
        self.display.start_refresh(0)
        for now, due in ((0, True), (1.2, True), (2, True), (4, True), (4.1, False), (5, True)):
            with self.subTest(now=now):
                self.assertEqual(self.display.poll_refresh(now, None), due)

    def test_refresh_skips_missed_frames_and_starts_rotation_with_data(self):
        """A slow first sample still gets a full turn on screen."""
        self.display.start_refresh(0)
        self.assertTrue(self.display.poll_refresh(12, None))
        self.assertFalse(self.display.poll_refresh(12.1, None))
        self.assertTrue(self.display.poll_refresh(13, None))
        self.assertEqual(self.display.current_screen, 0)
        self.assertTrue(self.display.poll_refresh(22, None))
        self.assertEqual(self.display.current_screen, 1)

    def test_interval_change_keeps_selection_until_automatic(self):
        """Keep the chosen screen refreshing and resume with a full new interval."""
        self.display.rotation.command("screen", b"Pressure")
        self.display.poll_refresh(0, None)
        self.display.rotation.command("interval", b"4.0")
        self.assertTrue(self.display.poll_refresh(11, None))
        self.assertTrue(self.display.poll_refresh(12, None))
        self.assertEqual(self.display.current_screen, 2)
        self.display.rotation.command("screen", b"Automatic")
        self.display.poll_refresh(33, None)
        self.display.poll_refresh(36.9, None)
        self.assertEqual(self.display.current_screen, 2)
        self.display.poll_refresh(37, None)
        self.assertEqual(self.display.current_screen, 0)
        self.assertEqual(self.display.config["cycle_time"], 10)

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
            "pms5003": PMS5003Data(),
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
        """Use only the selected primary sensor and keep summary positions stable."""
        env = EnviroData(temperature=21.876, humidity=48.327, pressure=1001.784, lux=18.123)
        data = {"enviro": env, "scd41": SCD41Data(701, 20.234, 50.678, 0), "pms5003": PMS5003Data(0, 2, 3)}
        self.assertEqual(self.labels("light", data), ["Light  /  lux", "18.1"])
        self.assertEqual(self.labels("summary", {"enviro": env}),
                         ["Summary", "21.9 °C", "48.3 %", "1001.8 hPa", "18.1 lx", "--", "--"])
        self.display.climate_source = "scd41"
        self.assertEqual(self.labels("temp", data),
                         ["Climate", "Temp", "20.2 °C", "Humidity", "50.7 %", "Pressure", "1001.8 hPa"])
        self.assertEqual(self.labels("summary", data),
                         ["Summary", "20.2 °C", "50.7 %", "1001.8 hPa", "18.1 lx", "701 ppm", "2 μg/m³"])
        del self.display._render_co2
        self.assertEqual(self.labels("co2", data), ["CO₂  /  ppm", "701", "GOOD"])

    def test_partial_readings_keep_valid_text(self):
        """Exercise actual format strings without needing an LCD."""
        cases = [
            ("temp", EnviroData(temperature=21.5, humidity=None), "21.5"),
            ("temp", EnviroData(temperature=float("nan"), humidity=0), "0.0 %"),
            ("gas", SimpleNamespace(oxidising=1000, reducing=None, nh3=3000), "3.0"),
            ("gas", SimpleNamespace(oxidising=None, reducing=2000, nh3=float("inf")), "2.0"),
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
        """Neither settling nor a failure switches to the diagnostic sensor."""
        self.display.climate_source = "scd41"
        env = EnviroData(temperature=21.5, humidity=48, pressure=1013)
        for sample in (SCD41Data(701, None, None, 0), None):
            data = {"enviro": env, "scd41": sample}
            self.assertEqual(self.labels("temp", data),
                             ["Climate", "Temp", "--", "Humidity", "--", "Pressure", "1013.0 hPa"])
            self.assertEqual(self.labels("summary", data)[1:3], ["--", "--"])
