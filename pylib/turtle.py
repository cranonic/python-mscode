"""Mono Studio turtle shim: runs unmodified stdlib turtle over headless fake_tk,
with an automatic pure-Python fallback when minimal Python installs (e.g. Termux/Alpine)
do not ship stdlib turtle.py on disk.
"""

from __future__ import annotations

import os
import sys
import sysconfig
from pathlib import Path
from typing import Optional


def _find_stdlib_turtle() -> Optional[Path]:
    this_file = Path(__file__).resolve()
    candidates = []
    stdlib_dir = sysconfig.get_path("stdlib")
    if stdlib_dir:
        candidates.append(Path(stdlib_dir) / "turtle.py")
    for entry in sys.path:
        if not entry:
            continue
        try:
            p = Path(entry).resolve() / "turtle.py"
        except OSError:
            continue
        if p != this_file and p.is_file():
            candidates.append(p)
    for c in candidates:
        try:
            if c.is_file() and c.resolve() != this_file:
                return c
        except OSError:
            continue
    return None


def _load_builtin_fallback() -> None:
    from mscode_display import builtin_turtle

    for name in dir(builtin_turtle):
        if name.startswith("__") and name not in ("__all__",):
            continue
        globals()[name] = getattr(builtin_turtle, name)


def _load_stdlib_turtle() -> None:
    stdlib_turtle = _find_stdlib_turtle()

    if os.environ.get("MSCODE_DISPLAY_TURTLE", "web") == "off":
        if stdlib_turtle is None:
            raise ImportError("Could not locate Python standard library turtle.py")
        source = stdlib_turtle.read_text(encoding="utf-8")
        code = compile(source, str(stdlib_turtle), "exec")
        exec(code, globals())
        return

    if stdlib_turtle is None:
        _load_builtin_fallback()
        return

    from mscode_display.fake_tk import build_fake_tkinter_modules

    fake_mods = build_fake_tkinter_modules()
    saved: dict[str, Optional[object]] = {}
    for mod_name, mod_obj in fake_mods.items():
        saved[mod_name] = sys.modules.get(mod_name)
        sys.modules[mod_name] = mod_obj

    try:
        source = stdlib_turtle.read_text(encoding="utf-8")
        code = compile(source, str(stdlib_turtle), "exec")
        exec(code, globals())
    finally:
        # Restore sys.modules so direct user `import tkinter` still hits the real/friendly guard
        for mod_name, prev in saved.items():
            if prev is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = prev  # type: ignore[assignment]


_load_stdlib_turtle()
