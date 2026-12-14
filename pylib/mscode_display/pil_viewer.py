"""Pillow ImageShow viewer integration for Mono Studio Display."""

from __future__ import annotations

import base64
import io
import json
import os
import time
from pathlib import Path
from typing import Any, Optional

from . import PROTOCOL_VERSION, get_server

MAX_PREVIEW_DIM = 2048


def _downscale_copy(image: Any) -> Any:
    """Return a downscaled copy if oversized; never mutate caller's Image."""
    w, h = image.size
    if w <= MAX_PREVIEW_DIM and h <= MAX_PREVIEW_DIM:
        return image
    scale = min(MAX_PREVIEW_DIM / float(w), MAX_PREVIEW_DIM / float(h))
    new_size = (max(1, int(w * scale)), max(1, int(h * scale)))
    copy_img = image.copy()
    copy_img.thumbnail(new_size)
    return copy_img


def show_pil_image(image: Any, title: Optional[str] = None) -> int:
    mode = os.environ.get("MSCODE_DISPLAY_PILLOW", "modal")
    if mode == "off":
        return 0

    preview = _downscale_copy(image)
    buf = io.BytesIO()
    preview.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    if mode == "file":
        out_dir = Path(os.environ.get("MSCODE_DISPLAY_SAVE_FOLDER") or Path.home() / ".mscode" / "output")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"pillow_{int(time.time() * 1000)}.png"
        out_path.write_bytes(png_bytes)
        handshake_path = os.environ.get("MSCODE_DISPLAY_HANDSHAKE_FILE")
        if handshake_path:
            payload = {"v": PROTOCOL_VERSION, "mode": "file", "files": [str(out_path)], "pid": os.getpid()}
            tmp = f"{handshake_path}.tmp.{os.getpid()}"
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh)
                os.replace(tmp, handshake_path)
            except OSError:
                pass
        return 1

    server = get_server(mode="gallery")
    b64 = base64.b64encode(png_bytes).decode("ascii")
    w, h = preview.size
    server.send_frame(
        png_base64=b64,
        width=w,
        height=h,
        label=title or f"Image ({image.size[0]}x{image.size[1]})",
    )
    return 1


def register_pillow_viewer() -> bool:
    """Register Mono Studio viewer at highest priority (order=-1) in PIL.ImageShow."""
    if os.environ.get("MSCODE_DISPLAY_PILLOW", "modal") == "off":
        return False
    try:
        from PIL import ImageShow
    except Exception:
        return False

    class MSCodePillowViewer(ImageShow.Viewer):
        def get_format(self, image: Any) -> str:
            return "PNG"

        def show_image(self, image: Any, **options: Any) -> int:
            return show_pil_image(image, title=options.get("title"))

        def show(self, image: Any, **options: Any) -> int:
            return show_pil_image(image, title=options.get("title"))

    for existing in getattr(ImageShow, "_viewers", []):
        if existing.__class__.__name__ == "MSCodePillowViewer":
            return True

    ImageShow.register(MSCodePillowViewer(), order=-1)
    return True
