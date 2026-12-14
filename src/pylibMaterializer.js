// src/pylibMaterializer.js — Writes bundled mscode_display Python files to ${HOME:-$TMPDIR}/.mscode/pylib
// Chunked into small commands (<= 24 KB each) so Android/Linux MAX_ARG_STRLEN (128 KB) E2BIG is NEVER hit.

import { PYLIB_FILES_BASE64, PYLIB_VERSION } from './pylibFiles.js';

export const PYLIB_TARGET_EXPR = '${HOME:-${TMPDIR:-/tmp}}/.mscode/pylib';
const MAX_CHUNK_BYTES = 24576; // 24 KB per command — well below 128 KB kernel MAX_ARG_STRLEN

function buildDecodeCmd(b64Path, outPath) {
  return (
    `(base64 -d "${b64Path}" > "${outPath}" 2>/dev/null || ` +
    `python3 -c "import base64,sys;open(sys.argv[2],'wb').write(base64.b64decode(open(sys.argv[1],'r').read()))" "${b64Path}" "${outPath}" 2>/dev/null || ` +
    `python -c "import base64,sys;open(sys.argv[2],'wb').write(base64.b64decode(open(sys.argv[1],'r').read()))" "${b64Path}" "${outPath}") && ` +
    `rm -f "${b64Path}"`
  );
}

/**
 * Builds an array of small, Android-safe POSIX shell commands (each < 30 KB)
 * to write every bundled pylib file and stamp `.version` atomically.
 */
export function buildPylibSyncSteps() {
  const steps = [];
  steps.push(`PYLIB_DIR="${PYLIB_TARGET_EXPR}"; mkdir -p "$PYLIB_DIR/mscode_display"`);

  for (const [relPath, b64] of Object.entries(PYLIB_FILES_BASE64)) {
    const outPath = `$PYLIB_DIR/${relPath}`;
    if (b64.length <= MAX_CHUNK_BYTES) {
      const b64Path = `$PYLIB_DIR/${relPath}.b64`;
      steps.push(
        `PYLIB_DIR="${PYLIB_TARGET_EXPR}"; printf '%s' '${b64}' > "${b64Path}" && ${buildDecodeCmd(b64Path, outPath)}`,
      );
    } else {
      const b64Path = `$PYLIB_DIR/${relPath}.b64`;
      for (let offset = 0; offset < b64.length; offset += MAX_CHUNK_BYTES) {
        const chunk = b64.slice(offset, offset + MAX_CHUNK_BYTES);
        const redir = offset === 0 ? '>' : '>>';
        steps.push(`PYLIB_DIR="${PYLIB_TARGET_EXPR}"; printf '%s' '${chunk}' ${redir} "${b64Path}"`);
      }
      steps.push(`PYLIB_DIR="${PYLIB_TARGET_EXPR}"; ${buildDecodeCmd(b64Path, outPath)}`);
    }
  }

  steps.push(
    `PYLIB_DIR="${PYLIB_TARGET_EXPR}"; test -s "$PYLIB_DIR/turtle.py" && printf '%s' '${PYLIB_VERSION}' > "$PYLIB_DIR/.version"`,
  );

  return steps;
}

/**
 * Legacy helper returning a single string summary (used by tests); runtime uses `buildPylibSyncSteps()`.
 */
export function buildPylibSyncCommand() {
  return buildPylibSyncSteps().join('\n');
}

/**
 * Ensures `${HOME:-${TMPDIR:-/tmp}}/.mscode/pylib` is synced inside the chosen execution backend
 * using small chunked commands so Android's 128 KB `execve` arg limit is never exceeded.
 */
export async function ensurePylibInstalled(tasks, execType) {
  if (!tasks || typeof tasks.execute !== 'function') return false;

  // Fast path: already up-to-date and turtle.py is non-empty
  const checkCmd =
    `PYLIB_DIR="${PYLIB_TARGET_EXPR}"; ` +
    `[ -f "$PYLIB_DIR/.version" ] && [ "$(cat "$PYLIB_DIR/.version" 2>/dev/null)" = "${PYLIB_VERSION}" ] && [ -s "$PYLIB_DIR/turtle.py" ]`;
  const checkRes = await tasks.execute(checkCmd, () => {}, {
    cwd: '/',
    channel: false,
    execType,
  }).result;
  if (checkRes?.exitCode === 0) return true;

  const steps = buildPylibSyncSteps();
  for (const cmd of steps) {
    const res = await tasks.execute(cmd, () => {}, {
      cwd: '/',
      channel: false,
      execType,
    }).result;
    if (res?.exitCode !== 0) {
      return false;
    }
  }
  return true;
}
