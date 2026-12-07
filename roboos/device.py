"""What kind of computer runs RoboOS / robotd: a small Linux board (the first robot: an Orange Pi Zero) or an Android
phone (Pip Mobile: Termux, see docs/ANDROID.md). Everything that differs between the two is asked here, so the rest
of the code stays the same.

On a phone:
  - USB serial boards (the motor board, a CYD screen) are reached through tools/android/usb_bridge.py, which turns
    each one into a pseudo-terminal named like Linux does (data/dev/serial/by-id/usb-...). serial_glob() looks there.
  - The face, the touchscreen, the camera, the microphone and the motion sensor are the phone's own, shown and read
    by a web page (roboos/web/screen.html, served by roboos/webscreen.py) in the phone's browser.
  - Android owns Wi-Fi, Bluetooth, the clock and power: robotd does not touch them (no root needed).
"""
import glob
import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

from .paths import DATA

PREFIX = os.environ.get("PREFIX", "")
ANDROID = bool(os.environ.get("TERMUX_VERSION") or "com.termux" in PREFIX or Path("/system/build.prop").exists())
TERMUX = ANDROID and "com.termux" in (PREFIX or os.environ.get("HOME", ""))
NAME = "android" if ANDROID else "linux"

# where the USB bridge puts its pseudo-terminals, named like udev's /dev/serial/by-id
BRIDGE_DIR = DATA / "dev" / "serial" / "by-id"
BY_ID = "/dev/serial/by-id/"


def serial_glob(pattern):
    """Ports matching a /dev/serial/by-id/... pattern. On a phone, the USB bridge's links are searched as well
    (with root, the real /dev/serial/by-id may exist too)."""
    found = sorted(glob.glob(pattern))
    if ANDROID and pattern.startswith(BY_ID):
        found += sorted(p for p in glob.glob(str(BRIDGE_DIR / pattern[len(BY_ID):])) if os.path.exists(p))
    return found


def getprop(key):
    """An Android system property (ro.product.model ...), '' elsewhere."""
    if not ANDROID or not shutil.which("getprop"):
        return ""
    try:
        return subprocess.run(["getprop", key], capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        return ""


def board():
    """The computer's name: "motorola moto g power (2021)" on a phone, the device-tree model on a board."""
    if ANDROID:
        name = f"{getprop('ro.product.manufacturer')} {getprop('ro.product.model')}".strip()
        ver = getprop("ro.build.version.release")
        return (name or "Android phone") + (f" (Android {ver})" if ver else "")
    try:
        return Path("/proc/device-tree/model").read_text().strip("\x00 \n") or "this computer"
    except OSError:
        return "this computer"


def local_ip():
    """This computer's address on the local network ('' when offline). Works without `ip` (Android 10+ hides it)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))   # no packet is sent: only picks the outgoing interface (privacy-scan: ok)
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def termux_api(cmd, *args, timeout=15):
    """Run a Termux:API command (termux-battery-status, termux-usb -l, ...) -> parsed JSON, text, or None.
    Needs the Termux:API app and package (tools/android/install.sh installs both)."""
    if not TERMUX or not shutil.which(cmd):
        return None
    try:
        out = subprocess.run([cmd, *args], capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception:
        return None
    try:
        return json.loads(out)
    except ValueError:
        return out


def can_power_off():
    """May this program reboot or power off the computer? Not on a phone without root."""
    return not ANDROID


def service_manager():
    """'systemd' on a board, 'runit' on a phone (termux-services: sv up/down/restart robotd)."""
    return "runit" if ANDROID else "systemd"


def open_serial(port, baud, **kw):
    """serial.Serial(port, baud, ...). On Android a board is a pseudo-terminal from tools/android/usb_bridge.py and
    Android refuses the modem-line ioctls (DTR/RTS) pyserial makes on open: the bridge already set them on the board."""
    import serial
    if not ANDROID:
        return serial.Serial(port, baud, **kw)

    class PtySerial(serial.Serial):
        def _update_dtr_state(self):
            try:
                super()._update_dtr_state()
            except OSError:
                pass

        def _update_rts_state(self):
            try:
                super()._update_rts_state()
            except OSError:
                pass

    return PtySerial(port, baud, **kw)
