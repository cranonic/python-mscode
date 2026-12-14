// src/doctor.js — 3-step Python Doctor with structured failure codes

import { PACKAGE_PROFILES, resolvePythonBackend, resolveVenvDirExpr } from './packageProfiles.js';
import { PYLIB_TARGET_EXPR, ensurePylibInstalled } from './pylibMaterializer.js';

export const DOCTOR_CODES = {
  OK: 'OK',
  PYTHON_MISSING: 'PYTHON_MISSING',
  LINKER_FAIL: 'LINKER_FAIL',
  PACKAGE_MISSING: 'PACKAGE_MISSING',
  DISPLAY_SERVER_FAIL: 'DISPLAY_SERVER_FAIL',
  PORT_UNREACHABLE: 'PORT_UNREACHABLE',
  PEP668_BLOCKED: 'PEP668_BLOCKED',
};

/**
 * Classifies interpreter probe output into structured Doctor failure codes.
 */
export function classifyInterpreterResult(exitCode, output) {
  const text = String(output || '');
  if (/CANNOT LINK|dlopen failed|library .* not found|Exec format error|symbol not found/i.test(text)) {
    return { ok: false, code: DOCTOR_CODES.LINKER_FAIL, detail: text.trim().split('\n')[0] };
  }
  if (exitCode !== 0 || !/Python\s+3\./i.test(text)) {
    return { ok: false, code: DOCTOR_CODES.PYTHON_MISSING, detail: text.trim() || 'Python 3 not found' };
  }
  return { ok: true, code: DOCTOR_CODES.OK, version: text.trim() };
}

/**
 * Runs the 3-step Python Doctor check (interpreter & linker -> profile imports -> 10s display smoke test).
 */
export async function runPythonDoctor({ window, tasks, terminalSwitch, workspacePath, getSetting, setProgress }) {
  const backend = resolvePythonBackend(getSetting, terminalSwitch);
  const channel = 'Python Doctor';
  const outChannel = window.createOutputChannel?.(channel);
  outChannel?.clear?.();
  outChannel?.show?.(true);

  const log = (line) => outChannel?.appendLine?.(line);
  const issues = [];

  log(`=== Mono Studio Python Doctor (backend: ${backend}) ===`);
  setProgress?.('Running Python Doctor…');

  try {
    // ── Step 1: Interpreter & linker check ───────────────────────────────────
    log('\n[1/3] Checking Python interpreter & dynamic linker…');
    let pyOut = '';
    const pyCheck = tasks.execute(
      '(python3 -V 2>&1 || python -V 2>&1)',
      (d) => { pyOut += d; },
      { cwd: workspacePath || '/', channel: false, execType: backend },
    );
    const pyRes = await pyCheck.result;
    const interp = classifyInterpreterResult(pyRes?.exitCode ?? 1, pyOut);

    if (!interp.ok) {
      issues.push(interp);
      log(`  FAIL [${interp.code}]: ${interp.detail}`);
      window.showErrorMessage?.(`Python Doctor failed [${interp.code}]: ${interp.detail}`);
      return { ok: false, issues };
    }
    log(`  PASS: ${interp.version}`);

    // ── Step 2: Installed profile import tests + PEP 668 venv check ──────────
    log('\n[2/3] Checking installed package profiles & venv…');
    const venvPyExpr = `${resolveVenvDirExpr(workspacePath)}/bin/python`;
    const pyCmd = `[ -x "${venvPyExpr}" ] && echo "${venvPyExpr}" || command -v python3 || command -v python`;
    let binOut = '';
    await tasks.execute(pyCmd, (d) => { binOut += d; }, {
      cwd: workspacePath || '/',
      channel: false,
      execType: backend,
    }).result;
    const activePy = binOut.trim().split('\n')[0] || 'python3';
    log(`  Active interpreter: ${activePy}`);

    for (const profile of PACKAGE_PROFILES) {
      let impOut = '';
      const impHandle = tasks.execute(
        `'${activePy.replace(/'/g, `'\\''`)}' -c '${profile.importTest.replace(/'/g, `'\\''`)}' 2>&1`,
        (d) => { impOut += d; },
        { cwd: workspacePath || '/', channel: false, execType: backend },
      );
      const impRes = await impHandle.result;
      if (impRes?.exitCode === 0) {
        log(`  PASS: ${profile.name}`);
      } else {
        log(`  MISSING [${DOCTOR_CODES.PACKAGE_MISSING}]: ${profile.name} (not installed)`);
        issues.push({ code: DOCTOR_CODES.PACKAGE_MISSING, profile: profile.id });
      }
    }

    // Check PEP 668 externally-managed marker when venv is off
    const venvMode = getSetting('python.venv.mode', 'auto');
    if (venvMode === 'off') {
      let pepOut = '';
      await tasks.execute(
        `'${activePy.replace(/'/g, `'\\''`)}' -c "import sysconfig, os; p=os.path.join(sysconfig.get_path('stdlib'),'EXTERNALLY-MANAGED'); print('PEP668' if os.path.exists(p) else 'OK')"`,
        (d) => { pepOut += d; },
        { cwd: workspacePath || '/', channel: false, execType: backend },
      ).result;
      if (pepOut.includes('PEP668')) {
        log(`  WARN [${DOCTOR_CODES.PEP668_BLOCKED}]: System Python is externally managed and venv is disabled.`);
        issues.push({ code: DOCTOR_CODES.PEP668_BLOCKED });
      }
    }

    // ── Step 3: Headless Display smoke test (10s timeout, no external network) ──
    log('\n[3/3] Running Display smoke test (turtle + local loopback server, 10s timeout)…');
    await ensurePylibInstalled(tasks, backend);

    const smokeScript = [
      'import json, os, urllib.request',
      'import mscode_display',
      'srv = mscode_display.get_server(mode="turtle", title="Doctor")',
      'url = srv.url',
      'health_url = url.replace("/?t=", "/health?t=")',
      'with urllib.request.urlopen(health_url, timeout=3) as r:',
      '    assert r.status == 200',
      'import turtle',
      's = turtle.Screen(); s.tracer(0); t = turtle.Turtle(); t.forward(25); s.update()',
      'try:',
      '    import matplotlib',
      '    matplotlib.use("module://mscode_display.mpl_backend")',
      '    import matplotlib.pyplot as plt',
      '    plt.figure(); plt.plot([0,1],[0,1]); plt.show()',
      '    print("SMOKE_TURTLE_MPL_OK")',
      'except ImportError:',
      '    print("SMOKE_TURTLE_OK")',
      'srv.stop(send_bye=False)',
    ].join('\n');

    let smokeOut = '';
    const smokeHandle = tasks.execute(
      `PYTHONPATH="${PYLIB_TARGET_EXPR}" timeout 10 '${activePy.replace(/'/g, `'\\''`)}' -c '${smokeScript.replace(/'/g, `'\\''`)}' 2>&1`,
      (d) => { smokeOut += d; },
      {
        cwd: workspacePath || '/',
        channel: false,
        execType: backend,
        env: {
          MSCODE_DISPLAY_ENABLED: '1',
          MSCODE_DISPLAY_NO_WATCHDOG: '1',
        },
      },
    );
    const smokeRes = await smokeHandle.result;

    if (smokeRes?.exitCode === 0 && smokeOut.includes('SMOKE_TURTLE')) {
      log(`  PASS: ${smokeOut.trim().split('\n').pop()}`);
    } else if (/Connection refused|URLError|timed out/i.test(smokeOut)) {
      log(`  FAIL [${DOCTOR_CODES.PORT_UNREACHABLE}]: ${smokeOut.trim()}`);
      issues.push({ code: DOCTOR_CODES.PORT_UNREACHABLE, detail: smokeOut.trim() });
    } else {
      log(`  FAIL [${DOCTOR_CODES.DISPLAY_SERVER_FAIL}]: ${smokeOut.trim()}`);
      issues.push({ code: DOCTOR_CODES.DISPLAY_SERVER_FAIL, detail: smokeOut.trim() });
    }

    const fatalIssues = issues.filter((i) => i.code !== DOCTOR_CODES.PACKAGE_MISSING);
    if (fatalIssues.length === 0) {
      log('\n=== Doctor Result: HEALTHY ===');
      window.showInformationMessage?.('Python Doctor passed! Interpreter and Display server are ready.');
      return { ok: true, issues };
    }

    const codes = fatalIssues.map((i) => i.code).join(', ');
    log(`\n=== Doctor Result: ISSUES FOUND (${codes}) ===`);
    window.showWarningMessage?.(`Python Doctor found issues: ${codes}. See "${channel}" Output.`);
    return { ok: false, issues };
  } finally {
    setProgress?.(null);
  }
}
