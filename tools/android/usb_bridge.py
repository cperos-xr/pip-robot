#!/usr/bin/env python3
"""USB serial board -> pseudo-terminal, on an Android phone without root (Pip Mobile, docs/ANDROID.md).

Android lets an app reach a USB device only through a file descriptor it hands out after the owner allowed it.
Termux:API does that: `termux-usb -r -e "<this script>" /dev/bus/usb/001/002` asks once, then runs this script with
the descriptor. This script opens the board with libusb, speaks its USB serial protocol and copies bytes both ways
between the board and a pseudo-terminal. The pseudo-terminal gets a Linux-style name, e.g.
    data/dev/serial/by-id/usb-Waveshare_RP2040_Zero_E6614103E7-if00
so robotd finds it like /dev/serial/by-id/... on a Linux board (roboos/device.py serial_glob) and opens it with
pyserial as if it were the real port. robotd/phone.py UsbWatch starts one bridge per board by itself.

Boards: CDC-ACM (RP2040 / Pico, ESP32-S2/S3/C3 native USB, Arduino Leonardo / Micro, STM32...) and CH340 / CH341
(the CYD, most cheap Arduino Nano / Uno clones). Not yet: CP210x, FTDI, PL2303 (tell the owner).
Limits: the baud rate is fixed when the bridge starts (--baud, CH340 only: CDC boards ignore it); DTR / RTS stay on
(boards run, no auto-reset), so esptool's reset tricks do not work through the bridge (flash an ESP32 from a computer).
RP2040 boards CAN be flashed from the phone: opening the port at 1200 baud is passed on (the board reboots into its
bootloader), and a bootloader is handed to tools/android/picoboot.py, which writes data/dev/flash/pending.uf2.

    termux-usb -l                                            list USB devices
    termux-usb -r -e "python usb_bridge.py --root ~/robot" /dev/bus/usb/001/002
    python usb_bridge.py --list-only <fd>                    (with termux-usb -e) print what the device is and exit
"""
import argparse
import ctypes
import ctypes.util
import json
import os
import re
import select
import signal
import sys
import threading
import time
import termios
import tty
from pathlib import Path

# libusb error codes
TIMEOUT, NO_DEVICE, PIPE, OVERFLOW = -7, -4, -9, -8
OPTION_NO_DEVICE_DISCOVERY = 2

CH34X_IDS = {(0x1A86, 0x7523), (0x1A86, 0x5523), (0x1A86, 0x7522), (0x1A86, 0x55D4)}


def load_libusb():
    names = [os.path.join(os.environ.get("PREFIX", "/usr"), "lib", "libusb-1.0.so"), "libusb-1.0.so", "libusb-1.0.so.0",
             ctypes.util.find_library("usb-1.0")]
    for n in names:
        if not n:
            continue
        try:
            lib = ctypes.CDLL(n)
            break
        except OSError:
            continue
    else:
        sys.exit("libusb not found: pkg install libusb")
    vp, c_int, c_ubyte, c_ushort, c_uint = ctypes.c_void_p, ctypes.c_int, ctypes.c_ubyte, ctypes.c_ushort, ctypes.c_uint
    lib.libusb_init.argtypes = [ctypes.POINTER(vp)]
    lib.libusb_wrap_sys_device.argtypes = [vp, ctypes.c_ssize_t, ctypes.POINTER(vp)]
    lib.libusb_control_transfer.argtypes = [vp, c_ubyte, c_ubyte, c_ushort, c_ushort, ctypes.c_char_p, c_ushort, c_uint]
    lib.libusb_bulk_transfer.argtypes = [vp, c_ubyte, ctypes.c_char_p, c_int, ctypes.POINTER(c_int), c_uint]
    lib.libusb_claim_interface.argtypes = [vp, c_int]
    lib.libusb_release_interface.argtypes = [vp, c_int]
    lib.libusb_set_auto_detach_kernel_driver.argtypes = [vp, c_int]
    lib.libusb_get_string_descriptor_ascii.argtypes = [vp, c_ubyte, ctypes.c_char_p, c_int]
    lib.libusb_close.argtypes = [vp]
    lib.libusb_exit.argtypes = [vp]
    lib.libusb_error_name.restype = ctypes.c_char_p
    lib.libusb_error_name.argtypes = [c_int]
    return lib


class UsbDevice:
    def __init__(self, fd):
        self.lib = lib = load_libusb()
        self.ctx = ctypes.c_void_p()
        try:      # Android: no device discovery, only the descriptor we were given (libusb 1.0.23+)
            lib.libusb_set_option(None, OPTION_NO_DEVICE_DISCOVERY)
        except Exception:
            pass
        self.check(lib.libusb_init(ctypes.byref(self.ctx)), "init")
        self.h = ctypes.c_void_p()
        self.check(lib.libusb_wrap_sys_device(self.ctx, fd, ctypes.byref(self.h)), "wrap the file descriptor")
        lib.libusb_set_auto_detach_kernel_driver(self.h, 1)
        dd = self.control_in(0x80, 6, 0x0100, 0, 18)            # GET_DESCRIPTOR device
        self.vid, self.pid = dd[8] | dd[9] << 8, dd[10] | dd[11] << 8
        self.manufacturer, self.product, self.serial = (self.string(dd[i]) for i in (14, 15, 16))
        cfg = self.control_in(0x80, 6, 0x0200, 0, 9)              # GET_DESCRIPTOR configuration (header, then all)
        self.config = self.control_in(0x80, 6, 0x0200, 0, cfg[2] | cfg[3] << 8)

    def check(self, r, what):
        if r < 0:
            raise OSError(f"libusb {what}: {self.lib.libusb_error_name(r).decode()} ({r})")
        return r

    def string(self, idx):
        if not idx:
            return ""
        buf = ctypes.create_string_buffer(256)
        n = self.lib.libusb_get_string_descriptor_ascii(self.h, idx, buf, 256)
        return buf.raw[:n].decode(errors="replace") if n > 0 else ""

    def control_in(self, rtype, req, value, index, length, timeout=1000):
        buf = ctypes.create_string_buffer(length)
        n = self.check(self.lib.libusb_control_transfer(self.h, rtype, req, value, index, buf, length, timeout), f"control in {req:#x}")
        return buf.raw[:n]

    def control_out(self, rtype, req, value, index, data=b"", timeout=1000):
        buf = ctypes.create_string_buffer(bytes(data), len(data)) if data else None
        return self.check(self.lib.libusb_control_transfer(self.h, rtype, req, value, index, buf, len(data), timeout), f"control out {req:#x}")

    def interfaces(self):
        """[(number, class, subclass, [(endpoint address, attributes, max packet)])] from the config descriptor."""
        out, cur, d, i = [], None, self.config, 0
        while i + 2 <= len(d):
            ln, typ = d[i], d[i + 1]
            if ln < 2:
                break
            if typ == 4 and ln >= 9:                 # interface (alternate setting 0 only)
                cur = (d[i + 2], d[i + 5], d[i + 6], [])
                if d[i + 3] == 0:
                    out.append(cur)
            elif typ == 5 and ln >= 7 and cur is not None:      # endpoint
                cur[3].append((d[i + 2], d[i + 3], d[i + 4] | d[i + 5] << 8))
            i += ln
        return out

    def claim(self, n):
        self.check(self.lib.libusb_claim_interface(self.h, n), f"claim interface {n}")

    def bulk(self, ep, data_or_len, timeout):
        """-> (status, bytes or count). Bulk IN when ep has bit 7 set."""
        n = ctypes.c_int(0)
        if ep & 0x80:
            buf = ctypes.create_string_buffer(data_or_len)
            r = self.lib.libusb_bulk_transfer(self.h, ep, buf, data_or_len, ctypes.byref(n), timeout)
            return r, buf.raw[:n.value]
        buf = ctypes.create_string_buffer(bytes(data_or_len), len(data_or_len))
        r = self.lib.libusb_bulk_transfer(self.h, ep, buf, len(data_or_len), ctypes.byref(n), timeout)
        return r, n.value


# ---------------------------------------------------------------------------------------------- serial protocols
def ch34x_divisor(baud):
    """The CH340 / CH341 baud rate register value (the Linux ch341 driver's calculation)."""
    clk = 48000000
    clk_div = lambda ps, fact: 1 << (12 - 3 * ps - fact)   # noqa: E731
    min_rate = lambda ps: clk // (clk_div(ps, 1) * 512)    # noqa: E731
    baud = max(min_rate(0), min(baud, clk // (clk_div(3, 0) * 2)))
    for ps in range(3, -1, -1):
        if baud > min_rate(ps):
            break
    else:
        raise ValueError("baud rate too low")
    fact = 1
    cd = clk_div(ps, fact)
    div = clk // (cd * baud)
    if div < 9 or div > 255:
        div //= 2
        cd *= 2
        fact = 0
    a = 16 * clk // (cd * div) - 16 * baud
    b = 16 * baud - 16 * clk // (cd * (div + 1))
    if (a & 0xFFFFFFFF) >= (b & 0xFFFFFFFF):          # the driver compares unsigned numbers
        div += 1
    if fact == 1 and div % 2 == 0:
        div //= 2
        fact = 0
    return (0x100 - div) << 8 | fact << 2 | ps


def setup_ch34x(dev, baud):
    dev.claim(0)
    ver = dev.control_in(0xC0, 0x5F, 0, 0, 2)                  # chip version
    dev.control_out(0x40, 0xA1, 0, 0)                           # serial init
    dev.control_out(0x40, 0x9A, 0x1312, ch34x_divisor(baud) | 0x80)    # divisor + prescaler (bit 7: no buffering)
    dev.control_out(0x40, 0x9A, 0x2518, 0xC3)                   # line control: 8N1, receiver + transmitter on
    dev.control_out(0x40, 0xA4, ~(0x20 | 0x40) & 0xFF, 0)       # modem control: DTR + RTS on (active low)
    eps = [e for n, *_ , es in dev.interfaces() if n == 0 for e in es]
    ep_in = next(e[0] for e in eps if e[0] & 0x80 and e[1] & 3 == 2)
    ep_out = next(e[0] for e in eps if not e[0] & 0x80 and e[1] & 3 == 2)
    return ep_in, ep_out, f"CH34x v{ver[0]:#x} at {baud} baud"


def setup_cdc(dev, baud):
    ifs = dev.interfaces()
    comm = next((i for i in ifs if i[1] == 2 and i[2] == 2), None)          # CDC ACM control interface
    data = next((i for i in ifs if i[1] == 0x0A), None)                     # CDC data interface
    if data is None:                                                         # vendor class with bulk in + out
        data = next((i for i in ifs if any(e[0] & 0x80 and e[1] & 3 == 2 for e in i[3]) and
                     any(not e[0] & 0x80 and e[1] & 3 == 2 for e in i[3])), None)
    if data is None:
        raise OSError("no serial interface (bulk in + out) on this device")
    if comm:
        try:
            dev.claim(comm[0])
        except OSError:
            pass
    dev.claim(data[0])
    dev.comm_if = comm[0] if comm else None
    if comm:
        line = baud.to_bytes(4, "little") + bytes([0, 0, 8])                # baud, 1 stop bit, no parity, 8 bits
        try:
            dev.control_out(0x21, 0x20, 0, comm[0], line)                    # SET_LINE_CODING
        except OSError:
            pass
        dev.control_out(0x21, 0x22, 0x03, comm[0])                           # SET_CONTROL_LINE_STATE: DTR + RTS
    ep_in = next(e[0] for e in data[3] if e[0] & 0x80 and e[1] & 3 == 2)
    ep_out = next(e[0] for e in data[3] if not e[0] & 0x80 and e[1] & 3 == 2)
    return ep_in, ep_out, f"CDC-ACM (interface {data[0]})"


def link_name(dev):
    """Like udev's /dev/serial/by-id names: usb-<vendor>_<product>_<serial>-if00 (CH340: usb-1a86_USB_Serial-if00-port0)."""
    clean = lambda s: re.sub(r"[^A-Za-z0-9.+-]", "_", s.strip())          # noqa: E731
    if (dev.vid, dev.pid) in CH34X_IDS:
        return f"usb-{dev.vid:04x}_{clean(dev.product or 'USB Serial')}-if00-port0"
    parts = [clean(dev.manufacturer) or f"{dev.vid:04x}", clean(dev.product) or f"{dev.pid:04x}"]
    if dev.serial:
        parts.append(clean(dev.serial))
    return "usb-" + "_".join(parts) + "-if00"


# ---------------------------------------------------------------------------------------------- the bridge
def log(msg):
    """To stderr: termux-usb keeps the callback's stdout until it exits."""
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", file=sys.stderr, flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=os.environ.get("ROBOT_ROOT", str(Path(__file__).resolve().parents[2])),
                    help="the robot's folder (links go in <root>/data/dev/serial/by-id)")
    ap.add_argument("--baud", type=int, default=0, help="CH340 baud rate (default 921600 for a CH340, 115200 otherwise)")
    ap.add_argument("--device", default="", help="the device's path (/dev/bus/usb/...), for robotd's records")
    ap.add_argument("--list-only", action="store_true", help="print the device and exit")
    ap.add_argument("fd", nargs="?", help="the file descriptor (termux-usb -e passes it; or TERMUX_USB_FD)")
    a = ap.parse_args()
    fd = a.fd or os.environ.get("TERMUX_USB_FD")
    if not fd or not fd.isdigit():
        sys.exit("run me through termux-usb -e (no USB file descriptor given)")
    dev = UsbDevice(int(fd))
    ident = f"{dev.vid:04x}:{dev.pid:04x} {dev.manufacturer!r} {dev.product!r} serial={dev.serial!r}"
    if a.list_only:
        print(json.dumps({"vid": f"{dev.vid:04x}", "pid": f"{dev.pid:04x}", "manufacturer": dev.manufacturer,
                          "product": dev.product, "serial": dev.serial, "name": link_name(dev),
                          "interfaces": dev.interfaces()}))
        return
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import picoboot
    if picoboot.is_bootloader(dev):                                         # an RP2040 in BOOTSEL: flash / reboot it
        log(f"{ident}: RP2040 bootloader")
        picoboot.bootloader_job(dev, a.root, log)
        return
    ch34x = (dev.vid, dev.pid) in CH34X_IDS
    baud = a.baud or (921600 if ch34x else 115200)
    ep_in, ep_out, kind = (setup_ch34x if ch34x else setup_cdc)(dev, baud)

    master, slave = os.openpty()
    tty.setraw(slave)                        # no echo, no line editing: bytes pass through unchanged
    pts = os.ttyname(slave)
    root = Path(a.root)
    links = root / "data" / "dev" / "serial" / "by-id"
    state = root / "data" / "dev" / "usb"
    links.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    link = links / link_name(dev)
    tmp = link.with_name(link.name + ".tmp")
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(pts)
    os.replace(tmp, link)
    device = a.device
    info_file = state / f"{link.name}.json"
    info = {"pid": os.getpid(), "device": device, "link": str(link), "pty": pts, "kind": kind, "vid": f"{dev.vid:04x}",
            "pid_usb": f"{dev.pid:04x}", "manufacturer": dev.manufacturer, "product": dev.product, "serial": dev.serial,
            "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    info_file.write_text(json.dumps(info))
    log(f"bridge {ident} [{kind}] <-> {pts} as {link}")

    stop = threading.Event()

    def cleanup(*_):
        stop.set()

    signal.signal(signal.SIGTERM, cleanup)
    signal.signal(signal.SIGHUP, cleanup)

    def usb_to_pty():
        while not stop.is_set():
            r, data = dev.bulk(ep_in, 4096, 200)
            if data:
                view = memoryview(data)
                while view:
                    try:
                        n = os.write(master, view)
                    except BlockingIOError:
                        time.sleep(0.005)
                        continue
                    view = view[n:]
            if r == NO_DEVICE:
                log("the board was unplugged")
                stop.set()
            elif r not in (0, TIMEOUT, OVERFLOW) and r < 0:
                log(f"USB read error {r}")
                time.sleep(0.2)

    def touch_1200():
        """Something opened the port at 1200 baud (robotd's flasher, arduino tools): pass it on, so an RP2040 reboots
        into its bootloader. Its CDC driver resets on line coding 1200 + DTR off."""
        attrs = termios.tcgetattr(slave)
        if getattr(dev, "comm_if", None) is None or attrs[4] != termios.B1200:
            return
        attrs[4] = attrs[5] = termios.B115200                               # once
        termios.tcsetattr(slave, termios.TCSANOW, attrs)
        log("1200-baud touch: rebooting the board into its bootloader")
        try:
            dev.control_out(0x21, 0x20, 0, dev.comm_if, (1200).to_bytes(4, "little") + bytes([0, 0, 8]))
            dev.control_out(0x21, 0x22, 0x00, dev.comm_if)                  # DTR + RTS off
        except OSError as e:
            log(f"1200-baud touch: {e} (the board may already be rebooting)")

    threading.Thread(target=usb_to_pty, daemon=True).start()
    try:
        while not stop.is_set():
            rl, _, _ = select.select([master], [], [], 0.5)
            touch_1200()
            if not rl:
                continue
            try:
                data = os.read(master, 4096)
            except OSError:
                time.sleep(0.05)
                continue
            while data and not stop.is_set():
                r, n = dev.bulk(ep_out, data, 2000)
                if r == NO_DEVICE:
                    stop.set()
                    break
                if r < 0 and r != TIMEOUT:
                    log(f"USB write error {r}")
                    break
                data = data[n:]
    finally:
        try:
            if os.path.islink(link) and os.readlink(link) == pts:
                link.unlink()
        except OSError:
            pass
        info_file.unlink(missing_ok=True)
        log(f"bridge for {link.name} stopped")


if __name__ == "__main__":
    main()
