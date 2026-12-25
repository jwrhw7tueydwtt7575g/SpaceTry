import csv
import io
import json
import secrets
from contextlib import contextmanager
from typing import Literal
from fastapi import Query, APIRouter, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import select
from ..product import db as d
from ..product.routes import Data, Email, Id
from ..product.service import check, require, hash_token, COOKIE
from ..analysis.identity import digest
from . import schema as s

PREFIX = "/api/enterprise/v1"
router = APIRouter(prefix=PREFIX)
Role = Literal["admin", "engineer", "analyst", "auditor", "viewer"]
Scope = Literal["read", "write", "run", "evidence", "trace", "audit", "scim"]
PERMISSIONS = {
    "owner": set("read write run evidence trace audit scim admin own".split()),
    "admin": set("read write run evidence trace audit scim admin".split()),
    "engineer": set("read write run evidence trace".split()),
    "analyst": set("read run trace evidence".split()),
    "auditor": set("trace evidence audit".split()),
    "viewer": set("read trace".split()),
}


class Name(Data):
    name: str = Field(min_length=1, max_length=100)


class Invite(Email):
    role: Role


class Member(Id):
    role: Role
    active: bool = True


class Policy(Data):
    retention: int = Field(strict=True, ge=1, le=3650)
    quota: int = Field(strict=True, ge=1, le=10000)


class Key(Name):
    scopes: list[Scope] = Field(min_length=1, max_length=7)
    hours: int = Field(strict=True, ge=1, le=8760)


class Team(Name):
    people: list[str] = Field(max_length=100)


def one(c, t, org, **values):
    return c.execute(select(t).filter_by(org=org, **values)).mappings().first()


def scoped(c, t, org, **values):
    obj = one(c, t, org, **values)
    check(obj, 404, "Workspace resource unavailable")
    return obj


def actor(r):
    check(
        not r.headers.get("authorization") and r.cookies.get(COOKIE),
        401,
        "Use a verified Studio session",
    )
    user = require(r)
    return user


def factor(c, r, user):
    entry = d.get(c, s.mfa, user)
    if entry and entry["enabled"]:
        proof = d.get(c, s.sessions, hash_token(r.cookies.get(COOKIE, "")))
        check(
            proof
            and proof["purpose"] == "mfa"
            and proof["user_id"] == user
            and proof["expiry"] > d.now(),
            403,
            "Confirm your authenticator code",
        )


def federation(c, r):
    x = d.get(c, s.sessions, hash_token(r.cookies.get("sf_federated", "")))
    check(x and x["purpose"] == "sso" and x["expiry"] > d.now(), 401)
    return x


def access(c, r, org, permission):
    auth = r.headers.get("authorization", "")
    if auth:
        check(auth.startswith("Bearer sfw_"), 401)
        key = one(c, s.keys, org, id=hash_token(auth[7:]))
        check(key and key["expiry"] > d.now(), 401)
        check(permission in key["scopes"])
        user = key["issuer"]
    elif r.cookies.get("sf_federated"):
        x = federation(c, r)
        check(x["org"] == org, 404)
        user = x["user_id"]
    else:
        user = actor(r)
        factor(c, r, user)
    member = one(c, s.members, org, user_id=user, status="active")
    tenant = d.get(c, s.orgs, org)
    check(
        member and tenant and tenant["state"] == "active", 404, "Workspace unavailable"
    )
    check(permission in PERMISSIONS[member["role"]])
    check(d.get(c, d.users, user) or member["origin"] in ("sso", "scim"), 401)
    r.state.workspace_actor = user
    return member


@contextmanager
def tx(r, org, permission, project=None):
    with r.app.state.product.db.tx() as c:
        access(c, r, org, permission)
        if project is not None:
            scoped(c, s.projects, org, id=project)
        yield c


def audit(c, org, action, resource, r=None, actor_id=None):
    tenant = d.get(c, s.orgs, org)
    seq = tenant["seq"] + 1
    row = dict(
        org=org,
        seq=seq,
        created=d.now(),
        actor=actor_id or r.state.workspace_actor,
        action=action,
        resource=resource,
        ip=r.client.host if r and r.client else "worker",
        request_id=r.scope.setdefault("sf_request_id", d.uid()) if r else d.uid(),
        previous=tenant["head"],
    )
    h = digest(row)
    d.put(c, s.events, hash=h, **row)
    d.change(c, s.orgs, org, seq=seq, head=h)


def valid_event(event, seq, previous):
    content = {k: v for k, v in event.items() if k not in ("hash", "id")}
    return (
        content["previous"] == previous
        and content["seq"] == seq
        and digest(content) == event["hash"]
    )


def verify(rows, tenant):
    previous = ""
    for seq, event in enumerate(rows, 1):
        if not valid_event(event, seq, previous):
            return False
        previous = event["hash"]
    return len(rows) == tenant["seq"] and previous == tenant["head"]


def csv_text(rows, keys, header=True):
    out = io.StringIO()
    w = csv.writer(out)
    if header:
        w.writerow(keys)
    for row in rows:

        def cell(x):
            value = (
                json.dumps(x, separators=(",", ":"))
                if isinstance(x, (dict, list))
                else ("" if x is None else str(x))
            )
            return (
                "'" + value
                if value.lstrip().startswith(("=", "+", "-", "@"))
                and isinstance(x, str)
                else value
            )

        w.writerow([cell(row.get(k, "")) for k in keys])
    return out.getvalue()


def attachment(content, mime, name):
    return Response(
        content,
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/organizations")
def organizations(r: Request):
    if r.cookies.get("sf_federated"):
        with r.app.state.product.db.tx() as c:
            org = federation(c, r)["org"]
            m = access(c, r, org, "trace")
            return [dict(id=org, name=d.get(c, s.orgs, org)["name"], role=m["role"])]
    with r.app.state.product.db.tx() as c:
        user = actor(r)
        factor(c, r, user)
        return [
            dict(row)
            for row in c.execute(
                select(s.orgs.c.id, s.orgs.c.name, s.members.c.role)
                .join(s.members, s.members.c.org == s.orgs.c.id)
                .where(
                    s.members.c.user_id == user,
                    s.members.c.status == "active",
                    s.orgs.c.state == "active",
                )
            ).mappings()
        ]


@router.post("/organizations")
def create_org(r: Request, data: Name):
    with r.app.state.product.db.tx() as c:
        user = actor(r)
        factor(c, r, user)
        key = d.put(
            c,
            s.orgs,
            name=data.name,
            retention=30,
            quota=100,
            used=0,
            head="",
            seq=0,
            state="active",
        )
        d.put(
            c,
            s.members,
            org=key,
            user_id=user,
            email=r.state.account["email"],
            role="owner",
            status="active",
            origin="local",
            external="",
        )
        audit(c, key, "organization.created", key, r, user)
        return dict(id=key)


@router.get("/{org}/projects")
def projects(org: str, r: Request):
    with tx(r, org, "trace") as c:
        t = d.get(c, s.orgs, org)
        return dict(
            projects=d.rows(c, s.projects, s.projects.c.org == org, limit=None),
            usage={k: t[k] for k in ("used", "quota", "retention")},
        )


@router.post("/{org}/projects")
def project(org: str, r: Request, data: Name):
    with tx(r, org, "write") as c:
        check(not one(c, s.projects, org, name=data.name), 409, "Name already used")
        key = d.put(c, s.projects, org=org, name=data.name)
        audit(c, org, "project.created", key, r)
        return dict(id=key)


@router.post("/{org}/invitations")
def invite(org: str, r: Request, data: Invite):
    raw = secrets.token_urlsafe(32)
    with tx(r, org, "admin") as c:
        check(not one(c, s.members, org, email=data.email), 409, "Already a member")
        d.put(
            c,
            s.invites,
            hash_token(raw),
            org=org,
            email=data.email,
            role=data.role,
            expiry=d.now() + 86400,
        )
        audit(c, org, "invitation.issued", data.role, r)
    return dict(invitation=raw)


@router.post("/accept")
def accept(r: Request, data: Id):
    with r.app.state.product.db.tx() as c:
        user = actor(r)
        factor(c, r, user)
        item = d.get(c, s.invites, hash_token(data.id))
        check(
            item
            and item["expiry"] > d.now()
            and item["email"] == r.state.account["email"],
            403,
            "Invalid invitation",
        )
        org = item["org"]
        check(d.get(c, s.orgs, org)["state"] == "active")
        check(not one(c, s.members, org, email=item["email"]), 409)
        d.put(
            c,
            s.members,
            user_id=user,
            org=org,
            email=item["email"],
            role=item["role"],
            origin="local",
            external="",
            status="active",
        )
        c.execute(s.invites.delete().where(s.invites.c.id == item["id"]))
        audit(c, org, "invitation.accepted", user, r, user)
        return dict(id=org)


def revoke(c, org, user):
    c.execute(
        s.sessions.delete().where(s.sessions.c.org == org, s.sessions.c.user_id == user)
    )
    c.execute(s.keys.delete().where(s.keys.c.org == org, s.keys.c.issuer == user))


@router.post("/{org}/members")
def member(org: str, r: Request, data: Member):
    with tx(r, org, "admin") as c:
        m = scoped(c, s.members, org, id=data.id)
        check(m["role"] != "owner" and m["user_id"] != r.state.workspace_actor)
        revoke(c, org, m["user_id"])
        d.change(
            c,
            s.members,
            m["id"],
            role=data.role,
            status="active" if data.active else "inactive",
        )
        audit(
            c,
            org,
            "membership." + (data.role if data.active else "inactive"),
            m["id"],
            r,
        )
    return dict(saved=True)


@router.get("/{org}/admin")
def settings(org: str, r: Request):
    with tx(r, org, "admin") as c:
        conn = one(c, s.sso, org)
        return dict(
            members=d.rows(c, s.members, s.members.c.org == org, limit=None),
            teams=d.rows(c, s.teams, s.teams.c.org == org),
            keys=d.rows(c, s.keys, s.keys.c.org == org),
            sso=conn["settings"] if conn else None,
        )


@router.post("/{org}/teams")
def teams(org: str, r: Request, data: Team):
    with tx(r, org, "admin") as c:
        valid = set(
            c.scalars(
                select(s.members.c.id).where(
                    s.members.c.org == org, s.members.c.status == "active"
                )
            )
        )
        check(set(data.people) <= valid, 422)
        check(not one(c, s.teams, org, name=data.name), 409)
        key = d.put(c, s.teams, org=org, **data.model_dump())
        audit(c, org, "team.created", key, r)
        return dict(id=key)


@router.post("/{org}/policy")
def policy(org: str, r: Request, data: Policy):
    with tx(r, org, "own") as c:
        d.change(c, s.orgs, org, **data.model_dump())
        audit(c, org, "policy.updated", digest(data.model_dump()), r)
        return dict(saved=True)


@router.post("/{org}/keys")
def issue(org: str, r: Request, data: Key):
    with tx(r, org, "admin") as c:
        raw = "sfw_" + secrets.token_urlsafe(32)
        key = d.put(
            c,
            s.keys,
            hash_token(raw),
            org=org,
            issuer=r.state.workspace_actor,
            label=data.name,
            scopes=data.scopes,
            expiry=d.now() + data.hours * 3600,
        )
        audit(c, org, "key.issued", key[:12], r)
        return dict(token=raw)


@router.delete("/{org}/keys/{key}")
def remove_key(org: str, key: str, r: Request):
    with tx(r, org, "admin") as c:
        scoped(c, s.keys, org, id=key)
        c.execute(s.keys.delete().where(s.keys.c.org == org, s.keys.c.id == key))
        audit(c, org, "key.revoked", key[:12], r)
        return dict(revoked=True)


@router.get("/{org}/audit")
def history(
    org: str,
    r: Request,
    format: Literal["json", "csv"] = "json",
    search: str = Query("", max_length=256),
    before: int = Query(0, ge=0, le=2**63 - 1),
    limit: int | None = Query(None, ge=1, le=500),
    action: str = Query("", max_length=128),
    actor_id: str = Query("", max_length=128),
    resource: str = Query("", max_length=128),
    since: int = Query(0, ge=0, le=2**63 - 1),
):
    with tx(r, org, "audit") as c:
        tenant = d.get(c, s.orgs, org)
        end, head = tenant["seq"], tenant["head"]
    needle = search.casefold()
    columns = list(s.events.c.keys())

    def stream():
        # Snapshot the head once. Never hold the database lock while sending bytes.
        from collections import deque

        latest: deque[dict] = deque(maxlen=limit)
        cursor = count = 0
        previous = ""
        valid = True
        separator = ""
        yield csv_text([], columns) if format == "csv" else '{"events":['
        while cursor < end:
            with tx(r, org, "audit") as c:
                t = s.events
                query = (
                    select(t)
                    .where(t.c.org == org, t.c.seq > cursor, t.c.seq <= end)
                    .order_by(t.c.seq)
                    .limit(256)
                )
                page = [dict(x) for x in c.execute(query).mappings()]
            if not page:
                break
            hits = []
            for event in page:
                count += 1
                valid = valid_event(event, count, previous) and valid
                previous = event["hash"]
                cursor = event["seq"]
                if (
                    before
                    and event["seq"] >= before
                    or event["created"] < since
                    or any(
                        value and value.casefold() not in event[key].casefold()
                        for key, value in (
                            ("action", action),
                            ("actor", actor_id),
                            ("resource", resource),
                        )
                    )
                ):
                    continue
                if not needle or needle in json.dumps(event).casefold():
                    hits.append(event)
            if limit:
                latest.extend(hits)
                continue
            if not hits:
                continue
            if format == "csv":
                yield csv_text(hits, columns, header=False)
            else:
                yield separator + ",".join(json.dumps(row) for row in hits)
                separator = ","
        if latest:
            yield (
                csv_text(latest, columns, header=False)
                if format == "csv"
                else ",".join(json.dumps(row) for row in latest)
            )
        if format == "json":
            intact = valid and count == end and previous == head
            yield '],"valid":' + json.dumps(intact) + "}"

    if format == "csv":
        return StreamingResponse(
            stream(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="audit.csv"'},
        )
    return StreamingResponse(stream(), media_type="application/json")
