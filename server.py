from __future__ import annotations

import hashlib
import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from scanner_engine import scan_market
from position_drawdown import calculate_trim_plan, calculate_buy_price_drawdown_scenario
from sabio_manager import sabio_limits, analyze_symbol
from frontend_bundle import ensure_frontend

from macd_engine import (
    default_macd_profile, normalize_profile, analyze_macd_ticker,
    analyze_macd_at_time, profile_from_historical_replay
)

BASE = Path(__file__).resolve().parent
WEB = BASE / "web"
_CREATED_FRONTEND_FILES = ensure_frontend(WEB)
APP_VERSION = "33-mobile-standalone"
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

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

_CACHE: dict[str, dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()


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
    }


@app.get("/api/quote/{ticker}")
def quote(ticker: str):
    symbol = ticker.upper().strip()
    if not symbol:
        raise HTTPException(400, "Ticker is required.")
    key = f"quote:{symbol}"
    cached = cache_get(key, 10)
    if cached:
        return cached
    try:
        t = yf.Ticker(symbol)
        fast = t.fast_info
        price = float(fast.get("last_price") or fast.get("lastPrice") or 0)
        if price <= 0:
            h = t.history(period="5d", interval="1d", auto_adjust=True)
            if h.empty:
                raise RuntimeError("No price data.")
            price = float(h["Close"].iloc[-1])
        result = {
            "ticker": symbol,
            "price": round(price, 6),
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        cache_set(key, result)
        return result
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
        plan = analyze_symbol(
            {},
            limits,
            req.sabio_symbol,
            req.yahoo_symbol or req.sabio_symbol,
            req.asset_class,
            desired_rr=req.desired_rr,
            user_leverage_cap=req.leverage_cap,
            risk_buffer_per_trade_pct=req.risk_buffer_per_trade_pct,
            margin_use_pct=req.margin_use_pct,
        )
        return {"limits": safe_json(limits), "plan": safe_json(plan)}
    except Exception as exc:
        raise HTTPException(502, f"Sabio analysis failed: {type(exc).__name__}: {exc}")


@app.get("/api/macd/default-profile")
def macd_default():
    return safe_json(default_macd_profile())


@app.post("/api/macd/test")
def macd_test(req: MacdTestRequest):
    try:
        profile = normalize_profile(req.profile or default_macd_profile())
        return safe_json(analyze_macd_ticker(req.ticker, profile, cache_seconds=45))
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
            req.ticker,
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
    requested = WEB / path
    if path and requested.is_file():
        return FileResponse(requested)
    return FileResponse(WEB / "index.html")
