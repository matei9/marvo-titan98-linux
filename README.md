# Marvo Titan 98 for Linux

![Marvo Titan 98 Linux configurator](docs/preview.png)

An unofficial native configurator for the **KG986W v2** US/CZ model. It communicates through Linux `hidraw`; Wine and a Windows driver are not required.

The interface uses the keyboard photograph, key hit boxes, Scorpion banner, color wheel and navigation icons from the supplied Windows installer. Those assets belong to their respective owners. The Linux code is separate, and this is not an official Marvo release.

## Run on Arch Linux

Open the AppImage as your normal user. If the USB permissions aren't set up yet, the app opens **USB setup** every time it starts. Click **Copy command**, paste it into a terminal, then reconnect the USB cable or receiver and click **Check again**. You can also open **USB setup** from the main window or tray menu.

To install the rule manually, run these from the directory containing the AppImage and the `marvo-linux` folder:

```sh
sudo install -Dm644 marvo-linux/70-marvo-kg986w.rules /etc/udev/rules.d/70-marvo-kg986w.rules
sudo udevadm control --reload-rules
chmod +x Marvo-Titan-98-x86_64.AppImage
./Marvo-Titan-98-x86_64.AppImage
```

After installing the rule, unplug and reconnect the receiver or the wired keyboard. Wake the keyboard before reading or applying settings. Run the GUI as your normal user, not with `sudo`. The rule uses `uaccess`, so permissions follow the active local desktop user.

The x86_64 AppImage bundles Python and Qt. It targets glibc 2.28+ desktops with the usual X11/XCB or Wayland graphics libraries. Only Arch has been tested. If FUSE isn't available, use `./Marvo-Titan-98-x86_64.AppImage --appimage-extract-and-run`. If your Wayland session can't load the Wayland platform plugin, try `QT_QPA_PLATFORM=xcb` under XWayland.

## Controls

- **Lighting:** 14 hardware presets from the v2 Windows effect menu, per-key painting, and Off. For the moving rainbow from the keyboard shortcut, choose **Rainbow Wave (Neon Stream)** with **Colorful** enabled. The other spectrum is a separate preset: **Rainbow (Rotating Windmill)**. Staging changes updates the diagram; **Apply lighting** sends them to the keyboard.
- **Music:** ten audio-reactive Linux styles, with gain, smoothing, color and brightness. This uses the default PulseAudio or PipeWire-Pulse output monitor; install `pactl` and `parec` (`libpulse` on Arch, `pulseaudio-utils` on Debian/Ubuntu). The effect only runs while the app is open or in the tray.
- **Keys:** keyboard, modifier combos, mouse buttons and multimedia assignments. Select a physical key and layer (Default, Fn1, Fn2, or Tap), stage an assignment, then apply it. Fn itself is protected.
- **Device & power:** connection mode, live battery percentage when unplugged, debounce, Tap and the firmware’s wireless sleep timer. While charging, the keyboard can report a much higher percentage; the app shows **Charging** instead. Sleep choices range from 30 seconds to 20 minutes, or Never.
- **Low-battery RGB cutoff:** enable **Turn RGB off on low battery** and set the cutoff (5–95%, default 20%). This is a Linux app setting, not a change to the keyboard’s built-in low-power threshold. Keep the app open or in the tray. Lighting is restored once the app sees USB power, or when you turn this option off. If the keyboard is asleep, wake it so the app can read or restore the settings.
- **Low-battery notification:** enable **Show notification on low battery** and choose the percentage threshold (5–95%, default 20%). Sends a desktop notification via the system tray (with `notify-send` fallback) once when unplugged battery drops to or below the threshold, and resets when charging or above the threshold. Saved to `~/.config/marvo-kg986w/low-battery-notify.json`.
- **Tray:** on desktops that support a tray, the icon and menu display battery and connection mode. Close-to-tray and login startup are optional; tray startup needs the AppImage to stay at the same path.
- **Profiles:** save, rename, import or export local JSON settings. A profile is staged first and applied only on request.

The **2.4 GHz receiver** (`3554:fa09`) and **wired USB** (`258a:010c`) were tested on a physical keyboard, including battery readback. Bluetooth is unsupported. The CLI `--status` exposes the firmware’s raw value as `battery_reported_percent`; `battery_percent` is shown only when unplugged.

This is not full Windows feature parity: onboard macro editing, factory reset and firmware updates are not implemented. Prolonged idle or out-of-range states can make the receiver stop reporting battery until the keyboard wakes.

## Command line

```sh
./Marvo-Titan-98-x86_64.AppImage --list
./Marvo-Titan-98-x86_64.AppImage --status
./Marvo-Titan-98-x86_64.AppImage --sleep 10  # five minutes; value is in 30-second units
```

## Source and build

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
python -m unittest discover -s tests
```

The AppImage can be reproduced with a standalone x86_64 CPython 3.12 `install_only` distribution, the dependencies in `requirements.txt` installed into it, and `appimagetool`:

```sh
bash build-appimage.sh /path/to/standalone/python /path/to/appimagetool.AppImage \
    ../Marvo-Titan-98-x86_64.AppImage
```

No Windows executable is included.
