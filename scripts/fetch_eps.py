"""Module 02: Earnings Expectations (SPX & SOX 2027E/2028E) -> docs/data/eps.json.

Reads the latest .xlsx or .csv file from data/eps/, aligns daily SPX (^GSPC) and
SOX (^SOX) prices from Yahoo Finance, and computes revisions, YoY growth, and
implied forward P/E ratios.
"""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from common import fetch_yf_close, safe_round, write_json_atomic

ROOT = Path(__file__).resolve().parent.parent
EPS_DIR = ROOT / "data" / "eps"
OUT_FILE = ROOT / "docs" / "data" / "eps.json"


def _find_latest_input() -> Path:
    if not EPS_DIR.exists():
        raise FileNotFoundError(f"EPS data directory not found: {EPS_DIR}")
    candidates = [
        p
        for p in EPS_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in {".xlsx", ".csv"} and not p.name.startswith("~$")
    ]
    if not candidates:
        raise FileNotFoundError(f"No .xlsx or .csv files found in {EPS_DIR}")
    # Prefer most recently modified file
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _load_eps_table(path: Path) -> pd.DataFrame:
    """Parse either an uploaded .xlsx (cached values) or .csv into a standardized DataFrame."""
    if path.suffix.lower() == ".csv":
        raw_df = pd.read_csv(path, header=None)
    else:
        raw_df = pd.read_excel(path, sheet_name=0, header=None, engine="openpyxl")

    # Find header row whose first column is 'Date' (case-insensitive)
    header_idx: Optional[int] = None
    for idx, val in enumerate(raw_df.iloc[:20, 0].tolist()):
        if isinstance(val, str) and val.strip().lower() == "date":
            header_idx = idx
            break
    if header_idx is None:
        raise ValueError(f"Could not find header row starting with 'Date' in {path.name}")

    headers = [str(h).strip() if pd.notna(h) else f"col_{i}" for i, h in enumerate(raw_df.iloc[header_idx].tolist())]
    df = raw_df.iloc[header_idx + 1 :].copy()
    df.columns = headers

    # Normalize column lookup
    col_map: Dict[str, str] = {}
    for c in df.columns:
        cu = c.upper().replace(" ", "_")
        if cu == "DATE":
            col_map["date"] = c
        elif cu in {"SPX_2027", "SPX_27", "SPX2027"}:
            col_map["spx_27"] = c
        elif cu in {"SPX_2028", "SPX_28", "SPX2028"}:
            col_map["spx_28"] = c
        elif cu in {"SOX_2027", "SOX_27", "SOX2027"}:
            col_map["sox_27"] = c
        elif cu in {"SOX_2028", "SOX_28", "SOX2028"}:
            col_map["sox_28"] = c

    if "date" not in col_map:
        raise ValueError("Missing Date column")

    out = pd.DataFrame()
    out["date"] = pd.to_datetime(df[col_map["date"]], errors="coerce")
    for key in ("spx_27", "spx_28", "sox_27", "sox_28"):
        if key in col_map:
            out[key] = pd.to_numeric(df[col_map[key]], errors="coerce")
        else:
            out[key] = pd.NA

    out = out.dropna(subset=["date"]).sort_values("date").drop_duplicates(subset=["date"], keep="last")
    out = out.dropna(subset=["spx_27", "spx_28", "sox_27", "sox_28"], how="all")
    out = out.set_index("date")
    return out


def _fetch_optional(symbol: str, label: str, warnings: List[str]) -> pd.Series:
    try:
        return fetch_yf_close(symbol=symbol, period="3y")
    except Exception as exc:
        warnings.append(f"{label} ({symbol}): {exc}")
        return pd.Series(dtype="float64", name=label)


def _rev_pct(series: pd.Series, days_back: Optional[int]) -> Optional[float]:
    clean = series.dropna()
    if len(clean) < 2:
        return None
    latest_dt = clean.index[-1]
    latest_val = float(clean.iloc[-1])
    if days_back is None:
        base_val = float(clean.iloc[0])
    else:
        target_dt = latest_dt - pd.Timedelta(days=days_back)
        past = clean[clean.index <= target_dt]
        if past.empty:
            base_val = float(clean.iloc[0])
        else:
            base_val = float(past.iloc[-1])
    if base_val == 0:
        return None
    return (latest_val - base_val) / abs(base_val) * 100.0


def main() -> int:
    warnings: List[str] = []
    src_path = _find_latest_input()
    eps_df = _load_eps_table(src_path)

    if eps_df.empty:
        raise RuntimeError(f"No valid EPS rows parsed from {src_path.name}")

    # Fetch SPX and SOX daily closes from Yahoo Finance and align by forward-filling onto EPS dates
    spx_px = _fetch_optional("^GSPC", "SPX", warnings)
    sox_px = _fetch_optional("^SOX", "SOX", warnings)

    # Extend to latest market close date if newer than last EPS upload so Forward P/E updates daily
    latest_eps_dt = eps_df.index.max()
    latest_px_candidates = [latest_eps_dt]
    if not spx_px.empty:
        latest_px_candidates.append(spx_px.index.max())
    if not sox_px.empty:
        latest_px_candidates.append(sox_px.index.max())
    latest_all_dt = max(latest_px_candidates)

    idx = eps_df.index
    if latest_all_dt > latest_eps_dt:
        idx = idx.union(pd.DatetimeIndex([latest_all_dt]))

    aligned = eps_df.reindex(idx).ffill()

    def align_px(px_series: pd.Series) -> pd.Series:
        if px_series.empty:
            return pd.Series(index=idx, dtype="float64")
        # Build union calendar to forward-fill weekends/holidays accurately
        full_idx = px_series.index.union(idx).sort_values()
        return px_series.reindex(full_idx).ffill().reindex(idx)

    aligned["spx_px"] = align_px(spx_px)
    aligned["sox_px"] = align_px(sox_px)

    aligned["spx_pe_27"] = aligned["spx_px"] / aligned["spx_27"]
    aligned["spx_pe_28"] = aligned["spx_px"] / aligned["spx_28"]
    aligned["sox_pe_27"] = aligned["sox_px"] / aligned["sox_27"]
    aligned["sox_pe_28"] = aligned["sox_px"] / aligned["sox_28"]

    def last_val(col: str) -> Optional[float]:
        s = aligned[col].dropna()
        return None if s.empty else float(s.iloc[-1])

    spx27 = last_val("spx_27")
    spx28 = last_val("spx_28")
    sox27 = last_val("sox_27")
    sox28 = last_val("sox_28")
    spx_last = last_val("spx_px")
    sox_last = last_val("sox_px")

    spx27_1m = _rev_pct(eps_df["spx_27"], 30)
    spx28_1m = _rev_pct(eps_df["spx_28"], 30)
    sox27_1m = _rev_pct(eps_df["sox_27"], 30)
    sox28_1m = _rev_pct(eps_df["sox_28"], 30)

    spx27_ytd = _rev_pct(eps_df["spx_27"], None)
    spx28_ytd = _rev_pct(eps_df["spx_28"], None)
    sox27_ytd = _rev_pct(eps_df["sox_27"], None)
    sox28_ytd = _rev_pct(eps_df["sox_28"], None)

    spx_yoy = ((spx28 / spx27 - 1.0) * 100.0) if (spx27 and spx28) else None
    sox_yoy = ((sox28 / sox27 - 1.0) * 100.0) if (sox27 and sox28) else None

    # Regime assessment based on 1M & YTD revision breadth
    rev_1m_list = [x for x in (spx27_1m, spx28_1m, sox27_1m, sox28_1m) if x is not None]
    neg_1m = sum(1 for x in rev_1m_list if x < -0.5)
    pos_1m = sum(1 for x in rev_1m_list if x > 0.3)

    if neg_1m >= 2:
        regime = {
            "code": "downgrade",
            "label": "盈利预期下修 · 警惕",
            "short": "红灯 · 下修",
            "level": "red",
            "summary": "近1月多项盈利预期出现明显下修，需防范盈利与估值双杀风险。",
        }
    elif pos_1m >= 2:
        regime = {
            "code": "upgrade",
            "label": "盈利持续上修 · 景气扩张",
            "short": "绿灯 · 上修",
            "level": "green",
            "summary": "SPX 与 SOX 远期盈利预期延续上修趋势，基本面支撑强劲。",
        }
    else:
        regime = {
            "code": "plateau",
            "label": "高位走平 · 观察拐点",
            "short": "黄灯 · 走平",
            "level": "yellow",
            "summary": "近1月盈利预期进入高位震荡平台期，重点跟踪下一财报季指引方向。",
        }

    def build_rev_row(label: str, col: str, px_val: Optional[float]) -> Dict[str, Any]:
        cur = last_val(col)
        pe = (px_val / cur) if (px_val and cur) else None
        return {
            "name": label,
            "latest": safe_round(cur, 2),
            "rev_2w": safe_round(_rev_pct(eps_df[col], 14), 2),
            "rev_1m": safe_round(_rev_pct(eps_df[col], 30), 2),
            "rev_3m": safe_round(_rev_pct(eps_df[col], 90), 2),
            "rev_ytd": safe_round(_rev_pct(eps_df[col], None), 2),
            "fwd_pe": safe_round(pe, 1),
        }

    revisions_table = [
        build_rev_row("SPX · 2027E EPS", "spx_27", spx_last),
        build_rev_row("SPX · 2028E EPS", "spx_28", spx_last),
        build_rev_row("SOX · 2027E EPS", "sox_27", sox_last),
        build_rev_row("SOX · 2028E EPS", "sox_28", sox_last),
    ]

    def to_list(col: str, digits: int = 2) -> List[Optional[float]]:
        return [safe_round(v, digits) for v in aligned[col].tolist()]

    payload = {
        "module": "earnings",
        "title": "盈利预期监测 (SPX & SOX)",
        "source_file": src_path.name,
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "latest_eps_date": latest_eps_dt.strftime("%Y-%m-%d"),
        "latest_date": aligned.index[-1].strftime("%Y-%m-%d"),
        "regime": regime,
        "kpis": {
            "spx_27": safe_round(spx27, 2),
            "spx_28": safe_round(spx28, 2),
            "sox_27": safe_round(sox27, 2),
            "sox_28": safe_round(sox28, 2),
            "spx_px": safe_round(spx_last, 2),
            "sox_px": safe_round(sox_last, 2),
            "spx_27_ytd": safe_round(spx27_ytd, 1),
            "spx_28_ytd": safe_round(spx28_ytd, 1),
            "sox_27_ytd": safe_round(sox27_ytd, 1),
            "sox_28_ytd": safe_round(sox28_ytd, 1),
            "spx_27_1m": safe_round(spx27_1m, 2),
            "spx_28_1m": safe_round(spx28_1m, 2),
            "sox_27_1m": safe_round(sox27_1m, 2),
            "sox_28_1m": safe_round(sox28_1m, 2),
            "spx_pe_27": safe_round(last_val("spx_pe_27"), 1),
            "spx_pe_28": safe_round(last_val("spx_pe_28"), 1),
            "sox_pe_27": safe_round(last_val("sox_pe_27"), 1),
            "sox_pe_28": safe_round(last_val("sox_pe_28"), 1),
            "spx_yoy_28_27": safe_round(spx_yoy, 1),
            "sox_yoy_28_27": safe_round(sox_yoy, 1),
        },
        "revisions_table": revisions_table,
        "series": {
            "dates": [d.strftime("%Y-%m-%d") for d in aligned.index],
            "spx_27": to_list("spx_27", 2),
            "spx_28": to_list("spx_28", 2),
            "sox_27": to_list("sox_27", 2),
            "sox_28": to_list("sox_28", 2),
            "spx_px": to_list("spx_px", 1),
            "sox_px": to_list("sox_px", 1),
            "spx_pe_27": to_list("spx_pe_27", 2),
            "spx_pe_28": to_list("spx_pe_28", 2),
            "sox_pe_27": to_list("sox_pe_27", 2),
            "sox_pe_28": to_list("sox_pe_28", 2),
        },
        "warnings": warnings,
    }

    write_json_atomic(OUT_FILE, payload)
    print(f"Wrote {OUT_FILE} (source={src_path.name}, latest_eps={payload['latest_eps_date']}, points={len(aligned)})")
    if warnings:
        print("Warnings:", warnings, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
