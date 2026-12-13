from __future__ import annotations
import sys, types
sys.modules.setdefault("yfinance", types.ModuleType("yfinance"))

import numpy as np
import pandas as pd

from live_macd_overlay import (
    _canonical_ticker,
    _macd_components,
    _resample,
    _safe_symbol,
    _source_label,
    _ticks_to_bars,
    ALL_TIMEFRAMES,
)


def main():
    idx=pd.date_range("2026-09-12 09:30:00",periods=900,freq="1s",tz="America/New_York")
    price=100+np.sin(np.arange(len(idx))/30.0)*0.8+np.arange(len(idx))*0.002
    ticks=pd.DataFrame({"price":price},index=idx)

    b5=_ticks_to_bars(ticks,5)
    b10=_ticks_to_bars(ticks,10)
    b30=_ticks_to_bars(ticks,30)
    assert len(b5)>100 and len(b10)>50 and len(b30)>=30
    assert {"Open","High","Low","Close"}.issubset(b5.columns)

    # Build 1m OHLC and synthesized 2m/3m/10m to verify compatible MACD calculations.
    one=_ticks_to_bars(ticks,60)
    # Need more history for standard 12/26/9 MACD.
    long_idx=pd.date_range("2026-09-11 09:30",periods=600,freq="1min",tz="America/New_York")
    p=100+np.sin(np.arange(600)/18.0)*2+np.arange(600)*0.01
    one=pd.DataFrame({"Open":p-0.03,"High":p+0.08,"Low":p-0.09,"Close":p,"Volume":1000},index=long_idx)
    two=_resample(one,"2min","4h")
    three=_resample(one,"3min","4h")
    ten=_resample(one,"10min","4h")

    for frame in [one,two,three,ten]:
        comp=_macd_components(frame,"ATR normalized",12,26,9)
        assert not comp.empty
        assert {"MACD","Signal","Histogram"}.issubset(comp.columns)
        assert np.isfinite(comp.iloc[-1]["MACD"])

    assert ALL_TIMEFRAMES == ["5s","10s","30s","1m","2m","3m","5m","10m","15m","30m","1h","4h","1D"]
    for alias in ("XAUUSD", "xau/usd", "XAU-USD"):
        assert _canonical_ticker(alias) == "XAUUSD"
        assert _safe_symbol(alias) == "XAUUSD"
    assert "Dukascopy" in _source_label("XAU/USD", "5s")
    assert "Dukascopy" in _source_label("XAU-USD", "4h")
    assert _canonical_ticker("GOLD") == "GOLD"
    assert "Yahoo" in _source_label("GOLD", "1D")
    assert "Tiingo" in _source_label("AAPL", "5s")
    assert "Yahoo" in _source_label("AAPL", "1h")
    print("V56 Live MACD Overlay + XAUUSD source-label regression: PASSED")


if __name__=="__main__":
    main()
