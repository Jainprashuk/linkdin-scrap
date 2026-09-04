"""The JSON store: dedupe by ext_id, and never clobber a review decision."""

from __future__ import annotations

import json

import pytest

from jobleads.store import Store


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path / "leads.json")


def lead(ext_id="urn:li:activity:1", **kw):
    base = {
        "ext_id": ext_id,
        "source": "scroll",
        "title": "Frontend Engineer",
        "snippet": "hiring react",
        "emails": ["hr@acme.com"],
        "links": [],
        "fit_score": 5,
        "author_url": "https://www.linkedin.com/in/someone",
    }
    base.update(kw)
    return base


def test_insert_then_dedupe(store):
    assert store.upsert(lead()) is True
    assert store.upsert(lead()) is False
    assert len(store.data["leads"]) == 1


def test_refresh_keeps_my_decision_and_takes_the_longer_snippet(store):
    store.upsert(lead(snippet="hiring react… see more"))
    store.set_status("urn:li:activity:1", "interested")
    captured = store.get("urn:li:activity:1")["captured_at"]

    store.upsert(lead(snippet="hiring react engineer, the full expanded text", fit_score=9))

    fresh = store.get("urn:li:activity:1")
    assert fresh["status"] == "interested"
    assert fresh["captured_at"] == captured
    assert fresh["snippet"] == "hiring react engineer, the full expanded text"
    assert fresh["fit_score"] == 9


def test_refresh_does_not_shorten_a_snippet(store):
    store.upsert(lead(snippet="the long expanded version of the post"))
    store.upsert(lead(snippet="truncated…"))
    assert store.get("urn:li:activity:1")["snippet"] == "the long expanded version of the post"


def test_refresh_unions_emails_and_links(store):
    store.upsert(lead(emails=["hr@acme.com"], links=["https://acme.com/jobs"]))
    store.upsert(lead(emails=["talent@acme.com"], links=["https://acme.com/jobs"]))
    fresh = store.get("urn:li:activity:1")
    assert fresh["emails"] == ["hr@acme.com", "talent@acme.com"]
    assert fresh["links"] == ["https://acme.com/jobs"]


def test_muting_junks_existing_leads(store):
    store.upsert(lead("urn:li:activity:1"))
    store.upsert(lead("urn:li:activity:2", author_url="https://www.linkedin.com/in/other"))
    store.mute("https://www.linkedin.com/in/someone", "sprays JDs")

    assert store.apply_mutes() == 1
    assert store.get("urn:li:activity:1")["status"] == "junk"
    assert store.get("urn:li:activity:2")["status"] == "new"
    assert store.muted == {"https://www.linkedin.com/in/someone"}


def test_filters(store):
    store.upsert(lead("a", fit_score=9, status="new"))
    store.upsert(lead("b", fit_score=2, status="new", source="gmail"))
    store.upsert(lead("c", fit_score=-999, status="junk", rejected=True))

    assert [l["ext_id"] for l in store.leads()] == ["a", "b"]
    assert [l["ext_id"] for l in store.leads(min_score=5)] == ["a"]
    assert [l["ext_id"] for l in store.leads(source="gmail")] == ["b"]
    assert [l["ext_id"] for l in store.leads(status="junk", include_rejected=True)] == ["c"]


def test_roundtrip_is_sorted_json(store, tmp_path):
    store.upsert(lead("b"))
    store.upsert(lead("a"))
    store.save()

    raw = store.path.read_text("utf-8")
    assert list(json.loads(raw)["leads"]) == ["a", "b"]
    assert Store(store.path).get("a") is not None


def test_second_save_leaves_a_backup(store):
    store.upsert(lead())
    store.save()
    store.upsert(lead("urn:li:activity:2"))
    store.save()
    assert store.path.with_suffix(".json.bak").exists()


def test_gmail_seen_is_deduped(store):
    store.mark_gmail_seen(["m1", "m2", "m1"])
    assert store.gmail_seen() == {"m1", "m2"}


def test_two_empty_runs_are_flagged(store):
    store.record_scroll_run(4, 0, 0)
    assert store.last_runs_empty() is False
    store.record_scroll_run(4, 0, 0)
    assert store.last_runs_empty() is True
    store.record_scroll_run(4, 12, 3)
    assert store.last_runs_empty() is False


def test_bad_json_fails_loudly(tmp_path):
    path = tmp_path / "leads.json"
    path.write_text("{not json", "utf-8")
    with pytest.raises(SystemExit):
        Store(path)


def test_rescore_repairs_a_body_captured_under_an_old_parser_bug(tmp_path):
    """
    Fixing clean_post_text cannot retroactively clean stored text, and upsert
    keeps the longer body — so rescore has to re-clean, with a guard that can
    only trim chrome and never eat the post.
    """
    from typer.testing import CliRunner

    from jobleads.cli import app

    store = Store(tmp_path / "leads.json")
    store.upsert(
        {
            "ext_id": "post:old",
            "source": "scroll",
            "title": "• Following",
            "body": "• Following\nSenior Software Engineer @ Target | React.js\n"
            "with OnlyFrontendJobs • 3d •\n🇮🇳 Frontend jobs in India — this week's picks\n"
            "Delivery Hero — Senior Frontend Engineer, Noida, React, 2 years",
            "emails": [],
            "links": [],
        }
    )
    store.save()

    result = CliRunner().invoke(app, ["rescore", "--store", str(store.path)])
    assert result.exit_code == 0, result.output
    assert "repaired" in result.output

    fresh = Store(store.path).get("post:old")
    assert fresh["body"].startswith("🇮🇳 Frontend jobs in India")
    assert "Following" not in fresh["body"]
    assert fresh["title"] == "🇮🇳 Frontend jobs in India — this week's picks"
