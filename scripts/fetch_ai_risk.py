"""Module 03: AI Risk — 5Y Single-Name CDS Monitor -> docs/data/ai_risk.json.

Ordering: Magnificent 7 first (NVDA, MSFT, AAPL, AMZN, GOOGL, META, TSLA),
followed by core AI infrastructure / credit bellwethers (CRWV, ORCL, AVGO, AMD, SFTBY).

Data sources (public, zero-auth):
  1. Primary: Open-Sourced Rates Observatory (irates.today/capex.html) derived public JSONs.
  2. Fallback / Supplement: DTCC SEC Security-Based Swap Public Price Dissemination
     cumulative daily ZIPs (SEC_CUMULATIVE_CREDITS_YYYY_MM_DD.zip).
"""

from __future__ import annotations

import datetime as dt
import io
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import requests

from common import DEFAULT_HEADERS, safe_round, write_json_atomic

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "docs" / "data"
OUT_FILE = DATA_DIR / "ai_risk.json"
CACHE_FILE = DATA_DIR / "cds_dtcc_cache.json"

IRATES_BASE = "https://irates.today/"
DTCC_SEC_URL = "https://pddata.dtcc.com/ppd/api/report/cumulative/sec/SEC_CUMULATIVE_CREDITS_{date_us}.zip"

# Ordered target list: Mag 7 first, then AI infra & ecosystem
TARGETS: List[Dict[str, Any]] = [
    {"ticker": "NVDA", "name": "Nvidia", "group": "Mag 7", "aliases": ["nvidia", "nvda"]},
    {"ticker": "MSFT", "name": "Microsoft", "group": "Mag 7", "aliases": ["microsoft", "msft"]},
    {"ticker": "AAPL", "name": "Apple", "group": "Mag 7", "aliases": ["apple inc", "apple", "aapl"]},
    {"ticker": "AMZN", "name": "Amazon", "group": "Mag 7", "aliases": ["amazon", "amzn"]},
    {"ticker": "GOOGL", "name": "Alphabet", "group": "Mag 7", "aliases": ["alphabet", "google", "googl"]},
    {"ticker": "META", "name": "Meta", "group": "Mag 7", "aliases": ["meta platforms", "facebook", "meta"]},
    {"ticker": "TSLA", "name": "Tesla", "group": "Mag 7", "aliases": ["tesla", "tsla"]},
    {"ticker": "CRWV", "name": "CoreWeave", "group": "AI Infra", "aliases": ["coreweave", "crwv"]},
    {"ticker": "ORCL", "name": "Oracle", "group": "AI Infra", "aliases": ["oracle", "orcl"]},
    {"ticker": "AVGO", "name": "Broadcom", "group": "AI Infra", "aliases": ["broadcom", "avgo"]},
    {"ticker": "AMD", "name": "AMD", "group": "AI Infra", "aliases": ["advanced micro devices", "amd"]},
    {"ticker": "SFTBY", "name": "SoftBank Group", "group": "AI Infra", "aliases": ["softbank", "sftby"]},
]


def _match_ticker(text: str) -> Optional[str]:
    low = (text or "").strip().lower()
    if not low:
        return None
    for t in TARGETS:
        if low == t["ticker"].lower() or low == t["name"].lower():
            return t["ticker"]
    for t in TARGETS:
        for alias in t["aliases"]:
            # Avoid false positives for short aliases like "meta" or "amd"
            if len(alias) <= 4:
                if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                    return t["ticker"]
            else:
                if alias in low:
                    return t["ticker"]
    return None


BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

_DTCC_LOGGED = False


def _extract_from_irates(warnings: List[str]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Discover and parse public single-name CDS JSON referenced by irates.today/capex.html."""
    result: Dict[str, Dict[str, Dict[str, Any]]] = {t["ticker"]: {} for t in TARGETS}
    try:
        r = requests.get(IRATES_BASE + "capex.html", headers=BROWSER_HEADERS, timeout=20)
        r.raise_for_status()
        html = r.text
    except Exception as exc:
        warnings.append(f"iRates capex.html fetch failed: {exc}")
        return result

    json_refs = sorted(set(re.findall(r'["\']([a-zA-Z0-9_./-]+\.json)["\']', html)))
    print("iRates capex.html discovered JSON refs:", json_refs)

    for ref in json_refs:
        url = ref if ref.startswith("http") else IRATES_BASE + ref.lstrip("./")
        try:
            jr = requests.get(url, headers=BROWSER_HEADERS, timeout=25)
            if jr.status_code != 200:
                continue
            payload = jr.json()
        except Exception as exc:
            warnings.append(f"iRates JSON {ref}: {exc}")
            continue

        if not isinstance(payload, dict):
            continue

        top_keys = list(payload.keys())
        print(f"iRates {ref} top keys ({len(top_keys)}):", top_keys[:10])

        # Pattern A: top-level keys are dates "YYYY-MM-DD" containing entity dicts
        date_keys = [k for k in top_keys if re.match(r"^\d{4}-\d{2}-\d{2}$", k)]
        if date_keys:
            sample_day = payload[date_keys[-1]]
            if isinstance(sample_day, dict):
                print(f"iRates {ref} latest day ({date_keys[-1]}) keys:", list(sample_day.keys())[:12])
            for d_str in date_keys:
                day_obj = payload.get(d_str)
                if not isinstance(day_obj, dict):
                    continue
                containers = [day_obj]
                for subk in ("names", "single_names", "entities", "cds", "chain", "board", "sn", "credit"):
                    if isinstance(day_obj.get(subk), dict):
                        containers.append(day_obj[subk])
                for cont in containers:
                    for k, v in cont.items():
                        tk = _match_ticker(k)
                        if not tk:
                            continue
                        bp, approx = _extract_bp_from_val(v)
                        if bp is not None:
                            result[tk][d_str] = {"bp": bp, "src": "iRates", "approx": approx}

        # Pattern B: top-level or nested keyed by company/ticker
        for subk in (None, "names", "entities", "single_names", "cds", "series", "chain"):
            container = payload if subk is None else payload.get(subk)
            if not isinstance(container, dict):
                continue
            for k, v in container.items():
                tk = _match_ticker(k)
                if not tk:
                    continue
                if isinstance(v, dict):
                    for dk, dv in v.items():
                        if re.match(r"^\d{4}-\d{2}-\d{2}$", str(dk)):
                            bp, approx = _extract_bp_from_val(dv)
                            if bp is not None:
                                result[tk][str(dk)] = {"bp": bp, "src": "iRates", "approx": approx}
                    if isinstance(v.get("dates"), list):
                        vals = v.get("spread_bp") or v.get("spread") or v.get("bp") or v.get("values") or []
                        for d_str, dv in zip(v["dates"], vals):
                            bp, approx = _extract_bp_from_val(dv)
                            if bp is not None:
                                result[tk][str(d_str)] = {"bp": bp, "src": "iRates", "approx": approx}
                elif isinstance(v, list):
                    for item in v:
                        if isinstance(item, dict):
                            d_str = item.get("date") or item.get("d") or item.get("dt")
                            if d_str and re.match(r"^\d{4}-\d{2}-\d{2}$", str(d_str)):
                                bp, approx = _extract_bp_from_val(item)
                                if bp is not None:
                                    result[tk][str(d_str)] = {"bp": bp, "src": "iRates", "approx": approx}

    found_summary = {tk: len(pts) for tk, pts in result.items() if pts}
    print("iRates extracted counts:", found_summary)
    return result


def _extract_bp_from_val(v: Any) -> Tuple[Optional[float], bool]:
    if isinstance(v, (int, float)) and not pd.isna(v) and 1 <= float(v) <= 10000:
        return round(float(v), 1), False
    if isinstance(v, dict):
        approx = bool(v.get("approx") or v.get("from_upfront") or v.get("quote") == "upfront")
        for key in ("spread_bp", "spread", "bp", "mid_bp", "median_bp", "cds_5y", "5y", "value", "level"):
            val = v.get(key)
            if isinstance(val, (int, float)) and not pd.isna(val) and 1 <= float(val) <= 10000:
                return round(float(val), 1), approx
    return None, False


def _load_dtcc_cache() -> Dict[str, Any]:
    if CACHE_FILE.exists():
        try:
            return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"scanned_dates": [], "records": {}}


def _parse_dtcc_day(d_str: str) -> Dict[str, Dict[str, Any]]:
    """Download and parse a single day's DTCC SEC Credits cumulative ZIP."""
    global _DTCC_LOGGED
    date_us = d_str.replace("-", "_")
    url = DTCC_SEC_URL.format(date_us=date_us)
    resp = requests.get(url, headers=BROWSER_HEADERS, timeout=25)
    if resp.status_code == 404:
        return {}
    resp.raise_for_status()

    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
    if not csv_names:
        return {}

    with zf.open(csv_names[0]) as f:
        df = pd.read_csv(f, low_memory=False)

    if df.empty:
        return {}

    cols_lower = {c.lower(): c for c in df.columns}

    if not _DTCC_LOGGED:
        _DTCC_LOGGED = True
        non_empty_cols = [c for c in df.columns if df[c].notna().any()]
        print(f"DTCC {d_str} rows={len(df)}, non-empty cols ({len(non_empty_cols)}):", non_empty_cols[:40])
        for c in non_empty_cols:
            if any(k in c.lower() for k in ("underl", "entity", "ref", "prod", "spread", "price", "fixed", "other payment")):
                samples = df[c].dropna().astype(str).unique()[:4].tolist()
                print(f"  col [{c}]: {samples}")

    def pick_col(candidates: List[str]) -> Optional[str]:
        for cand in candidates:
            for cl, orig in cols_lower.items():
                if cand in cl:
                    return orig
        return None

    # Candidate columns that may contain reference entity names or descriptions
    entity_cols = [
        orig
        for cl, orig in cols_lower.items()
        if any(k in cl for k in ("reference entity", "underlier", "underlying", "product name", "custom basket"))
    ]
    col_exp = pick_col(["expiration date", "maturity date"])
    col_eff = pick_col(["effective date", "execution timestamp", "event timestamp"])
    col_spread = pick_col(["spread-leg 1", "spread leg 1", "spread"])
    col_fixed = pick_col(["fixed rate-leg 1", "fixed rate"])
    col_price = pick_col(["price"])
    col_upfront = pick_col(["other payment amount", "upfront"])
    col_upfront_type = pick_col(["other payment type"])
    col_notional = pick_col(["notional amount-leg 1", "notional amount"])
    col_action = pick_col(["action type"])
    col_src_id = pick_col(["underlier id source-leg 1", "underlier id source"])

    if not entity_cols:
        return {}

    if col_action:
        act = df[col_action].astype(str).str.upper()
        df = df[act.isin(["NEWT", "NEW", "MODI", "CORR"])]

    def _upfront_to_spread_bp(upf_frac: float, coupon_bp: float, tenor_yrs: float = 5.0) -> Optional[float]:
        """Convert upfront fraction (upfront/notional) + running coupon (bp) to par spread (bp)
        via flat-hazard RPV01 (40% recovery, 4.5% SOFR discount)."""
        import math
        r = 0.045
        rec = 0.40
        c = coupon_bp / 10000.0
        # Solve (s - c) * RPV01(s) = upf_frac by fixed-point iteration
        s = max(0.0005, c + upf_frac / max(tenor_yrs * 0.85, 1.0))
        for _ in range(12):
            h = max(0.0001, s / (1.0 - rec))
            k = r + h
            rpv01 = (1.0 - math.exp(-k * tenor_yrs)) / k
            if rpv01 <= 0.1:
                return None
            s_new = c + upf_frac / rpv01
            if abs(s_new - s) < 1e-6:
                s = s_new
                break
            s = max(0.0001, s_new)
        bp_val = s * 10000.0
        return bp_val if 5.0 <= bp_val <= 6000.0 else None

    day_vals: Dict[str, List[Tuple[float, bool]]] = {t["ticker"]: [] for t in TARGETS}
    trade_dt = pd.Timestamp(d_str)

    for _, row in df.iterrows():
        ent = " ".join(str(row.get(c, "")) for c in entity_cols if pd.notna(row.get(c)))
        # Skip multi-entity basket / index rows that match more than one target company
        matched_tks = []
        low_ent = ent.lower()
        for t in TARGETS:
            for alias in t["aliases"]:
                hit = (
                    bool(re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low_ent))
                    if len(alias) <= 4
                    else (alias in low_ent)
                )
                if hit:
                    matched_tks.append(t["ticker"])
                    break
        if len(matched_tks) != 1:
            continue
        tk = matched_tks[0]

        # Filter to ~5Y tenor (3.8 to 6.2 years to expiration)
        tenor_yrs = 5.0
        if col_exp and pd.notna(row.get(col_exp)):
            exp_dt = pd.to_datetime(row.get(col_exp), errors="coerce")
            if pd.notna(exp_dt):
                eff_dt = pd.to_datetime(row.get(col_eff), errors="coerce") if col_eff else trade_dt
                ref_dt = eff_dt if pd.notna(eff_dt) else trade_dt
                yrs = (exp_dt - ref_dt).days / 365.25
                if not (3.8 <= yrs <= 6.2):
                    continue
                tenor_yrs = yrs

        bp: Optional[float] = None
        approx = False

        # Parse fixed coupon if present (standard CDS coupons are 100bp=0.01 or 500bp=0.05)
        coupon_bp: Optional[float] = None
        if col_fixed and pd.notna(row.get(col_fixed)):
            try:
                fx = float(str(row.get(col_fixed)).replace(",", "").strip())
                if 0 < fx < 0.2:
                    coupon_bp = fx * 10000.0
                elif 10 <= fx <= 1000:
                    coupon_bp = fx
            except Exception:
                pass

        # For CoreWeave (HY 500bp CDS), ignore non-CDS DDTL loan swaps lacking 500bp coupon
        if tk == "CRWV" and (coupon_bp is None or coupon_bp < 450):
            continue

        # 1) Prioritize direct running spread when present (exact quote for IG names)
        if col_spread and pd.notna(row.get(col_spread)):
            try:
                sp = float(str(row.get(col_spread)).replace(",", "").strip())
                src_id = str(row.get(col_src_id, "")).upper() if col_src_id else ""
                if coupon_bp is None and src_id and "RED" not in src_id:
                    sp = -1.0
                if ((coupon_bp is not None and coupon_bp >= 450) or tk == "CRWV") and (1.0 <= sp <= 65.0):
                    eff_coupon = coupon_bp if (coupon_bp is not None and coupon_bp >= 450) else 500.0
                    est = _upfront_to_spread_bp(sp / 100.0, eff_coupon, tenor_yrs)
                    if est is not None:
                        bp = est
                        approx = True
                elif 0 < sp < 0.5:
                    bp = sp * 10000.0
                elif 1 <= sp <= 5000:
                    bp = sp
            except Exception:
                pass

        # 2) UFRO (Upfront) payment fallback ONLY for 500bp-coupon HY CDS (e.g. CRWV / SFTBY),
        # because DTCC reports unsigned upfront magnitudes that distort 100bp IG contracts trading below 100bp.
        upf_type = str(row.get(col_upfront_type, "")).upper() if col_upfront_type else ""
        if (
            bp is None
            and tk in ("CRWV", "SFTBY")
            and "UFRO" in upf_type
            and col_upfront
            and col_notional
            and pd.notna(row.get(col_upfront))
            and pd.notna(row.get(col_notional))
        ):
            try:
                upf_parts = str(row.get(col_upfront)).split(";")
                type_parts = upf_type.split(";")
                ufro_idx = next((i for i, tp in enumerate(type_parts) if "UFRO" in tp), 0)
                upf_raw = upf_parts[ufro_idx] if ufro_idx < len(upf_parts) else upf_parts[0]
                notl_raw = str(row.get(col_notional)).split(";")[0].strip()
                if "+" not in notl_raw and coupon_bp is not None and coupon_bp >= 450:
                    upf = float(upf_raw.replace(",", "").strip())
                    notl = float(notl_raw.replace(",", "").strip())
                    if notl > 0:
                        upf_frac = upf / notl
                        if -0.25 <= upf_frac <= 0.65:
                            est = _upfront_to_spread_bp(upf_frac, coupon_bp, tenor_yrs)
                            if est is not None:
                                bp = est
                                approx = True
            except Exception:
                pass

        # 3) Price-quoted CDS fallback
        if bp is None and col_price and pd.notna(row.get(col_price)):
            try:
                px = float(str(row.get(col_price)).replace(",", "").strip())
                if 40 < px < 120 and coupon_bp is not None:
                    est = _upfront_to_spread_bp((100.0 - px) / 100.0, coupon_bp, tenor_yrs)
                    if est is not None:
                        bp = est
                        approx = True
            except Exception:
                pass

        if bp is not None and 5 <= bp <= 6000:
            day_vals[tk].append((bp, approx))

    out: Dict[str, Dict[str, Any]] = {}
    for tk, items in day_vals.items():
        if items:
            # Prefer exact spread prints when both exact and upfront-approximated prints exist on the same day
            exact_items = [x for x in items if not x[1]]
            chosen = exact_items if exact_items else items
            bps = sorted(x[0] for x in chosen)
            med = bps[len(bps) // 2]
            approx_flag = all(x[1] for x in chosen)
            out[tk] = {"bp": round(med, 1), "src": "DTCC", "approx": approx_flag}
    return out


def _supplement_from_dtcc(
    merged: Dict[str, Dict[str, Dict[str, Any]]],
    warnings: List[str],
    lookback_days: int = 95,
) -> None:
    """Incrementally fetch DTCC SEC Credits ZIPs for missing/recent weekdays."""
    cache = _load_dtcc_cache()
    scanned = set(cache.get("scanned_dates", []))
    cached_records: Dict[str, Dict[str, Dict[str, Any]]] = cache.get("records", {})

    today = dt.date.today()
    # Always re-check last 3 weekdays for provisional -> final updates; scan older missing days once
    target_days: List[str] = []
    for delta in range(1, lookback_days + 1):
        d = today - dt.timedelta(days=delta)
        if d.weekday() >= 5:
            continue
        ds = d.strftime("%Y-%m-%d")
        if delta <= 4 or ds not in scanned:
            target_days.append(ds)

    # Cap fresh downloads per run to keep Actions fast (e.g. ~25 days per run if cold cache)
    # Note: if iRates already populated history, we only need recent 10 days from DTCC!
    irates_has_history = sum(1 for v in merged.values() if len(v) >= 10) >= 5
    max_fetch = 10 if irates_has_history else 45

    fetched_cnt = 0
    for ds in target_days[:max_fetch]:
        try:
            day_res = _parse_dtcc_day(ds)
            if day_res:
                cached_records[ds] = day_res
            scanned.add(ds)
            fetched_cnt += 1
        except Exception as exc:
            warnings.append(f"DTCC {ds}: {exc}")

    # Prune cache older than 120 days
    cutoff = (today - dt.timedelta(days=120)).strftime("%Y-%m-%d")
    cached_records = {d: v for d, v in cached_records.items() if d >= cutoff}
    scanned = {d for d in scanned if d >= cutoff}

    write_json_atomic(CACHE_FILE, {"scanned_dates": sorted(scanned), "records": cached_records})
    print(f"DTCC supplement: fetched {fetched_cnt} days, cached {len(cached_records)} active days")

    # Merge DTCC into missing dates only (iRates takes priority)
    for ds, day_map in cached_records.items():
        for tk, info in day_map.items():
            if tk in merged and ds not in merged[tk]:
                merged[tk][ds] = info


def _find_lookback_delta(dates: List[str], values: List[float], days_back: int) -> Optional[float]:
    if len(dates) < 2:
        return None
    last_dt = dt.date.fromisoformat(dates[-1])
    last_v = values[-1]
    target_dt = last_dt - dt.timedelta(days=days_back)
    min_dt = target_dt - dt.timedelta(days=7)

    # Closest observation on or up to 7 days before target_dt (matching reference methodology)
    best_v: Optional[float] = None
    for d_str, v in zip(dates[:-1], values[:-1]):
        cur_dt = dt.date.fromisoformat(d_str)
        if min_dt <= cur_dt <= target_dt:
            best_v = v
    if best_v is None:
        return None
    return round(last_v - best_v, 1)


def main() -> int:
    warnings: List[str] = []

    merged = _extract_from_irates(warnings)
    _supplement_from_dtcc(merged, warnings, lookback_days=95)

    cutoff_95 = (dt.date.today() - dt.timedelta(days=95)).strftime("%Y-%m-%d")
    items: List[Dict[str, Any]] = []
    latest_global_date: Optional[str] = None
    active_count = 0

    for t in TARGETS:
        tk = t["ticker"]
        pts_map = {d: v for d, v in merged.get(tk, {}).items() if d >= cutoff_95}
        if len(pts_map) >= 5:
            med_bp = sorted(v["bp"] for v in pts_map.values())[len(pts_map) // 2]
            pts_map = {
                d: v for d, v in pts_map.items()
                if med_bp * 0.4 <= v["bp"] <= med_bp * 2.5
            }
        sorted_dates = sorted(pts_map.keys())
        values = [pts_map[d]["bp"] for d in sorted_dates]
        sources = [pts_map[d]["src"] for d in sorted_dates]
        approxs = [pts_map[d]["approx"] for d in sorted_dates]

        if sorted_dates:
            active_count += 1
            last_d = sorted_dates[-1]
            if latest_global_date is None or last_d > latest_global_date:
                latest_global_date = last_d
            last_bp = values[-1]
            prev_chg = round(values[-1] - values[-2], 1) if len(values) >= 2 else None
            chg_7d = _find_lookback_delta(sorted_dates, values, 7)
            chg_30d = _find_lookback_delta(sorted_dates, values, 30)
            last_src = sources[-1]
            last_approx = approxs[-1]
        else:
            last_d = None
            last_bp = None
            prev_chg = None
            chg_7d = None
            chg_30d = None
            last_src = None
            last_approx = False

        items.append(
            {
                "ticker": tk,
                "name": t["name"],
                "group": t["group"],
                "latest_bp": safe_round(last_bp, 1),
                "latest_date": last_d,
                "latest_source": last_src,
                "is_approx": last_approx,
                "prev_chg": prev_chg,
                "chg_7d": chg_7d,
                "chg_30d": chg_30d,
                "dates": sorted_dates,
                "values": values,
            }
        )

    # Risk regime assessment based on widening spreads
    wide_30d = sum(1 for x in items if x["chg_30d"] is not None and x["chg_30d"] >= 25)
    stress_names = [x["ticker"] for x in items if x["latest_bp"] is not None and x["latest_bp"] >= 350]
    if wide_30d >= 3 or any((x["chg_30d"] or 0) >= 150 for x in items):
        regime = {
            "code": "stress",
            "label": "AI 信用利差走阔 · 警惕",
            "short": "红灯 · 走阔",
            "level": "red",
            "summary": f"部分 AI 算力链信用保护成本显著抬升（重点关注: {', '.join(stress_names[:3]) or '高弹性标的'}）。",
        }
    elif wide_30d >= 1 or stress_names:
        regime = {
            "code": "watch",
            "label": "局部信用承压 · 关注",
            "short": "黄灯 · 关注",
            "level": "yellow",
            "summary": "大盘科技巨头 CDS 保持低位，但高杠杆算力基础设施 CDS 处于高位区间。",
        }
    else:
        regime = {
            "code": "calm",
            "label": "AI 信用环境平稳 · 正常",
            "short": "绿灯 · 平稳",
            "level": "green",
            "summary": "Mag 7 与 AI 基建链 5Y CDS 利差整体稳定，未见显著信用风险定价。",
        }

    payload = {
        "module": "ai_risk",
        "title": "AI 风险监测 · 热门 5Y CDS",
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "latest_date": latest_global_date or dt.date.today().strftime("%Y-%m-%d"),
        "active_count": active_count,
        "total_count": len(TARGETS),
        "regime": regime,
        "cds_items": items,
        "attribution": "优先使用 iRates (irates.today)，缺失日期用 DTCC SEC 公开单名成交补充。",
        "warnings": warnings,
    }

    write_json_atomic(OUT_FILE, payload)
    print(f"Wrote {OUT_FILE} ({active_count}/{len(TARGETS)} active, latest={payload['latest_date']})")
    if warnings:
        print("Warnings:", warnings[:10], file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
