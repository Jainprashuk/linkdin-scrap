"""
Shortlink resolution -- the one part of the tool that touches the network
outside Gmail.

`lnkd.in/dAbC123` tells you nothing; the destination tells you whether the post
leads to a Greenhouse board, a company careers page or a Google Form. One HEAD
request per distinct shortlink, cached in the store so it never repeats, and
opt-in via `jl resolve` so that no harvest run does network I/O of its own.

Nothing here touches linkedin.com beyond following the redirect that lnkd.in
itself serves.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request

from . import extract
from .store import Store

TIMEOUT = 6.0
PAUSE = 0.4  # between requests; there is no reason to hammer a redirector
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) job-leads/0.1 (personal use)"


def head_location(url: str, *, timeout: float = TIMEOUT) -> str | None:
    """Final URL after redirects, or None if it can't be reached."""
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.geturl()
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError):
        return None


def resolve_store(store: Store, *, limit: int = 100, on_event=lambda msg: None) -> dict:
    """
    Expand shortlinks across every stored lead.

    Resolved destinations replace the shortlink in `links`; the original is kept
    in `shortlinks` so the lead still records what the post actually said.
    """
    cache: dict[str, str] = store.data.setdefault("link_cache", {})
    stats = {"looked_up": 0, "resolved": 0, "failed": 0, "leads_touched": 0}
    # Failures are remembered for this run only -- one dead shortlink shared by
    # six posts is one request, but a redirector that was down at lunchtime gets
    # another chance tomorrow.
    unreachable: set[str] = set()

    for lead in store.data["leads"].values():
        links = lead.get("links") or []
        shorts = [url for url in links if extract.is_shortlink(url)]
        if not shorts:
            continue
        touched = False

        for short in shorts:
            if short not in cache:
                if short in unreachable or stats["looked_up"] >= limit:
                    continue
                stats["looked_up"] += 1
                final = head_location(short)
                time.sleep(PAUSE)
                if not final or final == short:
                    unreachable.add(short)
                    stats["failed"] += 1
                    on_event(f"[dim]unresolved {short}[/]")
                    continue
                cache[short] = final
                stats["resolved"] += 1
                on_event(f"{short} -> {final}")

            final = cache.get(short)
            if not final:
                continue
            links = [final if url == short else url for url in links]
            kept = lead.setdefault("shortlinks", [])
            if short not in kept:
                kept.append(short)
            touched = True

        if touched:
            deduped: list[str] = []
            for url in links:
                if url not in deduped:
                    deduped.append(url)
            lead["links"] = deduped
            stats["leads_touched"] += 1

    store.save()
    return stats
