"""Onboard steering and remote control (owner, 2026-11-08: "build the onboard steering, as well as remote control steering").

The control loops run here, on the robot, next to the IMU (yaw at 50 Hz) and the motor link. Steered from a laptop over
Wi-Fi, 90 degree turns came out as 100-182 degrees; here every yaw sample is seen, so turns stop where they should.

POST /api/drive with one move or {"seq": [moves...]} (runs in the background; GET /api/drive shows progress):
  {"cmd": "turn", "deg": 90}                     spin in place, + = left (IMU closed loop)
  {"cmd": "forward" | "back", "secs": 1, "speed": 100}   straight, holding the heading with the IMU
  {"cmd": "arc", "left": 45, "right": 120, "secs": 1}     raw wheel powers
  {"cmd": "wiggle", "n": 6, "speed": 110, "secs": 0.2}
  {"cmd": "wait", "secs": 1}   {"cmd": "say", "text": "..."}   {"cmd": "ask", "q": "...", "opts": ["Start", "Cancel"]}
  {"cmd": "stop"}              (also cancels a running sequence)
POST /api/drive/rc {"x": -1..1 (+ = right), "y": -1..1 (+ = forward), "max": 0-127}: send every 100-200 ms while
driving; the wheels stop 0.4 s after the last one (and the motor firmware 0.5 s after that). Driving straight holds
the heading with the IMU.
Everything needs motors_enabled (owner only) and is capped by motor_max.
POST /api/drive/mode {"reverse": bool, "assist": bool} (Pip Mobile, 2026-12-09):
  reverse: the joystick drives the other way round (the back is the front): forward/back flip, a turn is still the same
    turn on the screen, and a phone switches to its selfie camera (not mirrored). Joystick only; until robotd restarts.
  assist ("smart steer", config drive.assist): heading lock. Turning, the stick drives the wheels as usual; once the
    stick is straight again and the turn has settled, the heading is locked and a loop here (20 Hz, gyro) holds it, so
    carpet or one dragging wheel cannot pull the robot off course. (A first version steered a target heading all the
    time: on carpet it overshot and lurched, owner 2026-12-09.)
"""
import threading
import time

TURN_MAX = 95      # spin power cap: faster spins pass the MPU-6050's 250 deg/s range and the yaw undercounts
TURN_MIN = 62      # below this a spin often does not start (the front skids drag)
TOL = 4.0          # degrees: close enough
COAST = 0.10       # seconds of turning that still happen after the power goes off (tuned on 2026-11-08)
KH = 2.5           # heading hold: power per degree of heading error
RAMP_UP = 400      # power per second when speeding up (0 -> 100 in 0.25 s) instead of jumping (owner, 2026-11-19:
RAMP_DOWN = 700    # full throttle at once wears the gears and hubs). Slowing / reversing; obstacle stops stay instant
# smart steer (assist, heading lock): turn power u (+ = left) = AKP * heading error + integral - AKD * yaw rate
AKP, AKI, AKD = 1.5, 0.6, 0.06   # power per degree, per degree-second, per deg/s
AI_MAX = 15.0      # integral limit (power)
AU_MAX = 0.4       # the correction never exceeds this share of the power cap (the driver stays in charge)
SETTLE_DPS = 20.0  # after a turn, the heading is locked once the yaw rate is below this...
SETTLE_S = 0.4     # ...or this long after the stick went straight


def wrap(d):
    return (d + 180) % 360 - 180


class Drive:
    def __init__(self, robot):
        self.r = robot
        self.lock = threading.Lock()                     # one move or sequence at a time
        self.cancel = threading.Event()
        self.state = {"busy": False, "step": "", "log": [], "error": ""}
        self.rc_until, self.rc_on, self.rc_hold = 0.0, False, None
        self._last_out = (None, 0.0)
        self._ramp = [0.0, 0.0, 0.0]                     # wheel powers last sent (left, right) and when
        self.reverse = False                             # joystick: the back is the front (see the module doc)
        self._stick = (0.0, 0.0, 0)                      # assist: the last joystick x, y (reverse applied) and cap
        self._as = None                                  # assist: {"Y": yaw turned, "last", "T": target or None, "i", "t", "st"}
        self._alock = threading.Lock()                   # rc() and _rc_watch both step the assist loop
        threading.Thread(target=self._rc_watch, daemon=True, name="drive-rc").start()

    # ------------------------------------------------------------------ wheels
    def wheels(self):
        w = self.r.cfg.data.get("wheels") or {}
        if not (w.get("left") and w.get("right")):
            raise RuntimeError("run the wheels test first (Tests > Wheel setup)")
        return w

    def out(self, left, right, keep=0.25, force=False, ramp=True):
        """Wheel powers -127..127 (+ = forward). robotd keeps them on for `keep` s unless something newer arrives.
        ramp: True = speed up and slow down gradually (RAMP_UP / RAMP_DOWN), "up" = only speeding up (turns: their
        stopping point is tuned for an instant stop), False = as given. Stops for a bump or an obstacle are instant."""
        w = self.wheels()
        instant = not ramp
        bump = getattr(self.r, "bump", None)
        if bump and bump.blocks((left + right) / 2):
            left = right = 0                             # just felt a hit or a stall that way: do not push on
            instant = True
        tof = getattr(self.r, "tof", None)
        if tof:
            left, right = tof.guard(left, right)       # distance sensor: less forward power near an obstacle, none at the stop distance
            instant = instant or tof.blocked(0.05)
        cap = min(127, int(self.r.cfg["motor_max"]))
        m = max(abs(left), abs(right))
        if m > cap:                                      # scale both down together: clipping each wheel on its own
            left, right = left * cap / m, right * cap / m   # threw away the steering at full power (2026-11-08: 44 deg drift)
        left, right = self._ramped(left, right, instant, down=ramp is True)
        vals = [0] * 8
        for side, v in (("left", left), ("right", right)):
            c = w[side]
            vals[c["ch"] - 1] = int(max(-127, min(127, round(v * (c.get("dir") or 1)))))
        now = time.time()
        if not force and self._last_out[0] == vals and now - self._last_out[1] < 0.08:
            return                                       # same command very recently: the keepalive covers it
        self._last_out = (vals, now)
        self.r.motor.drive(vals, keep)                   # PermissionError when the motors are locked
        bump = getattr(self.r, "bump", None)
        if bump:
            bump.on_cmd(left, right)                     # the IMU bump check needs to know what the wheels were told

    def _ramped(self, left, right, instant, down=True):
        """Limit how fast each wheel's power changes (gentle on gears, hubs and the wheels' grip on the shafts)."""
        now = time.time()
        dt = min(0.1, max(0.0, now - self._ramp[2]))
        if not (self._ramp[0] or self._ramp[1]):
            dt = min(dt, 0.04)                           # from standing still: start with a small step
        if instant or not (self.r.cfg.data.get("drive") or {}).get("ramp", True):
            self._ramp = [float(left), float(right), now]
            return left, right
        res = []
        for cur, v in zip(self._ramp[:2], (left, right)):
            speeding_up = abs(v) > abs(cur) and (cur == 0 or (v > 0) == (cur > 0))
            if not speeding_up and not down:
                res.append(float(v))
                continue
            lim = (RAMP_UP if speeding_up else RAMP_DOWN) * dt
            res.append(cur + max(-lim, min(lim, v - cur)))
        self._ramp = [res[0], res[1], now]
        return res[0], res[1]

    def halt(self):
        self._ramp = [0.0, 0.0, time.time()]
        self._last_out = (None, 0.0)
        self.r.motor.stop()
        bump = getattr(self.r, "bump", None)
        if bump:
            bump.on_cmd(0, 0)

    def stop(self):
        self.cancel.set()
        self.rc_until, self.rc_on = 0.0, False
        self.halt()

    def _imu_ok(self):
        if time.time() - self.r.imu.last > 0.5:
            raise RuntimeError("no IMU data: cannot steer blind")

    # ------------------------------------------------------------------ moves
    def turn(self, deg, speed=None):
        """Spin in place by deg (+ = left) using the IMU. Returns the degrees actually turned."""
        speed = max(TURN_MIN, min(int(speed or TURN_MAX), TURN_MAX))
        imu = self.r.imu
        self._imu_ok()
        last, turned = imu.yaw, 0.0
        t0, still_since, boost, stuck_since = time.time(), None, 0, None
        self.turn_blocked = False
        limit = 2.5 + abs(deg) / 60
        try:
            while not self.cancel.is_set() and time.time() - t0 < limit:
                self._imu_ok()
                y = imu.yaw
                turned += wrap(y - last)
                last = y
                rate = imu.gyro[2]                       # deg/s, + = turning left
                err = deg - turned
                if abs(err) <= TOL and abs(rate) < 15:
                    break
                ahead = err - rate * COAST               # what is left after coasting
                if abs(ahead) <= TOL:
                    p = 0
                else:
                    p = min(speed, TURN_MIN + boost + 0.6 * abs(ahead))
                    p = p if ahead > 0 else -p
                if p and abs(rate) < 10:                 # pushing but not turning: a little more power, then give up
                    still_since = still_since or time.time()
                    stuck_since = stuck_since or time.time()
                    if time.time() - stuck_since > 0.9:  # wedged: spinning the wheels harder only wrecks them
                        self.turn_blocked = True
                        self.r.log(f"turn blocked after {turned:+.0f} of {deg:+.0f} deg: not forcing it")
                        break
                    if time.time() - still_since > 0.25:
                        boost, still_since = min(boost + 6, 18), None
                else:
                    still_since = stuck_since = None
                self.out(-p, p, keep=0.15, ramp="up")
                time.sleep(0.01)
        finally:
            self.halt()
        time.sleep(0.25)
        turned += wrap(imu.yaw - last)
        return turned

    def straight(self, secs, speed=100, back=False):
        """Drive straight for secs, holding the heading with the IMU. Returns the heading error at the end (degrees)."""
        w = self.wheels()
        trim = int(w.get("trim", 10))                    # + = the right wheel needs more power to go straight
        s = -1 if back else 1
        imu = self.r.imu
        self._imu_ok()
        last, turned = imu.yaw, 0.0
        t0 = time.time()
        self.stopped_for = None
        try:
            while not self.cancel.is_set():
                el = time.time() - t0
                if el >= secs:
                    break
                tof = getattr(self.r, "tof", None)
                if not back and tof and tof.blocked() and el > 0.3:
                    self.stopped_for = tof.blocked_mm      # something in the way: end the move here
                    break
                bump = getattr(self.r, "bump", None)
                hit = bump and bump.recent(0.3)
                if hit and hit.get("back", False) == back:
                    self.stopped_for = "bump"              # felt a bump (IMU) or stalled: end the move here
                    break
                y = imu.yaw
                turned += wrap(y - last)
                last = y
                corr = max(-35, min(35, -KH * turned))   # turned left (+) -> push the left wheel more
                base = s * speed * min(1.0, 0.4 + el / 0.25)   # soft start
                self.out(base - corr, base + corr + s * trim, keep=0.15)
                time.sleep(0.02)
        finally:
            self.halt()
        time.sleep(0.2)
        turned += wrap(imu.yaw - last)
        return turned

    def timed(self, left, right, secs):
        t0 = time.time()
        bump = getattr(self.r, "bump", None)
        try:
            while not self.cancel.is_set() and time.time() - t0 < secs:
                hit = bump and bump.recent(0.3) if time.time() - t0 > 0.15 else None
                if hit and hit.get("back", False) == (left + right < 0):
                    break                                # stuck that way too: stop instead of grinding
                self.out(left, right, keep=0.15)
                time.sleep(0.05)
        finally:
            self.halt()

    def run_step(self, m):
        c = str(m.get("cmd", "")).lower()
        f = lambda k, d: float(m.get(k, d))
        if c == "turn":
            return f"turned {self.turn(f('deg', 90), m.get('speed')):+.0f} of {f('deg', 90):+.0f} deg"
        if c in ("forward", "back"):
            err = self.straight(min(f("secs", 0.6), 5), int(f("speed", 100)), back=c == "back")
            if getattr(self, "stopped_for", None) == "bump":
                return f"{c}: stopped early, I bumped into something"
            if getattr(self, "stopped_for", None):
                return f"{c}: stopped early, something {self.stopped_for / 10:.0f} cm ahead"
            return f"{c} {f('secs', 0.6):.1f}s, heading drift {err:+.0f} deg"
        if c == "arc":
            self.timed(f("left", 60), f("right", 100), min(f("secs", 1), 5))
            return "arc done"
        if c == "wiggle":
            sp, dt = f("speed", 110), f("secs", 0.2)
            for i in range(int(f("n", 6))):
                if self.cancel.is_set():
                    break
                k = 1 if i % 2 else -1
                self.timed(-k * sp, k * sp, dt)
            return "wiggled"
        if c == "wait":
            end = time.time() + min(f("secs", 1), 30)
            while time.time() < end and not self.cancel.is_set():
                time.sleep(0.05)
            return "waited"
        if c == "say":
            threading.Thread(target=self.r.voice.speak, args=(str(m.get("text", ""))[:200], m.get("mood")), daemon=True).start()
            return "said"
        if c == "ask":                                   # e.g. "Start recording, then tap Start"
            opts = m.get("opts") or ["Start", "Cancel"]
            ans = self.r.api.ask_owner(m.get("title", "Drive"), str(m.get("q", "Ready?")), opts, f("timeout", 300))
            if ans != opts[0]:
                self.cancel.set()
            return f"owner answered {ans}"
        if c == "stop":
            self.halt()
            return "stopped"
        raise ValueError(f"unknown move {c!r}")

    def start(self, steps):
        """Run moves in the background (one sequence at a time). Returns (ok, message)."""
        self.wheels()
        if not self.r.cfg["motors_enabled"]:
            raise PermissionError("motors are locked (owner: unlock them first)")
        if not self.lock.acquire(blocking=False):
            return False, "already driving (send stop first)"
        self.cancel.clear()
        self.rc_on = False
        self.state = {"busy": True, "step": "", "log": [], "error": "", "t0": time.time()}

        def go():
            try:
                for i, m in enumerate(steps[:100]):
                    if self.cancel.is_set():
                        self.state["log"].append("cancelled")
                        break
                    self.state["step"] = f"{i + 1}/{len(steps)} {m.get('cmd')}"
                    t = time.time()
                    res = self.run_step(m)
                    self.state["log"].append(f"{m.get('cmd')}: {res} ({time.time() - t:.1f}s)")
            except Exception as e:
                self.state["error"] = str(e)
                self.r.log(f"drive: {e}", "warn")
            finally:
                self.halt()
                self.state["busy"], self.state["step"] = False, ""
                self.lock.release()
        threading.Thread(target=go, daemon=True, name="drive-seq").start()
        return True, f"driving: {len(steps)} move(s)"

    # ------------------------------------------------------------------ remote control
    def rc(self, x, y, maxp=None):
        """Joystick: x + = right, y + = forward (-1..1). Must be repeated every 100-200 ms; stops 0.4 s after the last."""
        if not self.r.cfg["motors_enabled"]:
            raise PermissionError("motors are locked (owner: unlock them first)")
        if self.state.get("busy"):
            self.cancel.set()                            # the joystick wins over a running sequence
        x, y = max(-1.0, min(1.0, float(x))), max(-1.0, min(1.0, float(y)))
        if self.reverse:
            y = -y                                       # a turn stays the same turn as seen from the new front
        cap = min(int(maxp or self.r.cfg["motor_max"]), self.r.cfg["motor_max"])
        if abs(x) < 0.08 and abs(y) < 0.08:
            self.rc_on, self.rc_hold, self._as = False, None, None
            self.halt()
            return 0, 0
        if self.assist():
            self._stick = (x, y, cap)
            self.rc_on, self.rc_until = True, time.time() + 0.4
            L, R = self._assist_step()                   # at once, then 20 times a second in _rc_watch
            return int(L), int(R)
        L, R = y + x, y - x
        m = max(1.0, abs(L), abs(R))
        L, R = L / m * cap, R / m * cap
        if abs(y) > 0.3 and abs(x) < 0.12:               # driving straight: hold the heading like straight() does
            imu = self.r.imu
            if self.rc_hold is None:
                self.rc_hold = [imu.yaw, imu.yaw, 0.0]  # [start yaw, last yaw, turned]
            h = self.rc_hold
            h[2] += wrap(imu.yaw - h[1])
            h[1] = imu.yaw
            corr = max(-30, min(30, -KH * h[2]))
            s = 1 if y > 0 else -1
            L, R = L - corr, R + corr + s * int(self.wheels().get("trim", 10))
        else:
            self.rc_hold = None
            if abs(y) < 0.3:                             # mostly spinning: keep it inside the gyro's range
                L, R = max(-TURN_MAX, min(TURN_MAX, L)), max(-TURN_MAX, min(TURN_MAX, R))
        self.rc_on, self.rc_until = True, time.time() + 0.4
        self.out(L, R, keep=0.3, force=True)
        return int(L), int(R)

    def assist(self):
        return bool((self.r.cfg.data.get("drive") or {}).get("assist"))

    def set_mode(self, reverse=None, assist=None):
        """Owner switches (web Live tab): reverse (joystick + camera), assist (smart steer, saved in config)."""
        if assist is not None:
            self.r.cfg.data.setdefault("drive", {})["assist"] = bool(assist)
            self.r.cfg.save()
            self._as = None
        if reverse is not None and bool(reverse) != self.reverse:
            self.reverse = bool(reverse)
            self._as, self.rc_hold = None, None
            refresh = getattr(self.r.cam, "refresh", None)   # a phone: selfie camera while reversed
            if refresh:
                try:
                    refresh()
                except Exception as e:
                    self.r.log(f"camera switch failed: {e!r}", "warn")
        self.r.log(f"driving mode: {'reverse' if self.reverse else 'forward'}, smart steer {'on' if self.assist() else 'off'}")

    def _assist_step(self):
        """Smart steer: one step of the heading loop. The joystick (self._stick) moves a target heading; the gyro
        keeps the robot on it. Without fresh IMU data it falls back to the plain stick mixing."""
        with self._alock:
            return self._assist_step_locked()

    def _assist_step_locked(self):
        x, y, cap = self._stick
        imu, now = self.r.imu, time.time()
        L, R = y + x, y - x                              # the plain stick mixing: always the base
        m = max(1.0, abs(L), abs(R))
        L, R = L / m * cap, R / m * cap
        bump = getattr(self.r, "bump", None)
        held = bool(bump and bump.blocks(y * cap))
        if now - imu.last > 0.5 or abs(y) < 0.3:         # no IMU, or mostly spinning: plain driving
            self._as = None
            if abs(y) < 0.3:
                L, R = max(-TURN_MAX, min(TURN_MAX, L)), max(-TURN_MAX, min(TURN_MAX, R))
        else:
            a = self._as
            if a is None:
                a = self._as = {"Y": 0.0, "last": imu.yaw, "T": 0.0 if abs(x) < 0.08 else None, "i": 0.0, "t": now, "st": now}   # from standing: lock at once
            dt = max(0.0, min(0.2, now - a["t"]))
            a["t"] = now
            a["Y"] += wrap(imu.yaw - a["last"])          # heading turned since the stick went on (no wrap-around)
            a["last"] = imu.yaw
            if abs(x) >= 0.08 or held:                   # the driver is turning (or a bump holds the wheels): no lock
                a["T"], a["i"], a["st"] = None, 0.0, now
            elif a["T"] is None and (abs(imu.gyro[2]) < SETTLE_DPS or now - a["st"] > SETTLE_S):
                a["T"] = a["Y"]                          # straight again and settled: lock this heading
            if a["T"] is not None:
                err = a["T"] - a["Y"]
                a["i"] = max(-AI_MAX, min(AI_MAX, a["i"] + AKI * err * dt))
                lim = AU_MAX * cap
                u = max(-lim, min(lim, AKP * err + a["i"] - AKD * imu.gyro[2]))
                L, R = L - u, R + u                      # out() scales both down together past the cap
        self.out(L, R, keep=0.3, force=True)
        return L, R

    def _rc_watch(self):
        while True:
            time.sleep(0.05)
            if self.rc_on and time.time() > self.rc_until:   # the phone stopped sending: stop the wheels
                self.rc_on, self.rc_hold, self._as = False, None, None
                try:
                    self.halt()
                except Exception:
                    pass
            elif self.rc_on and self._as is not None and self.assist():
                try:
                    self._assist_step()
                except Exception as e:
                    self.rc_on = False
                    self.r.log(f"smart steer stopped: {e!r}", "warn")
                    try:
                        self.halt()
                    except Exception:
                        pass

    def status(self):
        return {**{k: v for k, v in self.state.items() if k != "t0"}, "rc": self.rc_on, "reverse": self.reverse,
                "assist": self.assist(),
                "motors_enabled": self.r.cfg["motors_enabled"], "motor_max": self.r.cfg["motor_max"],
                "yaw": round(self.r.imu.yaw, 1), "wheels": bool((self.r.cfg.data.get("wheels") or {}).get("left"))}
