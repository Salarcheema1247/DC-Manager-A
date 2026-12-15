'use strict';
// Syntax-checks every .js file under src/ and tests/ (no dependencies needed).
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
function walk(d, out = []) {
  for (const f of fs.readdirSync(d, { withFileTypes: true })) {
    if (f.name === 'node_modules') continue;
    const p = path.join(d, f.name);
    if (f.isDirectory()) walk(p, out); else if (f.name.endsWith('.js')) out.push(p);
  }
  return out;
}
let bad = 0;
for (const dir of ['src', 'tests', 'scripts']) {
  for (const f of walk(path.join(__dirname, '..', dir))) {
    const r = spawnSync(process.execPath, ['--check', f], { encoding: 'utf8' });
    if (r.status !== 0) { bad += 1; console.error(`SYNTAX ERROR ${f}\n${r.stderr}`); }
  }
}
console.log(bad ? `${bad} file(s) with errors` : 'All files: syntax OK');
process.exit(bad ? 1 : 0);
