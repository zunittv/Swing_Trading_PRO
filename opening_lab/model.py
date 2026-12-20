"""Freeze an opening-price ladder with dealer-side counterfactuals and stock structure."""
from bisect import bisect_left, bisect_right
from datetime import date
import math

import numpy as np

from .history import bell, close_time, evidence, gap_group, trading

VERSION = "Open 1.0"
VERIFIED = "Verified chain"
INFERRED = "Inferred model"
SIDES = {"Long calls + long puts": (1, 1), "Short calls + long puts": (-1, 1),
         "Long calls + short puts": (1, -1), "Short calls + short puts": (-1, -1)}


def num(x, default=0.):
    try:
        y = float(x)
        return y if math.isfinite(y) else default
    except (ValueError, TypeError):
        return default


def book(analysis, inferred, name, day, side):
    rows, details = [], {}
    if name == VERIFIED:
        gx = analysis.get("gex") or {}
        if gx.get("ticker") != analysis["ticker"] or not gx.get("available") or gx.get("reference_only"):
            raise ValueError("No direct listed chain for this stock. Select Inferred model to study proxy levels.")
        rate = num(gx.get("opening_rate"), .04)
        expiries = set()
        for exp, kind, k, oi, iv in gx.get("opening_chain", []):
            expiry = date.fromisoformat(exp)
            if expiry < day or not trading(expiry) or min(k, oi, iv) <= 0 or kind not in ("CALL", "PUT"):
                continue
            t = (close_time(expiry)-bell(day)).total_seconds() / (365*86400)
            call = kind == "CALL"
            rows.append([k, call, t, iv, oi*100, SIDES[side][0 if call else 1]])
            expiries.add(exp)
        if not rows:
            raise ValueError("No usable listed rows survive to this bell. Refresh Analyze or choose Inferred model.")
        details = dict(source=gx["timestamp"], expiries=sorted(expiries), side=side, rate=rate)
    else:
        rate = 0.
        if inferred.get("available"):
            t = inferred["scenario_dte_days"]/365
            iv = inferred["scenario_iv_pct"]/100
            for r in inferred["strikes"]:
                w = r["inferred_mix_pct"] * (.7 + .003*r["anchor_strength"])
                if min(r["strike"], w, t, iv) > 0:
                    rows.append([r["strike"], r["option_type"] == "CALL", t, iv, w, r["hedge_flow_sign"]])
            details = dict(dte=inferred["scenario_dte_days"], iv=round(100*iv, 2), side="Inferred customer mix")
        if not rows:
            raise ValueError("No usable inferred anchors. Refresh the Cockpit analysis.")
    return rows, details, rate


def _cdf(z):
    # Vectorized normal CDF (A&S 26.2.17). Maximum absolute error below 8e-8.
    a = np.abs(z)
    t = 1 / (1 + .2316419*a)
    tail = np.exp(-.5*a*a) / math.sqrt(2*math.pi) * t * (
        .319381530 + t*(-.356563782 + t*(1.781477937 + t*(-1.821255978 + t*1.330274429))))
    return np.where(z >= 0, 1-tail, tail)


def reprice(rows, ref, prices, fraction, rate):
    """Changes from prior close, with time/IV held at opening assumptions on both legs."""
    k, calls, years, iv, weights, signs = np.asarray(rows, float).T
    call = calls.astype(bool)
    slope = iv * np.sqrt(years)
    offset = (rate + iv*iv*.5)*years
    units = weights * signs
    close, scale = ref["close"], ref["scale"]
    def d1(p):
        return (np.log(p / k) + offset) / slope
    start = _cdf(d1(close))
    gamma = np.exp(-.5*d1(close)**2)*weights / (close*slope*math.sqrt(2*math.pi))
    # Rank nearby strike concentrations. Keep distant high-OI walls on the map too.
    mass = {}
    for strike, c, g in zip(k, call, gamma):
        pair = mass.setdefault(round(float(strike), 2), [0., 0.])
        pair[0 if c else 1] += float(g)
    largest = max(sum(v) for v in mass.values())
    if largest <= 1e-12:
        raise ValueError("Too little local option sensitivity to model this opening.")
    concentrations = {p: sum(v)/largest for p, v in mass.items()}
    walls = [max(mass, key=lambda p: mass[p][i]) if any(v[i] > 0 for v in mass.values()) else None
             for i in (0, 1)]
    flows = []
    # Bound peak memory for a wide ETF chain.
    width = max(1, 150000 // len(rows))
    for idx in range(0, len(prices), width):
        spot = np.asarray(prices[idx:idx+width])[:, None]
        z = d1(spot)
        prob = _cdf(z)
        move = ((prob - start)*units).sum(axis=1)
        crossed = np.where(call, (close <= k) & (k < spot), (close >= k) & (k > spot))
        # Customer long call closures release positive dealer stock hedges.
        # Customer long put closures release negative hedges. Shorts reverse both.
        release = -fraction * ((prob - (~call))*units*crossed).sum(axis=1)
        remaining = np.exp(-.5*z*z) * weights * (1-fraction*crossed) / (spot*slope*math.sqrt(2*math.pi))
        sensitivity = (remaining*signs).sum(axis=1)
        gross = remaining.sum(axis=1)
        # Damp direction where local sensitivity is tiny or opposite sides offset.
        unit = max(float(gamma.sum()) * .2, 1e-10)
        push = np.tanh((move + release) / (max(float(gamma.sum()), 1e-10)*scale*.55))
        amp = sensitivity / np.maximum(unit, gross)
        flows.extend(zip(move.tolist(), release.tolist(), push.tolist(), amp.tolist()))
    return concentrations, walls, flows


def structure(a, ref, mass):
    s, close = ref["scale"], ref["close"]
    marks = {}
    def insert(price, name, weight):
        p = round(num(price), 2)
        if p <= 0 or abs(p-close) > max(.32*close, 4*s):
            return
        item = marks.setdefault(p, [0., []])
        item[0] += weight
        if name not in item[1]:
            item[1].append(name)
    for field in ("high", "low", "close"):
        insert(ref[field], "Prior "+field, .62)
    for c in (a.get("clusters") or [])[:40]:
        # Avoid reintroducing expired GEX walls via the aggregate GEX clusters.
        if "gex" in (c.get("kinds") or []):
            continue
        insert(c.get("price"), str(c.get("effect", "Cluster")).split(" / ")[0].title()+" cluster",
               min(1., .28 + .08*num(c.get("weight"))))
    for r in a.get("risk_rows") or []:
        for k in ("Stop risk", "2R"):
            insert(r.get(k), str(r.get("Timeframe", ""))+" "+k, .42)
    risk = a.get("risk") or {}
    for k in ("stop", "target"):
        insert(risk.get(k), "Risk "+k, .48)
    for p, w in sorted(mass.items(), key=lambda t:-t[1])[:16]:
        if w >= .04:
            insert(p, "Option anchor", .4+.7*w)
    return marks


def inputs(analysis):
    mtf = num((analysis.get("mtf") or {}).get("alignment_score"), 50)
    pressure = [num(v["pressure_score"]) for v in (analysis.get("volume_pressure") or {}).values()
                if isinstance(v, dict) and v.get("available", True) and v.get("pressure_score") is not None]
    vol = sum(pressure)/len(pressure) if pressure else 0.
    return max(-1., min(1., .55*(mtf-50)/50 + .45*vol/100))


def stock_space(op, levels, scale, rr):
    # The nearest meaningful invalidation and obstacle, with a minimum noise buffer.
    i = bisect_right(levels, op-.12*scale)
    j = bisect_left(levels, op+.12*scale)
    below = levels[i-1] if i and levels[i-1] >= op-1.5*scale else None
    above = levels[j] if j < len(levels) and levels[j] <= op+1.5*scale else None
    lo = max(.01, round((below if below else op-.4*scale) - .08*scale, 2))
    hi = round((above if above else op+.4*scale) + .08*scale, 2)
    # Missing obstacle is unknown, not an infinite runway.
    long_r = round((above-op)/max(.01, op-lo), 2) if above else None
    short_r = round((op-below)/max(.01, hi-op), 2) if below else None
    def room(r):
        return .45 if r is None else min(1., r/rr)
    return lo, hi, long_r, short_r, room(long_r), room(short_r), below, above


def score(op, ref, mass, marks, levels, flow, hist, trend, rr, quality):
    """Heuristic support on a 0–100 scale. Events overlap, no probability normalization."""
    s = ref["scale"]
    gap = (op - ref["close"]) / s
    move, release, push, amp = flow
    def attraction(p):
        return (.35+.65*mass[p]) * math.exp(-abs(p-op)/(.58*s))
    pin = max(mass, key=attraction)
    magnet = attraction(pin)
    upper_idx, lower_idx = bisect_left(levels, op), bisect_right(levels, op)
    upper = levels[upper_idx] if upper_idx < len(levels) else round(op + s*.5, 2)
    lower = levels[lower_idx-1] if lower_idx else round(max(.01, op-s*.5), 2)
    def touch(p):
        strength = min(1., marks.get(p, [.2])[0])
        return math.exp(-abs(p-op)/(.65*s))*(.45+.55*strength)
    u, l = touch(upper), touch(lower)
    _, _, _, _, long, short, _, _ = stock_space(op, levels, s, rr)
    both = min(u, l)
    conflict = min(abs(move), abs(release))/max(abs(move), abs(release), 1e-10) if move*release < 0 else 0.
    directional = .52*push + .28*trend + .20*math.tanh(gap)*amp
    drive = .5 + .5*directional
    fade = .5 - .5*amp
    # A strike is strongest as a pin when the local response dampens deviations.
    # Other setups can occur in the same opening, including whipsaw then pin.
    raw = [
        .26*both + .22*abs(amp) + .21*conflict + .19*(1-abs(directional)) + .12*min(1., abs(gap)),
        .48*magnet + .24*fade + .18*(1-abs(push)) + .10*both,
        .41*u + .23*(1-drive) + .16*fade + .12*short + .08*max(0., math.tanh(gap)),
        .41*l + .23*drive + .16*fade + .12*long + .08*max(0., -math.tanh(gap)),
        .42*drive + .26*long + .16*(1-u) + .16*(1-fade),
        .42*(1-drive) + .26*short + .16*(1-l) + .16*(1-fade),
    ]
    vals = [round(100*quality*(.72*v + .28*hist[i][0])) for i, v in enumerate(raw)]
    return [round(op*100), vals, pin, upper, lower, round(move, 5), round(release, 5), round(amp, 4)]


def build(analysis, inferred, name, day, ref, stats, rr, side, unwind, span):
    rows, details, rate = book(analysis, inferred, name, day, side)
    c, s = ref["close"], ref["scale"]
    if c < 1 or not 0 < s < .5*c:
        raise ValueError("The opening study needs a regular stock price above $1 and a usable recent range.")
    distance = min(.45*c, max(span*c/100, 2*s))
    low, high = round((c-distance)*100), round((c+distance)*100)
    step = max(1, math.ceil((high-low)/5000))
    cents = set(range(low, high+1, step)) | {high, round(c*100)}
    # Never group both sides of a strike into the same scenario.
    for r in rows:
        p = round(r[0]*100)
        cents.update(x for x in (p-1, p, p+1) if low <= x <= high)
    prices = [x/100 for x in sorted(cents)]
    mass, walls, flows = reprice(rows, ref, prices, unwind/100., rate)
    marks = structure(analysis, ref, mass)
    levels = sorted(marks)
    pins = dict(sorted(mass.items(), key=lambda t:-t[1])[:20])
    trend = inputs(analysis)
    lookup = {k: evidence(stats, k) for k in range(-2, 3)}
    # Reduce the heuristic weight for OCC rows with a common volatility estimate.
    source_weight = (.89 if analysis.get("gex",{}).get("occ") else .96) if name == VERIFIED else .83
    quality = source_weight * min(1., .72 + .28*stats["totals"][1][1]/35)
    grid = [score(p, ref, pins, marks, levels, flow, lookup[gap_group((p-c)/s)], trend, rr, quality)
            for p, flow in zip(prices, flows)]
    return dict(version=VERSION, symbol=analysis["ticker"], day=day.isoformat(), name=name,
                reference=ref, details=details, unwind=unwind, rr=rr, trend=round(trend, 4),
                marks={str(p): marks[p] for p in levels}, step=step, walls=walls, grid=grid,
                strikes=sorted(set((float(r[0]), bool(r[1]), int(r[5])) for r in rows)),
                count=len(rows), snapshot=analysis.get("_open_capture", ""), span=span,
                tests=stats["tests"], totals=stats["totals"], samples=lookup)


def index_of(plan, actual):
    # Cash prices are rounded to a cent. Coarser ladders use [node, next node).
    cents = math.floor(actual*100 + .5000001)
    grid = plan["grid"]
    if not grid[0][0] <= cents <= grid[-1][0]:
        return None
    return bisect_right(grid, cents, key=lambda x:x[0])-1


def run_bounds(grid, i):
    return grid[i][0], grid[i+1][0]-1 if i+1 < len(grid) else grid[i][0]


def best_windows(plan, event, limit=3):
    """Contiguous high-support regions for one specific event AND one level."""
    grid = plan["grid"]
    peak = max(r[1][event] for r in grid)
    field = {1:2, 2:3, 3:4}.get(event)
    runs = []
    for i, r in enumerate(grid):
        score_at = r[1][event]
        if score_at < peak-4:
            continue
        target = r[field] if field else None
        left, right = run_bounds(grid, i)
        if runs and runs[-1][1]+1 == left and runs[-1][2] == target:
            runs[-1][1] = right
            runs[-1][3] = max(score_at, runs[-1][3])
        else:
            runs.append([left, right, target, score_at])
    return sorted(runs, key=lambda x:(-x[3], x[0]-x[1], abs(x[0]/100-plan["reference"]["close"])))[:limit]
