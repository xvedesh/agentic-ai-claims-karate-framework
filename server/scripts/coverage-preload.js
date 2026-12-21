'use strict';

/**
 * Test-only preload used by scripts/coverage-api-lane.js.
 *
 * NODE_V8_COVERAGE writes coverage only when the process exits normally.
 * Background node processes on Windows cannot receive SIGINT/SIGTERM from a
 * parent, so the harness asks the server to exit over the IPC channel instead.
 * This file is never loaded by `npm start`.
 */
process.on('message', (message) => {
  if (message === 'flush-and-exit') {
    process.exit(0);
  }
});
