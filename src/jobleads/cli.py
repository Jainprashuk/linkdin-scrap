"""`jl` -- the whole tool's front door."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console

from . import digest as digest_mod
from . import extract, review as review_mod
from .store import STATUSES, Store

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Job lead harvester. `jl poll` (Gmail, zero risk) then `jl digest`.",
)
console = Console()

DB = typer.Option(None, "--store", help="Path to leads.json (default: ./data/leads.json)")


def _store(path: Optional[Path]) -> Store:
    return Store(path)


_DURATION = re.compile(r"^(\d+)\s*([mhdw])$", re.I)


def _since(spec: Optional[str]) -> Optional[int]:
    """'24h' / '3d' / '90m' / '2w' -> unix cutoff. None means all of history."""
    if not spec or spec.lower() in ("all", "0"):
        return None
    match = _DURATION.match(spec.strip())
    if not match:
        raise typer.BadParameter("use forms like 24h, 3d, 90m, 2w, or 'all'")
    count, unit = int(match.group(1)), match.group(2).lower()
    seconds = {"m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
    return int(time.time()) - count * seconds


# --------------------------------------------------------------------------- #


@app.command()
def poll(
    store: Optional[Path] = DB,
    label: str = typer.Option("linkedin-jobs", help="Gmail label holding the alert mail"),
    max_messages: int = typer.Option(50, "--max", help="Cap on messages fetched per run"),
    days: int = typer.Option(7, help="Only look at alert mail newer than this"),
    runs_dir: Optional[Path] = typer.Option(None, "--runs-dir", help="Where to write the run file"),
    brief_path: Optional[Path] = typer.Option(None, "--brief", help="Where to write new-leads.json"),
):
    """Parse LinkedIn job-alert emails out of Gmail. Unattended, zero risk."""
    from . import gmail_poller

    st = _store(store)
    stats = gmail_poller.poll(
        st,
        label=label or None,
        max_messages=max_messages,
        newer_than_days=days,
        runs_dir=runs_dir,
        brief_path=brief_path,
    )
    console.print(
        f"[green]{stats['new']} new[/] from {stats['listings']} listings "
        f"in {stats['parsed']} unread alert mail(s) ({stats['matched']} matched the query)."
    )
    if stats.get("brief_file"):
        console.print(
            f"[bold]{stats['new']} new[/] listed in {stats['brief_file']}", soft_wrap=True
        )
    if stats.get("run_file"):
        console.print(f"[dim]run file: {stats['run_file']}[/]", soft_wrap=True)
    if stats["matched"] and not stats["listings"]:
        console.print(
            "[yellow]Mail matched but no listings parsed.[/] LinkedIn changed their "
            "email template — fix parse_alert_html(), don't add retries."
        )


@app.command()
def harvest(
    store: Optional[Path] = DB,
    query: list[str] = typer.Option(None, "-q", "--query", help="Override the default searches (max 10)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print what would be captured, write nothing"),
    runs_dir: Optional[Path] = typer.Option(None, "--runs-dir", help="Where to write the run file"),
    brief_path: Optional[Path] = typer.Option(None, "--brief", help="Where to write new-leads.json"),
):
    """
    Attended scroll harvest. Launch ./chrome-debug.sh and log in first.

    One run per day, by hand. Caps are hard-coded. If LinkedIn shows a
    checkpoint, stop the project for a week.
    """
    from . import scroll_harvest

    st = _store(store)
    try:
        stats = scroll_harvest.harvest(
            st,
            list(query) if query else None,
            dry_run=dry_run,
            runs_dir=runs_dir,
            brief_path=brief_path,
            on_event=console.print,
        )
    except scroll_harvest.Checkpoint as exc:
        console.print(f"[bold red]{exc}[/]")
        raise typer.Exit(2)

    console.print(
        f"[green]{stats['new']} new[/] from {stats['hiring']} hiring posts "
        f"out of {stats['rendered']} rendered, across {stats['searches']} searches."
    )
    if stats.get("brief_file"):
        console.print(
            f"[bold]{stats['new']} new[/] listed in {stats['brief_file']}", soft_wrap=True
        )
    if stats.get("run_file"):
        console.print(f"[dim]run file: {stats['run_file']}[/]", soft_wrap=True)
    if stats["rendered"] == 0:
        console.print(
            "[bold red]Zero posts rendered.[/] If this happens twice, LinkedIn changed "
            "their DOM — fix the selector in harvest.js. Do not add retries."
        )


@app.command()
def digest(
    store: Optional[Path] = DB,
    since: str = typer.Option("3d", help="24h / 3d / 2w / all"),
    status: str = typer.Option("new", help=f"one of {', '.join(STATUSES)}, or 'any'"),
    source: Optional[str] = typer.Option(None, help="gmail | scroll"),
    min_score: Optional[int] = typer.Option(None, help="Hide anything below this fit score"),
    limit: int = typer.Option(40),
    with_email: bool = typer.Option(False, "--with-email", help="Only leads that exposed an email"),
    include_rejected: bool = typer.Option(False, "--all", help="Include hard-rejected leads"),
):
    """Ranked table of what has been captured."""
    st = _store(store)
    leads = st.leads(
        status=None if status == "any" else status,
        source=source,
        since=_since(since),
        min_score=min_score,
        include_rejected=include_rejected,
    )
    if with_email:
        leads = [l for l in leads if l.get("emails")]
    digest_mod.render(leads[:limit], title=f"{status} · last {since}")


@app.command()
def show(
    n: int = typer.Argument(..., help="Row number from the last digest, or a lead's ext_id"),
    store: Optional[Path] = DB,
    since: str = typer.Option("3d"),
    status: str = typer.Option("new"),
):
    """Full detail for one lead."""
    st = _store(store)
    leads = st.leads(status=None if status == "any" else status, since=_since(since))
    if 1 <= n <= len(leads):
        digest_mod.detail(leads[n - 1])
    else:
        raise typer.BadParameter(f"row {n} is not in the current {status}/{since} digest")


@app.command()
def review(
    store: Optional[Path] = DB,
    since: str = typer.Option("7d"),
    status: str = typer.Option("new"),
    min_score: Optional[int] = typer.Option(None),
    with_email: bool = typer.Option(False, "--with-email"),
):
    """Work the queue: i/a/r/j to decide, m to mute the author, o to open."""
    st = _store(store)
    leads = st.leads(
        status=None if status == "any" else status, since=_since(since), min_score=min_score
    )
    if with_email:
        leads = [l for l in leads if l.get("emails")]
    review_mod.run(st, leads)


@app.command()
def export(
    store: Optional[Path] = DB,
    status: str = typer.Option("interested", help=f"one of {', '.join(STATUSES)}, or 'any'"),
    out: Path = typer.Option(Path("exports/leads.csv"), help="CSV destination"),
    since: str = typer.Option("all"),
):
    """CSV of everything in a given status, for you to work through by hand."""
    st = _store(store)
    leads = st.leads(status=None if status == "any" else status, since=_since(since))
    path = digest_mod.export_csv(leads, out)
    console.print(f"[green]{len(leads)} leads[/] -> {path}", soft_wrap=True)


@app.command()
def mute(
    author_url: str = typer.Argument(..., help="The poster's /in/ or /company/ URL"),
    reason: str = typer.Option("", help="Why (for future-you)"),
    store: Optional[Path] = DB,
):
    """Mute a consultancy account and junk everything it has already posted."""
    st = _store(store)
    st.mute(author_url.split("?")[0].rstrip("/"), reason)
    hit = st.apply_mutes()
    st.save()
    console.print(f"Muted. Junked {hit} existing lead(s).")


@app.command()
def unmute(author_url: str, store: Optional[Path] = DB):
    """Undo a mute (already-junked leads stay junked)."""
    st = _store(store)
    if st.unmute(author_url.split("?")[0].rstrip("/")):
        st.save()
        console.print("Unmuted.")
    else:
        console.print("[yellow]That author was not muted.[/]")


@app.command()
def muted(store: Optional[Path] = DB):
    """List the mute list."""
    st = _store(store)
    if not st.data["muted_authors"]:
        console.print("[dim]Nothing muted yet.[/]")
        return
    for url, meta in st.data["muted_authors"].items():
        console.print(f"{url}  [dim]{meta.get('reason') or ''}[/]")


@app.command()
def rescore(store: Optional[Path] = DB):
    """Recompute every fit score with the current weights, after tuning them."""
    st = _store(store)
    changed = 0
    repaired = 0
    for lead in st.data["leads"].values():
        # Re-clean the stored text. Fixing a parser bug cannot retroactively
        # clean text already in the store, and `upsert` keeps the longer body,
        # so without this a lead captured under the old bug keeps LinkedIn's
        # chrome forever. Only bodies that still *open* with chrome are touched,
        # which is what stops a re-clean from trimming a healthy post.
        body = lead.get("body")
        if body and extract.looks_unclean(body):
            recleaned = extract.clean_post_text(body).body
            if len(recleaned) >= 40:
                lead["body"] = body = recleaned
                repaired += 1
        title = extract.title_of(body or lead.get("snippet") or "")
        if title and title != lead.get("title"):
            lead["title"] = title

        # body, not snippet: the snippet is a 600-char display cut, and
        # scoring it would give a different answer than the harvest did.
        result = extract.score(
            lead.get("body") or lead.get("snippet") or "",
            emails=lead.get("emails") or [],
            author_url=lead.get("author_url"),
            muted_authors=st.muted,
        )
        if lead.get("fit_score") != result.score:
            changed += 1
        lead["fit_score"] = result.score
        lead["fit_reasons"] = result.reasons
        lead["rejected"] = result.rejected
        if result.rejected and lead.get("status") == "new":
            lead["status"] = "junk"
    st.save()
    console.print(
        f"Rescored {len(st.data['leads'])} leads, {changed} score(s) changed"
        + (f", {repaired} body/title repaired." if repaired else ".")
    )


@app.command()
def resolve(
    store: Optional[Path] = DB,
    limit: int = typer.Option(100, help="Cap on HEAD requests this run"),
):
    """Expand lnkd.in / bit.ly apply links to their real destination."""
    from . import resolve as resolve_mod

    st = _store(store)
    stats = resolve_mod.resolve_store(st, limit=limit, on_event=console.print)
    console.print(
        f"[green]{stats['resolved']} resolved[/], {stats['failed']} unreachable, "
        f"across {stats['leads_touched']} lead(s)."
    )


@app.command()
def stats(store: Optional[Path] = DB):
    """What's in the store."""
    digest_mod.stats(_store(store))


@app.command()
def runs(
    limit: int = typer.Option(10, help="How many recent runs to list"),
    runs_dir: Optional[Path] = typer.Option(None, "--runs-dir"),
):
    """List the per-run output files, newest first."""
    from rich.table import Table

    from . import runs as runs_mod

    rows = runs_mod.recent(limit, directory=runs_dir)
    if not rows:
        folder = runs_dir or runs_mod.DEFAULT_DIR
        console.print(f"[yellow]No run files yet[/] in {folder}.")
        return

    table = Table(header_style="bold")
    table.add_column("when")
    table.add_column("src", style="dim")
    table.add_column("leads", justify="right")
    table.add_column("new", justify="right")
    table.add_column("file", overflow="fold", style="dim")
    for row in rows:
        run = row.get("run", {})
        stats = run.get("stats", {})
        table.add_row(
            run.get("at_local", "?"),
            run.get("source", "?"),
            str(row.get("leads", "?")),
            str(stats.get("new", "?")),
            row["path"].name,
        )
    console.print(table)


@app.command()
def doctor(store: Optional[Path] = DB):
    """Pre-flight checks: store, Gmail credentials, CDP port, LinkedIn session."""
    from . import doctor as doctor_mod

    doctor_mod.run(store)


@app.command()
def config(
    path: Optional[Path] = typer.Option(None, "--file", help="Validate a different config"),
):
    """Show and validate the rules in config.json."""
    from rich.table import Table

    from . import config as config_mod

    cfg = config_mod.load(path)

    table = Table(title=f"{cfg.path.name} — scoring signals", header_style="bold")
    table.add_column("rule")
    table.add_column("wt", justify="right")
    table.add_column("pattern", overflow="fold", style="dim")
    for signal in cfg.signals:
        colour = "green" if signal.weight > 0 else "red"
        table.add_row(signal.label, f"[{colour}]{signal.weight:+d}[/]", signal.pattern.pattern)
    console.print(table)

    console.print(
        f"experience floor: reject at [bold]{cfg.years_reject_at_or_above}+[/] years, "
        f"{cfg.years_bonus_weight:+d} at or below [bold]{cfg.years_bonus_at_or_below}[/]\n"
        f"company-domain email: [bold]{cfg.company_email_bonus:+d}[/]   "
        f"snippet: {cfg.snippet_length} chars   "
        f"free-mail domains: {len(cfg.junk_email_domains)}"
    )
    console.print(f"\n[bold]queries[/] ({len(cfg.queries)}, first {10} are used per run):")
    for query in cfg.queries:
        console.print(f"  · {query}")
    console.print(
        "\n[green]config is valid.[/] After editing: `pytest` to check nothing broke, "
        "then `jl rescore` to re-apply to stored leads."
    )


@app.command()
def check(text_file: Path = typer.Argument(..., help="A file with one pasted post in it")):
    """
    Run the extractor over pasted post text. No browser, no network.

    The fastest way to tune the regexes and weights against real posts.
    """
    fields = extract.extract(text_file.read_text("utf-8"))
    console.print(f"hiring: {fields['hiring']}   fit: [bold]{fields['fit_score']}[/]")
    console.print(f"reasons: {', '.join(fields['fit_reasons']) or '—'}")
    console.print(f"emails: [green]{fields['emails'] or '—'}[/]")
    console.print(f"  company-domain: {fields['company_emails'] or '—'}")
    console.print(f"  personal: {fields['personal_emails'] or '—'}")
    console.print(f"links: {fields['links'] or '—'}")
    console.print(f"min years: {fields['min_years']}")


def main() -> None:
    """
    Entry point for the `jl` script.

    Wraps the app so a broken config.json prints what is wrong with which key,
    rather than a traceback out of the middle of a scoring loop.
    """
    from .config import ConfigError

    try:
        app()
    except ConfigError as exc:
        # SystemExit, not typer.Exit: we are outside Typer's handling here, and
        # typer.Exit would surface as an uncaught traceback.
        console.print(f"[bold red]Bad config:[/] {exc}")
        raise SystemExit(2)


if __name__ == "__main__":
    main()
