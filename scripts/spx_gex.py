"""Self-contained SPX Dealer Gamma Exposure (GEX) & Gamma Weather calculator.

Uses Yahoo Finance (^SPX) public option chains for the next 30 calendar days
and vectorized Black-Scholes gamma (pure NumPy/math, no SciPy required).
"""

from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import yfinance as yf

from common import safe_round, write_json_atomic

SQRT_2PI = math.sqrt(2.0 * math.pi)
YEAR_SECONDS = 365.25 * 86400.0
MIN_T_YEARS = 1.0 / (365.25 * 24.0)  # floor at 1 hour

# Standard SPX pricing assumptions (risk-free rate & dividend yield)
DEFAULT_RATE = 0.043
DEFAULT_DIV_YIELD = 0.013

WEATHER_META: Dict[str, Dict[str, str]] = {
    "clear": {
        "en": "Clear",
        "zh": "晴 · 正GEX压制",
        "regime": "damping",
        "regime_zh": "压制波动",
        "level": "green",
        "desc": "正 Gamma 且远离翻转点，做市商高抛低吸对冲压制波动，行情偏稳。",
    },
    "fair": {
        "en": "Fair",
        "zh": "多云 · 温和正GEX",
        "regime": "damping",
        "regime_zh": "温和压制",
        "level": "green",
        "desc": "正 Gamma 但距翻转点较近（1%–3%），压制效果可能随回撤减弱。",
    },
    "unsettled": {
        "en": "Unsettled",
        "zh": "多变 · 临界翻转",
        "regime": "neutral",
        "regime_zh": "临界变盘",
        "level": "yellow",
        "desc": "现价紧贴 Gamma Flip（±1% 内），正负 Gamma 随时可能切换。",
    },
    "showers": {
        "en": "Showers",
        "zh": "阵雨 · 负GEX放大",
        "regime": "amplifying",
        "regime_zh": "放大波动",
        "level": "yellow",
        "desc": "负 Gamma 但距翻转点较近（≤3%），波动放大但反弹仍可回到正区间。",
    },
    "storm": {
        "en": "Storm",
        "zh": "雷暴 · 深度负GEX",
        "regime": "amplifying",
        "regime_zh": "强放大模式",
        "level": "red",
        "desc": "深度负 Gamma 且远离翻转点，做市商追涨杀跌对冲显著放大双向振幅。",
    },
}


def _norm_cdf(x: np.ndarray) -> np.ndarray:
    """Vectorized standard normal CDF using Python math.erf (no SciPy required)."""
    inv_sqrt2 = 1.0 / math.sqrt(2.0)
    return 0.5 * (1.0 + np.fromiter((math.erf(v * inv_sqrt2) for v in x), dtype=float, count=len(x)))


def _bs_gamma(
    spot: float,
    strikes: np.ndarray,
    years: np.ndarray,
    iv: np.ndarray,
    rate: float = DEFAULT_RATE,
    div_yield: float = DEFAULT_DIV_YIELD,
) -> np.ndarray:
    """Vectorized Black-Scholes gamma."""
    sqrt_t = np.sqrt(years)
    d1 = (np.log(spot / strikes) + (rate - div_yield + 0.5 * iv * iv) * years) / (iv * sqrt_t)
    pdf = np.exp(-0.5 * d1 * d1) / SQRT_2PI
    return np.exp(-div_yield * years) * pdf / (spot * iv * sqrt_t)


def _bs_delta(
    spot: float,
    strikes: np.ndarray,
    years: np.ndarray,
    iv: np.ndarray,
    is_put: np.ndarray,
    rate: float = DEFAULT_RATE,
    div_yield: float = DEFAULT_DIV_YIELD,
) -> np.ndarray:
    """Vectorized Black-Scholes delta (calls positive, puts negative)."""
    sqrt_t = np.sqrt(years)
    d1 = (np.log(spot / strikes) + (rate - div_yield + 0.5 * iv * iv) * years) / (iv * sqrt_t)
    cdf = _norm_cdf(d1)
    disc_q = np.exp(-div_yield * years)
    return np.where(is_put, disc_q * (cdf - 1.0), disc_q * cdf)


def _find_gamma_flip(
    spot: float,
    strikes: np.ndarray,
    years: np.ndarray,
    iv: np.ndarray,
    oi: np.ndarray,
    sign: np.ndarray,
    grid_points: int = 401,
    min_share: float = 0.01,
) -> Optional[float]:
    """Sweep hypothetical spot across +/-25% and find the meaningful zero crossing nearest spot."""
    grid = np.linspace(spot * 0.75, spot * 1.25, grid_points)
    curve = np.empty(grid_points, dtype=float)
    for i, s in enumerate(grid):
        g = _bs_gamma(float(s), strikes, years, iv)
        curve[i] = float(np.sum(sign * g * oi * 100.0 * s))

    # Light Gaussian smoothing (sigma ~ 0.75% of spot) removes razor-thin single-strike
    # 0DTE gamma needles while preserving the true structural regime flip.
    radius = 18
    kx = np.arange(-radius, radius + 1, dtype=float)
    kernel = np.exp(-0.5 * (kx / 6.0) ** 2)
    kernel /= kernel.sum()
    smooth = np.convolve(np.pad(curve, radius, mode="edge"), kernel, mode="valid")

    peak = float(np.max(np.abs(smooth)))
    if peak <= 0:
        return None
    threshold = peak * min_share

    crossings: List[float] = []
    for i in range(grid_points - 1):
        a, b = smooth[i], smooth[i + 1]
        if a * b >= 0:
            continue
        left_window = smooth[max(0, i - 6) : i + 1]
        right_window = smooth[i + 1 : min(grid_points, i + 8)]
        if np.max(np.abs(left_window)) < threshold or np.max(np.abs(right_window)) < threshold:
            continue
        # For a true structural flip from negative to positive (or vice versa),
        # require the sign to persist past the crossing rather than immediately reverting.
        if np.mean(left_window) * np.mean(right_window) >= 0:
            continue
        frac = abs(a) / (abs(a) + abs(b))
        crossings.append(float(grid[i] + frac * (grid[i + 1] - grid[i])))

    if not crossings:
        for i in range(grid_points - 1):
            a, b = smooth[i], smooth[i + 1]
            if a * b < 0:
                frac = abs(a) / (abs(a) + abs(b))
                crossings.append(float(grid[i] + frac * (grid[i + 1] - grid[i])))

    if not crossings:
        return None
    return min(crossings, key=lambda x: abs(x - spot))


def _classify_weather(net_gex: float, spot: float, gamma_flip: Optional[float]) -> str:
    dist_pct = abs((spot - gamma_flip) / spot * 100.0) if (gamma_flip and spot > 0) else None
    if net_gex >= 0:
        if dist_pct is None or dist_pct > 3.0:
            return "clear"
        if dist_pct >= 1.0:
            return "fair"
        return "unsettled"
    else:
        if dist_pct is not None and dist_pct < 1.0:
            return "unsettled"
        if dist_pct is not None and dist_pct <= 3.0:
            return "showers"
        return "storm"


def fetch_spx_gamma_weather(
    horizon_days: int = 30,
    prev_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fetch ^SPX option chains and compute Gamma Weather summary payload."""
    now_utc = dt.datetime.now(dt.timezone.utc)
    today = now_utc.date()

    ticker = yf.Ticker("^SPX")
    hist = ticker.history(period="5d")
    if hist is None or hist.empty or "Close" not in hist:
        raise RuntimeError("Failed to fetch ^SPX spot price from Yahoo Finance")
    close_s = hist["Close"].dropna()
    spot = float(close_s.iloc[-1])
    trade_date = pd.Timestamp(close_s.index[-1]).strftime("%Y-%m-%d")

    all_exps = list(ticker.options or [])
    exps = [e for e in all_exps if 0 <= (dt.date.fromisoformat(e) - today).days <= horizon_days]
    if not exps:
        raise RuntimeError("No ^SPX option expiries found within horizon")

    frames: List[pd.DataFrame] = []
    used_exps: List[str] = []
    for e in exps:
        try:
            chain = ticker.option_chain(e)
        except Exception:
            continue
        added = False
        for side, df_side in (("call", chain.calls), ("put", chain.puts)):
            if df_side is None or df_side.empty:
                continue
            cols = [c for c in ("contractSymbol", "strike", "openInterest", "impliedVolatility") if c in df_side.columns]
            sub = df_side[cols].copy()
            sub["option_type"] = side
            sub["expiry"] = e
            frames.append(sub)
            added = True
        if added:
            used_exps.append(e)

    if not frames:
        raise RuntimeError("Failed to fetch any ^SPX option chain rows")

    df = pd.concat(frames, ignore_index=True)
    df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
    df["openInterest"] = pd.to_numeric(df["openInterest"], errors="coerce").fillna(0.0)
    df["iv"] = pd.to_numeric(df["impliedVolatility"], errors="coerce")

    # Repair Yahoo placeholder IVs (e.g. 1e-5 on ITM contracts) via put-call parity + strike interpolation
    bad_iv = (df["iv"] <= 0.005) | (df["iv"] >= 3.0) | df["iv"].isna()
    df.loc[bad_iv, "iv"] = np.nan
    pair_iv = df.groupby(["expiry", "strike"])["iv"].transform("mean")
    df["iv"] = df["iv"].fillna(pair_iv)
    df = df.sort_values(["expiry", "strike"])
    df["iv"] = df.groupby("expiry")["iv"].transform(lambda s: s.interpolate(method="linear").bfill().ffill())

    # AM-settled monthly SPX (contractSymbol starts with "SPX" + digit) settles 09:30 NY (14:30 UTC)
    # PM-settled SPXW settles 16:00 NY (21:00 UTC)
    if "contractSymbol" in df.columns:
        is_am = df["contractSymbol"].astype(str).str.match(r"^SPX\d")
    else:
        is_am = pd.Series(False, index=df.index)
    exp_base = pd.to_datetime(df["expiry"]).dt.tz_localize("UTC")
    exp_dt = exp_base + pd.to_timedelta(np.where(is_am, 14.5, 21.0), unit="h")
    years = np.maximum((exp_dt - now_utc).dt.total_seconds().to_numpy() / YEAR_SECONDS, MIN_T_YEARS)

    valid = (df["openInterest"] > 0) & df["iv"].notna() & (df["iv"] > 0.005) & df["strike"].notna() & (df["strike"] > 0)
    if not valid.any():
        raise RuntimeError("No valid ^SPX option contracts after IV cleaning")

    strikes = df.loc[valid, "strike"].to_numpy(dtype=float)
    iv = df.loc[valid, "iv"].to_numpy(dtype=float)
    oi = df.loc[valid, "openInterest"].to_numpy(dtype=float)
    years_v = years[valid.to_numpy()]
    is_put = (df.loc[valid, "option_type"] == "put").to_numpy()
    sign = np.where(is_put, -1.0, 1.0)

    gamma = _bs_gamma(spot, strikes, years_v, iv)
    delta = _bs_delta(spot, strikes, years_v, iv, is_put)
    # Per 1-point move (GammaGrid unit) & per 1% move (SqueezeMetrics / Nomura unit)
    net_gex_1pt = float(np.sum(sign * gamma * oi * 100.0 * spot))
    net_gex_1pct = net_gex_1pt * (spot * 0.01)
    # Net DEX: delta * OI * 100 * S (calls positive, puts negative — no dealer sign)
    net_dex_usd = float(np.sum(delta * oi * 100.0 * spot))

    # Dynamic wall window: 2x widest ATM expected move across horizon, floored at 5%
    reaches: List[float] = []
    for e, grp in df[valid].groupby("expiry"):
        idx = (grp["strike"] - spot).abs().idxmin()
        s_atm = float(grp.loc[idx, "iv"])
        t_e = max(((pd.Timestamp(e, tz="UTC") + pd.Timedelta(hours=21)) - now_utc).total_seconds() / YEAR_SECONDS, 0.0)
        if t_e > 0:
            reaches.append(s_atm * math.sqrt(t_e))
    wall_win = max(2.0 * max(reaches) if reaches else 0.05, 0.05)

    calls_in_win = df[(df["option_type"] == "call") & (df["strike"] >= spot) & (df["strike"] <= spot * (1.0 + wall_win))]
    puts_in_win = df[(df["option_type"] == "put") & (df["strike"] <= spot) & (df["strike"] >= spot * (1.0 - wall_win))]
    call_wall = float(calls_in_win.groupby("strike")["openInterest"].sum().idxmax()) if not calls_in_win.empty else None
    put_wall = float(puts_in_win.groupby("strike")["openInterest"].sum().idxmax()) if not puts_in_win.empty else None

    gamma_flip = _find_gamma_flip(spot, strikes, years_v, iv, oi, sign)
    flip_dist_pct = ((spot - gamma_flip) / spot * 100.0) if (gamma_flip is not None and spot > 0) else None

    weather_code = _classify_weather(net_gex_1pt, spot, gamma_flip)
    meta = WEATHER_META[weather_code]

    # Actual span in days to the farthest expiry included
    max_exp_days = max((dt.date.fromisoformat(e) - today).days for e in used_exps)

    # Track previous snapshot delta when an earlier snapshot exists
    prev_out: Optional[Dict[str, Any]] = None
    now_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    if prev_snapshot and prev_snapshot.get("updated_at") and prev_snapshot.get("weather_code"):
        # Only rotate into prev if it's from a different date or different weather/flip
        prev_ts = str(prev_snapshot.get("updated_at"))
        if prev_ts[:10] != now_str[:10] or prev_snapshot.get("weather_code") != weather_code:
            prev_out = {
                "updated_at": prev_ts,
                "weather_code": prev_snapshot.get("weather_code"),
                "weather_en": prev_snapshot.get("weather_en"),
                "gamma_flip": prev_snapshot.get("gamma_flip"),
                "net_gex_1pt_m": prev_snapshot.get("net_gex_1pt_m"),
                "net_dex_b": prev_snapshot.get("net_dex_b"),
            }
        elif prev_snapshot.get("prev"):
            # Preserve the prior comparison anchor within the same day
            prev_out = prev_snapshot.get("prev")

    return {
        "ticker": "SPX",
        "date": trade_date,
        "updated_at": now_str,
        "horizon_days": max_exp_days,
        "expiries_count": len(used_exps),
        "price": safe_round(spot, 2),
        "call_wall": safe_round(call_wall, 2),
        "put_wall": safe_round(put_wall, 2),
        "gamma_flip": safe_round(gamma_flip, 2),
        "flip_dist_pct": safe_round(flip_dist_pct, 2),
        "net_gex_1pt_m": safe_round(net_gex_1pt / 1e6, 2),
        "net_gex_1pct_b": safe_round(net_gex_1pct / 1e9, 2),
        "net_dex_b": safe_round(net_dex_usd / 1e9, 2),
        "weather_code": weather_code,
        "weather_en": meta["en"],
        "weather_zh": meta["zh"],
        "regime": meta["regime"],
        "regime_zh": meta["regime_zh"],
        "level": meta["level"],
        "description": meta["desc"],
        "prev": prev_out,
    }


def load_gex_history(history_path: Path) -> List[Dict[str, Any]]:
    """Load persisted daily SPX GEX/DEX history rows."""
    if not history_path.exists():
        return []
    try:
        raw = json.loads(history_path.read_text(encoding="utf-8"))
        rows = raw.get("records", raw) if isinstance(raw, dict) else raw
        if isinstance(rows, list):
            return [r for r in rows if isinstance(r, dict) and r.get("date")]
    except Exception:
        pass
    return []


def update_gex_history(
    history_path: Path,
    snapshot: Optional[Dict[str, Any]],
    max_rows: int = 365,
) -> List[Dict[str, Any]]:
    """Upsert today's US trading-day GEX/DEX record into history_path and return sorted rows."""
    rows = load_gex_history(history_path)
    by_date: Dict[str, Dict[str, Any]] = {str(r["date"]): r for r in rows}

    if snapshot and snapshot.get("price") is not None:
        d_key = str(snapshot.get("date") or str(snapshot.get("updated_at", ""))[:10])
        if len(d_key) == 10:
            by_date[d_key] = {
                "date": d_key,
                "price": snapshot.get("price"),
                "net_gex_1pt_m": snapshot.get("net_gex_1pt_m"),
                "net_gex_1pct_b": snapshot.get("net_gex_1pct_b"),
                "net_dex_b": snapshot.get("net_dex_b"),
                "gamma_flip": snapshot.get("gamma_flip"),
                "call_wall": snapshot.get("call_wall"),
                "put_wall": snapshot.get("put_wall"),
                "weather_code": snapshot.get("weather_code"),
                "weather_en": snapshot.get("weather_en"),
                "level": snapshot.get("level"),
                "updated_at": snapshot.get("updated_at"),
            }

    ordered = [by_date[k] for k in sorted(by_date.keys())][-max_rows:]
    write_json_atomic(
        history_path,
        {
            "ticker": "SPX",
            "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "count": len(ordered),
            "records": ordered,
        },
    )
    return ordered


if __name__ == "__main__":
    res = fetch_spx_gamma_weather()
    print(json.dumps(res, ensure_ascii=False, indent=2))
