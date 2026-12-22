"""Host-only recovery and integrity operations. Never expose this module as a route."""

import argparse, json
from pathlib import Path
from sqlalchemy import select
from ..product import db as d
from . import schema as s
from .access import audit, revoke
from .evidence import verify_bundle, trusted, LIMIT


def recover(db, email):
    with db.tx() as c:
        user = c.scalar(select(d.users.c.id).filter_by(email=email, verified=True))
        memberships = d.rows(
            c,
            s.members,
            s.members.c.user_id == user,
            s.members.c.status == "active",
            limit=None,
        )
        if not user or not any(
            m["role"] == "owner" and m["origin"] == "local" for m in memberships
        ):
            raise ValueError("Verified local owner required")
        c.execute(s.mfa.delete().where(s.mfa.c.id == user))
        c.execute(d.tokens.delete().where(d.tokens.c.owner == user))
        c.execute(s.sessions.delete().where(s.sessions.c.user_id == user))
        for m in memberships:
            revoke(c, m["org"], user)
            audit(c, m["org"], "owner.recovery", user, actor_id="host-operator")


def main():
    p = argparse.ArgumentParser()
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("verify").add_argument("bundle", type=Path)
    actions.add_parser("recover-owner").add_argument("verified_email")
    args = p.parse_args()
    if args.action == "verify":
        if args.bundle.stat().st_size > LIMIT:
            p.error("Archive too large")
        print(json.dumps(verify_bundle(args.bundle.read_bytes(), trusted())))
    else:
        recover(d.Database(), args.verified_email.lower())


if __name__ == "__main__":
    main()
