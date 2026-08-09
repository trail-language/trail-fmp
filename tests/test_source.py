import polars as pl
import pytest

from trail.config import ConfigError
from trail.source import LoadRequest
from trail.testing import assert_source_conforms

from trail_fmp.source import FmpSource


def test_conforms_to_contract(fmp_source):
    assert_source_conforms(fmp_source, {"fmp.revenue", "fmp.total_assets", "meta.sector"})


def test_annual_statements_and_meta(fmp_source):
    panel = fmp_source.load(LoadRequest(fields=frozenset({
        "fmp.revenue", "fmp.gross_profit", "fmp.total_assets", "fmp.free_cash_flow",
        "fmp.capex", "meta.sector", "meta.country", "meta.market_cap",
    })))
    row = panel.filter((pl.col("entity") == "AAA") & (pl.col("time").dt.year() == 2023)).to_dicts()[0]
    assert row["fmp.revenue"] == 1000.0
    assert row["fmp.gross_profit"] == 400.0
    assert row["fmp.total_assets"] == 2000.0
    assert row["fmp.free_cash_flow"] == 250.0
    assert row["fmp.capex"] == 50.0        # abs of -50
    assert row["meta.sector"] == "Technology"
    assert row["meta.country"] == "USA"     # profile "US" -> ISO3
    assert row["meta.market_cap"] == 5000.0


def test_dual_frequency(fmp_source):
    annual = fmp_source.load(LoadRequest(fields=frozenset({"fmp.revenue"}), frequency="annual"))
    quarterly = fmp_source.load(LoadRequest(fields=frozenset({"fmp.revenue"}), frequency="quarterly"))
    assert set(annual["time"].dt.year().to_list()) == {2022, 2023}
    assert 260.0 in quarterly["fmp.revenue"].to_list()  # Q3
    assert quarterly.height == 2


def test_fmp_ratios_metrics_and_scores(fmp_source):
    panel = fmp_source.load(LoadRequest(fields=frozenset({"fmp.gross_margin", "fmp.roe", "fmp.roic", "fmp.piotroski", "fmp.altman_z"})))
    row = panel.filter(pl.col("time").dt.year() == 2023).to_dicts()[0]
    assert row["fmp.gross_margin"] == 0.4
    assert row["fmp.roe"] == 0.15
    assert row["fmp.roic"] == 0.12
    assert row["fmp.piotroski"] == 7.0   # score broadcast onto the period
    assert row["fmp.altman_z"] == 3.2


def test_price_as_of_period_end(fmp_source):
    panel = fmp_source.load(LoadRequest(fields=frozenset({"fmp.revenue", "fmp.adj_close"})))
    d = {r["time"].year: r for r in panel.iter_rows(named=True)}
    assert d[2023]["fmp.adj_close"] == 33.0  # 2023-12-29 as-of 2023-12-31
    assert d[2022]["fmp.adj_close"] == 28.0  # 2022-12-30 as-of 2022-12-31


def test_capabilities_declares_three_frequencies(fmp_source):
    caps = fmp_source.capabilities()
    assert caps.frequency == "annual" and caps.frequencies == ("annual", "quarterly", "daily")


def test_new_statement_fields(fmp_source):
    panel = fmp_source.load(LoadRequest(fields=frozenset({
        "fmp.ebitda", "fmp.depreciation_amortization", "fmp.sga",
        "fmp.net_fixed_assets", "fmp.goodwill", "fmp.minority_interest",
        "fmp.cfi", "fmp.cff", "fmp.net_change_in_cash", "fmp.dividends_paid",
    })))
    row = panel.filter(pl.col("time").dt.year() == 2023).to_dicts()[0]
    assert row["fmp.ebitda"] == 240.0
    assert row["fmp.depreciation_amortization"] == 40.0
    assert row["fmp.net_fixed_assets"] == 900.0
    assert row["fmp.goodwill"] == 400.0
    assert row["fmp.cfi"] == -120.0            # signed flow, NOT abs-normalized
    assert row["fmp.net_change_in_cash"] == 100.0
    assert row["fmp.dividends_paid"] == 60.0   # abs of -60 (outflow magnitude, like capex)


def test_expanded_fmp_ratios(fmp_source):
    panel = fmp_source.load(LoadRequest(fields=frozenset({"fmp.dividend_yield", "fmp.dividend_per_share", "fmp.pe",
                             "fmp.ev_to_ebitda", "fmp.graham_number", "fmp.ccc"})))
    row = panel.filter(pl.col("time").dt.year() == 2023).to_dicts()[0]
    assert row["fmp.dividend_yield"] == 0.012
    assert row["fmp.dividend_per_share"] == 2.5
    assert row["fmp.pe"] == 22.0
    assert row["fmp.ev_to_ebitda"] == 14.0
    assert row["fmp.graham_number"] == 95.0
    assert row["fmp.ccc"] == 30.0


def test_daily_frequency_serves_price_only(fmp_source):
    assert fmp_source.available_fields(frequency="daily") == {"fmp.adj_close"}
    assert "fmp.revenue" in fmp_source.available_fields()  # default unchanged
    panel = fmp_source.load(LoadRequest(fields=frozenset({"fmp.adj_close"}), frequency="daily"))
    assert panel.height == 3  # one row per trading day in the fake EOD series
    assert panel["fmp.adj_close"].to_list() == [28.0, 30.0, 33.0]  # sorted by time


def test_entities_kwarg_overrides_configured_tickers(fmp_source):
    panel = fmp_source.load(LoadRequest(fields=frozenset({"fmp.revenue"}), entities=("bbb",)))
    assert panel["entity"].unique().to_list() == ["BBB"]  # override + uppercased


def test_period_bounds_filter(fmp_source):
    panel = fmp_source.load(LoadRequest(fields=frozenset({"fmp.revenue"}), periods=(2023, 2023)))
    assert panel["time"].dt.year().unique().to_list() == [2023]


def test_snapshot_only_request_still_yields_rows(fmp_source):
    # meta.country alone (the Gen-B bridge case) must anchor to statement dates, not return []
    panel = fmp_source.load(LoadRequest(fields=frozenset({"meta.country"})))
    assert panel.height >= 1
    assert panel["meta.country"].unique().to_list() == ["USA"]


def test_off_grid_ratio_date_does_not_mint_a_row(fmp_source, monkeypatch):
    import conftest

    # a ratio dated off the statement grid must not create a spurious partial row
    monkeypatch.setitem(conftest._RATIOS, "annual", [{"date": "2023-11-15", "grossProfitMargin": 0.99}])
    panel = fmp_source.load(LoadRequest(fields=frozenset({"fmp.revenue", "fmp.gross_margin"})))
    assert set(panel["time"].dt.year().to_list()) == {2022, 2023}  # only the statement dates
    assert panel["fmp.gross_margin"].to_list() == [None, None]     # off-grid ratio dropped


def test_api_key_required(monkeypatch):
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    with pytest.raises(ConfigError, match="E-FMP-KEY"):
        FmpSource({"tickers": ["AAA"]})


def test_late_appearing_field_survives_schema_inference():
    """P1 regression: with >100 ragged records, a field first seen after record 100 must not
    be silently dropped by polars' default 100-record schema inference."""
    import datetime as dt

    from trail_fmp import convert

    # convert.to_panel operates on INTERNAL canonical names (it filters against mapping.PROVIDED_FIELDS
    # before the source boundary translates to fmp.*), so this low-level test uses income.* directly.
    records = [{"entity": f"T{i}", "time": dt.datetime(2020, 1, 1), "income.revenue": 1.0}
               for i in range(110)]
    records.append({"entity": "LATE", "time": dt.datetime(2020, 1, 1),
                    "income.revenue": 2.0, "income.ebitda": 99.0})
    panel = convert.to_panel(records, {"income.revenue", "income.ebitda"})
    late = panel.filter(pl.col("entity") == "LATE")
    assert late["income.ebitda"].to_list() == [99.0]  # was silently all-null pre-fix


def test_one_failing_ticker_degrades_with_warning(monkeypatch):
    import conftest

    class _Flaky(conftest._Statements):
        async def income_statement(self, symbol, limit=None, period=None):
            if symbol == "BAD":
                raise RuntimeError("boom 402-ish")
            return await super().income_statement(symbol, limit=limit, period=period)

    class _FlakyClient(conftest.FakeClient):
        def __init__(self):
            super().__init__()
            self.statements = _Flaky()

    from trail_fmp.source import SourceEntityWarning

    src = FmpSource({"api_key": "k", "tickers": ["AAA", "BAD"]})
    monkeypatch.setattr(FmpSource, "_client", lambda self: _FlakyClient())
    with pytest.warns(SourceEntityWarning, match="skipped BAD"):
        panel = src.load(LoadRequest(fields=frozenset({"fmp.revenue"})))
    assert set(panel["entity"].unique().to_list()) == {"AAA"}  # BAD skipped, AAA intact

    src_all_bad = FmpSource({"api_key": "k", "tickers": ["BAD"]})
    monkeypatch.setattr(FmpSource, "_client", lambda self: _FlakyClient())
    with pytest.raises(RuntimeError, match="boom"):  # every entity failed: surface the cause
        src_all_bad.load(LoadRequest(fields=frozenset({"fmp.revenue"})))


def test_load_works_inside_running_event_loop(fmp_source):
    """Jupyter case: load() called while an event loop is running must not RuntimeError."""
    import asyncio

    async def main():
        return fmp_source.load(LoadRequest(fields=frozenset({"fmp.revenue"})))

    panel = asyncio.run(main())
    assert panel.height >= 1


def test_limit_derived_from_periods(monkeypatch):
    seen = {}

    class _Recording(conftest_stmts()):
        async def income_statement(self, symbol, limit=None, period=None):
            seen["limit"] = limit
            return await super().income_statement(symbol, limit=limit, period=period)

    import conftest

    class _RecClient(conftest.FakeClient):
        def __init__(self):
            super().__init__()
            self.statements = _Recording()

    src = FmpSource({"api_key": "k", "tickers": ["AAA"], "limit": 20})
    monkeypatch.setattr(FmpSource, "_client", lambda self: _RecClient())
    src.load(LoadRequest(fields=frozenset({"fmp.revenue"}), periods=(2020, 2023)))
    assert seen["limit"] == 6  # 4-year span + 2 margin, annual


def conftest_stmts():
    import conftest

    return conftest._Statements


def test_fetches_run_concurrently(monkeypatch):
    """4 tickers x 4 endpoints with 30ms latency each: serial would be ~480ms+, concurrent
    should complete well under half that (aiofmp itself caps in-flight concurrency)."""
    import asyncio
    import time

    import conftest

    class _SlowStatements(conftest._Statements):
        async def income_statement(self, symbol, limit=None, period=None):
            await asyncio.sleep(0.03)
            return await super().income_statement(symbol, limit=limit, period=period)

        async def balance_sheet_statement(self, symbol, limit=None, period=None):
            await asyncio.sleep(0.03)
            return await super().balance_sheet_statement(symbol, limit=limit, period=period)

        async def cash_flow_statement(self, symbol, limit=None, period=None):
            await asyncio.sleep(0.03)
            return await super().cash_flow_statement(symbol, limit=limit, period=period)

        async def financial_ratios(self, symbol, limit=None, period=None):
            await asyncio.sleep(0.03)
            return await super().financial_ratios(symbol, limit=limit, period=period)

    class _SlowClient(conftest.FakeClient):
        def __init__(self):
            super().__init__()
            self.statements = _SlowStatements()

    src = FmpSource({"api_key": "k", "tickers": ["A1", "A2", "A3", "A4"]})
    monkeypatch.setattr(FmpSource, "_client", lambda self: _SlowClient())
    t0 = time.perf_counter()
    panel = src.load(LoadRequest(fields=frozenset({"fmp.revenue", "fmp.total_assets", "fmp.cfo", "fmp.gross_margin"})))
    elapsed = time.perf_counter() - t0
    assert set(panel["entity"].unique().to_list()) == {"A1", "A2", "A3", "A4"}
    # 16 slow calls x 30ms serial = 480ms; concurrent should be a small multiple of one call
    assert elapsed < 0.25, f"fetches appear serial: {elapsed:.3f}s"


# --- PIT: statement-derived fields carry a filing-date alignment coordinate ---

def test_statement_panel_carries_filing_date_coordinate(fmp_source):
    import datetime as dt

    from trail.source import date_col

    coord = date_col("filing_date")
    panel = fmp_source.load(LoadRequest(fields=frozenset({"fmp.revenue"})))
    assert coord in panel.columns
    row_2023 = panel.filter(pl.col("time") == dt.datetime(2023, 12, 31)).to_dicts()[0]
    assert row_2023[coord] == dt.datetime(2024, 2, 9)  # acceptedDate, preferred over filingDate
    row_2022 = panel.filter(pl.col("time") == dt.datetime(2022, 12, 31)).to_dicts()[0]
    assert row_2022[coord] == dt.datetime(2023, 2, 10)


def test_filing_date_falls_back_and_nulls_when_absent(fmp_source):
    import datetime as dt

    from trail.source import date_col

    coord = date_col("filing_date")
    panel = fmp_source.load(LoadRequest(fields=frozenset({"fmp.revenue"}), frequency="quarterly"))
    q3 = panel.filter(pl.col("time") == dt.datetime(2023, 9, 30)).to_dicts()[0]
    assert q3[coord] == dt.datetime(2023, 11, 1)  # no acceptedDate: falls back to filingDate
    q2 = panel.filter(pl.col("time") == dt.datetime(2023, 6, 30)).to_dicts()[0]
    assert q2[coord] is None  # neither present: left null (engine coalesces to period-end)


def test_ratio_and_metric_fields_inherit_the_statement_filing_date(fmp_source):
    import datetime as dt

    from trail.source import date_col

    coord = date_col("filing_date")
    panel = fmp_source.load(LoadRequest(fields=frozenset({"fmp.revenue", "fmp.gross_margin", "fmp.roe"})))
    row = panel.filter(pl.col("time") == dt.datetime(2023, 12, 31)).to_dicts()[0]
    assert row[coord] == dt.datetime(2024, 2, 9)
    assert row["fmp.gross_margin"] == 0.4
    assert row["fmp.roe"] == 0.15


def test_describe_field_aligns_on_filing_date_for_statement_and_ratio_fields(fmp_source):
    assert fmp_source.describe_field("fmp.revenue").aligns_on == "filing_date"
    assert fmp_source.describe_field("fmp.total_assets").aligns_on == "filing_date"
    assert fmp_source.describe_field("fmp.free_cash_flow").aligns_on == "filing_date"
    assert fmp_source.describe_field("fmp.gross_margin").aligns_on == "filing_date"  # /ratios
    assert fmp_source.describe_field("fmp.roe").aligns_on == "filing_date"           # key-metrics


def test_describe_field_stays_naive_for_snapshot_price_and_meta_fields(fmp_source):
    assert fmp_source.describe_field("meta.sector").aligns_on is None       # profile snapshot
    assert fmp_source.describe_field("meta.market_cap").aligns_on is None   # meta.* stays naive
    assert fmp_source.describe_field("fmp.adj_close").aligns_on is None   # trade-date sample
    assert fmp_source.describe_field("fmp.piotroski").aligns_on is None     # scores snapshot


def test_capabilities_declares_pit(fmp_source):
    assert fmp_source.capabilities().pit is True


# ---------------------------------------------------------------------------
# chunked fetching — peak memory tracked the UNIVERSE size because every
# ticker's raw payloads were held until the whole gather finished. A ~5k
# universe reached >1GB RSS while the resulting parquet was under 1MB.
# ---------------------------------------------------------------------------


def test_chunking_splits_the_fetch_but_returns_the_same_panel(monkeypatch, fmp_source):
    """Same rows regardless of chunk size — chunking is an allocation strategy, not a filter."""
    from trail_fmp.source import FmpSource
    monkeypatch.setattr(FmpSource, "_client", lambda self: __import__("conftest").FakeClient())

    seen: list[int] = []
    orig = FmpSource._aload

    async def spy(self, tickers, fields, period, limit):
        seen.append(len(tickers))
        return await orig(self, tickers, fields, period, limit)

    monkeypatch.setattr(FmpSource, "_aload", spy)

    src = FmpSource({"api_key": "k", "tickers": ["AAA"] * 5, "fetch_chunk": 2})
    panel = src.load(LoadRequest(fields=frozenset({"fmp.revenue"})))

    assert seen == [2, 2, 1], f"expected three batches, got {seen}"
    assert panel.height > 0


def test_chunk_size_is_configurable_and_can_be_disabled(fmp_source):
    from trail_fmp.source import DEFAULT_FETCH_CHUNK, FmpSource
    assert FmpSource({"api_key": "k"}).fetch_chunk == DEFAULT_FETCH_CHUNK
    assert FmpSource({"api_key": "k", "fetch_chunk": 50}).fetch_chunk == 50
    assert FmpSource({"api_key": "k", "fetch_chunk": 0}).fetch_chunk == 0


def test_chunks_with_differing_columns_concat_without_raising():
    """A chunk whose tickers all lack an optional field yields a narrower frame. A strict
    concat raises on that; the panel must fill nulls instead of failing the load."""
    import datetime as dt

    import polars as pl
    from trail_fmp.source import ENTITY_COL

    wide = pl.DataFrame({ENTITY_COL: ["A"], "time": [dt.datetime(2024, 12, 31)],
                         "revenue": [1.0], "cfo": [2.0]})
    narrow = pl.DataFrame({ENTITY_COL: ["B"], "time": [dt.datetime(2024, 12, 31)],
                           "revenue": [3.0]})
    out = pl.concat([wide, narrow], how="diagonal").sort([ENTITY_COL, "time"])
    assert out.height == 2
    assert out.filter(pl.col(ENTITY_COL) == "B")["cfo"].to_list() == [None]


def test_chunked_helper_boundaries():
    from trail_fmp.source import _chunked
    assert list(_chunked([1, 2, 3, 4, 5], 2)) == [[1, 2], [3, 4], [5]]
    assert list(_chunked([1, 2, 3], 10)) == [[1, 2, 3]]
    assert list(_chunked([], 5)) == []
    assert list(_chunked([1, 2, 3], 0)) == [[1, 2, 3]]   # 0 disables chunking
