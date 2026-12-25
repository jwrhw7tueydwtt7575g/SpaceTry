"""Account, pilot-log and campaign endpoints."""

import os
import secrets
from urllib.parse import urlencode
from typing import Literal
import bcrypt
import httpx
from fastapi import BackgroundTasks, APIRouter, Request, Response, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, or_
from . import campaign, db as d
from . import mail
from .service import (
    require,
    check,
    COOKIE,
    token,
    resolve,
    hash_token,
    plan,
    balance,
    GUEST,
)

router = APIRouter(prefix="/api")


class Data(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )


class Email(Data):
    email: str = Field(max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

    @field_validator("email")
    @classmethod
    def normalize(cls, v):
        return v.casefold()


class Credentials(Email):
    password: str = Field(min_length=10, max_length=72)
    name: str = Field(default="", max_length=60)

    @field_validator("password")
    @classmethod
    def fit(cls, v):
        if len(v.encode()) > 72:
            raise ValueError()
        return v


class Confirm(Data):
    token: str = Field(min_length=30, max_length=100)


class Reset(Confirm):
    password: str = Field(min_length=10, max_length=72)


class Id(Data):
    id: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")


class Profile(Data):
    name: str = Field(min_length=2, max_length=60)
    bio: str = Field(max_length=500, default="")
    show_badges: bool = True


def password_hash(value):
    check(10 <= len(value.encode()) <= 72, 422, "Use a password of 10 to 72 bytes.")
    return bcrypt.hashpw(value.encode(), bcrypt.gensalt(rounds=12)).decode()


_DUMMY_HASH = bcrypt.hashpw(b"spaceforge-dummy-password", bcrypt.gensalt(rounds=12))


def _clear_cookie(response, name, secure):
    response.delete_cookie(name, httponly=True, samesite="lax", secure=secure)


def prepare_delivery(c, user, purpose):
    # Registration rolls back on delivery failure. Recovery sends after commit.
    raw = token(c, user["id"], purpose, 1800)
    return user["email"], purpose, raw, d.now() + 1800


def send_delivery(delivery):
    try:
        return mail.deliver_code(*delivery)
    except mail.DeliveryError:
        raise HTTPException(
            503, "Email delivery unavailable. Try again later."
        ) from None


def signin(c, user, r, response):
    check(user["verified"], 403, "Verify your email before signing in.")
    duration = 7 * 86400
    response.set_cookie(
        COOKIE,
        token(c, user["id"], "session", duration),
        httponly=True,
        samesite="lax",
        secure=r.app.state.product.origin.startswith("https://"),
        max_age=duration,
    )
    d.log(c, user["id"], "login", user["id"])


def by_email(c, email):
    return c.execute(select(d.users).where(d.users.c.email == email)).mappings().first()


@router.post("/auth/register")
def register(r: Request, data: Credentials):
    password = password_hash(data.password)
    with r.app.state.product.db.tx() as c:
        check(
            not by_email(c, data.email),
            409,
            "Address in use. Sign in or request a password reset.",
        )
        key = d.put(
            c,
            d.users,
            email=data.email,
            password=password,
            name=data.name or "Pilot " + secrets.token_hex(3),
            role="user",
            verified=False,
            settings={},
        )
        delivery = prepare_delivery(c, d.get(c, d.users, key), "verify")
        d.log(c, key, "registered", key)
        send_delivery(delivery)
    return {"verification_required": True}


@router.post("/auth/verify")
def verify(r: Request, data: Confirm):
    with r.app.state.product.db.tx() as c:
        user = resolve(c, data.token, "verify")
        check(user, 400, "Invalid or expired verification code.")
        d.change(c, d.users, user["id"], verified=True)
        c.execute(
            d.tokens.delete().where(
                d.tokens.c.owner == user["id"], d.tokens.c.purpose == "verify"
            )
        )
    return {"verified": True}


def _deliver_reset(delivery):
    try:
        mail.deliver_code(*delivery)
    except mail.DeliveryError:
        # Do not disclose account existence, address or token in the response or logs.
        import logging
        logging.getLogger(__name__).warning("Account recovery delivery unavailable")


@router.post("/auth/forgot")
def forgot(r: Request, data: Email, background: BackgroundTasks):
    delivery = None
    with r.app.state.product.db.tx() as c:
        user = by_email(c, data.email)
        if user:
            delivery = prepare_delivery(
                c, user, "reset" if user["verified"] else "verify"
            )
    if delivery:
        background.add_task(_deliver_reset, delivery)
    return {"requested": True}


@router.post("/auth/reset")
def reset(r: Request, data: Reset):
    password = password_hash(data.password)
    with r.app.state.product.db.tx() as c:
        user = resolve(c, data.token, "reset")
        check(user, 400, "Invalid or expired code.")
        d.change(c, d.users, user["id"], password=password)
        c.execute(d.tokens.delete().where(d.tokens.c.owner == user["id"]))
        d.log(c, user["id"], "reset", user["id"])
    return {"reset": True}


@router.post("/auth/login")
def login(r: Request, response: Response, data: Credentials):
    db = r.app.state.product.db
    with db.tx() as c:
        user = by_email(c, data.email)
    stored = user["password"].encode() if user and user["password"] else _DUMMY_HASH
    matched = bcrypt.checkpw(data.password.encode(), stored)
    check(
        user and user["password"] and matched,
        401,
        "Invalid credentials.",
    )
    with db.tx() as c:
        current = d.get(c, d.users, user["id"])
        check(current and current["password"] == user["password"], 401)
        signin(c, current, r, response)
    return {"signed_in": True}


@router.post("/auth/logout")
def logout(r: Request, response: Response):
    with r.app.state.product.db.tx() as c:
        c.execute(
            d.tokens.delete().where(
                d.tokens.c.id == hash_token(r.cookies.get(COOKIE, ""))
            )
        )
    _clear_cookie(response, COOKIE, r.app.state.product.origin.startswith("https://"))
    return {"signed_in": False}


def github_enabled():
    return all(
        os.getenv(k)
        for k in ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "PUBLIC_ORIGIN")
    )


@router.get("/auth/github")
def github():
    check(github_enabled(), 404)
    state = secrets.token_urlsafe(32)
    query = urlencode(
        dict(
            client_id=os.environ["GITHUB_CLIENT_ID"],
            scope="user:email",
            state=state,
            redirect_uri=os.environ["PUBLIC_ORIGIN"].rstrip("/")
            + "/api/auth/github/callback",
        )
    )
    response = RedirectResponse("https://github.com/login/oauth/authorize?" + query)
    response.set_cookie(
        "oauth_state",
        state,
        httponly=True,
        samesite="lax",
        max_age=300,
        secure=os.environ["PUBLIC_ORIGIN"].startswith("https://"),
    )
    return response


@router.get("/auth/github/callback")
def callback(r: Request, code: str, state: str):
    check(
        github_enabled()
        and state.isascii()
        and len(state) >= 32
        and secrets.compare_digest(r.cookies.get("oauth_state", ""), state)
    )
    try:
        with httpx.Client(timeout=8) as client:
            key = (
                client.post(
                    "https://github.com/login/oauth/access_token",
                    data=dict(
                        client_id=os.environ["GITHUB_CLIENT_ID"],
                        client_secret=os.environ["GITHUB_CLIENT_SECRET"],
                        code=code,
                        redirect_uri=os.environ["PUBLIC_ORIGIN"].rstrip("/")
                        + "/api/auth/github/callback",
                    ),
                    headers={"Accept": "application/json"},
                )
                .raise_for_status()
                .json()["access_token"]
            )
            emails = (
                client.get(
                    "https://api.github.com/user/emails",
                    headers={"Authorization": "Bearer " + key},
                )
                .raise_for_status()
                .json()
            )
            email = next(
                e["email"].casefold()
                for e in emails
                if isinstance(e, dict)
                and e.get("verified") is True
                and e.get("primary") is True
                and isinstance(e.get("email"), str)
            )
    except (httpx.HTTPError, ValueError, KeyError, StopIteration, TypeError):
        raise HTTPException(400, "GitHub did not verify a primary email.") from None
    response = RedirectResponse("/")
    _clear_cookie(
        response, "oauth_state", os.environ["PUBLIC_ORIGIN"].startswith("https://")
    )
    with r.app.state.product.db.tx() as c:
        user = by_email(c, email)
        if not user:
            key = d.put(
                c,
                d.users,
                email=email,
                name="Pilot " + secrets.token_hex(3),
                password="",
                role="user",
                verified=True,
                settings={},
            )
            user = d.get(c, d.users, key)
        elif not user["verified"]:
            # Prevent pre-registration DoS / pre-account takeover: a verified
            # GitHub email claim clears any unverified password and verify tokens.
            d.change(c, d.users, user["id"], password="", verified=True)
            c.execute(
                d.tokens.delete().where(
                    d.tokens.c.owner == user["id"], d.tokens.c.purpose == "verify"
                )
            )
            user = d.get(c, d.users, user["id"])
        signin(c, user, r, response)
    return response


@router.get("/me")
def me(r: Request):
    p = r.app.state.product
    owner = r.state.owner
    user = r.state.account
    with p.db.tx() as c:
        return dict(
            account={k: user[k] for k in ("id", "email", "name", "role", "settings")}
            if user
            else None,
            progress=campaign.logbook(c, owner),
            plan=plan(c, owner),
            credits=balance(c, owner),
            pricing=p.pricing,
            payment=p.payment,
            cloud=p.cloud,
            github=github_enabled(),
        )


@router.post("/me/profile")
def profile(r: Request, data: Profile):
    owner = require(r)
    with r.app.state.product.db.tx() as c:
        d.change(
            c,
            d.users,
            owner,
            name=data.name,
            settings=dict(show_badges=data.show_badges),
        )
        if d.get(c, d.creators, owner):
            d.change(c, d.creators, owner, bio=data.bio)
    return {"saved": True}


@router.post("/me/key")
def api_key(r: Request):
    check(not r.headers.get("authorization"), 403, "Sign in with a browser session.")
    owner = require(r)
    with r.app.state.product.db.tx() as c:
        check(plan(c, owner) == "studio")
        c.execute(
            d.tokens.delete().where(
                d.tokens.c.owner == owner, d.tokens.c.purpose == "api"
            )
        )
        return {"api_key": token(c, owner, "api", 30 * 86400)}


@router.get("/me/export")
def export(r: Request):
    owner = require(r)
    with r.app.state.product.db.tx() as c:
        data = {
            "profile": me_profile(r),
            "progress": campaign.logbook(c, owner),
            "retention": {
                "note": "Financial, payout, entitlement and audit records are retained after account deletion under the operator's legal retention policy. Deleted accounts remain referenced only by the random account ID, not by email or password.",
            },
        }
        for t in [
            d.claims,
            d.runs,
            d.orders,
            d.reviews,
            d.grants,
            d.ledger,
            d.usage,
            d.subscriptions,
            d.listings,
            d.payouts,
            d.scores,
            d.friends,
            d.teams,
            d.videos,
            d.badges,
        ]:
            data[t.name] = d.rows(c, t, t.c.owner == owner, limit=None)
        for t in (d.credits, d.progress, d.creators):
            row = d.get(c, t, owner)
            data[t.name] = [dict(row)] if row else []
        order_ids = [x["id"] for x in data["orders"]]
        data["order_items"] = (
            d.rows(c, d.items, d.items.c.order_id.in_(order_ids), limit=None)
            if order_ids
            else []
        )
        listing_ids = [x["id"] for x in data["listings"]]
        data["listing_versions"] = (
            d.rows(c, d.versions, d.versions.c.listing.in_(listing_ids), limit=None)
            if listing_ids
            else []
        )
        data["followers"] = d.rows(c, d.friends, d.friends.c.pilot == owner, limit=None)
        data["audit_logs"] = d.rows(
            c,
            d.audit,
            or_(d.audit.c.owner == owner, d.audit.c.subject == owner),
            limit=None,
        )
        raw_reports = d.rows(
            c,
            d.reports,
            or_(
                d.reports.c.owner == owner,
                d.reports.c.listing.in_(listing_ids) if listing_ids else False,
            ),
            limit=None,
        )
        # Never disclose another user's account ID on reports targeting the
        # exporter's listings.
        data["moderation_reports"] = [
            row
            if row["owner"] == owner
            else {k: v for k, v in row.items() if k != "owner"}
            for row in raw_reports
        ]
        return JSONResponse(
            data,
            headers={"Content-Disposition": "attachment; filename=spaceforge.json"},
        )


def me_profile(r):
    return {k: v for k, v in r.state.account.items() if k != "password"}


@router.post("/me/delete")
def delete_account(r: Request, data: Id, response: Response):
    check(not r.headers.get("authorization"), 403, "Sign in with a browser session.")
    owner = require(r)
    check(data.id == owner, 400, "Confirm with your account ID.")
    p = r.app.state.product
    with p.db.tx() as c:
        if os.getenv("SPACEFORGE_ENTERPRISE") == "1":
            from ..enterprise.lifecycle import detach
            detach(c,owner)
        keys = [x["id"] for x in d.rows(c, d.runs, d.runs.c.owner == owner, limit=None)]
        for k in keys:
            try:
                running = r.app.state.manager.get(k).is_running()
            except KeyError:
                continue
            check(
                not running,
                409,
                "Stop active training before deleting your account.",
            )
        for key in keys:
            try:
                r.app.state.manager.delete(key)
            except KeyError:
                pass
            if p.queue:
                p.queue.enqueue(c, "purge", dict(run=key))
        # Erase operational and profile data. Financial, entitlement, payout and
        # audit rows are retained under the documented retention policy; the
        # random account ID remains as a pseudonymous key after the user row is
        # removed, with no email or password left in the database.
        for t in [
            d.claims,
            d.runs,
            d.videos,
            d.reviews,
            d.scores,
            d.badges,
            d.tokens,
            d.friends,
            d.teams,
            d.reports,
        ]:
            c.execute(t.delete().where(t.c.owner == owner))
        c.execute(d.friends.delete().where(d.friends.c.pilot == owner))
        for t in (d.creators, d.users, d.progress):
            c.execute(t.delete().where(t.c.id == owner))
        owned_listings = [
            x["id"] for x in d.rows(c, d.listings, d.listings.c.owner == owner, limit=None)
        ]
        c.execute(
            d.listings.update()
            .where(d.listings.c.owner == owner)
            .values(status="withdrawn", featured=False)
        )
        if owned_listings:
            for ver in d.rows(
                c, d.versions, d.versions.c.listing.in_(owned_listings), limit=None
            ):
                if ver["snapshot"].get("status") == "pending":
                    d.change(
                        c,
                        d.versions,
                        ver["id"],
                        snapshot={**ver["snapshot"], "status": "withdrawn"},
                    )
        d.log(c, owner, "closed", owner)
    _clear_cookie(response, COOKIE, r.app.state.product.origin.startswith("https://"))
    return {"deleted": True}


@router.post("/me/import")
def migrate(r: Request, data: Id):
    p = r.app.state.product
    owner = require(r)
    check(not p.cloud)
    with p.db.tx() as c:
        check(p.owns(c, GUEST, data.id), 404)
        try:
            session = r.app.state.manager.get(data.id)
        except KeyError:
            raise HTTPException(404) from None
        check(not session.is_running(), 409)
        if d.get(c, d.runs, data.id):
            d.change(c, d.runs, data.id, owner=owner)
        else:
            from spaceforge_mvp.mission.provenance import digest

            d.put(
                c,
                d.runs,
                data.id,
                owner=owner,
                listing="",
                challenge="",
                spec_hash=digest(session.spec.to_dict()),
            )
        d.log(c, owner, "imported", data.id)
    return {"imported": data.id}


@router.get("/campaign")
def missions():
    return {"missions": list(campaign.catalog(campaign.today()).values())}


@router.post("/sessions/{key}/claim")
def award(r: Request, key: str):
    try:
        return campaign.claim(
            r.app.state.product.db, r.state.owner, r.app.state.manager.get(key)
        )
    except KeyError:
        raise HTTPException(404, "Run not found.") from None


@router.get("/leaderboard")
def leaderboard(
    r: Request,
    scope: Literal["global", "friends", "weekly"] = "global",
    challenge: str = "",
):
    with r.app.state.product.db.tx() as c:
        return {"entries": campaign.board(c, r.state.owner, scope, challenge)}


@router.post("/me/friends")
def friend(r: Request, data: Id):
    owner = require(r)
    with r.app.state.product.db.tx() as c:
        check(d.get(c, d.users, data.id) and data.id != owner, 404)
        found = d.rows(
            c, d.friends, d.friends.c.owner == owner, d.friends.c.pilot == data.id
        )
        if found:
            c.execute(d.friends.delete().where(d.friends.c.id == found[0]["id"]))
        else:
            d.put(c, d.friends, owner=owner, pilot=data.id)
    return {"following": not found}
