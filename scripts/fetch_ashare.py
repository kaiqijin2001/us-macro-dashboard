"""Module 05: A-Share Market & Total Turnover Monitor -> docs/data/ashare.json.

Tracks:
  - 5 Core A-Share Indices:
      SSE     (上证指数 000001.SH)
      CSI300  (沪深300  000300.SH)
      CHINEXT (创业板指 399006.SZ)
      STAR50  (科创50   000688.SH)
      CSI1000 (中证1000 000852.SH)
  - Total A-Share Daily Turnover (Trillion RMB):
      Shanghai (000001) + Shenzhen (399001) + Beijing (899050, when available)

Primary data source: Eastmoney public daily kline API (exact close + RMB turnover).
Fallback for index closes: Tencent Finance / Yahoo Finance.
"""

from __future__ import annotations

import datetime as dt
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from common import safe_round, write_json_atomic

ROOT = Path(__file__).resolve().parent.parent
OUT_FILE = ROOT / "docs" / "data" / "ashare.json"

INDEX_SPECS = [
    {"id": "SSE", "name": "上证指数", "code": "000001.SH", "em": "1.000001", "tx": "sh000001", "yf": "000001.SS"},
    {"id": "CSI300", "name": "沪深300", "code": "000300.SH", "em": "1.000300", "tx": "sh000300", "yf": "000300.SS"},
    {"id": "CHINEXT", "name": "创业板指", "code": "399006.SZ", "em": "0.399006", "tx": "sz399006", "yf": "399006.SZ"},
    {"id": "STAR50", "name": "科创50", "code": "000688.SH", "em": "1.000688", "tx": "sh000688", "yf": "000688.SS"},
    {"id": "CSI1000", "name": "中证1000", "code": "000852.SH", "em": "1.000852", "tx": "sh000852", "yf": "000852.SS"},
]

# Extra series needed to sum full-market turnover (SH + SZ + BJ)
EXTRA_TURNOVER_SPECS = [
    {"id": "SZSE", "name": "深证成指", "em": "0.399001", "tx": "sz399001"},
    {"id": "BJ50", "name": "北证50", "em": "0.899050", "tx": "bj899050"},
]

EM_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://quote.eastmoney.com/",
    "Accept": "application/json, text/plain, */*",
}


def _fetch_eastmoney_kline(secid: str, limit: int = 320) -> Dict[str, Tuple[float, float]]:
    """Return {YYYY-MM-DD: (close, amount_rmb)} from Eastmoney daily kline API."""
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    params = {
        "secid": secid,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57",
        "klt": "101",
        "fqt": "0",
        "end": "20500101",
        "lmt": str(limit),
    }
    last_err: Optional[Exception] = None
    for attempt in range(3):
        try:
            resp = requests.get(url, params=params, headers=EM_HEADERS, timeout=20)
            resp.raise_for_status()
            js = resp.json()
            klines = (js.get("data") or {}).get("klines") or []
            out: Dict[str, Tuple[float, float]] = {}
            for line in klines:
                parts = str(line).split(",")
                if len(parts) < 7:
                    continue
                d_str = parts[0][:10]
                close = float(parts[2])
                amount = float(parts[6])  # RMB yuan
                out[d_str] = (close, amount)
            if out:
                return out
        except Exception as exc:
            last_err = exc
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Eastmoney kline failed for {secid}: {last_err}")


def _fetch_tencent_kline(symbol: str, limit: int = 320) -> Dict[str, Tuple[float, Optional[float]]]:
    """Fallback: Tencent daily kline API -> {YYYY-MM-DD: (close, amount_rmb_or_None)}."""
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={symbol},day,,,{limit},qfq"
    resp = requests.get(url, headers={"User-Agent": EM_HEADERS["User-Agent"]}, timeout=20)
    resp.raise_for_status()
    js = resp.json()
    node = (js.get("data") or {}).get(symbol) or {}
    rows = node.get("day") or node.get("qfqday") or []
    out: Dict[str, Tuple[float, Optional[float]]] = {}
    for row in rows:
        if len(row) < 6:
            continue
        d_str = str(row[0])[:10]
        close = float(row[2])
        # Tencent index day rows may include amount in extra dict/col or omit it
        out[d_str] = (close, None)
    if not out:
        raise RuntimeError(f"Tencent kline empty for {symbol}")
    return out


def _fetch_yf_close_map(symbol: str) -> Dict[str, Tuple[float, Optional[float]]]:
    """Second fallback: Yahoo Finance daily close."""
    import yfinance as yf  # type: ignore

    hist = yf.Ticker(symbol).history(period="18mo", auto_adjust=False)
    if hist is None or hist.empty:
        raise RuntimeError(f"yfinance empty for {symbol}")
    out: Dict[str, Tuple[float, Optional[float]]] = {}
    for idx, row in hist.iterrows():
        c = row.get("Close")
        if c is None or (isinstance(c, float) and c != c):
            continue
        d_str = idx.strftime("%Y-%m-%d")
        out[d_str] = (float(c), None)
    return out


def _sma(vals: List[Optional[float]], win: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    for i in range(len(vals)):
        if i < win - 1:
            out.append(None)
            continue
        window = [v for v in vals[i - win + 1 : i + 1] if v is not None]
        out.append(round(sum(window) / len(window), 4) if len(window) == win else None)
    return out


def _ret_pct(vals: List[Optional[float]], lookback: int) -> Optional[float]:
    if len(vals) <= lookback:
        return None
    cur = vals[-1]
    prev = vals[-1 - lookback]
    if cur is None or prev is None or prev == 0:
        return None
    return round((cur - prev) / prev * 100.0, 2)


def main() -> int:
    warnings: List[str] = []
    raw_indices: Dict[str, Dict[str, Tuple[float, Optional[float]]]] = {}
    sources_used: List[str] = []

    for spec in INDEX_SPECS:
        sid = spec["id"]
        fetched: Dict[str, Tuple[float, Optional[float]]] = {}
        try:
            fetched = _fetch_eastmoney_kline(spec["em"], limit=320)
            if "Eastmoney" not in sources_used:
                sources_used.append("Eastmoney")
        except Exception as exc:
            warnings.append(f"Eastmoney {sid}: {exc}")
            try:
                fetched = _fetch_tencent_kline(spec["tx"], limit=320)
                if "Tencent" not in sources_used:
                    sources_used.append("Tencent")
            except Exception as exc2:
                warnings.append(f"Tencent {sid}: {exc2}")
                try:
                    fetched = _fetch_yf_close_map(spec["yf"])
                    if "Yahoo Finance" not in sources_used:
                        sources_used.append("Yahoo Finance")
                except Exception as exc3:
                    warnings.append(f"Yahoo {sid}: {exc3}")
        raw_indices[sid] = fetched
        time.sleep(0.15)

    # Fetch SZSE (399001) & BJ50 (899050) for full-market turnover
    extra_turnover: Dict[str, Dict[str, Tuple[float, Optional[float]]]] = {}
    for spec in EXTRA_TURNOVER_SPECS:
        sid = spec["id"]
        try:
            extra_turnover[sid] = _fetch_eastmoney_kline(spec["em"], limit=320)
        except Exception as exc:
            warnings.append(f"Turnover {sid}: {exc}")
            extra_turnover[sid] = {}
        time.sleep(0.15)

    # Build master trading calendar from SSE (or union of available dates)
    base_dates = sorted(raw_indices["SSE"].keys()) if raw_indices["SSE"] else sorted(
        {d for m in raw_indices.values() for d in m.keys()}
    )
    if not base_dates:
        raise RuntimeError("Failed to fetch any A-share index history from all sources")

    # Keep last 260 trading days (~1 year + MA60 warm-up -> display up to 245-260 days)
    dates = base_dates[-260:]

    series: Dict[str, List[Optional[float]]] = {}
    for spec in INDEX_SPECS:
        sid = spec["id"]
        m = raw_indices[sid]
        series[sid] = [round(m[d][0], 2) if d in m else None for d in dates]

    # Daily turnover in Trillion RMB (万亿元): SH (000001) + SZ (399001) + BJ (899050)
    sh_t: List[Optional[float]] = []
    sz_t: List[Optional[float]] = []
    bj_t: List[Optional[float]] = []
    tot_t: List[Optional[float]] = []

    sse_map = raw_indices["SSE"]
    sz_map = extra_turnover.get("SZSE", {})
    bj_map = extra_turnover.get("BJ50", {})
    has_bj = False

    for d in dates:
        sh_amt = sse_map[d][1] if (d in sse_map and sse_map[d][1] is not None) else None
        sz_amt = sz_map[d][1] if (d in sz_map and sz_map[d][1] is not None) else None
        bj_amt = bj_map[d][1] if (d in bj_map and bj_map[d][1] is not None) else None
        if bj_amt is not None and bj_amt > 0:
            has_bj = True
        sh_v = round(sh_amt / 1e12, 4) if sh_amt is not None else None
        sz_v = round(sz_amt / 1e12, 4) if sz_amt is not None else None
        bj_v = round(bj_amt / 1e12, 4) if bj_amt is not None else None
        sh_t.append(sh_v)
        sz_t.append(sz_v)
        bj_t.append(bj_v)
        if sh_v is not None and sz_v is not None:
            tot_t.append(round(sh_v + sz_v + (bj_v or 0.0), 4))
        else:
            tot_t.append(None)

    vol_ma5 = _sma(tot_t, 5)
    vol_ma20 = _sma(tot_t, 20)

    # Index summary rows
    index_summary: List[Dict[str, Any]] = []
    for spec in INDEX_SPECS:
        sid = spec["id"]
        vals = series[sid]
        ma60 = _sma(vals, 60)
        cur = vals[-1]
        m60 = ma60[-1]
        dev60 = round((cur - m60) / m60 * 100.0, 2) if (cur and m60) else None
        index_summary.append(
            {
                "id": sid,
                "name": spec["name"],
                "code": spec["code"],
                "latest": cur,
                "chg_1d": _ret_pct(vals, 1),
                "chg_5d": _ret_pct(vals, 5),
                "chg_20d": _ret_pct(vals, 20),
                "chg_1y": _ret_pct(vals, min(240, len(vals) - 1)) if len(vals) > 1 else None,
                "dev_ma60": dev60,
            }
        )

    # KPIs & Market Regime
    valid_tot = [v for v in tot_t if v is not None]
    cur_vol = tot_t[-1]
    prev_vol = tot_t[-2] if len(tot_t) >= 2 else None
    vol_chg_1d = round((cur_vol - prev_vol) / prev_vol * 100.0, 2) if (cur_vol and prev_vol) else None
    vol_pct_rank = (
        round(sum(1 for x in valid_tot if x <= cur_vol) / len(valid_tot) * 100.0)
        if (cur_vol is not None and valid_tot)
        else None
    )

    by_1d = [x for x in index_summary if x["chg_1d"] is not None]
    by_1d.sort(key=lambda x: x["chg_1d"], reverse=True)
    best_idx = by_1d[0] if by_1d else None
    worst_idx = by_1d[-1] if by_1d else None

    r20 = {x["id"]: x["chg_20d"] for x in index_summary}
    size_spread_20d = (
        round(r20["CSI1000"] - r20["CSI300"], 2)
        if (r20.get("CSI1000") is not None and r20.get("CSI300") is not None)
        else None
    )
    tech_spread_20d = (
        round(r20["STAR50"] - r20["SSE"], 2)
        if (r20.get("STAR50") is not None and r20.get("SSE") is not None)
        else None
    )

    # Regime classification
    m5_last, m20_last = vol_ma5[-1], vol_ma20[-1]
    sse_20d = r20.get("SSE") or 0.0
    if cur_vol is not None and cur_vol >= 2.2:
        regime = {"label": "天量活跃 · 情绪高涨", "level": "bullish"}
    elif m5_last and m20_last and m5_last > m20_last * 1.05 and sse_20d >= 0:
        style_tag = "成长小盘占优" if (size_spread_20d or 0) > 1.0 else "权重蓝筹领涨"
        regime = {"label": f"放量上行 · {style_tag}", "level": "bullish"}
    elif cur_vol is not None and cur_vol < 0.85:
        regime = {"label": "缩量地量 · 观望情绪浓", "level": "warning"}
    elif m5_last and m20_last and m5_last < m20_last * 0.92:
        regime = {"label": "缩量整理 · 存量博弈", "level": "neutral"}
    else:
        regime = {"label": "温和震荡 · 结构轮动", "level": "neutral"}

    kpis = {
        "total_turnover_t": safe_round(cur_vol, 3),
        "turnover_chg_1d_pct": vol_chg_1d,
        "turnover_ma5_t": safe_round(m5_last, 3),
        "turnover_ma20_t": safe_round(m20_last, 3),
        "turnover_pct_rank": vol_pct_rank,
        "turnover_scope": "全A (沪+深+北)" if has_bj else "沪深两市 (沪+深)",
        "best_1d": f"{best_idx['name']} {best_idx['chg_1d']:+.2f}%" if best_idx else "--",
        "best_1d_val": best_idx["chg_1d"] if best_idx else None,
        "worst_1d": f"{worst_idx['name']} {worst_idx['chg_1d']:+.2f}%" if worst_idx else "--",
        "worst_1d_val": worst_idx["chg_1d"] if worst_idx else None,
        "size_spread_20d": size_spread_20d,
        "tech_spread_20d": tech_spread_20d,
        "sse_latest": series["SSE"][-1],
        "sse_chg_1d": _ret_pct(series["SSE"], 1),
    }

    payload = {
        "module": "ashare",
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "latest_date": dates[-1],
        "sources": sources_used,
        "regime": regime,
        "kpis": kpis,
        "indices": index_summary,
        "dates": dates,
        "series": series,
        "turnover": {
            "total": tot_t,
            "sh": sh_t,
            "sz": sz_t,
            "bj": bj_t,
            "ma5": vol_ma5,
            "ma20": vol_ma20,
            "has_bj": has_bj,
        },
        "warnings": warnings,
    }
    write_json_atomic(OUT_FILE, payload)
    print(
        f"Wrote {OUT_FILE} | latest={dates[-1]} ({len(dates)} days) | "
        f"Turnover={cur_vol}T RMB | Sources={sources_used} | Warnings={len(warnings)}"
    )
    for w in warnings:
        print("  WARN:", w)
    return 0


if __name__ == "__main__":
    sys.exit(main())
