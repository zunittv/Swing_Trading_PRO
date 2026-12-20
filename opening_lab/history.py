"""Time-gated US regular candles, outcome definitions and expanding price-only controls."""
from datetime import date, datetime, timedelta, time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from statistics import median
from zoneinfo import ZoneInfo
import math
import re

import requests

from compact_context import nyse_holidays

ET = ZoneInfo("America/New_York")
LABELS = ("Whipsaw", "Pin", "Upper rejection", "Lower reclaim", "Upside hold", "Downside hold")
EXTRA_CLOSED = {date(2025, 1, 9), date(2018, 12, 5)}


def now_et():
    return datetime.now(ET)


@lru_cache(maxsize=256)
def trading(d):
    return d.weekday() < 5 and d not in EXTRA_CLOSED and not any(
        h["date"] == d.isoformat() and (d.year >= 2022 or h["name"] != "Juneteenth")
        for h in nyse_holidays(d.year))


def adjacent(d, step=-1):
    while True:
        d += timedelta(days=step)
        if trading(d):
            return d


def bell(d):
    return datetime.combine(d, time(9, 30), ET)


def close_time(d):
    early = ((d.month, d.day) in ((7, 3), (12, 24)) or
             (d.month == 11 and d.weekday() == 4 and 23 <= d.day <= 29))
    return datetime.combine(d, time(13 if early else 16), ET)


def next_open(now):
    local = now.astimezone(ET)
    d = local.date()
    return d if trading(d) and local < bell(d) else adjacent(d, 1)


def read_bars(symbol, raw, asof):
    """Accept only timestamped trades on US equity/ETF regular-session grids."""
    meta = raw["meta"]
    if not (meta["symbol"] == symbol and meta.get("currency") == "USD"
            and meta.get("instrumentType") in ("ETF", "EQUITY")
            and meta.get("exchangeTimezoneName") == ET.key and meta.get("dataGranularity") == "5m"):
        raise ValueError("The feed must be a US stock or ETF in USD with New York five-minute bars.")
    q = raw["indicators"]["quote"][0]
    # A delayed feed's last partial bar is not final just because wall time advanced.
    if meta.get("regularMarketTime"):
        asof = min(asof, datetime.fromtimestamp(meta["regularMarketTime"], ET))
    days = {}
    for i, ts in enumerate(raw["timestamp"]):
        t = datetime.fromtimestamp(ts, ET)
        d = t.date()
        if t + timedelta(minutes=5) > asof or not trading(d) or not bell(d) <= t < close_time(d):
            continue
        if t.minute % 5 or t.second:
            continue
        try:
            o, h, l, c, v = (float(q[key][i]) for key in ("open", "high", "low", "close", "volume"))
        except (ValueError, TypeError, IndexError):
            continue
        if not (all(math.isfinite(n) for n in (o, h, l, c, v)) and v > 0 and
                0 < l <= min(o, c) <= max(o, c) <= h):
            continue
        slot = (t.hour * 60 + t.minute - 570) // 5
        days.setdefault(d, {})[slot] = tuple(round(n, 5) for n in (o, h, l, c, v))
    splits = {datetime.fromtimestamp(e["date"], ET).date()
              for e in raw.get("events", {}).get("splits", {}).values()}
    return days, splits


def attach_daily(symbol, days, splits, raw, asof):
    """Daily O/C can differ from the first/last intraday trade. Never leak today's HLC."""
    meta = raw["meta"]
    if (meta["symbol"] != symbol or meta.get("dataGranularity") != "1d"
            or meta.get("currency") != "USD" or meta.get("exchangeTimezoneName") != ET.key
            or meta.get("instrumentType") not in ("EQUITY", "ETF")):
        raise ValueError("Daily feed does not match the US stock.")
    q = raw["indicators"]["quote"][0]
    splits.update(datetime.fromtimestamp(e["date"], ET).date()
                  for e in raw.get("events", {}).get("splits", {}).values())
    end = min(asof, datetime.fromtimestamp(meta["regularMarketTime"], ET))
    for i, ts in enumerate(raw["timestamp"]):
        d = datetime.fromtimestamp(ts, ET).date()
        if not trading(d) or end < bell(d) or (d not in days and d != end.date()):
            continue
        try:
            op = round(float(q["open"][i]), 5)
            close = round(float(q["close"][i]), 5) if end >= close_time(d) else None
        except (TypeError, IndexError, ValueError):
            continue
        if not math.isfinite(op) or op <= 0 or (close is not None and not 0 < close < math.inf):
            continue
        slots = days.setdefault(d, {})
        first = slots.get(0)
        conflict = bool(first and not first[2]-.01001 <= op <= first[1]+.01001)
        # Key -1 stores reference fields only. Nonnegative keys always remain untouched.
        slots[-1] = dict(open=op, close=close, conflict=conflict)
    return days, splits


def _stock_frame(symbol, daily):
    """An alternative Yahoo transport when public chart requests are rate limited."""
    import yfinance as yf
    ticker = yf.Ticker(symbol)
    frame = ticker.history(period="6mo" if daily else "60d", interval="1d" if daily else "5m",
                           auto_adjust=False, prepost=False, actions=True, timeout=9)
    if frame.empty or frame.index.tz is None:
        raise ValueError("No timestamped bars")
    meta = dict(ticker.history_metadata)
    if hasattr(meta.get("regularMarketTime"), "timestamp"):
        meta["regularMarketTime"] = int(meta["regularMarketTime"].timestamp())
    timestamps = [int(i.timestamp()) for i in frame.index]
    quote = {key.lower(): frame[key].tolist() for key in ("Open","High","Low","Close","Volume")}
    splits = {str(i):{"date":timestamps[i]} for i,v in enumerate(frame.get("Stock Splits",[])) if v>0}
    return dict(meta=meta,timestamp=timestamps,indicators={"quote":[quote]},events={"splits":splits})


def _chart(symbol, daily):
    try:
        return _stock_frame(symbol, daily)
    except Exception:
        pass
    for host in ("query1", "query2"):
        try:
            params = (dict(range="6mo", interval="1d", events="splits") if daily else
                      dict(range="60d", interval="5m", includePrePost="false"))
            r = requests.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}",
                             params=params, headers={"User-Agent":"Mozilla/5.0"}, timeout=(3, 8))
            r.raise_for_status()
            return r.json()["chart"]["result"][0]
        except (requests.RequestException, KeyError, ValueError, TypeError, IndexError):
            continue
    raise ValueError("Yahoo stock bars are unavailable. Saved forecasts remain intact. Retry later.")


def fetch(symbol):
    if not re.fullmatch(r"[A-Z]{1,7}(?:-[A-Z])?", symbol) or symbol == "XAUUSD":
        raise ValueError("Choose a US stock or ETF for the regular opening study.")
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            candles = pool.submit(_chart, symbol, False)
            daily = pool.submit(_chart, symbol, True)
            raw, quotes = candles.result(), daily.result()
        asof = now_et()
        days, splits = read_bars(symbol, raw, asof)
        return attach_daily(symbol, days, splits, quotes, asof)
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("Incomplete stock response. Saved scores are unchanged.") from exc


def first_half(slots):
    bars = []
    for i in range(6):
        if i not in slots:
            break
        bars.append(slots[i][:4])
    daily = slots.get(-1)
    if not daily or daily["conflict"] or not bars:
        return []
    op = daily["open"]
    _, h, l, c = bars[0]
    bars[0] = (op, max(op,h), min(op,l), c)
    return bars


def prior(days, target):
    """Previous reported daily close and intraday range. Scale uses only earlier complete openings."""
    prev = adjacent(target)
    slots = days.get(prev, {})
    count = (close_time(prev).hour * 60 - 570) // 5
    close = slots.get(-1, {}).get("close")
    if not close or count - 1 not in slots or 0 not in slots or len(slots)-1 < count * .9:
        return None
    prices = [bar for k,bar in slots.items() if k >= 0]
    scales = []
    for d in sorted(days, reverse=True):
        if d >= target:
            continue
        half = first_half(days[d])
        if len(half) == 6:
            scales.append((max(x[1] for x in half) - min(x[2] for x in half)) / half[0][0])
        if len(scales) == 14:
            break
    if len(scales) < 5:
        return None
    return dict(day=prev.isoformat(), close=round(close, 4), high=max(close, max(x[1] for x in prices)),
                low=min(close, min(x[2] for x in prices)), scale=round(max(.08, close * median(scales)), 4))


def distances(scale):
    # excursion per side, pin half-width, minimum reversal through the touched level
    return tuple(round(max(.01, k * scale), 2) for k in (.32, .16, .18))


def outcomes(bars, scale, pin, upper, lower):
    """Three-way labels, including unobservable. Fast signals can resolve at 09:45."""
    if not bars:
        return [None] * 6
    op = bars[0][0]
    swing, band, back = distances(scale)
    result = [None] * 6
    if len(bars) >= 3:
        fast = bars[:3]
        result[2] = max(x[1] for x in fast) >= upper and fast[-1][3] <= round(upper - back, 4)
        result[3] = min(x[2] for x in fast) <= lower and fast[-1][3] >= round(lower + back, 4)
    if len(bars) < 6:
        return result
    up = [i for i, b in enumerate(bars[:6]) if b[1] >= round(op + swing, 5)]
    dn = [i for i, b in enumerate(bars[:6]) if b[2] <= round(op - swing, 5)]
    result[0] = (True if any(i != j for i in up for j in dn) else None if up and dn else False)
    result[1] = all(abs(b[3] - pin) <= band + 1e-8 for b in bars[4:6])
    result[4] = all(b[3] >= round(op + swing, 5) for b in bars[4:6])
    result[5] = all(b[3] <= round(op - swing, 5) for b in bars[4:6])
    return result


def gap_group(g):
    return -2 if g < -1 else -1 if g < -.25 else 0 if g <= .25 else 1 if g <= 1 else 2


def proxy_levels(ref, op):
    levels = sorted(set(round(ref[k], 2) for k in ("low", "close", "high")))
    s = ref["scale"]
    pin = min(levels, key=lambda v: abs(v - op))
    high = min((v for v in levels if v >= op), default=round(op + .5*s, 2))
    low = max((v for v in levels if v <= op), default=round(op - .5*s, 2))
    return pin, high, low


def study(days, splits, target):
    """Forecast each label before observing that opening, never fitting on future data."""
    totals = [[0, 0] for _ in LABELS]
    cohorts = {i: [[0, 0] for _ in LABELS] for i in range(-2, 3)}
    tests = [[0, 0, 0., 0.] for _ in LABELS]
    events = []
    for d in sorted(days):
        if d >= target or d in splits:
            continue
        bars = first_half(days[d])
        if len(bars) != 6:
            continue
        ref = prior(days, d)
        if not ref:
            continue
        op = bars[0][0]
        gap = (op - ref["close"]) / ref["scale"]
        group = gap_group(gap)
        levels = proxy_levels(ref, op)
        labels = outcomes(bars, ref["scale"], *levels)
        for i, hit in enumerate(labels):
            if hit is None:
                continue
            hits, n = totals[i]
            h, m = cohorts[group][i]
            base = (hits + 1) / (n + 2)
            conditional = (h + 10 * base) / (m + 10)
            if n >= 15:
                t = tests[i]
                t[0] += hit
                t[1] += 1
                t[2] += (conditional - hit)**2
                t[3] += (base - hit)**2
                events.append([d.isoformat(), LABELS[i], ref["close"], op, ref["scale"],
                               *levels, group, round(conditional, 6), round(base, 6), int(hit)])
            totals[i] = [hits + hit, n + 1]
            cohorts[group][i] = [h + hit, m + 1]
    return dict(totals=totals, cohorts=cohorts, tests=tests, events=events)


def evidence(stats, group):
    rows = []
    for i, (h, n) in enumerate(stats["totals"]):
        gh, gn = stats["cohorts"][group][i]
        _, tested, conditional, baseline = stats["tests"][i]
        base = (h + 1) / (n + 2)
        # Restrict a weak price-only cohort to a supporting role even if it beat baseline.
        use = tested >= 20 and gn >= 5 and conditional < baseline
        value = (gh + 10*base) / (gn + 10) if use else base
        rows.append((value, gh, gn, use))
    return rows
