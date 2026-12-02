#!/usr/bin/env node
// Reports whether code has changed since the active iteration's state.md was last updated.
// Exit 0 = fresh, 1 = stale. Hooks call the library directly.
import { findRoot } from './lib/core.mjs';
import { evaluateStop } from './lib/stop.mjs';

const result = evaluateStop(findRoot(process.cwd()));
if (result.stale) {
  console.log(result.message);
  process.exit(1);
}
console.log('State is up to date.');
