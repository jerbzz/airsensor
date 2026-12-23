"""Share rotation settings between the MQTT callback and the LCD loop."""

from dataclasses import dataclass, replace
from re import fullmatch
from threading import Lock

# Home Assistant commands use whole seconds. YAML accepts any positive interval.
MIN_INTERVAL = 1
MAX_INTERVAL = 3600

SCREEN_NAMES = {
    "co2": "CO₂", "temp": "Climate", "pm": "Particulates", "gas": "Gas",
    "baro": "Pressure", "light": "Light", "summary": "Summary",
}


@dataclass(frozen=True)
class Rotation:
    """An immutable snapshot for one display tick."""

    seconds: float
    selected_screen: str | None = None

    @property
    def selection(self):
        """Describe the selected mode, independent of the current automatic frame."""
        if self.selected_screen is not None:
            return SCREEN_NAMES[self.selected_screen]
        return "Automatic"


class RotationControl:
    """Keep runtime changes separate from the installed YAML."""

    def __init__(self, seconds: float, screens):
        self._lock = Lock()
        self._state = Rotation(seconds)
        self._screens = {SCREEN_NAMES[key]: key for key in screens}
        self.options = ["Automatic", *self._screens]

    @property
    def state(self):
        """Read the options together, even as the network thread changes them."""
        with self._lock:
            return self._state

    def command(self, key: str, payload: bytes) -> bool:
        """Change the selected screen and automatic rotation atomically."""
        with self._lock:
            if key == "screen":
                selection = payload.decode("utf-8", errors="replace")
                if selection not in self.options:
                    return False
                self._state = replace(self._state, selected_screen=self._screens.get(selection))
            elif key == "interval" and fullmatch(rb"[1-9][0-9]{0,3}(?:\.0{1,6})?", payload):
                seconds = int(payload.split(b".")[0])
                if not MIN_INTERVAL <= seconds <= MAX_INTERVAL:
                    return False
                self._state = replace(self._state, seconds=seconds)
            else:
                return False
            return True
