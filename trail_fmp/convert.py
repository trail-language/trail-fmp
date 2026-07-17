"""Assemble per-symbol FMP records into a typed Trail ``(entity, time)`` panel."""
from __future__ import annotations

import polars as pl

from trail.source import is_date_col
from trail_fmp import mapping

_META_STR = {"meta.sector", "meta.exchange", "meta.country"}  # Utf8
_META_BOOL = {"meta.is_active"}  # Boolean


def _dtype(field: str):
    if field in _META_STR:
        return pl.Utf8
    if field in _META_BOOL:
        return pl.Boolean
    return pl.Float64


def to_panel(records: list[dict], fields: set[str]) -> pl.DataFrame:
    """Records are ``{entity, time(datetime), <canonical>: value}`` rows keyed by statement
    period-end, optionally carrying reserved ``__date:*`` alignment coordinates (e.g.
    ``__date:filing_date``). Returns a panel restricted to the requested provided fields plus
    any coordinate columns present, typed and sorted."""
    requested = [f for f in sorted(fields) if f in mapping.PROVIDED_FIELDS]
    if not records:
        schema = {"entity": pl.Utf8, "time": pl.Datetime("us")}
        schema.update({f: _dtype(f) for f in requested})
        return pl.DataFrame(schema=schema)

    # infer_schema_length=None scans ALL records: with ragged dicts, default inference reads
    # only the first 100, silently dropping any field whose first value appears later
    df = pl.from_dicts(records, infer_schema_length=None)
    for f in requested:  # a field no symbol carried is still a (null) column
        if f not in df.columns:
            df = df.with_columns(pl.lit(None).alias(f))
    date_cols = [c for c in df.columns if is_date_col(c)]
    casts = [pl.col("time").cast(pl.Datetime("us"))]
    # non-strict: a stray unparseable value nulls that cell instead of aborting the whole batch
    casts += [pl.col(f).cast(_dtype(f), strict=False) for f in requested]
    casts += [pl.col(c).cast(pl.Datetime("us"), strict=False) for c in date_cols]
    return (df.with_columns(casts)
              .select(["entity", "time", *requested, *date_cols])
              .sort(["entity", "time"]))
