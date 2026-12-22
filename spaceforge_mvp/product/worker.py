"""SQL job outbox, Redis dispatch, bounded in-memory vision queue and private S3 video storage."""

import json
import os
import sys
import threading
import time
from sqlalchemy import select
from . import db as d


def event(kind, **fields):
    print(json.dumps(dict(time=d.now(), event=kind, **fields)), flush=True)


class Queue:
    def __init__(self, db):
        from redis import Redis
        from minio import Minio

        self.db = db
        self.redis = Redis.from_url(
            os.environ["REDIS_URL"], socket_timeout=6, socket_connect_timeout=3
        )
        self.s3 = Minio(
            os.environ["S3_ENDPOINT"],
            access_key=os.environ["S3_ACCESS_KEY"],
            secret_key=os.environ["S3_SECRET_KEY"],
            secure=os.getenv("S3_SECURE", "1") == "1",
        )
        self.bucket = os.getenv("S3_BUCKET", "spaceforge")

    def ready(self):
        self.redis.ping()
        if not self.s3.bucket_exists(self.bucket):
            raise RuntimeError("Missing storage bucket")
        if not self.redis.exists("sf:worker"):
            raise RuntimeError("Worker unavailable")

    def enqueue(self, c, kind, payload, priority=False):
        return d.put(
            c,
            d.jobs,
            kind=kind,
            payload={**payload, "priority": priority},
            state="queued",
            updated=d.now(),
        )

    def dispatch(self):
        t = d.jobs
        with self.db.tx() as c:
            query = (
                select(t)
                .where(
                    (t.c.state == "queued")
                    | ((t.c.state == "sent") & (t.c.updated < d.now() - 60))
                    | ((t.c.state == "running") & (t.c.updated < d.now() - 300))
                )
                .order_by(t.c.created)
                .limit(64)
            )
            for job in c.execute(query).mappings():
                if job["state"] == "running" and self.redis.exists(
                    "sf:lease:" + job["id"]
                ):
                    continue
                self.redis.rpush(
                    "sf:priority" if job["payload"]["priority"] else "sf:normal",
                    job["id"],
                )
                d.change(c, t, job["id"], state="sent", updated=d.now())

    def cancel(self, key):
        self.redis.set("sf:stop:" + key, 1, ex=86400)

    def vision(self, raw):
        key = d.uid()
        if self.redis.llen("sf:vision") >= 16:
            raise RuntimeError("Busy")
        self.redis.set("sf:in:" + key, raw, ex=2)
        self.redis.rpush("sf:vision", key)
        response = self.redis.blpop("sf:out:" + key, timeout=2)
        if not response:
            raise RuntimeError("Vision unavailable")
        return json.loads(response[1])

    def vision_loop(self):
        from spaceforge_mvp.mission.vision.detector import cv2, detector
        import numpy as np

        while True:
            try:
                item = self.redis.blpop("sf:vision", timeout=2)
                if not item:
                    continue
                key = item[1].decode()
                data = self.redis.getdel("sf:in:" + key)
                if not data or cv2 is None:
                    continue
                frame = cv2.imdecode(
                    np.frombuffer(data, dtype=np.uint8),
                    cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION,
                )
                if frame is None:
                    continue
                result = detector().detect(frame)
                with self.redis.pipeline() as pipe:
                    pipe.rpush("sf:out:" + key, json.dumps(result)).expire(
                        "sf:out:" + key, 3
                    ).execute()
            except Exception as exc:
                event("vision_error", error=type(exc).__name__)
                time.sleep(0.25)

    def archive(self, session):
        for clip in session.videos:
            for name in (clip["name"], clip["thumbnail"]):
                file = session.video_path(name)
                obj = session.id + "/" + name
                self.s3.fput_object(self.bucket, obj, str(file))
                with self.db.tx() as c:
                    run = d.get(c, d.runs, session.id)
                    if not run:
                        continue
                    entry = d.get(c, d.videos, obj)
                    if not entry:
                        d.put(
                            c,
                            d.videos,
                            obj,
                            owner=run["owner"],
                            run=session.id,
                            name=name,
                            size=file.stat().st_size,
                            object_key=obj,
                        )
                        d.put(
                            c,
                            d.usage,
                            owner=run["owner"],
                            meter="archived_bytes",
                            units=file.stat().st_size,
                            cost=0,
                        )

    def work(self, job):
        from spaceforge_mvp.mission.sessions import (
            Session,
            _runs_dir,
            RUN_NAME,
            FINISHED,
        )
        from spaceforge_mvp.mission.trainer import train_session

        key = job["payload"]["run"]
        if not RUN_NAME.fullmatch(key):
            raise ValueError("Run identifier")
        if job["kind"] == "purge":
            for file in self.s3.list_objects(
                self.bucket, prefix=key + "/", recursive=True
            ):
                self.s3.remove_object(self.bucket, file.object_name)
            with self.db.tx() as c:
                c.execute(d.videos.delete().where(d.videos.c.run == key))
            return
        s = Session.from_disk(_runs_dir() / key, live=True)
        if job["kind"] == "train" and s.status not in FINISHED:
            if s.episodes:
                s.interrupt("Worker restarted. Start a new run to resume training.")
                return
            s.remote = True
            done = threading.Event()

            def watch():
                while not done.wait(0.2):
                    if self.redis.exists("sf:stop:" + key):
                        s.cancel()

            threading.Thread(target=watch, daemon=True).start()
            if self.redis.exists("sf:stop:" + key):
                s.cancel()
            try:
                train_session(s, float(os.getenv("MISSION_TRAIN_PACE", ".25")))
            finally:
                done.set()
        elif job["kind"] == "video":
            s.video_for(job["payload"]["attempt"], hd=job["payload"].get("hd", False))
        self.archive(s)

    def sweep(self):
        from spaceforge_mvp.mission.sessions import Session, _runs_dir, _atomic

        cutoff = d.now() - max(1, int(os.getenv("VIDEO_RETENTION_DAYS", "30"))) * 86400
        with self.db.tx() as c:
            records = d.rows(c, d.videos, d.videos.c.created < cutoff, limit=200)
            c.execute(d.tokens.delete().where(d.tokens.c.expiry < d.now()))
            c.execute(
                d.jobs.delete().where(
                    d.jobs.c.updated < d.now() - 7 * 86400, d.jobs.c.state == "done"
                )
            )
        for key in {row["run"] for row in records}:
            try:
                session = Session.from_disk(_runs_dir() / key, live=True)
            except (KeyError, OSError):
                continue
            if session.is_running():
                continue
            expired = {row["name"] for row in records if row["run"] == key}
            for clip in list(session.videos):
                if clip["name"] not in expired:
                    continue
                for name in (clip["name"], clip["thumbnail"]):
                    self.s3.remove_object(self.bucket, key + "/" + name)
                    try:
                        session.video_path(name).unlink()
                    except KeyError:
                        pass
                    with self.db.tx() as c:
                        c.execute(
                            d.videos.delete().where(d.videos.c.id == key + "/" + name)
                        )
                session.videos.remove(clip)
            if session.report:
                session.report["videos"] = session.videos
                _atomic(session.session_dir() / "report.json", session.report)
            _atomic(session.session_dir() / "session.json", session.snapshot())

    def run(self, role):
        if role == "scheduler":
            last = 0
            while True:
                self.redis.set("sf:scheduler", 1, ex=90)
                self.dispatch()
                if d.now() - last > 3600:
                    self.sweep()
                    last = d.now()
                time.sleep(0.5)
        if not self.s3.bucket_exists(self.bucket):
            self.s3.make_bucket(self.bucket)
        if os.getenv("SPACEFORGE_ENTERPRISE")=="1":
            from ..enterprise.campaigns import Workbench
            Workbench(self.db,self).start()
        threading.Thread(target=self.vision_loop, daemon=True).start()
        self.current = None

        def heartbeat():
            while True:
                self.redis.set("sf:worker", 1, ex=90)
                if self.current:
                    self.redis.set("sf:lease:" + self.current, 1, ex=120)
                time.sleep(10)

        threading.Thread(target=heartbeat, daemon=True).start()
        while True:
            item = self.redis.blpop(["sf:priority", "sf:normal"], timeout=3)
            if not item:
                continue
            key = item[1].decode()
            with self.db.tx() as c:
                job = d.get(c, d.jobs, key)
                if not job or job["state"] != "sent":
                    continue
                d.change(c, d.jobs, key, state="running", updated=d.now())
            self.current = key
            state = "done"
            try:
                self.work(job)
            except Exception as exc:
                state = "error"
                event("job_error", error=type(exc).__name__, job=key)
            self.current = None
            with self.db.tx() as c:
                d.change(c, d.jobs, key, state=state, updated=d.now())
            event("job_finished", job=key, status=state, job_kind=job["kind"])


if __name__ == "__main__":
    role = sys.argv[1]
    q = Queue(d.Database())
    if role.startswith("check-"):
        raise SystemExit(0 if q.redis.exists("sf:" + role[6:]) else 1)
    q.run(role)
