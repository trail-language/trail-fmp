"""FmpSource: a Trail data source backed by Financial Modeling Prep via aiofmp.

Serves normalized statements (income / balance / cash) at **both** annual and quarterly
frequency, company-profile meta (incl. ISO3 ``meta.country`` and per-period ``meta.market_cap``),
dividend-adjusted price sampled at each period-end, and the ``fmp.*`` ratio / metric / score
vocabulary. aiofmp is async; ``load`` bridges to it with ``asyncio.run``.

Statement-derived fields (income/balance/cash and the ratio/metric ``fmp.*`` fields computed
from them) are point-in-time: the panel carries a ``__date:filing_date`` coordinate (the
statement's ``acceptedDate``, falling back to ``filingDate``) that ``describe_field`` points
those fields at via ``aligns_on``, so the PIT engine places each value when it was actually
knowable rather than at period-end. Snapshot fields (profile meta, ``fmp.*`` scores) and
``price.adj_close`` stay naive.
"""
from __future__ import annotations

import asyncio
import bisect
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import pathlib
import warnings

import polars as pl

from trail.config import ConfigError
from trail.country import to_iso3
from trail.source import ENTITY_COL, TIME_COL, Capabilities, DataSource, FieldInfo, LoadRequest, date_col

from trail_fmp import convert, mapping

_FREQ_TO_PERIOD = {"annual": "annual", "quarterly": "quarter"}

# fields whose values are a CURRENT snapshot broadcast onto every period - not PIT series
_SNAPSHOT_FIELDS = set(mapping.PROFILE_FIELDS) | {
    f for f, (e, _) in mapping.RATIO_FIELDS.items() if e == "scores"
}

# fields placed by filing date (when the value became knowable) rather than period-end:
# statement line items, and the fmp.* ratio/metric fields computed from them. Excludes the
# scores endpoint (snapshot, see _SNAPSHOT_FIELDS), price.adj_close (a trade-date sample,
# naive for now), and meta.* (broadcast/market-observed, not filing-delayed).
_FILING_DATE_FIELDS = set(mapping.STATEMENT_FIELDS) | {
    f for f, (e, _) in mapping.RATIO_FIELDS.items() if e in ("ratios", "metrics")
}

# the alignment coordinate name (see trail.source.date_col) statement-derived fields carry
_FILING_DATE = "filing_date"
_FILING_DATE_COL = date_col(_FILING_DATE)


class SourceEntityWarning(UserWarning):
    """A source skipped an entity that failed to load (others proceeded)."""


def _parse_date(s: str) -> dt.datetime:
    return dt.datetime.strptime(s[:10], "%Y-%m-%d")


#: Tickers fetched per round. Bounds peak memory: the raw payloads for a chunk are converted to
#: a frame and released before the next chunk is requested. Not a rate control - aiofmp's client
#: still caps in-flight requests and requests/minute - so this costs no wall-clock on a run that
#: is rate-limited rather than CPU-bound.
DEFAULT_FETCH_CHUNK = 250


def _chunked(items: list, size: int):
    """Yield successive `size`-length slices; one slice when size <= 0 (chunking disabled)."""
    if size <= 0:
        yield list(items)
        return
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _run(coro):
    """asyncio.run, or a fresh loop in a worker thread when one is already running
    (Jupyter / async hosts) - the per-load fresh-client design makes this safe."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(1) as ex:
        return ex.submit(asyncio.run, coro).result()


class FmpSource(DataSource):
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
        rpm = self.options.get("requests_per_minute")  # plan cap; prevents 429 storms under gather
        self.requests_per_minute = int(rpm) if rpm else None
        self._tickers = [str(t).upper() for t in (self.options.get("tickers") or [])]
        self._universe = self.options.get("universe")
        self.fetch_chunk = int(self.options.get("fetch_chunk", DEFAULT_FETCH_CHUNK))

    # --- core tier ---
    def load(self, request: LoadRequest) -> pl.DataFrame:
        periods, frequency = request.periods, request.frequency
        # request.fields arrive as external names (fmp.*, meta.*); resolve on internal names.
        requested = {i for f in request.fields if (i := mapping.to_internal(f)) is not None}
        tickers = [str(t).upper() for t in request.entities] if request.entities else self.entities()
        # Fetch in chunks and fold each one into a frame before the next is requested. The raw
        # API payloads are the memory cost here, not the panel: a ticker yields up to seven
        # endpoints of ~15 dict rows each, and holding every ticker's dicts until the end put
        # peak RSS in the gigabytes on a ~5k universe while the resulting parquet was under a
        # megabyte. Converting per chunk lets each batch's dicts be collected immediately, so
        # peak memory tracks the chunk size rather than the universe size.
        frames: list[pl.DataFrame] = []
        if frequency == "daily":  # price-only: one row per trading day from the EOD chart
            for batch in _chunked(tickers, self.fetch_chunk):
                frames.append(convert.to_panel(_run(self._aload_daily(batch, periods)), requested))
        else:
            period = _FREQ_TO_PERIOD.get(frequency or "annual", "annual")
            # size the fetch to the requested window: enough periods to cover it (plus a
            # margin for lag windows), never silently truncated by the configured default
            limit = self.limit
            if periods is not None:
                span = periods[1] - periods[0] + 1 + 2
                limit = span * (4 if period == "quarter" else 1)
            for batch in _chunked(tickers, self.fetch_chunk):
                frames.append(convert.to_panel(_run(self._aload(batch, requested, period, limit)), requested))
        # `diagonal` because a chunk whose tickers all lack some optional field produces a
        # narrower frame; a strict concat would raise instead of filling nulls.
        if not frames:
            panel = convert.to_panel([], requested)
        elif len(frames) == 1:
            panel = frames[0]
        else:
            panel = pl.concat(frames, how="diagonal").sort([ENTITY_COL, "time"])
        if periods is not None and panel.height:
            lo, hi = periods
            yr = pl.col("time").dt.year()
            panel = panel.filter((yr >= lo) & (yr <= hi))
        # emit statement/price columns under the `fmp.*` namespace; fmp.* extras / meta.* pass through.
        renames = {c: mapping.external(c) for c in panel.columns
                   if c in mapping.PROVIDED_FIELDS and mapping.external(c) != c}
        return panel.rename(renames) if renames else panel

    # --- changefeed tier (tracked-view incremental recompute) -------------------------------------
    def _filing_dates_panel(self) -> pl.DataFrame:
        """A panel carrying (entity, time, __date:filing_date) for the universe: requesting any one
        statement field pulls the filing-date coordinate along (see load()). NOTE: this loads the
        statement grid for the whole universe; a filing-date-only index is a future optimisation."""
        probe = mapping.external(next(iter(mapping.STATEMENT_FIELDS)))
        return self.load(LoadRequest(fields=frozenset({probe})))

    def freshness_token(self) -> str | None:
        """The watermark: the max statement filing date across the universe (ISO-8601), or None when
        no filings are known. A tracked view stores this at build; a later reference recomputes what
        filed past it."""
        panel = self._filing_dates_panel()
        if _FILING_DATE_COL not in panel.columns or panel.height == 0:
            return None
        m = panel.get_column(_FILING_DATE_COL).max()
        return m.isoformat() if m is not None else None

    def changed_since(self, cursor):
        """The (entity, period-end) cells whose statement filing date is newer than `cursor` (the
        prior watermark) - companies that filed a new or amended statement since the last build (an
        amendment carries a newer acceptedDate, so restatements are caught too). `cursor is None` ->
        every cell with a filing date. None only if no filing-date coordinate exists (no changefeed)."""
        panel = self._filing_dates_panel()
        if _FILING_DATE_COL not in panel.columns:
            return None
        fd = pl.col(_FILING_DATE_COL)
        sub = (panel.filter(fd.is_not_null()) if cursor is None
               else panel.filter(fd > dt.datetime.fromisoformat(cursor)))
        return set(zip(sub.get_column(ENTITY_COL).to_list(), sub.get_column(TIME_COL).to_list()))

    def _client(self):
        """A fresh aiofmp client per load (optionally wrapped in the Parquet cache).

        Constructed per call rather than via aiofmp's module singleton: each load() runs in
        its own asyncio.run() loop, and a shared client would pin its session to a dead loop.
        """
        from aiofmp import FmpClient

        client = FmpClient(self.api_key, requests_per_minute=self.requests_per_minute)
        if self.cached:
            from aiofmp.cachedclient import CachedClient

            storage = None
            if self.cache_dir:  # pass storage directly - never mutate process env
                from aiofmp.cachedclient.storage.parquet import ParquetStorage

                storage = ParquetStorage(base_dir=str(self.cache_dir))
            return CachedClient(client, storage=storage)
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

    async def _aload(self, tickers: list[str], fields: set[str], period: str, limit: int) -> list[dict]:
        """All tickers concurrently; aiofmp's client caps in-flight requests + rate.

        Degrades per entity: a ticker that fails (paywalled endpoint, delisted symbol,
        transient error after retries) is skipped with a warning instead of aborting the
        panel - except auth/config-class errors, and except when every ticker fails.
        """
        from aiofmp.base import FMPAuthenticationError

        client = self._client()
        async with client:
            results = await asyncio.gather(
                *(self._load_symbol(client, t, fields, period, limit) for t in tickers),
                return_exceptions=True)
        out: list[dict] = []
        errors: list[tuple[str, BaseException]] = []
        for ticker, res in zip(tickers, results):
            if isinstance(res, FMPAuthenticationError):
                raise res  # config-class: no ticker can succeed
            if isinstance(res, BaseException):
                errors.append((ticker, res))
                warnings.warn(f"W-SOURCE-ENTITY fmp skipped {ticker}: {res}", SourceEntityWarning,
                              stacklevel=2)
                continue
            out.extend(res)
        if errors and not out:
            raise errors[0][1]  # every entity failed: surface the cause, not an empty panel
        return out

    async def _load_symbol(self, client, ticker: str, fields: set[str], period: str,
                           limit: int) -> list[dict]:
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
            tasks[("stmt", s)] = stmt_api[s](ticker, limit=limit, period=period)
        # a snapshot/price-only request still needs a period grid: anchor to statement dates
        anchor = not stmts_needed and (prof_fields or "scores" in endpoints
                                       or mapping.PRICE_FIELD in fields)
        if anchor:
            tasks[("anchor",)] = client.statements.income_statement(ticker, limit=limit, period=period)
        if ratio_w:
            tasks[("ratios",)] = client.statements.financial_ratios(ticker, limit=limit, period=period)
        if metric_w or want_mcap:
            tasks[("metrics",)] = client.statements.key_metrics(ticker, limit=limit, period=period)
        if prof_fields:
            tasks[("profile",)] = client.company.profile(ticker)
        if "scores" in endpoints:
            tasks[("scores",)] = client.statements.financial_scores(ticker)
        got = dict(zip(tasks, await asyncio.gather(*tasks.values()))) if tasks else {}

        # --- date-keyed: statements (the grid) ---
        for s in stmts_needed:
            wanted = {f: w for f, (sk, w) in mapping.STATEMENT_FIELDS.items() if f in fields and sk == s}
            for r in got[("stmt", s)] or []:
                d = r.get("date")
                for canon, wire in wanted.items():
                    v = r.get(wire)
                    if v is not None and canon in mapping.ABS_FIELDS:
                        v = abs(v)
                    cell(d, canon, v)
                # filing coordinate: when the period's values became knowable (acceptedDate
                # preferred - it's the exact SEC-acceptance timestamp; filingDate as fallback).
                # Left unset (null) when the statement carries neither - the PIT engine
                # coalesces a null coordinate to period-end. First statement to report it wins
                # (income/balance/cash of the same filing agree in practice).
                fd = r.get("acceptedDate") or r.get("filingDate")
                if fd and d:
                    row = by_date.setdefault(d, {})
                    if _FILING_DATE_COL not in row:
                        row[_FILING_DATE_COL] = _parse_date(fd)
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
            keys = [pdate for pdate, _ in series]
            for d in dates:  # last close on or before d (ISO strings sort chronologically)
                i = bisect.bisect_right(keys, d)
                by_date[d][mapping.PRICE_FIELD] = series[i - 1][1] if i else None

        return [{"entity": ticker, "time": _parse_date(d), **vals} for d, vals in by_date.items()]

    # --- extended tier ---
    def available_fields(self, frequency: str | None = None) -> set[str]:
        if frequency == "daily":  # statements/ratios/meta have no daily axis
            return {mapping.external(mapping.PRICE_FIELD)}
        return {mapping.external(f) for f in mapping.PROVIDED_FIELDS}

    def describe_field(self, field: str) -> FieldInfo | None:
        internal = mapping.to_internal(field)  # external -> internal (fmp.revenue -> income.revenue)
        if internal in _SNAPSHOT_FIELDS:
            return FieldInfo(field, True, "direct",
                             "FMP - CURRENT snapshot broadcast to all periods (not PIT)")
        if internal is not None:
            aligns_on = _FILING_DATE if internal in _FILING_DATE_FIELDS else None
            return FieldInfo(field, True, "direct", "FMP", aligns_on=aligns_on)
        if field in mapping.UNAVAILABLE_FIELDS:
            return FieldInfo(field, False, "unavailable",
                             "no historical per-share dividends endpoint; see fmp.dividend_per_share")
        return None

    # --- universe resolution ---
    async def _afetch_universe(self, spec: dict) -> list[str]:
        """Ask FMP which symbols make up the configured universe.

        ``kind: financial_symbols`` is every symbol FMP publishes statements for - global,
        multi-currency, and including OTC issues. ``kind: screener`` (the default) narrows to
        listed operating companies; each exchange is a separate call and the results union.
        """
        kind = str(spec.get("kind") or "screener").lower()
        client = self._client()
        async with client:
            if kind == "financial_symbols":
                rows = await client.directory.financial_symbols()
                return [r.get("symbol") for r in rows if r.get("symbol")]
            if kind != "screener":
                raise ConfigError(
                    f"E-FMP-UNIVERSE unknown universe kind {kind!r}; "
                    "use 'screener' or 'financial_symbols'"
                )
            # None means "do not filter on this"; None params are dropped before the request.
            exchanges = spec.get("exchanges") or [None]
            limit = int(spec.get("limit", 10000))
            out: list[str] = []
            for exchange in exchanges:
                rows = await client.search.screener(
                    exchange=exchange,
                    country=spec.get("country"),
                    market_cap_more_than=spec.get("market_cap_more_than"),
                    is_etf=None if spec.get("include_etfs") else False,
                    is_fund=None if spec.get("include_funds") else False,
                    is_actively_trading=True if spec.get("actively_trading", True) else None,
                    limit=limit,
                )
                out.extend(r.get("symbol") for r in rows if r.get("symbol"))
            if spec.get("require_statements"):
                # The screener lists tradable securities, which is not the same as securities
                # FMP publishes statements for (SPAC units, trusts, fresh listings). Fetching
                # those costs a full round of per-ticker calls to return nothing, so intersect
                # with the statements directory - one extra call to drop many wasted ones.
                have = {r.get("symbol", "").upper()
                        for r in await client.directory.financial_symbols() if r.get("symbol")}
                out = [s for s in out if s.upper() in have]
            return out

    def _universe_cache_path(self, spec: dict):
        """Cache file for this exact spec - a spec change must not read a stale list."""
        if not self.cache_dir:
            return None
        digest = hashlib.sha256(
            json.dumps(spec, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:16]
        return pathlib.Path(self.cache_dir) / f"universe-{digest}.json"

    def _resolve_universe(self, spec: dict) -> list[str]:
        """Resolved, de-duplicated, sorted symbols - disk-cached, because entities() is called
        on every load and re-screening the whole market each time would be wasteful."""
        ttl_hours = float(spec.get("cache_hours", 24))
        path = self._universe_cache_path(spec)
        now = dt.datetime.now(dt.UTC)
        if path is not None and path.exists():
            try:
                held = json.loads(path.read_text(encoding="utf-8"))
                fetched = dt.datetime.fromisoformat(held["fetched_at"])
                if (now - fetched).total_seconds() < ttl_hours * 3600:
                    return list(held["symbols"])
            except Exception as exc:  # a corrupt cache must not break the load
                warnings.warn(f"ignoring unreadable universe cache {path}: {exc}", stacklevel=2)

        symbols = sorted({str(s).upper() for s in _run(self._afetch_universe(spec)) if s})
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    json.dumps({"fetched_at": now.isoformat(), "symbols": symbols}),
                    encoding="utf-8",
                )
            except OSError as exc:  # a read-only cache dir degrades to re-fetching
                warnings.warn(f"could not write universe cache {path}: {exc}", stacklevel=2)
        return symbols

    def entities(self, universe: str | None = None) -> list[str]:
        """Configured ``tickers`` win when set (explicit beats discovered); otherwise resolve
        the ``universe`` spec against FMP. With neither configured there are no entities."""
        if self._tickers:
            return list(self._tickers)
        if self._universe:
            if not isinstance(self._universe, dict):
                raise ConfigError(
                    "E-FMP-UNIVERSE options.universe must be a mapping of screener options "
                    "(keys: kind ['screener' (default) | 'financial_symbols'], exchanges, "
                    "country, limit, cache_hours, include_etfs, include_funds, "
                    "actively_trading, require_statements), "
                    "e.g. {kind: financial_symbols}; got "
                    f"{type(self._universe).__name__}: {self._universe!r}"
                )
            return self._resolve_universe(dict(self._universe))
        return []

    def capabilities(self) -> Capabilities:
        return Capabilities(
            frequency="annual",
            frequencies=("annual", "quarterly", "daily"),
            provides_meta=True,
            provenance="Financial Modeling Prep via aiofmp",
            pit=True,
        )

    def close(self) -> None:
        pass
