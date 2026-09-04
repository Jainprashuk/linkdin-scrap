// Runs harvest.js against a synthetic DOM shaped like LinkedIn's CURRENT
// content-search markup (SDUI: [data-testid="lazy-column"], hashed classes, no
// activity urn anywhere). The shapes here were copied from a live probe, not
// invented -- see the comment block in harvest.js.
//
//   node tests/harvest_js_test.mjs
//
// This proves the collector logic. It cannot prove LinkedIn's markup still
// matches; only a live `jl harvest --dry-run` does that.

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const SOURCE = readFileSync(new URL('../src/jobleads/harvest.js', import.meta.url), 'utf8')
  .trim()
  .replace(/;$/, '');

// --- minimal DOM stubs ----------------------------------------------------- //

const selectorNeedle = (selector) => selector.match(/href\*="([^"]+)"/)?.[1] ?? '';
const anchor = (href) => ({ href, getAttribute: () => null });

class El {
  constructor({ attrs = {}, text = '', anchors = [], children = [] } = {}) {
    this.attrs = attrs;
    this.innerText = text;
    this.anchors = anchors;
    this.children = children;
  }
  getAttribute(name) {
    return name in this.attrs ? this.attrs[name] : null;
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  }
  querySelectorAll(selector) {
    if (selector === 'a[href]') return this.anchors;
    const needles = selector.split(',').map((s) => selectorNeedle(s.trim()));
    return this.anchors.filter((a) => needles.some((n) => n && a.href.includes(n)));
  }
}

function domOf(elements) {
  globalThis.document = {
    querySelectorAll: (selector) =>
      elements.filter((el) =>
        selector
          .split(',')
          .map((s) => s.trim())
          .some((s) => {
            const exact = s.match(/\[([\w-]+)="([^"]+)"\]/);
            if (exact) return el.getAttribute(exact[1]) === exact[2];
            const fuzzy = s.match(/\[([\w-]+)\*="([^"]+)"\]/);
            return fuzzy && (el.getAttribute(fuzzy[1]) ?? '').includes(fuzzy[2]);
          })
      ),
  };
}

const harvest = eval(`(${SOURCE})`);

// --- the fixtures ---------------------------------------------------------- //

// Real shape: marker line, author, degree, headline, age, Follow, body, chrome.
const POST_TEXT = [
  'Feed post',
  '',
  'Sonal Bajpai',
  ' • 3rd+',
  '',
  'Assistant Manager @ EXL | HR Analytics',
  '',
  '1h • Edited • ',
  '',
  'Follow',
  '',
  'EXL Hiring | Senior Full Stack Developer (React + Django)',
  'Gurugram | 2-4 years | Share your CV at hr@exl.com',
  '',
  '1 repost',
  '',
  'Like',
  'Comment',
  'Repost',
  'Send',
].join('\n');

const COMPANY_POST_TEXT = [
  'Feed post',
  '',
  'Affluence Travels',
  '',
  '41m • ',
  '',
  'Follow',
  '',
  '**Hiring: MERN Stack Developer — Travel/OTA (Gurgaon, on-site)**',
  'Mail us. 3 openings.',
  '',
  'Like',
  'Comment',
].join('\n');

const post = (text, anchors) =>
  new El({ attrs: { 'data-display-contents': 'true' }, text, anchors });

const spacer = () => new El({ attrs: {}, text: '' });

const column = new El({
  attrs: { 'data-testid': 'lazy-column', 'data-component-type': 'LazyColumn' },
  children: [
    post(POST_TEXT, [
      anchor('https://www.linkedin.com/in/sonal-bajpai-0529705b/'),
      anchor('https://www.linkedin.com/in/sonal-bajpai-0529705b/'), // repeated in real markup
      anchor(
        'https://www.linkedin.com/safety/go/?url=https%3A%2F%2Flnkd%2Ein%2FdTfkTpBg&urlhash=5mq1&mt=o6I1'
      ),
      anchor('https://www.linkedin.com/search/results/all/?keywords=%23hiring&origin=HASH_TAG_FROM_FEED'),
      anchor('javascript:void(0)'),
    ]),
    spacer(),
    post(COMPANY_POST_TEXT, [
      anchor('https://www.linkedin.com/company/affluencetravels/posts/'),
      anchor('mailto:HR@affluencetravels.com'),
    ]),
    spacer(),
    // the feedback prompt LinkedIn interleaves -- too short to be a post
    new El({ attrs: {}, text: 'Are these results helpful? Your feedback helps us' }),
    // the same post again, as a virtualised re-render
    post(POST_TEXT, [anchor('https://www.linkedin.com/in/sonal-bajpai-0529705b/')]),
  ],
});

domOf([column]);
const out = harvest();

// --- assertions ------------------------------------------------------------ //

assert.equal(out.length, 2, 'two posts; spacers, the prompt and the re-render dropped');

const [person, company] = out;

assert.equal(person.urn, null, 'SDUI markup exposes no activity urn');
assert.equal(person.authorUrl, 'https://www.linkedin.com/in/sonal-bajpai-0529705b');
assert.match(person.text, /EXL Hiring/);
assert.deepEqual(
  person.links,
  [
    // deduped, javascript: and mailto: removed; everything else is left for
    // Python to unwrap (/safety/go) and filter (/in/, /search/) -- the JS stays
    // dumb on purpose, because Python is where that logic is tested.
    'https://www.linkedin.com/in/sonal-bajpai-0529705b/',
    'https://www.linkedin.com/safety/go/?url=https%3A%2F%2Flnkd%2Ein%2FdTfkTpBg&urlhash=5mq1&mt=o6I1',
    'https://www.linkedin.com/search/results/all/?keywords=%23hiring&origin=HASH_TAG_FROM_FEED',
  ],
  'repeated hrefs deduped, javascript: dropped'
);
assert.deepEqual(person.mailtos, []);

assert.equal(
  company.authorUrl,
  'https://www.linkedin.com/company/affluencetravels',
  '/posts suffix stripped from a company page link'
);
assert.deepEqual(company.mailtos, ['HR@affluencetravels.com'], 'mailto: beats any regex');
assert.deepEqual(
  company.links,
  ['https://www.linkedin.com/company/affluencetravels/posts/'],
  'the mailto is reported separately, not as a link'
);

// --- old markup still works, in case of a rollback or an A/B --------------- //

domOf([
  new El({
    attrs: { 'data-urn': 'urn:li:activity:7012345678901234567' },
    text: 'Feed post\n\nOld Recruiter\n\n2h • \n\nFollow\n\nHiring React engineers in Gurugram, 2 years.',
    anchors: [anchor('https://www.linkedin.com/in/oldrecruiter/')],
  }),
]);
const legacy = harvest();
assert.equal(legacy.length, 1);
assert.equal(legacy[0].urn, 'urn:li:activity:7012345678901234567');

console.log(`harvest.js ok — ${out.length} posts from the SDUI column, legacy fallback intact`);
