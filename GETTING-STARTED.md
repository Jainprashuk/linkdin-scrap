# Getting started — what you do, in order

[README.md](README.md) is the reference: architecture, scoring table,
guardrails. This file is the runbook. Do the steps in order; **stop after
step 7** and live with it for a week before you touch step 8.

Total setup: about 90 minutes, of which 30 is clicking through Google Cloud and
60 is tuning the extractor on real posts. That last hour is the one that
decides whether this tool is useful, so don't skip it.

---

## The mental model

```
   LinkedIn job alerts ──email──▶  Gmail  ──jl poll──┐
                                                     ├──▶  data/leads.json  ──jl digest──▶  ranked table
   Your Chrome, logged in ──jl harvest (attended)────┘                       ──jl review──▶  you decide
                                                                            ──jl export──▶  CSV
```

Everything up to the CSV is automatic. Everything after it — reading the post,
writing the message, sending it — is you, by hand, one at a time. That split is
the whole design.

Two tracks feed the same store:

- **`jl poll`** reads LinkedIn's job-alert emails out of your Gmail. Official
  API, read-only scope, no LinkedIn automation. Run it whenever you like.
- **`jl harvest`** scrolls your own logged-in LinkedIn content search and reads
  what rendered. Once a day, launched by hand, capped. This is the one with
  rules attached.

Per-track runbooks, if you'd rather set up one track at a time end to end:
[TRACK-GMAIL.md](TRACK-GMAIL.md) · [TRACK-SCROLL.md](TRACK-SCROLL.md).

---

## Step 0 — Install (5 minutes)

```bash
cd ~/Desktop/linkdin-post
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

You should see `230 passed`. From here on, `jl` is on your PATH inside the
venv. If you'd rather not activate it every time, use `.venv/bin/jl` directly.

Optional but sensible, since the store is meant to live in git:

```bash
git init && git add -A && git commit -m "job lead harvester"
```

**Done when:** `jl --help` lists the commands.

---

## Step 1 — Tune the extractor on real posts (45–60 minutes) ⭐

This is the highest-value hour in the project and it needs no browser, no
credentials and no risk. Everything downstream is only as good as this.

1. Open LinkedIn in your browser and search content for `hiring react
   developer gurgaon`. Copy the text of a post — the whole thing, "…see more"
   expanded — into a file:

   ```bash
   pbpaste > /tmp/post.txt
   jl check /tmp/post.txt
   ```

   You get back exactly what the tool would store:

   ```
   hiring: True   fit: 12
   reasons: +3 React, +3 TypeScript, +2 fintech/lending, +2 NCR/remote,
            +3 2y experience floor, +2 company-domain email, -3 immediate joiner
   emails: ['talent@lendingco.in']
   links: ['https://lnkd.in/dAbC123']
   min years: 2
   ```

2. Do that for **10 to 15 real posts**. Deliberately include the awkward ones:
   a consultancy spray post, one with an obfuscated email, one that's 8+ years
   senior, one that's just "DM me", one that isn't a job post at all.

3. Every time `jl check` gets something wrong — misses an email, scores a
   consultancy post above a product company, calls a non-hiring post hiring —
   paste that post into [tests/fixtures/posts.json](tests/fixtures/posts.json)
   with what you *expected*:

   ```json
   {
     "name": "short_slug_describing_it",
     "text": "…the post text…",
     "hiring": true,
     "emails": ["hr@acme.com"],
     "rejected": false,
     "min_score": 10
   }
   ```

   Every field is optional except `name` and `text` — assert only what you care
   about. Then `pytest` (it will fail), fix the pattern or the weight in
   [config.json](config.json), and run it until green.

4. Adjust the weights to your actual preferences in
   **[config.json](config.json)** — no Python involved. Every rule is there:
   weights, patterns, the 5-year reject threshold, the free-mail domain list,
   and the search queries.

   ```bash
   jl config     # validate, and show exactly what loaded
   pytest        # prove the change does what you meant
   jl rescore    # re-apply to every stored lead
   ```

   Adding a signal is one line — `{"label": "FastAPI", "weight": 4, "pattern":
   "\\bfastapi\\b"}` — and the label is what shows up in `fit_reasons`. A
   typo'd regex fails loudly and names the key, rather than silently scoring
   everything zero.

**Done when:** `pytest` passes with your posts in the fixtures, and the fit
scores rank your 15 posts in an order you'd actually work top-down.

---

## Step 2 — Create LinkedIn job alerts (10 minutes, in the browser)

This is ordinary LinkedIn usage — you're just setting up the emails the tool
will parse.

For each target title, search LinkedIn Jobs, then toggle **Set alert** on the
results page:

| Search | Location filter |
|---|---|
| Frontend Engineer | Gurugram + Delhi NCR |
| Full Stack Engineer | Gurugram + Delhi NCR |
| Software Engineer React | India (Remote) |
| SDE 2 | Gurugram + Delhi NCR |

Then **Jobs → Job alerts → manage**, and set every one of them to **Daily**
and **Email** (the default is often notifications-only, which produces nothing
for the poller to read).

Four to six alerts is the right number. More than that and the alert mail
overlaps so heavily that you're just re-reading the same listings.

**Done when:** you have alert email from `jobs-listings@linkedin.com` sitting
in Gmail. Tomorrow morning at the latest.

---

## Step 3 — Gmail filter (2 minutes)

In Gmail: **Settings → Filters and Blocked Addresses → Create a new filter**

- From: `jobs-listings@linkedin.com OR jobalerts-noreply@linkedin.com`
- Create filter →
  - ☑ Skip the Inbox (Archive it)
  - ☑ Apply the label: **`linkedin-jobs`** (create it)
  - ☑ Also apply filter to matching conversations

Your inbox stays clean and the tool has a single well-defined place to look.

The label name is what `jl poll` expects by default. A different name is fine:
`jl poll --label whatever-you-called-it`, or `jl poll --label ""` to search all
mail from those senders regardless of label.

**Done when:** the `linkedin-jobs` label in Gmail has mail in it.

---

## Step 4 — Gmail API credentials (15 minutes, once)

You need a Google Cloud OAuth client so the tool can read *your* mail with
*your* permission. It's free and it's per-user; nothing is published.

1. [console.cloud.google.com](https://console.cloud.google.com) → create a
   project, call it `job-leads`.
2. **APIs & Services → Library** → search **Gmail API** → **Enable**.
3. **APIs & Services → OAuth consent screen**:
   - User type: **External** (Internal isn't offered on personal accounts)
   - App name `job-leads`, your own email as support contact
   - Scopes: you can skip adding them here; the tool requests
     `gmail.readonly` at consent time
   - **Test users: add your own Gmail address.** Miss this and consent fails
     with `access_denied`.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**:
   - Application type: **Desktop app**
   - Create → **Download JSON**
5. Put it where the tool looks:

   ```bash
   mkdir -p ~/.job-leads
   mv ~/Downloads/client_secret_*.json ~/.job-leads/credentials.json
   ```

**Two things that will surprise you:**

- On first `jl poll` the browser shows **"Google hasn't verified this app"**.
  That's expected — the app is yours and unverified. Click **Advanced →
  Go to job-leads (unsafe)**. You are the developer of the "unsafe" app.
- While the project is in **Testing** status, Google expires the refresh token
  **every 7 days**. `jl poll` handles this: it drops the stale token, prints
  `Gmail token expired (normal in Testing mode) — re-consenting`, and reopens
  the browser. Roughly a weekly click. (Publishing the app removes it but
  invites a verification review for a restricted scope — not worth it for one
  user.)

**Done when:** `~/.job-leads/credentials.json` exists.

---

## Step 5 — First poll (2 minutes)

```bash
jl poll
```

Browser opens once → consent → back to the terminal:

```
14 new from 63 listings in 3 unread alert mail(s) (3 matched the query).
```

Then look at what you got:

```bash
jl digest --since 24h
```

```
   #   fit    age   s   role / post                          company / author   email   🔗
   1    12     6h   g   Full Stack Engineer - Django/React    Acme Lending        —       1
   2     9     6h   g   Frontend Engineer (React)             Cardstartup         —       1
```

`s` is the source: `g` gmail, `s` scroll. Alert-mail leads carry an apply link
(`🔗 1`), never an email — LinkedIn's own listings don't expose one. That's
normal; the recruiter emails come from the scroll track in step 8.

`jl show 1` prints one lead in full: the whole snippet, the score breakdown,
every link.

**Troubleshooting**

| What you see | What it means |
|---|---|
| `0 matched the query` | Label name is wrong, or no alert mail has arrived yet. Try `jl poll --label ""`. |
| `Mail matched but no listings parsed` | LinkedIn changed their email template. Save a real alert email over `tests/fixtures/alert_email.html` and fix `parse_alert_html()`. Don't add retries. |
| `access_denied` in the browser | You aren't listed as a test user (step 4.3). |

**Done when:** `jl digest` shows you last night's roles, ranked.

---

## Step 6 — Work the queue (10 minutes a day)

```bash
jl review
```

One lead per screen. Single keypress, no Enter:

```
i interested   a applied   r rejected   j junk
m mute author  o open post in browser   s skip   q quit
```

`o` opens the post in your browser so you can read the real thing before
deciding — this is the moment to actually read, not skim.

**Be aggressive with `m`.** Muting an author junks everything they've already
posted and hard-rejects everything they post in future. Within two weeks a
dozen consultancy accounts will account for over half your noise, and muting
them is the difference between a queue you work and a queue you avoid.
`jl muted` lists them; `jl unmute <url>` undoes it.

Decisions save immediately, so `ctrl-C` in the middle loses nothing.

**Done when:** the queue is empty and you've applied to at least one thing you
found this way. That's the actual point of the tool.

---

## Step 7 — Export and write (however long it takes)

```bash
jl export --status interested
# 7 leads -> exports/leads.csv
```

CSV with the email, the apply link, the post URL and the snippet. Work through
it by hand.

One careful message about one role beats fifty generic ones by a wide margin.
The obfuscated `name [at] co [dot] com` format exists *because* recruiters got
blasted — a template mail is the fastest route to their trash. Reference
something specific from the post and something specific you built.

**Now stop.** Run steps 5–7 daily for a week. If the alert-mail track alone is
giving you enough to work with, you never need step 8 — and step 8 is the only
part of this project with any downside.

---

## Step 8 — The scroll harvester (only after a week of the above)

Read the **Guardrails** section of [README.md](README.md) before you run this.
Short version: it's read-only, attended and capped, but it is against
LinkedIn's User Agreement, and the account at risk is the one you're job
hunting with.

What it adds that step 5 can't: recruiter posts, and the emails in them. What
it costs: a few minutes of your attention a day, and a small accepted risk.

```bash
pip install -e ".[scroll]"     # Playwright; no browser download needed
```

Then:

1. `./chrome-debug.sh` — launches Chrome with DevTools port 9222 open, using a
   dedicated profile at `~/.job-leads/chrome-profile`.
2. **Log into LinkedIn in that window.** First run only — the session persists
   in that profile like any browser. Leave the window open, and leave the
   machine alone while a run happens.
3. `jl doctor` — confirms the port is open and the session is live.
4. `jl harvest --dry-run`, then `jl harvest`.

**Why a separate Chrome profile?** Since Chrome 136, Chrome *refuses* to open
`--remote-debugging-port` when `--user-data-dir` is your default profile
directory — it starts normally and the port silently never opens. That's a
deliberate security fix (an open debug port on your main profile is a
cookie-theft primitive) with no opt-out. The dedicated profile is still a real
Chrome with a normal fingerprint and no automation flags
(`navigator.webdriver` stays false); you just log in there once. You do **not**
need to quit your everyday Chrome.

Real output from the first run on this machine:

```
search: hiring react developer gurgaon
  30 posts seen, 30 hiring, 30 new
search: hiring frontend engineer fintech india
  6 posts seen, 6 hiring, 6 new
search: hiring django developer
  8 posts seen, 8 hiring, 8 new
44 new from 44 hiring posts out of 44 rendered, across 4 searches.
```

Under three minutes, four searches, eight scroll-screens each, zero clicks.
Note the spread: two of those queries were too narrow to fill a screen. **Tune
the queries — they matter more than anything in the code.** Then:

```bash
jl resolve                 # expand lnkd.in links to their real destination
jl digest --since 24h --with-email
jl review
```

To change what it searches for — and the queries matter far more than the code
does:

```bash
jl harvest -q "hiring react developer gurgaon" -q "hiring django python fintech"
```

Four is the cap. Pass five and it runs the first four and tells you so.

### The three stop rules

These are not suggestions. They're in the README, they're asserted in
`tests/test_scroll.py`, and future-you will want to tune around them.

| Signal | What you do |
|---|---|
| A checkpoint, captcha or login wall appears | **Stop the scroll track for a week.** The tool detects it and exits. Keep using `jl poll`. Do not tune around it. |
| Two runs in a row capture zero posts | LinkedIn changed their DOM. Fix the selector in `harvest.js`. Do not add retries. `jl stats` warns you about this. |
| You catch yourself wanting a cron job | Don't. One run a day, launched by hand, is most of what keeps this safe. |

---

## The daily process, once it's all set up

**Morning, 10 minutes:**

```bash
source .venv/bin/activate
jl poll                          # safe, do this every day
jl harvest                       # attended, once a day, only if you want the long tail
                                 #   each rewrites data/new-leads.json and
                                 #   writes runs/<timestamp>_<source>.json
jl resolve                       # optional, expands shortlinks
jl digest --since 24h            # look at what's new
jl review                        # decide; mute aggressively
```

**When you're ready to write:**

```bash
jl export --status interested    # -> exports/leads.csv, then by hand
```

**Weekly, 5 minutes:**

```bash
jl runs                          # per-run yield: is the take shrinking?
jl stats                         # volume, sources, mute count, DOM-rot warning
jl digest --status interested --since all
```

And when a post gets misread, or a score feels wrong: back to step 1. Paste it
into the fixtures, fix the regex, `pytest`, `jl rescore`. The extractor should
get better every week — that's the part of this tool that compounds.

---

## Calibration, so you're not disappointed

- Most hiring posts say "DM me" or "apply via link", not an email. Expect
  **roughly one usable email per 15–20 hiring posts**, and a good share of
  those are consultancies. The `links` field will end up more useful to you
  than `emails`.
- A `jl harvest` run over four searches should capture **40–80 hiring posts**.
  Far fewer means your queries are too narrow; far more means too broad.
- Of a week's leads, single digits will be worth a message. That's success, not
  failure — the tool's job is to find and rank, so that your slow, careful,
  manual outreach is aimed at the right ten roles instead of the wrong hundred.

## Command reference

| Command | What it does |
|---|---|
| `jl doctor` | Pre-flight: store, Gmail credentials, CDP port, LinkedIn session. |
| `jl runs` | List the per-run output files in `runs/`, newest first. |

After a run, `data/new-leads.json` is the fastest way to see what's new: its
`last_run_leads` holds only the leads that run found, nine fields each. The
run's own file in `runs/` keeps the full objects.
| `jl poll` | Gmail alert mail → leads. Safe, anytime. |
| `jl harvest` | Attended LinkedIn scroll. Once a day, by hand. |
| `jl resolve` | Expand `lnkd.in` / `bit.ly` apply links. |
| `jl digest` | Ranked table. `--since 24h --status new --with-email --all` |
| `jl show N` | One lead in full, by digest row number. |
| `jl review` | Interactive queue. |
| `jl export` | CSV of one status. `--status interested` |
| `jl mute <url>` | Mute an author, junk their existing leads. |
| `jl muted` / `jl unmute <url>` | List / undo. |
| `jl rescore` | Recompute all fit scores after tuning weights. |
| `jl stats` | What's in the store, plus the DOM-rot warning. |
| `jl check post.txt` | Run the extractor over one pasted post. No network. |
| `jl config` | Show and validate the rules in config.json. |

Every command takes `--store path/to/leads.json` if you want to keep a separate
store (useful for experimenting without touching your real one).
