"""Feeling bumps while driving: the IMU (and the battery current) notice what the laser beam misses (owner, 2026-11-18).

The distance sensor (tof.py) sees a narrow cone straight ahead, about 10 cm above the floor. Chair legs off to the
side, table corners, low things (cables, thresholds, the feet of furniture) are outside it. When the robot touches one
the IMU feels it:
  - a jolt: the horizontal acceleration jumps away from what it was a moment ago, or the heading kicks although the
    wheels were not asked to turn (one corner caught: + yaw kick = it twisted left = the thing is on the LEFT);
  - what happens in the next ~0.4 s tells what it was:
      "over"  the front rose and came down again (a threshold, a rug edge, a cable): it drove over it;
      "hit"   no climb: it ran into something it cannot drive over;
  - "stall": the wheels are driven but the body has gone quiet: rolling makes 50-500 mg of vertical vibration,
    stuck wheels almost none (first real run, 2026-11-18: 6-11 mg at 945 mA while stuck on an edge). Backup: the
    motor current well above the usual for that power with the distance ahead not shrinking.

Reflex (owner, 2026-11-19: "if it instantly stopped like when a human drives it ... when pip rams into something he
keeps trying to drive and that is not the best for wheels"): the wheels are cut AT the jolt, before it is known what
it was, and on a stall. Forward power (in the direction it was going) stays blocked (drive.out asks blocks()) for
hold_s after a hit or stall, so explore can only back off or turn; after "over" (a threshold) it may go on.

Each finding is emitted on the bus as "bump" {kind, side, g, dps, climb, yaw, t} and logged. explore.py backs off
and turns away from the side it was touched on; drive.straight() and drive.timed() end a move on a hit.

Recorder: every IMU sample while the wheels are driven (plus a moment after), with the wheel commands, the distance
ahead and the motor current, is kept per drive and saved to data/drive_rec/<time>.json (the last 30 are kept), with
the findings and the owner's marks ("it bumped just now" button in the web app). These recordings tune the numbers.
GET /api/bump (status, recent findings, recordings), POST /api/bump {"cmd": "mark" note | "save" | "cfg" ...}.
"""
import json
import math
import threading
import time
from collections import deque

from .core import DATA

REC_DIR = DATA / "drive_rec"
KEEP = 30

DEFAULTS = {
    "enabled": True,
    "jolt_g": 0.40,        # horizontal acceleration change that counts as a jolt (g)
    "yaw_kick_dps": 60,    # heading-rate change without a turn command that counts as a jolt (deg/s)
    "side_dps": 25,        # at a jolt, a yaw kick bigger than this says which side was touched
    "climb_deg": 4.0,      # the front rising this much within the look window = drove over it
    "look_s": 0.3,         # how long after the jolt to watch what happens (the wheels are already off)
    "reflex": True,        # cut the wheels at the jolt / stall instead of pushing on
    "hold_s": 1.0,         # after a hit or stall, no power in that direction for this long (backing off is fine)
    "still_mg": 25,        # vertical vibration below this (mg, std over 0.5 s) while driving = wheels not rolling
    "still_s": 0.4,        # ...for this long (over a 0.3 s window)
    "stall_factor": 1.8,   # current this many times the usual for the power = stalled (needs the battery meter)
    "stall_min_a": 0.6,    # ...and at least this many amps above the resting current
    "stall_s": 1.5,        # ...for this long
    "imu_hz": 100,         # IMU stream rate during autonomous runs (50 otherwise)
    "record": True,
}


class Bump:
    def __init__(self, robot):
        self.r = robot
        c = robot.cfg.data.setdefault("bump", {})
        for k, v in DEFAULTS.items():
            c.setdefault(k, v)
        self.cmd = (0.0, 0.0, 0.0)          # last wheel powers sent (after the guard and cap) and when
        self.cmd_hist = deque(maxlen=200)   # (t, fwd, turn): own starts, stops and ramps jolt too
        self._cmd_change = 0.0              # when the commanded motion last changed a lot
        self._moving_until = 0.0
        self.win = deque(maxlen=120)        # (t, ax, ay, az, gz) over the last ~1 s
        self.pending = None                 # a jolt being watched
        self._quiet_until = 0.0
        self.events = deque(maxlen=50)
        self.last = None                    # last finding (dict)
        self.vib = 0.0                      # vertical vibration (g, std over 0.5 s) while driving straight
        self.run_cur = {}                   # usual current while driving, by power band (A)
        self.rest_a = None                  # current with the wheels still (A)
        self._push_since = None
        self._still_since = None
        self.vib_short = 0.0                # the same over 0.3 s (stall check: reacts faster)
        self._push_t0, self._push_dir = None, 0   # since when the wheels push one way at a rolling power
        self.hold_until, self.hold_dir = 0.0, 0   # reflex: no power in hold_dir (+1 forward / -1 back) until then
        self.rec, self.rec_t0, self.rec_events, self.rec_marks = [], 0.0, [], []
        self._rec_last = 0.0
        self.saved = []
        self.lock = threading.Lock()
        robot.bus.on("imu", self.on_imu)
        threading.Thread(target=self._saver, daemon=True, name="bump-rec").start()

    def cfg(self):
        return self.r.cfg["bump"]

    # ------------------------------------------------------------------ inputs
    def on_cmd(self, left, right):
        """drive.out() / halt(): the wheel powers actually sent."""
        now = time.time()
        fwd, turn = (left + right) / 2, (left - right) / 2
        self.cmd_hist.append((now, fwd, turn))
        for t, f, tu in reversed(self.cmd_hist):         # compared with the last 0.3 s: catches fast ramps too
            if now - t > 0.3:
                break
            if abs(f - fwd) > 25 or abs(tu - turn) > 25:
                self._cmd_change = now
                break
        self.cmd = (float(left), float(right), now)
        if left or right:
            self._moving_until = now + 0.3
            self.r.battery.fast_until = now + 2.0      # sample the current 10x a second while driving

    def moving(self, now=None):
        return (now or time.time()) < self._moving_until

    def on_imu(self, imu):
        c = self.cfg()
        if not c["enabled"]:
            return
        now = imu.last
        ax, ay, az = imu.acc
        gz = imu.gyro[2]
        self.win.append((now, ax, ay, az, gz))
        moving = self.moving(now)
        self._record(now, imu, moving)
        if self.pending:
            self._watch(now, imu)
            return
        if not moving:
            self._push_since = self._still_since = None
            self.rest_a = self._ema(self.rest_a, self._amps(), 0.02)
            return
        l, r, _ = self.cmd
        fwd, turn = (l + r) / 2, (l - r) / 2
        straightish = abs(fwd) > 40 and abs(turn) < 0.5 * abs(fwd)
        recent = [s for s in self.win if now - 0.5 <= s[0]]
        if len(recent) > 5:
            self.vib = self._std([s[3] for s in recent])
            short = [s[3] for s in recent if now - 0.3 <= s[0]]
            self.vib_short = self._std(short) if len(short) > 4 else self.vib
        self._still_check(now, fwd, turn)                 # needs pushing, not steady steering (stuck after an edge)
        if not straightish or now - self._cmd_change < 0.35:
            return
        self._stall_check(now, fwd)
        if now < self._quiet_until:
            return
        base = [s for s in self.win if now - 0.6 <= s[0] <= now - 0.12]
        if len(base) < 4:
            return
        n = len(base)
        bax, bay, bgz = (sum(s[i] for s in base) / n for i in (1, 2, 4))
        dax, day, dgz = ax - bax, ay - bay, gz - bgz
        dh = math.hypot(dax, day)
        if dh > c["jolt_g"] or abs(dgz) > c["yaw_kick_dps"]:
            tof = self.r.tof.ahead_mm()
            self.pending = {"t": now, "g": dh, "dax": dax, "dps": dgz, "fwd": fwd, "yaw0": imu.yaw,
                            "p0": imu.pitch, "pmax": 0.0, "kick": dgz, "tof0": tof}
            self._reflex(now, fwd, float(c["look_s"]) + 0.15)   # wheels off now; what it was is decided after

    def _watch(self, now, imu):
        p = self.pending
        p["pmax"] = max(p["pmax"], abs(imu.pitch - p["p0"]))
        if abs(imu.gyro[2]) > abs(p["kick"]):        # the biggest yaw kick within the window tells the side
            p["kick"] = imu.gyro[2]
        if now - p["t"] < float(self.cfg()["look_s"]):
            return
        self.pending = None
        c = self.cfg()
        climb = p["pmax"] >= float(c["climb_deg"])
        kind = "over" if climb else "hit"
        if climb:
            self.hold_until = 0.0                    # a threshold: it may drive on
        else:
            self.hold_until = max(self.hold_until, now + float(c["hold_s"]))
        k = p["kick"]
        side = "front" if abs(k) < float(c["side_dps"]) else ("left" if k > 0 else "right")
        self._emit(kind, side, g=p["g"], dps=k, climb=p["pmax"], yaw=p["yaw0"], tof=p["tof0"], t=p["t"],
                   back=p["fwd"] < 0)

    def _still_check(self, now, fwd, turn):
        """Wheels driven at a rolling power but no vibration: not rolling (stuck on an edge, a rug, against a wall)."""
        c = self.cfg()
        pushing = abs(fwd) >= 55 and abs(turn) < 0.6 * abs(fwd)
        d = 1 if fwd > 0 else -1
        if not pushing or d != self._push_dir:
            self._push_t0, self._push_dir = (now if pushing else None), (d if pushing else 0)
        if not pushing or now - self._push_t0 < 0.35 or len([s for s in self.win if now - 0.3 <= s[0]]) < 5:
            self._still_since = None                     # (the first 0.35 s of a push still holds the start's shake)
            return
        if self.vib_short * 1000 < float(c["still_mg"]):
            self._still_since = self._still_since or now
            if now - self._still_since > float(c["still_s"]):
                self._still_since = None
                self._reflex(now, fwd, float(c["hold_s"]))
                self._emit("stall", "front", vib_mg=round(self.vib_short * 1000), amps=self._amps(),
                           yaw=self.r.imu.yaw, t=now, back=fwd < 0)
        else:
            self._still_since = None

    def _stall_check(self, now, fwd):
        """Pushing with much more current than usual for this power, the distance ahead not shrinking."""
        a = self._amps()
        if a is None or now - self.r.battery.fast_t > 0.5:
            self._push_since = None
            return
        band = int(abs(fwd) // 20)
        usual = self.run_cur.get(band)
        c = self.cfg()
        rest = self.rest_a or 0.3
        if usual is not None and a > usual * float(c["stall_factor"]) and a - rest > float(c["stall_min_a"]):
            self._push_since = self._push_since or now
            if now - self._push_since > float(c["stall_s"]):
                h = [x for x in self.r.tof.hist if now - x[0] < float(c["stall_s"]) and x[1]]
                closing = len(h) > 3 and h[0][1] - h[-1][1] > 40
                self._push_since = None
                if not closing:
                    self._reflex(now, fwd, float(c["hold_s"]))
                    self._emit("stall", "front", amps=round(a, 2), usual=round(usual, 2), yaw=self.r.imu.yaw, t=now,
                               back=fwd < 0)
        else:
            self._push_since = None
            self.run_cur[band] = self._ema(usual, a, 0.03)

    def _reflex(self, now, fwd, secs):
        """Wheels off at once (like a person letting go of the stick), and no power that way for `secs`."""
        if not self.cfg()["reflex"]:
            return
        self.hold_until, self.hold_dir = max(self.hold_until, now + secs), (1 if fwd > 0 else -1)
        try:
            self.r.motor.halt_now()
        except Exception:
            pass

    def blocks(self, fwd):
        """drive.out(): is power in this direction held back by the reflex right now?"""
        return time.time() < self.hold_until and fwd * self.hold_dir > 5

    @staticmethod
    def _std(v):
        m = sum(v) / len(v)
        return math.sqrt(sum((x - m) ** 2 for x in v) / len(v))

    def _amps(self):
        b = self.r.battery
        return b.i_fast if getattr(b, "ok", False) and b.state not in ("external", "unknown") else None

    @staticmethod
    def _ema(old, new, k):
        if new is None:
            return old
        return new if old is None else old + (new - old) * k

    def _emit(self, kind, side, **kw):
        ev = {"kind": kind, "side": side, **{k: (round(v, 2) if isinstance(v, float) else v) for k, v in kw.items()}}
        ev["time"] = time.strftime("%H:%M:%S", time.localtime(ev["t"]))
        self.last = ev
        self.events.append(ev)
        self._quiet_until = time.time() + 0.6
        with self.lock:
            if self.rec:
                self.rec_events.append(ev)
        what = {"hit": f"bumped into something ({side})", "over": "drove over something (threshold / edge?)",
                "stall": "stalled: pushing against something"}[kind]
        if kind != "stall":
            extra = f", jolt {ev.get('g', 0):.2f} g, yaw kick {ev.get('dps', 0):+.0f} deg/s, rose {ev.get('climb', 0):.1f} deg"
        elif "vib_mg" in ev:
            extra = f" (wheels driven but no rolling vibration: {ev['vib_mg']} mg, {ev.get('amps')} A)"
        else:
            extra = f", {ev['amps']} A vs usual {ev['usual']} A"
        self.r.log(f"bump: {what}{extra}")
        self.r.bus.emit("bump", ev)

    def recent(self, within=0.6, kinds=("hit", "stall")):
        """The last finding of these kinds if it happened within `within` s."""
        e = self.last
        if e and e["kind"] in kinds and time.time() - e["t"] < within:
            return e
        return None

    # ------------------------------------------------------------------ recorder
    def _record(self, now, imu, moving):
        if not self.cfg()["record"]:
            return
        with self.lock:
            if moving or (self.rec and now - self._rec_last < 2.0):
                if moving:
                    self._rec_last = now
                if not self.rec:
                    self.rec_t0, self.rec_events, self.rec_marks = now, [], []
                l, r, _ = self.cmd
                a = self.r.battery.i_fast if getattr(self.r.battery, "ok", False) else None
                d = self.r.tof.ahead_mm()
                self.rec.append([round((now - self.rec_t0) * 1000), *(round(v * 1000) for v in imu.acc),
                                 *(round(v * 10) for v in imu.gyro), round(imu.pitch * 10), round(imu.roll * 10),
                                 round(imu.yaw * 10), round(l), round(r), d if d is not None else -1,
                                 round(a * 1000) if a is not None else -1])
                if len(self.rec) > 100 * 900:          # 15 min at 100 Hz: save and start a new file
                    self._save_locked()

    def _saver(self):
        # The file is written OUTSIDE the lock and in chunks: on_imu takes the lock from the serial reader thread, and
        # one json.dumps of a 5-minute recording (35k rows) held the lock / the GIL for 0.3-0.5 s every 10 s; at 0.5 s
        # explore decided the IMU was gone (2026-11-19, a marker hunt ended "no IMU data").
        flushed = 0.0
        while True:
            time.sleep(1.0)
            job = None
            with self.lock:
                if self.rec and time.time() - self._rec_last > 3.0:
                    rows, self.rec = self.rec, []
                    if len(rows) >= 25:
                        job = self._snapshot(rows)
                elif self.rec and time.time() - flushed > 10:   # black box: a power cut mid-drive keeps all but ~10 s
                    flushed = time.time()
                    job = self._snapshot(list(self.rec))
            if job:
                self._write(*job)

    def _snapshot(self, rows):
        return rows, self.rec_t0, list(self.rec_events), list(self.rec_marks)

    def _save_locked(self):
        """Called with the lock held (the 15-minute split): hands the rows to a writer thread."""
        rows, self.rec = self.rec, []
        if len(rows) < 25:
            return None
        job = self._snapshot(rows)
        threading.Thread(target=self._write, args=job, daemon=True).start()
        return time.strftime("%Y%m%d_%H%M%S", time.localtime(job[1])) + ".json"

    def _write(self, rows, t0=None, events=None, marks=None):
        REC_DIR.mkdir(parents=True, exist_ok=True)
        t0 = self.rec_t0 if t0 is None else t0
        name = time.strftime("%Y%m%d_%H%M%S", time.localtime(t0)) + ".json"
        head = {"t0": t0, "cols": ["ms", "ax_mg", "ay_mg", "az_mg", "gx_ddps", "gy_ddps", "gz_ddps",
                                   "pitch_dd", "roll_dd", "yaw_dd", "left", "right", "tof_mm", "cur_ma"],
                "imu_hz": round(self.r.imu.hz), "cfg": dict(self.cfg()),
                "events": self.rec_events if events is None else events,
                "marks": self.rec_marks if marks is None else marks}
        try:
            tmp = REC_DIR / (name + ".tmp")
            with open(tmp, "w") as f:
                f.write(json.dumps(head, separators=(",", ":"))[:-1] + ',"rows":[')
                for i in range(0, len(rows), 1000):          # small pieces: other threads run in between
                    f.write(("," if i else "") + json.dumps(rows[i:i + 1000], separators=(",", ":"))[1:-1])
                    time.sleep(0.002)
                f.write("]}")
            tmp.replace(REC_DIR / name)
            for old in sorted(REC_DIR.glob("*.json"))[:-KEEP]:
                old.unlink()
            if name not in self.saved:
                self.saved = (self.saved + [name])[-KEEP:]
        except OSError as e:
            self.r.log(f"bump: could not save a drive recording: {e}", "warn")
        return name

    def mark(self, note="bumped"):
        """Owner's 'it bumped just now' (ground truth for tuning)."""
        now = time.time()
        with self.lock:
            if self.rec:
                self.rec_marks.append({"ms": round((now - self.rec_t0) * 1000), "note": str(note)[:80]})
                return True, "marked"
        return False, "not driving (nothing being recorded)"

    def save(self):
        with self.lock:
            return self._save_locked()

    def recordings(self):
        return [{"name": p.name, "kb": round(p.stat().st_size / 1024)} for p in sorted(REC_DIR.glob("*.json"))[-KEEP:]] \
            if REC_DIR.exists() else []

    # ------------------------------------------------------------------ run settings
    def fast_imu(self, on):
        """Faster IMU stream during autonomous runs: short jolts show up better at 100 Hz than at 50."""
        try:
            hz = int(self.cfg()["imu_hz"]) if on else 50
            self.r.motor.cmd(f"IMU {hz}")
        except Exception:
            pass

    def status(self):
        c = self.cfg()
        return {"cfg": c, "events": list(self.events)[-20:], "vib_g": round(self.vib, 3),
                "run_amps": {f"{k * 20}-{k * 20 + 19}": round(v, 2) for k, v in sorted(self.run_cur.items())},
                "rest_amps": round(self.rest_a, 2) if self.rest_a is not None else None,
                "recording": bool(self.rec), "recordings": self.recordings()}

    def set_cfg(self, data):
        c = self.cfg()
        changed = []
        for k, v in data.items():
            if k in DEFAULTS:
                c[k] = type(DEFAULTS[k])(v) if not isinstance(DEFAULTS[k], bool) else bool(v)
                changed.append(k)
        self.r.cfg.save()
        return {"ok": True, "changed": changed, "cfg": c}
