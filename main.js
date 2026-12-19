import { window, lsp, commands, tasks, workspace, menus, terminalSwitch } from '@mscode/api';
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
      const cfg = workspace?.getConfiguration?.();
      const val = cfg?.get?.(key);
      return val !== undefined ? val : fallback;
    } catch {
      return fallback;
    }
  };

  const settingsApi = {
    get: getSetting,
    update: (key, value) => {
      try {
        workspace?.getConfiguration?.()?.update?.(key, value, true);
      } catch {
        // ignore if read-only
      }
    },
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
    commands,
    settingsApi,
    terminalSwitch,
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

  const runFileCmd = commands.registerCommand('python.runFile', (opts) => {
    return runner.runActiveFile({
      forceDisplay: Boolean(opts?.forceDisplay),
      interactive: Boolean(opts?.interactive),
      fromCodeRunner: Boolean(opts?.fromCodeRunner),
    });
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
    const backend = resolvePythonBackend(getSetting, terminalSwitch);

    if (typeof presetId === 'string' && presetId) {
      return installPackageProfile({
        profileId: presetId,
        window,
        tasks,
        settingsApi,
        terminalSwitch,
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
        description: 'Use Alpine apk for prebuilt NumPy, Matplotlib & Pillow without changing global terminal',
      });
    }

    const picked = await window.showQuickPick?.(items, {
      placeHolder: `Install Python Package Profile (backend: ${backend})`,
    });
    if (!picked) return;
    if (picked.id === '__use_alpine__') {
      await offerAlpineFallback(window, settingsApi);
      return;
    }

    return installPackageProfile({
      profileId: picked.id,
      window,
      tasks,
      settingsApi,
      terminalSwitch,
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
      terminalSwitch,
      workspacePath,
      getSetting,
      setProgress,
    });
  });

  const switchBackendCmd = commands.registerCommand('python.switchBackend', async () => {
    const activeBackend = resolvePythonBackend(getSetting, terminalSwitch);
    const pyOverride = terminalSwitch?.getSessionOverride?.('.py') || null;
    const pkgSetting = getSetting('python.packages.backend', 'auto');
    const items = [
      {
        id: 'native',
        label: 'Android (Native)',
        leftIcon: 'device-mobile',
        description:
          activeBackend === 'native'
            ? 'Active — Run .py files & install packages on Native Termux'
            : 'Switch .py runs & packages back to Android Native Termux',
      },
      {
        id: 'proot',
        label: 'Linux (Alpine)',
        leftIcon: 'terminal',
        description:
          activeBackend === 'proot'
            ? 'Active — Run .py files & install packages in Alpine Linux'
            : 'Switch .py runs & packages to Alpine Linux (proot)',
      },
      {
        id: 'reset',
        label: 'Follow Global Default Terminal',
        leftIcon: 'refresh',
        description:
          pyOverride || pkgSetting !== 'auto'
            ? `Clear overrides (session: ${pyOverride || 'none'}, packages: ${pkgSetting})`
            : 'Already following global terminal default',
      },
    ];

    const picked = await window.showQuickPick?.(items, {
      placeHolder: `Python Terminal Backend (current: ${activeBackend === 'native' ? 'Android Native' : 'Linux Alpine'})`,
    });
    if (!picked) return;

    if (picked.id === 'native') {
      terminalSwitch?.setSessionOverride?.('.py', 'native');
      if (pkgSetting === 'alpine' || pkgSetting === 'proot') {
        settingsApi.update('python.packages.backend', 'auto');
      }
      window.showInformationMessage?.('Python (.py) files will now run on Android (Native).');
    } else if (picked.id === 'proot') {
      terminalSwitch?.setSessionOverride?.('.py', 'proot');
      if (pkgSetting === 'native') {
        settingsApi.update('python.packages.backend', 'auto');
      }
      window.showInformationMessage?.('Python (.py) files will now run on Linux (Alpine).');
    } else if (picked.id === 'reset') {
      terminalSwitch?.clearSessionOverride?.('.py');
      settingsApi.update('python.packages.backend', 'auto');
      window.showInformationMessage?.('Python backend overrides cleared — following global default terminal.');
    }
  });

  const lspActionsCmd = commands.registerCommand('python.lspActions', async () => {
    const activeBackend = resolvePythonBackend(getSetting, terminalSwitch);
    const items = [
      runner.isRunning()
        ? { id: 'stopRun', label: 'Stop Running Python Script', leftIcon: 'debug-stop', description: 'Terminate active Python process' }
        : { id: 'run', label: 'Run Python File', leftIcon: 'play', description: 'Run active file in terminal (auto-opens Display when needed)' },
      { id: 'runDisplay', label: 'Run in Display Window', leftIcon: 'preview', description: 'Run with Turtle / Matplotlib / Pillow Display enabled' },
      { id: 'runInteractive', label: 'Run and Keep Interactive', leftIcon: 'terminal', description: 'Run with python -i and keep >>> prompt open' },
      { id: 'switchBackend', label: 'Switch / Reset Terminal Backend…', leftIcon: 'terminal', description: `Current: ${activeBackend === 'native' ? 'Android (Native)' : 'Linux (Alpine)'}` },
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
      switchBackend: 'python.switchBackend',
      packages: 'python.installPackageProfile',
      doctor: 'python.runDoctor',
      restart: 'python.restartServer',
      start: 'python.startServer',
      stop: 'python.stopServer',
    };
    const cmdId = cmdMap[picked.id];
    if (cmdId) void commands.executeCommand(cmdId);
  });

  // Push Python runner options into the shared top Play button ('editor/title' -> id: 'run')
  // so Code Runner, Python runner, and any future LSP runners appear together in one Play menu.
  const pyRunMenu = menus?.registerItem?.('editor/title', {
    id: 'run',
    label: 'Run Code',
    icon: 'play',
    order: -1000,
    showOnlyWhenSubOptionAvailable: true,
    children: [
      {
        id: 'python.run-file',
        label: 'Run Python File',
        icon: 'play',
        order: 10,
        when: 'editorLangId == python && !python.isRunning || editorLangId == py && !python.isRunning',
        onClick: () => commands.executeCommand('python.runFile'),
      },
      {
        id: 'python.stop-run',
        label: 'Stop Python File',
        icon: 'debug-stop',
        order: 10,
        when: 'editorLangId == python && python.isRunning || editorLangId == py && python.isRunning',
        onClick: () => commands.executeCommand('python.stopRun'),
      },
      {
        id: 'python.run-display',
        label: 'Run Python in Display Window',
        icon: 'preview',
        order: 11,
        when: 'editorLangId == python || editorLangId == py',
        onClick: () => commands.executeCommand('python.runInDisplay'),
      },
      {
        id: 'python.run-interactive',
        label: 'Run Python (Keep Interactive)',
        icon: 'terminal',
        order: 12,
        when: 'editorLangId == python || editorLangId == py',
        onClick: () => commands.executeCommand('python.runInteractive'),
      },
    ],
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
    switchBackendCmd,
    installProfileCmd,
    doctorCmd,
  );
  if (pyRunMenu) context.subscriptions.push(pyRunMenu);
}

export function deactivate() {
  if (activeRunner) {
    activeRunner.dispose();
    activeRunner = null;
  }
}
