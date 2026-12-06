"""Moving on its own with the laser distance sensor (robotd/tof.py): explore, come closer, follow (owner, 2026-11-18).

- approach(cm): drive straight until something is `cm` away, slowing down on the way (for a photo, to say hello).
- follow(secs, cm): keep `cm` from whatever is in front (a person's legs): forward when it moves away, back a little
  when it comes closer, wait when it is gone. The single beam only sees straight ahead, so it follows forward/back,
  and when the target is lost for a while it sweeps left and right once to find the nearest thing again.
- explore(secs): drive where there is room; when something is in the way (or it seems stuck), back off, look around
  and head for the most open direction. Avoids what the beam sees: things lower than ~10 cm (cables, feet of chairs)
  can still stop it, which is what the stuck check is for.

Every run needs motors_enabled and asks Start on the touchscreen first, unless ask=False (the owner's own web buttons,
and since 2026-11-19 the owner allows autonomous runs without asking). Every run shows a Stop button on the
touchscreen. Stop: that button, POST /api/explore {"cmd": "stop"}, or the web drive STOP button. Runs end on their own after `secs` or on low battery.
"""
import threading
import time

from .drive import KH, wrap
from .tof import FAR_MM

CRUISE = 85          # forward power while exploring (the guard scales it down near things)
MIN_MOVE = 55        # below this power the wheels do not turn


class Explore:
    def __init__(self, robot):
        self.r = robot
        self.state = {"busy": "", "log": [], "error": "", "result": ""}
        self.cancel = threading.Event()
        self._asked = False
        self._pegged = None                               # since when the heading hold is at full correction
        self._hunt = False                                # explore(markers=True) under way
        robot.bus.on("answer", self._on_answer)

    # ------------------------------------------------------------------ helpers
    def _note(self, msg):
        self.state["log"] = (self.state["log"] + [time.strftime("%H:%M:%S ") + msg])[-30:]

    def _check(self):
        r = self.r
        if self.cancel.is_set() or r.drive.cancel.is_set():
            raise _Stop("stopped")
        if r.battery.ok and r.battery.state == "crit":
            raise _Stop("battery almost empty")
        if time.time() - r.imu.last > 0.5:                # a short gap: stop the wheels and wait for it to come back
            gap0 = r.imu.last
            r.drive.halt()
            while time.time() - r.imu.last > 0.5 and time.time() - gap0 < 3.0:
                time.sleep(0.05)
            if time.time() - r.imu.last > 0.5:
                raise _Stop("no IMU data")
            r.log(f"explore: the IMU was quiet for {r.imu.last - gap0:.1f} s; carrying on", "warn")

    def _ahead(self):
        d = self.r.tof.ahead_mm()
        t0 = time.time()
        while d is None and time.time() - t0 < 2.0:      # nose up over an edge, or a short gap: wait, wheels stopped
            if time.time() - t0 > 0.15:
                self.r.drive.halt()
            time.sleep(0.1)
            d = self.r.tof.ahead_mm()
        if d is None:
            raise _Stop("no distance readings")
        return d

    def _drive(self, power, hold):
        """Straight at `power` (+ forward), holding the heading in hold = [last yaw, turned]."""
        y = self.r.imu.yaw
        hold[1] += wrap(y - hold[0])
        hold[0] = y
        corr = max(-30, min(30, -KH * hold[1]))
        if abs(corr) >= 30 and abs(hold[1]) > 25:         # full correction and still off course: a wheel is not pulling
            self._pegged = self._pegged or time.time()
            if time.time() - self._pegged > 2.0:
                raise _Stop("I can't drive straight: a wheel may be loose, stuck or slipping. Please check my wheels")
        else:
            self._pegged = None
        trim = int(self.r.drive.wheels().get("trim", 10)) * (1 if power > 0 else -1)
        self.r.drive.out(power - corr, power + corr + trim, keep=0.2)

    def why_not(self):
        r = self.r
        if not r.cfg["motors_enabled"]:
            return "motors are locked (unlock them in the web app, Live tab)"
        if not (r.tof.present and time.time() - r.tof.last < 1):
            return "the distance sensor is not sending readings"
        if not (r.cfg.data.get("wheels") or {}).get("left"):
            return "run the wheels test first"
        if r.battery.ok and r.battery.state in ("crit", "external"):
            return "battery almost empty" if r.battery.state == "crit" else "on USB power the wheels have no power"
        if self.state["busy"]:
            return "busy: " + self.state["busy"]
        if r.wheelie.busy:
            return "busy with a wheelie"
        return ""

    def start(self, kind, ask=True, **kw):
        """Run approach / follow / explore in the background -> (ok, message)."""
        fn = {"approach": self.approach, "follow": self.follow, "explore": self.explore}.get(kind)
        if not fn:
            return False, f"unknown: {kind}"
        why = self.why_not()
        if why:
            return False, why
        if not self.r.drive.lock.acquire(blocking=False):
            return False, "already driving"
        self.cancel.clear()
        self.r.drive.cancel.clear()
        self.state = {"busy": kind, "log": [], "error": "", "result": "", "t0": time.time()}

        def go():
            r = self.r
            try:
                if ask:
                    what = {"approach": f"I drive forward until something is {kw.get('cm', 30)} cm away.",
                            "follow": f"I follow whatever is in front of me for {kw.get('secs', 60):.0f} s, "
                                      f"keeping {kw.get('cm', 50)} cm away.",
                            "explore": f"I drive around on my own for {kw.get('secs', 60):.0f} s, "
                                       "turning away from walls" + (", looking for the wall markers." if kw.get("markers")
                                                                    else ".")}[kind]
                    ans = r.api.ask_owner(kind.capitalize(), what + " Floor clear of cables? Tap Start.", ["Start", "Cancel"], 120)
                    if ans != "Start":
                        r.log(f"explore: not started (the Start question returned {ans!r})")
                        self.state["result"] = "cancelled"
                        return
                # Always a Stop button on the screen, also for runs started without asking (owner, 2026-11-19: a wheel
                # came off mid-run and the only way to stop the spinning motor was cutting the power).
                r.cyd.send({"t": "ask", "id": "explore:stop", "title": kind.capitalize(),
                            "q": "Running. Tap Stop to stop me.", "opts": ["Stop"]})
                self._asked = True
                r.bump.fast_imu(True)                     # 100 Hz IMU: short jolts show up better
                res = fn(**kw)
                self.state["result"] = res
            except _Stop as e:
                self.state["result"] = f"{kind} ended: {e}"
            except Exception as e:
                self.state["error"] = str(e)
                self.state["result"] = f"{kind} failed: {e}"
                r.log(f"explore: {e!r}", "warn")
            finally:
                try:
                    r.drive.halt()
                    r.bump.fast_imu(False)
                finally:
                    r.drive.lock.release()
                    if self._asked:                       # replaces the Stop question (the screen has no 'close')
                        r.cyd.send({"t": "ask", "id": "", "title": kind.capitalize(), "q": self.state["result"][:300], "opts": ["OK"]})
                        self._asked = False
                    self.state["busy"] = ""
                    if self.state["result"] and self.state["result"] != "cancelled":
                        r.log(f"explore: {self.state['result']}")
                        threading.Thread(target=r.voice.speak, args=(self.state["result"],), daemon=True).start()
        threading.Thread(target=go, daemon=True, name="explore").start()
        return True, f"{kind}: asking Start on my screen" if ask else f"{kind} started"

    def _on_answer(self, aid, choice):
        if aid == "explore:stop" and self.state["busy"]:
            self.stop()

    def stop(self):
        self.cancel.set()
        self.r.drive.cancel.set()                         # also ends a turn that is under way
        self.r.drive.halt()
        return "stopping"

    # ------------------------------------------------------------------ come closer
    def approach(self, cm=30, speed=80, max_secs=15):
        cm = max(float(self.r.tof.cfg()["stop_cm"]) + 3, min(200.0, float(cm)))
        target = cm * 10
        hold, t0 = [self.r.imu.yaw, 0.0], time.time()
        d = self._ahead()
        if d >= FAR_MM:
            return "nothing in front of me to drive up to"
        if d <= target + 30:
            return f"I'm already {d / 10:.0f} cm away"
        self._note(f"approach from {d / 10:.0f} to {cm:.0f} cm")
        while time.time() - t0 < max_secs:
            self._check()
            if self.r.bump.recent():
                self.r.drive.halt()
                return "stopped: I bumped into something on the way"
            d = self._ahead()
            gap = d - target
            if gap <= 20:
                break
            p = max(MIN_MOVE, min(speed, MIN_MOVE + gap * 0.15))   # slow down over the last ~20 cm
            self._drive(p, hold)
            time.sleep(0.03)
        self.r.drive.halt()
        time.sleep(0.4)
        d = self._ahead()
        return f"stopped {d / 10:.0f} cm away" if d < FAR_MM else "lost sight of it"

    # ------------------------------------------------------------------ follow
    def follow(self, secs=60, cm=50, give_up=1500):
        target, band = float(cm) * 10, 80
        t_end = time.time() + min(float(secs), 600)
        hold, lost_since, swept, moves = [self.r.imu.yaw, 0.0], None, False, 0
        while time.time() < t_end:
            self._check()
            d = self._ahead()
            if d >= give_up:                              # nothing close: wait, then look for it once
                self.r.drive.halt()
                lost_since = lost_since or time.time()
                if time.time() - lost_since > 3 and not swept:
                    swept = True
                    self._note("lost it: sweeping")
                    if not self._sweep_to_nearest(give_up):
                        self._note("nothing found")
                    hold = [self.r.imu.yaw, 0.0]
                time.sleep(0.1)
                continue
            lost_since, swept = None, False
            if self.r.bump.recent():                      # touched something (a foot?): give it room
                self._note("bumped: backing off")
                self.r.drive.timed(-65, -65, 0.4)
                hold = [self.r.imu.yaw, 0.0]
                continue
            err = d - target
            if abs(err) < band:
                self.r.drive.halt()
            elif err > 0:
                self._drive(max(MIN_MOVE, min(100, MIN_MOVE + err * 0.12)), hold)
                moves += 1
            else:
                self._drive(-max(MIN_MOVE, min(75, MIN_MOVE - err * 0.15)), hold)   # never fast backwards: no rear eyes
                moves += 1
            time.sleep(0.05)
        self.r.drive.halt()
        return f"followed for {secs:.0f} s" + ("" if moves else " (nothing moved in front of me)")

    def _sweep_to_nearest(self, limit):
        """Turn 60 left, 120 right, back, noting the distance; face the nearest thing closer than limit."""
        r, seen, start = self.r, [], self.r.imu.yaw
        r.tof._scan = []
        try:
            for deg in (60, -120, 60):
                self._check()
                r.drive.turn(deg, speed=70)
        finally:
            pts, r.tof._scan = r.tof._scan or [], None
        for yaw, mm in pts:
            if mm < limit:
                seen.append((mm, wrap(yaw - start)))
        if not seen:
            return False
        mm, rel = min(seen)
        here = wrap(r.imu.yaw - start)
        r.drive.turn(wrap(rel - here), speed=70)
        self._note(f"found something {mm / 10:.0f} cm at {rel:+.0f} deg")
        return True

    # ------------------------------------------------------------------ explore
    def explore(self, secs=60, markers=False, quiet=180, want=0):
        """markers: hunt for the wall markers too (markers.py): the camera watches, the look-around sweep pauses every
        45 deg for a sharp frame, and the run ends early once `want` markers are found or nothing new turned up for
        `quiet` s (after at least one)."""
        if not markers:
            return self._explore(secs)
        r = self.r
        r.markers.start("explore")
        self._hunt = True
        try:
            res = self._explore(secs, quiet=float(quiet), want=int(want))
        finally:
            self._hunt = False
            r.markers.stop()
        f = r.markers.found()
        return res + (f"; found {len(f)} marker{'s' if len(f) != 1 else ''}: " + ", ".join(f"#{i}" for i in f)
                      if f else "; no markers found")

    def _explore(self, secs=60, quiet=0.0, want=0):
        r = self.r
        t_end = time.time() + min(float(secs), 900)
        hold, turns, metres = [r.imu.yaw, 0.0], 0, 0.0
        last_d, last_t, still_since = None, time.time(), None
        t0, avoid = time.time(), None
        while time.time() < t_end:
            self._check()
            if self._hunt:
                f, last = r.markers.found(), r.markers.last_new()
                if want and len(f) >= want:
                    self._note(f"all {want} markers found")
                    break
                if quiet and f and time.time() - last > quiet:
                    self._note(f"no new marker for {quiet:.0f} s: done")
                    break
            d = self._ahead()
            room = d >= FAR_MM or d > (float(r.tof.cfg()["stop_cm"]) + 25) * 10
            hit = r.bump.recent()
            if hit:
                room = False
                avoid = hit["side"]
                self._note(f"bumped ({hit['kind']}, {hit['side']})")
            elif room:
                self._drive(CRUISE, hold)
                # stuck: pushing forward but the distance ahead is not shrinking (and something is in range)
                if d < FAR_MM and last_d is not None and abs(last_d - d) < 15:
                    still_since = still_since or time.time()
                else:
                    still_since = None
                    if last_d is not None and d < last_d:
                        metres += (last_d - d) / 1000
                last_d = d if d < FAR_MM else None
                if not (still_since and time.time() - still_since > 1.2):
                    time.sleep(0.05)
                    continue
                self._note("stuck? backing off")
            elif not hit:
                self._note(f"wall {d / 10:.0f} cm ahead")
            r.drive.halt()
            r.drive.timed(-70, -70, 0.7 if hit else 0.5)  # back off a little (no rear sensor: short)
            late = r.bump.recent(1.5, ("hit",))           # a hit is told ~0.4 s after the jolt: often after the wall check
            if late and not avoid:
                avoid = late["side"]
                self._note(f"bumped ({late['side']}) too")
            self._check()
            best = self._best_heading(avoid)
            avoid = None
            turns += 1
            self._note(f"turning {best:+.0f} deg")
            r.drive.turn(best, speed=75)
            hold, last_d, still_since = [r.imu.yaw, 0.0], None, None
        r.drive.halt()
        ev = [e for e in r.bump.events if e["t"] >= t0]
        hits, overs = sum(e["kind"] in ("hit", "stall") for e in ev), sum(e["kind"] == "over" for e in ev)
        felt = f", bumped {hits}x" if hits else ""
        felt += f", drove over {overs} edge{'s' if overs != 1 else ''}" if overs else ""
        return f"explored for {secs:.0f} s: {turns} turns, about {metres:.1f} m of driving I could measure{felt}"

    def _best_heading(self, avoid=None):
        """Quick look: sweep 90 left and 180 right; the most open direction (deg, + = left of now).
        avoid = "left" / "right" / "front": a side just felt by a bump (the beam may not see what is there)."""
        r, start = self.r, self.r.imu.yaw
        r.tof._scan = []
        try:
            if self._hunt:                                # markers: stop every 45 deg so the camera gets a sharp frame
                for step in (45, 45, -45, -45, -45, -45):
                    r.drive.turn(step, speed=75)
                    self._check()
                    time.sleep(0.6)
                    self._check()
            else:
                r.drive.turn(90, speed=75)
                self._check()
                r.drive.turn(-180, speed=75)
        finally:
            pts, r.tof._scan = r.tof._scan or [], None
        here = wrap(r.imu.yaw - start)
        bins = {}
        for yaw, mm in pts:
            k = int(round(wrap(yaw - start) / 20)) * 20
            bins[k] = min(bins.get(k, FAR_MM), mm)
        if not bins:
            return 180 - here if abs(here) < 90 else -here    # no readings: turn around
        for k in bins:                                    # the felt side counts as blocked
            if (avoid == "left" and 0 <= k <= 80) or (avoid == "right" and -80 <= k <= 0) or (avoid == "front" and abs(k) <= 30):
                bins[k] = min(bins[k], 250)
        # most open, preferring straight-ish over sharp turns when equal
        best = max(bins, key=lambda k: (min(bins[k], 2000), -abs(k)))
        if bins[best] < 400:                              # boxed in: turn around
            best = 180
        return wrap(best - here)

    def status(self):
        st = dict(self.state)
        st.pop("t0", None)
        st["why_not"] = self.why_not() if not st["busy"] else ""
        return st


class _Stop(Exception):
    pass
