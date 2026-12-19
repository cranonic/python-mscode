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
t.ondrag(lambda x, y: None)
t.onrelease(lambda x, y: None)
t.onclick(lambda x, y: None)
assert t.pen(pensize=2)["pensize"] == 2
assert screen.getcanvas() is screen.cv
assert screen.bgpic() == "nopic"
assert t.resizemode("auto") == "auto"
assert t.shearfactor(0.2) == 0.2
assert len(t.shapetransform()) == 4
assert t.get_shapepoly() is not None
t.setundobuffer(200)

colors = ["cyan", "magenta", "yellow", "lime", "orange"]
for i in range(60):
    t.pencolor(colors[i % len(colors)])
    t.forward(i * 4)
    t.right(144)

assert t.undobufferentries() >= 60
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

    def test_live_sse_streaming_animation_waits_for_client(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hs_file = Path(tmp) / "hs_anim.json"
            script = Path(tmp) / "anim.py"
            script.write_text(
                """
import turtle
screen = turtle.Screen()
screen.bgcolor("black")
t = turtle.Turtle()
t.speed(0)
for i in range(6):
    t.forward(20)
    t.right(60)
""",
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = PYLIB_DIR
            env["MSCODE_DISPLAY_ENABLED"] = "1"
            env["MSCODE_DISPLAY_HANDSHAKE_FILE"] = str(hs_file)
            env.pop("MSCODE_DISPLAY_NO_WATCHDOG", None)

            proc = subprocess.Popen(
                [sys.executable, str(script)],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.monotonic() + 5.0
                while not hs_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(hs_file.exists(), "Handshake file was not created")
                hs = json.loads(hs_file.read_text(encoding="utf-8"))
                port = hs["port"]
                token = hs["url"].split("?t=")[1]

                ops_batches = 0
                saw_bye = False
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/stream?t={token}", timeout=8) as resp:
                    for raw_line in resp:
                        line = raw_line.decode("utf-8", errors="ignore").strip()
                        if not line.startswith("data: "):
                            continue
                        msg = json.loads(line[6:])
                        if msg.get("t") == "ops":
                            ops_batches += 1
                        elif msg.get("t") == "bye":
                            saw_bye = True
                            break

                self.assertTrue(saw_bye, "Did not receive bye event over SSE")
                self.assertGreaterEqual(ops_batches, 3, f"Expected incremental animated ops batches, got {ops_batches}")
            finally:
                _, stderr_data = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, stderr_data)

    def test_fast_exiting_gallery_waits_for_delayed_sse_client(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hs_file = Path(tmp) / "hs_gallery.json"
            script = Path(tmp) / "fast_plot.py"
            script.write_text(
                """
from mscode_display import get_server
srv = get_server(mode="gallery", title="Fast Matplotlib")
srv.send_frame("iVBORw0KGgo=", 100, 80, label="Figure 1")
# Script reaches EOF immediately after send_frame without sleeping!
""",
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = PYLIB_DIR
            env["MSCODE_DISPLAY_ENABLED"] = "1"
            env["MSCODE_DISPLAY_HANDSHAKE_FILE"] = str(hs_file)
            env.pop("MSCODE_DISPLAY_NO_WATCHDOG", None)

            proc = subprocess.Popen(
                [sys.executable, str(script)],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.monotonic() + 5.0
                while not hs_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(hs_file.exists(), "Handshake file was not created")
                # Simulate realistic Android proot polling + WebView open delay (350ms)
                time.sleep(0.35)
                self.assertIsNone(proc.poll(), "Process exited before delayed SSE viewer connected")

                hs = json.loads(hs_file.read_text(encoding="utf-8"))
                port = hs["port"]
                token = hs["url"].split("?t=")[1]

                received = []
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/stream?t={token}", timeout=8) as resp:
                    for raw_line in resp:
                        line = raw_line.decode("utf-8", errors="ignore").strip()
                        if not line.startswith("data: "):
                            continue
                        msg = json.loads(line[6:])
                        received.append(msg.get("t"))
                        if msg.get("t") == "bye":
                            break

                self.assertIn("hello", received)
                self.assertIn("frame", received)
                self.assertIn("bye", received)
            finally:
                _, stderr_data = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, stderr_data)


if __name__ == "__main__":
    unittest.main()

