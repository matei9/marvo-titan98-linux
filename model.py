"""KG986W v2 matrix, effect IDs and settings."""
from dataclasses import dataclass
from math import atan2, tau

RAINBOW_WAVE = 11  # Marvo's Neon Stream preset, confirmed via the keyboard shortcut.
RAINBOW_WINDMILL = 15  # The other spectrum is a distinct onboard preset.
VOLUME_KNOB = 114  # Push-to-mute control, with no addressable LED.


@dataclass(frozen=True)
class Effect:
    code: int
    slot: int
    label: str
    speed: bool = True
    color: bool = True


EFFECTS = (
    Effect(1, 0, "Solid", False), Effect(2, 1, "Breathing"),
    Effect(3, 2, "Rainbow", color=False), Effect(4, 3, "Flash Away"),
    Effect(5, 4, "Raindrops"), Effect(7, 6, "Shining Ripples"),
    Effect(8, 7, "Twinkling Stars"), Effect(10, 9, "Retro Snake"),
    Effect(RAINBOW_WAVE, 10, "Rainbow Wave (Neon Stream)"), Effect(12, 11, "Reaction"),
    Effect(13, 12, "Sine Wave"),
    Effect(RAINBOW_WINDMILL, 14, "Rainbow (Rotating Windmill)", color=False),
    Effect(16, 15, "Colorful Waterfall", color=False),
    Effect(17, 16, "Blossoming", color=False),
    Effect(21, 18, "Per-key RGB", False, False),
    Effect(0, -1, "Off", False, False),
)
BY_CODE = {effect.code: effect for effect in EFFECTS}
SLEEP = {0: "Never", 1: "30 seconds", 2: "1 minute", 3: "90 seconds",
         4: "2 minutes", 6: "3 minutes", 8: "4 minutes", 10: "5 minutes",
         20: "10 minutes", 30: "15 minutes", 40: "20 minutes"}

def rainbow_wave_hue(position, elapsed, speed):
    """Preview two full spectra moving across a normalized keyboard width."""
    return int((2 * position - elapsed * (0.12 + 0.10 * speed)) % 1 * 360)


def rainbow_windmill_hue(x, y, elapsed, speed):
    """Approximate the rotating spectrum for the preview, not the firmware."""
    return int((2 * atan2(y - 3.2, x - 10.25) / tau - elapsed * (0.12 + 0.10 * speed)) % 1 * 360)


# (label, matrix, x, y, width, height) in key units.
KEYS = []


def row(y, keys, x=0):
    for key in keys.split():
        parts = key.split(":")
        name, index = parts[:2]
        w, h = (float(parts[2]) if len(parts) > 2 else 1,
                float(parts[3]) if len(parts) > 3 else 1)
        if name != "_":
            KEYS.append((name, int(index), x, y, w, h))
        x += w


row(0, "Esc:0 _::1 F1:12 F2:18 F3:24 F4:30 _::.5 F5:36 F6:42 F7:48 F8:54 _::.5 F9:60 F10:66 F11:72 F12:78")
row(0, "Del:90", 15.25)
row(0, "Ins:96 PrtSc:102 Pause:108 Mute:114", 16.5)
row(1.35, "`:1 1:7 2:13 3:19 4:25 5:31 6:37 7:43 8:49 9:55 0:61 -:67 =:73 Backspace:79:2")
row(2.35, "Tab:2:1.5 Q:8 W:14 E:20 R:26 T:32 Y:38 U:44 I:50 O:56 P:62 [:68 ]:74 \\:80:1.5")
row(3.35, "Caps:3:1.75 A:9 S:15 D:21 F:27 G:33 H:39 J:45 K:51 L:57 ;:63 ':69 Enter:81:2.25")
row(4.35, "Shift:4:2.25 Z:10 X:16 C:22 V:28 B:34 N:40 M:46 ,:52 .:58 /:64 Shift:82:1.75")
row(5.35, "Ctrl:5:1.25 Super:11:1.25 Alt:17:1.25 Space:35:6.25 Alt:53 Fn:59 Ctrl:65")
for y, label, idx in [(1.35, "Home", 91), (2.35, "PgUp", 92), (3.35, "PgDn", 93)]:
    row(y, f"{label}:{idx}", 15.25)
row(4.6, "↑:88", 14.25)
row(5.6, "←:83 ↓:89 →:95", 13.25)
row(1.35, "Num:97 ÷:103 ×:109 −:115", 16.5)
row(2.35, "7:98 8:104 9:110 +:116:1:2", 16.5)
row(3.35, "4:99 5:105 6:111", 16.5)
row(4.35, "1:100 2:106 3:112 ↵:118:1:2", 16.5)
row(5.35, "0:101:2 .:113", 16.5)

KEY_NAMES = {entry[1]: entry[0] for entry in KEYS}
LIGHTING_KEYS = tuple(entry for entry in KEYS if entry[1] != VOLUME_KNOB)
LIGHTING_KEY_IDS = frozenset(entry[1] for entry in LIGHTING_KEYS)
HID_KEYS = {4+i: chr(65+i) for i in range(26)}
HID_KEYS.update({30+i: str((i+1) % 10) for i in range(10)})
HID_KEYS.update(dict(enumerate(
    ("Enter", "Esc", "Backspace", "Tab", "Space", "-", "=", "[", "]", "\\",
     "Non-US #", ";", "'", "`", ",", ".", "/", "Caps Lock"), 40)))
HID_KEYS.update({58+i: f"F{i+1}" for i in range(12)})
HID_KEYS.update(dict(enumerate(
    ("Print Screen", "Scroll Lock", "Pause", "Insert", "Home", "Page Up",
     "Delete", "End", "Page Down", "Right", "Left", "Down", "Up", "Num Lock",
     "Num /", "Num *", "Num -", "Num +", "Num Enter", "Num 1", "Num 2",
     "Num 3", "Num 4", "Num 5", "Num 6", "Num 7", "Num 8", "Num 9",
     "Num 0", "Num .", "Non-US \\", "Menu"), 70)))
MODIFIERS = ("Left Ctrl", "Left Shift", "Left Alt", "Left Super",
             "Right Ctrl", "Right Shift", "Right Alt", "Right Super")
MEDIA = {0xB5: "Next Track", 0xB6: "Previous Track", 0xB7: "Stop",
         0xCD: "Play / Pause", 0xE2: "Mute", 0xE9: "Volume Up",
         0xEA: "Volume Down", 0x183: "Media Player", 0x18A: "Mail",
         0x192: "Calculator", 0x223: "Browser Home", 0x224: "Browser Back",
         0x225: "Browser Forward"}


def describe_key(data):
    if data == b"\0" * 4:
        return "Unassigned"
    if data[0] == 0 and data[2] == 0:
        names = [name for i, name in enumerate(MODIFIERS) if data[1] & (1 << i)]
        if data[3]:
            names.append(HID_KEYS.get(data[3], f"HID {data[3]:02X}"))
        return " + ".join(names)
    if data[0] == 2:
        code = int.from_bytes(data[2:], "big")
        return MEDIA.get(code, f"Media 0x{code:04x}")
    if data[0] == 13:
        return "Fn"
    return f"Device action ({data.hex(' ')})"
