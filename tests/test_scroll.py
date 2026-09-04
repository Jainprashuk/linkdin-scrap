"""
The scroll harvester's pure parts, plus the guardrails themselves.

The browser half can't be unit-tested without LinkedIn, so what is tested here
is (a) raw DOM object -> lead, (b) the synthetic dedupe key, and (c) that the
hard caps and the read-only rule are still in place. Those last ones exist to
fail loudly if future-me starts tuning around a block.
"""

from __future__ import annotations

from jobleads import scroll_harvest as sh

# The text shape and the wrapped link are copied from a live probe of
# LinkedIn's SDUI content search: no activity urn, chrome at both ends,
# hyperlinked address delivered as a mailto: href.
RAW = {
    "urn": None,
    "text": (
        "Feed post\n\nSome Recruiter\n • 2nd\n\nTalent Acquisition @ LendingCo\n\n"
        "2h • \n\nFollow\n\n"
        "Hiring a Frontend Engineer (React, TypeScript) for our lending product "
        "in Gurugram. 2-3 years.\nShare your CV.\n\n"
        "1 repost\n\nLike\nComment\nRepost\nSend"
    ),
    "authorUrl": "https://www.linkedin.com/in/somerecruiter",
    "links": [
        "https://www.linkedin.com/in/somerecruiter",
        "https://www.linkedin.com/safety/go/?url=https%3A%2F%2Flendingco%2Ein%2Fcareers&urlhash=ab",
        "https://www.linkedin.com/search/results/all/?keywords=%23hiring&origin=HASH_TAG_FROM_FEED",
    ],
    "mailtos": ["Careers@LendingCo.in"],
}


def test_raw_to_lead():
    lead = sh.raw_to_lead(RAW, muted=set(), query="hiring react developer gurgaon")
    assert lead["source"] == "scroll"
    assert lead["author_name"] == "Some Recruiter"
    assert lead["title"] == (
        "Hiring a Frontend Engineer (React, TypeScript) for our lending product "
        "in Gurugram. 2-3 years."
    )
    assert lead["emails"] == ["careers@lendingco.in"], "mailto href, lowercased"
    assert lead["links"] == ["https://lendingco.in/careers"], "unwrapped; chrome dropped"
    assert lead["hiring"] is True
    assert lead["status"] == "new"
    assert lead["fit_score"] >= 13
    for chrome in ("Feed post", "Follow", "1 repost", "Talent Acquisition"):
        assert chrome not in lead["snippet"]


def test_body_is_stored_whole_so_rescoring_is_faithful():
    """
    `jl rescore` scores `body`. If only the 600-char snippet were stored, a JD
    whose "2-4 years" sits past the cut-off but whose "8 years overall" does not
    would flip to a hard reject the first time the weights were tuned.
    """
    from jobleads import config

    # must exceed the configured snippet cut, whatever it is set to
    filler = "We are hiring a React engineer in Gurugram. "
    repeats = config.load().snippet_length // len(filler) + 3
    long_post = (
        "Feed post\n\nRec\n\n2h •\n\nFollow\n\n"
        + filler * repeats
        + "\n2-4 years.\n\nLike\nComment"
    )
    lead = sh.raw_to_lead(dict(RAW, text=long_post), muted=set(), query="q")
    assert len(lead["body"]) > len(lead["snippet"])
    assert lead["body"].endswith("2-4 years.")

    from jobleads import extract

    assert extract.score(lead["body"], emails=lead["emails"]).score == lead["fit_score"]


def test_post_url_falls_back_to_the_authors_activity():
    """No activity id in the DOM means no permalink to link to."""
    lead = sh.raw_to_lead(RAW, muted=set(), query="q")
    assert lead["post_url"] == (
        "https://www.linkedin.com/in/somerecruiter/recent-activity/all/"
    )


def test_legacy_urn_still_wins_when_present():
    raw = dict(RAW, urn="urn:li:activity:7012345678901234567")
    lead = sh.raw_to_lead(raw, muted=set(), query="q")
    assert lead["ext_id"] == "urn:li:activity:7012345678901234567"
    assert lead["post_url"] == (
        "https://www.linkedin.com/feed/update/urn:li:activity:7012345678901234567/"
    )


def test_muted_author_lands_in_junk():
    lead = sh.raw_to_lead(RAW, muted={RAW["authorUrl"]}, query="q")
    assert lead["rejected"] and lead["status"] == "junk"


# --------------------------------------------------------------------------- #
# the synthetic dedupe key
# --------------------------------------------------------------------------- #


def test_same_post_twice_is_one_ext_id():
    first = sh.raw_to_lead(RAW, muted=set(), query="q")["ext_id"]
    second = sh.raw_to_lead(dict(RAW), muted=set(), query="other query")["ext_id"]
    assert first == second


def test_whitespace_and_case_do_not_change_the_key():
    a = sh.synth_ext_id("https://x/in/a", "Hiring   a React\n\nengineer")
    b = sh.synth_ext_id("https://x/in/a", "hiring a react engineer")
    assert a == b


def test_different_authors_posting_identical_text_are_different_leads():
    """Consultancies copy-paste each other's JDs verbatim."""
    body = "Hiring React developers, 2 years, Gurugram. DM me."
    assert sh.synth_ext_id("https://x/in/a", body) != sh.synth_ext_id("https://x/in/b", body)


def test_an_edit_past_the_hashed_prefix_is_still_the_same_lead():
    """
    Only the first 300 characters are hashed, so a long post that gets hashtags
    or an "UPDATE: still open!" appended stays one lead rather than two.

    Note the limit of this: a post *shorter* than 300 characters is hashed
    whole, so editing it does produce a second lead. That's the accepted cost of
    LinkedIn exposing no post id at all — a duplicate is a wasted glance in the
    review queue, where a collision would be a lead you never see.
    """
    body = "Hiring a React engineer in Gurugram, 2-3 years, apply below. " * 6
    assert len(" ".join(body.split())) > 300
    assert sh.synth_ext_id("https://x/in/a", body) == sh.synth_ext_id(
        "https://x/in/a", body + "\n\n#hiring #reactjs UPDATE: still open!"
    )


def test_a_different_post_gets_a_different_key():
    assert sh.synth_ext_id("https://x/in/a", "Hiring a React engineer") != sh.synth_ext_id(
        "https://x/in/a", "Hiring a Django engineer"
    )


def test_ext_id_shape():
    assert sh.synth_ext_id("https://x/in/a", "text").startswith("post:")


# --------------------------------------------------------------------------- #
# guardrails
# --------------------------------------------------------------------------- #


def test_caps_are_what_the_readme_promises():
    assert sh.MAX_SEARCHES == 4
    assert sh.MAX_SCROLLS_PER_SEARCH == 8
    assert sh.DELAY_RANGE == (0.9, 2.6)


def test_cdp_url_is_ipv4():
    """localhost resolves to ::1 on macOS; Chrome binds the debug port to IPv4."""
    assert sh.CDP_URL == "http://127.0.0.1:9222"


def test_logged_in_check():
    class Ctx:
        def __init__(self, names):
            self.names = names

        def cookies(self, url):
            return [{"name": n} for n in self.names]

    assert sh._logged_in(Ctx(["li_at", "bcookie"])) is True
    assert sh._logged_in(Ctx(["bcookie", "lidc"])) is False


def test_unreadable_cookie_jar_does_not_block_a_run():
    class Broken:
        def cookies(self, url):
            raise RuntimeError("no")

    assert sh._logged_in(Broken()) is True


def test_harvest_js_stays_read_only():
    js = sh.HARVEST_JS
    assert "lazy-column" in js, "must find the current SDUI result column"
    assert "data-urn" in js, "must keep the legacy fallback"
    assert ".artdeco" not in js and "className" not in js
    assert "getElementsByClassName" not in js
    for banned in (".click(", "scrollIntoView", "fetch(", "XMLHttpRequest", ".remove("):
        assert banned not in js, f"harvest.js must stay read-only, found {banned}"


def test_scroll_js_targets_a_container_not_the_window():
    """
    The document doesn't scroll on LinkedIn's SDUI pages — verified live:
    window.scrollY stays 0 while <main id="workspace"> does the scrolling.
    """
    js = sh.SCROLL_JS
    assert "scrollTop" in js
    assert "window.scrollTo" not in js
    assert "#workspace" not in js, "find the scroller, don't hard-code LinkedIn's id"
    for banned in (".click(", "fetch(", "XMLHttpRequest"):
        assert banned not in js, f"scroll must stay read-only, found {banned}"


def test_harvest_js_is_a_bare_expression():
    """page.evaluate() wraps this in parens, so a trailing semicolon breaks it."""
    assert not sh.HARVEST_JS.endswith(";")
    assert sh.HARVEST_JS.rstrip().endswith("}")
