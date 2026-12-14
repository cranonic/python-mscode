"""Unit & integration tests for mscode_display + headless stdlib turtle shim."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

PYLIB_DIR = str(Path(__file__).resolve().parent.parent / "pylib")


class TestDisplayRuntime(unittest.TestCase):
    def test_unmodified_stdlib_turtle_headless_and_http_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hs_file = Path(tmp) / "handshake.json"
            script = Path(tmp) / "spike.py"
            script.write_text(
                """
import json, os, sys, threading, time, urllib.request, urllib.error
import turtle

screen = turtle.Screen()
screen.title("Spike Turtle")
screen.bgcolor("black")
screen.tracer(0)

t = turtle.Turtle()
t.speed(0)
t.color("cyan", "blue")
t.begin_fill()
for _ in range(4):
    t.forward(80)
    t.left(90)
t.end_fill()
t.circle(30)
t.dot(10, "yellow")
sid = t.stamp()
t.clearstamp(sid)
t.undo()
t2 = t.clone()
t2.write("Hello Mono", align="center", font=("Arial", 14, "bold"))

clicked = []
keyed = []
timed = []
screen.onscreenclick(lambda x, y: clicked.append((round(x), round(y))))
screen.onkey(lambda: keyed.append("Up"), "Up")
screen.listen()
screen.ontimer(lambda: timed.append(True), 20)
screen.update()

# Read handshake file and verify HTTP security + SSE + events
hs = json.loads(open(os.environ["MSCODE_DISPLAY_HANDSHAKE_FILE"]).read())
assert hs["v"] == 1
assert hs["url"].startswith("http://127.0.0.1:")
port = hs["port"]
token = hs["url"].split("?t=")[1]

# 1. Valid /health
with urllib.request.urlopen(f"http://127.0.0.1:{port}/health?t={token}") as resp:
    assert resp.status == 200
    body = json.loads(resp.read().decode())
    assert body["ok"] is True

# 2. Bad token -> 403
try:
    urllib.request.urlopen(f"http://127.0.0.1:{port}/health?t=wrongtoken")
    raise AssertionError("Expected 403 for bad token")
except urllib.error.HTTPError as e:
    assert e.code == 403

# 3. Bad Host header -> 403 (DNS rebinding guard)
req = urllib.request.Request(f"http://127.0.0.1:{port}/health?t={token}", headers={"Host": "evil.example:80"})
try:
    urllib.request.urlopen(req)
    raise AssertionError("Expected 403 for bad host")
except urllib.error.HTTPError as e:
    assert e.code == 403

# 4. Bad Origin header -> 403
req2 = urllib.request.Request(
    f"http://127.0.0.1:{port}/event?t={token}",
    data=b'{"v":1,"t":"heartbeat"}',
    headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
    method="POST",
)
try:
    urllib.request.urlopen(req2)
    raise AssertionError("Expected 403 for bad origin")
except urllib.error.HTTPError as e:
    assert e.code == 403

# 5. Send valid click & key events and step event loop
for ev in [
    {"v": 1, "t": "event", "kind": "click", "button": 1, "x": 450, "y": 250},
    {"v": 1, "t": "event", "kind": "key", "phase": "release", "keysym": "Up", "char": ""},
]:
    r = urllib.request.Request(
        f"http://127.0.0.1:{port}/event?t={token}",
        data=json.dumps(ev).encode(),
        headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"},
        method="POST",
    )
    with urllib.request.urlopen(r) as resp:
        assert resp.status == 200

time.sleep(0.05)
screen._root.update()
assert len(clicked) == 1, f"Expected click callback, got {clicked}"
assert keyed == ["Up"], f"Expected key callback, got {keyed}"
assert timed == [True], f"Expected timer callback, got {timed}"

# 6. Check GET / returns viewer HTML with no wildcard CORS
with urllib.request.urlopen(hs["url"]) as resp:
    assert resp.status == 200
    assert resp.headers.get("Access-Control-Allow-Origin") is None
    html = resp.read().decode("utf-8")
    assert "canvasWrap" in html

print("SPIKE_OK")
""",
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = PYLIB_DIR
            env["MSCODE_DISPLAY_ENABLED"] = "1"
            env["MSCODE_DISPLAY_HANDSHAKE_FILE"] = str(hs_file)
            env["MSCODE_DISPLAY_NO_WATCHDOG"] = "1"
            res = subprocess.run(
                [sys.executable, str(script)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, f"stderr:\n{res.stderr}\nstdout:\n{res.stdout}")
            self.assertEqual(res.stdout.strip(), "SPIKE_OK")
            self.assertTrue(hs_file.exists())

    def test_direct_tkinter_shows_friendly_error(self) -> None:
        env = dict(os.environ)
        env.pop("DISPLAY", None)
        env["PYTHONPATH"] = PYLIB_DIR
        env["MSCODE_DISPLAY_ENABLED"] = "1"
        res = subprocess.run(
            [sys.executable, "-c", "import tkinter; tkinter.Tk()"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("tkinter GUI needs a display server and is not supported in Mono Studio", res.stderr)

    def test_builtin_turtle_fallback_runs_without_stdlib_turtle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hs_file = Path(tmp) / "hs_builtin.json"
            script = Path(tmp) / "spiral.py"
            script.write_text(
                """
import json, os, sys
from mscode_display import builtin_turtle as turtle

screen = turtle.Screen()
screen.bgcolor("black")
screen.title("Mono Studio Turtle Test")

t = turtle.Turtle()
t.speed(0)
t.width(2)

colors = ["cyan", "magenta", "yellow", "lime", "orange"]
for i in range(60):
    t.pencolor(colors[i % len(colors)])
    t.forward(i * 4)
    t.right(144)

t.hideturtle()
screen.update()

hs = json.loads(open(os.environ["MSCODE_DISPLAY_HANDSHAKE_FILE"]).read())
assert hs["v"] == 1 and hs["port"] > 0
assert len(screen.cv.find_all()) >= 60
print("BUILTIN_TURTLE_OK")
""",
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = PYLIB_DIR
            env["MSCODE_DISPLAY_ENABLED"] = "1"
            env["MSCODE_DISPLAY_HANDSHAKE_FILE"] = str(hs_file)
            env["MSCODE_DISPLAY_NO_WATCHDOG"] = "1"
            res = subprocess.run(
                [sys.executable, str(script)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, f"stderr:\n{res.stderr}\nstdout:\n{res.stdout}")
            self.assertEqual(res.stdout.strip(), "BUILTIN_TURTLE_OK")


if __name__ == "__main__":
    unittest.main()

