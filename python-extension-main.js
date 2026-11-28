import { window, lsp, commands } from '@mscode/api';

export function activate(context) {
    window.showInformationMessage("Python Extension is Active! Pyright is ready.");

    // ── 1. LSP register (Pyright for Termux Native Bionic) ──
    lsp.registerServer(['python'], {
        // Termux 'pkg'-এ python-এর সাথে pip এবং nodejs-এর সাথে npm অন্তর্ভুক্ত থাকে
        packages:     ['python', 'nodejs'],
        postInstall:  ['npm install -g pyright'],
        checkCmd:     'which pyright-langserver',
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

    // ── 2. Command register (Termux Native Execution) ──
    const cmdHandle = commands.registerCommand('python.runFile', () => {
        const editor = window.activeTextEditor;
        if (!editor) {
            return window.showErrorMessage("No active Python file to run.");
        }

        // URI decoding specific handling for file paths with spaces
        const rawUri = editor.document.uri.replace('file://', '');
        const fileUri = decodeURIComponent(rawUri);

        const pathParts = fileUri.split('/');
        const fileName = pathParts.pop();
        const dir = pathParts.join('/');

        const termName = 'Python';

        // Terminal reuse logical check
        let terminal = window.terminals?.find(t => t.name === termName);
        if (!terminal) {
            terminal = window.createTerminal({ name: termName });
        }

        terminal.show();

        // Termux Native environment-এ 'python' binary রান হবে
        terminal.sendText(`clear && cd "${dir}" && python -u "${fileName}"`);
    });

    context.subscriptions.push(cmdHandle);

    console.log("[Extension: Python] Initialization Complete.");
}

export function deactivate() {
    window.showInformationMessage("Python Extension deactivated.");
    console.log("🛑 [Extension: Python] Shutting down.");
}