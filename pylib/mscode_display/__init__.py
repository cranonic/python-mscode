"""Pure-stdlib loopback HTTP + SSE display server for Mono Studio Python."""

from __future__ import annotations

import atexit
import hmac
import json
import os
import queue
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

PROTOCOL_VERSION = 1
MAX_EVENT_BODY_BYTES = 65536
MAX_QUEUE_BACKLOG = 256
HEARTBEAT_TIMEOUT_SEC = 10.0
INITIAL_CLIENT_GRACE_SEC = 30.0


def _read_viewer_html() -> bytes:
    viewer_path = Path(__file__).resolve().parent / "viewer.html"
    return viewer_path.read_bytes()


class _ClientStream:
    """Per-SSE-subscriber bounded queue with backpressure."""

    def __init__(self) -> None:
        self.q: "queue.Queue[Optional[bytes]]" = queue.Queue(maxsize=MAX_QUEUE_BACKLOG)
        self.closed = False

    def push(self, payload: bytes, droppable: bool = False) -> None:
        if self.closed:
            return
        try:
            self.q.put_nowait(payload)
        except queue.Full:
            if droppable:
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self.q.put_nowait(payload)
                except queue.Full:
                    pass
            else:
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self.q.put_nowait(payload)
                except queue.Full:
                    pass

    def close(self) -> None:
        self.closed = True
        try:
            self.q.put_nowait(None)
        except queue.Full:
            pass


class DisplayServer:
    """Threaded 127.0.0.1 HTTP/SSE display server with token & Host/Origin checks."""

    def __init__(
        self,
        mode: str = "turtle",
        title: str = "Python Display",
        max_fps: Optional[float] = None,
        max_dpr: Optional[float] = None,
    ) -> None:
        self.mode = mode
        self.title = title
        self.max_fps = max_fps or float(os.environ.get("MSCODE_DISPLAY_MAX_FPS", "30") or "30")
        self.max_dpr = max_dpr or float(os.environ.get("MSCODE_DISPLAY_MAX_DPR", "2.5") or "2.5")
        self.headless_sink = os.environ.get("MSCODE_DISPLAY_HEADLESS_SINK") == "1"
        self.no_watchdog = os.environ.get("MSCODE_DISPLAY_NO_WATCHDOG") == "1"

        self.token = os.environ.get("MSCODE_DISPLAY_TOKEN") or secrets.token_urlsafe(24)
        self.port: int = 0
        self.url: str = ""

        self._lock = threading.RLock()
        self._clients: List[_ClientStream] = []
        self._pending_ops: List[Dict[str, Any]] = []
        self._snapshot_ops: List[Dict[str, Any]] = []
        self._frames: List[Dict[str, Any]] = []
        self._event_listeners: List[Callable[[Dict[str, Any]], None]] = []
        self._prompt_events: Dict[str, threading.Event] = {}
        self._prompt_results: Dict[str, Any] = {}

        self._started = False
        self._stopped = False
        self._bye_sent = False
        self._client_connected_once = False
        self._client_connected_event = threading.Event()
        self._waited_for_client = False
        self._interactive_session = (
            bool(os.environ.get("MSCODE_DISPLAY_HANDSHAKE_FILE"))
            and not self.headless_sink
            and not self.no_watchdog
        )
        self._last_heartbeat = time.monotonic()
        self._start_time = time.monotonic()
        self._paused = False
        self._speed_multiplier = 1.0
        self._stop_requested = threading.Event()
        self._flush_interval = max(0.016, 1.0 / max(1.0, min(60.0, self.max_fps)))
        self._last_flush = 0.0

        self._httpd: Optional[ThreadingHTTPServer] = None
        self._server_thread: Optional[threading.Thread] = None
        self._flush_thread: Optional[threading.Thread] = None
        self._watchdog_thread: Optional[threading.Thread] = None
        self._viewer_html = _read_viewer_html()

    @property
    def interactive_session(self) -> bool:
        return self._interactive_session

    def has_pending_ops(self) -> bool:
        with self._lock:
            return bool(self._pending_ops)

    def wait_for_initial_client(self, timeout: float = 2.5) -> bool:
        """Wait briefly for the viewer iframe to attach to /stream before animating."""
        if not self._interactive_session or self._stopped or self._stop_requested.is_set():
            return True
        if self._client_connected_event.is_set():
            return True
        with self._lock:
            if self._waited_for_client:
                return self._client_connected_event.is_set()
            self._waited_for_client = True
        return self._client_connected_event.wait(timeout=max(0.0, timeout))

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def speed_multiplier(self) -> float:
        return self._speed_multiplier

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested.is_set()

    def start(self) -> str:
        with self._lock:
            if self._started:
                return self.url
            self._started = True

        if self.headless_sink:
            self.port = 0
            self.url = "http://127.0.0.1:0/?t=headless"
            self._write_handshake()
            return self.url

        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                # Never leak tokens/ports to user-visible stdout/stderr
                return

            def _check_host_and_origin(self) -> bool:
                allowed_hosts = {
                    f"127.0.0.1:{server_ref.port}",
                    f"localhost:{server_ref.port}",
                }
                host = (self.headers.get("Host") or "").strip().lower()
                if host not in allowed_hosts:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden_host"})
                    return False

                origin = (self.headers.get("Origin") or "").strip().lower()
                if origin:
                    allowed_origins = {
                        f"http://127.0.0.1:{server_ref.port}",
                        f"http://localhost:{server_ref.port}",
                    }
                    if origin not in allowed_origins:
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden_origin"})
                        return False
                return True

            def _check_token(self, query: Dict[str, List[str]]) -> bool:
                token = (query.get("t") or [""])[0] or (self.headers.get("X-MSCode-Token") or "")
                if not token or not hmac.compare_digest(token, server_ref.token):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "invalid_token"})
                    return False
                return True

            def _send_json(self, status: int, body: Dict[str, Any]) -> None:
                raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if not self._check_host_and_origin():
                    return
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query)
                if not self._check_token(query):
                    return

                if parsed.path in ("/", "/index.html"):
                    html = server_ref._viewer_html
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(html)
                    return

                if parsed.path == "/health":
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "v": PROTOCOL_VERSION,
                            "ok": True,
                            "mode": server_ref.mode,
                            "stopped": server_ref._stopped,
                        },
                    )
                    return

                if parsed.path == "/stream":
                    self._handle_sse()
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

            def _handle_sse(self) -> None:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()

                client = server_ref._register_client()
                try:
                    while not client.closed:
                        try:
                            chunk = client.q.get(timeout=5.0)
                        except queue.Empty:
                            try:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                            except OSError:
                                break
                            continue
                        if chunk is None:
                            break
                        try:
                            self.wfile.write(chunk)
                            self.wfile.flush()
                        except OSError:
                            break
                finally:
                    server_ref._unregister_client(client)

            def do_POST(self) -> None:
                if not self._check_host_and_origin():
                    return
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query)
                if not self._check_token(query):
                    return

                if parsed.path != "/event":
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                    return

                try:
                    length = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_length"})
                    return

                if length <= 0 or length > MAX_EVENT_BODY_BYTES:
                    self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "body_too_large"})
                    return

                raw = self.rfile.read(length)
                try:
                    msg = json.loads(raw.decode("utf-8"))
                except Exception:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_json"})
                    return

                if not isinstance(msg, dict) or msg.get("v") != PROTOCOL_VERSION:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_protocol"})
                    return

                server_ref._handle_incoming_message(msg)
                self._send_json(HTTPStatus.OK, {"v": PROTOCOL_VERSION, "ok": True})

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.port = int(self._httpd.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}/?t={self.token}"
        self._start_time = time.monotonic()
        self._last_heartbeat = self._start_time

        self._server_thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="mscode-display-http",
            daemon=True,
        )
        self._server_thread.start()

        self._flush_thread = threading.Thread(
            target=self._flush_loop,
            name="mscode-display-flush",
            daemon=True,
        )
        self._flush_thread.start()

        if not self.no_watchdog:
            self._watchdog_thread = threading.Thread(
                target=self._watchdog_loop,
                name="mscode-display-watchdog",
                daemon=True,
            )
            self._watchdog_thread.start()

        atexit.register(self._on_process_exit)
        self._write_handshake()
        return self.url

    def _write_handshake(self) -> None:
        handshake_path = os.environ.get("MSCODE_DISPLAY_HANDSHAKE_FILE")
        if not handshake_path:
            return
        payload = {
            "v": PROTOCOL_VERSION,
            "url": self.url,
            "port": self.port,
            "pid": os.getpid(),
            "mode": self.mode,
            "title": self.title,
        }
        tmp_path = f"{handshake_path}.tmp.{os.getpid()}"
        try:
            Path(handshake_path).parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
            os.replace(tmp_path, handshake_path)
        except OSError:
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                pass

    def _format_sse(self, message: Dict[str, Any]) -> bytes:
        data = json.dumps(message, separators=(",", ":"))
        return f"data: {data}\n\n".encode("utf-8")

    def _register_client(self) -> _ClientStream:
        client = _ClientStream()
        with self._lock:
            self._client_connected_once = True
            self._last_heartbeat = time.monotonic()
            self._clients.append(client)
            hello = {
                "v": PROTOCOL_VERSION,
                "t": "hello",
                "mode": self.mode,
                "title": self.title,
                "maxDpr": self.max_dpr,
                "maxFps": self.max_fps,
            }
            client.push(self._format_sse(hello))
            if self._snapshot_ops:
                client.push(
                    self._format_sse(
                        {"v": PROTOCOL_VERSION, "t": "ops", "ops": list(self._snapshot_ops)}
                    )
                )
            for frame in self._frames:
                client.push(self._format_sse(frame))
            if self._bye_sent:
                client.push(self._format_sse({"v": PROTOCOL_VERSION, "t": "bye"}))
        self._client_connected_event.set()
        return client

    def _unregister_client(self, client: _ClientStream) -> None:
        client.close()
        with self._lock:
            if client in self._clients:
                self._clients.remove(client)

    def _broadcast(self, message: Dict[str, Any], droppable: bool = False) -> None:
        if self.headless_sink:
            return
        payload = self._format_sse(message)
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            client.push(payload, droppable=droppable)

    def add_event_listener(self, fn: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            self._event_listeners.append(fn)

    def _handle_incoming_message(self, msg: Dict[str, Any]) -> None:
        mtype = msg.get("t")
        now = time.monotonic()
        with self._lock:
            self._last_heartbeat = now

        if mtype == "heartbeat":
            return

        if mtype == "closed":
            self._stop_requested.set()
            self._wake_prompts(None)
            self._dispatch_to_listeners(msg)
            return

        if mtype == "control":
            action = msg.get("action")
            if action == "stop":
                self._stop_requested.set()
                self._wake_prompts(None)
            elif action == "pause":
                self._paused = True
            elif action == "resume":
                self._paused = False
            elif action == "speed":
                try:
                    val = float(msg.get("value", 1.0))
                    self._speed_multiplier = max(0.1, min(100.0, val))
                except (TypeError, ValueError):
                    pass
            self._dispatch_to_listeners(msg)
            return

        if mtype == "prompt_response":
            req_id = str(msg.get("id") or "")
            with self._lock:
                self._prompt_results[req_id] = msg.get("value")
                ev = self._prompt_events.get(req_id)
                if ev:
                    ev.set()
            return

        if mtype == "event":
            self._dispatch_to_listeners(msg)

    def _dispatch_to_listeners(self, msg: Dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._event_listeners)
        for fn in listeners:
            try:
                fn(msg)
            except Exception:
                pass

    def _wake_prompts(self, default_val: Any) -> None:
        with self._lock:
            for req_id, ev in self._prompt_events.items():
                self._prompt_results.setdefault(req_id, default_val)
                ev.set()

    def push_op(self, op: Dict[str, Any]) -> None:
        if op.get("op") != "canvas":
            self.wait_for_initial_client()
        with self._lock:
            if op.get("op") == "clear":
                self._snapshot_ops.clear()
                self._pending_ops.clear()
            self._snapshot_ops.append(op)
            if len(self._snapshot_ops) > 50000:
                # Cap retained op history on long-running loops
                self._snapshot_ops = self._snapshot_ops[-30000:]
            self._pending_ops.append(op)
            now = time.monotonic()
            should_flush = (now - self._last_flush) >= self._flush_interval and len(self._pending_ops) >= 32
        if should_flush:
            self.flush()

    def flush(self) -> None:
        with self._lock:
            if not self._pending_ops:
                return
            batch = self._pending_ops
            self._pending_ops = []
            self._last_flush = time.monotonic()
        self._broadcast({"v": PROTOCOL_VERSION, "t": "ops", "ops": batch}, droppable=False)

    def send_frame(
        self,
        png_base64: str,
        width: int,
        height: int,
        label: str = "",
        svg_text: Optional[str] = None,
        frame_id: Optional[str] = None,
    ) -> None:
        msg: Dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "t": "frame",
            "id": frame_id or f"f{len(self._frames) + 1}",
            "mime": "image/png",
            "data": png_base64,
            "width": width,
            "height": height,
            "label": label,
        }
        if svg_text and len(svg_text) <= 2_000_000:
            msg["svg"] = svg_text
        with self._lock:
            self._frames.append(msg)
            if len(self._frames) > 40:
                self._frames = self._frames[-40:]
        self._broadcast(msg, droppable=True)

    def set_title(self, title: str) -> None:
        self.title = str(title)
        self._broadcast({"v": PROTOCOL_VERSION, "t": "title", "title": self.title})

    def clear(self) -> None:
        with self._lock:
            self._snapshot_ops.clear()
            self._pending_ops.clear()
            self._frames.clear()
        self._broadcast({"v": PROTOCOL_VERSION, "t": "clear"})

    def request_prompt(
        self,
        title: str,
        prompt: str,
        kind: str = "string",
        default: Any = None,
        minval: Optional[float] = None,
        maxval: Optional[float] = None,
        timeout: float = 300.0,
    ) -> Any:
        if self.headless_sink:
            return default
        req_id = secrets.token_hex(8)
        ev = threading.Event()
        with self._lock:
            self._prompt_events[req_id] = ev
        self.flush()
        self._broadcast(
            {
                "v": PROTOCOL_VERSION,
                "t": "prompt",
                "id": req_id,
                "title": title,
                "prompt": prompt,
                "kind": kind,
                "default": default,
                "minval": minval,
                "maxval": maxval,
            }
        )
        ev.wait(timeout=timeout)
        with self._lock:
            self._prompt_events.pop(req_id, None)
            return self._prompt_results.pop(req_id, None)

    def _flush_loop(self) -> None:
        while not self._stopped:
            time.sleep(self._flush_interval)
            self.flush()

    def _watchdog_loop(self) -> None:
        while not self._stopped:
            time.sleep(1.0)
            now = time.monotonic()
            with self._lock:
                connected = self._client_connected_once
                last_hb = self._last_heartbeat
                started = self._start_time
            if connected:
                if (now - last_hb) > HEARTBEAT_TIMEOUT_SEC:
                    self._stop_requested.set()
                    self._wake_prompts(None)
                    self.stop(send_bye=False)
                    os._exit(0)
            else:
                if (now - started) > INITIAL_CLIENT_GRACE_SEC and not self._bye_sent:
                    # Client never opened modal; don't hang forever if user closed immediately
                    self._stop_requested.set()
                    self._wake_prompts(None)

    def send_bye(self) -> None:
        self.flush()
        with self._lock:
            if self._bye_sent:
                return
            self._bye_sent = True
        self._broadcast({"v": PROTOCOL_VERSION, "t": "bye"})

    def _on_process_exit(self) -> None:
        if self._stopped:
            return
        # Fast-exiting scripts (matplotlib plt.show(), PIL Image.show(), short turtle
        # without done()) reach EOF before the host finishes polling the handshake
        # and attaching the viewer SSE stream. Wait for the first client so the
        # viewer reliably receives hello + frames/ops + bye.
        if (
            not self.headless_sink
            and self._interactive_session
            and not self._client_connected_event.is_set()
            and not self._stop_requested.is_set()
        ):
            self._client_connected_event.wait(timeout=15.0)
        self.send_bye()
        # Brief grace period so connected SSE clients receive final batch + bye
        # before the socket closes.
        if not self.headless_sink and self._client_connected_event.is_set():
            deadline = time.monotonic() + 0.5
            min_until = time.monotonic() + 0.15
            while time.monotonic() < deadline:
                with self._lock:
                    has_clients = bool(self._clients)
                if not has_clients and time.monotonic() >= min_until:
                    break
                time.sleep(0.05)
        self.stop(send_bye=False)

    def stop(self, send_bye: bool = True) -> None:
        if send_bye:
            self.send_bye()
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            clients = list(self._clients)
        for c in clients:
            c.close()
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass


_SHARED_SERVER: Optional[DisplayServer] = None
_SHARED_LOCK = threading.Lock()


def get_server(mode: str = "turtle", title: Optional[str] = None) -> DisplayServer:
    """Return the process-wide DisplayServer, starting it lazily on first use."""
    global _SHARED_SERVER
    with _SHARED_LOCK:
        if _SHARED_SERVER is None or _SHARED_SERVER._stopped:
            script_title = title or os.environ.get("MSCODE_DISPLAY_TITLE") or "Python Display"
            _SHARED_SERVER = DisplayServer(mode=mode, title=script_title)
            _SHARED_SERVER.start()
        elif mode == "gallery" and _SHARED_SERVER.mode != "gallery":
            _SHARED_SERVER.mode = "gallery"
        return _SHARED_SERVER


__all__ = [
    "DisplayServer",
    "PROTOCOL_VERSION",
    "get_server",
]
