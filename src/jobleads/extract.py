"""
Pure text -> structured-lead extraction.

No I/O, no network, no browser, no clock. The only outside input is
config.json, read once and cached, which holds every tunable rule -- see
config.py for why the split falls where it does.

This module is shared by both the Gmail track and the scroll track.
"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field

from .config import load as load_config

# --------------------------------------------------------------------------- #
# emails
# --------------------------------------------------------------------------- #

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]{2,}")

# Recruiters obfuscate specifically to defeat naive harvesters:
#   name [at] co [dot] com   name(at)co(dot)com   name @ co . com
# Both separators must be bracketed or whitespace-padded. That is what stops
# "work at Acme. In case..." and "us at www.foo.com" from being read as emails;
# genuine unobfuscated addresses are caught by EMAIL above instead.
_AT = r"(?:[\[({<]|\s)\s*(?:at|@)\s*(?:[\])}>]|\s)"
_DOT = r"(?:[\[({<]|\s)\s*(?:dot|\.)\s*(?:[\])}>]|\s)"
OBFUSC = re.compile(
    rf"([\w.+-]+?)\s*{_AT}\s*([\w-]+)\s*{_DOT}\s*([a-z]{{2,10}})"
    rf"(?:\s*{_DOT}\s*([a-z]{{2,10}}))?\b",
    re.I,
)

# Things that look like emails but never are.
_EMAIL_NOISE = re.compile(r"\.(png|jpe?g|gif|webp|svg|pdf|docx?)$", re.I)


def find_emails(text: str) -> list[str]:
    """All addresses in `text`, plain and obfuscated, lowercased and deduped."""
    found: list[str] = []

    for m in EMAIL.finditer(text or ""):
        found.append(m.group(0))

    for m in OBFUSC.finditer(text or ""):
        local, host, tld, tld2 = m.group(1), m.group(2), m.group(3), m.group(4)
        domain = f"{host}.{tld}" + (f".{tld2}" if tld2 else "")
        found.append(f"{local}@{domain}")

    out: list[str] = []
    for raw in found:
        addr = raw.strip().strip(".,;:").lower()
        addr = addr.lstrip(".")
        if _EMAIL_NOISE.search(addr) or addr.count("@") != 1:
            continue
        local, _, domain = addr.partition("@")
        if not local or "." not in domain:
            continue
        if addr not in out:
            out.append(addr)
    return out


def domain_of(email: str) -> str:
    return email.partition("@")[2].lower()


def is_company_email(email: str) -> bool:
    """
    True for addresses on a company domain rather than a free mail provider.

    Free-mail addresses are usually consultancy recruiters, not the hiring team;
    they are kept as leads but flagged, and earn no company-domain bonus.
    `filters.junk_email_domains` in config.json is the list.
    """
    return domain_of(email) not in load_config().junk_email_domains


# --------------------------------------------------------------------------- #
# is this even a hiring post
# --------------------------------------------------------------------------- #

def is_hiring(text: str) -> bool:
    """Gate: a post must match `filters.hiring` in config.json to be captured."""
    return bool(load_config().hiring.search(text or ""))


# Sentence-ish boundaries. LinkedIn posts use newlines and pipes as much as full
# stops, so all of them count.
_SEGMENT_SPLIT = re.compile(r"[\n.!?|•]")


def _segment_around(text: str, position: int) -> str:
    """The sentence-ish run of text containing `position`."""
    start, end = 0, len(text)
    for match in _SEGMENT_SPLIT.finditer(text):
        if match.end() <= position:
            start = match.end()
        elif match.start() >= position:
            end = match.start()
            break
    return text[start:end]


def is_seeker(text: str) -> bool:
    """
    True for candidates advertising themselves, and for engagement farms.

    These are the largest source of false positives in a real run: an
    "OPEN TO WORK | Python Developer, 2 years, Gurugram" post hits the stack,
    location and experience signals and lands at the top of the digest.

    Three config lists interact here (`filters.*` in config.json):
    `seeker` is phrasing only a candidate uses, and decides on its own.
    `seeker_ambiguous` is wording recruiters use too ("Are you open to work?"),
    so it only counts when its own sentence doesn't match `addresses_reader`
    and the post doesn't match `recruiter_voice` anywhere.
    """
    config = load_config()
    text = text or ""
    if config.seeker.search(text):
        return True
    if config.recruiter_voice.search(text):
        return False
    return any(
        not config.addresses_reader.search(_segment_around(text, m.start()))
        for m in config.seeker_ambiguous.finditer(text)
    )


def outside_india(text: str) -> str | None:
    """
    The foreign location named in `text`, when the post is clearly not an India
    role. None when it is, or when the post never says.

    Two config lists interact (`filters.*` in config.json): `non_india` is
    places and work-authorisation wording that only appear in overseas posts,
    `india` is anything that anchors a post here -- a city, "INR", "+91".

    `india` wins, deliberately, and silence is not a foreign country. Most
    genuine Indian posts name no location at all, so requiring an India mention
    would throw away the majority of real leads; and a post that names both
    ("Bengaluru team supporting our New York office") is an India role with a
    US client. Only the unambiguously overseas ones go.
    """
    config = load_config()
    text = text or ""
    if config.india.search(text):
        return None
    match = config.non_india.search(text)
    return " ".join(match.group(0).split()) if match else None


# --------------------------------------------------------------------------- #
# links
# --------------------------------------------------------------------------- #

URL = re.compile(r"(?:https?://|www\.|lnkd\.in/)[^\s<>\"'‘’“”]+", re.I)

# LinkedIn's own chrome, not something to apply through. `/search/` covers the
# hashtag links every recruiter post is stuffed with.
_LI_DROP_PATH = re.compile(
    r"^/(?:feed|in|company|school|posts|notifications|comm/feed|mynetwork|"
    r"groups|events|learning|help|legal|pulse|signup|login|uas|checkpoint|"
    r"search|hashtag|jobs/search)(?:/|$)",
    re.I,
)

# LinkedIn wraps every outbound link in an interstitial:
#   /safety/go/?url=https%3A%2F%2Flnkd%2Ein%2FdAbC123&urlhash=…&mt=…
# The real destination is the `url` param. Without unwrapping, every apply link
# in every post looks like linkedin.com chrome and gets dropped.
_LI_SAFETY = re.compile(r"^https?://(?:www\.)?linkedin\.com/safety/go/?\?", re.I)


def unwrap_link(url: str) -> str:
    """LinkedIn's outbound interstitial -> the real destination."""
    if not _LI_SAFETY.match(url or ""):
        return url
    query = urllib.parse.urlparse(url).query
    target = urllib.parse.parse_qs(query).get("url", [""])[0]
    return target or url


def _tidy_url(raw: str) -> str:
    url = raw.strip().rstrip(".,;:!?…")
    # balance a trailing paren that came from prose, not the URL
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1]
    while url.endswith("]") and url.count("]") > url.count("["):
        url = url[:-1]
    # Only bare hosts ("www.acme.com/jobs") get a scheme bolted on. Anything
    # that already has one -- including mailto: and tel: -- is left alone.
    if "://" not in url and ":" not in url.split("/", 1)[0]:
        url = "https://" + url
    return url


def _host_path(url: str) -> tuple[str, str]:
    rest = url.split("://", 1)[-1]
    host, _, path = rest.partition("/")
    return host.lower().removeprefix("www."), "/" + path


def find_links(text: str) -> list[str]:
    """Apply links in `text`. LinkedIn's own navigation links are dropped."""
    out: list[str] = []
    for m in URL.finditer(text or ""):
        url = _tidy_url(m.group(0))
        host, path = _host_path(url)
        if host.endswith("linkedin.com") and _LI_DROP_PATH.match(path):
            continue
        if host.endswith("linkedin.com") and path in ("/", ""):
            continue
        if url not in out:
            out.append(url)
    return out


SHORTENERS = {"lnkd.in", "bit.ly", "tinyurl.com", "rb.gy", "t.co", "cutt.ly"}


def is_shortlink(url: str) -> bool:
    return _host_path(url)[0] in SHORTENERS


# --------------------------------------------------------------------------- #
# post text -> author + body
# --------------------------------------------------------------------------- #
#
# A search result's innerText arrives with LinkedIn's own chrome wrapped around
# the post:
#
#     Feed post              <- marker
#     Sonal Bajpai           <- author
#      • 3rd+                <- degree
#     Assistant Manager @ …  <- headline
#     1h • Edited •          <- age
#     Follow                 <- last header line
#     EXL Hiring | Senior …  <- the post actually starts here
#     …
#     1 repost               <- engagement chrome
#     Like Comment Repost Send
#
# Left in, the header poisons the title and the footer pads every snippet with
# the same six words. Both ends are stripped structurally rather than by class
# name, and the whole thing is a pure function so it can be tested against
# pasted text.

# "Follow", but also "• Following" -- LinkedIn renders the latter for authors
# you already follow, and the bullet defeated a start-anchored match. That bug
# put "• Following" in the title of every post from someone I follow.
_HEADER_END = re.compile(r"^[•·\-\s]*(?:Follow|Following)[\s•·]*$", re.I)

# "2h •" at the start of a line, and the reshare form "with OnlyFrontendJobs • 3d •"
# where the age sits mid-line after a bullet.
_AGE_LINE = re.compile(
    r"^\d+\s*(?:m|h|d|w|mo|yr|min|hour|day|week|month)s?\b.*"
    r"|^.{0,60}?[•·]\s*\d+\s*(?:m|h|d|w|mo|yr)\b[\s•·]*$",
    re.I,
)
_DEGREE_LINE = re.compile(r"^[•·\s]*(?:1st|2nd|3rd\+?)\s*$", re.I)

# Chrome that renders as its own line. "Join" is a button on group and
# newsletter posts; "View my services" appears under promoted profiles.
_MARKER_LINE = re.compile(
    r"^(?:Feed post|Promoted|Suggested|Join|View my services|See translation)$", re.I
)

# A first line that is only a salutation tells you nothing about the role, and
# these are extremely common: "Hello All,", "Hi #Connections", "Dear Network".
_GREETING_LINE = re.compile(
    r"^(?:hi|hello|hey|dear|greetings|namaste|good\s+(?:morning|afternoon|evening))\b.{0,40}$",
    re.I | re.S,
)


def _is_greeting(line: str) -> bool:
    """
    A salutation and nothing else.

    Permissive on characters, because these lines are full of emoji ("Hi
    everyone! 👋"), but a line that says something about a role is never a
    greeting however it opens -- so "Hi, we are hiring React devs" survives.
    """
    return bool(_GREETING_LINE.match(line)) and not is_hiring(line)


def title_of(body: str) -> str | None:
    """
    The first line that actually says something, capped for the digest column.

    Skips salutations, so a post opening "Hi #Connections" is titled by its
    next line -- which is where the role always is.
    """
    lines = [line.strip() for line in (body or "").split("\n") if line.strip()]
    for line in lines:
        if _is_greeting(line) or len(line) < 12:
            continue
        return line[:120]
    return lines[0][:120] if lines else None

_FOOTER_LINE = re.compile(
    r"^(?:like|comment|repost|send|share|save|follow|following|see more|"
    r"…\s*more|show more|translate|activate to view larger image)$"
    r"|^\d[\d,.]*\s*(?:k|m)?\s*(?:repost|comment|reaction|impression|like|"
    r"view|follower)s?$"
    r"|^and\s+\d+\s+others?$"
    r"|^\d[\d,.]*\s*others?$",
    re.I,
)


@dataclass
class PostText:
    author_name: str | None
    body: str


def looks_unclean(body: str) -> bool:
    """
    True if `body` still opens with chrome, i.e. it was stored by a parser that
    missed it and is worth re-cleaning.

    Only the unambiguous markers count -- "Feed post", "Join", "• Following",
    "• 2nd". Deliberately NOT the age pattern: a real post can open "3 days
    notice period", and treating that as chrome would eat the first line.
    """
    first = next((line.strip() for line in (body or "").split("\n") if line.strip()), "")
    return bool(
        _MARKER_LINE.match(first) or _HEADER_END.match(first) or _DEGREE_LINE.match(first)
    )


def clean_post_text(raw: str) -> PostText:
    """Split a search-result block into its author and the post body itself."""
    lines = [line.strip() for line in (raw or "").split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        return PostText(None, "")

    # author: first line that isn't the "Feed post" marker or a degree badge
    author = next(
        (
            line
            for line in lines[:4]
            if not _MARKER_LINE.match(line)
            and not _DEGREE_LINE.match(line)
            and not _HEADER_END.match(line)
        ),
        None,
    )

    # Where the post itself begins. Two passes, because the header takes two
    # shapes: a normal post has an author block (name, degree, headline, age,
    # Follow) while a group or newsletter post has only a "Join" button and no
    # author line at all. Blindly skipping a fixed number of lines -- which an
    # earlier version did -- eats the first line of the latter.
    start = 0
    while start < len(lines) and (
        _MARKER_LINE.match(lines[start])
        or _DEGREE_LINE.match(lines[start])
        or _HEADER_END.match(lines[start])
        or _AGE_LINE.match(lines[start])
    ):
        start += 1
    for i in range(start, min(start + 8, len(lines))):
        if _HEADER_END.match(lines[i]) or _AGE_LINE.match(lines[i]):
            start = i + 1

    # trim engagement chrome off the tail
    end = len(lines)
    while end > start and _FOOTER_LINE.match(lines[end - 1]):
        end -= 1

    return PostText(author, "\n".join(lines[start:end]).strip())


# --------------------------------------------------------------------------- #
# years of experience
# --------------------------------------------------------------------------- #

YEARS = re.compile(
    r"(\d{1,2})\s*(?:\+|plus)?\s*(?:[-–—]|to)?\s*(\d{1,2})?\s*\+?\s*"
    r"(?:yrs?|years?)\b",
    re.I,
)


def min_years_required(text: str) -> int | None:
    """
    Lowest experience floor mentioned in the post.

    "2-4 years" -> 2, "5+ years" -> 5, "3 years" -> 3. When a post names several
    numbers we take the smallest floor: a post asking for "2 years with React,
    6 years overall" is not a senior-only post.
    """
    floors = [int(m.group(1)) for m in YEARS.finditer(text or "") if int(m.group(1)) <= 20]
    return min(floors) if floors else None


# --------------------------------------------------------------------------- #
# scoring
# --------------------------------------------------------------------------- #

# Not configurable: a sentinel, not a preference. Anything below -100 is a
# rejection rather than a low score, and the digest hides it.
HARD_REJECT = -999


@dataclass
class ScoreResult:
    score: int
    reasons: list[str] = field(default_factory=list)
    rejected: bool = False


def score(
    text: str,
    *,
    emails: list[str] | None = None,
    author_url: str | None = None,
    muted_authors: set[str] | None = None,
) -> ScoreResult:
    """
    Weighted rule scoring, driven entirely by config.json. No LLM needed at
    this volume.

    Three hard rejects short-circuit first, which is why a rejected lead carries
    exactly one reason. Everything after that is a sum, and `reasons` is the
    audit trail: each entry is written at the moment its rule fires, so the list
    always adds up to the score.
    """
    config = load_config()
    text = text or ""
    emails = emails or []
    muted = muted_authors or set()

    if author_url and author_url in muted:
        return ScoreResult(HARD_REJECT, ["hard reject: muted author"], True)

    if is_seeker(text):
        return ScoreResult(HARD_REJECT, ["hard reject: candidate/farm post, not a vacancy"], True)

    foreign = outside_india(text)
    if foreign:
        return ScoreResult(HARD_REJECT, [f"hard reject: outside India ({foreign})"], True)

    years = min_years_required(text)
    if years is not None and years >= config.years_reject_at_or_above:
        return ScoreResult(HARD_REJECT, [f"hard reject: {years}+ years required"], True)

    total = 0
    reasons: list[str] = []

    for signal in config.signals:
        if signal.pattern.search(text):
            total += signal.weight
            reasons.append(f"{signal.weight:+d} {signal.label}")

    if years is not None and years <= config.years_bonus_at_or_below:
        total += config.years_bonus_weight
        reasons.append(f"{config.years_bonus_weight:+d} {years}y experience floor")

    if any(is_company_email(e) for e in emails):
        total += config.company_email_bonus
        reasons.append(f"{config.company_email_bonus:+d} company-domain email")

    return ScoreResult(total, reasons, False)


# --------------------------------------------------------------------------- #
# one call to do the lot
# --------------------------------------------------------------------------- #


def extract(
    text: str,
    *,
    author_url: str | None = None,
    muted_authors: set[str] | None = None,
    extra_links: list[str] | None = None,
    extra_emails: list[str] | None = None,
) -> dict:
    """
    Everything derivable from post text alone.

    `extra_links` are hrefs lifted from the DOM (scroll track) or the alert email
    (Gmail track); they are merged with links found in the text itself and
    unwrapped from LinkedIn's outbound interstitial.

    `extra_emails` are addresses the DOM handed over directly — recruiters who
    hyperlink an address produce a `mailto:` href, which beats any regex.
    """
    text = text or ""
    emails = find_emails(text)
    for raw in extra_emails or []:
        addr = raw.strip().lower().removeprefix("mailto:").split("?")[0]
        if addr and "@" in addr and addr not in emails:
            emails.append(addr)

    links = find_links(text)
    for url in extra_links or []:
        if url.lower().startswith(("mailto:", "tel:")):
            continue  # addresses arrive via extra_emails instead
        url = _tidy_url(unwrap_link(url))
        host, path = _host_path(url)
        if host.endswith("linkedin.com") and _LI_DROP_PATH.match(path):
            continue
        if url not in links:
            links.append(url)

    result = score(text, emails=emails, author_url=author_url, muted_authors=muted_authors)

    return {
        "hiring": is_hiring(text) and not is_seeker(text),
        "seeker": is_seeker(text),
        "snippet": text[: load_config().snippet_length],
        "emails": emails,
        "company_emails": [e for e in emails if is_company_email(e)],
        "personal_emails": [e for e in emails if not is_company_email(e)],
        "links": links,
        "min_years": min_years_required(text),
        "fit_score": result.score,
        "fit_reasons": result.reasons,
        "rejected": result.rejected,
    }
