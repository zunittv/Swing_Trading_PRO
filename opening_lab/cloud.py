"""Owner-only phone pairing and background monitoring for the hosted service."""
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
import hmac
import os
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from itsdangerous import BadData, URLSafeTimedSerializer
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import history as h
from .watch import Store, Conflict, Monitor, opening
from .free import FreeStore

PREFIX="/api/opening/cloud"
router=APIRouter(prefix=PREFIX)
COOKIE="__Secure-swing-opens"
MAX_AGE=90*86400
monitor=None
pair_lock=threading.Lock()
bad_attempts=[]


def owner_key():
    return os.getenv("OPENING_OWNER_KEY","").strip()


def configured_store():
    kv=os.getenv("OPENING_REDIS_URL","").strip()
    if kv.startswith(("redis://","rediss://")):
        return FreeStore(kv)
    url=os.getenv("OPENING_DATABASE_URL","").strip()
    if url.startswith(("postgresql://","postgres://")):
        return Store(url)
    # Never silently fall back to the Docker filesystem on Render.
    root=Path(os.getenv("OPENING_DISK","/var/data"))
    if root.is_absolute() and root.is_dir() and root!=Path("/") and root.is_mount():
        return Store(str(root/"swing-openings.sqlite3"))
    return None


@asynccontextmanager
async def lifespan(app):
    global monitor
    db=configured_store()
    if db and len(owner_key())>=32:
        monitor=Monitor(db)
        threading.Thread(target=monitor.run,name="opening-watch",daemon=True).start()
    try:
        yield
    finally:
        if monitor:
            monitor.stop.set()
        monitor=None


def serializer():
    return URLSafeTimedSerializer(owner_key(),salt="swing-openings-v1")


def authorized(req):
    if not monitor or len(owner_key())<32:
        return False
    try:
        return serializer().loads(req.cookies.get(COOKIE,""),max_age=MAX_AGE)=="owner"
    except BadData:
        return False


def require_owner(request:Request):
    if not authorized(request):
        raise HTTPException(401,"Unlock Watchlist opens to continue.")
    if request.method!="GET" and request.headers.get("x-swing-opens")!="1":
        raise HTTPException(403,"Use the mobile app.")
    try:
        monitor.store.setup()
    except Exception:
        raise HTTPException(503,"Journal storage is temporarily unavailable.") from None
    return monitor.store


@router.get("/status")
def status(request:Request):
    return {"configured":bool(monitor),"paired":authorized(request),
            "online":bool(monitor and monitor.last_tick and not monitor.error)}


@router.post("/tick",status_code=202)
def scheduled_tick():
    # The public job can only ask to evaluate work already due. No symbol,
    # credentials, results or settings pass through the external scheduler.
    if monitor is None or monitor.error:
        raise HTTPException(503,"Scheduler unavailable.")
    monitor.wake.set()
    return {"accepted":True}


@router.post("/pair")
def pair(request:Request,response:Response):
    if not monitor or len(owner_key())<32:
        raise HTTPException(503,"Private storage and the owner key must be configured on Render.")
    # A non-simple same-origin header prevents form submissions and keeps the key out of URLs.
    supplied=request.headers.get("x-swing-owner","")
    with pair_lock:
        now=time.monotonic()
        bad_attempts[:]=[t for t in bad_attempts if t>now-60]
        if not hmac.compare_digest(supplied.encode(),owner_key().encode()):
            if len(bad_attempts)>=10:
                raise HTTPException(429,"Wait a minute before retrying.")
            bad_attempts.append(now)
            raise HTTPException(401,"Owner key did not match.")
    response.set_cookie(COOKIE,serializer().dumps("owner"),path=PREFIX,
                        max_age=MAX_AGE,secure=True,httponly=True,samesite="strict")
    return {"paired":True}


@router.post("/logout")
def logout(request:Request,response:Response):
    if request.headers.get("x-swing-opens")!="1":
        raise HTTPException(403,"Use the mobile app.")
    response.delete_cookie(COOKIE,path=PREFIX,secure=True,httponly=True,samesite="strict")
    return {"paired":False}


class Assumptions(BaseModel):
    model_config=ConfigDict(extra="forbid",allow_inf_nan=False)
    rr:float=Field(ge=.5,le=10)
    side:int=Field(ge=0,le=3)
    unwind:int=Field(ge=0,le=100)
    span:int=Field(ge=5,le=40)
    dte:int=Field(ge=1,le=180)
    iv:float=Field(ge=1,le=500)


class Subscription(BaseModel):
    model_config=ConfigDict(extra="forbid")
    enabled:bool
    revision:int=Field(ge=0)
    watch:list[str]=Field(max_length=25)
    inputs:Assumptions

    @field_validator("watch")
    @classmethod
    def validate_watch(cls,values):
        import re
        if any(not re.fullmatch(r"[A-Z0-9^][A-Z0-9.^=_:\-]{0,57}",v) for v in values):
            raise ValueError("Check the watchlist tickers.")
        return list(dict.fromkeys(values))


@router.post("/subscribe")
def subscribe(body:Subscription,db=Depends(require_owner)):
    try:
        config=db.save(body.watch,body.inputs.model_dump(),body.enabled,body.revision,h.now_et())
        return {"config":config}
    except Conflict:
        raise HTTPException(409,"Settings changed elsewhere. Review before replacing the cloud list.") from None
    except Exception:
        raise HTTPException(503,"Sync failed. The phone watchlist is unchanged.") from None


@router.get("/report")
def report(day:date|None=None,db=Depends(require_owner)):
    try:
        result=db.report(day.isoformat() if day else None)
    except Exception:
        raise HTTPException(503,"Unable to read cloud history. Retry shortly.") from None
    now=h.now_et()
    target=h.next_open(now)
    return {**result,"temporary":isinstance(db,FreeStore),"server_time":now.isoformat(),"worker_error":monitor.error,
            "last_tick":monitor.last_tick.isoformat() if monitor.last_tick else None,
            "target":target.isoformat(),"start":opening(target).isoformat()}


@router.get("/archive")
def archive(db=Depends(require_owner)):
    with db.transaction() as q:
        import json
        return {"results":[item for r in q("SELECT rows_json FROM swing_open_jobs WHERE status IN ('graded','excluded') ORDER BY day DESC")
                           for item in json.loads(r["rows_json"])]}


@router.get("/map/{day}/{symbol}")
def saved(day:date,symbol:str,db=Depends(require_owner)):
    plans=db.plans(day.isoformat(),symbol)
    if not plans:
        raise HTTPException(404,"Full map unavailable. Check the saved scores in your journal.")
    return {"plans":plans}
