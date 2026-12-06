"""ArUco markers on the walls: the robot's indoor "GPS" for the room map (owner, 2026-11-19).

Printed with tools/aruco_sheet.py (DICT_4X4_50, 150 mm black square), taped flat on the walls about 30-50 cm up so the
low, fixed webcam sees them. While the watcher runs it reads the live camera stream (shared with the screen/web viewers)
and looks for markers in every sharp frame (frames taken while spinning fast are skipped: smeared, and the heading at
that moment is uncertain).

For each marker seen it estimates, from the four corners and the known square size:
  d       distance from the camera to the marker (m, along the floor)
  bearing where it is: deg, + = left of straight ahead
  normal  which way the paper faces (its wall's direction): deg in the robot's frame, + = left; 180 = squarely at us
and stores every sighting with the robot's IMU heading at that moment. A marker counts as "found" after it was seen in
`confirm` frames (one stray pattern in a rug is not a marker). Sightings are saved to data/markers/<time>.json when the
watcher stops: the raw material for the room map (marker positions relative to each other, then the robot's position
from any marker it sees).

The distance needs the camera's field of view (hfov_deg, a guess for the onn 5 MP webcam until measured: put the robot
a measured distance from a marker and compare). Bus: "marker" {id, d, bearing, normal, yaw, t} on the first find.
"""
import json
import math
import threading
import time

import cv2
import numpy as np

from .core import DATA

FOLDER = DATA / "markers"
DEFAULTS = {
    "size_m": 0.15,       # black square side as printed (measure it: printers scale)
    "hfov_deg": 58.0,     # webcam horizontal field of view at 640x480 (guess; calibrate)
    "confirm": 2,         # frames before a marker counts as found
    "max_spin_dps": 45,   # skip frames while turning faster than this
    "max_hz": 5,          # detection rate cap (CPU: ~50-150 ms per 640x480 frame on this board)
    "max_id": 11,         # only the numbers printed (0..max_id): anything higher is a pattern in a rug or a poster
}


class Markers:
    def __init__(self, robot):
        self.r = robot
        c = robot.cfg.data.setdefault("markers", {})
        for k, v in DEFAULTS.items():
            c.setdefault(k, v)
        self.det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50),
                                           cv2.aruco.DetectorParameters())
        self.lock = threading.Lock()
        self.running = False
        self._stop = threading.Event()
        self.seen = {}           # id -> {n, first, last, d, bearing, normal, yaw}  (d etc. from the closest sighting)
        self.sightings = []      # every sighting this run
        self.t0 = 0.0
        self.frames = self.used = 0
        self.ms = 0.0            # last detection time
        self.saved = None

    def cfg(self):
        return self.r.cfg["markers"]

    # ------------------------------------------------------------------ run
    def start(self, owner="markers"):
        with self.lock:
            if self.running:
                return "already watching for markers"
            self.running, self.t0 = True, time.time()
            self.seen, self.sightings, self.frames, self.used = {}, [], 0, 0
            self._stop.clear()
        threading.Thread(target=self._loop, daemon=True, name="markers").start()
        return "watching for markers" + (" (but the camera is off: privacy mode)" if self.r.cam.privacy else "")

    def stop(self):
        if not self.running:
            return "not watching"
        self._stop.set()
        return "stopping"

    def found(self):
        return sorted(i for i, s in self.seen.items() if s["n"] >= int(self.cfg()["confirm"]))

    def last_new(self):
        """When the most recent marker was found (0 = none yet)."""
        f = self.found()
        return max((self.seen[i]["found_t"] for i in f), default=0.0)

    def _loop(self):
        cam = self.r.cam
        cam.start_live("markers")
        last_t, next_t = time.time(), 0.0
        try:
            while not self._stop.is_set():
                frame, ft = cam.next_frame(last_t, timeout=1.0)
                if not frame:
                    continue
                last_t = ft
                self.frames += 1
                now = time.time()
                if now < next_t:
                    continue
                if abs(self.r.imu.gyro[2]) > float(self.cfg()["max_spin_dps"]):
                    continue
                next_t = now + 1.0 / float(self.cfg()["max_hz"])
                yaw = self.r.imu.yaw
                try:
                    self._look(frame, ft, yaw)
                except Exception as e:             # a bad frame must not end the watcher
                    self.r.log(f"markers: {e!r}", "warn")
                    time.sleep(0.5)
        finally:
            cam.stop_live("markers")
            self.saved = self._save()
            self.running = False

    def _look(self, jpg, ft, yaw):
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return
        t = time.time()
        corners, ids, _ = self.det.detectMarkers(img)
        self.ms, self.used = (time.time() - t) * 1000, self.used + 1
        if ids is None:
            return
        h, w = img.shape
        c = self.cfg()
        f = (w / 2) / math.tan(math.radians(float(c["hfov_deg"]) / 2))
        K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1]], dtype=np.float64)
        s = float(c["size_m"]) / 2
        obj = np.array([[-s, s, 0], [s, s, 0], [s, -s, 0], [-s, -s, 0]], dtype=np.float64)
        for cc, mid in zip(corners, ids.ravel()):
            mid = int(mid)
            if mid > int(c["max_id"]):
                continue
            pts = cc.reshape(4, 2).astype(np.float64)
            px = float(np.mean([np.linalg.norm(pts[k] - pts[(k + 1) % 4]) for k in range(4)]))
            ok, rvec, tvec = cv2.solvePnP(obj, pts, K, None, flags=cv2.SOLVEPNP_IPPE_SQUARE)
            if not ok:
                continue
            x, _, z = tvec.ravel()
            d = math.hypot(x, z)
            bearing = -math.degrees(math.atan2(x, z))
            R, _ = cv2.Rodrigues(rvec)
            n = R[:, 2]                                   # marker normal (out of the paper, toward the camera)
            normal = math.degrees(math.atan2(-n[0], n[2]))  # its direction, robot frame: 180 = straight back at us
            sg = {"id": mid, "t": round(ft - self.t0, 2), "d": round(d, 3), "bearing": round(bearing, 1),
                  "normal": round(normal, 1), "yaw": round(yaw, 1), "px": round(px, 1),
                  "cx": round(float(pts[:, 0].mean()) / w, 3), "cy": round(float(pts[:, 1].mean()) / h, 3)}
            self.sightings.append(sg)
            old = self.seen.get(mid)
            if not old:
                old = self.seen[mid] = {"n": 0, "first": sg["t"]}
            old["n"] += 1
            old["last"] = sg["t"]
            if "d" not in old or d < old["d"]:
                old.update(d=sg["d"], bearing=sg["bearing"], normal=sg["normal"], yaw=sg["yaw"])
            if old["n"] == int(c["confirm"]):
                old["found_t"] = time.time()
                msg = (f"found marker #{mid}, about {d:.1f} m away, "
                       f"{abs(bearing):.0f} deg {'left' if bearing > 0 else 'right'}")
                self.r.log(f"markers: {msg} ({len(self.found())} found so far)")
                self.r.bus.emit("marker", dict(sg, msg=msg))

    def _save(self):
        if not self.sightings:
            return None
        FOLDER.mkdir(parents=True, exist_ok=True)
        path = FOLDER / time.strftime("%Y%m%d_%H%M%S.json", time.localtime(self.t0))
        doc = {"t0": self.t0, "cfg": dict(self.cfg()), "found": self.found(), "seen": self.seen,
               "sightings": self.sightings}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc))
        tmp.replace(path)
        return path.name

    # ------------------------------------------------------------------ api
    def status(self):
        return {"running": self.running, "found": self.found(),
                "seen": {str(k): v for k, v in sorted(self.seen.items())},
                "frames": self.frames, "checked": self.used, "detect_ms": round(self.ms),
                "sightings": len(self.sightings), "saved": self.saved, "cfg": dict(self.cfg()),
                "files": sorted(p.name for p in FOLDER.glob("*.json"))[-10:] if FOLDER.exists() else []}

    def set_cfg(self, data):
        c = self.cfg()
        for k, v in data.items():
            if k in DEFAULTS:
                c[k] = type(DEFAULTS[k])(v)
        self.r.cfg.save()
        return dict(c)
