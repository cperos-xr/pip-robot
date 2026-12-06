#!/usr/bin/env python3
"""Pip simulator: a top-down room and a simulated body that run Pip's REAL code.

The robot modules (robotd/drive.py with its ramp, robotd/tof.py with the distance guard, robotd/bump.py with the
bump reflex, robotd/explore.py) run unchanged against a simulated motor board, IMU, distance sensor and battery
current. Tune behaviour here without wearing out wheels; what works here is the code that runs on the robot.

    python3 tools/sim/pipsim.py                       # then open http://localhost:8765
    python3 tools/sim/pipsim.py --speed 4 --room tools/sim/rooms/sample_room.json
    python3 tools/sim/pipsim.py --headless --runs 5 --secs 120 --speed 8      # batch: bumps, stalls, coverage
    python3 tools/sim/pipsim.py --replay <drive recording .json>              # a real drive vs what the sim expected

Body (owner, 2026-11-19): a level triangle 6.5 in wide and 6.5 in long, two 155 mm wheels (1 in wide) at the back
corners, a 1.25-1.5 in caster on a leg at the front point; ~0.5-0.9 kg. Speeds measured from a real drive recording:
0.39 m/s at power 88, spins ~120 deg/s at power 70. Everything else (heights, the bed's clearance) is a guess to be
corrected: GEOM, MOTOR and the room file.

Not modelled: wheelies, the camera, wheel slip on turns beyond a fixed scrub factor, real collision physics (a touch
either pivots the robot around the contact or stops it).
"""
import argparse
import json
import math
import random
import sys
import threading
import time as _t
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
HERE = Path(__file__).resolve().parent

IN = 0.0254
GEOM = {
    "track": 6.5 * IN,          # rear wheel centres
    "wheel_d": 0.155, "wheel_w": 1.0 * IN,
    "caster_x": 6.5 * IN,       # front caster ahead of the rear axle
    "caster_d": 1.4 * IN,
    "height": 0.20,             # top of the robot (the screen): what a bed frame catches (GUESS)
    "tof_x": 6.0 * IN, "tof_z": 0.10,   # distance sensor: front centre, ~4 in up, level
}
MOTOR = {
    "dead": 50,                 # below this power the wheels do not turn
    "v_ref": 0.39, "p_ref": 88,  # measured: 0.39 m/s at power 88 on a hard floor
    "tau": 0.06,                # wheel speed lag (s)
    "scrub": 0.78,              # turning loses this much to the caster and tyre scrub (measured spin rate)
    "right_gain": 0.95,         # the right wheel is a little weaker (the real robot needs trim +10)
}
TOF = {"fov_h": 20.0, "fov_v": 20.0, "rays_h": 5, "rays_v": 3, "need": 0.3, "hz": 11.0, "range": 4.0}
DT = 0.005


# ---------------------------------------------------------------------- clock (all robot modules use it)
class SimClock:
    """time() runs `speed` times faster than the wall clock; sleep() sleeps 1/speed as long. Every robot module's
    `time` is replaced by this, so all their threads stay in step."""

    def __init__(self, speed=1.0):
        self.speed = float(speed)
        self._real, self._sim = _t.perf_counter(), _t.time()

    def time(self):
        return self._sim + (_t.perf_counter() - self._real) * self.speed

    def set_speed(self, k):
        self._sim, self._real, self.speed = self.time(), _t.perf_counter(), max(0.1, float(k))

    def sleep(self, s):
        _t.sleep(max(0.0, s) / self.speed)

    def monotonic(self):
        return self.time()

    perf_counter = monotonic

    def localtime(self, secs=None):
        return _t.localtime(self.time() if secs is None else secs)

    def strftime(self, fmt, tt=None):
        return _t.strftime(fmt, tt if tt is not None else self.localtime())


CLOCK = SimClock()


# ---------------------------------------------------------------------- geometry
def footprint():
    """Robot outline (robot frame: x forward from the rear axle, y left), convex."""
    tr, wr, ww = GEOM["track"] / 2, GEOM["wheel_d"] / 2, GEOM["wheel_w"] / 2
    cx, cr = GEOM["caster_x"], GEOM["caster_d"] / 2
    return [(-wr, -(tr + ww)), (wr, -(tr + ww)), (cx + cr, -cr), (cx + cr, cr), (wr, tr + ww), (-wr, tr + ww)]


def to_world(pts, x, y, th):
    c, s = math.cos(th), math.sin(th)
    return [(x + px * c - py * s, y + px * s + py * c) for px, py in pts]


def to_robot(p, x, y, th):
    c, s = math.cos(th), math.sin(th)
    dx, dy = p[0] - x, p[1] - y
    return (dx * c + dy * s, -dx * s + dy * c)


def _axes(poly):
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        yield (y1 - y2, x2 - x1)


def _proj(poly, ax):
    v = [p[0] * ax[0] + p[1] * ax[1] for p in poly]
    return min(v), max(v)


def poly_hit(a, b):
    for ax in list(_axes(a)) + list(_axes(b)):
        a0, a1 = _proj(a, ax)
        b0, b1 = _proj(b, ax)
        if a1 < b0 or b1 < a0:
            return False
    return True


def inside(p, poly):
    sign = 0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        c = (x2 - x1) * (p[1] - y1) - (y2 - y1) * (p[0] - x1)
        if c:
            if sign and (c > 0) != (sign > 0):
                return False
            sign = c
    return True


def closest_on_seg(p, a, b):
    ax, ay = b[0] - a[0], b[1] - a[1]
    L = ax * ax + ay * ay
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay) / L))
    return (a[0] + ax * t, a[1] + ay * t)


def seg_cross(p1, p2, q1, q2):
    def o(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2, d3, d4 = o(q1, q2, p1), o(q1, q2, p2), o(p1, p2, q1), o(p1, p2, q2)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


def ray_seg(o, d, a, b):
    """Distance along the ray o + t*d (d unit) to segment ab, or None."""
    ex, ey = b[0] - a[0], b[1] - a[1]
    den = d[0] * ey - d[1] * ex
    if abs(den) < 1e-12:
        return None
    t = ((a[0] - o[0]) * ey - (a[1] - o[1]) * ex) / den
    u = ((a[0] - o[0]) * d[1] - (a[1] - o[1]) * d[0]) / den
    return t if t > 1e-6 and 0 <= u <= 1 else None


def ray_circle(o, d, c, r):
    fx, fy = o[0] - c[0], o[1] - c[1]
    b = fx * d[0] + fy * d[1]
    cc = fx * fx + fy * fy - r * r
    disc = b * b - cc
    if disc < 0:
        return None
    s = math.sqrt(disc)
    t1, t2 = -b - s, -b + s
    if t2 < 0:
        return None
    return (max(t1, 0.0), t2)


# ---------------------------------------------------------------------- room
OPEN_FLOOR = {"name": "open floor (nothing in the way: differences from a real drive = something stopped the real robot)",
              "size": [8.0, 8.0], "start": [4.0, 4.0, 90], "obstacles": []}


def ray_box(p, d, bb, tmax):
    """Does the ray p + t*d (0 <= t <= tmax) pass through the box bb = (x0, y0, x1, y1)? (slab test)"""
    lo, hi = 0.0, tmax
    for a in (0, 1):
        if abs(d[a]) < 1e-12:
            if not bb[a] <= p[a] <= bb[a + 2]:
                return False
            continue
        t1, t2 = (bb[a] - p[a]) / d[a], (bb[a + 2] - p[a]) / d[a]
        if t1 > t2:
            t1, t2 = t2, t1
        lo, hi = max(lo, t1), min(hi, t2)
        if lo > hi:
            return False
    return True


class Room:
    def __init__(self, path):
        d = path if isinstance(path, dict) else json.loads(Path(path).read_text())
        self.name, self.w, self.h = d.get("name", "room"), float(d["size"][0]), float(d["size"][1])
        self.start = d.get("start", [0.5, 0.5, 0])
        self.solids, self.lines, self.carpets = [], [], []
        t = 0.05
        for name, r in (("wall", [-t, -t, self.w + 2 * t, t]), ("wall", [-t, self.h, self.w + 2 * t, t]),
                        ("wall", [-t, 0, t, self.h]), ("wall", [self.w, 0, t, self.h])):
            self.solids.append(self._rect(name, r, [0, 2.5], "wall"))
        for o in d.get("obstacles", []):
            z = o.get("z", [0, 1.0])
            if "rect" in o:
                self.solids.append(self._rect(o.get("name", "box"), o["rect"], z, o.get("kind", "furniture")))
            elif "circle" in o:
                x, y, r = o["circle"]
                self.solids.append({"name": o.get("name", "leg"), "circle": (x, y, r), "z": z, "kind": o.get("kind", "leg"),
                                    "bb": (x - r, y - r, x + r, y + r)})
            elif "line" in o:
                self.lines.append({"name": o.get("name", o.get("kind", "line")), "pts": [tuple(p) for p in o["line"]],
                                   "kind": o.get("kind", "cord"), "snag": float(o.get("snag", 0.25)),
                                   "h": float(o.get("h", 0.012))})
        for c in d.get("carpet", []):
            x, y, w, h = c["rect"]
            self.carpets.append({"rect": (x, y, w, h), "vib": float(c.get("vib", 2.5)), "drag": float(c.get("drag", 0.85))})
        self.raw = d

    @staticmethod
    def _rect(name, r, z, kind):
        x, y, w, h = r
        return {"name": name, "poly": [(x, y), (x + w, y), (x + w, y + h), (x, y + h)], "z": z, "kind": kind,
                "bb": (x, y, x + w, y + h)}

    def surface(self, x, y):
        for c in self.carpets:
            cx, cy, w, h = c["rect"]
            if cx <= x <= cx + w and cy <= y <= cy + h:
                return c
        return None

    def blocking(self, height):
        """Obstacles that something between the floor and `height` runs into."""
        return [o for o in self.solids if o["z"][0] < height and o["z"][1] > 0]

    def free_cells(self, cell=0.1):
        n = 0
        for i in range(int(self.w / cell)):
            for j in range(int(self.h / cell)):
                p = ((i + 0.5) * cell, (j + 0.5) * cell)
                if not any(("poly" in o and o["z"][0] < 0.05 and inside(p, o["poly"])) or
                           ("circle" in o and math.dist(p, o["circle"][:2]) < o["circle"][2]) for o in self.solids):
                    n += 1
        return n


# ---------------------------------------------------------------------- fakes for the robot's hardware links
class Bus:
    def __init__(self):
        self.h = {}

    def on(self, name, fn):
        self.h.setdefault(name, []).append(fn)

    def emit(self, name, *a):
        for fn in self.h.get(name, []):
            try:
                fn(*a)
            except Exception as e:                       # one bad handler must not stop the simulation
                print(f"bus {name}: {e!r}", file=sys.stderr)


class Cfg(dict):
    @property
    def data(self):
        return self

    def save(self):
        pass


class FakeMotor:
    """Stands in for robotd/links.MotorLink: keeps the last wheel command alive like the real link + firmware."""

    def __init__(self, robot):
        self.r, self.target, self.until, self.imu_hz = robot, [0] * 8, 0.0, 50

    def drive(self, vals, duration=0.5, owner_ok=False):
        vals = [int(v) for v in (list(vals) + [0] * 8)[:8]]
        if any(vals) and not (self.r.cfg["motors_enabled"] or owner_ok):
            raise PermissionError("motors are disabled in config")
        self.target, self.until = vals, CLOCK.time() + duration + 0.1
        return "OK M"

    def stop(self):
        self.target, self.until = [0] * 8, 0.0
        return "OK STOP"

    def halt_now(self):
        self.stop()
        return True

    def cmd(self, line, timeout=0.6):
        if line.startswith("IMU"):
            self.imu_hz = int(line.split()[1]) or 50
            return f"OK IMU {self.imu_hz}"
        return "OK"

    def powers(self, now):
        if now > self.until:
            return 0, 0
        w = self.r.cfg["wheels"]
        return (self.target[w["left"]["ch"] - 1] * (w["left"].get("dir") or 1),
                self.target[w["right"]["ch"] - 1] * (w["right"].get("dir") or 1))


class SimImu:
    def __init__(self):
        self.pitch = self.roll = self.yaw = 0.0
        self.acc, self.gyro = [0.0, 0.0, 1.0], [0.0, 0.0, 0.0]
        self.last, self.hz, self.source, self.temp = 0.0, 50.0, "sim", 25.0


class SimCyd:
    def __init__(self, robot):
        self.r, self.modal = robot, None

    def send(self, m):
        if m.get("t") == "ask":
            self.modal = {"id": m.get("id"), "title": m.get("title"), "q": m.get("q"), "opts": m.get("opts", [])}
        return True


class SimRobot:
    """Just enough of robotd's Robot object for drive / tof / bump / explore."""

    def __init__(self):
        import robotd.bump as bump_mod
        import robotd.drive as drive_mod
        import robotd.explore as explore_mod
        import robotd.tof as tof_mod
        for m in (bump_mod, drive_mod, explore_mod, tof_mod):
            m.time = CLOCK                               # all of them run on the simulated clock
        self.bus = Bus()
        self.cfg = Cfg(motor_max=127, motors_enabled=True, reactions=False,
                       wheels={"left": {"ch": 7, "dir": 1}, "right": {"ch": 8, "dir": 1}, "trim": 10},
                       bump={"record": False}, tof={}, drive={"ramp": True})
        self.logs = deque(maxlen=300)
        self.imu = SimImu()
        self.motor = FakeMotor(self)
        self.battery = SimpleNamespace(ok=True, state="ok", i_fast=0.33, fast_t=0.0, fast_until=0.0, i=0.33, pct=90)
        self.cyd = SimCyd(self)
        self.api = SimpleNamespace(ask_owner=lambda *a, **k: "Start")
        self.voice = SimpleNamespace(speak=lambda text, *a, **k: self.log(f"says: {text}"))
        self.wheelie = SimpleNamespace(busy=False)
        self.tof = tof_mod.Tof(self)
        self.tof.present = True
        self.bump = bump_mod.Bump(self)
        self.drive = drive_mod.Drive(self)
        self.explore = explore_mod.Explore(self)

    def log(self, msg, level="info", **kw):
        line = f"{CLOCK.strftime('%H:%M:%S')} {msg}"
        self.logs.append(line)

    def toast(self, *a, **k):
        pass


# ---------------------------------------------------------------------- the simulated body
def wheel_speed(p, drag=1.0, dead_add=0):
    a = abs(p)
    dead = MOTOR["dead"] + dead_add
    if a <= dead:
        return 0.0
    v = MOTOR["v_ref"] * (a - dead) / (MOTOR["p_ref"] - MOTOR["dead"])
    return math.copysign(v * drag, p)


class Body:
    def __init__(self, room, pose=None):
        self.room = room
        self.fp = footprint()
        self.reset(pose or room.start)

    def reset(self, pose):
        self.x, self.y, self.th = float(pose[0]), float(pose[1]), math.radians(float(pose[2]))
        self.vl = self.vr = 0.0
        self.v = self.w = 0.0
        self.ax = self.ay = 0.0
        self.pitch, self.gy = 0.0, 0.0
        self.bumps = []                 # scheduled (t0, dur, pitch_deg, ax_g, ay_g, az_g)
        self.snagged, self.snag_back = False, 0.0
        self.touching, self.touch_end = None, 0.0
        self.stalled = False
        self.contacts = []              # ground truth: real touches {t, x, y, what, side, kind}
        self.stuck_s = 0.0
        self.dist = 0.0
        self._still = 0.0

    def poly(self, x=None, y=None, th=None):
        return to_world(self.fp, self.x if x is None else x, self.y if y is None else y, self.th if th is None else th)

    def collide(self, x, y, th):
        P = self.poly(x, y, th)
        x0, y0 = min(p[0] for p in P), min(p[1] for p in P)
        x1, y1 = max(p[0] for p in P), max(p[1] for p in P)
        for o in self.room.blocking(GEOM["height"]):
            b = o["bb"]                                   # far away: skip (rooms from room_map.py have 200+ boxes)
            if b[0] > x1 or b[2] < x0 or b[1] > y1 or b[3] < y0:
                continue
            if "poly" in o:
                if poly_hit(P, o["poly"]):
                    return o, P
            else:
                cx, cy, r = o["circle"]
                if inside((cx, cy), P) or any(
                        math.dist((cx, cy), closest_on_seg((cx, cy), P[i], P[(i + 1) % len(P)])) < r for i in range(len(P))):
                    return o, P
        return None, P

    def contact_point(self, o, P, x, y, th):
        """Where the robot touches `o`, in the robot frame."""
        if "circle" in o:
            c = o["circle"][:2]
            best = min((closest_on_seg(c, P[i], P[(i + 1) % len(P)]) for i in range(len(P))), key=lambda q: math.dist(q, c))
            return to_robot(best, x, y, th)
        ins = [p for p in P if inside(p, o["poly"])] + [q for q in o["poly"] if inside(q, P)]
        if not ins:
            ins = [closest_on_seg(P[i], o["poly"][j], o["poly"][(j + 1) % 4]) for i in range(len(P)) for j in range(4)]
            ins = [min(ins, key=lambda q: min(math.dist(q, p) for p in P))]
        mx, my = sum(p[0] for p in ins) / len(ins), sum(p[1] for p in ins) / len(ins)
        return to_robot((mx, my), x, y, th)

    def step(self, pl, pr, now, dt=DT):
        surf = self.room.surface(self.x, self.y)
        drag, vib_k = (surf["drag"], surf["vib"]) if surf else (1.0, 1.0)
        tl = wheel_speed(pl, drag, 6 if surf else 0)
        tr = wheel_speed(pr, drag, 6 if surf else 0) * MOTOR["right_gain"]
        k = min(1.0, dt / MOTOR["tau"])
        self.vl += (tl - self.vl) * k
        self.vr += (tr - self.vr) * k
        v = (self.vl + self.vr) / 2
        w = (self.vr - self.vl) / GEOM["track"] * MOTOR["scrub"]
        if self.snagged:                                 # a cord round a wheel: no forward progress until backing
            if v > 0:
                v, w = 0.0, w * 0.2
            elif v < -0.05:
                self.snag_back += dt
                if self.snag_back > 0.25:
                    self.snagged = False
        nth = self.th + w * dt
        nx, ny = self.x + v * math.cos(nth) * dt, self.y + v * math.sin(nth) * dt
        hit, P = self.collide(nx, ny, nth)
        av, aw, lat = v, w, 0.0
        if hit:
            cx, cy = self.contact_point(hit, P, nx, ny, nth)
            side = "front" if abs(cy) < 0.03 else ("left" if cy > 0 else "right")
            if self.touching is None:
                self.contacts.append({"t": now, "x": round(self.x, 3), "y": round(self.y, 3), "what": hit["name"],
                                      "side": side, "kind": "overhang" if hit["z"][0] > 0 else "solid",
                                      "back": v < 0})
            self.touching, self.touch_end = hit["name"], now
            moved = False
            if abs(cy) >= 0.03 and abs(v) > 0.03:        # caught on one side: pivot around the contact
                rate = math.copysign(min(abs(v) / max(0.06, abs(cy)), 4.0), cy * (1 if v > 0 else -1))
                pth = self.th + rate * dt
                px, py = self.x + 0.25 * v * math.cos(pth) * dt, self.y + 0.25 * v * math.sin(pth) * dt
                if not self.collide(px, py, pth)[0]:
                    nx, ny, nth, av, aw, moved = px, py, pth, 0.25 * v, rate, True
                    lat = -math.copysign(min(1.5, 0.8 * abs(v) / 0.39), cy)
            if not moved:
                nx, ny, nth, av, aw = self.x, self.y, self.th, 0.0, 0.0
                self.vl *= 0.2                           # a blocked wheel cannot turn: the motor stalls
                self.vr *= 0.2
        elif self.touching and now - self.touch_end > 0.2:
            self.touching = None
        self._cross_lines(nx, ny, nth, av, now)
        if getattr(self, "_block_now", False):           # a threshold it was too slow for: acts like a wall
            self._block_now = False
            nx, ny, nth, av, aw = self.x, self.y, self.th, 0.0, 0.0
            self.vl *= 0.2
            self.vr *= 0.2
        self.dist += math.hypot(nx - self.x, ny - self.y)
        self.x, self.y, self.th = nx, ny, nth
        # ---- what the IMU feels
        al = (av - self.v) / dt / 9.81
        a = dt / (0.006 + dt)                            # ~26 Hz: the sensor's low-pass filter
        self.ax += (al - self.ax) * a
        self.ay += (av * aw / 9.81 + lat - self.ay) * a
        self.v, self.w = av, aw
        p, ax_b, ay_b, az_b = 0.0, 0.0, 0.0, 0.0
        keep = []
        for b in self.bumps:
            t0, dur, pd, bx, by, bz, _ = b
            if now < t0:
                keep.append(b)
                continue
            f = (now - t0) / dur
            if f <= 1:
                p += pd * math.sin(math.pi * f)
                if f < 0.15:
                    ax_b, ay_b, az_b = ax_b + bx, ay_b + by, az_b + bz
                keep.append(b)
        self.bumps = keep
        self.gy = (p - self.pitch) / dt
        self.pitch = p
        cmd = (abs(pl) + abs(pr)) / 2
        rolling = abs(self.vl) + abs(self.vr) > 0.04 and (av or aw)
        vib = (0.075 * min(1.4, (abs(self.vl) + abs(self.vr)) / 2 / MOTOR["v_ref"]) * vib_k) if rolling else 0.004
        if cmd > 55 and abs(av) < 0.02 and abs(aw) < 0.1:
            self._still += dt
            if self._still > 0.3:
                self.stuck_s += dt
        else:
            self._still = 0.0
        self.stalled = cmd > 55 and not rolling
        return {"ax": max(-4, min(4, self.ax + ax_b + random.gauss(0, vib * 0.4))),
                "ay": max(-4, min(4, self.ay + ay_b + random.gauss(0, vib * 0.4))),
                "az": max(-4, min(4, 1.0 + az_b + random.gauss(0, vib))),
                "gz": max(-1000, min(1000, math.degrees(aw) + random.gauss(0, 0.8))),
                "gy": self.gy + random.gauss(0, 0.5), "pitch": p}

    def _cross_lines(self, nx, ny, nth, v, now):
        """Cords and thresholds: low things the beam cannot see; the caster and wheels roll over them (or not)."""
        pts = {"caster": (GEOM["caster_x"], 0.0), "left": (0.0, GEOM["track"] / 2), "right": (0.0, -GEOM["track"] / 2)}
        old = dict(zip(pts, to_world(list(pts.values()), self.x, self.y, self.th)))
        new = dict(zip(pts, to_world(list(pts.values()), nx, ny, nth)))
        for ln in self.room.lines:
            for name in pts:
                if not any(seg_cross(old[name], new[name], ln["pts"][i], ln["pts"][i + 1]) for i in range(len(ln["pts"]) - 1)):
                    continue
                if ln["kind"] == "threshold":
                    if name == "caster" and abs(v) < 0.12:
                        self._block_now = True
                        self.contacts.append({"t": now, "x": round(self.x, 3), "y": round(self.y, 3), "what": ln["name"],
                                              "side": "front", "kind": "threshold-blocked", "back": v < 0})
                        return
                    up = 6.0 if name == "caster" else -5.0
                    self.bumps.append((now, 0.25, up, -0.6, 0.0, 0.7, False))
                    self.vl *= 0.6
                    self.vr *= 0.6
                    self.contacts.append({"t": now, "x": round(nx, 3), "y": round(ny, 3), "what": ln["name"],
                                          "side": name, "kind": "over", "back": v < 0})
                else:                                    # a cord
                    if name != "caster" and v > 0 and random.random() < ln["snag"]:
                        self.snagged, self.snag_back = True, 0.0
                        self.contacts.append({"t": now, "x": round(nx, 3), "y": round(ny, 3), "what": ln["name"],
                                              "side": name, "kind": "snag", "back": False})
                    else:
                        self.bumps.append((now, 0.15, 2.0 if name == "caster" else -1.5, -0.25, 0.0, 0.35, False))
                        self.contacts.append({"t": now, "x": round(nx, 3), "y": round(ny, 3), "what": ln["name"],
                                              "side": name, "kind": "over", "back": v < 0})

    # ---- distance sensor
    def tof_reading(self):
        """Rays over the sensor's cone; the reading is the nearest distance that enough of them hit (VL53L1X-like)."""
        sx, sy = to_world([(GEOM["tof_x"], 0.0)], self.x, self.y, self.th)[0]
        hits, n = [], 0
        rays = []
        for i in range(TOF["rays_h"]):
            az = self.th + math.radians(-TOF["fov_h"] / 2 + TOF["fov_h"] * i / max(1, TOF["rays_h"] - 1))
            d = (math.cos(az), math.sin(az))
            for j in range(TOF["rays_v"]):
                el = math.radians(-TOF["fov_v"] / 2 + TOF["fov_v"] * j / max(1, TOF["rays_v"] - 1))
                n += 1
                t = self._ray(sx, sy, d, el)
                if t is not None and t <= TOF["range"]:
                    hits.append(t)
                if j == TOF["rays_v"] // 2:
                    rays.append(t)
        hits.sort()
        need = max(1, math.ceil(TOF["need"] * n))
        if len(hits) < need:
            return None, rays
        d = hits[need - 1]
        return max(0.0, d * (1 + random.gauss(0, 0.01)) + random.gauss(0, 0.003)), rays

    def _ray(self, sx, sy, d, el):
        z0, te = GEOM["tof_z"], math.tan(el)
        best = None
        for o in self.room.solids:
            if not ray_box((sx, sy), d, o["bb"], TOF["range"] if best is None else best):
                continue
            zmin, zmax = o["z"]
            if "poly" in o:
                ts = [t for t in (ray_seg((sx, sy), d, o["poly"][k], o["poly"][(k + 1) % 4]) for k in range(4)) if t is not None]
                if not ts:
                    continue
                t_in = min(ts) if not inside((sx, sy), o["poly"]) else 0.0
                t_out = max(ts)
            else:
                r = ray_circle((sx, sy), d, o["circle"][:2], o["circle"][2])
                if not r:
                    continue
                t_in, t_out = r
            z = z0 + t_in * te
            if zmin <= z <= zmax:
                t = t_in
            elif z < zmin and te > 0:                    # passes under it, may hit its underside (a bed)
                t = (zmin - z0) / te
                t = t if t_in <= t <= t_out else None
            elif z > zmax and te < 0:                    # passes over it, may come down onto its top
                t = (zmax - z0) / te
                t = t if t_in <= t <= t_out else None
            else:
                t = None
            if t is not None and (best is None or t < best):
                best = t
        return best


# ---------------------------------------------------------------------- the simulation
class Sim:
    def __init__(self, room_path, speed=1.0, seed=None):
        if seed is not None:
            random.seed(seed)
        CLOCK.set_speed(speed)
        self.room = Room(room_path)
        self.body = Body(self.room)
        self.R = SimRobot()
        self.R.bus.on("bump", self._on_bump)
        self.felt = []                  # what the robot code felt (bump.py findings) with where it was
        self.trail = deque(maxlen=4000)
        self.tof_rays = []
        self.cells = set()
        self.lock = threading.Lock()
        self.quit = False
        self.replay = None
        self._next_imu = self._next_tof = self._next_trail = 0.0
        self.t0 = CLOCK.time()

    def _on_bump(self, ev):
        self.felt.append({**{k: ev.get(k) for k in ("kind", "side", "t")}, "x": round(self.body.x, 3), "y": round(self.body.y, 3)})

    def place(self, x, y, deg):
        with self.lock:
            self.body.reset([x, y, deg])
            self.R.imu.yaw = 0.0
            self.trail.clear()

    def run(self):
        sim_t = CLOCK.time()
        while not self.quit:
            target = CLOCK.time()
            n = 0
            while sim_t < target and n < 2000:
                self._step(sim_t)
                sim_t += DT
                n += 1
            if n >= 2000:
                sim_t = target                           # cannot keep up at this speed: skip ahead
            _t.sleep(0.002)

    def _step(self, now):
        R, b = self.R, self.body
        with self.lock:
            if self.replay and self.replay.t_start is not None and not self.replay.done:
                pl, pr = self.replay.powers(now)
            else:
                pl, pr = R.motor.powers(now)
            s = b.step(pl, pr, now)
            R.battery.i_fast = 0.33 + (0.62 if b.stalled else (0.28 if (abs(pl) + abs(pr)) > 100 else 0.0)) * min(1.0, (abs(pl) + abs(pr)) / 180)
            R.battery.fast_t = now
            imu = R.imu
            imu.yaw = (imu.yaw + s["gz"] * DT + 180) % 360 - 180
            if now >= self._next_trail:
                self._next_trail = now + 0.1
                self.trail.append((round(b.x, 3), round(b.y, 3)))
                self.cells.add((int(b.x / 0.1), int(b.y / 0.1)))
        if now >= self._next_imu:
            self._next_imu = now + 1.0 / max(1, R.motor.imu_hz)
            imu.acc = [s["ax"], s["ay"], s["az"]]
            imu.gyro = [0.0, s["gy"], s["gz"]]
            imu.pitch, imu.last, imu.hz = s["pitch"], now, R.motor.imu_hz
            R.bus.emit("imu", imu)
        if now >= self._next_tof:
            self._next_tof = now + 1.0 / TOF["hz"]
            d, rays = b.tof_reading()
            self.tof_rays = rays
            R.tof.on_reading({"t": "tof", "mm": int(d * 1000) if d is not None else None, "st": 0 if d is not None else 2})
            if self.replay:
                self.replay.sim_tof.append((now, None if d is None else int(d * 1000)))

    # ---- commands from the page
    def command(self, c):
        R, cmd = self.R, str(c.get("cmd", ""))
        if cmd in ("explore", "approach", "follow"):
            kw = {k: float(c[k]) for k in ("secs", "cm") if k in c}
            ok, msg = R.explore.start(cmd, ask=False, **kw)
            return {"ok": ok, "msg": msg}
        if cmd == "stop":
            R.explore.stop()
            R.drive.stop()
            return {"ok": True}
        if cmd == "look":
            threading.Thread(target=lambda: R.log("look around: " + R.tof.scan_text(R.tof.scan())), daemon=True).start()
            return {"ok": True}
        if cmd == "place":
            self.place(float(c["x"]), float(c["y"]), float(c.get("deg", 0)))
            return {"ok": True}
        if cmd == "reset":
            R.explore.stop()
            self.place(*self.room.start)
            self.body.contacts.clear()
            self.felt.clear()
            self.cells.clear()
            return {"ok": True}
        if cmd == "speed":
            CLOCK.set_speed(float(c.get("k", 1)))
            return {"ok": True, "speed": CLOCK.speed}
        if cmd == "answer":
            R.bus.emit("answer", c.get("id"), c.get("choice"))
            R.cyd.modal = None
            return {"ok": True}
        if cmd == "replay" and self.replay:
            self.replay.start(self)
            return {"ok": True}
        return {"ok": False, "msg": f"unknown cmd {cmd}"}

    def stats(self):
        b = self.body
        touches = [c for c in b.contacts if c["kind"] in ("solid", "overhang", "threshold-blocked", "snag")]
        free = getattr(self, "_free", None) or self.room.free_cells()
        self._free = free
        return {"time": round(CLOCK.time() - self.t0, 1), "speed": CLOCK.speed, "dist_m": round(b.dist, 2),
                "touches": len(touches), "edges": sum(c["kind"] == "over" for c in b.contacts),
                "felt": len(self.felt), "felt_hits": sum(f["kind"] in ("hit", "stall") for f in self.felt),
                "stuck_s": round(b.stuck_s, 1), "coverage": round(100 * len(self.cells) / max(1, free), 1),
                "under_bed": sum(c["kind"] == "overhang" for c in touches)}

    def state(self):
        b, R = self.body, self.R
        with self.lock:
            st = {"room": self.room.raw, "geom": GEOM, "fp": footprint(), "tof_cfg": TOF,
                  "pose": [round(b.x, 3), round(b.y, 3), round(math.degrees(b.th), 1)],
                  "wheels": list(R.motor.powers(CLOCK.time())), "tof_mm": R.tof.ahead_mm(),
                  "rays": [None if t is None else round(t, 3) for t in self.tof_rays],
                  "trail": list(self.trail)[-1500:], "contacts": b.contacts[-200:], "felt": self.felt[-200:],
                  "explore": R.explore.status(), "log": list(R.logs)[-18:], "modal": R.cyd.modal,
                  "stats": self.stats(), "snagged": b.snagged, "stalled": b.stalled}
        if self.replay:
            st["replay"] = self.replay.state()
        return st


# ---------------------------------------------------------------------- replay: a real drive vs the sim
class Replay:
    """Feeds the wheel commands of a real drive recording (data/drive_rec/*.json) into the simulated body and keeps
    the real heading / distance / findings next to the simulated ones. The real path is dead-reckoned from the real
    heading and the motor model (no wheel encoders); it stands still where the real robot felt a stall."""

    def __init__(self, path):
        d = json.loads(Path(path).read_text())
        self.name, self.rows, self.events, self.marks = Path(path).name, d["rows"], d.get("events", []), d.get("marks", [])
        self.rec_t0 = d["t0"]
        self.t_start = None
        self.i = 0
        self.real_trail, self.real_pose = [], None
        self.blocked = []               # where the real robot was told to move but did not (the sim did)
        self.sim_tof, self.cmp = deque(maxlen=3000), deque(maxlen=3000)
        self.done = False

    def start(self, sim):
        sim.R.explore.stop()
        b = sim.body
        self.pose0 = (b.x, b.y, b.th)
        self.real_pose = list(self.pose0)
        self.real_trail = [(round(b.x, 3), round(b.y, 3))]
        self.yaw0 = self.rows[0][9] / 10
        self.t_start = CLOCK.time()
        self.i, self.done = 0, False
        self.sim = sim
        self._last_ms = 0
        self._turned, self._prev_yaw = 0.0, self.yaw0
        self._cmp_last = None            # (ms, real turned, sim heading) of the last chart point
        self._still_since, self.blocked = None, []

    def powers(self, now):
        if self.t_start is None or self.done:
            return 0, 0
        ms = (now - self.t_start) * 1000
        while self.i + 1 < len(self.rows) and self.rows[self.i + 1][0] <= ms:
            self.i += 1
            self._advance_real(self.rows[self.i])
        if self.i + 1 >= len(self.rows):
            self.done = True
            return 0, 0
        r = self.rows[self.i]
        return r[10], r[11]

    def _advance_real(self, r):
        dt = (r[0] - self._last_ms) / 1000
        self._last_ms = r[0]
        if dt <= 0 or dt > 0.5:
            return
        y = r[9] / 10
        self._turned += (y - self._prev_yaw + 180) % 360 - 180   # unwrap: the IMU yaw wraps at +-180
        self._prev_yaw = y
        th = self.pose0[2] + math.radians(self._turned)
        tms = self.rec_t0 + r[0] / 1000
        told = max(abs(r[10]), abs(r[11])) >= 65
        spin = r[10] * r[11] < 0
        if told and spin and abs(r[6]) < 50:            # told to spin (>= 65), gyro under 5 deg/s: wedged
            self._still_since = self._still_since or r[0]
            if r[0] - self._still_since > 500 and (not self.blocked or self.blocked[-1]["ms"] < self._still_since):
                self.blocked.append({"ms": self._still_since, "x": round(self.real_pose[0], 3),
                                     "y": round(self.real_pose[1], 3), "what": "turn blocked"})
        else:
            self._still_since = None
        stalled = any(e.get("kind") == "stall" and e["t"] - 1.0 <= tms <= e["t"] + 0.3 for e in self.events)
        v = 0.0 if stalled else (wheel_speed(r[10]) + wheel_speed(r[11]) * MOTOR["right_gain"]) / 2
        self.real_pose = [self.real_pose[0] + v * math.cos(th) * dt, self.real_pose[1] + v * math.sin(th) * dt, th]
        if not self.real_trail or math.dist(self.real_trail[-1], self.real_pose[:2]) > 0.02:
            self.real_trail.append((round(self.real_pose[0], 3), round(self.real_pose[1], 3)))
        sim_th = math.degrees(self.sim.body.th)
        if self._cmp_last is None:
            self._cmp_last = (r[0], self._turned, sim_th)
        elif r[0] - self._cmp_last[0] >= 200:           # chart: turn rate real vs sim every 0.2 s over the whole drive
            ms0, t0, s0 = self._cmp_last
            dts = (r[0] - ms0) / 1000
            self.cmp.append((round(r[0] / 1000, 1), round((self._turned - t0) / dts), round((sim_th - s0) / dts),
                             r[12], self.sim_tof[-1][1] if self.sim_tof else None))
            self._cmp_last = (r[0], self._turned, sim_th)

    def state(self):
        evs = [{"kind": e.get("kind"), "side": e.get("side"), "ms": round((e["t"] - self.rec_t0) * 1000)} for e in self.events]
        return {"name": self.name, "running": self.t_start is not None and not self.done, "done": self.done,
                "progress": round(self.rows[self.i][0] / max(1, self.rows[-1][0]) * 100) if self.rows else 0,
                "real_pose": [round(v, 3) for v in self.real_pose[:2]] + [round(math.degrees(self.real_pose[2]), 1)] if self.real_pose else None,
                "real_trail": self.real_trail[-1500:], "events": evs, "cmp": list(self.cmp)[-1500:],
                "blocked": self.blocked}


# ---------------------------------------------------------------------- web page
class Handler(BaseHTTPRequestHandler):
    sim = None

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(200, (HERE / "view.html").read_bytes(), "text/html; charset=utf-8")
        if self.path.startswith("/state"):
            return self._send(200, self.sim.state())
        self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            c = json.loads(self.rfile.read(n) or b"{}")
            return self._send(200, self.sim.command(c))
        except Exception as e:
            return self._send(400, {"ok": False, "msg": repr(e)})


# ---------------------------------------------------------------------- batch runs
def headless(args):
    sim = Sim(args.room, speed=args.speed, seed=args.seed)
    threading.Thread(target=sim.run, daemon=True).start()
    rows = []
    rng = random.Random(args.seed)
    for k in range(args.runs):
        sim.command({"cmd": "reset"})
        if k:                                            # later runs start somewhere random and free
            for _ in range(200):
                x, y, d = rng.uniform(0.3, sim.room.w - 0.3), rng.uniform(0.3, sim.room.h - 0.3), rng.uniform(-180, 180)
                if not sim.body.collide(x, y, math.radians(d))[0]:
                    sim.place(x, y, d)
                    break
        CLOCK.sleep(0.5)
        sim.R.explore.start("explore", ask=False, secs=args.secs)
        CLOCK.sleep(0.3)
        while sim.R.explore.state["busy"]:
            _t.sleep(0.05)
        st = sim.stats()
        st["result"] = sim.R.explore.state["result"]
        truth = [c for c in sim.body.contacts if c["kind"] != "over"]
        felt = [f for f in sim.felt if f["kind"] in ("hit", "stall")]
        st["truth_detected"] = sum(any(abs(f["t"] - c["t"]) < 1.2 for f in felt) for c in truth)
        st["false_alarms"] = sum(not any(abs(f["t"] - c["t"]) < 1.2 for c in sim.body.contacts) for f in felt)
        rows.append(st)
        print(f"run {k + 1}: {st['dist_m']} m, coverage {st['coverage']} %, touches {st['touches']} "
              f"(felt {st['truth_detected']}, false alarms {st['false_alarms']}), edges {st['edges']}, "
              f"stuck {st['stuck_s']} s, under bed {st['under_bed']} | {st['result']}")
    if rows:
        avg = {k: round(sum(r[k] for r in rows) / len(rows), 1) for k in ("dist_m", "coverage", "touches", "stuck_s", "under_bed")}
        print("average:", avg)
    sim.quit = True


def main():
    ap = argparse.ArgumentParser(description="Pip simulator (runs Pip's real drive / tof / bump / explore code)")
    ap.add_argument("--room", default=str(HERE / "rooms" / "sample_room.json"))
    ap.add_argument("--speed", type=float, default=1.0, help="times faster than real time")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--secs", type=float, default=120)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--replay", help="a real drive recording (data/drive_rec/*.json) to compare with the sim")
    a = ap.parse_args()
    if a.headless:
        return headless(a)
    room = a.room
    if a.replay and "--room" not in sys.argv:          # no real room modelled yet: compare on an open floor
        room = OPEN_FLOOR
    sim = Sim(room, speed=a.speed, seed=a.seed)
    if a.replay:
        sim.replay = Replay(a.replay)
    threading.Thread(target=sim.run, daemon=True).start()
    Handler.sim = sim
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"Pip simulator: http://localhost:{a.port}  (room {sim.room.name}, speed x{CLOCK.speed:g})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        sim.quit = True


if __name__ == "__main__":
    main()
