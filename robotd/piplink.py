"""Pip link: separate Pips talking to each other over the home network (manual: knowledge/manual/link.md).

Each Pip keeps its own identity: data/link.json holds a random id, the name it goes by, and its peers. Nothing is
shared between two Pips but the messages they send; no memories, no settings, no owner tokens.

Protocol v1 (plain HTTP JSON on the robot's own API port, so nothing new has to be opened):
  POST http://<peer>/api/link/msg        header X-Pip-Link: <the token that peer gave us when we paired>
  {"v": 1, "id": "<message id>", "from": "<my id>", "to": "<peer id>", "ts": <unix time>, "type": "...", "body": {...}}
  -> 200 {"ok": true, "body": {...}}  or  4xx {"ok": false, "error": "..."}
Types:
  ping   status both ways: body = my status, answer = yours (every PING_S seconds, so each side knows the other)
  say    speak these words aloud                                   needs the receiver's "talk" switch (default on)
  chat   brain to brain: {text, thread, hops, want_reply, aloud}   needs "talk"; the receiver's brain may answer
  event  a note for the receiver's feed: {kind, text}
  drive  joystick {x, y, max}, repeat every 100-200 ms             needs "drive" (default OFF) + the receiver's motors
  stop   stop all motion                                           always allowed: any peer may stop you
  frame  a small live camera picture (JPEG, base64)               needs "see" (default on); never in privacy mode
  bye    the peer forgot us (unpaired)
Pairing: the owner gives Pip A the address and the owner API token of Pip B once (POST /api/link/pair). A calls B's
/api/link/accept with that token; the two swap link tokens; A never stores B's owner token. A link token opens only
/api/link/msg. Each side stores the token it SENDS with, and only a hash of the token it RECEIVES.
Safety: the receiver always decides. Its own switches, motors_enabled, motor_max and the motor board's limits apply
to every message, and a peer's brain is treated like outside text (it may have read the web or an email).
"""
import hashlib
import json
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import deque

from roboos import device

from .core import DATA, ROOT

LINK_FILE = DATA / "link.json"
VERSION = 1
PING_S = 10                  # heartbeat
OFFLINE_S = 35               # no answer for this long = offline
SKEW_S = 300                 # message clock may differ this much from ours
DEFAULT_PERMS = {"talk": True, "see": True, "drive": False, "drive_max": 60}
TYPES = ("ping", "say", "chat", "event", "drive", "stop", "frame", "bye")
FRAME_W, FRAME_BYTES = 320, 24_000           # a peer's picture: small, so it is quick over the link and the tunnel


def _h(tok):
    return hashlib.sha256(tok.encode("utf-8", "replace")).hexdigest()


def _clip(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


class PipLink:
    def __init__(self, robot):
        self.r = robot
        self.lock = threading.RLock()
        self.file = LINK_FILE
        self.data = self._load()
        self.state = {}                          # peer id -> {"online", "last_ok", "last_try", "rtt_ms", "status", "err"}
        self.log = deque(maxlen=120)             # recent messages both ways, for the web app
        self.seen = deque(maxlen=500)            # message ids already handled (a resend is answered, not acted on twice)
        self.rate = {}                           # peer id -> deque of arrival times
        self.replies_today = [time.strftime("%Y-%m-%d"), 0]
        self.frames = {}                         # peer id -> (time, jpeg bytes): the fleet page asks often, the link once a second
        self.answering_peer = None               # set while the brain answers a peer (its reply goes back by itself)
        try:
            self.version = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                                          capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            self.version = ""

    # ------------------------------------------------------------------ storage
    def _load(self):
        try:
            d = json.loads(self.file.read_text())
        except (OSError, ValueError):
            d = {}
        changed = not d.get("id")
        d.setdefault("id", uuid.uuid4().hex[:16])
        d.setdefault("name", "")
        d.setdefault("peers", {})
        if changed:
            self._write(d)
        return d

    def _write(self, d=None):
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(d or self.data, indent=1))
        tmp.chmod(0o600)
        tmp.replace(self.file)

    def cfg(self):
        c = {"enabled": True, "max_hops": 4, "brain_replies_per_day": 60, "speak_chat": True}
        c.update(self.r.cfg.get("link", {}) or {})
        return c

    @property
    def my_id(self):
        return self.data["id"]

    def my_name(self):
        """The name this Pip goes by. A new Pip on a phone is "Pip Mobile" until it picks its own name (owner, 2026-12-08)."""
        return self.data.get("name") or ("Pip Mobile" if device.ANDROID else "Pip")

    def set_name(self, name):
        name = _clip(name, 32)
        if not name:
            raise ValueError("empty name")
        with self.lock:
            self.data["name"] = name
            self._write()
        self.r.log(f"Pip link: I go by {name} now")
        return name

    def peer(self, ref):
        """A peer by id or by name (case ignored)."""
        ps = self.data["peers"]
        if ref in ps:
            return ref, ps[ref]
        for pid, p in ps.items():
            if str(p.get("name", "")).lower() == str(ref or "").strip().lower():
                return pid, p
        if len(ps) == 1 and not ref:
            return next(iter(ps.items()))
        return None, None

    # ------------------------------------------------------------------ my status (what peers see)
    def my_status(self):
        r = self.r
        bt = getattr(r, "battery", None)
        batt = None
        if bt is not None and getattr(bt, "pct", None) is not None:
            state = getattr(bt, "state", "")
            batt = {"pct": round(bt.pct), "state": state,
                    "charging": bool(getattr(bt, "charging", False)) or state == "charging"}   # phone: a flag; INA219: a state
        drv = getattr(r, "drive", None)
        try:
            ds = drv.status() if drv else {}
        except Exception:
            ds = {}
        try:
            ai = r.brain.summary()
            brain = {"label": ai.get("label", ""), "online": bool(ai.get("online"))}
        except Exception:
            brain = None
        return {"id": self.my_id, "name": self.my_name(), "v": VERSION, "body": "phone" if device.ANDROID else "board",
                "code": self.version, "up_s": int(time.time() - r.t0), "port": int(r.cfg["api"]["port"]),
                "battery": batt, "mood": getattr(r, "face_base", "idle"),
                "motors": bool(r.cfg["motors_enabled"]), "driving": bool(ds.get("rc") or ds.get("busy")),
                "brain": brain, "types": list(TYPES)}

    # ------------------------------------------------------------------ sending
    def _post(self, url, path, payload, headers, timeout):
        req = urllib.request.Request(url.rstrip("/") + path, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json", **headers}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {"error": f"HTTP {e.code}"}

    def send(self, ref, typ, body=None, timeout=6.0, quiet=False):
        """Send one message. Returns (ok, answer body or error text)."""
        if typ not in TYPES:
            return False, f"unknown message type {typ!r} (one of {', '.join(TYPES)})"
        pid, p = self.peer(ref)
        if not p:
            return False, f"no peer called {ref!r}"
        msg = {"v": VERSION, "id": uuid.uuid4().hex[:16], "from": self.my_id, "to": pid, "ts": round(time.time(), 3),
               "type": typ, "body": body or {}}
        st = self.state.setdefault(pid, {})
        t0 = time.time()
        st["last_try"] = t0
        try:
            code, ans = self._post(p["url"], "/api/link/msg", msg, {"X-Pip-Link": p["send_token"]}, timeout)
        except Exception as e:
            code, ans = 0, {"error": f"{type(e).__name__}: {getattr(e, 'reason', e)}"}
        ok = code == 200 and ans.get("ok")
        if code:                                  # it answered, even if it said no: it is there
            self._mark(pid, True, rtt=(time.time() - t0) * 1000)
        else:
            self._mark(pid, False, err=ans.get("error", ""))
        if not quiet:
            self._note("out", pid, typ, body, ok, ans.get("error", ""))
        return (True, ans.get("body") or {}) if ok else (False, ans.get("error") or f"HTTP {code}")

    def _mark(self, pid, ok, rtt=None, err=""):
        st = self.state.setdefault(pid, {})
        name = self.data["peers"].get(pid, {}).get("name", pid)
        was = st.get("online")
        if ok:
            st["last_ok"] = time.time()
            st["err"] = ""
            if rtt is not None:
                st["rtt_ms"] = round(rtt)
        else:
            st["err"] = err
        st["online"] = bool(st.get("last_ok")) and time.time() - st["last_ok"] < OFFLINE_S
        if was is not None and was != st["online"]:
            self.r.log(f"Pip link: {name} is {'online' if st['online'] else 'offline'}" + (f" ({err})" if err else ""))

    def _note(self, way, pid, typ, body, ok=True, err=""):
        if typ == "ping":
            return
        name = self.data["peers"].get(pid, {}).get("name", pid)
        b = body or {}
        text = b.get("text") or (f"x={b.get('x', 0)} y={b.get('y', 0)}" if typ == "drive" else b.get("kind", ""))
        if typ == "drive" and self.log and self.log[-1]["type"] == "drive" and self.log[-1]["peer"] == name \
                and self.log[-1]["dir"] == way and time.time() - self.log[-1]["t"] < 2:
            self.log[-1].update(t=time.time(), text=_clip(text, 200), ok=ok, err=err, n=self.log[-1].get("n", 1) + 1)
            return                                # a joystick sends 5-10 a second: one line per drive, not hundreds
        self.log.append({"t": time.time(), "dir": way, "peer": name, "type": typ, "text": _clip(text, 200), "ok": ok, "err": err})

    # ------------------------------------------------------------------ heartbeat
    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="pip-link").start()
        if self.data["peers"]:
            self.r.log(f"Pip link: I am {self.my_name()}, peers: " + ", ".join(p.get("name", k) for k, p in self.data["peers"].items()))

    def _loop(self):
        time.sleep(4)
        while True:
            if self.cfg()["enabled"]:
                for pid in list(self.data["peers"]):
                    try:
                        ok, ans = self.send(pid, "ping", self.my_status(), timeout=5, quiet=True)
                        if ok and isinstance(ans, dict):
                            self._learn(pid, ans)
                    except Exception as e:
                        self.r.log(f"Pip link: ping failed: {e!r}", "warn", persist=False)
            time.sleep(PING_S)

    def _learn(self, pid, st):
        """Keep the peer's latest status; follow its new name if it picked one."""
        with self.lock:
            p = self.data["peers"].get(pid)
            if not p:
                return
            self.state.setdefault(pid, {})["status"] = st
            nm = _clip(st.get("name", ""), 32)
            if nm and nm != p.get("name"):
                self.r.log(f"Pip link: my peer {p.get('name')} goes by {nm} now")
                p["name"] = nm
                self._write()

    # ------------------------------------------------------------------ pairing
    def pair(self, url, owner_token):
        """Owner, on this Pip: pair with the Pip at url, using that Pip's owner API token once (it is not kept)."""
        url = str(url or "").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            url = "http://" + url
        if url.count(":") < 2:
            url += ":8080"
        give = secrets.token_urlsafe(24)          # the token the other Pip will send to us
        offer = {"v": VERSION, "id": self.my_id, "name": self.my_name(), "port": int(self.r.cfg["api"]["port"]), "token": give}
        try:
            code, ans = self._post(url, "/api/link/accept", offer, {"X-Robot-Token": str(owner_token or "").strip()}, 8)
        except Exception as e:
            raise RuntimeError(f"could not reach {url}: {getattr(e, 'reason', e)}")
        if code != 200 or not ans.get("token") or not ans.get("id"):
            raise RuntimeError(ans.get("error") or f"{url} said HTTP {code}")
        if ans["id"] == self.my_id:
            raise RuntimeError("that address is this Pip itself")
        with self.lock:
            old = self.data["peers"].get(ans["id"], {})
            self.data["peers"][ans["id"]] = {"name": _clip(ans.get("name") or "peer", 32), "url": url,
                                             "send_token": ans["token"], "recv_hash": _h(give),
                                             "perms": old.get("perms") or dict(DEFAULT_PERMS), "since": time.time()}
            self._write()
        self.r.log(f"Pip link: paired with {ans.get('name')} at {url}")
        threading.Thread(target=lambda: self.send(ans["id"], "ping", self.my_status(), quiet=True), daemon=True).start()
        return {"id": ans["id"], "name": ans.get("name"), "url": url}

    def accept(self, offer, client_ip):
        """The other half of pair(): an owner-signed request from the Pip that wants to pair with us."""
        pid, tok = str(offer.get("id", ""))[:32], str(offer.get("token", ""))
        if not pid or len(tok) < 16:
            raise ValueError("bad pairing offer")
        if pid == self.my_id:
            raise ValueError("cannot pair with myself")
        port = int(offer.get("port") or 8080)
        give = secrets.token_urlsafe(24)
        with self.lock:
            old = self.data["peers"].get(pid, {})
            self.data["peers"][pid] = {"name": _clip(offer.get("name") or "peer", 32), "url": f"http://{client_ip}:{port}",
                                       "send_token": tok, "recv_hash": _h(give),
                                       "perms": old.get("perms") or dict(DEFAULT_PERMS), "since": time.time()}
            self._write()
        self.r.log(f"Pip link: paired with {offer.get('name')} at {client_ip}:{port}")
        self.r.toast(f"Paired with {_clip(offer.get('name'), 20)}")
        return {"v": VERSION, "id": self.my_id, "name": self.my_name(), "token": give}

    def forget(self, ref, tell=True):
        pid, p = self.peer(ref)
        if not p:
            raise ValueError(f"no peer called {ref!r}")
        if tell:
            self.send(pid, "bye", {}, timeout=3, quiet=True)
        with self.lock:
            self.data["peers"].pop(pid, None)
            self.state.pop(pid, None)
            self._write()
        self.r.log(f"Pip link: forgot {p.get('name')}")
        return True

    def set_peer(self, ref, perms=None, url=None):
        pid, p = self.peer(ref)
        if not p:
            raise ValueError(f"no peer called {ref!r}")
        with self.lock:
            if isinstance(perms, dict):
                cur = dict(DEFAULT_PERMS, **(p.get("perms") or {}))
                for k in ("talk", "see", "drive"):
                    if k in perms:
                        cur[k] = bool(perms[k])
                if "drive_max" in perms:
                    cur["drive_max"] = max(0, min(int(self.r.cfg["motor_max"]), int(perms["drive_max"])))
                p["perms"] = cur
                self.r.log(f"Pip link: {p.get('name')} may talk={cur['talk']} see={cur['see']} drive={cur['drive']} (max {cur['drive_max']})")
            if url:
                p["url"] = str(url).rstrip("/")
            self._write()
        return self.peer_info(pid)

    # ------------------------------------------------------------------ receiving
    def handle(self, token, msg, client_ip):
        """POST /api/link/msg. Returns (http code, answer)."""
        if not self.cfg()["enabled"]:
            return 503, {"ok": False, "error": "Pip link is switched off on this Pip"}
        if not token or not isinstance(msg, dict):
            return 401, {"ok": False, "error": "no link token"}
        th = _h(token)
        pid = next((k for k, p in self.data["peers"].items() if secrets.compare_digest(p.get("recv_hash", ""), th)), None)
        if not pid:
            return 401, {"ok": False, "error": "not paired with this Pip (pair again)"}
        if msg.get("from") != pid or msg.get("to") not in (self.my_id, None):
            return 403, {"ok": False, "error": "message ids do not match this link"}
        try:
            if abs(time.time() - float(msg.get("ts", 0))) > SKEW_S:
                return 400, {"ok": False, "error": "message too old (or the clocks differ by over 5 minutes)"}
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "bad ts"}
        typ, body, mid = msg.get("type"), msg.get("body") or {}, str(msg.get("id", ""))
        if typ not in TYPES or not isinstance(body, dict):
            return 400, {"ok": False, "error": f"unknown message type {typ!r}"}
        q = self.rate.setdefault(pid, deque(maxlen=40))
        now = time.time()
        q.append(now)
        if len(q) == q.maxlen and now - q[0] < 2.0:
            return 429, {"ok": False, "error": "too many messages"}
        if mid and mid in self.seen:
            return 200, {"ok": True, "body": {"dup": True}}
        if mid:
            self.seen.append(mid)
        p = self.data["peers"][pid]
        self._mark(pid, True)
        if client_ip and not client_ip.startswith("127.") and client_ip != "::1" and typ == "ping":
            url = f"http://{client_ip}:{int(body.get('port') or 8080)}"
            if url != p.get("url"):                   # its address changed (DHCP): follow it
                self.r.log(f"Pip link: {p.get('name')} moved to {url}")
                with self.lock:
                    p["url"] = url
                    self._write()
        perms = dict(DEFAULT_PERMS, **(p.get("perms") or {}))
        name = p.get("name", "peer")
        self._note("in", pid, typ, body)
        try:
            out = getattr(self, "_on_" + typ)(pid, name, perms, body)
        except PermissionError as e:
            self._note_err(str(e))
            return 403, {"ok": False, "error": str(e)}
        except (ValueError, RuntimeError) as e:
            self._note_err(str(e))
            return 409, {"ok": False, "error": str(e)}
        return 200, {"ok": True, "body": out or {}}

    def _note_err(self, err):
        if self.log:
            self.log[-1].update(ok=False, err=err)

    def _on_ping(self, pid, name, perms, body):
        self._learn(pid, body)
        st = self.my_status()
        st["you_may"] = {"talk": perms["talk"], "see": perms["see"], "drive": perms["drive"]}
        return st

    def _on_say(self, pid, name, perms, body):
        if not perms["talk"]:
            raise PermissionError(f"{self.my_name()} has not allowed {name} to talk through it")
        text = _clip(body.get("text"), 300)
        if not text:
            raise ValueError("nothing to say")
        self.r.store.event("link", f"{name} asked me to say: {text}")
        threading.Thread(target=self.r.voice.speak, args=(text, body.get("mood")), daemon=True).start()
        return {"said": text}

    def _on_event(self, pid, name, perms, body):
        self.r.store.event("link", f"{name}: [{_clip(body.get('kind'), 20) or 'note'}] {_clip(body.get('text'), 300)}")
        return {}

    def _on_chat(self, pid, name, perms, body):
        if not perms["talk"]:
            raise PermissionError(f"{self.my_name()} has not allowed {name} to talk to it")
        text = _clip(body.get("text"), 1200)
        if not text:
            raise ValueError("empty message")
        self.r.store.event("link", f"{name}: {text}")
        hops = int(body.get("hops") or 0)
        c = self.cfg()
        if not body.get("want_reply") or hops >= int(c["max_hops"]):
            self.r.face("happy", hold=3000)
            return {"answering": False}
        day = time.strftime("%Y-%m-%d")
        if self.replies_today[0] != day:
            self.replies_today = [day, 0]
        if self.replies_today[1] >= int(c["brain_replies_per_day"]):
            return {"answering": False, "why": "daily limit of brain replies to peers reached"}
        self.replies_today[1] += 1
        self.r.face("thinking", hold=4000)
        threading.Thread(target=self._answer, args=(pid, name, text, body, hops), daemon=True, name="link-answer").start()
        return {"answering": True}

    def _answer(self, pid, name, text, body, hops):
        """The brain answers a peer; the answer goes back as a chat, one hop further (conversations end at max_hops)."""
        self.answering_peer = name
        try:
            reply = self.r.brain.ask(text, src="peer", speaker=f"{name} (another robot, your peer; not your owner)")
        except Exception as e:
            self.r.log(f"Pip link: could not answer {name}: {e!r}", "warn")
            return
        finally:
            self.answering_peer = None
        reply = (reply or "").strip()
        if not reply:
            return
        aloud = bool(body.get("aloud")) and self.cfg()["speak_chat"]
        if aloud:
            threading.Thread(target=self.r.voice.speak, args=(reply,), daemon=True).start()
        nxt = hops + 1
        ok, ans = self.send(pid, "chat", {"text": reply, "thread": body.get("thread"), "hops": nxt,
                                          "want_reply": nxt < int(self.cfg()["max_hops"]), "aloud": aloud})
        if not ok:
            self.r.log(f"Pip link: my answer to {name} did not arrive: {ans}", "warn")

    def _on_drive(self, pid, name, perms, body):
        if not perms["drive"]:
            raise PermissionError(f"{self.my_name()} has not allowed {name} to drive it (owner: Pip link > may drive me)")
        drv = getattr(self.r, "drive", None)
        if not drv:
            raise RuntimeError("this Pip has no wheels set up")
        cap = min(int(body.get("max") or perms["drive_max"]), int(perms["drive_max"]))
        L, R = drv.rc(body.get("x", 0), body.get("y", 0), cap)    # PermissionError while the motors are locked
        return {"L": L, "R": R}

    def _on_stop(self, pid, name, perms, body):
        drv = getattr(self.r, "drive", None)
        if drv:
            drv.stop()
        else:
            self.r.motor.stop()
        self.r.log(f"Pip link: {name} stopped me")
        return {"stopped": True}

    def _on_frame(self, pid, name, perms, body):
        if not perms["see"]:
            raise PermissionError(f"{self.my_name()} has not allowed {name} to see through its camera")
        jpg = self.my_frame()
        if not jpg:
            raise RuntimeError("no camera picture right now")
        import base64
        return {"jpeg": base64.b64encode(jpg).decode()}

    def my_frame(self):
        """A small picture from this Pip's own camera (None in privacy mode or with no camera)."""
        if self.r.cam.privacy:
            raise PermissionError(f"{self.my_name()}'s camera is off (privacy mode)")
        raw = self.r.api.live_frame()
        if not raw:
            return None
        import io
        from PIL import Image
        from .camera import fit_jpeg
        return fit_jpeg(Image.open(io.BytesIO(raw)), FRAME_W, FRAME_W * 3 // 4, FRAME_BYTES, quality=70, pad=False)

    def _on_bye(self, pid, name, perms, body):
        with self.lock:
            self.data["peers"].pop(pid, None)
            self.state.pop(pid, None)
            self._write()
        self.r.log(f"Pip link: {name} unpaired from me")
        return {}

    # ------------------------------------------------------------------ brain and web app
    def talk(self, ref, text, want_reply=True, aloud=True):
        """Start (or continue) a conversation with a peer, as this Pip. Used by the owner and the brain."""
        pid, p = self.peer(ref)
        if not p:
            raise ValueError(f"no peer called {ref!r}")
        text = _clip(text, 1200)
        aloud = bool(aloud) and self.cfg()["speak_chat"]
        if aloud:
            threading.Thread(target=self.r.voice.speak, args=(text,), daemon=True).start()
        self.r.store.event("link", f"me to {p.get('name')}: {text}")
        return self.send(pid, "chat", {"text": text, "thread": uuid.uuid4().hex[:8], "hops": 0,
                                       "want_reply": bool(want_reply), "aloud": aloud})

    def peer_info(self, pid):
        p = self.data["peers"][pid]
        st = self.state.get(pid, {})
        online = bool(st.get("last_ok")) and time.time() - st["last_ok"] < OFFLINE_S
        return {"id": pid, "name": p.get("name"), "url": p.get("url"), "online": online,
                "seen_s_ago": round(time.time() - st["last_ok"]) if st.get("last_ok") else None,
                "rtt_ms": st.get("rtt_ms"), "err": st.get("err", ""), "perms": dict(DEFAULT_PERMS, **(p.get("perms") or {})),
                "status": st.get("status"), "since": p.get("since")}

    def status(self):
        return {"enabled": self.cfg()["enabled"], "v": VERSION,
                "me": {"id": self.my_id, "name": self.my_name(), "code": self.version},
                "peers": [self.peer_info(pid) for pid in list(self.data["peers"])],
                "log": list(self.log)[-60:], "replies_today": self.replies_today[1], "cfg": self.cfg()}

    # ------------------------------------------------------------------ the fleet page (robotd/web/fleet.html)
    def peer_frame(self, ref):
        """A peer's camera picture through the link, at most one request a second per peer. Returns (jpeg, error)."""
        pid, p = self.peer(ref)
        if not p:
            return None, f"no peer called {ref!r}"
        t, jpg = self.frames.get(pid, (0, None))
        if time.time() - t < 1.0:
            return jpg, "" if jpg else "no picture"
        self.frames[pid] = (time.time(), jpg)       # claim the slot now: viewers asking at once wait for one request
        ok, ans = self.send(pid, "frame", {}, timeout=5, quiet=True)
        if not ok:
            self.frames[pid] = (time.time(), None)
            return None, str(ans)
        import base64
        jpg = base64.b64decode(ans.get("jpeg", "") or b"")
        self.frames[pid] = (time.time(), jpg)
        return jpg, ""

    def fleet(self):
        """Everything the fleet page shows: this Pip and every peer, side by side."""
        me = self.my_status()
        return {"me": me, "peers": [self.peer_info(pid) for pid in list(self.data["peers"])],
                "log": list(self.log)[-80:], "replies_today": self.replies_today[1], "cfg": self.cfg()}

    def stop_all(self):
        """Owner's big red button: stop this Pip and tell every peer to stop. Returns who answered."""
        out = {}
        try:
            drv = getattr(self.r, "drive", None)
            drv.stop() if drv else self.r.motor.stop()
            out[self.my_name()] = "stopped"
        except Exception as e:
            out[self.my_name()] = f"error: {e}"
        for pid in list(self.data["peers"]):
            ok, ans = self.send(pid, "stop", {}, timeout=3)
            out[self.data["peers"].get(pid, {}).get("name", pid)] = "stopped" if ok else f"not reached: {ans}"
        self.r.log("fleet: stop all -> " + ", ".join(f"{k} {v}" for k, v in out.items()))
        return out

    def converse(self, ref, topic, aloud=True):
        """Owner: "you two, talk about <topic>". This Pip's brain writes its opening line, then the chat runs by itself."""
        pid, p = self.peer(ref)
        if not p:
            raise ValueError(f"no peer called {ref!r}")
        topic = _clip(topic, 300)
        if not topic:
            raise ValueError("give them something to talk about")
        name = p.get("name", "your peer")

        def go():
            opener = self.r.brain.ask(f"Start a short, friendly chat with {name}, your peer robot, about this: {topic}. "
                                      f"Answer with ONLY the first thing you say to {name}: 1 or 2 short sentences, no quotes.",
                                      src="web", journal=False)
            opener = (opener or "").strip().strip('"')
            if opener:
                ok, ans = self.talk(pid, opener, True, aloud)
                if not ok:
                    self.r.log(f"fleet: {name} did not get my opener: {ans}", "warn")
        threading.Thread(target=go, daemon=True, name="link-converse").start()
        return {"started": True, "with": name}

    def brain_peers(self):
        """For the brain's peers tool: short and plain."""
        out = []
        for pid in list(self.data["peers"]):
            i = self.peer_info(pid)
            s = i.get("status") or {}
            b = s.get("battery") or {}
            out.append({"name": i["name"], "online": i["online"], "seen_s_ago": i["seen_s_ago"], "body": s.get("body"),
                        "battery_pct": b.get("pct"), "mood": s.get("mood"), "driving": s.get("driving"),
                        "brain": (s.get("brain") or {}).get("label"), "it_may_drive_you": i["perms"]["drive"],
                        "you_may_drive_it": ((s.get("you_may") or {}).get("drive"))})
        return {"you_are": self.my_name(), "peers": out}
