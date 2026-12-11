# Pip Mobile 2.0: build guide

![Pip Mobile 2.0: an old phone on two big wheels](img/pip-mobile/01-pip-mobile-front.jpg)

Pip Mobile is Pip with an old Android phone for a brain. The phone is the face, the eyes (front and back cameras),
the ears, the voice, the motion sensor, the compass, the Wi-Fi and the battery for the electronics, all in one. The
robot underneath is only a motor board, two motors and a battery for the wheels. So it is simple, light and quick to
build, and it runs the same software as every other Pip (robotd, RoboOS, the web app, the AI brain).

**There is no wrong way to build one.** This guide shows how mine goes together, but every size and every part is
yours to change: smaller, bigger, narrower, longer, TT motors instead of gear motors, a different phone, boards wired
to other pins. The one thing that matters is the first step: **calibrate your LEGO fit**, because every other part is
built on it.

![The first Pip and Pip Mobile side by side](img/pip-mobile/02-pip-and-pip-mobile.jpg)

## What the phone gives you for free

- **A face** on a big touchscreen, and **RoboOS** with a game pad (D-pad, A, B, Select, Start).
- **Two cameras.** In **Reverse** driving mode the live view switches to the selfie camera.
- **A motion sensor and a compass**: the face turns itself the right way up by gravity, and **Smart steer** holds a
  straight line on carpet with the gyro.
- **Its own battery and 5 V USB power.** The phone powers the motor board's logic over the OTG cable, so the wheel
  battery only drives the motors. The motor driver sleeps when Pip is not moving (its sleep pin), so a charge lasts a
  long time.
- **A microphone, a speaker, Wi-Fi and Bluetooth.**
- **The AI brain**: your Claude plan through Claude Code on the phone, or cheap and free models through OpenRouter.
- **Pip link**: two Pips on the same home Wi-Fi pair, talk to each other and show up together on the `/fleet` page
  (see `knowledge/manual/link.md`). Each one keeps its own name and memories.

## Step 0: calibrate first (do not skip this)

Every size on Pip comes from your frame's holes, so all of your holes must be **exactly the same size** and every
stud must fit them. Printers differ, so measure yours once with the **LEGO workshop**:
[pip.xrtech.dev/legoifier.html](https://pip.xrtech.dev/legoifier.html) (works offline too:
[`site/legoifier.html`](../site/legoifier.html)).

1. **Tab 1, Calibrate.** Print the **hole strip** and the **stud strip** (five snap-off tabs each, the dots count the
   size). Press each one in and tap the dots of the one that fits: a firm push, holds upside down, comes out by hand.
   - **Fitting real LEGO and other people's LEGO parts?** Calibrate the studs against a real LEGO brick, then print the
     **2 × 2 test plate** and make sure it snaps on well before you print anything big.
   - **Parts that have to print with their LEGO face standing up** (a beam on its side)? Switch
     **Which way will the LEGO surface print?** to **Standing** and print that strip too. Holes printed sideways come
     out oval; without a standing size you end up sanding, clipping or heat-gunning those parts to make them fit.
2. **Tab 2, Plates for boards.** Make your frame: a **hole plate** at any size. Mine is 12 × 22 studs (96 × 176 mm).
3. The page remembers your sizes and uses them on every tab. My printer: 5.10 mm studs, 5.15 mm holes.

Full details: [MOUNTING_BOARDS.md](MOUNTING_BOARDS.md).

## Step 1: make a plate for every board

![Measure the board's holes with calipers](img/pip-mobile/06-measure-the-board.jpg)

Every board sits on a small printed **stud plate** that clicks into the frame.

1. **Measure the board.** With calipers: its size, and the distance between its mounting-hole centres.
2. **Tab 2:** pick a stud plate a little bigger than the board, then type the hole spacing and press
   **＋ 4 holes at this spacing** (or **＋ 2 holes** for a board with only two holes: fill in just X, just Y, or both
   for corner to corner). The holes stay exactly that far apart, wherever they sit on the plate.
3. **Screw the board on**, or for a board with no holes (my RP2040 and DRV8833 boards), **glue it** to a plain stud
   plate (hot glue or CA).

![Mounting the INA219: board and plate, screws through with nuts on top, screw heads sunk between the studs](img/pip-mobile/05-mount-the-ina219.jpg)

My INA219 battery monitor (25.4 mm wide) sits on a 4 × 3 stud plate (31.8 × 23.8 mm) with its four holes. The board
goes on the flat side; the screws go in from the stud side, where their heads sit in recesses between the studs, so
the plate still clicks flat into the frame. Two screws, corner to corner, hold it fine.

## Step 2: LEGO-ify anything

**Tab 3, LEGO-ify a part**: load any STL, 3MF or OBJ (a phone mount from Thingiverse, a bracket you already have),
click a flat face and it gets Pip's LEGO grid, studs or holes, in your calibrated sizes. It picks your standing sizes
by itself for a face that prints sideways.

**Your phone needs its own holder.** My cradle and snuggie fit a moto g power: the idea is that Pip runs on whatever old
Android phone you have. Find a phone mount or stand for your phone, LEGO-ify its base, and it clicks onto Pip.

## The parts I used

| Part | Notes |
|---|---|
| An old Android phone | Android 7+, 64-bit. Mine: a moto g power. See [ANDROID.md](ANDROID.md). |
| USB OTG adapter or cable | The motor board plugs into the phone. A "charge while OTG" adapter lets the phone charge at the same time. |
| RP2040 board | The motor board's brain. Firmware: [`firmware/rp2040_drv8833`](../firmware/rp2040_drv8833). |
| DRV8833 dual motor driver | Up to about 10 V for the motors. |
| 2 × JGA25-370 gear motors with hall encoders | Mine are 6 V, 170 RPM. Lots of torque: see "Driving" below. The usual yellow TT motors work too. |
| Motor battery | Mine is a 9 V pack, zip-tied to the back for now. The power system is still being worked on (more amps wanted). |
| INA219 (optional) | Measures the motor battery: level, current and time left in the top bar. |
| MPU-6050 (optional) | A fast tilt sensor on the motor board, for balancing. The phone's own sensor is too slow for that. |
| Small screws and nuts, zip ties, jumper wires | Whatever is in the drawer: the LEGO-ifier sizes holes and head recesses for M2 to M4. |
| PLA + TPU | TPU for the tires. |

## Print

The STL files and three ready-made print plates are in [`hardware/pip-mobile`](../hardware/pip-mobile) (and on
[Thingiverse](https://www.thingiverse.com/thing:7449571)). The plates fit a 220 × 220 mm bed, and every part on them is already turned the way it prints best:
**studs facing up** (round studs that fit; studs printed facing up come out as perfect circles) and long thin parts
lying flat. Turn on **normal supports** for plate 1: the motor mounts, the phone cradle and the snuggie stand on
supports so their studs and plates stay flat.

![The three print plates](../hardware/pip-mobile/plates/pip_mobile_print_plates.png)

| File | How many | Notes |
|---|---|---|
| `pip_mobile_frame_12x22.stl` | 1 | Hole plate, 12 × 22 studs. Make yours any size on tab 2. |
| `pip_mobile_motor_mount_jga25.stl` | 2 | Cradles one JGA25-370 each. Print it upside down from the STL (turned 180°) so the studs face up, with normal supports under the arch. |
| `pip_mobile_front_beam_2x14.stl` | 1 | Bolts across both motor mounts and locks them together. |
| `pip_mobile_wheel.stl` | 2 | 145 mm, PLA. |
| `pip_mobile_tire_tpu.stl` | 2 | **TPU, scaled to 98 % in X and Y, 100 % in Z** (the thickness stays). That keeps the tire snug on the wheel. Plate 3 is already scaled. |
| `pip_mobile_mount_rp2040.stl` | 1 | Stud plate the RP2040 is glued to. |
| `pip_mobile_mount_drv8833.stl` | 1 | Stud plate the DRV8833 is glued to. |
| `pip_mobile_mount_ina219.stl` | 1 | 4 × 3 stud plate with the INA219's four holes. |
| `pip_mobile_phone_cradle_moto_g_power.stl` | 1 | For a moto g power only. Turn it 90° so the studs face up (arms down on the bed) and use normal supports. |
| `pip_mobile_phone_snuggie_moto_g_power.stl` | 1 | The bar that holds the phone in the cradle. Turn it 90° so the thin plate lies flat (standing up, it snaps along the layer lines), with normal supports. Drill a hole for your front camera (mine is drilled by hand). |

## Assemble

![Frame, wheels and phone cradle, before the electronics](img/pip-mobile/03-frame-and-wheels-no-electronics.jpg)

An early version (with a caster) before the electronics: it shows how the frame, wheels and cradle go together.

1. **Motors into the mounts.** Press each JGA25-370 into its mount with the encoder ends facing the middle, so the two
   encoder cables meet in the centre.

   ![Pressing the motors into the mounts](img/pip-mobile/07-motors-into-mounts.jpg)

2. **Mounts onto the frame.** The two mounts sit end to end across the frame (two 47.8 mm mounts = the 96 mm frame).
   Bolt the **front beam** across both of them.
3. **Wheels.** Slide each wheel onto its motor shaft and screw it on through the hub. Stretch a TPU tire over each
   wheel.
4. **Boards.** Glue the RP2040 and the DRV8833 to their stud plates, screw the INA219 to its plate, and click them
   all into the frame wherever the wires reach best.
5. **Phone.** Click the cradle onto the studs, stand the phone in it and hook the snuggie bar over the front. The
   phone can go either way up and face either way: the face turns itself upright by gravity, and the camera can face
   forward or back. TALK and MENU always sit at the top of the screen, above the face, because the holder covers the
   bottom edge.
6. **Battery.** Mine is zip-tied to the back of the frame for now, next to the INA219. A battery holder is next: the
   LEGO-ifier makes one in a few minutes.

![The back: motor battery, INA219 and the motors in their mounts](img/pip-mobile/04-back-battery-ina219-motors.jpg)

## Wire it

This is how mine is wired. Any other pins work too: they are set at the top of
[`rp2040_drv8833.ino`](../firmware/rp2040_drv8833/rp2040_drv8833.ino).

| RP2040 | Goes to |
|---|---|
| GP0, GP1 | DRV8833 AIN1, AIN2 (motor A) |
| GP2, GP3 | DRV8833 BIN1, BIN2 (motor B) |
| GP4 | DRV8833 nSLEEP (both channels; the driver sleeps while Pip is still) |
| GP5, GP6 | Motor A encoder, channels A and B |
| GP7, GP8 | Motor B encoder, channels A and B |
| GP12 SDA, GP9 SCL | INA219 (I2C0, address 0x40), optional |
| GP10 SDA, GP11 SCL | MPU-6050 (I2C1, address 0x68), optional |
| 3.3 V, GND | Encoder power, INA219 and MPU-6050 power |
| USB | The phone (OTG). It powers the RP2040 and is how Pip talks to it. |

Power: motor battery **+** → INA219 **Vin+** → INA219 **Vin−** → DRV8833 **VM**. Battery **−** → DRV8833 GND, and
every ground (RP2040, INA219, encoders) joined. Each motor's two wires go to the DRV8833's AOUT1/AOUT2 and
BOUT1/BOUT2.

## Software

1. Install Pip on the phone: [ANDROID.md](ANDROID.md) (one command in Termux).
2. Flash the motor board firmware: the phone can do it itself (two Android permission taps), or flash the `.uf2`
   from a computer.
3. Motors faster than they are rated for? Set the top speed as a share of the battery: `motor_pwm` `max` in the
   config (66.7 % = 6 V from a 9 V pack; mine runs at 85 % by choice).
4. Drive it from the web app (`http://<the phone's address>:8080`), Live tab.

## Driving

These gear motors have a lot of torque: pull away hard and Pip Mobile does a wheelie. **Reverse** mode (the back is
the front, and the view switches to the selfie camera) stops that, and it is a fun way to drive. **Smart steer** holds
a straight line on carpet. It feels nothing like the first Pip's TT motors, and both work.

## What is next

- A proper battery holder and a stronger power system (more amps for the motors).
- Better fits for LEGO surfaces that print standing up: the new **standing** calibration is the first step. Tell us
  how it works on your printer.
- More of the phone: there is a lot in there not used yet.

Questions, builds and photos: the Discord, [discord.gg/reAxepKxf4](https://discord.gg/reAxepKxf4).
