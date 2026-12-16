'use strict';
/**
 * Small logger with secret redaction. API keys / tokens are never printed:
 * every string passes through redact() before it reaches stdout/stderr.
 */
const util = require('node:util');

const secrets = new Set();

function addSecret(value) {
  const s = String(value || '');
  if (s.length >= 8) secrets.add(s);
}

function redact(text) {
  let t = String(text);
  for (const s of secrets) t = t.split(s).join('[REDACTED]');
  // Google API keys and Discord bot tokens, even if they were never registered.
  t = t.replace(/AIza[0-9A-Za-z_\-]{20,}/g, '[REDACTED]');
  t = t.replace(/[MNO][A-Za-z\d_-]{23,27}\.[\w-]{6}\.[\w-]{27,}/g, '[REDACTED]');
  return t;
}

function format(args) {
  return args
    .map((a) => {
      if (a instanceof Error) return a.stack || `${a.name}: ${a.message}`;
      if (typeof a === 'string') return a;
      return util.inspect(a, { depth: 3, breakLength: Infinity });
    })
    .join(' ');
}

function stamp() {
  return new Date().toISOString();
}

function out(level, stream, args) {
  stream.write(`${stamp()} [${level}] ${redact(format(args))}\n`);
}

module.exports = {
  addSecret,
  redact,
  debug: (...a) => { if (process.env.LOG_LEVEL === 'debug') out('DEBUG', process.stdout, a); },
  info: (...a) => out('INFO', process.stdout, a),
  warn: (...a) => out('WARN', process.stderr, a),
  error: (...a) => out('ERROR', process.stderr, a),
};
