"""Pure computations shared by the published snapshots and scheduled refresh."""
import datetime as dt
from zoneinfo import ZoneInfo


def rating(level, label, summary="", code=None):
    return dict(level=level, label=label, short=label, summary=summary, code=code or level)


def earnings_rating(rows):
    groups = {}
    for name in ("SPX", "SOX"):
        pair = sorted((r for r in rows if r["name"].startswith(name)), key=lambda r:r["name"])
        changes = [r.get("rev_1m") for r in pair]
        if len(pair) != 2 or None in changes:
            groups[name] = rating("unknown", "数据不足")
            continue
        if max(changes) < 0:
            r = rating("red" if all(x["signal_level"] == "red" for x in pair) else "yellow", "两年预期下修")
        elif min(changes) > 0:
            r = rating("yellow", "上修放缓") if any(x["signal_level"] == "yellow" for x in pair) else rating("green", "两年预期上修")
        elif min(changes) < 0:
            r = rating("yellow", "远近端分化")
        else:
            r = rating("neutral", "持平或上修")
        r["summary"] = " / ".join(f"{v:+.2f}%" for v in changes)
        groups[name] = r
    levels = [r["level"] for r in groups.values()]
    if "unknown" in levels:
        result = rating("unknown", "盈利数据不足")
    elif levels == ["red", "red"]:
        result = rating("red", "大盘与半导体同步下修", code="downgrade")
    elif levels == ["green", "green"]:
        result = rating("green", "大盘与半导体同步上修")
    elif len({r["label"] for r in groups.values()}) > 1:
        result = rating("yellow", "大盘与半导体盈利分化", code="divergence")
    else:
        result = rating("yellow" if "yellow" in levels else "neutral", groups["SPX"]["label"])
    result["summary"] = " · ".join(f"{name} {r['label']}" for name, r in groups.items())
    result["indices"] = groups
    return result


CDS_MAX_AGE = 7


def cds_snapshot(items, today):
    active = []
    for x in items:
        day = x.get("latest_date")
        age = (today - dt.date.fromisoformat(day)).days if day else None
        x["age_days"] = age
        x["eligible"] = (age is not None and 0 <= age <= CDS_MAX_AGE
                         and x.get("latest_bp") is not None and not x.get("is_approx"))
        if x["eligible"]:
            active.append(x)
    high = [x["ticker"] for x in active if x["latest_bp"] >= 350]
    widening = [x for x in active if (x.get("chg_30d") or 0) >= 25]
    comparable = sum(x.get("chg_30d") is not None for x in active)
    if len(widening) >= 3 or any(x["chg_30d"] >= 150 for x in widening):
        r = rating("red", "信用利差显著走阔", code="stress")
    elif high or widening:
        r = rating("yellow", "局部信用承压", code="watch")
    elif not active or comparable * 2 < len(items):
        r = rating("unknown", "可比样本不足 · 暂停评级")
    else:
        r = rating("green", "有效样本未触发预警", code="calm")
    r["summary"] = (f"利差 ≥350 bp：{'、'.join(high) or '无'} · "
                    f"30 天走阔 ≥25 bp：{'、'.join(x['ticker'] for x in widening) or '无'}"
                    f"（可比 {comparable} 家）" if active else "没有时效内的非估算报价")
    return dict(regime=r, active_count=len(active), max_age_days=CDS_MAX_AGE,
                scored_on=today.isoformat(), total_count=len(items))


def cn_session(day, captured_at):
    """Use fetch start, so a run crossing the close cannot certify partial data."""
    local = captured_at.astimezone(ZoneInfo("Asia/Shanghai"))
    if day < local.date().isoformat():
        return "previous"
    if day > local.date().isoformat() or local.time() < dt.time(9, 30):
        return "pending"
    if local.time() < dt.time(15, 30):
        return "intraday"
    return "closed"


def guard_turnover(data, captured_at):
    phase = cn_session(data["latest_date"], captured_at)
    data["session"] = phase
    data["captured_at"] = captured_at.isoformat(timespec="minutes")
    k = data["kpis"]
    if phase in ("pending", "intraday") or not k.get("total_turnover_t"):
        intraday = phase == "intraday" and bool(k.get("total_turnover_t"))
        label = "盘中累计 · 暂停量能评级" if intraday else "成交额待核验"
        data["regime"] = rating("unknown", label)
        for key in ("turnover_chg_1d_pct", "turnover_ma5_t", "turnover_ma20_t", "turnover_pct_rank"):
            k[key] = None
        for key in ("total", "ma5", "ma20"):
            data["turnover"][key][-1] = None
        if not intraday:
            k["total_turnover_t"] = None
    return data


def quarter_num(q):
    year, quarter = q.split("Q")
    return int(year)*4 + int(quarter)-1


def quarter_name(n):
    return f"{n//4}Q{n%4+1}"


def historical_metrics(history):
    values = dict(zip(map(quarter_num, history["quarters"]), history["series"]["TOTAL"]))
    if not values:
        return None, None, None
    last = max(values)
    now, prior = values[last], values.get(last-4)
    window = [values.get(last-i) for i in range(4)]
    yoy = round((now/prior-1)*100, 2) if now is not None and prior else None
    ttm = round(sum(window), 3) if None not in window else None
    return now, yoy, ttm
