from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from protocol import CONFIG, battery_reading
from rgb_saver import EFFECT_BYTES, RGB_OFF, RgbSaver


class MockKeyboard:
    def __init__(self, mode="2.4 GHz wireless"):
        self.device = SimpleNamespace(mode=mode)
        self.config = bytearray(range(128))
        self.config[EFFECT_BYTES] = b"\x00\x0b"
        self.writes = 0

    def get(self, command):
        assert command == CONFIG
        return bytes(self.config)

    def put(self, command, data):
        assert command == CONFIG
        self.config = bytearray(data)
        self.writes += 1


class RgbSaverTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "lighting.json"
        self.saver = RgbSaver(self.path)
        self.keyboard = MockKeyboard()
        self.low = battery_reading(b"\x1e\x01")
        self.charging = battery_reading(b"\x4a\x10")

    def test_charging_reading_is_not_the_unplugged_percentage(self):
        self.assertEqual(self.low.percent, 30)
        self.assertFalse(self.low.charging)
        self.assertTrue(self.charging.charging)
        self.assertIsNone(self.charging.percent)
        self.assertEqual(self.charging.reported_percent, 74)
        self.assertIsNone(battery_reading(b"\x4a\x01", wired=True).percent)

    def test_cutoff_then_restart_and_restore_on_charging(self):
        original = self.keyboard.get(CONFIG)
        self.assertTrue(self.saver.sync(self.keyboard, self.low, 30))
        self.assertEqual(self.keyboard.config[EFFECT_BYTES], RGB_OFF)
        self.assertEqual(self.saver.previous(), (b"\x00\x0b", 30))
        self.keyboard.config[24] = 20  # An unrelated change survives restore.
        reopened = RgbSaver(self.path)
        self.assertTrue(reopened.sync(self.keyboard, None, 30))
        self.assertTrue(reopened.sync(self.keyboard, battery_reading(b"\x23\x01"), 30))
        self.assertEqual(self.keyboard.writes, 1)
        self.assertFalse(reopened.sync(self.keyboard, self.charging, 30))
        self.assertEqual(self.keyboard.config[EFFECT_BYTES], original[EFFECT_BYTES])
        self.assertEqual(self.keyboard.config[24], 20)
        self.assertFalse(self.path.exists())

    def test_disabled_or_powered_does_not_turn_rgb_off(self):
        for reading, limit in ((None, 40), (self.low, None), (self.charging, 95),
                               (battery_reading(b"\x2b\x01"), 40)):
            self.assertFalse(self.saver.sync(self.keyboard, reading, limit))
        self.assertEqual(self.keyboard.writes, 0)

    def test_quit_restores_but_never_overwrites_a_new_effect(self):
        self.saver.sync(self.keyboard, self.low, 40)
        self.assertFalse(self.saver.sync(self.keyboard, None, None, quitting=True))
        self.assertEqual(self.keyboard.config[EFFECT_BYTES], b"\x00\x0b")
        self.saver.sync(self.keyboard, self.low, 40)
        self.keyboard.config[EFFECT_BYTES] = b"\x00\x0f"
        self.saver.sync(self.keyboard, self.charging, 40)
        self.assertEqual(self.keyboard.config[EFFECT_BYTES], b"\x00\x0f")

    def test_manual_off_is_not_turned_on_by_restore(self):
        self.keyboard.config[EFFECT_BYTES] = RGB_OFF
        self.assertTrue(self.saver.sync(self.keyboard, self.low, 40))
        self.assertFalse(self.path.exists())
        self.assertFalse(self.saver.sync(self.keyboard, self.charging, 40))
        self.assertEqual(self.keyboard.writes, 0)
