#!/usr/bin/env python3
"""Flash an RP2040 from an Android phone, without picotool or a computer (Pip Mobile, docs/ANDROID.md).

How: robotd (or this script, see below) puts the firmware in data/dev/flash/pending.uf2 and opens the board's serial
port at 1200 baud. tools/android/usb_bridge.py passes that on, and the RP2040 reboots into its USB bootloader
(BOOTSEL). Android asks once more to allow Termux:API (a new USB device). The bridge it starts sees the bootloader
and calls bootloader_job() here, which speaks PICOBOOT (the bootloader's USB protocol, what picotool uses):
  1. saves what is on the flash now to data/firmware_backups/rp2040_<time>.uf2,
  2. erases and writes the new firmware, reads it back to check it,
  3. reboots the board into it, and writes data/dev/flash/result.json.
A board found in its bootloader with nothing pending is just rebooted (so it is never left sitting there).

    python tools/android/picoboot.py firmware.uf2        flash the motor board (robotd must not hold its port)
"""
import json
import os
import shutil
import struct
import sys
import time
from pathlib import Path

MAGIC = 0x431FD10B
EXCLUSIVE, REBOOT, ERASE, READ, WRITE, EXIT_XIP = 0x01, 0x02, 0x03, 0x84, 0x05, 0x06
FLASH, SECTOR, PAGE = 0x10000000, 4096, 256
FLASH_MAX = 2 * 1024 * 1024
SRAM_END = 0x20042000
UF2_MAGIC0, UF2_MAGIC1, UF2_END = 0x0A324655, 0x9E5D5157, 0x0AB16F30
RP2040_FAMILY = 0xE48BFF56


def is_bootloader(dev):
    """The RP2040 boot ROM: a mass-storage interface and a vendor (PICOBOOT) one, no serial port. (Some boards keep
    their running USB id, 2e8a:0003, in the bootloader, so the id alone does not tell.)"""
    classes = {i[1] for i in dev.interfaces()}
    return dev.vid == 0x2E8A and 0x08 in classes and 0xFF in classes and 0x02 not in classes and 0x0A not in classes


# ---------------------------------------------------------------------------------------------- UF2 files
def uf2_pages(data):
    """{flash address: 256 bytes} from a UF2 file (RP2040 blocks for the main flash only)."""
    pages = {}
    for off in range(0, len(data) - 511, 512):
        m0, m1, flags, addr, size, _n, _total, family = struct.unpack_from("<8I", data, off)
        if m0 != UF2_MAGIC0 or m1 != UF2_MAGIC1 or struct.unpack_from("<I", data, off + 508)[0] != UF2_END:
            raise ValueError(f"not a UF2 file (block at byte {off})")
        if flags & 1:                                # "not main flash"
            continue
        if flags & 0x2000 and family != RP2040_FAMILY:
            raise ValueError(f"UF2 is for another chip (family {family:#x}), not an RP2040")
        if size != PAGE or addr % PAGE or not FLASH <= addr < FLASH + FLASH_MAX:
            raise ValueError(f"UF2 block outside the RP2040 flash: {addr:#x} ({size} bytes)")
        pages[addr] = data[off + 32: off + 32 + PAGE]
    if not pages:
        raise ValueError("the UF2 file has nothing for the RP2040 flash")
    return pages


def make_uf2(pages):
    addrs = sorted(pages)
    out = bytearray()
    for n, a in enumerate(addrs):
        out += struct.pack("<8I", UF2_MAGIC0, UF2_MAGIC1, 0x2000, a, PAGE, n, len(addrs), RP2040_FAMILY)
        out += pages[a] + bytes(476 - PAGE) + struct.pack("<I", UF2_END)
    return bytes(out)


# ---------------------------------------------------------------------------------------------- PICOBOOT
class Picoboot:
    def __init__(self, dev):
        self.dev = dev
        vendor = next((i for i in dev.interfaces() if i[1] == 0xFF), None)
        if vendor is None:
            raise OSError("no PICOBOOT interface")
        self.ifn = vendor[0]
        self.ep_in = next(e[0] for e in vendor[3] if e[0] & 0x80 and e[1] & 3 == 2)
        self.ep_out = next(e[0] for e in vendor[3] if not e[0] & 0x80 and e[1] & 3 == 2)
        dev.claim(self.ifn)
        dev.control_out(0x41, 0x41, 0, self.ifn)                 # PICOBOOT_IF_RESET
        self.token = 1

    def _out(self, data, timeout=5000):
        if not data:                                         # a zero-length packet (the status phase)
            r, _ = self.dev.bulk(self.ep_out, b"", timeout)
            if r < 0:
                raise OSError(f"PICOBOOT write failed ({r})")
            return
        view = memoryview(bytes(data))
        while view:
            r, n = self.dev.bulk(self.ep_out, view.tobytes(), timeout)
            if r < 0:
                raise OSError(f"PICOBOOT write failed ({r})")
            view = view[n:]

    def cmd(self, cid, args=b"", length=0, data=None, timeout=10000):
        self.token += 1
        self._out(struct.pack("<IIBBHI", MAGIC, self.token, cid, len(args), 0, length) + args.ljust(16, b"\0"))
        got = b""
        if length:
            if cid & 0x80:
                while len(got) < length:
                    r, chunk = self.dev.bulk(self.ep_in, length - len(got), timeout)
                    if r < 0:
                        raise OSError(f"PICOBOOT read failed ({r})")
                    got += chunk
            else:
                self._out(data, timeout)
        if cid & 0x80:                                       # status: a zero-length packet the other way
            self._out(b"", timeout)
        else:
            r, _ = self.dev.bulk(self.ep_in, 1, timeout)
            if r < 0:
                raise OSError(f"PICOBOOT command {cid:#x} failed ({r})")
        return got

    def exclusive(self):
        self.cmd(EXCLUSIVE, bytes([1]))                          # the USB drive goes read-only while we work

    def exit_xip(self):
        self.cmd(EXIT_XIP)

    def erase(self, addr, size):
        self.cmd(ERASE, struct.pack("<II", addr, size), timeout=30000)

    def write(self, addr, data):
        self.cmd(WRITE, struct.pack("<II", addr, len(data)), len(data), data)

    def read(self, addr, size):
        return self.cmd(READ, struct.pack("<II", addr, size), size)

    def reboot(self, delay_ms=500):
        self.cmd(REBOOT, struct.pack("<III", 0, SRAM_END, delay_ms))


def runs(addrs, limit):
    """Consecutive page addresses grouped into runs of at most `limit` bytes."""
    out, start, n = [], None, 0
    for a in sorted(addrs):
        if start is not None and a == start + n and n + PAGE <= limit:
            n += PAGE
        else:
            if start is not None:
                out.append((start, n))
            start, n = a, PAGE
    if start is not None:
        out.append((start, n))
    return out


def backup_flash(pb, log):
    pages = {}
    for a in range(FLASH, FLASH + FLASH_MAX, SECTOR):
        blk = pb.read(a, SECTOR)
        for i in range(0, SECTOR, PAGE):
            p = blk[i:i + PAGE]
            if p.count(0xFF) != PAGE:
                pages[a + i] = p
    log(f"backup: {len(pages) * PAGE // 1024} KB in use on the flash")
    return pages


def flash(pb, pages, log):
    sectors = sorted({a & ~(SECTOR - 1) for a in pages})
    pb.exit_xip()
    for s in sectors:
        pb.erase(s, SECTOR)
    for a, n in runs(pages, SECTOR):
        pb.write(a, b"".join(pages[a + i] for i in range(0, n, PAGE)))
    bad = 0
    for a, n in runs(pages, SECTOR):
        back = pb.read(a, n)
        bad += sum(back[i:i + PAGE] != pages[a + i] for i in range(0, n, PAGE))
    log(f"wrote {len(pages) * PAGE // 1024} KB in {len(sectors)} sectors, check: {'ok' if not bad else f'{bad} pages differ'}")
    return bad == 0


def bootloader_job(dev, root, log):
    """Called by usb_bridge.py for an RP2040 in its bootloader."""
    root = Path(root)
    fdir = root / "data" / "dev" / "flash"
    fdir.mkdir(parents=True, exist_ok=True)
    pending, result = fdir / "pending.uf2", fdir / "result.json"
    import fcntl
    lock = open(fdir / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)        # one flasher at a time
    except OSError:
        log("RP2040 bootloader: another flasher is already at work")
        return
    pb = Picoboot(dev)
    res = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": False}
    try:
        if not pending.exists():
            log("RP2040 bootloader with nothing to flash: rebooting it")
            pb.reboot()
            return
        new = uf2_pages(pending.read_bytes())
        res["firmware"] = (fdir / "pending.name").read_text().strip() if (fdir / "pending.name").exists() else pending.name
        log(f"RP2040 bootloader: flashing {res['firmware']} ({len(new) * PAGE // 1024} KB)")
        pb.exclusive()
        pb.exit_xip()
        old = backup_flash(pb, log)
        bdir = root / "data" / "firmware_backups"
        bdir.mkdir(parents=True, exist_ok=True)
        backup = bdir / time.strftime("rp2040_%Y%m%d_%H%M%S.uf2")
        backup.write_bytes(make_uf2(old))
        res["backup"] = str(backup)
        res["ok"] = flash(pb, new, log)
        res["msg"] = "flashed and checked" if res["ok"] else "written, but the read-back check failed"
        pending.replace(fdir / time.strftime("done_%Y%m%d_%H%M%S.uf2"))
        pb.reboot()
        log("RP2040 rebooting into the new firmware")
    except Exception as e:
        res["msg"] = f"{type(e).__name__}: {e}"
        log(f"RP2040 flash failed: {res['msg']}")
        try:
            pb.reboot()                                          # never leave it in the bootloader with the motors dead
        except Exception:
            pass
    finally:
        if pending.exists() or "firmware" in res:
            result.write_text(json.dumps(res))


# ---------------------------------------------------------------------------------------------- starting a flash
def start(root, uf2, port, name=""):
    """Queue uf2 and reboot the board on `port` into its bootloader (1200-baud touch through the bridge)."""
    sys.path.insert(0, str(Path(root)))
    from roboos import device
    fdir = Path(root) / "data" / "dev" / "flash"
    fdir.mkdir(parents=True, exist_ok=True)
    uf2_pages(Path(uf2).read_bytes())                            # refuse a bad file before touching the board
    (fdir / "result.json").unlink(missing_ok=True)
    shutil.copyfile(uf2, fdir / "pending.uf2")
    (fdir / "pending.name").write_text(name or Path(uf2).name)
    s = device.open_serial(port, 1200)
    time.sleep(0.3)
    s.close()


def wait(root, timeout=180):
    """The result of the flash, or None after timeout seconds."""
    f = Path(root) / "data" / "dev" / "flash" / "result.json"
    end = time.time() + timeout
    while time.time() < end:
        if f.exists():
            try:
                return json.loads(f.read_text())
            except ValueError:
                pass
        time.sleep(1)
    return None


def main():
    import glob
    root = os.environ.get("ROBOT_ROOT", str(Path(__file__).resolve().parents[2]))
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    uf2 = sys.argv[1]
    links = Path(root) / "data" / "dev" / "serial" / "by-id"
    ports = glob.glob(str(links / "usb-*RP2040*")) + glob.glob(str(links / "usb-Raspberry_Pi_Pico*"))
    if not ports:
        sys.exit("no RP2040 board found (is it plugged in and allowed?)")
    print(f"rebooting {Path(ports[0]).name} into its bootloader; tap OK when Android asks about the RP2 Boot device")
    start(root, uf2, ports[0])
    r = wait(root)
    print(json.dumps(r, indent=1) if r else "no result after 3 minutes (was the Android question answered?)")
    sys.exit(0 if r and r.get("ok") else 1)


if __name__ == "__main__":
    main()
