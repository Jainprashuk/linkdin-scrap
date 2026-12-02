"""
Loads config.json -- every tunable rule in one editable file.

The split is deliberate:

  config.json   preferences. Weights, thresholds, which words mean "hiring",
                which mean "candidate", which domains are free mail, and the
                search queries. Things you will change most weeks.

  the code      machinery and guardrails. The email regexes (including the
                obfuscated forms), the post-text cleaner, the HARD_REJECT
                sentinel, and the scroll caps. Things that are either fiddly
                enough to need tests rather than editing, or exist precisely so
                that a tired future-you cannot quietly raise them.

A bad regex or a missing key fails loudly, naming the offending entry, rather
than silently scoring everything zero.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = REPO_ROOT / "config.json"


class ConfigError(RuntimeError):
    """config.json is missing, malformed, or holds an invalid pattern."""


@dataclass(frozen=True)
class Signal:
    label: str
    weight: int
    pattern: re.Pattern[str]


@dataclass(frozen=True)
class Config:
    path: Path
    snippet_length: int
    queries: tuple[str, ...]

    company_email_bonus: int
    years_reject_at_or_above: int
    years_bonus_at_or_below: int
    years_bonus_weight: int
    signals: tuple[Signal, ...]

    hiring: re.Pattern[str]
    seeker: re.Pattern[str]
    seeker_ambiguous: re.Pattern[str]
    addresses_reader: re.Pattern[str]
    recruiter_voice: re.Pattern[str]
    india: re.Pattern[str]
    non_india: re.Pattern[str]
    junk_email_domains: frozenset[str]


# --------------------------------------------------------------------------- #
# parsing helpers -- every failure names the key it came from
# --------------------------------------------------------------------------- #


def _require(data: dict, key: str, kind: type, where: str) -> Any:
    if key not in data:
        raise ConfigError(f"{where}.{key} is missing")
    value = data[key]
    if not isinstance(value, kind) or isinstance(value, bool) and kind is int:
        raise ConfigError(
            f"{where}.{key} should be {kind.__name__}, got {type(value).__name__}"
        )
    return value


def _compile(patterns: list[str], where: str) -> re.Pattern[str]:
    """Join a list of alternatives into one case-insensitive regex."""
    if not patterns:
        raise ConfigError(f"{where} is empty; it must hold at least one pattern")
    for pattern in patterns:
        if not isinstance(pattern, str):
            raise ConfigError(f"{where} must be a list of strings")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ConfigError(f"{where} pattern {pattern!r} is not valid: {exc}")
    return re.compile("|".join(patterns), re.I)


def _patterns(data: dict, key: str, where: str) -> re.Pattern[str]:
    return _compile(_require(data, key, list, where), f"{where}.{key}")


def parse(raw: dict, path: Path) -> Config:
    """Validate a parsed config.json into a Config. Pure -- no file access."""
    scoring = _require(raw, "scoring", dict, "root")
    filters = _require(raw, "filters", dict, "root")
    years = _require(scoring, "years", dict, "scoring")

    signals: list[Signal] = []
    seen: set[str] = set()
    for i, entry in enumerate(_require(scoring, "signals", list, "scoring")):
        where = f"scoring.signals[{i}]"
        if not isinstance(entry, dict):
            raise ConfigError(f"{where} should be an object")
        label = _require(entry, "label", str, where)
        if label in seen:
            raise ConfigError(f"{where} repeats the label {label!r}")
        seen.add(label)
        weight = _require(entry, "weight", int, where)
        if weight == 0:
            raise ConfigError(f"{where} has weight 0, which would do nothing")
        pattern = _require(entry, "pattern", str, where)
        signals.append(Signal(label, weight, _compile([pattern], f"{where}.pattern")))

    reject_at = _require(years, "reject_at_or_above", int, "scoring.years")
    bonus_at = _require(years, "bonus_at_or_below", int, "scoring.years")
    if bonus_at >= reject_at:
        raise ConfigError(
            "scoring.years.bonus_at_or_below "
            f"({bonus_at}) must be below reject_at_or_above ({reject_at}), "
            "or the two rules contradict each other"
        )

    snippet_length = _require(raw, "snippet_length", int, "root")
    if snippet_length < 80:
        raise ConfigError(f"snippet_length {snippet_length} is too small to review")

    queries = _require(raw, "queries", list, "root")
    if not all(isinstance(q, str) and q.strip() for q in queries):
        raise ConfigError("queries must be a list of non-empty strings")

    domains = _require(filters, "junk_email_domains", list, "filters")

    return Config(
        path=path,
        snippet_length=snippet_length,
        queries=tuple(queries),
        company_email_bonus=_require(scoring, "company_email_bonus", int, "scoring"),
        years_reject_at_or_above=reject_at,
        years_bonus_at_or_below=bonus_at,
        years_bonus_weight=_require(years, "bonus_weight", int, "scoring.years"),
        signals=tuple(signals),
        hiring=_patterns(filters, "hiring", "filters"),
        seeker=_patterns(filters, "seeker", "filters"),
        seeker_ambiguous=_patterns(filters, "seeker_ambiguous", "filters"),
        addresses_reader=_patterns(filters, "addresses_reader", "filters"),
        recruiter_voice=_patterns(filters, "recruiter_voice", "filters"),
        india=_patterns(filters, "india", "filters"),
        non_india=_patterns(filters, "non_india", "filters"),
        junk_email_domains=frozenset(d.lower() for d in domains),
    )


# --------------------------------------------------------------------------- #
# loading, with a cache so the regexes compile once per run
# --------------------------------------------------------------------------- #

_cache: dict[Path, Config] = {}
_path_override: Path | None = None


def set_path(path: Path | str | None) -> None:
    """Point at a different config (tests, or an experiment). None resets."""
    global _path_override
    _path_override = Path(path) if path else None


def load(path: Path | str | None = None) -> Config:
    target = Path(path) if path else (_path_override or DEFAULT_PATH)
    if target in _cache:
        return _cache[target]
    if not target.exists():
        raise ConfigError(
            f"config.json not found at {target}.\n"
            "It holds every tunable rule and ships with the repo — restore it with\n"
            "  git checkout config.json"
        )
    try:
        raw = json.loads(target.read_text("utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{target} is not valid JSON: {exc}")
    if not isinstance(raw, dict):
        raise ConfigError(f"{target} should hold a JSON object")
    try:
        config = parse(raw, target)
    except ConfigError as exc:
        raise ConfigError(f"{target}: {exc}")
    _cache[target] = config
    return config


def reload() -> Config:
    """Drop the cache and read from disk again."""
    _cache.clear()
    return load()
