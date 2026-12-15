"""Shared utilities for fetching macro/market series and computing statistics."""

from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import requests
import yfinance as yf

FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; USMacroDashboard/1.0; +https://github.com)"
}


def fetch_fred_series(
    series_id: str,
    start_date: str = "2021-01-01",
    retries: int = 3,
    timeout: int = 25,
) -> pd.Series:
    """Fetch a FRED series via public CSV endpoint without requiring an API key."""
    url = FRED_CSV_URL.format(series_id=series_id)
    last_err: Optional[Exception] = None

    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
            resp.raise_for_status()
            df = pd.read_csv(io.StringIO(resp.text))
            if df.shape[1] < 2:
                raise ValueError(f"Unexpected CSV columns for {series_id}: {df.columns.tolist()}")
            # Use positional columns because FRED headers may be DATE or observation_date
            dates = pd.to_datetime(df.iloc[:, 0], errors="coerce")
            vals = pd.to_numeric(df.iloc[:, 1], errors="coerce")
            s = pd.Series(vals.values, index=dates, name=series_id).dropna()
            s = s[~s.index.duplicated(keep="last")].sort_index()
            if start_date:
                s = s[s.index >= pd.Timestamp(start_date)]
            return s
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(1.5 * attempt)

    raise RuntimeError(f"Failed to fetch FRED series {series_id}: {last_err}")


def fetch_yf_close(
    symbol: str,
    period: str = "4y",
    retries: int = 3,
) -> pd.Series:
    """Fetch daily Close series from Yahoo Finance using Ticker.history."""
    last_err: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            hist = yf.Ticker(symbol).history(period=period, auto_adjust=False)
            if hist is None or hist.empty or "Close" not in hist.columns:
                raise ValueError(f"Empty history returned for {symbol}")
            s = pd.to_numeric(hist["Close"], errors="coerce").dropna()
            # Strip timezone to normalize to date-only index
            idx = pd.to_datetime(s.index).tz_localize(None).normalize()
            s = pd.Series(s.values, index=idx, name=symbol)
            s = s[~s.index.duplicated(keep="last")].sort_index()
            return s
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(1.5 * attempt)

    raise RuntimeError(f"Failed to fetch Yahoo Finance symbol {symbol}: {last_err}")


def percentile_rank(series: pd.Series, window_days: int = 756) -> Optional[float]:
    """Return 0-100 percentile rank of latest value within the trailing window."""
    clean = series.dropna()
    if clean.empty:
        return None
    tail = clean.iloc[-window_days:] if len(clean) > window_days else clean
    latest = tail.iloc[-1]
    pct = float((tail <= latest).mean() * 100.0)
    return round(pct, 1)


def safe_round(val: Any, digits: int = 2) -> Optional[float]:
    if val is None or pd.isna(val):
        return None
    return round(float(val), digits)


def write_json_atomic(path: Path, payload: Dict[str, Any]) -> None:
    """Write JSON atomically so partial writes never corrupt docs/data."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)
