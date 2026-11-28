# Python Language Extension for MSCode

An all-in-one development enhancement tool that equips **Mono Studio Code** with intelligent programming tools for the Python ecosystem, backed by Microsoft's Pyright Language Server.

---

## Features

- **Pyright Integration:** Rich text analysis including semantic code completion, auto-imports, signatures, and inline type declarations.
- **Native Running:** Direct code execution loop out to the shell subsystem using unbuffered binary handling flag profiles (`python3 -u`).
- **Dynamic Snippets:** Standard boilerplate constructs injected cleanly during context editing blocks.

---

## Configuration

Adjust language processing directly from your `settings.json` file layout context:

```json
{
  "lsp.python.signatureHelp": true,
  "lsp.python.typeCheckingMode": "basic",
  "lsp.python.autoImport": true
}
