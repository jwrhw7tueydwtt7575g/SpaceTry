"""Operator-only commands. Never expose these privileges over HTTP."""

import argparse
import json
import os
import re
from pathlib import Path
from . import campaign, db as d
from .routes import by_email
from .commerce import Listing, prepare, submit
from .service import Product


def seed(product):
    for key, mission in campaign.catalog(campaign.today()).items():
        if mission["group"] in ("Weekly", "Daily"):
            continue
        data = Listing(
            kind="challenge",
            title=mission["name"],
            description=mission["spec"]["prompt"]
            + " · Train 24 attempts with this fixed flight plan.",
            category=mission["group"],
            specs=[mission["spec"]],
        )
        prepared = prepare(data)
        with product.db.tx() as c:
            if not d.rows(
                c,
                d.listings,
                d.listings.c.owner == "official",
                d.listings.c.title == data.title,
            ):
                submit(c, "official", data, prepared, product.pricing, official=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["seed", "admin", "connect", "mail"])
    parser.add_argument("email", nargs="?")
    parser.add_argument("--account")
    args = parser.parse_args()
    if args.task == "mail":
        root = Path(os.getenv("MAIL_OUTBOX", "runs/outbox"))
        target = (args.email or "").strip().casefold()
        for path in sorted(
            root.glob("*"), key=lambda f: f.stat().st_mtime, reverse=True
        ):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                msg = json.loads(path.read_text(encoding="utf8"))
            except (OSError, ValueError):
                continue
            if (
                isinstance(msg, dict)
                and msg.get("email") == target
                and msg.get("expires", 0) > d.now()
            ):
                print(msg["purpose"], msg["token"])
                return
        raise SystemExit("No unexpired delivery for that address")
    p = Product()
    if args.task == "seed":
        return seed(p)
    with p.db.tx() as c:
        user = by_email(c, (args.email or "").strip().casefold())
        if not user or not user["verified"]:
            raise SystemExit("Verify the account first")
        if args.task == "admin":
            d.change(c, d.users, user["id"], role="admin")
        else:
            if not d.get(c, d.creators, user["id"]) or not re.fullmatch(
                r"acct_[A-Za-z0-9]+", args.account or ""
            ):
                raise SystemExit("Use a creator and the verified Stripe account ID")
            d.change(c, d.creators, user["id"], destination=args.account)
        d.log(c, "operator", args.task, user["id"])


if __name__ == "__main__":
    main()
