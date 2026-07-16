"""The fmp.* field vocabulary contributed to Trail's active schema.

`SCHEMA_FIELDS` maps dotted trail column -> kind, registered via the `trail.schema` entry
point. These are the ratio / key-metric / financial-score fields FMP derives (the plain
statement line items map onto Trail's core income.*/balance.*/cash.* and need no plugin).
"""
from __future__ import annotations

# fmp.* column -> kind. Margins/ratios/yields are `ratio`; a currency level is `level`;
# the discrete quality scores are `level` (point-in-time counts, aligned by last).
SCHEMA_FIELDS: dict[str, str] = {
    "fmp.gross_margin": "ratio",
    "fmp.net_margin": "ratio",
    "fmp.ebit_margin": "ratio",
    "fmp.current_ratio": "ratio",
    "fmp.debt_to_equity": "ratio",
    "fmp.roe": "ratio",
    "fmp.roic": "ratio",
    "fmp.ev_to_sales": "ratio",
    "fmp.fcf_yield": "ratio",
    "fmp.enterprise_value": "level",
    "fmp.piotroski": "level",
    "fmp.altman_z": "level",
}
