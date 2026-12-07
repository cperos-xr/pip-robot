#!/usr/bin/env python3
"""The brain's own tools for Claude Code (the "Claude plan" brains, robotd/claude_code.py). Stdio MCP server,
standard library only. Started by `claude -p` for one turn; it forwards every call to robotd on this machine
with that turn's token (PIP_TURN_TOKEN), so it works only while robotd is waiting for that turn.
"""
import json
import os
import sys
import urllib.error
import urllib.request

URL = os.environ.get("PIP_URL", "http://127.0.0.1:8080").rstrip("/")
TOKEN = os.environ.get("PIP_TURN_TOKEN", "")
PROTOCOL = "2025-06-18"


def post(path, body):
    req = urllib.request.Request(URL + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"X-Brain-Turn": TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read() or b"null")


def mcp_content(blocks):
    """Brain tool results (Claude API blocks) -> MCP content."""
    out = []
    for b in blocks or []:
        if b.get("type") == "image":
            src = b.get("source") or {}
            out.append({"type": "image", "data": src.get("data", ""), "mimeType": src.get("media_type", "image/jpeg")})
        else:
            out.append({"type": "text", "text": str(b.get("text", ""))})
    return out or [{"type": "text", "text": "(no output)"}]


def handle(msg):
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", PROTOCOL), "capabilities": {"tools": {}},
                "serverInfo": {"name": "pip", "version": "1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        try:
            return {"tools": post("/api/brain/tools", {}).get("tools", [])}
        except Exception:
            return {"tools": []}
    if method == "tools/call":
        try:
            res = post("/api/brain/tool", {"name": params.get("name", ""), "input": params.get("arguments") or {}})
            return {"content": mcp_content(res.get("content")), "isError": bool(res.get("error"))}
        except urllib.error.HTTPError as e:
            return {"content": [{"type": "text", "text": f"robot returned HTTP {e.code}"}], "isError": True}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"cannot reach the robot: {e}"}], "isError": True}
    raise KeyError(method)


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if "id" not in msg:          # a notification
            continue
        try:
            resp = {"jsonrpc": "2.0", "id": msg["id"], "result": handle(msg)}
        except KeyError:
            resp = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": f"method not found: {msg.get('method')}"}}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
