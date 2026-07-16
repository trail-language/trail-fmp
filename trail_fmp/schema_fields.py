"""The fmp.* field vocabulary contributed to Trail's active schema.

`SCHEMA_FIELDS` maps dotted trail column -> kind, registered via the `trail.schema` entry
point. These are the ratio / key-metric / financial-score fields FMP derives (plain
statement line items map onto Trail's core income.*/balance.*/cash.* and need no plugin).

Kinds: dimensionless ratios/margins/yields/turnovers are `ratio` (mean on downsample);
currency amounts, day-counts, and discrete scores are `level` (last); per-share amounts
are `per_share`.
"""
from __future__ import annotations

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
    {f"fmp.{f}": "ratio" for f in _RATIO}
    | {f"fmp.{f}": "level" for f in _LEVEL}
    | {f"fmp.{f}": "per_share" for f in _PER_SHARE}
)
