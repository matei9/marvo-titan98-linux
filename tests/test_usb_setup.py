from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from usb_setup import RULE_FILE, RULE_NAME, install_command, rule_lines, setup_status


class UsbSetupTests(unittest.TestCase):
    def test_missing_installed_blocked_and_ready(self):
        with TemporaryDirectory() as location:
            folder = Path(location)
            rule = folder / RULE_NAME
            allowed = SimpleNamespace(writable=True)
            blocked = SimpleNamespace(writable=False)
            self.assertEqual(setup_status([], (folder,)), "missing")
            self.assertEqual(setup_status([allowed], (folder,)), "missing")
            rule.write_text("# empty rule\n")
            self.assertEqual(setup_status([allowed], (folder,)), "missing")
            rule.write_text(RULE_FILE.read_text())
            self.assertEqual(setup_status([], (folder,)), "installed")
            self.assertEqual(setup_status([allowed, blocked], (folder,)), "blocked")
            self.assertEqual(setup_status([allowed], (folder,)), "ready")

    def test_copied_command_installs_only_the_bundled_rules(self):
        command = install_command()
        subprocess.run(["sh", "-n", "-c", command], check=True)
        writer, tail = command.split(" | ", 1)
        result = subprocess.run(["sh", "-c", writer], check=True, capture_output=True, text=True)
        self.assertEqual(rule_lines(result.stdout), rule_lines(RULE_FILE.read_text()))
        self.assertEqual(shlex.split(tail)[:3], ["sudo", "tee", f"/etc/udev/rules.d/{RULE_NAME}"])
        self.assertTrue(tail.endswith("sudo udevadm control --reload-rules"))
