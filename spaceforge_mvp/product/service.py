"""Request identity, ownership and spending boundaries shared by HTTP and WebSockets."""

import hashlib
import json
import os
import secrets
import threading
from pathlib import Path
from fastapi import HTTPException, Request
from starlette.responses import JSONResponse
from sqlalchemy import select, func
from . import db as d

COOKIE = "sf_session"
GUEST = "local"


def hash_token(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def token(c, owner, purpose, lifetime):
    raw = secrets.token_urlsafe(32)
    d.put(
        c,
        d.tokens,
        hash_token(raw),
        owner=owner,
        purpose=purpose,
        expiry=d.now() + lifetime,
    )
    return raw


def resolve(c, raw, purpose):
    entry = d.get(c, d.tokens, hash_token(raw)) if raw else None
    if entry and entry["purpose"] == purpose and entry["expiry"] > d.now():
        return d.get(c, d.users, entry["owner"])


def check(condition, status=403, detail="Access denied."):
    if not condition:
        raise HTTPException(status, detail)


def require(req, *roles):
    account = req.state.account
    check(account, 401, "Please sign in.")
    check(account["verified"], 403, "Verify your email first.")
    check(not roles or account["role"] in roles)
    return account["id"]


def entitled(c, owner, item):
    return bool(
        c.scalar(
            select(d.grants.c.active).where(
                d.grants.c.owner == owner, d.grants.c.item == item
            )
        )
    )


def plan(c, owner):
    plans = d.subscriptions
    active = set(
        c.scalars(
            select(plans.c.plan).where(
                plans.c.owner == owner, plans.c.active, plans.c.expiry > d.now()
            )
        )
    )
    return next((p for p in ["studio", "plus"] if p in active), "free")


def balance(c, owner):
    return (d.get(c, d.credits, owner) or {}).get("balance", 0)


def credit(c, owner, delta, reason, key=None, allow_debt=False):
    value = balance(c, owner) + delta
    check(value >= 0 or allow_debt, 402, "Insufficient credits. No credits were spent.")
    if d.get(c, d.credits, owner):
        d.change(c, d.credits, owner, balance=value)
    else:
        d.put(c, d.credits, owner, balance=value)
    d.put(c, d.ledger, key, owner=owner, delta=delta, balance=value, reason=reason)
    return value


class Product:
    def __init__(self, db=None):
        self.db = db or d.Database()
        self.cloud = os.getenv("SPACEFORGE_CLOUD") == "1"
        self.origin = os.getenv("PUBLIC_ORIGIN", "").rstrip("/")
        self.payment = os.getenv("PAYMENT_MODE", "disabled")
        if self.payment not in ("disabled", "sandbox", "stripe-test"):
            raise ValueError("Unknown payment mode")
        self.pricing = json.loads(
            Path(
                os.getenv("PRICING_FILE") or Path(__file__).with_name("pricing.json")
            ).read_text()
        )
        assert 0 <= self.pricing["commission_bps"] <= 10000
        self.limits = {}
        self.lock = threading.Lock()
        self.queue = None
        if self.cloud:
            from .worker import Queue

            if not self.db.pg or not self.origin:
                raise RuntimeError("Set PostgreSQL DATABASE_URL and PUBLIC_ORIGIN")
            self.queue = Queue(self.db)

    def origin_ok(self, r):
        origin = r.headers.get("origin")
        return not origin or origin == (
            self.origin
            or ("https" if r.scope["scheme"] in ("https", "wss") else "http")
            + "://"
            + r.headers.get("host", "")
        )

    def authenticate(self, r):
        raw = r.cookies.get(COOKIE)
        api = r.headers.get("authorization", "").removeprefix("Bearer ")
        account = None
        if raw or api:
            with self.db.tx() as c:
                account = resolve(c, api, "api") if api else resolve(c, raw, "session")
                if api and account and plan(c, account["id"]) != "studio":
                    account = None
        r.state.account = account
        r.state.owner = account["id"] if account else GUEST

    def owns(self, c, owner, key):
        row = d.get(c, d.runs, key)
        if not row:
            return owner == GUEST and not self.cloud
        return row["owner"] == owner and (
            not row["listing"] or self.access(c, owner, row["listing"])
        )

    def access(self, c, owner, key):
        item = d.get(c, d.listings, key)
        if not item:
            return False
        if item["owner"] == owner:
            return True
        # Paid licenses persist through moderation takedown/withdrawal; a
        # refund or dispute deactivates the entitlement and revokes access.
        if entitled(c, owner, key):
            return True
        return item["status"] == "approved" and not item["price_minor"]

    def visible(self, owner, sessions):
        with self.db.tx() as c:
            return [item for item in sessions if self.owns(c, owner, item["id"])]

    def rate(self, r):
        path = r.url.path
        export = path.startswith("/api/enterprise/") and (
            "format" in r.query_params or "history" in r.query_params
            or path.endswith(("/export", "/audit", "/access-review"))
            or "/evidence/" in path
        )
        if (r.method == "GET" and not export) or (
            path.startswith("/api/analysis/runs/") and path.endswith("/cancel")
        ):
            return
        bucket = next(
            (
                key
                for key in (
                    "analysis",
                    "enterprise",
                    "auth",
                    "parse",
                    "detect",
                    "preview",
                    "sessions",
                    "replay",
                    "checkout",
                    "listings",
                    "claim",
                )
                if key in path.split("/")
            ),
            None,
        )
        if not bucket:
            return
        count = {
            "analysis": 12,
            "enterprise": 60,
            "auth": 24,
            "parse": 16,
            "detect": 360,
            "preview": 100,
            "sessions": 45,
            "replay": 30,
        }.get(bucket, 30)
        minute = d.now() // 60
        key = f"sf:limit:{r.client.host if r.client else 'local'}:{bucket}:{minute}"
        if self.queue:
            with self.queue.redis.pipeline() as p:
                hits = p.incr(key).expire(key, 120).execute()[0]
        else:
            with self.lock:
                if len(self.limits) > 2048:
                    self.limits = {
                        k: v for k, v in self.limits.items() if k.endswith(f":{minute}")
                    }
                check(
                    len(self.limits) < 8192, 429, "Too many clients. Try again shortly."
                )
                hits = self.limits[key] = self.limits.get(key, 0) + 1
        check(hits <= count, 429, "Too many requests. Try again in a minute.")

    def guard(self, r):
        self.rate(r)
        self.authenticate(r)
        if r.method not in ("GET", "HEAD"):
            check(self.origin_ok(r), 403, "Cross-site request blocked.")
        if self.cloud and r.url.path in ("/api/preview", "/api/vision/detect"):
            require(r)
        path = r.url.path.split("/")
        if path[2:3] in (["sessions"], ["models"]):
            if self.cloud:
                require(r)
            if len(path) > 3 and path[3]:
                with self.db.tx() as c:
                    check(self.owns(c, r.state.owner, path[3]), 404, "Run not found.")

    def install(self, app, mgr):
        from starlette.concurrency import run_in_threadpool
        from .routes import router
        from .commerce import store
        from .billing import router as billing

        app.state.product = self
        app.state.manager = mgr
        app.include_router(router)
        app.include_router(store)
        app.include_router(billing)

        @app.middleware("http")
        async def boundary(r: Request, call_next):
            if r.url.path.startswith("/api/"):
                try:
                    await run_in_threadpool(self.guard, r)
                except HTTPException as exc:
                    return JSONResponse(
                        {"detail": exc.detail}, status_code=exc.status_code
                    )
            response = await call_next(r)
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "same-origin"
            if r.url.path in ("/","/static/index.html","/static/enterprise.html") or r.url.path.startswith("/api/enterprise/"):
                response.headers["Content-Security-Policy"]="default-src 'self'; connect-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            response.headers["X-Frame-Options"] = "DENY"
            if "sf_request_id" in r.scope:
                response.headers["X-Request-ID"] = r.scope["sf_request_id"]
            if r.url.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"
            return response

    def meter(self, c, owner, meter, units, consent=False):
        cost = self.pricing["meters"].get(meter, 0) * units
        if cost:
            check(
                consent,
                402,
                f"This requests {cost} credits for {units} × {meter}. Confirm spending first.",
            )
            credit(c, owner, -cost, meter)
        d.put(c, d.usage, owner=owner, meter=meter, units=units, cost=cost)

    def register(self, c, owner, session, challenge="", listing=""):
        from spaceforge_mvp.mission.provenance import digest

        d.put(
            c,
            d.runs,
            session.id,
            owner=owner,
            challenge=challenge,
            listing=listing,
            spec_hash=digest(session.spec.to_dict()),
        )
        self.meter(c, owner, "attempts_reserved", session.spec.episodes)
        if self.queue:
            self.queue.enqueue(
                c, "train", {"run": session.id}, priority=plan(c, owner) != "free"
            )

    def authorize(self, c, owner, spec, listing, consent):
        if listing:
            check(
                self.access(c, owner, listing),
                403,
                "This content requires an active license.",
            )
        if not self.cloud:
            return
        limits = self.pricing["plans"][plan(c, owner)]
        extra = max(0, spec.episodes - limits["episodes"])
        if extra:
            self.meter(c, owner, "extra_attempt", extra, consent)
        count = c.scalar(
            select(func.count()).select_from(d.runs).where(d.runs.c.owner == owner)
        )
        if count >= limits["cloud_runs"]:
            self.meter(c, owner, "cloud_run", 1, consent)
