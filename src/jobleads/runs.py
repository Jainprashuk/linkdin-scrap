"""
One JSON file per run, in `runs/`.

`data/leads.json` is the cumulative store -- deduped, carrying your review
decisions, always the current state. It answers "what do I have?".

A run file answers a different question: "what did *that* run see?". It is
immutable once written, and it holds every hiring lead the run touched, marked
`is_new` or not, alongside the stats, the queries used and the caps in force.
That makes it the thing to diff when the yield changes: whether a quiet morning
means LinkedIn changed their DOM, your queries went stale, or there genuinely
were no new posts.

Filenames sort chronologically: `runs/2026-09-03_142205_scroll.json`.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIR = REPO_ROOT / "runs"


def path_for(source: str, *, directory: Path | str | None = None, at: float | None = None) -> Path:
    """Timestamped path, stepped aside if one already exists for this second."""
    folder = Path(directory) if directory else DEFAULT_DIR
    stamp = datetime.fromtimestamp(at or time.time()).strftime("%Y-%m-%d_%H%M%S")
    candidate = folder / f"{stamp}_{source}.json"
    suffix = 2
    while candidate.exists():
        candidate = folder / f"{stamp}_{source}-{suffix}.json"
        suffix += 1
    return candidate


def write(
    source: str,
    stats: dict[str, Any],
    leads: list[dict],
    *,
    directory: Path | str | None = None,
    extra: dict[str, Any] | None = None,
    at: float | None = None,
) -> Path:
    """
    Write one run's record. Returns the path.

    `leads` should carry `is_new`, so a run file distinguishes what it found
    from what it merely saw again.
    """
    moment = at or time.time()
    target = path_for(source, directory=directory, at=moment)
    target.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "run": {
            "at": int(moment),
            "at_local": datetime.fromtimestamp(moment).strftime("%Y-%m-%d %H:%M:%S"),
            "source": source,
            "stats": stats,
            **(extra or {}),
        },
        "leads": leads,
    }

    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n", "utf-8"
    )
    os.replace(tmp, target)
    return target


def recent(limit: int = 15, *, directory: Path | str | None = None) -> list[dict]:
    """Newest run files first, with a one-line summary of each."""
    folder = Path(directory) if directory else DEFAULT_DIR
    if not folder.exists():
        return []
    # Ordered by the run's own timestamp, read from inside the file. Neither
    # alternative works: filenames lie when two runs share a second (the
    # "…_scroll-2" suffix sorts first), and mtime lies for a backfilled file,
    # which is written today but describes a run from last week. mtime is only
    # the tie-break.
    rows: list[dict[str, Any]] = []
    for path in folder.glob("*.json"):
        stat = path.stat()
        row: dict[str, Any] = {"path": path, "size": stat.st_size}
        try:
            data = json.loads(path.read_text("utf-8"))
            row["run"] = data.get("run", {})
            row["leads"] = len(data.get("leads") or [])
        except (json.JSONDecodeError, OSError) as exc:
            row["error"] = str(exc)
        row["_sort"] = (row.get("run", {}).get("at") or 0, stat.st_mtime)
        rows.append(row)

    rows.sort(key=lambda r: r.pop("_sort"), reverse=True)
    out = rows[:limit]
    return out
