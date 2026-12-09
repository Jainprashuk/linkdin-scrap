"""
The harvest loop itself, against a fake browser.

This is the one code path that a normal run exercises daily and no test could
reach: the CDP attach, the login check, the per-scroll read-and-merge, the stall
break, and the run file. The fake only has to answer the handful of Playwright
calls `harvest()` actually makes.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from jobleads import runs, scroll_harvest as sh
from jobleads.store import Store


def post(n: int, *, years: str = "2 years") -> dict:
    return {
        "urn": None,
        "text": (
            f"Feed post\n\nRecruiter {n}\n\n2h •\n\nFollow\n\n"
            f"Hiring a React developer number {n} in Gurugram, {years}. "
            f"Share your CV at hr{n}@acme.com\n\nLike\nComment"
        ),
        "authorUrl": f"https://www.linkedin.com/in/rec{n}",
        "links": [],
        "mailtos": [],
    }


class FakePage:
    """Answers goto / evaluate / inner_text / mouse, and records the calls."""

    def __init__(self, batches: list[list[dict]]):
        self.batches = batches
        self.url = "https://www.linkedin.com/search/results/content/?keywords=x"
        self.scrolls = 0
        self.reads = 0
        self.closed = False
        self.scroll_top = 0

    def goto(self, url, **kw):
        self.url = url

    def inner_text(self, selector):
        return "Posts · Latest · Past week"

    def evaluate(self, js, *args):
        if js is sh.SCROLL_JS:
            before = self.scroll_top
            # stop moving once the batches run out, to exercise the stall break
            if self.scrolls < len(self.batches) - 1:
                self.scroll_top += args[0]
            self.scrolls += 1
            return {"before": before, "after": self.scroll_top, "height": 9000}
        if js is sh.HARVEST_JS:
            batch = self.batches[min(self.reads, len(self.batches) - 1)]
            self.reads += 1
            return batch
        raise AssertionError(f"unexpected evaluate: {js[:40]}")

    def close(self):
        self.closed = True


class FakeContext:
    def __init__(self, page, cookies=("li_at",)):
        self._page = page
        self._cookies = cookies

    def cookies(self, url):
        return [{"name": name} for name in self._cookies]

    def new_page(self):
        return self._page


class FakeBrowser:
    version = "152.0.0.0"

    def __init__(self, context):
        self.contexts = [context] if context else []


@pytest.fixture()
def fake_playwright(monkeypatch):
    """Install a fake sync_playwright; returns a setter for the page/context."""
    state: dict = {}

    class Chromium:
        def connect_over_cdp(self, url):
            if state.get("attach_error"):
                raise RuntimeError("connect ECONNREFUSED ::1:9222")
            return FakeBrowser(state.get("context"))

    class Playwright:
        chromium = Chromium()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    import playwright.sync_api

    monkeypatch.setattr(playwright.sync_api, "sync_playwright", lambda: Playwright())
    monkeypatch.setattr(sh, "DELAY_RANGE", (0.0, 0.0))
    return state


def test_one_run_end_to_end(tmp_path, fake_playwright):
    """Three screens of posts, merged, stored, and written to a run file."""
    page = FakePage([[post(1)], [post(1), post(2)], [post(3)]])
    fake_playwright["context"] = FakeContext(page)
    store = Store(tmp_path / "leads.json")

    stats = sh.harvest(
        store, ["hiring react gurgaon"], runs_dir=tmp_path / "runs"
    )

    assert stats["searches"] == 1
    assert stats["rendered"] == 3, "post 1 seen twice counts once"
    assert stats["hiring"] == 3
    assert stats["new"] == 3
    assert page.closed, "the page must be closed even on the happy path"

    # reads happen per scroll, not once at the end -- the column is virtualised
    assert page.reads > 1

    stored = store.leads()
    assert len(stored) == 3
    assert sorted(e for lead in stored for e in lead["emails"]) == [
        "hr1@acme.com",
        "hr2@acme.com",
        "hr3@acme.com",
    ]

    run_file = tmp_path / "runs"
    written = list(run_file.glob("*_scroll.json"))
    assert len(written) == 1 and stats["run_file"] == str(written[0])

    data = json.loads(written[0].read_text("utf-8"))
    assert data["run"]["source"] == "scroll"
    assert data["run"]["queries"] == ["hiring react gurgaon"]
    assert data["run"]["caps"]["searches"] == sh.MAX_SEARCHES
    assert data["run"]["caps"]["scrolls_per_search"] == sh.MAX_SCROLLS_PER_SEARCH
    assert data["run"]["stats"]["new"] == 3
    assert len(data["leads"]) == 3
    assert all(lead["is_new"] is True for lead in data["leads"])


def test_a_second_run_records_re_sightings_as_not_new(tmp_path, fake_playwright):
    page = FakePage([[post(1), post(2)]])
    fake_playwright["context"] = FakeContext(page)
    store = Store(tmp_path / "leads.json")

    sh.harvest(store, ["q"], runs_dir=tmp_path / "runs")
    page2 = FakePage([[post(1), post(2)]])
    fake_playwright["context"] = FakeContext(page2)
    stats = sh.harvest(store, ["q"], runs_dir=tmp_path / "runs")

    assert stats["rendered"] == 2 and stats["new"] == 0
    assert len(list((tmp_path / "runs").glob("*.json"))) == 2, "one file per run"

    # read the path this run reported, rather than trusting filename order
    latest = json.loads(pathlib.Path(stats["run_file"]).read_text("utf-8"))
    assert [lead["is_new"] for lead in latest["leads"]] == [False, False]


def test_the_scroll_stalls_out_instead_of_burning_the_cap(tmp_path, fake_playwright):
    """When the container stops moving twice, the search ends early."""
    page = FakePage([[post(1)]])
    fake_playwright["context"] = FakeContext(page)

    sh.harvest(Store(tmp_path / "leads.json"), ["q"], runs_dir=tmp_path / "runs")
    assert page.scrolls < sh.MAX_SCROLLS_PER_SEARCH


def test_dry_run_writes_nothing(tmp_path, fake_playwright):
    page = FakePage([[post(1), post(2)]])
    fake_playwright["context"] = FakeContext(page)
    store = Store(tmp_path / "leads.json")

    stats = sh.harvest(store, ["q"], dry_run=True, runs_dir=tmp_path / "runs")

    assert stats["hiring"] == 2 and stats["new"] == 0
    assert "run_file" not in stats
    assert not store.data["leads"]
    assert not store.path.exists()
    assert not (tmp_path / "runs").exists()


def test_logged_out_stops_before_any_navigation(tmp_path, fake_playwright):
    page = FakePage([[post(1)]])
    fake_playwright["context"] = FakeContext(page, cookies=("bcookie",))

    with pytest.raises(SystemExit, match="No LinkedIn session"):
        sh.harvest(Store(tmp_path / "leads.json"), ["q"], runs_dir=tmp_path / "runs")

    assert page.scrolls == 0 and page.reads == 0


def test_a_checkpoint_aborts_the_run(tmp_path, fake_playwright):
    page = FakePage([[post(1)]])

    def checkpoint_goto(url, **kw):
        page.url = "https://www.linkedin.com/checkpoint/challenge/"

    page.goto = checkpoint_goto
    fake_playwright["context"] = FakeContext(page)
    store = Store(tmp_path / "leads.json")

    with pytest.raises(sh.Checkpoint, match="Stop here"):
        sh.harvest(store, ["q"], runs_dir=tmp_path / "runs")

    assert page.closed, "the page is closed even when we bail"
    assert not (tmp_path / "runs").exists(), "an aborted run writes no run file"


def test_attach_failure_names_the_profile_problem(tmp_path, fake_playwright):
    fake_playwright["attach_error"] = True
    with pytest.raises(SystemExit, match="chrome-profile"):
        sh.harvest(Store(tmp_path / "leads.json"), ["q"])


def test_no_browser_context_is_its_own_message(tmp_path, fake_playwright):
    fake_playwright["context"] = None
    with pytest.raises(SystemExit, match="no browser context"):
        sh.harvest(Store(tmp_path / "leads.json"), ["q"])


def test_the_query_cap_is_enforced_on_real_input(tmp_path, fake_playwright):
    page = FakePage([[post(1)]])
    fake_playwright["context"] = FakeContext(page)
    notices: list[str] = []

    stats = sh.harvest(
        Store(tmp_path / "leads.json"),
        [f"query {i}" for i in range(10)],
        runs_dir=tmp_path / "runs",
        on_event=notices.append,
    )

    assert stats["searches"] == sh.MAX_SEARCHES
    assert any("running the first" in str(n) for n in notices)
    written = list((tmp_path / "runs").glob("*.json"))
    assert len(json.loads(written[0].read_text("utf-8"))["run"]["queries"]) == sh.MAX_SEARCHES


# ── proxy retry ──────────────────────────────────────────────────────────────

class FlakyPage:
    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0

    def goto(self, url, **kw):
        self.calls += 1
        if self.errors:
            raise RuntimeError(self.errors.pop(0))


def test_goto_retries_proxy_refusals(monkeypatch):
    monkeypatch.setattr(sh.time, "sleep", lambda s: None)
    events = []
    page = FlakyPage(["Page.goto: net::ERR_SOCKS_CONNECTION_FAILED at x", "Page.goto: net::ERR_SOCKS_CONNECTION_FAILED at x"])
    sh._goto(page, "https://www.linkedin.com/x", events.append)
    assert page.calls == 3
    assert len(events) == 2 and "LinkedIn not contacted" in events[0]


def test_goto_gives_up_after_two_retries(monkeypatch):
    monkeypatch.setattr(sh.time, "sleep", lambda s: None)
    page = FlakyPage(["net::ERR_SOCKS_CONNECTION_FAILED"] * 3)
    with pytest.raises(RuntimeError, match="ERR_SOCKS"):
        sh._goto(page, "https://www.linkedin.com/x")
    assert page.calls == 3


def test_goto_never_retries_a_timeout(monkeypatch):
    monkeypatch.setattr(sh.time, "sleep", lambda s: None)
    page = FlakyPage(["Page.goto: Timeout 45000ms exceeded."])
    with pytest.raises(RuntimeError, match="Timeout"):
        sh._goto(page, "https://www.linkedin.com/x")
    assert page.calls == 1


# ── tab per search / renderer crash ──────────────────────────────────────────

class PagePerSearch(FakeContext):
    """Hands out a new page for every new_page(), like a real context."""

    def __init__(self, make):
        super().__init__(None)
        self.make = make
        self.pages: list = []

    def new_page(self):
        page = self.make(len(self.pages))
        self.pages.append(page)
        return page


def test_each_search_gets_its_own_tab_and_closes_it(tmp_path, fake_playwright):
    ctx = PagePerSearch(lambda i: FakePage([[post(i)]]))
    fake_playwright["context"] = ctx

    stats = sh.harvest(Store(tmp_path / "leads.json"), ["a", "b", "c"], runs_dir=tmp_path / "runs")

    assert len(ctx.pages) == 3, "one tab per search, so no renderer piles up pages"
    assert all(page.closed for page in ctx.pages)
    assert stats["searches"] == 3 and stats["failed"] == []


def test_a_crashed_tab_skips_that_search_and_keeps_the_rest(tmp_path, fake_playwright):
    def make(i):
        page = FakePage([[post(i)]])
        if i == 1:
            def crash(js, *args):
                raise RuntimeError("Page.evaluate: Target crashed ")
            page.evaluate = crash
        return page

    ctx = PagePerSearch(make)
    fake_playwright["context"] = ctx
    store = Store(tmp_path / "leads.json")
    events: list[str] = []

    stats = sh.harvest(store, ["a", "b", "c"], runs_dir=tmp_path / "runs", on_event=events.append)

    assert stats["failed"] == ["b"], "the crashed search is not retried"
    assert stats["searches"] == 2 and stats["new"] == 2
    assert len(store.leads()) == 2, "searches read before and after the crash are kept"
    assert all(page.closed for page in ctx.pages)
    assert any("tab crashed" in e for e in events)
    data = json.loads(pathlib.Path(stats["run_file"]).read_text("utf-8"))
    assert data["run"]["stats"]["failed"] == ["b"]


def test_other_errors_still_abort_the_run(tmp_path, fake_playwright):
    page = FakePage([[post(1)]])

    def boom(js, *args):
        raise RuntimeError("Page.evaluate: Execution context was destroyed")

    page.evaluate = boom
    fake_playwright["context"] = FakeContext(page)
    with pytest.raises(RuntimeError, match="context was destroyed"):
        sh.harvest(Store(tmp_path / "leads.json"), ["q"], runs_dir=tmp_path / "runs")
    assert page.closed


# ── a run that dies part-way still delivers what it read ─────────────────────

def test_a_run_that_dies_midway_saves_and_briefs_the_searches_before_it(tmp_path, fake_playwright):
    def make(i):
        page = FakePage([[post(i)]])
        if i == 2:
            def timeout(url, **kw):
                raise RuntimeError("Page.goto: Timeout 45000ms exceeded.")
            page.goto = timeout
        return page

    ctx = PagePerSearch(make)
    fake_playwright["context"] = ctx
    store = Store(tmp_path / "leads.json")
    brief_path = tmp_path / "brief.json"

    with pytest.raises(RuntimeError, match="Timeout"):
        sh.harvest(store, ["a", "b", "c", "d"], runs_dir=tmp_path / "runs", brief_path=brief_path)

    assert len(ctx.pages) == 3, "nothing after the failure is searched"
    assert Store(tmp_path / "leads.json").leads(), "the store is saved to disk"
    data = json.loads(brief_path.read_text("utf-8"))
    assert len(data["last_run_leads"]) == 2, "searches a and b reach the portal"
    assert data["last_run"]["partial"] is True
    assert data["last_run"]["searches_done"] == 2
    assert "Timeout" in data["last_run"]["error"]
    assert list((tmp_path / "runs").glob("*_scroll.json"))


def test_a_full_run_brief_is_not_marked_partial(tmp_path, fake_playwright):
    fake_playwright["context"] = PagePerSearch(lambda i: FakePage([[post(i)]]))
    brief_path = tmp_path / "brief.json"
    sh.harvest(Store(tmp_path / "leads.json"), ["a", "b"], runs_dir=tmp_path / "runs", brief_path=brief_path)
    data = json.loads(brief_path.read_text("utf-8"))
    assert "partial" not in data["last_run"] and data["last_run"]["searches_done"] == 2
