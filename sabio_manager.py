
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import math
import time

import numpy as np
import pandas as pd
import market_data as yf

NY = ZoneInfo("America/New_York")
BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
CACHE = DATA / "sabio_scan_cache.json"
DATA.mkdir(exist_ok=True)

# Current public Sabio site verifies 250+ assets and the asset classes, but does
# not publish the complete current symbol table. This bundled reference universe
# is based on a public Sabio/QuadCode instrument table and is intentionally
# labelled as a reference rather than an authoritative live Traderoom list.
REFERENCE_SOURCE = "FXPropTech public SabioTrade instrument table; verify against current Sabio Traderoom"
OFFICIAL_RULES_VERIFIED = "2026-08-30"


def _fx(pair: str):
    return pair.replace("/", "") + "=X"


def _entry(sabio, yahoo, asset_class):
    return {"sabio_symbol": sabio, "yahoo_symbol": yahoo, "asset_class": asset_class}


FOREX = [
    "EUR/USD","EUR/GBP","GBP/JPY","EUR/JPY","GBP/USD","USD/JPY","AUD/CAD","NZD/USD","USD/CHF","AUD/USD","USD/CAD","AUD/JPY",
    "GBP/CAD","GBP/CHF","EUR/CAD","CHF/JPY","CAD/CHF","EUR/AUD","EUR/NZD","USD/ZAR","AUD/CHF","AUD/NZD","EUR/CHF","NZD/CAD",
    "NZD/JPY","EUR/NOK","CHF/NOK","EUR/ZAR","NOK/JPY","NZD/CHF"
]
COMMODITIES = [
    _entry("XAU/USD","XAUUSD","Commodities"),
    _entry("UKO/USD","BZ=F","Commodities"),
    _entry("USO/USD","CL=F","Commodities"),
]
INDICES = [
    _entry("US500","^GSPC","Indices"), _entry("US100","^NDX","Indices"), _entry("US30","^DJI","Indices"),
    _entry("US2000","^RUT","Indices"), _entry("SP35","^IBEX","Indices"), _entry("UK100","^FTSE","Indices"),
    _entry("JP225","^N225","Indices"), _entry("HK33","^HSI","Indices"), _entry("GER30","^GDAXI","Indices"),
    _entry("FRA40","^FCHI","Indices"), _entry("EU50","^STOXX50E","Indices"), _entry("AU200","^AXJO","Indices"),
]
US_STOCKS = """AMZN AAPL BIDU CSCO META GOOGL INTC MSFT C KO GE GM GS JPM MCD MS NKE BABA TSLA MMM ABT ABBV ACN ADBE AA MO AAL AMGN ADSK BAC BRK-B BBY BLK BA BMY CCL CAT CVX CTAS CL CMCSA COP ED COST CVS DHI DRI DVA DAL DVN DLR DFS DOV DTE EMN EBAY ECL EIX EMR ETR EFX EQR ESS EXPD EXR XOM FFIV FIS FITB FSLR FE FLS FMC F FCX GPS HAS HD HON IBM JNJ KHC LLY LMT MA MDT MU MCO NFLX NEE NVDA PYPL PFE PM PG QCOM DGX RTX REGN RCL CRM SLB LUV SBUX SYK DIS UAL VZ V WBA WFC SNAP AMD ALGN ANSS IDXX RMD SU TFX TMUS DBX SPOT LYFT PINS ZM UBER MELI TFC SEDG SQ BNTX DOCU SHOP TTWO ETSY DPZ GOLD MGM PENN COIN HOOD""".split()
# European symbols from the public table; Yahoo mappings are best-effort proxies.
EU_STOCKS = [
    _entry("ADSd","ADS.DE","Stocks"), _entry("ALVd","ALV.DE","Stocks"), _entry("BAYNd","BAYN.DE","Stocks"),
    _entry("BMWd","BMW.DE","Stocks"), _entry("CBKd","CBK.DE","Stocks"), _entry("CONd","CON.DE","Stocks"),
    _entry("DBKd","DBK.DE","Stocks"), _entry("LHAd","LHA.DE","Stocks"), _entry("DPWd","DHL.DE","Stocks"),
    _entry("DTEd","DTE.DE","Stocks"), _entry("EOANd","EOAN.DE","Stocks"), _entry("MRKd","MRK.DE","Stocks"),
    _entry("SIEd","SIE.DE","Stocks"), _entry("VOWG","VOW3.DE","Stocks"), _entry("ENIm","ENI.MI","Stocks"),
    _entry("PIRCm","PIRC.MI","Stocks"), _entry("PSTm","PST.MI","Stocks"), _entry("TITm","TIT.MI","Stocks"),
    _entry("UCGm","UCG.MI","Stocks"), _entry("SANe","SAN.MC","Stocks"), _entry("BBVAe","BBVA.MC","Stocks"),
    _entry("TEFe","TEF.MC","Stocks"), _entry("AIRp","AIR.PA","Stocks"), _entry("HEIOa","HEIA.AS","Stocks"),
    _entry("Orp","OR.PA","Stocks"),
]
ETFS = "QQQ SPY EEM FXI IWM GDX XOP XLK XLE XLU IEMG XLY IYR SQQQ EWJ XLB DIA TLT EWW XME JNUG MJ".split()
CRYPTO = [
    _entry("BTC/USD","BTC-USD","Crypto"), _entry("DSH/USD","DASH-USD","Crypto"), _entry("ETH/USD","ETH-USD","Crypto"),
    _entry("ZEC/USD","ZEC-USD","Crypto"), _entry("XRP/USD","XRP-USD","Crypto"), _entry("BCH/USD","BCH-USD","Crypto"),
    _entry("TRX/USD","TRX-USD","Crypto"), _entry("LTC/USDT","LTC-USD","Crypto"),
]

REFERENCE_UNIVERSE = (
    [_entry(x, _fx(x), "Forex") for x in FOREX] + COMMODITIES + INDICES +
    [_entry(x, x, "Stocks") for x in US_STOCKS] + EU_STOCKS +
    [_entry(x, x, "ETFs") for x in ETFS] + CRYPTO
)

# Current Sabio public page lists these maxima. The app applies the user's requested
# 20x ceiling on top, so higher official maxima are conservatively capped at 20x.
OFFICIAL_ASSET_MAX_LEVERAGE = {
    "Forex": 30.0,
    "Stocks": 20.0,
    "ETFs": 20.0,
    "Commodities": 25.0,
    "Crypto": 3.0,
    # Sabio's public page contains inconsistent index wording across sections.
    # Use the user's requested/conservative 20x ceiling unless manually changed.
    "Indices": 20.0,
}


def universe(config: dict | None = None) -> list[dict]:
    config = config or {}
    rows = list(REFERENCE_UNIVERSE)
    for custom in config.get("sabio_custom_universe", []):
        if not isinstance(custom, dict):
            continue
        s = str(custom.get("sabio_symbol", "")).strip()
        y = str(custom.get("yahoo_symbol", "")).strip()
        a = str(custom.get("asset_class", "Stocks")).strip() or "Stocks"
        if s and y:
            rows.append(_entry(s, y, a))
    dedup = {}
    for r in rows:
        dedup[(r["sabio_symbol"], r["asset_class"])] = r
    return sorted(dedup.values(), key=lambda x: (x["asset_class"], x["sabio_symbol"]))


def sabio_limits(
    initial_balance: float,
    previous_day_balance: float,
    high_water_mark: float,
    current_balance: float,
    current_equity: float,
    daily_loss_pct: float = 5.0,
    trailing_drawdown_pct: float = 6.0,
    funded_after_first_payout: bool = False,
) -> dict:
    initial = max(1.0, float(initial_balance))
    prev = max(0.0, float(previous_day_balance))
    hwm = max(initial, float(high_water_mark))
    bal = max(0.0, float(current_balance))
    eq = max(0.0, float(current_equity))
    daily_pct = max(0.01, float(daily_loss_pct))
    trail_pct = max(0.01, float(trailing_drawdown_pct))

    # Percentage-based limits.
    # Daily DD is 5% (configurable) of the previous-day closed balance.
    # Trailing DD is 6% (configurable) of the closed-balance high-water mark,
    # so the trailing allowance grows with the HWM instead of staying a fixed
    # dollar distance based on the initial account balance.
    daily_limit_amount = prev * daily_pct / 100.0
    trailing_limit_amount = hwm * trail_pct / 100.0

    daily_floor = prev - daily_limit_amount
    trailing_floor = hwm - trailing_limit_amount
    if funded_after_first_payout:
        trailing_floor = max(trailing_floor, initial)
    effective_floor = max(daily_floor, trailing_floor)

    daily_drawdown_amount = max(0.0, prev - eq)
    trailing_drawdown_amount = max(0.0, hwm - eq)

    daily_drawdown_used_pct = (daily_drawdown_amount / prev * 100.0) if prev > 0 else 0.0
    trailing_drawdown_used_pct = (trailing_drawdown_amount / hwm * 100.0) if hwm > 0 else 0.0

    daily_drawdown_remaining_pct = max(0.0, daily_pct - daily_drawdown_used_pct)
    trailing_drawdown_remaining_pct = max(0.0, trail_pct - trailing_drawdown_used_pct)

    daily_buffer = eq - daily_floor
    trailing_buffer = eq - trailing_floor
    usable_buffer = eq - effective_floor
    status = "SAFE" if usable_buffer > initial * 0.01 else "CAUTION" if usable_buffer > 0 else "BREACH / AT LIMIT"

    return {
        "initial_balance": round(initial,2), "previous_day_balance": round(prev,2), "high_water_mark": round(hwm,2),
        "current_balance": round(bal,2), "current_equity": round(eq,2),
        "daily_loss_pct": daily_pct, "trailing_drawdown_pct": trail_pct,
        "daily_limit_amount": round(daily_limit_amount,2),
        "trailing_limit_amount": round(trailing_limit_amount,2),
        "daily_drawdown_amount": round(daily_drawdown_amount,2),
        "trailing_drawdown_amount": round(trailing_drawdown_amount,2),
        "daily_drawdown_used_pct": round(daily_drawdown_used_pct,4),
        "trailing_drawdown_used_pct": round(trailing_drawdown_used_pct,4),
        "daily_drawdown_remaining_pct": round(daily_drawdown_remaining_pct,4),
        "trailing_drawdown_remaining_pct": round(trailing_drawdown_remaining_pct,4),
        "daily_floor": round(daily_floor,2), "trailing_floor": round(trailing_floor,2), "effective_floor": round(effective_floor,2),
        "daily_buffer": round(daily_buffer,2), "trailing_buffer": round(trailing_buffer,2), "usable_risk_buffer": round(max(0.0,usable_buffer),2),
        "status": status, "funded_after_first_payout": bool(funded_after_first_payout),
    }


def effective_leverage(asset_class: str, user_cap: float = 20.0, overrides: dict | None = None) -> float:
    overrides = overrides or {}
    canonical = _normalize_asset_class(asset_class) if "_normalize_asset_class" in globals() else str(asset_class)
    official = float(
        overrides.get(
            canonical,
            overrides.get(asset_class, OFFICIAL_ASSET_MAX_LEVERAGE.get(canonical, 20.0)),
        )
    )
    return max(1.0, min(float(user_cap), official))


def _flat(data: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if data is None or data.empty:
        return pd.DataFrame()
    x = data.copy()
    if isinstance(x.columns, pd.MultiIndex):
        try:
            if symbol in set(map(str, x.columns.get_level_values(0))):
                x = x[symbol]
            elif symbol in set(map(str, x.columns.get_level_values(1))):
                x = x.xs(symbol, axis=1, level=1, drop_level=True)
        except Exception:
            return pd.DataFrame()
    x.columns = [str(c).title() for c in x.columns]
    needed = {"Open","High","Low","Close","Volume"}
    if not needed.issubset(x.columns):
        return pd.DataFrame()
    return x[["Open","High","Low","Close","Volume"]].dropna(subset=["Open","High","Low","Close"])


def _atr(x, n=14):
    c=x["Close"].astype(float); h=x["High"].astype(float); l=x["Low"].astype(float); p=c.shift(1)
    tr=pd.concat([h-l,(h-p).abs(),(l-p).abs()],axis=1).max(axis=1)
    return tr.ewm(alpha=1/n,adjust=False).mean()


def _rsi(s,n=14):
    d=s.astype(float).diff(); g=d.clip(lower=0); loss=-d.clip(upper=0)
    ag=g.ewm(alpha=1/n,adjust=False).mean(); al=loss.ewm(alpha=1/n,adjust=False).mean()
    rs=ag/al.replace(0,np.nan); return (100-100/(1+rs)).fillna(50)


def _adx(x,n=14):
    h=x["High"].astype(float); l=x["Low"].astype(float); c=x["Close"].astype(float)
    up=h.diff(); down=-l.diff(); plus=np.where((up>down)&(up>0),up,0.0); minus=np.where((down>up)&(down>0),down,0.0)
    tr=pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1)
    atr=tr.ewm(alpha=1/n,adjust=False).mean().replace(0,np.nan)
    pdi=100*pd.Series(plus,index=x.index).ewm(alpha=1/n,adjust=False).mean()/atr
    mdi=100*pd.Series(minus,index=x.index).ewm(alpha=1/n,adjust=False).mean()/atr
    dx=(100*(pdi-mdi).abs()/(pdi+mdi).replace(0,np.nan)).fillna(0)
    return dx.ewm(alpha=1/n,adjust=False).mean(),pdi.fillna(0),mdi.fillna(0)


def _score_frame(x: pd.DataFrame, asset_class: str, desired_rr: float = 2.0, price_override: float | None = None) -> dict | None:
    if len(x)<80: return None
    x=x.copy()
    try:
        override=float(price_override or 0)
    except Exception:
        override=0.0
    if override>0:
        pos=x.index[-1]
        x.loc[pos,"Close"]=override
        x.loc[pos,"High"]=max(float(x.loc[pos,"High"]),override)
        x.loc[pos,"Low"]=min(float(x.loc[pos,"Low"]),override)
    c=x["Close"].astype(float); price=float(c.iloc[-1]);
    e20=c.ewm(span=20,adjust=False).mean(); e50=c.ewm(span=50,adjust=False).mean(); e200=c.ewm(span=200,adjust=False).mean()
    macd=e20*0  # preserve index
    macd=c.ewm(span=12,adjust=False).mean()-c.ewm(span=26,adjust=False).mean(); sig=macd.ewm(span=9,adjust=False).mean(); hist=macd-sig
    atrs=_atr(x); atr=max(float(atrs.iloc[-1]),price*0.001); rsi=float(_rsi(c).iloc[-1]); adx,pdi,mdi=_adx(x); adxv=float(adx.iloc[-1])
    support=float(x["Low"].tail(20).min()); resistance=float(x["High"].tail(20).max())
    risk_long=max(atr*0.5,price-(support-0.25*atr)); rr_long=(resistance-price)/risk_long if risk_long>0 and resistance>price else 0
    risk_short=max(atr*0.5,(resistance+0.25*atr)-price); rr_short=(price-support)/risk_short if risk_short>0 and price>support else 0
    rv=0.0
    try:
        avg=float(x["Volume"].tail(20).iloc[:-1].mean()); rv=float(x["Volume"].iloc[-1])/avg if avg>0 else 0
    except Exception: pass

    long_score=0.0
    long_score += 10 if price>float(e20.iloc[-1]) else 0
    long_score += 10 if price>float(e50.iloc[-1]) else 0
    long_score += 8 if len(x)<200 or price>float(e200.iloc[-1]) else 0
    long_score += 7 if float(e20.iloc[-1])>float(e50.iloc[-1]) else 0
    long_score += 10 if float(hist.iloc[-1])>0 else 5 if float(hist.iloc[-1])>float(hist.iloc[-2]) else 0
    long_score += 8 if 42<=rsi<=68 else 3 if 35<=rsi<42 else 0
    long_score += 7 if float(pdi.iloc[-1])>float(mdi.iloc[-1]) else 0
    long_score += min(8,max(0,adxv-15)*0.4)
    long_score += min(17,max(0,rr_long/desired_rr)*17)
    long_score += min(8,max(0,rv-0.5)*5) if asset_class in ("Stocks","ETFs") else 5
    long_score=min(100,long_score)

    short_score=0.0
    short_score += 10 if price<float(e20.iloc[-1]) else 0
    short_score += 10 if price<float(e50.iloc[-1]) else 0
    short_score += 8 if len(x)<200 or price<float(e200.iloc[-1]) else 0
    short_score += 7 if float(e20.iloc[-1])<float(e50.iloc[-1]) else 0
    short_score += 10 if float(hist.iloc[-1])<0 else 5 if float(hist.iloc[-1])<float(hist.iloc[-2]) else 0
    short_score += 8 if 32<=rsi<=58 else 3 if 58<rsi<=65 else 0
    short_score += 7 if float(mdi.iloc[-1])>float(pdi.iloc[-1]) else 0
    short_score += min(8,max(0,adxv-15)*0.4)
    short_score += min(17,max(0,rr_short/desired_rr)*17)
    short_score += min(8,max(0,rv-0.5)*5) if asset_class in ("Stocks","ETFs") else 5
    short_score=min(100,short_score)

    direction="LONG" if long_score>=short_score+5 else "SHORT" if short_score>=long_score+5 else "NEUTRAL"
    score=max(long_score,short_score)
    if direction=="LONG":
        entry=max(support+0.15*atr,min(price,float(e20.iloc[-1]))); stop=support-0.30*atr; target=resistance
        rr=(target-entry)/(entry-stop) if entry>stop and target>entry else 0
    elif direction=="SHORT":
        entry=min(resistance-0.15*atr,max(price,float(e20.iloc[-1]))); stop=resistance+0.30*atr; target=support
        rr=(entry-target)/(stop-entry) if stop>entry and entry>target else 0
    else:
        entry=price; stop=support-0.3*atr; target=resistance; rr=0

    decision="ENTRY READY" if score>=78 and rr>=desired_rr else "WATCH / NEAR ENTRY" if score>=68 else "WAIT FOR CONFIRMATION" if score>=58 else "PASS"
    return {
        "price":round(price,6),"score":round(score,1),"long_score":round(long_score,1),"short_score":round(short_score,1),"direction":direction,"decision":decision,
        "entry":round(entry,6),"stop":round(stop,6),"target":round(target,6),"rr":round(rr,2),
        "support":round(support,6),"resistance":round(resistance,6),"atr":round(atr,6),"atr_pct":round(atr/price*100,2),"rsi14":round(rsi,1),
        "macd":round(float(macd.iloc[-1]),6),"macd_signal":round(float(sig.iloc[-1]),6),"macd_hist":round(float(hist.iloc[-1]),6),"macd_hist_change":round(float(hist.iloc[-1]-hist.iloc[-2]),6),
        "adx":round(adxv,1),"plus_di":round(float(pdi.iloc[-1]),1),"minus_di":round(float(mdi.iloc[-1]),1),"rvol":round(rv,2),
        "ema20":round(float(e20.iloc[-1]),6),"ema50":round(float(e50.iloc[-1]),6),"ema200":round(float(e200.iloc[-1]),6) if len(x)>=200 else None,
    }


def _batch_slice(df, symbol):
    if df is None or df.empty: return pd.DataFrame()
    if isinstance(df.columns,pd.MultiIndex):
        try:
            if symbol in set(map(str,df.columns.get_level_values(0))): return _flat(df[symbol],symbol)
            if symbol in set(map(str,df.columns.get_level_values(1))): return _flat(df.xs(symbol,axis=1,level=1,drop_level=True),symbol)
        except Exception: return pd.DataFrame()
    return _flat(df,symbol)



def _normalize_asset_class(asset_class: str) -> str:
    value = str(asset_class or "Stocks").strip()
    aliases = {
        "Stock": "Stocks", "Stocks": "Stocks",
        "ETF": "ETFs", "ETFs": "ETFs",
        "Commodity": "Commodities", "Commodities": "Commodities",
        "Index": "Indices", "Indices": "Indices",
        "Forex": "Forex", "Crypto": "Crypto",
    }
    return aliases.get(value, value)



def _build_directional_plan(
    result: dict,
    direction: str,
    account: dict,
    asset_class: str,
    config: dict,
    desired_rr: float,
    user_leverage_cap: float,
    risk_buffer_per_trade_pct: float,
    margin_use_pct: float,
) -> dict:
    """Build an independently sized LONG or SHORT scenario from one technical snapshot."""
    direction = str(direction).upper()
    if direction not in ("LONG", "SHORT"):
        raise ValueError("direction must be LONG or SHORT")

    price = float(result.get("price", 0))
    atr = max(0.0, float(result.get("atr", 0)))
    support = float(result.get("support", 0))
    resistance = float(result.get("resistance", 0))
    ema20 = float(result.get("ema20", price) or price)
    score = float(result.get("long_score" if direction == "LONG" else "short_score", 0))

    if direction == "LONG":
        entry = max(support + 0.15 * atr, min(price, ema20))
        stop = max(0.0, support - 0.30 * atr)
        structural_target = resistance
        risk_unit = max(0.0, entry - stop)
        desired_target = entry + max(0.0, float(desired_rr)) * risk_unit
        one_r_target = entry + risk_unit
        entry_low = max(0.0, min(entry, price) - 0.15 * atr)
        entry_high = max(entry_low, entry + 0.10 * atr)
        t1 = structural_target if structural_target > entry else one_r_target
        t2 = max(t1, desired_target)
        rr = (t1 - entry) / risk_unit if risk_unit > 0 and t1 > entry else 0.0
        invalidation = f"Daily close below approximately {stop:.5f} invalidates the planned long structure."
        entry_note = (
            "Prefer a hold/reclaim of support inside the entry zone. Avoid chasing materially above the zone; "
            "a higher entry increases stop distance and reduces reward/risk."
        )
    else:
        entry = min(resistance - 0.15 * atr, max(price, ema20))
        stop = resistance + 0.30 * atr
        structural_target = support
        risk_unit = max(0.0, stop - entry)
        desired_target = entry - max(0.0, float(desired_rr)) * risk_unit
        one_r_target = entry - risk_unit
        entry_low = min(entry, entry - 0.10 * atr)
        entry_high = max(entry, price) + 0.15 * atr
        t1 = structural_target if 0 < structural_target < entry else one_r_target
        t2 = min(t1, desired_target) if desired_target > 0 else t1
        rr = (entry - t1) / risk_unit if risk_unit > 0 and 0 < t1 < entry else 0.0
        invalidation = f"Daily close above approximately {stop:.5f} invalidates the planned short structure."
        entry_note = (
            "Prefer resistance to hold and downside momentum to confirm inside the entry zone. Avoid chasing "
            "materially below the zone; a lower short entry increases stop distance and reduces reward/risk."
        )

    lev = effective_leverage(asset_class, user_leverage_cap, config.get("sabio_leverage_overrides"))
    buffer = max(0.0, float(account.get("usable_risk_buffer", 0)))
    trade_risk = max(0.0, buffer * max(0.0, float(risk_buffer_per_trade_pct)) / 100.0)
    equity = max(0.0, float(account.get("current_equity", 0)))
    risk_units = math.floor(trade_risk / risk_unit) if risk_unit > 0 else 0
    max_notional = equity * lev * max(0.0, float(margin_use_pct)) / 100.0
    leverage_units = math.floor(max_notional / entry) if entry > 0 else 0
    units = max(0, min(risk_units, leverage_units))
    risk_at_stop = units * risk_unit
    notional = units * entry
    margin = notional / lev if lev > 0 else 0.0
    risk_equity_pct = (risk_at_stop / equity * 100.0) if equity > 0 else 0.0
    desired_rr_met = rr >= float(desired_rr)

    if units <= 0:
        plan_status = "NO SIZE AVAILABLE"
    elif score >= 78 and desired_rr_met:
        plan_status = "ENTRY READY"
    elif score >= 68 and desired_rr_met:
        plan_status = "WATCH / NEAR ENTRY"
    elif not desired_rr_met:
        plan_status = "WAIT — R:R BELOW TARGET"
    elif score >= 58:
        plan_status = "WAIT FOR CONFIRMATION"
    else:
        plan_status = "PASS"

    return {
        "direction": direction,
        "score": round(score, 1),
        "plan_status": plan_status,
        "entry": round(entry, 6),
        "entry_low": round(entry_low, 6),
        "entry_high": round(entry_high, 6),
        "stop": round(stop, 6),
        "risk_per_unit": round(risk_unit, 6),
        "target": round(t1, 6),
        "target1": round(t1, 6),
        "target2": round(t2, 6),
        "desired_rr_target": round(desired_target, 6),
        "rr": round(rr, 2),
        "desired_rr": round(float(desired_rr), 2),
        "desired_rr_met": bool(desired_rr_met),
        "effective_leverage": round(lev, 2),
        "trade_risk_budget": round(trade_risk, 2),
        "proxy_units": int(units),
        "risk_at_stop": round(risk_at_stop, 2),
        "risk_equity_pct": round(risk_equity_pct, 3),
        "position_notional": round(notional, 2),
        "approx_margin": round(margin, 2),
        "remaining_buffer_after_stop": round(max(0.0, buffer - risk_at_stop), 2),
        "entry_note": entry_note,
        "invalidation_note": invalidation,
        "unit_note": "Shares/units proxy; verify Sabio contract multiplier, lot size, spread and symbol availability in Traderoom.",
    }


def analyze_symbol_scenarios(
    config: dict,
    account: dict,
    sabio_symbol: str,
    yahoo_symbol: str | None = None,
    asset_class: str = "Stocks",
    desired_rr: float = 2.0,
    user_leverage_cap: float = 20.0,
    risk_buffer_per_trade_pct: float = 20.0,
    margin_use_pct: float = 20.0,
    current_price_override: float | None = None,
    current_price_source: str | None = None,
) -> dict:
    """Return independently evaluated LONG and SHORT plans plus the preferred bias."""
    sabio_symbol = str(sabio_symbol or "").strip()
    yahoo_symbol = str(yahoo_symbol or sabio_symbol).strip()
    asset_class = _normalize_asset_class(asset_class)
    if not sabio_symbol or not yahoo_symbol:
        raise RuntimeError("A Sabio symbol and Yahoo data symbol are required.")

    try:
        frame = yf.download(
            yahoo_symbol,
            period="1y",
            interval="1d",
            auto_adjust=True,
            progress=False,
            threads=False,
        )
    except Exception as exc:
        raise RuntimeError(f"{yahoo_symbol}: market-data request failed: {type(exc).__name__}: {exc}")

    frame = _flat(frame, yahoo_symbol)
    result = _score_frame(frame, asset_class, desired_rr, price_override=current_price_override)
    if result is None:
        raise RuntimeError(f"{yahoo_symbol}: not enough usable daily history for the Sabio trade plan.")

    long_plan = _build_directional_plan(
        result, "LONG", account, asset_class, config, desired_rr,
        user_leverage_cap, risk_buffer_per_trade_pct, margin_use_pct,
    )
    short_plan = _build_directional_plan(
        result, "SHORT", account, asset_class, config, desired_rr,
        user_leverage_cap, risk_buffer_per_trade_pct, margin_use_pct,
    )

    long_score = float(long_plan.get("score", 0))
    short_score = float(short_plan.get("score", 0))
    edge = abs(long_score - short_score)
    if long_score >= short_score + 5:
        preferred = "LONG"
        recommendation = f"LONG BIAS — long score leads short by {edge:.1f} points."
    elif short_score >= long_score + 5:
        preferred = "SHORT"
        recommendation = f"SHORT BIAS — short score leads long by {edge:.1f} points."
    else:
        preferred = "NEUTRAL"
        recommendation = f"BALANCED / WAIT — long and short scores are only {edge:.1f} points apart."

    chart_rows=[]
    try:
        x=frame.tail(140).copy()
        ema20=x["Close"].astype(float).ewm(span=20,adjust=False).mean()
        ema50=x["Close"].astype(float).ewm(span=50,adjust=False).mean()
        for idx,row in x.iterrows():
            chart_rows.append({
                "timestamp": pd.Timestamp(idx).isoformat(),
                "close": round(float(row["Close"]),6),
                "ema20": round(float(ema20.loc[idx]),6),
                "ema50": round(float(ema50.loc[idx]),6),
            })
    except Exception:
        chart_rows=[]

    context = {
        "price": result.get("price"),
        "support": result.get("support"),
        "resistance": result.get("resistance"),
        "atr": result.get("atr"),
        "atr_pct": result.get("atr_pct"),
        "rsi14": result.get("rsi14"),
        "macd": result.get("macd"),
        "macd_signal": result.get("macd_signal"),
        "macd_hist": result.get("macd_hist"),
        "macd_hist_change": result.get("macd_hist_change"),
        "adx": result.get("adx"),
        "plus_di": result.get("plus_di"),
        "minus_di": result.get("minus_di"),
        "rvol": result.get("rvol"),
        "ema20": result.get("ema20"),
        "ema50": result.get("ema50"),
        "ema200": result.get("ema200"),
    }

    return {
        "sabio_symbol": sabio_symbol,
        "yahoo_symbol": yahoo_symbol,
        "asset_class": asset_class,
        "preferred_direction": preferred,
        "recommendation": recommendation,
        "score_edge": round(edge, 1),
        "long_score": round(long_score, 1),
        "short_score": round(short_score, 1),
        "long_plan": long_plan,
        "short_plan": short_plan,
        "market_context": context,
        "chart": chart_rows,
        "current_price_source": str(current_price_source or ("Manual/current-price override" if float(current_price_override or 0)>0 else "Sabio market data")),
        "current_price_override_used": bool(float(current_price_override or 0)>0),
        "analyzed_at": datetime.now(NY).isoformat(timespec="seconds"),
    }


def analyze_symbol(
    config: dict,
    account: dict,
    sabio_symbol: str,
    yahoo_symbol: str | None = None,
    asset_class: str = "Stocks",
    desired_rr: float = 2.0,
    user_leverage_cap: float = 20.0,
    risk_buffer_per_trade_pct: float = 20.0,
    margin_use_pct: float = 20.0,
    current_price_override: float | None = None,
    current_price_source: str | None = None,
) -> dict:
    """Backward-compatible single-plan view with both directional scenarios attached."""
    scenarios = analyze_symbol_scenarios(
        config, account, sabio_symbol, yahoo_symbol, asset_class, desired_rr,
        user_leverage_cap, risk_buffer_per_trade_pct, margin_use_pct,
        current_price_override=current_price_override, current_price_source=current_price_source,
    )
    preferred = scenarios.get("preferred_direction", "NEUTRAL")
    if preferred == "LONG":
        primary = dict(scenarios["long_plan"])
    elif preferred == "SHORT":
        primary = dict(scenarios["short_plan"])
    else:
        # Keep a usable price geometry for older consumers while clearly marking WAIT.
        lp, sp = scenarios["long_plan"], scenarios["short_plan"]
        primary = dict(lp if float(lp.get("score",0)) >= float(sp.get("score",0)) else sp)
        primary["direction"] = "NEUTRAL"
        primary["plan_status"] = "WAIT — LONG/SHORT SCORES BALANCED"

    ctx = scenarios.get("market_context", {})
    return {
        "sabio_symbol": scenarios["sabio_symbol"],
        "yahoo_symbol": scenarios["yahoo_symbol"],
        "asset_class": scenarios["asset_class"],
        **ctx,
        **primary,
        "preferred_direction": preferred,
        "recommendation": scenarios.get("recommendation"),
        "score_edge": scenarios.get("score_edge"),
        "long_score": scenarios.get("long_score"),
        "short_score": scenarios.get("short_score"),
        "long_plan": scenarios.get("long_plan"),
        "short_plan": scenarios.get("short_plan"),
        "chart": scenarios.get("chart", []),
        "current_price_source": scenarios.get("current_price_source"),
        "current_price_override_used": scenarios.get("current_price_override_used"),
        "analyzed_at": scenarios.get("analyzed_at"),
    }


def scan_universe(config: dict, account: dict, desired_rr: float = 2.0, user_leverage_cap: float = 20.0, risk_buffer_per_trade_pct: float = 20.0, margin_use_pct: float = 20.0, max_results: int = 15) -> dict:
    rows=universe(config); mapped=[r for r in rows if r.get("yahoo_symbol")]
    # Avoid duplicate Yahoo downloads for Sabio aliases.
    by_yahoo={}
    for r in mapped: by_yahoo.setdefault(r["yahoo_symbol"],r)
    symbols=list(by_yahoo)
    scores=[]; failed=[]
    for i in range(0,len(symbols),40):
        chunk=symbols[i:i+40]
        try:
            data=yf.download(chunk,period="1y",interval="1d",auto_adjust=True,progress=False,threads=True,group_by="ticker")
        except Exception as exc:
            failed.extend(chunk); continue
        for s in chunk:
            meta=by_yahoo[s]; frame=_batch_slice(data,s)
            result=_score_frame(frame,meta["asset_class"],desired_rr)
            if result is None:
                failed.append(s); continue
            lev=effective_leverage(meta["asset_class"],user_leverage_cap,config.get("sabio_leverage_overrides"))
            buffer=float(account.get("usable_risk_buffer",0)); trade_risk=max(0.0,buffer*risk_buffer_per_trade_pct/100.0)
            if result["direction"]=="LONG": risk_unit=max(0.0,result["entry"]-result["stop"])
            elif result["direction"]=="SHORT": risk_unit=max(0.0,result["stop"]-result["entry"])
            else: risk_unit=0
            risk_units=math.floor(trade_risk/risk_unit) if risk_unit>0 else 0
            max_notional=float(account.get("current_equity",0))*lev*margin_use_pct/100.0
            leverage_units=math.floor(max_notional/result["entry"]) if result["entry"]>0 else 0
            units=max(0,min(risk_units,leverage_units))
            risk_at_stop=units*risk_unit
            margin=(units*result["entry"])/lev if lev>0 else 0
            scores.append({**meta,**result,"effective_leverage":lev,"trade_risk_budget":round(trade_risk,2),"proxy_units":units,"risk_at_stop":round(risk_at_stop,2),"approx_margin":round(margin,2),"unit_note":"Shares/units proxy; verify Sabio contract multiplier/volume in Traderoom."})
    scores.sort(key=lambda x:(0 if x["decision"]=="ENTRY READY" else 1 if x["decision"]=="WATCH / NEAR ENTRY" else 2,-x["score"]))
    return {
        "timestamp":datetime.now(NY).isoformat(timespec="seconds"),"reference_count":len(rows),"mapped_count":len(symbols),"valid_count":len(scores),"failed_count":len(set(failed)),
        "results":scores[:max(1,min(50,max_results))],"source":REFERENCE_SOURCE,"official_rules_verified":OFFICIAL_RULES_VERIFIED,
        "note":"The public Sabio site confirms 250+ assets but does not publish a complete current symbol table. This scanner covers the bundled reference universe plus user-imported symbols."
    }
