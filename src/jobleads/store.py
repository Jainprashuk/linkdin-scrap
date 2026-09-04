"""
JSON-file store. Prototype-grade on purpose: one file, in the repo, so the whole
lead history is greppable and diffable in git.

Layout (keys sorted on write so diffs stay readable):

    {
      "version": 1,
      "updated_at": 1730000000,
      "leads":          { "<ext_id>": {...lead...}, ... },
      "muted_authors":  { "<author_url>": {"muted_at":…, "reason":…}, ... },
      "gmail_seen":     ["<gmail message id>", ...],
      "scroll_runs":    [{"at":…, "searches":…, "captured":…, "new":…}, ...],
      "link_cache":     { "<shortlink>": "<resolved destination>" }
    }

`ext_id` is the dedupe key: `gmail:<job id>` for alert leads, and for scroll
leads a synthetic `post:<hash of author + body prefix>`, because LinkedIn's SDUI
content search exposes no activity URN anywhere in the DOM. See
`scroll_harvest.synth_ext_id` for why hashing text is safe here.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Iterable

VERSION = 1
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = REPO_ROOT / "data" / "leads.json"

STATUSES = ("new", "interested", "applied", "rejected", "junk")


def now() -> int:
    return int(time.time())


def _empty() -> dict[str, Any]:
    return {
        "version": VERSION,
        "updated_at": now(),
        "leads": {},
        "muted_authors": {},
        "gmail_seen": [],
        "scroll_runs": [],
        "link_cache": {},
    }


class Store:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else DEFAULT_PATH
        self.data = self._load()

    # -- persistence -------------------------------------------------------- #

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return _empty()
        try:
            data = json.loads(self.path.read_text("utf-8") or "{}")
        except json.JSONDecodeError as exc:
            raise SystemExit(
                f"{self.path} is not valid JSON ({exc}). Fix or delete it; "
                f"a backup of the last good write is at {self.path}.bak"
            )
        base = _empty()
        base.update(data)
        return base

    def save(self) -> None:
        """Atomic write, with the previous file kept as .bak."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data["updated_at"] = now()
        self.data["version"] = VERSION
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(self.data, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            "utf-8",
        )
        if self.path.exists():
            os.replace(self.path, self.path.with_suffix(".json.bak"))
        os.replace(tmp, self.path)

    # -- leads -------------------------------------------------------------- #

    def get(self, ext_id: str) -> dict | None:
        return self.data["leads"].get(ext_id)

    def upsert(self, lead: dict) -> bool:
        """
        Insert, or refresh an existing lead in place. Returns True if new.

        A refresh never clobbers your review decisions (`status`, `reviewed_at`,
        `notes`) and never moves `captured_at`; it does fill in fields that were
        empty before and take the longer snippet, because a second sighting of
        the same post often renders more text.
        """
        ext_id = lead["ext_id"]
        existing = self.data["leads"].get(ext_id)
        if existing is None:
            lead.setdefault("captured_at", now())
            lead.setdefault("status", "new")
            lead["last_seen_at"] = now()
            self.data["leads"][ext_id] = lead
            return True

        keep = {k: existing.get(k) for k in ("status", "reviewed_at", "notes", "captured_at")}
        merged = dict(existing)
        for key, value in lead.items():
            if key in keep:
                continue
            if key in ("snippet", "body") and len(value or "") <= len(
                existing.get(key) or ""
            ):
                continue
            if key in ("emails", "links", "company_emails", "personal_emails"):
                seen = list(existing.get(key) or [])
                for item in value or []:
                    if item not in seen:
                        seen.append(item)
                merged[key] = seen
                continue
            if value in (None, "", [], {}) and existing.get(key) not in (None, "", [], {}):
                continue
            merged[key] = value
        merged.update({k: v for k, v in keep.items() if v is not None})
        merged["last_seen_at"] = now()
        self.data["leads"][ext_id] = merged
        return False

    def leads(
        self,
        *,
        status: str | None = None,
        source: str | None = None,
        since: int | None = None,
        min_score: int | None = None,
        include_rejected: bool = False,
    ) -> list[dict]:
        out = []
        for lead in self.data["leads"].values():
            if status and lead.get("status") != status:
                continue
            if source and lead.get("source") != source:
                continue
            if since and lead.get("captured_at", 0) < since:
                continue
            if min_score is not None and lead.get("fit_score", 0) < min_score:
                continue
            if not include_rejected and lead.get("rejected"):
                continue
            out.append(lead)
        out.sort(key=lambda l: (-l.get("fit_score", 0), -l.get("captured_at", 0)))
        return out

    def set_status(self, ext_id: str, status: str) -> None:
        if status not in STATUSES:
            raise ValueError(f"unknown status {status!r}; expected one of {STATUSES}")
        lead = self.data["leads"][ext_id]
        lead["status"] = status
        lead["reviewed_at"] = now()

    # -- mute list ---------------------------------------------------------- #

    @property
    def muted(self) -> set[str]:
        return set(self.data["muted_authors"])

    def mute(self, author_url: str, reason: str = "") -> None:
        self.data["muted_authors"][author_url] = {"muted_at": now(), "reason": reason}

    def unmute(self, author_url: str) -> bool:
        return self.data["muted_authors"].pop(author_url, None) is not None

    def apply_mutes(self) -> int:
        """Junk every existing lead from a now-muted author. Returns count."""
        hit = 0
        for lead in self.data["leads"].values():
            if lead.get("author_url") in self.muted and lead.get("status") != "junk":
                lead["status"] = "junk"
                lead["rejected"] = True
                lead["fit_score"] = -999
                lead["fit_reasons"] = ["hard reject: muted author"]
                lead["reviewed_at"] = now()
                hit += 1
        return hit

    # -- gmail bookkeeping -------------------------------------------------- #

    def gmail_seen(self) -> set[str]:
        return set(self.data["gmail_seen"])

    def mark_gmail_seen(self, ids: Iterable[str]) -> None:
        seen = self.data["gmail_seen"]
        known = set(seen)
        for mid in ids:
            if mid not in known:
                seen.append(mid)
                known.add(mid)
        # bounded: alert mail older than a few hundred messages is irrelevant
        del seen[:-2000]

    # -- scroll bookkeeping ------------------------------------------------- #

    def record_scroll_run(self, searches: int, captured: int, new: int) -> None:
        self.data["scroll_runs"].append(
            {"at": now(), "searches": searches, "captured": captured, "new": new}
        )
        del self.data["scroll_runs"][:-50]

    def last_runs_empty(self, n: int = 2) -> bool:
        runs = self.data["scroll_runs"][-n:]
        return len(runs) == n and all(r.get("captured", 0) == 0 for r in runs)
