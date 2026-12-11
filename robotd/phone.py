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
            "open_face": True, "camera_rotate": "auto"}   # camera: user (screen side) | environment (back)
# camera_rotate: "auto" = the face page turns the picture by its motion sensor (screen.js camTurn), or 0 / 180 fixed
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

    def reversed(self):
        drive = getattr(self.phone.r, "drive", None)
        return bool(drive and drive.reverse)

    def facing(self):
        """Driving in reverse (drive.set_mode): the selfie camera looks where the robot goes."""
        return "user" if self.reversed() else self.phone.cfg().get("camera", "user")

    def mirror(self):
        """The selfie camera is mirrored like a selfie, except as the driving view (left must stay left)."""
        return self.facing() == "user" and not self.reversed()

    def refresh(self):
        """Switch a running live stream to the camera facing() picks now (the page reopens it)."""
        if self._live:
            c = self.cfg["camera"]
            self.screen.camera(True, c["live_w"], c["live_h"], c["live_fps"], self.facing(), self.rot(), self.mirror())

    def rot(self):
        """"auto" (default): the page turns the picture when its motion sensor says the phone is upside down for the way
        Android shows the page (2026-12-10: a fixed 180 went wrong whenever Android rotated the page by itself).
        0 / 180: fixed, for a phone whose motion sensor cannot be trusted."""
        v = self.phone.cfg().get("camera_rotate", "auto")
        if v in ("auto", None, ""):
            return "auto"
        return 180 if int(v) % 360 == 180 else 0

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
        self.screen.camera(True, c["live_w"], c["live_h"], c["live_fps"], self.facing(), self.rot(), self.mirror())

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
        jpeg = self.screen.still(w, h, self.facing(), rot=self.rot())
        if not jpeg:
            raise RuntimeError("the phone's camera gave no picture (allow the camera for the face page)")
        img = Image.open(io.BytesIO(jpeg))
        img.load()
        return img


class PhoneBattery(Battery):
    """Two batteries. The phone's own (the brain's battery) always; and, when the motor board answers BATT (firmware 0.9.3+,
    an INA219 in the + wire of the motor pack on GP12/GP9), the motor pack too: then this is the full Battery of the Pi
    robot (level from counting charge + voltage, current for bump.py, warnings, black box, pack profiles, Settings) with
    the motor board as its sensor. The phone's own level stays in `phone_pct` and keeps its own low warning.
    Without the sensor, or with the pack unplugged (USB power only), the top bar shows the phone as before.
    The pack never shuts the phone down: when it is empty the wheels just lose power."""

    def __init__(self, robot):
        super().__init__(robot)
        self.charging = False
        self.temp = None
        self.phone_pct = None
        self.phone_v = 0.0
        self.pack_mode = False           # the motor pack is measured and shown
        self._phone_t = 0.0
        self._last_upd = 0.0
        self._pack_fails = 0

    def setup(self):
        self.ok, self.err = True, ""
        return True

    # ------------------------------------------------------------------ the phone's own battery
    def _phone_state(self):
        if self.phone_pct is None:
            return "unknown"
        warn = float(self.cfg().get("warn_pct", 20))
        return "charging" if self.charging else "crit" if self.phone_pct <= 10 else "low" if self.phone_pct <= warn else "ok"

    def _apply(self, pct, charging, volts=None, temp=None):
        if pct is None:
            return
        self.phone_pct = float(pct)
        self.charging = bool(charging)
        if volts:
            self.phone_v = volts / 1000.0 if volts > 100 else float(volts)
        if temp is not None:
            self.temp = temp
        if self.pack_mode:
            return
        self.pct = self.phone_pct
        self.v = self.phone_v or self.v
        self.state = self._phone_state()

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

    # ------------------------------------------------------------------ the motor pack (INA219 on the motor board)
    def _ask_board(self):
        """-> (volts at the load side, amps) or None. BATT answers 'BATT <V> <mA>' (firmware 0.9.3+)."""
        m = self.r.motor
        if not m.up:
            return None
        try:
            parts = (m.cmd("BATT", 0.5) or "").split()
            if len(parts) == 3 and parts[0] == "BATT":
                return float(parts[1]), float(parts[2]) / 1000.0
        except (ValueError, OSError):
            pass
        return None

    def _enter_pack(self):
        self.pack_mode = True
        self.ok, self.err = True, ""
        self.pct, self.state, self._prev, self._learn = None, "unknown", None, None
        self._check_pack = True
        self.r.log("battery: motor pack measured by the INA219 on the motor board")

    def _leave_pack(self, why):
        if not self.pack_mode:
            return
        self.pack_mode = False
        self.i = self.i_avg = 0.0
        self.i_fast = None
        self.pct, self.state = None, "unknown"
        self._apply(self.phone_pct, self.charging)
        self.r.log(f"battery: {why} - showing the phone's battery")
        self._push(force=True)

    def _pack_tick(self, now, fast):
        got = self._ask_board()
        if got is None:
            self._pack_fails += 1
            if self._pack_fails >= 5:
                self._leave_pack("motor board gave no INA219 reading")
                self._pack_fails = 0
            return
        self._pack_fails = 0
        v_load, amps = got
        v = v_load + amps * float(self.cfg()["shunt_ohm"])      # the INA219 reads after the shunt: add its drop
        if v < max(2.0, 1.8 * self.pack()["series"]):           # no motor pack (USB only): the INA219 reads about 0 V
            self._leave_pack("no motor pack voltage")
            return
        if not self.pack_mode:
            self._enter_pack()
            self._last_upd = now
        self.i_fast, self.fast_t = amps, now
        if fast and now - self._last_upd < 1.0:
            return                                              # 10 Hz current for bump.py; the model runs once a second
        dt = min(5.0, now - self._last_upd)
        self._last_upd = now
        self.update(v, amps, dt, now)

    def _shutdown_countdown(self):
        self.r.log(f"motor pack empty ({self.v:.2f} V): the wheels will lose power soon; the phone keeps running", "warn")
        self._shutdown_pending = False
        self._cancelled_at = time.time()

    # ------------------------------------------------------------------ loop
    def run(self):
        self.setup()
        last_api = last_pack = last_phone = 0.0
        said = set()
        while True:
            now = time.time()
            fast = self.pack_mode and now < self.fast_until
            if now - last_pack >= (0.1 if fast else 1.0 if self.pack_mode else 5.0):
                last_pack = now
                self._pack_tick(now, fast)
            if now - last_phone >= 5.0:
                last_phone = now
                if now - self._phone_t > 90 and now - last_api > 60:     # no word from the page lately: ask Android
                    last_api = now
                    self._termux()
                if self.phone_pct is not None:
                    if not self.pack_mode and now - self._last_hist >= HIST_EVERY:
                        self._last_hist = now
                        self.hist.append((int(now), round(self.v, 3), 0, round(self.phone_pct, 1)))
                    st = self._phone_state()
                    if st in ("low", "crit") and st not in said:
                        said.add(st)
                        self.r.log(f"phone battery {self.phone_pct:.0f}%: please charge me", "warn")
                        try:
                            self.r.voice.speak(f"My {'phone ' if self.pack_mode else ''}battery is at {self.phone_pct:.0f} percent. Please charge me.")
                        except Exception:
                            pass
                    if st in ("ok", "charging"):
                        said.clear()
                if not self.pack_mode:
                    self._push()
            time.sleep(0.1 if fast else 0.25)

    # ------------------------------------------------------------------ what the rest of the robot sees
    def screen_msg(self):
        """The top bar: the motor pack (p, s, txt) and, next to it, the phone's own battery (p2, s2, txt2) once the pack is
        measured. Without a sensor it is just the phone, as before."""
        m = super().screen_msg()
        if self.pack_mode and self.phone_pct is not None and m.get("s") != "none":
            m["p2"] = int(round(self.phone_pct))
            m["s2"] = {"ok": "ok", "low": "low", "crit": "crit", "charging": "chg"}.get(self._phone_state(), "none")
            m["txt2"] = f"{self.phone_pct:.0f}%"
        return m

    def label(self):
        if self.pack_mode:
            return super().label()
        return "" if self.pct is None else f"{self.pct:.0f}%"

    def time_left(self):
        return super().time_left() if self.pack_mode else None

    def short(self):
        if self.pack_mode:
            ph = f"; phone {self.phone_pct:.0f}%" + (" charging" if self.charging else "") if self.phone_pct is not None else ""
            return "motor " + super().short() + ph
        if self.pct is None:
            return "phone battery: no reading yet (open the face page, or install Termux:API)"
        s = f"phone battery {self.pct:.0f}%" + (", charging" if self.charging else "")
        return s + (" - LOW" if self.state == "low" else " - CRITICAL" if self.state == "crit" else "")

    def status(self, hist=False):
        try:
            d = super().status(hist)
        except Exception:
            d = {"history": list(self.hist)} if hist else {}
        d.update({"charging": self.charging, "temp_c": self.temp, "phone": True, "phone_pct": None if self.phone_pct is None else round(self.phone_pct),
                  "pack_measured": self.pack_mode})
        if self.pack_mode:
            d["sensor"] = "INA219 on the motor board (GP12 SDA, GP9 SCL), motor pack"
        else:
            d.update({"ok": True, "state": self.state, "pct": None if self.pct is None else round(self.pct),
                      "volts": round(self.v, 3), "sensor": "the phone's own battery"})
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
