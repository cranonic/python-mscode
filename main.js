import { window, lsp, commands, tasks, workspace, settings } from '@mscode/api';
import { createPythonRunner } from './src/runner.js';
import {
  PACKAGE_PROFILES,
  installPackageProfile,
  offerAlpineFallback,
  resolvePythonBackend,
} from './src/packageProfiles.js';
import { runPythonDoctor } from './src/doctor.js';

let activeRunner = null;

export function activate(context) {
  const getSetting = (key, fallback) => {
    try {
      const val = settings?.get?.(key);
      return val !== undefined ? val : fallback;
    } catch {
      return fallback;
    }
  };

  // ── 1. LSP register (Pyright)
  const registerPythonLsp = () => {
    return lsp.registerServer(['python'], {
      packages: ['python', 'nodejs', 'npm'],
      prootPackages: ['python3', 'nodejs', 'npm'],
      postInstall: ['npm install -g pyright'],
      checkCmd:
        'test -f "$PREFIX/lib/node_modules/pyright/dist/pyright-langserver.js" || test -f /usr/lib/node_modules/pyright/dist/pyright-langserver.js || which pyright-langserver',
      serverCmd: 'pyright-langserver --stdio',

      resolveOptions: (s) => ({
        signatureHelp: s['lsp.python.signatureHelp'] ?? true,
        typeCheckingMode: s['lsp.python.typeCheckingMode'] ?? 'basic',
        autoImport: s['lsp.python.autoImport'] ?? true,
      }),
    });
  };

  const lspDisposable = registerPythonLsp();
  if (lspDisposable && typeof lspDisposable.dispose === 'function') {
    context.subscriptions.push(lspDisposable);
  } else {
    context.subscriptions.push({
      dispose: () => lsp.unregisterServer(['python']),
    });
  }

  // ── 2. Status bar (Pyright + Run / Package progress spinner)
  const statusBar = window.statusBar?.registerItem?.({
    id: 'python-lsp-status',
    alignment: 'right',
    priority: 90,
    icon: 'code',
    label: '{Py}',
    when: "activeTabType == 'code' && editorLangId == 'python'",
    tooltip: 'Python Language Server & Tools',
    command: 'python.lspActions',
  });
  if (statusBar) context.subscriptions.push(statusBar);

  let currentProgress = null;

  const updateStatus = (label, options) => {
    statusBar?.update?.({
      label: options?.rawLabel ? label : `{Py} ${label}`.trim(),
      icon: options?.icon !== undefined ? options.icon : 'code',
      spin: options?.spin ?? false,
      color: options?.color,
      tooltip: options?.tooltip ?? 'Python Language Server & Tools',
    });
  };

  const setProgress = (message) => {
    currentProgress = message;
    if (message) {
      updateStatus(message, { icon: 'sync', spin: true, tooltip: message });
    } else {
      updateStatus('{Py}', { rawLabel: true, icon: 'code', spin: false });
    }
  };

  const onLspStatusChanged = (ev) => {
    if (currentProgress) return;
    const detail = ev?.detail;
    if (!detail || detail.languageId !== 'python') return;
    if (detail.state === 'starting') {
      updateStatus('Starting…', { icon: 'sync', spin: true, tooltip: 'Starting Python Language Server…' });
    } else if (detail.state === 'stopped') {
      updateStatus('Off', { icon: 'debug-stop', spin: false, tooltip: 'Python Language Server Stopped' });
    } else if (detail.state === 'error') {
      updateStatus('Error', {
        icon: 'error',
        spin: false,
        color: 'var(--ms-error, #f14c4c)',
        tooltip: detail.detail || 'Python Language Server Error',
      });
    } else {
      updateStatus('{Py}', { rawLabel: true, icon: 'code', spin: false, tooltip: detail.detail || 'Python Ready' });
    }
  };

  if (typeof globalThis.window !== 'undefined' && typeof globalThis.window.addEventListener === 'function') {
    globalThis.window.addEventListener('ms-lsp-status-changed', onLspStatusChanged);
    context.subscriptions.push({
      dispose: () => globalThis.window.removeEventListener('ms-lsp-status-changed', onLspStatusChanged),
    });
  }

  // ── 3. Runner (Terminal-only, Run ↔ Stop toggle, Display Window, Keep Interactive)
  const setRunningContext = (running) => {
    try {
      commands.executeCommand?.('setContext', 'python.isRunning', Boolean(running));
    } catch {
      // older host may not expose setContext
    }
  };
  setRunningContext(false);

  const runner = createPythonRunner({
    window,
    tasks,
    settingsApi: settings,
    workspace,
    getSetting,
    setProgress,
    onRunningStateChanged: setRunningContext,
  });
  activeRunner = runner;
  context.subscriptions.push({ dispose: () => runner.dispose() });

  // ── 4. Commands
  const startCmd = commands.registerCommand('python.startServer', async () => {
    updateStatus('Starting…', { icon: 'sync', spin: true });
    const reg = registerPythonLsp();
    if (reg && typeof reg.dispose === 'function') context.subscriptions.push(reg);
    await lsp.startServer?.('python');
    try {
      globalThis.window?.dispatchEvent?.(new CustomEvent('ms-lsp-start', { detail: { langs: ['python'] } }));
    } catch {}
    updateStatus('{Py}', { rawLabel: true, icon: 'code', spin: false });
    window.showInformationMessage?.('Python language server starting…');
  });

  const stopCmd = commands.registerCommand('python.stopServer', () => {
    lsp.stopServer?.('python');
    try {
      globalThis.window?.dispatchEvent?.(new CustomEvent('ms-lsp-stop', { detail: { langs: ['python'] } }));
    } catch {}
    updateStatus('Off', { icon: 'debug-stop', spin: false });
    window.showInformationMessage?.('Python language server stopped.');
  });

  const restartCmd = commands.registerCommand('python.restartServer', async () => {
    updateStatus('Starting…', { icon: 'sync', spin: true });
    try {
      lsp.stopServer?.('python');
      lsp.unregisterServer?.(['python']);
    } catch {}
    const reg = registerPythonLsp();
    if (reg && typeof reg.dispose === 'function') context.subscriptions.push(reg);
    await lsp.startServer?.('python');
    try {
      globalThis.window?.dispatchEvent?.(new CustomEvent('ms-lsp-restart', { detail: { langs: ['python'] } }));
    } catch {}
    updateStatus('{Py}', { rawLabel: true, icon: 'code', spin: false });
    window.showInformationMessage?.('Python language server restarting…');
  });

  const runFileCmd = commands.registerCommand('python.runFile', () => {
    return runner.runActiveFile({ forceDisplay: false, interactive: false });
  });

  const stopRunCmd = commands.registerCommand('python.stopRun', () => {
    runner.stopActiveRun();
  });

  const runDisplayCmd = commands.registerCommand('python.runInDisplay', () => {
    return runner.runActiveFile({ forceDisplay: true, interactive: false });
  });

  const runInteractiveCmd = commands.registerCommand('python.runInteractive', () => {
    return runner.runActiveFile({ forceDisplay: false, interactive: true });
  });

  const installProfileCmd = commands.registerCommand('python.installPackageProfile', async (presetId) => {
    const workspacePath = workspace?.workspaceFolders?.[0]?.uri?.replace?.(/^file:\/\//, '') || '';
    const backend = resolvePythonBackend(getSetting);

    if (typeof presetId === 'string' && presetId) {
      return installPackageProfile({
        profileId: presetId,
        window,
        tasks,
        settingsApi: settings,
        workspacePath,
        getSetting,
        setProgress,
      });
    }

    const items = PACKAGE_PROFILES.map((p) => ({
      id: p.id,
      label: p.name,
      leftIcon: 'package',
      description: `${p.sizeEstimate} — ${p.description}`,
    }));

    if (backend === 'native') {
      items.unshift({
        id: '__use_alpine__',
        label: 'Use Alpine for Python (Recommended)',
        leftIcon: 'terminal',
        description: 'Switch Python packages to Alpine apk for prebuilt NumPy, Matplotlib & Pillow',
      });
    }

    const picked = await window.showQuickPick?.(items, {
      placeHolder: `Install Python Package Profile (backend: ${backend})`,
    });
    if (!picked) return;
    if (picked.id === '__use_alpine__') {
      await offerAlpineFallback(window, settings);
      return;
    }

    return installPackageProfile({
      profileId: picked.id,
      window,
      tasks,
      settingsApi: settings,
      workspacePath,
      getSetting,
      setProgress,
    });
  });

  const doctorCmd = commands.registerCommand('python.runDoctor', () => {
    const workspacePath = workspace?.workspaceFolders?.[0]?.uri?.replace?.(/^file:\/\//, '') || '';
    return runPythonDoctor({
      window,
      tasks,
      workspacePath,
      getSetting,
      setProgress,
    });
  });

  const lspActionsCmd = commands.registerCommand('python.lspActions', async () => {
    const items = [
      runner.isRunning()
        ? { id: 'stopRun', label: 'Stop Running Python Script', leftIcon: 'debug-stop', description: 'Terminate active Python process' }
        : { id: 'run', label: 'Run Python File', leftIcon: 'play', description: 'Run active file in terminal (auto-opens Display when needed)' },
      { id: 'runDisplay', label: 'Run in Display Window', leftIcon: 'preview', description: 'Run with Turtle / Matplotlib / Pillow Display enabled' },
      { id: 'runInteractive', label: 'Run and Keep Interactive', leftIcon: 'terminal', description: 'Run with python -i and keep >>> prompt open' },
      { id: 'packages', label: 'Install Package Profiles…', leftIcon: 'package', description: 'Data Science, Image (Pillow), Crypto & Web, Pure-Python' },
      { id: 'doctor', label: 'Run Python Doctor', leftIcon: 'pulse', description: 'Check interpreter, imports, and display health' },
      { id: 'restart', label: 'Restart Python Server', leftIcon: 'refresh', description: 'Restart Pyright language server' },
      { id: 'start', label: 'Start Python Server', leftIcon: 'play', description: 'Start or resume Pyright language server' },
      { id: 'stop', label: 'Stop Python Server', leftIcon: 'debug-stop', description: 'Stop active Python language server' },
    ];

    const picked = await window.showQuickPick?.(items, {
      placeHolder: 'Python Tools & Language Server',
    });
    if (!picked) return;

    const cmdMap = {
      run: 'python.runFile',
      stopRun: 'python.stopRun',
      runDisplay: 'python.runInDisplay',
      runInteractive: 'python.runInteractive',
      packages: 'python.installPackageProfile',
      doctor: 'python.runDoctor',
      restart: 'python.restartServer',
      start: 'python.startServer',
      stop: 'python.stopServer',
    };
    const cmdId = cmdMap[picked.id];
    if (cmdId) void commands.executeCommand(cmdId);
  });

  context.subscriptions.push(
    startCmd,
    stopCmd,
    restartCmd,
    lspActionsCmd,
    runFileCmd,
    stopRunCmd,
    runDisplayCmd,
    runInteractiveCmd,
    installProfileCmd,
    doctorCmd,
  );
}

export function deactivate() {
  if (activeRunner) {
    activeRunner.dispose();
    activeRunner = null;
  }
}
