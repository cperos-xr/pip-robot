#!/bin/bash
# Restart robotd after a self-modification; if it does not come back healthy within 90 s,
# (cold start can take ~40 s on this CPU) roll the code back to the last known-good commit (kept in data/last_good_commit) and restart again.
# Works on the Orange Pi (systemd) and on a phone (Pip Mobile: the service puts a systemctl that speaks runit in PATH).
cd "${ROBOT_ROOT:-$(dirname "$(readlink -f "$0")")/..}" 2>/dev/null || cd /root/robot || exit 1
[ -d tools/android/bin ] && [ -n "${PREFIX:-}" ] && case "$PREFIX" in *com.termux*) PATH="$PWD/tools/android/bin:$PATH" ;; esac
GOOD=$(cat data/last_good_commit 2>/dev/null)
NEW=$(git rev-parse HEAD)
systemctl restart robotd
for i in $(seq 45); do
  sleep 2
  curl -sf -o /dev/null http://localhost:8080/login && { echo "healthy at $NEW"; exit 0; }
done
echo "robotd unhealthy after $NEW - rolling back to $GOOD"
if [ -n "$GOOD" ] && [ "$GOOD" != "$NEW" ]; then
  git branch -f "failed-$(date +%Y%m%d-%H%M%S)" "$NEW"
  git reset --hard "$GOOD"
  systemctl restart robotd
fi
