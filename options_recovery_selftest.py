"""Offline API regressions. Run with python options_recovery_selftest.py (needs httpx)."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import math
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pandas as pd
from fastapi.testclient import TestClient

import gex_engine as g
from opening_lab import history as h, hosted, occ
import server


NOW = datetime(2026, 12, 23, 11, 0, tzinfo=h.ET)
EXPIRY = "2027-01-15"
REPORT = ("Series Search Results for SOXL\nProductSymbol year Month Day Integer Dec C/P Call Put\n"
          "SOXL  \t\t2027\t01\t15\t101\t000\tC P \t2000\t10\t25000000\n"
          "SOXL  \t\t2027\t01\t15\t99\t000\tC P \t10\t2500\t25000000\n")


def history(end=NOW.date(), count=30):
    dates = [end]
    while len(dates) < count:
        dates.insert(0, h.adjacent(dates[0]))
    return dict(meta=dict(symbol="SOXL", currency="USD", instrumentType="ETF",
                          exchangeTimezoneName=h.ET.key, dataGranularity="1d",
                          regularMarketTime=int(h.close_time(end).timestamp())),
                timestamp=[int(h.bell(d).timestamp()) for d in dates],
                indicators=dict(quote=[dict(open=[100]*count,
                    close=[100+math.sin(i)*3 for i in range(count)])]))


class Recovery(unittest.TestCase):
    def mock(self, obj, name, **kw):
        obj_patch = patch.object(obj, name, **kw)
        self.addCleanup(obj_patch.stop)
        return obj_patch.start()

    def setUp(self):
        server._CACHE.clear()
        self.addCleanup(server._CACHE.clear)
        self.client = TestClient(server.app)
        self.addCleanup(self.client.close)
        self.clock = self.mock(h, "now_et", return_value=NOW)
        self.ticker = self.mock(g.yf, "Ticker", return_value=SimpleNamespace(options=()))
        self.report = self.mock(occ, "series", return_value=(REPORT, NOW.isoformat()))
        self.chart = self.mock(h, "_chart", return_value=history())
        self.mock(g, "_load_recent", return_value=[])
        self.quote = self.mock(server, "resolve_current_price",
                               return_value=dict(available=True, price=100, source="test"))
        self.pressure = self.mock(server, "analyze_volume_positioning",
            side_effect=lambda *a, **k: dict(available=True, overlay=bool((k["gex"] or {}).get("available"))))
        self.mock(server, "build_auto_exit_suite", return_value={"available": True})
        self.mock(server, "analyze_live_candle_pattern",
                  side_effect=lambda *a, **k: dict(context=k["logic_context_by_tf"]))
        self.mock(server, "build_pattern_plan", return_value={})
        self.mock(server, "analyze_bounce_market_stack", return_value=dict(available=True, spot=100))

    def post(self, route="gex/analyze", **params):
        body = dict(ticker="SOXL")
        if route.startswith("bounce"):
            body.update(low=90, high=110)
        if route.startswith("exit"):
            body.update(shares=3)
        if route.endswith("pattern-live"):
            body.update(timeframes=["1h"], logic_mode="Custom", custom_macd=False)
        response = self.client.post("/api/"+route, json={**body, **params})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def primary(self, put_iv=.42):
        frame = lambda k, iv: pd.DataFrame([dict(strike=k, openInterest=1200, impliedVolatility=iv)])
        pair = SimpleNamespace(calls=frame(103, .45), puts=frame(97, put_iv))
        self.ticker.return_value = SimpleNamespace(options=[EXPIRY], option_chain=lambda exp: pair)

    def test_rate_limit_all_routes(self):
        self.ticker.side_effect = RuntimeError("HTTP 429 private diagnostic")
        for route in ("gex/analyze", "pressure/analyze", "exit/auto",
                      "candle-volume/pattern-live", "bounce/market-stack"):
            result = self.post(route)
            gx = result["gex"]
            self.assertTrue(gx["available"] and gx["volatility_estimated"], route)
            self.assertEqual((gx["call_wall"], gx["put_wall"]), (101, 99))
            self.assertTrue(gx["chain_source"].startswith("OCC"))
            self.assertEqual(gx["chain_as_of"], NOW.isoformat())
            self.assertIsNone(gx["oi_date"])
            self.assertEqual(gx["volatility_through"], "2026-12-22")
            self.assertEqual(gx["returns"], 20)
            self.assertEqual(gx["opening_chain"], [])
            self.assertNotIn("private diagnostic", str(result))
            if route.startswith("pressure"):
                self.assertTrue(result["analysis"]["overlay"])
            if route.startswith("exit"):
                self.assertTrue(result["pressure"]["overlay"])
            if route.endswith("pattern-live"):
                self.assertEqual(result["analysis"]["context"]["1h"]["gex_regime"], gx["regime"])
        self.assertEqual(self.report.call_count, 2)  # Bounce has its own spot source.

    def test_primary_wins(self):
        self.primary()
        gx = self.post()["gex"]
        self.assertEqual((gx["call_wall"], gx["put_wall"]), (103, 97))
        self.assertFalse(gx["volatility_estimated"])
        self.assertIn("Yahoo", gx["chain_source"])
        self.report.assert_not_called()
        self.chart.assert_not_called()

    def test_missing_iv_or_chain_errors(self):
        for iv in (float("nan"), 0, 1e-5, 9):
            server._CACHE.clear()
            self.primary(iv)
            self.assertTrue(self.post()["gex"]["volatility_estimated"])
        server._CACHE.clear()
        self.ticker.return_value.option_chain = lambda exp: 1/0
        self.assertTrue(self.post()["gex"]["volatility_estimated"])

    def test_explicit_throttling_stops_expiry_loop(self):
        class YFRateLimitError(Exception):
            pass
        self.primary()
        self.ticker.return_value.options = [EXPIRY, "2027-01-22", "2027-01-29"]
        lookup = self.mock(self.ticker.return_value, "option_chain", side_effect=YFRateLimitError())
        result = self.post()["gex"]
        self.assertEqual(result["chain_issue"], "chain_request_failed")
        self.assertTrue(result["volatility_estimated"])
        lookup.assert_called_once_with(EXPIRY)

    def test_retry_recovers_pressure(self):
        self.report.side_effect = OSError("private body")
        bad = self.post("pressure/analyze")
        self.assertFalse(bad["analysis"]["overlay"])
        self.assertNotIn("private body", str(bad))
        self.assertIsNone(bad["gex"]["call_wall"])
        self.primary()
        self.assertTrue(self.post("pressure/analyze")["analysis"]["overlay"])
        self.assertEqual(self.pressure.call_count, 2)

    def test_bad_oi(self):
        for text in ("", REPORT.replace("SOXL", "SOXL1"), REPORT.replace("C P ", "C "),
                     REPORT.replace("2027", "2025"), REPORT.replace("2027\t01\t15", "2026\t12\t25")):
            self.report.return_value = (text, NOW.isoformat())
            self.assertFalse(self.post()["gex"]["available"])

    def test_insufficient_or_stale_history(self):
        for daily in (history(count=9), history(h.adjacent(h.adjacent(h.adjacent(NOW.date())))),
                      {**history(), "meta": {**history()["meta"], "symbol": "SPY"}}):
            self.chart.return_value = daily
            self.assertFalse(self.post()["gex"]["available"])
        self.chart.return_value = history(h.adjacent(h.adjacent(NOW.date())))
        self.assertTrue(self.post()["gex"]["history_lagged"])

    def test_spot_cache_and_recovery(self):
        self.assertTrue(self.post()["gex"]["volatility_estimated"])
        self.primary()
        self.assertTrue(self.post()["gex"]["volatility_estimated"])
        self.quote.return_value.update(price=100.25)
        self.assertFalse(self.post()["gex"]["volatility_estimated"])
        self.quote.return_value.update(price=100)
        for row in server._CACHE.values():
            row["time"] -= 121
        self.assertFalse(self.post()["gex"]["volatility_estimated"])

    def test_early_close_invalidates_snapshot(self):
        self.clock.return_value = NOW.replace(day=24, hour=12)
        self.primary()
        self.ticker.return_value.options = ["2026-12-24"]
        self.assertFalse(self.post()["gex"]["volatility_estimated"])
        self.clock.return_value = NOW.replace(day=24, hour=13)
        self.report.return_value = ("", NOW.isoformat())
        self.assertFalse(self.post()["gex"]["available"])

    def test_disabled_and_unrelated_tools(self):
        for route in ("pressure/analyze", "exit/auto", "bounce/market-stack"):
            self.assertIsNone(self.post(route, use_gex=False)["gex"])
        self.assertIsNone(self.post("candle-volume/pattern-live", custom_gex=False)["gex"])
        self.mock(server, "analyze_live_volume_rr", return_value={"score": 50})
        self.assertEqual(self.post("candle-volume/live-rr")["analysis"]["score"], 50)
        self.assertFalse(g.analyze_naive_gex("SOXL", {"enable_naive_gex": False}, 100)["available"])
        self.ticker.assert_not_called()
        self.report.assert_not_called()

    def test_opening_and_symbol_isolation(self):
        for ticker, opening in (("SOXL", True), ("GC=F", False), ("BTC-USD", False)):
            cfg = dict(daily_wall_fallback=True, opening_map=opening)
            self.assertFalse(g.analyze_naive_gex(ticker, cfg, 100)["available"])
        self.report.assert_not_called()
        key = ("chain", "SOXL", "test")
        self.addCleanup(hosted.cache.pop, key, None)
        for available in (False, True):
            value = hosted.cached(key, 60, lambda: dict(available=available)).result(timeout=2)
            self.assertEqual(value["available"], available)

    def test_filters_survive_fallback(self):
        for setting in (dict(gex_max_dte=1), dict(gex_min_open_interest=5000),
                        dict(gex_strike_range_pct=.1)):
            cfg = dict(daily_wall_fallback=True, **setting)
            self.assertFalse(g.analyze_naive_gex("SOXL", cfg, 100)["available"])

    def test_coalesced_refresh(self):
        entered, release = Event(), Event()
        def fetch(*args, **kwargs):
            entered.set()
            release.wait(2)
            return dict(ticker="SOXL", available=True)
        provider = self.mock(server, "analyze_naive_gex", side_effect=fetch)
        with ThreadPoolExecutor(max_workers=2) as pool:
            def request():
                return server.options_snapshot("SOXL", 100, "test", daily=True)
            first = pool.submit(request)
            self.assertTrue(entered.wait(2))
            second = pool.submit(request)
            release.set()
            self.assertEqual(first.result(), second.result())
            provider.assert_called_once()


if __name__ == "__main__":
    unittest.main()
