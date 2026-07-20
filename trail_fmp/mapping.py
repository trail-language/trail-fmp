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
    "income.weighted_average_shares": ("income", "weightedAverageShsOut"),
    "income.ebitda": ("income", "ebitda"),
    "income.depreciation_amortization": ("income", "depreciationAndAmortization"),
    "income.sga": ("income", "sellingGeneralAndAdministrativeExpenses"),
    "balance.total_assets": ("balance", "totalAssets"),
    "balance.current_assets": ("balance", "totalCurrentAssets"),
    "balance.other_current_assets": ("balance", "otherCurrentAssets"),
    "balance.current_liabilities": ("balance", "totalCurrentLiabilities"),
    "balance.total_liabilities": ("balance", "totalLiabilities"),
    "balance.long_term_debt": ("balance", "longTermDebt"),
    "balance.total_debt": ("balance", "totalDebt"),
    "balance.total_equity": ("balance", "totalStockholdersEquity"),
    "balance.retained_earnings": ("balance", "retainedEarnings"),
    "balance.accounts_receivable": ("balance", "netReceivables"),
    "balance.inventory": ("balance", "inventory"),
    "balance.accounts_payable": ("balance", "accountPayables"),
    "balance.net_fixed_assets": ("balance", "propertyPlantEquipmentNet"),
    "balance.cash_and_equivalents": ("balance", "cashAndCashEquivalents"),
    "balance.cash_and_short_term_investments": ("balance", "cashAndShortTermInvestments"),
    "balance.minority_interest": ("balance", "minorityInterest"),
    "balance.common_stock": ("balance", "commonStock"),
    "balance.goodwill": ("balance", "goodwill"),
    "cash.cfo": ("cash", "operatingCashFlow"),
    "cash.capex": ("cash", "capitalExpenditure"),
    "cash.free_cash_flow": ("cash", "freeCashFlow"),
    "cash.stock_issued": ("cash", "commonStockIssuance"),
    "cash.cfi": ("cash", "netCashProvidedByInvestingActivities"),
    "cash.cff": ("cash", "netCashProvidedByFinancingActivities"),
    "cash.net_change_in_cash": ("cash", "netChangeInCash"),
    "cash.dividends_paid": ("cash", "netDividendsPaid"),
}

# fields reported as a signed cash-outflow magnitude, normalized with abs()
ABS_FIELDS = {"cash.capex", "cash.dividends_paid"}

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

# core fields this source cannot serve (aiofmp has no historical per-share dividends
# method; the use case is covered by fmp.dividend_yield / fmp.dividend_per_share)
UNAVAILABLE_FIELDS = {"price.dividends"}

# fmp.* plugin fields -> (endpoint, wire). endpoint in {ratios, metrics, scores}.
# Wire names verified against live /stable rows (ORCL) 2026-07-17.
RATIO_FIELDS: dict[str, tuple[str, str]] = {
    # margins & profitability (/ratios)
    "fmp.gross_margin": ("ratios", "grossProfitMargin"),
    "fmp.net_margin": ("ratios", "netProfitMargin"),
    "fmp.ebit_margin": ("ratios", "ebitMargin"),
    "fmp.ebitda_margin": ("ratios", "ebitdaMargin"),
    "fmp.operating_margin": ("ratios", "operatingProfitMargin"),
    "fmp.pretax_margin": ("ratios", "pretaxProfitMargin"),
    "fmp.effective_tax_rate": ("ratios", "effectiveTaxRate"),
    # liquidity & leverage (/ratios)
    "fmp.current_ratio": ("ratios", "currentRatio"),
    "fmp.quick_ratio": ("ratios", "quickRatio"),
    "fmp.cash_ratio": ("ratios", "cashRatio"),
    "fmp.debt_to_equity": ("ratios", "debtToEquityRatio"),
    "fmp.debt_to_assets": ("ratios", "debtToAssetsRatio"),
    "fmp.financial_leverage": ("ratios", "financialLeverageRatio"),
    "fmp.interest_coverage": ("ratios", "interestCoverageRatio"),
    # turnover (/ratios)
    "fmp.asset_turnover": ("ratios", "assetTurnover"),
    "fmp.inventory_turnover": ("ratios", "inventoryTurnover"),
    "fmp.receivables_turnover": ("ratios", "receivablesTurnover"),
    "fmp.payables_turnover": ("ratios", "payablesTurnover"),
    # price multiples & dividends (/ratios)
    "fmp.pe": ("ratios", "priceToEarningsRatio"),
    "fmp.pb": ("ratios", "priceToBookRatio"),
    "fmp.ps": ("ratios", "priceToSalesRatio"),
    "fmp.price_to_fcf": ("ratios", "priceToFreeCashFlowRatio"),
    "fmp.peg": ("ratios", "priceToEarningsGrowthRatio"),
    "fmp.dividend_yield": ("ratios", "dividendYield"),
    "fmp.dividend_per_share": ("ratios", "dividendPerShare"),
    "fmp.payout_ratio": ("ratios", "dividendPayoutRatio"),
    # returns & valuation (key-metrics)
    "fmp.roe": ("metrics", "returnOnEquity"),  # /ratios has no returnOnEquity; it lives in key-metrics
    "fmp.roa": ("metrics", "returnOnAssets"),
    "fmp.roic": ("metrics", "returnOnInvestedCapital"),
    "fmp.roce": ("metrics", "returnOnCapitalEmployed"),
    "fmp.earnings_yield": ("metrics", "earningsYield"),
    "fmp.ev_to_sales": ("metrics", "evToSales"),
    "fmp.ev_to_ebitda": ("metrics", "evToEBITDA"),
    "fmp.ev_to_fcf": ("metrics", "evToFreeCashFlow"),
    "fmp.fcf_yield": ("metrics", "freeCashFlowYield"),
    "fmp.enterprise_value": ("metrics", "enterpriseValue"),
    "fmp.graham_number": ("metrics", "grahamNumber"),
    "fmp.graham_net_net": ("metrics", "grahamNetNet"),
    "fmp.invested_capital": ("metrics", "investedCapital"),
    "fmp.working_capital": ("metrics", "workingCapital"),
    "fmp.income_quality": ("metrics", "incomeQuality"),
    "fmp.capex_to_revenue": ("metrics", "capexToRevenue"),
    "fmp.capex_to_depreciation": ("metrics", "capexToDepreciation"),
    # operating cycle (key-metrics)
    "fmp.dso": ("metrics", "daysOfSalesOutstanding"),
    "fmp.dio": ("metrics", "daysOfInventoryOutstanding"),
    "fmp.dpo": ("metrics", "daysOfPayablesOutstanding"),
    "fmp.ccc": ("metrics", "cashConversionCycle"),
    # quality scores (/financial-scores, snapshot)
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


# --- source namespace (Approach X) --------------------------------------------------------------
# Domain data (statement line items + price) is owned by the `fmp` namespace; the ratio/metric/score
# extras are already `fmp.*`; `meta.*` stays shared (it carries `meta.country`, the cross-source bridge
# key, and `meta.market_cap`). Internal resolution keeps the canonical income/balance/cash/price names;
# these translate only at the source boundary (available_fields / load output / describe).
NS = "fmp"


def external(field: str) -> str:
    """Boundary name: `income.revenue` -> `fmp.revenue`, `price.adj_close` -> `fmp.adj_close`;
    `fmp.*` extras and `meta.*` are unchanged."""
    if field.startswith("meta.") or field.startswith(f"{NS}."):
        return field
    return f"{NS}.{field.split('.', 1)[1]}"


_EXT_TO_INT: dict[str, str] = {external(f): f for f in PROVIDED_FIELDS}


def to_internal(field: str) -> str | None:
    """Internal canonical name for an external field, or None if this source does not provide it."""
    return _EXT_TO_INT.get(field)


def kind_of(field: str) -> str:
    """Kind for a provided statement/price (internal) field - the source declares its own kinds under
    Approach X. income->flow (eps per_share, share-counts stock); balance->stock; cash->flow; price->price."""
    domain, leaf = field.split(".", 1)
    if domain == "price":
        return "price"
    if domain == "balance":
        return "stock"
    if domain == "cash":
        return "flow"
    if domain == "income":
        if leaf == "eps_diluted":
            return "per_share"
        if leaf.startswith("weighted_average_shares"):
            return "stock"
        return "flow"
    return "meta"
