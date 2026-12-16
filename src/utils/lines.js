'use strict';
/** Human-style message templates (Roman Urdu / Hinglish, same tone as the original bot). */
const WELCOME_LINES = [
  '**{s}** mein welcome! 🎉 Rules zaroor padh lena aur kuch poochna ho to mujhe ({b}) bol dena.',
  '**{s}** ka hissa banne par khush aamdeed! 🙌 Pehle rules parh lena, phir maze karo. Koi sawal ho to mujhe ({b}) bata dena.',
  'Aap **{s}** mein aa gaye, welcome! 😎 Rules ek nazar dekh lena aur madad chahiye to mujhe ({b}) bula lena.',
  '**{s}** mein khush aamdeed! 🤝 Gup shup karo, rules ka khayal rakho, aur kuch poochna ho to mujhe ({b}) bol dena.',
];
const LEAVE_LINES = [
  '**{n}** ne server chhor diya 😔 jahan bhi rahe khush rahe.',
  '**{n}** ne alvida keh diya 🥲 darwaza khula hai, wapas aana chaho to aa jana 👋',
  'Alvida **{n}**! Umeed hai phir milenge 🤝',
  '**{n}** ab hamare saath nahi hai. Khuda hafiz!',
];
const LEVELUP_LINES = [
  'Wah {m}! Level {l} ho gaya tumhara 🔥 chhaye hue ho!',
  '{m} ne level {l} cross kar liya 🎉 mubarak ho yaar!',
  'Oye hoye! {m} ab level {l} par hai 😎 chalo party do.',
  '{m} level {l}! Lagta hai yahan kaafi time laga rahe ho 😄',
  'Mubarak {m}, level {l} unlock 🙌',
];
const CALM_LINES = [
  'Yaar thanda karo sab 😅 aaram se baat karo, warna mods ko beech me aana padega.',
  'Chalo chalo, mahol garam ho raha hai. Thori der saans lo aur pyaar se baat karo 🙏',
  'Dosto, jhagra mat karo, gussa dilane se kisi ko kuch nahi milta. Chill karo 🕊️',
  'Arre arre, sab theek? Baat ko normal rakho yaar, warna mujhe action lena parega.',
];
const WARN_LINES = [
  '{m} yaar, {r} yahan nahi chalta. {a}.',
  '{m} thora dhyan se, {r} allowed nahi hai. {a}.',
  'Oye {m}, {r} wali cheez band karo please 🙏 ({a})',
  '{m} dobara ye mat karna, {r} se server ka mahol kharab hota hai. {a}.',
];
const REASON_CASUAL = {
  'Abusive language': 'gaali galoch',
  'Harassment / targeted abuse': 'kisi ko gaali dena / tang karna',
  'NSFW content': 'ganda/NSFW content',
  Spam: 'spam',
  'Link from brand-new member': 'naye members ka link bhejna',
};
const OFFENSE_LABEL = {
  abuse: 'Abusive language',
  harassment: 'Harassment / targeted abuse',
  nsfw: 'NSFW content',
  spam: 'Spam',
  link: 'Link from brand-new member',
};
const KIND_LABEL = {
  abuse: 'Abusive language', harassment: 'Harassment', nsfw: 'NSFW', spam: 'Spam', link: 'New-member links',
  raid: 'Raid', fight: 'Fights', manual: 'Manual actions',
};

/** Fill {placeholders} in a template. */
const fill = (tpl, vars) => tpl.replace(/\{(\w+)\}/g, (_, k) => (vars[k] === undefined ? `{${k}}` : String(vars[k])));

module.exports = { WELCOME_LINES, LEAVE_LINES, LEVELUP_LINES, CALM_LINES, WARN_LINES, REASON_CASUAL, OFFENSE_LABEL, KIND_LABEL, fill };
