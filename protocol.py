"""Linux HID transport for the KG986W v2. No kernel driver is required."""
import fcntl
import os
from pathlib import Path
import select
import time
from dataclasses import dataclass

from model import BY_CODE, VOLUME_KNOB

WIRELESS_ID = "0003:00003554:0000FA09"
WIRED_ID = "0003:0000258A:0000010C"
RX_SIGNATURE = bytes.fromhex("0602ff0902a1018513")
CONFIG, PALETTE, CUSTOM, KEYS = 0x44, 0x49, 0x42, 0x41
BLOCK_SIZES = {CONFIG: 128, PALETTE: 490, CUSTOM: 378, KEYS: 504, 0x43: 512}
WRITES = {CONFIG: 0x04, PALETTE: 0x09, CUSTOM: 0x02, KEYS: 0x01, 0x43: 0x03}
WIRED_READS = {CONFIG: (0x84, 128), PALETTE: (0x8a, 512), CUSTOM: (0x86, 378),
               KEYS: (0x83, 512)}
WIRED_WRITES = {CONFIG: 0x04, PALETTE: 0x0a, CUSTOM: 0x06, KEYS: 0x03}


class DeviceError(Exception):
    pass


@dataclass(frozen=True)
class Device:
    path: str
    mode: str
    version: str
    writable: bool


def discover(root=Path("/sys/class/hidraw"), dev_root=Path("/dev")):
    devices = []
    for node in sorted(root.glob("hidraw*")):
        try:
            info = (node / "device/uevent").read_text().splitlines()
            ident = next((s[7:] for s in info if s.startswith("HID_ID=")), "")
            if ident not in (WIRELESS_ID, WIRED_ID):
                continue
            descriptor = (node / "device/report_descriptor").read_bytes()
            if ident == WIRELESS_ID:
                if RX_SIGNATURE not in descriptor:
                    continue
                mode = "2.4 GHz wireless"
            else:
                if not wired_descriptor(descriptor):
                    continue
                mode = "Wired USB"
            version = "—"
            for parent in node.resolve().parents:
                v = parent / "bcdDevice"
                if v.is_file():
                    version = v.read_text().strip()
                    break
            path = str(dev_root / node.name)
            devices.append(Device(path, mode, version, os.access(path, os.R_OK | os.W_OK)))
        except OSError:
            continue
    return sorted(devices, key=lambda d: d.mode != "Wired USB")


def wired_descriptor(descriptor):
    # The v2 configuration collection uses report 06 and a 519-byte feature body.
    report = size = count = 0
    i = 0
    while i < len(descriptor):
        tag = descriptor[i]
        i += 1
        if tag == 0xfe:
            if i+1 >= len(descriptor):
                return False
            i += descriptor[i] + 2
            continue
        n = (0, 1, 2, 4)[tag & 3]
        value = int.from_bytes(descriptor[i:i+n], "little")
        i += n
        if tag & 0xfc == 0x84:
            report = value
        elif tag & 0xfc == 0x74:
            size = value
        elif tag & 0xfc == 0x94:
            count = value
        elif tag & 0xfc == 0xb0 and report == 6 and size * count == 519 * 8:
            return True
    return False


def frame(command, data=b"", index=0, count=1, flag=None):
    if len(data) > 14 or not 0 <= index < count <= 255:
        raise ValueError("Invalid wireless frame length or sequence")
    packet = bytearray(20)
    packet[:5] = bytes((0x13, command, count, index, len(data) if flag is None else flag))
    packet[5:5+len(data)] = data
    packet[-1] = sum(packet[:-1]) & 255
    return bytes(packet)


def parse_battery(data):
    if len(data) >= 2 and 0 <= data[0] <= 100 and data != b"\0\0":
        return data[0]
    return None


@dataclass(frozen=True)
class BatteryReading:
    reported_percent: int | None
    charging: bool
    wired: bool

    @property
    def powered(self):
        return self.charging or self.wired

    @property
    def percent(self):
        return None if self.powered else self.reported_percent


def battery_reading(data, wired=False):
    # The vendor's battery status uses a nonzero high nibble and a zero
    # low nibble while charging (observed 0x10 charging and 0x01 unplugged).
    charging = len(data) >= 2 and bool(data[1] & 0xf0) and not (data[1] & 0x0f)
    return BatteryReading(parse_battery(data), charging, wired)


class Keyboard:
    def __init__(self, device):
        self.device = device
        self.fd = -1
        self.battery = None
        self.seen = None

    def __enter__(self):
        self.fd = os.open(self.device.path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            if self.device not in discover():
                raise DeviceError("Keyboard connection changed. Read the keyboard and retry.")
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except DeviceError:
            os.close(self.fd)
            self.fd = -1
            raise
        except OSError:
            os.close(self.fd)
            self.fd = -1
            raise DeviceError("Another Marvo Linux instance is using the keyboard.")
        return self

    def __exit__(self, *_):
        os.close(self.fd)
        self.fd = -1

    def _listen(self, deadline):
        while True:
            delay = max(0, deadline-time.monotonic())
            if not select.select([self.fd], [], [], delay)[0]:
                return
            try:
                result = os.read(self.fd, 64)
            except BlockingIOError:
                if delay == 0:
                    return
                continue
            if not result:
                raise DeviceError("Keyboard disconnected.")
            if len(result) != 20 or result[0] != 0x13 or sum(result[:-1]) & 255 != result[-1]:
                if delay == 0:
                    return
                continue
            if result[1] == 0x0a and result[4] >= 4 and result[5] == 5:
                self.battery = parse_battery(result[6:8])
                self.seen = time.monotonic()
            yield result
            if time.monotonic() >= deadline:
                return

    def idle(self):
        if self.device.mode != "Wired USB":
            for _ in range(24):
                if next(self._listen(time.monotonic()), None) is None:
                    break

    def _write(self, packet):
        if os.write(self.fd, packet) != len(packet):
            raise DeviceError("Short HID write.")

    def transfer(self, command, data=b"", read=False, bank=0):
        self.idle()
        flags = bank << 4
        if read:
            self._write(frame(command, data, flag=flags))
            parts = {}
            total = None
            for packet in self._listen(time.monotonic()+1.2):
                if packet[1] != command:
                    continue
                count, index, flag = packet[2:5]
                n = flag & 15
                if flag & 0xf0 != flags:
                    continue
                if count > 80 or not 0 <= index < count or n > 14:
                    continue
                if total is not None and total != count:
                    raise DeviceError("Inconsistent HID response.")
                total = count
                parts[index] = packet[5:5+n]
                if len(parts) == total:
                    return b"".join(parts[i] for i in range(total))
            raise DeviceError(f"No response (0x{command:02x}). Wake the keyboard and retry.")
        count = max(1, (len(data)+13)//14)
        for i in range(count):
            payload = data[i*14:i*14+14]
            packet = frame(command, payload, i, count, flags | len(payload))
            for _ in range(3):
                self._write(packet)
                if any(response == packet for response in self._listen(time.monotonic()+0.27)):
                    break
            else:
                raise DeviceError(f"Keyboard did not acknowledge command 0x{command:02x}, part {i+1}/{count}.")
        return b""

    def _wired(self, command, length, data=None, bank=0, delay=0.045):
        size = 520
        if not 0 <= length <= 512 or (data is not None and len(data) != length):
            raise ValueError("Invalid wired report length.")
        header = bytes((6, command, bank, 0, 1, 0)) + length.to_bytes(2, "little")
        report = bytearray((header + (data or b"")).ljust(size, b"\0"))
        # HIDIOCSFEATURE / HIDIOCGFEATURE on x86_64 Linux.
        fcntl.ioctl(self.fd, 0xc0004806 | (size << 16), report, True)
        if delay:
            time.sleep(delay)
        if data is not None:
            return b""
        report = bytearray(size)
        report[0] = 6
        fcntl.ioctl(self.fd, 0xc0004807 | (size << 16), report, True)
        if report[:8] != header:
            raise DeviceError("Unexpected wired HID reply.")
        return bytes(report[8:8+length])

    def get(self, command, bank=0):
        if self.device.mode == "Wired USB":
            opcode, length = WIRED_READS[command]
            data = self._wired(opcode, length, bank=bank)
            if command == KEYS and data[-2:] != b"\x5a\xa5":
                raise DeviceError("Unrecognized wired key mapping format.")
            data = data[:BLOCK_SIZES[command]]
        else:
            data = self.transfer(command, read=True, bank=bank)
        if len(data) != BLOCK_SIZES[command]:
            raise DeviceError(f"Unexpected block size for 0x{command:02x}: {len(data)}.")
        if command == CONFIG and data[-2:] != b"\x5a\xa5":
            raise DeviceError("Unrecognized keyboard settings format.")
        return data

    def put(self, command, data, bank=0):
        size = 512 if command == PALETTE else BLOCK_SIZES[command]
        if len(data) != size:
            raise ValueError(f"Invalid block size for 0x{command:02x}.")
        if command == KEYS:
            data = data + bytes(6) + b"\x5a\xa5"
        if self.device.mode == "Wired USB":
            self._wired(WIRED_WRITES[command], len(data), data, bank)
        else:
            self.transfer(WRITES[command], data, bank=bank)
        expected = data[:BLOCK_SIZES[command]]
        if self.get(command, bank) != expected:
            raise DeviceError(f"Keyboard did not read back the expected 0x{command:02x} settings.")

    def power(self):
        """Return the raw percentage for callers that need the firmware value."""
        return self.power_status().reported_percent

    def power_status(self):
        if self.device.mode == "Wired USB":
            data = self._wired(0x87, 2, bank=2)
        else:
            data = self.transfer(0x4a, read=True)
        reading = battery_reading(data, self.device.mode == "Wired USB")
        self.battery = reading.reported_percent
        self.seen = time.monotonic()
        return reading

    def music(self, groups):
        if self.device.mode == "Wired USB":
            colors = {key: rgb for rgb, keys in groups for key in keys}
            data = paint_keys(bytes(378), colors)
            self._wired(0x08, len(data), data, delay=0)
        else:
            for packet in music_frames(groups):
                self._write(packet)

    def stop_music(self):
        # Writing the current settings switches the firmware back to its onboard effect.
        self.put(CONFIG, self.get(CONFIG))


def palette_write(data):
    if len(data) != 490:
        raise ValueError("Expected a 490-byte palette readback.")
    return data + bytes(16) + b"\x5a\xa5" + bytes(4)


def update_lighting(original, effect_code, brightness, speed, colorful):
    out = bytearray(original)
    effect = BY_CODE[effect_code]
    out[9] = int(effect_code == 21)
    out[10] = effect_code
    if 0 <= effect.slot < 18:
        offset = 58 + 2*effect.slot
        out[offset] = brightness
        out[offset+1] = (speed << 4) | (7 if colorful else 0)
    return bytes(out)


def music_frames(colors):
    groups = bytearray()
    for rgb, keys in colors:
        if keys:
            groups.extend(bytes((*rgb, len(keys), *keys)))
    if not groups:
        return [frame(0x88, flag=0x23)]
    count = (len(groups)+13)//14
    return [frame(0x88, chunk, i, count, 0x10+len(chunk))
            for i in range(count) if (chunk := groups[14*i:14*i+14])]


def custom_color(table, index):
    return tuple(table[index+126*i] for i in range(3))


def paint_keys(original, colors):
    result = bytearray(original)
    for index, color in colors.items():
        if index == VOLUME_KNOB:
            continue
        if not 0 <= index < 126 or len(color) != 3:
            raise ValueError("Invalid key or color.")
        for plane, value in enumerate(color):
            result[index+plane*126] = value
    return bytes(result)
