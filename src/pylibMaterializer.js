// src/pylibMaterializer.js — Writes bundled mscode_display Python files to $HOME/.mscode/pylib

import { PYLIB_FILES_BASE64, PYLIB_VERSION } from './pylibFiles.js';

export const PYLIB_TARGET_EXPR = '$HOME/.mscode/pylib';

/**
 * Builds an idempotent POSIX shell snippet that writes all bundled pylib files
 * into `$HOME/.mscode/pylib` only when the version stamp differs.
 */
export function buildPylibSyncCommand() {
  const lines = [
    'PYLIB_DIR="$HOME/.mscode/pylib"',
    `PYLIB_VER="${PYLIB_VERSION}"`,
    'if [ ! -f "$PYLIB_DIR/.version" ] || [ "$(cat "$PYLIB_DIR/.version" 2>/dev/null)" != "$PYLIB_VER" ]; then',
    '  mkdir -p "$PYLIB_DIR/mscode_display"',
  ];

  for (const [relPath, b64] of Object.entries(PYLIB_FILES_BASE64)) {
    // Use python3/python or base64 -d to materialize reliably on both Alpine (busybox) and Termux
    lines.push(
      `  printf '%s' '${b64}' | (base64 -d 2>/dev/null || python3 -c "import sys,base64;sys.stdout.buffer.write(base64.b64decode(sys.stdin.read()))") > "$PYLIB_DIR/${relPath}"`,
    );
  }

  lines.push(
    '  printf "%s" "$PYLIB_VER" > "$PYLIB_DIR/.version"',
    'fi',
  );

  return lines.join('\n');
}

/**
 * Ensures `$HOME/.mscode/pylib` is synced inside the chosen execution backend.
 */
export async function ensurePylibInstalled(tasks, execType) {
  if (!tasks || typeof tasks.execute !== 'function') return false;
  const cmd = buildPylibSyncCommand();
  const handle = tasks.execute(cmd, () => {}, {
    cwd: '/',
    channel: false,
    execType,
  });
  const res = await handle.result;
  return res?.exitCode === 0;
}
