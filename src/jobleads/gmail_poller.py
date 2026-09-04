"""
Phase 2 -- LinkedIn job-alert emails, parsed out of Gmail.

Zero risk: it is your own mail, read through Google's official API, with the
read-only scope. No LinkedIn automation is involved.

Bookkeeping deviation from the build plan: the plan marks alert mail as read,
which needs the `gmail.modify` write scope. Instead we remember the message ids
we have already parsed in the local JSON store, which keeps the token read-only
and leaves your mailbox untouched.

`parse_alert_html()` is a pure function -- it is the part worth testing, and it
needs no credentials.
"""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any, Iterable

from bs4 import BeautifulSoup

from . import brief, extract, runs
from .store import Store, now

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CONFIG_DIR = Path.home() / ".job-leads"
CREDENTIALS_PATH = CONFIG_DIR / "credentials.json"
TOKEN_PATH = CONFIG_DIR / "token.json"

DEFAULT_LABEL = "linkedin-jobs"
ALERT_SENDERS = ("jobs-listings@linkedin.com", "jobalerts-noreply@linkedin.com")

JOB_ID = re.compile(r"/jobs/view/(\d+)")

# anchor text that is chrome, not a job title
GENERIC_ANCHOR = {
    "view job", "view jobs", "see all jobs", "see more jobs", "apply now",
    "apply", "unsubscribe", "linkedin", "view all", "see all", "settings",
    "help", "easy apply",
}

# lines inside a job card that are neither company nor location
CARD_NOISE = re.compile(
    r"^(?:actively\s+recruiting|be\s+an\s+early\s+applicant|easy\s+apply|"
    r"promoted|viewed|new|\d+\s+(?:connections?|applicants?|school\s+alum\w*)|"
    r"\d+\s+\w+\s+ago|(?:your\s+)?profile\s+matches|"
    r"see\s+(?:all|more)|view\s+job|apply|unsubscribe|actively\s+hiring)\b",
    re.I,
)

LOCATION_HINT = re.compile(
    r"\b(?:remote|hybrid|on-?site|india|haryana|karnataka|maharashtra|"
    r"telangana|uttar\s+pradesh|delhi|gurugram|gurgaon|noida|bengaluru|"
    r"bangalore|hyderabad|pune|mumbai|chennai|kolkata|ahmedabad|jaipur)\b",
    re.I,
)


# --------------------------------------------------------------------------- #
# pure parsing
# --------------------------------------------------------------------------- #


def _lines(node: Any) -> list[str]:
    raw = node.get_text("\n", strip=True) if node is not None else ""
    out: list[str] = []
    for line in raw.split("\n"):
        line = " ".join(line.split())
        if line and line not in out:
            out.append(line)
    return out


def _card(anchor: Any, title: str) -> Any:
    """
    Nearest ancestor that holds the whole job card.

    Anchored on structure, never on class names -- LinkedIn's classes are
    build-hashed. We walk up until the block carries meaningfully more text than
    the title itself but is still smaller than the surrounding email.
    """
    node = anchor
    best = anchor
    for _ in range(8):
        node = node.parent
        if node is None:
            break
        size = len(node.get_text(" ", strip=True))
        if size > len(title) + 8:
            best = node
            if size < 400:
                return node
    return best


def parse_alert_html(html: str) -> list[dict]:
    """
    Pull one record per listing out of a LinkedIn job-alert email.

    Returns dicts of {job_id, title, company, location, apply_url}. Listings
    whose title cannot be read are skipped rather than guessed at.
    """
    soup = BeautifulSoup(html or "", "html.parser")
    out: dict[str, dict] = {}

    for anchor in soup.find_all("a", href=True):
        match = JOB_ID.search(anchor["href"])
        if not match:
            continue
        job_id = match.group(1)
        title = " ".join(anchor.get_text(" ", strip=True).split())
        if not title or title.lower() in GENERIC_ANCHOR or len(title) < 3:
            continue
        if job_id in out:
            continue

        rest = [
            line
            for line in _lines(_card(anchor, title))
            if line != title and line not in title and not CARD_NOISE.match(line)
        ]
        # Cards run title -> company -> location, so take company positionally
        # and only then look for a location line. Doing it the other way round
        # reads "Delhi Fintech Pvt Ltd" as a location.
        company = rest[0] if rest else None
        tail = rest[1:]
        location = next((l for l in tail if LOCATION_HINT.search(l)), tail[0] if tail else None)

        out[job_id] = {
            "job_id": job_id,
            "title": title,
            "company": company,
            "location": location,
            "apply_url": anchor["href"],
        }

    return list(out.values())


def html_from_payload(payload: dict) -> str:
    """Depth-first walk of a Gmail MIME tree for the richest body part."""
    stack = [payload]
    html, plain = "", ""
    while stack:
        part = stack.pop(0)
        mime = part.get("mimeType", "")
        data = (part.get("body") or {}).get("data")
        if data:
            text = base64.urlsafe_b64decode(data.encode()).decode("utf-8", "replace")
            if mime == "text/html" and not html:
                html = text
            elif mime == "text/plain" and not plain:
                plain = text
        stack.extend(part.get("parts") or [])
    return html or plain


def listing_to_lead(listing: dict, *, muted: set[str]) -> dict:
    text = "\n".join(
        p for p in (listing.get("title"), listing.get("company"), listing.get("location")) if p
    )
    fields = extract.extract(text, muted_authors=muted, extra_links=[listing["apply_url"]])
    return {
        "ext_id": f"gmail:{listing['job_id']}",
        "source": "gmail",
        "captured_at": now(),
        "author_url": None,
        "author_name": None,
        "company": listing.get("company"),
        "title": listing.get("title"),
        "location": listing.get("location"),
        "post_url": f"https://www.linkedin.com/jobs/view/{listing['job_id']}/",
        "body": text,
        "snippet": fields["snippet"],
        "emails": fields["emails"],
        "links": fields["links"],
        "fit_score": fields["fit_score"],
        "fit_reasons": fields["fit_reasons"],
        "rejected": fields["rejected"],
        "status": "junk" if fields["rejected"] else "new",
    }


# --------------------------------------------------------------------------- #
# Gmail API
# --------------------------------------------------------------------------- #


def service():
    """
    Authorised Gmail client. Opens a browser for consent, then caches the token.

    While the Cloud project sits in "Testing" publishing status, Google expires
    the refresh token every 7 days, so re-consent is a normal weekly event, not
    a failure. When it happens the stale token is dropped and the browser opens
    again rather than throwing a RefreshError at you.
    """
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    creds = None
    if TOKEN_PATH.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
        except (ValueError, KeyError):
            creds = None
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except GoogleAuthError:
            TOKEN_PATH.unlink(missing_ok=True)
            creds = None
            print("Gmail token expired (normal in Testing mode) — re-consenting.")
    if not creds or not creds.valid:
        if not CREDENTIALS_PATH.exists():
            raise SystemExit(
                f"No OAuth client at {CREDENTIALS_PATH}.\n"
                "Google Cloud console -> APIs & Services -> enable Gmail API ->\n"
                "Credentials -> OAuth client ID -> Desktop app -> download JSON ->\n"
                f"save it as {CREDENTIALS_PATH}"
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), SCOPES)
        creds = flow.run_local_server(port=0)
        TOKEN_PATH.write_text(creds.to_json(), "utf-8")
        TOKEN_PATH.chmod(0o600)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _query(label: str | None) -> str:
    senders = " OR ".join(f"from:{s}" for s in ALERT_SENDERS)
    query = f"({senders})"
    if label:
        query = f"label:{label} {query}"
    return query


def poll(
    store: Store,
    *,
    label: str | None = DEFAULT_LABEL,
    max_messages: int = 50,
    newer_than_days: int = 7,
    runs_dir=None,
    brief_path=None,
) -> dict:
    """Fetch unparsed alert mail, extract listings, upsert. Returns a summary."""
    api = service()
    query = f"{_query(label)} newer_than:{newer_than_days}d"

    listed = (
        api.users()
        .messages()
        .list(userId="me", q=query, maxResults=max_messages)
        .execute()
    )
    message_ids = [m["id"] for m in listed.get("messages", [])]
    already = store.gmail_seen()
    todo = [mid for mid in message_ids if mid not in already]

    stats = {"matched": len(message_ids), "parsed": 0, "listings": 0, "new": 0, "query": query}
    captured: list[dict] = []

    for mid in todo:
        msg = api.users().messages().get(userId="me", id=mid, format="full").execute()
        html = html_from_payload(msg.get("payload") or {})
        listings = parse_alert_html(html)
        stats["parsed"] += 1
        stats["listings"] += len(listings)
        for listing in listings:
            lead = listing_to_lead(listing, muted=store.muted)
            is_new = store.upsert(lead)
            if is_new:
                stats["new"] += 1
            captured.append(dict(lead, is_new=is_new))
        store.mark_gmail_seen([mid])

    store.save()
    run_file = runs.write(
        "gmail",
        dict(stats),
        captured,
        directory=runs_dir,
        extra={"label": label, "config": str(extract.load_config().path)},
    )
    stats["run_file"] = str(run_file)
    from datetime import datetime

    stats["brief_file"] = str(
        brief.rebuild(
            store,
            new_ext_ids=[l["ext_id"] for l in captured if l.get("is_new")],
            run={
                "at": now(),
                "at_local": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "source": "gmail",
                "new": stats["new"],
                "seen": stats["listings"],
                "label": label,
                "run_file": str(run_file),
            },
            path=brief_path,
        )
    )
    return stats
