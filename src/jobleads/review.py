"""
Phase 4 -- interactive review queue.

One lead per screen, single keypress to decide. The mute list is the part that
makes this sustainable: a dozen consultancy accounts will account for most of
the noise within two weeks.
"""

from __future__ import annotations

import subprocess
import sys
import webbrowser

from rich.console import Console

from . import digest
from .store import Store

console = Console()

KEYS = """
  [bold]i[/] interested   [bold]a[/] applied   [bold]r[/] rejected   [bold]j[/] junk
  [bold]m[/] mute author  [bold]o[/] open post in browser   [bold]s[/] skip   [bold]q[/] quit
"""


def _getch() -> str:
    """One keypress, no Enter. Falls back to line input where tty tricks fail."""
    try:
        import termios
        import tty

        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            ch = sys.stdin.read(1)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
        return ch.lower()
    except Exception:  # noqa: BLE001 -- not a tty, piped input, Windows
        return (sys.stdin.readline().strip() or "s")[:1].lower()


def _open(url: str) -> None:
    if not url:
        return
    if sys.platform == "darwin":
        subprocess.run(["open", url], check=False)
    else:
        webbrowser.open(url)


def run(store: Store, leads: list[dict]) -> dict:
    """Walk the queue. Saves after every decision so a ctrl-C loses nothing."""
    tally = {"interested": 0, "applied": 0, "rejected": 0, "junk": 0, "muted": 0, "skipped": 0}
    if not leads:
        console.print("[yellow]Queue is empty.[/]")
        return tally

    index = 0
    while index < len(leads):
        lead = leads[index]
        console.clear()
        console.print(f"[dim]{index + 1} of {len(leads)}[/]")
        digest.detail(lead)
        console.print(KEYS)

        key = _getch()

        if key == "q":
            break
        if key == "o":
            _open(lead.get("post_url") or (lead.get("links") or [None])[0])
            continue  # same lead again after the browser opens
        if key == "s":
            tally["skipped"] += 1
            index += 1
            continue
        if key == "m":
            author = lead.get("author_url")
            if not author:
                console.print("[yellow]No author URL on this lead — nothing to mute.[/]")
                _getch()
                continue
            store.mute(author, reason=f"muted while reviewing {lead['ext_id']}")
            hit = store.apply_mutes()
            store.save()
            tally["muted"] += 1
            console.print(f"[red]Muted {author}[/] — junked {hit} lead(s) from them.")
            leads = [l for l in leads if l.get("author_url") != author]
            continue

        status = {"i": "interested", "a": "applied", "r": "rejected", "j": "junk"}.get(key)
        if status:
            store.set_status(lead["ext_id"], status)
            store.save()
            tally[status] += 1
            index += 1
        # any other key: redraw the same lead

    console.print(
        "  ".join(f"[bold]{k}[/] {v}" for k, v in tally.items() if v) or "nothing decided"
    )
    return tally
