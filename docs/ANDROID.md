# Pip Mobile: an old Android phone as Pip's brain

An old phone in a drawer is a better robot brain than most small boards: a fast 64-bit processor, gigabytes of
memory, a big touchscreen, cameras, a microphone, a speaker, a motion sensor, Wi-Fi and a battery, all in one.
Pip Mobile runs Pip's software (robotd and RoboOS) on such a phone, with no root and no custom firmware.

- The phone's **screen is the face** (the same animated face as the CYD screen), and the touchscreen RoboOS runs on.
- The phone's **front camera** is the eyes, its **microphone** the ears, its **speaker** the voice.
- The phone's **motion sensor** is the IMU, and its **battery** shows in the top bar.
- The **motor board** plugs into the phone's USB port.
- **Claude Code** runs on the phone too, next to RoboDev (the robot's own coding agent), so Pip can be changed from
  the phone itself.

## What you need

| Part | Notes |
|---|---|
| An Android phone | Android 7 or newer, 64-bit (almost every phone from 2017 on). 3 GB of memory or more is comfortable. Tested on a moto g power (2021), Android 11. |
| Three free apps from [F-Droid](https://f-droid.org) | **Termux**, **Termux:API**, **Termux:Boot**. Get all three from F-Droid: Android refuses to mix F-Droid and GitHub builds of them. |
| A USB-C (or micro-USB) OTG adapter | Only for a motor board or another USB board. |
| A "charge while OTG" Y-cable or hub | So the phone charges while the motor board is plugged in. Without one, the phone runs on its own battery. |
| The motor board | The RP2040 motor board from [WIRING.md](WIRING.md), or any board that talks over USB serial. |
| AI | Claude: your Claude subscription, through Claude Code on the phone (no API key). OpenRouter key (optional): cheap and free models, and Pip's ears (speech is heard by a cloud model on a phone). |

## Install

1. Install Termux, Termux:API and Termux:Boot from F-Droid. Open Termux once, and Termux:Boot once.
2. In Termux:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/cperos-xr/pip-robot/main/tools/android/install.sh | bash
   ```
   It installs the packages (Python, OpenCV, espeak, Node.js...), the code in `~/robot`, Claude Code, and starts Pip.
   It is safe to run again. `bash ~/robot/tools/android/install.sh --check` only reports.
3. Sign in to Claude: run `claude`, type `/login`. Pip's brain then runs on your Claude plan: Sonnet by default, Opus
   when you pick it (Settings > AI brain).
   For the cheap and free models and for TALK, add an OpenRouter key: in the web app (AI brain > key), or a line
   `OPENROUTER_API_KEY=...` in `~/robot/data/secrets.env`, then `sv restart robotd`.
4. Android settings, once:
   - Settings > Apps > Termux > Battery > **Unrestricted**. Otherwise Android stops Pip when the screen is off.
   - Settings > Display > Screen timeout: the longest. Or, while it is on a charger, Developer options > **Stay awake**.

## The face

Pip opens its face in the phone's browser the first time it starts after the phone boots: `http://127.0.0.1:8081/`.

- **Tap the face once**: browsers only allow sound after a tap. The same tap turns full screen on and keeps the
  screen awake.
- Chrome menu > **Add to Home screen**: the face then opens full screen from its own icon, like an app.
- The camera and microphone ask for permission the first time Pip needs them, and run only while it uses them.
  If you said no, allow them again in Chrome > the lock icon > Permissions.
- TALK is push-to-talk, MENU has RoboOS, Games, Camera, Settings, Files, the web app and more. They sit either side
  of the face in landscape and above it in portrait (a phone holder covers the bottom edge, whichever way up the
  phone stands), with what Pip says shown in full under the face.
- MENU > **Rotate**: auto (turns with the phone), landscape or portrait, for however the phone is mounted. In full
  screen Android holds that orientation; otherwise the face turns its drawing to match.
- **Which way is up** is decided by the phone's motion sensor, not by Android (which rotates the page only sometimes):
  when Android's "up" points at the floor, the face turns itself 180 degrees and so does every camera frame and photo.
  It waits until gravity has said the same for a second (bumps and wheelies do not turn it) and keeps what it has while
  the phone lies flat. Rotate also has "fixed" and "flip" steps, and Settings > Screen > Up by gravity / Rotate 180 and
  Settings > Camera > Turn the picture (`phone.camera_rotate`: auto, 0 or 180) can fix it by hand.
  `GET /api/phone` shows what the page decided (`caps.up`: Android's angle, the flip, gravity).
- RoboOS is drawn at the CYD's 320 x 240 and shown at a whole number of screen pixels per pixel, so it is sharp but
  blocky by design. The space it leaves has a **game pad** (D-pad, A, B, Select, Start): Game Boy buttons in the Game
  Boy, Enter / Esc / Tab elsewhere.
- When Pip has a newer face page, an open tab reloads by itself.

The web app works as on any Pip: `http://<the phone's address>:8080` from a computer at home. The face shows the
address when Pip starts.

## The motor board

Plug it into the phone (OTG adapter). Android asks **"Allow Termux:API to access ..."**: tap OK. Pip finds the board
within a few seconds, like on a Linux board. Android asks again each time the board is plugged in. It does not ask when
Pip restarts: the bridge keeps the board open.

How it works: Android lets apps reach USB devices only through a permission it grants per device. `termux-usb` holds
that permission and hands the device to `tools/android/usb_bridge.py`. The bridge speaks the board's USB serial
protocol (CDC-ACM: RP2040, ESP32-S2/S3/C3, Leonardo; CH340/CH341: the CYD, most Nano/Uno clones) and turns it into a
serial port named like Linux does (`~/robot/data/dev/serial/by-id/usb-...`). robotd opens that port as on a Linux board.
Not supported yet: CP210x, FTDI and PL2303 adapters.

**Firmware**: the phone flashes the RP2040 itself (`tools/android/picoboot.py`, or the web app's firmware flash):
it touches the board at 1200 baud into its bootloader, saves a backup to `data/firmware_backups/`, writes and checks
the new firmware. Android asks twice (the bootloader is a new USB device), and its prompt times out after about a
minute, so stay with the phone. A computer (or the browser flasher) works too.

Building the robot around the phone: [PIP_MOBILE_BUILD.md](PIP_MOBILE_BUILD.md).

## What works

| | On a phone |
|---|---|
| Face, menu, RoboOS desktop, games, Game Boy | yes, in the browser, landscape or portrait (the face is drawn at the phone's full resolution; RoboOS stays 320 x 240, scaled up sharp, with a game pad beside or below it) |
| Voice out | yes, the phone's speaker, full quality |
| Voice in (TALK) | yes, the phone's microphone; speech is heard by the cloud model (needs `OPENROUTER_API_KEY`; no offline Vosk on Android) |
| Camera, photos, face tracking, vision | yes, the front camera (Settings: `phone.camera` = `environment` for the back one) |
| IMU (tilt, bumps, driving, explore) | yes, the phone's motion sensor while the face page is open (~50 Hz) |
| Compass | yes, the phone's magnetometer (`imu.snapshot()["hdg"]`, degrees clockwise from north, of the robot's front once the mount is set up, else the phone's top edge). Reported only; the gyro still steers |
| Battery | the phone's own battery: level, charging, a spoken warning when low. With an INA219 on the motor board (GP12 SDA, GP9 SCL, motor board firmware 0.9.3+) the top bar shows the motor pack instead (level, current, time left, black box; the phone keeps its own low warning), and the pack never shuts the phone down |
| Motor board, wheelies | through the USB bridge (wheelies balance on the motor board's own IMU, an MPU-6050 on GPIO26/27; the phone's sensor is too slow for that, and Wheelie says so) |
| A CYD screen instead of the browser | yes: plug it in and set `phone.web_screen` to `false` in data/config.json |
| RoboDev, web app, MCP, Bluesky, email | yes, the same as on any Pip |
| Claude Code | yes: `claude` in Termux (first time: `/login`). It is also Pip's brain: "Sonnet / Opus (Claude plan)" |
| Wi-Fi and Bluetooth settings | no: Android owns them (use the phone's own settings) |
| Reboot / power off from Pip | no: hold the phone's power button |
| I2C sensors (PCF8574, INA219, ToF on the Pi bus) | no I2C on a phone, but the motor board has its own: the INA219 battery monitor on GP12/GP9 (read with its `BATT` command) and the MPU-6050 on GP10/GP11. A ToF on a CYD's CN1 port still works with a CYD |

## Everyday commands (in Termux, or `ssh -p 8022 <the phone's address>`)

```bash
sv status robotd              # is it running?
sv restart robotd             # restart (systemctl restart robotd works too: a shim)
bash ~/robot/tools/android/service.sh log      # the log
bash ~/robot/tools/android/claude.sh update    # update Claude Code
```

For SSH from a computer: `sshd` in Termux (port 8022), and your public key in `~/.ssh/authorized_keys`. Over a USB
cable: `adb forward tcp:8022 tcp:8022`, then `ssh -p 8022 localhost`.

## How it fits together

```
 phone browser (the face)              Termux
 ┌──────────────────────┐   WebSocket  ┌─────────────────────────────────────────────┐
 │ roboos/web/screen.js │◄────────────►│ roboos/webscreen.py  (a "virtual CYD")       │
 │ face, menu, RoboOS,  │  CYD protocol│        │                                     │
 │ sound, touch,        │  + camera,   │ robotd (unchanged: CydLink, Camera, Voice,   │
 │ camera, mic, motion, │  mic frames  │   Imu, Battery read the phone through        │
 │ battery              │              │   robotd/phone.py)                           │
 └──────────────────────┘              │        │ pyserial on a pseudo-terminal       │
                                       │ tools/android/usb_bridge.py ◄── termux-usb ──┼── USB: motor board
                                       └─────────────────────────────────────────────┘
```

- `roboos/device.py`: what kind of computer this is (`ANDROID`), and where serial ports are.
- `roboos/webscreen.py` + `roboos/web/`: the face in a browser. It also works on a computer: `python -m roboos --web`.
- `robotd/phone.py`: the phone's camera, microphone and battery for robotd, and the USB watcher.
- `tools/android/`: installer, service (runit + Termux:Boot), USB bridge, Claude Code, and small shims (`systemctl`,
  `reboot`) so the rest of the code needs no phone-only branches.

## Troubleshooting

| Problem | Fix |
|---|---|
| The face says "waiting for the robot..." | robotd is not running: `sv status robotd`, `bash ~/robot/tools/android/service.sh log` |
| No sound | Tap the face once (browsers need a tap), and check the media volume |
| The face page did not open | Open `http://127.0.0.1:8081/` in Chrome yourself (it opens by itself once per phone boot) |
| "Open in another tab" | The face is open in two tabs: close one, or tap to use this one |
| Pip stops when the screen is off | Termux battery setting: Unrestricted (Install step 4) |
| The motor board is not found | Allow Termux:API when Android asks; `termux-usb -l` lists boards; `cat ~/robot/data/dev/usb_bridge.log` |
| `claude` says "not logged in" | Run `claude` and type `/login` |
