#!/usr/bin/env python3
"""Render sensor readings on the Enviro+ LCD."""

import time
import logging
from math import isfinite
from typing import TYPE_CHECKING, Any
from PIL import Image, ImageDraw, ImageFont
from ST7735 import ST7735

if TYPE_CHECKING:
    from sensors import Readings


logger = logging.getLogger(__name__)

# Display dimensions
WIDTH = 160
HEIGHT = 80

BLACK = (0, 0, 0)
DARK_GREY = (100, 100, 100)
GREY = (150, 150, 150)
LIGHT_GREY = (200, 200, 200)
WHITE = (255, 255, 255)
GREEN = (0, 255, 0)
YELLOW = (255, 255, 0)
RED = (255, 0, 0)
ORANGE = (255, 150, 0)
AMBER = (255, 165, 0)
LIGHT_BLUE = (100, 200, 255)


def _valid(value):
    """Zero is a valid reading."""
    return value is not None and isfinite(value)


def _text(value, unit="", decimals=0):
    """Use a dash when a neighbour on the same screen is missing."""
    return f"{value:.{decimals}f}{unit}" if _valid(value) else "--"


def _co2_status(co2):
    """Keep the CO2 label and its colour together at each threshold."""
    if co2 < 800:
        return "GOOD", GREEN
    if co2 < 1000:
        return "MODERATE", YELLOW
    if co2 < 1500:
        return "POOR", AMBER
    return "UNHEALTHY", RED


def _pm_colour(pm25):
    if pm25 < 12:
        return GREEN
    if pm25 < 35:
        return YELLOW
    return RED


class DisplayManager:
    """Manages the Enviro+ ST7735 LCD display"""

    REFRESH_INTERVAL = 1.0
    PROXIMITY_NEAR = 1500
    PROXIMITY_FAR = 500

    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.disp = None
        self.img = None
        self.draw = None
        self.fonts = {}
        self.current_screen = 0
        self._next_screen = None
        self._next_refresh = 0.0
        self.hand_near = False
        self.screens = config["screens"]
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

            brightness = self.config["brightness"]
            self.disp.set_backlight(int(brightness * 255))

            self.img = Image.new('RGB', (WIDTH, HEIGHT), color=BLACK)
            self.draw = ImageDraw.Draw(self.img)

            self._load_fonts()
            self._show_startup()

            logger.info("ST7735 display initialised with screens %s", ", ".join(self.screens) or "disabled")
            if len(self.screens) > 1:
                logger.debug("Rotating LCD every %ss", self.config["cycle_time"])

        except Exception as e:
            logger.error("Failed to initialise display: %s", e)
            raise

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
        if self._next_screen is None:
            self._next_screen = now + self.config["cycle_time"]

        # No new sample leaves a hold intact. A failed sample releases it.
        withdrawn = controls is not None and self.hand_withdrawn(controls.proximity)
        if withdrawn or (not self.hand_near and now >= self._next_screen):
            self.next_screen()
            self._next_screen = now + self.config["cycle_time"]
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
            if self.hand_near:
                break
            self.next_screen()
        return None

    def update(self, data: "Readings"):
        """Update display with current sensor data"""
        if not self.disp or not self.screens:
            return

        screen_name = self._select_screen(data)
        self.clear()
        if screen_name is None:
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
        elif screen_name == "summary":
            self._render_summary(data)

        self.disp.display(self.img)

    @staticmethod
    def _is_screen_available(screen_name: str, data: "Readings") -> bool:
        """Skip screens with no usable readings."""
        scd = data.get("scd41")
        pm = data.get("pms5003")
        env = data.get("enviro")
        if screen_name == "co2":
            return scd is not None and _valid(scd.co2)
        if screen_name == "pm":
            return pm is not None and _valid(pm.pm25)
        if screen_name == "temp":
            return any(source and (_valid(source.temperature) or _valid(source.humidity))
                       for source in (scd, env))
        if screen_name == "gas":
            return env is not None and any(_valid(v) for v in (env.oxidising, env.reducing, env.nh3))
        if screen_name == "baro":
            return env is not None and (_valid(env.pressure) or _valid(env.lux))
        if screen_name == "summary":
            return ((scd is not None and any(_valid(v) for v in (scd.co2, scd.temperature, scd.humidity)))
                    or (pm is not None and _valid(pm.pm25)))
        return False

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

    def _title(self, title, size="small"):
        self.draw.text((5, 2), title, font=self.fonts[size], fill=LIGHT_GREY)

    def _render_co2(self, data: "Readings"):
        """Render main CO2 screen (large CO2 value)"""
        scd41 = data.get('scd41')
        co2 = scd41.co2
        label, colour = _co2_status(co2)

        self._title("CO2", "medium")

        # Large CO2 value
        self.draw.text((10, 20), str(co2), font=self.fonts['huge'], fill=colour)

        # Unit and status
        self.draw.text((110, 30), "ppm", font=self.fonts['small'], fill=LIGHT_GREY)
        self.draw.text((5, 58), label, font=self.fonts['small'], fill=colour)

        # Temperature and humidity (small)
        temp_text = f"{_text(scd41.temperature, '°C', 1)}  {_text(scd41.humidity, '%')}"
        self.draw.text((80, 58), temp_text, font=self.fonts['tiny'], fill=GREY)

    def _render_temp(self, data: "Readings"):
        """Keep either measurement visible when the other is missing."""
        self._title("Temperature & Humidity")

        y = 18
        for label, source in (("SCD41:", data.get("scd41")), ("Enviro:", data.get("enviro"))):
            if not source:
                continue
            self.draw.text((5, y), label, font=self.fonts['tiny'], fill=DARK_GREY)
            temp = _text(source.temperature, "°C", 1)
            humidity = _text(source.humidity, "%", 1)
            self.draw.text((10, y + 12), temp, font=self.fonts['medium'], fill=ORANGE)
            self.draw.text((90, y + 12), humidity, font=self.fonts['medium'], fill=LIGHT_BLUE)
            y += 30

    def _render_pm(self, data: "Readings"):
        """Render particulate matter screen"""
        pms = data.get('pms5003')
        self._title("Particulate Matter")

        # Show data age if available
        if _valid(pms.acquired_at):
            age_seconds = max(0, time.monotonic() - pms.acquired_at)
            if age_seconds < 3:
                age_text = "Live"
                age_colour = GREEN
            elif age_seconds < 180:
                age_text = f"{int(age_seconds)}s"
                age_colour = YELLOW
            else:
                minutes, seconds = divmod(int(age_seconds), 60)
                age_text = f"{minutes}:{seconds:02d}"
                age_colour = GREY

            self.draw.text((130, 2), age_text, font=self.fonts['tiny'], fill=age_colour)

        # PM2.5 - most important
        self.draw.text((5, 22), "PM2.5:", font=self.fonts['small'], fill=GREY)
        self.draw.text((10, 38), f"{pms.pm25:.0f}", font=self.fonts['large'], fill=_pm_colour(pms.pm25))
        self.draw.text((80, 44), "μg/m³", font=self.fonts['tiny'], fill=GREY)

        # PM1 and PM10 (smaller)
        y = 64
        if _valid(pms.pm1):
            self.draw.text((5, y), f"PM1: {pms.pm1:.0f}", font=self.fonts['tiny'], fill=DARK_GREY)
        if _valid(pms.pm10):
            self.draw.text((85, y), f"PM10: {pms.pm10:.0f}", font=self.fonts['tiny'], fill=DARK_GREY)

    def _render_gas(self, data: "Readings"):
        """Render gas sensor screen"""
        enviro = data.get('enviro')

        self._title("Gas Sensors")

        rows = (
            ("Oxidising", enviro.oxidising, ORANGE),
            ("Reducing", enviro.reducing, LIGHT_BLUE),
            ("NH3", enviro.nh3, GREEN),
        )
        for index, (label, value, colour) in enumerate(rows):
            text = f"{label}: {_text(value, ' Ω')}"
            self.draw.text((5, 22 + index * 18), text, font=self.fonts['small'], fill=colour)

    def _render_baro(self, data: "Readings"):
        """Render weather/pressure screen"""
        enviro = data.get('enviro')

        self._title("Weather")

        # Pressure (large)
        self.draw.text((10, 25), _text(enviro.pressure, decimals=1), font=self.fonts['large'], fill=WHITE)
        self.draw.text((110, 32), "hPa", font=self.fonts['small'], fill=GREY)

        if _valid(enviro.lux):
            self.draw.text((5, 58), f"Light: {enviro.lux:.1f} lux", font=self.fonts['tiny'], fill=YELLOW)

    def _render_summary(self, data: "Readings"):
        """Render all-in-one summary screen"""
        scd41 = data.get('scd41')
        pms = data.get('pms5003')

        self._title("Summary")

        y = 18

        if scd41 and _valid(scd41.co2):
            _, colour = _co2_status(scd41.co2)
            self.draw.text((5, y), f"CO2: {scd41.co2}ppm", font=self.fonts['small'], fill=colour)
            y += 14

        if scd41 and _valid(scd41.temperature):
            self.draw.text((5, y), f"Temp: {scd41.temperature:.1f}°C", font=self.fonts['tiny'], fill=ORANGE)
            y += 11

        if scd41 and _valid(scd41.humidity):
            self.draw.text((5, y), f"RH: {scd41.humidity:.1f}%", font=self.fonts['tiny'], fill=LIGHT_BLUE)
            y += 11

        if pms and _valid(pms.pm25):
            self.draw.text((5, y), f"PM2.5: {pms.pm25:.0f} μg/m³", font=self.fonts['tiny'], fill=_pm_colour(pms.pm25))

    def close(self):
        """Clean shutdown"""
        if self.disp:
            self.clear()
            self.disp.display(self.img)
            self.disp.set_backlight(0)
            logger.info("Display closed and backlight switched off.")


if __name__ == "__main__":
    print("Don't run this directly; use main.py.")
