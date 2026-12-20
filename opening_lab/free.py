"""Free Render Key Value keeps the queue independent of web service restarts.

Store only a small compressed index in the transactional snapshot. Large,
immutable ladders live in separate keys with an expiry. Once expired, the
record of scores at the actual open and their outcomes remains in the index.
"""
from contextlib import contextmanager
from datetime import timedelta
import sqlite3
import zlib

import redis

from .watch import Store, Conflict
from . import history as h

INDEX="swing:opening:v1"
LIFETIME=30*3600


class FreeStore(Store):
    def __init__(self,url):
        super().__init__(":memory:")
        self.client=redis.Redis.from_url(url,socket_timeout=5,socket_connect_timeout=5,
                                          max_connections=12,health_check_interval=60)

    @contextmanager
    def transaction(self,write=False):
        # Transactions never span an external feed request. Watch the single
        # metadata key so two concurrent deploys cannot replace each other's work.
        with self.client.pipeline() as pipe:
            if write:
                pipe.watch(INDEX)
                raw=pipe.get(INDEX)
            else:
                raw=self.client.get(INDEX)
            db=sqlite3.connect(":memory:")
            db.row_factory=sqlite3.Row
            try:
                if raw:
                    db.deserialize(zlib.decompress(raw))
                elif self.ready:
                    self.ready=False
                    raise Conflict("Store restarted")
                yield lambda query,*args:db.execute(query,args)
                if write and (db.total_changes or raw is None):
                    db.commit()
                    encoded=zlib.compress(db.serialize(),3)
                    if encoded!=raw:
                        pipe.multi()
                        pipe.set(INDEX,encoded)
                        pipe.execute()
            except redis.WatchError as exc:
                raise Conflict from exc
            finally:
                db.close()

    def finish(self,job,now,*,due,status,note="",rows=None,payload=None):
        if payload is not None:
            key=("swing:map:"+job["lease"]).encode()
            self.client.set(key,payload,ex=LIFETIME)
            payload=key
        super().finish(job,now,due=due,status=status,note=note,rows=rows,payload=payload)

    def plans(self,day,symbol):
        import json
        with self.transaction() as q:
            row=q("SELECT payload FROM swing_open_jobs WHERE day=? AND symbol=?",day,symbol).fetchone()
        if row and row["payload"]:
            data=self.client.get(row["payload"])
            if data:
                return json.loads(zlib.decompress(data))

    def report(self,day=None):
        result=super().report(day)
        now=h.now_et()
        for record in result["results"]:
            if record["frozen"] and (now-h.bell(h.date.fromisoformat(result["day"])))>timedelta(hours=29):
                record["available"]=False
        return result
