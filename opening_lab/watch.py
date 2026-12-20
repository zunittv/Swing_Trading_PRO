"""Single-owner opening journal. Atomic claims make retries and deploys safe."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import json
import re
import secrets
import sqlite3
import threading
import zlib

from . import history as h, hosted, model

# Retain a compact record of every outcome. Price grids take considerably more space.
GRID_DAYS = 2
RETRY_DAYS = 1
START_MINUTES = 60
LEASE_SECONDS = 180
DEFAULTS = dict(rr=1.5, side=0, unwind=10, span=10, dte=21, iv=35)
EMPTY = dict(enabled=False, watch=[], inputs=DEFAULTS, revision=0, since={})


def supported(symbol):
    return bool(re.fullmatch(r"[A-Z]{1,7}(-[A-Z])?",symbol) and symbol!="XAUUSD")


def opening(day):
    return h.bell(day)-timedelta(minutes=START_MINUTES)


def pack(value):
    return json.dumps(value,allow_nan=False,separators=(",",":"))


def state_time(ts):
    return datetime.fromtimestamp(ts, h.ET).isoformat(timespec="seconds") if ts else None


class Conflict(Exception):
    pass


class Store:
    """Use a dedicated Render disk or an explicitly supplied Postgres database."""
    def __init__(self, target):
        self.target = target
        self.pg = target.startswith(("postgresql://","postgres://"))
        self.ready = False
        self.lock = threading.Lock()

    @contextmanager
    def transaction(self, write=False):
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row
            db = psycopg.connect(self.target,connect_timeout=6,row_factory=dict_row)
        else:
            db = sqlite3.connect(self.target,timeout=10)
            db.row_factory = sqlite3.Row
        try:
            if not self.pg and write:
                db.execute("BEGIN IMMEDIATE")
            def run(query, *args):
                return db.execute(query.replace("?", "%s") if self.pg else query,args)
            yield run
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def setup(self):
        with self.lock:
            if self.ready:
                return
            with self.transaction(True) as q:
                q("CREATE TABLE IF NOT EXISTS swing_open_settings (id INTEGER PRIMARY KEY, config TEXT NOT NULL)")
                q("INSERT INTO swing_open_settings VALUES (1,?) ON CONFLICT(id) DO NOTHING",pack(EMPTY))
                q("""CREATE TABLE IF NOT EXISTS swing_open_jobs (
                    day TEXT NOT NULL, symbol TEXT NOT NULL, due BIGINT NOT NULL, lease TEXT,
                    locked BIGINT DEFAULT 0, frozen BIGINT, checked BIGINT, attempts INTEGER DEFAULT 0,
                    status TEXT NOT NULL, note TEXT DEFAULT '', rows_json TEXT DEFAULT '[]',
                    payload BYTEA, PRIMARY KEY(day,symbol))""")
                q("CREATE INDEX IF NOT EXISTS swing_open_due ON swing_open_jobs(due,locked)")
            self.ready=True

    def config(self,q,write=False):
        lock = " FOR UPDATE" if self.pg and write else ""
        return json.loads(q("SELECT config FROM swing_open_settings WHERE id=1"+lock).fetchone()["config"])

    def save(self, watch, inputs, enabled, revision, now):
        with self.transaction(True) as q:
            old = self.config(q,True)
            if old["revision"]!=revision:
                raise Conflict
            since={s:old["since"].get(s,int(now.timestamp())) for s in watch} if enabled else {}
            cfg=dict(enabled=enabled,watch=watch,inputs=inputs,revision=revision+1,since=since)
            q("UPDATE swing_open_settings SET config=? WHERE id=1",pack(cfg))
            # Changes can cancel pending calculations, never overwrite a frozen result.
            q("DELETE FROM swing_open_jobs WHERE frozen IS NULL AND due>0")
            return cfg

    def claim(self,now):
        ts, day = int(now.timestamp()),now.date()
        with self.transaction(True) as q:
            cfg=self.config(q,True)
            if not cfg["enabled"]:
                return None
            q("DELETE FROM swing_open_jobs WHERE day<?",(day-timedelta(days=45)).isoformat())
            if h.trading(day) and now>=opening(day):
                before=now<h.bell(day)
                for s in cfg["watch"]:
                    if not supported(s) or cfg["since"][s]>=h.bell(day).timestamp():
                        continue
                    q("""INSERT INTO swing_open_jobs(day,symbol,due,status,note) VALUES (?,?,?,?,?)
                         ON CONFLICT(day,symbol) DO NOTHING""",day.isoformat(),s,
                      int(opening(day).timestamp()) if before else 0,"queued" if before else "missed",
                      "" if before else "No eligible map before the bell.")
            cutoff=h.next_open(now)
            q("""UPDATE swing_open_jobs SET due=0,status='missed',lease=NULL,
                 note='No eligible map before the bell.' WHERE frozen IS NULL AND due>0 AND day<?""",
              cutoff.isoformat())
            q("""UPDATE swing_open_jobs SET due=0,status='incomplete',lease=NULL,
                 note='Insufficient confirmed opening data.' WHERE due>0 AND day<?""",
              (day-timedelta(days=RETRY_DAYS)).isoformat())
            q("UPDATE swing_open_jobs SET payload=NULL WHERE payload IS NOT NULL AND day<?",
              (day-timedelta(days=GRID_DAYS)).isoformat())
            row=q("""SELECT day,symbol,frozen,attempts,rows_json FROM swing_open_jobs
                     WHERE due>0 AND due<=? AND locked<=?
                     ORDER BY day DESC,due,symbol LIMIT 1""",ts,ts).fetchone()
            if not row:
                return None
            job=dict(row)
            job.update(lease=secrets.token_hex(16),inputs=cfg["inputs"])
            q("UPDATE swing_open_jobs SET lease=?,locked=? WHERE day=? AND symbol=?",
              job["lease"],ts+LEASE_SECONDS,job["day"],job["symbol"])
            return job

    def finish(self,job,now,*,due,status,note="",rows=None,payload=None):
        with self.transaction(True) as q:
            cfg=self.config(q,True)
            if not cfg["enabled"]:
                return
            ts=int(now.timestamp())
            key=(job["day"],job["symbol"],job["lease"])
            if not job["frozen"] and now>=h.bell(date.fromisoformat(job["day"])):
                due,status,note,rows,payload=0,"missed","Calculation did not finish before the bell.",None,None
            q("""UPDATE swing_open_jobs SET lease=NULL, locked=0, due=?, status=?, note=?,
                    attempts=?, checked=?, rows_json=COALESCE(?,rows_json),
                    payload=COALESCE(?,payload), frozen=COALESCE(frozen,?)
                 WHERE day=? AND symbol=? AND lease=?""",
              int(due),status,note,job["attempts"]+1 if status=="retry" else 0,
              ts if job["frozen"] else None,pack(rows) if rows is not None else None,
              payload,ts if payload is not None else None,*key)

    def report(self,day=None):
        with self.transaction() as q:
            cfg=self.config(q)
            dates=[x["day"] for x in q("SELECT DISTINCT day FROM swing_open_jobs ORDER BY day DESC")]
            day=day or (dates[0] if dates else None)
            result=[]
            for record in q("""SELECT symbol,status,note,checked,frozen,rows_json,
                             CASE WHEN payload IS NULL THEN 0 ELSE 1 END AS available
                             FROM swing_open_jobs WHERE day=? ORDER BY symbol""",day):
                r=dict(record)
                r.update(checked=state_time(r["checked"]),frozen=state_time(r["frozen"]),
                         rows=json.loads(r.pop("rows_json")))
                result.append(r)
            return dict(config=cfg,dates=dates,day=day,results=result,
                        skipped=[s for s in cfg["watch"] if not supported(s)])

    def plans(self,day,symbol):
        with self.transaction() as q:
            row=q("SELECT payload FROM swing_open_jobs WHERE day=? AND symbol=?",day,symbol).fetchone()
            if row and row["payload"]:
                return json.loads(zlib.decompress(row["payload"]))


def grade(plan,session):
    if session.get("split"):
        return dict(done=True,reason="Stock split. Excluded from results.")
    if session.get("conflict"):
        return dict(done=False,reason="Daily and intraday open disagree.")
    op,bars=session.get("open"),session.get("bars",[])[:6]
    if not op or not bars:
        return dict(done=False,op=op,reason="Waiting for the daily open and first completed five-minute bar.")
    pos=model.index_of(plan,op)
    if pos is None:
        return dict(done=True,op=op,reason="Outside the frozen price grid. Excluded.")
    cents,scores,pin,high,low=plan["grid"][pos][:5]
    hit=h.outcomes(bars,plan["reference"]["scale"],pin,high,low)
    return dict(done=len(bars)==6,bars=len(bars),op=op,scored=cents/100,
                scores=scores,pin=pin,high=high,low=low,hit=hit)


def retry_at(now,day):
    bell=h.bell(day)
    if now>bell+timedelta(hours=8):
        return int(now.timestamp())+14400
    if now>bell+timedelta(hours=1):
        return int(now.timestamp())+1200
    # Capture the first print, then the first complete bar, the 15m close and 30m close.
    times=[int((bell+timedelta(minutes=t,seconds=8)).timestamp()) for t in (5,15,30)]
    ts=int(now.timestamp())
    return min([t for t in times if t>ts]+[ts+120])


class Monitor:
    def __init__(self,store,clock=None):
        self.store,self.clock=store,clock or h.now_et
        self.stop=threading.Event()
        self.wake=threading.Event()
        self.last_tick=None
        self.error=False

    def execute(self,job):
        stock=job["symbol"]
        day=date.fromisoformat(job["day"])
        bell=h.bell(day)
        if not job["frozen"]:
            result=json.loads(hosted.maps(symbol=stock,**job["inputs"]).body)
            plans=[p for p in result["plans"] if p["eligible"] and p["day"]==job["day"] and p["symbol"]==stock]
            if not plans or result["preview"]:
                raise ValueError("Preview")
            raw=zlib.compress(pack(plans).encode(),3)
            now=self.clock()
            if not all(hosted.can_save(p,now,day) for p in plans):
                raise ValueError("Snapshot window")
            rows=[]
            for plan in plans:
                r={k:plan[k] for k in ("id","day","name","symbol","details","rr","unwind","span","version")}
                r["created"]=state_time(now.timestamp())
                rows.append(r)
            self.store.finish(job,now,due=bell.timestamp(),status="frozen",rows=rows,payload=raw,
                              note="Only one model was available." if len(plans)==1 else "")
            return
        session=hosted.sessions(stock)["sessions"].get(job["day"],{})
        now=self.clock()
        if now<bell:
            return
        plans=self.store.plans(job["day"],stock)
        if not plans:
            self.store.finish(job,now,due=0,status="incomplete",note="Map expired before all bars were available.")
            return
        rows=json.loads(job["rows_json"])
        for r,p in zip(rows,plans,strict=True):
            actual=grade(p,session)
            prior=r.get("actual") or {}
            if actual["done"] or actual.get("bars",0)>=prior.get("bars",0):
                r["actual"]=actual
        done=all(r["actual"]["done"] for r in rows)
        status=("graded" if any("hit" in r["actual"] for r in rows) else "excluded") if done else "checking"
        self.store.finish(job,now,due=0 if done else retry_at(now,day),status=status,rows=rows)

    def step(self):
        self.store.setup()
        now=self.clock()
        job=self.store.claim(now)
        self.last_tick=now
        self.error=False
        if not job:
            return False
        try:
            self.execute(job)
        except Exception:
            now=self.clock()
            delay=min(300,45*2**min(3,job["attempts"]))
            due=retry_at(now,date.fromisoformat(job["day"])) if job["frozen"] else now.timestamp()+delay
            self.store.finish(job,now,due=due,status="retry",
                              note="Waiting for usable market data. Automatic retry scheduled.")
        return True

    def run(self):
        while not self.stop.is_set():
            try:
                delay=1 if self.step() else 20
            except Exception:
                self.error=True
                delay=45
            self.wake.wait(delay)
            self.wake.clear()
            self.stop.wait(.35)
