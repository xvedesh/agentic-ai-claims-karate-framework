'use strict';

/**
 * Seeded-regression ("mutation smoke") check for the rules engine.
 *
 * Plants one known business regression at a time in the real source, runs a
 * test lane, and records whether the lane caught it. The source file is always
 * restored: in a finally block, on SIGINT/SIGTERM, and at the next start from a
 * backup file if the process was killed outright. The Karate lane keeps the clean
 * run's reports in target/karate-reports; each mutant's summary is saved under
 * target/mutation-smoke/karate/. This is a quality-of-tests check, kept separate
 * from the normal suite.
 *
 *   cd server && npm run mutation:smoke                 # unit lane (node:test), ~5 s
 *   cd server && npm run mutation:smoke -- --lane karate # Karate API lane, ~30 s per mutant
 *
 * Exit code: 0 only if every mutant was caught ("killed"), or, with
 * --expect-survivors M06,M07, if exactly those mutants survived.
 * Results: ../target/mutation-smoke/<lane>.json
 * Karate lane port: MUTATION_PORT, else PORT, else 3000.
 */

const { fork, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');

const serverDir = path.resolve(__dirname, '..');
const repoRoot = path.resolve(serverDir, '..');
const outDir = path.join(repoRoot, 'target', 'mutation-smoke');
const backupFile = path.join(outDir, 'pending-restore.json');
const REPORT_DIRS = ['karate-reports', 'surefire-reports'];

let pending = null; // { file, original } while a mutant is in the source

function writeBackup(file, original) {
  fs.mkdirSync(outDir, { recursive: true });
  fs.writeFileSync(backupFile, JSON.stringify({ file, original }));
  pending = { file, original };
}

function restorePending() {
  if (pending) {
    fs.writeFileSync(pending.file, pending.original);
    pending = null;
  }
  fs.rmSync(backupFile, { force: true });
}

function recoverFromEarlierRun() {
  if (!fs.existsSync(backupFile)) return;
  const { file, original } = JSON.parse(fs.readFileSync(backupFile, 'utf8'));
  fs.writeFileSync(file, original);
  fs.rmSync(backupFile, { force: true });
  console.error(`[mutation] restored ${path.relative(repoRoot, file)} left mutated by an interrupted run`);
}

for (const sig of ['SIGINT', 'SIGTERM', 'SIGHUP']) {
  process.on(sig, () => {
    restorePending();
    console.error(`[mutation] ${sig}: source restored, exiting`);
    process.exit(130);
  });
}

function copyReports(fromRoot, toRoot) {
  for (const d of REPORT_DIRS) {
    const from = path.join(fromRoot, d);
    if (!fs.existsSync(from)) continue;
    fs.rmSync(path.join(toRoot, d), { recursive: true, force: true });
    fs.cpSync(from, path.join(toRoot, d), { recursive: true });
  }
}

const MUTANTS = [
  { id: 'M01', file: 'rules/waste-medically-unlikely-units.js', from: '(line.units || 0) <= limit', to: '(line.units || 0) < limit', regression: 'MUE limit becomes exclusive (units == limit fires)' },
  { id: 'M02', file: 'rules/abuse-excessive-frequency.js', from: '> window.windowDays) return false', to: '>= window.windowDays) return false', regression: 'frequency window loses its inclusive last day' },
  { id: 'M03', file: 'rules/abuse-excessive-frequency.js', from: 'totalOccurrences <= window.maxOccurrences', to: 'totalOccurrences < window.maxOccurrences', regression: 'frequency limit off by one (fires at the limit)' },
  { id: 'M04', file: 'rules/waste-duplicate-service.js', from: '> WINDOW_DAYS) return false', to: '>= WINDOW_DAYS) return false', regression: 'duplicate-service window loses day 30' },
  { id: 'M05', file: 'rules/fraud-duplicate-claim.js', from: 'amountsEqual(l.billedAmount, line.billedAmount)', to: 'true', regression: 'duplicate check ignores billed amount' },
  { id: 'M06', file: 'rules/abuse-upcoding.js', from: 'const MIN_TIER = 2;', to: 'const MIN_TIER = 3;', regression: 'tier-2 E/M upcoding no longer flagged' },
  { id: 'M07', file: 'rules/waste-unnecessary-pattern.js', from: 'const MIN_TIER = 3;', to: 'const MIN_TIER = 2;', regression: 'tier-2 imaging flagged as unnecessary' },
  { id: 'M08', file: 'rules/fraud-phantom-billing.js', from: 'encounter.serviceDate !== claim.serviceDate', to: 'false', regression: 'phantom billing ignores encounter date mismatch' },
  { id: 'M09', file: 'rules/_shared.js', from: "c.claimId !== currentClaimId && c.status !== 'DRAFT'", to: 'c.claimId !== currentClaimId', regression: 'DRAFT claims count as billing history' },
  { id: 'M10', file: 'rules/_shared.js', from: '  ADJUST: 3,\n  MANUAL_REVIEW: 2,', to: '  ADJUST: 1,\n  MANUAL_REVIEW: 2,', regression: 'MANUAL_REVIEW outranks ADJUST (co-firing claims paid in full)' },
  { id: 'M11', file: 'pipeline/adjudicator.js', from: 'round2(paid * 0.5)', to: 'round2(paid * 0.4)', regression: 'ADJUST reduction is 40% instead of 50%' },
  { id: 'M12', file: 'pipeline/adjudicator.js', from: '    paid = 0;\n    patientResponsibility = 0;', to: '    paid = 0;', regression: 'denied claim still bills the patient' },
];

function parseArgs(argv) {
  const lane = argv.includes('--lane') ? argv[argv.indexOf('--lane') + 1] : 'unit';
  if (!['unit', 'karate'].includes(lane)) throw new Error(`unknown lane ${lane}`);
  const i = argv.indexOf('--expect-survivors');
  const expectSurvivors = i >= 0 ? argv[i + 1].split(',').filter(Boolean).sort() : [];
  return { lane, expectSurvivors };
}

function runUnitLane() {
  const r = spawnSync(process.execPath, ['--test', 'test/**/*.test.js'], { cwd: serverDir, encoding: 'utf8' });
  const failLine = (r.stdout || '').split('\n').find((l) => /^ℹ fail \d+/.test(l)) || '';
  return { exitCode: r.status, detail: failLine.trim() };
}

function health(port) {
  return new Promise((resolve) => {
    const req = http.get({ host: '127.0.0.1', port, path: '/health', timeout: 1500 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function runKarateLane(mutantId) {
  const port = process.env.MUTATION_PORT || process.env.PORT || '3000';
  if (await health(port)) {
    // Another server would answer the tests from unmutated code, so every mutant would "survive".
    throw new Error(`port ${port} already serves /health; stop that server or set MUTATION_PORT`);
  }
  const child = fork(path.join(serverDir, 'index.js'), [], { cwd: serverDir, env: { ...process.env, PORT: port }, stdio: 'ignore' });
  const exited = new Promise((resolve) => child.once('exit', resolve));
  try {
    const until = Date.now() + 30000;
    while (!(await health(port))) {
      if (child.exitCode !== null) return { exitCode: 2, detail: `server exited with code ${child.exitCode}` };
      if (Date.now() > until) return { exitCode: 2, detail: 'server not healthy' };
      await new Promise((r) => setTimeout(r, 250));
    }
    const env = { ...process.env, BASE_URL: `http://localhost:${port}` };
    // Karate logs are large; stream them to a file instead of buffering (spawnSync maxBuffer).
    const logDir = path.join(repoRoot, 'target', 'mutation-smoke');
    fs.mkdirSync(logDir, { recursive: true });
    const log = fs.openSync(path.join(logDir, 'karate-lane-last-run.log'), 'w');
    const opts = { cwd: repoRoot, env, stdio: ['ignore', log, log] };
    const r =
      process.platform === 'win32'
        ? spawnSync(`"${path.join(repoRoot, 'mvnw.cmd')}" -B -q test`, { ...opts, shell: true })
        : spawnSync(path.join(repoRoot, 'mvnw'), ['-B', '-q', 'test'], opts);
    fs.closeSync(log);
    let detail = '';
    const summaryFile = path.join(repoRoot, 'target', 'karate-reports', 'karate-summary-json.txt');
    try {
      const s = JSON.parse(fs.readFileSync(summaryFile, 'utf8'));
      detail = `karate passed=${s.scenariosPassed} failed=${s.scenariosfailed}`;
      const perMutant = path.join(outDir, 'karate');
      fs.mkdirSync(perMutant, { recursive: true });
      fs.copyFileSync(summaryFile, path.join(perMutant, `${mutantId}-summary.json`));
    } catch (_) {
      detail = 'no karate summary';
    }
    return { exitCode: r.status, detail };
  } finally {
    child.kill();
    await Promise.race([exited, new Promise((r) => setTimeout(r, 5000))]);
  }
}

async function main() {
  const { lane, expectSurvivors } = parseArgs(process.argv.slice(2));
  recoverFromEarlierRun();
  const runLane = lane === 'unit' ? async () => runUnitLane() : runKarateLane;

  const sanity = await runLane('clean');
  if (sanity.exitCode !== 0) {
    console.error(`[mutation] the ${lane} lane is not green on unmodified code (${sanity.detail}); aborting.`);
    process.exit(2);
  }
  // Keep the clean run's reports; mutant runs overwrite target/karate-reports.
  const cleanCopy = path.join(outDir, 'clean-reports');
  if (lane === 'karate') copyReports(path.join(repoRoot, 'target'), cleanCopy);
  try {
    await runMutants(lane, runLane, expectSurvivors);
  } finally {
    if (lane === 'karate') copyReports(cleanCopy, path.join(repoRoot, 'target'));
  }
}

async function runMutants(lane, runLane, expectSurvivors) {
  const results = [];
  for (const m of MUTANTS) {
    const file = path.join(serverDir, m.file);
    const original = fs.readFileSync(file, 'utf8');
    // Patterns are written with \n; match the checkout's line endings (CRLF on Windows autocrlf).
    const eol = original.includes('\r\n') ? '\r\n' : '\n';
    const from = m.from.replace(/\n/g, eol);
    const to = m.to.replace(/\n/g, eol);
    const occurrences = original.split(from).length - 1;
    if (occurrences !== 1) {
      results.push({ ...m, status: 'INVALID', detail: `pattern found ${occurrences} times` });
      console.log(`${m.id} INVALID  ${m.regression}  (pattern found ${occurrences} times)`);
      continue;
    }
    writeBackup(file, original);
    fs.writeFileSync(file, original.replace(from, to));
    try {
      const outcome = await runLane(m.id);
      results.push({ ...m, status: outcome.exitCode === 0 ? 'SURVIVED' : 'KILLED', detail: outcome.detail });
    } finally {
      restorePending();
    }
    const last = results[results.length - 1];
    console.log(`${last.id} ${last.status.padEnd(8)} ${m.regression}  (${last.detail})`);
  }

  const killed = results.filter((r) => r.status === 'KILLED').length;
  const summary = { lane, mutants: results.length, killed, survived: results.filter((r) => r.status === 'SURVIVED').length, invalid: results.filter((r) => r.status === 'INVALID').length, results };
  fs.mkdirSync(outDir, { recursive: true });
  fs.writeFileSync(path.join(outDir, `${lane}.json`), JSON.stringify(summary, null, 2));
  console.log(`[mutation] lane=${lane} killed ${killed}/${results.length}`);
  const survivors = results.filter((r) => r.status !== 'KILLED').map((r) => r.id).sort();
  const ok = survivors.join(',') === expectSurvivors.join(',');
  if (!ok && expectSurvivors.length) {
    console.error(`[mutation] expected survivors [${expectSurvivors}] but got [${survivors}]`);
  }
  process.exitCode = ok ? 0 : 1;
}

main().catch((err) => {
  restorePending();
  console.error(`[mutation] ${err.message || err}`);
  process.exit(2);
});
