'use strict';

/**
 * API-lane coverage: how much of the Layer A server does the Karate suite
 * actually execute?
 *
 *   cd server && npm run coverage:api                      # default Karate profile
 *   cd server && npm run coverage:api -- -Dkarate.options="--tags @rules"
 *
 * 1. Starts index.js as a child process with NODE_V8_COVERAGE set.
 * 2. Waits for GET /health (bounded: 30 s).
 * 3. Runs the Maven/Karate suite against it (BASE_URL points at the child).
 * 4. Asks the child to exit over IPC so V8 flushes coverage.
 * 5. Renders a c8 report (all server source files are in the denominator,
 *    including files the suite never loads) into target/coverage/server-api-lane.
 *
 * The exit code is the Maven exit code, so a failing suite is never hidden.
 * Port: COVERAGE_PORT, else PORT, else 3000.
 */

const { fork, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');

const serverDir = path.resolve(__dirname, '..');
const repoRoot = path.resolve(serverDir, '..');
const port = process.env.COVERAGE_PORT || process.env.PORT || '3000';
const rawDir = path.join(repoRoot, 'target', 'coverage', 'server-api-lane-raw');
const reportDir = path.join(repoRoot, 'target', 'coverage', 'server-api-lane');

function getHealth() {
  return new Promise((resolve) => {
    const req = http.get({ host: '127.0.0.1', port, path: '/health', timeout: 2000 }, (res) => {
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

async function waitForHealth(deadlineMs) {
  const until = Date.now() + deadlineMs;
  while (Date.now() < until) {
    if (await getHealth()) return true;
    await new Promise((r) => setTimeout(r, 250));
  }
  return false;
}

async function main() {
  fs.rmSync(rawDir, { recursive: true, force: true });
  fs.mkdirSync(rawDir, { recursive: true });

  if (await getHealth()) {
    console.error(`[coverage] port ${port} already serves /health; stop that server or set COVERAGE_PORT.`);
    process.exit(2);
  }

  const child = fork(path.join(serverDir, 'index.js'), [], {
    cwd: serverDir,
    env: { ...process.env, PORT: port, NODE_V8_COVERAGE: rawDir },
    execArgv: ['--require', path.join(__dirname, 'coverage-preload.js')],
    stdio: ['ignore', 'inherit', 'inherit', 'ipc'],
  });
  const exited = new Promise((resolve) => child.once('exit', resolve));

  if (!(await waitForHealth(30000))) {
    console.error('[coverage] server did not become healthy within 30 s');
    child.kill();
    process.exit(2);
  }

  const mvnArgs = ['-B', '-q', 'test', ...process.argv.slice(2)];
  const mvnEnv = { ...process.env, BASE_URL: `http://localhost:${port}` };
  let mvn;
  if (process.platform === 'win32') {
    // .cmd files need a shell on Windows; build one quoted command line.
    const quote = (a) => (/[\s"]/.test(a) ? `"${a.replace(/"/g, '\\"')}"` : a);
    const cmd = [`"${path.join(repoRoot, 'mvnw.cmd')}"`, ...mvnArgs.map(quote)].join(' ');
    mvn = spawnSync(cmd, { cwd: repoRoot, stdio: 'inherit', shell: true, env: mvnEnv });
  } else {
    mvn = spawnSync(path.join(repoRoot, 'mvnw'), mvnArgs, { cwd: repoRoot, stdio: 'inherit', env: mvnEnv });
  }
  if (mvn.error) console.error(`[coverage] could not start Maven: ${mvn.error.message}`);

  child.send('flush-and-exit');
  await exited;

  const c8 = path.join(serverDir, 'node_modules', 'c8', 'bin', 'c8.js');
  const report = spawnSync(
    process.execPath,
    [
      c8,
      'report',
      '--temp-directory', rawDir,
      '--report-dir', reportDir,
      '--reporter=text-summary',
      '--reporter=json-summary',
      '--reporter=text',
      '--all',
      '--include', '*.js',
      '--include', 'rules/**',
      '--include', 'pipeline/**',
      '--include', 'routes/**',
      '--exclude', 'scripts/**',
      '--exclude', 'test/**',
    ],
    { cwd: serverDir, stdio: 'inherit' }
  );
  if (report.status !== 0) console.error('[coverage] c8 report failed');

  const mvnStatus = mvn.status === null ? 1 : mvn.status;
  console.log(`[coverage] maven exit=${mvnStatus}; report: ${path.relative(repoRoot, reportDir)}`);
  process.exit(mvnStatus);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
