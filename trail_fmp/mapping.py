"""Canonical Trail field <- FMP wire-field resolution.

FMP already returns normalized statement line items (no XBRL disambiguation), so each map is
a plain ``canonical -> wire`` lookup grouped by the endpoint that serves it:

- ``STATEMENT_FIELDS`` - income / balance / cash-flow statement line items (dual-frequency).
- ``PROFILE_FIELDS``   - company profile meta (a current snapshot, broadcast to all periods).
- ``fmp.*`` plugin fields from the ratios / key-metrics / financial-scores endpoints.
- ``price.adj_close``  - dividend-adjusted close, sampled at each statement period-end.

Some balance/cash wire names are the standard FMP ``/stable`` spelling; verify against a live
pull with ``-m live`` if a field returns null across the board.
"""
from __future__ import annotations

# canonical field -> (statement, wire field). statement in {income, balance, cash}
STATEMENT_FIELDS: dict[str, tuple[str, str]] = {
    "income.revenue": ("income", "revenue"),
    "income.cogs": ("income", "costOfRevenue"),
    "income.gross_profit": ("income", "grossProfit"),
    "income.operating_income": ("income", "operatingIncome"),
    "income.net_income": ("income", "netIncome"),
    "income.interest_expense": ("income", "interestExpense"),
    "income.income_tax_expense": ("income", "incomeTaxExpense"),
    "income.income_before_tax": ("income", "incomeBeforeTax"),
    "income.eps_diluted": ("income", "epsDiluted"),
    "income.weighted_average_shares_diluted": ("income", "weightedAverageShsOutDil"),
    "balance.total_assets": ("balance", "totalAssets"),
    "balance.current_assets": ("balance", "totalCurrentAssets"),
    "balance.current_liabilities": ("balance", "totalCurrentLiabilities"),
    "balance.total_liabilities": ("balance", "totalLiabilities"),
    "balance.long_term_debt": ("balance", "longTermDebt"),
    "balance.total_debt": ("balance", "totalDebt"),
    "balance.total_equity": ("balance", "totalStockholdersEquity"),
    "balance.retained_earnings": ("balance", "retainedEarnings"),
    "balance.accounts_receivable": ("balance", "netReceivables"),
    "balance.inventory": ("balance", "inventory"),
    "balance.accounts_payable": ("balance", "accountPayables"),
    "cash.cfo": ("cash", "operatingCashFlow"),
    "cash.capex": ("cash", "capitalExpenditure"),
    "cash.free_cash_flow": ("cash", "freeCashFlow"),
    "cash.stock_issued": ("cash", "commonStockIssuance"),
}

# fields reported as a signed magnitude, normalized with abs()
ABS_FIELDS = {"cash.capex"}

# meta from the company profile (a current snapshot, broadcast to every period)
PROFILE_FIELDS: dict[str, str] = {
    "meta.sector": "sector",
    "meta.exchange": "exchange",
    "meta.is_active": "isActivelyTrading",
    "meta.country": "country",  # ISO alpha-2 -> normalized to ISO3 in convert
}
COUNTRY_FIELD = "meta.country"
MARKET_CAP_FIELD = "meta.market_cap"  # from key-metrics per period (marketCap)

PRICE_FIELD = "price.adj_close"  # from the dividend-adjusted EOD chart, sampled at period-end

# fmp.* plugin fields -> (endpoint, wire). endpoint in {ratios, metrics, scores}
RATIO_FIELDS: dict[str, tuple[str, str]] = {
    "fmp.gross_margin": ("ratios", "grossProfitMargin"),
    "fmp.net_margin": ("ratios", "netProfitMargin"),
    "fmp.ebit_margin": ("ratios", "ebitMargin"),
    "fmp.current_ratio": ("ratios", "currentRatio"),
    "fmp.debt_to_equity": ("ratios", "debtToEquityRatio"),
    "fmp.roe": ("metrics", "returnOnEquity"),  # /ratios has no returnOnEquity; it lives in key-metrics
    "fmp.roic": ("metrics", "returnOnInvestedCapital"),
    "fmp.ev_to_sales": ("metrics", "evToSales"),
    "fmp.fcf_yield": ("metrics", "freeCashFlowYield"),
    "fmp.enterprise_value": ("metrics", "enterpriseValue"),
    "fmp.piotroski": ("scores", "piotroskiScore"),
    "fmp.altman_z": ("scores", "altmanZScore"),
}

# every canonical field this source can supply (core + market cap + price + fmp.*)
PROVIDED_FIELDS = (
    set(STATEMENT_FIELDS) | set(PROFILE_FIELDS) | {MARKET_CAP_FIELD, PRICE_FIELD} | set(RATIO_FIELDS)
)


def statements_needed(fields: set[str]) -> set[str]:
    """Which of {income, balance, cash} statements the requested fields require."""
    return {STATEMENT_FIELDS[f][0] for f in fields if f in STATEMENT_FIELDS}


def ratio_endpoints_needed(fields: set[str]) -> set[str]:
    """Which of {ratios, metrics, scores} endpoints the requested fmp.* fields require."""
    return {RATIO_FIELDS[f][0] for f in fields if f in RATIO_FIELDS}
