"""Daily index trend proxy. Inputs are completed cash-index sessions, not fund positions."""
import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf

from common import write_json_atomic

OUT = Path(__file__).resolve().parents[1] / "docs/data/cta.json"
SYMBOLS = {"SPX":"^GSPC", "NDX":"^NDX", "SOX":"^SOX", "RUT":"^RUT"}
WINDOWS = (20,60,120,252)
PAIRS = ((10,40),(20,80),(50,200))


def completed(frame, now):
    ny = now.astimezone(ZoneInfo("America/New_York"))
    df = frame[["High","Low","Close"]].copy()
    df.index = pd.to_datetime([str(x)[:10] for x in df.index])
    df = df[~df.index.duplicated(keep="last")].sort_index()
    end = pd.Timestamp(ny.date())
    df = df[df.index <= end] if ny.hour >= 16 else df[df.index < end]
    if len(df)<505 or not np.isfinite(df.values).all() or (df <= 0).any().any():
        raise ValueError("Insufficient or invalid daily bars")
    return df


def positions(c):
    signals = [np.sign(c.diff(n)) for n in WINDOWS]
    crosses = [np.sign(c.rolling(a).mean()-c.rolling(b).mean()) for a,b in PAIRS]
    vol = c.pct_change(fill_method=None).rolling(20).std()*np.sqrt(252)
    weight = (0.1/vol).clip(upper=1)
    return ((sum(signals)/4 + sum(crosses)/3)/2)*weight*100, vol


def compute(df):
    c = df.Close
    spot = float(c.iloc[-1])
    pos, vol = positions(c)
    levels = []

    def add(kind, label, price, direction):
        levels.append(dict(kind=kind,label=label,price=round(float(price),2),
                           side=int(np.sign(direction)),gap=round((float(price)/spot-1)*100,3)))

    for n in WINDOWS:
        add("mom",f"{n} 日动量",c.iloc[-n],spot-c.iloc[-n-1])
        add("ma",f"MA{n}",c.iloc[-(n-1):].mean(),spot-c.iloc[-n:].mean())
    for a,b in PAIRS:
        threshold=(a*c.iloc[-(b-1):].sum()-b*c.iloc[-(a-1):].sum())/(b-a)
        add("cross",f"MA{a} / {b}",threshold,c.iloc[-a:].mean()-c.iloc[-b:].mean())
    for n in (20,55,120):
        add("channel",f"{n} 日上轨",df.High.iloc[-n:].max(),0)
        add("channel",f"{n} 日下轨",df.Low.iloc[-n:].min(),0)

    base=float(pos.iloc[-1])
    scenarios=[]
    for move in (5,2,0,-2,-5):
        deltas=[]
        for days in (1,5,20):
            path=spot*(1+move/100)**(np.arange(1,days+1)/days)
            future=pd.Series(np.r_[c.values[-253:],path])
            target=positions(future)[0].iloc[-1]
            deltas.append(round(float(target-base),2))
        scenarios.append(dict(move=move,price=round(spot*(1+move/100),2),delta=deltas))
    return dict(date=c.index[-1].date().isoformat(),price=round(spot,2),
                change=round((spot/float(c.iloc[-2])-1)*100,2),
                position=round(base,2),weekly=round(base-float(pos.iloc[-6]),2),
                vol=round(float(vol.iloc[-1])*100,2),
                rank=round(float((pos.tail(252)<=base).mean())*100,1),
                levels=levels,scenarios=scenarios,
                history=[[d.date().isoformat(),round(float(c[d]),2),round(float(pos[d]),2)]
                         for d in c.index[-252:]])


def main():
    now=dt.datetime.now(dt.timezone.utc)
    previous=json.loads(OUT.read_text()).get("indices",{}) if OUT.exists() else {}
    indices={}
    for key,ticker in SYMBOLS.items():
        try:
            frame=yf.Ticker(ticker).history(period="4y",auto_adjust=False)
            result=compute(completed(frame,now))
            if result["date"] < previous.get(key,{}).get("date",""):
                raise ValueError("Feed behind cache")
            indices[key]=result
        except Exception as exc:
            print(f"CTA {key}: {exc}")
            if key in previous:
                indices[key]={**previous[key],"cached":True}
    write_json_atomic(OUT,dict(updated_at=now.isoformat(timespec="minutes"),indices=indices))


if __name__ == "__main__":
    main()
