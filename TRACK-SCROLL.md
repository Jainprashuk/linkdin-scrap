# Track 2 — `jl harvest` (attended LinkedIn scroll)

**Low risk, accepted deliberately. Attended. Do not start this until
[TRACK-GMAIL.md](TRACK-GMAIL.md) is working.**

It attaches over the DevTools protocol to a Chrome window **you** launched and
logged into, opens up to four LinkedIn content searches, scrolls each one a
capped number of times, reads what has already rendered, and closes. It never
clicks, never expands a post, never opens a profile, never loops.

This is the track that finds **recruiter email addresses**, because it reads
post bodies rather than alert-mail cards.

---

## Read this before you run anything

LinkedIn's User Agreement prohibits automated access regardless of who logged
in. Enforcement is driven overwhelmingly by volume on **write** and **identity**
actions — bulk connects, bulk InMail, hundreds of profile visits a day,
hours-long scraping runs. Read-only scrolling of your own session, once daily,
for a few minutes, capped, sits at the low end of that curve. **It is still a
violation**, and the downside if it goes wrong is a restriction on the exact
account you are job hunting with.

So the rules are not negotiable:

- **One run per day, from the Outreach portal's schedule.** No cron, `watch`,
  `while` loop or systemd timer of its own. In production it runs unattended in
  the VM container `cw-li` (outreach `deploy/cloud-worker/RUNBOOK.md` → LinkedIn
  worker); by hand on the Mac only for debugging, with the VM worker stopped.
- **Only from a residential or mobile IP — never a datacenter.** On the VM,
  Chrome goes out through a Tailscale exit node on the owner's phone, and every
  run first checks the IP LinkedIn will see; if it can't prove it's the phone,
  the run is refused before LinkedIn is contacted.
- **Zero clicks.** Read-only on what has already rendered.
- **If LinkedIn shows a checkpoint or captcha, stop the project for a week.**
  The harvester detects it and exits with code 2. Do not tune around it.
- **If it returns zero twice in a row, LinkedIn changed their DOM.** Fix the
  selector in [harvest.js](src/jobleads/harvest.js). Do not add retries.
- Never select DOM elements by class name — LinkedIn's classes are build-hashed
  and rotate without notice. Anchor on `data-testid` / `data-*` / text shape.

### The caps

| Constraint | Value |
|---|---|
| Runs per day | 1, by hand |
| Searches per run | ≤ 4 |
| Scroll screens per search | ≤ 8 |
| Clicks | 0 |
| Delay between scrolls | randomised 0.9–2.6 s |
| Browser | visible Chrome, its own persistent profile, no automation flags |
| Concurrency | 1 |

These live in [scroll_harvest.py](src/jobleads/scroll_harvest.py) as module
constants, **not** in `config.json`, precisely so a tired future-you cannot
quietly raise them. `tests/test_scroll.py` asserts every one of them plus the
read-only rule, so drift fails the suite rather than passing silently.

---

## One-time setup

### Step 1 — Add Playwright

```bash
source .venv/bin/activate
pip install -e ".[scroll]"
```

**No `playwright install` needed** — we attach to your own Chrome rather than
downloading a bundled browser.

**Verify:** `jl doctor` shows `Playwright │ ok │ installed`.

### Step 2 — Launch Chrome with the debug port

```bash
./chrome-debug.sh
```

**Expected output, first ever run:**

```
Chrome is listening on 9222.

First run with this profile — it has no cookies yet.
Log into LinkedIn in the window that just opened, then: jl harvest --dry-run
You only do this once; the session persists in /Users/you/.job-leads/chrome-profile
```

**Expected output on later days:**

```
Chrome is listening on 9222.
Check you're still logged into LinkedIn, leave the window open, then: jl harvest
```

**If it's already running:**

```
Chrome is already listening on 9222. Nothing to do.
```

You do **not** need to quit your everyday Chrome — this is a separate profile at
`~/.job-leads/chrome-profile`, on port 9222, opening `linkedin.com/feed/`.

> **Why a dedicated profile:** since Chrome 136, Chrome *refuses* to open
> `--remote-debugging-port` when `--user-data-dir` points at your default
> profile directory. It fails silently — the browser starts, the port never
> opens. That was a deliberate security fix (an open debug port on your main
> profile is a cookie-theft primitive) and there is no opt-out. The dedicated
> profile is still a real Chrome with a normal fingerprint, real cookies and no
> automation flags (`navigator.webdriver` stays `false`); by contrast
> `playwright.chromium.launch()` gives you `navigator.webdriver === true`, no
> history, no extensions and a clean-room fingerprint.

### Step 3 — Log into LinkedIn in that window

Once. The session persists in that profile like any browser. Leave the window
open while the harvester runs.

### Step 4 — Pre-flight check

```bash
jl doctor
```

**Expected output when everything is ready** (this is a real run):

```
                                   jl doctor
┏━━━━━━━━━━━━━━━━━━┳━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ check            ┃      ┃ detail                                                ┃
┡━━━━━━━━━━━━━━━━━━╇━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ Store            │ ok   │ …/data/leads.json — 44 leads, 0 muted authors         │
│ OAuth client     │ no   │ missing — (Track 1 only, ignore here)                 │
│ Gmail token      │ warn │ none yet — first `jl poll` will open a browser        │
│ Playwright       │ ok   │ installed                                             │
│ CDP port         │ ok   │ http://127.0.0.1:9222 — Chrome 152.0.7977.75          │
│ LinkedIn session │ ok   │ li_at cookie present                                  │
└──────────────────┴──────┴───────────────────────────────────────────────────────┘
```

`CDP port` and `LinkedIn session` both `ok` is the gate. Everything here is
read-only — it looks at local files, the port and the cookie jar. No navigation,
no LinkedIn requests.

---

## First run — dry run

```bash
jl harvest --dry-run
```

**Input:** nothing typed. It uses the first 4 entries of `queries` in
[config.json](config.json). Watch the Chrome window scroll; don't touch it.

**Expected output** (~1–2 minutes):

```
search: hiring react developer gurgaon
  12 posts seen, 8 hiring, 0 new
search: hiring frontend engineer fintech india
  11 posts seen, 6 hiring, 0 new
search: hiring django developer
  10 posts seen, 5 hiring, 0 new
search: SDE 2 hiring bangalore react
  11 posts seen, 7 hiring, 0 new
26 new from 26 hiring posts out of 44 rendered, across 4 searches.
```

`--dry-run` writes **nothing** — no leads, no `scroll_runs` entry. Use it to
confirm the DOM selectors still work and to sanity-check the yield before
committing anything to the store.

## Real run

```bash
jl harvest
```

Same output shape, and the counts now land in `data/leads.json`. The last
recorded real run in this repo:

```
44 new from 44 hiring posts out of 44 rendered, across 4 searches.
```

Then:

```bash
jl resolve                  # expand lnkd.in apply links
jl digest --since 24h       # ranked table
jl review                   # work the queue
```

---

## Inputs — every flag on `jl harvest`

| Flag | Default | What it does |
|---|---|---|
| `-q` / `--query` | first 4 of `queries` in `config.json` | Override the searches. Repeatable. Anything past the 4th is dropped with a warning — the cap is deliberate. |
| `--dry-run` | off | Print what would be captured, write nothing. |
| `--store` | `./data/leads.json` | Path to a different store file. |

```bash
jl harvest -q "hiring next.js typescript india" -q "we are hiring frontend engineer noida"
```

`config.json` currently holds 10 queries and only the first 4 run, so the
cheapest way to rotate coverage is to reorder that list day to day — or pass
`-q` explicitly. Asking for more than four prints:

```
7 searches asked for, running the first 4 — the cap is deliberate, see README.
```

The URL built per query is fixed to the last week, newest first:

```
https://www.linkedin.com/search/results/content/?keywords=<q>&datePosted="past-week"&sortBy="date_posted"
```

---

## What a scroll lead looks like in the store

```json
"post:009f8f6d79119847": {
  "ext_id": "post:009f8f6d79119847",
  "source": "scroll",
  "query": "hiring react developer gurgaon",
  "captured_at": 1788363764,
  "last_seen_at": 1788363768,
  "author_name": "Neeraj Kumar",
  "author_url": "https://www.linkedin.com/in/codernkb",
  "post_url": "https://www.linkedin.com/in/codernkb/recent-activity/all/",
  "title": "HIRING| React + AI Developer 🚨 -NO DM PLZ",
  "body": "…the full cleaned post…",
  "snippet": "…display cut…",
  "emails": ["sudeepr@zenith.ai"],
  "links": [],
  "hiring": true,
  "fit_score": 7,
  "fit_reasons": ["+3 React", "+3 TypeScript", "+2 NCR/remote",
                  "-3 immediate joiner", "+2 company-domain email"],
  "rejected": false,
  "status": "new"
}
```

Three things about this track specifically:

- **`ext_id` is synthetic.** LinkedIn's SDUI content search exposes no activity
  URN anywhere in the DOM — not in an attribute, not in the HTML, not in any
  href — so there is no post id to read. `synth_ext_id()` hashes the author plus
  the first 300 normalised characters of the body. That is safe *only* because
  we never click "…see more", so the full body is in the DOM on every render and
  the same string hashes every time. The moment you start expanding posts, this
  breaks.
- **No permalink, therefore.** `post_url` falls back to the author's recent
  activity page, which is the closest thing to "take me back to this post".
- **A post must match the `hiring` pattern to be captured at all.** `rendered`
  counts what was on screen; `hiring` counts what passed that filter.

### Why the harvester reads after *every* scroll

The results column is virtualised — LinkedIn removes posts from the DOM once
they scroll out of view. Reading once at the end gets you one screenful out of
eight, so the harvester reads after each scroll and merges, keeping the longer
snippet on a collision. It is all local CDP: no extra requests to LinkedIn.

Also: **the document never scrolls.** `window.scrollY` stays 0; the app scrolls
inside `<main id="workspace">`. `page.mouse.wheel()` does nothing unless the
cursor happens to sit over that container, so the harvester advances the tallest
scrollable container directly.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Could not attach to Chrome on http://127.0.0.1:9222` | Chrome isn't running with the debug port. Run `./chrome-debug.sh`. If that reports the port never opened, you're pointing at your default profile — see the Chrome 136 note above. |
| `No LinkedIn session in this Chrome profile` | Log into LinkedIn in the window `chrome-debug.sh` opened. Checked *before* scrolling on purpose: logged out, LinkedIn serves an authwall that looks exactly like a checkpoint and would trip a false alarm. |
| `LinkedIn showed a checkpoint / login wall / captcha.` (exit code 2) | **Stop.** Shut the harvester down for a week and use `jl poll` in the meantime. Do not tune around it. |
| `Zero posts rendered.` | Once is noise. **Twice means LinkedIn changed their DOM** — fix the selector in [harvest.js](src/jobleads/harvest.js), starting from `[data-testid="lazy-column"]`. `jl doctor` and `jl stats` both warn when the last two runs captured nothing. |
| Lots rendered, almost none `hiring` | The `filters.hiring` list in `config.json` is too tight for how your searches phrase things. Tune it with `jl check` (below), then `jl rescore`. |
| Same post captured twice with different ids | Something expanded a post body between renders. Nothing in this tool clicks — check you didn't click in the Chrome window mid-run. |
| Every apply link looks like LinkedIn chrome | Outbound links are wrapped in `/safety/go/?url=<percent-encoded>`; unwrapping happens in Python. LinkedIn's own nav links (`/feed/`, `/in/`, `/company/`) are dropped from `links` on purpose. |

### Tuning without touching the browser

`jl check` runs the whole extractor over one pasted post — no browser, no
network. It is by far the fastest way to tune, and it costs nothing in risk:

```bash
pbpaste > /tmp/post.txt      # or just paste into a file
jl check /tmp/post.txt
```

**Real output:**

```
hiring: True   fit: 20
reasons: +3 React, +2 Next.js, +2 TypeScript, +1 PostgreSQL, +2 fintech/lending,
         +2 NCR/remote, +3 1y experience floor, +5 company-domain email
emails: ['careers@acmelending.com']
  company-domain: ['careers@acmelending.com']
  personal: —
links: ['https://lnkd.in/dQx8vAbC']
min years: 1
```

Then `jl config` to validate what loaded, `pytest` to prove nothing broke, and
`jl rescore` to re-apply the new weights to every stored lead.

---

## After capture — shared with the Gmail track

```bash
jl resolve                  # lnkd.in -> real destination, HEAD once, cached
jl digest --source scroll   # only this track's leads
jl digest --with-email      # only leads that exposed an address
jl show N                   # full detail for row N of the last digest
jl review                   # i/a/r/j decide · m mute author · o open · s skip · q quit
jl mute <author-url>        # junk everything they've posted, hard-reject future posts
jl muted / jl unmute <url>
jl export --status interested --out exports/leads.csv
```

**`m` in review is what makes this track sustainable.** After two weeks a dozen
consultancy accounts will account for most of your noise; muting one junks
everything they have already posted and hard-rejects everything they post in
future.

**Real digest output** from the last run in this repo:

```
                              any · last all (16)

   #   fit    age   s   role / post                       company / auth…   email               🔗
 ──────────────────────────────────────────────────────────────────────────────────────────────────
   1    15    22h   s   🚀 Hiring Alert | Full Stack De…   Narendra Kumar    —                    4
   2    14    22h   s   🚀 Hiring Alert | React Full St…   Narendra Kumar    —                    4
   3    12    22h   s   Cuculus Hiring – Junior Python…    jjobs             —                    1
   9     7    22h   s   HIRING| React + AI Developer 🚨…   Neeraj Kumar      sudeepr@zenith.ai    —
  16    -2    22h   s   🚀 Hiring: AEM Developer | 4+ Y…   Harika M          harika.m@people-…    —

7 with an email, 9 with a link. s = source (g gmail alert, s scroll).
```

That run is a fair calibration sample: **44 rendered → 44 hiring → 28
auto-junked → 16 worth a look → 7 with an email.** Expect roughly **one usable
email per 15–20 hiring posts**, and a good share of those to be consultancies.
`links` will end up more useful to you than `emails`.

When you do write: one careful message about one role beats fifty generic ones
by a wide margin. The obfuscated `name [at] co [dot] com` format exists because
recruiters got blasted — a template mail is the fastest way into their trash.
Build the finding and ranking automatically; keep the contacting manual and slow.
