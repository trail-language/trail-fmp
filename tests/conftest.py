"""A fake aiofmp client so the suite runs fully offline.

Mirrors the async surface FmpSource touches: `statements.*`, `company.profile`, and
`chart.historical_price_dividend_adjusted`, as an async context manager. FMP-shaped rows.
"""
import pytest

from trail_fmp.source import FmpSource

_INCOME = {
    "annual": [
        {"date": "2023-12-31", "period": "FY", "acceptedDate": "2024-02-09 16:30:00",
         "filingDate": "2024-02-09", "revenue": 1000.0, "costOfRevenue": 600.0,
         "grossProfit": 400.0, "operatingIncome": 200.0, "netIncome": 120.0, "interestExpense": 20.0,
         "incomeTaxExpense": 30.0, "incomeBeforeTax": 150.0, "epsDiluted": 5.0, "weightedAverageShsOutDil": 24.0,
         "weightedAverageShsOut": 23.0, "ebitda": 240.0, "depreciationAndAmortization": 40.0,
         "sellingGeneralAndAdministrativeExpenses": 100.0},
        {"date": "2022-12-31", "period": "FY", "acceptedDate": "2023-02-10 16:31:00",
         "filingDate": "2023-02-10", "revenue": 900.0, "costOfRevenue": 540.0,
         "grossProfit": 360.0, "operatingIncome": 180.0, "netIncome": 108.0, "interestExpense": 18.0,
         "incomeTaxExpense": 27.0, "incomeBeforeTax": 135.0, "epsDiluted": 4.5, "weightedAverageShsOutDil": 24.0,
         "weightedAverageShsOut": 23.0, "ebitda": 216.0, "depreciationAndAmortization": 36.0,
         "sellingGeneralAndAdministrativeExpenses": 90.0},
    ],
    "quarter": [
        # no acceptedDate: exercises the filingDate fallback
        {"date": "2023-09-30", "period": "Q3", "filingDate": "2023-11-01", "revenue": 260.0, "netIncome": 31.0},
        # neither field: exercises the null-coordinate (coalesced to period-end) path
        {"date": "2023-06-30", "period": "Q2", "revenue": 250.0, "netIncome": 30.0},
    ],
}
_BALANCE = {
    "annual": [
        {"date": "2023-12-31", "totalAssets": 2000.0, "totalStockholdersEquity": 800.0, "totalDebt": 700.0,
         "propertyPlantEquipmentNet": 900.0, "cashAndCashEquivalents": 250.0,
         "cashAndShortTermInvestments": 300.0, "minorityInterest": 40.0, "commonStock": 100.0,
         "goodwill": 400.0},
        {"date": "2022-12-31", "totalAssets": 1800.0, "totalStockholdersEquity": 720.0, "totalDebt": 630.0},
    ],
    "quarter": [{"date": "2023-09-30", "totalAssets": 1950.0}],
}
_CASH = {
    "annual": [
        {"date": "2023-12-31", "operatingCashFlow": 300.0, "capitalExpenditure": -50.0, "freeCashFlow": 250.0,
         "netCashProvidedByInvestingActivities": -120.0, "netCashProvidedByFinancingActivities": -80.0,
         "netChangeInCash": 100.0, "netDividendsPaid": -60.0},
        {"date": "2022-12-31", "operatingCashFlow": 270.0, "capitalExpenditure": -45.0, "freeCashFlow": 225.0},
    ],
    "quarter": [{"date": "2023-09-30", "operatingCashFlow": 80.0, "capitalExpenditure": -12.0, "freeCashFlow": 68.0}],
}
# field placement mirrors the live /stable API: returnOnEquity is in key-metrics, NOT /ratios
_RATIOS = {"annual": [{"date": "2023-12-31", "grossProfitMargin": 0.4, "dividendYield": 0.012,
                       "dividendPerShare": 2.5, "quickRatio": 0.9,
                       "priceToEarningsRatio": 22.0}], "quarter": []}
_METRICS = {"annual": [{"date": "2023-12-31", "marketCap": 5000.0, "returnOnInvestedCapital": 0.12,
                        "returnOnEquity": 0.15, "evToEBITDA": 14.0, "grahamNumber": 95.0,
                        "cashConversionCycle": 30.0}], "quarter": []}
_SCORES = [{"symbol": "AAA", "piotroskiScore": 7.0, "altmanZScore": 3.2}]
_PROFILE = [{"symbol": "AAA", "sector": "Technology", "exchange": "NASDAQ",
             "country": "US", "isActivelyTrading": True, "marketCap": 5000.0}]
_PRICE = [
    {"date": "2023-12-29", "adjClose": 33.0},
    {"date": "2023-06-30", "adjClose": 30.0},
    {"date": "2022-12-30", "adjClose": 28.0},
]


class _Statements:
    async def income_statement(self, symbol, limit=None, period=None):
        return _INCOME[period]

    async def balance_sheet_statement(self, symbol, limit=None, period=None):
        return _BALANCE[period]

    async def cash_flow_statement(self, symbol, limit=None, period=None):
        return _CASH[period]

    async def financial_ratios(self, symbol, limit=None, period=None):
        return _RATIOS[period]

    async def key_metrics(self, symbol, limit=None, period=None):
        return _METRICS[period]

    async def financial_scores(self, symbol):
        return _SCORES


class _Company:
    async def profile(self, symbol):
        return _PROFILE


class _Chart:
    async def historical_price_dividend_adjusted(self, symbol, from_date=None, to_date=None):
        return _PRICE


class _Directory:
    async def financial_symbols(self):
        FakeClient.universe_calls += 1
        # a null symbol and a lowercase one: both must be handled
        return [{"symbol": "BBB"}, {"symbol": "aaa"}, {"symbol": None}]


class _Search:
    """Screener stand-in: per-exchange results that deliberately overlap."""

    _BY_EXCHANGE = {
        "NASDAQ": ["CCC", "AAA"],
        "NYSE": ["AAA", "DDD"],   # AAA is on both -> exercises de-duplication
    }

    async def screener(self, **kwargs):
        FakeClient.universe_calls += 1
        FakeClient.screener_kwargs.append(kwargs)
        return [{"symbol": s} for s in self._BY_EXCHANGE.get(kwargs.get("exchange"), ["ZZZ"])]


class FakeClient:
    universe_calls = 0                  # class-level: _client() returns a fresh instance per call
    screener_kwargs: list[dict] = []

    def __init__(self):
        self.statements = _Statements()
        self.company = _Company()
        self.chart = _Chart()
        self.directory = _Directory()
        self.search = _Search()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


@pytest.fixture
def fmp_source(monkeypatch):
    src = FmpSource({"api_key": "test-key", "tickers": ["AAA"]})
    monkeypatch.setattr(FmpSource, "_client", lambda self: FakeClient())
    return src


@pytest.fixture
def fmp_config(monkeypatch):
    """A single-source Config wired to the fake FMP client (for end-to-end engine runs)."""
    from trail.config import Config, SourceSpec

    monkeypatch.setattr(FmpSource, "_client", lambda self: FakeClient())
    return Config(
        sources={"fmp": SourceSpec("fmp", "fmp", {"api_key": "test", "tickers": ["AAA"]})},
        precedence={"default": ["fmp"]},
    )
