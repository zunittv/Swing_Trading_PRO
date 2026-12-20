"""Offline checks for the hosted opening lab. Uses synthetic US stock candles."""
from datetime import date, datetime, timedelta
from unittest.mock import patch
import json
from opening_lab import history as h, hosted, model as m, occ


def run():
    now = datetime(2026, 12, 20, 17, 0, tzinfo=h.ET)
    target = date(2026, 12, 21)
    assert h.next_open(now) == target
    assert h.adjacent(date(2026, 12, 28)) == date(2026, 12, 24)
    assert h.close_time(date(2026, 12, 24)).hour == 13
    days, day = {}, target
    for k in range(36):
        day = h.adjacent(day)
        slots = days[day] = {-1:dict(open=100,close=100,conflict=False)}
        for i in range((h.close_time(day).hour*60-570)//5):
            c = 100 + (i%7)*.03
            slots[i] = (100,101,99,c,500+i)
    chain = dict(available=True, ticker="TEST", timestamp=now.isoformat(),
                 opening_chain=[["2026-12-18","CALL",102,200,.5],
                                ["2026-12-24","CALL",101,300,.35],
                                ["2026-12-24","PUT",99,400,.40]])
    with patch.object(h,"now_et",return_value=now), patch.object(hosted,"candles",return_value=(days,set())), \
            patch.object(hosted,"analyze_naive_gex",return_value=chain):
        result = json.loads(hosted.build_maps("TEST",2,0,10,10,21,35).body)
        assert [p["name"] for p in result["plans"]] == [m.VERIFIED,m.INFERRED]
        plan = result["plans"][0]
        assert plan["count"] == 2 and all(p["eligible"] for p in result["plans"])
        assert not hosted.can_save(plan,h.bell(target),target)
        assert m.index_of(plan,500) is None
        assert plan["grid"][m.index_of(plan,101.01)][6] < 0
        assert plan["grid"][m.index_of(plan,100)][6] == 0
        assert len(plan["windows"]) == 6
        assert plan["tests"][1][1] > 0
        bars=h.first_half(days[date(2026,12,18)])
        assert len(bars)==6 and len(bars[0])==4
        assert h.outcomes(bars[:3],2,100,101,99)==[None,None,True,True,None,None]
        assert h.outcomes(bars,2,100,101,99)==[True,True,True,True,False,False]
        assert hosted._extract({"providerPublishTime":1234567890,"title":"Story"})["published"]
    header = "Series Search Results for TEST\nProductSymbol year Month Day Integer Dec C/P Call Put\n"
    line = "TEST  \t\t2026\t12\t24\t99\t500\tC P \t12\t100\t25000000\n"
    text = header + line + line + line.replace("TEST","2TEST") + line.replace("24","18")
    rows = occ.contracts(text,"TEST",target,100,.3)
    assert len(rows)==2 and rows[0][2:]==[99.5,12,.3] and rows[1][3]==100
    print("Opening models, timing, eligibility, walk-forward history and outcome checks passed.")


if __name__ == "__main__":
    run()
