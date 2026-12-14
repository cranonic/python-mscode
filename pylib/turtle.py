"""Mono Studio turtle shim: executes unmodified stdlib turtle over headless fake_tk."""

from __future__ import annotations

import os
import sys
import sysconfig
from pathlib import Path
from typing import Optional


def _find_stdlib_turtle() -> Path:
    this_file = Path(__file__).resolve()
    candidates = []
    stdlib_dir = sysconfig.get_path("stdlib")
    if stdlib_dir:
        candidates.append(Path(stdlib_dir) / "turtle.py")
    for entry in sys.path:
        if not entry:
            continue
        p = Path(entry).resolve() / "turtle.py"
        if p != this_file and p.is_file():
            candidates.append(p)
    for c in candidates:
        if c.is_file() and c.resolve() != this_file:
            return c
    raise ImportError("Could not locate Python standard library turtle.py")


def _load_stdlib_turtle() -> None:
    if os.environ.get("MSCODE_DISPLAY_TURTLE", "web") == "off":
        # Delegate directly to stdlib turtle without fake_tk
        stdlib_turtle = _find_stdlib_turtle()
        source = stdlib_turtle.read_text(encoding="utf-8")
        code = compile(source, str(stdlib_turtle), "exec")
        exec(code, globals())
        return

    from mscode_display.fake_tk import build_fake_tkinter_modules

    fake_mods = build_fake_tkinter_modules()
    saved: dict[str, Optional[object]] = {}
    for mod_name, mod_obj in fake_mods.items():
        saved[mod_name] = sys.modules.get(mod_name)
        sys.modules[mod_name] = mod_obj

    try:
        stdlib_turtle = _find_stdlib_turtle()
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
