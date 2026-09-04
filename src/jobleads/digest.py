"""Ranking, terminal rendering, CSV export."""

from __future__ import annotations

import csv
import time
from pathlib import Path

from rich import box
from rich.console import Console
from rich.table import Table

from .store import Store

console = Console()

EXPORT_COLUMNS = [
    "ext_id",
    "source",
    "captured_at",
    "fit_score",
    "title",
    "company",
    "location",
    "author_name",
    "author_url",
    "emails",
    "links",
    "post_url",
    "status",
    "snippet",
]


def age(ts: int | None) -> str:
    if not ts:
        return "?"
    mins = max(0, int((time.time() - ts) / 60))
    if mins < 60:
        return f"{mins}m"
    if mins < 60 * 48:
        return f"{mins // 60}h"
    return f"{mins // 1440}d"


def render(leads: list[dict], *, title: str = "Job leads") -> None:
    if not leads:
        console.print("[yellow]Nothing to show.[/] Try `jl poll`, or widen --since.")
        return

    # Fixed widths for the small columns, ratios for the three that carry the
    # text, so the table degrades gracefully in a narrow terminal instead of
    # collapsing the left-hand columns to nothing.
    table = Table(
        title=f"{title} ({len(leads)})",
        header_style="bold",
        box=box.SIMPLE_HEAD,
        expand=True,
        pad_edge=False,
    )
    table.add_column("#", width=3, justify="right", style="dim", no_wrap=True)
    table.add_column("fit", width=3, justify="right", no_wrap=True)
    table.add_column("age", width=4, justify="right", style="dim", no_wrap=True)
    table.add_column("s", width=1, style="dim", no_wrap=True)
    table.add_column("role / post", ratio=5, no_wrap=True, overflow="ellipsis")
    table.add_column("company / author", ratio=2, no_wrap=True, overflow="ellipsis")
    table.add_column("email", ratio=3, style="green", no_wrap=True, overflow="ellipsis")
    table.add_column("🔗", width=2, justify="right", no_wrap=True)

    for i, lead in enumerate(leads, 1):
        emails = lead.get("emails") or []
        links = lead.get("links") or []
        fit = lead.get("fit_score", 0)
        colour = "bold green" if fit >= 8 else "yellow" if fit >= 4 else "white"
        table.add_row(
            str(i),
            f"[{colour}]{fit}[/]",
            age(lead.get("captured_at")),
            (lead.get("source") or "?")[0],
            " ".join((lead.get("title") or lead.get("snippet") or "").split()),
            " ".join((lead.get("company") or lead.get("author_name") or "—").split()),
            emails[0] if emails else "—",
            str(len(links)) if links else "—",
        )

    console.print(table)
    with_email = sum(1 for l in leads if l.get("emails"))
    with_link = sum(1 for l in leads if l.get("links"))
    console.print(
        f"[dim]{with_email} with an email, {with_link} with a link. "
        f"s = source (g gmail alert, s scroll). "
        f"`jl show N` for one lead, `jl review` to work the queue.[/]"
    )


def detail(lead: dict) -> None:
    from rich.panel import Panel

    body = []
    body.append(f"[bold]{lead.get('title') or '(no title)'}[/]")
    if lead.get("company"):
        body.append(f"company: {lead['company']}")
    if lead.get("location"):
        body.append(f"location: {lead['location']}")
    if lead.get("author_name") or lead.get("author_url"):
        body.append(f"author: {lead.get('author_name') or '?'}  {lead.get('author_url') or ''}")
    body.append(f"fit: [bold]{lead.get('fit_score')}[/]  ({', '.join(lead.get('fit_reasons') or []) or 'no signals'})")
    if lead.get("emails"):
        body.append("emails: [green]" + ", ".join(lead["emails"]) + "[/]")
    for link in (lead.get("links") or [])[:6]:
        body.append(f"link: [blue]{link}[/]")
    body.append(f"post: [blue]{lead.get('post_url')}[/]")
    body.append("")
    # the full post when we have it, so a decision can be made without opening
    # LinkedIn; snippet is only the display cut used in the table
    text = (lead.get("body") or lead.get("snippet") or "").strip()
    body.append(text if len(text) <= 1800 else text[:1800] + " […]")

    console.print(
        Panel(
            "\n".join(body),
            title=f"{lead.get('source')} · {age(lead.get('captured_at'))} old · {lead.get('status')}",
            border_style="cyan",
        )
    )


def export_csv(leads: list[dict], out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=EXPORT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for lead in leads:
            row = dict(lead)
            row["emails"] = " ".join(lead.get("emails") or [])
            row["links"] = " ".join(lead.get("links") or [])
            row["snippet"] = " ".join((lead.get("snippet") or "").split())
            writer.writerow(row)
    return out


def stats(store: Store) -> None:
    leads = list(store.data["leads"].values())

    by_status: dict[str, int] = {}
    by_source: dict[str, int] = {}
    for lead in leads:
        key = lead.get("status", "new")
        by_status[key] = by_status.get(key, 0) + 1
        src = lead.get("source", "?")
        by_source[src] = by_source.get(src, 0) + 1

    table = Table(title=f"{store.path.name} — {len(leads)} leads", header_style="bold")
    table.add_column("bucket")
    table.add_column("count", justify="right")
    for status, count in sorted(by_status.items(), key=lambda kv: -kv[1]):
        table.add_row(f"status: {status}", str(count))
    for source, count in sorted(by_source.items(), key=lambda kv: -kv[1]):
        table.add_row(f"[dim]source: {source}[/]", str(count))
    table.add_row("with an email", str(sum(1 for l in leads if l.get("emails"))))
    table.add_row("with a link", str(sum(1 for l in leads if l.get("links"))))
    table.add_row("muted authors", str(len(store.muted)))
    console.print(table)

    runs = store.data.get("scroll_runs") or []
    if runs:
        last = runs[-1]
        console.print(
            f"[dim]last scroll run {age(last['at'])} ago: "
            f"{last['searches']} searches, {last['captured']} rendered, {last['new']} new[/]"
        )
    if store.last_runs_empty():
        console.print(
            "[bold red]Two consecutive scroll runs captured nothing.[/] "
            "LinkedIn changed their DOM — fix the selector in harvest.js. Do not add retries."
        )
