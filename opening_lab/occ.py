"""Use OCC series counts only when listed option IVs are unavailable.

Batch format: https://www.theocc.com/market-data/market-data-reports/other-market-data-info/batch-processing/series-search-batch-processing
The report contains settlement open interest, not option prices or IV.
"""
from datetime import date, timedelta
import math
import statistics

import requests

from . import history as h

NAME = "OCC · estimated IV"


def series(symbol):
    with requests.get("https://marketdata.theocc.com/series-search",
                      params={"symbolType":"U", "symbol":symbol}, timeout=(3,8), stream=True) as response:
        response.raise_for_status()
        text = bytearray()
        for chunk in response.iter_content(65536):
            text.extend(chunk)
            if len(text) > 4_000_000:
                raise ValueError("Oversized series file")
    return text.decode("ascii"), h.now_et().isoformat()


def contracts(text, symbol, target, spot, volatility):
    """Keep matching roots only. Exclude adjusted classes and prior expirations."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "Series Search Results for "+symbol:
        raise ValueError("Unexpected OCC symbol")
    columns = "ProductSymbol year Month Day Integer Dec C/P Call Put".split()
    if not any(line.split()[:9] == columns for line in lines[:12]):
        raise ValueError("Unexpected OCC columns")
    rows, seen = [], set()
    for line in lines:
        fields = line.split("\t")
        if len(fields)!=11 or fields[0].strip()!=symbol or fields[1].strip():
            continue
        try:
            exp = date(*map(int,fields[2:5]))
            if not target<=exp<=target+timedelta(days=60) or not h.trading(exp):
                continue
            if len(fields[6])!=3 or not fields[6].isdigit() or not fields[5].isdigit():
                continue
            strike = float(fields[5]+"."+fields[6])
            if not spot*.65<=strike<=spot*1.35:
                continue
            for side, interest in zip(("CALL","PUT"),fields[8:10]):
                key = exp,side,strike
                if (side[0] in fields[7] and interest.isdigit() and 0<int(interest)<=100_000_000
                        and key not in seen):
                    rows.append([exp.isoformat(),side,strike,int(interest),volatility])
                    seen.add(key)
        except ValueError:
            continue
    expirations = sorted({r[0] for r in rows})[:6]
    return [r for r in rows if r[0] in expirations]


def make_chain(symbol, report, days, splits, target, ref):
    text, stamp = report
    # Only returns ending on or before the completed reference close.
    returns = []
    end = date.fromisoformat(ref["day"])
    for d in sorted(days,reverse=True):
        if d>end or d in splits:
            continue
        a = days.get(h.adjacent(d),{}).get(-1,{}).get("close")
        b = days[d].get(-1,{}).get("close")
        if a and b:
            returns.append(math.log(b/a))
        if len(returns)==20:
            break
    if len(returns)<10:
        return {}
    vol = round(statistics.stdev(returns)*math.sqrt(252),6)
    if not .01<=vol<=5:
        return {}
    rows = contracts(text,symbol,target,ref["close"],vol)
    if not rows:
        return {}
    return dict(ticker=symbol,available=True,opening_chain=rows,timestamp=stamp,opening_rate=.04,
                occ={"hv_pct":round(vol*100,2),"returns":len(returns)})
