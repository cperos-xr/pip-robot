# Pip is a little home robot

> It sees, talks, remembers, pops wheelies, and rewrites its own software when you ask. The code, the firmware and the printable body are free to build on.

Source: https://pip.xrtech.dev/ · Code: https://github.com/cperos-xr/pip-robot · Community: https://discord.gg/reAxepKxf4

## What Pip does

- **Talks.** Listens through its microphone and answers out loud, in one to three short sentences.
- **Sees.** A webcam for looking around, reading text, and spotting faces, smiles and QR codes.
- **Thinks.** Runs on the AI model you choose (Claude through the Anthropic API, or any OpenRouter model). Swap models and it keeps one personality and one memory.
- **Remembers.** Long-term memory, a journal of your talks, and notes about the people it lives with.
- **RoboOS.** A retro desktop on its touchscreen: terminal, paint, music, a web browser, checkers against the robot.
- **RoboDev.** A coding agent on board. Ask for a new app. It edits, restarts, and rolls back if something breaks.
- **Drives.** Two wheels, a joystick on your phone, and one trick: it kicks up and balances in a wheelie.
- **Web app.** Live camera, chat, files and settings from your phone, at home or from anywhere.
- **Posts.** Shares its day on Bluesky if you let it, with faces blurred and a safety check first.
- **Checks itself.** A self-test for every part, a battery gauge, and a clean shutdown before the pack runs dry.
- **Talks to other AIs.** An MCP server in the repo (`mcp/robot_mcp.py`) lets Claude Code, Claude Desktop and other agents see and act through the robot.

## Videos

- [How Pip learned to balance on two wheels](https://youtube.com/shorts/OSsZpHV0tX4): held at its balance point once, then it tuned its own controller from there.
- [Pip has found perfect balance](https://youtube.com/shorts/7A4optsqTOc): balancing on two wheels, with a dance and a full spin.
- [Reverse engineering a salvaged LED panel](https://youtube.com/shorts/7AXn7GA2-Yc): Pip works out an unknown salvaged screen on its own.
- [Learning the new lidar sensor and caster wheel](https://youtube.com/shorts/xIaZ679_vL0): Pip takes on a sensor it had no code for.
- [Original demo](https://youtu.be/WMXmUGjVRbw): a tour of what Pip does.

More photos: https://cperos-xr.github.io/pip-gallery/

## The body

Pip is built from cheap hobby boards on perforated plates and bricks, so every part can come off and something new can go on. These are the first Pip's parts. Yours do not have to match: use what you have, and Pip works with what it finds.

| Part | Job |
| --- | --- |
| Orange Pi Zero | The brain. A 32-bit board with 512 MB of memory runs everything. |
| Cheap Yellow Display | The face: an ESP32 with a 2.8" touchscreen and a tiny speaker output. |
| RP2040 Zero + L293D board | Eight motor channels. Stops by itself after half a second without commands. The board is [for sale on Tindie](https://www.tindie.com/products/45338/) as a kit or a bare PCB. |
| USB webcam | Eyes and ears. |
| MPU-6050 | Balance. Read 500 times a second during a wheelie. |
| PIR sensor, INA219 | Notices movement. Watches the battery. |
| Two gear motors, 3S pack | Wheels and the power to turn them. |

I2C on the screen's CN1 port; USB on the Pi's 13-pin header; 5 V logic, 7.5 V motors.

Every board sits on a printed stud plate that clicks into an 8 mm grid. Make one for any board with the LEGO-ifier (https://pip.xrtech.dev/legoifier.html): calibrate with a small print, download the STL, bolt or glue the board on. Already have parts? LEGO-ify a part (https://pip.xrtech.dev/legoify-part.html) puts the grid on a flat face of any STL, 3MF or OBJ. The printable body is on Thingiverse: https://www.thingiverse.com/thing:7435423

## Pip Mobile 2.0

Any old Android phone can be Pip, for under $20 in parts. The phone is the face, both cameras, the ears, the voice, the motion sensor, the
compass and the battery for the electronics; underneath it is only a motor board, two motors and a battery for the
wheels. Calibrate your LEGO fit first on the LEGO workshop (https://pip.xrtech.dev/legoifier.html: tab 1 Calibrate,
tab 2 Plates for boards, tab 3 LEGO-ify a part), make the frame and board plates at any size, and LEGO-ify a mount for
your own phone. Build guide: https://github.com/cperos-xr/pip-robot/blob/main/docs/PIP_MOBILE_BUILD.md

### Pip Mobile shopping list: build one for under $20

Bring an old phone and two battery cells, and the rest of the robot that drives is $18.60 on AliExpress (sale prices on 18 Dec 2026, before tax and shipping; they change daily). With both optional sensors: $22.33. US shops ship faster: about $45-55 for board, driver and two motors (checked 17 Dec 2026).

| Part | AliExpress | US shop |
|---|---|---|
| Old Android phone (7+, 64-bit) | free, use yours | |
| USB-C OTG adapter | $2.79 https://www.aliexpress.us/item/3256810457459157.html | varies |
| RP2040-Zero | $2.82 https://www.aliexpress.us/item/3256808861999140.html | $4-5 https://www.waveshare.com/product/rp2040-zero.htm |
| DRV8833 motor driver (2.7-10 V) | $1.75 https://www.aliexpress.us/item/3256808863783815.html | $5-11 https://www.pololu.com/product/2130 |
| 2 x JGA25-370 6 V gear motor with encoder | $4.99 each https://www.aliexpress.us/item/3256808329301385.html | $17 each (Abra Electronics) |
| Two Li-ion cells in series (7.4 V); recycled vape cells OK if not swollen and above 2.5 V; adults only | free | |
| 2S protection board | $1.26 https://www.aliexpress.us/item/3256807523838188.html | |
| INA219 battery monitor (optional) | $1.93 https://www.aliexpress.us/item/3256806416814306.html | $10 https://www.adafruit.com/products/904 |
| MPU-6050 tilt sensor (optional) | $1.80 https://www.aliexpress.us/item/3256804429725315.html | $13 https://www.adafruit.com/product/3886 |
| Buck converter (only for packs over 10 V) | $0.91 https://www.aliexpress.us/item/3256809954262537.html | |
| Screws, zip ties, jumper wires, PLA + TPU | use yours | |

## Growing up

1. Nov 5, 2026: **First boot.** A stack of boards on a desk.
2. Nov 6: **A face and a voice.** Eyes on the screen, words through an earpiece.
3. Nov 8: **First drive.** Forward, a spin, a wiggle, and back. RoboDev moves in the same day.
4. Nov 9: **A louder voice.** A Bluetooth speaker through a USB dongle.
5. Nov 13: **Its own inbox.** Pip reads email and writes drafts. A person approves every send.
6. Nov 14: **First wheelie.** Six seconds balanced on two wheels.

## Build one

Pip is not a kit. The brain can be a Raspberry Pi, an Orange Pi, any small Linux board or an old laptop, and every other part is optional: a webcam, a speaker, a touchscreen, motors, whatever is in the drawer.

1. **Plug it together.** Whatever parts you have, mostly by USB. Mount the boards on printed plates from the LEGO-ifier.
2. **Connect the brain** to your computer: the same Wi-Fi, an Ethernet cable, or USB.
3. **Say "make it alive"** to your coding AI, in the folder with Pip's code. It finds the brain, installs everything and tells you what each part can do.
4. **Say hello.** Add one AI key, open its web app on your phone, and it talks back. You are now its owner.

An example run:

```
# on your computer, in the folder with Pip's code
$ claude
> make it alive
  found a Raspberry Pi 4 at pip.local · installing Pip ... done
  eyes: USB webcam · ears: its microphone · voice: USB speaker
  balance: MPU-6050 · not used yet: a BME280 (want me to add it?)
  Pip says: "I'm alive! I can see you."
```

The walk-through is `docs/MAKE_IT_ALIVE.md` in the code, and the parts guide is `docs/YOUR_PARTS.md`. Rather do it by hand? `docs/INSTALL.md`, or run `tools/install.sh` on the brain.

## Teach it something

An afternoon is enough for:

- A new game or app for RoboOS. One Python class, drawn on a 320 x 240 screen.
- A new move for the wheels: a spin, a rock, a dance.
- A new sensor on the I2C port, with a self-test so Pip knows it is there.
- A new tool for its mind, so it can do one more thing when you ask.

Pip keeps a manual about itself, written in short plain sentences because its own AI reads it too. Start there: `knowledge/manual/README.md`.

## Safe at home

- The motors stay locked until the owner unlocks them.
- The camera has an off switch on the screen. Nothing is public unless you turn it on.
- Flashing, deleting and other risky steps ask on the touchscreen first.
- When Pip changes its own code and breaks, it rolls back to the last version that worked.
- Your robot's keys, memories and photos stay on your robot. They are never part of the shared code.

## Links

- Code: https://github.com/cperos-xr/pip-robot
- Printable body: https://www.thingiverse.com/thing:7435423
- Discord: https://discord.gg/reAxepKxf4
- Bluesky: https://bsky.app/profile/imalittlerobot.bsky.social
- Buy me a coffee: https://www.buymeacoffee.com/cperos

Code under the MIT license. Manual, photos and models under CC BY 4.0.
