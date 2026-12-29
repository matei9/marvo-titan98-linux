"""Host-side RGB cutoff; it does not alter the firmware's battery policy."""
import json
from tempfile import NamedTemporaryFile
from pathlib import Path

from protocol import CONFIG

CUTOFF_MIN = 5
CUTOFF_MAX = 95
DEFAULT_CUTOFF = 20
EFFECT_BYTES = slice(9, 11)
RGB_OFF = b"\x00\x00"


def valid_cutoff(value):
    return type(value) is int and CUTOFF_MIN <= value <= CUTOFF_MAX


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(data, stream)
            stream.flush()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


class RgbSaver:
    def __init__(self, resume_path):
        self.path = resume_path

    def previous(self):
        try:
            payload = json.loads(self.path.read_text())
            effect = bytes.fromhex(payload["effect"])
            cutoff = payload["cutoff"]
            if len(effect) == 2 and effect != RGB_OFF and valid_cutoff(cutoff):
                return effect, cutoff
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return None

    def sync(self, keyboard, reading, cutoff, *, quitting=False, music_active=False):
        """Return true for an active cutoff. Only change the two effect bytes."""
        previous = self.previous()
        percent = reading.percent if reading is not None else None
        powered = keyboard.device.mode == "Wired USB" or (reading is not None and reading.powered)
        if previous is not None:
            effect, saved_cutoff = previous
            lower_limit = valid_cutoff(cutoff) and cutoff < saved_cutoff and percent is not None and percent > cutoff
            restoring = quitting or powered or not valid_cutoff(cutoff) or lower_limit
            if not restoring and percent is None:
                return True
            config = bytearray(keyboard.get(CONFIG))
            active = bytes(config[EFFECT_BYTES])
            if restoring:
                if active == RGB_OFF:
                    config[EFFECT_BYTES] = effect
                    keyboard.put(CONFIG, config)
                self.path.unlink(missing_ok=True)
                return False
            if active != RGB_OFF:
                # If a hardware shortcut changes the effect, remember that choice.
                atomic_json(self.path, {"effect": active.hex(), "cutoff": saved_cutoff})
                config[EFFECT_BYTES] = RGB_OFF
                keyboard.put(CONFIG, config)
            return True

        if not quitting and not powered and valid_cutoff(cutoff) and percent is not None and percent <= cutoff:
            config = bytearray(keyboard.get(CONFIG))
            active = bytes(config[EFFECT_BYTES])
            if active == RGB_OFF:
                if music_active:
                    keyboard.put(CONFIG, config)  # Re-selecting Off exits live music mode.
                # Don't save a restore point for a keyboard that was already off.
                return True
            atomic_json(self.path, {"effect": active.hex(), "cutoff": cutoff})
            config[EFFECT_BYTES] = RGB_OFF
            keyboard.put(CONFIG, config)
            return True
        return False
