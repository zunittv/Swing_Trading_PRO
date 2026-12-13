from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import market_data as yf
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from scanner_engine import scan_market
from price_provider import resolve_current_price
from market_data import normalize_symbol, data_route
from inverse_chart import load_chart_frame, chart_payload, SUPPORTED_TIMEFRAMES as INVERSE_TIMEFRAMES
from position_drawdown import calculate_trim_plan, calculate_buy_price_drawdown_scenario
from sabio_manager import sabio_limits, analyze_symbol
from gex_engine import analyze_naive_gex
from volume_positioning import analyze_volume_positioning, simulate_stack_conversion_cascade, analyze_multitimeframe_stack_conversions, autofill_stack_cascade_standard, STACK_TIMEFRAMES
from exit_calculator import build_auto_exit_suite, build_manual_exit_plan
from volume_candle_profile import analyze_volume_candles
from volume_rr_live import analyze_live_volume_rr
from candle_pattern_live import analyze_live_candle_pattern, build_pattern_plan
from timeframe_engine import analyze_timeframes
from bounce_ladder import analyze_bounce_ladder, analyze_bounce_market_stack, BOUNCE_STACK_PRESETS
from cascade_backtest import run_xauusd_cascade_backtest, compact_rows as compact_cascade_backtest_rows
from frontend_bundle import ensure_frontend
from product_catalog import WORKSPACES, STRATEGY_PRESETS, TOOL_CATALOG
from app_health import run_symbol_health, local_system_health

from macd_engine import (
    default_macd_profile, normalize_profile, analyze_macd_ticker,
    analyze_macd_at_time, profile_from_historical_replay
)
from live_macd_overlay import analyze_live_macd_overlay, ALL_TIMEFRAMES as LIVE_MACD_TIMEFRAMES

BASE = Path(__file__).resolve().parent
WEB = BASE / "web"
_CREATED_FRONTEND_FILES = ensure_frontend(WEB)
APP_VERSION = "65-render-desk"
NY = "America/New_York"

DEFAULT_SCANNER_CONFIG = {
    "scanner_market": "US",
    "scanner_min_price": 2.0,
    "scanner_max_price": 500.0,
    "scanner_min_volume": 500000,
    "scanner_min_market_cap": 300000000,
    "scanner_min_change_pct": 0.25,
    "scanner_candidate_limit": 35,
    "scanner_fallback_candidate_limit": 90,
    "scanner_min_fallback_opportunity_score": 38.0,
    "scanner_progressive_fallback": True,
    "scanner_target_count": 5,
    "scanner_momentum_timing_mode": "EARLY ENTRY",
    "scanner_early_discovery_min_change_pct": -2.0,
    "scanner_early_entry_min_score": 62.0,
    "scanner_first_pullback_min_impulse_pct": 3.0,
    "scanner_first_pullback_max_from_peak_pct": 6.0,
    "scanner_first_pullback_min_retrace_pct": 12.0,
    "scanner_first_pullback_max_retrace_pct": 58.0,
    "scanner_pre_run_max_distance_ema20_pct": 3.5,
    "scanner_late_extension_ema20_pct": 7.0,
    "scanner_late_rsi14": 72.0,
}

app = FastAPI(
    title="Swing Score Pro Mobile API",
    version=APP_VERSION,
    docs_url="/api/docs",
    redoc_url=None,
)

from hosted_desk import router as desk_api
app.include_router(desk_api)
app.add_middleware(GZipMiddleware, minimum_size=1800)


@app.middleware("http")
async def response_cache_control(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
    return response


_CACHE: dict[str, dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()


def canonical_ticker(value: str) -> str:
    return normalize_symbol(str(value or "").upper().strip())


def cache_get(key: str, ttl: int):
    with _CACHE_LOCK:
        row = _CACHE.get(key)
        if not row:
            return None
        if time.time() - row["time"] > ttl:
            _CACHE.pop(key, None)
            return None
        return row["value"]


def cache_set(key: str, value: Any):
    with _CACHE_LOCK:
        if len(_CACHE) >= 50:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = {"time": time.time(), "value": value}


def safe_json(value: Any):
    if isinstance(value, dict):
        return {str(k): safe_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [safe_json(v) for v in value]
    if isinstance(value, tuple):
        return [safe_json(v) for v in value]
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    return value


class PositionRiskRequest(BaseModel):
    shares_held: float = Field(ge=0)
    average_cost: float = Field(ge=0)
    current_price: float = Field(gt=0)
    day_open: float = Field(ge=0)
    peak_price: float = Field(gt=0)
    pullback_from_open_pct: float = Field(default=0, ge=0, le=50)
    pullback_from_cost_pct: float = Field(default=0, ge=0, le=90)
    pullback_current_to_open_pct: float = Field(default=50, ge=0, le=100)
    max_trailing_drawdown_pct: float = Field(default=10, gt=0, le=100)
    account_total: float = Field(gt=0)
    account_high_water_mark: float = Field(gt=0)


class BuyPriceRequest(BaseModel):
    shares_held: float = Field(ge=0)
    average_cost: float = Field(ge=0)
    current_price: float = Field(gt=0)
    account_total: float = Field(gt=0)
    account_high_water_mark: float = Field(gt=0)
    max_trailing_drawdown_pct: float = Field(default=10, gt=0, le=100)
    drop_from_entry_pct: float = Field(default=10, ge=0, le=99)


class SabioRequest(BaseModel):
    sabio_symbol: str
    yahoo_symbol: str | None = None
    asset_class: str = "Stocks"
    initial_balance: float = Field(default=20000, gt=0)
    previous_day_closed_balance: float = Field(default=20000, gt=0)
    closed_balance_hwm: float = Field(default=20000, gt=0)
    current_balance: float = Field(default=20000, gt=0)
    current_equity: float = Field(default=20000, gt=0)
    daily_loss_pct: float = Field(default=5.0, gt=0, le=100)
    trailing_drawdown_pct: float = Field(default=6.0, gt=0, le=100)
    funded_post_payout: bool = False
    desired_rr: float = Field(default=2.0, gt=0, le=10)
    leverage_cap: float = Field(default=20.0, ge=1, le=100)
    risk_buffer_per_trade_pct: float = Field(default=20.0, gt=0, le=100)
    margin_use_pct: float = Field(default=20.0, gt=0, le=100)
    manual_price: float = Field(default=0.0, ge=0)
    price_mode: str = "Prefer live; manual fallback"


class TimeframeRequest(BaseModel):
    ticker: str
    manual_price: float = Field(default=0.0, ge=0)
    price_mode: str = "Prefer live; manual fallback"


class CandleVolumeRequest(BaseModel):
    ticker: str
    days: int = Field(default=0, ge=0, le=30)
    hours: int = Field(default=4, ge=0, le=23)
    minutes: int = Field(default=0, ge=0, le=59)
    candle_interval: str = "Auto"
    manual_price: float = Field(default=0.0, ge=0)
    price_mode: str = "Prefer live; manual fallback"


class LiveVolumeRRRequest(BaseModel):
    ticker: str
    timeframes: list[str] = Field(default_factory=lambda: ["1m","5m","10m","15m","30m","1h","4h","1D"])
    cohort_bars: int = Field(default=12, ge=4, le=30)
    manual_price: float = Field(default=0.0, ge=0)
    price_mode: str = "Prefer live; manual fallback"


class CandlePatternRequest(BaseModel):
    ticker: str
    timeframes: list[str] = Field(default_factory=lambda: ["1m","5m","10m","15m","30m","1h","4h","1D"])
    bars: int = Field(default=14, ge=4, le=30)
    manual_price: float = Field(default=0.0, ge=0)
    price_mode: str = "Prefer live; manual fallback"
    manual_risk_lines: dict[str, dict[str, float]] = Field(default_factory=dict)
    plan_timeframes: list[str] = Field(default_factory=list)
    logic_mode: str = "Suggested"
    custom_macd: bool = True
    custom_gex: bool = True


class PressureRequest(BaseModel):
    ticker: str
    interval: str = "15m"
    lookback_sessions: int = Field(default=10, ge=3, le=20)
    bins: int = Field(default=28, ge=16, le=48)
    manual_price: float = Field(default=0.0, ge=0)
    price_mode: str = "Prefer live; manual fallback"
    use_gex: bool = True


class ExitAutoRequest(BaseModel):
    ticker: str
    shares: float = Field(gt=0)
    average_cost: float = Field(default=0.0, ge=0)
    interval: str = "15m"
    lookback_sessions: int = Field(default=10, ge=3, le=20)
    bins: int = Field(default=28, ge=16, le=48)
    manual_price: float = Field(default=0.0, ge=0)
    price_mode: str = "Prefer live; manual fallback"
    use_gex: bool = True


class ExitManualRequest(BaseModel):
    shares: float = Field(gt=0)
    average_cost: float = Field(default=0.0, ge=0)
    ranges: list[dict[str, Any]]
    normalize_to_100: bool = True


class PressureCascadeRequest(BaseModel):
    anchor_price: float = Field(gt=0)
    anchor_kind: str = "PRESSURE STACK"
    stages: list[dict[str, Any]]
    merge_tolerance: float = Field(default=0.01, gt=0)
    rr_multiple: float = Field(default=2.0, gt=0)
    external_seeds: list[dict[str, Any]] = Field(default_factory=list)
    path_mode: str = "AUTO"
    reversal_threshold: float = Field(default=0.60, ge=0.05, le=0.95)
    continuation_reserve_factor: float = Field(default=0.35, ge=0.0, le=1.5)
    min_reversal_cluster_share: float = Field(default=0.10, ge=0.0, le=1.0)
    sequential_confirmation: bool = True


class PressureCascadeAutofillRequest(BaseModel):
    ticker: str
    anchor_price: float = Field(gt=0)
    anchor_kind: str = "PRESSURE STACK"
    stage_count: int = Field(default=6, ge=1)
    time_window_value: float = Field(default=4.0, gt=0)
    time_window_unit: str = "Hours"
    time_half_life_value: float = Field(default=1.0, gt=0)
    max_risks_per_stage: int = Field(default=4, ge=1, le=7)
    manual_price: float = Field(default=0.0, ge=0)
    price_mode: str = "Prefer live; manual fallback"
    bins: int = Field(default=28, ge=16, le=48)
    calibration_timeframe: str = "5m"
    volatility_normalize_xau: bool = True
    xau_atr_fraction: float = Field(default=0.33, ge=0.10, le=1.00)


class CascadeBacktestRequest(BaseModel):
    period: str = "7d"
    optimize: bool = True
    max_anchors_per_tf: int = Field(default=700, ge=100, le=2000)


class PressureStackTrackerRequest(BaseModel):
    ticker: str
    timeframes: list[str] = Field(default_factory=lambda: list(STACK_TIMEFRAMES))
    recent_bars: int = Field(default=240, ge=60, le=1200)
    bins: int = Field(default=28, ge=16, le=48)
    manual_price: float = Field(default=0.0, ge=0)
    price_mode: str = "Prefer live; manual fallback"
    merge_tolerance: float = Field(default=0.01, gt=0)
    previous_snapshot: dict[str, Any] | None = None
    previous_spot: float | None = None


class BounceRequest(BaseModel):
    low: float
    high: float
    start: float
    first_direction: str = "Auto from starting point"
    exhaustion_pct: float = Field(default=1.0, gt=0, lt=25)


class BounceMarketStackRequest(BaseModel):
    ticker: str
    low: float
    high: float
    start: float | None = None
    analysis_timeframe: str = "5m"
    preset_name: str = "Balanced · Volume + Incentive"
    cascade_profile: dict[str, Any] | None = None
    bins: int = Field(default=28, ge=16, le=48)
    use_gex: bool = True


class InverseChartRequest(BaseModel):
    ticker: str
    timeframe: str = "5m"
    period: str | None = "5d"
    start: str | None = None
    end: str | None = None
    include_extended: bool = True
    pivot: float | None = None
    max_rows: int = Field(default=500, ge=30, le=5000)


class GexRequest(BaseModel):
    ticker: str
    manual_price: float = Field(default=0.0, ge=0)
    price_mode: str = "Prefer live; manual fallback"



class LiveMacdOverlayRequest(BaseModel):
    ticker: str
    timeframes: list[str] = Field(default_factory=lambda: list(LIVE_MACD_TIMEFRAMES))
    basis: str = "ATR normalized"
    points: int = Field(default=80, ge=25, le=200)
    fast: int = Field(default=12, ge=2, le=100)
    slow: int = Field(default=26, ge=3, le=200)
    signal: int = Field(default=9, ge=2, le=100)


class MacdTestRequest(BaseModel):
    ticker: str
    profile: dict[str, Any] | None = None


class MacdReplayRequest(BaseModel):
    ticker: str
    target_timestamp: str
    profile: dict[str, Any] | None = None
    timeframes: list[str] | None = None
    chart_bars: int = Field(default=60, ge=20, le=180)


class MacdCaptureRequest(BaseModel):
    replay: dict[str, Any]
    base_profile: dict[str, Any] | None = None
    tolerance_pct: float = Field(default=15.0, ge=1, le=200)
    require_mode: str = "All enabled"


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "version": APP_VERSION,
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "architecture": "hosted-pwa",
        "frontend_recovered_files": _CREATED_FRONTEND_FILES,
        "gold_routes": {"XAUUSD": data_route("XAUUSD"), "GC=F": data_route("GC=F")},
    }


@app.get("/api/product/catalog")
def product_catalog():
    return safe_json({"workspaces": WORKSPACES, "strategies": STRATEGY_PRESETS, "tool_catalog": TOOL_CATALOG, "version": APP_VERSION})


@app.get("/api/data-health/{ticker}")
def data_health(ticker: str, interval: str = Query(default="5m"), prepost: bool = Query(default=True)):
    return safe_json({
        "provider_test": run_symbol_health(canonical_ticker(ticker), interval=interval, prepost=prepost),
        "local": local_system_health(BASE),
    })


@app.get("/api/quote/{ticker}")
def quote(
    ticker: str,
    manual_price: float = Query(default=0.0, ge=0),
    mode: str = Query(default="Prefer live; manual fallback"),
):
    symbol = canonical_ticker(ticker)
    if not symbol:
        raise HTTPException(400, "Ticker is required.")
    allowed = {"Prefer live; manual fallback", "Live only", "Manual only"}
    if mode not in allowed:
        mode = "Prefer live; manual fallback"
    secrets = {
        # Configure on the host only. Never place the token in browser JavaScript.
        # For a publicly shared app, use market data only under a license that
        # permits display/redistribution to your users.
        "tiingo_token": os.getenv("TIINGO_API_KEY", "").strip(),
    }
    try:
        result = resolve_current_price(
            symbol,
            manual_price=manual_price,
            mode=mode,
            live_quote=None,
            secrets=secrets,
            cache_seconds=5,
        )
        if not result.get("available"):
            raise HTTPException(503, result.get("note") or "Current price unavailable.")
        return safe_json({"ticker": symbol, **result})
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"{symbol}: {type(exc).__name__}: {exc}")


@app.get("/api/momentum")
def momentum(force: bool = Query(default=False)):
    # Public/shared scanner cache. This prevents every installed phone from
    # independently hammering Yahoo on each refresh. Even a manual refresh
    # reuses a result younger than 30 seconds.
    cached = cache_get("momentum:default", 30 if force else 180)
    if cached:
        return cached
    try:
        result = safe_json(scan_market(dict(DEFAULT_SCANNER_CONFIG)).to_dict())
        cache_set("momentum:default", result)
        return result
    except Exception as exc:
        raise HTTPException(502, f"Momentum scan failed: {type(exc).__name__}: {exc}")


@app.post("/api/risk/position")
def risk_position(req: PositionRiskRequest):
    try:
        return safe_json(calculate_trim_plan(
            req.shares_held, req.average_cost, req.current_price,
            req.day_open, req.peak_price,
            req.pullback_from_open_pct, req.pullback_from_cost_pct,
            req.pullback_current_to_open_pct, req.max_trailing_drawdown_pct,
            account_total=req.account_total,
            account_high_water_mark=max(req.account_total, req.account_high_water_mark),
        ))
    except Exception as exc:
        raise HTTPException(400, f"Risk calculation failed: {type(exc).__name__}: {exc}")


@app.post("/api/risk/buy-price")
def risk_buy_price(req: BuyPriceRequest):
    try:
        return safe_json(calculate_buy_price_drawdown_scenario(
            req.shares_held, req.average_cost, req.current_price,
            req.account_total, max(req.account_total, req.account_high_water_mark),
            req.max_trailing_drawdown_pct, req.drop_from_entry_pct,
        ))
    except Exception as exc:
        raise HTTPException(400, f"Buy-price calculation failed: {type(exc).__name__}: {exc}")


@app.post("/api/sabio/analyze")
def sabio_analyze(req: SabioRequest):
    try:
        limits = sabio_limits(
            req.initial_balance,
            req.previous_day_closed_balance,
            req.closed_balance_hwm,
            req.current_balance,
            req.current_equity,
            req.daily_loss_pct,
            req.trailing_drawdown_pct,
            req.funded_post_payout,
        )
        symbol=req.yahoo_symbol or req.sabio_symbol
        pinfo=resolve_current_price(
            symbol, manual_price=req.manual_price, mode=req.price_mode, live_quote=None,
            secrets={"tiingo_token": os.getenv("TIINGO_API_KEY", "").strip()}, cache_seconds=5,
        )
        if not pinfo.get("available") or (req.price_mode == "Live only" and pinfo.get("stale")):
            raise RuntimeError(pinfo.get("note") or "No usable current price.")
        plan = analyze_symbol(
            {},
            limits,
            req.sabio_symbol,
            symbol,
            req.asset_class,
            desired_rr=req.desired_rr,
            user_leverage_cap=req.leverage_cap,
            risk_buffer_per_trade_pct=req.risk_buffer_per_trade_pct,
            margin_use_pct=req.margin_use_pct,
            current_price_override=float(pinfo.get("price",0)),
            current_price_source=str(pinfo.get("source","Current price")),
        )
        return {"limits": safe_json(limits), "price_info": safe_json(pinfo), "plan": safe_json(plan)}
    except Exception as exc:
        raise HTTPException(502, f"Sabio analysis failed: {type(exc).__name__}: {exc}")


@app.post("/api/timeframes/analyze")
def timeframes_analyze(req: TimeframeRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    try:
        secrets={"tiingo_token": os.getenv("TIINGO_API_KEY", "").strip()}
        pinfo=resolve_current_price(ticker,manual_price=req.manual_price,mode=req.price_mode,live_quote=None,secrets=secrets,cache_seconds=5)
        if not pinfo.get("available") or (req.price_mode == "Live only" and pinfo.get("stale")):
            raise RuntimeError(pinfo.get("note") or "No usable current price.")
        analysis=analyze_timeframes(
            ticker,{},secrets,current_price_override=float(pinfo.get("price",0)),current_price_source=str(pinfo.get("source","Current price"))
        ).to_dict()
        return {"price_info":safe_json(pinfo),"analysis":safe_json(analysis)}
    except Exception as exc:
        raise HTTPException(502,f"Timeframe analysis failed: {type(exc).__name__}: {exc}")


@app.post("/api/candle-volume/analyze")
def candle_volume_analyze(req: CandleVolumeRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    if req.days==0 and req.hours==0 and req.minutes==0:
        raise HTTPException(400,"Tracking duration must be greater than zero.")
    try:
        secrets={"tiingo_token": os.getenv("TIINGO_API_KEY", "").strip()}
        pinfo=resolve_current_price(ticker,manual_price=req.manual_price,mode=req.price_mode,live_quote=None,secrets=secrets,cache_seconds=5)
        if not pinfo.get("available") or (req.price_mode == "Live only" and pinfo.get("stale")):
            raise RuntimeError(pinfo.get("note") or "No usable current price.")
        analysis=analyze_volume_candles(
            ticker,req.days,req.hours,req.minutes,req.candle_interval,current_price=float(pinfo.get("price",0)),bins=36
        )
        return {"price_info":safe_json(pinfo),"analysis":safe_json(analysis)}
    except Exception as exc:
        raise HTTPException(502,f"Candle-volume analysis failed: {type(exc).__name__}: {exc}")


@app.post("/api/candle-volume/live-rr")
def candle_volume_live_rr(req: LiveVolumeRRRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    try:
        secrets={"tiingo_token": os.getenv("TIINGO_API_KEY", "").strip()}
        pinfo=resolve_current_price(ticker,manual_price=req.manual_price,mode=req.price_mode,live_quote=None,secrets=secrets,cache_seconds=5)
        if not pinfo.get("available") or (req.price_mode == "Live only" and pinfo.get("stale")):
            raise RuntimeError(pinfo.get("note") or "No usable current price.")
        px=float(pinfo.get("price",0))
        key=f"live_rr:{ticker}:{','.join(req.timeframes)}:{req.cohort_bars}:{round(px,4)}"
        cached=cache_get(key,12)
        if cached is None:
            cached=safe_json(analyze_live_volume_rr(ticker,req.timeframes,current_price=px,cohort_bars=req.cohort_bars))
            cache_set(key,cached)
        return {"price_info":safe_json(pinfo),"analysis":cached,"gex":safe_json(gx) if gx is not None else None}
    except Exception as exc:
        raise HTTPException(502,f"Live 2R volume analysis failed: {type(exc).__name__}: {exc}")


@app.post("/api/candle-volume/pattern-live")
def candle_pattern_live(req: CandlePatternRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    try:
        secrets={"tiingo_token": os.getenv("TIINGO_API_KEY", "").strip()}
        pinfo=resolve_current_price(ticker,manual_price=req.manual_price,mode=req.price_mode,live_quote=None,secrets=secrets,cache_seconds=5)
        if not pinfo.get("available") or (req.price_mode=="Live only" and pinfo.get("stale")):
            raise RuntimeError(pinfo.get("note") or "No usable current price.")
        px=float(pinfo.get("price",0))
        contexts={tf:{} for tf in req.timeframes}
        use_macd=req.logic_mode=="All" or (req.logic_mode=="Custom" and req.custom_macd) or req.logic_mode=="Suggested"
        use_gex=req.logic_mode=="All" or (req.logic_mode=="Custom" and req.custom_gex) or req.logic_mode=="Suggested"
        if use_macd:
            try:
                mr=analyze_macd_ticker(ticker,default_macd_profile(),cache_seconds=45)
                for row in mr.get("timeframes",[]):
                    tf=row.get("timeframe")
                    if tf not in contexts:
                        continue
                    hist=float(row.get("hist",row.get("histogram",0)) or 0)
                    contexts[tf]["macd_bias"]="BULLISH" if hist>0 else "BEARISH" if hist<0 else "NEUTRAL"
            except Exception:
                pass
        if use_gex:
            try:
                gx=analyze_naive_gex(ticker,{},spot_override=px,spot_source="pattern")
                if gx.get("available"):
                    for tf in contexts:
                        if req.logic_mode=="All" or tf in ("30m","1h","4h","1D"):
                            contexts[tf]["gex_regime"]=gx.get("regime")
            except Exception:
                pass
        analysis=analyze_live_candle_pattern(
            ticker,req.timeframes,current_price=px,bars=req.bars,
            manual_risk_lines=req.manual_risk_lines,logic_context_by_tf=contexts
        )
        analysis["plan"]=build_pattern_plan(analysis,req.plan_timeframes or req.timeframes)
        return {"price_info":safe_json(pinfo),"analysis":safe_json(analysis)}
    except Exception as exc:
        raise HTTPException(502,f"Candle pattern analysis failed: {type(exc).__name__}: {exc}")


@app.post("/api/pressure/analyze")
def pressure_analyze(req: PressureRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    try:
        pinfo=resolve_current_price(
            ticker, manual_price=req.manual_price, mode=req.price_mode,
            live_quote=None, secrets={}, cache_seconds=5,
        )
        px=float(pinfo.get("price") or 0)
        gx=None
        if req.use_gex:
            key=f"gex:{ticker}"
            gx=cache_get(key,300)
            if gx is None:
                gx=analyze_naive_gex(ticker,{},spot_override=px if px>0 else None,spot_source=pinfo.get("source"))
                cache_set(key,gx)
        key=f"pressure:{ticker}:{req.interval}:{req.lookback_sessions}:{req.bins}:{round(px,4)}:{bool(req.use_gex)}"
        cached=cache_get(key,90)
        if cached is not None:
            return {"price_info":safe_json(pinfo),"analysis":cached,"gex":safe_json(gx) if gx is not None else None}
        analysis=analyze_volume_positioning(
            ticker,
            config={
                "volume_pressure_interval":req.interval,
                "volume_pressure_lookback_sessions":req.lookback_sessions,
                "volume_pressure_bins":req.bins,
            },
            current_price=px if px>0 else None,
            gex=gx,
        )
        analysis=safe_json(analysis)
        cache_set(key,analysis)
        return {"price_info":safe_json(pinfo),"analysis":analysis,"gex":safe_json(gx) if gx is not None else None}
    except Exception as exc:
        raise HTTPException(502,f"Pressure analysis failed: {type(exc).__name__}: {exc}")


@app.post("/api/exit/auto")
def exit_auto(req: ExitAutoRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    try:
        pinfo=resolve_current_price(
            ticker,manual_price=req.manual_price,mode=req.price_mode,
            live_quote=None,secrets={},cache_seconds=5,
        )
        px=float(pinfo.get("price") or 0)
        gx=None
        if req.use_gex:
            key=f"gex:{ticker}"
            gx=cache_get(key,300)
            if gx is None:
                gx=analyze_naive_gex(ticker,{},spot_override=px if px>0 else None,spot_source=pinfo.get("source"))
                cache_set(key,gx)
        pressure=analyze_volume_positioning(
            ticker,
            config={
                "volume_pressure_interval":req.interval,
                "volume_pressure_lookback_sessions":req.lookback_sessions,
                "volume_pressure_bins":req.bins,
            },
            current_price=px if px>0 else None,
            gex=gx,
        )
        suite=build_auto_exit_suite(
            pressure,total_shares=req.shares,
            average_cost=req.average_cost if req.average_cost>0 else None,
        )
        return {"price_info":safe_json(pinfo),"pressure":safe_json(pressure),"exit_suite":safe_json(suite)}
    except Exception as exc:
        raise HTTPException(502,f"EXIT auto analysis failed: {type(exc).__name__}: {exc}")


@app.post("/api/exit/manual")
def exit_manual(req: ExitManualRequest):
    try:
        result=build_manual_exit_plan(
            total_shares=req.shares,
            ranges=req.ranges,
            average_cost=req.average_cost if req.average_cost>0 else None,
            normalize_to_100=req.normalize_to_100,
        )
        return safe_json(result)
    except Exception as exc:
        raise HTTPException(400,f"EXIT manual calculation failed: {type(exc).__name__}: {exc}")


@app.post("/api/pressure/cascade")
def pressure_cascade(req: PressureCascadeRequest):
    try:
        return safe_json(simulate_stack_conversion_cascade(
            anchor_price=req.anchor_price,
            anchor_kind=req.anchor_kind,
            stages=req.stages,
            merge_tolerance=req.merge_tolerance,
            rr_multiple=req.rr_multiple,
            external_seeds=req.external_seeds,
            path_mode=req.path_mode,
            reversal_threshold=req.reversal_threshold,
            continuation_reserve_factor=req.continuation_reserve_factor,
            min_reversal_cluster_share=req.min_reversal_cluster_share,
            sequential_confirmation=req.sequential_confirmation,
        ))
    except Exception as exc:
        raise HTTPException(400,f"Pressure cascade failed: {type(exc).__name__}: {exc}")


@app.post("/api/pressure/cascade-autofill")
def pressure_cascade_autofill(req: PressureCascadeAutofillRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    try:
        pinfo=resolve_current_price(
            ticker,manual_price=req.manual_price,mode=req.price_mode,
            live_quote=None,secrets={"tiingo_token":os.getenv("TIINGO_API_KEY","").strip()},cache_seconds=5,
        )
        px=float(pinfo.get("price") or 0)
        result=autofill_stack_cascade_standard(
            ticker=ticker,
            anchor_price=req.anchor_price,
            anchor_kind=req.anchor_kind,
            stage_count=req.stage_count,
            time_window_value=req.time_window_value,
            time_window_unit=req.time_window_unit,
            time_half_life_value=req.time_half_life_value,
            max_risks_per_stage=req.max_risks_per_stage,
            current_price=px if px>0 else req.anchor_price,
            bins=req.bins,
            calibration_timeframe=req.calibration_timeframe,
            volatility_normalize_xau=req.volatility_normalize_xau,
            xau_atr_fraction=req.xau_atr_fraction,
        )
        return {"price_info":safe_json(pinfo),"analysis":safe_json(result)}
    except Exception as exc:
        raise HTTPException(502,f"Pressure cascade auto-fill failed: {type(exc).__name__}: {exc}")


@app.post("/api/pressure/cascade-backtest")
def pressure_cascade_backtest(req: CascadeBacktestRequest):
    try:
        result=run_xauusd_cascade_backtest(
            period=req.period, optimize=req.optimize, max_anchors_per_tf=req.max_anchors_per_tf
        )
        payload=safe_json(result)
        if result.get("available"):
            payload["baseline_rows"]=compact_cascade_backtest_rows(result,tuned=False)
            payload["tuned_rows"]=compact_cascade_backtest_rows(result,tuned=True)
        return payload
    except Exception as exc:
        raise HTTPException(502,f"XAUUSD cascade walk-forward failed: {type(exc).__name__}: {exc}")


@app.post("/api/pressure/stack-tracker")
def pressure_stack_tracker(req: PressureStackTrackerRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    try:
        pinfo=resolve_current_price(
            ticker,manual_price=req.manual_price,mode=req.price_mode,
            live_quote=None,secrets={"tiingo_token":os.getenv("TIINGO_API_KEY","").strip()},cache_seconds=5,
        )
        px=float(pinfo.get("price") or 0)
        result=analyze_multitimeframe_stack_conversions(
            ticker,current_price=px if px>0 else None,
            timeframes=req.timeframes,recent_bars=req.recent_bars,bins=req.bins,
            previous_snapshot=req.previous_snapshot,
            previous_spot=req.previous_spot,
            merge_tolerance=req.merge_tolerance,
        )
        return {"price_info":safe_json(pinfo),"analysis":safe_json(result)}
    except Exception as exc:
        raise HTTPException(502,f"Pressure stack tracker failed: {type(exc).__name__}: {exc}")


@app.post("/api/bounce/analyze")
def bounce_analyze(req: BounceRequest):
    try:
        return safe_json(analyze_bounce_ladder(
            req.low, req.high, req.start,
            first_direction=req.first_direction,
            exhaustion_pct=req.exhaustion_pct,
        ))
    except Exception as exc:
        raise HTTPException(400, f"Bounce analysis failed: {type(exc).__name__}: {exc}")




@app.get("/api/bounce/presets")
def bounce_presets():
    return safe_json({name: dict(cfg) for name, cfg in BOUNCE_STACK_PRESETS.items()})


@app.post("/api/inverse/chart")
def inverse_chart(req: InverseChartRequest):
    symbol = canonical_ticker(req.ticker)
    if not symbol:
        raise HTTPException(400, "Ticker is required.")
    tf = str(req.timeframe or "5m")
    if tf not in INVERSE_TIMEFRAMES:
        raise HTTPException(400, f"Unsupported timeframe: {tf}")
    try:
        frame = load_chart_frame(
            symbol, tf, period=req.period, start=req.start, end=req.end,
            include_extended=bool(req.include_extended),
        )
        if frame is None or frame.empty:
            raise HTTPException(404, "No candles were returned for this ticker/time range.")
        return safe_json(chart_payload(frame, pivot=req.pivot, max_rows=req.max_rows))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, str(exc))


@app.post("/api/gex/analyze")
def gex_analyze(req: GexRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    try:
        pinfo=resolve_current_price(
            ticker,manual_price=req.manual_price,mode=req.price_mode,
            live_quote=None,secrets={},cache_seconds=5,
        )
        px=float(pinfo.get("price") or 0)
        key=f"gex:{ticker}"
        gx=cache_get(key,300)
        if gx is None:
            gx=analyze_naive_gex(ticker,{},spot_override=px if px>0 else None,spot_source=pinfo.get("source"))
            cache_set(key,gx)
        return {"price_info":safe_json(pinfo),"gex":safe_json(gx)}
    except Exception as exc:
        raise HTTPException(502,f"GEX analysis failed: {type(exc).__name__}: {exc}")


@app.post("/api/bounce/market-stack")
def bounce_market_stack(req: BounceMarketStackRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    try:
        result=analyze_bounce_market_stack(
            ticker=ticker,low=req.low,high=req.high,start=req.start,
            analysis_timeframe=req.analysis_timeframe,preset_name=req.preset_name,
            cascade_profile=req.cascade_profile or None,bins=req.bins,
        )
        gx=None
        if req.use_gex and result.get("available"):
            spot=float(result.get("spot") or result.get("anchor") or 0)
            key=f"gex:{ticker}"
            gx=cache_get(key,300)
            if gx is None:
                gx=analyze_naive_gex(ticker,{},spot_override=spot if spot>0 else None,spot_source="Bounce market stack")
                cache_set(key,gx)
        return {"analysis":safe_json(result),"gex":safe_json(gx) if gx is not None else None}
    except Exception as exc:
        raise HTTPException(502,f"Bounce market-stack analysis failed: {type(exc).__name__}: {exc}")


@app.post("/api/macd/live-overlay")
def macd_live_overlay(req: LiveMacdOverlayRequest):
    ticker=canonical_ticker(req.ticker)
    if not ticker:
        raise HTTPException(400,"Ticker is required.")
    try:
        token=os.getenv("TIINGO_API_KEY","").strip()
        result=analyze_live_macd_overlay(
            ticker,req.timeframes,basis=req.basis,points=req.points,
            token=token,start_stream=True,fast=req.fast,slow=req.slow,signal_len=req.signal,
        )
        return safe_json(result)
    except Exception as exc:
        raise HTTPException(502,f"Live MACD overlay failed: {type(exc).__name__}: {exc}")


@app.get("/api/macd/default-profile")
def macd_default():
    return safe_json(default_macd_profile())


@app.post("/api/macd/test")
def macd_test(req: MacdTestRequest):
    try:
        profile = normalize_profile(req.profile or default_macd_profile())
        return safe_json(analyze_macd_ticker(canonical_ticker(req.ticker), profile, cache_seconds=45))
    except Exception as exc:
        raise HTTPException(502, f"MACD test failed: {type(exc).__name__}: {exc}")


@app.post("/api/macd/replay")
def macd_replay(req: MacdReplayRequest):
    try:
        profile = normalize_profile(req.profile or default_macd_profile())
        target = pd.Timestamp(req.target_timestamp)
        if target.tzinfo is None:
            target = target.tz_localize(NY)
        return safe_json(analyze_macd_at_time(
            canonical_ticker(req.ticker),
            target.to_pydatetime(),
            profile,
            timeframes=req.timeframes,
            chart_bars=req.chart_bars,
        ))
    except Exception as exc:
        raise HTTPException(502, f"MACD replay failed: {type(exc).__name__}: {exc}")


@app.post("/api/macd/capture")
def macd_capture(req: MacdCaptureRequest):
    try:
        profile = profile_from_historical_replay(
            req.replay,
            base_profile=req.base_profile or default_macd_profile(),
            tolerance_pct=req.tolerance_pct,
            require_mode=req.require_mode,
        )
        return safe_json(profile)
    except Exception as exc:
        raise HTTPException(400, f"MACD capture failed: {type(exc).__name__}: {exc}")


# Static PWA is mounted last so /api routes take priority.
app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    return FileResponse(WEB / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/service-worker.js", include_in_schema=False)
def service_worker():
    return FileResponse(WEB / "service-worker.js", media_type="application/javascript")


@app.get("/{path:path}", include_in_schema=False)
def pwa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404,"Unknown API request")
    return FileResponse(WEB / "index.html",media_type="text/html")
