import { window, lsp, commands } from '@mscode/api';

export function activate(context) {
    window.showInformationMessage("Python Extension is Active! Pyright is ready.");

    // ── 1. LSP register (Pyright)
    // Native (Termux $PREFIX): pkg install python nodejs npm → npm i -g pyright
    // Alpine proot: apk add python3 nodejs npm → npm i -g pyright
    //
    // If native node hits CANNOT LINK (libc++ symbol mismatch on device),
    // LspProcessManager offers "Switch to Alpine" and retries under proot.
    const registerPythonLsp = () => {
        return lsp.registerServer(['python'], {
            packages:     ['python', 'nodejs', 'npm'],
            prootPackages:['python3', 'nodejs', 'npm'],
            postInstall:  ['npm install -g pyright'],
            checkCmd:     'test -f "$PREFIX/lib/node_modules/pyright/dist/pyright-langserver.js" || test -f /usr/lib/node_modules/pyright/dist/pyright-langserver.js || which pyright-langserver',
            serverCmd:    'pyright-langserver --stdio',

            resolveOptions: (settings) => ({
                signatureHelp:    settings['lsp.python.signatureHelp']    ?? true,
                typeCheckingMode: settings['lsp.python.typeCheckingMode'] ?? 'basic',
                autoImport:       settings['lsp.python.autoImport']       ?? true,
            }),
        });
    };

    const lspDisposable = registerPythonLsp();
    if (lspDisposable && typeof lspDisposable.dispose === 'function') {
        context.subscriptions.push(lspDisposable);
    } else {
        context.subscriptions.push({
            dispose: () => lsp.unregisterServer(['python'])
        });
    }

    const statusBar = window.statusBar?.registerItem?.({
        id: 'python-lsp-status',
        alignment: 'right',
        priority: 90,
        icon: 'code',
        label: '{Py}',
        when: "activeTabType == 'code' && editorLangId == 'python'",
        tooltip: 'Python Language Server (Pyright)',
        command: 'python.lspActions',
    });
    if (statusBar) context.subscriptions.push(statusBar);

    const updateStatus = (label, options) => {
        statusBar?.update?.({
            label: options?.rawLabel ? label : `{Py} ${label}`.trim(),
            icon: options?.icon !== undefined ? options.icon : 'code',
            spin: options?.spin ?? false,
            color: options?.color,
            tooltip: options?.tooltip ?? 'Python Language Server (Pyright)',
        });
    };

    const onLspStatusChanged = (ev) => {
        const detail = ev?.detail;
        if (!detail || detail.languageId !== 'python') return;
        if (detail.state === 'starting') {
            updateStatus('Starting…', { icon: 'sync', spin: true, tooltip: 'Starting Python Language Server…' });
        } else if (detail.state === 'stopped') {
            updateStatus('Off', { icon: 'debug-stop', spin: false, tooltip: 'Python Language Server Stopped (Click for options)' });
        } else if (detail.state === 'error') {
            updateStatus('Error', { icon: 'error', spin: false, color: 'var(--ms-error, #f14c4c)', tooltip: detail.detail || 'Python Language Server Error' });
        } else {
            updateStatus('{Py}', { rawLabel: true, icon: 'code', spin: false, tooltip: detail.detail || 'Python Language Server Ready' });
        }
    };

    if (typeof globalThis.window !== 'undefined' && typeof globalThis.window.addEventListener === 'function') {
        globalThis.window.addEventListener('ms-lsp-status-changed', onLspStatusChanged);
        context.subscriptions.push({
            dispose: () => globalThis.window.removeEventListener('ms-lsp-status-changed', onLspStatusChanged),
        });
    }

    const startCmd = commands.registerCommand('python.startServer', async () => {
        updateStatus('Starting…', { icon: 'sync', spin: true });
        const reg = registerPythonLsp();
        if (reg && typeof reg.dispose === 'function') context.subscriptions.push(reg);
        await lsp.startServer?.('python');
        try {
            globalThis.window?.dispatchEvent?.(new CustomEvent('ms-lsp-start', { detail: { langs: ['python'] } }));
        } catch {}
        updateStatus('{Py}', { rawLabel: true, icon: 'code', spin: false });
        window.showInformationMessage('Python language server starting…');
    });

    const stopCmd = commands.registerCommand('python.stopServer', () => {
        lsp.stopServer?.('python');
        try {
            globalThis.window?.dispatchEvent?.(new CustomEvent('ms-lsp-stop', { detail: { langs: ['python'] } }));
        } catch {}
        updateStatus('Off', { icon: 'debug-stop', spin: false });
        window.showInformationMessage('Python language server stopped.');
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
        window.showInformationMessage('Python language server restarting…');
    });

    const lspActionsCmd = commands.registerCommand('python.lspActions', async () => {
        const picked = await window.showQuickPick?.(
            [
                { id: 'restart', label: 'Restart Python Server', leftIcon: 'refresh', description: 'Restart Pyright language server' },
                { id: 'start', label: 'Start Python Server', leftIcon: 'play', description: 'Start or resume Pyright language server' },
                { id: 'stop', label: 'Stop Python Server', leftIcon: 'debug-stop', description: 'Stop active Python language server' },
                { id: 'run', label: 'Run Python File', leftIcon: 'debug-start', description: 'Execute current file in terminal' },
            ],
            { placeHolder: 'Python Language Server (Pyright)' },
        );
        if (!picked) return;
        const cmdMap = {
            restart: 'python.restartServer',
            start: 'python.startServer',
            stop: 'python.stopServer',
            run: 'python.runFile',
        };
        const cmdId = cmdMap[picked.id];
        if (cmdId) void commands.executeCommand(cmdId);
    });

    // ── 2. Run current file (uses whatever terminal backend is default)
    const cmdHandle = commands.registerCommand('python.runFile', () => {
        const editor = window.activeTextEditor;
        if (!editor) {
            return window.showErrorMessage("No active Python file to run.");
        }

        const rawUri = editor.document.uri.replace('file://', '');
        const fileUri = decodeURIComponent(rawUri);

        const pathParts = fileUri.split('/');
        const fileName = pathParts.pop();
        const dir = pathParts.join('/');

        const termName = 'Python';

        let terminal = window.terminals?.find(t => t.name === termName);
        if (!terminal) {
            terminal = window.createTerminal({ name: termName });
        }

        terminal.show();
        // python3 on Alpine, python on Termux — try both
        terminal.sendText(`clear && cd "${dir}" && (python3 -u "${fileName}" 2>/dev/null || python -u "${fileName}")`);
    });

    context.subscriptions.push(startCmd, stopCmd, restartCmd, lspActionsCmd, cmdHandle);

    console.log("[Extension: Python] Initialization Complete.");
}

export function deactivate() {
    window.showInformationMessage("Python Extension deactivated.");
    console.log("🛑 [Extension: Python] Shutting down.");
}
