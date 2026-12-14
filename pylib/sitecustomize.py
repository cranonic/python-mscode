"""Automatic Mono Studio Python hooks when pylib is on PYTHONPATH."""

from __future__ import annotations

import importlib.abc
import importlib.machinery
import os
import sys
from typing import Any, Optional, Sequence

TKINTER_UNSUPPORTED_MSG = (
    "tkinter GUI needs a display server and is not supported in Mono Studio. "
    "Turtle, Matplotlib and Pillow output are supported."
)


class _MonoStudioImportHook(importlib.abc.MetaPathFinder):
    """Lightweight meta-path hook for Pillow registration & friendly tkinter notice."""

    def __init__(self) -> None:
        self._handling_pil = False
        self._handling_tk = False

    def find_spec(
        self,
        fullname: str,
        path: Optional[Sequence[str]],
        target: Any = None,
    ) -> Optional[importlib.machinery.ModuleSpec]:
        # 1. Intercept PIL.ImageShow after load to register our viewer at priority 0
        if fullname == "PIL.ImageShow" and not self._handling_pil:
            if os.environ.get("MSCODE_DISPLAY_PILLOW", "modal") != "off":
                self._handling_pil = True
                try:
                    spec = importlib.machinery.PathFinder.find_spec(fullname, path)
                    if spec and spec.loader:
                        orig_loader = spec.loader

                        class _WrappedLoader(importlib.abc.Loader):
                            def create_module(self, s: Any) -> Any:
                                return orig_loader.create_module(s) if hasattr(orig_loader, "create_module") else None

                            def exec_module(self, module: Any) -> None:
                                orig_loader.exec_module(module)
                                try:
                                    from mscode_display.pil_viewer import register_pillow_viewer
                                    register_pillow_viewer()
                                except Exception:
                                    pass

                        spec.loader = _WrappedLoader()
                        return spec
                finally:
                    self._handling_pil = False

        # 2. Friendly message if user directly imports tkinter without a display server
        if fullname == "tkinter" and not self._handling_tk and not os.environ.get("DISPLAY"):
            self._handling_tk = True
            try:
                spec = importlib.machinery.PathFinder.find_spec(fullname, path)
                if spec is None:
                    raise RuntimeError(TKINTER_UNSUPPORTED_MSG)
                # Even if tkinter exists on disk, wrap Tk.__init__ to show friendly error on TclError
                orig_loader = spec.loader
                if orig_loader is not None:
                    class _TkNoticeLoader(importlib.abc.Loader):
                        def create_module(self, s: Any) -> Any:
                            return orig_loader.create_module(s) if hasattr(orig_loader, "create_module") else None

                        def exec_module(self, module: Any) -> None:
                            try:
                                orig_loader.exec_module(module)
                            except Exception as exc:
                                raise RuntimeError(TKINTER_UNSUPPORTED_MSG) from exc
                            orig_tk = getattr(module, "Tk", None)
                            if orig_tk is not None:
                                class _GuardedTk(orig_tk):
                                    def __init__(self, *args: Any, **kwargs: Any) -> None:
                                        try:
                                            super().__init__(*args, **kwargs)
                                        except Exception as exc:
                                            raise RuntimeError(TKINTER_UNSUPPORTED_MSG) from exc
                                module.Tk = _GuardedTk

                    spec.loader = _TkNoticeLoader()
                    return spec
            finally:
                self._handling_tk = False

        return None


def _install_hooks() -> None:
    if os.environ.get("MSCODE_DISPLAY_ENABLED") != "1":
        return
    if not any(isinstance(f, _MonoStudioImportHook) for f in sys.meta_path):
        sys.meta_path.insert(0, _MonoStudioImportHook())


_install_hooks()
