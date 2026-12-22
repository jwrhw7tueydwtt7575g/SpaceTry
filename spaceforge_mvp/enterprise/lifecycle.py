"""Explicit tenant closure and scheduled removal of expired payloads."""

import json
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from ..product import db as d
from ..product.routes import Id
from . import schema as s
from .access import PREFIX, tx, check, audit
from .evidence import remove

router = APIRouter(prefix=PREFIX)


@router.get("/{org}/export")
def export(org: str, r: Request):
    with tx(r, org, "own") as c:
        audit(c, org, "workspace.export", org, r)

    def lines():
        for t in (
            s.members,
            s.projects,
            s.teams,
            s.records,
            s.jobs,
            s.artifacts,
            s.events,
        ):
            previous = ""
            while True:
                with tx(r, org, "own") as c:
                    q = (
                        select(t)
                        .where(t.c.org == org, t.c.id > previous)
                        .order_by(t.c.id)
                        .limit(16)
                    )
                    if t in (s.jobs, s.artifacts):
                        q = q.where(t.c.expires > d.now())
                    rows = list(c.execute(q).mappings())
                if not rows:
                    break
                for x in rows:
                    previous = x["id"]
                    yield (
                        json.dumps({"table": t.name, "row": dict(x)}, allow_nan=False)
                        + "\n"
                    )

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="workspace.ndjson"'},
    )


@router.post("/{org}/close")
def close(org: str, r: Request, data: Id):
    check(data.id == org, 422, "Confirm the workspace ID")
    with tx(r, org, "own") as c:
        check(
            not c.scalar(
                select(s.jobs.c.id).where(
                    s.jobs.c.org == org, s.jobs.c.state == "running"
                )
            ),
            409,
            "Cancel active campaigns first",
        )
        audit(c, org, "workspace.closed", org, r)
        d.change(c, s.orgs, org, state="closing", name="Closed")
        for t in (
            s.teams,
            s.sso,
            s.members,
            s.invites,
            s.keys,
            s.sessions,
            s.projects,
            s.challenges,
        ):
            c.execute(t.delete().where(t.c.org == org))
        c.execute(
            s.jobs.update().where(s.jobs.c.org == org).values(state="closed", expires=0)
        )
    return dict(state="closing")


def sweep(db, queue=None):
    with db.tx() as c:
        closing = list(
            c.scalars(select(s.orgs.c.id).where(s.orgs.c.state == "closing"))
        )
        ids = list(
            c.scalars(select(s.jobs.c.id).where(s.jobs.c.expires <= d.now()).limit(64))
        )
        items = d.rows(c, s.artifacts, s.artifacts.c.job.in_(ids), limit=None)
    for row in items:
        remove(queue, row)
    with db.tx() as c:
        for row in items:
            audit(c, row["org"], "evidence.expired", row["id"], actor_id="retention")
        c.execute(
            s.jobs.delete().where(s.jobs.c.id.in_(ids), s.jobs.c.expires <= d.now())
        )
        for org in closing:
            if not c.scalar(select(s.jobs.c.id).where(s.jobs.c.org == org)):
                c.execute(s.records.delete().where(s.records.c.org == org))
                d.change(c, s.orgs, org, state="closed")
                audit(c, org, "workspace.purged", org, actor_id="retention")
        for t in (s.sessions, s.invites, s.keys, s.challenges):
            c.execute(t.delete().where(t.c.expiry <= d.now()))
    return len(ids)


def detach(c, user):
    from .access import revoke

    rows = d.rows(c, s.members, s.members.c.user_id == user, limit=None)
    check(
        not any(x["role"] == "owner" for x in rows),
        409,
        "Export and close owned workspaces before deleting this account.",
    )
    for x in rows:
        revoke(c, x["org"], user)
        audit(c, x["org"], "account.removed", user, actor_id=user)
    c.execute(s.members.delete().where(s.members.c.user_id == user))
    c.execute(s.mfa.delete().where(s.mfa.c.id == user))
    c.execute(s.sessions.delete().where(s.sessions.c.user_id == user))
