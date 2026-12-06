"""Laser distance sensor (VL53L1X "TOF400", I2C 0x29 on the screen board's CN1 bus; owner added it 2026-11-18).

The screen firmware (0.9.4+) ranges continuously and sends {"t":"tof","mm","st","sig","amb"} lines while robotd has
asked with {"t":"tof_cfg","on":true}. This module turns them into one number Pip can trust: the distance straight
ahead, or None when it does not know (no sensor, stale data, nose tipped up or down).

Uses:
- guard(): the driving safety reflex. Drive.out() calls it for every wheel command; forward power is scaled down
  near an obstacle and cut at the stop distance (turning and reversing are never limited).
- ahead_text(): one phrase for the brain's context line.
- scan(): spin once in place, recording distance against the gyro heading -> a 12-sector picture of the room.
- Wheelies refuse to start with a wall close in front (wheelie.missing()).

Mounted front centre, about 10 cm above the floor, looking straight ahead. Its cone (27 deg with the full 16x16
SPAD window) reaches the floor about 40 cm out; if the floor shows up as an obstacle, narrow the window
(config tof.roi_w / roi_h / roi_c, POST /api/tof {"cmd": "cfg", ...}).
"""
import statistics
import threading
import time
from collections import deque

DEFAULTS = {
    "enabled": True,     # ask the screen to stream readings
    "hz": 20,            # readings per second (1-40)
    "khz": 100,          # screen's CN1 I2C bus clock (10-400); slower forgives long wires (also the PCF8574's bus)
    "mode": 2,           # 0 short (to 1.3 m, best in sunlight), 1 medium (3 m), 2 long (4 m)
    "roi_w": 16, "roi_h": 16, "roi_c": 199,   # SPAD window: 16x16 = the whole 27 deg cone, 199 = centre
    "offset_mm": 0,      # added to every reading (the sensor sits behind the bumper line: make it negative)
    "guard": True,       # the driving safety reflex
    "stop_cm": 12,       # forward power is cut at this distance (plus the speed margin)
    "slow_cm": 30,       # ... and starts to be scaled down this far before the stop distance
    "speed_margin_cm": 10,   # extra stop distance at full power (the robot coasts and the reading is ~0.1 s old)
    "max_tilt": 20,      # beyond this pitch the sensor is looking at the floor or ceiling: ignore it
    "wheelie_clear_cm": 35,  # no wheelie kick with something closer than this in front
}

# VL53L1X range_status values
ST_VALID = (0,)                    # RangeValid
ST_NOTHING = (2, 4, 7, 255)        # signal fail / out of bounds / wrap-around / no update: nothing within range
ST_NAMES = {0: "ok", 1: "sigma fail", 2: "signal fail", 3: "min range clipped", 4: "out of bounds", 5: "hardware fail",
            6: "no wrap check", 7: "wrap target", 9: "crosstalk", 10: "sync", 13: "min range fail", 255: "none"}
FAR_MM = 9999                      # "nothing seen" as a distance


class Tof:
    def __init__(self, robot):
        self.r = robot
        c = robot.cfg.data.setdefault("tof", {})
        for k, v in DEFAULTS.items():
            c.setdefault(k, v)
        self.present = False         # the screen found a VL53L1X
        self.state = {}              # last tof_state from the screen
        self.hist = deque(maxlen=400)  # (t, mm or None, st, sig)
        self.last = 0.0
        self.mm = None               # last raw reading
        self.st = None
        self.n = 0
        self._rate = (time.time(), 0)
        self.hz = 0.0
        self._scan = None            # list of (yaw, mm) while scan() is spinning
        self.blocked_at = 0.0        # when guard() last cut forward power
        self.blocked_mm = None
        self._last_log = 0.0
        robot.bus.on("cyd:tof", self.on_reading)
        robot.bus.on("cyd:tof_state", self.on_state)

    def cfg(self):
        return self.r.cfg["tof"]

    # ------------------------------------------------------------------ link to the screen
    def on_hello(self, i2c):
        """Screen (re)started or rescanned its bus: start streaming if it has the sensor."""
        if i2c.get("tof") is None:               # screen firmware older than 0.9.4 cannot read it
            self.present = False
            if "0x29" in (i2c.get("found") or []):
                self.r.log("ToF: 0x29 is on the screen bus, but this screen firmware cannot read it (needs 0.9.4)")
            return
        self.present = bool(i2c["tof"])
        if self.present:
            self.r.log("ToF: VL53L1X distance sensor found on the screen bus")
            self.apply()

    def apply(self, init=False):
        c = self.cfg()
        msg = {"t": "tof_cfg", "on": bool(c["enabled"]), "hz": int(c["hz"]), "mode": int(c["mode"]), "khz": int(c["khz"]),
               "roi_w": int(c["roi_w"]), "roi_h": int(c["roi_h"]), "roi_c": int(c["roi_c"])}
        if init:
            msg["init"] = True
        self.r.cyd.send(msg)

    def bus_test(self, n=100):
        """Screen reads the sensor's model id n times: how many answers were right (bus quality)."""
        r = self.r.cyd.request({"t": "tof_cfg", "test": int(n)}, "tof_state", 5.0)
        if r:
            self.on_state(r)
        return {"n": (r or {}).get("bus_n"), "good": (r or {}).get("bus_good"), "khz": (r or {}).get("khz"), "screen": r}

    def on_state(self, m):
        self.state = {k: v for k, v in m.items() if k != "t"}
        self.present = bool(m.get("ok"))

    def on_reading(self, m):
        now = time.time()
        st = int(m.get("st", 255))
        mm = m.get("mm")
        if st in ST_VALID and mm is not None:
            mm = max(0, int(mm) + int(self.cfg()["offset_mm"]))
        elif st in ST_NOTHING:
            mm = FAR_MM
        else:
            mm = None                # a reading it is unsure about: neither near nor far
        self.mm, self.st, self.last = mm, st, now
        self.present = True
        self.hist.append((now, mm, st, m.get("sig")))
        self.n += 1
        t0, n0 = self._rate
        if now - t0 >= 2:
            self.hz, self._rate = round((self.n - n0) / (now - t0), 1), (now, self.n)
        if self._scan is not None and mm is not None:
            self._scan.append((self.r.imu.yaw, mm))

    # ------------------------------------------------------------------ what it sees
    def tilted(self):
        return abs(self.r.imu.pitch) > float(self.cfg()["max_tilt"])

    def ahead_mm(self, window=0.2):
        """Distance straight ahead in mm (FAR_MM = nothing within range), or None when unknown."""
        now = time.time()
        if not self.present or now - self.last > 0.4 or self.tilted():
            return None
        vals = [h[1] for h in list(self.hist)[-3:] if now - h[0] <= window and h[1] is not None]
        if not vals:
            return None
        return int(statistics.median_low(vals)) if len(vals) == 3 else min(vals)   # 3: one odd reading is ignored; fewer: the nearer one

    def ahead_text(self):
        d = self.ahead_mm()
        if d is None:
            return ""
        if d >= FAR_MM:
            return "nothing within 4 m straight ahead"
        return f"{d / 10:.0f} cm of space straight ahead"

    # ------------------------------------------------------------------ driving safety reflex
    def guard(self, left, right):
        """Wheel powers (+ = forward) -> powers with the forward part limited near an obstacle."""
        c = self.cfg()
        fwd, turn = (left + right) / 2, (left - right) / 2
        if not c["guard"] or fwd <= 0:
            return left, right
        d = self.ahead_mm()
        if d is None or d >= FAR_MM:
            return left, right
        stop = (float(c["stop_cm"]) + float(c["speed_margin_cm"]) * min(1.0, fwd / 127)) * 10
        slow = stop + float(c["slow_cm"]) * 10
        f = max(0.0, min(1.0, (d - stop) / max(1.0, slow - stop)))
        if f >= 1.0:
            return left, right
        if f <= 0.0:
            self.blocked_at, self.blocked_mm = time.time(), d
            if time.time() - self._last_log > 5:
                self._last_log = time.time()
                self.r.log(f"ToF: stopped driving forward, something {d / 10:.0f} cm ahead")
        fwd *= f
        return fwd + turn, fwd - turn

    def blocked(self, within=0.3):
        """guard() cut forward power in the last `within` seconds."""
        return time.time() - self.blocked_at < within

    # ------------------------------------------------------------------ look around
    def scan(self, sectors=12):
        """Spin once in place (needs motors_enabled), recording distance against the gyro heading.
        Returns {"sectors": [{"deg", "cm"}...], "open": deg, "closest": {"deg", "cm"}, "turned": deg}; deg + = left of
        where it started, cm None = no reading, 400+ = nothing within range."""
        r = self.r
        if not self.present or time.time() - self.last > 1:
            raise RuntimeError("the distance sensor is not sending readings")
        if not r.cfg["motors_enabled"]:
            raise PermissionError("motors are locked (owner: unlock them first)")
        if not r.drive.lock.acquire(blocking=False):
            raise RuntimeError("already driving")
        start = r.imu.yaw
        try:
            r.drive.cancel.clear()
            self._scan = []
            turned = r.drive.turn(360, speed=70)
            time.sleep(0.1)
            pts, self._scan = self._scan, None
        finally:
            self._scan = None
            r.drive.lock.release()
        width = 360 / sectors
        bins = [[] for _ in range(sectors)]
        prev, acc = start, 0.0
        for yaw, mm in pts:                       # unwrap the heading into degrees turned since the start
            acc += (yaw - prev + 180) % 360 - 180
            prev = yaw
            i = int(((acc + width / 2) % 360) // width)
            bins[i].append(mm)
        out = []
        for i, b in enumerate(bins):
            deg = round(i * width)
            deg = deg - 360 if deg > 180 else deg
            out.append({"deg": deg, "cm": (round(min(b) / 10) if min(b) < FAR_MM else 400) if b else None})
        seen = [s for s in out if s["cm"] is not None]
        res = {"sectors": out, "turned": round(turned), "readings": len(pts)}
        if seen:
            best = max(seen, key=lambda s: (s["cm"], -abs(s["deg"])))
            near = min(seen, key=lambda s: s["cm"])
            res["open"], res["closest"] = best["deg"], near
        self.last_scan = {**res, "time": time.strftime("%H:%M:%S")}
        return res

    @staticmethod
    def scan_text(res):
        def where(deg):
            if deg == 0:
                return "straight ahead"
            if abs(deg) == 180:
                return "behind me"
            return f"{abs(deg)} deg to my {'left' if deg > 0 else 'right'}"
        def far(cm):
            return "nothing within 4 m" if cm >= 400 else f"{cm} cm"
        parts = [f"{where(s['deg'])}: {far(s['cm'])}" for s in res["sectors"] if s["cm"] is not None]
        if not parts:
            return "I spun around but got no distance readings."
        txt = f"Turned {res['turned']} deg. Distances " + "; ".join(parts) + "."
        if "open" in res:
            txt += f" Most open: {where(res['open'])}. Closest: {far(res['closest']['cm'])} {where(res['closest']['deg'])}."
        return txt

    # ------------------------------------------------------------------ API
    def status(self, hist=False):
        d = self.ahead_mm()
        out = {"present": self.present, "streaming": time.time() - self.last < 1, "hz": self.hz,
               "ahead_mm": d, "ahead": self.ahead_text() or ("tilted: ignoring" if self.present and self.tilted() else ""),
               "raw_mm": self.mm, "status": ST_NAMES.get(self.st, self.st), "blocked": self.blocked(1.0),
               "blocked_mm": self.blocked_mm, "cfg": self.cfg(), "screen": self.state,
               "last_scan": getattr(self, "last_scan", None)}
        if hist:
            t0 = time.time()
            out["hist"] = [(round(h[0] - t0, 2), h[1], h[2], h[3]) for h in list(self.hist)[-200:]]
        return out

    def set_cfg(self, data):
        c = self.cfg()
        changed = []
        for k, v in data.items():
            if k in DEFAULTS and k != "cmd":
                c[k] = type(DEFAULTS[k])(v)
                changed.append(k)
        self.r.cfg.save()
        if any(k in ("enabled", "hz", "mode", "khz", "roi_w", "roi_h", "roi_c") for k in changed):
            self.apply()
        return {"ok": True, "changed": changed, "cfg": c}
