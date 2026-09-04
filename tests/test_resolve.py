"""Shortlink expansion. The network call is stubbed; nothing here leaves the box."""

from __future__ import annotations

import pytest

from jobleads import resolve
from jobleads.store import Store

FINAL = "https://boards.greenhouse.io/acme/jobs/4012345"


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(resolve, "PAUSE", 0)
    st = Store(tmp_path / "leads.json")
    st.upsert(
        {
            "ext_id": "a",
            "source": "scroll",
            "links": ["https://lnkd.in/dAbC123", "https://acme.com/careers"],
        }
    )
    st.upsert({"ext_id": "b", "source": "scroll", "links": ["https://lnkd.in/dAbC123"]})
    st.upsert({"ext_id": "c", "source": "gmail", "links": ["https://acme.com/careers"]})
    return st


def test_resolves_replaces_and_caches(store, monkeypatch):
    calls = []

    def fake_head(url, **kw):
        calls.append(url)
        return FINAL

    monkeypatch.setattr(resolve, "head_location", fake_head)
    stats = resolve.resolve_store(store)

    assert calls == ["https://lnkd.in/dAbC123"], "one lookup per distinct shortlink"
    assert stats == {"looked_up": 1, "resolved": 1, "failed": 0, "leads_touched": 2}
    assert store.get("a")["links"] == [FINAL, "https://acme.com/careers"]
    assert store.get("a")["shortlinks"] == ["https://lnkd.in/dAbC123"]
    assert store.get("b")["links"] == [FINAL]
    assert store.get("c")["links"] == ["https://acme.com/careers"]
    assert store.data["link_cache"] == {"https://lnkd.in/dAbC123": FINAL}


def test_unreachable_shortlink_is_left_alone(store, monkeypatch):
    monkeypatch.setattr(resolve, "head_location", lambda url, **kw: None)
    stats = resolve.resolve_store(store)
    assert stats["failed"] == 1 and stats["resolved"] == 0
    assert store.get("a")["links"][0] == "https://lnkd.in/dAbC123"


def test_limit_caps_lookups(store, monkeypatch):
    store.upsert({"ext_id": "d", "source": "scroll", "links": ["https://bit.ly/xyz"]})
    monkeypatch.setattr(resolve, "head_location", lambda url, **kw: FINAL)
    stats = resolve.resolve_store(store, limit=1)
    assert stats["looked_up"] == 1


def test_second_run_uses_the_cache(store, monkeypatch):
    monkeypatch.setattr(resolve, "head_location", lambda url, **kw: FINAL)
    resolve.resolve_store(store)

    def boom(url, **kw):  # pragma: no cover - must not be reached
        raise AssertionError("should have used the cache")

    monkeypatch.setattr(resolve, "head_location", boom)
    stats = resolve.resolve_store(store)
    assert stats["looked_up"] == 0
