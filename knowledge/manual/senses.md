# Senses: camera, vision, hearing, voice, balance

## Camera

- Webcam at `/dev/video0`. Live view runs at 640x480 and is scaled down for the screen.
- Photos are saved in `data/photos/`. Photos the AI takes go in `data/photos/ai/`.
- Moments: `moment_photo` takes a photo of something interesting (bird, sunset). Every moment photo gets a nudity check
  first (`Social.nudity_check`, fails closed: if the AI check is not available, nothing is kept). Nudity is refused and never
  shown or saved. Faces are allowed (owner rule, 2026-11-10: photos of the owner and of people the owner approved may be kept for the
  robot's own journal and moments folder; their first names are config `moments.people`, e.g. `["Alex"]`).
  `save_moment` takes `who`: when faces are in view it saves only if `who` names the owner and/or approved people,
  otherwise it refuses. The robot cannot recognise faces by itself; it relies on what the owner has told it.
  Saved files go to `data/photos/moments/moment_<date>_<time>.jpg`, with a `.txt` next to it (what, date and time, faces, file path) and a memory with the path.
  Moment photos are never posted by this feature; posting a photo with unblurred faces needs the owner's Post tap (`social.md`).
  Each saved moment also gets a line in the conversation journal (`journal.md`, src `moment`), so a keyword search for
  "bird" or "sunset" finds it.
  Nothing is saved unless Pip calls `save_moment`. The face count is a local Haar cascade: it can miss faces, so the
  "who" check is a rule for Pip and the owner, not a guarantee.
- Take a photo: `POST /api/snap`, or the brain tool `look`.

## Computer vision (OpenCV, runs on the robot, nothing leaves it)

- Modes: `off`, `faces`, `gaze` (which way eyes look), `motion`, `qr`, `all`. Set with `POST /api/vision {"mode":"faces"}`.
- Options: `follow` (eyes follow faces), `mirror` (mirror the image), `gaze_mirror` (robot's eyes copy your eye direction), `reactions` (smile -> happy face, QR -> toast).
- It shows on the screen's camera page at about 2.5 frames per second.
- Quick look without a photo: brain tool `see_live` (number of faces, smiles, motion, QR text).

## Reading text

- Brain tool `read_text`: takes a sharp photo and runs Tesseract OCR as a hint, and the AI reads the image.
- Screen camera page has a **READ** button.

## Hearing (speech to text)

- Microphone: the webcam (ALSA card `webcam`).
- Recognition (since 2026-11-08): the clip goes to a cheap audio model on OpenRouter (`voice.stt` = `cloud`, model
  `voice.stt_model`, empty = newest Gemini Flash Lite; about $0.0001 a sentence). Audio leaves the robot only while it
  listens. Fallback (offline, or `voice.stt` = `local`): Vosk small English model in `models/vosk-model-small-en-us-0.15`.
- Push-to-talk: tap **TALK** on the face, or `POST /api/listen`. The robot listens (up to 20 s, stops after a 1.4 s
  pause), then answers out loud. Requests to change its software go to RoboDev (`robodev.md`).

## Voice (text to speech)

- Voice: espeak-ng (robotic, offline, free). Four voices, chosen in Settings > Sound > Voice (`voice.tts`):
  - `ember` = MY OWN VOICE, the default since 2026-12-10 (owner: "find a voice that you really like and create it"):
    espeak-ng `en+f5` at 170 wpm, pitch 76, then `Voice.ember_shape()` shapes the WAV on the robot: a presence lift
    and a soft air shelf (bright, clear on a tiny speaker), a little body boost and soft saturation (warm),
    sparse short band-limited sparkles over the words only (the crackle), a light flutter, no rumble below ~90 Hz.
    Deterministic (fixed random seed): the same line always sounds the same.
  - The mood is in the voice: `MOOD_SHAPE` in `robotd/voice.py` leans speed, pitch, brightness, crackle and warmth
    (happy/surprised brighter and quicker, sleepy/sad slower and softer); `speak(text, mood)` passes it on.
  - `robot` = the original (en-us). `british` = en-gb-x-rp (Received Pronunciation). `female` = en+f3.
    Pick `robot` to go back to the old voice.
  - All are espeak-ng variants already installed: no packages, no API, no cost. The table is `TTS_VOICES` in
    `robotd/voice.py` (espeak voice, speed, pitch). Piper was considered but needs a package install and a model download
    (no wheels that run on the phone). Shaping adds ~0.2 s per line.
  - Settings > Sound > Test audio plays the chosen voice.
- Where it comes out is set by `voice.output` (`POST /api/voice`):
  - `cyd` = the earpiece on the screen (current choice; the owner prefers it).
  - `pi` = the Pi's line out (too quiet without an amplifier; the speaker was removed).
  - `auto` (default since 2026-11-09) = the Bluetooth speaker if connected, else a USB speaker, else the earpiece.
  - `bluetooth` = only the Bluetooth speaker (the earpiece while it is off).
- The mouth on the face moves with the sound either way.
- Volume: screen Settings > Volume (0-3), or `POST /api/screen {"vol":2}`.
- **Bluetooth speaker** (2026-11-09): USB dongle "USB2.0-BT" (33fa:0001, BT 5.0, `hci0`) on the hub, BlueZ +
  bluez-alsa (`bluealsa` service). The paired speaker's name and address are config `bluetooth.speaker` (the RoboOS Bluetooth app pairs one). ALSA device
  `bluealsa:DEV=<mac>,PROFILE=a2dp`. Voice, RoboOS music and sounds play there when it is connected.
  - **Always send 48 kHz stereo.** Mono made bluez-alsa switch the link to mono SBC and the speaker played it at double
    speed (chipmunk voice). `Voice.bt_wav()` converts; AudioOut asks ffmpeg for 48 kHz stereo.
  - Loudness: `voice.bt_boost` (default 3, 0 = off, 5 = louder): soft compression, no small-speaker EQ.
  - **One volume** (`voice.volume` 0-10) and **mute** for every output (Settings > Sound). The Pi sets the Bluetooth
    software volume, the Pi line out and the screen speaker from it (`Voice.apply_audio()`).
  - The screen's own sounds (listening beeps, question chimes, reminders) follow the output: the Pi plays them on
    the speaker and sets the screen speaker to 0 (`Voice.on_cyd_sound`, fed by `CydLink.send`).
  - **Keep speaker awake** (`voice.keep_awake`: off / 30m / 2h / always): after the last sound, a 2 s inaudible 20 Hz
    hum every 90 s, so the speaker's own auto-off timer does not switch it off.
  - Settings > Sound > Test audio plays a chime and then the voice on the chosen output.
- **Talking from a phone** (2026-11-09; the webcam mic is poor): web app Live tab > Talk. **Hold to talk** records
  with the phone's microphone (MediaRecorder: webm/opus on Chrome, mp4/aac on iPhone), `POST /api/hear {audio
  (base64), mime}` turns it into text (ffmpeg, then cloud speech-to-text, Vosk if offline; the recording is not
  kept), and then `/api/chat` answers. The robot speaks the reply on its speaker; "read replies here too" also speaks
  it on the phone. Phones only allow the mic on the **https** address. Typing and the keyboard's mic button work
  anywhere.
  - It reconnects by itself every minute while missing (`bluetooth.auto_connect`, default on).
  - Pairing a new speaker: RoboOS Bluetooth app (Scan, tap it). By hand it needs ONE bluetoothctl session that scans,
    trusts, pairs and connects straight away (agent NoInputNoOutput), or the speaker drops the key.

## Balance (IMU)

- MPU-6050 on the motor board (RP2040 GPIO26/27) since 2026-11-14. The motor firmware (0.2+) reads it 500 times a
  second for wheelies and sends 50 samples a second to robotd, which works out pitch, roll and yaw (`"src": "rp2040"`).
  Range is now +-1000 deg/s and +-4 g (it was +-250 deg/s on the screen board).
- `GET /api/imu` gives pitch and roll in degrees. `POST /api/imu/level` saves "this is flat"; `POST /api/imu/forward`
  (front held up) saves which way is forward. Both are done together by the wheelie setup (`motors.md`).
  After moving or turning the sensor, run that setup again.
- Screen page `imu` shows a live tilt picture.

## Motion (PIR sensor, fitted 2026-11-08)

- White-dome passive infrared sensor on the Orange Pi 26-pin header: OUT -> pin 7 (PA6, `/dev/gpiochip0` line 6),
  VCC -> 5 V (pin 2 or 4), GND. Its output is 3.3 V, safe for the Pi. On 3.3 V VCC it triggered itself.
- It notices warm things moving (people, pets) up to a few metres away, with no camera. OUT stays high for 1-5 s per
  detection; the two knobs on the back set sensitivity and that hold time.
- `robotd/sensors.py` `Pir` reads the edges from the kernel (nothing is missed) and emits bus event `motion`.
  `GET /api/motion` gives `active`, `last_s`, `count`, `today`. The device list shows "last motion ... ago", the
  feed logs motion at most once a minute, and the brain's context line mentions movement in the last 5 minutes.
- Tests: "Motion sensor" (is the pin readable) and "Motion sensor cup test (needs you)" (covered = quiet, waving = seen).
- **Modes** (`robotd/motion_modes.py`; web app Body > Motion sensor, `POST /api/motion {"mode": ...}`, or ask the robot):
  - `off`: count and log only. `wake`: the face perks up (no camera).
  - `greet`: looks with the camera and says hello, at most every `greet_cooldown` s (180). With `greet_ai` the photo
    goes to the AI model for a one-line greeting about what it sees (never names, never bodies or clothes); without
    it, local face detection only. Camera privacy mode is respected. Greeting photos are not saved.
  - `security`: armed `arm_delay` s (60) after switching on. Each movement (at most every 20 s) saves an HD photo to
    `data/security/` (owner only: not in Photos, never posted, last 300 kept) and logs a `security` event;
    `security_warn` says a warning out loud. Switching it off tells how many times something moved.
  - Reminders (`robotd/reminders.py`) use the sensor too: a reminder shows as a silent touchscreen prompt on the first
    movement after its time (the owner is up), or at its fallback time.
  - Security can be switched ON by voice but only OFF in the web app (anyone near the robot can talk to it). Mode
    changes and security events stay out of the feed, which guests can see (security mode means the owner is away).

## Distance ahead (VL53L1X laser ToF, fitted 2026-11-18)

- "TOF400" VL53L1X board on the screen board's CN1 I2C bus (address 0x29, next to the PCF8574). Mounted front centre,
  about 10 cm above the floor, looking straight ahead. Range up to ~4 m (long mode), ~2 cm resolution, 27 deg cone.
- Screen firmware 0.9.4+ ranges continuously (Pololu VL53L1X library) and sends `{"t":"tof","mm","st","sig","amb"}`
  while robotd has sent `{"t":"tof_cfg","on":true}`; `hello` / `i2c` say `"tof": true` when it started. Older screen
  firmware only shows 0x29 in the scan. The screen scans its bus at boot only: a sensor added later needs the I2C
  scan test (or a screen restart).
- `robotd/tof.py`: `ahead_mm()` = median of the last 3 readings (9999 = nothing in range, None = unknown: no sensor,
  data older than 0.4 s, or the nose tipped more than `max_tilt` 20 deg, e.g. during a wheelie).
- **Driving reflex**: `Drive.out()` (every wheel command: joystick, moves, scripts, brain, RoboDev) passes through
  `tof.guard()`. Forward power is scaled down from `stop + slow_cm` and cut at `stop_cm` + up to `speed_margin_cm` at
  full power (12 + 10, slow 30 cm). Turning and reversing are never limited. A `forward` move that gets blocked ends
  early ("stopped early, something 14 cm ahead"). The raw `/api/motor` test path and the wheelie kick (motor
  firmware) do not go through it.
- Wheelies refuse to start with something closer than `wheelie_clear_cm` (35) in front.
- Brain: the context line says "distance sensor: 85 cm of space straight ahead"; tool `look_around` spins once
  (`scan()`: 360 deg turn at power 70, distance binned against the gyro heading into 12 sectors of 30 deg) and gets
  the distance in every direction plus the most open one. Web app Live tab: distance line + "Look around" button.
- Settings: config `tof` (`POST /api/tof {"cmd":"cfg", ...}`): `enabled`, `hz` (20), `mode` 0 short / 1 medium /
  2 long, `roi_w` / `roi_h` / `roi_c` (SPAD window; 16x16 centre 199 = full cone), `offset_mm`, `guard`, `stop_cm`,
  `slow_cm`, `speed_margin_cm`, `max_tilt`, `wheelie_clear_cm`. At 10 cm height the full cone touches the floor about
  40 cm out: if open floor reads as an obstacle, make the window smaller or move its centre up.
- **Moving on its own with it** (`robotd/explore.py`, 2026-11-18): `approach(cm)` drives straight until something is
  `cm` away (slows over the last ~20 cm); `follow(secs, cm)` keeps `cm` from whatever is straight ahead (forward and
  slow reverse only; when it is gone for 3 s it sweeps 60 deg left / right once and faces the nearest thing);
  `explore(secs)` cruises at power 85, and when a wall is near or it seems stuck (pushing but the distance does not
  change for 2 s) it backs off 0.5 s, sweeps +-90 deg and heads for the most open direction (turns around when
  boxed in). Each run asks Start on the touchscreen and shows a Stop button there (`ask=false` only from the owner's
  own web buttons); the web STOP and `POST /api/explore {"cmd":"stop"}` stop it too; it ends on a critical battery.
  API: `GET /api/explore`, `POST /api/explore {"cmd": "explore" secs | "approach" cm | "follow" secs cm | "stop"}`.
  Brain tools `come_closer`, `follow_me`, `explore`; web Live tab buttons Explore 1 min / Follow me / Come closer.
  Tested on the floor 2026-11-18 (60-90 s runs, 8-10 turns each). It cannot see things lower than the beam (~10 cm)
  or behind it: the bump feeling below covers those. If the heading hold stays at full correction for 2 s the run
  stops with "a wheel may be loose" (a wheel came off once).

## Bump feeling (IMU + motor current, 2026-11-18)

`robotd/bump.py` watches the IMU (100 Hz during autonomous runs, 50 Hz otherwise) and the battery current (sampled
10x a second while the wheels drive) and tells what the robot touched while driving straight:

- **hit** (`left` / `right` / `front`): a jolt (horizontal acceleration jumps > 0.4 g from the last half second) or a
  yaw kick (> 60 deg/s) the wheels did not ask for. The biggest yaw kick within 0.4 s says the side: twisted left =
  caught on the left. Real example: steering right, the body spun left at > 250 deg/s = a leg caught the left side.
- **over**: the same jolt, but the nose rose >= 4 deg and came down (threshold, rug edge, cable): it drove over it.
- **stall**: the wheels are driven at a rolling power but the vertical vibration has gone (< 25 mg over 0.3 s, for
  0.4 s, after the first 0.35 s of a push; rolling makes 50-500 mg). First real run: stuck on an edge at 6-11 mg and 945 mA. Backup: current 1.8x the
  usual for that power while the distance ahead does not shrink.
- Nothing is judged within 0.65 s after the commanded motion changes: starts and stops jolt, and the front caster
  swings round after a spin and yaws the body for ~0.3 s.

- **Reflex** (owner, 2026-11-19: stop at once like a person driving, do not keep pushing; that is what loosens the
  wheels): the wheels are cut at the jolt itself (from the IMU thread, `MotorLink.halt_now`, no waiting), before it
  is known what it was, and at a stall. After a hit or stall, power in that direction stays blocked for `hold_s`
  (1 s; `drive.out` asks `bump.blocks()`), backing off and turning are allowed; after "over" it may drive on.
  `drive.turn` gives up after 0.9 s of pushing without turning (it used to push harder and harder) and
  `drive.timed` (the back-off) stops on a stall too. Explore's distance-based stuck check waits 1.2 s (was 2 s).

Findings go on the bus (`bump`), into the log and `GET /api/bump`. `explore` treats a hit or stall like a wall but
backs off longer (0.7 s) and counts the touched side as blocked when choosing where to go; `approach` stops; `follow`
backs off; a manual forward move ends. The run result says how many bumps and edges it felt.

Drive recorder: every IMU sample while driving (and 2 s after) with the wheel powers, the distance ahead and the
current goes to `data/drive_rec/<start time>.json` (rewritten every 10 s, so a power cut loses little; last 30
kept; written outside the lock in 1000-row pieces: one big write stalled the IMU thread for 0.5 s). The web Live tab button **It bumped just now!** (`POST /api/bump {"cmd":"mark"}`) marks the recording when
the owner sees a bump: the ground truth for tuning `jolt_g`, `yaw_kick_dps`, `climb_deg`, `still_mg` etc.
(`POST /api/bump {"cmd":"cfg", ...}`). To test a change, replay a recording through `Bump.on_imu` offline.

## Wall markers (ArUco, camera, 2026-11-19)

The room's fixed points for the map (indoor "GPS"). Printed with `tools/aruco_sheet.py` (DICT_4X4_50, numbers 0-11,
150 mm black square, one per letter page), taped flat on the walls about 30-50 cm up: the webcam is low and cannot tilt.

`robotd/markers.py` reads the live camera stream (640x480, shared with the screen; ~50 ms per frame on the Pi, at
most 5 a second; frames taken while spinning faster than 45 deg/s are skipped) and, for every marker in a frame,
works out from its four corners and its known size: distance (m), bearing (deg, + = left) and which way the paper
faces (`normal`, robot frame, 180 = straight at us), with the IMU heading at that moment. A marker counts as found
after 2 frames; numbers above `max_id` (11) are ignored (a rug pattern once read as #16 and #17). Sightings are
saved to `data/markers/<start time>.json` when the watcher stops. Distances depend on `hfov_deg` (58, a guess for the
onn 5 MP webcam): measure one robot-to-marker distance and correct it if the estimate is off.

Marker hunt: `POST /api/explore {"cmd":"explore","secs":900,"markers":true,"quiet":180,"want":12}` explores with the
watcher on; the look-around sweep stops every 45 deg for 0.6 s (sharp frames), and the run ends when `want`
markers are found or no new one for `quiet` s. First hunt (2026-11-19): 11 of 12 found in 5 min (the missed one was
beside a hallway opening; the second hunt found it). A sensor gap of up to 3 s (IMU) / 2 s (distance) stops the
wheels and waits instead of ending the run. `GET /api/markers` = found, sightings, settings; `POST /api/markers` `start`/`stop`/`cfg`.

Room map (PC): `python3 tools/room_map.py <marker runs> <drive recordings> --out map.png --sim room.json`
(copy `data/markers/` and `data/drive_rec/` into separate folders: same file names). The look-around sweeps spin in
place, so markers seen in one sweep share the robot's position; drives between sweeps are dead-reckoned from the
wheel powers (trusted little). A least-squares fit places the markers and the spots; several runs are combined
(each keeps its own IMU heading, tied together by the markers they share); the map is turned so the walls run along
x/y. Then every beam reading marks its end cell occupied and the cells it passed through free (occupancy grid).
`--sim` writes a simulator room (seen boxes, the edge of the unknown as "unknown", the markers, a clear start spot).
2026-11-19, two hunts: all 12 markers; the same pair of markers measured in both runs agrees within 23 cm (median),
run 2 ~8 % bigger (scale not calibrated yet: `hfov_deg`); facing directions square to within ~10 deg.