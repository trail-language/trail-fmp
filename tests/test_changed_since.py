import datetime as dt

import polars as pl

from trail_fmp.source import _FILING_DATE_COL, FmpSource


def _panel():
    t = dt.datetime(2023, 12, 31)
    return pl.DataFrame({
        "entity": ["AAPL", "MSFT", "XOM"],
        "time": [t, t, t],
        "fmp.revenue": [1.0, 2.0, 3.0],
        _FILING_DATE_COL: [dt.datetime(2024, 2, 1), dt.datetime(2024, 1, 15), dt.datetime(2024, 2, 20)],
    })


def test_freshness_token_is_max_filing_date(monkeypatch):
    src = FmpSource({"api_key": "x"})
    monkeypatch.setattr(src, "_filing_dates_panel", _panel)
    assert src.freshness_token() == dt.datetime(2024, 2, 20).isoformat()


def test_changed_since_watermark(monkeypatch):
    src = FmpSource({"api_key": "x"})
    monkeypatch.setattr(src, "_filing_dates_panel", _panel)
    t = dt.datetime(2023, 12, 31)
    # strictly newer than Feb 1: only XOM (Feb 20); AAPL (Feb 1, not >) and MSFT (Jan 15) excluded
    assert src.changed_since(dt.datetime(2024, 2, 1).isoformat()) == {("XOM", t)}
    assert src.changed_since("2020-01-01T00:00:00") == {("AAPL", t), ("MSFT", t), ("XOM", t)}
    assert len(src.changed_since(None)) == 3   # cursor None -> every cell with a filing date


def test_no_coordinate_means_no_changefeed(monkeypatch):
    src = FmpSource({"api_key": "x"})
    monkeypatch.setattr(src, "_filing_dates_panel",
                        lambda: pl.DataFrame({"entity": ["AAPL"], "time": [dt.datetime(2023, 12, 31)]}))
    assert src.changed_since("2020-01-01T00:00:00") is None
    assert src.freshness_token() is None
