"""Claude Code as a brain: the "Claude plan" models (Opus / Sonnet / Haiku on the owner's Claude subscription).

robotd runs the official `claude` command in print mode (`claude -p`) for each turn of a conversation. It gets
only the brain's own tools, through a small MCP server (robotd/brain_mcp.py) that calls back into robotd with a
token that is good for that one turn. Claude Code's own tools (shell, files, web) are switched off.

Needs Claude Code installed and signed in for the user robotd runs as (`claude`, then `/login`). On a phone,
tools/android/claude.sh installs it. API keys are removed from its environment, so a turn is always billed to
the Claude plan and never to an API account.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

from .core import DATA, ROOT

SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASS)$|^(GITHUB|OPENROUTER|ANTHROPIC|BLUESKY|CLOUDFLARE|AGENTMAIL)_", re.I)
STATUS_EVERY_S = 600


class ClaudeCode:
    def __init__(self, log):
        self.log = log
        self.status = {}             # last `claude auth status`: {"loggedIn": bool, "authMethod": ...}
        self.checked = 0
        self.checking = False
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ is it there and signed in?
    def exe(self):
        return shutil.which("claude")

    def ready(self):
        """True when `claude` is installed and signed in. Checked in the background, at most every 10 minutes."""
        if time.time() - self.checked > STATUS_EVERY_S:
            self.refresh()
        return bool(self.status.get("loggedIn"))

    def refresh(self, wait=False):
        with self.lock:
            if self.checking:
                return
            self.checking = True
        t = threading.Thread(target=self._check, daemon=True, name="claude-status")
        t.start()
        if wait:
            t.join(30)

    def _check(self):
        try:
            exe = self.exe()
            if not exe:
                self.status = {}
                return
            p = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=30, env=self.env())
            try:
                st = json.loads(p.stdout or "{}")
            except ValueError:
                st = {}
            was = bool(self.status.get("loggedIn"))
            self.status = {"loggedIn": bool(st.get("loggedIn")), "authMethod": st.get("authMethod", "")}
            if self.status["loggedIn"] != was:
                self.log("Claude Code is " + ("signed in: the Claude plan brains are ready" if self.status["loggedIn"]
                                              else "not signed in (run claude, then /login)"))
        except Exception as e:
            self.status = {}
            self.log(f"Claude Code check failed: {e}", "warn")
        finally:
            self.checked = time.time()
            self.checking = False

    @staticmethod
    def env():
        """robotd's environment without keys: Claude Code then uses the Claude plan login, never an API key."""
        env = {k: v for k, v in os.environ.items() if not SECRET_ENV.search(k)}
        env.update(DISABLE_AUTOUPDATER="1", DISABLE_TELEMETRY="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        return env

    # ------------------------------------------------------------------ one turn
    def run(self, prompt, model, system, session=None, port=8080, token="", effort=None, timeout=240):
        """One conversation turn. Returns {"ok", "text", "session", "usage", "error"}."""
        exe = self.exe()
        if not exe:
            return {"ok": False, "error": "not installed", "text": ""}
        work = DATA / "claude_brain"          # an empty folder: no project files or CLAUDE.md get loaded
        work.mkdir(parents=True, exist_ok=True)
        mcp = {"mcpServers": {"pip": {"type": "stdio", "command": sys.executable, "args": [str(ROOT / "robotd" / "brain_mcp.py")],
                                      "env": {"PIP_URL": f"http://127.0.0.1:{port}", "PIP_TURN_TOKEN": token}}}}
        cmd = [exe, "-p", "--model", model, "--output-format", "json", "--tools", "", "--strict-mcp-config",
               "--mcp-config", json.dumps(mcp), "--allowedTools", "mcp__pip", "--setting-sources", "",
               "--system-prompt", system]
        if effort:
            cmd += ["--effort", effort]
        if session:
            cmd += ["--resume", session]
        try:
            p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=str(work), env=self.env())
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "timeout", "text": ""}
        out = {}
        for line in reversed((p.stdout or "").strip().splitlines()):
            try:
                out = json.loads(line)
                break
            except ValueError:
                continue
        text = str(out.get("result") or "").strip()
        if p.returncode != 0 or out.get("is_error") or not out:
            err = text or (p.stderr or p.stdout or "").strip()[-400:] or f"exit {p.returncode}"
            return {"ok": False, "error": err, "text": "", "session": out.get("session_id")}
        return {"ok": True, "text": text, "session": out.get("session_id"), "usage": out.get("usage") or {}, "error": ""}

    @staticmethod
    def kind(err):
        """What went wrong, from Claude Code's error text: login / limit / session / other."""
        e = (err or "").lower()
        if re.search(r"log ?in|logged out|not signed|authenticat|oauth|401|invalid api key", e):
            return "login"
        if re.search(r"usage limit|rate limit|limit reached|out of (usage|credits)|429|overloaded", e):
            return "limit"
        if re.search(r"no conversation found|session.*not found|--resume", e):
            return "session"
        return "other"
