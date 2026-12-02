# Job Lead Harvester

Run one command, get a ranked list of fresh hiring posts with any recruiter
emails and apply links pulled out of them. You decide who to contact, and you
write every message yourself.

**New here? [GETTING-STARTED.md](GETTING-STARTED.md) is the step-by-step
runbook** — setup in order, the daily routine, and what to do when something
breaks. This file is the reference behind it, and
**[IMPLEMENTATION.md](IMPLEMENTATION.md)** explains how the harvesting actually
works and why the code looks the way it does.

Two tracks:

| Track | What it does | Risk | Attended? | Runbook |
|---|---|---|---|---|
| `jl poll` | Parses LinkedIn job-alert emails out of Gmail | none | no | [TRACK-GMAIL.md](TRACK-GMAIL.md) |
| `jl harvest` | Reads your own already-rendered LinkedIn content search | low, accepted | **yes** | [TRACK-SCROLL.md](TRACK-SCROLL.md) |

Build and use `poll` first. It carries no risk and it captures the
higher-signal half of the leads.

Each track has its own end-to-end runbook — setup in order, every flag, the
output to expect, and what each failure message means:
**[TRACK-GMAIL.md](TRACK-GMAIL.md)** and **[TRACK-SCROLL.md](TRACK-SCROLL.md)**.

---

## Guardrails — read this before touching Phase 3

The Gmail track is fully within LinkedIn's terms: it is your own mail, read
through Google's official API, with a read-only scope.

The scroll track is not. LinkedIn's User Agreement prohibits automated access
regardless of who logged in. Enforcement is driven overwhelmingly by volume on
**write** and **identity** actions — bulk connects, bulk InMail, hundreds of
profile visits a day, hours-long scraping runs. Read-only scrolling of your own
session, once daily, a few minutes, capped, is at the low end of that curve. It
is still a violation, and the downside if it goes wrong is a restriction on the
exact account you are job hunting with.

So:

- **One run per day, from the Outreach portal's schedule.** No cron, systemd
  timer or `while` loop of its own: the portal queues one run, the worker claims
  it. (It used to be "launched by hand"; it now runs unattended on the VM, see next rule.)
- **Only from a residential or mobile IP — never a datacenter.** On the VM the
  harvest runs in container `cw-li`, whose Chrome goes out through a Tailscale exit
  node on the owner's phone, and the worker refuses the run if it can't prove that
  first (outreach `deploy/cloud-worker/RUNBOOK.md` → LinkedIn worker).
- **Zero clicks.** Read-only on what has already rendered. Never expand a post,
  never open a profile.
- **Caps are hard-coded, not configurable** — see the table below and
  `src/jobleads/scroll_harvest.py`. Do not raise them.
- **If LinkedIn shows a checkpoint or captcha, stop the project for a week.**
  The harvester detects this and exits; do not tune around it.
- **If the harvester returns zero twice in a row, LinkedIn changed their DOM.**
  Fix the selector in `harvest.js`. Do not add retries.
- Never select DOM elements by class name — LinkedIn's classes are build-hashed
  and rotate without notice. Anchor on `data-testid` / `data-*` / text shape.

### What LinkedIn's content search actually serves (verified live, Sept 2026)

Worth knowing before you debug anything, because it contradicts the obvious
assumptions:

- **Content search is SDUI** (`data-sdui-screen`, `LazyColumn`) with hashed
  class names, and **no activity URN anywhere in the DOM** — not in an
  attribute, not in the HTML, not in any href. There is no post id to read, so
  `ext_id` is synthesised from the author plus a hash of the body's first 300
  characters. See `scroll_harvest.synth_ext_id` for why that's safe here.
- **The document never scrolls.** `window.scrollY` stays 0; the app scrolls
  inside `<main id="workspace">`. `page.mouse.wheel()` does nothing unless the
  cursor happens to sit over that container, so the harvester advances the
  scrollable container directly.
- **The results column is virtualised** — posts are removed from the DOM once
  they scroll out of view. The harvester therefore reads after *every* scroll
  and merges, rather than reading once at the end. Reading once gets you one
  screenful out of eight.
- **The full post body is in the DOM** without clicking "…see more".
- **Hyperlinked addresses arrive as `mailto:` hrefs**, which beats any regex.
- **Outbound links are wrapped** in `/safety/go/?url=<percent-encoded>`; without
  unwrapping, every apply link looks like LinkedIn chrome and gets dropped.
- Each result's innerText carries LinkedIn's own chrome at both ends (`Feed
  post` / author / degree / headline / age / `Follow` … `Like Comment Repost
  Send`). `extract.clean_post_text` strips both.

| Constraint | Value |
|---|---|
| Runs per day | 1, by hand |
| Searches per run | ≤ 4 |
| Scroll screens per search | ≤ 8 |
| Clicks | 0 |
| Delay between scrolls | randomised 0.9–2.6s |
| Browser | visible Chrome, its own persistent profile, no automation flags |
| Concurrency | 1 |

`tests/test_scroll.py` asserts these caps and the read-only rule, so drift
fails the suite rather than passing quietly.

---

## Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"          # Phase 0, 2 and 4
pip install -e ".[scroll]"       # add Playwright when you get to Phase 3
pytest
```

### Gmail (Phase 2)

1. In LinkedIn, create job alerts for your target titles — *Frontend Engineer*,
   *Full Stack Engineer*, *SDE 2*, *Software Engineer — React* — scoped to
   Gurugram / Delhi NCR / Remote India, set to **daily email**.
2. Gmail filter: from `jobs-listings@linkedin.com` → apply label
   `linkedin-jobs`, skip the inbox.
3. Google Cloud console → enable the Gmail API → Credentials → OAuth client ID
   → **Desktop app** → download the JSON → save it as
   `~/.job-leads/credentials.json`.
4. `jl poll`. A browser opens once for consent; the token is cached to
   `~/.job-leads/token.json` (mode 600) and refreshed after that.

The scope is `gmail.readonly`. Rather than marking alert mail as read — which
would need the `gmail.modify` write scope — the tool remembers which message
ids it has already parsed, in `data/leads.json`. Your mailbox is never touched.

### Chrome (Phase 3, only after Phase 2 works)

```bash
./chrome-debug.sh     # no need to quit your everyday Chrome
# log into LinkedIn in that window (first run only), leave it open
jl doctor             # confirms the port is open and the session is live
jl harvest
```

`chrome-debug.sh` launches Chrome with the DevTools protocol on port 9222,
using a dedicated profile at `~/.job-leads/chrome-profile`. Since Chrome 136,
Chrome **refuses** to open a debug port when `--user-data-dir` is your default
profile directory — it starts normally and the port silently never opens, which
is a deliberate security fix with no opt-out. The dedicated profile is still a
real Chrome with a normal fingerprint and no automation flags
(`navigator.webdriver` stays false), and the login persists across runs;
`playwright.chromium.launch()` by contrast gives you `navigator.webdriver ===
true`, no history, no extensions and a clean fingerprint.

---

## Daily use

```bash
jl poll                     # Gmail alert mail -> leads      (safe, anytime)
jl harvest                  # attended scroll               (once a day, by hand)
jl resolve                  # expand lnkd.in apply links     (optional)
jl digest --since 24h       # ranked table of what's new
jl show 3                   # full detail for row 3
jl review                   # work the queue
jl export --status interested
```

`jl review` is one lead per screen:

```
i interested   a applied   r rejected   j junk
m mute author  o open post in browser   s skip   q quit
```

The mute list is what makes this sustainable. After two weeks a dozen
consultancy accounts will account for most of your noise; `m` junks everything
they have already posted and hard-rejects everything they post in future.
`jl muted` lists them, `jl unmute <url>` undoes it.

Other commands: `jl stats` (what's in the store), `jl rescore` (recompute every
fit score after tuning the weights), `jl check post.txt` (run the extractor
over one pasted post — no browser, no network; the fastest way to tune).

---

## Store

One JSON file, `data/leads.json`, committed to the repo on purpose: the whole
lead history stays greppable and diffable. Keys are sorted on write so diffs
read cleanly, writes are atomic, and the previous version is kept as
`leads.json.bak`.

```
leads          { ext_id -> lead }
muted_authors  { profile url -> {muted_at, reason} }
gmail_seen     [ gmail message ids already parsed ]
scroll_runs    [ {at, searches, captured, new} ]   # last 50
link_cache     { shortlink -> resolved destination }
```

`ext_id` is the dedupe key: `gmail:<job id>` for alert leads, and for scroll
leads a synthetic `post:<hash of author + body prefix>`, because LinkedIn's SDUI
content search exposes no activity URN at all (see above). Hashing text is safe
here only because we never click "…see more", so the full body is in the DOM on
every render and the same string hashes every time. The build plan's warning
against text hashing assumed the same post renders truncated on one pass and
expanded on another — which is what happens the moment you start expanding
posts, so don't.

A re-sighting refreshes a lead in place: it takes the longer snippet, unions
emails and links, and **never** overwrites your `status`, `reviewed_at` or
`captured_at`.

Statuses: `new` → `interested` / `applied` / `rejected` / `junk`. Hard-rejected
leads (see below) land in `junk` automatically and are hidden from the digest
unless you pass `--all`.

### data/new-leads.json — "what changed?"

Rebuilt after every `poll` and `harvest`, nine fields per lead, and it splits
what the last run *found* from the whole set:

```
last_run         at, source, new, seen, the searches used, the run file
last_run_leads   only the leads that were NEW in that run
all_leads        every lead in the store
```

Both lists are sorted best-fit first, so hard rejects sink to the bottom. The
fields are `author_name, author_url, company, emails, fit_score, hiring, links,
post_url, query, source` — no body or snippet, because this file is for
scanning and `data/leads.json` is one lookup away when you want the post
itself. `query` is the search that surfaced the lead, so you can see which of
your searches is actually earning its slot; it is null for Gmail leads.

A run that finds nothing leaves `last_run_leads` empty, which is the answer.
It is derived, so never hand-edit it; `jl rescore` does not regenerate it, the
next run does.

### Run files

`data/leads.json` is current state. A run file is an immutable record of one
run, written to `runs/2026-09-03_142205_scroll.json` after every `poll` and
`harvest` (never after a `--dry-run`, and never after an aborted run):

```
run.stats     searches, rendered, hiring, new
run.queries   the searches actually used, and how many the config offered
run.caps      the caps in force for that run
run.config    which config.json produced it
leads[]       every hiring lead the run touched, each flagged `is_new`
```

That last part is the point: the store can only tell you what you have, not
what a given morning actually saw. When the yield drops, diffing run files is
how you tell "LinkedIn changed their DOM" from "my queries went stale" from
"there genuinely were no new posts". `jl runs` lists them newest first.

They are gitignored by default, since they duplicate what `leads.json` already
holds — delete the `runs/` line in `.gitignore` if you'd rather keep them in
version control.

---

## Extraction and scoring

`src/jobleads/extract.py` is pure — no I/O, no network, no clock — and it is
shared by both tracks. It is also where nearly all the value is, so it has the
most tests: `pytest tests/test_extract.py`.

A post has to match the `HIRING` pattern to be captured at all. Emails are read
in plain form and in the obfuscated forms recruiters use specifically to defeat
naive harvesters:

```
name [at] co [dot] com     name(at)co(dot)com     name @ co . com
hr at acme dot co dot in
```

Both separators must be bracketed or whitespace-padded, which is what stops
`We work at Acme. In case…` and `read about us at www.acme.com` from being read
as addresses. Personal-domain addresses (gmail, yahoo, outlook…) are kept but
flagged separately — they are usually consultancy recruiters, not the hiring
team. LinkedIn's own navigation links (`/feed/`, `/in/`, `/company/`…) are
dropped from `links`.

`jl resolve` is the only part of the tool that makes its own network requests:
one HEAD per distinct `lnkd.in` / `bit.ly` link, cached in `link_cache`, so the
digest shows you a Greenhouse board rather than an opaque redirect. It is a
separate command on purpose — a harvest run does no network I/O of its own.

| Signal | Weight |
|---|---|
| React / Next.js / TypeScript | +3 each |
| Django / Python / PostgreSQL | +3 each |
| Fintech / lending / payments context | +2 |
| Gurugram / Delhi NCR / remote | +2 |
| Experience floor ≤ 3 years | +3 |
| Email on a company domain | +2 |
| "Immediate joiner" / "bench" / "C2H" / third-party payroll | −3 each |
| Experience floor ≥ 5 years | **hard reject** |
| Author in the mute list | **hard reject** |
| Candidate advertising themselves, or an engagement farm | **hard reject** |

That last rule earns its keep: on the first real run, "OPEN TO WORK | Python
Developer, 2 years, Gurugram" ranked **first** — it hits the stack, location and
experience signals perfectly. Job seekers and "STOP SCROLLING, 500+ jobs!"
farms were 6 of 44 captured posts. `extract.is_seeker` separates them from
recruiter phrasing that uses the same words ("Are you open to work?", "if
you're open to new opportunities, DM me") by checking whether the phrase
addresses the reader, and whether the post speaks elsewhere in a hiring voice.

All of that lives in [config.json](config.json), not in the code — weights,
patterns, thresholds, the free-mail domain list and the search queries. Edit it,
`jl config` to validate and see what loaded, `pytest` to check nothing broke,
then `jl rescore` to re-apply to every stored lead.

What stays in code, deliberately: the email regexes (including the obfuscated
forms) and the post-text cleaner, which are fiddly enough to want tests rather
than hand-editing; `HARD_REJECT`, a sentinel rather than a preference; and the
scroll caps, which exist precisely so a tired future-you cannot quietly raise
them.

---

## Yield expectation, so you're calibrated

Most hiring posts say "DM me" or "apply via link", not an email. Realistically
about **one usable email per 15–20 hiring posts**, and a good share of those are
consultancies. The `links` field will end up more useful to you than `emails`.

When you do write: one careful message about one role beats fifty generic ones
by a wide margin. The obfuscated `name [at] co [dot] com` format exists because
recruiters got blasted — a template mail is the fastest way into their trash.
Build the finding and ranking automatically; keep the contacting manual and slow.

---

## Not built, on purpose

- Any automated clicking, connecting, messaging or profile visiting
- Headless, hosted or cron-looped operation
- Email guessing or third-party enrichment (Apollo, Lusha, RocketReach)
- Bulk outreach of any kind
- SQLite (this prototype is a JSON file), Docker, Celery, a server
- Phase 1, the ATS poller (Greenhouse / Lever / Ashby public JSON APIs) — a
  separate, larger, zero-risk project worth doing eventually
- Phase 5, LLM outreach drafting — add it when the queue is full enough to
  justify it; every draft still gets read and sent by you

## Layout

```
chrome-debug.sh          launch your Chrome with CDP open
config.json              every tunable rule. start here.
data/leads.json          the store (committed)
data/new-leads.json      slim; last run's new leads + all leads (committed)
runs/                    one immutable JSON per run (gitignored)
src/jobleads/
  cli.py                 typer: poll harvest digest show review export mute …
  config.py              loads + validates config.json
  store.py               JSON store, dedupe by ext_id, atomic writes
  extract.py             the machinery config.json drives
  gmail_poller.py        Phase 2 — alert mail -> leads
  scroll_harvest.py      Phase 3 — CDP scroll, hard caps
  harvest.js             injected read-only DOM collector
  resolve.py             lnkd.in -> real destination, cached
  runs.py                one output file per run
  brief.py               data/new-leads.json
  digest.py              rank, render, CSV
  review.py              interactive queue
tests/                   fixtures/posts.json is the file to grow
```
