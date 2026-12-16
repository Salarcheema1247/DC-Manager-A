'use strict';
/**
 * Abuse / NSFW detection (rule based, instant, no AI needed).
 * Ported 1:1 from the Python bot: leet-speak, zero-width characters, repeated letters,
 * spaced-out letters, suffixes, Urdu script, adult links and NSFW phrases.
 * The owner can add custom_words / allow_words from the control panel.
 */
const { S } = require('../database/database');

const ABUSE_WORDS = [
  'madarchod', 'madrchod', 'maderchod', 'madharchod', 'behenchod', 'bhenchod', 'behnchod', 'bhnchod',
  'bhosdike', 'bhosdi', 'bhosda', 'bhosdika', 'bsdk', 'chutiya', 'chutiye', 'chutia', 'chutiyapa',
  'gandu', 'gaandu', 'gaand', 'harami', 'haramzada', 'haramzadi', 'haramkhor', 'kamina', 'kamine', 'kameena',
  'kutta', 'kutti', 'kutte', 'kuttay', 'randi', 'randwa', 'lund', 'lauda', 'lawda', 'lavde', 'lode', 'lodu', 'suar', 'suwar', 'kanjar', 'kanjri', 'bhosdiwala', 'bhosdiwale', 'chutmarike', 'gandmara',
  'fuck', 'motherfucker', 'bitch', 'bastard', 'asshole', 'shit', 'dick', 'dickhead', 'cunt', 'whore',
  'slut', 'douchebag', 'wanker', 'twat', 'nigger', 'nigga', 'faggot', 'retard',
];
const NSFW_WORDS = [
  'porn', 'porno', 'pornhub', 'xvideos', 'xnxx', 'xhamster', 'redtube', 'brazzers', 'onlyfans', 'hentai',
  'nude', 'nudes', 'blowjob', 'handjob', 'pussy', 'dildo', 'masturbate', 'masturbation', 'orgasm',
  'cumshot', 'sexting', 'sexchat', 'chudai', 'chudayi', 'chodai', 'xxx',
];
const NSFW_PHRASES = ['sex video', 'sex videos', 'sex chat', 'sex story', 'sex stories', 'send nudes',
  'nude pic', 'nude pics', 'blue film', 'porn video'];
const URDU_ABUSE = new Set(['حرامی', 'حرامزادہ', 'رنڈی', 'چوتیا', 'گانڈو', 'مادرچود', 'بہنچود', 'کمینہ']);

const ZW = /[\u200b\u200c\u200d\u2060\ufeff\u00ad]/g;
const LEET = { '@': 'a', 4: 'a', 0: 'o', 1: 'i', 3: 'e', $: 's', 5: 's', 7: 't' };
const SUFFIXES = ['s', 'es', 'ed', 'er', 'ers', 'ing', 'in', 'y', 'ty', 'z'];

const squash = (s) => s.replace(/(.)\1+/g, '$1');
function wordSet(words) {
  const out = new Set(words);
  for (const w of words) if (squash(w).length >= 4) out.add(squash(w));
  return out;
}
const ABUSE_SET = wordSet(ABUSE_WORDS);
const NSFW_SET = wordSet(NSFW_WORDS);
const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const NSFW_PHRASE_RE = new RegExp(`\\b(${NSFW_PHRASES.map((p) => escapeRe(squash(p))).join('|')})\\b`);
const ADULT_LINK_RE = /https?:\/\/\S*?(porn|xvideo|xnxx|xhamster|redtube|brazzers|onlyfans|hentai|rule34|erome)/i;
const SPACED_RE = /(?:\b[a-z]\b[\s.\-_*,]*){4,}/g;
const isAlpha = (ch) => /\p{L}/u.test(ch);

/** m@darchod -> madarchod (only symbols/digits that touch a letter are replaced). */
function deleet(t) {
  const chars = Array.from(t);
  return chars.map((ch, i) => {
    if (Object.prototype.hasOwnProperty.call(LEET, ch) && ((i > 0 && isAlpha(chars[i - 1])) || (i + 1 < chars.length && isAlpha(chars[i + 1])))) return LEET[ch];
    return ch;
  }).join('');
}

function hit(token, words) {
  const cands = new Set([token, squash(token)]);
  for (const c of [...cands]) {
    for (const suf of SUFFIXES) {
      if (c.endsWith(suf) && c.length - suf.length >= 3) cands.add(c.slice(0, -suf.length));
    }
  }
  for (const c of cands) if (words.has(c)) return true;
  return false;
}

/** Returns [kind, matched]; kind is 'abuse' | 'nsfw' | null. */
function findOffense(text, nsfw = true) {
  if (!text) return [null, ''];
  let t = String(text).normalize('NFKC').replace(ZW, '').toLowerCase();
  for (const tok of t.match(/[\u0600-\u06ff]+/g) || []) if (URDU_ABUSE.has(tok)) return ['abuse', tok];
  t = deleet(t);
  const allow = new Set(S('allow_words'));
  const custom = new Set(S('custom_words'));
  const abuse = new Set([...ABUSE_SET, ...custom]);
  for (const w of custom) if (squash(w).length >= 4) abuse.add(squash(w));
  for (const tok of t.match(/[a-z]+/g) || []) {
    if (allow.has(tok) || allow.has(squash(tok))) continue;
    if (hit(tok, abuse)) return ['abuse', tok];
    if (nsfw && hit(tok, NSFW_SET)) return ['nsfw', tok];
  }
  for (const m of t.matchAll(SPACED_RE)) {
    const joined = m[0].replace(/[^a-z]/g, '');
    if (allow.has(joined)) continue;
    if (hit(joined, abuse)) return ['abuse', joined];
    if (nsfw && hit(joined, NSFW_SET)) return ['nsfw', joined];
  }
  if (nsfw) {
    const sq = squash(t.replace(/[^a-z]+/g, ' '));
    const pm = sq.match(NSFW_PHRASE_RE);
    if (pm) return ['nsfw', pm[0]];
    if (ADULT_LINK_RE.test(text)) return ['nsfw', 'adult link'];
  }
  return [null, ''];
}

module.exports = { findOffense, ABUSE_WORDS, NSFW_WORDS, squash, deleet };
