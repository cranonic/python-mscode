// src/runner.js — Terminal-only Python runner with Run/Stop toggle, interactive mode, display env, and missing-module quick action

import {
  detectDisplayUsage,
  detectPipNativeCompileFailure,
  parseMissingModule,
  resolveMissingModule,
  shouldEnableDisplay,
} from './displayDetector.js';
import { createDisplayController } from './displayController.js';
import { ensurePylibInstalled } from './pylibMaterializer.js';
import {
  installPackageProfile,
  installPurePythonPackages,
  resolvePythonBackend,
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
 * Manages active Python script executions (terminal-only, no Pyodide).
 */
export function createPythonRunner({
  window,
  tasks,
  settingsApi,
  workspace,
  getSetting,
  setProgress,
  onRunningStateChanged,
}) {
  let activeRun = null;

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

  const handleMissingModule = async (moduleName, workspacePath) => {
    const resolved = resolveMissingModule(moduleName);
    if (!resolved) return;

    if (resolved.kind === 'native-unsupported') {
      window.showWarningMessage?.(resolved.reason);
      return;
    }

    const confirmInstall = getSetting('python.packages.confirmInstall', true);
    const label = resolved.profileId
      ? `Install ${resolved.pipName} (${resolved.profileId} profile)`
      : `Install ${resolved.pipName} (pip into .mscode/venv)`;

    const action = confirmInstall
      ? await window.showModalDialog?.({
          title: `Missing Python Module: ${moduleName}`,
          iconName: 'package',
          message: `Module "${moduleName}" is not installed. Would you like to ${label.toLowerCase()}?`,
          buttons: [
            { id: 'install', label: 'Install', variant: 'primary' },
            { id: 'cancel', label: 'Dismiss', variant: 'secondary' },
          ],
        })
      : 'install';

    if (action !== 'install') return;

    if (resolved.profileId) {
      await installPackageProfile({
        profileId: resolved.profileId,
        window,
        tasks,
        settingsApi,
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
        workspacePath,
        getSetting,
        setProgress,
      });
    }
  };

  const runActiveFile = async ({ forceDisplay = false, interactive = false } = {}) => {
    const editor = window.activeTextEditor;
    if (!editor?.document?.uri) {
      window.showErrorMessage?.('No active Python file to run.');
      return;
    }

    // Handle active run policy (`python.run.restartBehavior`: restart | ask | parallel)
    if (activeRun) {
      const behavior = getSetting('python.run.restartBehavior', 'restart');
      if (behavior === 'restart') {
        stopActiveRun();
      } else if (behavior === 'ask') {
        const choice = await window.showModalDialog?.({
          title: 'Python Script Already Running',
          iconName: 'play',
          message: 'A Python script is currently running. Restart it with the current file?',
          buttons: [
            { id: 'restart', label: 'Stop & Restart', variant: 'primary' },
            { id: 'parallel', label: 'Run Alongside', variant: 'secondary' },
            { id: 'cancel', label: 'Cancel', variant: 'secondary' },
          ],
        });
        if (!choice || choice === 'cancel') return;
        if (choice === 'restart') stopActiveRun();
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

    const backend = resolvePythonBackend(getSetting);
    const venvMode = getSetting('python.venv.mode', 'auto');
    const interactiveSetting = getSetting('python.run.interactiveAfterRun', 'off');
    let keepInteractive = interactive || interactiveSetting === 'on';
    if (!keepInteractive && interactiveSetting === 'ask' && !enableDisplay) {
      const askRes = await window.showModalDialog?.({
        title: 'Keep Interactive Shell?',
        iconName: 'terminal',
        message: 'Keep an interactive Python prompt (>>>) open after this script finishes?',
        buttons: [
          { id: 'yes', label: 'Keep Interactive', variant: 'primary' },
          { id: 'no', label: 'Run Normally', variant: 'secondary' },
        ],
      });
      keepInteractive = askRes === 'yes';
    }

    const runId = `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const handshakePath = `$HOME/.mscode/run/hs_${runId}.json`;

    setProgress?.(enableDisplay ? 'Starting Python Display…' : 'Running Python…');

    if (enableDisplay) {
      await ensurePylibInstalled(tasks, backend);
    }

    // Build PYTHONPATH entries
    const pyPathParts = [];
    if (enableDisplay) pyPathParts.push('$HOME/.mscode/pylib');
    if (runCtx.addWorkspaceToPath && workspacePath) pyPathParts.push(workspacePath);
    pyPathParts.push(runCtx.fileDir);

    // Choose interpreter: project venv first when enabled
    const venvPy = workspacePath ? `${workspacePath.replace(/\/+$/, '')}/.mscode/venv/bin/python` : '';
    const pythonSelector =
      venvMode !== 'off' && venvPy
        ? `( [ -x ${quotePosix(venvPy)} ] && exec ${quotePosix(venvPy)} "$@" || command -v python3 >/dev/null 2>&1 && exec python3 "$@" || exec python "$@" )`
        : `( command -v python3 >/dev/null 2>&1 && exec python3 "$@" || exec python "$@" )`;

    // Interactive TTY path (keeps real input() and >>> prompt with script globals)
    if (keepInteractive || (!enableDisplay && typeof window.createTerminal === 'function')) {
      const termName = 'Python';
      let terminal = window.terminals?.find?.((t) => t.name === termName);
      if (!terminal) {
        terminal = window.createTerminal({ name: termName });
      }
      terminal.show();

      const envExports = [];
      if (pyPathParts.length > 0) {
        envExports.push(`PYTHONPATH="${pyPathParts.join(':')}\${PYTHONPATH:+:\$PYTHONPATH}"`);
      }
      if (enableDisplay) {
        envExports.push('MSCODE_DISPLAY_ENABLED=1');
        envExports.push(`MSCODE_DISPLAY_TITLE=${quotePosix(runCtx.fileName)}`);
        envExports.push(`MSCODE_DISPLAY_HANDSHAKE_FILE="${handshakePath}"`);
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
    const envVars = {
      MSCODE_DISPLAY_ENABLED: '1',
      MSCODE_DISPLAY_TITLE: runCtx.fileName,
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
      'mkdir -p "$HOME/.mscode/run"',
      `export MSCODE_DISPLAY_HANDSHAKE_FILE="${handshakePath}"`,
      `export PYTHONPATH="${pyPathParts.join(':')}\${PYTHONPATH:+:\$PYTHONPATH}"`,
      `sh -c ${quotePosix(pythonSelector)} _ -u ${quotePosix(runCtx.filePath)}`,
      'RC=$?',
      `rm -f "${handshakePath}"`,
      'exit $RC',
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
    displayCtrl.onProcessExit(res?.exitCode ?? 0);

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
