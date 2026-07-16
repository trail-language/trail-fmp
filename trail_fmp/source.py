"""FmpSource: a Trail data source backed by Financial Modeling Prep via aiofmp.

Serves normalized statements (income / balance / cash) at **both** annual and quarterly
frequency, company-profile meta (incl. ISO3 ``meta.country`` and per-period ``meta.market_cap``),
dividend-adjusted price sampled at each period-end, and the ``fmp.*`` ratio / metric / score
vocabulary. aiofmp is async; ``load`` bridges to it with ``asyncio.run``.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os

import polars as pl

from trail.config import ConfigError
from trail.country import to_iso3
from trail.source import Capabilities, ExtendedDataSource, FieldInfo

from trail_fmp import convert, mapping

_FREQ_TO_PERIOD = {"annual": "annual", "quarterly": "quarter"}


def _parse_date(s: str) -> dt.datetime:
    return dt.datetime.strptime(s[:10], "%Y-%m-%d")


class FmpSource(ExtendedDataSource):
    """Financial Modeling Prep statements, ratios, meta, and prices as a Trail panel."""

    name = "fmp"

    def __init__(self, options: dict | None = None) -> None:
        super().__init__(options)
        self.api_key = self.options.get("api_key") or os.environ.get("FMP_API_KEY")
        if not self.api_key:
            raise ConfigError(
                "E-FMP-KEY FMP requires an API key; set options.api_key or FMP_API_KEY"
            )
        self.cached = bool(self.options.get("cached", False))
        self.cache_dir = self.options.get("cache_dir")  # Parquet cache location (with cached: true)
        self.limit = int(self.options.get("limit", 20))  # periods fetched per statement
        self._tickers = [str(t).upper() for t in (self.options.get("tickers") or [])]
        self._universe = self.options.get("universe")

    # --- core tier ---
    def load(self, fields: set[str], *, periods: tuple[int, int] | None = None,
             frequency: str | None = None, entities: list[str] | None = None) -> pl.DataFrame:
        requested = {f for f in fields if f in mapping.PROVIDED_FIELDS}
        tickers = [str(t).upper() for t in entities] if entities else self.entities()
        if frequency == "daily":  # price-only: one row per trading day from the EOD chart
            records = asyncio.run(self._aload_daily(tickers, periods))
        else:
            period = _FREQ_TO_PERIOD.get(frequency or "annual", "annual")
            records = asyncio.run(self._aload(tickers, requested, period))
        panel = convert.to_panel(records, requested)
        if periods is not None and panel.height:
            lo, hi = periods
            yr = pl.col("time").dt.year()
            panel = panel.filter((yr >= lo) & (yr <= hi))
        return panel

    def _client(self):
        """A fresh aiofmp client per load (optionally wrapped in the Parquet cache).

        Constructed per call rather than via aiofmp's module singleton: each load() runs in
        its own asyncio.run() loop, and a shared client would pin its session to a dead loop.
        """
        from aiofmp import FmpClient

        client = FmpClient(self.api_key)
        if self.cached:
            if self.cache_dir:
                os.environ["AIOFMP_CACHE_FILE_PATH"] = str(self.cache_dir)
            from aiofmp.cachedclient import CachedClient

            return CachedClient(client)
        return client

    async def _aload_daily(self, tickers: list[str], periods: tuple[int, int] | None) -> list[dict]:
        """One row per trading day: dividend-adjusted close, all tickers fetched concurrently."""
        client = self._client()
        from_date = f"{periods[0]}-01-01" if periods else None

        async def one(ticker: str) -> list[dict]:
            eod = await client.chart.historical_price_dividend_adjusted(
                ticker, from_date=from_date) or []
            return [{"entity": ticker, "time": _parse_date(p["date"]), mapping.PRICE_FIELD: p["adjClose"]}
                    for p in eod if p.get("date") and p.get("adjClose") is not None]

        async with client:
            results = await asyncio.gather(*(one(t) for t in tickers))
            return [row for rows in results for row in rows]

    async def _aload(self, tickers: list[str], fields: set[str], period: str) -> list[dict]:
        """All tickers concurrently; aiofmp's client caps in-flight requests + rate."""
        client = self._client()
        async with client:
            results = await asyncio.gather(
                *(self._load_symbol(client, t, fields, period) for t in tickers))
            return [row for rows in results for row in rows]

    async def _load_symbol(self, client, ticker: str, fields: set[str], period: str) -> list[dict]:
        by_date: dict[str, dict] = {}  # period-end date str -> {canonical: value}
        # statements define the period grid; when any are requested, ratio/metric values only
        # attach to existing statement dates (create=False) so a stray ratio date can't mint a
        # partial row. With no statement requested, ratio dates legitimately create the rows.
        stmts_needed = mapping.statements_needed(fields)
        endpoints = mapping.ratio_endpoints_needed(fields)
        ratio_w = {f: w for f, (e, w) in mapping.RATIO_FIELDS.items() if f in fields and e == "ratios"}
        metric_w = {f: w for f, (e, w) in mapping.RATIO_FIELDS.items() if f in fields and e == "metrics"}
        want_mcap = mapping.MARKET_CAP_FIELD in fields
        prof_fields = fields & set(mapping.PROFILE_FIELDS)

        def cell(date_str, canon, value, create=True):
            if date_str and (create or date_str in by_date):
                by_date.setdefault(date_str, {})[canon] = value

        # --- round 1: every independent endpoint fetched concurrently ---
        stmt_api = {
            "income": client.statements.income_statement,
            "balance": client.statements.balance_sheet_statement,
            "cash": client.statements.cash_flow_statement,
        }
        tasks: dict = {}
        for s in stmts_needed:
            tasks[("stmt", s)] = stmt_api[s](ticker, limit=self.limit, period=period)
        # a snapshot/price-only request still needs a period grid: anchor to statement dates
        anchor = not stmts_needed and (prof_fields or "scores" in endpoints
                                       or mapping.PRICE_FIELD in fields)
        if anchor:
            tasks[("anchor",)] = client.statements.income_statement(ticker, limit=self.limit, period=period)
        if ratio_w:
            tasks[("ratios",)] = client.statements.financial_ratios(ticker, limit=self.limit, period=period)
        if metric_w or want_mcap:
            tasks[("metrics",)] = client.statements.key_metrics(ticker, limit=self.limit, period=period)
        if prof_fields:
            tasks[("profile",)] = client.company.profile(ticker)
        if "scores" in endpoints:
            tasks[("scores",)] = client.statements.financial_scores(ticker)
        got = dict(zip(tasks, await asyncio.gather(*tasks.values()))) if tasks else {}

        # --- date-keyed: statements (the grid) ---
        for s in stmts_needed:
            wanted = {f: w for f, (sk, w) in mapping.STATEMENT_FIELDS.items() if f in fields and sk == s}
            for r in got[("stmt", s)] or []:
                for canon, wire in wanted.items():
                    v = r.get(wire)
                    if v is not None and canon in mapping.ABS_FIELDS:
                        v = abs(v)
                    cell(r.get("date"), canon, v)
        on_grid = not stmts_needed  # ratios may create rows only when no statement anchors them

        # --- date-keyed: ratios + key-metrics (metrics also serves per-period market cap) ---
        for r in got.get(("ratios",)) or []:
            for canon, wire in ratio_w.items():
                cell(r.get("date"), canon, r.get(wire), create=on_grid)
        for r in got.get(("metrics",)) or []:
            d = r.get("date")
            for canon, wire in metric_w.items():
                cell(d, canon, r.get(wire), create=on_grid)
            if want_mcap:
                cell(d, mapping.MARKET_CAP_FIELD, r.get("marketCap"), create=on_grid)

        # --- snapshot (no date axis of their own): broadcast onto every period-end ---
        broadcast: dict[str, object] = {}
        if prof_fields:
            prof = (got.get(("profile",)) or [{}])[0]
            for canon in prof_fields:
                val = prof.get(mapping.PROFILE_FIELDS[canon])
                broadcast[canon] = to_iso3(val) if canon == mapping.COUNTRY_FIELD else val
        if "scores" in endpoints:
            scores = got.get(("scores",)) or [{}]
            row = scores[0] if isinstance(scores, list) else scores
            for canon, (e, wire) in mapping.RATIO_FIELDS.items():
                if canon in fields and e == "scores":
                    broadcast[canon] = row.get(wire)

        if anchor and not by_date:
            for r in got.get(("anchor",)) or []:
                if r.get("date"):
                    by_date.setdefault(r["date"], {})
        for vals in by_date.values():
            vals.update(broadcast)

        # --- price: dividend-adjusted close as-of each period-end ---
        if mapping.PRICE_FIELD in fields and by_date:
            dates = sorted(by_date)
            eod = await client.chart.historical_price_dividend_adjusted(
                ticker, from_date=f"{dates[0][:4]}-01-01") or []
            series = sorted((p["date"], p["adjClose"]) for p in eod
                            if p.get("date") and p.get("adjClose") is not None)
            for d in dates:
                asof = None
                for pdate, pval in series:
                    if pdate <= d:
                        asof = pval
                    else:
                        break
                by_date[d][mapping.PRICE_FIELD] = asof

        return [{"entity": ticker, "time": _parse_date(d), **vals} for d, vals in by_date.items()]

    # --- extended tier ---
    def available_fields(self, frequency: str | None = None) -> set[str]:
        if frequency == "daily":  # statements/ratios/meta have no daily axis
            return {mapping.PRICE_FIELD}
        return set(mapping.PROVIDED_FIELDS)

    def describe_field(self, field: str) -> FieldInfo | None:
        if field in mapping.PROVIDED_FIELDS:
            return FieldInfo(field, True, "direct", "FMP")
        return None

    def entities(self, universe: str | None = None) -> list[str]:
        return list(self._tickers)

    def capabilities(self) -> Capabilities:
        return Capabilities(
            frequency="annual",
            frequencies=("annual", "quarterly", "daily"),
            provides_meta=True,
            provenance="Financial Modeling Prep via aiofmp",
        )

    def close(self) -> None:
        pass
