"""Offline tests for the owner journal, restart safety and the opening clock."""
from datetime import date, datetime, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json

from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from opening_lab import cloud, watch as w, history as h, hosted
from server import app

SESSION=date(2026,12,21)
def clock(hour,minute,day=SESSION):
    return datetime(day.year,day.month,day.day,hour,minute,tzinfo=h.ET)


def example(symbol, **kw):
    ref={"day":"2026-12-18","scale":2,"close":100}
    grid=[[9900,[27]*6,98,100,97,0,0,0],[10000,[44,67,32,60,43,54],100,101,99,0,0,0],
          [10200,[70]*6,101,103,99,0,0,0]]
    return JSONResponse(dict(preview=False,plans=[dict(day=SESSION.isoformat(),symbol=symbol,name=name,
        id=str(i),details={"source":clock(8,30).isoformat()},snapshot=clock(8,30).isoformat(),
        eligible=True,reference=ref,version="test",rr=kw["rr"],span=10,unwind=10,grid=grid)
        for i,name in enumerate(("Verified chain","Inferred model"))]))


def test_jobs(db):
    db.setup()
    now=clock(8,29)
    monitor=w.Monitor(db,lambda:now)
    cfg=db.save(["ABC","XYZ","XAUUSD","HL:XYZ:SOXL"],w.DEFAULTS,True,0,now)
    assert not monitor.step()
    assert db.report()["skipped"]==["XAUUSD","HL:XYZ:SOXL"]
    try:
        db.save([],w.DEFAULTS,True,0,now)
        raise AssertionError("Accepted stale sync")
    except w.Conflict:
        pass
    now=clock(8,30)
    with patch.object(hosted,"maps",side_effect=example):
        assert monitor.step()
        with patch.object(hosted,"maps",side_effect=ValueError):
            assert monitor.step()
        assert not monitor.step()
        assert [x["status"] for x in db.report()["results"]]==["frozen","retry"]
        now=clock(8,32)
        assert monitor.step() and not monitor.step()
    saved=db.plans(str(SESSION),"ABC")
    assert len(saved)==2 and saved[0]["grid"][1][1][0]==44
    # A new process with an empty cache must continue with the original predictions.
    db=w.Store(db.target)
    monitor=w.Monitor(db,lambda:now)
    assert not monitor.step()
    session={"open":100,"bars":[]}
    bars=[[100,101.5,98.8,100]]*6
    def feed(s):
        return dict(sessions={str(SESSION):session})
    with patch.object(hosted,"sessions",side_effect=feed):
        for hour,minute,count in [(9,30,0),(9,46,3),(10,1,6)]:
            now=clock(hour,minute)
            session["bars"]=bars[:count]
            assert monitor.step() and monitor.step() and not monitor.step()
            report=db.report()
            actual=report["results"][0]["rows"][0]["actual"]
            assert actual["op"]==100
            if count==0:
                assert not actual["done"] and "hit" not in actual
            elif count==3:
                assert actual["hit"]==[None,None,True,True,None,None]
            else:
                assert actual["hit"]==[True,True,True,True,False,False] and actual["done"]
    assert saved==db.plans(str(SESSION),"ABC")
    assert w.grade(saved[0],dict(open=200,bars=bars))["reason"].startswith("Outside")
    assert "hit" not in w.grade(saved[0],dict(split=True))
    assert not w.grade(saved[0],dict(conflict=True))["done"]
    now=clock(9,31,date(2026,12,22))
    assert not monitor.step() and db.report()["results"][0]["status"]=="missed"
    now=clock(8,50,date(2026,12,23))
    a=db.claim(now)
    b=db.claim(now)
    assert a["symbol"]!=b["symbol"] and not db.claim(now)
    db.finish(a,clock(9,30,now.date()),status="frozen",payload=b"bad",due=1)
    assert db.report()["results"][0]["status"]=="missed"
    db.save(cfg["watch"],w.DEFAULTS,False,1,now)
    assert not monitor.step()
    db.save(["ABC"],w.DEFAULTS,True,2,now)
    now=clock(8,44,date(2026,12,25))
    assert not monitor.step() and "2026-12-25" not in db.report()["dates"]
    assert w.opening(date(2027,3,15)).utcoffset()!=w.opening(SESSION).utcoffset()


def test_api(db):
    import secrets
    key=secrets.token_hex(32)
    with patch.dict(os.environ,OPENING_OWNER_KEY=key),patch.object(cloud,"configured_store",return_value=db), \
         patch.object(w.Monitor,"run",lambda self:None),TestClient(app,base_url="https://testserver") as client:
        base="/api/opening/cloud"
        assert client.get(base+"/status").json()==dict(configured=True,paired=False,online=False)
        assert client.post(base+"/tick").status_code==202
        assert client.get(base+"/report").status_code==401
        assert client.post(base+"/pair",headers={"x-swing-owner":"wrong"}).status_code==401
        auth=client.post(base+"/pair",headers={"x-swing-owner":key})
        assert auth.status_code==200 and 'HttpOnly' in auth.headers['set-cookie']
        body=dict(watch=["SOXL","AMD"],revision=0,inputs=w.DEFAULTS,enabled=True)
        assert client.post(base+"/subscribe",json=body).status_code==403
        client.headers["x-swing-opens"]="1"
        assert client.post(base+"/subscribe",json=body).status_code==200
        assert client.post(base+"/subscribe",json=body).status_code==409
        info=client.get(base+"/report")
        assert info.json()["config"]["watch"]==body["watch"] and info.headers["cache-control"]=="no-store"
        assert client.post(base+"/logout").status_code==200
        assert client.get(base+"/report").status_code==401


if __name__=="__main__":
    with TemporaryDirectory() as tmp:
        test_jobs(w.Store(str(Path(tmp)/"jobs.db")))
        test_api(w.Store(str(Path(tmp)/"owner.db")))
    print("Watchlist opening schedules, persistence, results, pairing and authorization passed.")
