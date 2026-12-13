"""Offline checks for the hosted research API and public book freshness."""
from unittest.mock import patch
import json
import pandas as pd
from fastapi import HTTPException
import hosted_desk as d
from example_bars import _demo


def run():
    frame = _demo()
    frame.index = frame.index.floor("min") - pd.Timedelta(minutes=1)
    buckets = d.engine.candles(frame.iloc[:-1], '15m')
    assert len(buckets) == len(frame)//15 - 1
    assert buckets.iloc[0].close == frame.iloc[14].close
    with patch.object(d, "history", return_value=frame):
        snap = d.desk(d.Research(ticker="TEST", entries=[15,30,50,70]))
        json.dumps(snap, allow_nan=False)
        assert snap["ticker"] == "TEST" and not snap["demo"]
        assert all(snap["frames"][tf] for tf in ("1m","5m","15m","30m","1h"))
        assert len(snap["coverage"]) == 8
        plays = snap["plays"]
        assert len(plays) >= 10 and len(set(p["id"] for p in plays)) == len(plays)
        assert not any("units" in p or "risk_usd" in p for p in plays)
        for p in plays:
            stop, entry, target = p["stop"], p["entry"], p["target"]
            assert (stop < entry < target) if p["direction"] == "LONG" else (target < entry < stop)
        try:
            d.desk(d.Research(ticker="TEST", entries=[0]))
        except HTTPException as exc:
            assert exc.status_code == 422
        else:
            raise AssertionError('Invalid entry accepted')
    coin = 'xyz:NVDA'
    sample = {"coin":coin,"time":1000000,"levels":[[{"px":"125","sz":"3"}],[{"px":"127","sz":"5"}]]}
    payload = d.hl.parse_book(coin,sample)
    assert payload["mid"] == 126
    with patch.object(d.hl, "_read", return_value=payload), patch.object(d.time,"time",return_value=1002) as clock:
        assert d.perps(coin)["books"][coin]["mid"] == 126
        clock.return_value=1021
        assert d.perps(coin)["books"][coin] == {"error":"Stale feed"}
    ts = 60000 * 10000
    candle = dict(t=ts,T=ts+59999,s="xyz:GOLD",i="1m",o="100",h="103",l="99",c="102",v="30")
    with patch.object(d.time,"time",return_value=(ts+100000)/1000):
        with patch.object(d.hl,"_info",return_value=[candle,dict(candle,t=ts+60000,T=ts+119999)]):
            sample = d.history('HL:XYZ:GOLD')
            assert len(sample) == 1 and sample.iloc[0].close == 102
            assert "xyz:GOLD perpetual" in sample.attrs["data_source"]
        with patch.object(d.hl,"_info",return_value=[dict(candle,s="xyz:OTHER")]):
            try:
                d.contract_bars("xyz:GOLD")
            except ValueError:
                pass
            else:
                raise AssertionError("Mismatched contract accepted")
    d.CACHE.clear()
    print("Desk geometry, bucket boundaries, intervals and quote freshness passed.")


if __name__ == '__main__':
    run()
