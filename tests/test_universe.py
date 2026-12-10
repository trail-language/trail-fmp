"""Universe resolution: discovering the entity list from FMP instead of hard-coding it.

`options.universe` was previously read but never used, so a config could only ever score an
explicit `tickers` list. These cover the resolution rules, the two discovery kinds, and the
disk cache (entities() runs on every load, so re-screening the market each time would be waste).
"""
import datetime as dt
import json

import pytest

from trail.config import ConfigError

from trail_fmp.source import FmpSource

from conftest import FakeClient


@pytest.fixture(autouse=True)
def _reset_universe_counters():
    FakeClient.universe_calls = 0
    FakeClient.screener_kwargs = []
    yield
    FakeClient.universe_calls = 0
    FakeClient.screener_kwargs = []


def _source(monkeypatch, **options):
    src = FmpSource({"api_key": "test-key", **options})
    monkeypatch.setattr(FmpSource, "_client", lambda self: FakeClient())
    return src


def test_configured_tickers_win_over_universe(monkeypatch):
    """An explicit list is a deliberate pin - discovery must not override it."""
    src = _source(monkeypatch, tickers=["MSFT"], universe={"kind": "financial_symbols"})
    assert src.entities() == ["MSFT"]
    assert FakeClient.universe_calls == 0, "must not call FMP when tickers are configured"


def test_no_tickers_and_no_universe_yields_nothing(monkeypatch):
    assert _source(monkeypatch).entities() == []


def test_financial_symbols_kind_normalizes_and_sorts(monkeypatch):
    src = _source(monkeypatch, universe={"kind": "financial_symbols"})
    assert src.entities() == ["AAA", "BBB"]   # uppercased, sorted, null dropped


def test_screener_unions_exchanges_and_dedups(monkeypatch):
    src = _source(monkeypatch, universe={"kind": "screener", "exchanges": ["NASDAQ", "NYSE"]})
    assert src.entities() == ["AAA", "CCC", "DDD"]   # AAA appears on both, once in the result


def test_screener_excludes_etfs_and_funds_by_default(monkeypatch):
    """A fundamentals universe is operating companies; ETFs/funds have no statements."""
    _source(monkeypatch, universe={"kind": "screener", "exchanges": ["NASDAQ"]}).entities()
    kwargs = FakeClient.screener_kwargs[0]
    assert kwargs["is_etf"] is False
    assert kwargs["is_fund"] is False
    assert kwargs["is_actively_trading"] is True


def test_screener_passes_through_filters(monkeypatch):
    _source(monkeypatch, universe={
        "kind": "screener", "exchanges": ["NASDAQ"],
        "country": "US", "market_cap_more_than": 3e8, "include_etfs": True,
    }).entities()
    kwargs = FakeClient.screener_kwargs[0]
    assert kwargs["country"] == "US"
    assert kwargs["market_cap_more_than"] == 3e8
    assert kwargs["is_etf"] is None, "include_etfs must lift the filter, not invert it"


def test_require_statements_drops_symbols_without_financials(monkeypatch):
    """The screener lists tradable securities; only some have statements. Fetching the rest
    burns a full round of per-ticker calls to return nothing."""
    # the fake statements directory publishes only AAA and BBB
    src = _source(monkeypatch, universe={
        "kind": "screener", "exchanges": ["NASDAQ", "NYSE"], "require_statements": True,
    })
    assert src.entities() == ["AAA"], "CCC/DDD have no statements and must be dropped"


def test_require_statements_is_off_by_default(monkeypatch):
    src = _source(monkeypatch, universe={"kind": "screener", "exchanges": ["NASDAQ", "NYSE"]})
    assert src.entities() == ["AAA", "CCC", "DDD"]


def test_unknown_kind_is_a_config_error(monkeypatch):
    src = _source(monkeypatch, universe={"kind": "nonsense"})
    with pytest.raises(ConfigError, match="E-FMP-UNIVERSE"):
        src.entities()


def test_universe_must_be_a_mapping_not_a_bare_string(monkeypatch):
    """Audit F5: a non-mapping universe must raise E-FMP-UNIVERSE, never a raw ValueError."""
    src = _source(monkeypatch, universe="faang")
    with pytest.raises(ConfigError, match="E-FMP-UNIVERSE"):
        src.entities()


# --- disk cache -------------------------------------------------------------

def test_universe_is_cached_on_disk_across_sources(monkeypatch, tmp_path):
    """entities() runs per load; the second resolution must not re-screen the market."""
    spec = {"kind": "screener", "exchanges": ["NASDAQ"]}
    first = _source(monkeypatch, universe=spec, cache_dir=str(tmp_path))
    assert first.entities() == ["AAA", "CCC"]
    assert FakeClient.universe_calls == 1

    second = _source(monkeypatch, universe=spec, cache_dir=str(tmp_path))
    assert second.entities() == ["AAA", "CCC"]
    assert FakeClient.universe_calls == 1, "second resolution must be served from disk"


def test_cache_expires_after_ttl(monkeypatch, tmp_path):
    spec = {"kind": "screener", "exchanges": ["NASDAQ"], "cache_hours": 1}
    src = _source(monkeypatch, universe=spec, cache_dir=str(tmp_path))
    src.entities()
    assert FakeClient.universe_calls == 1

    cached = next(tmp_path.glob("universe-*.json"))
    held = json.loads(cached.read_text())
    held["fetched_at"] = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=2)).isoformat()
    cached.write_text(json.dumps(held))

    src.entities()
    assert FakeClient.universe_calls == 2, "a stale cache must be refetched"


def test_different_specs_do_not_share_a_cache_entry(monkeypatch, tmp_path):
    """Changing the spec must re-resolve rather than serve the previous universe."""
    _source(monkeypatch, universe={"kind": "screener", "exchanges": ["NASDAQ"]},
            cache_dir=str(tmp_path)).entities()
    out = _source(monkeypatch, universe={"kind": "screener", "exchanges": ["NYSE"]},
                  cache_dir=str(tmp_path)).entities()
    assert out == ["AAA", "DDD"]
    assert FakeClient.universe_calls == 2


def test_corrupt_cache_falls_back_to_refetching(monkeypatch, tmp_path):
    spec = {"kind": "screener", "exchanges": ["NASDAQ"]}
    src = _source(monkeypatch, universe=spec, cache_dir=str(tmp_path))
    src.entities()
    next(tmp_path.glob("universe-*.json")).write_text("{not json")

    with pytest.warns(UserWarning, match="unreadable universe cache"):
        assert src.entities() == ["AAA", "CCC"]
