"""Module 01: US Macro Liquidity data pipeline -> docs/data/liquidity.json."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from common import fetch_fred_series, fetch_yf_close, percentile_rank, safe_round, write_json_atomic
from spx_gex import fetch_spx_gamma_weather, update_gex_history

ROOT = Path(__file__).resolve().parent.parent
OUT_FILE = ROOT / "docs" / "data" / "liquidity.json"
GEX_HIST_FILE = ROOT / "docs" / "data" / "gex_history.json"


def _fetch_optional(fn, label: str, warnings: List[str], **kwargs) -> pd.Series:
    try:
        return fn(**kwargs)
    except Exception as exc:
        warnings.append(f"{label}: {exc}")
        return pd.Series(dtype="float64", name=label)


def compute_liquidity_payload(
    raw: Dict[str, pd.Series],
    warnings: Optional[List[str]] = None,
    lookback_days: int = 760,
    gamma_weather: Optional[Dict[str, Any]] = None,
    gamma_history: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Align series, compute Fed Net Liquidity, regime, and alert rules."""
    warnings = warnings or []

    # Build unified business-day index covering available data
    non_empty = [s for s in raw.values() if s is not None and not s.empty]
    if not non_empty:
        raise RuntimeError("No data series were successfully fetched.")

    min_date = min(s.index.min() for s in non_empty)
    max_date = max(s.index.max() for s in non_empty)
    bday_idx = pd.date_range(start=min_date, end=max_date, freq="B")

    df = pd.DataFrame(index=bday_idx)
    for key, s in raw.items():
        if s is not None and not s.empty:
            df[key] = s.reindex(bday_idx).ffill()
        else:
            df[key] = pd.NA

    # Unit conversions:
    # WALCL (Millions -> Trillions), WTREGEN (Millions -> Trillions), RRPONTSYD (Billions -> Trillions)
    df["walcl_t"] = pd.to_numeric(df["WALCL"], errors="coerce") / 1e6
    df["tga_t"] = pd.to_numeric(df["WTREGEN"], errors="coerce") / 1e6
    df["rrp_t"] = pd.to_numeric(df["RRPONTSYD"], errors="coerce") / 1e3
    df["reserves_t"] = pd.to_numeric(df["WRESBAL"], errors="coerce") / 1e6
    df["net_liq_t"] = df["walcl_t"] - df["tga_t"] - df["rrp_t"]

    # Credit & money market spreads (Percent -> bps)
    df["hy_oas_bp"] = pd.to_numeric(df["BAMLH0A0HYM2"], errors="coerce") * 100.0
    df["sofr_iorb_bp"] = (
        pd.to_numeric(df["SOFR"], errors="coerce") - pd.to_numeric(df["IORB"], errors="coerce")
    ) * 100.0
    df["sofr_upper_bp"] = (
        pd.to_numeric(df["SOFR"], errors="coerce") - pd.to_numeric(df["DFEDTARU"], errors="coerce")
    ) * 100.0
    df["tips10_pct"] = pd.to_numeric(df["DFII10"], errors="coerce")
    df["nfci"] = pd.to_numeric(df["NFCI"], errors="coerce")

    # Market series
    df["sp500"] = pd.to_numeric(df["SP500"], errors="coerce")
    df["dxy"] = pd.to_numeric(df["DXY"], errors="coerce")
    df["move"] = pd.to_numeric(df["MOVE"], errors="coerce")
    df["vix"] = pd.to_numeric(df["VIX"], errors="coerce")
    df["vix3m"] = pd.to_numeric(df["VIX3M"], errors="coerce")
    df["vix_ratio"] = df["vix"] / df["vix3m"]

    # Keep rows where core net liquidity exists and trim to recent ~3Y for lightweight frontend JSON
    valid = df.dropna(subset=["net_liq_t"]).tail(lookback_days)
    if valid.empty:
        raise RuntimeError("Net liquidity series is empty after alignment.")

    def latest_val(col: str) -> Optional[float]:
        s = valid[col].dropna()
        return None if s.empty else float(s.iloc[-1])

    def delta_val(col: str, periods: int = 20, pct: bool = False) -> Optional[float]:
        s = valid[col].dropna()
        if len(s) <= periods:
            return None
        now_v = float(s.iloc[-1])
        prev_v = float(s.iloc[-1 - periods])
        if pct:
            return None if prev_v == 0 else (now_v - prev_v) / abs(prev_v) * 100.0
        return now_v - prev_v

    nl_now = latest_val("net_liq_t")
    nl_4w_pct = delta_val("net_liq_t", periods=20, pct=True)
    nl_13w_pct = delta_val("net_liq_t", periods=65, pct=True)
    hy_now = latest_val("hy_oas_bp")
    hy_20d_chg = delta_val("hy_oas_bp", periods=20, pct=False)
    sofr_now = latest_val("sofr_iorb_bp")
    sofr_upper_now = latest_val("sofr_upper_bp")
    tips_now = latest_val("tips10_pct")
    dxy_now = latest_val("dxy")
    move_now = latest_val("move")
    vix_ratio_now = latest_val("vix_ratio")
    nfci_now = latest_val("nfci")
    reserves_now = latest_val("reserves_t")

    # Alert rules evaluation
    alerts: List[Dict[str, Any]] = []

    def add_alert(name: str, rule: str, val_str: str, level: str) -> None:
        alerts.append({"name": name, "rule": rule, "value": val_str, "level": level})

    # Rule 1: Net Liquidity 4W change
    if nl_4w_pct is not None:
        lvl = "red" if nl_4w_pct < -2.5 else ("yellow" if nl_4w_pct < -1.0 else "green")
        add_alert("美联储净流动性 4周变化", "4周跌幅 > 2.5%", f"{nl_4w_pct:+.2f}%", lvl)
    else:
        add_alert("美联储净流动性 4周变化", "4周跌幅 > 2.5%", "N/A", "green")

    # Rule 2: SOFR - IORB
    if sofr_now is not None:
        lvl = "red" if sofr_now > 5.0 else ("yellow" if sofr_now > 0.0 else "green")
        add_alert("短端回购压力 (SOFR - IORB)", "利差 > +5 bp", f"{sofr_now:+.1f} bp", lvl)
    else:
        add_alert("短端回购压力 (SOFR - IORB)", "利差 > +5 bp", "N/A", "green")

    # Rule 2b: SOFR vs Fed Funds Upper Target (Corridor Ceiling)
    if sofr_upper_now is not None:
        lvl = "red" if sofr_upper_now > 0.0 else ("yellow" if sofr_upper_now > -3.0 else "green")
        add_alert("利率走廊突破 (SOFR - 目标上限)", "击穿上限 > 0 bp", f"{sofr_upper_now:+.1f} bp", lvl)
    else:
        add_alert("利率走廊突破 (SOFR - 目标上限)", "击穿上限 > 0 bp", "N/A", "green")

    # Rule 3: HY OAS
    if hy_now is not None:
        chg_str = f" ({hy_20d_chg:+.0f})" if hy_20d_chg is not None else ""
        lvl = (
            "red"
            if (hy_now > 450 or (hy_20d_chg is not None and hy_20d_chg > 60))
            else ("yellow" if (hy_now > 380 or (hy_20d_chg is not None and hy_20d_chg > 30)) else "green")
        )
        add_alert("高收益债信用利差 (HY OAS)", "> 450 bp 或 20日飙升 > 60 bp", f"{hy_now:.0f} bp{chg_str}", lvl)
    else:
        add_alert("高收益债信用利差 (HY OAS)", "> 450 bp 或 20日飙升 > 60 bp", "N/A", "green")

    # Rule 4: MOVE Index
    if move_now is not None:
        lvl = "red" if move_now > 120 else ("yellow" if move_now > 105 else "green")
        add_alert("美债波动率 (MOVE)", "突破 > 120", f"{move_now:.1f}", lvl)
    else:
        add_alert("美债波动率 (MOVE)", "突破 > 120", "N/A", "green")

    # Rule 5: VIX / VIX3M term structure
    if vix_ratio_now is not None:
        lvl = "red" if vix_ratio_now > 1.0 else ("yellow" if vix_ratio_now > 0.95 else "green")
        add_alert("VIX 期限结构 (VIX / VIX3M)", "倒挂 > 1.00", f"{vix_ratio_now:.2f}", lvl)
    else:
        add_alert("VIX 期限结构 (VIX / VIX3M)", "倒挂 > 1.00", "N/A", "green")

    red_count = sum(1 for a in alerts if a["level"] == "red")
    yellow_count = sum(1 for a in alerts if a["level"] == "yellow")

    if red_count >= 2:
        regime = {
            "code": "stress",
            "label": "流动性冲击 · 去杠杆预警",
            "short": "红灯 · 冲击",
            "level": "red",
            "summary": "多项流动性红线触发，市场面临抵押品收紧或信用去杠杆压力，建议现金/短债防御。",
        }
    elif red_count == 1 or yellow_count >= 2:
        regime = {
            "code": "tight",
            "label": "边际收紧 / 警惕背离",
            "short": "黄灯 · 警惕",
            "level": "yellow",
            "summary": "部分流动性指标边际转紧，建议控制杠杆，向盈利确定性高的优质大盘集中。",
        }
    else:
        regime = {
            "code": "normal",
            "label": "流动性顺风 · Risk-On",
            "short": "绿灯 · 顺风",
            "level": "green",
            "summary": "基础流动性与信用利差整体温和，货币市场资金充裕，适合标配或超配风险资产。",
        }

    if gamma_weather:
        gw_flip = gamma_weather.get("gamma_flip")
        gw_gex = gamma_weather.get("net_gex_1pt_m")
        gw_en = gamma_weather.get("weather_en", "--")
        flip_s = f"Flip {gw_flip:,.0f}" if gw_flip is not None else "Flip N/A"
        gex_s = f"{gw_gex:+.0f}M" if gw_gex is not None else "N/A"
        add_alert(
            "标普做市商 Gamma 结构 (SPX GEX)",
            "深度负GEX (Storm) / 跌破 Flip > 3%",
            f"{gw_en} · {flip_s} ({gex_s})",
            gamma_weather.get("level", "green"),
        )

    def to_list(col: str, digits: int = 2) -> List[Optional[float]]:
        return [safe_round(v, digits) for v in valid[col].tolist()]

    return {
        "module": "liquidity",
        "title": "美股宏观流动性",
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "latest_date": valid.index[-1].strftime("%Y-%m-%d"),
        "regime": regime,
        "gamma_weather": gamma_weather,
        "gamma_history": gamma_history or [],
        "kpis": {
            "net_liq_t": safe_round(nl_now, 3),
            "net_liq_4w_pct": safe_round(nl_4w_pct, 2),
            "net_liq_13w_pct": safe_round(nl_13w_pct, 2),
            "net_liq_pct_rank": percentile_rank(df["net_liq_t"]),
            "walcl_t": safe_round(latest_val("walcl_t"), 3),
            "tga_t": safe_round(latest_val("tga_t"), 3),
            "rrp_t": safe_round(latest_val("rrp_t"), 3),
            "reserves_t": safe_round(reserves_now, 3),
            "hy_oas_bp": safe_round(hy_now, 0),
            "hy_oas_20d_chg": safe_round(hy_20d_chg, 0),
            "sofr_iorb_bp": safe_round(sofr_now, 1),
            "sofr_upper_bp": safe_round(sofr_upper_now, 1),
            "tips10_pct": safe_round(tips_now, 2),
            "dxy": safe_round(dxy_now, 2),
            "move": safe_round(move_now, 1),
            "vix_ratio": safe_round(vix_ratio_now, 2),
            "nfci": safe_round(nfci_now, 2),
        },
        "alerts": alerts,
        "series": {
            "dates": [d.strftime("%Y-%m-%d") for d in valid.index],
            "net_liq_t": to_list("net_liq_t", 3),
            "walcl_t": to_list("walcl_t", 3),
            "tga_t": to_list("tga_t", 3),
            "rrp_t": to_list("rrp_t", 3),
            "sp500": to_list("sp500", 1),
            "hy_oas_bp": to_list("hy_oas_bp", 0),
            "sofr_iorb_bp": to_list("sofr_iorb_bp", 1),
            "sofr_upper_bp": to_list("sofr_upper_bp", 1),
            "tips10_pct": to_list("tips10_pct", 2),
            "dxy": to_list("dxy", 2),
            "move": to_list("move", 1),
            "vix_ratio": to_list("vix_ratio", 2),
            "nfci": to_list("nfci", 2),
        },
        "warnings": warnings,
    }


def _load_prev_gamma() -> Optional[Dict[str, Any]]:
    if not OUT_FILE.exists():
        return None
    try:
        old = json.loads(OUT_FILE.read_text(encoding="utf-8"))
        return old.get("gamma_weather")
    except Exception:
        return None


def main() -> int:
    warnings: List[str] = []
    start = (dt.date.today() - dt.timedelta(days=1500)).strftime("%Y-%m-%d")

    raw: Dict[str, pd.Series] = {
        # FRED core series
        "WALCL": fetch_fred_series("WALCL", start_date=start),
        "WTREGEN": fetch_fred_series("WTREGEN", start_date=start),
        "RRPONTSYD": fetch_fred_series("RRPONTSYD", start_date=start),
        "WRESBAL": _fetch_optional(fetch_fred_series, "WRESBAL", warnings, series_id="WRESBAL", start_date=start),
        "BAMLH0A0HYM2": _fetch_optional(fetch_fred_series, "HY_OAS", warnings, series_id="BAMLH0A0HYM2", start_date=start),
        "SOFR": _fetch_optional(fetch_fred_series, "SOFR", warnings, series_id="SOFR", start_date=start),
        "IORB": _fetch_optional(fetch_fred_series, "IORB", warnings, series_id="IORB", start_date=start),
        "DFEDTARU": _fetch_optional(fetch_fred_series, "DFEDTARU", warnings, series_id="DFEDTARU", start_date=start),
        "DFII10": _fetch_optional(fetch_fred_series, "DFII10", warnings, series_id="DFII10", start_date=start),
        "NFCI": _fetch_optional(fetch_fred_series, "NFCI", warnings, series_id="NFCI", start_date=start),
        # Yahoo Finance market series
        "SP500": _fetch_optional(fetch_yf_close, "SP500", warnings, symbol="^GSPC", period="4y"),
        "DXY": _fetch_optional(fetch_yf_close, "DXY", warnings, symbol="DX-Y.NYB", period="4y"),
        "MOVE": _fetch_optional(fetch_yf_close, "MOVE", warnings, symbol="^MOVE", period="4y"),
        "VIX": _fetch_optional(fetch_yf_close, "VIX", warnings, symbol="^VIX", period="4y"),
        "VIX3M": _fetch_optional(fetch_yf_close, "VIX3M", warnings, symbol="^VIX3M", period="4y"),
    }

    prev_gamma = _load_prev_gamma()
    gamma_weather: Optional[Dict[str, Any]] = prev_gamma
    try:
        gamma_weather = fetch_spx_gamma_weather(horizon_days=30, prev_snapshot=prev_gamma)
    except Exception as exc:
        warnings.append(f"SPX_GEX: {exc}")

    gamma_history = update_gex_history(GEX_HIST_FILE, gamma_weather)
    payload = compute_liquidity_payload(
        raw,
        warnings=warnings,
        gamma_weather=gamma_weather,
        gamma_history=gamma_history,
    )
    write_json_atomic(OUT_FILE, payload)
    print(f"Wrote {OUT_FILE} (latest_date={payload['latest_date']}, regime={payload['regime']['code']})")
    if warnings:
        print("Warnings:", warnings, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
