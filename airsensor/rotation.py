"""Share rotation settings between the MQTT callback and the LCD loop."""

from dataclasses import dataclass
from re import fullmatch
from threading import Lock


@dataclass(frozen=True)
class Rotation:
    """An immutable snapshot for one display tick."""

    automatic: bool
    seconds: float


class RotationControl:
    """Keep runtime changes separate from the installed YAML."""

    def __init__(self, seconds: float):
        self._lock = Lock()
        self._state = Rotation(True, seconds)

    @property
    def state(self):
        """Read both options together, even as the network thread changes them."""
        with self._lock:
            return self._state

    def command(self, key: str, payload: bytes) -> bool:
        """Accept Home Assistant's whole seconds, including decimal forms like 5.0."""
        with self._lock:
            if key == "rotation" and payload in (b"ON", b"OFF"):
                self._state = Rotation(payload == b"ON", self._state.seconds)
            elif key == "interval" and fullmatch(rb"[1-9][0-9]{0,3}(?:\.0{1,6})?", payload):
                seconds = int(payload.split(b".")[0])
                if seconds > 3600:
                    return False
                self._state = Rotation(self._state.automatic, seconds)
            else:
                return False
            return True
