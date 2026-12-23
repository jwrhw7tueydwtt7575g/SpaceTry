"""Creator submissions, licensed assets, storefront, reporting and review."""

from typing import Literal
from fastapi import APIRouter, Request, HTTPException, Query
from sqlalchemy import select, func
from pydantic import Field
from . import db as d
from .routes import Data, Id
from .service import require, check, entitled, balance, plan
from spaceforge_mvp.mission.params import MissionSpec, validate_spec, DesignMods
from spaceforge_mvp.mission.provenance import digest
from spaceforge_mvp.mission.scene import build_scene

store = APIRouter(prefix="/api")


class Listing(Data):
    kind: Literal["mission", "avatar_skin", "challenge", "scenario_pack"]
    title: str = Field(min_length=3, max_length=90)
    description: str = Field(min_length=10, max_length=1500)
    tags: list[str] = Field(default_factory=list, max_length=8)
    category: str = Field(default="Spaceflight", min_length=1, max_length=40)
    price_minor: int = Field(default=0, ge=0, le=10_000_000, strict=True)
    license: Literal["personal", "commercial"] = "personal"
    specs: list[MissionSpec] = Field(min_length=1, max_length=6)
    submit: bool = True
    previous: str = Field(default="", max_length=40)


class Decision(Data):
    action: Literal["approve", "reject", "takedown", "feature", "unfeature"]
    reason: str = Field(default="", max_length=500)


class Review(Data):
    rating: int = Field(ge=1, le=5, strict=True)
    body: str = Field(min_length=1, max_length=800)


class Report(Data):
    body: str = Field(min_length=10, max_length=1500)


class Coupon(Id):
    percent: int = Field(ge=1, le=90)
    expiry: int = Field(gt=0)
    uses: int = Field(gt=0, le=100000)


class Role(Id):
    role: Literal["moderator", "creator", "user"]


def prepare(data):
    check(
        all(0 < len(tag) <= 32 for tag in data.tags),
        422,
        "Use tags up to 32 characters.",
    )
    check(
        (data.kind == "scenario_pack") == (len(data.specs) > 1),
        422,
        "Packs contain two to six missions. Other items contain one.",
    )
    specs = []
    previews = []
    for raw in data.specs:
        check(
            raw.mods == DesignMods() and not raw.improvements,
            422,
            "Sell standard vehicles only. Remove performance changes.",
        )
        if data.kind == "avatar_skin":
            check(raw.rocket_livery, 422, "Choose custom paint first.")
            raw = MissionSpec(avatar=raw.avatar, rocket_livery=raw.rocket_livery)
        raw.prompt = data.title
        raw.assumptions = []
        raw.provenance = {}
        try:
            scene = build_scene(validate_spec(raw))
        except (ValueError, TypeError, OverflowError):
            raise HTTPException(422, "Invalid flight specification.") from None
        if data.kind == "avatar_skin":
            check(raw.rocket_livery, 422, "Use valid hex colors.")
        specs.append(raw.to_dict())
        f = scene.analysis["feasibility"]
        previews.append(
            dict(
                avatar=raw.avatar,
                livery=raw.rocket_livery,
                summary=raw.summary_text(),
                difficulty=f["difficulty_score"],
                reference=f["outcome"],
                margin_mps=f["margin_mps"],
                warnings=f["warnings"],
            )
        )
    return specs, previews


def submit(c, owner, data, prepared, pricing, official=False):
    specs, preview = prepared
    key = data.previous or d.uid()
    old = d.get(c, d.listings, key)
    if data.previous:
        check(old and old["owner"] == owner and old["kind"] == data.kind, 404)
        check(
            old["status"] not in ("withdrawn", "pending"),
            409,
            "Wait for moderation before updating.",
        )
        history = d.rows(c, d.versions, d.versions.c.listing == key, limit=None)
        check(
            not any(v["snapshot"]["status"] == "pending" for v in history),
            409,
            "A revision is already in review.",
        )
        check(
            old["license"] == data.license,
            409,
            "A revision must retain the original license.",
        )
    version = max(v["version"] for v in history) + 1 if old else 1
    values = dict(
        owner=owner,
        kind=data.kind,
        title=data.title,
        description=data.description,
        category=data.category,
        tags=data.tags,
        version=version,
        status="approved" if official else "pending" if data.submit else "draft",
        reason="",
        price_minor=data.price_minor,
        currency=pricing["currency"],
        license=data.license,
        asset_ref=f"{key}/v{version}",
        preview=preview,
        physics_spec=specs,
        spec_hash=digest(specs),
        updated=d.now(),
        featured=official,
    )
    if old and old["status"] == "approved":
        check(data.submit, 409, "Submit updates to approved releases for review.")
    elif old:
        d.change(c, d.listings, key, **values)
    else:
        d.put(c, d.listings, key, **values)
    d.put(c, d.versions, listing=key, version=version, snapshot=values)
    d.log(c, owner, "submitted", key, version=version)
    return {
        "id": key,
        "version": version,
        "status": values["status"],
        "preview": preview,
    }


@store.post("/creator")
def become_creator(r: Request, data: Report):
    owner = require(r)
    with r.app.state.product.db.tx() as c:
        if not d.get(c, d.creators, owner):
            d.put(c, d.creators, owner, bio=data.body, destination="")
        if r.state.account["role"] == "user":
            d.change(c, d.users, owner, role="creator")
        d.log(c, owner, "creator_terms_accepted", owner)
    return {"creator": True}


@store.post("/listings")
def listing(r: Request, data: Listing):
    owner = require(r, "creator", "admin")
    p = r.app.state.product
    prepared = prepare(data)
    with p.db.tx() as c:
        return submit(c, owner, data, prepared, p.pricing)


def public(c, item, owner, detail=False):
    key = item["id"]
    result = {
        k: v
        for k, v in item.items()
        if k not in ("physics_spec", "reason", "asset_ref")
    }
    creator = d.get(c, d.users, item["owner"])
    result["creator"] = (
        "Official sample"
        if item["owner"] == "official"
        else (creator or {}).get("name", "Former creator")
    )
    result["owned"] = owner == item["owner"] or entitled(c, owner, key)
    if detail:
        result["bio"] = (d.get(c, d.creators, item["owner"]) or {}).get("bio", "")
        result["reviews"] = [
            dict(rating=x["rating"], body=x["body"], created=x["created"])
            for x in d.rows(c, d.reviews, d.reviews.c.listing == key)
        ]
    return result


@store.get("/listings")
def browse(
    r: Request,
    q: str = Query("", max_length=90),
    kind: str = "",
    free: bool = False,
    category: str = "",
    featured: bool = False,
):
    t = d.listings
    stmt = select(t).where(t.c.status == "approved")
    if kind:
        stmt = stmt.where(t.c.kind == kind)
    if category:
        stmt = stmt.where(t.c.category == category)
    if free:
        stmt = stmt.where(t.c.price_minor == 0)
    if featured:
        stmt = stmt.where(t.c.featured)
    if q:
        stmt = stmt.where(
            t.c.title.icontains(q, autoescape=True)
            | t.c.description.icontains(q, autoescape=True)
        )
    with r.app.state.product.db.tx() as c:
        return {
            "listings": [
                public(c, x, r.state.owner)
                for x in c.execute(
                    stmt.order_by(t.c.featured.desc(), t.c.updated.desc()).limit(100)
                ).mappings()
            ]
        }


@store.get("/listings/{key}")
def detail(r: Request, key: str):
    with r.app.state.product.db.tx() as c:
        item = d.get(c, d.listings, key)
        check(item and item["status"] == "approved", 404)
        d.put(c, d.usage, owner=r.state.owner, meter="view:" + key, units=1, cost=0)
        return public(c, item, r.state.owner, True)


@store.get("/listings/{key}/asset")
def asset(r: Request, key: str):
    p = r.app.state.product
    with p.db.tx() as c:
        check(p.access(c, r.state.owner, key), 403, "A license is required.")
        item = d.get(c, d.listings, key)
        return dict(
            specs=item["physics_spec"],
            version=item["version"],
            spec_hash=item["spec_hash"],
            license=item["license"],
        )


@store.post("/listings/{key}/reviews")
def review(r: Request, key: str, data: Review):
    owner = require(r)
    with r.app.state.product.db.tx() as c:
        check(
            entitled(c, owner, key), 403, "Only verified buyers may review this item."
        )
        found = d.rows(
            c, d.reviews, d.reviews.c.owner == owner, d.reviews.c.listing == key
        )
        if found:
            d.change(c, d.reviews, found[0]["id"], **data.model_dump())
        else:
            d.put(c, d.reviews, owner=owner, listing=key, **data.model_dump())
    return {"saved": True}


@store.post("/listings/{key}/report")
def report(r: Request, key: str, data: Report):
    owner = require(r)
    with r.app.state.product.db.tx() as c:
        check(d.get(c, d.listings, key), 404)
        return {
            "id": d.put(
                c, d.reports, owner=owner, listing=key, body=data.body, status="open"
            )
        }


@store.get("/library")
def library(r: Request):
    owner = require(r)
    with r.app.state.product.db.tx() as c:
        items = [
            d.get(c, d.listings, x["item"])
            for x in d.rows(c, d.grants, d.grants.c.owner == owner, d.grants.c.active)
        ]
        own = d.rows(c, d.listings, d.listings.c.owner == owner)
        for item in own:
            key = item["id"]
            item["views"] = c.scalar(
                select(func.count())
                .select_from(d.usage)
                .where(d.usage.c.meter == "view:" + key)
            )
            for state in ("paid", "refunded", "disputed"):
                item[state] = c.scalar(
                    select(func.count())
                    .select_from(d.orders)
                    .where(d.orders.c.item == key, d.orders.c.status == state)
                )
        result = {
            t.name: d.rows(c, t, t.c.owner == owner)
            for t in (d.orders, d.ledger, d.usage, d.payouts, d.subscriptions, d.teams)
        }
        return dict(
            items=[
                public(c, x, owner)
                for x in items
                if x and (x["status"] == "approved" or entitled(c, owner, x["id"]))
            ],
            created=own,
            credits=balance(c, owner),
            plan=plan(c, owner),
            **result,
        )


@store.get("/admin")
def admin(r: Request):
    require(r, "moderator", "admin")
    with r.app.state.product.db.tx() as c:
        pending = [
            dict(x["snapshot"], id=x["listing"])
            for x in d.rows(c, d.versions, limit=None)
            if x["snapshot"]["status"] == "pending"
        ]
        result = dict(
            pending=pending,
            reports=d.rows(c, d.reports, d.reports.c.status == "open"),
            listings=d.rows(c, d.listings),
        )
        if r.state.account["role"] == "admin":
            result.update(
                {
                    t.name: d.rows(c, t)
                    for t in (d.audit, d.payouts, d.orders, d.coupons)
                }
            )
            result["users"] = [
                {k: x[k] for k in ("id", "email", "name", "verified", "role")}
                for x in d.rows(c, d.users)
            ]
        return result


@store.post("/admin/listings/{key}")
def moderate(r: Request, key: str, data: Decision):
    owner = require(r, "moderator", "admin")
    with r.app.state.product.db.tx() as c:
        item = d.get(c, d.listings, key)
        check(item, 404)
        check(item["owner"] != owner, 403, "Another moderator must review your work.")
        action = data.action
        if action in ("reject", "takedown"):
            check(data.reason, 422, "Give a reason for this decision.")
        if action in ("feature", "unfeature"):
            require(r, "admin")
            check(item["status"] == "approved", 409)
            d.change(c, d.listings, key, featured=action == "feature")
        else:
            versions = d.rows(c, d.versions, d.versions.c.listing == key)
            pending = next(
                (x for x in versions if x["snapshot"]["status"] == "pending"), None
            )
            if action == "takedown":
                d.change(
                    c,
                    d.listings,
                    key,
                    status="withdrawn",
                    reason=data.reason,
                    featured=False,
                )
                if pending:
                    d.change(
                        c,
                        d.versions,
                        pending["id"],
                        snapshot={**pending["snapshot"], "status": "withdrawn"},
                    )
            else:
                check(pending, 409, "No pending submission.")
                updated = {
                    **pending["snapshot"],
                    "status": "approved" if action == "approve" else "rejected",
                    "reason": data.reason,
                    "updated": d.now(),
                }
                d.change(c, d.versions, pending["id"], snapshot=updated)
                if action == "approve" or item["status"] != "approved":
                    d.change(c, d.listings, key, **updated)
                else:
                    d.change(c, d.listings, key, reason=data.reason)
            c.execute(
                d.reports.update()
                .where(d.reports.c.listing == key)
                .values(status="closed")
            )
        d.log(c, owner, action, key, reason=data.reason)
    return {"decision": action}


@store.post("/admin/role")
def role(r: Request, data: Role):
    admin = require(r, "admin")
    with r.app.state.product.db.tx() as c:
        target = d.get(c, d.users, data.id)
        check(target and target["role"] != "admin")
        d.change(c, d.users, data.id, role=data.role)
        d.log(c, admin, "role", data.id, role=data.role)
    return {"saved": True}


@store.post("/admin/coupons")
def coupon(r: Request, data: Coupon):
    owner = require(r, "admin")
    with r.app.state.product.db.tx() as c:
        check(
            data.expiry > d.now() and not d.get(c, d.coupons, data.id),
            409,
            "Use an unused code and a future expiry.",
        )
        d.put(c, d.coupons, data.id, **data.model_dump(exclude={"id"}))
        d.log(c, owner, "coupon", data.id)
    return {"created": data.id}
