#!/usr/bin/env python3
"""Native desktop configurator for the Marvo Titan 98 (KG986W v2)."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic
from concurrent.futures import ThreadPoolExecutor

from model import (BY_CODE, EFFECTS, HID_KEYS, KEY_NAMES, KEYS as MATRIX, MEDIA, MODIFIERS,
                   LIGHTING_KEY_IDS, LIGHTING_KEYS, RAINBOW_WAVE, RAINBOW_WINDMILL, SLEEP, describe_key,
                   rainbow_wave_hue, rainbow_windmill_hue)
from music import AudioMonitor, STYLES, key_levels
from protocol import (CONFIG, CUSTOM, KEYS, PALETTE, DeviceError, Keyboard, custom_color,
                       discover, paint_keys, palette_write, update_lighting)
from rgb_saver import (CUTOFF_MIN, CUTOFF_MAX, DEFAULT_CUTOFF, EFFECT_BYTES, RgbSaver,
                       atomic_json, valid_cutoff)
from usb_setup import install_command, setup_status, tools_available

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
CONFIG_HOME = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
DATA_HOME = CONFIG_HOME / "marvo-kg986w"
PROFILE_PATH = DATA_HOME / "profiles.json"
CLOSE_PATH = DATA_HOME / "close-to-tray"
STARTUP_PATH = CONFIG_HOME / "autostart" / "marvo-kg986w.desktop"
SAVER_PREFS = DATA_HOME / "rgb-saver.json"
SAVER_RESUME = DATA_HOME / "rgb-saver-resume.json"
NOTIFY_PREFS = DATA_HOME / "low-battery-notify.json"


def snapshot(keyboard):
    data = {command: keyboard.get(command) for command in (CONFIG, PALETTE, CUSTOM, KEYS)}
    data["layers"] = {bank: keyboard.get(KEYS, bank) for bank in (1, 2, 3)}
    return data


def cli(args):
    devices = discover()
    if args.list:
        for device in devices:
            print(f"{device.mode}: {device.path} (USB revision {device.version}, "
                  f"{'accessible' if device.writable else 'permission denied'})")
        return 0 if devices else 1
    if not devices:
        print("No KG986W configuration interface found.", file=sys.stderr)
        return 1
    device = devices[0]
    try:
        with Keyboard(device) as keyboard:
            if args.sleep is not None:
                config = bytearray(keyboard.get(CONFIG))
                config[24] = args.sleep
                keyboard.put(CONFIG, config)
            config = keyboard.get(CONFIG)
            battery = keyboard.power_status()
            print(json.dumps({"connection": device.mode, "usb_revision": device.version,
                              "battery_percent": battery.percent, "charging": battery.charging,
                              "battery_reported_percent": battery.reported_percent,
                              "sleep": SLEEP.get(config[24]),
                              "effect": BY_CODE[config[10]].label if config[10] in BY_CODE else config[10],
                              "debounce_stage": config[3] + 1}, ensure_ascii=False))
        return 0
    except (DeviceError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def load_json(path, fallback):
    try:
        with path.open() as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return fallback


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)


def validate_profile(profile):
    if not isinstance(profile, dict) or profile.get("format") != "marvo-kg986w-v1":
        raise ValueError("This is not a Marvo Linux profile.")
    out = {"format": profile["format"]}
    for key, valid in (("effect", BY_CODE), ("brightness", range(5)), ("speed", range(5)),
                       ("sleep", SLEEP), ("debounce", range(5)), ("tap", range(128))):
        value = profile.get(key)
        if type(value) is not int or value not in valid:
            raise ValueError(f"Invalid profile field: {key}")
        out[key] = value
    if type(profile.get("colorful")) is not bool:
        raise ValueError("Invalid Colorful setting.")
    out["colorful"] = profile["colorful"]
    for key, length in (("color", 3), ("per_key", 378), ("keys", 504)):
        value = profile.get(key)
        if not isinstance(value, str) or len(value) != length*2:
            raise ValueError(f"Invalid profile field: {key}")
        out[key] = bytes.fromhex(value).hex()
        if len(out[key]) != length * 2:
            raise ValueError(f"Invalid profile field: {key}")
    layer_maps = profile.get("layers", {})
    if not isinstance(layer_maps, dict):
        raise ValueError("Invalid extra key layers.")
    out["layers"] = {}
    for layer, value in layer_maps.items():
        if layer not in ("1", "2", "3") or not isinstance(value, str) or len(value) != 1008:
            raise ValueError("Invalid extra key layer.")
        decoded = bytes.fromhex(value)
        if len(decoded) != 504:
            raise ValueError("Invalid extra key layer.")
        out["layers"][layer] = decoded.hex()
    return out


def gui(args):
    from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

    class KeyboardView(W.QWidget):
        picked = C.Signal(int)

        def __init__(self, lighting_only=False):
            super().__init__()
            self.setMinimumSize(532, 192)
            self.setSizePolicy(W.QSizePolicy.Policy.Expanding, W.QSizePolicy.Policy.MinimumExpanding)
            self.setMouseTracking(True)
            self.selected = None
            self.colors = {}
            self.drag = False
            self.last = None
            self.photo = G.QPixmap(str(ASSETS / "keyboard.png"))
            self.positions = load_json(ASSETS / "key-positions.json", {})
            self.dark = False
            self.hovered = None
            self.matrix = LIGHTING_KEYS if lighting_only else MATRIX

        def photo_rect(self):
            width = max(1, min(self.width()-24, (self.height()-14)*659/233, 659))
            height = width*233/659
            return C.QRectF((self.width()-width)/2, (self.height()-height)/2, width, height)

        def layout_keys(self):
            if not self.photo.isNull() and self.positions:
                view = self.photo_rect()
                scale = view.width()/659
                for name, index, *_ in self.matrix:
                    x, y, right, bottom = self.positions[str(index)]
                    yield name, index, C.QRectF(view.x()+x*scale, view.y()+y*scale,
                                               (right-x)*scale, (bottom-y)*scale)
                return
            scale = min((self.width()-28)/20.5, (self.height()-24)/6.6)
            ox, oy = (self.width()-20.5*scale)/2, (self.height()-6.6*scale)/2
            for name, index, x, y, w, h in self.matrix:
                yield name, index, C.QRectF(ox+x*scale, oy+y*scale, w*scale-3.5, h*scale-3.5)

        def paintEvent(self, event):
            p = G.QPainter(self)
            p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
            p.setRenderHint(G.QPainter.RenderHint.SmoothPixmapTransform)
            if not self.photo.isNull():
                dest = self.photo_rect()
                p.drawPixmap(dest, self.photo, C.QRectF(self.photo.rect()))
                for _, index, rect in self.layout_keys():
                    fill = self.colors.get(index)
                    if fill is not None or self.dark:
                        fill = G.QColor(fill or "#070707")
                        fill.setAlpha(160 if not self.dark else 190)
                        p.setPen(C.Qt.PenStyle.NoPen)
                        p.setBrush(fill)
                        p.drawRoundedRect(rect, 2, 2)
                    if index in (self.selected, self.hovered):
                        p.setBrush(C.Qt.BrushStyle.NoBrush)
                        p.setPen(G.QPen(G.QColor("#ffffff" if index == self.selected else "#cccccc"), 2))
                        p.drawRoundedRect(rect, 2, 2)
                return
            p.setFont(G.QFont("Sans Serif", 8))
            for name, index, rect in self.layout_keys():
                fill = self.colors.get(index, G.QColor("#252a39"))
                p.setBrush(fill)
                p.setPen(G.QPen(G.QColor("#b9a8ff" if index == self.selected else "#4b536c"),
                                2 if index == self.selected else 1))
                p.drawRoundedRect(rect, 5, 5)
                p.setPen(G.QColor("#0a1020" if fill.lightness() > 155 else "#f2f3ff"))
                p.drawText(rect, C.Qt.AlignmentFlag.AlignCenter, name)

        def pick(self, event):
            for name, index, rect in self.layout_keys():
                if rect.contains(event.position()):
                    if self.last != index:
                        self.last = index
                        self.picked.emit(index)
                    return

        def mousePressEvent(self, event):
            if event.button() == C.Qt.MouseButton.LeftButton:
                self.last = None
                self.pick(event)

        def mouseMoveEvent(self, event):
            found = None
            for name, index, rect in self.layout_keys():
                if rect.contains(event.position()):
                    self.setToolTip(f"{name} • position {index}")
                    found = index
                    break
            if self.hovered != found:
                self.hovered = found
                if found is None:
                    self.setToolTip("")
                self.update()
            if self.drag and event.buttons() & C.Qt.MouseButton.LeftButton:
                self.pick(event)

        def leaveEvent(self, event):
            self.hovered = None
            self.update()
            super().leaveEvent(event)

    class ColorWheel(W.QLabel):
        chosen = C.Signal(G.QColor)

        def __init__(self):
            super().__init__()
            self.image = G.QImage(str(ASSETS / "colorwheel.png"))
            self.setPixmap(G.QPixmap.fromImage(self.image))
            self.setFixedSize(116, 117)
            self.setCursor(C.Qt.CursorShape.CrossCursor)
            self.setToolTip("Pick a color")

        def pick(self, event):
            point = event.position().toPoint()
            if self.image.rect().contains(point):
                color = self.image.pixelColor(point)
                if color.alpha() > 100:
                    self.chosen.emit(color)

        def mousePressEvent(self, event):
            if event.button() == C.Qt.MouseButton.LeftButton:
                self.pick(event)

        def mouseMoveEvent(self, event):
            if event.buttons() & C.Qt.MouseButton.LeftButton:
                self.pick(event)

    class Window(W.QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Marvo Titan 98 · KG986W")
            self.setMinimumSize(895, 555)
            self.resize(1198, 718)
            self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="marvo-hid")
            self.future = self.finish = None
            self.device = self.data = self.battery = None
            prefs = load_json(SAVER_PREFS, {})
            enabled = prefs.get("enabled", False) if isinstance(prefs, dict) else False
            percent = prefs.get("percent") if isinstance(prefs, dict) else None
            self.saver_enabled = enabled is True
            self.saver_percent = percent if valid_cutoff(percent) else DEFAULT_CUTOFF
            notify_prefs = load_json(NOTIFY_PREFS, {})
            notify_enabled = notify_prefs.get("enabled", False) if isinstance(notify_prefs, dict) else False
            notify_percent = notify_prefs.get("percent") if isinstance(notify_prefs, dict) else None
            self.notify_enabled = notify_enabled is True
            self.notify_percent = notify_percent if valid_cutoff(notify_percent) else DEFAULT_CUTOFF
            self.low_battery_notified = False
            self.last_unplugged_pct = None
            self.charge_start_ts = None
            self.post_charge_until = 0.0
            self.post_charge_cap = None
            self.rgb_saver = RgbSaver(SAVER_RESUME)
            self.saver_active = False
            self.misses = 0
            self.refresh_elapsed = 0
            self.dirty = False
            self.power_dirty = False
            self.preview = {}
            self.selected = None
            self.key_edits = {}
            self.shutting_down = False
            self.tray = self.tray_state = None
            self.audio = None
            self.audio_future = None
            self.setup_dialog = None
            self.color = G.QColor("#caafff")

            central = W.QWidget()
            self.setCentralWidget(central)
            layout = W.QVBoxLayout(central)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            header = W.QWidget()
            header.setObjectName("header")
            heading = W.QHBoxLayout(header)
            heading.setContentsMargins(24, 3, 20, 3)
            logo = W.QLabel()
            logo.setPixmap(G.QPixmap(str(ASSETS / "scorpion.png")))
            heading.addWidget(logo)
            heading.addSpacing(14)
            headline = W.QVBoxLayout()
            title = W.QLabel("MARVO KG986W Driver")
            title.setObjectName("title")
            headline.addWidget(title)
            self.link = W.QLabel("Looking for KG986W…")
            self.link.setObjectName("subhead")
            headline.addWidget(self.link)
            heading.addLayout(headline, 1)
            permissions = W.QPushButton("USB setup")
            permissions.clicked.connect(lambda: self.show_usb_setup())
            heading.addWidget(permissions)
            self.refresh = W.QPushButton("Read keyboard")
            self.refresh.clicked.connect(lambda: self.read_device(True))
            heading.addWidget(self.refresh)
            layout.addWidget(header)

            self.tabs = W.QTabWidget()
            self.tabs.tabBar().hide()
            body = W.QHBoxLayout()
            body.setContentsMargins(0, 0, 0, 0)
            body.setSpacing(0)
            self.rail = W.QWidget()
            self.rail.setObjectName("rail")
            self.rail.setFixedWidth(64)
            self.navigation = W.QVBoxLayout(self.rail)
            self.navigation.setContentsMargins(7, 24, 7, 0)
            self.navigation.setSpacing(7)
            body.addWidget(self.rail)
            body.addWidget(self.tabs, 1)
            layout.addLayout(body, 1)
            self.build_rgb()
            self.build_music()
            self.build_keys()
            self.build_power()
            self.build_profiles()
            self.nav = []
            for icon, page, title in ((1, 3, "Global / device and power"), (2, 2, "Key assignment"),
                                      (3, 0, "Light effect"), (5, 1, "Music effects"),
                                      (4, 4, "Profiles")):
                btn = W.QToolButton()
                btn.setObjectName("nav")
                btn.setCheckable(True)
                btn.setFixedSize(50, 50)
                btn.setIconSize(C.QSize(50, 50))
                btn.setToolTip(title)
                btn.setAccessibleName(title)
                btn.clicked.connect(lambda _=False, i=page: self.tabs.setCurrentIndex(i))
                self.navigation.addWidget(btn)
                self.nav.append((btn, icon, page))
            self.navigation.addStretch()
            self.tabs.currentChanged.connect(self.active_page)
            self.tabs.currentChanged.connect(self.redraw)
            self.message = W.QLabel("Only Apply buttons write to the keyboard.")
            self.message.setWordWrap(True)
            self.message.setObjectName("message")
            self.message.setContentsMargins(15, 7, 15, 8)
            layout.addWidget(self.message)
            self.active_page(0)
            self.configure_tray()
            self.dirty = False
            self.update_buttons()

            self.tick = C.QTimer(self, interval=100)
            self.tick.timeout.connect(self.on_tick)
            self.tick.start()
            C.QTimer.singleShot(0, self.startup_check)

        def startup_check(self):
            if setup_status(discover()) in ("missing", "blocked"):
                self.show_usb_setup()
            self.read_device()

        def show_usb_setup(self):
            if self.setup_dialog is not None:
                self.setup_dialog.raise_()
                return
            if not self.isVisible():
                self.show_window()
            dialog = W.QDialog(self)
            self.setup_dialog = dialog
            dialog.setWindowTitle("Marvo · USB setup")
            dialog.setWindowModality(C.Qt.WindowModality.WindowModal)
            dialog.resize(650, 327)
            layout = W.QVBoxLayout(dialog)
            layout.setContentsMargins(20, 16, 20, 18)
            heading = W.QLabel("Allow USB access")
            heading.setObjectName("section")
            layout.addWidget(heading)
            layout.addWidget(self.hint(
                "Run this command once in a terminal to allow your desktop user to configure the "
                "Titan 98 over USB or through its 2.4 GHz receiver. The app itself never needs sudo."))
            command = W.QPlainTextEdit()
            command.setAccessibleName("USB permissions setup command")
            command.setReadOnly(True)
            command.setFont(G.QFontDatabase.systemFont(G.QFontDatabase.SystemFont.FixedFont))
            command.setMaximumHeight(108)
            try:
                command.setPlainText(install_command())
            except OSError as exc:
                command.setPlainText(f"Could not load the bundled udev rule: {exc}")
                command.setEnabled(False)
            layout.addWidget(command)
            indicator = self.hint("")
            layout.addWidget(indicator)
            layout.addStretch()
            actions = W.QHBoxLayout()
            later = W.QPushButton("Close")
            copy = W.QPushButton("Copy command")
            copy.setObjectName("primary")
            copy.setEnabled(command.isEnabled())
            check = W.QPushButton("Check again")
            actions.addWidget(later)
            actions.addStretch()
            actions.addWidget(check)
            actions.addWidget(copy)
            layout.addLayout(actions)

            def check_access(reload_device=False):
                state = setup_status(discover())
                text = {
                    "missing": "Setup is still needed. Paste the command in a terminal, then reconnect the keyboard or receiver.",
                    "blocked": "The rule is installed, but access hasn't been granted. Reconnect the keyboard or receiver, then check again.",
                    "installed": "The rule is installed. Connect the keyboard or receiver to verify USB access.",
                    "ready": "USB access is ready. You can close this window.",
                }[state]
                if state in ("missing", "blocked") and not tools_available():
                    text += " This command needs sudo and udevadm."
                indicator.setText(text)
                if reload_device:
                    self.read_device()

            def copy_command():
                W.QApplication.clipboard().setText(command.toPlainText())
                copy.setText("Copied!")

            check_access()
            later.clicked.connect(dialog.close)
            copy.clicked.connect(copy_command)
            check.clicked.connect(lambda: check_access(True))
            dialog.finished.connect(lambda _: setattr(self, "setup_dialog", None))
            dialog.setAttribute(C.Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.show()

        def active_page(self, page):
            for btn, icon, index in self.nav:
                active = page == index
                btn.setChecked(active)
                btn.setIcon(G.QIcon(str(ASSETS / f"navi{icon}_{'dn' if active else 'nr'}.png")))

        def side_page(self, tab, title):
            page = W.QWidget()
            layout = W.QHBoxLayout(page)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            self.tabs.addTab(page, tab)
            pane = W.QWidget()
            pane.setObjectName("side")
            pane.setFixedWidth(220)
            menu = W.QVBoxLayout(pane)
            menu.setContentsMargins(0, 0, 0, 0)
            menu.setSpacing(0)
            heading = W.QLabel(title)
            heading.setObjectName("section")
            menu.addWidget(heading)
            layout.addWidget(pane)
            content = W.QWidget()
            right = W.QVBoxLayout(content)
            right.setContentsMargins(22, 12, 22, 12)
            right.setSpacing(12)
            layout.addWidget(content, 1)
            return menu, right

        def side_list(self, menu, labels):
            widget = W.QListWidget()
            widget.setObjectName("sideList")
            widget.addItems(labels)
            widget.setHorizontalScrollBarPolicy(C.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            widget.setUniformItemSizes(True)
            widget.setSpacing(0)
            for index in range(widget.count()):
                widget.item(index).setSizeHint(C.QSize(204, 27))
            menu.addWidget(widget, 1)
            return widget

        def build_music(self):
            menu, layout = self.side_page("Music", "Effect")
            self.music_view = KeyboardView(lighting_only=True)
            layout.addWidget(self.music_view, 1)
            fields = W.QFormLayout()
            self.music_style = W.QComboBox()
            self.music_style.addItems(STYLES)
            self.music_style.hide()
            music_list = self.side_list(menu, STYLES)
            music_list.setCurrentRow(0)
            music_list.currentRowChanged.connect(self.music_style.setCurrentIndex)
            controls = W.QHBoxLayout()
            self.music_light = self.range_control(1, 5, 5)
            self.music_gain = self.range_control(1, 10, 5)
            self.music_smooth = self.range_control(0, 9, 4)
            for name, field in (("Brightness", self.music_light), ("Gain", self.music_gain),
                                ("Smoothness", self.music_smooth)):
                controls.addWidget(W.QLabel(name))
                controls.addWidget(field)
            self.auto_gain = W.QCheckBox("Auto gain")
            self.auto_gain.setChecked(True)
            controls.addWidget(self.auto_gain)
            controls.addStretch()
            fields.addRow("Response", controls)
            colors = W.QHBoxLayout()
            self.music_colorful = W.QCheckBox("Colorful")
            self.music_colorful.setChecked(True)
            self.music_color = G.QColor("#a985ff")
            self.music_color_button = W.QPushButton(self.music_color.name().upper())
            self.music_color_button.clicked.connect(self.pick_music_color)
            colors.addWidget(self.music_color_button)
            colors.addWidget(self.music_colorful)
            colors.addStretch()
            fields.addRow("Color", colors)
            layout.addLayout(fields)
            layout.addWidget(self.hint("Music sync uses your default sound output, never the microphone. "
                                       "Leave the app running for the effect. The ten styles are Linux interpretations, not pixel-for-pixel copies."))
            self.music_button = self.action_row(layout, "Start music sync", self.toggle_music)

        def pick_music_color(self):
            color = W.QColorDialog.getColor(self.music_color, self, "Music effect color")
            if color.isValid():
                self.music_color = color
                self.music_color_button.setText(color.name().upper())
                self.music_colorful.setChecked(False)

        def toggle_music(self):
            if self.audio is not None:
                self.stop_music()
                return
            if self.device is None or self.data is None or self.future or self.saver_active:
                return
            try:
                self.audio = AudioMonitor()
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                self.notice(str(exc))
                return
            self.music_button.setText("Stop music sync")
            self.notice("Music sync is using the default system output.")
            self.update_buttons()

        def stop_music(self, restore=True):
            if self.audio is None:
                return
            self.audio.close()
            self.audio = None
            self.music_button.setText("Start music sync")
            self.music_view.colors = {}
            self.music_view.update()
            if restore and self.device and self.device.writable:
                device = self.device

                def work():
                    with Keyboard(device) as keyboard:
                        keyboard.stop_music()

                self.submit(work, lambda _, err: self.notice(str(err) if err else "Restored the onboard lighting effect."))
            self.update_buttons()

        def music_tick(self):
            if self.audio_future is not None and self.audio_future.done():
                pending, self.audio_future = self.audio_future, None
                try:
                    pending.result()
                except (DeviceError, OSError) as exc:
                    if self.audio:
                        self.stop_music(False)
                        self.notice(str(exc))
            if not self.audio or self.future or self.audio_future or not self.device:
                return
            try:
                levels = self.audio.read(self.music_gain.value()/5, self.auto_gain.isChecked(),
                                         self.music_smooth.value()/10)
            except (OSError, ValueError) as exc:
                self.stop_music()
                self.notice(str(exc))
                return
            if levels is None:
                return
            rgb = None if self.music_colorful.isChecked() else self.music_color.getRgb()[:3]
            groups = key_levels(self.music_style.currentIndex(), levels, rgb, self.music_light.value()/5)
            self.music_view.colors = {key: G.QColor(*color) for color, keys in groups for key in keys}
            self.music_view.update()
            device = self.device

            def send():
                with Keyboard(device) as keyboard:
                    keyboard.music(groups)

            self.audio_future = self.pool.submit(send)

        def page(self, title):
            widget = W.QWidget()
            layout = W.QVBoxLayout(widget)
            layout.setContentsMargins(16, 16, 16, 14)
            layout.setSpacing(12)
            self.tabs.addTab(widget, title)
            return layout

        def hint(self, text):
            label = W.QLabel(text)
            label.setWordWrap(True)
            label.setObjectName("hint")
            return label

        def range_control(self, minimum, maximum, default):
            widget = W.QSpinBox()
            widget.setRange(minimum, maximum)
            widget.setValue(default)
            return widget

        def slider_row(self, caption, minimum, maximum, default, width, color="red"):
            row = W.QHBoxLayout()
            name = W.QLabel(caption)
            name.setMinimumWidth(width)
            row.addWidget(name)
            slider = W.QSlider(C.Qt.Orientation.Horizontal)
            slider.setAccessibleName(caption)
            slider.setRange(minimum, maximum)
            slider.setValue(default)
            if color != "red":
                slider.setStyleSheet(f"QSlider::sub-page:horizontal {{background:{color};}}")
            row.addWidget(slider, 1)
            value = W.QLabel(str(default))
            value.setMinimumWidth(26)
            slider.valueChanged.connect(lambda v: value.setText(str(v)))
            slider.value_label = value
            row.addWidget(value)
            return row, slider

        def action_row(self, layout, text, fn):
            row = W.QHBoxLayout()
            row.addStretch()
            button = W.QPushButton(text)
            button.setObjectName("primary")
            button.clicked.connect(fn)
            row.addWidget(button)
            layout.addLayout(row)
            return button

        def build_rgb(self):
            menu, layout = self.side_page("Lighting", "Light effect")
            self.rgb_view = KeyboardView(lighting_only=True)
            self.rgb_view.picked.connect(self.paint)
            layout.addWidget(self.rgb_view, 1)
            self.effect = W.QComboBox()
            for effect in EFFECTS:
                self.effect.addItem(effect.label, effect.code)
            self.effect.setCurrentIndex(self.effect.findData(RAINBOW_WAVE))
            self.effect.currentIndexChanged.connect(self.effect_changed)
            self.effect.hide()
            self.effect_list = self.side_list(menu, [effect.label for effect in EFFECTS])
            self.effect_list.item(self.effect.findData(RAINBOW_WAVE)).setToolTip(
                "The onboard moving rainbow with two color bands. Keep Colorful checked.")
            self.effect_list.item(self.effect.findData(RAINBOW_WINDMILL)).setToolTip(
                "The second rainbow spectrum from the keyboard's lighting shortcut.")
            self.effect_list.setCurrentRow(self.effect.currentIndex())
            self.effect_list.currentRowChanged.connect(lambda i: self.effect.setCurrentIndex(i) if i >= 0 else None)
            self.effect.currentIndexChanged.connect(self.effect_list.setCurrentRow)
            panel = W.QWidget()
            panel.setObjectName("rgbPanel")
            controls = W.QHBoxLayout(panel)
            controls.setContentsMargins(14, 9, 14, 9)
            controls.setSpacing(16)
            levels = W.QVBoxLayout()
            row, self.brightness = self.slider_row("Brightness", 0, 4, 4, 66)
            levels.addLayout(row)
            row, self.speed = self.slider_row("Speed", 0, 4, 4, 66)
            levels.addLayout(row)
            self.brightness.valueChanged.connect(self.rgb_changed)
            self.speed.valueChanged.connect(self.rgb_changed)
            row = W.QHBoxLayout()
            color_label = W.QLabel("Color")
            color_label.setMinimumWidth(47)
            row.addWidget(color_label)
            self.color_pick = W.QPushButton()
            self.color_pick.clicked.connect(self.choose_color)
            row.addWidget(self.color_pick)
            self.colorful = W.QCheckBox("Colorful")
            self.colorful.setChecked(True)
            self.colorful.toggled.connect(self.rgb_changed)
            row.addWidget(self.colorful)
            row.addStretch()
            levels.addLayout(row)
            controls.addLayout(levels, 1)
            self.wheel = ColorWheel()
            self.wheel.chosen.connect(self.set_color)
            controls.addWidget(self.wheel)
            rgb_controls = W.QVBoxLayout()
            self.channels = []
            for channel, val, color in (("R", 255, "red"), ("G", 0, "#43d74e"), ("B", 0, "#527bff")):
                channel_row, slider = self.slider_row(channel, 0, 255, val, 10, color)
                self.channels.append(slider)
                rgb_controls.addLayout(channel_row)
                slider.valueChanged.connect(self.channels_changed)
            row = W.QHBoxLayout()
            for color in ("#ff3b54", "#ff952c", "#ffe939", "#4ce184", "#3dddeb",
                          "#527bff", "#c078ff", "#ffffff", "#000000"):
                btn = W.QPushButton()
                btn.setFixedSize(18, 18)
                btn.setStyleSheet(f"background:{color};")
                btn.setToolTip(color)
                btn.clicked.connect(lambda _=False, value=color: self.set_color(G.QColor(value)))
                row.addWidget(btn)
            row.addStretch()
            rgb_controls.addLayout(row)
            controls.addLayout(rgb_controls, 1)
            layout.addWidget(panel)
            self.rgb_hint = self.hint("")
            layout.addWidget(self.rgb_hint)
            self.rgb_apply = self.action_row(layout, "Apply lighting", self.apply_rgb)
            self.effect_changed()

        def build_keys(self):
            menu, layout = self.side_page("Keys", "Key assignment")
            device_text = W.QLabel("Device\n  ⌨  Marvo Titan 98\n\nProfile")
            device_text.setContentsMargins(12, 11, 10, 7)
            menu.addWidget(device_text)
            self.key_profiles = self.side_list(menu, [])
            self.key_profiles.itemDoubleClicked.connect(self.stage_side_profile)
            manage = W.QPushButton("Manage profiles…")
            manage.clicked.connect(lambda: self.tabs.setCurrentIndex(4))
            menu.addWidget(manage)
            self.key_view = KeyboardView()
            self.key_view.picked.connect(self.select_key)
            layout.addWidget(self.key_view, 1)
            layout.addWidget(self.hint("Click a key to edit its onboard assignment. The Fn key is protected so you don’t lose access to keyboard shortcuts."))
            fields = W.QFormLayout()
            self.layer = W.QComboBox()
            for layer in ("Default", "Fn1", "Fn2", "Tap"):
                self.layer.addItem(layer)
            self.layer.currentIndexChanged.connect(lambda: self.select_key(self.selected))
            self.layer.setToolTip("Choose the default layer, a function layer, or Tap.")
            fields.addRow("Layer", self.layer)
            self.mapping_label = W.QLabel("Select a key")
            fields.addRow("Current", self.mapping_label)
            self.mapping = W.QComboBox()
            self.mapping.addItem("Disable key", b"\0"*4)
            for code, name in HID_KEYS.items():
                self.mapping.addItem(name, bytes((0, 0, 0, code)))
            self.mapping.insertSeparator(self.mapping.count())
            for i, name in enumerate(MODIFIERS):
                self.mapping.addItem(name, bytes((0, 1 << i, 0, 0)))
            self.mapping.insertSeparator(self.mapping.count())
            for code, name in MEDIA.items():
                self.mapping.addItem(name, b"\x02\0"+code.to_bytes(2, "big"))
            for i, name in enumerate(("Left", "Right", "Middle", "Back", "Forward")):
                self.mapping.addItem(f"Mouse · {name}", bytes((1, 0, 0, 1 << i)))
            self.mod = W.QComboBox()
            self.mod.addItem("No modifier", 0)
            for name, bits in (("Ctrl", 1), ("Shift", 2), ("Alt", 4), ("Super", 8), ("Ctrl + Shift", 3),
                               ("Ctrl + Alt", 5), ("Alt + Shift", 6), ("Super + Shift", 10),
                               ("Super + Alt", 12), ("Ctrl + Alt + Shift", 7)):
                self.mod.addItem(name, bits)
            row = W.QHBoxLayout()
            row.addWidget(self.mapping, 2)
            row.addWidget(self.mod, 1)
            self.stage = W.QPushButton("Stage")
            self.stage.clicked.connect(self.stage_key)
            row.addWidget(self.stage)
            self.unstage = W.QPushButton("Undo")
            self.unstage.clicked.connect(self.unstage_key)
            row.addWidget(self.unstage)
            fields.addRow("Assign", row)
            layout.addLayout(fields)
            self.keys_apply = self.action_row(layout, "Apply key assignments", self.apply_keys)

        def stage_side_profile(self, item):
            matches = self.profiles.findItems(item.text(), C.Qt.MatchFlag.MatchExactly)
            if matches:
                self.profiles.setCurrentItem(matches[0])
                self.profile_load()

        def build_power(self):
            page = W.QWidget()
            layout = W.QVBoxLayout(page)
            layout.setContentsMargins(22, 12, 22, 12)
            layout.setSpacing(12)
            self.tabs.addTab(page, "Device & power")
            fields = W.QFormLayout()
            self.link_info = W.QLabel("—")
            self.battery_field = W.QLabel("—")
            fields.addRow("Connection", self.link_info)
            fields.addRow("Battery", self.battery_field)
            self.saver_check = W.QCheckBox("Turn RGB off on low battery")
            self.saver_check.setChecked(self.saver_enabled)
            fields.addRow("Low battery", self.saver_check)
            self.saver_cutoff = self.range_control(CUTOFF_MIN, CUTOFF_MAX, self.saver_percent)
            self.saver_cutoff.setSuffix("%")
            self.saver_cutoff.setEnabled(self.saver_enabled)
            self.saver_cutoff.setKeyboardTracking(False)
            fields.addRow("RGB cutoff at or below", self.saver_cutoff)
            self.saver_check.toggled.connect(self.save_saver_preference)
            self.saver_cutoff.valueChanged.connect(self.save_saver_preference)
            self.notify_check = W.QCheckBox("Show notification on low battery")
            self.notify_check.setChecked(self.notify_enabled)
            fields.addRow("Battery alert", self.notify_check)
            self.notify_cutoff = self.range_control(CUTOFF_MIN, CUTOFF_MAX, self.notify_percent)
            self.notify_cutoff.setSuffix("%")
            self.notify_cutoff.setEnabled(self.notify_enabled)
            self.notify_cutoff.setKeyboardTracking(False)
            fields.addRow("Notify at or below", self.notify_cutoff)
            self.notify_check.toggled.connect(self.save_notify_preference)
            self.notify_cutoff.valueChanged.connect(self.save_notify_preference)
            self.sleep = W.QComboBox()
            for code, label in SLEEP.items():
                self.sleep.addItem(label, code)
            self.sleep.setCurrentIndex(self.sleep.findData(4))
            self.sleep.currentIndexChanged.connect(self.power_changed)
            fields.addRow("Wireless sleep", self.sleep)
            self.debounce = W.QComboBox()
            for i in range(5):
                self.debounce.addItem(f"Stage {i+1}", i)
            self.debounce.currentIndexChanged.connect(self.power_changed)
            fields.addRow("Debounce", self.debounce)
            self.tap = W.QCheckBox("Enable tap mode")
            self.sensitivity = self.range_control(1, 127, 127)
            self.tap.toggled.connect(self.sensitivity.setEnabled)
            self.tap.toggled.connect(self.power_changed)
            self.sensitivity.valueChanged.connect(self.power_changed)
            self.sensitivity.setEnabled(False)
            fields.addRow("Tap", self.tap)
            fields.addRow("Tap sensitivity", self.sensitivity)
            self.tray_on_close = W.QCheckBox("Keep Marvo in the tray when the window is closed")
            try:
                self.tray_on_close.setChecked(CLOSE_PATH.read_text().strip() != "no")
            except OSError:
                self.tray_on_close.setChecked(True)
            self.tray_on_close.toggled.connect(self.close_preference)
            fields.addRow("System tray", self.tray_on_close)
            self.autostart = W.QCheckBox("Start in the tray when I log in")
            self.autostart.setChecked(STARTUP_PATH.exists())
            self.autostart.setEnabled(bool(os.getenv("APPIMAGE")))
            self.autostart.toggled.connect(self.startup_preference)
            fields.addRow("Startup", self.autostart)
            layout.addLayout(fields)
            layout.addWidget(self.hint("Wireless sleep is the keyboard’s firmware idle timer, not a separate RGB-only timer. "
                                       "RGB cutoff is handled by this app, so leave it running or in the tray. "
                                       "It restores your lighting when you connect USB power."))
            layout.addStretch()
            self.power_apply = self.action_row(layout, "Apply device settings", self.apply_power)

        def save_saver_preference(self, *_):
            enabled, percent = self.saver_check.isChecked(), self.saver_cutoff.value()
            try:
                atomic_json(SAVER_PREFS, {"enabled": enabled, "percent": percent})
            except OSError as exc:
                for field, value in ((self.saver_check, self.saver_enabled), (self.saver_cutoff, self.saver_percent)):
                    with C.QSignalBlocker(field):
                        if field is self.saver_check:
                            field.setChecked(value)
                        else:
                            field.setValue(value)
                self.notice(str(exc))
                return
            self.saver_enabled, self.saver_percent = enabled, percent
            self.saver_cutoff.setEnabled(enabled)
            self.refresh_elapsed = 150
            self.notice("RGB cutoff preference saved. The app will check the keyboard again.")

        def save_notify_preference(self, *_):
            enabled, percent = self.notify_check.isChecked(), self.notify_cutoff.value()
            try:
                atomic_json(NOTIFY_PREFS, {"enabled": enabled, "percent": percent})
            except OSError as exc:
                for field, value in ((self.notify_check, self.notify_enabled), (self.notify_cutoff, self.notify_percent)):
                    with C.QSignalBlocker(field):
                        if field is self.notify_check:
                            field.setChecked(value)
                        else:
                            field.setValue(value)
                self.notice(str(exc))
                return
            self.notify_enabled, self.notify_percent = enabled, percent
            self.notify_cutoff.setEnabled(enabled)
            self.low_battery_notified = False
            self.check_low_battery_notification()
            self.notice("Low battery notification preference saved.")

        def resolve_battery_percent(self, telemetry):
            now = monotonic()
            if not self.device or telemetry is None:
                return None
            if telemetry.powered or self.device.mode == "Wired USB":
                if self.charge_start_ts is None:
                    self.charge_start_ts = now
                return None
            if self.charge_start_ts is not None:
                if self.last_unplugged_pct is not None:
                    elapsed_min = max(0.0, (now - self.charge_start_ts) / 60.0)
                    self.post_charge_cap = min(100, int(round(self.last_unplugged_pct + elapsed_min * 0.9 + 8)))
                    self.post_charge_until = now + 90.0
                self.charge_start_ts = None
            percent = telemetry.percent
            if (
                percent is not None
                and self.post_charge_cap is not None
                and now < self.post_charge_until
                and percent > self.post_charge_cap
            ):
                return self.post_charge_cap
            self.post_charge_until = 0.0
            self.post_charge_cap = None
            if percent is not None:
                self.last_unplugged_pct = percent
            return percent

        def check_low_battery_notification(self):
            telemetry = self.battery if self.misses < 2 else None
            if not self.device or telemetry is None:
                return
            if telemetry.powered or self.device.mode == "Wired USB":
                self.low_battery_notified = False
                return
            percent = self.resolve_battery_percent(telemetry)
            if percent is None:
                return
            if percent > self.notify_percent:
                self.low_battery_notified = False
                return
            if not self.notify_enabled or self.low_battery_notified:
                return
            self.low_battery_notified = True
            title = "Marvo Titan 98 Low Battery"
            body = f"Keyboard battery is at {percent}%."
            notify_bin = shutil.which("notify-send")
            if notify_bin:
                cmd = [notify_bin, "-a", "Marvo Titan 98", "-u", "normal", "-t", "10000"]
                icon = HERE / "marvo-kg986w.svg"
                if icon.exists():
                    cmd.extend(["-i", str(icon)])
                cmd.extend([title, body])
                try:
                    res = subprocess.run(cmd, capture_output=True, timeout=3, check=False)
                    if res.returncode == 0:
                        return
                except OSError:
                    pass
            if self.tray is not None:
                self.tray.showMessage(title, body, W.QSystemTrayIcon.MessageIcon.Warning, 10000)

        def build_profiles(self):
            menu, layout = self.side_page("Profiles", "Profiles")
            self.side_list(menu, ["Local profiles"]).setCurrentRow(0)
            layout.addWidget(self.hint("Store named snapshots of the current controls. Profiles are local to Linux. "
                                       "Loading a profile into the editor doesn’t change the keyboard until you apply it."))
            self.profiles = W.QListWidget()
            layout.addWidget(self.profiles, 1)
            row = W.QHBoxLayout()
            for name, fn in (("Save as…", self.profile_save), ("Load into editor", self.profile_load),
                             ("Rename…", self.profile_rename), ("Delete", self.profile_delete),
                             ("Import…", self.profile_import), ("Export…", self.profile_export)):
                button = W.QPushButton(name)
                button.clicked.connect(fn)
                row.addWidget(button)
                if name == "Save as…":
                    self.profile_button = button
            layout.addLayout(row)
            self.profile_apply = self.action_row(layout, "Apply all staged settings", self.apply_all)
            self.profile_refresh()

        def configure_tray(self):
            if not W.QSystemTrayIcon.isSystemTrayAvailable():
                self.tray_on_close.setEnabled(False)
                return
            self.tray = W.QSystemTrayIcon(self)
            menu = W.QMenu(self)
            self.tray_state = menu.addAction("Looking for KG986W…")
            self.tray_state.setEnabled(False)
            menu.addAction("Open Marvo", self.show_window)
            menu.addAction("Read keyboard", lambda: self.read_device(True))
            menu.addAction("USB setup", lambda: self.show_usb_setup())
            menu.addSeparator()
            menu.addAction("Quit", W.QApplication.quit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(lambda reason: self.show_window()
                                        if reason == W.QSystemTrayIcon.ActivationReason.Trigger else None)
            self.tray.setIcon(self.tray_icon(None))
            self.tray.show()

        def tray_icon(self, battery):
            pix = G.QPixmap(48, 48)
            pix.fill(C.Qt.GlobalColor.transparent)
            p = G.QPainter(pix)
            p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
            pen = G.QPen(G.QColor("#f6f6f6"), 3)
            p.setPen(pen)
            if battery is None:
                p.drawRoundedRect(3, 11, 42, 26, 4, 4)
                p.drawLine(13, 29, 35, 29)
                for x in range(10, 40, 7):
                    p.drawPoint(x, 20)
            else:
                p.drawRoundedRect(3, 11, 37, 26, 4, 4)
                p.drawLine(44, 20, 44, 27)
                p.setPen(C.Qt.PenStyle.NoPen)
                p.setBrush(G.QColor("#83dfb7" if battery > 20 else "#ff976d"))
                if battery:
                    p.drawRoundedRect(7, 15, max(1, int(29*battery/100)), 18, 2, 2)
            p.end()
            return G.QIcon(pix)

        def show_window(self):
            self.showNormal()
            self.raise_()
            self.activateWindow()

        def closeEvent(self, event):
            if not self.shutting_down and self.tray is not None and self.tray_on_close.isChecked():
                event.ignore()
                self.hide()
            else:
                super().closeEvent(event)

        def close_preference(self, enabled):
            try:
                DATA_HOME.mkdir(parents=True, exist_ok=True)
                CLOSE_PATH.write_text("yes\n" if enabled else "no\n")
            except OSError as exc:
                self.notice(str(exc))

        def startup_preference(self, checked):
            try:
                if checked:
                    path = os.environ["APPIMAGE"]
                    # Desktop Exec uses double-quoted arguments and %% for literal %.
                    path = path.replace("\\", "\\\\\\\\").replace('"', '\\\\"').replace("%", "%%")
                    path = path.replace("$", "\\\\$").replace("`", "\\\\`")
                    STARTUP_PATH.parent.mkdir(parents=True, exist_ok=True)
                    STARTUP_PATH.write_text("[Desktop Entry]\nType=Application\nName=Marvo Titan 98\n"
                                            f'Exec="{path}" --tray\nTerminal=false\n')
                else:
                    STARTUP_PATH.unlink(missing_ok=True)
            except (KeyError, OSError) as exc:
                self.notice(str(exc))

        def notice(self, message):
            self.message.setText(message)

        def status(self):
            telemetry = self.battery if self.misses < 2 else None
            if not self.device:
                state, power = "Not connected", "Unavailable"
            else:
                state = self.device.mode
                if not self.device.writable:
                    state += " · permission needed"
                elif self.misses >= 2 and self.device.mode != "Wired USB":
                    state += " · keyboard asleep or out of range"
                if telemetry and telemetry.powered:
                    power = "Charging" if telemetry.charging else "USB powered"
                elif self.device.mode == "Wired USB" and self.device.writable:
                    power = "USB powered"
                else:
                    percent = self.resolve_battery_percent(telemetry)
                    power = f"{percent}%" if percent is not None else "Unavailable"
            saver = "  ·  RGB cutoff active" if self.saver_active else ""
            self.link.setText(f"{state}  ·  Battery: {power}{saver}")
            rev = f" (USB revision {self.device.version})" if self.device else ""
            self.link_info.setText(state + rev)
            self.battery_field.setText(power + saver)
            self.battery_field.setToolTip("Marvo’s percentage can jump while charging, so only the unplugged percentage is shown.")
            if self.tray is not None:
                tray_pct = self.resolve_battery_percent(telemetry) if telemetry else None
                self.tray.setToolTip(f"Marvo Titan 98\n{state} · Battery: {power}{saver}")
                self.tray_state.setText(f"{state}  |  {power}{saver}")
                self.tray.setIcon(self.tray_icon(tray_pct))

        def update_buttons(self):
            ready = (self.future is None and self.device is not None and self.device.writable
                     and self.data is not None and self.misses < 2)
            self.power_apply.setEnabled(ready)
            self.rgb_apply.setEnabled(ready and not self.saver_active)
            self.profile_apply.setEnabled(ready and not self.saver_active)
            self.keys_apply.setEnabled(ready and bool(self.key_edits))
            self.profile_button.setEnabled(self.data is not None)
            self.stage.setEnabled(self.data is not None and self.selected not in (None, 59) and self.future is None)
            self.unstage.setEnabled((self.layer.currentIndex(), self.selected) in self.key_edits and self.future is None)
            self.refresh.setEnabled(self.future is None)
            self.tabs.setEnabled(self.future is None or not getattr(self, "writing", False))
            self.music_button.setEnabled(ready and not self.saver_active)

        def submit(self, fn, done, message=None):
            if self.future is not None:
                return
            self.future = self.pool.submit(fn)
            self.finish = done
            self.update_buttons()
            if message:
                self.notice(message)

        def on_tick(self):
            if self.future is not None and self.future.done():
                work, done = self.future, self.finish
                self.future = self.finish = None
                try:
                    done(work.result(), None)
                except (OSError, DeviceError, ValueError) as exc:
                    done(None, exc)
                self.update_buttons()
            elif self.future is None:
                self.refresh_elapsed += 1
                settling = monotonic() < self.post_charge_until
                limit = 45 if (not self.device or self.misses or settling) else 150
                if self.refresh_elapsed >= limit:
                    self.refresh_elapsed = 0
                    self.read_device()
            self.music_tick()
            code = self.effect.currentData()
            if (self.rgb_view.isVisible() and not self.isMinimized()
                    and (code == RAINBOW_WINDMILL or (code == RAINBOW_WAVE and self.colorful.isChecked()))):
                self.redraw_lighting()

        def read_device(self, manual=False):
            if manual and (self.dirty or self.power_dirty or self.key_edits or self.preview) and W.QMessageBox.question(
                    self, "Reload current settings?", "Discard unapplied changes and read the keyboard?") != W.QMessageBox.StandardButton.Yes:
                return
            previous, needs_settings = self.device, self.data is None or manual
            cutoff = self.saver_percent if self.saver_enabled else None
            was_playing = self.audio is not None

            def work():
                devices = discover()
                if not devices:
                    return None, None, None, False, None
                dev = devices[0]
                if not dev.writable:
                    return dev, None, None, False, None
                battery = settings = None
                active = self.rgb_saver.previous() is not None
                try:
                    with Keyboard(dev) as keyboard:
                        try:
                            battery = keyboard.power_status()
                        except DeviceError:
                            pass
                        active = self.rgb_saver.sync(keyboard, battery, cutoff, music_active=was_playing)
                        settings = snapshot(keyboard) if needs_settings or dev != previous else None
                        return dev, settings, battery, active, None
                except (OSError, DeviceError) as exc:
                    return dev, settings, battery, self.rgb_saver.previous() is not None or active, str(exc)

            def done(result, error):
                if error:
                    self.notice(str(error))
                    return
                dev, settings, battery, active, err = result
                active_before = self.saver_active
                if dev != self.device:
                    self.stop_music(False)
                    self.data = None
                    self.battery = None
                    self.misses = 0
                    self.low_battery_notified = False
                self.device = dev
                self.saver_active = active
                if battery is not None and (battery.percent is not None or battery.powered):
                    self.battery, self.misses = battery, 0
                elif dev and dev.writable:
                    self.misses += 1
                    if self.misses >= 2:
                        self.stop_music(False)
                if settings:
                    self.load_device(settings)
                    self.notice("Read current settings from the keyboard.")
                if active:
                    self.stop_music(False)
                    if not active_before:
                        self.notice("Low battery: RGB is off until you connect USB power or turn off the cutoff.")
                elif active_before and dev and not err:
                    self.notice("RGB cutoff ended; lighting is available again.")
                if err and (manual or self.data is None or active):
                    self.notice(err)
                if not dev:
                    self.notice("Connect the Titan 98 by USB or plug in its 2.4 GHz receiver.")
                elif not dev.writable:
                    self.notice("Open USB setup for the one-time permissions command, then reconnect the device.")
                self.status()
                self.check_low_battery_notification()

            self.submit(work, done, "Reading keyboard…" if manual else None)

        def load_device(self, data):
            self.data = data
            self.preview.clear()
            self.key_edits.clear()
            for bank in (1, 2, 3):
                self.layer.model().item(bank).setEnabled(bank in data.get("layers", {}))
            if "layers" not in data:
                self.layer.setCurrentIndex(0)
            cfg = bytearray(data[CONFIG])
            saved = self.rgb_saver.previous() if self.saver_active else None
            if saved is not None:
                cfg[EFFECT_BYTES] = saved[0]
            code = cfg[10] if cfg[10] in BY_CODE else 0
            self.effect.setCurrentIndex(self.effect.findData(code))
            self.load_effect_options()
            self.sleep.setCurrentIndex(max(0, self.sleep.findData(cfg[24])))
            self.debounce.setCurrentIndex(max(0, self.debounce.findData(cfg[3])))
            self.tap.setChecked(bool(cfg[22]))
            self.sensitivity.setValue(cfg[22] or 127)
            self.dirty = False
            self.power_dirty = False
            self.select_key(self.selected)
            self.redraw()

        def rgb_changed(self, *_):
            self.dirty = True
            self.redraw()

        def power_changed(self, *_):
            self.power_dirty = True

        def effect_changed(self, *_):
            self.load_effect_options()
            self.rgb_changed()

        def load_effect_options(self):
            effect = BY_CODE[self.effect.currentData()]
            self.rgb_view.drag = effect.code == 21
            self.brightness.setEnabled(effect.code not in (0, 21))
            self.speed.setEnabled(effect.speed)
            self.colorful.setEnabled(effect.color)
            self.color_pick.setEnabled(effect.color or effect.code == 21)
            self.wheel.setEnabled(effect.color or effect.code == 21)
            for slider in self.channels:
                slider.setEnabled(effect.color or effect.code == 21)
            self.rgb_hint.setText({
                21: "Choose a color, then click or drag across the keys you want to paint.",
                RAINBOW_WAVE: "Two rainbow bands move across the keys at once. Keep Colorful checked for the rainbow.",
                RAINBOW_WINDMILL: "The second rainbow spectrum from the keyboard shortcut. Color is built into this preset.",
            }.get(effect.code, "The keyboard runs this effect onboard. The diagram is a color preview, not the live animation."))
            if self.data is not None and 0 <= effect.slot < 18:
                off = 58+2*effect.slot
                brightness, options = self.data[CONFIG][off:off+2]
                self.brightness.setValue(min(4, brightness))
                self.speed.setValue(min(4, options >> 4))
                self.colorful.setChecked((options & 15) == 7)
                start = 21*(effect.slot+1)
                self.color = G.QColor(*self.data[PALETTE][start:start+3])
            self.color_fields()

        def color_fields(self):
            self.color_pick.setText(self.color.name().upper())
            rgb = self.color.getRgb()[:3]
            ink = "#171717" if self.color.lightness() > 138 else "#f1f1f1"
            self.color_pick.setStyleSheet(f"QPushButton:enabled {{ background: {self.color.name()}; color: {ink}; }}")
            for value, slider in zip(rgb, self.channels):
                if slider.value() != value:
                    slider.blockSignals(True)
                    slider.setValue(value)
                    slider.blockSignals(False)
                    slider.value_label.setText(str(value))

        def channels_changed(self, *_):
            self.set_color(G.QColor(*(slider.value() for slider in self.channels)))

        def choose_color(self):
            color = W.QColorDialog.getColor(self.color, self, "Choose RGB color",
                                           W.QColorDialog.ColorDialogOption.DontUseNativeDialog)
            if color.isValid():
                self.set_color(color)

        def set_color(self, color):
            self.color = color
            self.color_fields()
            if BY_CODE[self.effect.currentData()].color:
                self.colorful.setChecked(False)
            self.rgb_changed()

        def paint(self, index):
            if self.effect.currentData() == 21 and index in LIGHTING_KEY_IDS:
                self.preview[index] = self.color.getRgb()[:3]
                self.rgb_changed()

        def redraw(self, *_):
            self.redraw_lighting()
            if hasattr(self, "key_view"):
                self.key_view.selected = self.selected
                self.key_view.colors = {i: G.QColor("#087cf5") for bank, i in self.key_edits
                                        if bank == self.layer.currentIndex()}
                self.key_view.update()

        def redraw_lighting(self):
            if not hasattr(self, "rgb_view"):
                return
            effect = BY_CODE[self.effect.currentData()]
            colors = {}
            self.rgb_view.dark = not effect.code or effect.code == 21
            if effect.code == 21:
                per_key = self.data[CUSTOM] if self.data else bytes(378)
                for _, index, *_ in LIGHTING_KEYS:
                    rgb = self.preview.get(index, custom_color(per_key, index))
                    colors[index] = G.QColor(*rgb) if any(rgb) else G.QColor("#070707")
            elif effect.code:
                gain = (self.brightness.value()+1)/5
                colorful = self.colorful.isChecked()
                elapsed = monotonic()
                for _, index, x, y, width, height in LIGHTING_KEYS:
                    if effect.code == RAINBOW_WAVE and colorful:
                        hue = rainbow_wave_hue((x+width/2)/20.5, elapsed, self.speed.value())
                        color = G.QColor.fromHsv(hue, 210, int(240*gain))
                    elif effect.code == RAINBOW_WINDMILL:
                        hue = rainbow_windmill_hue(x+width/2, y+height/2, elapsed, self.speed.value())
                        color = G.QColor.fromHsv(hue, 210, int(240*gain))
                    elif colorful or not effect.color:
                        color = G.QColor.fromHsv(int((x*17+y*10)%360), 175, int(220*gain))
                    else:
                        color = G.QColor(*(int(v*gain) for v in self.color.getRgb()[:3]))
                    colors[index] = color
            self.rgb_view.colors = colors
            self.rgb_view.update()

        def select_key(self, index):
            self.selected = index
            bank = self.layer.currentIndex()
            if index is None:
                self.mapping_label.setText("Select a key")
            else:
                mapping = self.key_edits.get((bank, index))
                if mapping is None and self.data:
                    table = self.data[KEYS] if not bank else self.data.get("layers", {}).get(bank, bytes(504))
                    mapping = table[4*index:4*index+4]
                description = describe_key(mapping) if mapping is not None else "No readback"
                self.mapping_label.setText(f"{KEY_NAMES[index]} → {description}" +
                                           (" (staged)" if (bank, index) in self.key_edits else ""))
                bits = 0
                match = mapping
                if mapping and mapping[0] == 0 and mapping[1] and mapping[2] == 0 and mapping[3]:
                    bits = mapping[1]
                    match = bytes((0, 0, 0, mapping[3]))
                modifier = self.mod.findData(bits)
                candidate = next((i for i in range(self.mapping.count())
                                  if match is not None and self.mapping.itemData(i) == match), -1)
                self.mapping.setCurrentIndex(candidate if modifier >= 0 else -1)
                self.mod.setCurrentIndex(max(0, modifier))
            self.update_buttons()
            self.redraw()

        def stage_key(self):
            data = self.mapping.currentData()
            if self.selected not in (None, 59) and isinstance(data, bytes):
                if self.mod.currentData() and (data[:3] != b"\0\0\0" or not data[3]):
                    self.notice("Modifiers can only be combined with a keyboard key.")
                    return
                if self.mod.currentData():
                    data = bytes((0, self.mod.currentData(), 0, data[3]))
                self.key_edits[(self.layer.currentIndex(), self.selected)] = data
                self.select_key(self.selected)

        def unstage_key(self):
            self.key_edits.pop((self.layer.currentIndex(), self.selected), None)
            self.select_key(self.selected)

        def draft(self):
            if self.data is None:
                raise ValueError("Read the keyboard first.")
            key_data = bytearray(self.data[KEYS])
            layers = {bank: bytearray(data) for bank, data in self.data.get("layers", {}).items()}
            for (bank, k), mapping in self.key_edits.items():
                table = layers[bank] if bank else key_data
                table[k*4:k*4+4] = mapping
            return {"format": "marvo-kg986w-v1", "effect": self.effect.currentData(),
                    "brightness": self.brightness.value(), "speed": self.speed.value(),
                    "colorful": self.colorful.isChecked(), "color": bytes(self.color.getRgb()[:3]).hex(),
                    "sleep": self.sleep.currentData(), "debounce": self.debounce.currentData(),
                    "tap": self.sensitivity.value() if self.tap.isChecked() else 0,
                    "per_key": paint_keys(self.data[CUSTOM], self.preview).hex(), "keys": key_data.hex(),
                    "layers": {str(bank): data.hex() for bank, data in layers.items()}}

        def write_settings(self, categories):
            if self.future or not self.device or not self.data or ("rgb" in categories and self.saver_active):
                return
            dev, draft = self.device, self.draft()
            edits = self.key_edits.copy()
            colors = self.preview.copy()
            lighting_pending, power_pending = self.dirty, self.power_dirty
            was_playing = self.audio is not None
            if was_playing:
                self.stop_music(False)

            def work():
                with Keyboard(dev) as keyboard:
                    original = keyboard.get(CONFIG)
                    config = bytearray(original)
                    if "rgb" in categories:
                        effect = BY_CODE[draft["effect"]]
                        config = bytearray(update_lighting(config, effect.code, draft["brightness"],
                                                           draft["speed"], draft["colorful"]))
                        if effect.code == 21:
                            custom = keyboard.get(CUSTOM)
                            painted = paint_keys(custom, colors)
                            if painted != custom:
                                keyboard.put(CUSTOM, painted)
                        if effect.color and not draft["colorful"]:
                            old = keyboard.get(PALETTE)
                            palette = bytearray(old)
                            start = 21*(effect.slot+1)
                            palette[start:start+3] = bytes.fromhex(draft["color"])
                            if palette != old:
                                keyboard.put(PALETTE, palette_write(palette))
                    if "power" in categories:
                        config[3], config[22], config[24] = draft["debounce"], draft["tap"], draft["sleep"]
                    if "keys" in categories and edits:
                        for bank in sorted({bank for bank, _ in edits}):
                            keys = keyboard.get(KEYS, bank)
                            new = bytearray(keys)
                            for (edited_bank, index), mapping in edits.items():
                                if edited_bank == bank and index != 59:
                                    new[4*index:4*index+4] = mapping
                            if new != keys:
                                keyboard.put(KEYS, new, bank)
                    if config != original or was_playing:
                        keyboard.put(CONFIG, config)
                    return snapshot(keyboard)

            def done(data, error):
                self.writing = False
                if error:
                    self.notice(f"{error} Read the keyboard to check which changes were saved.")
                    return
                keep_edits = self.key_edits.copy() if "keys" not in categories else {}
                keep_colors = self.preview.copy() if "rgb" not in categories else {}
                self.load_device(data)
                self.key_edits.update(keep_edits)
                self.preview.update(keep_colors)
                if "rgb" not in categories and lighting_pending:
                    self.show_lighting_draft(draft)
                if "power" not in categories and power_pending:
                    self.show_power_draft(draft)
                self.select_key(self.selected)
                self.notice("Applied and verified by reading the keyboard back.")

            self.writing = True
            self.submit(work, done, "Applying changes to the keyboard…")

        def apply_rgb(self):
            self.write_settings({"rgb"})

        def apply_power(self):
            self.write_settings({"power"})

        def apply_keys(self):
            self.write_settings({"keys"})

        def apply_all(self):
            self.write_settings({"rgb", "keys", "power"})

        def profile_refresh(self):
            stored = load_json(PROFILE_PATH, {})
            self.profile_data = stored if isinstance(stored, dict) else {}
            self.profiles.clear()
            self.profiles.addItems(sorted(self.profile_data, key=str.casefold))
            self.key_profiles.clear()
            self.key_profiles.addItems(sorted(self.profile_data, key=str.casefold))

        def profile_name(self, label, value=""):
            name, ok = W.QInputDialog.getText(self, label, "Name", text=value)
            name = name.strip()
            if not ok or not name:
                return None
            if name != value and name in self.profile_data:
                self.notice("A profile with this name already exists.")
                return None
            return name

        def selected_profile(self):
            item = self.profiles.currentItem()
            if item is None:
                self.notice("Select a profile first.")
                return None
            return item.text()

        def profile_save(self):
            if self.data is not None:
                name = self.profile_name("Save profile")
                if name:
                    self.profile_data[name] = self.draft()
                    self.store_profiles()

        def store_profiles(self):
            try:
                write_json(PROFILE_PATH, self.profile_data)
                self.profile_refresh()
            except OSError as exc:
                self.notice(str(exc))

        def show_lighting_draft(self, draft):
            self.effect.setCurrentIndex(self.effect.findData(draft["effect"]))
            self.brightness.setValue(draft["brightness"])
            self.speed.setValue(draft["speed"])
            self.set_color(G.QColor(*bytes.fromhex(draft["color"])))
            self.colorful.setChecked(draft["colorful"])

        def show_power_draft(self, draft):
            self.sleep.setCurrentIndex(self.sleep.findData(draft["sleep"]))
            self.debounce.setCurrentIndex(self.debounce.findData(draft["debounce"]))
            self.tap.setChecked(bool(draft["tap"]))
            self.sensitivity.setValue(draft["tap"] or 127)

        def profile_load(self):
            name = self.selected_profile()
            if not name:
                return
            if self.data is None:
                self.notice("Read the keyboard before loading a profile into the editor.")
                return
            try:
                profile = validate_profile(self.profile_data[name])
            except ValueError as exc:
                self.notice(str(exc))
                return
            self.show_lighting_draft(profile)
            self.show_power_draft(profile)
            custom, keys = (bytes.fromhex(profile[k]) for k in ("per_key", "keys"))
            self.preview = {index: custom_color(custom, index) for index in LIGHTING_KEY_IDS
                            if custom_color(custom, index) != custom_color(self.data[CUSTOM], index)}
            self.key_edits = {(0, i): keys[i*4:i*4+4] for i in KEY_NAMES if i != 59
                              and keys[i*4:i*4+4] != self.data[KEYS][i*4:i*4+4]}
            for bank, before in self.data.get("layers", {}).items():
                if str(bank) in profile["layers"]:
                    mapped = bytes.fromhex(profile["layers"][str(bank)])
                    self.key_edits.update({(bank, i): mapped[i*4:i*4+4] for i in KEY_NAMES if i != 59
                                           and mapped[i*4:i*4+4] != before[i*4:i*4+4]})
            self.select_key(self.selected)
            self.notice(f"Loaded “{name}” into the editor. Apply it to save to the keyboard.")

        def profile_delete(self):
            name = self.selected_profile()
            if name and W.QMessageBox.question(self, "Delete profile", f"Delete “{name}”?") == W.QMessageBox.StandardButton.Yes:
                del self.profile_data[name]
                self.store_profiles()

        def profile_rename(self):
            old = self.selected_profile()
            if old and (name := self.profile_name("Rename profile", old)) and name != old:
                self.profile_data[name] = self.profile_data.pop(old)
                self.store_profiles()

        def profile_import(self):
            path, _ = W.QFileDialog.getOpenFileName(self, "Import profile", filter="Marvo Linux JSON (*.json)")
            if not path:
                return
            try:
                with open(path) as stream:
                    data = validate_profile(json.load(stream))
                name = self.profile_name("Name imported profile", Path(path).stem)
                if name:
                    if name in self.profile_data:
                        self.notice("A profile with this name already exists.")
                        return
                    self.profile_data[name] = data
                    self.store_profiles()
            except (ValueError, OSError) as exc:
                self.notice(str(exc))

        def profile_export(self):
            name = self.selected_profile()
            if not name:
                return
            path, _ = W.QFileDialog.getSaveFileName(self, "Export profile", Path(name).name+".json",
                                                    "Marvo Linux JSON (*.json)")
            if path:
                try:
                    write_json(Path(path), validate_profile(self.profile_data[name]))
                    self.notice("Profile exported.")
                except (ValueError, OSError) as exc:
                    self.notice(str(exc))

    app = W.QApplication([sys.argv[0]])
    app.setApplicationName("Marvo Titan 98")
    app.setDesktopFileName("marvo-kg986w")
    app.setStyle("Fusion")
    app.setWindowIcon(G.QIcon(str(HERE / "marvo-kg986w.svg")))
    app.setStyleSheet("""
        QMainWindow, QDialog { background: #282828; color: #dedede; }
        QWidget { color: #d4d4d4; }
        QWidget#header { background: #252525; border-bottom: 2px solid #212121; }
        QWidget#rail { background: #282828; }
        QWidget#side { background: #242424; border-right: 1px solid #333333; }
        QWidget#rgbPanel { background: #2e2e2e; }
        QLabel#section { font-size: 18px; font-weight: 700; padding: 9px 10px; color: #ddd; }
        QLabel#title { font-size: 14px; font-weight: 650; color: #e7e7e7; }
        QLabel#subhead, QLabel#hint, QLabel#message { color: #b7b7b7; }
        QLabel#message { background: #232323; }
        QToolButton#nav { border: 0; padding: 0; background: transparent; }
        QToolButton#nav:hover, QToolButton#nav:checked { background: #303030; }
        QTabWidget::pane { border: 0; background: #282828; }
        QPushButton, QComboBox, QSpinBox, QLineEdit, QListWidget, QMenu {
            background: #303030; border: 1px solid #494949; border-radius: 3px; padding: 6px 9px;
        }
        QPushButton:hover, QComboBox:hover { border-color: #ed2828; }
        QPushButton#primary { background: #dd0808; border: 1px solid #f32929; color: #fff; font-weight: 600; padding: 8px 14px; }
        QPushButton:disabled, QPushButton#primary:disabled, QComboBox:disabled, QSpinBox:disabled { color: #888; background: #292929; }
        QComboBox QAbstractItemView { background: #292929; selection-background-color: #e40909; }
        QListWidget::item { padding: 5px; }
        QListWidget::item:selected, QMenu::item:selected { background: #e40909; color: #fff; }
        QListWidget#sideList { border: none; padding: 0; background: transparent; }
        QListWidget#sideList::item { padding: 0 11px; }
        QListWidget#sideList::item:hover:!selected { background: #333; }
        QSlider::groove:horizontal { background: #747474; height: 3px; }
        QSlider::sub-page:horizontal { background: #ed0808; }
        QSlider::handle:horizontal { background: #a8a8a8; margin: -4px 0; border-radius: 5px; width: 11px; }
        QSlider::sub-page:horizontal:disabled { background: #555; }
    """)
    window = Window()
    if not args.tray or window.tray is None:
        window.show()
    def shutdown():
        window.shutting_down = True
        window.stop_music()
        window.pool.shutdown(wait=True, cancel_futures=False)
        if window.rgb_saver.previous() is not None:
            try:
                device = next((dev for dev in discover() if dev.writable), None)
                if device:
                    with Keyboard(device) as keyboard:
                        window.rgb_saver.sync(keyboard, None, None, quitting=True)
            except (DeviceError, OSError):
                # Keep the resume record; the next launch can restore.
                pass

    app.aboutToQuit.connect(shutdown)
    if args.smoke_test:
        C.QTimer.singleShot(2400, app.quit)
    return app.exec()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list matching native HID devices")
    parser.add_argument("--status", action="store_true", help="print connection, battery and settings as JSON")
    parser.add_argument("--sleep", type=int, choices=SLEEP, metavar="HALF_MINUTES",
                        help="set wireless sleep in half-minutes, or 0 for Never")
    parser.add_argument("--tray", action="store_true", help="start with the window hidden")
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    return cli(args) if args.list or args.status or args.sleep is not None else gui(args)


if __name__ == "__main__":
    sys.exit(main())
