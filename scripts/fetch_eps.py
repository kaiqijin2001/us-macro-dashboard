"""Module 02: Earnings Expectations (SPX & SOX 2027E/2028E) -> docs/data/eps.json.

Reads the latest .xlsx or .csv file from data/eps/, aligns daily SPX (^GSPC) and
SOX (^SOX) prices from Yahoo Finance, and computes:
  - Revisions (2W, 1M, 3M, YTD)
  - Second-derivative revision momentum (1M speed vs 3M monthly avg & acceleration)
  - Rolling 30-day revision speed time series
  - Deceleration / downgrade / forward-divergence alerts
  - Implied 2027E / 2028E Forward P/E ratios
"""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from common import fetch_yf_close, safe_round, write_json_atomic

ROOT = Path(__file__).resolve().parent.parent
BLOOMBERG_DIR = ROOT / "data" / "bloomberg"
EPS_DIR = ROOT / "data" / "eps"
OUT_FILE = ROOT / "docs" / "data" / "eps.json"


def _find_latest_input() -> Path:
    candidates: List[Path] = []
    for d in (BLOOMBERG_DIR, EPS_DIR):
        if d.exists():
            candidates.extend(
                p
                for p in d.iterdir()
                if p.is_file() and p.suffix.lower() in {".xlsx", ".csv"} and not p.name.startswith("~$")
            )
    if not candidates:
        raise FileNotFoundError(f"No .xlsx or .csv files found in {BLOOMBERG_DIR} or {EPS_DIR}")
    # Prefer data/bloomberg/ combined workbook if present, otherwise latest mtime
    bbg_files = [p for p in candidates if p.parent == BLOOMBERG_DIR]
    pool = bbg_files if bbg_files else candidates
    pool.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return pool[0]


def _load_eps_table(path: Path) -> pd.DataFrame:
    """Parse either an uploaded .xlsx (cached values) or .csv into a standardized DataFrame."""
    if path.suffix.lower() == ".csv":
        raw_df = pd.read_csv(path, header=None)
    else:
        xl = pd.ExcelFile(path, engine="openpyxl")
        sheet = "EPS_Data" if "EPS_Data" in xl.sheet_names else 0
        raw_df = pd.read_excel(xl, sheet_name=sheet, header=None)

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


def _rolling_30d_velocity(series: pd.Series, target_index: pd.DatetimeIndex) -> List[Optional[float]]:
    """Compute rolling 30-day % change (monthly revision velocity) at each date."""
    clean = series.dropna()
    if clean.empty:
        return [None] * len(target_index)
    out: List[Optional[float]] = []
    min_dt = clean.index[0]
    for d in target_index:
        if (d - min_dt).days < 24:
            out.append(None)
            continue
        cur_s = clean[clean.index <= d]
        prev_s = clean[clean.index <= (d - pd.Timedelta(days=30))]
        if cur_s.empty or prev_s.empty:
            out.append(None)
            continue
        cur_v = float(cur_s.iloc[-1])
        prev_v = float(prev_s.iloc[-1])
        if prev_v == 0:
            out.append(None)
        else:
            out.append(round((cur_v - prev_v) / abs(prev_v) * 100.0, 2))
    return out


def _evaluate_momentum(
    name: str,
    is_sox: bool,
    rev_2w: Optional[float],
    rev_1m: Optional[float],
    rev_3m: Optional[float],
) -> Dict[str, Any]:
    """Evaluate 2nd-derivative revision speed & deceleration signal."""
    v_3m_avg = (rev_3m / 3.0) if rev_3m is not None else None
    accel = (rev_1m - v_3m_avg) if (rev_1m is not None and v_3m_avg is not None) else None

    neg_red = -1.5 if is_sox else -0.5
    pos_accel = 1.2 if is_sox else 0.5
    decel_base = 0.6 if is_sox else 0.35

    if rev_1m is None:
        return {
            "v_3m_avg": None,
            "accel": None,
            "signal_code": "steady",
            "signal_label": "数据不足",
            "signal_level": "blue",
            "alert_msg": None,
        }

    # 1. Substantive downgrade (Red)
    if rev_1m <= neg_red or (rev_2w is not None and rev_2w < -0.2 and rev_1m < -0.2):
        return {
            "v_3m_avg": v_3m_avg,
            "accel": accel,
            "signal_code": "downgrade",
            "signal_label": "实质下修",
            "signal_level": "red",
            "alert_msg": f"{name} 出现实质下修（近1M {rev_1m:+.2f}% / 近2W {rev_2w:+.2f}%）"
            if rev_2w is not None
            else f"{name} 出现实质下修（近1M {rev_1m:+.2f}%）",
        }

    # 2. Deceleration / stall (Yellow - early weakness signal!)
    is_decel = (
        rev_1m < 0.0
        or (v_3m_avg is not None and v_3m_avg >= decel_base and rev_1m < 0.5 * v_3m_avg)
        or (accel is not None and v_3m_avg is not None and v_3m_avg >= decel_base * 2 and accel <= -0.5)
    )
    if is_decel:
        detail = (
            f"近1M {rev_1m:+.2f}% 较3M月均 {v_3m_avg:+.2f}% 明显降速（Δ {accel:+.2f}%）"
            if (v_3m_avg is not None and accel is not None)
            else f"近1M {rev_1m:+.2f}% 动能转弱"
        )
        return {
            "v_3m_avg": v_3m_avg,
            "accel": accel,
            "signal_code": "decel",
            "signal_label": "上修减速",
            "signal_level": "yellow",
            "alert_msg": f"{name} 上修失速：{detail}",
        }

    # 3. Accelerating upgrade (Green)
    if rev_1m >= pos_accel and (accel is None or accel > 0):
        return {
            "v_3m_avg": v_3m_avg,
            "accel": accel,
            "signal_code": "accel",
            "signal_label": "加速上修",
            "signal_level": "green",
            "alert_msg": f"{name} 加速上修（近1M {rev_1m:+.2f}%，高于3M月均）",
        }

    # 4. Steady upgrade (Blue)
    return {
        "v_3m_avg": v_3m_avg,
        "accel": accel,
        "signal_code": "steady",
        "signal_label": "温和上修",
        "signal_level": "blue",
        "alert_msg": None,
    }


def main() -> int:
    warnings: List[str] = []
    src_path = _find_latest_input()
    eps_df = _load_eps_table(src_path)

    if eps_df.empty:
        raise RuntimeError(f"No valid EPS rows parsed from {src_path.name}")

    spx_px = _fetch_optional("^GSPC", "SPX", warnings)
    sox_px = _fetch_optional("^SOX", "SOX", warnings)

    # Share the dashboard's Yahoo closes with the narrative calendar.
    try:
        from zoneinfo import ZoneInfo
        ndx = fetch_yf_close("^NDX", period="1y")
        ny = dt.datetime.now(ZoneInfo("America/New_York"))
        prices = pd.concat([spx_px, ndx, sox_px], axis=1).sort_index()
        returns = prices.pct_change(fill_method=None).mul(100).round(2).dropna()
        calendar = {d.date().isoformat(): row.tolist() for d, row in returns.iterrows()
                    if d.date() < ny.date() or (d.date() == ny.date() and ny.hour >= 16)}
        if calendar:
            import json
            path = OUT_FILE.with_name("narrative_market.json")
            past = json.loads(path.read_text()) if path.exists() else {}
            write_json_atomic(path, dict(sorted((past | calendar).items())))
    except Exception as exc:
        print(f"Narrative calendar retained previous data: {exc}", file=sys.stderr)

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

    spx_yoy = ((spx28 / spx27 - 1.0) * 100.0) if (spx27 and spx28) else None
    sox_yoy = ((sox28 / sox27 - 1.0) * 100.0) if (sox27 and sox28) else None

    # Build revisions table + 2nd-derivative momentum evaluation
    meta_specs = [
        ("SPX · 2027E EPS", "spx_27", False, spx_last),
        ("SPX · 2028E EPS", "spx_28", False, spx_last),
        ("SOX · 2027E EPS", "sox_27", True, sox_last),
        ("SOX · 2028E EPS", "sox_28", True, sox_last),
    ]

    revisions_table: List[Dict[str, Any]] = []
    momentum_alerts: List[Dict[str, Any]] = []
    stats_map: Dict[str, Dict[str, Any]] = {}

    for label, col, is_sox, px_val in meta_specs:
        cur = last_val(col)
        r2w = _rev_pct(eps_df[col], 14)
        r1m = _rev_pct(eps_df[col], 30)
        r3m = _rev_pct(eps_df[col], 90)
        rytd = _rev_pct(eps_df[col], None)
        pe = (px_val / cur) if (px_val and cur) else None
        mom = _evaluate_momentum(label, is_sox, r2w, r1m, r3m)

        stats_map[col] = {"r2w": r2w, "r1m": r1m, "r3m": r3m, "rytd": rytd, "mom": mom}
        revisions_table.append(
            {
                "name": label,
                "latest": safe_round(cur, 2),
                "rev_2w": safe_round(r2w, 2),
                "rev_1m": safe_round(r1m, 2),
                "rev_3m": safe_round(r3m, 2),
                "v_3m_avg": safe_round(mom["v_3m_avg"], 2),
                "accel": safe_round(mom["accel"], 2),
                "rev_ytd": safe_round(rytd, 1),
                "fwd_pe": safe_round(pe, 1),
                "signal_code": mom["signal_code"],
                "signal_label": mom["signal_label"],
                "signal_level": mom["signal_level"],
            }
        )
        if mom["alert_msg"]:
            momentum_alerts.append(
                {
                    "level": mom["signal_level"],
                    "tag": mom["signal_label"],
                    "message": mom["alert_msg"],
                }
            )

    # Forward divergence check (28E weakens before 27E)
    for idx_name, c27, c28 in [("SPX", "spx_27", "spx_28"), ("SOX", "sox_27", "sox_28")]:
        v27 = stats_map[c27]["r1m"]
        v28 = stats_map[c28]["r1m"]
        if v27 is not None and v28 is not None and v27 >= 0 and v28 <= -0.2:
            momentum_alerts.append(
                {
                    "level": "yellow",
                    "tag": "远期背离",
                    "message": f"{idx_name} 远期率先转弱：2027E 近1M {v27:+.2f}% 仍正，但 2028E 已转负 {v28:+.2f}%",
                }
            )

    # Overall regime driven by 2nd-derivative deceleration / downgrade signals
    red_cnt = sum(1 for row in revisions_table if row["signal_level"] == "red")
    yellow_cnt = sum(1 for row in revisions_table if row["signal_level"] == "yellow")
    green_cnt = sum(1 for row in revisions_table if row["signal_level"] == "green")

    if red_cnt >= 2:
        regime = {
            "code": "downgrade",
            "label": "盈利实质下修 · 红灯警报",
            "short": "红灯 · 下修",
            "level": "red",
            "summary": "多项盈利预期已由减速转为实质下修，防范盈利与估值双杀。",
        }
    elif red_cnt == 1 or yellow_cnt >= 2:
        regime = {
            "code": "decel",
            "label": "上修明显减速 · 弱势预警",
            "short": "黄灯 · 减速",
            "level": "yellow",
            "summary": "近1月上修速度较3月均值明显放缓（二阶导转弱），需警惕高位滞涨或财报季拐点。",
        }
    elif green_cnt >= 2:
        regime = {
            "code": "accel",
            "label": "盈利加速上修 · 强景气",
            "short": "绿灯 · 加速",
            "level": "green",
            "summary": "多项远期盈利预期处于加速上修通道，基本面动量强劲。",
        }
    else:
        regime = {
            "code": "steady",
            "label": "温和稳步上修 · 正常",
            "short": "绿灯 · 稳健",
            "level": "green",
            "summary": "盈利预期维持温和正增长，未见明显失速或下修信号。",
        }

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
            "spx_27_ytd": safe_round(stats_map["spx_27"]["rytd"], 1),
            "spx_28_ytd": safe_round(stats_map["spx_28"]["rytd"], 1),
            "sox_27_ytd": safe_round(stats_map["sox_27"]["rytd"], 1),
            "sox_28_ytd": safe_round(stats_map["sox_28"]["rytd"], 1),
            "spx_27_1m": safe_round(stats_map["spx_27"]["r1m"], 2),
            "spx_28_1m": safe_round(stats_map["spx_28"]["r1m"], 2),
            "sox_27_1m": safe_round(stats_map["sox_27"]["r1m"], 2),
            "sox_28_1m": safe_round(stats_map["sox_28"]["r1m"], 2),
            "spx_pe_27": safe_round(last_val("spx_pe_27"), 1),
            "spx_pe_28": safe_round(last_val("spx_pe_28"), 1),
            "sox_pe_27": safe_round(last_val("sox_pe_27"), 1),
            "sox_pe_28": safe_round(last_val("sox_pe_28"), 1),
            "spx_yoy_28_27": safe_round(spx_yoy, 1),
            "sox_yoy_28_27": safe_round(sox_yoy, 1),
        },
        "momentum_alerts": momentum_alerts,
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
            "spx_27_vel": _rolling_30d_velocity(eps_df["spx_27"], aligned.index),
            "spx_28_vel": _rolling_30d_velocity(eps_df["spx_28"], aligned.index),
            "sox_27_vel": _rolling_30d_velocity(eps_df["sox_27"], aligned.index),
            "sox_28_vel": _rolling_30d_velocity(eps_df["sox_28"], aligned.index),
        },
        "warnings": warnings,
    }

    write_json_atomic(OUT_FILE, payload)
    print(f"Wrote {OUT_FILE} (regime={regime['code']}, alerts={len(momentum_alerts)})")
    if warnings:
        print("Warnings:", warnings, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
