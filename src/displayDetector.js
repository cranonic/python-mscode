// src/displayDetector.js — Pure static detection, missing-module resolution, and pip compile checks

const STRIP_COMMENTS_RE = /#[^\r\n]*/g;
const STRIP_TRIPLE_QUOTES_RE = /("""[\s\S]*?"""|'''[\s\S]*?''')/g;

function stripNonCode(source) {
  if (typeof source !== 'string' || !source) return '';
  return source
    .replace(STRIP_TRIPLE_QUOTES_RE, '')
    .replace(STRIP_COMMENTS_RE, '');
}

/**
 * Detects whether a Python source file imports turtle, matplotlib, PIL/Pillow, or tkinter.
 */
export function detectDisplayUsage(source) {
  const clean = stripNonCode(source);
  const turtle = /(?:^|[;\n])\s*(?:import\s+turtle\b|from\s+turtle\s+import\b)/m.test(clean);
  const matplotlib = /(?:^|[;\n])\s*(?:import\s+(?:matplotlib|pylab)\b|from\s+matplotlib(?:\.[A-Za-z0-9_]+)*\s+import\b)/m.test(clean);
  const pillow = /(?:^|[;\n])\s*(?:import\s+PIL\b|from\s+PIL(?:\.[A-Za-z0-9_]+)*\s+import\b)/m.test(clean);
  const tkinter = /(?:^|[;\n])\s*(?:import\s+(?:tkinter|Tkinter)\b|from\s+(?:tkinter|Tkinter)(?:\.[A-Za-z0-9_]+)*\s+import\b)/m.test(clean);

  return {
    turtle,
    matplotlib,
    pillow,
    tkinter,
    needsDisplay: turtle || matplotlib || pillow,
  };
}

/**
 * Decides whether display runtime should be injected for a run given `python.display.mode`.
 */
export function shouldEnableDisplay(source, mode = 'auto', force = false) {
  if (force) return true;
  if (mode === 'off') return false;
  if (mode === 'always') return true;
  return detectDisplayUsage(source).needsDisplay;
}

/**
 * Maps Python import module names to either a prebuilt system package profile or a pure-Python pip package.
 */
export const IMPORT_TO_PACKAGE_MAP = {
  numpy: { profileId: 'data-science', pipName: 'numpy', kind: 'system' },
  pandas: { profileId: 'data-science', pipName: 'pandas', kind: 'system' },
  matplotlib: { profileId: 'data-science', pipName: 'matplotlib', kind: 'system' },
  scipy: { profileId: 'data-science', pipName: 'scipy', kind: 'system' },
  PIL: { profileId: 'image', pipName: 'pillow', kind: 'system' },
  pillow: { profileId: 'image', pipName: 'pillow', kind: 'system' },
  cryptography: { profileId: 'crypto-web', pipName: 'cryptography', kind: 'system' },
  lxml: { profileId: 'crypto-web', pipName: 'lxml', kind: 'system' },
  turtle: {
    pipName: 'turtle',
    kind: 'display-builtin',
    reason: 'Turtle runs through Mono Studio Display runtime (do not pip install turtle). Run using "Run Python File" or "Run Python in Display Window".',
  },
  mscode_display: {
    pipName: 'mscode_display',
    kind: 'display-builtin',
    reason: 'Mono Studio Display runtime failed to sync. Re-run with "Run Python in Display Window".',
  },
  tkinter: {
    pipName: 'tkinter',
    kind: 'native-unsupported',
    reason: 'tkinter GUI needs a display server and is not supported in Mono Studio. Turtle, Matplotlib and Pillow output are supported.',
  },
  _tkinter: {
    pipName: 'tkinter',
    kind: 'native-unsupported',
    reason: 'tkinter GUI needs a display server and is not supported in Mono Studio. Turtle, Matplotlib and Pillow output are supported.',
  },
  cv2: {
    pipName: 'opencv-python',
    kind: 'native-unsupported',
    reason: 'OpenCV (cv2) requires heavy native C++ binaries and cannot be installed via pip on mobile.',
  },
  sklearn: {
    pipName: 'scikit-learn',
    kind: 'native-unsupported',
    reason: 'scikit-learn requires compiling C/Cython extensions and is not supported via pip on mobile.',
  },
  yaml: { pipName: 'pyyaml', kind: 'pip' },
  bs4: { pipName: 'beautifulsoup4', kind: 'pip' },
  dotenv: { pipName: 'python-dotenv', kind: 'pip' },
  dateutil: { pipName: 'python-dateutil', kind: 'pip' },
  jwt: { pipName: 'PyJWT', kind: 'pip' },
  requests: { pipName: 'requests', kind: 'pip' },
  flask: { pipName: 'flask', kind: 'pip' },
  fastapi: { pipName: 'fastapi', kind: 'pip' },
  rich: { pipName: 'rich', kind: 'pip' },
  sympy: { pipName: 'sympy', kind: 'pip' },
};

const MODULE_NOT_FOUND_RE = /ModuleNotFoundError:\s+No module named ['"]([A-Za-z_][A-Za-z0-9_.]*)['"]/;

/**
 * Extracts the top-level missing module name from Python traceback output, if any.
 */
export function parseMissingModule(outputText) {
  if (typeof outputText !== 'string' || !outputText) return null;
  const m = MODULE_NOT_FOUND_RE.exec(outputText);
  if (!m || !m[1]) return null;
  return m[1].split('.')[0] || null;
}

/**
 * Resolves how a missing import name should be installed.
 */
export function resolveMissingModule(moduleName) {
  if (!moduleName || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(moduleName)) return null;
  const mapped = IMPORT_TO_PACKAGE_MAP[moduleName] || IMPORT_TO_PACKAGE_MAP[moduleName.toLowerCase()];
  if (mapped) {
    return { moduleName, ...mapped };
  }
  return {
    moduleName,
    pipName: moduleName,
    kind: 'pip',
  };
}

/**
 * Detects failed native C/Rust pip compilation attempts so we can offer the system profile instead.
 */
export function detectPipNativeCompileFailure(outputText) {
  if (typeof outputText !== 'string' || !outputText) return null;
  const compileIndicators = /(Failed building wheel|Could not build wheels|command 'gcc' failed|Cargo, the Rust package manager|metadata-generation-failed|iconv is required|Problem while running initial CMake|meson\.build|ninja-build)/i;
  if (!compileIndicators.test(outputText)) return null;

  const pkgMatches = [
    { re: /\b(numpy|pandas|matplotlib|scipy)\b/i, profileId: 'data-science' },
    { re: /\b(pillow|PIL)\b/i, profileId: 'image' },
    { re: /\b(cryptography|lxml)\b/i, profileId: 'crypto-web' },
  ];
  for (const item of pkgMatches) {
    if (item.re.test(outputText)) return item.profileId;
  }
  return null;
}
