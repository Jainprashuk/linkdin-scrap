"""
config.json is now the source of truth for every tunable rule, so it needs the
same care as the code: it must actually drive scoring, and a typo in it must
fail loudly and name the key rather than silently scoring everything zero.
"""

from __future__ import annotations

import json

import pytest

from jobleads import config, extract


@pytest.fixture(autouse=True)
def restore_default_config():
    """Never let a test's temp config leak into the next one."""
    yield
    config.set_path(None)
    config.reload()


def write(tmp_path, **overrides):
    """The shipped config with a few keys replaced, as a temp file."""
    raw = json.loads(config.DEFAULT_PATH.read_text("utf-8"))
    for dotted, value in overrides.items():
        target = raw
        *parents, leaf = dotted.split(".")
        for key in parents:
            target = target[key]
        if value is _MISSING:
            del target[leaf]
        else:
            target[leaf] = value
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw), "utf-8")
    return path


class _Missing:
    pass


_MISSING = _Missing()


# --------------------------------------------------------------------------- #
# the shipped file
# --------------------------------------------------------------------------- #


def test_shipped_config_is_valid():
    cfg = config.load()
    assert cfg.path == config.DEFAULT_PATH
    labels = [s.label for s in cfg.signals]
    assert {"React", "Django", "PostgreSQL", "NCR/remote"} <= set(labels)
    assert cfg.years_reject_at_or_above == 5
    assert cfg.queries, "queries drive the harvester; the list must not be empty"


def test_readme_and_notes_keys_are_ignored():
    """Comment keys (_readme, _hiring_note…) must not trip validation."""
    raw = json.loads(config.DEFAULT_PATH.read_text("utf-8"))
    assert any(key.startswith("_") for key in raw)
    assert any(key.startswith("_") for key in raw["filters"])
    config.parse(raw, config.DEFAULT_PATH)  # does not raise


def test_every_shipped_pattern_compiles():
    cfg = config.load()
    for signal in cfg.signals:
        assert signal.pattern.pattern, signal.label


# --------------------------------------------------------------------------- #
# it really is config-driven
# --------------------------------------------------------------------------- #


def test_changing_a_weight_changes_the_score(tmp_path):
    text = "Hiring a React developer, 2 years, Gurugram."
    before = extract.extract(text)["fit_score"]

    signals = json.loads(config.DEFAULT_PATH.read_text("utf-8"))["scoring"]["signals"]
    for signal in signals:
        if signal["label"] == "React":
            signal["weight"] = 30
    config.set_path(write(tmp_path, **{"scoring.signals": signals}))
    config.reload()

    after = extract.extract(text)["fit_score"]
    assert after == before + 27
    assert "+30 React" in extract.extract(text)["fit_reasons"]


def test_adding_a_signal_needs_no_code_change(tmp_path):
    signals = json.loads(config.DEFAULT_PATH.read_text("utf-8"))["scoring"]["signals"]
    # a label deliberately unlikely to exist in the real config
    signals.append({"label": "TestOnlySignal", "weight": 4, "pattern": r"\bzzquux\b"})
    config.set_path(write(tmp_path, **{"scoring.signals": signals}))
    config.reload()

    fields = extract.extract("Hiring a Python engineer, zzquux, 2 years, remote.")
    assert "+4 TestOnlySignal" in fields["fit_reasons"]


def test_raising_the_reject_threshold_keeps_senior_roles(tmp_path):
    text = "Hiring a Senior React engineer, 6+ years, Gurugram."
    assert extract.extract(text)["rejected"] is True

    config.set_path(write(tmp_path, **{"scoring.years.reject_at_or_above": 8}))
    config.reload()
    assert extract.extract(text)["rejected"] is False


def test_junk_domains_come_from_config(tmp_path):
    config.set_path(write(tmp_path, **{"filters.junk_email_domains": ["acme.com"]}))
    config.reload()
    assert extract.is_company_email("hr@acme.com") is False
    assert extract.is_company_email("hr@gmail.com") is True


def test_queries_come_from_config(tmp_path):
    from jobleads import scroll_harvest

    config.set_path(write(tmp_path, queries=["hiring rust developer pune"]))
    config.reload()
    assert scroll_harvest.default_queries() == ["hiring rust developer pune"]


# --------------------------------------------------------------------------- #
# every failure names the offending key
# --------------------------------------------------------------------------- #


def test_missing_file(tmp_path):
    with pytest.raises(config.ConfigError, match="git checkout config.json"):
        config.load(tmp_path / "nope.json")


def test_malformed_json(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not json", "utf-8")
    with pytest.raises(config.ConfigError, match="not valid JSON"):
        config.load(path)


def test_missing_key_is_named(tmp_path):
    path = write(tmp_path, **{"scoring.company_email_bonus": _MISSING})
    with pytest.raises(config.ConfigError, match=r"scoring\.company_email_bonus is missing"):
        config.load(path)


def test_invalid_regex_is_named(tmp_path):
    signals = [{"label": "Broken", "weight": 3, "pattern": "react((("}]
    path = write(tmp_path, **{"scoring.signals": signals})
    with pytest.raises(config.ConfigError, match=r"scoring\.signals\[0\].pattern"):
        config.load(path)


def test_invalid_filter_pattern_is_named(tmp_path):
    path = write(tmp_path, **{"filters.hiring": [r"\bhiring\b", "*bad"]})
    with pytest.raises(config.ConfigError, match=r"filters\.hiring pattern"):
        config.load(path)


def test_duplicate_label_is_rejected(tmp_path):
    signals = [
        {"label": "React", "weight": 3, "pattern": r"\breact\b"},
        {"label": "React", "weight": 5, "pattern": r"\breactjs\b"},
    ]
    path = write(tmp_path, **{"scoring.signals": signals})
    with pytest.raises(config.ConfigError, match="repeats the label"):
        config.load(path)


def test_zero_weight_is_rejected(tmp_path):
    signals = [{"label": "Pointless", "weight": 0, "pattern": r"\bx\b"}]
    path = write(tmp_path, **{"scoring.signals": signals})
    with pytest.raises(config.ConfigError, match="weight 0"):
        config.load(path)


def test_contradictory_year_thresholds_are_rejected(tmp_path):
    path = write(
        tmp_path,
        **{"scoring.years.bonus_at_or_below": 6, "scoring.years.reject_at_or_above": 5},
    )
    with pytest.raises(config.ConfigError, match="contradict"):
        config.load(path)


def test_empty_pattern_list_is_rejected(tmp_path):
    path = write(tmp_path, **{"filters.seeker": []})
    with pytest.raises(config.ConfigError, match=r"filters\.seeker is empty"):
        config.load(path)


def test_wrong_type_is_named(tmp_path):
    path = write(tmp_path, snippet_length="600")
    with pytest.raises(config.ConfigError, match="snippet_length should be int"):
        config.load(path)


def test_absurd_snippet_length_is_rejected(tmp_path):
    path = write(tmp_path, snippet_length=10)
    with pytest.raises(config.ConfigError, match="too small"):
        config.load(path)


def test_config_is_cached_per_path(tmp_path):
    first = config.load()
    assert config.load() is first, "regexes should compile once per run"
