"""Aggregate status across all dashboard modules -> docs/data/overview.json."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, Dict, List

from common import write_json_atomic

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "docs" / "data"
OUT_FILE = DATA_DIR / "overview.json"


def archive_closes(modules, dates, history):
    """Keep one latest build per US trading date. Never compare across missing sessions."""
    if not dates:
        return [], []
    last = dates[-1]
    snapshot = {}
    for m in modules:
        signals = (m.get("regime") or {}).get("indices") or {m["id"]: m.get("regime") or {}}
        for key, r in signals.items():
            if r.get("level") in ("red", "yellow", "green", "warning", "bullish", "neutral"):
                snapshot[key] = {"label": r["label"], "level": r["level"]}
    by_day = {x["close"]:x for x in history if x["close"] in dates[-30:]}
    by_day[last] = {"close":last, "signals":snapshot}
    changes = []
    previous = by_day.get(dates[-2], {}).get("signals", {}) if len(dates)>1 else {}
    for key, now in snapshot.items():
        old = previous.get(key)
        if old and old["level"] != now["level"]:
            changes.append({"key":key, "before":old, "after":now})
    return [by_day[day] for day in sorted(by_day)], changes


def main() -> int:
    modules: List[Dict[str, Any]] = []

    liq_path = DATA_DIR / "liquidity.json"
    if liq_path.exists():
        liq = json.loads(liq_path.read_text(encoding="utf-8"))
        liq_hl = []
        for key, label, unit in [("net_liq_t", "净流动性", "T"),
                                 ("hy_oas_bp", "HY OAS", " bp"),
                                 ("sofr_upper_bp", "SOFR-上限", " bp")]:
            value = liq["kpis"].get(key)
            day = liq.get("observations", {}).get(key, {}).get("date")
            text = f"{value}{unit}" if value is not None else "缺数"
            liq_hl.append(f"{label} {text}" + (f" ({day})" if day else ""))
        gw = liq.get("gamma_weather")
        if gw and gw.get("weather_en"):
            flip_txt = f"Flip {gw['gamma_flip']:.0f}" if gw.get("gamma_flip") is not None else "Flip --"
            liq_hl.append(f"SPX GEX: {gw['weather_en']} ({flip_txt})")
        modules.append(
            {
                "id": "liquidity",
                "title": "美股宏观流动性",
                "status": "active",
                "latest_date": liq.get("latest_date"),
                "regime": liq.get("regime"),
                "highlights": liq_hl,
            }
        )

    eps_path = DATA_DIR / "eps.json"
    if eps_path.exists():
        eps = json.loads(eps_path.read_text(encoding="utf-8"))
        k = eps.get("kpis", {})
        modules.append(
            {
                "id": "earnings",
                "title": "盈利预期 (SPX & SOX)",
                "status": "active",
                "latest_date": eps.get("latest_eps_date"),
                "regime": eps.get("regime"),
                "highlights": [
                    eps.get("regime", {}).get("summary", "盈利评级待更新"),
                    f"28E P/E: {k.get('spx_pe_28', 'N/A')}x / {k.get('sox_pe_28', 'N/A')}x",
                ],
            }
        )

    ai_path = DATA_DIR / "ai_risk.json"
    if ai_path.exists():
        ai = json.loads(ai_path.read_text(encoding="utf-8"))
        top_items = sorted((x for x in ai.get("cds_items", []) if x.get("eligible")),
                           key=lambda x: x["latest_bp"], reverse=True)
        hl = [f"有效报价 {len(top_items)}/{ai.get('total_count', 0)}"]
        hl.extend(f"{x['ticker']} {x['latest_bp']}bp ({x['latest_date']})" for x in top_items[:3])
        modules.append(
            {
                "id": "ai_risk",
                "title": "AI 风险 · 热门 5Y CDS",
                "status": "active",
                "latest_date": ai.get("latest_date"),
                "regime": ai.get("regime"),
                "highlights": hl or [f"{ai.get('active_count', 0)}/{ai.get('total_count', 12)} 标的有数据"],
            }
        )

    capex_path = DATA_DIR / "ai_capex.json"
    if capex_path.exists():
        cx = json.loads(capex_path.read_text(encoding="utf-8"))
        ck = cx.get("kpis", {})
        c27 = ck.get("total_2027_b")
        c27_4w = ck.get("total_2027_4w_pct")
        s5 = ck.get("sum_5y_t")
        lq = ck.get("latest_qtr_label")
        lqb = ck.get("latest_qtr_b")
        modules.append(
            {
                "id": "ai_capex",
                "title": "AI Capex · 资本开支预期",
                "status": "active",
                "latest_date": cx.get("latest_date"),
                "regime": cx.get("regime"),
                "highlights": [
                    f"5大巨头 27E ${c27}B ({c27_4w:+.1f}% 4W)" if (c27 is not None and c27_4w is not None) else "27E 共识加载中",
                    f"27E–31E 累计 ${s5}T" if s5 is not None else "5年累计加载中",
                    f"{lq} 实际 ${lqb}B" if (lq and lqb is not None) else "历史季度自动同步",
                ],
            }
        )

    ashare_path = DATA_DIR / "ashare.json"
    if ashare_path.exists():
        cn = json.loads(ashare_path.read_text(encoding="utf-8"))
        ak = cn.get("kpis", {})
        vol_t = ak.get("total_turnover_t")
        vol_chg = ak.get("turnover_chg_1d_pct")
        vol_text = "成交额待核验"
        if vol_t is not None:
            vol_text = ("盘中累计" if cn.get("session") == "intraday" else "总成交额") + f" {vol_t:.2f}万亿"
            if vol_chg is not None and cn.get("session") != "intraday":
                vol_text += f" ({vol_chg:+.1f}%)"
        sse_v = ak.get("sse_latest")
        sse_c = ak.get("sse_chg_1d")
        modules.append(
            {
                "id": "ashare",
                "title": "A股市场与总成交额",
                "status": "active",
                "latest_date": cn.get("latest_date"),
                "regime": cn.get("regime"),
                "highlights": [
                    vol_text,
                    f"上证 {sse_v:.1f} ({sse_c:+.2f}%)" if (sse_v is not None and sse_c is not None) else "上证加载中",
                    f"领涨: {ak.get('best_1d', '--')}",
                ],
            }
        )

    # Planned extensible modules
    modules.extend(
        [
            {
                "id": "breadth",
                "title": "市场宽度与情绪指标",
                "status": "planned",
                "description": "预留模块：未来可接入 RSP/SPY、200日均线以上个股占比、Put/Call Ratio。",
            },
        ]
    )

    market = DATA_DIR / "narrative_market.json"
    dates = sorted(json.loads(market.read_text())) if market.exists() else []
    history = json.loads(OUT_FILE.read_text()).get("history", []) if OUT_FILE.exists() else []
    archive, changes = archive_closes(modules, dates, history)
    payload = {
        "history": archive,
        "changes": changes,
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "modules": modules,
    }
    write_json_atomic(OUT_FILE, payload)
    print(f"Wrote {OUT_FILE} with {len(modules)} module entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
