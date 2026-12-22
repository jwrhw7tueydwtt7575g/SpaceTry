"""Shared schema. Financial amounts are integer minor units and timestamps UTC seconds."""

import os
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from sqlalchemy import (
    MetaData,
    Table,
    Column,
    String,
    BigInteger,
    JSON,
    Boolean,
    UniqueConstraint,
    create_engine,
    select,
    text,
)
from sqlalchemy.pool import StaticPool

metadata = MetaData()


def table(name, fields, unique=()):
    columns = [
        Column("id", String(128), primary_key=True),
        Column("created", BigInteger, nullable=False, default=now),
    ]
    for field in fields.split():
        key, _, kind = field.partition(":")
        typ = {"i": BigInteger, "j": JSON, "b": Boolean, "": String}[kind]
        columns.append(Column(key, typ, nullable=False))
    return Table(
        name, metadata, *columns, *(UniqueConstraint(*keys.split()) for keys in unique)
    )


def now():
    return int(time.time())


def uid():
    return uuid.uuid4().hex


users = table("users", "email password name role verified:b settings:j", ["email"])
tokens = table("access_tokens", "owner purpose expiry:i")
creators = table("creator_profiles", "bio destination")
listings = table(
    "listings",
    "owner kind title description category tags:j version:i status reason price_minor:i currency license asset_ref preview:j physics_spec:j spec_hash updated:i featured:b",
)
versions = table(
    "listing_versions", "listing version:i snapshot:j", ["listing version"]
)
orders = table(
    "orders",
    "owner item amount:i currency status provider payment coupon fee:i terms:j",
)
items = table("order_items", "order_id item amount:i version:i")
grants = table("entitlements", "owner item active:b order_id", ["owner item"])
subscriptions = table("subscriptions", "owner plan expiry:i active:b external")
credits = table("usage_credits", "balance:i")
ledger = table("credit_ledger", "owner delta:i balance:i reason")
usage = table("usage_events", "owner meter units:i cost:i")
reviews = table("reviews", "owner listing rating:i body", ["owner listing"])
coupons = table("coupons", "percent:i expiry:i uses:i")
payouts = table("payouts", "owner order_id amount:i status")
webhooks = table("webhook_events", "event order_id")
reports = table("moderation_reports", "owner listing body status")
audit = table("audit_logs", "owner action subject details:j")
progress = table("user_progress", "xp:i streak:i last_day")
badges = table("achievements", "owner badge", ["owner badge"])
claims = table("flight_claims", "owner day goal xp:i stats:j")
scores = table("leaderboard_entries", "owner challenge score:i policy_hash spec_hash")
runs = table("runs", "owner challenge listing spec_hash")
videos = table("videos", "owner run name size:i object_key", ["run name"])
friends = table("friends", "owner pilot", ["owner pilot"])
teams = table("workspaces", "owner name members:j")
jobs = table("jobs", "kind payload:j state updated:i")


def get(c, t, key):
    return c.execute(select(t).where(t.c.id == key)).mappings().first()


def put(c, t, key=None, **fields):
    key = key or uid()
    c.execute(t.insert().values(id=key, **fields))
    return key


def change(c, t, key, **fields):
    c.execute(t.update().where(t.c.id == key).values(**fields))


def rows(c, t, *filters, limit=200):
    return [
        dict(x)
        for x in c.execute(
            select(t)
            .where(*filters)
            .order_by(t.c.created.desc(), t.c.id.desc())
            .limit(limit)
        ).mappings()
    ]


def log(c, actor, event, subject, **details):
    put(c, audit, owner=actor, action=event, subject=subject, details=details)


class Database:
    def __init__(self, url=None):
        url = url or os.getenv("DATABASE_URL") or "sqlite:///runs/studio.db"
        if url.startswith("sqlite:///"):
            Path(url[10:]).parent.mkdir(exist_ok=True, parents=True)
        self.pg = url.startswith("postgresql")
        opts = (
            {}
            if self.pg
            else dict(connect_args={"check_same_thread": False}, poolclass=StaticPool)
        )
        self.engine = create_engine(
            url, pool_pre_ping=True, hide_parameters=True, **opts
        )
        self.lock = threading.RLock()
        if not self.pg:
            metadata.create_all(self.engine)

    @contextmanager
    def tx(self):
        # Keep critical sections small. Serialize ledger, grants and claim deduplication
        # across web and worker processes as well as local SQLite threads.
        with self.lock, self.engine.begin() as c:
            if self.pg:
                c.execute(text("SELECT pg_advisory_xact_lock(50983741)"))
            else:
                c.exec_driver_sql("BEGIN IMMEDIATE")
            yield c
