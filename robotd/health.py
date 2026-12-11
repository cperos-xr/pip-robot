"""System status, hardware inventory (self-model vs. what is actually present) and suggestions."""
import glob
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

from .core import ROOT

KNOWN_USB = {
    "05e3:0610": "USB hub (Genesys GL850)",
    "3938:1300": "onn. webcam",
    "1a86:7523": "CH340 serial (CYD display)",
    "33fa:0001": "USB Bluetooth dongle (speaker)",
    "2e8a:0003": "RP2040 in BOOTSEL mode",
}


class SysInfo:
    def __init__(self):
        self._prev = None
        self._net = (False, 0)

    def cpu_pct(self):
        try:
            with open("/proc/stat") as f:
                v = [int(x) for x in f.readline().split()[1:]]
        except OSError:                     # Android hides the whole computer's CPU from apps: robotd's own share then
            return self._own_cpu()
        idle, total = v[3] + v[4], sum(v)
        if not self._prev:
            self._prev = (idle, total)
            return 0.0
        di, dt = idle - self._prev[0], total - self._prev[1]
        self._prev = (idle, total)
        return 100.0 * (1 - di / dt) if dt else 0.0

    def _own_cpu(self):
        t, w = sum(os.times()[:2]), time.monotonic()
        prev, self._own = getattr(self, "_own", None), (t, w)
        if not prev or w == prev[1]:
            return 0.0
        return 100.0 * (t - prev[0]) / (w - prev[1]) / (os.cpu_count() or 1)

    @staticmethod
    def uptime():
        try:
            return int(float(open("/proc/uptime").read().split()[0]))
        except OSError:                     # Android: the time since boot from the clock instead
            return int(time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC)))

    @staticmethod
    def load():
        try:
            return [round(x, 2) for x in os.getloadavg()]
        except (OSError, AttributeError):   # Android: no load average for apps
            return []

    @staticmethod
    def temp():
        try:
            return int(open("/sys/class/thermal/thermal_zone0/temp").read()) / 1000.0
        except OSError:
            return 0.0

    @staticmethod
    def mem():
        m = {}
        for line in open("/proc/meminfo"):
            k, v = line.split(":")
            m[k] = int(v.split()[0])
        return (m["MemTotal"] - m["MemAvailable"]) / 1024, m["MemTotal"] / 1024

    _ips = ({}, 0.0)

    @staticmethod
    def ips():
        """The robot's IPv4 addresses. Cached for 20 s: every web status poll (each open tab, every 2.5 s) used to start
        an `ip` process, which means forking the whole 150 MB robotd."""
        cached, t = SysInfo._ips
        if cached and time.time() - t < 20:
            return dict(cached)
        out = {}
        try:
            txt = subprocess.run(["ip", "-4", "-o", "addr"], capture_output=True, text=True, timeout=2).stdout
            for line in txt.splitlines():
                p = line.split()
                if p[1] != "lo":
                    out[p[1]] = p[3].split("/")[0]
        except Exception:
            pass
        if not out:                         # no `ip` (Android): the address that reaches the network
            from roboos.device import local_ip
            if local_ip():
                out["wlan0"] = local_ip()
        SysInfo._ips = (dict(out), time.time())
        return out

    def internet(self):
        ok, t = self._net
        if time.time() - t > 60:
            try:
                socket.create_connection(("1.1.1.1", 53), timeout=2).close()
                ok = True
            except OSError:
                ok = False
            self._net = (ok, time.time())
        return ok

    def status(self):
        mu, mt = self.mem()
        du = shutil.disk_usage(ROOT)
        return {
            "host": socket.gethostname(), "cpu": round(self.cpu_pct(), 1), "temp": round(self.temp(), 1),
            "mem_used": round(mu), "mem_total": round(mt),
            "disk_used": round(du.used / 1e9, 2), "disk_total": round(du.total / 1e9, 2),
            "load": self.load(),
            "up": self.uptime(), "ips": self.ips(), "net": self.internet(),
        }


def usb_devices():
    devs = []
    for d in glob.glob("/sys/bus/usb/devices/*"):
        try:
            vid = open(d + "/idVendor").read().strip()
            pid = open(d + "/idProduct").read().strip()
        except OSError:
            continue
        if vid == "1d6b":
            continue  # root hubs
        prod = ""
        try:
            prod = open(d + "/product").read().strip()
        except OSError:
            pass
        devs.append({"id": f"{vid}:{pid}", "product": prod, "path": os.path.basename(d),
                     "speed": open(d + "/speed").read().strip() if os.path.exists(d + "/speed") else ""})
    return devs


def phone_inventory(robot):
    """inventory() on a phone (Pip Mobile): the phone's own parts, then what is plugged into it."""
    from roboos import device
    items = []

    def add(name, status, detail, info="", k=""):
        items.append({"n": name, "s": status, "d": detail, "info": info, "k": k})

    st = robot.sys.status()
    ph = getattr(robot, "phone", None)
    caps = ph.page_caps if ph else {}
    temp = f", {st['temp']:.0f}C" if st.get("temp") else ""
    add(f"Phone (brain): {device.board()}", "ok", f"{st['mem_total']} MB{temp}", "Android, Termux. docs/ANDROID.md.", "pi")
    page = bool(ph and ph.screen and ph.screen.connected)
    add("Face page (phone screen)", "ok" if page else "warn", "connected" if page else "not open: http://127.0.0.1:8081/",
        "The face, menu and RoboOS in the phone's browser (roboos/webscreen.py).", "cyd")
    add("Camera (phone)", "ok" if caps.get("cam") else "missing", f"{(robot.cfg.get('phone') or {}).get('camera', 'user')} camera",
        "Runs only while Pip uses it; Chrome asks for permission the first time.", "cam")
    add("Microphone (phone)", "ok" if caps.get("mic") else "missing", "push-to-talk; speech is heard by a cloud model")
    add("Speaker (phone)", "ok" if page else "warn", "the phone's speaker, through the face page", "", "spk")
    imu = robot.imu
    add("Motion sensor (phone)", "ok" if imu.source and time.time() - imu.last < 2 else "missing",
        f"{imu.source or '-'}, {imu.hz:.0f} Hz", f"pitch {imu.pitch:.1f} roll {imu.roll:.1f}. "
        "Tilt, bumps and driving use it; wheelies need an IMU on the motor board.", "imu")
    hd = imu.snapshot()["hdg"]
    add("Compass (phone)", "ok" if hd is not None else "missing",
        f"{hd:.0f} deg, front of the {imu.compass_of}" if hd is not None else "no heading yet",
        "Magnetometer through the face page (Chrome, deviceorientationabsolute). Wave the phone in a figure 8 if it drifts.")
    bt = getattr(robot, "battery", None)
    if bt:
        add("Battery (phone)", {"ok": "ok", "charging": "ok", "low": "warn", "crit": "warn"}.get(getattr(bt, "state", ""), "unknown"),
            bt.short(), "", "power")
    mi = robot.motor
    drv = "board=drv8833" in (mi.fw or "")
    mx = float((robot.cfg.data.get("motor_pwm") or {}).get("max", 100))
    add("RP2040 motor controller" + (" (DRV8833)" if drv else ""), ("ok" if mi.max_ok or mx >= 100 else "warn") if mi.up else "missing",
        (mi.fw or "not plugged in (USB OTG)")[:46] + (f", max {mx:g}%" + ("" if mi.max_ok else " NOT SET") if mx < 100 and mi.up else ""),
        "Through the USB bridge (tools/android/usb_bridge.py). Max = full-power duty for a motor battery above the motors' rating.", "rp")
    enc = mi.enc if drv else None
    if drv:
        fresh = bool(enc) and time.time() - enc["t"] < 2
        add("Wheel encoders (2)", "ok" if fresh else "warn",
            f"A {enc['count'][0]} ({enc['cps'][0]:.0f}/s), B {enc['count'][1]} ({enc['cps'][1]:.0f}/s)" if enc else "no counts yet",
            "Encoder 1 = motor A (GP5/GP6), encoder 2 = motor B (GP7/GP8); ~8200 counts/s at full power.")
    for k, v in (st.get("ips") or {}).items():
        add(f"Network {k}", "ok", v)
    return items


def inventory(robot):
    """Build the device list shown on the dashboard. Status: ok / warn / missing / planned / unknown."""
    from roboos import device
    if device.ANDROID:
        return phone_inventory(robot)
    usb = {d["id"]: d for d in usb_devices()}
    last = robot.store.last_tests()
    items = []

    keys = {"Orange Pi": "pi", "USB hub": "hub", "Webcam": "cam", "Touch display": "cyd", "RP2040": "rp", "L293D": "l293",
            "PCF8574": "pcf", "MPU-6050": "imu", "Speaker": "spk", "Battery": "power", "PCA9685": "pca", "Motors": "motors",
            "Servos": "servos", "Wheels": "wheels", "CYD CN1": "i2c", "Pi speaker": "pispk"}

    def add(name, status, detail, info=""):
        k = next((v for kk, v in keys.items() if name.startswith(kk)), "")
        items.append({"n": name, "s": status, "d": detail, "info": info, "k": k})

    st = robot.sys.status()
    add("Orange Pi Zero (brain)", "ok", f"H2+ 512MB, {st['temp']:.0f}C, load {(st['load'] or ['?'])[0]}",
        "Allwinner H2+, Armbian. I2C bus 0 on header pins 3/5 at 25 kHz.")
    add("USB hub", "ok" if "05e3:0610" in usb else "missing", "Genesys 05e3:0610 on main USB port")
    cam_ok = "3938:1300" in usb and robot.cam.present
    add("Webcam", "ok" if cam_ok else "missing", "onn. 3938:1300 /dev/video0, up to 2592x1944 + mic")
    ci = robot.cyd.info
    add("Touch display (CYD)", "ok" if robot.cyd.up else ("warn" if "1a86:7523" in usb else "missing"),
        f"{ci.get('fw', '?')} {ci.get('ver', '')} {ci.get('panel', '')[:7]}".strip(),
        f"ESP32 CH340 at 921600 baud. Heap {ci.get('heap', '?')}. Images sent {robot.cyd.stats['tx_img']}.")
    mi = robot.motor
    add("RP2040 motor controller", "ok" if mi.up else "missing", (mi.fw or "no answer")[:46],
        "Header-13 USB. Firmware rp2040_motor_usb with 500 ms failsafe.")
    add("L293D 8-motor board", "unknown", "cperos-xr/l293d - cannot self-test without motors",
        "Motor n: fwd GPIO 2(n-1), rev GPIO 2(n-1)+1 on the RP2040.")
    cydbus = robot.cyd_bus()
    e = robot.i2c.err_pct()
    if robot.pi_i2c:
        add("Pi I2C bus 0", "ok" if e < 0.5 else "warn", f"{e:.1f}% raw errors (retried), 25 kHz",
            "Errors are hidden by retries. Reseat wires or move sensors to CYD CN1 if this stays high.")
    else:
        add("Pi I2C bus 0", "planned", "wired (header pins 3/5), nothing connected yet - free for future sensors")
    where = "CYD CN1" if "0x20" in cydbus else "Pi bus 0"
    pcf = robot.devices_seen.get(0x20)
    add("PCF8574 I/O expander", "ok" if pcf else "missing", f"0x20 on {where}, 8 quasi-bidirectional pins",
        f"Last read: {format(robot.pcf.last, '08b') if robot.pcf.last is not None else '-'}")
    imu = robot.imu
    imu_st = "ok" if imu.source and time.time() - imu.last < 2 else ("warn" if robot.devices_seen.get(0x68) else "missing")
    add("MPU-6050 IMU (GY-521)", imu_st, f"0x68 via {imu.source or '-'}, {imu.hz:.0f} Hz",
        f"pitch {imu.pitch:.1f} roll {imu.roll:.1f}; leveled={robot.cfg['imu']['leveled']}; power-loss resets since start: {imu.resets}")
    if cydbus:
        ce = robot.imu.cyd_err
        add("CYD CN1 I2C bus", "ok" if ce < 1 else "warn", "IO27 SDA / IO22 SCL, found " + " ".join(cydbus) + (f", {ce:.1f}% read errors" if robot.imu.source == "cyd" else ""))
    spk = last.get("cyd_tone")
    add("Speaker / earpiece", ("ok" if spk["ok"] else "warn") if spk else "unknown",
        "CYD DAC GPIO26 -> amp" + ("" if spk else " - run Tests > Speaker"))
    from .voice import PI_CARD, _playback_cards
    ps = last.get("speaker_pi")
    if PI_CARD not in _playback_cards():
        add("Pi speaker (line out)", "missing", "analog-codec overlay is off")
    elif not robot.voice.cfg().get("pi_speaker", True):
        add("Pi speaker (line out)", "planned", "no speaker connected; line out ready on 13-pin pins 7+8")
    else:
        vo = robot.voice.cfg()
        add("Pi speaker (line out)", ("ok" if ps["ok"] else "warn") if ps else "unknown",
            f"13-pin pins 7+8, volume {vo['pi_volume']}/31" + (", voice uses it" if robot.voice.output_device()[0] == "pi" else "")
            + ("" if ps else " - run Tests > Orange Pi speaker"))
    for k, v in st["ips"].items():
        add(f"Network {k}", "ok", v)
    bt = getattr(robot, "battery", None)
    if bt:
        add("Battery (3S3P, INA219 0x40)", {"ok": "ok", "charging": "ok", "low": "warn", "crit": "warn", "external": "warn"}.get(bt.state, "missing"),
            bt.short(), "Nine 260 mAh vape cells as 3S3P (780 mAh) + 3S protection board; INA219 on Pi I2C bus 0 measures the "
            "whole robot. Settings > Battery; black box in data/battery/*.csv.")
    tof = getattr(robot, "tof", None)
    if tof and (tof.present or "0x29" in robot.cyd_bus()):
        add("Distance sensor (VL53L1X ToF, 0x29)", "ok" if tof.status()["streaming"] else "warn",
            tof.ahead_text() or ("waiting for readings" if tof.present else "needs screen firmware 0.9.4"),
            "Laser distance sensor front centre, ~10 cm up, on the screen's CN1 bus. Stops forward driving near "
            "obstacles; GET /api/tof.")
    wh = robot.cfg.data.get("wheels") or {}
    if wh.get("left") and wh.get("right"):
        add("Wheel motors (2)", "ok", f"left = motor {wh['left']['ch']}, right = motor {wh['right']['ch']}; "
            + ("enabled" if robot.cfg["motors_enabled"] else "locked"),
            f"Wheels test {wh.get('tested', '')}: they turn from {wh['left']['min_duty'] * 100 // 127}% power (wheels up). "
            "Motor power: 7.4 V airsoft battery on the L293D board's EXT VOLTAGE terminal (unplug when not driving).")
    else:
        add("Wheel motors (2)", "unknown", "on U5; run Tests > Wheel setup (needs you)",
            "Fitted by the owner 2026-11-08. Motor power: 7.4 V airsoft battery on the EXT VOLTAGE terminal.")
    pir = getattr(robot, "pir", None)
    add("PIR motion sensor", ("ok" if pir.ok else "warn") if pir else "unknown",
        (pir.describe() if pir else "not started") + " - Pi pin 7 (PA6), VCC 5 V",
        "White dome; its 2 knobs set sensitivity and hold time. Cup test 2026-11-08: silent when covered, detects waving. "
        "On 3.3 V it triggered itself, so keep VCC on 5 V.")
    for n in ("PCA9685 servo driver", "Servos"):
        add(n, "planned", "not installed yet")
    known = set(KNOWN_USB) | {"2e8a:000a", "2e8a:00c0", "2e8a:f00a"}
    for vid, d in usb.items():
        if vid not in known and not vid.startswith("2e8a:"):
            add(f"Unknown USB {vid}", "warn", d["product"] or "unrecognised device", "New hardware? The robot does not know this one yet.")
    return items


def ideas(robot):
    out = []
    last = robot.store.last_tests()

    def idea(i, title, detail, p="info", action=False):
        out.append({"id": i, "title": title, "detail": detail, "p": p, "action": action})

    e = robot.i2c.err_pct()
    if e > 1 and robot.pi_i2c:
        idea("i2c_wiring", f"I2C bus is noisy ({e:.0f}% raw errors)",
             "Retries keep it working, but: push all jumpers in firmly, power the PCF8574 from 3.3V (pin 1), share GND, "
             "keep I2C wires short and away from USB cables. Or move the sensors to the CYD CN1 port.", "high")
    if robot.imu.resets:
        idea("imu_power", f"My IMU lost power {robot.imu.resets} times",
             "The MPU-6050 keeps waking up in its power-on state, so its supply is dropping out. Check the GY-521 VCC and GND "
             "jumpers (and the PCF8574 it is chained through). Pushing them in firmly or using the CYD CN1 cable should fix it.", "high")
    if not robot.cfg["imu"]["leveled"]:
        idea("imu_level", "Teach me which way is level",
             "Put the robot on a flat surface, open IMU and tap LEVEL. Then tap GYRO 0 while it is still.", "med")
    for t, name in (("cyd_colors", "screen colours"), ("cyd_touch", "touch accuracy"), ("cyd_tone", "speaker")):
        if t not in last:
            idea("run_" + t, f"Check my {name}", f"Open Tests and run '{name}' so I know it works.", "med")
    if not robot.service_enabled():
        idea("autostart", "Start my software automatically at boot?",
             "Installs and enables the robotd systemd service so the face and dashboard come up after every boot.", "med", True)
    if robot.motor.up:
        idea("motors_next", "Motor controller ready",
             "Two wheels are on U5. Next: lift the wheels off the ground; after you approve I pulse each channel briefly to learn "
             "which wheel it is and which way is forward.")
    idea("pca9685", "Add the PCA9685 servo board", "Address 0x40 on the same I2C bus; servos need their own 5-6V supply.")
    idea("self_view", "Let me see my own body",
         "Detach the brain unit (Pi + hub + camera) and point the camera at the robot; I can learn what my parts look like.")
    idea("agent", "Give me a thinking brain",
         "Connect an LLM agent (Claude API, or Hermes on a bigger computer) through my HTTP API for conversation and self-programming.")
    return out
