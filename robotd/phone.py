"""Pip Mobile: robotd on an Android phone (Termux) instead of a small Linux board. docs/ANDROID.md tells the story.

What the phone lends the robot, and how:
  - face + touchscreen: a web page in the phone's browser (roboos/webscreen.py + roboos/web/), speaking the CYD's
    protocol, so self.r.cyd works as with a real screen. A real CYD on USB still works: config phone.web_screen false.
  - camera: the page's camera (front camera = the face side by default), as PhoneCamera below
  - microphone: the page's microphone, while the robot listens (Voice.listen asks mic_stream())
  - motion sensor: the page sends it as the CYD's "imu_raw" messages, so robotd/sensors.py needs no change
  - battery: the phone's own battery (the page reports it; Termux:API termux-battery-status as a fallback)
  - USB boards (the motor board, a CYD): tools/android/usb_bridge.py turns each into a pseudo-terminal with a
    Linux-style name in data/dev/serial/by-id/ (roboos.device.serial_glob looks there). UsbWatch starts a bridge for
    every board that is plugged in; Android asks the owner once per plug-in ("Allow Termux:API to access ...?").

Settings (data/config.json, section "phone"): web_screen (true on Android), web_host ("127.0.0.1"), web_port (8081),
camera ("user" = front, "environment" = back), usb_watch (true), open_face (true: open the face page at start).
"""
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time

from PIL import Image

from roboos import device
from roboos.webscreen import WebScreen

from .battery import HIST_EVERY, Battery
from .camera import Camera
from .core import DATA, ROOT

DEFAULTS = {"web_screen": True, "web_host": "127.0.0.1", "web_port": 8081, "camera": "user", "usb_watch": True,
            "open_face": True}
USB_DIR = DATA / "dev" / "usb"            # one JSON file per running bridge (written by usb_bridge.py)


class Phone:
    def __init__(self, robot):
        self.r = robot
        c = self.cfg()
        self.screen = None
        if c["web_screen"]:
            self.screen = WebScreen(robot.log, host=c["web_host"], port=int(c["web_port"])).start()
            robot.cyd.web = self.screen
            robot.cam = PhoneCamera(robot.cfg, robot.log, self)
        self.usb = UsbWatch(robot) if device.TERMUX and c["usb_watch"] else None
        robot.bus.on("cyd:phone", self._on_phone)
        self.caps = {}

    def cfg(self):
        c = self.r.cfg.data.setdefault("phone", {})
        for k, v in DEFAULTS.items():
            c.setdefault(k, v)
        return c

    def start(self):
        if self.usb:
            self.usb.start()
        if self.screen and self.cfg()["open_face"] and device.TERMUX:
            threading.Thread(target=self._open_face, daemon=True, name="open-face").start()

    def _open_face(self):
        """Open the face page in the phone's browser once per phone boot (not at every robotd restart: the tab that
        is already open reconnects by itself, and the owner may be using the phone for something else)."""
        boot = int(time.time() - time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC)))
        mark = DATA / "dev" / "face_opened_boot"
        try:
            if abs(int(mark.read_text()) - boot) < 120:
                return
        except (OSError, ValueError):
            pass
        time.sleep(15)                       # a tab from before a robotd restart reconnects within a few seconds
        if self.screen.connected:
            return
        url = f"http://127.0.0.1:{self.screen.port}/"
        # the same application id each time: Chrome reuses its tab instead of opening a new one
        cmd = ["am", "start", "-a", "android.intent.action.VIEW", "-d", url, "--es", "com.android.browser.application_id",
               "dev.robot.face"]
        try:
            subprocess.run(cmd if shutil.which("am") else ["termux-open-url", url], capture_output=True, timeout=20)
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text(str(boot))
            self.r.log(f"opened the face page: {url}")
        except Exception as e:
            self.r.log(f"could not open the face page ({e}): open {url} in the browser", "warn")

    def _on_phone(self, m):
        for k, v in m.items():
            if k != "t":
                self.caps[k] = v
        b = m.get("batt")
        if b and hasattr(self.r, "battery") and hasattr(self.r.battery, "on_phone"):
            self.r.battery.on_phone(b)
        if m.get("mic_info"):
            self.r.log(f"phone mic: {m['mic_info']}", persist=False)
        for k in ("cam_error", "mic_error"):
            if m.get(k):
                self.r.log(f"phone {k.split('_')[0]}: {m[k]} (allow it in the browser's site settings)", "warn")

    # ---- for Voice
    @property
    def page_caps(self):
        """What the connected page said it can do (its hello's "phone" part), {} without a page."""
        if not (self.screen and self.screen.connected):
            return {}
        return dict(self.r.cyd.info.get("phone") or {}, **{k: v for k, v in self.caps.items() if k in ("audio",)})

    def mic_ready(self):
        return bool(self.page_caps.get("mic"))

    def mic_stream(self, rate):
        """Start the page's microphone: a MicStream (read(n) -> bytes, close())."""
        return self.screen.mic(rate)

    def battery_class(self):
        return PhoneBattery


class PhoneCamera(Camera):
    """The camera of the phone, through the face page: live frames for vision and the web app, stills for photos."""

    def __init__(self, cfg, log, phone):
        super().__init__(cfg, log)
        self.phone = phone
        self.screen = phone.screen
        self.screen.on_frame = self._on_frame
        self._live = False

    @property
    def present(self):
        return bool(self.phone.page_caps.get("cam"))

    def facing(self):
        return self.phone.cfg().get("camera", "user")

    def _on_frame(self, jpeg):
        if not self._live:
            return
        with self.frame_cv:
            self.latest, self.latest_t = jpeg, time.time()
            self.frame_cv.notify_all()

    def _spawn_live(self):
        if self._live:
            return
        c = self.cfg["camera"]
        self._live = True
        self.screen.camera(True, c["live_w"], c["live_h"], c["live_fps"], self.facing())

    def _kill_live(self):
        if self._live:
            self._live = False
            self.screen.camera(False)

    def still(self, w=None, h=None, skip=6):
        c = self.cfg["camera"]
        w, h = w or c["still_w"], h or c["still_h"]
        if self.privacy:
            raise RuntimeError("the camera is switched off (privacy mode) - the owner can turn it back on")
        if not self.screen.connected:
            raise RuntimeError("the phone's face page is not open, so there is no camera")
        jpeg = self.screen.still(w, h, self.facing())
        if not jpeg:
            raise RuntimeError("the phone's camera gave no picture (allow the camera for the face page)")
        img = Image.open(io.BytesIO(jpeg))
        img.load()
        return img


class PhoneBattery(Battery):
    """The phone's own battery (the brain's battery). A motor pack is not measured here (no INA219 on a phone)."""

    def __init__(self, robot):
        super().__init__(robot)
        self.charging = False
        self.temp = None
        self._phone_t = 0.0

    def setup(self):
        self.ok, self.err = True, ""
        return True

    def _apply(self, pct, charging, volts=None, temp=None):
        if pct is None:
            return
        self.pct = float(pct)
        self.charging = bool(charging)
        if volts:
            self.v = volts / 1000.0 if volts > 100 else float(volts)
        if temp is not None:
            self.temp = temp
        warn = float(self.cfg().get("warn_pct", 20))
        self.state = "charging" if charging else "crit" if self.pct <= 10 else "low" if self.pct <= warn else "ok"

    def on_phone(self, b):
        """From the face page: {"pct": 0..100, "charging": bool}."""
        self._phone_t = time.time()
        self._apply(b.get("pct"), b.get("charging"))
        self._push()

    def _termux(self):
        d = device.termux_api("termux-battery-status")
        if isinstance(d, dict):
            plugged = d.get("plugged") not in (None, "", "UNPLUGGED")
            self._apply(d.get("percentage"), plugged or d.get("status") in ("CHARGING", "FULL"), d.get("voltage"),
                        d.get("temperature"))

    def run(self):
        self.setup()
        last_api = 0.0
        said = set()
        while True:
            now = time.time()
            if now - self._phone_t > 90 and now - last_api > 60:     # no word from the page lately: ask Android
                last_api = now
                self._termux()
            if self.pct is not None:
                if now - self._last_hist >= HIST_EVERY:
                    self._last_hist = now
                    self.hist.append((int(now), round(self.v, 3), 0, round(self.pct, 1)))
                if self.state in ("low", "crit") and self.state not in said:
                    said.add(self.state)
                    self.r.log(f"phone battery {self.pct:.0f}%: please charge me", "warn")
                    try:
                        self.r.voice.speak(f"My battery is at {self.pct:.0f} percent. Please charge me.")
                    except Exception:
                        pass
                if self.state in ("ok", "charging"):
                    said.clear()
            self._push()
            time.sleep(5)

    def label(self):
        return "" if self.pct is None else f"{self.pct:.0f}%"

    def time_left(self):
        return None

    def short(self):
        if self.pct is None:
            return "phone battery: no reading yet (open the face page, or install Termux:API)"
        s = f"phone battery {self.pct:.0f}%" + (", charging" if self.charging else "")
        return s + (" - LOW" if self.state == "low" else " - CRITICAL" if self.state == "crit" else "")

    def status(self, hist=False):
        try:
            d = super().status(hist)
        except Exception:
            d = {"history": list(self.hist)} if hist else {}
        d.update({"ok": True, "state": self.state, "pct": None if self.pct is None else round(self.pct),
                  "volts": round(self.v, 3), "charging": self.charging, "temp_c": self.temp,
                  "sensor": "the phone's own battery", "phone": True})
        return d


class UsbWatch(threading.Thread):
    """Starts tools/android/usb_bridge.py for every USB board plugged into the phone (through termux-usb, which
    holds Android's permission). Bridges outlive robotd restarts, so a restart needs no new permission."""

    def __init__(self, robot):
        super().__init__(daemon=True, name="usb-watch")
        self.r = robot
        self.asked = {}                 # device path -> time we last asked Android for it
        self.procs = {}                 # device path -> the termux-usb still waiting for the owner's answer
        self.seen = set()

    def bridges(self):
        """{device path: info} of the bridges that are running."""
        out = {}
        for f in USB_DIR.glob("*.json"):
            try:
                d = json.loads(f.read_text())
                os.kill(int(d["pid"]), 0)
                out[d["device"]] = d
            except (OSError, ValueError, KeyError):
                f.unlink(missing_ok=True)
        return out

    def run(self):
        USB_DIR.mkdir(parents=True, exist_ok=True)
        bridge = ROOT / "tools" / "android" / "usb_bridge.py"
        while True:
            try:
                devs = device.termux_api("termux-usb", "-l", timeout=20)
                devs = devs if isinstance(devs, list) else []
                running = self.bridges()
                for path in devs:
                    if path in running:
                        continue
                    if time.time() - self.asked.get(path, 0) < 60:  # asked lately (the owner may have said no)
                        continue
                    pr = self.procs.get(path)
                    if pr and pr.poll() is None:                    # Android's question is still on the screen
                        continue
                    self.asked[path] = time.time()
                    self.r.log(f"USB device {path}: starting the USB bridge (Android may ask to allow Termux:API)")
                    cmd = f"{sys.executable} {bridge} --root {ROOT} --device {path}"
                    self.procs[path] = subprocess.Popen(["termux-usb", "-r", "-e", cmd, path], stdin=subprocess.DEVNULL,
                                     stdout=open(DATA / "dev" / "usb_bridge.log", "ab"), stderr=subprocess.STDOUT,
                                     start_new_session=True)
                for path in set(running) - set(devs):
                    self.r.log(f"USB device {path} is gone")
                gone = self.seen - set(devs)
                for path in gone:
                    self.asked.pop(path, None)
                self.seen = set(devs)
            except Exception as e:
                self.r.log(f"USB watch: {e!r}", "warn", persist=False)
            time.sleep(4)
