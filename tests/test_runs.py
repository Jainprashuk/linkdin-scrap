"""
Per-run output files. `data/leads.json` is current state; a run file is an
immutable record of one run, so the two must not be confused.
"""

from __future__ import annotations

import base64
import json
import re

from jobleads import runs

LEADS = [
    {"ext_id": "post:aaa", "title": "React dev", "fit_score": 12, "is_new": True},
    {"ext_id": "post:bbb", "title": "Django dev", "fit_score": 9, "is_new": False},
]
STATS = {"searches": 4, "rendered": 68, "hiring": 53, "new": 39}


def test_writes_a_sortable_timestamped_file(tmp_path):
    path = runs.write("scroll", STATS, LEADS, directory=tmp_path, at=1788446525)
    assert path.parent == tmp_path
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{6}_scroll\.json", path.name), path.name
    assert path.exists()


def test_payload_separates_the_run_from_the_leads(tmp_path):
    path = runs.write(
        "scroll", STATS, LEADS, directory=tmp_path, extra={"queries": ["a", "b"]}
    )
    data = json.loads(path.read_text("utf-8"))

    assert data["run"]["source"] == "scroll"
    assert data["run"]["stats"] == STATS
    assert data["run"]["queries"] == ["a", "b"]
    assert data["run"]["at"] and data["run"]["at_local"]
    assert data["leads"] == LEADS


def test_leads_record_whether_they_were_new(tmp_path):
    path = runs.write("scroll", STATS, LEADS, directory=tmp_path)
    leads = json.loads(path.read_text("utf-8"))["leads"]
    assert [lead["is_new"] for lead in leads] == [True, False]


def test_two_runs_in_the_same_second_do_not_overwrite(tmp_path):
    first = runs.write("scroll", STATS, LEADS, directory=tmp_path, at=1788446525)
    second = runs.write("scroll", STATS, LEADS, directory=tmp_path, at=1788446525)
    assert first != second
    assert first.exists() and second.exists()
    assert second.name.endswith("-2.json")


def test_directory_is_created(tmp_path):
    nested = tmp_path / "deep" / "runs"
    path = runs.write("gmail", {"new": 1}, [], directory=nested)
    assert path.exists()


def test_no_tmp_file_is_left_behind(tmp_path):
    runs.write("scroll", STATS, LEADS, directory=tmp_path)
    assert not list(tmp_path.glob("*.tmp"))


def test_recent_lists_newest_first(tmp_path):
    runs.write("scroll", STATS, LEADS, directory=tmp_path, at=1788000000)
    runs.write("gmail", {"new": 2}, [], directory=tmp_path, at=1788500000)

    rows = runs.recent(directory=tmp_path)
    assert [row["run"]["source"] for row in rows] == ["gmail", "scroll"]
    assert rows[0]["leads"] == 0
    assert rows[1]["leads"] == 2


def test_recent_on_a_missing_directory(tmp_path):
    assert runs.recent(directory=tmp_path / "nope") == []


def test_recent_survives_a_corrupt_file(tmp_path):
    runs.write("scroll", STATS, LEADS, directory=tmp_path, at=1788000000)
    (tmp_path / "2026-01-01_000000_scroll.json").write_text("{broken", "utf-8")

    rows = runs.recent(directory=tmp_path)
    assert len(rows) == 2
    assert any("error" in row for row in rows)


def test_poll_writes_a_run_file(tmp_path, monkeypatch):
    """
    The real wiring, end to end, with a stub Gmail API. Deliberately not a
    monkeypatched `poll` -- that would just test runs.write() a second time.
    """
    from jobleads import gmail_poller
    from jobleads.store import Store

    html = """
      <table><tr><td>
        <a href="https://www.linkedin.com/comm/jobs/view/4012345678/?t=x">Frontend Engineer (React)</a>
        <p>Acme Lending</p>
        <p>Gurugram, Haryana, India (Hybrid)</p>
      </td></tr></table>
    """

    class Execute:
        def __init__(self, payload):
            self._payload = payload

        def execute(self):
            return self._payload

    class Messages:
        def list(self, **kw):
            return Execute({"messages": [{"id": "m1"}]})

        def get(self, **kw):
            return Execute(
                {
                    "payload": {
                        "mimeType": "text/html",
                        "body": {"data": base64.urlsafe_b64encode(html.encode()).decode()},
                    }
                }
            )

    class Users:
        def messages(self):
            return Messages()

    class Api:
        def users(self):
            return Users()

    monkeypatch.setattr(gmail_poller, "service", lambda: Api())

    store = Store(tmp_path / "leads.json")
    stats = gmail_poller.poll(store, label="linkedin-jobs", runs_dir=tmp_path / "runs")

    assert stats["listings"] == 1 and stats["new"] == 1
    written = list((tmp_path / "runs").glob("*_gmail.json"))
    assert len(written) == 1
    assert stats["run_file"] == str(written[0])

    data = json.loads(written[0].read_text("utf-8"))
    assert data["run"]["source"] == "gmail"
    assert data["run"]["label"] == "linkedin-jobs"
    assert data["run"]["stats"]["new"] == 1
    assert "run_file" not in data["run"]["stats"], "the stats must not embed their own path"
    assert data["leads"][0]["ext_id"] == "gmail:4012345678"
    assert data["leads"][0]["is_new"] is True

    # a second poll re-parses nothing: the message id is remembered
    stats2 = gmail_poller.poll(store, label="linkedin-jobs", runs_dir=tmp_path / "runs")
    assert stats2["parsed"] == 0 and stats2["new"] == 0
    assert len(list((tmp_path / "runs").glob("*_gmail*.json"))) == 2, "still one file per run"


def test_recent_orders_by_time_not_filename(tmp_path):
    """
    Two runs in the same second get names whose lexical order is reversed
    ("…_scroll-2.json" sorts before "…_scroll.json"), so recent() must not
    trust the filename.
    """
    first = runs.write("scroll", {"new": 1}, [], directory=tmp_path, at=1788446525)
    second = runs.write("scroll", {"new": 2}, [], directory=tmp_path, at=1788446525)
    assert sorted([first.name, second.name])[0] == second.name, "premise: names lie"

    rows = runs.recent(directory=tmp_path)
    assert [row["run"]["stats"]["new"] for row in rows] == [2, 1]


def test_recent_uses_the_runs_own_timestamp_not_the_files(tmp_path):
    """
    A backfilled run file is written today but describes an older run, so
    ordering by mtime would put it at the top. The `at` inside wins.
    """
    import os
    import time

    old_run = runs.write("scroll", {"new": 44}, [], directory=tmp_path, at=1788363800)
    new_run = runs.write("scroll", {"new": 6}, [], directory=tmp_path, at=1788447400)
    # the backfilled file is the more recently *written* one
    os.utime(old_run, (time.time(), time.time()))
    assert old_run.stat().st_mtime > new_run.stat().st_mtime, "premise: mtime lies"

    rows = runs.recent(directory=tmp_path)
    assert [row["run"]["stats"]["new"] for row in rows] == [6, 44]
