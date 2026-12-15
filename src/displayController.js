// src/displayController.js — Handshake watcher + Custom Modal host with graceful browser fallback

let shownFallbackNotice = false;

function sanitizeSaveFilename(rawName) {
  const base = String(rawName || 'output.png').split(/[\\/]/).pop() || 'output.png';
  const cleaned = base.replace(/[^A-Za-z0-9._-]/g, '_').replace(/^\.+/, '');
  return cleaned || 'output.png';
}

/**
 * Quotes a path for POSIX `sh`. Paths containing controlled shell parameter
 * expressions (`${HOME...}`, `$HOME`, `$TMPDIR`) use double quotes so the shell
 * expands them; all other literal paths use single quotes.
 */
export function buildShellPathExpr(rawPath) {
  const str = String(rawPath ?? '').replace(/\0/g, '');
  if (/\$\{?[A-Za-z_][A-Za-z0-9_]*/.test(str)) {
    return `"${str.replace(/["`\\]/g, '\\$&')}"`;
  }
  return `'${str.replace(/'/g, `'\\''`)}'`;
}

/**
 * Manages the display modal lifecycle for a single Python run.
 */
export function createDisplayController({
  window,
  tasks,
  workspacePath,
  getSetting,
  title,
  handshakePath,
  execType,
  onStopRequested,
  onDisplayOpened,
  onDisplayError,
  onDisplayWaitTimeout,
}) {
  let activeModal = null;
  let polling = true;
  let pollTimer = null;
  let disposed = false;

  const stopPolling = () => {
    polling = false;
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  };

  const saveExportedFile = async (msg) => {
    if (!msg || !msg.data) return;
    const filename = sanitizeSaveFilename(msg.filename || 'output.png');
    const relFolder = String(getSetting('python.display.saveFolder', 'workspace/.mscode/output') || 'workspace/.mscode/output');
    const baseDir = relFolder.startsWith('workspace/')
      ? `${(workspacePath || '$HOME').replace(/\/+$/, '')}/${relFolder.slice('workspace/'.length)}`
      : relFolder.startsWith('/')
        ? relFolder
        : `${(workspacePath || '$HOME').replace(/\/+$/, '')}/${relFolder}`;

    const dirExpr = buildShellPathExpr(baseDir);
    const outExpr = buildShellPathExpr(`${baseDir.replace(/\/+$/, '')}/${filename}`);
    const b64 = msg.isBase64
      ? String(msg.data)
      : (typeof btoa === 'function' ? btoa(unescape(encodeURIComponent(String(msg.data)))) : '');

    if (!b64 || !/^[A-Za-z0-9+/=\r\n]+$/.test(b64)) return;

    const cmd = [
      `OUT_DIR=${dirExpr}; OUT_FILE=${outExpr}`,
      `mkdir -p "$OUT_DIR"`,
      `printf '%s' '${b64.replace(/[\r\n]/g, '')}' | (base64 -d 2>/dev/null || python3 -c "import sys,base64;sys.stdout.buffer.write(base64.b64decode(sys.stdin.read()))") > "$OUT_FILE"`,
    ].join('\n');

    const handle = tasks.execute(cmd, () => {}, {
      cwd: workspacePath || '/',
      channel: false,
      execType,
    });
    const res = await handle.result;
    if (res?.exitCode === 0) {
      window.showInformationMessage?.(`Saved ${filename} to ${relFolder}`);
    }
  };

  const openForHandshake = (hs) => {
    if (disposed || !hs) return;

    try {
      // File fallback mode (matplotlib=file or pillow=file)
      if (hs.mode === 'file' && Array.isArray(hs.files) && hs.files.length > 0) {
        const firstFile = hs.files[0];
        if (typeof window.previewer?.open === 'function') {
          window.previewer.open(firstFile);
        } else {
          window.showInformationMessage?.(`Saved output image: ${firstFile}`);
        }
        onDisplayOpened?.(hs);
        return;
      }

      if (!hs.url) return;

      const presentation = getSetting('python.display.presentation', 'auto');
      const autoClose = getSetting('python.display.autoClose', 'never');
      const modalTitle = hs.title || title || 'Python Display';

      // Graceful fallback on older hosts without window.showCustomModal
      if (typeof window.showCustomModal !== 'function') {
        if (!shownFallbackNotice) {
          shownFallbackNotice = true;
          window.showInformationMessage?.(
            'Your Mono Studio version does not support custom display modals yet — opening Python display in Mono Browser.',
          );
        }
        window.browser?.open?.(hs.url, { title: modalTitle });
        onDisplayOpened?.(hs);
        return;
      }

      activeModal = window.showCustomModal({
        id: 'ms-python.display',
        title: modalTitle,
        iconName: 'play',
        presentation,
        size: 'large',
        url: hs.url,
        closeOnBackdrop: false,
        closeOnEscape: true,
        footerActions: [
          { id: 'stop', label: 'Stop', iconName: 'debug-stop', variant: 'danger' },
        ],
      });

      onDisplayOpened?.(hs);

      activeModal.onDidClickFooterAction((actionId) => {
        if (actionId === 'stop') {
          activeModal?.postMessage?.({ type: 'stop' });
          onStopRequested?.();
        } else if (actionId === 'close') {
          activeModal?.close?.();
        }
      });

      activeModal.onDidReceiveMessage((msg) => {
        if (!msg || typeof msg !== 'object') return;
        if (msg.type === 'title' && msg.title) {
          activeModal?.update?.({ title: String(msg.title) });
        } else if (msg.type === 'stopRequested') {
          onStopRequested?.();
        } else if (msg.type === 'requestClose') {
          activeModal?.close?.();
        } else if (msg.type === 'saveFile') {
          void saveExportedFile(msg);
        } else if (msg.type === 'finished') {
          if (autoClose === 'onSuccess') {
            activeModal?.close?.();
          } else {
            activeModal?.update?.({
              footerActions: [
                { id: 'close', label: 'Close', iconName: 'close', variant: 'secondary' },
              ],
            });
          }
        }
      });

      activeModal.onDidClose(({ reason }) => {
        activeModal = null;
        if (reason === 'user' || reason === 'back') {
          onStopRequested?.();
        }
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      onDisplayError?.(err);
      window.showErrorMessage?.(`Failed to open Python Display: ${msg}`);
    }
  };

  const startWatching = () => {
    const pathArg = buildShellPathExpr(handshakePath);
    const pollCmd = `HS_PATH=${pathArg}; [ -f "$HS_PATH" ] && cat "$HS_PATH"`;
    const startedAt = Date.now();
    let notifiedWaitTimeout = false;

    const tick = async () => {
      if (!polling || disposed) return;
      let out = '';
      try {
        const check = tasks.execute(
          pollCmd,
          (d) => { out += d; },
          { cwd: '/', channel: false, execType },
        );
        await check.result;
      } catch {
        // retry on next tick
      }
      if (!polling || disposed) return;
      const trimmed = out.trim();
      const jsonStart = trimmed.indexOf('{');
      if (jsonStart >= 0) {
        try {
          const parsed = JSON.parse(trimmed.slice(jsonStart));
          if (parsed && parsed.v === 1) {
            stopPolling();
            openForHandshake(parsed);
            return;
          }
        } catch {
          // handshake file still being written
        }
      }
      if (!notifiedWaitTimeout && Date.now() - startedAt > 8000) {
        notifiedWaitTimeout = true;
        onDisplayWaitTimeout?.();
      }
      pollTimer = setTimeout(tick, 180);
    };
    pollTimer = setTimeout(tick, 120);
  };

  return {
    startWatching,
    onProcessExit(exitCode) {
      stopPolling();
      const autoClose = getSetting('python.display.autoClose', 'never');
      const keepOpen = getSetting('python.display.keepOpenAfterExit', true);
      if (activeModal) {
        if ((autoClose === 'onSuccess' && exitCode === 0) || !keepOpen) {
          activeModal.close();
        } else {
          activeModal.update({
            footerActions: [
              { id: 'close', label: 'Close', iconName: 'close', variant: 'secondary' },
            ],
          });
        }
      }
    },
    dispose() {
      disposed = true;
      stopPolling();
      if (activeModal) {
        activeModal.close();
        activeModal = null;
      }
    },
  };
}
