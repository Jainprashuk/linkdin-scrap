# Implementation — how this actually harvests LinkedIn

The other docs tell you what to run. This one tells you what happens when you
run it, and why the code looks the way it does. Almost every non-obvious
decision in here exists because a naive version was tried first and failed
against the live site.

- [README.md](README.md) — reference: guardrails, scoring, store layout
- [GETTING-STARTED.md](GETTING-STARTED.md) — setup in order
- [TRACK-GMAIL.md](TRACK-GMAIL.md) / [TRACK-SCROLL.md](TRACK-SCROLL.md) — per-track runbooks
- **this file** — internals, and the discovery story behind them

Scale, for context: ~2,800 lines of source, ~2,000 lines of tests, 279 tests.

---

## The pipeline

```
  ┌─ your Chrome, that you logged into ────────────────────────┐
  │  real profile · real cookies · no automation flags         │
  │  DevTools protocol listening on 127.0.0.1:9222             │
  └───────────────────────────┬────────────────────────────────┘
                              │ CDP (local socket, not the network)
                    ┌─────────▼──────────┐
                    │  scroll_harvest.py │  navigate · scroll · read · repeat
                    └─────────┬──────────┘
                              │ page.evaluate()
                    ┌─────────▼──────────┐
                    │    harvest.js      │  reads the rendered DOM. Nothing else.
                    └─────────┬──────────┘
             raw: {urn, text, authorUrl, links, mailtos}
                              │
                    ┌─────────▼──────────┐
                    │ clean_post_text()  │  strip LinkedIn's chrome
                    │ extract()          │  emails · links · years · hiring?
                    │ score()            │  weighted rules from config.json
                    └─────────┬──────────┘
                              │  a lead
                    ┌─────────▼──────────┐
Gmail ──poll──────▶ │      store.py      │  dedupe on ext_id, atomic write
                    └─────────┬──────────┘
              ┌───────────────┼───────────────┐
     data/leads.json    runs/<stamp>.json   data/new-leads.json
     full state         one run, immutable   slim: what's new
```

Everything from `harvest.js` rightward is pure Python over strings, which is
why 279 tests can cover it without a browser.

---

## Part 1 — Getting a browser we're allowed to read from

### Why CDP instead of launching our own browser

`playwright.chromium.launch()` gives you a browser with
`navigator.webdriver === true`, no history, no extensions, no cookies and a
sterile fingerprint. Attaching over the Chrome DevTools Protocol to a Chrome
*you* started and *you* logged into means the session is genuinely yours: real
profile, real cookies, real fingerprint, no automation flags. You log in like a
person, once.

### Chrome refuses to open a debug port on your default profile

The first run failed with `connect ECONNREFUSED ::1:9222` even though Chrome
was demonstrably running with `--remote-debugging-port=9222`. Two separate
causes, both non-obvious.

**Cause one.** Since Chrome 136, Chrome **refuses to open a debug port when
`--user-data-dir` points at the default profile directory**. It starts
normally and the port silently never opens — no error, no log line you'd
notice. That's a deliberate security fix (an open debug port on your main
profile is a cookie-theft primitive) with no opt-out flag.

Verified directly: same Chrome, same flags, a throwaway `--user-data-dir` →
`DevTools listening on ws://127.0.0.1:9333/…`. Default profile dir → nothing.

So [chrome-debug.sh](chrome-debug.sh) uses a dedicated persistent profile at
`~/.job-leads/chrome-profile`. Still a real Chrome with a normal fingerprint
and no automation flags; you log into LinkedIn there once and the session
persists like any browser profile. The script also polls the port after
launching and reports the log tail if it never opens, rather than leaving you
to guess.

**Cause two.** `CDP_URL` was `http://localhost:9222`. Chrome binds the debug
port to **IPv4 only**, and on macOS `localhost` resolves to `::1` first — hence
`ECONNREFUSED ::1:9222` even once the port was open. It is now hard-coded to
`127.0.0.1`, and a test asserts that so nobody "tidies" it back.

### Logged out looks exactly like being blocked

`_logged_in()` reads the cookie jar for `li_at`, LinkedIn's session cookie —
read-only, no navigation, no request. It runs **before** any page load.

That check exists because of a specific false alarm: logged out, LinkedIn
serves an authwall, and the authwall trips the checkpoint detector. Without the
pre-flight you'd be told "you've been flagged, stop for a week" when the truth
is "log in". Two failure modes, opposite responses, identical symptom.

---

## Part 2 — What LinkedIn actually serves (the part that matters)

The build plan assumed posts carry `data-urn` attributes and the page scrolls.
Both were wrong. Everything here was established by probing the live page and
is why the harvester works at all.

### There is no post ID anywhere

Content search is now **SDUI** — server-driven UI: `data-sdui-screen`,
`data-component-type="LazyColumn"`, and machine-hashed class names like
`_2b83701f`. Probes for `[data-urn]`, `[data-id]`,
`[data-chameleon-result-urn]` all returned **0**. A regex sweep of
`document.documentElement.outerHTML` for `urn:li:activity:\d+` and
`activity-\d{15,}` found **nothing** — not in an attribute, not in the markup,
not in a single href.

There is no post identifier to read. That drove the design in Part 5.

### The document does not scroll

`window.scrollY` stayed at `0` through every scroll attempt, and
`document.body.scrollHeight` was ~717px on a page showing dozens of posts.
The app scrolls inside **`<main id="workspace">`** (`overflow-y: scroll`,
`scrollHeight` 2603 vs `clientHeight` 608).

So `page.mouse.wheel()` does nothing unless the cursor happens to sit over that
container — which explained an early symptom where the *first* wheel worked
(the mouse had been moved) and every subsequent one didn't. The harvester now
finds the tallest scrollable container and advances it directly:

```js
const scrollers = [...document.querySelectorAll('main, div, section')]
  .filter((el) => el.scrollHeight > el.clientHeight + 40 && el.clientHeight > 200);
const el = scrollers.sort((a, b) => b.scrollHeight - a.scrollHeight)[0];
el.scrollTop = el.scrollTop + px;
```

Found by search, not by hard-coding `#workspace` — the id is no more a contract
than the class hashes. Verified: 8 steps grew the rendered post count 42 → 186
with `scrollHeight` climbing 2603 → 8827, i.e. the lazy loader firing normally.

### The results column is virtualised

LinkedIn **removes posts from the DOM once they scroll out of view**. The
column holds ~14 children at a time regardless of how far you've scrolled.

This is the single most important mechanical fact. Scroll eight screens and
read once at the end — the obvious implementation — and you get **one
screenful of eight**. Measured: 6–7 posts per search. Reading after *every*
scroll and merging gives 30+ per search, and the full run went from 26 to 75
posts. Same requests, same page loads, same everything except when we look.

Reading is a local CDP call. It costs LinkedIn nothing and is invisible to
them — the only thing they see is the scroll-triggered lazy loads they'd get
from a human.

### Four things that arrive free

- **The full post body is in the DOM** without clicking "…see more". Probed:
  `seeMore === false` on posts of 1,700–2,600 characters. So emails buried at
  the bottom of a long JD are readable without a single click — which is what
  makes the zero-click rule survivable.
- **Hyperlinked addresses arrive as `mailto:` hrefs** — `mailto:HR@acme.com` —
  which beats any regex, exactly, every time.
- **Outbound links are wrapped**:
  `/safety/go/?url=https%3A%2F%2Flnkd%2Ein%2FdTfkTpBg&urlhash=…`. Without
  unwrapping that `url` parameter, *every apply link in every post* looks like
  linkedin.com chrome and gets dropped. Note the `%2E` — the dots are escaped
  too.
- **Hashtag links** (`/search/results/all/?keywords=%23hiring`) are stuffed
  into every recruiter post and are pure noise.

### Each result's text carries LinkedIn's chrome at both ends

`innerText` on a result block looks like this:

```
Feed post                            ← marker
Sonal Bajpai                         ← author
 • 3rd+                              ← degree badge
Assistant Manager @ EXL | HR …       ← their headline
1h • Edited •                        ← age
Follow                               ← last header line
EXL Hiring | Senior Full Stack …     ← the post actually starts here
…
1 repost                             ← engagement chrome
Like  Comment  Repost  Send
```

Left in, the header poisons the title of every lead and the footer pads every
snippet with the same six words. `clean_post_text()` strips both ends
structurally — never by class name.

---

## Part 3 — The scroll loop

Per search, in [scroll_harvest.py](src/jobleads/scroll_harvest.py):

```python
page.goto(url, wait_until="domcontentloaded", timeout=45_000)
_sleep(); _guard(page)

seen: dict[str, dict] = {}
def absorb() -> None:
    for raw in page.evaluate(HARVEST_JS):
        lead = raw_to_lead(raw, muted=store.muted, query=query)
        previous = seen.get(lead["ext_id"])
        if previous is None or len(lead["snippet"]) > len(previous["snippet"]):
            seen[lead["ext_id"]] = lead

absorb()                                  # what's on screen before scrolling
stalled = 0
for _ in range(MAX_SCROLLS_PER_SEARCH):   # 8, hard-coded
    state = page.evaluate(SCROLL_JS, SCROLL_PIXELS)
    _sleep()                              # random 0.9–2.6s
    absorb()
    if state["after"] <= state["before"]:
        stalled += 1
        if stalled >= 2:
            break                         # end of results; nothing more loads
    else:
        stalled = 0
_guard(page)
```

Four things worth noting:

- **Merge keeps the longer text.** The same post read twice at different scroll
  positions can render at different lengths; the fuller version wins.
- **The stall break** ends a search early when the container stops moving twice
  — a thin query burns 2 scrolls, not 8. Fewer requests for no loss.
- **`_guard()` runs before and after**, checking the URL for
  `/checkpoint/`, `/authwall`, `/uas/login` and the body text for "unusual
  activity", "verify your identity" and similar. Any hit raises `Checkpoint`,
  which aborts the whole run and prints the stop-for-a-week message. Nothing
  retries.
- **The searches are capped at 4** even if the config offers more — you get a
  notice, not silence.

The URL is content search sorted by recency, never the home feed:

```
/search/results/content/?keywords={q}&datePosted="past-week"&sortBy="date_posted"
```

The feed is algorithmically chosen and hiring posts are a thin slice of it.
Content search sorted by date is a far denser surface for the same effort.

---

## Part 4 — The collector

[harvest.js](src/jobleads/harvest.js) is deliberately the dumbest component in
the system. It reads what is already drawn and returns raw objects:

```js
{ urn, text, authorUrl, links, mailtos }
```

No filtering, no scoring, no cleaning. All of that is Python, where it's
testable. The JS is 108 lines and every line is a read.

**Finding the posts.** Direct children of `[data-testid="lazy-column"]` (or
`[data-component-type="LazyColumn"]`), keeping those whose `innerText` starts
with `Feed post`, with a locale-independent fallback: any block over 80
characters that links to a person or a company page. Then a legacy branch for
`[data-urn*="activity"]`, in case of a rollback or an A/B.

**Never by class name.** LinkedIn's classes are build-hashed and rotate without
notice. Anchors are `data-testid`, `data-*`, and text shape only. A test greps
the file for `.artdeco`, `className`, `getElementsByClassName` and fails if any
appear — along with `.click(`, `fetch(`, `XMLHttpRequest` and `scrollIntoView`,
so the read-only property is enforced rather than promised.

**Author.** First `a[href*="/in/"]`, falling back to `a[href*="/company/"]`,
with `?query` and a trailing `/posts` stripped. Company pages post jobs too.

**Dedupe inside one read**, since a virtualised column can render the same post
twice: keyed on `urn|authorUrl|text.slice(0,200)`.

---

## Part 5 — Identity, without an identifier

No URN means no dedupe key and no permalink. The build plan explicitly warned
against hashing post text, because LinkedIn re-renders the same post truncated
on one pass and expanded on another.

That hazard doesn't apply here, for one specific reason: **we never click "…see
more", and the full body is in the DOM on every render.** What we hash is the
same string every time. So:

```python
def synth_ext_id(author_url, body):
    normalised = " ".join(body.split()).lower()[:300]
    return "post:" + sha1(f"{author_url}|{normalised}".encode()).hexdigest()[:16]
```

- **Author included**, because consultancies copy-paste each other's JDs
  verbatim — identical text from two accounts is two leads.
- **300-char prefix, not the whole body**, so a bumped post with hashtags or an
  "UPDATE: still open!" appended stays one lead.
- **Normalised** for whitespace and case.

The accepted cost: a post *shorter* than 300 characters is hashed whole, so
editing it produces a second lead. A duplicate is a wasted glance in the review
queue; a collision would be a lead you never see. That's the right way round.

**It works.** Across three real runs, 68 posts seen on day two yielded 39 new —
the other 29 were correctly recognised as day one's posts. And the migration
reconciled independently: bucketing all 89 leads by `captured_at` window
matched the recorded per-run `new` counts exactly (44 + 39 + 6), with zero
unassigned.

Without a URN there's also no permalink, so `post_url` falls back to the
author's `/recent-activity/all/` — the closest thing to "take me back there".

---

## Part 6 — Text to lead

[extract.py](src/jobleads/extract.py) is pure: no I/O, no network, no clock.
Its only outside input is `config.json`, read once and cached.

**`clean_post_text(raw)` → author + body.** Strips the header by walking the
leading lines while they match chrome (marker / degree / Follow / age), then
advancing past the author block if a Follow or age line appears in the next
few. Trims engagement chrome off the tail. Two bugs found here against real
data are in Part 7.

**`extract(body, extra_links=…, extra_emails=…)`** returns:

```
hiring  seeker  snippet  emails  company_emails  personal_emails
links   min_years  fit_score  fit_reasons  rejected
```

- **Emails**: plain regex, plus the obfuscated forms recruiters use precisely
  to defeat harvesters — `name [at] co [dot] com`, `name(at)co(dot)com`,
  `name @ co . com`, `hr at acme dot co dot in`. Both separators must be
  bracketed or whitespace-padded, which is what stops `We work at Acme. In
  case…` and `read about us at www.acme.com` from being read as addresses.
  `mailto:` hrefs from the DOM are merged in.
- **Links**: unwrapped from `/safety/go/`, LinkedIn chrome dropped
  (`/feed/`, `/in/`, `/company/`, `/search/`, …), trailing prose punctuation
  balanced off, bare hosts given a scheme — but never `mailto:`, a bug that
  once produced `https://mailto:hr@acme.com`.
- **Years**: every number in the post, taking the **smallest** floor. A JD
  saying "2 years with React, 8 years overall" is not a senior-only post.

**`score()`** applies three hard rejects that short-circuit — muted author,
seeker/farm post, experience floor at or above the threshold — then sums the
configured signals. `fit_reasons` is written as each rule fires, so the list
always adds up to the score and is a genuine audit trail, not a summary.

**All the rules live in [config.json](config.json)**, not the code: weights,
patterns, thresholds, free-mail domains, search queries. `config.py` validates
on load and names the offending key — a bad regex says
`scoring.signals[0].pattern pattern 'react(((' is not valid: missing )`, not a
traceback from inside a scoring loop. What stays in code: the email regexes and
the text cleaner (fiddly, better tested than hand-edited), the `HARD_REJECT`
sentinel, and the scroll caps.

---

## Part 7 — What the live data taught us

Every item here was invisible in synthetic fixtures and obvious within one real
run.

**Job seekers were the single biggest source of false positives.** On the first
real run, `OPEN TO WORK | Python Developer, 2 years, Gurugram` ranked **first**
— it hits stack, location and experience signals perfectly. Seekers and
"STOP SCROLLING, 500+ jobs!" engagement farms were **6 of 44** posts. Now a
hard reject, and the hard part is that recruiters use the same words: "Are you
open to work in a fintech?" and "if you're open to new opportunities, DM me"
are *hiring* lines. So the check is layered: unambiguous self-description
decides on its own, while ambiguous phrasing only counts when its own sentence
doesn't address the reader and the post doesn't speak elsewhere in a hiring
voice.

**Negation blindness.** Two config rules fired on posts saying the *opposite*
of what they detect — `staffing agency` on "**no consultancies** please", and
`engagement farm` on "please **don't** comment 'interested'". Both posts were
penalised for ruling out the thing being penalised. Fixed with negation
lookbehinds. Both were caught by the fixture suite, not by inspection.

**A dead regex.** `\b\.net\b` cannot match a standalone ".NET" — `\b` needs a
word character on one side of the dot, so it only ever fired on "ASP.NET". The
naive fix would have matched `careers@jitglobal.net`. Correct form:
`(?<![\w.])\.net\b|\b(?:asp|ado|vb)\.net\b`.

**Titles were mostly useless.** `• Following` — LinkedIn renders that instead
of `Follow` for authors you already follow, and the bullet defeated a
start-anchored match, so the whole author block became the title. Fixing it
exposed a worse one: the fallback "skip 2 lines for marker + author" was eating
the first real line of group and newsletter posts, which have **no author line
at all**, just a `Join` button. Nine of 53 stored posts got a better title:

```
'Join'              →  '🚨 HIRING: SENIOR PYTHON DEVELOPER'
'• Following'       →  '🇮🇳 Frontend jobs in India — this week's picks'
'Hello All,'        →  '🚀 CyberMeru Technologies We're Hiring | AI Engineer | Pune'
```

**Fixing a parser doesn't fix stored data.** Those nine were already in the
store with the chrome baked in, and `upsert` keeps the *longer* body, so they'd
never have self-healed. `jl rescore` now re-cleans, gated on `looks_unclean()`
— which fires only when a body still *opens* with unambiguous chrome. It
deliberately excludes the age pattern, because a real post can open "3 days
notice period" and treating that as chrome would eat the line.

---

## Part 8 — Three artifacts, three questions

| File | Question it answers | Committed? |
|---|---|---|
| `data/leads.json` | What do I have, and what did I decide about it? | yes |
| `runs/<stamp>_<src>.json` | What did *that run* see? | no (gitignored) |
| `data/new-leads.json` | What's **new** since last time? | yes |

**The store** is one JSON file, keys sorted on write so git diffs read cleanly,
atomic writes via temp-file-and-rename, previous version kept as `.bak`.
`upsert` refreshes a lead in place: takes the longer snippet and body, unions
emails and links, and **never** overwrites `status`, `reviewed_at` or
`captured_at`. That last part is what makes `captured_at` a reliable record of
which run first saw a lead — which is what made the migration verifiable.

**Run files** are immutable, hold full lead objects each flagged `is_new`, and
record the stats, the queries actually used, the caps in force and which
config produced them. They're the thing to diff when yield changes: whether a
quiet morning means DOM rot, stale queries, or genuinely no new posts.

**`new-leads.json`** is ten fields per lead — `author_name, author_url,
company, emails, fit_score, hiring, links, post_url, query, source` — split
into
`last_run_leads` (only what was new) and `all_leads`, both sorted best-fit
first so hard rejects sink. Derived, so never hand-edited.

---

## Part 9 — Guardrails, in code on purpose

| Constraint | Value |
|---|---|
| Runs per day | 1, launched by hand |
| Searches per run | ≤ 4 |
| Scroll screens per search | ≤ 8 |
| Clicks | 0 |
| Delay between scrolls | randomised 0.9–2.6s |
| Writes (connect / message / follow / profile view) | 0 |

These live in `scroll_harvest.py`, **not** in `config.json`, and
`tests/test_scroll.py` asserts them. That's deliberate: config is a file you
edit at 1am; code with a test around it is a decision you have to argue with.

The reasoning is in [README.md](README.md), but briefly: the Gmail track is
fully within LinkedIn's terms, and the scroll track is not. Enforcement is
driven overwhelmingly by volume on **write** and **identity** actions, and this
does none of those — but read-only automation of your own session is still a
violation, and the account at risk is the one you're job hunting with. One run
is ~35–40 fetches over 2–3 minutes, well under a human's browsing footprint;
the reason to keep it at one isn't volume, it's minimising how many samples of
a machine-shaped pattern exist.

Three stop rules, all mechanical:

1. **A checkpoint, captcha or authwall** → the run aborts and tells you to stop
   the scroll track for a week. Don't tune around it.
2. **Two consecutive runs capturing zero** → LinkedIn changed their DOM. Fix
   the selector in `harvest.js`. `jl stats` warns you. Don't add retries.
3. **Wanting a cron job** → don't.

---

## Part 10 — Testing something you can't call

279 tests, none of which touch LinkedIn.

**Pure functions carry the weight.** Everything after `harvest.js` is a
function of strings, so `tests/fixtures/posts.json` — 22 posts with expected
emails, links, scores and verdicts — is the primary safety net. It caught both
negation bugs and a "see my profile" false positive that inspection missed.
Growing it with real posts that got misread is the intended workflow.

**The browser half runs against a fake browser.**
`tests/test_harvest_loop.py` drives the real `harvest()` through a stub that
answers the handful of Playwright calls it makes, covering the CDP attach
failure, the logged-out stop, a checkpoint abort, the read-and-merge, the stall
break, dry-run writing nothing, the query cap, and the run file. This was the
daily-use code path and it had **no test at all** until then.

**The injected JS runs under Node.** `tests/harvest_js_test.mjs` evaluates
`harvest.js` against a synthetic DOM shaped like the live SDUI markup — shapes
copied from the probes, not invented — and `pytest` shells out to it. It proves
the collector logic; only a live `--dry-run` can prove LinkedIn's markup still
matches.

**Tests cannot reach real data.** `tests/conftest.py` redirects
`brief.DEFAULT_PATH`, `runs.DEFAULT_DIR` and `store.DEFAULT_PATH` into a
per-test sandbox for every test. Not hypothetical: a harvest test that forgot
`brief_path` silently replaced a real 89-lead `new-leads.json` with two fakes,
and the suite stayed green. A test now asserts the guard.

---

## What happened, in order

1. `extract.py` and its fixtures first — no browser, no risk, highest value.
2. Gmail parser, JSON store, digest, review queue, shortlink resolver.
3. First `jl harvest` → `ECONNREFUSED ::1:9222`. Chrome was running with the
   flag and no port was open → the Chrome 136 default-profile refusal, plus the
   `localhost`/`::1` mismatch. Dedicated profile, IPv4, `jl doctor`.
4. Second attempt: attached fine, **0 posts**. Probed the live DOM → SDUI, no
   URN anywhere. Rewrote the collector; synthesised the ID.
5. 27 posts, expected 40–80. Probed scrolling → the document doesn't scroll and
   the column is virtualised. Container scroll + read-after-every-scroll → 75.
6. First real run: 44 leads. `OPEN TO WORK` ranked first → seeker filter.
7. Moved every tunable rule into `config.json` with validation; the user's own
   config then exposed two negation bugs and a dead regex.
8. Titles were `Join` / `• Following` / `Hello All,` → header-walk rewrite, plus
   `rescore` repairing already-stored bodies.
9. Per-run output files, then `new-leads.json` for "what's new", and the
   migration that backfilled all three historical runs.

Yield today: **89 leads** across three runs, ~57% new on a day-apart run.

---

## Known limits

- **Scoring reads presence, not requirement.** "React is a nice-to-have" scores
  the same as "must have 2 years of React". Fixing it properly needs
  sentence-level parsing.
- **`wrong stack` penalises any mention**, so a React+Django role that lists PHP
  once in a skills list takes the hit.
- **No visa/geography signal** — US-only and C2C postings score normally, and
  11 of 89 stored leads are in that category. A config line is drafted.
- **Queries 5–10 never run.** The cap takes the first four; rotation isn't
  wired yet.
- **`company` is always null for scroll leads** — it isn't in the post text in
  any parseable position.
- **Gmail parsing is heuristic** on a templated email: company positionally,
  location by keyword. If LinkedIn changes the template, `jl poll` reports
  "matched but no listings parsed" rather than failing silently.
- **The whole scroll track depends on `data-testid="lazy-column"`** surviving.
  It's more stable than hashed classes and not a contract. The zero-twice rule
  is the tripwire.
