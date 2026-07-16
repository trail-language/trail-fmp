# trail-fmp

Financial Modeling Prep data source for [Trail](https://github.com/trail-language), via the
[`aiofmp`](https://pypi.org/project/aiofmp/) async client.

FMP returns already-normalized statement line items, so `trail-fmp` maps them directly onto
Trail's canonical schema and serves them at **both annual and quarterly** frequency - use the
frequency prefix to pick, or reference bare fields for the annual default:

```trail
model growth at quarterly {
  export rev_ttm = ttm(quarterly.income.revenue)
  export roe     = fmp.roe
  export pe      = daily.price.adj_close / annual.income.eps_diluted
}
```

## Provides

- **Statements** (annual + quarterly): `income.*`, `balance.*`, `cash.*`.
- **Meta**: `meta.sector`, `meta.exchange`, `meta.market_cap`, `meta.is_active`, and
  `meta.country` (normalized to ISO3, so it bridges to country-keyed sources like GMD).
- **Price**: `price.adj_close` (dividend-adjusted, sampled at each period-end).
- **`fmp.*`** ratios / metrics / scores: `fmp.roe`, `fmp.roic`, `fmp.gross_margin`,
  `fmp.net_margin`, `fmp.current_ratio`, `fmp.debt_to_equity`, `fmp.ev_to_sales`,
  `fmp.fcf_yield`, `fmp.enterprise_value`, `fmp.piotroski`, `fmp.altman_z`.

## Configure

```yaml
# trail.yaml
sources:
  fmp:
    driver: fmp
    options:
      api_key: ${FMP_API_KEY}     # or set the FMP_API_KEY environment variable
      tickers: [AAPL, MSFT]        # or let a model's universe scope the fetch
      cached: true                 # optional: aiofmp's Parquet cache
      limit: 20                    # periods fetched per statement
precedence:
  default: [fmp]
```

An API key is required (`options.api_key` or `FMP_API_KEY`), else `E-FMP-KEY`.

## Notes

- `meta.*` and the `fmp.*` scores are current snapshots broadcast onto each period.
- Some balance/cash-flow wire names follow the standard FMP `/stable` spelling; if a field
  returns null across the board, verify it against a live pull (`pytest -m live`).
