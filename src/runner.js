// src/runner.js — Terminal-only Python runner with auto-install, Run/Stop toggle, Display Window, interactive mode, and session-scoped error fallback

import {
  detectDisplayUsage,
  detectPipNativeCompileFailure,
  parseMissingModule,
  resolveMissingModule,
  shouldEnableDisplay,
} from './displayDetector.js';
import { createDisplayController } from './displayController.js';
import { PYLIB_TARGET_EXPR, ensurePylibInstalled } from './pylibMaterializer.js';
import {
  installPackageProfile,
  installPurePythonPackages,
  resolvePythonBackend,
  resolveVenvDirExpr,
} from './packageProfiles.js';

function quotePosix(str) {
  return `'${String(str).replace(/\0/g, '').replace(/'/g, `'\\''`)}'`;
}

/**
 * Resolves working directory and PYTHONPATH for a Python run.
 */
export function resolveRunContext(filePath, workspacePath, getSetting) {
  const normalized = String(filePath || '').replace(/^file:\/\//, '');
  const parts = normalized.split('/');
  const fileName = parts.pop() || 'script.py';
  const fileDir = parts.join('/') || '/';

  const cwdMode = getSetting('python.run.cwd', 'file');
  const addWs = getSetting('python.run.addWorkspaceToPath', true);
  const cwd = cwdMode === 'workspace' && workspacePath ? workspacePath : fileDir;

  return { filePath: normalized, fileName, fileDir, cwd, addWorkspaceToPath: Boolean(addWs) };
}

/**
 * Builds a POSIX shell snippet that picks app-private project venv Python (`$MSCODE_VENV_PY`),
 * `python3`, or `python`, printing a clear error (exit 127) if none is found.
 */
export function buildPythonSelector(venvPyExpr, venvMode) {
  const lines = [];
  if (venvMode !== 'off' && venvPyExpr) {
    lines.push(`if [ -n "$MSCODE_VENV_PY" ] && [ -x "$MSCODE_VENV_PY" ]; then PY="$MSCODE_VENV_PY"`);
    lines.push('elif command -v python3 >/dev/null 2>&1; then PY=python3');
  } else {
    lines.push('if command -v python3 >/dev/null 2>&1; then PY=python3');
  }
  lines.push('elif command -v python >/dev/null 2>&1; then PY=python');
  lines.push('else echo "[Python] python3/python not found in this terminal." >&2; exit 127; fi');
  lines.push('exec "$PY" "$@"');
  return lines.join('; ');
}

/**
 * Manages active Python script executions (terminal-only, no Pyodide).
 */
export function createPythonRunner({
  window,
  tasks,
  commands,
  settingsApi,
  terminalSwitch,
  workspace,
  getSetting,
  setProgress,
  onRunningStateChanged,
}) {
  let activeRun = null;
  const readyBackends = new Set();

  const setRunning = (runObj) => {
    activeRun = runObj;
    onRunningStateChanged?.(Boolean(runObj));
  };

  const stopActiveRun = () => {
    if (!activeRun) return false;
    const current = activeRun;
    setRunning(null);
    setProgress?.(null);
    try {
      current.kill?.();
    } catch {
      // ignore
    }
    try {
      current.display?.dispose?.();
    } catch {
      // ignore
    }
    window.showInformationMessage?.('Stopped running Python script.');
    return true;
  };

  /**
   * Ensures `python3` or `python` exists in `backend`, auto-installing via `apk` (proot) or `pkg` (native) if missing.
   */
  const ensurePythonInterpreter = async (backend) => {
    if (readyBackends.has(backend)) return { ok: true };

    const checkCmd =
      backend === 'native'
        ? '(python --version >/dev/null 2>&1 || python3 --version >/dev/null 2>&1)'
        : '(python3 --version >/dev/null 2>&1 || python --version >/dev/null 2>&1)';

    const checkRes = await tasks.execute(checkCmd, () => {}, {
      cwd: '/',
      channel: false,
      execType: backend,
    }).result;

    if (checkRes?.exitCode === 0) {
      readyBackends.add(backend);
      return { ok: true };
    }

    const installCmd =
      backend === 'native'
        ? 'pkg install python'
        : 'apk update && apk add --no-cache python3';
    const label = backend === 'native' ? 'Android (Native)' : 'Linux (Alpine)';

    setProgress?.(`Installing Python on ${label}…`);
    const outChannel = window.createOutputChannel?.('Python');
    outChannel?.show?.(true);
    outChannel?.appendLine?.(`[Python] Python interpreter not found on ${label}. Installing…`);
    outChannel?.appendLine?.(`[Running] ${installCmd}\n`);

    let installLog = '';
    const installTask = tasks.execute(
      installCmd,
      (chunk) => {
        installLog += chunk;
        if (installLog.length > 4096) installLog = installLog.slice(-2048);
      },
      {
        cwd: '/',
        channel: 'Python',
        execType: backend,
      },
    );

    const installRes = await installTask.result;
    if (installRes?.exitCode === 0) {
      const recheck = await tasks.execute(checkCmd, () => {}, {
        cwd: '/',
        channel: false,
        execType: backend,
      }).result;
      if (recheck?.exitCode === 0) {
        readyBackends.add(backend);
        outChannel?.appendLine?.(`\n[Done] Python installed on ${label}.`);
        return { ok: true };
      }
    }

    const tail = installLog.trim().split('\n').slice(-2).join(' ').trim();
    const error = tail || `Failed to install Python on ${label} (exit ${installRes?.exitCode ?? 'unknown'}).`;
    outChannel?.appendLine?.(`\n[Error] ${error}`);
    return { ok: false, error };
  };

  const handleMissingModule = async (moduleName, workspacePath) => {
    const resolved = resolveMissingModule(moduleName);
    if (!resolved) return;

    if (resolved.kind === 'native-unsupported' || resolved.kind === 'display-builtin') {
      window.showWarningMessage?.(resolved.reason);
      return;
    }

    const confirmInstall = getSetting('python.packages.confirmInstall', true);
    const label = resolved.profileId
      ? `Install ${resolved.pipName} (${resolved.profileId} profile)`
      : `Install ${resolved.pipName} (pip into .mscode/venv)`;

    const INSTALL_BTN = 'Install';
    const action = confirmInstall
      ? await window.showModalDialog?.({
          title: `Missing Python Module: ${moduleName}`,
          iconName: 'package',
          message: `Module "${moduleName}" is not installed. Would you like to ${label.toLowerCase()}?`,
          buttons: [INSTALL_BTN, 'Dismiss'],
        })
      : INSTALL_BTN;

    if (action !== INSTALL_BTN && action !== 'install') return;

    if (resolved.profileId) {
      await installPackageProfile({
        profileId: resolved.profileId,
        requestedModule: moduleName,
        window,
        tasks,
        settingsApi,
        terminalSwitch,
        workspacePath,
        getSetting,
        setProgress,
      });
    } else {
      await installPurePythonPackages({
        packages: [resolved.pipName],
        label: resolved.pipName,
        window,
        tasks,
        terminalSwitch,
        workspacePath,
        getSetting,
        setProgress,
      });
    }
  };

  const runActiveFile = async ({
    forceDisplay = false,
    interactive = false,
    fromCodeRunner = false,
    overrideBackend = null,
    allowFallback = true,
  } = {}) => {
    const editor = window.activeTextEditor;
    if (!editor?.document?.uri) {
      window.showErrorMessage?.('No active Python file to run.');
      return;
    }

    if (!fromCodeRunner && commands?.executeCommand) {
      try {
        await commands.executeCommand('workbench.action.files.save');
      } catch {
        // ignore if save command unavailable
      }
    }

    // Handle active run policy (`python.run.restartBehavior`: restart | ask | parallel)
    if (activeRun) {
      const behavior = getSetting('python.run.restartBehavior', 'restart');
      if (behavior === 'restart') {
        stopActiveRun();
      } else if (behavior === 'ask') {
        const RESTART_BTN = 'Stop & Restart';
        const PARALLEL_BTN = 'Run Alongside';
        const choice = await window.showModalDialog?.({
          title: 'Python Script Already Running',
          iconName: 'play',
          message: 'A Python script is currently running. Restart it with the current file?',
          buttons: [RESTART_BTN, PARALLEL_BTN, 'Cancel'],
        });
        if (!choice || choice === 'Cancel' || choice === 'cancel') return;
        if (choice === RESTART_BTN || choice === 'restart') stopActiveRun();
      }
    }

    const rawUri = decodeURIComponent(String(editor.document.uri).replace(/^file:\/\//, ''));
    const sourceText = typeof editor.document.getText === 'function' ? editor.document.getText() : '';
    const workspacePath = workspace?.workspaceFolders?.[0]?.uri?.replace?.(/^file:\/\//, '') || '';

    const runCtx = resolveRunContext(rawUri, workspacePath, getSetting);
    const displayMode = getSetting('python.display.mode', 'auto');
    const usage = detectDisplayUsage(sourceText);
    const enableDisplay = shouldEnableDisplay(sourceText, displayMode, forceDisplay);

    if (usage.tkinter && !usage.turtle) {
      window.showWarningMessage?.(
        'tkinter GUI needs a display server and is not supported in Mono Studio. Turtle, Matplotlib and Pillow output are supported.',
      );
    }

    const backend = overrideBackend || resolvePythonBackend(getSetting, terminalSwitch);
    const venvMode = getSetting('python.venv.mode', 'auto');
    const interactiveSetting = getSetting('python.run.interactiveAfterRun', 'off');
    let keepInteractive = interactive || interactiveSetting === 'on';
    if (!keepInteractive && interactiveSetting === 'ask' && !enableDisplay) {
      const KEEP_BTN = 'Keep Interactive';
      const askRes = await window.showModalDialog?.({
        title: 'Keep Interactive Shell?',
        iconName: 'terminal',
        message: 'Keep an interactive Python prompt (>>>) open after this script finishes?',
        buttons: [KEEP_BTN, 'Run Normally'],
      });
      keepInteractive = askRes === KEEP_BTN || askRes === 'yes';
    }

    setProgress?.(enableDisplay ? 'Preparing Python Display…' : 'Preparing Python…');

    // Ensure Python is installed on the resolved terminal backend before executing
    const interpRes = await ensurePythonInterpreter(backend);
    if (!interpRes.ok) {
      setProgress?.(null);
      if (allowFallback && typeof terminalSwitch?.offerFallbackOnError === 'function') {
        const retry = await terminalSwitch.offerFallbackOnError({
          currentBackend: backend,
          fileExtension: '.py',
          title: 'Python Runner',
          errorSummary: interpRes.error,
        });
        if (retry?.retry) {
          return runActiveFile({
            forceDisplay,
            interactive,
            fromCodeRunner: true,
            overrideBackend: retry.backend,
            allowFallback: false,
          });
        }
      }
      window.showErrorMessage?.(`Python is not available on ${backend}. Check the "Python" Output panel.`);
      return;
    }

    const runId = `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const runDirExpr = '${HOME:-${TMPDIR:-/tmp}}/.mscode/run';
    const handshakePath = `${runDirExpr}/hs_${runId}.json`;

    setProgress?.(enableDisplay ? 'Starting Python Display…' : 'Running Python…');

    if (enableDisplay) {
      const pylibOk = await ensurePylibInstalled(tasks, backend);
      if (!pylibOk) {
        const outChannel = window.createOutputChannel?.('Python');
        outChannel?.appendLine?.('[Python] Warning: Failed to sync Display runtime files to pylib directory.');
      }
    }

    // Build PYTHONPATH entries
    const pyPathParts = [];
    if (enableDisplay) pyPathParts.push(PYLIB_TARGET_EXPR);
    if (runCtx.addWorkspaceToPath && workspacePath) pyPathParts.push(workspacePath);
    pyPathParts.push(runCtx.fileDir);

    // Choose interpreter: app-private project venv first when enabled (never on noexec shared storage)
    const venvPyExpr = `${resolveVenvDirExpr(workspacePath)}/bin/python`;
    const pythonSelector = buildPythonSelector(venvPyExpr, venvMode);

    // Interactive TTY path (keeps real input() and >>> prompt with script globals)
    if (keepInteractive || (!enableDisplay && typeof window.createTerminal === 'function')) {
      const termName = backend === 'native' ? 'Python (Native)' : 'Python';
      let terminal = window.terminals?.find?.(
        (t) =>
          t.name === termName &&
          (!(t.execMode ?? t.creationOptions?.execMode) ||
            (t.execMode ?? t.creationOptions?.execMode) === backend),
      );
      if (!terminal) {
        terminal = window.createTerminal({ name: termName, execMode: backend });
      }
      terminal.show();

      const envExports = [];
      if (venvMode !== 'off') {
        envExports.push(`MSCODE_VENV_PY="${venvPyExpr}"`);
      }
      if (pyPathParts.length > 0) {
        envExports.push(`PYTHONPATH="${pyPathParts.join(':')}\${PYTHONPATH:+:\$PYTHONPATH}"`);
      }
      if (enableDisplay) {
        envExports.push('MSCODE_DISPLAY_ENABLED=1');
        envExports.push(`MSCODE_DISPLAY_TITLE=${quotePosix(runCtx.fileName)}`);
        envExports.push(`MSCODE_DISPLAY_HANDSHAKE_FILE="${handshakePath}"`);
        envExports.push(`MSCODE_DISPLAY_KEEP_OPEN_AFTER_EXIT=${getSetting('python.display.keepOpenAfterExit', true) ? '1' : '0'}`);
        envExports.push(`MSCODE_DISPLAY_TURTLE=${quotePosix(getSetting('python.display.turtle', 'web'))}`);
        envExports.push(`MSCODE_DISPLAY_MPL=${quotePosix(getSetting('python.display.matplotlib', 'modal'))}`);
        envExports.push(`MSCODE_DISPLAY_PILLOW=${quotePosix(getSetting('python.display.pillow', 'modal'))}`);
        envExports.push(`MSCODE_DISPLAY_MAX_FPS=${quotePosix(String(getSetting('python.display.maxFps', 30)))}`);
        envExports.push(`MSCODE_DISPLAY_MAX_DPR=${quotePosix(String(getSetting('python.display.maxDpr', 2.5)))}`);
        if (getSetting('python.display.matplotlib', 'modal') !== 'off') {
          envExports.push('MPLBACKEND=module://mscode_display.mpl_backend');
        }
      }

      const pyFlags = keepInteractive ? '-i -u' : '-u';
      const cmd = [
        `cd ${quotePosix(runCtx.cwd)}`,
        `${envExports.join(' ')} sh -c ${quotePosix(pythonSelector)} _ ${pyFlags} ${quotePosix(runCtx.filePath)}`,
      ].join(' && ');

      let displayCtrl = null;
      if (enableDisplay) {
        displayCtrl = createDisplayController({
          window,
          tasks,
          workspacePath,
          getSetting,
          title: runCtx.fileName,
          handshakePath,
          execType: backend,
          onStopRequested: () => {
            terminal.sendText('\x03', false);
            stopActiveRun();
          },
        });
        displayCtrl.startWatching();
      }

      terminal.sendText(cmd);
      setProgress?.(null);

      if (enableDisplay) {
        setRunning({
          kill: () => terminal.sendText('\x03', false),
          display: displayCtrl,
        });
      }
      return;
    }

    // Managed display run via tasks.execute (clean process-group kill, output channel + missing-module detection)
    const outChannel = window.createOutputChannel?.('Python');
    outChannel?.appendLine?.(`\n[Running] ${runCtx.fileName} (backend: ${backend})`);

    const envVars = {
      MSCODE_DISPLAY_ENABLED: '1',
      MSCODE_DISPLAY_TITLE: runCtx.fileName,
      MSCODE_DISPLAY_KEEP_OPEN_AFTER_EXIT: getSetting('python.display.keepOpenAfterExit', true) ? '1' : '0',
      MSCODE_DISPLAY_TURTLE: String(getSetting('python.display.turtle', 'web')),
      MSCODE_DISPLAY_MPL: String(getSetting('python.display.matplotlib', 'modal')),
      MSCODE_DISPLAY_PILLOW: String(getSetting('python.display.pillow', 'modal')),
      MSCODE_DISPLAY_MAX_FPS: String(getSetting('python.display.maxFps', 30)),
      MSCODE_DISPLAY_MAX_DPR: String(getSetting('python.display.maxDpr', 2.5)),
    };
    if (getSetting('python.display.matplotlib', 'modal') !== 'off') {
      envVars.MPLBACKEND = 'module://mscode_display.mpl_backend';
    }

    const runCmd = [
      `mkdir -p "${runDirExpr}"`,
      venvMode !== 'off' ? `export MSCODE_VENV_PY="${venvPyExpr}"` : 'unset MSCODE_VENV_PY',
      `export MSCODE_DISPLAY_HANDSHAKE_FILE="${handshakePath}"`,
      `export PYTHONPATH="${pyPathParts.join(':')}\${PYTHONPATH:+:\$PYTHONPATH}"`,
      `sh -c ${quotePosix(pythonSelector)} _ -u ${quotePosix(runCtx.filePath)}`,
    ].join('; ');

    let capturedOut = '';
    const taskHandle = tasks.execute(
      runCmd,
      (chunk) => {
        capturedOut += chunk;
        if (capturedOut.length > 32768) {
          capturedOut = capturedOut.slice(-16384);
        }
      },
      {
        cwd: runCtx.cwd,
        channel: 'Python',
        execType: backend,
        env: envVars,
      },
    );

    const displayCtrl = createDisplayController({
      window,
      tasks,
      workspacePath,
      getSetting,
      title: runCtx.fileName,
      handshakePath,
      execType: backend,
      onStopRequested: () => {
        taskHandle.terminate?.();
        stopActiveRun();
      },
      onDisplayOpened: (hs) => {
        setProgress?.(null);
        outChannel?.appendLine?.(`[Display] Opened "${hs?.title || runCtx.fileName}" (${hs?.url || hs?.mode || 'ready'})`);
      },
      onDisplayWaitTimeout: () => {
        if (activeRun === runRecord) {
          setProgress?.('Running Python…');
        }
      },
      onDisplayError: (err) => {
        setProgress?.(null);
        outChannel?.appendLine?.(`[Display Error] ${err instanceof Error ? err.message : String(err)}`);
        outChannel?.show?.(true);
      },
    });
    displayCtrl.startWatching();

    const runRecord = {
      kill: () => taskHandle.terminate?.(),
      display: displayCtrl,
    };
    setRunning(runRecord);

    const res = await taskHandle.result;
    if (activeRun === runRecord) {
      setRunning(null);
      setProgress?.(null);
    }
    const exitCode = res?.exitCode ?? 0;
    outChannel?.appendLine?.(`[Done] exited with code=${exitCode}`);
    if (exitCode !== 0) {
      outChannel?.show?.(true);
    }
    displayCtrl.onProcessExit(exitCode);
    try {
      tasks.execute(`rm -f "${handshakePath}"`, () => {}, {
        cwd: '/',
        channel: false,
        execType: backend,
      });
    } catch {
      // ignore cleanup failure
    }

    // If the runtime/linker failed on this backend, offer "Try on <other>" with session checkbox
    const isEnvFailure =
      exitCode !== 0 &&
      (exitCode === 127 ||
        exitCode === 126 ||
        /CANNOT LINK|dlopen failed|not found|Exec format error/i.test(capturedOut));

    if (isEnvFailure && allowFallback && typeof terminalSwitch?.offerFallbackOnError === 'function') {
      readyBackends.delete(backend);
      const retry = await terminalSwitch.offerFallbackOnError({
        currentBackend: backend,
        fileExtension: '.py',
        title: 'Python Runner',
        errorSummary: capturedOut.trim().split('\n').slice(-2).join(' '),
      });
      if (retry?.retry) {
        return runActiveFile({
          forceDisplay,
          interactive,
          fromCodeRunner: true,
          overrideBackend: retry.backend,
          allowFallback: false,
        });
      }
      return;
    }

    // Check for missing module or pip native compile failure
    const missingMod = parseMissingModule(capturedOut);
    if (missingMod) {
      void handleMissingModule(missingMod, workspacePath);
    } else {
      const failedProfile = detectPipNativeCompileFailure(capturedOut);
      if (failedProfile) {
        void installPackageProfile({
          profileId: failedProfile,
          window,
          tasks,
          settingsApi,
          terminalSwitch,
          workspacePath,
          getSetting,
          setProgress,
        });
      }
    }
  };

  return {
    runActiveFile,
    stopActiveRun,
    isRunning: () => Boolean(activeRun),
    dispose: () => {
      stopActiveRun();
    },
  };
}
