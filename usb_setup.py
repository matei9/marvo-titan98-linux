"""Check for persistent USB permissions and generate the one-time setup command."""
from pathlib import Path
from shlex import quote
from shutil import which

RULE_NAME = "70-marvo-kg986w.rules"
RULE_FILE = Path(__file__).resolve().with_name(RULE_NAME)
RULE_DIRS = (Path("/etc/udev/rules.d"), Path("/run/udev/rules.d"),
             Path("/usr/local/lib/udev/rules.d"), Path("/usr/lib/udev/rules.d"),
             Path("/lib/udev/rules.d"))


def rule_lines(text):
    return tuple(line.strip() for line in text.splitlines()
                 if line.strip() and not line.lstrip().startswith("#"))


def install_command():
    """Works when pasted into both POSIX shells and fish. Never run by the app."""
    quoted_rules = " ".join(quote(line) for line in rule_lines(RULE_FILE.read_text()))
    return (f"printf '%s\\n' {quoted_rules} | sudo tee "
            f"/etc/udev/rules.d/{RULE_NAME} >/dev/null && sudo udevadm control --reload-rules")


def persistent_rule_installed(directories=RULE_DIRS):
    try:
        expected = rule_lines(RULE_FILE.read_text())
    except OSError:
        return False
    # /run is allowed to override a system rule, but doesn't survive a reboot.
    for directory in directories:
        candidate = directory / RULE_NAME
        if not candidate.exists() and not candidate.is_symlink():
            continue
        try:
            return (directory != Path("/run/udev/rules.d") and bool(expected)
                    and rule_lines(candidate.read_text()) == expected)
        except OSError:
            return False
    return False


def setup_status(devices, directories=RULE_DIRS):
    if not persistent_rule_installed(directories):
        return "missing"
    if any(not device.writable for device in devices):
        return "blocked"
    return "ready" if devices else "installed"


def tools_available():
    return all(which(tool) for tool in ("sudo", "udevadm"))
