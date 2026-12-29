"""System-output audio to LED colors. No microphone is used."""
from array import array
import colorsys
import math
import os
import shutil
import subprocess
import time

from model import LIGHTING_KEYS

STYLES = ("Audio Dance · Soft", "Dazzling · Rock", "Clouds and Snow", "Light Field · Voice",
          "Gurgling Stream", "Blooming", "Falling Pearls", "Clouds and Moon",
          "Mountains and Water", "Raining Silk")


class AudioMonitor:
    def __init__(self):
        if not shutil.which("pactl") or not shutil.which("parec"):
            raise ValueError("Install the PulseAudio command-line tools (libpulse on Arch) to use music sync.")
        sink = subprocess.check_output(["pactl", "get-default-sink"], text=True, timeout=3).strip()
        if not sink:
            raise ValueError("No default sound output was found.")
        self.process = subprocess.Popen(
            ["parec", f"--device={sink}.monitor", "--raw", "--format=s16le",
             "--rate=16000", "--channels=1", "--latency-msec=45", "--client-name=Marvo Titan 98"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        os.set_blocking(self.process.stdout.fileno(), False)
        self.levels = [0., 0., 0., 0.]
        self.peak = 0.35

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process.stdout.close()

    def read(self, gain, auto, smooth):
        if self.process.poll() is not None:
            raise ValueError("The system sound monitor stopped. Check that your sound output is available.")
        raw = os.read(self.process.stdout.fileno(), 8192) if self._ready() else b""
        if len(raw) < 100:
            return None
        samples = array("h", raw[-3200:len(raw) & ~1])
        if len(samples) < 50:
            return None
        step = max(1, len(samples)//300)
        samples = [v/32768 for v in samples[::step]]
        rms = (sum(v*v for v in samples)/len(samples))**0.5
        self.peak = max(0.12, rms, self.peak*0.987)
        norm = gain / (self.peak if auto else 0.45)
        normalized = [min(1., rms*norm)]
        for frequency in (95, 360, 1000):
            omega = 2*math.pi*frequency*step/16000
            re = sum(v*math.cos(omega*i) for i, v in enumerate(samples))
            im = sum(v*math.sin(omega*i) for i, v in enumerate(samples))
            normalized.append(min(1., 5*math.hypot(re, im)*norm/len(samples)))
        self.levels = [a*smooth+b*(1-smooth) for a, b in zip(self.levels, normalized)]
        return self.levels

    def _ready(self):
        import select
        return bool(select.select([self.process.stdout], [], [], 0)[0])


def key_levels(style, levels, rgb, brightness):
    rms, low, mid, high = levels
    beat = max(rms*0.7, low)
    now = time.monotonic()
    palette = {}
    for _, index, x, y, *_ in LIGHTING_KEYS:
        position = x/20.5
        row = y/6.6
        if style == 0:
            strength = max(0., min(1., (beat*6.6-(5.5-y))/1.5))
        elif style == 1:
            strength = beat * (0.4 + 0.6*(math.sin(now*13+x) > 0))
        elif style == 2:
            strength = rms * (0.5+0.5*math.sin(now*3+y-x/3))
        elif style == 3:
            strength = min(1., mid*1.55 + rms*0.45) * (1-0.4*abs(0.5-position))
        elif style == 4:
            strength = beat**0.7 * (0.5+0.5*math.cos(now*7-position*15-row))
        elif style == 5:
            strength = max(0., min(1., (beat-abs(position-0.5))*3))
        elif style == 6:
            strength = max(0., min(1., high*1.4+rms*0.5)) * (0.2+0.8*(math.sin(now*9+index*17) > 0.7))
        elif style == 7:
            strength = rms * (0.6+0.4*math.cos(now*3-position*7+row*2))
        elif style == 8:
            band = (low, mid, high)[min(2, int(position*3))]
            strength = max(0., min(1., (max(band, rms*0.6)*1.3 - (1-row))*3))
        else:
            strength = rms * (0.2+0.8*(math.sin(now*13-row*10+x*127) > 0.45))
        step = min(5, round(max(0., strength) * 5))
        if rgb is None:
            band = min(5, int(position*6))
            base = colorsys.hsv_to_rgb((band/6+now*0.12)%1, 0.87, 1)
            group = band, step
        else:
            base = [v/255 for v in rgb]
            group = 0, step
        if not step:
            continue
        color = tuple(round(v*step/5*brightness*255) for v in base)
        if group not in palette:
            palette[group] = (color, [])
        palette[group][1].append(index)
    return list(palette.values())
