"""
`data/new-leads.json` -- the "what changed?" file.

Three artifacts now, each answering a different question:

  data/leads.json      full state. Every field, every lead, your review
                       decisions. The thing the tool reads and writes.
  runs/<stamp>.json    an immutable record of one run, with full lead objects.
  data/new-leads.json  this. Rebuilt after every run, nine fields per lead,
                       and it separates the leads that were NEW in the last run
                       from the whole set -- which is the one question
                       leads.json cannot answer at a glance.

`last_run_leads` holds only what was new. A run that finds nothing leaves it
empty, which is itself the answer.

Both lists are sorted best-fit first, so hard-rejected leads sink to the
bottom rather than needing a separate filter.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = REPO_ROOT / "data" / "new-leads.json"

# Exactly these, in this order. Deliberately no body/snippet: this file is for
# scanning, and data/leads.json is one lookup away when you want the post.
# `query` is the search that surfaced the lead -- null for Gmail leads, which
# come from an alert rather than a search.
FIELDS = (
    "author_name",
    "author_url",
    "company",
    "emails",
    "fit_score",
    "hiring",
    "links",
    "post_url",
    "query",
    "source",
)

_README = [
    "Rebuilt after every `jl poll` and `jl harvest`. Do not hand-edit:",
    "data/leads.json is the source of truth and this is derived from it.",
    "",
    "last_run_leads = the leads that were NEW in the run described by",
    "`last_run`. all_leads = everything in the store. Both are sorted",
    "best-fit first, so hard rejects (fit_score -999) sink to the bottom.",
]


def slim(lead: dict) -> dict:
    """One lead, reduced to the scanning fields."""
    return {field: lead.get(field) for field in FIELDS}


def _rank(lead: dict) -> tuple[int, int]:
    return (-(lead.get("fit_score") or 0), -(lead.get("captured_at") or 0))


def rebuild(
    store,
    *,
    new_ext_ids: Iterable[str] = (),
    run: dict[str, Any] | None = None,
    path: Path | str | None = None,
) -> Path:
    """Regenerate the file from the store. Returns the path."""
    target = Path(path) if path else DEFAULT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)

    leads = sorted(store.data["leads"].values(), key=_rank)
    fresh = set(new_ext_ids)

    payload = {
        "_readme": _README,
        "updated_at": int(datetime.now().timestamp()),
        "last_run": run or {},
        "last_run_leads": [slim(l) for l in leads if l.get("ext_id") in fresh],
        "all_leads": [slim(l) for l in leads],
    }

    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=False, ensure_ascii=False) + "\n", "utf-8"
    )
    os.replace(tmp, target)
    return target
