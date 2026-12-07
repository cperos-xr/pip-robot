#!/data/data/com.termux/files/usr/bin/bash
# robotd as a service on an Android phone (Pip Mobile): runit through termux-services, started when the phone boots
# by the Termux:Boot app. The phone-side twin of tools/robotd.service.
#
#   bash tools/android/service.sh enable     make the service + the boot script, start robotd
#   bash tools/android/service.sh disable    stop robotd and keep it from starting
#   bash tools/android/service.sh restart|status|log
set -u
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
SV="$PREFIX/var/service/robotd"
LOGDIR="$PREFIX/var/log/sv/robotd"

start_runsvdir() {      # termux-services starts runsvdir from a new Termux session; start it now if it is not running
  if ! pgrep -f "runsvdir $PREFIX/var/service" >/dev/null 2>&1; then
    # shellcheck disable=SC1091
    . "$PREFIX/etc/profile.d/start-services.sh" 2>/dev/null || true
    sleep 2
  fi
}

case "${1:-status}" in
  enable)
    mkdir -p "$SV/log" "$LOGDIR"
    cat > "$SV/run" <<EOF
#!/data/data/com.termux/files/usr/bin/sh
# robotd (Pip Mobile). Made by tools/android/service.sh: change that, not this.
exec 2>&1
cd "$ROOT" || exit 1
export ROBOT_ROOT="$ROOT" PYTHONUNBUFFERED=1 PATH="$ROOT/tools/android/bin:\$PATH"
exec "$ROOT/venv/bin/python" -m robotd
EOF
    chmod +x "$SV/run"
    cat > "$SV/log/run" <<EOF
#!/data/data/com.termux/files/usr/bin/sh
exec svlogd -tt "$LOGDIR"
EOF
    chmod +x "$SV/log/run"
    rm -f "$SV/down"
    # at boot: keep the phone from sleeping Termux, start the services (robotd, sshd if enabled)
    mkdir -p "$HOME/.termux/boot"
    cat > "$HOME/.termux/boot/start-robot" <<EOF
#!/data/data/com.termux/files/usr/bin/sh
# Started by the Termux:Boot app when the phone boots (Pip Mobile). Made by tools/android/service.sh.
termux-wake-lock
. "\$PREFIX/etc/profile.d/start-services.sh"
EOF
    chmod +x "$HOME/.termux/boot/start-robot"
    start_runsvdir
    sv-enable robotd >/dev/null 2>&1 || true
    sv up robotd
    sleep 1
    sv status robotd
    echo "At boot this needs the Termux:Boot app opened once (Android sends the boot event only to apps that have been"
    echo "opened), and Termux + Termux:Boot left out of battery optimization."
    ;;
  disable) sv down robotd; sv-disable robotd >/dev/null 2>&1; touch "$SV/down"; echo "robotd stopped and will not start at boot" ;;
  restart) start_runsvdir; sv restart robotd ;;
  status) sv status robotd ;;
  log) tail -n "${2:-60}" "$LOGDIR/current" ;;
  *) sed -n '2,8p' "$0"; exit 2 ;;
esac
