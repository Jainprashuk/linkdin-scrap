# Track 1 — `jl poll` (Gmail job alerts)

**Zero risk. Unattended. Build and use this one first.**

It is your own mail, read through Google's official Gmail API, with the
`gmail.readonly` scope. No LinkedIn automation is involved, nothing is written
back, and your mailbox is never modified. Run it as often as you like.

This is also the higher-signal half of the leads: every listing is a real job
post with a real `/jobs/view/<id>` apply URL, already matched against titles and
locations *you* chose.

> The other track is [TRACK-SCROLL.md](TRACK-SCROLL.md). Architecture and
> scoring internals are in [README.md](README.md).

---

## How it works

```
LinkedIn job alerts ──daily email──▶ Gmail (label: linkedin-jobs)
                                       │
                                  jl poll  (Gmail API, read-only)
                                       │
                        parse_alert_html() — one record per listing
                                       │
                          extract.py — score + email/link extraction
                                       │
                                 data/leads.json
```

Bookkeeping detail worth knowing: the tool does **not** mark alert mail as read
(that would need the `gmail.modify` write scope). Instead it remembers the Gmail
message ids it has already parsed in `gmail_seen` inside `data/leads.json`. So
re-running `jl poll` is always safe — already-parsed mail is skipped, and your
mailbox is untouched.

---

## One-time setup

### Step 1 — Install (2 min)

```bash
cd ~/Desktop/linkdin-post
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

This track needs **no Playwright** — `.[scroll]` is only for Track 2.

**Done when:** `jl --help` lists the commands.

### Step 2 — Create the LinkedIn job alerts (10 min, in the browser)

In LinkedIn → Jobs, search for each of your target titles, then **Create job
alert** on each one:

| Field | What to set |
|---|---|
| Titles | Frontend Engineer, Full Stack Engineer, SDE 2, Software Engineer — React |
| Location | Gurugram / Delhi NCR / Remote India |
| Frequency | **Daily** |
| Delivery | **Email** (not just in-app notifications) |

Alerts set to *weekly* or *in-app only* will produce nothing for `jl poll` to
read. Four to six alerts is a good number.

### Step 3 — Gmail filter (2 min)

Gmail → Settings → Filters → Create a new filter:

- **From:** `jobs-listings@linkedin.com`
- **Do this:** Apply label `linkedin-jobs`, and Skip the Inbox

The label keeps the alert mail out of your face. The poller also recognises
`jobalerts-noreply@linkedin.com`, so add that sender to the same filter if you
see it.

### Step 4 — Google Cloud OAuth client (20 min, mostly clicking)

1. [console.cloud.google.com](https://console.cloud.google.com) → create a project (any name).
2. **APIs & Services → Library →** search "Gmail API" → **Enable**.
3. **APIs & Services → OAuth consent screen →** External → fill the required
   fields → add **your own email** under *Test users*.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID →**
   Application type **Desktop app** → Create → **Download JSON**.
5. Save that file as:

```bash
mkdir -p ~/.job-leads
mv ~/Downloads/client_secret_*.json ~/.job-leads/credentials.json
```

**Verify with `jl doctor`:**

```
│ OAuth client     │ ok   │ /Users/you/.job-leads/credentials.json                 │
│ Gmail token      │ warn │ none yet — first `jl poll` will open a browser         │
```

Before you do step 5 it reads:

```
│ OAuth client     │ no   │ missing — Google Cloud → Credentials → Desktop app → save here │
```

---

## First run

```bash
jl poll
```

**Input:** nothing typed. A browser window opens once for Google consent —
approve it. You will see an "unverified app" warning; that is expected for a
Desktop-app client in Testing status, click through via *Advanced → Go to
(unsafe)*.

The token is then cached at `~/.job-leads/token.json` (mode `600`) and refreshed
automatically after that.

**Expected output:**

```
12 new from 34 listings in 3 unread alert mail(s) (3 matched the query).
```

Read that as: 3 alert emails matched the Gmail query, all 3 were newly parsed,
34 listings were pulled out of them, and 12 of those were leads the store had
not seen before (the rest are repeats — LinkedIn re-sends the same listing in
consecutive alerts, and `ext_id` dedupes them).

**If credentials are missing** you get this instead of a traceback:

```
No OAuth client at /Users/you/.job-leads/credentials.json.
Google Cloud console -> APIs & Services -> enable Gmail API ->
Credentials -> OAuth client ID -> Desktop app -> download JSON ->
save it as /Users/you/.job-leads/credentials.json
```

---

## Daily use

```bash
jl poll                     # pull new alert mail
jl resolve                  # optional: expand lnkd.in / bit.ly links
jl digest --since 24h       # ranked table of what's new
jl show 3                   # full detail for row 3
jl review                   # work the queue, one lead per screen
jl export --status interested
```

Second and subsequent runs skip mail already in `gmail_seen`, so a no-op run
looks like:

```
0 new from 0 listings in 0 unread alert mail(s) (3 matched the query).
```

`3 matched, 0 parsed` is **not** a bug — it means those three emails were
already processed on an earlier run.

---

## Inputs — every flag on `jl poll`

| Flag | Default | What it does |
|---|---|---|
| `--label` | `linkedin-jobs` | Gmail label holding the alert mail. Pass `--label ""` to search all mail from LinkedIn's alert senders regardless of label. |
| `--max` | `50` | Cap on messages fetched per run. |
| `--days` | `7` | Only look at alert mail newer than this many days. |
| `--store` | `./data/leads.json` | Path to a different store file. |

The Gmail search it builds is visible and reproducible — paste it into Gmail's
own search box to see exactly what the poller sees:

```
label:linkedin-jobs (from:jobs-listings@linkedin.com OR from:jobalerts-noreply@linkedin.com) newer_than:7d
```

Backfill your first week wider, then settle down:

```bash
jl poll --days 30 --max 200
```

---

## What a Gmail lead looks like in the store

One entry in `leads` inside `data/leads.json`:

```json
"gmail:4021234567": {
  "ext_id": "gmail:4021234567",
  "source": "gmail",
  "captured_at": 1788363764,
  "title": "Frontend Engineer (React)",
  "company": "Acme Lending",
  "location": "Gurugram, Haryana, India (Hybrid)",
  "post_url": "https://www.linkedin.com/jobs/view/4021234567/",
  "author_name": null,
  "author_url": null,
  "body": "Frontend Engineer (React)\nAcme Lending\nGurugram, Haryana, India (Hybrid)",
  "snippet": "Frontend Engineer (React) Acme Lending Gurugram…",
  "emails": [],
  "links": ["https://www.linkedin.com/jobs/view/4021234567/?..."],
  "fit_score": 7,
  "fit_reasons": ["+3 React", "+2 fintech/lending", "+2 NCR/remote"],
  "rejected": false,
  "status": "new"
}
```

Two things to calibrate on:

- **`emails` is almost always empty on this track.** Alert mail carries a title,
  a company, a location and an apply URL — not a recruiter's address. Emails come
  from Track 2, where you're reading post bodies. Here, `links` is the payload.
- **Scoring sees only title + company + location**, because that's all the mail
  contains. Scores on this track are structurally lower than on the scroll
  track; compare Gmail leads against each other, not against scroll leads.
  `jl digest --source gmail` gives you that view.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `0 matched the query` | The Gmail filter/label isn't applied, or no alert mail has arrived yet. Paste the query above into Gmail's search box. Check your alerts are set to **daily email**. |
| `Mail matched but no listings parsed.` | LinkedIn changed their email template. Fix `parse_alert_html()` in [gmail_poller.py](src/jobleads/gmail_poller.py) — do not add retries. Grab the offending HTML into `tests/fixtures/` and write a test first. |
| `Gmail token expired (normal in Testing mode) — re-consenting.` | Not a failure. While the Cloud project sits in *Testing* publishing status, Google expires the refresh token every 7 days. The stale token is dropped and the browser reopens. Weekly re-consent is the normal rhythm. |
| Titles look like `"View job"` / `"Apply now"` | Those are filtered as generic chrome (`GENERIC_ANCHOR`). If real titles are being dropped too, the card structure changed — see `_card()`. |
| A location field reads like a company name | `LOCATION_HINT` didn't match. Add the city to that regex in `gmail_poller.py`. |
| Everything lands in `junk` | A `-5` signal is firing. `jl show N --status junk` and read `fit_reasons`; tune [config.json](config.json), then `jl rescore`. |

---

## After capture — shared with the scroll track

```bash
jl resolve                  # lnkd.in -> real destination, HEAD once, cached
jl digest --source gmail    # only this track's leads
jl digest --with-email      # only leads that exposed an address
jl show N                   # full detail for row N of the last digest
jl review                   # i/a/r/j decide · m mute author · o open · s skip · q quit
jl export --status interested --out exports/leads.csv
jl stats                    # what's in the store
```

`jl resolve` is the only command that makes its own network requests (one HEAD
per distinct shortlink, cached in `link_cache`). It is deliberately separate so
that a poll run does no network I/O beyond Gmail.
