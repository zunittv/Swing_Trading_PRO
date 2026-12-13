from __future__ import annotations

import lzma
import struct
import sys
import types
import tempfile
import shutil
from pathlib import Path
import pandas as pd

# Fake Yahoo module: any XAUUSD leak into Yahoo fails the test through _calls.
fake_yf = types.ModuleType("yfinance")
_calls = []
def _fake_download(symbol, *args, **kwargs):
    _calls.append(str(symbol))
    idx = pd.date_range("2026-09-01", periods=2, freq="D", tz="UTC")
    return pd.DataFrame({"Open":[1,2],"High":[2,3],"Low":[.5,1.5],"Close":[1.5,2.5],"Volume":[100,120]}, index=idx)
class _FakeTicker:
    def __init__(self, s): self.symbol = s
fake_yf.download = _fake_download
fake_yf.Ticker = _FakeTicker
sys.modules["yfinance"] = fake_yf

import market_data as md

_TEST_CACHE=Path(tempfile.mkdtemp(prefix="ssp_v55_duka_test_"))
md.DUKA_CACHE=_TEST_CACHE

BAR = struct.Struct(">IIIIIf")
TICK = struct.Struct(">IIIff")

def make_bar_blob(n=24, start_price=3650000, step=100):
    raw = bytearray()
    for i in range(n):
        sec = i * 60
        o = start_price + i * step
        c = o + 40
        lo = o - 30
        hi = c + 50
        vol = 100.0 + i * 3.5
        raw.extend(BAR.pack(sec, o, c, lo, hi, vol))
    return lzma.compress(bytes(raw))

def make_h1_blob(n=48, start_price=3640000):
    raw = bytearray()
    for i in range(n):
        sec = i * 3600
        o = start_price + i * 200
        c = o + 70
        lo = o - 100
        hi = c + 120
        raw.extend(BAR.pack(sec, o, c, lo, hi, 900.0 + i * 10.0))
    return lzma.compress(bytes(raw))

def make_d1_blob(n=10, start_price=3500000):
    raw = bytearray()
    for i in range(n):
        sec = i * 86400
        o = start_price + i * 5000
        c = o + 800
        lo = o - 1500
        hi = c + 1800
        raw.extend(BAR.pack(sec, o, c, lo, hi, 20000.0 + i * 500.0))
    return lzma.compress(bytes(raw))

def make_tick_blob():
    raw = bytearray()
    raw.extend(TICK.pack(1000, 3655300, 3655200, 3.5, 4.0))
    raw.extend(TICK.pack(5000, 3655400, 3655300, 4.5, 5.0))
    return lzma.compress(bytes(raw))

class Resp:
    def __init__(self, payload=None, status=200, content=b""):
        self._payload = payload or {}
        self.status_code = status
        self.content = content
        self.text = str(self._payload)
    def json(self): return self._payload

_http = []
def fake_get(url, params=None, headers=None, timeout=None):
    _http.append(url)
    if "datafeed.dukascopy.com/datafeed/XAUUSD" in url:
        if url.endswith("h_ticks.bi5"):
            return Resp(status=200, content=make_tick_blob())
        if url.endswith("BID_candles_min_1.bi5"):
            return Resp(status=200, content=make_bar_blob())
        if url.endswith("BID_candles_hour_1.bi5"):
            return Resp(status=200, content=make_h1_blob())
        if url.endswith("BID_candles_day_1.bi5"):
            return Resp(status=200, content=make_d1_blob())
    if url.endswith("/time_series"):
        # Fallback exists, but should not be needed while Dukascopy returns data.
        vals=[]
        base=pd.Timestamp("2026-09-13 12:00:00",tz="UTC")
        for i in range(12):
            p=3600+i
            vals.append({"datetime":(base+pd.Timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S"),"open":str(p),"high":str(p+2),"low":str(p-2),"close":str(p+1),"volume":str(1000+i)})
        return Resp({"status":"ok","values":vals})
    if url.endswith("/price"):
        return Resp({"price":"3655.25"})
    return Resp({}, 404)

md.requests.get = fake_get
md._FRAME_CACHE.clear(); md._PRICE_CACHE.clear(); md._MISS_CACHE.clear()

assert md.is_spot_gold("xauusd")
assert md.is_spot_gold("XAU/USD")
assert md.normalize_symbol("XAU-USD") == "XAUUSD"
assert md.provider_symbol("XAUUSD","dukascopy") == "XAUUSD"
assert md.provider_symbol("XAUUSD","twelve") == "XAU/USD"

# Current UTC day must be synthesized from ticks because Dukascopy does not
# publish the completed daily M1 aggregate until the period is finished.
start = pd.Timestamp.now(tz="UTC").normalize()
end = start + pd.Timedelta(hours=1)
x = md.download("XAUUSD", start=start, end=end, interval="1m")
assert not x.empty and {"Open","High","Low","Close","Volume"}.issubset(x.columns)
assert abs(float(x.iloc[0]["Open"]) - 3655.25) < 1e-9
assert float(x["Volume"].sum()) > 0
assert x.attrs.get("yahoo_used") is False
assert x.attrs.get("paid_provider_required") is False
assert "Dukascopy" in x.attrs.get("data_source","")
assert not _calls, _calls

x2 = md.download("XAU/USD", start=start, end=end, interval="2m")
assert not x2.empty and len(x2) <= len(x)
assert float(x2["Volume"].sum()) > 0
assert not _calls, _calls

# Current month H1 must synthesize from M1/ticks, not request an unpublished
# current-month aggregate.
month_start = pd.Timestamp.now(tz="UTC").normalize().replace(day=1)
h1 = md.download("XAUUSD", start=month_start, end=month_start+pd.Timedelta(days=2), interval="1h")
assert not h1.empty and "Dukascopy" in h1.attrs.get("data_source","")
assert any("BID_candles_min_1.bi5" in u or "h_ticks.bi5" in u for u in _http)

h4 = md.download("XAUUSD", start=month_start, end=month_start+pd.Timedelta(days=2), interval="4h")
assert not h4.empty and len(h4) <= len(h1)

year_start = pd.Timestamp(year=pd.Timestamp.now(tz="UTC").year, month=1, day=1, tz="UTC")
d1 = md.download("XAUUSD", start=year_start, end=year_start+pd.Timedelta(days=10), interval="1d")
assert not d1.empty
assert any("BID_candles_hour_1.bi5" in u for u in _http)

# Completed periods still use the efficient native aggregates.
prev_year = year_start - pd.DateOffset(years=1)
old_d1 = md.download("XAUUSD", start=prev_year, end=prev_year+pd.Timedelta(days=10), interval="1d")
assert not old_d1.empty and any(f"/{prev_year.year}/BID_candles_day_1.bi5" in u for u in _http)

q = md.spot_gold_latest({}, cache_seconds=1)
assert abs(float(q["price"]) - 3655.35) < 1e-9  # midpoint of 3655.3 bid / 3655.4 ask
assert q["yahoo_used"] is False
assert q["paid_provider_required"] is False
assert "Dukascopy" in q["source"]

hist = md.Ticker("xauusd").history(start=start, end=end, interval="5m")
assert not hist.empty and "Volume" in hist.columns
assert not _calls, _calls

normal = md.download("AAPL", period="5d", interval="1d")
assert not normal.empty and _calls == ["AAPL"]

status = md.spot_gold_provider_status({})
assert status["yahoo_used"] is False
assert status["paid_provider_required"] is False
assert "Dukascopy" in status["historical_provider"]
assert "No API key" in status["historical_auth"]

assert any("datafeed.dukascopy.com" in u for u in _http)
assert not any("query1.finance.yahoo.com" in u or "query2.finance.yahoo.com" in u for u in _http)
shutil.rmtree(_TEST_CACHE, ignore_errors=True)
print("V56 XAUUSD FREE Dukascopy market-data router self-test: PASSED")
