"""
Phase 3 -- attended scroll harvester.

Read-only. Attaches over CDP to the Chrome you launched and logged into
yourself, scrolls a handful of content searches, reads what has already
rendered, and closes. It never clicks, never expands a post, never opens a
profile, never loops.

The caps below are hard-coded, not configurable, and not to be raised. They are
what keeps this at the low end of the risk curve. See README, "Guardrails".
"""

from __future__ import annotations

import hashlib
import random
import time
import urllib.parse
from pathlib import Path

from . import brief, extract, runs
from .store import Store, now

# --- hard caps. Do not make these configurable. ---------------------------- #
MAX_SEARCHES = 20
MAX_SCROLLS_PER_SEARCH = 8
DELAY_RANGE = (0.9, 2.6)  # seconds between scrolls, randomised
SCROLL_PIXELS = 900
# 127.0.0.1, not localhost: Chrome binds the debug port to IPv4 only, and on
# macOS "localhost" resolves to ::1 first, which fails with ECONNREFUSED.
CDP_URL = "http://127.0.0.1:9222"
# --------------------------------------------------------------------------- #

HARVEST_JS = (Path(__file__).with_name("harvest.js")).read_text("utf-8").strip().rstrip(";")

# page.mouse.wheel() is useless on LinkedIn's SDUI pages: the document itself
# never scrolls (window.scrollY stays 0, body.scrollHeight is ~700). The app
# scrolls inside <main id="workspace">, so a wheel event only does anything when
# the cursor happens to sit over that container. Advancing the container
# directly is deterministic, and it triggers exactly the same lazy load.
SCROLL_JS = """
(px) => {
  const scrollers = [...document.querySelectorAll('main, div, section')]
    .filter((el) => el.scrollHeight > el.clientHeight + 40 && el.clientHeight > 200);
  const el = scrollers.sort((a, b) => b.scrollHeight - a.scrollHeight)[0]
    || document.scrollingElement;
  const before = el.scrollTop;
  el.scrollTop = before + px;
  return { before: Math.round(before), after: Math.round(el.scrollTop), height: el.scrollHeight };
}
"""


def default_queries() -> list[str]:
    """From `queries` in config.json. Tune these -- they matter more than code."""
    return list(extract.load_config().queries)


SEARCH_URL = (
    "https://www.linkedin.com/search/results/content/"
    "?keywords={q}&datePosted=%22past-week%22&sortBy=%22date_posted%22"
)

CHECKPOINT_MARKERS = ("/checkpoint/", "/authwall", "/uas/login", "/login")
CHECKPOINT_TEXT = (
    "unusual activity",
    "verify your identity",
    "let's do a quick security check",
    "confirm you're not a robot",
)

CHECKPOINT_MESSAGE = """
LinkedIn showed a checkpoint / login wall / captcha.

Stop here. Per the guardrails in the README: shut the harvester down for a week
and do not tune around it. Use `jl poll` (Gmail alerts) in the meantime -- that
track carries no risk.
"""


NOT_LOGGED_IN = """
No LinkedIn session in this Chrome profile (~/.job-leads/chrome-profile).

Log into LinkedIn in the window ./chrome-debug.sh opened, then run this again.
You only do it once — the session persists in that profile like any browser.

Checked before scrolling on purpose: logged out, LinkedIn serves an authwall,
which looks exactly like a checkpoint and would trip a false alarm.
"""


class Checkpoint(RuntimeError):
    pass


def _logged_in(context) -> bool:
    """`li_at` is LinkedIn's session cookie. Read-only, no navigation."""
    try:
        cookies = context.cookies("https://www.linkedin.com")
    except Exception:  # noqa: BLE001 -- treat an unreadable jar as "can't tell"
        return True
    return any(cookie.get("name") == "li_at" for cookie in cookies)


def _local_now() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _sleep() -> None:
    time.sleep(random.uniform(*DELAY_RANGE))


# Network errors that mean the request never got past the proxy (on the VM: the
# phone's Tailscale exit node). LinkedIn saw nothing, so trying again adds no
# traffic to it. A timeout is NOT here: that request may have reached LinkedIn.
PROXY_ERRORS = ("ERR_SOCKS_CONNECTION_FAILED", "ERR_PROXY_CONNECTION_FAILED", "ERR_TUNNEL_CONNECTION_FAILED")
PROXY_RETRY_WAITS = (10, 20)  # seconds before each retry; a dozing phone wakes up in this time


def _goto(page, url: str, on_event=None) -> None:
    """page.goto, retried only when the proxy refused the connection."""
    for wait in (*PROXY_RETRY_WAITS, None):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            return
        except Exception as exc:  # noqa: BLE001 -- Playwright's Error; matched on its text
            if wait is None or not any(code in str(exc) for code in PROXY_ERRORS):
                raise
            if on_event:
                on_event(f"proxy refused the connection; retrying in {wait}s (LinkedIn not contacted)")
            time.sleep(wait)


def _crashed(exc: Exception) -> bool:
    """The renderer died (usually out of memory) -- the tab, not the browser."""
    text = str(exc)
    return "Target crashed" in text or "Page crashed" in text


def _guard(page) -> None:
    url = (page.url or "").lower()
    if any(marker in url for marker in CHECKPOINT_MARKERS):
        raise Checkpoint(CHECKPOINT_MESSAGE)
    body = (page.inner_text("body") or "").lower()[:4000]
    if any(marker in body for marker in CHECKPOINT_TEXT):
        raise Checkpoint(CHECKPOINT_MESSAGE)


def synth_ext_id(author_url: str | None, body: str) -> str:
    """
    Dedupe key for a post that carries no id.

    LinkedIn's SDUI content search exposes no activity URN anywhere in the DOM,
    so there is nothing to key on but the author and the text. The build plan
    warned against hashing text because the same post renders truncated on one
    pass and expanded on another — that hazard is gone here for one specific
    reason: we never click "…see more", and the full body is in the DOM on every
    render, so what we hash is the same string every time.

    Hashing a 300-char prefix rather than the whole body means an edited tail
    (a bumped post, an added hashtag) still reads as the same lead.
    """
    normalised = " ".join((body or "").split()).lower()[:300]
    digest = hashlib.sha1(f"{author_url or ''}|{normalised}".encode()).hexdigest()
    return f"post:{digest[:16]}"


def raw_to_lead(raw: dict, *, muted: set[str], query: str) -> dict:
    post = extract.clean_post_text(raw.get("text") or "")
    fields = extract.extract(
        post.body,
        author_url=raw.get("authorUrl"),
        muted_authors=muted,
        extra_links=raw.get("links") or [],
        extra_emails=raw.get("mailtos") or [],
    )

    urn = raw.get("urn")
    if urn:
        ext_id = urn
        post_url = f"https://www.linkedin.com/feed/update/{urn}/"
    else:
        ext_id = synth_ext_id(raw.get("authorUrl"), post.body)
        # No activity id means no permalink. The author's recent activity is the
        # closest thing to "take me back to this post".
        author = raw.get("authorUrl")
        post_url = f"{author}/recent-activity/all/" if author else None

    return {
        "ext_id": ext_id,
        "source": "scroll",
        "captured_at": now(),
        "author_url": raw.get("authorUrl"),
        "author_name": post.author_name,
        "company": None,
        "title": extract.title_of(post.body),
        "location": None,
        "post_url": post_url,
        # The full cleaned post, so `jl rescore` scores exactly what the harvest
        # scored. Scoring the 600-char snippet instead silently changes
        # verdicts: a JD whose "1-3 years" sits past the cut-off but whose
        # "5+ years overall" doesn't would flip to a hard reject on rescore.
        "body": post.body,
        "snippet": fields["snippet"],
        "emails": fields["emails"],
        "links": fields["links"],
        "hiring": fields["hiring"],
        "fit_score": fields["fit_score"],
        "fit_reasons": fields["fit_reasons"],
        "rejected": fields["rejected"],
        "status": "junk" if fields["rejected"] else "new",
        "query": query,
    }


def harvest(
    store: Store,
    queries: list[str] | None = None,
    *,
    dry_run: bool = False,
    runs_dir=None,
    brief_path=None,
    on_event=lambda msg: None,
) -> dict:
    """
    One attended run. Returns a summary dict, including `run_file`.

    Raises Checkpoint if LinkedIn shows any interstitial -- that is a stop
    signal, not something to retry.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError:
        raise SystemExit(
            "Phase 3 needs Playwright, which the Gmail track does not:\n"
            "  pip install -e '.[scroll]'\n"
            "(no `playwright install` needed — we attach to your own Chrome)"
        )

    asked = queries or default_queries()
    queries = asked[:MAX_SEARCHES]
    if len(asked) > MAX_SEARCHES:
        on_event(
            f"[yellow]{len(asked)} searches asked for, running the first "
            f"{MAX_SEARCHES}[/] — the cap is deliberate, see README."
        )
    stats = {"searches": 0, "rendered": 0, "hiring": 0, "new": 0, "per_query": {}, "failed": []}
    # every hiring lead this run touched, for the run file
    captured: list[dict] = []

    def save(error: str | None = None) -> None:
        """Store, run file and brief for whatever this run has read so far."""
        store.record_scroll_run(stats["searches"], stats["rendered"], stats["new"])
        store.save()
        run_file = runs.write(
            "scroll",
            dict(stats),
            captured,
            directory=runs_dir,
            extra={
                "queries": queries,
                "queries_available": len(asked),
                "caps": {
                    "searches": MAX_SEARCHES,
                    "scrolls_per_search": MAX_SCROLLS_PER_SEARCH,
                    "delay_range": list(DELAY_RANGE),
                    "scroll_pixels": SCROLL_PIXELS,
                },
                "config": str(extract.load_config().path),
            },
        )
        stats["run_file"] = str(run_file)
        stats["brief_file"] = str(
            brief.rebuild(
                store,
                new_ext_ids=[l["ext_id"] for l in captured if l.get("is_new")],
                run={
                    "at": now(),
                    "at_local": _local_now(),
                    "source": "scroll",
                    "new": stats["new"],
                    "seen": stats["rendered"],
                    "searches": queries,
                    "searches_done": stats["searches"],
                    "run_file": str(run_file),
                    # set when the run died part-way: these leads are what it
                    # read before that, and the portal still takes them
                    **({"partial": True, "error": error} if error else {}),
                },
                path=brief_path,
            )
        )

    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(CDP_URL)
        except Exception as exc:  # noqa: BLE001 -- any attach failure means the same thing
            first_line = (str(exc).strip().splitlines() or [""])[0]
            raise SystemExit(
                f"Could not attach to Chrome on {CDP_URL}\n"
                f"  {first_line}\n\n"
                "Run ./chrome-debug.sh -- it now waits for the port and tells you if it\n"
                "never opened. Note that Chrome refuses to open a debug port on your\n"
                "DEFAULT profile directory, which is why the script uses its own\n"
                "profile at ~/.job-leads/chrome-profile. Log into LinkedIn there once."
            )

        if not browser.contexts:
            raise SystemExit("Chrome is running but has no browser context open.")
        context = browser.contexts[0]
        if not _logged_in(context):
            raise SystemExit(NOT_LOGGED_IN)
        # A fresh tab per search, closed right after. Reusing one tab for every
        # search let its renderer keep the earlier result pages alive (back/
        # forward cache), and on the VM's 3 GB container it grew past 2.7 GB by
        # search six and was OOM-killed ("Target crashed"), losing the whole run.
        try:
            for query in queries:
                url = SEARCH_URL.format(q=urllib.parse.quote_plus(query))
                on_event(f"search: {query}")
                page = context.new_page()
                try:
                    _goto(page, url, on_event)
                    _sleep()
                    _guard(page)

                    # The results column is virtualised: LinkedIn drops posts from
                    # the DOM once they scroll out of view. Reading only after the
                    # last scroll therefore returns one screenful, not eight, so we
                    # read after every scroll and merge. This is all local CDP --
                    # no extra requests to LinkedIn, no clicks.
                    seen: dict[str, dict] = {}

                    def absorb() -> None:
                        for raw in page.evaluate(HARVEST_JS):
                            lead = raw_to_lead(raw, muted=store.muted, query=query)
                            previous = seen.get(lead["ext_id"])
                            if previous is None or len(lead["snippet"]) > len(previous["snippet"]):
                                seen[lead["ext_id"]] = lead

                    absorb()  # whatever is on screen before any scrolling
                    stalled = 0
                    for _ in range(MAX_SCROLLS_PER_SEARCH):
                        state = page.evaluate(SCROLL_JS, SCROLL_PIXELS)
                        _sleep()
                        absorb()
                        if state["after"] <= state["before"]:
                            stalled += 1
                            if stalled >= 2:
                                break  # end of the results; nothing more will load
                        else:
                            stalled = 0

                    _guard(page)

                    hiring = 0
                    fresh = 0
                    for lead in seen.values():
                        if not lead["hiring"]:
                            continue
                        hiring += 1
                        if dry_run:
                            captured.append(dict(lead, is_new=None))
                            continue
                        is_new = store.upsert(lead)
                        if is_new:
                            fresh += 1
                        captured.append(dict(lead, is_new=is_new))

                    stats["searches"] += 1
                    stats["rendered"] += len(seen)
                    stats["hiring"] += hiring
                    stats["new"] += fresh
                    stats["per_query"][query] = {
                        "rendered": len(seen),
                        "hiring": hiring,
                        "new": fresh,
                    }
                    on_event(f"  {len(seen)} posts seen, {hiring} hiring, {fresh} new")
                except Exception as exc:  # noqa: BLE001 -- matched on Playwright's text
                    if not _crashed(exc):
                        raise
                    # The tab died, not LinkedIn's answer: skip this search, keep the
                    # ones already read. No retry -- that would be another request.
                    stats["failed"].append(query)
                    on_event("[yellow]  tab crashed (out of memory?) — skipped, keeping the rest[/]")
                finally:
                    try:
                        page.close()
                    except Exception:  # noqa: BLE001 -- a crashed tab may refuse to close
                        pass

        except BaseException as exc:
            # Whatever stopped the run (timeout, proxy, browser gone, a
            # checkpoint), the searches already read are real leads: save them
            # and write the brief so the worker can still hand them to the
            # portal. Then fail exactly as before.
            if not dry_run and stats["searches"]:
                try:
                    save(error=(str(exc).strip().splitlines() or [type(exc).__name__])[0][:300])
                    on_event(f"[yellow]run stopped early — kept {stats['new']} new from {stats['searches']} searches[/]")
                except Exception as save_exc:  # noqa: BLE001 -- never mask the real error
                    on_event(f"[red]could not save the partial run: {save_exc}[/]")
            raise

    if not dry_run:
        save()

    return stats
