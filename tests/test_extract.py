"""
Phase 0 -- the highest-value tests in the project.

Everything here runs against pasted post text: no browser, no network, no
LinkedIn. When a real post gets misread, paste it into fixtures/posts.json with
what you expected and fix the regex until this file is green again.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobleads import extract

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "posts.json").read_text("utf-8"))
CASES = [pytest.param(f, id=f["name"]) for f in FIXTURES]


@pytest.mark.parametrize("case", CASES)
def test_hiring_gate(case):
    if "hiring" in case:
        assert extract.is_hiring(case["text"]) is case["hiring"]


@pytest.mark.parametrize("case", CASES)
def test_emails(case):
    if "emails" in case:
        assert extract.find_emails(case["text"]) == case["emails"]


@pytest.mark.parametrize("case", CASES)
def test_email_classification(case):
    fields = extract.extract(case["text"])
    if "company_emails" in case:
        assert fields["company_emails"] == case["company_emails"]
    if "personal_emails" in case:
        assert fields["personal_emails"] == case["personal_emails"]


@pytest.mark.parametrize("case", CASES)
def test_links(case):
    if "links" in case:
        assert extract.find_links(case["text"]) == case["links"]


@pytest.mark.parametrize("case", CASES)
def test_scoring(case):
    fields = extract.extract(case["text"])
    if "rejected" in case:
        assert fields["rejected"] is case["rejected"], fields["fit_reasons"]
    if case.get("rejected"):
        assert fields["fit_score"] == extract.HARD_REJECT
        return
    if "min_score" in case:
        assert fields["fit_score"] >= case["min_score"], fields["fit_reasons"]
    if "max_score" in case:
        assert fields["fit_score"] <= case["max_score"], fields["fit_reasons"]


# --------------------------------------------------------------------------- #
# the specific behaviours worth pinning down beyond the fixtures
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text,expected",
    [
        ("hr [at] acme [dot] com", "hr@acme.com"),
        ("hr(at)acme(dot)com", "hr@acme.com"),
        ("hr {at} acme {dot} com", "hr@acme.com"),
        ("hr at acme dot com", "hr@acme.com"),
        ("hr @ acme . com", "hr@acme.com"),
        ("first.last at acme dot co dot in", "first.last@acme.co.in"),
        ("HR At Acme Dot COM", "hr@acme.com"),
        ("plain.address@acme.com", "plain.address@acme.com"),
    ],
)
def test_obfuscation_forms(text, expected):
    assert extract.find_emails(text) == [expected]


@pytest.mark.parametrize(
    "text",
    [
        "We work at Acme. In case you wondered.",
        "Read about us at www.acme.com/careers",
        "Look at 3.5 lakh CTC",
        "Available at 10.30 am",
        "logo at cdn.acme.com/logo.png",
    ],
)
def test_no_false_positive_emails(text):
    assert extract.find_emails(text) == []


def test_email_dedupe_across_both_regexes():
    text = "Write to hr@acme.com, i.e. hr at acme dot com"
    assert extract.find_emails(text) == ["hr@acme.com"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2-4 years", 2),
        ("2 to 4 years", 2),
        ("5+ years", 5),
        ("3 yrs", 3),
        ("minimum of 6 years", 6),
        ("0-2 years experience", 0),
        ("2 years with React, 6 years overall", 2),
        ("no numbers here", None),
        ("founded 1998, 40 years of history", None),
    ],
)
def test_min_years(text, expected):
    assert extract.min_years_required(text) == expected


# --------------------------------------------------------------------------- #
# job seekers and engagement farms -- the biggest source of false positives in
# a real run. Every string below was captured from a live harvest.
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text",
    [
        "OPEN TO WORK\nPython Developer | 2 years | Gurugram | React, Django",
        "Open to Work | Software Engineer | Python Developer",
        "🚀 Open to New Opportunities | UI/UX Developer | Senior Web Developer",
        "🚀 Open to New Opportunities | India & Singapore",
        "#OpenToWork — React developer, 3 years, immediate joiner",
        "Hi Connections! 👋 I am looking for a new opportunity as a React developer.",
        "I'm actively seeking a role in frontend engineering. My resume is attached.",
        "JOB FOR FRESHERS, STOP SCROLLING! Apply to 500+ openings",
        "Kindly refer me for any React openings in Gurugram.",
        "Available to join immediately. Python, Django, 2 years.",
    ],
)
def test_seeker_posts_are_hard_rejected(text):
    assert extract.is_seeker(text) is True
    fields = extract.extract(text)
    assert fields["rejected"] and fields["fit_score"] == extract.HARD_REJECT
    assert fields["hiring"] is False, "a seeker post is not a vacancy"


@pytest.mark.parametrize(
    "text",
    [
        # recruiters write these; none may be read as a seeker
        "Hiring React devs in Gurgaon, 2 years. See my profile for more roles.",
        "We're hiring a Frontend Engineer. If you're open to new opportunities, DM me.",
        "Are you open to work in a fintech? We have 3 openings for React developers.",
        "Share your resume at hr@acme.com — we're looking for a Django developer.",
        "Any referrals for a Frontend Engineer role? My team has 2 open positions.",
        "Looking for a React developer with 2-4 years, Gurugram. Apply below.",
        "DM me your resume — hiring 2 Frontend Engineers.",
    ],
)
def test_recruiter_posts_are_not_mistaken_for_seekers(text):
    assert extract.is_seeker(text) is False
    assert extract.extract(text)["rejected"] is False


def test_muted_author_is_a_hard_reject():
    result = extract.score(
        "Hiring React developer Gurugram 2 years",
        author_url="https://www.linkedin.com/in/spraymaster",
        muted_authors={"https://www.linkedin.com/in/spraymaster"},
    )
    assert result.rejected and result.score == extract.HARD_REJECT


def test_five_years_beats_every_positive_signal():
    result = extract.score(
        "React TypeScript Django Python PostgreSQL fintech Gurugram remote, 6+ years"
    )
    assert result.rejected


def test_snippet_is_capped_at_the_configured_length():
    from jobleads import config

    fields = extract.extract("hiring " + "x" * 5000)
    assert len(fields["snippet"]) == config.load().snippet_length


def test_extra_links_are_merged_and_linkedin_chrome_dropped():
    fields = extract.extract(
        "Hiring, apply below",
        extra_links=[
            "https://www.linkedin.com/in/recruiter/",
            "https://lnkd.in/abc",
            "https://acme.com/jobs",
        ],
    )
    assert fields["links"] == ["https://lnkd.in/abc", "https://acme.com/jobs"]


# --------------------------------------------------------------------------- #
# LinkedIn's live markup: text chrome and wrapped links
# --------------------------------------------------------------------------- #

# Copied from a live probe of content search, not invented.
LIVE_POST = """Feed post

Sonal Bajpai
 • 3rd+

Assistant Manager @ EXL | HR Analytics

1h • Edited •

Follow

EXL Hiring | Senior Full Stack Developer (React + Django)
Gurugram | 2-4 years | Share your CV at hr@exl.com

1 repost

Like
Comment
Repost
Send"""


def test_clean_post_text_strips_both_ends():
    post = extract.clean_post_text(LIVE_POST)
    assert post.author_name == "Sonal Bajpai"
    assert post.body.startswith("EXL Hiring | Senior Full Stack Developer")
    assert post.body.endswith("Share your CV at hr@exl.com")
    for chrome in ("Feed post", "Follow", "3rd+", "Like", "Comment", "1 repost", "HR Analytics"):
        assert chrome not in post.body, chrome


def test_clean_post_text_company_poster_without_a_degree_badge():
    post = extract.clean_post_text(
        "Feed post\n\nAffluence Travels\n\n41m •\n\nFollow\n\n"
        "**Hiring: MERN Stack Developer**\nGurgaon, on-site\n\nLike\nComment"
    )
    assert post.author_name == "Affluence Travels"
    assert post.body == "**Hiring: MERN Stack Developer**\nGurgaon, on-site"


def test_clean_post_text_without_a_follow_button():
    """Posts from people you already follow render no Follow line."""
    post = extract.clean_post_text(
        "Feed post\n\nOld Colleague\n • 1st\n\nEM at Acme\n\n3d •\n\n"
        "We have 2 openings for React engineers.\n\nLike\nComment"
    )
    assert post.author_name == "Old Colleague"
    assert post.body == "We have 2 openings for React engineers."


def test_clean_post_text_survives_junk():
    assert extract.clean_post_text("").body == ""
    # nothing but chrome means no body at all, rather than the marker itself
    assert extract.clean_post_text("Feed post").body == ""
    assert extract.clean_post_text("just one line of text").body == "just one line of text"


def test_title_comes_out_of_the_cleaned_body():
    """The digest's title column is the body's first line, not 'Feed post'."""
    post = extract.clean_post_text(LIVE_POST)
    assert post.body.split("\n")[0] == "EXL Hiring | Senior Full Stack Developer (React + Django)"


@pytest.mark.parametrize(
    "wrapped,expected",
    [
        (
            "https://www.linkedin.com/safety/go/?url=https%3A%2F%2Flnkd%2Ein%2FdTfkTpBg"
            "&urlhash=5mq1&mt=o6I1wPa",
            "https://lnkd.in/dTfkTpBg",
        ),
        (
            "https://www.linkedin.com/safety/go/?url=https%3A%2F%2Fboards%2Egreenhouse%2Eio"
            "%2Facme%2Fjobs%2F123&urlhash=abcd",
            "https://boards.greenhouse.io/acme/jobs/123",
        ),
        # not wrapped: left exactly as-is
        ("https://acme.com/careers", "https://acme.com/careers"),
        ("https://www.linkedin.com/jobs/view/123/", "https://www.linkedin.com/jobs/view/123/"),
    ],
)
def test_unwrap_link(wrapped, expected):
    assert extract.unwrap_link(wrapped) == expected


def test_extra_links_are_unwrapped_and_hashtags_dropped():
    fields = extract.extract(
        "Hiring React engineers, apply below",
        extra_links=[
            "https://www.linkedin.com/safety/go/?url=https%3A%2F%2Flnkd%2Ein%2FdAbC&urlhash=x",
            "https://www.linkedin.com/search/results/all/?keywords=%23hiring&origin=HASH_TAG_FROM_FEED",
            "https://www.linkedin.com/in/recruiter/",
            "mailto:hr@acme.com",
        ],
    )
    assert fields["links"] == ["https://lnkd.in/dAbC"]


def test_mailto_hrefs_become_emails():
    fields = extract.extract(
        "We're hiring a React engineer in Gurugram, 2 years. Mail us.",
        extra_emails=["HR@affluencetravels.com", "mailto:second@acme.com?subject=CV"],
    )
    assert fields["emails"] == ["hr@affluencetravels.com", "second@acme.com"]
    # the bonus is configurable, so assert the rule fired, not the number
    assert any("company-domain email" in reason for reason in fields["fit_reasons"])


def test_shortlink_detection():
    assert extract.is_shortlink("https://lnkd.in/abc")
    assert not extract.is_shortlink("https://boards.greenhouse.io/acme/jobs/1")


def test_ranking_puts_my_stack_on_top():
    """The whole point of score(): sensible ordering of real fixtures."""
    ranked = sorted(
        FIXTURES,
        key=lambda f: -extract.extract(f["text"])["fit_score"],
    )
    top = [f["name"] for f in ranked[:5]]
    assert "python_django_postgres_stack" in top
    assert "two_emails_one_junk" in top
    # The tail is sized off the fixtures, not a magic number: every hard reject
    # sits at -999, so adding one (a foreign-location case, say) would otherwise
    # push an older reject out of a fixed slice and fail for no real reason.
    rejects = sum(1 for f in FIXTURES if extract.extract(f["text"])["rejected"])
    bottom = [f["name"] for f in ranked[-(rejects + 1):]]
    assert "senior_only_hard_reject" in bottom
    assert "c2h_bench_negative" in bottom


# --------------------------------------------------------------------------- #
# titles. Every string below is a real first line from a live harvest, and each
# one produced a useless title before these fixes.
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "body,expected",
    [
        # a salutation says nothing about the role; take the next real line
        ("Hello All,\n🚀 CyberMeru We're Hiring | AI Engineer | Pune", "🚀 CyberMeru We're Hiring | AI Engineer | Pune"),
        ("Hi #Connections\nHIRING ALERT !!!\nJob Title: AI Backend Developer", "HIRING ALERT !!!"),
        ("Hi everyone! 👋\nWe are hiring a React developer in Gurugram", "We are hiring a React developer in Gurugram"),
        ("Dear Network,\nOpenings for Django developers, 2 years", "Openings for Django developers, 2 years"),
        # short lines are skipped too — they are never the role
        ("🚀\nHiring a Frontend Engineer, React, 2 years", "Hiring a Frontend Engineer, React, 2 years"),
        # a real first line is kept as-is
        ("Hiring a React developer, Gurugram", "Hiring a React developer, Gurugram"),
        # nothing but a greeting: better to return it than nothing
        ("Hello All,", "Hello All,"),
        ("", None),
    ],
)
def test_title_of(body, expected):
    assert extract.title_of(body) == expected


def test_title_is_capped():
    assert len(extract.title_of("x" * 500)) == 120


def test_following_header_is_stripped():
    """
    LinkedIn renders "• Following" instead of "Follow" for authors you already
    follow. The bullet defeated the start-anchored match, so the chrome landed
    in the body and became the title of every such post.
    """
    raw = (
        "Feed post\n\nDeepak Sharma\n\n• Following\n"
        "Senior Software Engineer @ Target | React.js | Next.js\n"
        "with OnlyFrontendJobs • 3d •\n"
        "🇮🇳 Frontend jobs in India — this week's picks\n"
        "Intuit — Staff Software Engineer, Frontend\n\nLike\nComment"
    )
    post = extract.clean_post_text(raw)
    assert post.author_name == "Deepak Sharma"
    assert post.body.startswith("🇮🇳 Frontend jobs in India")
    for chrome in ("Following", "Senior Software Engineer @ Target", "OnlyFrontendJobs • 3d"):
        assert chrome not in post.body, chrome


def test_join_button_is_stripped():
    """Group and newsletter posts start with LinkedIn's own "Join" button."""
    raw = "Join\n🚨 HIRING: SENIOR PYTHON DEVELOPER\n📍 Plano, TX\n\nLike"
    post = extract.clean_post_text(raw)
    assert post.body.startswith("🚨 HIRING: SENIOR PYTHON DEVELOPER")
    assert extract.title_of(post.body) == "🚨 HIRING: SENIOR PYTHON DEVELOPER"


@pytest.mark.parametrize(
    "body,unclean",
    [
        ("• Following\nSenior Engineer @ Target\n3d •\nReal post text here", True),
        ("Feed post\n\nName\n\nReal post", True),
        ("Join\n🚨 HIRING: Python", True),
        (" • 2nd\nHiring React devs", True),
        # a healthy body, however it opens, must never be re-cleaned
        ("Hiring a React developer in Gurugram", False),
        ("3 days notice period only. Hiring React devs, 2 years.", False),
        ("2h of onboarding. We are hiring.", False),
        ("", False),
    ],
)
def test_looks_unclean_is_narrow(body, unclean):
    assert extract.looks_unclean(body) is unclean
