"""Headless retained-mode tkinter shim for unmodified stdlib turtle."""

from __future__ import annotations

import base64
import heapq
import itertools
import math
import time
import types
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import get_server

# Standard tkinter constants used by stdlib turtle
ALL = "all"
BOTH = "both"
BOTTOM = "bottom"
CENTER = "center"
END = "end"
LEFT = "left"
NW = "nw"
N = "n"
NE = "ne"
E = "e"
SE = "se"
S = "s"
SW = "sw"
W = "w"
NONE = "none"
NORMAL = "normal"
HIDDEN = "hidden"
DISABLED = "disabled"
ROUND = "round"
PROJECTING = "projecting"
BUTT = "butt"
MITER = "miter"
BEVEL = "bevel"
TRUE = 1
FALSE = 0
YES = 1
NO = 0
X = "x"
Y = "y"
HORIZONTAL = "horizontal"
VERTICAL = "vertical"
TOP = "top"
RIGHT = "right"
FLAT = "flat"
RAISED = "raised"
SUNKEN = "sunken"
GROOVE = "groove"
RIDGE = "ridge"
SOLID = "solid"
CURRENT = "current"
WORD = "word"
CHAR = "char"
INSERT = "insert"


class TclError(Exception):
    pass


class Event:
    def __init__(
        self,
        x: float = 0,
        y: float = 0,
        keysym: str = "",
        char: str = "",
        num: int = 1,
        widget: Any = None,
        width: int = 800,
        height: int = 600,
    ) -> None:
        self.x = x
        self.y = y
        self.keysym = keysym
        self.char = char
        self.num = num
        self.widget = widget
        self.width = width
        self.height = height
        self.state = 0


def _flatten_coords(args: Tuple[Any, ...]) -> List[float]:
    out: List[float] = []
    for a in args:
        if isinstance(a, (list, tuple)):
            out.extend(_flatten_coords(tuple(a)))
        else:
            out.append(float(a))
    return out


def _normalize_color(val: Any) -> str:
    if val is None or val == "":
        return ""
    return str(val)


def _unsupported(feature: str) -> None:
    raise NotImplementedError(
        f"'{feature}' is not supported in Mono Studio Display (headless turtle mode). "
        "See Mono Studio docs: mono-studio/extensions/python.md"
    )


class PhotoImage:
    _counter = itertools.count(1)

    def __init__(self, name: Optional[str] = None, file: Optional[str] = None, data: Any = None, **kw: Any) -> None:
        self._id = name or f"pyimage{next(self._counter)}"
        self._file = file
        self._width = int(kw.get("width", 1))
        self._height = int(kw.get("height", 1))
        self._b64 = ""
        self._mime = "image/png"
        if file:
            p = Path(file)
            if p.exists():
                raw = p.read_bytes()
                ext = p.suffix.lower()
                if ext == ".gif":
                    self._mime = "image/gif"
                elif ext in (".jpg", ".jpeg"):
                    self._mime = "image/jpeg"
                self._b64 = base64.b64encode(raw).decode("ascii")
        elif data is not None:
            if isinstance(data, bytes):
                self._b64 = base64.b64encode(data).decode("ascii")
            else:
                self._b64 = str(data)

    def __str__(self) -> str:
        return self._id

    def blank(self) -> None:
        self._b64 = ""

    def width(self) -> int:
        return int(self._width)

    def height(self) -> int:
        return int(self._height)

    def put(self, data: Any, to: Any = None) -> None:
        pass

    def to_data_url(self) -> str:
        if not self._b64:
            return ""
        if self._b64.startswith("data:"):
            return self._b64
        return f"data:{self._mime};base64,{self._b64}"


class _TkBridge:
    """Minimal tk.call shim for the tiny subset turtle touches."""

    def call(self, *args: Any) -> str:
        return ""


class _Scheduler:
    """Cooperative timer + UI event dispatcher shared by Tk/Canvas."""

    def __init__(self) -> None:
        self._timers: List[Tuple[float, int, Callable[..., Any], Tuple[Any, ...]]] = []
        self._cancelled: set[int] = set()
        self._seq = itertools.count(1)
        self._incoming: List[Dict[str, Any]] = []
        self._running = False
        self._destroyed = False
        self._canvases: List["Canvas"] = []
        self._last_frame_time = 0.0
        self._server = get_server(mode="turtle")
        self._server.add_event_listener(self._on_server_message)

    def _on_server_message(self, msg: Dict[str, Any]) -> None:
        self._incoming.append(msg)

    def register_canvas(self, cv: "Canvas") -> None:
        if cv not in self._canvases:
            self._canvases.append(cv)

    def after(self, ms: int, func: Optional[Callable[..., Any]] = None, *args: Any) -> str:
        if func is None:
            # tk.after(ms) is a blocking sleep
            self.sleep_with_events(max(0.0, float(ms) / 1000.0))
            return ""
        delay = max(0.0, float(ms) / 1000.0) / max(0.1, self._server.speed_multiplier)
        tid = next(self._seq)
        heapq.heappush(self._timers, (time.monotonic() + delay, tid, func, args))
        return f"after#{tid}"

    def after_cancel(self, ident: str) -> None:
        if isinstance(ident, str) and ident.startswith("after#"):
            try:
                self._cancelled.add(int(ident.split("#", 1)[1]))
            except ValueError:
                pass

    def drain_events(self) -> None:
        while self._incoming:
            msg = self._incoming.pop(0)
            mtype = msg.get("t")
            if mtype == "closed" or (mtype == "control" and msg.get("action") == "stop"):
                self._running = False
                self._destroyed = True
                return
            if mtype == "event":
                for cv in list(self._canvases):
                    cv._dispatch_remote_event(msg)

    def run_due_timers(self) -> None:
        now = time.monotonic()
        while self._timers and self._timers[0][0] <= now:
            _, tid, fn, args = heapq.heappop(self._timers)
            if tid in self._cancelled:
                self._cancelled.discard(tid)
                continue
            try:
                fn(*args)
            except Exception:
                raise

    def sleep_with_events(self, seconds: float) -> None:
        scaled = seconds / max(0.1, self._server.speed_multiplier)
        end = time.monotonic() + scaled
        while True:
            self.drain_events()
            if self._destroyed or self._server.stop_requested:
                return
            if self._server.paused:
                time.sleep(0.03)
                end = time.monotonic() + max(0.0, end - time.monotonic())
                continue
            self.run_due_timers()
            rem = end - time.monotonic()
            if rem <= 0:
                break
            time.sleep(min(0.016, rem))

    def step(self) -> None:
        self.drain_events()
        while self._server.paused and not self._destroyed and not self._server.stop_requested:
            time.sleep(0.03)
            self.drain_events()
        self.run_due_timers()
        had_ops = self._server.has_pending_ops()
        self._server.flush()
        if had_ops and self._server.interactive_session and not self._destroyed and not self._server.stop_requested:
            now = time.monotonic()
            min_gap = 0.014 / max(0.1, self._server.speed_multiplier)
            elapsed = now - self._last_frame_time
            if elapsed < min_gap:
                # Pass unscaled remaining seconds because sleep_with_events divides by speed_multiplier
                self.sleep_with_events((min_gap - elapsed) * max(0.1, self._server.speed_multiplier))
            self._last_frame_time = time.monotonic()

    def mainloop(self) -> None:
        if self._server.headless_sink:
            self._server.flush()
            return
        self._running = True
        self._server.flush()
        while self._running and not self._destroyed and not self._server.stop_requested:
            self.drain_events()
            if not self._running or self._destroyed or self._server.stop_requested:
                break
            if not self._server.paused:
                self.run_due_timers()
            self._server.flush()
            time.sleep(0.016)

    def quit(self) -> None:
        self._running = False

    def destroy(self) -> None:
        self._running = False
        self._destroyed = True
        self._server.send_bye()


_ACTIVE_SCHEDULER: Optional[_Scheduler] = None


def _get_scheduler() -> _Scheduler:
    global _ACTIVE_SCHEDULER
    if _ACTIVE_SCHEDULER is None or _ACTIVE_SCHEDULER._destroyed:
        _ACTIVE_SCHEDULER = _Scheduler()
    return _ACTIVE_SCHEDULER


class Misc:
    def __init__(self, master: Any = None, **kw: Any) -> None:
        self.master = master
        self._options: Dict[str, Any] = dict(kw)
        self._bindings: Dict[str, List[Callable[..., Any]]] = {}
        self.tk = _TkBridge()
        self._destroyed = False

    def configure(self, cnf: Optional[Dict[str, Any]] = None, **kw: Any) -> Any:
        if cnf is None and not kw:
            return dict(self._options)
        if isinstance(cnf, dict):
            self._options.update(cnf)
        self._options.update(kw)
        return None

    config = configure

    def cget(self, key: str) -> Any:
        return self._options.get(key, "")

    def __getitem__(self, key: str) -> Any:
        return self.cget(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.configure(**{key: value})

    def keys(self) -> List[str]:
        return list(self._options.keys())

    def pack(self, **kw: Any) -> None:
        pass

    def grid(self, **kw: Any) -> None:
        pass

    def place(self, **kw: Any) -> None:
        pass

    def grid_rowconfigure(self, index: Any, **kw: Any) -> None:
        pass

    rowconfigure = grid_rowconfigure

    def grid_columnconfigure(self, index: Any, **kw: Any) -> None:
        pass

    columnconfigure = grid_columnconfigure

    def bind(self, sequence: str, func: Optional[Callable[..., Any]] = None, add: Any = None) -> str:
        if func is None:
            return ""
        if add:
            self._bindings.setdefault(sequence, []).append(func)
        else:
            self._bindings[sequence] = [func]
        return f"bind:{sequence}"

    def unbind(self, sequence: str, funcid: Optional[str] = None) -> None:
        self._bindings.pop(sequence, None)

    def bind_all(self, sequence: str, func: Optional[Callable[..., Any]] = None, add: Any = None) -> str:
        return self.bind(sequence, func, add=add)

    def after(self, ms: int, func: Optional[Callable[..., Any]] = None, *args: Any) -> str:
        return _get_scheduler().after(ms, func, *args)

    def after_cancel(self, ident: str) -> None:
        _get_scheduler().after_cancel(ident)

    def update(self) -> None:
        _get_scheduler().step()

    def update_idletasks(self) -> None:
        _get_scheduler()._server.flush()

    def mainloop(self, n: int = 0) -> None:
        _get_scheduler().mainloop()

    def quit(self) -> None:
        _get_scheduler().quit()

    def destroy(self) -> None:
        self._destroyed = True
        for fn in self._bindings.get("<Destroy>", []):
            try:
                fn(Event(widget=self))
            except Exception:
                pass
        _get_scheduler().destroy()

    def winfo_exists(self) -> int:
        return 0 if self._destroyed else 1

    def winfo_width(self) -> int:
        return int(self._options.get("width", 800))

    def winfo_height(self) -> int:
        return int(self._options.get("height", 600))

    def winfo_reqwidth(self) -> int:
        return self.winfo_width()

    def winfo_reqheight(self) -> int:
        return self.winfo_height()

    def winfo_screenwidth(self) -> int:
        return 1080

    def winfo_screenheight(self) -> int:
        return 1920

    def winfo_toplevel(self) -> Any:
        node: Any = self
        while getattr(node, "master", None) is not None:
            node = node.master
        return node

    def winfo_rgb(self, color: str) -> Tuple[int, int, int]:
        c = str(color).strip().lower()
        if c.startswith("#"):
            h = c[1:]
            if len(h) == 3:
                h = "".join(ch * 2 for ch in h)
            if len(h) == 6:
                return (int(h[0:2], 16) * 257, int(h[2:4], 16) * 257, int(h[4:6], 16) * 257)
        named = {
            "white": (65535, 65535, 65535),
            "black": (0, 0, 0),
            "red": (65535, 0, 0),
            "green": (0, 32896, 0),
            "blue": (0, 0, 65535),
            "yellow": (65535, 65535, 0),
            "cyan": (0, 65535, 65535),
            "magenta": (65535, 0, 65535),
            "orange": (65535, 42405, 0),
            "purple": (32896, 0, 32896),
            "gray": (32896, 32896, 32896),
            "grey": (32896, 32896, 32896),
        }
        if c in named:
            return named[c]
        return (0, 0, 0)

    def focus_force(self) -> None:
        pass

    def focus_set(self) -> None:
        pass

    def lift(self, aboveThis: Any = None) -> None:
        pass

    def attributes(self, *args: Any) -> Any:
        return None


class Tk(Misc):
    def __init__(self, **kw: Any) -> None:
        opts = dict(kw)
        opts.setdefault("width", 800)
        opts.setdefault("height", 600)
        super().__init__(master=None, **opts)
        self._title = "Python Turtle Graphics"
        self._geometry = "800x600+0+0"

    def title(self, string: Optional[str] = None) -> str:
        if string is not None:
            self._title = str(string)
            _get_scheduler()._server.set_title(self._title)
        return self._title

    def geometry(self, newGeometry: Optional[str] = None) -> str:
        if newGeometry is not None:
            self._geometry = str(newGeometry)
            try:
                size_part = self._geometry.split("+")[0].split("-")[0]
                if "x" in size_part:
                    w_s, h_s = size_part.split("x", 1)
                    self._options["width"] = int(w_s)
                    self._options["height"] = int(h_s)
            except ValueError:
                pass
        return self._geometry

    def resizable(self, width: Any = None, height: Any = None) -> Tuple[int, int]:
        return (1, 1)

    def protocol(self, name: Optional[str] = None, func: Optional[Callable[..., Any]] = None) -> None:
        if name == "WM_DELETE_WINDOW" and func is not None:
            self._bindings["WM_DELETE_WINDOW"] = [func]

    wm_protocol = protocol
    wm_title = title
    wm_geometry = geometry
    wm_resizable = resizable
    wm_attributes = Misc.attributes

    def withdraw(self) -> None:
        pass

    wm_withdraw = withdraw

    def deiconify(self) -> None:
        pass

    wm_deiconify = deiconify

    def winfo_children(self) -> List[Any]:
        return []


class Toplevel(Tk):
    def __init__(self, master: Any = None, **kw: Any) -> None:
        super().__init__(**kw)
        self.master = master


class Frame(Misc):
    def __init__(self, master: Any = None, **kw: Any) -> None:
        opts = dict(kw)
        opts.setdefault("width", 800)
        opts.setdefault("height", 600)
        super().__init__(master=master, **opts)


class Scrollbar(Misc):
    def __init__(self, master: Any = None, **kw: Any) -> None:
        super().__init__(master=master, **kw)

    def set(self, first: Any, last: Any) -> None:
        pass


class Canvas(Misc):
    def __init__(self, master: Any = None, **kw: Any) -> None:
        opts = dict(kw)
        width = int(opts.pop("width", 800))
        height = int(opts.pop("height", 600))
        bg = opts.pop("bg", opts.pop("background", "white"))
        super().__init__(master=master, width=width, height=height, bg=bg, background=bg, **opts)
        self._id_seq = itertools.count(1)
        self._items: Dict[int, Dict[str, Any]] = {}
        self._order: List[int] = []
        self._item_bindings: Dict[Tuple[int, str], List[Callable[..., Any]]] = {}
        self._scrollregion: Tuple[float, float, float, float] = (-width / 2, -height / 2, width / 2, height / 2)
        self._sched = _get_scheduler()
        self._sched.register_canvas(self)
        self._emit_canvas_config()

    def _emit_canvas_config(self) -> None:
        self._sched._server.push_op(
            {
                "op": "canvas",
                "width": int(self._options.get("width", 800)),
                "height": int(self._options.get("height", 600)),
                "bg": _normalize_color(self._options.get("bg") or self._options.get("background") or "#ffffff"),
                "scrollregion": list(self._scrollregion),
            }
        )

    def configure(self, cnf: Optional[Dict[str, Any]] = None, **kw: Any) -> Any:
        res = super().configure(cnf, **kw)
        merged: Dict[str, Any] = {}
        if isinstance(cnf, dict):
            merged.update(cnf)
        merged.update(kw)
        if "bg" in merged:
            self._options["background"] = merged["bg"]
        elif "background" in merged:
            self._options["bg"] = merged["background"]
        if "scrollregion" in merged and merged["scrollregion"]:
            sr = merged["scrollregion"]
            if isinstance(sr, str):
                parts = [float(p) for p in sr.split()]
            else:
                parts = [float(p) for p in sr]
            if len(parts) == 4:
                self._scrollregion = (parts[0], parts[1], parts[2], parts[3])
        if any(k in merged for k in ("width", "height", "bg", "background", "scrollregion")):
            self._emit_canvas_config()
        return res

    config = configure

    def xview(self, *args: Any) -> Tuple[float, float]:
        return (0.0, 1.0)

    def yview(self, *args: Any) -> Tuple[float, float]:
        return (0.0, 1.0)

    def xview_moveto(self, fraction: float) -> None:
        pass

    def yview_moveto(self, fraction: float) -> None:
        pass

    def canvasx(self, screenx: float, gridspacing: Any = None) -> float:
        x0, _, x1, _ = self._scrollregion
        cx = (x0 + x1) / 2.0
        return float(screenx) - self.winfo_width() / 2.0 + cx

    def canvasy(self, screeny: float, gridspacing: Any = None) -> float:
        _, y0, _, y1 = self._scrollregion
        cy = (y0 + y1) / 2.0
        return float(screeny) - self.winfo_height() / 2.0 + cy

    def _create_item(self, kind: str, coords: List[float], kw: Dict[str, Any]) -> int:
        iid = next(self._id_seq)
        props = self._sanitize_props(kw)
        item = {"id": iid, "kind": kind, "coords": coords, "props": props}
        self._items[iid] = item
        self._order.append(iid)
        self._sched._server.push_op(
            {"op": "create", "id": iid, "kind": kind, "coords": coords, "props": props}
        )
        return iid

    def _sanitize_props(self, kw: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for k, v in kw.items():
            if k == "image" and isinstance(v, PhotoImage):
                out["imageData"] = v.to_data_url()
            elif k == "font":
                if isinstance(v, (tuple, list)):
                    out["font"] = list(v)
                else:
                    out["font"] = str(v)
            elif k in ("fill", "outline", "width", "state", "text", "anchor", "capstyle", "joinstyle", "justify", "tags", "dash"):
                if isinstance(v, (tuple, list)):
                    out[k] = list(v)
                elif v is None:
                    out[k] = ""
                else:
                    out[k] = v
        return out

    def create_line(self, *args: Any, **kw: Any) -> int:
        return self._create_item("line", _flatten_coords(args), kw)

    def create_polygon(self, *args: Any, **kw: Any) -> int:
        return self._create_item("polygon", _flatten_coords(args), kw)

    def create_oval(self, *args: Any, **kw: Any) -> int:
        return self._create_item("oval", _flatten_coords(args), kw)

    def create_rectangle(self, *args: Any, **kw: Any) -> int:
        return self._create_item("rect", _flatten_coords(args), kw)

    def create_text(self, *args: Any, **kw: Any) -> int:
        return self._create_item("text", _flatten_coords(args), kw)

    def create_image(self, *args: Any, **kw: Any) -> int:
        return self._create_item("image", _flatten_coords(args), kw)

    def create_window(self, *args: Any, **kw: Any) -> int:
        _unsupported("Canvas.create_window")
        return 0

    def postscript(self, *args: Any, **kw: Any) -> str:
        _unsupported("Canvas.postscript")
        return ""

    def coords(self, tagOrId: Any, *args: Any) -> List[float]:
        iid = int(tagOrId)
        item = self._items.get(iid)
        if item is None:
            return []
        if not args:
            return list(item["coords"])
        new_coords = _flatten_coords(args)
        item["coords"] = new_coords
        self._sched._server.push_op({"op": "coords", "id": iid, "coords": new_coords})
        return new_coords

    def itemconfigure(self, tagOrId: Any, cnf: Optional[Dict[str, Any]] = None, **kw: Any) -> Any:
        iid = int(tagOrId)
        item = self._items.get(iid)
        if item is None:
            return None
        merged: Dict[str, Any] = {}
        if isinstance(cnf, dict):
            merged.update(cnf)
        merged.update(kw)
        if not merged:
            return dict(item["props"])
        props = self._sanitize_props(merged)
        item["props"].update(props)
        self._sched._server.push_op({"op": "config", "id": iid, "props": props})
        return None

    itemconfig = itemconfigure

    def itemcget(self, tagOrId: Any, option: str) -> Any:
        iid = int(tagOrId)
        item = self._items.get(iid)
        if item is None:
            return ""
        return item["props"].get(option, "")

    def type(self, tagOrId: Any) -> Optional[str]:
        item = self._items.get(int(tagOrId))
        return item["kind"] if item else None

    def find_all(self) -> Tuple[int, ...]:
        return tuple(self._order)

    def bbox(self, *args: Any) -> Optional[Tuple[int, int, int, int]]:
        ids = list(self._order) if not args or args[0] == ALL else [int(a) for a in args if int(a) in self._items]
        xs: List[float] = []
        ys: List[float] = []
        for iid in ids:
            c = self._items[iid]["coords"]
            xs.extend(c[0::2])
            ys.extend(c[1::2])
        if not xs or not ys:
            return None
        return (int(math.floor(min(xs))), int(math.floor(min(ys))), int(math.ceil(max(xs))), int(math.ceil(max(ys))))

    def delete(self, *args: Any) -> None:
        if ALL in args:
            self._items.clear()
            self._order.clear()
            self._sched._server.push_op({"op": "clear"})
            self._emit_canvas_config()
            return
        removed: List[int] = []
        for a in args:
            try:
                iid = int(a)
            except (TypeError, ValueError):
                continue
            if iid in self._items:
                del self._items[iid]
                if iid in self._order:
                    self._order.remove(iid)
                removed.append(iid)
        if removed:
            self._sched._server.push_op({"op": "delete", "ids": removed})

    def tag_raise(self, tagOrId: Any, aboveThis: Any = None) -> None:
        try:
            iid = int(tagOrId)
        except (TypeError, ValueError):
            return
        if iid not in self._order:
            return
        self._order.remove(iid)
        if aboveThis is not None and int(aboveThis) in self._order:
            idx = self._order.index(int(aboveThis)) + 1
            self._order.insert(idx, iid)
        else:
            self._order.append(iid)
        self._sched._server.push_op({"op": "raise", "id": iid})

    lift = tag_raise

    def tag_lower(self, tagOrId: Any, belowThis: Any = None) -> None:
        try:
            iid = int(tagOrId)
        except (TypeError, ValueError):
            return
        if iid not in self._order:
            return
        self._order.remove(iid)
        if belowThis is not None and int(belowThis) in self._order:
            idx = self._order.index(int(belowThis))
            self._order.insert(idx, iid)
        else:
            self._order.insert(0, iid)
        self._sched._server.push_op({"op": "lower", "id": iid})

    def tag_bind(self, tagOrId: Any, sequence: str, func: Optional[Callable[..., Any]] = None, add: Any = None) -> str:
        if func is None:
            return ""
        try:
            iid = int(tagOrId)
        except (TypeError, ValueError):
            return ""
        key = (iid, sequence)
        if add:
            self._item_bindings.setdefault(key, []).append(func)
        else:
            self._item_bindings[key] = [func]
        return f"tagbind:{iid}:{sequence}"

    def tag_unbind(self, tagOrId: Any, sequence: str, funcid: Optional[str] = None) -> None:
        try:
            iid = int(tagOrId)
        except (TypeError, ValueError):
            return
        self._item_bindings.pop((iid, sequence), None)

    def _hit_test_items(self, cx: float, cy: float) -> Optional[int]:
        for iid in reversed(self._order):
            item = self._items.get(iid)
            if not item or item["props"].get("state") == HIDDEN:
                continue
            coords = item["coords"]
            if len(coords) < 2:
                continue
            xs = coords[0::2]
            ys = coords[1::2]
            if (min(xs) - 14) <= cx <= (max(xs) + 14) and (min(ys) - 14) <= cy <= (max(ys) + 14):
                return iid
        return None

    def _dispatch_remote_event(self, msg: Dict[str, Any]) -> None:
        kind = msg.get("kind")
        if kind == "click":
            btn = int(msg.get("button", 1))
            sx = float(msg.get("x", 0))
            sy = float(msg.get("y", 0))
            ev = Event(x=sx, y=sy, num=btn, widget=self)
            cx = self.canvasx(sx)
            cy = self.canvasy(sy)
            hit_id = self._hit_test_items(cx, cy)
            seq = f"<Button-{btn}>"
            if hit_id is not None:
                for fn in list(self._item_bindings.get((hit_id, seq), [])):
                    fn(ev)
                for fn in list(self._item_bindings.get((hit_id, f"<ButtonRelease-{btn}>"), [])):
                    fn(ev)
            for fn in list(self._bindings.get(seq, [])):
                fn(ev)
            for fn in list(self._bindings.get(f"<ButtonRelease-{btn}>", [])):
                fn(ev)
        elif kind == "move":
            btn = int(msg.get("button", 1))
            sx = float(msg.get("x", 0))
            sy = float(msg.get("y", 0))
            ev = Event(x=sx, y=sy, num=btn, widget=self)
            cx = self.canvasx(sx)
            cy = self.canvasy(sy)
            hit_id = self._hit_test_items(cx, cy)
            seq = f"<B{btn}-Motion>"
            if hit_id is not None:
                for fn in list(self._item_bindings.get((hit_id, seq), [])):
                    fn(ev)
            for fn in list(self._bindings.get(seq, [])):
                fn(ev)
        elif kind == "key":
            keysym = str(msg.get("keysym") or "")
            char = str(msg.get("char") or "")
            phase = str(msg.get("phase") or "release")
            ev = Event(keysym=keysym, char=char, widget=self)
            seqs = (
                [f"<KeyPress-{keysym}>", "<KeyPress>"]
                if phase == "press"
                else [f"<KeyRelease-{keysym}>", "<KeyRelease>"]
            )
            targets = [self, self.master, self.winfo_toplevel()]
            for target in targets:
                if target is None or not hasattr(target, "_bindings"):
                    continue
                for seq in seqs:
                    for fn in list(target._bindings.get(seq, [])):
                        fn(ev)
        elif kind == "resize":
            w = int(msg.get("width", self.winfo_width()))
            h = int(msg.get("height", self.winfo_height()))
            if w > 0 and h > 0:
                self._options["width"] = w
                self._options["height"] = h
                ev = Event(width=w, height=h, widget=self)
                for fn in list(self._bindings.get("<Configure>", [])):
                    fn(ev)


def _ask_string(title: str, prompt: str, **kw: Any) -> Optional[str]:
    res = _get_scheduler()._server.request_prompt(
        title=title,
        prompt=prompt,
        kind="string",
        default=kw.get("initialvalue"),
    )
    return None if res is None else str(res)


def _ask_float(title: str, prompt: str, **kw: Any) -> Optional[float]:
    res = _get_scheduler()._server.request_prompt(
        title=title,
        prompt=prompt,
        kind="float",
        default=kw.get("initialvalue"),
        minval=kw.get("minvalue"),
        maxval=kw.get("maxvalue"),
    )
    if res is None or res == "":
        return None
    try:
        return float(res)
    except (TypeError, ValueError):
        return None


def _ask_integer(title: str, prompt: str, **kw: Any) -> Optional[int]:
    val = _ask_float(title, prompt, **kw)
    return None if val is None else int(val)


def build_fake_tkinter_modules() -> Dict[str, types.ModuleType]:
    """Create fake tkinter + submodules for stdlib turtle loading."""
    tk_mod = types.ModuleType("tkinter")
    for name, val in globals().items():
        if not name.startswith("_") and name != "build_fake_tkinter_modules":
            setattr(tk_mod, name, val)

    sd_mod = types.ModuleType("tkinter.simpledialog")
    sd_mod.askstring = _ask_string  # type: ignore[attr-defined]
    sd_mod.askfloat = _ask_float  # type: ignore[attr-defined]
    sd_mod.askinteger = _ask_integer  # type: ignore[attr-defined]
    tk_mod.simpledialog = sd_mod  # type: ignore[attr-defined]

    font_mod = types.ModuleType("tkinter.font")
    font_mod.families = lambda: ("sans-serif", "serif", "monospace", "Arial", "Courier")  # type: ignore[attr-defined]
    tk_mod.font = font_mod  # type: ignore[attr-defined]

    return {
        "tkinter": tk_mod,
        "tkinter.simpledialog": sd_mod,
        "tkinter.font": font_mod,
    }
