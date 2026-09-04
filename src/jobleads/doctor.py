"""
`jl doctor` -- pre-flight checks, so setup problems name themselves.

Everything here is read-only: no navigation, no LinkedIn requests, no Gmail
requests. It looks at local files, the CDP port, and the cookie jar.
"""

from __future__ import annotations

from rich.console import Console
from rich.table import Table

from . import gmail_poller, scroll_harvest
from .store import Store

console = Console()

OK, WARN, BAD = "[green]ok[/]", "[yellow]warn[/]", "[red]no[/]"


def _gmail_rows() -> list[tuple[str, str, str]]:
    rows = []
    creds = gmail_poller.CREDENTIALS_PATH
    token = gmail_poller.TOKEN_PATH
    rows.append(
        ("OAuth client", OK if creds.exists() else BAD, str(creds) if creds.exists() else
         "missing — Google Cloud → Credentials → Desktop app → save here")
    )
    rows.append(
        ("Gmail token", OK if token.exists() else WARN,
         "cached" if token.exists() else "none yet — first `jl poll` will open a browser")
    )
    return rows


def _chrome_rows() -> list[tuple[str, str, str]]:
    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError:
        return [("Playwright", WARN, "not installed — `pip install -e '.[scroll]'` for Phase 3")]

    rows: list[tuple[str, str, str]] = [("Playwright", OK, "installed")]
    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(scroll_harvest.CDP_URL)
            rows.append(("CDP port", OK, f"{scroll_harvest.CDP_URL} — Chrome {browser.version}"))
            if not browser.contexts:
                rows.append(("LinkedIn session", BAD, "Chrome has no browser context open"))
            elif scroll_harvest._logged_in(browser.contexts[0]):
                rows.append(("LinkedIn session", OK, "li_at cookie present"))
            else:
                rows.append(
                    ("LinkedIn session", BAD, "logged out — log in in that Chrome window")
                )
    except Exception as exc:  # noqa: BLE001 -- every attach failure reads the same
        first = (str(exc).strip().splitlines() or [""])[0]
        rows.append(("CDP port", BAD, f"can't attach: {first}"))
        rows.append(("LinkedIn session", "[dim]—[/]", "run ./chrome-debug.sh first"))
    return rows


def run(store_path=None) -> None:
    store = Store(store_path)
    leads = store.data["leads"]

    table = Table(title="jl doctor", header_style="bold", show_lines=False)
    table.add_column("check")
    table.add_column("", width=4)
    table.add_column("detail", overflow="fold")

    rows: list[tuple[str, str, str]] = [
        ("Store", OK, f"{store.path} — {len(leads)} leads, {len(store.muted)} muted authors"),
    ]
    rows += _gmail_rows()
    rows += _chrome_rows()

    for name, state, detail in rows:
        table.add_row(name, state, detail)
    console.print(table)

    if store.last_runs_empty():
        console.print(
            "[bold red]Two consecutive scroll runs captured nothing.[/] "
            "Fix the selector in harvest.js — don't add retries."
        )
