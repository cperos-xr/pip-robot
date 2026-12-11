"""The touchscreen in a web browser: a "virtual CYD" for a phone (Pip Mobile) or any computer with a browser.

The page (roboos/web/screen.html + screen.js) does what the CYD firmware does: it draws the face, the top bar, the
menu, toasts and questions, shows the RoboOS desktop the computer sends, plays sound, and sends touches. It speaks
the CYD's own protocol (knowledge/manual/screen.md), so roboos.screen.CydLink and everything behind it work
unchanged: CydLink gets a ScreenPort from here instead of a serial port.

A phone's page also lends the robot the phone's senses: camera (front camera by default), microphone, motion
sensor (sent as the CYD's "imu_raw" messages) and battery.

One WebSocket at /ws carries everything:
  computer -> page, binary frames: the CYD byte stream exactly as a real screen gets it over USB (JSON lines; a
                                   binary header is followed by its payload). The page parses it like the firmware.
  computer -> page, text frames:   phone-only control: {"t":"cam","on":..}, {"t":"still",...}, {"t":"mic","on":..}
  page -> computer, text frames:   one CYD message per frame (hello, hb, touch, dt, answer, ...), JSON
  page -> computer, binary frames: media, first byte = kind: 1 camera frame (JPEG), 2 microphone (PCM s16le mono
                                   at the asked rate), 3 still photo (4-byte little-endian id + JPEG)

The server listens on 127.0.0.1 only by default: on a phone the browser runs on the same device, and only
http://127.0.0.1 / http://localhost count as "secure" for the camera and microphone without a certificate.
Anything on the phone itself can reach this port: give Pip Mobile a phone of its own.
"""
import base64
import hashlib
import json
import queue
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

WEB = Path(__file__).resolve().parent / "web"
FILES = {"/": "screen.html", "/screen.html": "screen.html", "/screen.js": "screen.js",
         "/manifest.webmanifest": "manifest.webmanifest", "/icon.svg": "icon.svg"}
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".webmanifest": "application/manifest+json", ".svg": "image/svg+xml"}
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def qr_rows(text):
    """A QR code for text as rows of "0"/"1" (1 = dark), or [] when OpenCV cannot make one."""
    if not text or len(text) > 300:
        return []
    try:
        import cv2
        m = cv2.QRCodeEncoder.create().encode(text)
    except Exception:
        return []
    return ["".join("1" if v < 128 else "0" for v in row) for row in m]


def build_id():
    """A short id of the page's files: an open tab with an older page is told to reload."""
    h = hashlib.sha1()
    for name in sorted(set(FILES.values())):
        f = WEB / name
        if f.exists():
            h.update(f.read_bytes())
    return h.hexdigest()[:12]
MAX_FRAME = 16 * 1024 * 1024
MEDIA_CAM, MEDIA_MIC, MEDIA_STILL = 1, 2, 3



def _rot(r):
    """Camera turn for the page: "auto" (its motion sensor decides) or 0 / 180."""
    return "auto" if r == "auto" else (180 if int(r or 0) % 360 == 180 else 0)

class WsClosed(Exception):
    pass


class Ws:
    """The server end of one WebSocket (RFC 6455): just what this page needs."""

    def __init__(self, sock):
        self.sock = sock
        self.wlock = threading.Lock()
        self.closed = False

    def _exact(self, n):
        out = bytearray()
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise WsClosed("connection closed")
            out += chunk
        return bytes(out)

    def recv(self):
        """-> (opcode, payload): 1 = text, 2 = binary. Answers pings; raises WsClosed when the page goes away."""
        msg, op0 = bytearray(), None
        while True:
            b1, b2 = self._exact(2)
            fin, op = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._exact(8))[0]
            if n > MAX_FRAME:
                raise WsClosed("frame too big")
            mask = self._exact(4) if b2 & 0x80 else None
            data = self._exact(n)
            if mask:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data)) if n < 64 else _unmask(data, mask)
            if op == 8:
                self.close()
                raise WsClosed("closed by the page")
            if op == 9:
                self.send(data, 10)
                continue
            if op == 10:
                continue
            if op in (1, 2):
                op0, msg = op, bytearray(data)
            elif op == 0:
                msg += data
            if fin and op0:
                return op0, bytes(msg)

    def send(self, data, opcode=2):
        if isinstance(data, str):
            data = data.encode()
        n = len(data)
        if n < 126:
            head = bytes([0x80 | opcode, n])
        elif n < 65536:
            head = bytes([0x80 | opcode, 126]) + struct.pack(">H", n)
        else:
            head = bytes([0x80 | opcode, 127]) + struct.pack(">Q", n)
        with self.wlock:
            if self.closed:
                raise WsClosed("closed")
            try:
                self.sock.sendall(head + data)
            except OSError as e:
                self.closed = True
                raise WsClosed(str(e))

    def close(self):
        if self.closed:
            return
        try:
            with self.wlock:
                self.sock.sendall(b"\x88\x00")
        except OSError:
            pass
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def _unmask(data, mask):
    """XOR a masked payload fast (whole 8-byte words at a time)."""
    n = len(data)
    m8 = int.from_bytes(mask * 2, "little")
    whole = n - n % 8
    words = struct.unpack(f"<{whole // 8}Q", data[:whole])
    out = struct.pack(f"<{len(words)}Q", *(w ^ m8 for w in words))
    return out + bytes(b ^ mask[i & 3] for i, b in enumerate(data[whole:]))


class ScreenPort:
    """What CydLink reads and writes in place of a serial port (read / write / in_waiting / close)."""

    def __init__(self, ws):
        self.ws = ws
        self.buf = bytearray()
        self.cv = threading.Condition()
        self.closed = False
        self.timeout = 0.05

    @property
    def in_waiting(self):
        return len(self.buf)

    def feed(self, data):
        with self.cv:
            self.buf += data
            self.cv.notify_all()

    def read(self, n=1):
        with self.cv:
            if not self.buf and not self.closed:
                self.cv.wait(self.timeout)
            if self.closed and not self.buf:
                raise OSError("the screen page closed")
            out = bytes(self.buf[:n])
            del self.buf[:n]
            return out

    def write(self, data):
        if self.closed:
            raise OSError("the screen page closed")
        try:
            self.ws.send(bytes(data), 2)
        except WsClosed as e:
            self.close()
            raise OSError(str(e))
        return len(data)

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify_all()
        self.ws.close()


class MicStream:
    """Microphone audio from the page: read(n) -> n bytes of PCM s16le mono, b"" when it stopped or went quiet."""

    def __init__(self, screen, rate):
        self.screen, self.rate = screen, rate
        self.q = queue.Queue()
        self.buf = bytearray()
        self.closed = False

    def put(self, data):
        if not self.closed:
            self.q.put(data)

    def read(self, n, timeout=3.0):
        end = time.time() + timeout
        while len(self.buf) < n and not self.closed:
            try:
                self.buf += self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                break
        if len(self.buf) < n:
            return b""
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def close(self):
        if not self.closed:
            self.closed = True
            self.screen._mic_closed(self)


class WebScreen:
    """The web server for the page. CydLink calls wait_port(); robotd's phone parts call camera() / still() / mic()."""

    def __init__(self, log=None, host="127.0.0.1", port=8081):
        self.log = log or (lambda msg, kind="info", **kw: print(msg, flush=True))
        self.host, self.port = host, port
        self.cv = threading.Condition()
        self.ws = None
        self.screen_port = None
        self.peer = ""
        self.connected_at = 0.0
        self.on_frame = None           # f(jpeg bytes) for every camera frame
        self.cam_want = None           # {"w","h","fps","facing"} while the camera should stream
        self.mics = []
        self.mic_rate = 16000
        self.stills = {}               # id -> [threading.Event, jpeg or None]
        self.next_still = 1
        self.frames = 0
        self.server = None

    # ---------------------------------------------------------------- server
    def start(self):
        ws_self = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                if path == "/ws":
                    return ws_self._upgrade(self)
                if path == "/qr":                    # the pairing QR code: the page draws it (the CYD makes its own)
                    rows = qr_rows(parse_qs(self.path.partition("?")[2]).get("t", [""])[0])
                    body = json.dumps({"rows": rows}).encode()
                    self.send_response(200 if rows else 404)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                name = FILES.get(path)
                f = WEB / name if name else None
                if not f or not f.exists():
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = f.read_bytes()
                if name == "screen.js":
                    body = body.replace(b"__BUILD__", build_id().encode())
                self.send_response(200)
                self.send_header("Content-Type", TYPES.get(f.suffix, "application/octet-stream"))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.server = Server((self.host, self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True, name="webscreen").start()
        self.log(f"web screen: open http://{'127.0.0.1' if self.host in ('0.0.0.0', '') else self.host}:{self.port}/ in a browser")
        return self

    def _upgrade(self, h):
        key = h.headers.get("Sec-WebSocket-Key")
        if not key or "websocket" not in h.headers.get("Upgrade", "").lower():
            h.send_response(400)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        h.send_response(101)
        h.send_header("Upgrade", "websocket")
        h.send_header("Connection", "Upgrade")
        h.send_header("Sec-WebSocket-Accept", accept)
        h.end_headers()
        h.wfile.flush()
        h.close_connection = True
        sock = h.connection
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(None)
        ws = Ws(sock)
        port = ScreenPort(ws)
        with self.cv:
            old = self.screen_port
            self.ws, self.screen_port = ws, port
            self.peer, self.connected_at = h.client_address[0], time.time()
            self.cv.notify_all()
        if old:
            self.log("web screen: a new page took over the screen")
            try:
                old.ws.send(json.dumps({"t": "replaced"}), 1)   # so the old tab waits for a tap instead of reconnecting
            except WsClosed:
                pass
            old.close()
        else:
            self.log(f"web screen: page connected from {self.peer}")
        b = h.path.partition("b=")[2][:12]
        if b and b != build_id():                     # an older page: get the new one
            try:
                ws.send(json.dumps({"t": "reload"}), 1)
            except WsClosed:
                pass
        self._resume(ws)
        try:
            while True:
                op, data = ws.recv()
                if op == 1:
                    port.feed(data.rstrip(b"\n") + b"\n")
                elif data:
                    self._media(data[0], data[1:])
        except (WsClosed, OSError):
            pass
        finally:
            port.close()
            with self.cv:
                if self.screen_port is port:
                    self.ws = self.screen_port = None
                    self.log("web screen: page disconnected")
                self.cv.notify_all()

    def _resume(self, ws):
        """A (new) page: start what was running on the old one."""
        try:
            if self.cam_want:
                ws.send(json.dumps({"t": "cam", "on": True, **self.cam_want}), 1)
            if self.mics:
                ws.send(json.dumps({"t": "mic", "on": True, "rate": self.mic_rate}), 1)
        except WsClosed:
            pass

    # ---------------------------------------------------------------- for CydLink
    @property
    def connected(self):
        return self.screen_port is not None and not self.screen_port.closed

    def wait_port(self, timeout=2.0):
        """The page's port once one is connected (else None after timeout)."""
        with self.cv:
            end = time.time() + timeout
            while not self.connected and time.time() < end:
                self.cv.wait(end - time.time())
            return self.screen_port if self.connected else None

    def control(self, obj):
        ws = self.ws
        if not ws:
            return False
        try:
            ws.send(json.dumps(obj, separators=(",", ":")), 1)
            return True
        except WsClosed:
            return False

    # ---------------------------------------------------------------- media from the page
    def _media(self, kind, data):
        if kind == MEDIA_CAM:
            self.frames += 1
            cb = self.on_frame
            if cb:
                try:
                    cb(data)
                except Exception as e:
                    self.log(f"web screen camera frame handler: {e!r}", "warn", persist=False)
        elif kind == MEDIA_MIC:
            for m in list(self.mics):
                m.put(data)
        elif kind == MEDIA_STILL and len(data) > 4:
            sid = struct.unpack("<I", data[:4])[0]
            w = self.stills.get(sid)
            if w:
                w[1] = data[4:]
                w[0].set()

    # ---------------------------------------------------------------- camera
    def camera(self, on, w=320, h=240, fps=8, facing="user", rot=0, mirror=None):
        """Stream camera frames (to on_frame) or stop. facing: "user" = the screen side, "environment" = the back.
        rot 180: the page turns every frame (a phone mounted upside down); "auto": the page turns them when its motion
        sensor says Android's up points at the floor (screen.js camTurn). mirror: None = only the selfie camera.
        Called again with another facing while streaming, the page switches cameras."""
        self.cam_want = {"w": int(w), "h": int(h), "fps": float(fps), "facing": facing, "rot": _rot(rot),
                         "mirror": facing == "user" if mirror is None else bool(mirror)} if on else None
        return self.control({"t": "cam", "on": bool(on), **(self.cam_want or {})})

    def still(self, w=1280, h=720, facing="user", timeout=10.0, rot=0):
        """One photo from the phone's camera as JPEG bytes, or None."""
        sid = self.next_still
        self.next_still += 1
        ev = threading.Event()
        self.stills[sid] = [ev, None]
        try:
            if not self.control({"t": "still", "id": sid, "w": int(w), "h": int(h), "facing": facing, "rot": _rot(rot)}):
                return None
            ev.wait(timeout)
            return self.stills[sid][1]
        finally:
            self.stills.pop(sid, None)

    # ---------------------------------------------------------------- microphone
    def mic(self, rate=16000):
        """Start listening: -> MicStream (close() it when done; the page stops the microphone when nobody listens)."""
        m = MicStream(self, rate)
        self.mic_rate = rate
        self.mics.append(m)
        self.control({"t": "mic", "on": True, "rate": rate})
        return m

    def _mic_closed(self, m):
        if m in self.mics:
            self.mics.remove(m)
        if not self.mics:
            self.control({"t": "mic", "on": False})
