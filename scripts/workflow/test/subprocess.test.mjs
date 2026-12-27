import assert from 'node:assert/strict';
import childProcess from 'node:child_process';
import fs from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { git } from '../lib/core.mjs';
import { gh, refreshInBackground } from '../lib/delivery.mjs';
import { runChecks } from '../verify.mjs';

test('the background refresh and its child commands each hide their Windows console', (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'workflow-test-'));
  const offline = process.env.WF_OFFLINE;
  const refresh = t.mock.method(childProcess, 'spawn', () => ({ unref() {} }));
  const exec = t.mock.method(childProcess, 'execFileSync', (file) => file === 'gh' ? '[]' : 'main\n');
  const shell = t.mock.method(childProcess, 'spawnSync', () => ({ status: 0, stdout: 'ok' }));
  syncBuiltinESMExports();
  try {
    delete process.env.WF_OFFLINE;
    assert.equal(refreshInBackground(root), true);
    assert.deepEqual(gh(root, ['run', 'list']), []);
    assert.equal(git(root, ['branch', '--show-current']), 'main');
    assert.equal(runChecks(root, [{ id: 'AC-1', cmd: 'check' }])[0].output, 'ok');

    const options = refresh.mock.calls[0].arguments[2];
    assert.equal(options.detached, true);
    assert.equal(options.windowsHide, true);
    assert.deepEqual(exec.mock.calls.map(({ arguments: [file, , opts] }) => [file, opts.windowsHide]),
      [['gh', true], ['git', true]]);
    assert.equal(shell.mock.calls[0].arguments[1].windowsHide, true);
  } finally {
    t.mock.restoreAll();
    syncBuiltinESMExports();
    if (offline === undefined) delete process.env.WF_OFFLINE;
    else process.env.WF_OFFLINE = offline;
    fs.rmSync(root, { recursive: true, force: true });
  }
});
