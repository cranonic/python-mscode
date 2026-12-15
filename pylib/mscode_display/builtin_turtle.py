"""Pure-Python built-in Turtle fallback backed by mscode_display.fake_tk.

Used automatically when the platform's Python install (e.g. minimal Termux or Alpine
without python-tkinter) does not ship stdlib turtle.py on disk.
"""

from __future__ import annotations

import math
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from mscode_display.fake_tk import (
    ALL,
    Canvas,
    PhotoImage,
    Tk,
    _ask_float,
    _ask_string,
    _get_scheduler,
)


class Terminator(Exception):
    """Raised when the Turtle graphics window is closed."""


class TurtleGraphicsError(Exception):
    """Raised for invalid turtle graphics parameters."""


class Vec2D(tuple):
    """A 2-dimensional vector class, compatible with stdlib turtle.Vec2D."""

    def __new__(cls, x: float, y: float) -> "Vec2D":
        return tuple.__new__(cls, (float(x), float(y)))

    def __add__(self, other: Tuple[float, float]) -> "Vec2D":
        return Vec2D(self[0] + other[0], self[1] + other[1])

    def __mul__(self, other: Any) -> Any:
        if isinstance(other, Vec2D):
            return self[0] * other[0] + self[1] * other[1]
        return Vec2D(self[0] * other, self[1] * other)

    def __rmul__(self, other: float) -> "Vec2D":
        if isinstance(other, (int, float)):
            return Vec2D(self[0] * other, self[1] * other)
        return NotImplemented

    def __sub__(self, other: Tuple[float, float]) -> "Vec2D":
        return Vec2D(self[0] - other[0], self[1] - other[1])

    def __neg__(self) -> "Vec2D":
        return Vec2D(-self[0], -self[1])

    def __abs__(self) -> float:
        return math.hypot(self[0], self[1])

    def rotate(self, angle: float) -> "Vec2D":
        perp = Vec2D(-self[1], self[0])
        rad = math.radians(angle)
        c, s = math.cos(rad), math.sin(rad)
        return Vec2D(self[0] * c + perp[0] * s, self[1] * c + perp[1] * s)

    def __repr__(self) -> str:
        return f"({self[0]:.2f},{self[1]:.2f})"


class Shape:
    """Data structure modeling turtle cursor shapes."""

    def __init__(self, type_: str, data: Any = None) -> None:
        self._type = type_
        if type_ == "polygon":
            if isinstance(data, list):
                data = tuple(data)
            self._data: Any = data
        elif type_ == "compound":
            self._data = []
        else:
            self._data = data

    def addcomponent(self, poly: Sequence[Tuple[float, float]], fill: str, outline: Optional[str] = None) -> None:
        if self._type != "compound":
            raise TurtleGraphicsError("Cannot add component to non-compound shape")
        self._data.append((tuple(poly), fill, outline if outline is not None else fill))


_DEFAULT_SHAPES: Dict[str, Tuple[Tuple[float, float], ...]] = {
    "classic": ((0, 0), (-5, -9), (0, -7), (5, -9)),
    "arrow": ((-10, 0), (10, 0), (0, 10)),
    "turtle": (
        (0, 16), (-2, 14), (-1, 10), (-4, 7), (-7, 9), (-9, 8), (-6, 5), (-7, 1),
        (-5, -3), (-8, -6), (-6, -8), (-4, -5), (0, -7), (4, -5), (6, -8), (8, -6),
        (5, -3), (7, 1), (6, 5), (9, 8), (7, 9), (4, 7), (1, 10), (2, 14),
    ),
    "circle": tuple(
        (round(10 * math.cos(math.radians(a)), 2), round(10 * math.sin(math.radians(a)), 2))
        for a in range(0, 360, 20)
    ),
    "square": ((10, -10), (10, 10), (-10, 10), (-10, -10)),
    "triangle": ((10, -5.77), (0, 11.55), (-10, -5.77)),
    "blank": ((0, 0),),
}


def _color_str(args: Tuple[Any, ...], colormode: float) -> str:
    if len(args) == 1:
        val = args[0]
        if isinstance(val, str):
            return val
        if isinstance(val, (tuple, list)) and len(val) == 3:
            args = tuple(val)
        else:
            return str(val)
    if len(args) == 3:
        r, g, b = args
        if colormode == 1.0:
            ri = max(0, min(255, int(round(float(r) * 255))))
            gi = max(0, min(255, int(round(float(g) * 255))))
            bi = max(0, min(255, int(round(float(b) * 255))))
        else:
            ri = max(0, min(255, int(round(float(r)))))
            gi = max(0, min(255, int(round(float(g)))))
            bi = max(0, min(255, int(round(float(b)))))
        return f"#{ri:02x}{gi:02x}{bi:02x}"
    raise TurtleGraphicsError(f"bad color arguments: {args!r}")


class _Screen:
    _instance: Optional["_Screen"] = None

    def __init__(self) -> None:
        self._root = Tk()
        self._width = 800
        self._height = 600
        self.canvwidth = self._width
        self.canvheight = self._height
        self._bg = "white"
        self._bgpicname = "nopic"
        self._bgpic_id: Optional[int] = None
        self._mode = "standard"
        self._colormode: float = 1.0
        self._tracer_n = 1
        self._delay_ms = 10
        self._draw_count = 0
        self._shapes: Dict[str, Shape] = {
            name: Shape("polygon", pts) for name, pts in _DEFAULT_SHAPES.items()
        }
        self._turtles: List["Turtle"] = []
        self._world: Optional[Tuple[float, float, float, float]] = None
        self.cv = Canvas(self._root, width=self._width, height=self._height, bg=self._bg)
        self.cv.configure(scrollregion=(-self._width / 2, -self._height / 2, self._width / 2, self._height / 2))

    def _to_canvas(self, x: float, y: float) -> Tuple[float, float]:
        if self._world is not None:
            llx, lly, urx, ury = self._world
            sx = self._width / max(1e-9, urx - llx)
            sy = self._height / max(1e-9, ury - lly)
            cx = (x - llx) * sx - self._width / 2.0
            cy = self._height / 2.0 - (y - lly) * sy
            return (cx, cy)
        return (float(x), -float(y))

    def _from_canvas(self, cx: float, cy: float) -> Tuple[float, float]:
        if self._world is not None:
            llx, lly, urx, ury = self._world
            sx = (urx - llx) / max(1e-9, self._width)
            sy = (ury - lly) / max(1e-9, self._height)
            return (llx + (cx + self._width / 2.0) * sx, lly + (self._height / 2.0 - cy) * sy)
        return (float(cx), -float(cy))

    def _tick(self, delay_scale: float = 1.0) -> None:
        self._draw_count += 1
        if self._tracer_n > 0 and self._draw_count % self._tracer_n == 0:
            self.update()
            if self._delay_ms > 0 and delay_scale > 0:
                sched = _get_scheduler()
                speed_mul = max(0.1, sched._server.speed_multiplier)
                secs = (self._delay_ms * delay_scale / 1000.0) / speed_mul
                if secs > 0.001:
                    sched.sleep_with_events(min(secs, 0.25))

    def bgcolor(self, *args: Any) -> Any:
        if not args:
            return self._bg
        self._bg = _color_str(args, self._colormode)
        self.cv.configure(bg=self._bg)
        return None

    def title(self, titlestring: str) -> None:
        self._root.title(str(titlestring))

    def setup(
        self,
        width: Union[int, float] = 800,
        height: Union[int, float] = 600,
        startx: Optional[int] = None,
        starty: Optional[int] = None,
    ) -> None:
        if isinstance(width, float) and 0 < width <= 1.0:
            width = int(round(1080 * width))
        if isinstance(height, float) and 0 < height <= 1.0:
            height = int(round(1080 * height))
        self._width = max(100, int(width))
        self._height = max(100, int(height))
        self.canvwidth = self._width
        self.canvheight = self._height
        self.cv.configure(
            width=self._width,
            height=self._height,
            scrollregion=(-self._width / 2, -self._height / 2, self._width / 2, self._height / 2),
        )

    def screensize(self, canvwidth: Optional[int] = None, canvheight: Optional[int] = None, bg: Optional[str] = None) -> Tuple[int, int]:
        if canvwidth is not None and canvheight is not None:
            self.setup(canvwidth, canvheight)
        if bg is not None:
            self.bgcolor(bg)
        return (self._width, self._height)

    def window_width(self) -> int:
        return self._width

    def window_height(self) -> int:
        return self._height

    def getcanvas(self) -> Canvas:
        return self.cv

    def mode(self, mode: Optional[str] = None) -> str:
        if mode is None:
            return self._mode
        m = str(mode).lower()
        if m not in ("standard", "logo", "world"):
            raise TurtleGraphicsError(f"There is no mode {mode!r}")
        if m != self._mode:
            self._mode = m
            if m != "world":
                self._world = None
            for t in list(self._turtles):
                t._apply_screen_mode(m)
        return self._mode

    def bgpic(self, picname: Optional[str] = None) -> str:
        if picname is None:
            return self._bgpicname
        if picname == "nopic":
            if self._bgpic_id is not None:
                self.cv.delete(self._bgpic_id)
                self._bgpic_id = None
            self._bgpicname = "nopic"
            return self._bgpicname
        img = PhotoImage(file=str(picname))
        if self._bgpic_id is not None:
            self.cv.delete(self._bgpic_id)
        self._bgpic_id = self.cv.create_image(0, 0, image=img)
        self.cv.tag_lower(self._bgpic_id)
        self._bgpicname = str(picname)
        return self._bgpicname

    def setworldcoordinates(self, llx: float, lly: float, urx: float, ury: float) -> None:
        self._mode = "world"
        self._world = (float(llx), float(lly), float(urx), float(ury))

    def colormode(self, cmode: Optional[Union[int, float]] = None) -> float:
        if cmode is None:
            return self._colormode
        if cmode in (1, 1.0):
            self._colormode = 1.0
        elif cmode in (255, 255.0):
            self._colormode = 255.0
        else:
            raise TurtleGraphicsError("colormode must be 1.0 or 255")
        return self._colormode

    def tracer(self, n: Optional[int] = None, delay: Optional[int] = None) -> int:
        if n is None:
            return self._tracer_n
        self._tracer_n = max(0, int(n))
        if delay is not None:
            self._delay_ms = max(0, int(delay))
        return self._tracer_n

    def delay(self, delay: Optional[int] = None) -> int:
        if delay is None:
            return self._delay_ms
        self._delay_ms = max(0, int(delay))
        return self._delay_ms

    def update(self) -> None:
        self._root.update()

    def clear(self) -> None:
        self.cv.delete(ALL)
        for t in list(self._turtles):
            t._items.clear()
            t._cursor_id = None
        self._bg = "white"
        self.cv.configure(bg=self._bg)
        self.update()

    clearscreen = clear

    def reset(self) -> None:
        self.clear()
        for t in list(self._turtles):
            t.reset()

    resetscreen = reset

    def register_shape(self, name: str, shape: Any = None) -> None:
        if isinstance(shape, Shape):
            self._shapes[name] = shape
        elif isinstance(shape, (tuple, list)):
            self._shapes[name] = Shape("polygon", tuple(shape))

    addshape = register_shape

    def getshapes(self) -> List[str]:
        return sorted(self._shapes.keys())

    def turtles(self) -> List["Turtle"]:
        return list(self._turtles)

    def listen(self, xdummy: Any = None, ydummy: Any = None) -> None:
        pass

    def onkey(self, fun: Optional[Callable[[], Any]], key: Optional[str] = None) -> None:
        seq = f"<KeyRelease-{key}>" if key else "<KeyRelease>"
        if fun is None:
            self.cv.unbind(seq)
        else:
            self.cv.bind(seq, lambda _ev: fun())

    onkeyrelease = onkey

    def onkeypress(self, fun: Optional[Callable[[], Any]], key: Optional[str] = None) -> None:
        seq = f"<KeyPress-{key}>" if key else "<KeyPress>"
        if fun is None:
            self.cv.unbind(seq)
        else:
            self.cv.bind(seq, lambda _ev: fun())

    def onscreenclick(self, fun: Optional[Callable[[float, float], Any]], btn: int = 1, add: Any = None) -> None:
        seq = f"<Button-{btn}>"
        if fun is None:
            self.cv.unbind(seq)
        else:
            def _handler(ev: Any) -> None:
                x, y = self._from_canvas(self.cv.canvasx(ev.x), self.cv.canvasy(ev.y))
                fun(x, y)
            self.cv.bind(seq, _handler, add=add)

    onclick = onscreenclick

    def ontimer(self, fun: Callable[[], Any], t: int = 0) -> None:
        self._root.after(max(0, int(t)), fun)

    def textinput(self, title: str, prompt: str) -> Optional[str]:
        return _ask_string(title, prompt)

    def numinput(
        self,
        title: str,
        prompt: str,
        default: Optional[float] = None,
        minval: Optional[float] = None,
        maxval: Optional[float] = None,
    ) -> Optional[float]:
        return _ask_float(title, prompt, initialvalue=default, minvalue=minval, maxvalue=maxval)

    def mainloop(self) -> None:
        self.update()
        self._root.mainloop()

    done = mainloop

    def bye(self) -> None:
        self._root.destroy()
        _Screen._instance = None

    def exitonclick(self) -> None:
        self.onscreenclick(lambda _x, _y: self.bye())
        self.mainloop()


def Screen() -> _Screen:
    if _Screen._instance is None or _Screen._instance._root._destroyed:
        _Screen._instance = _Screen()
    return _Screen._instance


_SPEED_MAP = {"fastest": 0, "fast": 10, "normal": 6, "slow": 3, "slowest": 1}


class Tbuffer:
    """Minimal circular undo buffer compatible with stdlib turtle.Tbuffer."""

    def __init__(self, bufsize: int = 10) -> None:
        self.bufsize = max(0, int(bufsize))
        self.buffer: List[Any] = []

    def reset(self, bufsize: Optional[int] = None) -> None:
        if bufsize is not None:
            self.bufsize = max(0, int(bufsize))
        self.buffer.clear()

    def push(self, item: Any) -> None:
        if self.bufsize <= 0:
            return
        self.buffer.append(item)
        if len(self.buffer) > self.bufsize:
            self.buffer.pop(0)

    def pop(self) -> Any:
        return self.buffer.pop() if self.buffer else None

    def nr_of_items(self) -> int:
        return len(self.buffer)


class RawTurtle:
    """Full-featured pure-Python Turtle backed by fake_tk.Canvas."""

    DEFAULT_MODE = "standard"
    DEFAULT_ANGLEOFFSET = 0
    DEFAULT_ANGLEORIENT = 1
    START_ORIENTATION = {
        "standard": Vec2D(1.0, 0.0),
        "world": Vec2D(1.0, 0.0),
        "logo": Vec2D(0.0, 1.0),
    }
    screens: List[_Screen] = []

    def __init__(
        self,
        canvas: Optional[Any] = None,
        shape: str = "classic",
        undobuffersize: int = 1000,
        visible: bool = True,
        screen: Optional[_Screen] = None,
    ) -> None:
        if screen is not None:
            self.screen = screen
        elif isinstance(canvas, _Screen):
            self.screen = canvas
        else:
            self.screen = Screen()
        if self.screen not in RawTurtle.screens:
            RawTurtle.screens.append(self.screen)
        self._x = 0.0
        self._y = 0.0
        self._heading = 90.0 if self.screen._mode == "logo" else 0.0
        self._angle_factor = 1.0  # 1.0 = degrees, 180/pi = radians
        self._angle_orient = -1.0 if self.screen._mode == "logo" else 1.0
        self._angle_offset = 90.0 if self.screen._mode == "logo" else 0.0
        self._pendown = True
        self._pensize = 1.0
        self._pencolor = "black"
        self._fillcolor = "black"
        self._speed = 3
        self._visible = bool(visible)
        self._shape_name = shape if shape in self.screen._shapes else "classic"
        self._resizemode = "noresize"
        self._stretch_wid = 1.0
        self._stretch_len = 1.0
        self._shearfactor = 0.0
        self._outline = 1.0
        self._tilt = 0.0
        self._filling = False
        self._fill_points: List[Tuple[float, float]] = []
        self._poly_recording = False
        self._poly_points: List[Tuple[float, float]] = []
        self._items: List[int] = []
        self._undobuffersize = max(0, int(undobuffersize)) if undobuffersize is not None else 0
        self._stamps: Dict[int, int] = {}
        self._stamp_seq = 0
        self._cursor_id: Optional[int] = None
        self._cursor_bindings: Dict[str, List[Callable[..., Any]]] = {}
        if self not in self.screen._turtles:
            self.screen._turtles.append(self)
        self._update_cursor()

    def _apply_screen_mode(self, mode: str) -> None:
        if mode == "logo":
            self._angle_orient = -1.0
            self._angle_offset = 90.0
            self._heading = 90.0
        else:
            self._angle_orient = 1.0
            self._angle_offset = 0.0
            self._heading = 0.0
        self._update_cursor()

    def _delay_factor(self) -> float:
        if self._speed == 0:
            return 0.0
        return max(0.05, (11 - min(10, self._speed)) * 0.25)

    def _transformed_shape_points(self) -> Tuple[Tuple[float, float], ...]:
        shp = self.screen._shapes.get(self._shape_name)
        if shp and shp._type == "compound" and shp._data:
            pts = shp._data[0][0]
        elif shp and shp._type == "polygon" and shp._data:
            pts = shp._data
        else:
            pts = _DEFAULT_SHAPES["classic"]
        auto_scale = max(1.0, self._pensize / 2.0) if self._resizemode == "auto" else 1.0
        sw = self._stretch_wid * auto_scale
        sl = self._stretch_len * auto_scale
        sh = self._shearfactor
        rad = math.radians(self._heading + self._tilt - 90.0)
        c, s = math.cos(rad), math.sin(rad)
        transformed: List[Tuple[float, float]] = []
        for px, py in pts:
            sx = px * sw + py * sh * sl
            sy = py * sl
            rx = sx * c - sy * s
            ry = sx * s + sy * c
            transformed.append((rx, ry))
        return tuple(transformed)

    def _cursor_coords(self) -> List[float]:
        cx, cy = self.screen._to_canvas(self._x, self._y)
        out: List[float] = []
        for rx, ry in self._transformed_shape_points():
            out.extend((cx + rx, cy - ry))
        return out

    def _reapply_cursor_bindings(self) -> None:
        if self._cursor_id is None:
            return
        for seq, handlers in self._cursor_bindings.items():
            for idx, fn in enumerate(handlers):
                self.screen.cv.tag_bind(self._cursor_id, seq, fn, add=(idx > 0))

    def _update_cursor(self) -> None:
        if not self._visible:
            if self._cursor_id is not None:
                self.screen.cv.delete(self._cursor_id)
                self._cursor_id = None
            return
        coords = self._cursor_coords()
        if len(coords) < 4:
            if self._cursor_id is not None:
                self.screen.cv.delete(self._cursor_id)
                self._cursor_id = None
            return
        if self._cursor_id is None:
            self._cursor_id = self.screen.cv.create_polygon(
                *coords,
                fill=self._fillcolor,
                outline=self._pencolor,
                width=self._outline,
            )
            self._reapply_cursor_bindings()
        else:
            self.screen.cv.coords(self._cursor_id, *coords)
            self.screen.cv.itemconfigure(
                self._cursor_id,
                fill=self._fillcolor,
                outline=self._pencolor,
                width=self._outline,
            )

    def _move_to(self, nx: float, ny: float, draw: bool = True) -> None:
        ox, oy = self._x, self._y
        tx, ty = float(nx), float(ny)
        dist = math.hypot(tx - ox, ty - oy)
        sched = _get_scheduler()
        can_animate = (
            self.screen._tracer_n > 0
            and self._speed > 0
            and sched._server.interactive_session
            and dist > 1.0
        )

        if can_animate:
            steps = max(1, min(18, int(round(dist / max(2.5, self._speed * 2.5)))))
            x0, y0 = self.screen._to_canvas(ox, oy)
            iid: Optional[int] = None
            if draw and self._pendown:
                iid = self.screen.cv.create_line(
                    x0, y0, x0, y0,
                    fill=self._pencolor,
                    width=self._pensize,
                    capstyle="round",
                )
                self._items.append(iid)
            step_delay = max(0.0, self._delay_factor() / max(1, steps))
            for k in range(1, steps + 1):
                if sched._destroyed or sched._server.stop_requested:
                    break
                frac = k / steps
                self._x = ox + (tx - ox) * frac
                self._y = oy + (ty - oy) * frac
                if iid is not None:
                    cx, cy = self.screen._to_canvas(self._x, self._y)
                    self.screen.cv.coords(iid, x0, y0, cx, cy)
                self._update_cursor()
                self.screen._tick(step_delay)
            self._x, self._y = tx, ty
            if iid is not None:
                x1, y1 = self.screen._to_canvas(tx, ty)
                self.screen.cv.coords(iid, x0, y0, x1, y1)
        else:
            self._x = tx
            self._y = ty
            if draw and self._pendown:
                x0, y0 = self.screen._to_canvas(ox, oy)
                x1, y1 = self.screen._to_canvas(self._x, self._y)
                iid = self.screen.cv.create_line(
                    x0, y0, x1, y1,
                    fill=self._pencolor,
                    width=self._pensize,
                    capstyle="round",
                )
                self._items.append(iid)
            self._update_cursor()
            self.screen._tick(self._delay_factor())

        if self._filling:
            self._fill_points.append((self._x, self._y))
        if self._poly_recording:
            self._poly_points.append((self._x, self._y))

    # ── Motion ──
    def forward(self, distance: float) -> None:
        rad = math.radians(self._heading)
        self._move_to(self._x + float(distance) * math.cos(rad), self._y + float(distance) * math.sin(rad))

    fd = forward

    def backward(self, distance: float) -> None:
        self.forward(-float(distance))

    bk = back = backward

    def right(self, angle: float) -> None:
        self._heading = (self._heading - float(angle) * self._angle_factor) % 360.0
        self._update_cursor()
        if self._speed > 0:
            self.screen._tick(self._delay_factor() * 0.2)

    rt = right

    def left(self, angle: float) -> None:
        self._heading = (self._heading + float(angle) * self._angle_factor) % 360.0
        self._update_cursor()
        if self._speed > 0:
            self.screen._tick(self._delay_factor() * 0.2)

    lt = left

    def goto(self, x: Union[float, Tuple[float, float]], y: Optional[float] = None) -> None:
        if y is None and isinstance(x, (tuple, list)):
            nx, ny = float(x[0]), float(x[1])
        else:
            nx, ny = float(x), float(y if y is not None else self._y)
        self._move_to(nx, ny)

    setpos = setposition = goto

    def teleport(self, x: Optional[float] = None, y: Optional[float] = None) -> None:
        nx = self._x if x is None else float(x)
        ny = self._y if y is None else float(y)
        self._move_to(nx, ny, draw=False)

    def setx(self, x: float) -> None:
        self._move_to(float(x), self._y)

    def sety(self, y: float) -> None:
        self._move_to(self._x, float(y))

    def setheading(self, to_angle: float) -> None:
        self._heading = (self._angle_offset + self._angle_orient * float(to_angle) * self._angle_factor) % 360.0
        self._update_cursor()

    seth = setheading

    def home(self) -> None:
        self.goto(0.0, 0.0)
        self.setheading(0.0)

    def circle(self, radius: float, extent: Optional[float] = None, steps: Optional[int] = None) -> None:
        r = float(radius)
        ext = 360.0 if extent is None else float(extent) * self._angle_factor
        if steps is None:
            frac = abs(ext) / 360.0
            steps = max(4, int(round(min(11 + abs(r) / 6.0, 59.0) * frac)))
        w = ext / steps
        w2 = 0.5 * w
        l = 2.0 * r * math.sin(math.radians(w2))
        if r < 0:
            l, w, w2 = -l, -w, -w2
        self._heading = (self._heading + w2) % 360.0
        for _ in range(steps):
            self.forward(l)
            self._heading = (self._heading + w) % 360.0
        self._heading = (self._heading - w2) % 360.0
        self._update_cursor()

    def dot(self, size: Optional[float] = None, *color: Any) -> None:
        d = float(size) if size is not None else max(self._pensize + 4.0, 2.0 * self._pensize)
        col = _color_str(color, self.screen._colormode) if color else self._pencolor
        cx, cy = self.screen._to_canvas(self._x, self._y)
        r = d / 2.0
        iid = self.screen.cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, outline=col)
        self._items.append(iid)
        self.screen._tick(0.0)

    def stamp(self) -> int:
        self._stamp_seq += 1
        sid = self._stamp_seq
        coords = self._cursor_coords()
        iid = self.screen.cv.create_polygon(
            *coords,
            fill=self._fillcolor,
            outline=self._pencolor,
            width=self._outline,
        )
        self._stamps[sid] = iid
        self._items.append(iid)
        return sid

    def clearstamp(self, stampid: int) -> None:
        iid = self._stamps.pop(stampid, None)
        if iid is not None:
            self.screen.cv.delete(iid)

    def clearstamps(self, n: Optional[int] = None) -> None:
        keys = list(self._stamps.keys())
        if n is None:
            to_del = keys
        elif n > 0:
            to_del = keys[:n]
        else:
            to_del = keys[n:]
        for k in to_del:
            self.clearstamp(k)

    def speed(self, speed: Any = None) -> int:
        if speed is None:
            return self._speed
        if isinstance(speed, str):
            self._speed = _SPEED_MAP.get(speed.lower(), 6)
        else:
            val = float(speed)
            if val < 0.5 or val >= 10.5:
                self._speed = 0
            else:
                self._speed = max(1, min(10, int(round(val))))
        return self._speed

    # ── State inspection ──
    def position(self) -> Vec2D:
        return Vec2D(self._x, self._y)

    pos = position

    def xcor(self) -> float:
        return self._x

    def ycor(self) -> float:
        return self._y

    def heading(self) -> float:
        deg = (self._angle_orient * (self._heading - self._angle_offset)) % 360.0
        return deg / self._angle_factor

    def towards(self, x: Union[float, Tuple[float, float]], y: Optional[float] = None) -> float:
        if y is None and isinstance(x, (tuple, list)):
            tx, ty = float(x[0]), float(x[1])
        else:
            tx, ty = float(x), float(y or 0.0)
        deg = math.degrees(math.atan2(ty - self._y, tx - self._x))
        deg = (self._angle_orient * (deg - self._angle_offset)) % 360.0
        return deg / self._angle_factor

    def distance(self, x: Union[float, Tuple[float, float], "RawTurtle"], y: Optional[float] = None) -> float:
        if isinstance(x, RawTurtle):
            tx, ty = x._x, x._y
        elif y is None and isinstance(x, (tuple, list)):
            tx, ty = float(x[0]), float(x[1])
        else:
            tx, ty = float(x), float(y or 0.0)
        return math.hypot(tx - self._x, ty - self._y)

    def degrees(self, fullcircle: float = 360.0) -> None:
        self._angle_factor = 360.0 / float(fullcircle)

    def radians(self) -> None:
        self._angle_factor = 180.0 / math.pi

    # ── Pen control ──
    def pendown(self) -> None:
        self._pendown = True

    pd = down = pendown

    def penup(self) -> None:
        self._pendown = False

    pu = up = penup

    def isdown(self) -> bool:
        return self._pendown

    def pensize(self, width: Optional[float] = None) -> float:
        if width is None:
            return self._pensize
        self._pensize = max(0.5, float(width))
        return self._pensize

    width = pensize

    def pencolor(self, *args: Any) -> Any:
        if not args:
            return self._pencolor
        self._pencolor = _color_str(args, self.screen._colormode)
        self._update_cursor()
        return None

    def fillcolor(self, *args: Any) -> Any:
        if not args:
            return self._fillcolor
        self._fillcolor = _color_str(args, self.screen._colormode)
        self._update_cursor()
        return None

    def color(self, *args: Any) -> Any:
        if not args:
            return (self._pencolor, self._fillcolor)
        if len(args) == 1:
            c = _color_str(args, self.screen._colormode)
            self._pencolor = c
            self._fillcolor = c
        elif len(args) == 2:
            self._pencolor = _color_str((args[0],), self.screen._colormode)
            self._fillcolor = _color_str((args[1],), self.screen._colormode)
        elif len(args) == 3:
            c = _color_str(args, self.screen._colormode)
            self._pencolor = c
            self._fillcolor = c
        self._update_cursor()
        return None

    def filling(self) -> bool:
        return self._filling

    def begin_fill(self) -> None:
        self._filling = True
        self._fill_points = [(self._x, self._y)]

    def end_fill(self) -> None:
        if self._filling and len(self._fill_points) >= 3:
            coords: List[float] = []
            for px, py in self._fill_points:
                cx, cy = self.screen._to_canvas(px, py)
                coords.extend((cx, cy))
            iid = self.screen.cv.create_polygon(*coords, fill=self._fillcolor, outline="")
            self._items.append(iid)
        self._filling = False
        self._fill_points = []
        self._update_cursor()
        self.screen._tick(0.0)

    def write(
        self,
        arg: Any,
        move: bool = False,
        align: str = "left",
        font: Tuple[Any, ...] = ("Arial", 12, "normal"),
    ) -> None:
        cx, cy = self.screen._to_canvas(self._x, self._y)
        anchor_map = {"left": "sw", "center": "s", "right": "se"}
        iid = self.screen.cv.create_text(
            cx,
            cy,
            text=str(arg),
            fill=self._pencolor,
            anchor=anchor_map.get(str(align).lower(), "sw"),
            font=font,
        )
        self._items.append(iid)
        self.screen._tick(0.0)

    # ── Visibility & appearance ──
    def hideturtle(self) -> None:
        self._visible = False
        self._update_cursor()

    ht = hideturtle

    def showturtle(self) -> None:
        self._visible = True
        self._update_cursor()

    st = showturtle

    def isvisible(self) -> bool:
        return self._visible

    def shape(self, name: Optional[str] = None) -> str:
        if name is None:
            return self._shape_name
        if name not in self.screen._shapes:
            raise TurtleGraphicsError(f"There is no shape named {name!r}")
        self._shape_name = name
        self._update_cursor()
        return self._shape_name

    def shapesize(
        self,
        stretch_wid: Optional[float] = None,
        stretch_len: Optional[float] = None,
        outline: Optional[float] = None,
    ) -> Tuple[float, float, float]:
        if stretch_wid is not None:
            self._stretch_wid = float(stretch_wid)
        if stretch_len is not None:
            self._stretch_len = float(stretch_len)
        if outline is not None:
            self._outline = float(outline)
        self._update_cursor()
        return (self._stretch_wid, self._stretch_len, self._outline)

    turtlesize = shapesize

    def tilt(self, angle: float) -> None:
        self._tilt = (self._tilt + float(angle) * self._angle_factor) % 360.0
        self._update_cursor()

    def settiltangle(self, angle: float) -> None:
        self._tilt = (float(angle) * self._angle_factor) % 360.0
        self._update_cursor()

    def tiltangle(self, angle: Optional[float] = None) -> float:
        if angle is not None:
            self.settiltangle(angle)
        return self._tilt / self._angle_factor

    def resizemode(self, rmode: Optional[str] = None) -> str:
        if rmode is None:
            return self._resizemode
        m = str(rmode).lower()
        if m not in ("auto", "user", "noresize"):
            raise TurtleGraphicsError(f"Unknown resizemode: {rmode!r}")
        self._resizemode = m
        self._update_cursor()
        return self._resizemode

    def shearfactor(self, shear: Optional[float] = None) -> float:
        if shear is not None:
            self._shearfactor = float(shear)
            self._update_cursor()
        return self._shearfactor

    def shapetransform(
        self,
        t11: Optional[float] = None,
        t12: Optional[float] = None,
        t21: Optional[float] = None,
        t22: Optional[float] = None,
    ) -> Tuple[float, float, float, float]:
        if t11 is not None or t12 is not None or t21 is not None or t22 is not None:
            if t11 is not None:
                self._stretch_len = float(t11)
            if t22 is not None:
                self._stretch_wid = float(t22)
            if t12 is not None and self._stretch_len != 0:
                self._shearfactor = float(t12) / self._stretch_len
            self._update_cursor()
        rad = math.radians(self._tilt)
        c, s = math.cos(rad), math.sin(rad)
        sl, sw, sh = self._stretch_len, self._stretch_wid, self._shearfactor
        return (
            sl * c,
            sl * sh * c - sw * s,
            sl * s,
            sl * sh * s + sw * c,
        )

    def get_shapepoly(self) -> Optional[Tuple[Tuple[float, float], ...]]:
        pts = self._transformed_shape_points()
        return pts if pts else None

    def pen(self, pen: Optional[Dict[str, Any]] = None, **pendict: Any) -> Dict[str, Any]:
        merged: Dict[str, Any] = {}
        if isinstance(pen, dict):
            merged.update(pen)
        merged.update(pendict)
        if merged:
            if "shown" in merged:
                if merged["shown"]:
                    self.showturtle()
                else:
                    self.hideturtle()
            if "pendown" in merged:
                self._pendown = bool(merged["pendown"])
            if "pencolor" in merged:
                self.pencolor(merged["pencolor"])
            if "fillcolor" in merged:
                self.fillcolor(merged["fillcolor"])
            if "pensize" in merged:
                self.pensize(merged["pensize"])
            if "speed" in merged:
                self.speed(merged["speed"])
            if "resizemode" in merged:
                self.resizemode(merged["resizemode"])
            if "stretchfactor" in merged:
                sf = merged["stretchfactor"]
                self.shapesize(stretch_wid=sf[0], stretch_len=sf[1])
            if "shearfactor" in merged:
                self.shearfactor(merged["shearfactor"])
            if "outline" in merged:
                self.shapesize(outline=merged["outline"])
            if "tilt" in merged:
                self.settiltangle(merged["tilt"])
        return {
            "shown": self._visible,
            "pendown": self._pendown,
            "pencolor": self._pencolor,
            "fillcolor": self._fillcolor,
            "pensize": self._pensize,
            "speed": self._speed,
            "resizemode": self._resizemode,
            "stretchfactor": (self._stretch_wid, self._stretch_len),
            "shearfactor": self._shearfactor,
            "outline": self._outline,
            "tilt": self._tilt,
        }

    def setundobuffer(self, size: Optional[int]) -> None:
        self._undobuffersize = 0 if size is None else max(0, int(size))
        if self._undobuffersize == 0:
            self._items.clear()
        elif len(self._items) > self._undobuffersize:
            self._items = self._items[-self._undobuffersize:]

    def undobufferentries(self) -> int:
        if self._undobuffersize <= 0:
            return 0
        return min(len(self._items), self._undobuffersize)

    def _bind_cursor_event(
        self,
        seq: str,
        fun: Optional[Callable[[float, float], Any]],
        add: Any = None,
    ) -> None:
        if fun is None:
            self._cursor_bindings.pop(seq, None)
            if self._cursor_id is not None:
                self.screen.cv.tag_unbind(self._cursor_id, seq)
            return

        def _handler(ev: Any) -> None:
            x, y = self.screen._from_canvas(
                self.screen.cv.canvasx(ev.x),
                self.screen.cv.canvasy(ev.y),
            )
            fun(x, y)

        if add:
            self._cursor_bindings.setdefault(seq, []).append(_handler)
        else:
            self._cursor_bindings[seq] = [_handler]
        if self._cursor_id is not None:
            self.screen.cv.tag_bind(self._cursor_id, seq, _handler, add=add)

    def onclick(self, fun: Optional[Callable[[float, float], Any]], btn: int = 1, add: Any = None) -> None:
        self._bind_cursor_event(f"<Button-{btn}>", fun, add=add)

    def onrelease(self, fun: Optional[Callable[[float, float], Any]], btn: int = 1, add: Any = None) -> None:
        self._bind_cursor_event(f"<ButtonRelease-{btn}>", fun, add=add)

    def ondrag(self, fun: Optional[Callable[[float, float], Any]], btn: int = 1, add: Any = None) -> None:
        self._bind_cursor_event(f"<B{btn}-Motion>", fun, add=add)

    def clear(self) -> None:
        for iid in self._items:
            self.screen.cv.delete(iid)
        self._items.clear()
        self._stamps.clear()
        self.screen.update()

    def reset(self) -> None:
        self.clear()
        self._x = 0.0
        self._y = 0.0
        self._heading = 90.0 if self.screen._mode == "logo" else 0.0
        self._pendown = True
        self._pensize = 1.0
        self._pencolor = "black"
        self._fillcolor = "black"
        self._filling = False
        self._fill_points = []
        self._visible = True
        self._update_cursor()

    def undo(self) -> None:
        if self._items:
            iid = self._items.pop()
            self.screen.cv.delete(iid)
            self.screen.update()

    def begin_poly(self) -> None:
        self._poly_recording = True
        self._poly_points = [(self._x, self._y)]

    def end_poly(self) -> None:
        self._poly_recording = False

    def get_poly(self) -> Tuple[Tuple[float, float], ...]:
        return tuple(self._poly_points)

    def getscreen(self) -> _Screen:
        return self.screen

    def getturtle(self) -> "RawTurtle":
        return self

    getpen = getturtle

    def clone(self) -> "Turtle":
        t = Turtle(shape=self._shape_name, undobuffersize=self._undobuffersize, visible=self._visible)
        t._x, t._y, t._heading = self._x, self._y, self._heading
        t._pencolor, t._fillcolor, t._pensize = self._pencolor, self._fillcolor, self._pensize
        t._speed = self._speed
        t._resizemode = self._resizemode
        t._stretch_wid, t._stretch_len, t._outline = self._stretch_wid, self._stretch_len, self._outline
        t._shearfactor, t._tilt = self._shearfactor, self._tilt
        t._update_cursor()
        return t


class Turtle(RawTurtle):
    def __init__(self, shape: str = "classic", undobuffersize: int = 1000, visible: bool = True) -> None:
        super().__init__(screen=Screen(), shape=shape, undobuffersize=undobuffersize, visible=visible)


Pen = Turtle
RawPen = RawTurtle
TurtleScreen = _Screen
TurtleScreenBase = _Screen
ScrolledCanvas = Canvas
TNavigator = RawTurtle
TPen = RawTurtle

_DEFAULT_TURTLE: Optional[Turtle] = None


def _get_pen() -> Turtle:
    global _DEFAULT_TURTLE
    scr = Screen()
    if _DEFAULT_TURTLE is None or _DEFAULT_TURTLE.screen is not scr:
        _DEFAULT_TURTLE = Turtle()
    return _DEFAULT_TURTLE


# ── Module-level convenience functions (matching stdlib turtle) ──
def forward(d: float) -> None: _get_pen().forward(d)
def fd(d: float) -> None: _get_pen().fd(d)
def backward(d: float) -> None: _get_pen().backward(d)
def bk(d: float) -> None: _get_pen().bk(d)
def back(d: float) -> None: _get_pen().back(d)
def right(a: float) -> None: _get_pen().right(a)
def rt(a: float) -> None: _get_pen().rt(a)
def left(a: float) -> None: _get_pen().left(a)
def lt(a: float) -> None: _get_pen().lt(a)
def goto(x: Any, y: Optional[float] = None) -> None: _get_pen().goto(x, y)
def setpos(x: Any, y: Optional[float] = None) -> None: _get_pen().setpos(x, y)
def setposition(x: Any, y: Optional[float] = None) -> None: _get_pen().setposition(x, y)
def teleport(x: Optional[float] = None, y: Optional[float] = None) -> None: _get_pen().teleport(x, y)
def setx(x: float) -> None: _get_pen().setx(x)
def sety(y: float) -> None: _get_pen().sety(y)
def setheading(a: float) -> None: _get_pen().setheading(a)
def seth(a: float) -> None: _get_pen().seth(a)
def home() -> None: _get_pen().home()
def circle(r: float, extent: Optional[float] = None, steps: Optional[int] = None) -> None: _get_pen().circle(r, extent, steps)
def dot(size: Optional[float] = None, *color: Any) -> None: _get_pen().dot(size, *color)
def stamp() -> int: return _get_pen().stamp()
def clearstamp(sid: int) -> None: _get_pen().clearstamp(sid)
def clearstamps(n: Optional[int] = None) -> None: _get_pen().clearstamps(n)
def speed(s: Any = None) -> int: return _get_pen().speed(s)
def position() -> Vec2D: return _get_pen().position()
def pos() -> Vec2D: return _get_pen().pos()
def xcor() -> float: return _get_pen().xcor()
def ycor() -> float: return _get_pen().ycor()
def heading() -> float: return _get_pen().heading()
def towards(x: Any, y: Optional[float] = None) -> float: return _get_pen().towards(x, y)
def distance(x: Any, y: Optional[float] = None) -> float: return _get_pen().distance(x, y)
def degrees(fullcircle: float = 360.0) -> None: _get_pen().degrees(fullcircle)
def radians() -> None: _get_pen().radians()
def pendown() -> None: _get_pen().pendown()
def pd() -> None: _get_pen().pd()
def down() -> None: _get_pen().down()
def penup() -> None: _get_pen().penup()
def pu() -> None: _get_pen().pu()
def up() -> None: _get_pen().up()
def isdown() -> bool: return _get_pen().isdown()
def pensize(w: Optional[float] = None) -> float: return _get_pen().pensize(w)
def width(w: Optional[float] = None) -> float: return _get_pen().width(w)
def pencolor(*args: Any) -> Any: return _get_pen().pencolor(*args)
def fillcolor(*args: Any) -> Any: return _get_pen().fillcolor(*args)
def color(*args: Any) -> Any: return _get_pen().color(*args)
def filling() -> bool: return _get_pen().filling()
def begin_fill() -> None: _get_pen().begin_fill()
def end_fill() -> None: _get_pen().end_fill()
def write(arg: Any, move: bool = False, align: str = "left", font: Tuple[Any, ...] = ("Arial", 12, "normal")) -> None: _get_pen().write(arg, move, align, font)
def hideturtle() -> None: _get_pen().hideturtle()
def ht() -> None: _get_pen().ht()
def showturtle() -> None: _get_pen().showturtle()
def st() -> None: _get_pen().st()
def isvisible() -> bool: return _get_pen().isvisible()
def shape(name: Optional[str] = None) -> str: return _get_pen().shape(name)
def shapesize(w: Optional[float] = None, l: Optional[float] = None, o: Optional[float] = None) -> Tuple[float, float, float]: return _get_pen().shapesize(w, l, o)
def turtlesize(w: Optional[float] = None, l: Optional[float] = None, o: Optional[float] = None) -> Tuple[float, float, float]: return _get_pen().turtlesize(w, l, o)
def resizemode(rmode: Optional[str] = None) -> str: return _get_pen().resizemode(rmode)
def shearfactor(shear: Optional[float] = None) -> float: return _get_pen().shearfactor(shear)
def shapetransform(t11: Optional[float] = None, t12: Optional[float] = None, t21: Optional[float] = None, t22: Optional[float] = None) -> Tuple[float, float, float, float]: return _get_pen().shapetransform(t11, t12, t21, t22)
def get_shapepoly() -> Optional[Tuple[Tuple[float, float], ...]]: return _get_pen().get_shapepoly()
def tilt(angle: float) -> None: _get_pen().tilt(angle)
def settiltangle(angle: float) -> None: _get_pen().settiltangle(angle)
def tiltangle(angle: Optional[float] = None) -> float: return _get_pen().tiltangle(angle)
def pen(pen_dict: Optional[Dict[str, Any]] = None, **pendict: Any) -> Dict[str, Any]: return _get_pen().pen(pen_dict, **pendict)
def setundobuffer(size: Optional[int]) -> None: _get_pen().setundobuffer(size)
def undobufferentries() -> int: return _get_pen().undobufferentries()
def onclick(fun: Any, btn: int = 1, add: Any = None) -> None: _get_pen().onclick(fun, btn, add)
def onrelease(fun: Any, btn: int = 1, add: Any = None) -> None: _get_pen().onrelease(fun, btn, add)
def ondrag(fun: Any, btn: int = 1, add: Any = None) -> None: _get_pen().ondrag(fun, btn, add)
def begin_poly() -> None: _get_pen().begin_poly()
def end_poly() -> None: _get_pen().end_poly()
def get_poly() -> Tuple[Tuple[float, float], ...]: return _get_pen().get_poly()
def getscreen() -> _Screen: return _get_pen().getscreen()
def getturtle() -> RawTurtle: return _get_pen().getturtle()
def getpen() -> RawTurtle: return _get_pen().getpen()
def clone() -> Turtle: return _get_pen().clone()
def clear() -> None: _get_pen().clear()
def reset() -> None: _get_pen().reset()
def undo() -> None: _get_pen().undo()
def bgcolor(*args: Any) -> Any: return Screen().bgcolor(*args)
def bgpic(picname: Optional[str] = None) -> str: return Screen().bgpic(picname)
def getcanvas() -> Canvas: return Screen().getcanvas()
def mode(m: Optional[str] = None) -> str: return Screen().mode(m)
def title(s: str) -> None: Screen().title(s)
def setup(*args: Any, **kw: Any) -> None: Screen().setup(*args, **kw)
def screensize(*args: Any, **kw: Any) -> Tuple[int, int]: return Screen().screensize(*args, **kw)
def window_width() -> int: return Screen().window_width()
def window_height() -> int: return Screen().window_height()
def setworldcoordinates(llx: float, lly: float, urx: float, ury: float) -> None: Screen().setworldcoordinates(llx, lly, urx, ury)
def colormode(c: Optional[Union[int, float]] = None) -> float: return Screen().colormode(c)
def tracer(n: Optional[int] = None, d: Optional[int] = None) -> int: return Screen().tracer(n, d)
def delay(d: Optional[int] = None) -> int: return Screen().delay(d)
def update() -> None: Screen().update()
def clearscreen() -> None: Screen().clearscreen()
def resetscreen() -> None: Screen().resetscreen()
def register_shape(name: str, shape: Any = None) -> None: Screen().register_shape(name, shape)
def addshape(name: str, shape: Any = None) -> None: Screen().addshape(name, shape)
def getshapes() -> List[str]: return Screen().getshapes()
def turtles() -> List[Turtle]: return Screen().turtles()
def listen(*args: Any) -> None: Screen().listen(*args)
def onkey(fun: Any, key: Optional[str] = None) -> None: Screen().onkey(fun, key)
def onkeyrelease(fun: Any, key: Optional[str] = None) -> None: Screen().onkeyrelease(fun, key)
def onkeypress(fun: Any, key: Optional[str] = None) -> None: Screen().onkeypress(fun, key)
def onscreenclick(fun: Any, btn: int = 1, add: Any = None) -> None: Screen().onscreenclick(fun, btn, add)
def ontimer(fun: Any, t: int = 0) -> None: Screen().ontimer(fun, t)
def textinput(t: str, p: str) -> Optional[str]: return Screen().textinput(t, p)
def numinput(t: str, p: str, default: Any = None, minval: Any = None, maxval: Any = None) -> Optional[float]: return Screen().numinput(t, p, default, minval, maxval)
def mainloop() -> None: Screen().mainloop()
def done() -> None: Screen().done()
def bye() -> None: Screen().bye()
def exitonclick() -> None: Screen().exitonclick()
