# Python Language for Mono Studio

Full Python language support powered by **Pyright**, plus built-in **Mono Display** (Turtle, Matplotlib, and Pillow in a native modal), **Package Profiles**, **PEP 668 Venv**, and **Python Doctor** — all running on the real Mono Studio terminal (no Pyodide, no X11, no VNC).

## Features

- **IntelliSense & Linting (Pyright):** Completions, hover docs, signature help, diagnostics, and auto-imports.
- **Mono Display Window (Turtle, Matplotlib (beta), Pillow (beta)):**
  - **Turtle Graphics:** Runs Python's standard library `turtle` module seamlessly in a multi-layer HTML5 canvas with touch tap (`onscreenclick`), on-screen keys (`onkey`), `textinput`/`numinput`, pinch pan/zoom, Pause/Speed controls, and **Save PNG / Save SVG**.
  - **Matplotlib:** `plt.show()` automatically renders figures into a zoomable multi-figure gallery (`modal` mode) or saves PNGs for the image previewer (`file` mode).
  - **Pillow:** `Image.show()` opens images directly in the gallery viewer without modifying your original `Image` object.
- **Terminal Run UX:**
  - Single **Run ↔ Stop** toolbar button (`python.run.restartBehavior`).
  - **Python: Run and Keep Interactive** (`python -i`) keeps a live `>>>` REPL with your script's variables.
  - **Clickable Tracebacks:** Tap `File "script.py", line N` in the terminal to jump straight to that line.
  - **Missing-Module Quick Action:** Detects `ModuleNotFoundError` and offers a one-tap **Install** prompt.
  - Multi-file workspace imports via `python.run.addWorkspaceToPath`.
- **Package Profiles (Alpine `apk` + `.mscode/venv`):**
  - **Data Science:** `numpy`, `pandas`, `matplotlib` (prebuilt system packages)
  - **Image:** `pillow`
  - **Crypto & Web:** `cryptography`, `lxml`
  - **Pure-Python Extras:** `requests`, `beautifulsoup4` installed into `.mscode/venv` with `--system-site-packages` (PEP 668 compatible).
- **Python Doctor (`Python: Run Doctor`):** Verifies the interpreter, dynamic linker, installed package imports, and local display server health.

## Limitations

- **`tkinter` GUI applications are not supported:** Full `tkinter` desktop apps require a display server. Direct `import tkinter` displays a clear message recommending Turtle, Matplotlib, or Pillow.
- **Native Termux scientific packages:** Until native dependency resolution lands, selecting a native profile prompts **Use Alpine for Python** for reliable prebuilt wheels.
