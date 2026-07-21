"""The fmp.* field vocabulary contributed to Trail's active schema.

`SCHEMA_FIELDS` maps dotted trail column -> kind, registered via the `trail.schema` entry
point. Under Approach X the fmp source OWNS its namespace: statement line items + price are
declared here as `fmp.*` (derived from `mapping`), alongside the ratio / key-metric / score
extras. `meta.*` stays shared and is not declared here.

Kinds: dimensionless ratios/margins/yields/turnovers are `ratio` (mean on downsample);
currency amounts, day-counts, and discrete scores are `level` (last); per-share amounts
are `per_share`.
"""
from __future__ import annotations

from trail_fmp.mapping import PRICE_FIELD, STATEMENT_FIELDS, external, kind_of

_RATIO = [
    "gross_margin", "net_margin", "ebit_margin", "ebitda_margin", "operating_margin",
    "pretax_margin", "effective_tax_rate",
    "current_ratio", "quick_ratio", "cash_ratio",
    "debt_to_equity", "debt_to_assets", "financial_leverage", "interest_coverage",
    "asset_turnover", "inventory_turnover", "receivables_turnover", "payables_turnover",
    "pe", "pb", "ps", "price_to_fcf", "peg", "dividend_yield", "payout_ratio",
    "roe", "roa", "roic", "roce", "earnings_yield",
    "ev_to_sales", "ev_to_ebitda", "ev_to_fcf", "fcf_yield",
    "income_quality", "capex_to_revenue", "capex_to_depreciation",
]
_LEVEL = [
    "enterprise_value", "graham_number", "graham_net_net", "invested_capital",
    "working_capital", "dso", "dio", "dpo", "ccc", "piotroski", "altman_z",
]
_PER_SHARE = ["dividend_per_share"]

SCHEMA_FIELDS: dict[str, str] = (
    # statement line items + price, now owned by the fmp.* namespace (Approach X)
    {external(f): kind_of(f) for f in STATEMENT_FIELDS}
    | {external(PRICE_FIELD): kind_of(PRICE_FIELD)}
    # derived ratio / key-metric / score extras
    | {f"fmp.{f}": "ratio" for f in _RATIO}
    | {f"fmp.{f}": "level" for f in _LEVEL}
    | {f"fmp.{f}": "per_share" for f in _PER_SHARE}
)
