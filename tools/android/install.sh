#!/data/data/com.termux/files/usr/bin/bash
# Install Pip on an Android phone (Pip Mobile): an old phone is the brain, its screen is the face, its camera, microphone,
# motion sensor and battery are the robot's, and the motor board plugs into its USB port. docs/ANDROID.md tells the story.
#
# Before: install three apps from F-Droid (https://f-droid.org): Termux, Termux:API and Termux:Boot (all three from
# the SAME place: F-Droid ones and GitHub ones do not mix). Open Termux once. Then, in Termux:
#   curl -fsSL https://raw.githubusercontent.com/cperos-xr/pip-robot/main/tools/android/install.sh | bash
# or, with a checkout already in ~/robot:   bash ~/robot/tools/android/install.sh
#
# Safe to run again: every step checks first and skips what is done. It never overwrites data/ (keys, memory, settings).
#
# Options:
#   --check        only report what is there and what is missing; change nothing
#   --repo URL     where to get the code (default: the public Pip repo; your own fork if you have one)
#   --dir DIR      where the robot lives (default ~/robot)
#   --no-claude    do not install Claude Code (the coding assistant; RoboDev, the robot's own, is always there)
#   --no-start     install, but do not start robotd
#
# The last line it prints is   PIP-INSTALL: ok   or   PIP-INSTALL: failed (<why>)   so an AI helper can tell.
set -uo pipefail

REPO="https://github.com/cperos-xr/pip-robot.git"
DIR="$HOME/robot"
CHECK=0; CLAUDE=1; START=1
while [ $# -gt 0 ]; do
  case "$1" in
    --check) CHECK=1 ;;
    --repo) REPO="$2"; shift ;;
    --dir) DIR="$2"; shift ;;
    --no-claude) CLAUDE=0 ;;
    --no-start) START=0 ;;
    -h|--help) sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option $1 (see --help)"; exit 2 ;;
  esac
  shift
done

say()  { printf '\n== %s\n' "$*"; }
ok()   { printf '   ok    %s\n' "$*"; }
todo() { printf '   TODO  %s\n' "$*"; }
warn() { printf '   WARN  %s\n' "$*"; }
fail() { printf '\n   FAIL  %s\n\nPIP-INSTALL: failed (%s)\n' "$*" "$*"; exit 1; }
MISSING=0
export DEBIAN_FRONTEND=noninteractive
APT="apt-get -y -q -o Dpkg::Options::=--force-confold -o Dpkg::Options::=--force-confdef"

# ------------------------------------------------------------------------------------------------ 1. the phone
say "1. this phone"
case "${PREFIX:-}" in *com.termux*) ;; *) fail "run me inside Termux on the phone (https://f-droid.org/packages/com.termux/)" ;; esac
MODEL="$(getprop ro.product.manufacturer) $(getprop ro.product.model)"
ok "$MODEL, Android $(getprop ro.build.version.release), $(uname -m), $(( $(awk '/MemTotal/ {print $2}' /proc/meminfo) / 1024 )) MB"
[ "$(uname -m)" = aarch64 ] || warn "not a 64-bit phone ($(uname -m)): OpenCV may be missing for it"
FREE=$(df -k "$HOME" | awk 'NR==2 {print int($4 / 1024)}')
[ "${FREE:-0}" -gt 1500 ] && ok "${FREE} MB free" || warn "only ${FREE:-?} MB free: about 1.5 GB is needed"

# ------------------------------------------------------------------------------------------------ 2. packages
say "2. Termux packages"
PKGS="python python-pip python-numpy python-pillow opencv-python espeak ffmpeg libusb git termux-services termux-api
      openssh nodejs-lts ripgrep python-cryptography curl glibc-repo"
miss=""
for p in $PKGS; do dpkg -s "$p" >/dev/null 2>&1 || miss="$miss $p"; done
if [ -z "$miss" ]; then ok "all there"
elif [ $CHECK = 1 ]; then todo "install:$miss"; MISSING=1
else
  dpkg -s x11-repo >/dev/null 2>&1 || $APT install x11-repo >/dev/null 2>&1 || warn "could not add x11-repo (OpenCV lives there)"
  apt-get update -q >/dev/null 2>&1
  $APT full-upgrade >/dev/null 2>&1 || warn "upgrading the existing packages failed (go on)"
  $APT install $miss || fail "pkg install failed (read the error above; try termux-change-repo)"
  ok "installed:$miss"
fi
if command -v termux-battery-status >/dev/null && timeout 15 termux-battery-status >/dev/null 2>&1; then
  ok "Termux:API answers"
else
  todo "install the Termux:API app (F-Droid) and open it once: battery, USB need it"; MISSING=1
fi

# ------------------------------------------------------------------------------------------------ 3. the code
say "3. the code in $DIR"
if [ -d "$DIR/.git" ]; then ok "there ($(git -C "$DIR" log --oneline -1 2>/dev/null))"
elif [ $CHECK = 1 ]; then todo "git clone $REPO $DIR"; MISSING=1
else git clone -q "$REPO" "$DIR" && ok "cloned $REPO" || fail "git clone $REPO failed"
fi
[ -f "$DIR/robotd/phone.py" ] || [ $CHECK = 1 ] || fail "this code has no phone support (robotd/phone.py): use a newer version"

# ------------------------------------------------------------------------------------------------ 4. Python
say "4. Python packages"
if [ -x "$DIR/venv/bin/python" ] && "$DIR/venv/bin/python" -c 'import serial, requests, yaml, cv2, numpy, PIL' 2>/dev/null; then
  ok "venv ready ($("$DIR/venv/bin/python" -c 'import cv2; print("OpenCV", cv2.__version__)'))"
elif [ $CHECK = 1 ]; then todo "venv"; MISSING=1
else
  [ -x "$DIR/venv/bin/python" ] || python -m venv --system-site-packages "$DIR/venv" || fail "could not make the venv"
  "$DIR/venv/bin/pip" install -q -r "$DIR/tools/android/requirements.txt" || fail "pip install failed (read the error above)"
  "$DIR/venv/bin/python" -c 'import cv2, numpy, PIL, serial' || fail "Python packages missing after the install"
  ok "venv made"
fi

# ------------------------------------------------------------------------------------------------ 5. data
say "5. data/ (private, never committed)"
if [ $CHECK = 0 ]; then
  mkdir -p "$DIR/data/manual"
  if [ ! -f "$DIR/data/secrets.env" ]; then
    cp "$DIR/tools/secrets.env.template" "$DIR/data/secrets.env" && chmod 600 "$DIR/data/secrets.env" && ok "made data/secrets.env (empty: an AI key goes in there)"
  else chmod 600 "$DIR/data/secrets.env"; ok "data/secrets.env is there (not touched)"; fi
  "$DIR/venv/bin/python" "$DIR/tools/privacy_scan.py" --install-hooks >/dev/null 2>&1 && ok "privacy check runs before every commit" || true
fi
if [ -f "$DIR/data/secrets.env" ] && grep -qE '^(ANTHROPIC|OPENROUTER)_API_KEY=[^ #]+' "$DIR/data/secrets.env"; then ok "an AI key is there"
else todo "no AI key yet: put an OPENROUTER_API_KEY in $DIR/data/secrets.env (speech needs it too), then: sv restart robotd"; fi

# ------------------------------------------------------------------------------------------------ 6. Claude Code
say "6. Claude Code (optional coding assistant on the phone; its Linux arm64 build runs through Termux's glibc)"
if [ $CLAUDE = 0 ]; then ok "skipped (--no-claude)"
elif command -v claude >/dev/null 2>&1 && claude --version >/dev/null 2>&1; then ok "there ($(claude --version 2>/dev/null | head -1)); update: bash $DIR/tools/android/claude.sh update"
elif [ $CHECK = 1 ]; then todo "bash $DIR/tools/android/claude.sh install"
else
  bash "$DIR/tools/android/claude.sh" install >/dev/null 2>&1 && ok "installed ($(claude --version 2>/dev/null | head -1)): run  claude  in $DIR, first time /login"     || warn "Claude Code did not install (go on; later: bash $DIR/tools/android/claude.sh install)"
fi

# ------------------------------------------------------------------------------------------------ 7. service
say "7. robotd as a service (starts when the phone boots, with the Termux:Boot app)"
if [ -x "$PREFIX/var/service/robotd/run" ] && [ ! -e "$PREFIX/var/service/robotd/down" ]; then ok "enabled"
elif [ $CHECK = 1 ]; then todo "bash $DIR/tools/android/service.sh enable"; MISSING=1
elif [ $START = 1 ]; then bash "$DIR/tools/android/service.sh" enable && ok "enabled and started" || warn "could not start the service"
else ok "not started (--no-start): bash $DIR/tools/android/service.sh enable"; fi

if [ $START = 1 ] && [ $CHECK = 0 ]; then
  for i in $(seq 40); do curl -sf -o /dev/null http://127.0.0.1:8080/login && break; sleep 2; done
  curl -sf -o /dev/null http://127.0.0.1:8080/login && ok "robotd answers on port 8080" || warn "robotd is not answering yet: bash $DIR/tools/android/service.sh log"
fi

cat <<EOF

== next (docs/ANDROID.md has the details)
   - The face: robotd opens http://127.0.0.1:8081/ in the browser. Tap it once (sound), then Chrome's menu >
     Add to Home screen: it then opens full screen like an app. Allow the camera and microphone when it asks.
   - Android: Settings > Apps > Termux > Battery > Unrestricted (or Android stops robotd when the screen is off).
   - Termux:Boot: open the app once, so it starts the robot when the phone boots.
   - The motor board: plug it into the phone (USB-C OTG adapter; a "charge while OTG" Y-cable keeps the phone charged),
     and tap Allow when Android asks about Termux:API.
   - The web app: http://<the phone's address>:8080 from any computer at home (the address is on the face at start).
EOF
if [ $MISSING = 1 ] && [ $CHECK = 1 ]; then echo; echo "PIP-INSTALL: failed (things missing: see TODO above)"; exit 1; fi
echo; echo "PIP-INSTALL: ok"
