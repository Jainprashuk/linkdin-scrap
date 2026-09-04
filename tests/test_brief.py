"""
data/new-leads.json -- the slim "what changed?" file.

Its whole job is to answer a question the store cannot: which of these did the
last run actually find? So the tests care most about that split, and about the
field list staying exactly nine wide.
"""

from __future__ import annotations

import json

import pytest

from jobleads import brief
from jobleads.store import Store


def lead(ext_id, **kw):
    base = {
        "ext_id": ext_id,
        "source": "scroll",
        "author_name": "Some Recruiter",
        "author_url": "https://www.linkedin.com/in/rec",
        "company": None,
        "emails": ["hr@acme.com"],
        "links": ["https://acme.com/jobs"],
        "fit_score": 10,
        "hiring": True,
        "post_url": "https://www.linkedin.com/in/rec/recent-activity/all/",
        "query": "hiring react developer gurgaon",
        # fields that must NOT survive into the slim file
        "body": "a very long post body " * 50,
        "snippet": "a very long post body",
        "title": "Hiring a React developer",
        "status": "new",
        "captured_at": 1788000000,
        "fit_reasons": ["+3 React"],
    }
    base.update(kw)
    return base


@pytest.fixture()
def store(tmp_path):
    st = Store(tmp_path / "leads.json")
    st.upsert(lead("post:a", fit_score=18))
    st.upsert(lead("post:b", fit_score=9, captured_at=1788100000))
    st.upsert(lead("post:c", fit_score=-999, rejected=True, status="junk"))
    return st


def test_only_the_nine_fields(store, tmp_path):
    path = brief.rebuild(store, path=tmp_path / "new-leads.json")
    data = json.loads(path.read_text("utf-8"))

    for row in data["all_leads"]:
        assert list(row) == list(brief.FIELDS)

    assert brief.FIELDS == (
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


def test_the_bulky_fields_are_left_behind(store, tmp_path):
    path = brief.rebuild(store, path=tmp_path / "new-leads.json")
    raw = path.read_text("utf-8")
    for field in ("body", "snippet", "title", "fit_reasons", "status", "captured_at"):
        assert f'"{field}"' not in raw, field


def test_last_run_leads_holds_only_what_was_new(store, tmp_path):
    path = brief.rebuild(
        store,
        new_ext_ids=["post:b"],
        run={"source": "scroll", "new": 1},
        path=tmp_path / "new-leads.json",
    )
    data = json.loads(path.read_text("utf-8"))

    assert len(data["all_leads"]) == 3
    assert len(data["last_run_leads"]) == 1
    assert data["last_run_leads"][0]["fit_score"] == 9
    assert data["last_run"] == {"source": "scroll", "new": 1}


def test_a_run_that_found_nothing_leaves_an_empty_list(store, tmp_path):
    path = brief.rebuild(store, new_ext_ids=[], path=tmp_path / "new-leads.json")
    data = json.loads(path.read_text("utf-8"))
    assert data["last_run_leads"] == []
    assert len(data["all_leads"]) == 3, "all_leads is unaffected"


def test_sorted_best_fit_first_so_rejects_sink(store, tmp_path):
    path = brief.rebuild(store, path=tmp_path / "new-leads.json")
    scores = [row["fit_score"] for row in json.loads(path.read_text("utf-8"))["all_leads"]]
    assert scores == [18, 9, -999]


def test_rebuild_is_a_full_replacement_not_an_append(store, tmp_path):
    target = tmp_path / "new-leads.json"
    brief.rebuild(store, new_ext_ids=["post:a"], path=target)
    brief.rebuild(store, new_ext_ids=["post:b"], path=target)

    data = json.loads(target.read_text("utf-8"))
    assert len(data["all_leads"]) == 3, "not doubled"
    assert [r["fit_score"] for r in data["last_run_leads"]] == [9], "previous run's not kept"
    assert not list(tmp_path.glob("*.tmp"))


def test_harvest_writes_the_brief(tmp_path, monkeypatch):
    """End to end through the real harvest loop, against a fake browser."""
    from tests.test_harvest_loop import FakeContext, FakePage, post

    from jobleads import scroll_harvest as sh

    class Chromium:
        def connect_over_cdp(self, url):
            class Browser:
                contexts = [FakeContext(page)]

            return Browser()

    class Playwright:
        chromium = Chromium()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    import playwright.sync_api

    page = FakePage([[post(1), post(2)]])
    monkeypatch.setattr(playwright.sync_api, "sync_playwright", lambda: Playwright())
    monkeypatch.setattr(sh, "DELAY_RANGE", (0.0, 0.0))

    st = Store(tmp_path / "leads.json")
    target = tmp_path / "new-leads.json"
    stats = sh.harvest(st, ["q"], runs_dir=tmp_path / "runs", brief_path=target)

    assert stats["brief_file"] == str(target)
    data = json.loads(target.read_text("utf-8"))
    assert len(data["last_run_leads"]) == 2
    assert data["last_run"]["source"] == "scroll"
    assert data["last_run"]["new"] == 2
    assert data["last_run"]["searches"] == ["q"]
    assert data["last_run"]["run_file"] == stats["run_file"]

    # a second run over the same posts: all_leads holds, last_run_leads empties
    page = FakePage([[post(1), post(2)]])
    sh.harvest(st, ["q"], runs_dir=tmp_path / "runs", brief_path=target)

    data = json.loads(target.read_text("utf-8"))
    assert len(data["all_leads"]) == 2
    assert data["last_run_leads"] == [], "nothing new, so nothing to look at"


def test_a_forgotten_path_cannot_reach_the_real_data(tmp_path, sandbox_default_paths):
    """
    The guard in conftest, asserted rather than assumed: a rebuild with no
    `path` writes into the sandbox, never into the repo's data/.
    """
    st = Store(tmp_path / "leads.json")
    st.upsert(lead("post:a"))

    path = brief.rebuild(st)
    assert path.parent == sandbox_default_paths
    assert "Desktop" not in str(path) or "sandbox" in str(path)


def test_query_records_which_search_found_the_lead(store, tmp_path):
    """
    `query` is what tells you which of your searches is earning its slot --
    only four of the configured list run per harvest.
    """
    store.upsert(lead("post:gmail", source="gmail", query=None, fit_score=7))
    path = brief.rebuild(store, path=tmp_path / "new-leads.json")
    rows = {r["author_url"] + str(r["fit_score"]): r for r in json.loads(path.read_text())["all_leads"]}

    scroll = [r for r in rows.values() if r["source"] == "scroll"][0]
    assert scroll["query"] == "hiring react developer gurgaon"

    # a Gmail lead comes from an alert, not a search
    gmail = [r for r in rows.values() if r["source"] == "gmail"][0]
    assert gmail["query"] is None
