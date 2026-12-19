// src/packageProfiles.js — Prebuilt package profiles, PEP 668 venv, and Native PR-1 fallback gate

export const PACKAGE_PROFILES = [
  {
    id: 'data-science',
    name: 'Data Science',
    description: 'NumPy, Matplotlib (+ Pandas on Alpine)',
    sizeEstimate: '~95 MB',
    minDiskMb: 200,
    alpinePackages: ['py3-numpy', 'py3-pandas', 'py3-matplotlib'],
    optionalAlpinePackages: ['py3-scipy'],
    nativePackages: ['python-numpy', 'matplotlib'],
    importTest: 'import numpy, pandas, matplotlib; print("OK: data-science")',
    nativeImportTest: 'import numpy, matplotlib; print("OK: data-science (native)")',
  },
  {
    id: 'image',
    name: 'Image Processing (Pillow)',
    description: 'Pillow (PIL) for image manipulation and display viewer',
    sizeEstimate: '~12 MB',
    minDiskMb: 40,
    alpinePackages: ['py3-pillow'],
    optionalAlpinePackages: [],
    nativePackages: ['python-pillow'],
    importTest: 'import PIL; from PIL import Image; print("OK: image")',
  },
  {
    id: 'crypto-web',
    name: 'Crypto & Web Parsing',
    description: 'cryptography and lxml (prebuilt C/Rust wheels)',
    sizeEstimate: '~18 MB',
    minDiskMb: 60,
    alpinePackages: ['py3-cryptography', 'py3-lxml'],
    optionalAlpinePackages: [],
    nativePackages: ['python-cryptography', 'python-lxml'],
    importTest: 'import cryptography, lxml.etree; print("OK: crypto-web")',
  },
  {
    id: 'pure-python',
    name: 'Pure-Python Extras',
    description: 'requests and beautifulsoup4 installed into .mscode/venv',
    sizeEstimate: '~5 MB',
    minDiskMb: 25,
    pipPackages: ['requests', 'beautifulsoup4'],
    importTest: 'import requests, bs4; print("OK: pure-python")',
  },
];

export function getProfileById(profileId) {
  return PACKAGE_PROFILES.find((p) => p.id === profileId) || null;
}

/**
 * Resolves the active backend from:
 * 1. Explicit `python.packages.backend` (`alpine`/`proot` or `native`)
 * 2. Active session-only `.py` override via `terminalSwitch`
 * 3. Active default terminal (`terminalSwitch.getDefaultBackend()` or `terminal.defaultExecMode`)
 */
export function resolvePythonBackend(getSetting, terminalSwitch) {
  const pref = getSetting('python.packages.backend', 'auto');
  if (pref === 'alpine' || pref === 'proot') return 'proot';
  if (pref === 'native') return 'native';

  const sessionOverride = terminalSwitch?.getSessionOverride?.('.py');
  if (sessionOverride === 'native' || sessionOverride === 'proot') {
    return sessionOverride;
  }

  const switchDefault = terminalSwitch?.getDefaultBackend?.();
  if (switchDefault === 'native' || switchDefault === 'proot') {
    return switchDefault;
  }

  const defaultTerm = getSetting('terminal.defaultExecMode', getSetting('terminal.defaultBackend', 'proot'));
  return defaultTerm === 'native' ? 'native' : 'proot';
}

/**
 * Computes a stable, POSIX-safe directory expression for a project's virtualenv inside
 * executable app-private storage (`$HOME/.mscode/venvs/<slug>_<hash>`).
 *
 * Android shared storage (`/storage/emulated/0/...`, `/sdcard/...`) uses FUSE/exFAT which
 * rejects symlinks (`Errno 13: Permission denied: lib -> lib64`) and mounts `noexec`, so
 * virtualenvs MUST live under `$HOME/.mscode/venvs/` instead of inside the workspace folder.
 */
export function resolveVenvDirExpr(workspacePath) {
  const normalized = String(workspacePath || 'default').replace(/\/+$/, '') || 'default';
  const baseName = normalized.split('/').pop() || 'project';
  const slug = baseName.replace(/[^A-Za-z0-9_-]/g, '_').slice(0, 24) || 'project';
  // FNV-1a 32-bit hash for collision-free per-workspace venv isolation
  let h = 0x811c9dc5;
  for (let i = 0; i < normalized.length; i++) {
    h ^= normalized.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  const hex = (h >>> 0).toString(16).padStart(8, '0');
  return `\${HOME:-\${TMPDIR:-/tmp}}/.mscode/venvs/${slug}_${hex}`;
}

/**
 * Builds the shell command to create/verify a PEP 668 project virtualenv with `--system-site-packages`
 * inside executable app-private storage.
 */
export function buildVenvEnsureCommand(workspacePath) {
  const venvExpr = resolveVenvDirExpr(workspacePath);
  return [
    `VENV_DIR="${venvExpr}"`,
    'if [ ! -x "$VENV_DIR/bin/python" ]; then',
    '  rm -rf "$VENV_DIR"',
    '  mkdir -p "$(dirname "$VENV_DIR")"',
    '  (python3 -m venv --system-site-packages "$VENV_DIR" || python -m venv --system-site-packages "$VENV_DIR")',
    'fi',
  ].join('\n');
}

/**
 * Checks available disk space in MB on `$HOME` (returns number or null if unknown).
 */
export async function checkFreeDiskMb(tasks, execType) {
  let out = '';
  const handle = tasks.execute(
    'df -Pm "$HOME" 2>/dev/null | tail -n 1 | awk \'{print $4}\'',
    (d) => { out += d; },
    { cwd: '/', channel: false, execType },
  );
  await handle.result;
  const mb = parseInt(out.trim(), 10);
  return Number.isFinite(mb) ? mb : null;
}

/**
 * Verifies which Alpine apk package names exist in the live repository index before installing.
 */
export async function verifyAlpinePackages(tasks, packageNames) {
  const available = [];
  const missing = [];
  if (!packageNames || packageNames.length === 0) return { available, missing };

  const joined = packageNames.join(' ');
  let out = '';
  const cmd = [
    'apk update >/dev/null 2>&1 || true',
    `for pkg in ${joined}; do`,
    '  if apk info "$pkg" >/dev/null 2>&1 || apk search -x "$pkg" 2>/dev/null | grep -q "^${pkg}-"; then',
    '    echo "AVAIL:$pkg"',
    '  else',
    '    echo "MISS:$pkg"',
    '  fi',
    'done',
  ].join('\n');

  const handle = tasks.execute(cmd, (d) => { out += d; }, {
    cwd: '/',
    channel: false,
    execType: 'proot',
  });
  await handle.result;

  for (const line of out.split(/\r?\n/)) {
    if (line.startsWith('AVAIL:')) available.push(line.slice(6).trim());
    else if (line.startsWith('MISS:')) missing.push(line.slice(5).trim());
  }
  return { available, missing };
}

/**
 * Offers the Alpine per-runtime fallback when running on Native Termux (never mutates global terminal settings).
 */
export async function offerAlpineFallback(window, settingsApi) {
  const USE_BTN = 'Use Alpine for Python';
  const choice = await window.showModalDialog?.({
    title: 'Use Alpine for Python Packages',
    iconName: 'package',
    message:
      'Prebuilt scientific Python packages (NumPy, Pandas, Matplotlib, Pillow, Cryptography) are supported on Linux (Alpine).\n\n' +
      'Use Alpine for Python packages without changing your global default terminal?',
    buttons: [USE_BTN, 'Cancel'],
  });
  if (choice === USE_BTN || choice === 'alpine') {
    try {
      settingsApi?.update?.('python.packages.backend', 'alpine');
    } catch {
      // ignore if read-only
    }
    window.showInformationMessage?.('Python packages will use Alpine. Your global terminal setting was not changed.');
    return true;
  }
  return false;
}

/**
 * Installs a package profile with disk precheck, live apk index verification, Output progress, and Doctor import test.
 */
export async function installPackageProfile({
  profileId,
  requestedModule,
  window,
  tasks,
  settingsApi,
  terminalSwitch,
  workspacePath,
  getSetting,
  setProgress,
}) {
  const profile = getProfileById(profileId);
  if (!profile) {
    window.showErrorMessage?.(`Unknown Python package profile: ${profileId}`);
    return { ok: false, code: 'UNKNOWN_PROFILE' };
  }

  let backend = resolvePythonBackend(getSetting, terminalSwitch);

  // Pure-Python pip profile works in project venv on Alpine (and native when pip exists)
  if (profile.pipPackages && profile.pipPackages.length > 0) {
    return installPurePythonPackages({
      packages: profile.pipPackages,
      importTest: profile.importTest,
      label: profile.name,
      window,
      tasks,
      terminalSwitch,
      workspacePath,
      getSetting,
      setProgress,
    });
  }

  const hasNativePackages = Array.isArray(profile.nativePackages) && profile.nativePackages.length > 0;
  const nativeMissingModule = requestedModule === 'pandas' || requestedModule === 'scipy';

  // Only gate Native -> Alpine when the requested package is unavailable in Termux main (e.g. pandas/scipy)
  if (backend === 'native' && (!hasNativePackages || nativeMissingModule)) {
    const switched = await offerAlpineFallback(window, settingsApi);
    if (!switched) return { ok: false, code: 'NATIVE_GATED' };
    backend = 'proot';
  }

  const channel = 'Python Packages';
  setProgress?.(`Checking ${profile.name}…`);

  // 1. Disk-space precheck
  const freeMb = await checkFreeDiskMb(tasks, backend);
  if (freeMb !== null && freeMb < profile.minDiskMb) {
    setProgress?.(null);
    window.showErrorMessage?.(
      `Not enough free storage to install ${profile.name} (need ~${profile.minDiskMb} MB, ${freeMb} MB free).`,
    );
    return { ok: false, code: 'DISK_FULL' };
  }

  // Native Termux fast prebuilt .deb path (e.g. matplotlib, python-numpy, python-pillow)
  if (backend === 'native') {
    setProgress?.(`Installing ${profile.name} (Native)…`);
    const nativeList = profile.nativePackages;
    const installCmd = `pkg install -y ${nativeList.join(' ')}`;
    const installHandle = tasks.execute(installCmd, () => {}, {
      cwd: workspacePath || '/',
      channel,
      execType: 'native',
    });
    const installRes = await installHandle.result;
    if (installRes?.exitCode !== 0) {
      setProgress?.(null);
      window.showErrorMessage?.(`Failed to install ${profile.name} on Native. Check the "${channel}" Output panel for details.`);
      return { ok: false, code: 'INSTALL_FAILED' };
    }

    const importExpr = profile.nativeImportTest || profile.importTest;
    setProgress?.(`Verifying ${profile.name}…`);
    let testOut = '';
    const quotedImport = importExpr.replace(/'/g, `'\\''`);
    const testHandle = tasks.execute(
      `(python3 -c '${quotedImport}' || python -c '${quotedImport}')`,
      (d) => { testOut += d; },
      { cwd: workspacePath || '/', channel, execType: 'native' },
    );
    const testRes = await testHandle.result;
    setProgress?.(null);

    if (testRes?.exitCode === 0) {
      window.showInformationMessage?.(`${profile.name} installed and verified on Android (Native).`);
      return { ok: true, available: nativeList, missing: [], backend: 'native' };
    }

    window.showWarningMessage?.(
      `${profile.name} installed, but import verification reported an issue. Check the "${channel}" Output panel.`,
    );
    return { ok: false, code: 'IMPORT_FAILED', output: testOut, backend: 'native' };
  }

  // 2. Verify package names against live Alpine apk index
  const { available, missing } = await verifyAlpinePackages(tasks, profile.alpinePackages);
  if (available.length === 0) {
    setProgress?.(null);
    window.showWarningMessage?.(
      `${profile.name} packages (${profile.alpinePackages.join(', ')}) are not available on this backend or the device is offline.`,
    );
    return { ok: false, code: 'NOT_AVAILABLE' };
  }

  if (missing.length > 0) {
    window.showWarningMessage?.(
      `Some packages are not available on this backend and will be skipped: ${missing.join(', ')}`,
    );
  }

  // 3. Install via apk add with Output channel progress
  setProgress?.(`Installing ${profile.name}…`);
  const installCmd = `apk add --no-cache python3 py3-pip ${available.join(' ')}`;
  const installHandle = tasks.execute(installCmd, () => {}, {
    cwd: workspacePath || '/',
    channel,
    execType: 'proot',
  });
  const installRes = await installHandle.result;
  if (installRes?.exitCode !== 0) {
    setProgress?.(null);
    window.showErrorMessage?.(`Failed to install ${profile.name}. Check the "${channel}" Output panel for details.`);
    return { ok: false, code: 'INSTALL_FAILED' };
  }

  // 4. Verify with Doctor import test
  setProgress?.(`Verifying ${profile.name}…`);
  let testOut = '';
  const testHandle = tasks.execute(
    `python3 -c '${profile.importTest.replace(/'/g, `'\\''`)}'`,
    (d) => { testOut += d; },
    { cwd: workspacePath || '/', channel, execType: 'proot' },
  );
  const testRes = await testHandle.result;
  setProgress?.(null);

  if (testRes?.exitCode === 0) {
    window.showInformationMessage?.(`${profile.name} installed and verified.`);
    return { ok: true, available, missing, backend: 'proot' };
  }

  window.showWarningMessage?.(
    `${profile.name} installed, but import verification reported an issue. Check the "${channel}" Output panel.`,
  );
  return { ok: false, code: 'IMPORT_FAILED', output: testOut, backend: 'proot' };
}

/**
 * Installs pure-Python packages via pip into `.mscode/venv` (PEP 668 safe with --system-site-packages).
 */
export async function installPurePythonPackages({
  packages,
  importTest,
  label,
  window,
  tasks,
  terminalSwitch,
  workspacePath,
  getSetting,
  setProgress,
}) {
  const safePkgs = (packages || []).filter((p) => /^[A-Za-z0-9._\-+[\]]+$/.test(p));
  if (safePkgs.length === 0) return { ok: false, code: 'INVALID_PACKAGES' };

  const backend = resolvePythonBackend(getSetting, terminalSwitch);
  const venvMode = getSetting('python.venv.mode', 'auto');
  const channel = 'Python Packages';
  const targetWs = workspacePath || '$HOME';

  setProgress?.(`Installing ${label || safePkgs.join(', ')}…`);

  const venvExpr = resolveVenvDirExpr(targetWs);
  let cmd;
  if (venvMode === 'auto') {
    cmd = [
      buildVenvEnsureCommand(targetWs),
      `"${venvExpr}/bin/python" -m pip install --only-binary=:none: ${safePkgs.join(' ')} 2>/dev/null || "${venvExpr}/bin/python" -m pip install ${safePkgs.join(' ')}`,
    ].join('\n');
  } else if (venvMode === 'system') {
    cmd = `(python3 -m pip install --break-system-packages ${safePkgs.join(' ')} || python -m pip install --break-system-packages ${safePkgs.join(' ')})`;
  } else {
    cmd = `(python3 -m pip install ${safePkgs.join(' ')} || python -m pip install ${safePkgs.join(' ')})`;
  }

  let output = '';
  const handle = tasks.execute(
    cmd,
    (d) => { output += d; },
    { cwd: workspacePath || '/', channel, execType: backend },
  );
  const res = await handle.result;
  setProgress?.(null);

  if (res?.exitCode !== 0) {
    if (/externally-managed-environment/i.test(output)) {
      window.showErrorMessage?.(
        'PEP 668 blocked system pip install. Enable python.venv.mode = "auto" to install into app-private venv.',
      );
      return { ok: false, code: 'PEP668_BLOCKED' };
    }
    window.showErrorMessage?.(
      `Failed to install ${safePkgs.join(', ')}. See "${channel}" Output for details.`,
    );
    return { ok: false, code: 'PIP_FAILED', output };
  }

  if (importTest) {
    const pyBin = venvMode === 'auto' ? `"${venvExpr}/bin/python"` : 'python3';
    const check = tasks.execute(`${pyBin} -c '${importTest.replace(/'/g, `'\\''`)}'`, () => {}, {
      cwd: workspacePath || '/',
      channel,
      execType: backend,
    });
    await check.result;
  }

  window.showInformationMessage?.(`Installed ${label || safePkgs.join(', ')} successfully.`);
  return { ok: true };
}
