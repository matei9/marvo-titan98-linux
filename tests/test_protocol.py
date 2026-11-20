import json
from pathlib import Path
import unittest

from main import validate_profile
from model import (BY_CODE, KEYS, KEY_NAMES, LIGHTING_KEY_IDS, RAINBOW_WAVE, RAINBOW_WINDMILL, VOLUME_KNOB,
                   describe_key, rainbow_wave_hue, rainbow_windmill_hue)
from music import key_levels
from protocol import (custom_color, frame, music_frames, paint_keys,
                      palette_write, parse_battery, update_lighting, wired_descriptor)


class ProtocolTests(unittest.TestCase):
    def test_receiver_checksums(self):
        self.assertEqual(frame(0x44).hex(), "1344010000000000000000000000000000000058")
        self.assertEqual(frame(0x04, b"\x5a\xa5", 9, 10).hex(),
                         "13040a09025aa50000000000000000000000002b")
        with self.assertRaises(ValueError):
            frame(4, b"\0"*15)

    def test_wired_descriptor(self):
        self.assertTrue(wired_descriptor(bytes.fromhex("0600ff0901a10185067508960702b102c0")))
        self.assertFalse(wired_descriptor(bytes.fromhex("0600ff0901a101850575089505b102c0")))
        self.assertFalse(wired_descriptor(bytes.fromhex("05010906a101750195088102c0")))

    def test_rgb_block_preserves_other_settings(self):
        original = bytes(range(128))
        result = update_lighting(original, 11, 4, 1, True)
        self.assertEqual(result[9:11], bytes((0, 11)))
        self.assertEqual(result[58+20:60+20], bytes((4, 0x17)))
        self.assertEqual(result[22:26], original[22:26])
        self.assertEqual(update_lighting(original, 21, 0, 0, False)[9:11], bytes((1, 21)))
        self.assertIn(0, BY_CODE)

    def test_per_key_planes(self):
        self.assertEqual(len({i for _, i, *_ in KEYS}), len(KEYS))
        table = paint_keys(bytes(378), {0: (30, 40, 50), 113: (1, 2, 3)})
        self.assertEqual(table[113], 1)
        self.assertEqual(table[113+126], 2)
        self.assertEqual(table[113+252], 3)
        self.assertEqual(custom_color(table, 0), (30, 40, 50))
        self.assertEqual(custom_color(table, 1), (0, 0, 0))

    def test_volume_knob_is_mappable_but_not_an_rgb_target(self):
        self.assertEqual(KEY_NAMES[VOLUME_KNOB], "Mute")
        self.assertNotIn(VOLUME_KNOB, LIGHTING_KEY_IDS)
        self.assertEqual(set(KEY_NAMES) - LIGHTING_KEY_IDS, {VOLUME_KNOB})
        original = bytes([44])*378
        self.assertEqual(paint_keys(original, {VOLUME_KNOB: (1, 2, 3)}), original)
        groups = key_levels(3, [1., 1., 1., 1.], (255, 0, 0), 1)
        self.assertTrue(groups)
        self.assertNotIn(VOLUME_KNOB, {index for _, indexes in groups for index in indexes})

    def test_palette_trailer(self):
        p = bytes(490)
        data = palette_write(p)
        self.assertEqual(len(data), 512)
        self.assertEqual(data[506:508], b"\x5a\xa5")

    def test_rainbow_wave_is_the_onboard_neon_stream(self):
        self.assertEqual(RAINBOW_WAVE, 11)
        self.assertIn("Neon Stream", BY_CODE[RAINBOW_WAVE].label)
        self.assertEqual(rainbow_wave_hue(0.125, 1, 2), rainbow_wave_hue(0.625, 1, 2))
        self.assertNotEqual(rainbow_wave_hue(0.125, 1, 2), rainbow_wave_hue(0.25, 1, 2))
        self.assertNotEqual(rainbow_wave_hue(0.125, 1, 2), rainbow_wave_hue(0.125, 2, 2))

    def test_second_spectrum_is_a_distinct_onboard_effect(self):
        self.assertEqual(RAINBOW_WINDMILL, 15)
        preset = BY_CODE[RAINBOW_WINDMILL]
        self.assertIn("Rotating Windmill", preset.label)
        self.assertFalse(preset.color)
        self.assertEqual(update_lighting(bytes(128), preset.code, 4, 4, True)[10], 15)
        self.assertNotEqual(rainbow_windmill_hue(5, 2, 1, 2), rainbow_windmill_hue(5, 2, 2, 2))

    def test_power(self):
        self.assertEqual(parse_battery(b"\x63\x10"), 99)
        self.assertEqual(parse_battery(b"\x00\x10"), 0)
        self.assertIsNone(parse_battery(b"\0\0"))
        self.assertIsNone(parse_battery(b"\x65\x10"))

    def test_music_frames(self):
        self.assertEqual(music_frames([])[0].hex(), "13880100230000000000000000000000000000bf")
        colors = key_levels(8, [0.6, 0.7, 0.5, 0.8], (200, 180, 142), 1)
        frames = music_frames(colors)
        self.assertTrue(colors)
        self.assertTrue(all(len(p)==20 and p[1]==0x88 and p[2]==len(frames) for p in frames))
        self.assertTrue(all(sum(p[:-1]) & 255 == p[-1] for p in frames))
        self.assertFalse(key_levels(0, [0,0,0,0], None, 1))

    def test_profiles(self):
        p = {"format": "marvo-kg986w-v1", "effect": 11, "brightness": 4, "speed": 4,
             "sleep": 4, "debounce": 1, "tap": 0, "colorful": True, "color": "ffffff",
             "per_key": "00"*378, "keys": "00"*504, "layers": {"2": "00"*504}}
        self.assertEqual(p, validate_profile(p))
        for bad in ({**p, "brightness": True}, {**p, "sleep": 200},
                    {**p, "keys": " " * 1008}, {**p, "layers": {"0": "00"*504}}):
            with self.assertRaises(ValueError):
                validate_profile(bad)

    def test_key_display(self):
        self.assertEqual(describe_key(b"\0\x01\0\x04"), "Left Ctrl + A")
        self.assertEqual(describe_key(b"\x02\0\0\xe2"), "Mute")

    def test_photo_hit_targets(self):
        path = Path(__file__).resolve().parents[1] / "assets/key-positions.json"
        positions = json.loads(path.read_text())
        self.assertEqual(set(positions), {str(i) for _, i, *_ in KEYS})
        for left, top, right, bottom in positions.values():
            self.assertTrue(0 <= left < right <= 659 and 0 <= top < bottom <= 233)


if __name__ == "__main__":
    unittest.main()
