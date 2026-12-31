"""Module 04: AI Capex Consensus (2027E-2031E) + Historical Quarterly Actuals -> docs/data/ai_capex.json.

Data Sources:
  1. Forward Consensus (Weekly, 2027E-2031E):
     Reads the 'AI_Capex_Data' sheet from the combined Bloomberg BQL Excel workbook
     in data/bloomberg/ (e.g. Bloomberg_EPS_Capex_Monitor.xlsx).
  2. Historical Quarterly Actuals (Auto-Refreshed, zero manual upload):
     Fetches official GAAP quarterly Capital Expenditures from SEC EDGAR CompanyFacts
     XBRL API (10-Q / 10-K) for MSFT, AMZN, META, GOOG, ORCL, deriving standalone
     Q1/Q2/Q3/Q4 quarters and aligning them to Calendar Quarters (YYYYQ#), with
     Yahoo Finance quarterly_cashflow as fallback.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from dashboard_rules import historical_metrics, quarter_name, quarter_num
from common import safe_round, write_json_atomic

ROOT = Path(__file__).resolve().parent.parent
BLOOMBERG_DIR = ROOT / "data" / "bloomberg"
OUT_FILE = ROOT / "docs" / "data" / "ai_capex.json"

ENTITIES = ["MSFT", "AMZN", "META", "GOOG", "ORCL"]
YEARS = ["2027", "2028", "2029", "2030", "2031"]

SEC_CIKS = {
    "MSFT": "0000789019",
    "AMZN": "0001018724",
    "META": "0001326801",
    "GOOG": "0001652044",
    "ORCL": "0001341439",
}

SEC_CAPEX_TAGS = [
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
    "PropertyPlantAndEquipmentAdditions",
]

SEC_HEADERS = {
    "User-Agent": "USMacroDashboard kaiqijin2001@users.noreply.github.com",
    "Accept": "application/json",
    "Accept-Encoding": "gzip, deflate",
}

XML_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _find_workbook() -> Path:
    if not BLOOMBERG_DIR.exists():
        raise FileNotFoundError(f"Bloomberg directory not found: {BLOOMBERG_DIR}")
    candidates = [
        p
        for p in BLOOMBERG_DIR.iterdir()
        if p.is_file() and p.suffix.lower() == ".xlsx" and not p.name.startswith("~$")
    ]
    if not candidates:
        raise FileNotFoundError(f"No .xlsx files found in {BLOOMBERG_DIR}")
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _excel_serial_to_iso(val: Any) -> Optional[str]:
    if val is None or val == "":
        return None
    s = str(val).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    try:
        num = float(s)
        if 30000 <= num <= 70000:
            d = dt.date(1899, 12, 30) + dt.timedelta(days=int(round(num)))
            return d.isoformat()
    except Exception:
        pass
    return None


def _scale_to_billions(val: float) -> float:
    """Convert raw Bloomberg CAPITAL_EXPEND (usually negative USD) to positive $B."""
    v = abs(val)
    if v >= 1e7:  # Raw USD (e.g. 1.917e11 -> 191.7 B)
        return v / 1e9
    if v >= 1e4:  # Millions USD (e.g. 191700 -> 191.7 B)
        return v / 1e3
    return v  # Already in $B


def load_capex_consensus(xlsx_path: Path) -> Tuple[List[str], Dict[str, Dict[str, List[Optional[float]]]], Dict[str, str]]:
    """Parse AI_Capex_Data sheet using pure stdlib zipfile + ElementTree."""
    with zipfile.ZipFile(xlsx_path, "r") as z:
        ss: List[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            sroot = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in sroot.findall("m:si", XML_NS):
                ss.append("".join(t.text or "" for t in si.findall(".//m:t", XML_NS)))

        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        rmap = {r.attrib["Id"]: r.attrib["Target"] for r in rels}

        target_xml: Optional[str] = None
        for sh in wb.findall(".//m:sheet", XML_NS):
            name = sh.attrib.get("name", "")
            if "capex" in name.lower():
                rid = sh.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]
                target_xml = "xl/" + rmap[rid].lstrip("/")
                break
        if not target_xml:
            raise ValueError(f"Could not find 'AI_Capex_Data' sheet in {xlsx_path.name}")

        root = ET.fromstring(z.read(target_xml))
        rows: Dict[int, Dict[str, Any]] = {}
        for row in root.findall(".//m:sheetData/m:row", XML_NS):
            rnum = int(row.attrib["r"])
            rmap_c: Dict[str, Any] = {}
            for c in row.findall("m:c", XML_NS):
                ref = c.attrib["r"]
                col = re.match(r"[A-Z]+", ref).group(0)
                t = c.attrib.get("t", "")
                v_el = c.find("m:v", XML_NS)
                is_el = c.find("m:is", XML_NS)
                val: Any = None
                if t == "s" and v_el is not None:
                    val = ss[int(v_el.text)]
                elif t == "inlineStr" and is_el is not None:
                    val = "".join(x.text or "" for x in is_el.findall(".//m:t", XML_NS))
                elif t == "e":
                    val = None
                elif v_el is not None:
                    val = v_el.text
                rmap_c[col] = val
            rows[rnum] = rmap_c

    meta = {
        "bql_field": str(rows.get(1, {}).get("C", "CAPITAL_EXPEND") or "CAPITAL_EXPEND"),
        "period_type": str(rows.get(1, {}).get("E", "FPT=A") or "FPT=A"),
        "source_file": xlsx_path.name,
    }

    # Find header row with 'Date' in col A
    header_row = None
    for r in sorted(rows):
        if r <= 15 and str(rows[r].get("A", "")).strip().lower() == "date":
            header_row = r
            break
    if header_row is None:
        raise ValueError("Could not find 'Date' header row in AI_Capex_Data")

    col_mapping: Dict[str, Tuple[str, str]] = {}
    for col, hdr in rows[header_row].items():
        if col == "A" or not hdr:
            continue
        m = re.match(r"^([A-Z]+)[_\-\s]+(20\d{2})$", str(hdr).strip().upper())
        if m and m.group(1) in ENTITIES and m.group(2) in YEARS:
            col_mapping[col] = (m.group(1), m.group(2))

    # Extract dated rows
    dated_records: Dict[str, Dict[Tuple[str, str], Optional[float]]] = {}
    for r in sorted(rows):
        if r <= header_row:
            continue
        iso = _excel_serial_to_iso(rows[r].get("A"))
        if not iso:
            continue
        rec: Dict[Tuple[str, str], Optional[float]] = {}
        has_any = False
        for col, (tk, yr) in col_mapping.items():
            raw_v = rows[r].get(col)
            if raw_v is None or raw_v == "":
                rec[(tk, yr)] = None
            else:
                try:
                    num = float(raw_v)
                    rec[(tk, yr)] = round(_scale_to_billions(num), 2)
                    has_any = True
                except Exception:
                    rec[(tk, yr)] = None
        if has_any:
            dated_records[iso] = rec

    dates = sorted(dated_records.keys())
    series: Dict[str, Dict[str, List[Optional[float]]]] = {
        tk: {yr: [] for yr in YEARS} for tk in ENTITIES + ["TOTAL"]
    }
    for d in dates:
        rec = dated_records[d]
        for yr in YEARS:
            total = 0.0
            valid_cnt = 0
            for tk in ENTITIES:
                v = rec.get((tk, yr))
                series[tk][yr].append(v)
                if v is not None:
                    total += v
                    valid_cnt += 1
            series["TOTAL"][yr].append(round(total, 2) if valid_cnt == len(ENTITIES) else None)

    return dates, series, meta


def _quarter_label(start_d: dt.date, end_d: dt.date) -> str:
    """Map a ~90-day period to its Calendar Quarter YYYYQ# via midpoint."""
    mid = start_d + dt.timedelta(days=(end_d - start_d).days // 2)
    q = (mid.month - 1) // 3 + 1
    return f"{mid.year}Q{q}"


def _fetch_sec_quarterly_capex(ticker: str, cik: str, warnings: List[str]) -> Dict[str, float]:
    """Fetch standalone quarterly Capex ($B) from SEC EDGAR CompanyFacts XBRL API."""
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    resp = requests.get(url, headers=SEC_HEADERS, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    us_gaap = data.get("facts", {}).get("us-gaap", {})

    # Collect (start, end) -> (filed, val_usd) across candidate tags (first matching tag with rich history wins,
    # merging missing periods from secondary tags if needed)
    periods: Dict[Tuple[dt.date, dt.date], Tuple[str, float]] = {}
    chosen_tag = None
    for tag in SEC_CAPEX_TAGS:
        units = us_gaap.get(tag, {}).get("units", {}).get("USD", [])
        if not units:
            continue
        tag_periods: Dict[Tuple[dt.date, dt.date], Tuple[str, float]] = {}
        for item in units:
            form = str(item.get("form", ""))
            if not (form.startswith("10-Q") or form.startswith("10-K")):
                continue
            s_str = item.get("start")
            e_str = item.get("end")
            val = item.get("val")
            filed = str(item.get("filed", ""))
            if not s_str or not e_str or val is None:
                continue
            try:
                sd = dt.date.fromisoformat(s_str[:10])
                ed = dt.date.fromisoformat(e_str[:10])
                fv = abs(float(val))
            except Exception:
                continue
            if ed.year < 2021:
                continue
            key = (sd, ed)
            prev = tag_periods.get(key)
            if prev is None or filed >= prev[0]:
                tag_periods[key] = (filed, fv)
        if len(tag_periods) >= 12:
            periods = tag_periods
            chosen_tag = tag
            break
        elif len(tag_periods) > len(periods):
            periods = tag_periods
            chosen_tag = tag

    if not periods:
        warnings.append(f"SEC EDGAR {ticker}: no Capex XBRL facts found")
        return {}

    # Separate standalone quarters (~90d), 6M (~180d), 9M (~270d), FY (~365d)
    q_direct: Dict[Tuple[dt.date, dt.date], float] = {}
    ytd6: Dict[Tuple[dt.date, dt.date], float] = {}
    ytd9: Dict[Tuple[dt.date, dt.date], float] = {}
    fy12: Dict[Tuple[dt.date, dt.date], float] = {}

    for (sd, ed), (_, val) in periods.items():
        days = (ed - sd).days
        if 70 <= days <= 105:
            q_direct[(sd, ed)] = val
        elif 160 <= days <= 200:
            ytd6[(sd, ed)] = val
        elif 250 <= days <= 290:
            ytd9[(sd, ed)] = val
        elif 345 <= days <= 385:
            fy12[(sd, ed)] = val

    # Derive missing standalone quarters from YTD differences:
    # 1) Q2 = YTD_6M - Q1 (same start date)
    derived: Dict[Tuple[dt.date, dt.date], float] = dict(q_direct)
    for (s6, e6), v6 in ytd6.items():
        q1_match = [(s1, e1, v1) for (s1, e1), v1 in q_direct.items() if abs((s1 - s6).days) <= 5 and e1 < e6]
        if q1_match:
            q1_match.sort(key=lambda x: x[1])
            _, e1, v1 = q1_match[0]
            q2_start = e1 + dt.timedelta(days=1)
            q2_val = v6 - v1
            if q2_val >= 0 and not any(abs((ed - e6).days) <= 5 for (_, ed) in derived):
                derived[(q2_start, e6)] = q2_val

    # 2) Q3 = YTD_9M - YTD_6M (same start date)
    for (s9, e9), v9 in ytd9.items():
        y6_match = [(s6, e6, v6) for (s6, e6), v6 in ytd6.items() if abs((s6 - s9).days) <= 5 and e6 < e9]
        if y6_match:
            y6_match.sort(key=lambda x: x[1])
            _, e6, v6 = y6_match[-1]
            q3_start = e6 + dt.timedelta(days=1)
            q3_val = v9 - v6
            if q3_val >= 0 and not any(abs((ed - e9).days) <= 5 for (_, ed) in derived):
                derived[(q3_start, e9)] = q3_val

    # 3) Q4 = FY_12M - YTD_9M (same start date)
    for (sf, ef), vf in fy12.items():
        y9_match = [(s9, e9, v9) for (s9, e9), v9 in ytd9.items() if abs((s9 - sf).days) <= 5 and e9 < ef]
        if y9_match:
            y9_match.sort(key=lambda x: x[1])
            _, e9, v9 = y9_match[-1]
            q4_start = e9 + dt.timedelta(days=1)
            q4_val = vf - v9
            if q4_val >= 0 and not any(abs((ed - ef).days) <= 5 for (_, ed) in derived):
                derived[(q4_start, ef)] = q4_val

    by_qtr: Dict[str, Tuple[dt.date, float]] = {}
    for (sd, ed), val in sorted(derived.items(), key=lambda x: x[0][1]):
        ql = _quarter_label(sd, ed)
        prev = by_qtr.get(ql)
        if prev is None or ed >= prev[0]:
            by_qtr[ql] = (ed, round(val / 1e9, 3))

    print(f"  SEC EDGAR {ticker} ({chosen_tag}): {len(by_qtr)} quarters")
    return {k: v[1] for k, v in by_qtr.items()}


def _fetch_yf_quarterly_fallback(ticker: str, existing: Dict[str, float], warnings: List[str]) -> Dict[str, float]:
    """Optional Yahoo Finance quarterly_cashflow backfill for any missing recent quarters."""
    try:
        import yfinance as yf  # type: ignore

        t = yf.Ticker(ticker)
        qcf = t.quarterly_cashflow
        if qcf is None or qcf.empty:
            return existing
        row_name = None
        for cand in ("Capital Expenditure", "Capital Expenditures", "Purchase Of PPE"):
            if cand in qcf.index:
                row_name = cand
                break
        if row_name is None:
            return existing
        out = dict(existing)
        for col, val in qcf.loc[row_name].items():
            if val is None or (isinstance(val, float) and val != val):
                continue
            ed = col.date() if hasattr(col, "date") else dt.date.fromisoformat(str(col)[:10])
            sd = ed - dt.timedelta(days=90)
            ql = _quarter_label(sd, ed)
            if ql not in out:
                out[ql] = round(abs(float(val)) / 1e9, 3)
        return out
    except Exception as exc:
        warnings.append(f"yfinance fallback {ticker}: {exc}")
        return existing


def fetch_historical_quarterly(warnings: List[str]) -> Dict[str, Any]:
    """Fetch and align historical quarterly Capex ($B) for all 5 hyperscalers."""
    per_ticker: Dict[str, Dict[str, float]] = {}
    sources = {}
    for tk in ENTITIES:
        qmap: Dict[str, float] = {}
        try:
            qmap = _fetch_sec_quarterly_capex(tk, SEC_CIKS[tk], warnings)
            time.sleep(0.15)  # Polite SEC EDGAR rate limit (<10 req/s)
        except Exception as exc:
            warnings.append(f"SEC EDGAR {tk}: {exc}")
        sources[tk] = {q: "SEC EDGAR" for q in qmap}
        qmap = _fetch_yf_quarterly_fallback(tk, qmap, warnings)
        for q in qmap:
            sources[tk].setdefault(q, "Yahoo Finance")
        per_ticker[tk] = qmap

    cached = {}
    if OUT_FILE.exists():
        try:
            cached = json.loads(OUT_FILE.read_text(encoding="utf-8"))["historical"]
        except (KeyError, OSError, ValueError):
            warnings.append("Historical cache unreadable")
    return align_history(per_ticker, sources, cached)


# Amazon Q2 2026 cash flow statement, purchases of property and equipment
# (gross cash outflow, USD millions). Yahoo omits this quarter.
AMZN_FILING = "https://www.sec.gov/Archives/edgar/data/1018724/000101872426000026/amzn-20260630.htm"


def align_history(per_ticker, sources, cached):
    if "2026Q2" not in per_ticker["AMZN"]:
        per_ticker["AMZN"]["2026Q2"] = 54208 / 1000
        sources["AMZN"]["2026Q2"] = "Amazon 10-Q"
    for tk in ENTITIES:
        for q, v in zip(cached.get("quarters", []), cached.get("series", {}).get(tk, [])):
            if q not in per_ticker[tk] and v is not None:
                per_ticker[tk][q] = v
                source = cached.get("sources", {}).get(tk, {}).get(q, "历史记录")
                sources[tk][q] = source.removesuffix("（缓存）") + "（缓存）"
    complete = set.intersection(*(set(per_ticker[t]) for t in ENTITIES))
    quarters = []
    if complete:
        end = quarter_num(max(complete))
        start = max(end - 15, quarter_num(min(complete)))
        quarters = [quarter_name(i) for i in range(start, end+1)]
    series = {t: [per_ticker[t].get(q) for q in quarters] for t in ENTITIES}
    series["TOTAL"] = [round(sum(row), 3) if None not in row else None
                       for row in zip(*series.values())]
    used = {tk:{q:sources[tk][q] for q in quarters if q in sources[tk]} for tk in ENTITIES}
    return dict(quarters=quarters, series=series, sources=used,
                latest_quarter=quarters[-1] if quarters else None,
                source=" · ".join(sorted({v for labels in used.values() for v in labels.values()})),
                filing=AMZN_FILING if used["AMZN"].get("2026Q2") == "Amazon 10-Q" else None)


def _pct_change(cur: Optional[float], prev: Optional[float]) -> Optional[float]:
    if cur is None or prev is None or prev == 0:
        return None
    return round((cur - prev) / prev * 100.0, 2)


def compute_signals_and_kpis(
    dates: List[str],
    consensus: Dict[str, Dict[str, List[Optional[float]]]],
    historical: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """Compute top-level KPIs, regime label, and 2nd-derivative momentum alerts."""
    n = len(dates)
    idx_last = n - 1
    idx_4w = max(0, n - 5)   # 4 weeks ago (weekly cadence)
    idx_8w = max(0, n - 9)   # 8 weeks ago for 2nd-derivative comparison

    tot = consensus["TOTAL"]
    c27 = tot["2027"][idx_last]
    c27_4w = tot["2027"][idx_4w]
    c27_ytd = tot["2027"][0]
    c27_chg_4w_b = round(c27 - c27_4w, 1) if (c27 is not None and c27_4w is not None) else None
    c27_chg_4w_pct = _pct_change(c27, c27_4w)
    c27_ytd_pct = _pct_change(c27, c27_ytd)

    c31 = tot["2031"][idx_last]
    c31_4w = tot["2031"][idx_4w]
    c31_chg_4w_pct = _pct_change(c31, c31_4w)

    vals_5y = [tot[y][idx_last] for y in YEARS if tot[y][idx_last] is not None]
    sum_5y_b = round(sum(vals_5y), 1) if len(vals_5y) == len(YEARS) else None
    cagr_5y = (
        round(((c31 / c27) ** (1 / 4) - 1) * 100.0, 2)
        if (c27 and c31 and c27 > 0)
        else None
    )

    # Latest historical quarter & TTM
    h_qtrs = historical["quarters"]
    latest_q_b, latest_q_yoy, latest_ttm_b = historical_metrics(historical)

    # 2nd-derivative revision momentum (near-term 27E-28E vs far-term 29E-31E)
    alerts: List[Dict[str, Any]] = []
    near_4w = [
        _pct_change(tot[y][idx_last], tot[y][idx_4w])
        for y in ("2027", "2028")
    ]
    near_prev4w = [
        _pct_change(tot[y][idx_4w], tot[y][idx_8w])
        for y in ("2027", "2028")
    ]
    far_4w = [
        _pct_change(tot[y][idx_last], tot[y][idx_4w])
        for y in ("2029", "2030", "2031")
    ]
    far_prev4w = [
        _pct_change(tot[y][idx_4w], tot[y][idx_8w])
        for y in ("2029", "2030", "2031")
    ]

    near_avg = sum(x for x in near_4w if x is not None) / max(1, len([x for x in near_4w if x is not None]))
    near_prev_avg = sum(x for x in near_prev4w if x is not None) / max(1, len([x for x in near_prev4w if x is not None]))
    far_avg = sum(x for x in far_4w if x is not None) / max(1, len([x for x in far_4w if x is not None]))
    far_prev_avg = sum(x for x in far_prev4w if x is not None) / max(1, len([x for x in far_prev4w if x is not None]))

    # Check individual companies for downgrades or strong upgrades in 2027E / 2030E
    downgraded = []
    for tk in ENTITIES:
        p27 = _pct_change(consensus[tk]["2027"][idx_last], consensus[tk]["2027"][idx_4w])
        p30 = _pct_change(consensus[tk]["2030"][idx_last], consensus[tk]["2030"][idx_4w])
        if (p27 is not None and p27 <= -1.0) or (p30 is not None and p30 <= -2.0):
            downgraded.append(f"{tk} (27E {p27:+.1f}% / 30E {p30:+.1f}%)")

    if downgraded:
        alerts.append(
            {
                "level": "warning",
                "title": "部分巨头远期或近端预期下修",
                "detail": "近4周出现明显下修标的：" + "、".join(downgraded),
            }
        )

    if far_avg < 0 and near_avg >= 0:
        alerts.append(
            {
                "level": "warning",
                "title": "近端强劲 · 远端转弱（剪刀差信号）",
                "detail": f"27–28E 近4周均值 {near_avg:+.1f}%，但 29–31E 远期均值 {far_avg:+.1f}%，市场开始对远期资本开支可持续性降温。",
            }
        )
    elif near_avg > 0 and near_prev_avg > 1.5 and near_avg < near_prev_avg * 0.55:
        alerts.append(
            {
                "level": "warning",
                "title": "近端上修斜率放缓（二阶导减速）",
                "detail": f"27–28E 近4周上修速度 {near_avg:+.1f}%，较前4周 {near_prev_avg:+.1f}% 明显收窄。",
            }
        )

    if near_avg < -0.5 and far_avg < -0.5:
        regime = {"label": "全面下修 · 资本开支收缩预警", "level": "warning"}
    elif far_avg < 0 and near_avg >= 0:
        regime = {"label": "近强远弱 · 远期预期分化", "level": "neutral"}
    elif near_avg >= 1.0 and far_avg >= 0.5:
        regime = {"label": "全面上修 · AI 周期强势", "level": "bullish"}
    else:
        regime = {"label": "高位平台 · 上修斜率趋缓", "level": "neutral"}

    # Fastest & slowest 2027E mover over 4W
    movers = []
    for tk in ENTITIES:
        p = _pct_change(consensus[tk]["2027"][idx_last], consensus[tk]["2027"][idx_4w])
        if p is not None:
            movers.append((p, tk))
    movers.sort(reverse=True)
    top_mover = f"{movers[0][1]} ({movers[0][0]:+.1f}%)" if movers else "N/A"
    weak_mover = f"{movers[-1][1]} ({movers[-1][0]:+.1f}%)" if movers else "N/A"

    kpis = {
        "total_2027_b": c27,
        "total_2027_4w_b": c27_chg_4w_b,
        "total_2027_4w_pct": c27_chg_4w_pct,
        "total_2027_ytd_pct": c27_ytd_pct,
        "total_2031_b": c31,
        "total_2031_4w_pct": c31_chg_4w_pct,
        "sum_5y_b": sum_5y_b,
        "sum_5y_t": safe_round(sum_5y_b / 1000.0, 2) if sum_5y_b is not None else None,
        "cagr_5y_pct": cagr_5y,
        "near_4w_avg_pct": round(near_avg, 2),
        "far_4w_avg_pct": round(far_avg, 2),
        "top_mover_27": top_mover,
        "weak_mover_27": weak_mover,
        "latest_qtr_label": h_qtrs[-1] if h_qtrs else None,
        "latest_qtr_b": latest_q_b,
        "latest_qtr_yoy_pct": latest_q_yoy,
        "latest_ttm_b": latest_ttm_b,
    }
    return kpis, regime, alerts


def main() -> int:
    warnings: List[str] = []
    xlsx_path = _find_workbook()
    print(f"Loading AI Capex consensus from {xlsx_path} ...")
    dates, consensus, meta = load_capex_consensus(xlsx_path)
    print(f"Loaded {len(dates)} weekly consensus dates ({dates[0]} -> {dates[-1]})")

    print("Fetching historical quarterly Capex from SEC EDGAR (with yfinance fallback) ...")
    historical = fetch_historical_quarterly(warnings)

    kpis, regime, alerts = compute_signals_and_kpis(dates, consensus, historical)

    payload = {
        "module": "ai_capex",
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "latest_date": dates[-1] if dates else None,
        "entities": ENTITIES,
        "years": YEARS,
        "meta": meta,
        "regime": regime,
        "kpis": kpis,
        "alerts": alerts,
        "consensus": {
            "dates": dates,
            "series": consensus,
        },
        "historical": historical,
        "warnings": warnings,
    }
    write_json_atomic(OUT_FILE, payload)
    print(
        f"Wrote {OUT_FILE} | 2027E Total=${kpis['total_2027_b']}B | "
        f"5Y Sum=${kpis['sum_5y_t']}T | Hist Qtrs={len(historical['quarters'])} | Warnings={len(warnings)}"
    )
    if warnings:
        for w in warnings:
            print("  WARN:", w)
    return 0


if __name__ == "__main__":
    sys.exit(main())
