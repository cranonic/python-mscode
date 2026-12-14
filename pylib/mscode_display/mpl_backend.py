"""Matplotlib backend for Mono Studio Display (module://mscode_display.mpl_backend)."""

from __future__ import annotations

import base64
import io
import json
import os
import time
from pathlib import Path
from typing import Any, List

from matplotlib._pylab_helpers import Gcf
from matplotlib.backend_bases import FigureManagerBase
from matplotlib.backends.backend_agg import FigureCanvasAgg

from . import PROTOCOL_VERSION, get_server

MAX_PREVIEW_PX = 2048


class FigureCanvasMSCode(FigureCanvasAgg):
    pass


class FigureManagerMSCode(FigureManagerBase):
    def show(self) -> None:
        _render_managers([self])


FigureCanvas = FigureCanvasMSCode
FigureManager = FigureManagerMSCode


def _render_figure_to_png_and_svg(fig: Any, max_dpr: float) -> tuple[bytes, str, int, int]:
    orig_dpi = float(fig.get_dpi() or 100.0)
    w_in, h_in = fig.get_size_inches()
    target_dpi = min(orig_dpi * max(1.0, min(max_dpr, 2.5)), 220.0)
    if w_in * target_dpi > MAX_PREVIEW_PX or h_in * target_dpi > MAX_PREVIEW_PX:
        scale = min(MAX_PREVIEW_PX / max(1.0, w_in * target_dpi), MAX_PREVIEW_PX / max(1.0, h_in * target_dpi))
        target_dpi = max(48.0, target_dpi * scale)

    png_buf = io.BytesIO()
    fig.savefig(png_buf, format="png", dpi=target_dpi, bbox_inches="tight")
    png_bytes = png_buf.getvalue()

    svg_text = ""
    try:
        svg_buf = io.StringIO()
        fig.savefig(svg_buf, format="svg", bbox_inches="tight")
        raw_svg = svg_buf.getvalue()
        if len(raw_svg) <= 1_500_000:
            svg_text = raw_svg
    except Exception:
        svg_text = ""

    w_px = max(1, int(round(w_in * target_dpi)))
    h_px = max(1, int(round(h_in * target_dpi)))
    return png_bytes, svg_text, w_px, h_px


def _emit_file_handshake(files: List[str]) -> None:
    handshake_path = os.environ.get("MSCODE_DISPLAY_HANDSHAKE_FILE")
    if not handshake_path or not files:
        return
    payload = {
        "v": PROTOCOL_VERSION,
        "mode": "file",
        "files": files,
        "pid": os.getpid(),
    }
    tmp_path = f"{handshake_path}.tmp.{os.getpid()}"
    try:
        Path(handshake_path).parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp_path, handshake_path)
    except OSError:
        pass


def _render_managers(managers: List[Any]) -> None:
    if not managers:
        return
    mpl_mode = os.environ.get("MSCODE_DISPLAY_MPL", "modal")
    if mpl_mode == "off":
        return

    max_dpr = float(os.environ.get("MSCODE_DISPLAY_MAX_DPR", "2.5") or "2.5")

    if mpl_mode == "file":
        out_dir = Path(os.environ.get("MSCODE_DISPLAY_SAVE_FOLDER") or Path.home() / ".mscode" / "output")
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = int(time.time() * 1000)
        saved_files: List[str] = []
        for idx, manager in enumerate(managers, start=1):
            fig = manager.canvas.figure
            png_bytes, _, _, _ = _render_figure_to_png_and_svg(fig, max_dpr)
            out_path = out_dir / f"figure_{stamp}_{idx}.png"
            out_path.write_bytes(png_bytes)
            saved_files.append(str(out_path))
        _emit_file_handshake(saved_files)
        return

    server = get_server(mode="gallery")
    for idx, manager in enumerate(managers, start=1):
        fig = manager.canvas.figure
        label = ""
        try:
            title_obj = getattr(fig, "_suptitle", None)
            if title_obj is not None and title_obj.get_text():
                label = str(title_obj.get_text())
        except Exception:
            pass
        if not label:
            label = f"Figure {getattr(manager, 'num', idx)}"
        png_bytes, svg_text, w_px, h_px = _render_figure_to_png_and_svg(fig, max_dpr)
        b64 = base64.b64encode(png_bytes).decode("ascii")
        server.send_frame(
            png_base64=b64,
            width=w_px,
            height=h_px,
            label=label,
            svg_text=svg_text or None,
        )


def show(*args: Any, **kwargs: Any) -> None:
    managers = list(Gcf.get_all_fig_managers())
    _render_managers(managers)
    Gcf.destroy_all()
