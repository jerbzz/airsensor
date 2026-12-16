#!/usr/bin/env python3
"""
Display Manager - Handles the Enviro+ ST7735 LCD display
Clean, modular screen management
"""

import time
import logging
from math import isfinite
from typing import Any
from PIL import Image, ImageDraw, ImageFont
from ST7735 import ST7735


logger = logging.getLogger(__name__)

# Display dimensions
WIDTH = 160
HEIGHT = 80


def _valid(value):
    """Zero is a valid reading."""
    return value is not None and isfinite(value)


def _text(value, unit="", decimals=0):
    """Use a dash when a neighbour on the same screen is missing."""
    return f"{value:.{decimals}f}{unit}" if _valid(value) else "--"


class DisplayManager:
    """Manages the Enviro+ ST7735 LCD display"""

    PROXIMITY_NEAR = 1500
    PROXIMITY_FAR = 500

    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.disp = None
        self.img = None
        self.draw = None
        self.fonts = {}
        self.current_screen = 0
        self.hand_near = False
        self.screens = config.get('screens') or []
        self._initialise()

    def _initialise(self):
        """Initialise the display"""
        try:

            logger.info("Initialising ST7735 display...")

            self.disp = ST7735(
                port=0,
                cs=1,
                dc=9,
                backlight=12,
                rotation=self.config.get('rotation', 0),
                spi_speed_hz=10000000
            )

            self.disp.begin()

            # Set brightness
            brightness = self.config.get('brightness', 1.0)
            self.disp.set_backlight(int(brightness * 255))

            # Create image buffer
            self.img = Image.new('RGB', (WIDTH, HEIGHT), color=(0, 0, 0))
            self.draw = ImageDraw.Draw(self.img)

            # Load fonts
            self._load_fonts()

            # Show startup screen
            self._show_startup()

            logger.info("Display initialised")

        except Exception as e:
            logger.error("Failed to initialise display: %s", e)
            raise

    def _load_fonts(self):
        """Load fonts for display"""
        try:
            # Try to load nice fonts
            self.fonts = {
                'tiny': ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 10),
                'small': ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 12),
                'medium': ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16),
                'large': ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 24),
                'huge': ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 32)
            }
        except FileNotFoundError:
            # Fallback to default font
            logger.warning("Could not load TrueType fonts, using default")
            self.fonts = {
                'tiny': ImageFont.load_default(),
                'small': ImageFont.load_default(),
                'medium': ImageFont.load_default(),
                'large': ImageFont.load_default(),
                'huge': ImageFont.load_default()
            }

    def _show_startup(self):
        """Show startup screen"""
        self.draw.rectangle((0, 0, WIDTH, HEIGHT), (0, 0, 0))
        self.draw.text((10, 25), "Enviro+", font=self.fonts['large'], fill=(0, 255, 0))
        self.draw.text((10, 50), "Initialising...", font=self.fonts['small'], fill=(255, 255, 255))
        self.disp.display(self.img)

    def clear(self):
        """Clear the display"""
        self.draw.rectangle((0, 0, WIDTH, HEIGHT), (0, 0, 0))

    def _select_screen(self, data):
        """Keep a held screen selected even if its readings disappear."""
        for _ in self.screens:
            name = self.screens[self.current_screen]
            if self._is_screen_available(name, data):
                return name
            if self.hand_near:
                break
            self.next_screen()
        return None

    def update(self, data: dict[str, Any]):
        """Update display with current sensor data"""
        if not self.disp or not self.screens:
            return

        screen_name = self._select_screen(data)
        if screen_name is None:
            self.clear()
            self.draw.text((10, 30), "No data", font=self.fonts["small"], fill=(200, 200, 200))
            self.disp.display(self.img)
            return

        # Render the screen
        if screen_name == 'co2':
            self._render_co2(data)
        elif screen_name == 'temp':
            self._render_temp(data)
        elif screen_name == 'pm':
            self._render_pm(data)
        elif screen_name == 'gas':
            self._render_gas(data)
        elif screen_name == 'baro':
            self._render_baro(data)
        elif screen_name == 'summary':
            self._render_summary(data)

        # Display
        self.disp.display(self.img)

    @staticmethod
    def _is_screen_available(screen_name: str, data: dict[str, Any]) -> bool:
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
            self.hand_near = False  # Resume automatic rotation after a sensor fault.
        elif proximity > self.PROXIMITY_NEAR:
            self.hand_near = True
        elif self.hand_near and proximity < self.PROXIMITY_FAR:
            self.hand_near = False
            return True
        return False

    def next_screen(self):
        """Switch to the next configured screen."""
        if self.screens:
            self.current_screen = (self.current_screen + 1) % len(self.screens)

    def _get_co2_color(self, co2: int) -> tuple:
        """Get color based on CO2 level"""
        if co2 < 800:
            return (0, 255, 0)  # Green - Good
        if co2 < 1000:
            return (255, 255, 0)  # Yellow - Moderate
        if co2 < 1500:
            return (255, 165, 0)  # Orange - Poor

        return (255, 0, 0)  # Red - Unhealthy

    def _get_co2_label(self, co2: int) -> str:
        """Get label based on CO2 level"""
        if co2 < 800:
            return "GOOD"
        if co2 < 1000:
            return "MODERATE"
        if co2 < 1500:
            return "POOR"

        return "UNHEALTHY"

    def _render_co2(self, data: dict[str, Any]):
        """Render main CO2 screen (large CO2 value)"""
        self.clear()

        scd41 = data.get('scd41')
        co2 = scd41.co2
        color = self._get_co2_color(co2)
        label = self._get_co2_label(co2)

        # Title
        self.draw.text((5, 2), "CO2", font=self.fonts['medium'], fill=(200, 200, 200))

        # Large CO2 value
        self.draw.text((10, 20), str(co2), font=self.fonts['huge'], fill=color)

        # Unit and status
        self.draw.text((110, 30), "ppm", font=self.fonts['small'], fill=(200, 200, 200))
        self.draw.text((5, 58), label, font=self.fonts['small'], fill=color)

        # Temperature and humidity (small)
        temp_text = f"{_text(scd41.temperature, '°C', 1)}  {_text(scd41.humidity, '%')}"
        self.draw.text((80, 58), temp_text, font=self.fonts['tiny'], fill=(150, 150, 150))

    def _render_temp(self, data: dict[str, Any]):
        """Keep either measurement visible when the other is missing."""
        self.clear()
        self.draw.text((5, 2), "Temperature & Humidity", font=self.fonts['small'], fill=(200, 200, 200))

        y = 18
        for label, source in (("SCD41:", data.get("scd41")), ("Enviro:", data.get("enviro"))):
            if not source or not (_valid(source.temperature) or _valid(source.humidity)):
                continue
            self.draw.text((5, y), label, font=self.fonts['tiny'], fill=(100, 100, 100))
            temp = _text(source.temperature, "°C", 1)
            humidity = _text(source.humidity, "%", 1)
            self.draw.text((10, y + 12), temp, font=self.fonts['medium'], fill=(255, 150, 0))
            self.draw.text((90, y + 12), humidity, font=self.fonts['medium'], fill=(100, 200, 255))
            y += 30

    def _render_pm(self, data: dict[str, Any]):
        """Render particulate matter screen"""
        self.clear()

        pms = data.get('pms5003')
        # Title
        self.draw.text((5, 2), "Particulate Matter", font=self.fonts['small'], fill=(200, 200, 200))

        # Show data age if available
        if _valid(pms.pm_timestamp):
            age_seconds = max(0, time.time() - pms.pm_timestamp)
            # Rotation can redraw an earlier sample before the next sensor poll.
            if not pms.cached and age_seconds < 1:
                age_text = "Live"
                age_color = (0, 255, 0)
            elif age_seconds < 180:
                age_text = f"{int(age_seconds)}s"
                age_color = (255, 255, 0)
            else:
                minutes, seconds = divmod(int(age_seconds), 60)
                age_text = f"{minutes}:{seconds:02d}"
                age_color = (150, 150, 150)

            self.draw.text((130, 2), age_text, font=self.fonts['tiny'], fill=age_color)

        # PM2.5 - most important
        pm25_color = (0, 255, 0) if pms.pm25 < 12 else (255, 255, 0) if pms.pm25 < 35 else (255, 0, 0)
        self.draw.text((5, 22), "PM2.5:", font=self.fonts['small'], fill=(150, 150, 150))
        self.draw.text((10, 38), f"{pms.pm25:.0f}", font=self.fonts['large'], fill=pm25_color)
        self.draw.text((80, 44), "μg/m³", font=self.fonts['tiny'], fill=(150, 150, 150))

        # PM1 and PM10 (smaller)
        y = 64
        if _valid(pms.pm1):
            self.draw.text((5, y), f"PM1: {pms.pm1:.0f}", font=self.fonts['tiny'], fill=(100, 100, 100))
        if _valid(pms.pm10):
            self.draw.text((85, y), f"PM10: {pms.pm10:.0f}", font=self.fonts['tiny'], fill=(100, 100, 100))

    def _render_gas(self, data: dict[str, Any]):
        """Render gas sensor screen"""
        self.clear()

        enviro = data.get('enviro')

        # Title
        self.draw.text((5, 2), "Gas Sensors", font=self.fonts['small'], fill=(200, 200, 200))

        rows = (
            ("Oxidising", enviro.oxidising, (255, 150, 0)),
            ("Reducing", enviro.reducing, (100, 200, 255)),
            ("NH3", enviro.nh3, (150, 255, 150)),
        )
        for index, (label, value, colour) in enumerate(rows):
            text = f"{label}: {_text(value, ' Ω')}"
            self.draw.text((5, 22 + index * 18), text, font=self.fonts['small'], fill=colour)

    def _render_baro(self, data: dict[str, Any]):
        """Render weather/pressure screen"""
        self.clear()

        enviro = data.get('enviro')

        # Title
        self.draw.text((5, 2), "Weather", font=self.fonts['small'], fill=(200, 200, 200))

        # Pressure (large)
        self.draw.text((10, 25), _text(enviro.pressure, decimals=1), font=self.fonts['large'], fill=(255, 255, 255))
        self.draw.text((110, 32), "hPa", font=self.fonts['small'], fill=(150, 150, 150))

        # Light level
        if _valid(enviro.lux):
            self.draw.text((5, 58), f"Light: {enviro.lux:.1f} lux", font=self.fonts['tiny'], fill=(200, 200, 100))

    def _render_summary(self, data: dict[str, Any]):
        """Render all-in-one summary screen"""
        self.clear()

        scd41 = data.get('scd41')
        pms = data.get('pms5003')

        # Title
        self.draw.text((5, 2), "Summary", font=self.fonts['small'], fill=(200, 200, 200))

        y = 18

        # CO2
        if scd41 and _valid(scd41.co2):
            color = self._get_co2_color(scd41.co2)
            self.draw.text((5, y), f"CO2: {scd41.co2}ppm", font=self.fonts['small'], fill=color)
            y += 14

        # Temperature
        if scd41 and _valid(scd41.temperature):
            self.draw.text((5, y), f"Temp: {scd41.temperature:.1f}°C", font=self.fonts['tiny'], fill=(255, 150, 0))
            y += 11

        # Humidity
        if scd41 and _valid(scd41.humidity):
            self.draw.text((5, y), f"RH: {scd41.humidity:.1f}%", font=self.fonts['tiny'], fill=(100, 200, 255))
            y += 11

        # PM2.5
        if pms and _valid(pms.pm25):
            pm_color = (0, 255, 0) if pms.pm25 < 12 else (255, 255, 0) if pms.pm25 < 35 else (255, 0, 0)
            self.draw.text((5, y), f"PM2.5: {pms.pm25:.0f} μg/m³", font=self.fonts['tiny'], fill=pm_color)

    def close(self):
        """Clean shutdown"""
        if self.disp:
            self.clear()
            self.disp.display(self.img)
            self.disp.set_backlight(0)
            logger.info("Display closed and backlight switched off.")


if __name__ == "__main__":
    print("Don't run this directly; use main.py.")
