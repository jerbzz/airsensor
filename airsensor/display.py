"""Render sensor readings on the Enviro+ LCD."""

import time
import logging
from math import isfinite
from typing import TYPE_CHECKING, Any
from PIL import Image, ImageDraw, ImageFont
from ST7735 import ST7735

from airsensor.rotation import SCREEN_NAMES, RotationControl
from airsensor.trends import DisplayTrends

if TYPE_CHECKING:
    from airsensor.sensors import Readings


logger = logging.getLogger(__name__)

# Display dimensions
WIDTH = 160
HEIGHT = 80

BLACK = (0, 0, 0)
PANEL = (15, 36, 46)
MINT = (102, 238, 205)
GREY = (177, 196, 207)
LIGHT_GREY = (200, 200, 200)
WHITE = (255, 255, 255)
GREEN = (86, 230, 141)
RED = (255, 89, 81)
AMBER = (255, 184, 52)


def _valid(value):
    """Zero is a valid reading."""
    return value is not None and isfinite(value)


def _text(value, unit="", decimals=0):
    """Use a dash when a neighbour on the same screen is missing."""
    return f"{value:.{decimals}f}{unit}" if _valid(value) else "--"


def _resistance(ohms):
    """Only the LCD scales raw readings to kilohms."""
    if not _valid(ohms):
        return "--"
    kiloohms = ohms / 1000
    return _text(kiloohms, "", 1 if round(kiloohms, 1) < 100 else 0)


def _co2_status(co2):
    """Keep the CO2 label and its colour together at each threshold."""
    if co2 < 800:
        return "GOOD", GREEN
    if co2 < 1000:
        return "MODERATE", AMBER
    if co2 < 1500:
        return "POOR", AMBER
    return "UNHEALTHY", RED


def _pm_colour(key, value):
    """Instantaneous LCD cues only. These are not exposure limits."""
    if not _valid(value):
        return GREY
    low, high = (50, 80) if key == "pm10" else (12, 35)
    if value < low:
        return GREEN
    if value < high:
        return AMBER
    return RED


class DisplayManager:
    """Manages the Enviro+ ST7735 LCD display"""

    REFRESH_INTERVAL = 1.0
    PROXIMITY_NEAR = 1500
    PROXIMITY_FAR = 500

    def __init__(self, config: dict[str, Any], *, version="", scd41_enabled=False, pms5003_enabled=False):
        self.config = config
        self.version = version
        self.disp = None
        self.img = None
        self.draw = None
        self.fonts = {}
        self.current_screen = 0
        self._next_screen = None
        self._next_refresh = 0.0
        self.hand_near = False
        self.climate_source = "scd41" if scd41_enabled else "enviro"
        self.trends = DisplayTrends(self.climate_source)
        # Existing lists with both screens now show pressure under Climate.
        self.screens = config["screens"].copy()
        if "temp" in self.screens and "light" not in self.screens:
            self.screens = ["light" if name == "baro" else name for name in self.screens]
        selectable = [name for name in self.screens if (name != "co2" or scd41_enabled)
                      and (name != "pm" or pms5003_enabled)]
        self.rotation = RotationControl(config["cycle_time"], selectable)
        self._rotation = self.rotation.state
        self._initialise()

    def _initialise(self):
        """Initialise the display"""
        try:
            self.disp = ST7735(
                port=0,
                cs=1,
                dc=9,
                backlight=12,
                rotation=self.config["rotation"],
                spi_speed_hz=10000000
            )

            self.disp.begin()

            brightness = self.config["brightness"] if self.screens else 0
            self.disp.set_backlight(int(brightness * 255))

            self.img = Image.new('RGB', (WIDTH, HEIGHT), color=BLACK)
            self.draw = ImageDraw.Draw(self.img)

            self._load_fonts()
            if self.screens:
                self._show_startup()
            else:
                self.disp.display(self.img)

            logger.info("ST7735 display initialised with screens %s", ", ".join(self.screens) or "disabled")
            if len(self.screens) > 1:
                logger.debug("Rotating LCD every %ss", self.config["cycle_time"])

        except Exception as e:
            self._backlight_off_after_error()
            logger.error("Failed to initialise display: %s", e)
            raise

    def _backlight_off_after_error(self):
        """Keep a second hardware failure from masking the original error."""
        if self.disp is not None:
            try:
                self.disp.set_backlight(0)
            except Exception as exc:
                logger.warning("Could not switch off display backlight: %s", exc)

    def _load_fonts(self):
        """Use one fallback font if either DejaVu face is unavailable."""
        regular = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        sizes = {"tiny": 10, "small": 12, "medium": 16, "large": 24, "huge": 32}
        try:
            self.fonts = {
                name: ImageFont.truetype(bold if name == "huge" else regular, size)
                for name, size in sizes.items()
            }
        except OSError:
            logger.warning("Could not load TrueType fonts, using default")
            self.fonts = dict.fromkeys(sizes, ImageFont.load_default())

    def _show_startup(self):
        """Show startup screen"""
        self.clear()
        self.draw.text((10, 25), "Enviro+", font=self.fonts['large'], fill=GREEN)
        self.draw.text((10, 50), "Initialising...", font=self.fonts['small'], fill=WHITE)
        self.disp.display(self.img)

    def show_shutdown(self):
        """Show the pending power-off until normal cleanup switches off the LCD."""
        self.clear()
        self._centre("Shutting down…", WIDTH // 2, HEIGHT // 2, WHITE, "medium")
        self.disp.display(self.img)
        if not self.screens:
            self.disp.set_backlight(int(self.config["brightness"] * 255))

    def clear(self):
        """Clear the display"""
        self.draw.rectangle((0, 0, WIDTH, HEIGHT), BLACK)

    def start_refresh(self, now: float):
        """Anchor refresh to sampling startup. Rotation starts with the first frame."""
        self._next_refresh = now
        self._next_screen = None

    def poll_refresh(self, now: float, controls) -> bool:
        """Advance timers and return whether to draw a frame on this tick."""
        if not self.screens:
            return False
        state = self.rotation.state
        if self._next_screen is None or state != self._rotation:
            if self._next_screen is not None:
                self._next_refresh = now
            self._rotation = state
            self._next_screen = now + state.seconds
            if state.selected_screen is not None:
                self.current_screen = self.screens.index(state.selected_screen)
                self.hand_near = False

        if state.selected_screen is None:
            withdrawn = controls is not None and self.hand_withdrawn(controls.proximity)
            if withdrawn or (not self.hand_near and now >= self._next_screen):
                self.next_screen()
                self._next_screen = now + state.seconds
                self._next_refresh = now

        if now < self._next_refresh:
            return False
        # Keep the cadence after small delays, skipping missed frames.
        self._next_refresh += self.REFRESH_INTERVAL
        if self._next_refresh <= now:
            self._next_refresh = now + self.REFRESH_INTERVAL
        return True

    def _select_screen(self, data: "Readings"):
        """Keep a held screen selected even if its readings disappear."""
        for _ in self.screens:
            name = self.screens[self.current_screen]
            if self._is_screen_available(name, data):
                return name
            if self.hand_near or self._rotation.selected_screen is not None:
                break
            self.next_screen()
        return None

    def update(self, data: "Readings"):
        """Update display with current sensor data"""
        if not self.disp or not self.screens:
            return

        self.trends.update(data, time.monotonic())
        screen_name = self._select_screen(data)
        self.clear()
        if screen_name is None:
            if self._rotation.selected_screen is not None:
                self._title(SCREEN_NAMES[self._rotation.selected_screen])
            self.draw.text((10, 30), "No data", font=self.fonts["small"], fill=LIGHT_GREY)
        elif screen_name == "co2":
            self._render_co2(data)
        elif screen_name == "temp":
            self._render_temp(data)
        elif screen_name == "pm":
            self._render_pm(data)
        elif screen_name == "gas":
            self._render_gas(data)
        elif screen_name == "baro":
            self._render_baro(data)
        elif screen_name == "light":
            self._title("Light  /  lux")
            self._centre(_text(data["enviro"].lux, decimals=1), 72, 39, WHITE, "huge", 130)
            self._trend("lux", 147, 39, sparkline=True)
        elif screen_name == "summary":
            self._render_summary(data)

        self.disp.display(self.img)

    def _is_screen_available(self, screen_name: str, data: "Readings") -> bool:
        """Skip empty screens, retaining partial readings and zero values."""
        scd = data.get("scd41")
        pm = data.get("pms5003")
        env = data.get("enviro")
        if screen_name == "pm":
            return pm is not None and any(_valid(v) for v in (pm.pm1, pm.pm25, pm.pm10))
        if screen_name == "gas":
            return env is not None and any(_valid(v) for v in (env.oxidising, env.reducing, env.nh3))
        if screen_name == "co2":
            return scd is not None and _valid(scd.co2)
        if screen_name == "baro":
            return env is not None and _valid(env.pressure)
        if screen_name == "light":
            return env is not None and _valid(env.lux)
        if screen_name == "summary":
            return any(_valid(value) for value in self._summary_values(data))
        return screen_name == "temp" and any(_valid(value) for value in self._climate_values(data))

    def _climate_values(self, data):
        source = data.get(self.climate_source)
        env = data.get("enviro")
        return (source.temperature if source else None, source.humidity if source else None,
                env.pressure if env else None)

    def _summary_values(self, data):
        scd = data.get("scd41")
        pm = data.get("pms5003")
        env = data.get("enviro")
        return (*self._climate_values(data), env.lux if env else None,
                scd.co2 if scd else None, pm.pm25 if pm else None)

    def hand_withdrawn(self, proximity: int | None) -> bool:
        """Hold on approach and advance only on a confirmed withdrawal."""
        if proximity is None:
            if self.hand_near:
                logger.debug("Proximity unavailable, releasing screen hold")
                self.hand_near = False
        elif not self.hand_near and proximity > self.PROXIMITY_NEAR:
            logger.debug("Hand detected, holding screen")
            self.hand_near = True
        elif self.hand_near and proximity < self.PROXIMITY_FAR:
            logger.debug("Hand withdrawn, advancing screen")
            self.hand_near = False
            return True
        return False

    def next_screen(self):
        """Switch to the next configured screen."""
        if self.screens:
            self.current_screen = (self.current_screen + 1) % len(self.screens)

    def _title(self, title):
        """Use the same heading, hold indicator and position strip on each screen."""
        self.draw.rectangle((0, 0, WIDTH - 1, 17), PANEL)
        self.draw.text((5, 1), title, font=self.fonts["small"], fill=MINT)
        held = self.hand_near or self._rotation.selected_screen is not None
        font = self.fonts["tiny"]
        right = WIDTH - 5
        hold_width = int(self.draw.textlength("HOLD", font=font)) if held else 0
        if title == SCREEN_NAMES["summary"] and self.version:
            left = 10 + self.draw.textlength(title, font=self.fonts["small"])
            if held:
                left += hold_width + 6
            # Drop the development commit suffix if space is tight.
            for label in (self.version, self.version.split(" ", 1)[0]):
                x = right - int(self.draw.textlength(label, font=font))
                if x >= left:
                    self.draw.text((x, 1), label, font=font, fill=GREY)
                    right = x - 6
                    break
        if held:
            self.draw.text((right - hold_width, 1), "HOLD", font=font, fill=WHITE)
        count = len(self.screens)
        if 1 < count <= WIDTH // 3:
            for i in range(count):
                colour = MINT if i == self.current_screen else PANEL
                self.draw.line((i * WIDTH // count, 79, (i + 1) * WIDTH // count - 2, 79), colour, width=2)

    def _centre(self, text, x, y, colour, size, width=150):
        """Fit long readings within their column."""
        sizes = ("huge", "large", "medium", "small", "tiny")
        for name in sizes[sizes.index(size):]:
            font = self.fonts[name]
            if self.draw.textlength(text, font=font) <= width:
                break
        self.draw.text((x, y), text, font=font, fill=colour, anchor="mm")

    def _trend(self, key, x, y, *, sparkline=False):
        channel = self.trends.channels[key]
        arrow = channel.arrow()
        if arrow:
            self._centre(arrow, x, y, GREY, "medium")
        if sparkline:
            points = channel.points()
            if points:
                self.draw.line(points, GREY)

    def _render_co2(self, data: "Readings"):
        co2 = data["scd41"].co2
        label, colour = _co2_status(co2)
        self._title("CO₂  /  ppm")
        self._centre(str(co2), 80, 29, colour, "large")
        self._centre(label, 80, 50, colour, "medium")
        self._trend("co2", 147, 50, sparkline=True)

    def _rows(self, rows):
        """Reserve the right margin for arrows even before history is ready."""
        for index, (key, label, text) in enumerate(rows):
            y = 28 + index * 20
            self.draw.text((5, y), label, font=self.fonts["small"], fill=GREY, anchor="lm")
            size = "medium" if self.draw.textlength(text, font=self.fonts["medium"]) <= 74 else "small"
            self.draw.text((134, y), text, font=self.fonts[size], fill=WHITE, anchor="rm")
            self._trend(key, 147, y)

    def _render_temp(self, data: "Readings"):
        temperature, humidity, pressure = self._climate_values(data)
        self._title("Climate")
        self._rows((
            ("temperature", "Temp", _text(temperature, " °C", 1)),
            ("humidity", "Humidity", _text(humidity, " %", 1)),
            ("pressure", "Pressure", _text(pressure, " hPa", 1)),
        ))

    def _render_pm(self, data: "Readings"):
        pm = data["pms5003"]
        self._title("PM  /  μg/m³")
        if _valid(pm.acquired_at):
            age = max(0, int(time.monotonic() - pm.acquired_at))
            age_text = f"{age}s" if age < 180 else f"{age // 60}:{age % 60:02d}"
            self._centre("Live" if age < 3 else age_text, 99, 9, GREY, "tiny", 36)

        for x in (53, 106):
            self.draw.line((x, 23, x, 72), PANEL)
        columns = ((27, "PM1", "pm1", pm.pm1), (80, "PM2.5", "pm25", pm.pm25), (133, "PM10", "pm10", pm.pm10))
        size = "medium" if any(len(_text(value)) > 3 for _, _, _, value in columns) else "large"
        for x, label, key, value in columns:
            self._centre(label, x, 28, GREY, "small", 48)
            self._centre(_text(value), x, 48, _pm_colour(key, value), size, 48)
            self._trend(key, x, 68)

    def _render_gas(self, data: "Readings"):
        env = data["enviro"]
        self._title("Gas  /  kΩ")
        self._rows((
            ("oxidising", "Oxidising", _resistance(env.oxidising)),
            ("reducing", "Reducing", _resistance(env.reducing)),
            ("nh3", "NH₃", _resistance(env.nh3)),
        ))

    def _render_baro(self, data: "Readings"):
        """Keep pressure accessible in custom rotations without Climate."""
        self._title("Pressure  /  hPa")
        self._centre(_text(data["enviro"].pressure, decimals=1), 72, 47, WHITE, "huge", 130)
        self._trend("pressure", 147, 47)

    def _render_summary(self, data: "Readings"):
        """Keep six readings in fixed positions even when a sensor is offline."""
        temp, humidity, pressure, lux, co2, pm25 = self._summary_values(data)
        self._title(SCREEN_NAMES["summary"])
        self.draw.line((80, 23, 80, 72), PANEL)
        cells = (
            (_text(temp, " °C", 1), WHITE),
            (_text(humidity, " %", 1), WHITE),
            (_text(pressure, " hPa", 1), WHITE),
            (_text(lux, " lx", 1), WHITE),
            (_text(co2, " ppm"), _co2_status(co2)[1] if _valid(co2) else GREY),
            (_text(pm25, " μg/m³"), _pm_colour("pm25", pm25)),
        )
        for index, (text, colour) in enumerate(cells):
            row, column = divmod(index, 2)
            self._centre(text, 40 + 80 * column, 28 + 20 * row, colour, "small", 76)

    def close(self):
        """Clean shutdown"""
        if self.disp:
            try:
                self.clear()
                self.disp.display(self.img)
            except Exception:
                self._backlight_off_after_error()
                raise
            self.disp.set_backlight(0)
            logger.info("Display closed and backlight switched off.")
