'use strict';
require('./setup');
const test = require('node:test');
const assert = require('node:assert/strict');
const { findOffense } = require('../src/moderation/words');
const db = require('../src/database/database');

const kind = (t, nsfw = true) => findOffense(t, nsfw)[0];

test('detects plain, repeated-letter, leet, spaced and Urdu abuse', () => {
  assert.equal(kind('you are a chutiya'), 'abuse');
  assert.equal(kind('fuuuuck off'), 'abuse');
  assert.equal(kind('m@darchod'), 'abuse');
  assert.equal(kind('f u c k'), 'abuse');
  assert.equal(kind('tu حرامی hai'), 'abuse');
  assert.equal(kind('shitty day'), 'abuse'); // suffix handling
});

test('detects NSFW words, phrases and adult links (and respects nsfw=false)', () => {
  assert.equal(kind('send nudes please'), 'nsfw');
  assert.equal(kind('check https://www.pornhub.com/x'), 'nsfw');
  assert.equal(kind('xxx'), 'nsfw');
  assert.equal(kind('send nudes please', false), null);
});

test('normal chat is not flagged', () => {
  for (const t of ['hello bhai kya haal hai', 'Assalam o alaikum', 'what is the weather today?', 'bohat acha game tha', 'class assignment submit karo', 'the classic scunthorpe problem']) {
    assert.equal(kind(t), null, t);
  }
});

test('owner custom words and allow-list work', () => {
  db.setSetting('custom_words', ['badwordxyz']);
  assert.equal(kind('lol badwordxyz'), 'abuse');
  db.setSetting('allow_words', ['badwordxyz', 'kutta']);
  assert.equal(kind('lol badwordxyz'), null);
  assert.equal(kind('mera kutta'), null);
  db.setSetting('custom_words', []); db.setSetting('allow_words', []);
});
