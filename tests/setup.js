'use strict';
// Common test bootstrap: temp data dir, env, and discord.js/sharp resolution fallbacks.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const Module = require('node:module');

const extra = [];
// Stubs are a last resort only: real installed packages always win (NODE_PATH is searched after node_modules).
extra.push(path.join(__dirname, 'stubs', 'node_modules'));
if (process.env.TEST_EXTRA_NODE_PATH) extra.push(process.env.TEST_EXTRA_NODE_PATH);
if (extra.length) {
  process.env.NODE_PATH = [process.env.NODE_PATH, ...extra].filter(Boolean).join(path.delimiter);
  Module._initPaths();
}
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'dcm-test-'));
process.env.DATA_FILE = path.join(dir, 'data.json');
process.env.OWNER_ID = '111111111111111111';
process.env.DISCORD_TOKEN = 'test-token-aaaaaaaaaaaaaaaaaaaaaaaa.bbbbbb.cccccccccccccccccccccccccccc';
process.env.GEMINI_API_KEY_1 = 'AIzaFAKEKEYONEaaaaaaaaaaaaaaaaaaaaaaaaaaa';
process.env.GEMINI_API_KEY_2 = 'AIzaFAKEKEYTWObbbbbbbbbbbbbbbbbbbbbbbbbbb';
process.env.GEMINI_RPM = '1000';
delete process.env.PORT;
module.exports = { dir, dataFile: process.env.DATA_FILE };
