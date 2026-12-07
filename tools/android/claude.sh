#!/data/data/com.termux/files/usr/bin/bash
# Claude Code on an Android phone (Pip Mobile). There is no Android build of Claude Code, but its Linux arm64 build
# runs through Termux's glibc (pkg glibc-runner). RoboDev, the robot's own coding agent, needs none of this.
#
#   bash tools/android/claude.sh install    get the latest Linux arm64 build and put a `claude` command in Termux
#   bash tools/android/claude.sh update     the same (Claude Code's own auto-update cannot update this kind of install)
#   claude                                   then use it as anywhere else (first time: /login)
set -euo pipefail
HOME_DIR="$HOME/.local/share/claude-glibc"
BIN="$PREFIX/bin/claude"

install() {
  command -v grun >/dev/null || { apt-get -y -q install glibc-repo >/dev/null && apt-get update -q >/dev/null && apt-get -y -q install glibc-runner; }
  npm uninstall -g @anthropic-ai/claude-code >/dev/null 2>&1 || true      # the npm package has no Android binary
  ver="$(npm view @anthropic-ai/claude-code version)"
  mkdir -p "$HOME_DIR" && cd "$HOME_DIR"
  rm -rf package ./*.tgz
  npm pack -q "@anthropic-ai/claude-code-linux-arm64@$ver" >/dev/null
  tar xzf ./*.tgz && rm -f ./*.tgz
  mv -f package/claude "claude-$ver" && rm -rf package
  ln -sf "claude-$ver" claude
  find . -maxdepth 1 -name 'claude-*' ! -name "claude-$ver" -delete
  cat > "$BIN" <<'EOF'
#!/data/data/com.termux/files/usr/bin/sh
# Claude Code (Linux arm64 build) through Termux's glibc loader. Made by tools/android/claude.sh: update with
#   bash ~/robot/tools/android/claude.sh update
unset LD_PRELOAD                                   # Termux's exec helper is for Android programs, not glibc ones
export USE_BUILTIN_RIPGREP=0 DISABLE_AUTOUPDATER=1
exec "$PREFIX/glibc/lib/ld-linux-aarch64.so.1" "$HOME/.local/share/claude-glibc/claude" "$@"
EOF
  chmod +x "$BIN"
  echo "Claude Code $("$BIN" --version 2>/dev/null | head -1) installed: run  claude  (first time: /login)"
}

case "${1:-install}" in
  install|update) install ;;
  *) sed -n '2,8p' "$0"; exit 2 ;;
esac
