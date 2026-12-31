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


def repo_usage(records):
    totals = {}
    for row in records["repo"]["operations"]:
        if (row["auctionStatus"] == "Results" and row["term"] == "Overnight"
                and row["operationType"] == "Repo" and row["operationMethod"] == "Full Allotment"):
            day = row["operationDate"]
            totals[day] = totals.get(day, 0) + int(row["totalAmtAccepted"])
    day = max(totals)
    return {"date": day, "million": totals[day] / 1e6}


def upcoming(records, today):
    end = today + dt.timedelta(days=7)
    totals = {}
    for row in records:
        day = row["issueDate"][:10]
        if today.isoformat() <= day < end.isoformat() and row.get("offeringAmount"):
            totals[day] = totals.get(day, 0) + int(row["offeringAmount"])
    return [{"date": d, "billion": totals[d] / 1e9} for d in sorted(totals)]


def fetch_context(warnings):
    import requests
    from zoneinfo import ZoneInfo
    today = dt.datetime.now(ZoneInfo("America/New_York")).date()
    result = {"as_of": today.isoformat()}
    for key, url, parse in [
        ("srf", "https://markets.newyorkfed.org/api/rp/repo/all/results/lastTwoWeeks.json", repo_usage),
        ("auctions", "https://www.treasurydirect.gov/TA_WS/securities/upcoming?format=json",
         lambda rows: upcoming(rows, today)),
    ]:
        try:
            response = requests.get(url, timeout=12)
            response.raise_for_status()
            result[key] = parse(response.json())
        except Exception as exc:
            warnings.append(f"{key}: {type(exc).__name__}")
    return result


def compute_liquidity_payload(raw, warnings=None, lookback_days=800, gamma_weather=None,
                              gamma_history=None, as_of=None):
    today = pd.Timestamp(as_of or dt.datetime.now(dt.timezone.utc).date()).normalize()
    def source(key):
        s = raw.get(key, pd.Series(dtype=float)).dropna().sort_index()
        return s.loc[:today] if len(s) else pd.Series(index=pd.DatetimeIndex([]), dtype=float)

    # Match actual observations before calculating spreads or weekly balances.
    weekly = pd.concat([source("WALCL") / 1e6, source("WDTGAL") / 1e6,
                        source("RRPONTSYD") / 1e3], axis=1).dropna()
    weekly.columns = ["walcl_t", "tga_t", "rrp_t"]
    weekly = weekly[weekly.index.day_of_week == 2]
    net = weekly.walcl_t - weekly.tga_t - weekly.rrp_t

    def spread(key):
        return ((source("SOFR") - source(key)) * 100).round(4).dropna()

    series = {
        **dict(weekly.items()), "net_liq_t": net, "reserves_t": source("WRESBAL") / 1e6,
        "hy_oas_bp": (source("BAMLH0A0HYM2") * 100).round(4),
        "sofr_iorb_bp": spread("IORB"), "sofr_upper_bp": spread("DFEDTARU"),
        "sofr_effr_bp": spread("EFFR"), "tips10_pct": source("DFII10"),
        "nfci": source("NFCI"), "sp500": source("SP500"), "dxy": source("DXY"),
        "move": source("MOVE"), "vix_ratio": (source("VIX") / source("VIX3M").replace(0, float("nan"))).dropna(),
    }
    meta, k = {}, {}
    for key, s in series.items():
        slow = key.endswith("_t") or key == "nfci"
        day = s.index[-1] if len(s) else None
        meta[key] = {"date": day.date().isoformat() if day is not None else None,
                     "frequency": "周" if slow else "日", "max_age": 12 if slow else 5}
        k[key] = safe_round(s.iloc[-1], 3 if key.endswith("_t") else 4) if len(s) else None

    def change(s, weeks, pct=True):
        if s.empty:
            return None
        prev = s.get(s.index[-1] - pd.Timedelta(weeks=weeks))
        if pd.isna(prev) or (pct and not prev):
            return None
        return safe_round((s.iloc[-1] - prev) * (100 / abs(prev) if pct else 1), 2)

    hy = series["hy_oas_bp"]
    k["hy_oas_20d_chg"] = safe_round(hy.iloc[-1] - hy.iloc[-21], 1) if len(hy) > 20 else None
    k["net_liq_4w_pct"] = change(net, 4)
    k["net_liq_13w_pct"] = change(net, 13)
    k["net_liq_pct_rank"] = percentile_rank(net.loc[today - pd.DateOffset(years=3):])
    k["tga_4w_b"] = change(weekly.tga_t * 1000, 4, False)
    # Compare S&P returns on exactly the same two Wednesdays.
    stock = series["sp500"].reindex(net.index)
    sp = change(stock, 4)
    nl = k["net_liq_4w_pct"]
    k["gap_pp"] = round(sp - nl, 2) if sp is not None and nl is not None else None
    streak = 0
    for value in reversed(series["sofr_iorb_bp"].tolist()):
        if value <= 5:
            break
        streak += 1
    k["stress_days"] = streak if len(series["sofr_iorb_bp"]) else None
    alerts, groups = [], {}
    def alert(key, group, name, rule, value, red, yellow, ready=True):
        m = meta[key]
        stale = m["date"] and (today - pd.Timestamp(m["date"])).days > m["max_age"]
        status = "过期" if stale else "缺数" if not m["date"] or not ready else ""
        score = 2 if red else 1 if yellow else 0
        level = "unknown" if status else ["green", "yellow", "red"][score]
        alerts.append(dict(key=key, name=name, rule=rule, value=value, level=level, status=status))
        groups[group] = max(groups.get(group, 0), score if not status else 0)

    def fmt(v, pattern):
        return format(v, pattern) if v is not None else "—"

    alert("net_liq_t", "net", "净流动性 4 周变化", "跌幅 > 2.5%", fmt(nl, "+.2f")+"%",
          (nl or 0) < -2.5, (nl or 0) < -1, nl is not None)
    for key, title, limit, watch in [
        ("sofr_iorb_bp", "SOFR − IORB", 5, 0), ("sofr_upper_bp", "SOFR − 目标上限", 0, -3)]:
        value = k[key]
        alert(key, "funding", title, f"> {limit} bp", fmt(value, "+.1f")+" bp",
              (value or 0) > limit, (value or 0) > watch)
    h, delta = k["hy_oas_bp"], k["hy_oas_20d_chg"]
    alert("hy_oas_bp", "credit", "高收益债信用利差", "> 450 bp 或 20 期升幅 > 60 bp",
          fmt(h, ".0f")+" bp ("+fmt(delta, "+.0f")+")", (h or 0)>450 or (delta or 0)>60,
          (h or 0)>380 or (delta or 0)>30, delta is not None)
    for key, title, limit, watch in [("move", "美债波动率 MOVE", 120, 105),
                                      ("vix_ratio", "VIX / VIX3M", 1, .95)]:
        v = k[key]
        alert(key, key, title, f"> {limit}", fmt(v, ".3f"), (v or 0)>limit, (v or 0)>watch)

    reds = list(groups.values()).count(2)
    yellows = list(groups.values()).count(1)
    if any(a["status"] for a in alerts):
        code, level, label, short = "incomplete", "unknown", "数据不完整 · 暂停评级", "待核验"
    elif reds >= 2:
        code, level, label, short = "stress", "red", "多项宏观压力触发", "红灯 · 冲击"
    elif reds or yellows >= 2:
        code, level, label, short = "tight", "yellow", "局部资金压力" if groups["funding"] == 2 and not yellows else "部分指标趋紧", "黄灯 · 关注"
    else:
        code, level, label, short = "normal", "green", "宏观压力较低", "绿灯 · 平稳"
    summary = " · ".join(a["name"]+" "+(a["status"] or a["value"]) for a in alerts if a["level"] != "green")
    regime = dict(code=code, level=level, label=label, short=short, summary=summary or "宏观指标均未触发预警")
    gw = gamma_weather or {}
    meta["gamma"] = dict(date=gw.get("date"), frequency="日", max_age=5)
    status = "缺数" if not gw.get("date") else "过期" if (today-pd.Timestamp(gw["date"])).days > 5 else ""
    alerts.append(dict(key="gamma", name="SPX Gamma（独立）", rule="Storm", value=gw.get("weather_en", "—"),
                       level="unknown" if status else gw.get("level", "unknown"), status=status))

    # Carry forward only for displaying the chart. Retain weekly source dates.
    idx = pd.bdate_range(end=today, periods=lookback_days)
    chart = {"dates": idx.strftime("%Y-%m-%d").tolist()}
    for key, s in series.items():
        chart[key] = [safe_round(x, 5) for x in s.reindex(idx, method="ffill")]
    chart["weekly_dates"] = [None if pd.isna(d) else d.strftime("%Y-%m-%d")
                             for d in net.index.to_series().reindex(idx, method="ffill")]
    return dict(module="liquidity", title="美股宏观流动性",
                updated_at=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                latest_date=meta["net_liq_t"]["date"], observations=meta, regime=regime,
                gamma_weather=gamma_weather, gamma_history=gamma_history or [], kpis=k,
                alerts=alerts, series=chart, warnings=warnings or [])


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
        "WALCL": _fetch_optional(fetch_fred_series, "WALCL", warnings, series_id="WALCL", start_date=start),
        "WDTGAL": _fetch_optional(fetch_fred_series, "WDTGAL", warnings, series_id="WDTGAL", start_date=start),
        "RRPONTSYD": _fetch_optional(fetch_fred_series, "RRPONTSYD", warnings, series_id="RRPONTSYD", start_date=start),
        "WRESBAL": _fetch_optional(fetch_fred_series, "WRESBAL", warnings, series_id="WRESBAL", start_date=start),
        "BAMLH0A0HYM2": _fetch_optional(fetch_fred_series, "HY_OAS", warnings, series_id="BAMLH0A0HYM2", start_date=start),
        "EFFR": _fetch_optional(fetch_fred_series, "EFFR", warnings, series_id="EFFR", start_date=start),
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
    payload["context"] = fetch_context(warnings)
    payload["warnings"] = warnings
    write_json_atomic(OUT_FILE, payload)
    # Refresh independently so a delayed index feed cannot block the macro dashboard.
    try:
        from fetch_cta import main as refresh_cta
        refresh_cta()
    except Exception as exc:
        print(f"CTA refresh failed: {exc}", file=sys.stderr)
    print(f"Wrote {OUT_FILE} (latest_date={payload['latest_date']}, regime={payload['regime']['code']})")
    if warnings:
        print("Warnings:", warnings, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
