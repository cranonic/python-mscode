import { window, lsp, commands } from '@mscode/api';

export function activate(context) {
    window.showInformationMessage("Python Extension is Active! Pyright is ready.");

    // ── 1. LSP register (Pyright)
    // Native (Termux $PREFIX): pkg install python nodejs npm → npm i -g pyright
    // Alpine proot: apk add python3 nodejs npm → npm i -g pyright
    //
    // If native node hits CANNOT LINK (libc++ symbol mismatch on device),
    // LspProcessManager offers "Switch to Alpine" and retries under proot.
    lsp.registerServer(['python'], {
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

    context.subscriptions.push({
        dispose: () => lsp.unregisterServer(['python'])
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

    context.subscriptions.push(cmdHandle);

    console.log("[Extension: Python] Initialization Complete.");
}

export function deactivate() {
    window.showInformationMessage("Python Extension deactivated.");
    console.log("🛑 [Extension: Python] Shutting down.");
}
