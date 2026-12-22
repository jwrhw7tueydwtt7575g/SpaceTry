"""Single-item hosted Stripe test checkout, verified fulfillment and reversals."""

import hashlib
import hmac
import json
import os
from typing import Literal
import httpx
from pydantic import Field, BaseModel, ValidationError
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from . import db as d
from .routes import Data, Id
from .service import require, check, credit, entitled

router = APIRouter(prefix="/api/billing")


class Checkout(Data):
    item: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")
    coupon: str = Field(default="", max_length=50)


class Event(BaseModel):
    id: str = Field(min_length=1, max_length=110)
    type: str = Field(max_length=130)
    livemode: Literal[False]
    data: dict


def signed(payload, secret, timestamp):
    return hmac.new(
        secret.encode(), str(timestamp).encode() + b"." + payload, hashlib.sha256
    ).hexdigest()


def stripe(path, data, key):
    secret = os.getenv("STRIPE_SECRET_KEY", "")
    check(
        secret.startswith("sk_test_") and os.getenv("STRIPE_WEBHOOK_SECRET"),
        503,
        "Set Stripe test credentials first.",
    )
    try:
        response = httpx.post(
            "https://api.stripe.com/v1/" + path,
            data=data,
            timeout=12,
            headers={"Authorization": "Bearer " + secret, "Idempotency-Key": key},
        )
        return response.raise_for_status().json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(
            502, "Stripe test request failed. Check provider logs."
        ) from None


def reserve(c, p, owner, data):
    check(p.payment != "disabled", 503, "Checkout is disabled.")
    cfg = p.pricing
    item = data.item
    product = cfg["products"].get(item)
    if product:
        terms = dict(product, title=item)
        version = 1
    else:
        listing = d.get(c, d.listings, item)
        check(
            listing and listing["status"] == "approved" and listing["price_minor"],
            404,
            "Sale unavailable.",
        )
        check(
            listing["owner"] != owner and not entitled(c, owner, item),
            409,
            "Already licensed.",
        )
        destination = (d.get(c, d.creators, listing["owner"]) or {}).get(
            "destination", ""
        )
        check(
            p.payment == "sandbox" or destination.startswith("acct_"),
            409,
            "Creator must complete provider onboarding.",
        )
        terms = dict(
            amount=listing["price_minor"],
            title=listing["title"],
            creator=listing["owner"],
            destination=destination,
            license=listing["license"],
        )
        version = listing["version"]
    amount = terms["amount"]
    if data.coupon:
        code = d.get(c, d.coupons, data.coupon)
        check(
            code and code["expiry"] > d.now() and code["uses"] > 0,
            422,
            "Coupon expired, invalid or exhausted.",
        )
        amount = amount * (100 - code["percent"]) // 100
        d.change(c, d.coupons, data.coupon, uses=code["uses"] - 1)
    check(amount > 0, 422, "Invalid selling price.")
    fee = amount * cfg["commission_bps"] // 10000 if "creator" in terms else 0
    key = d.put(
        c,
        d.orders,
        owner=owner,
        item=item,
        amount=amount,
        currency=cfg["currency"],
        provider=p.payment,
        payment="",
        coupon=data.coupon,
        fee=fee,
        status="pending",
        terms=terms,
    )
    d.put(c, d.items, order_id=key, item=item, amount=amount, version=version)
    d.log(c, owner, "checkout", key, amount=amount)
    return d.get(c, d.orders, key)


@router.post("/checkout")
def checkout(r: Request, data: Checkout):
    p = r.app.state.product
    owner = require(r)
    with p.db.tx() as c:
        order = reserve(c, p, owner, data)
    key = order["id"]
    if p.payment == "sandbox":
        url = "/api/billing/sandbox/" + key
    else:
        check(p.origin, 503, "Set PUBLIC_ORIGIN for hosted checkout.")
        params = {
            "mode": "payment",
            "success_url": p.origin + "/?billing=return",
            "cancel_url": p.origin + "/?billing=cancel",
            "metadata[order_id]": key,
            "payment_intent_data[metadata][order_id]": key,
            "line_items[0][quantity]": "1",
            "line_items[0][price_data][unit_amount]": str(order["amount"]),
            "line_items[0][price_data][currency]": order["currency"].lower(),
            "line_items[0][price_data][product_data][name]": order["terms"]["title"],
            "invoice_creation[enabled]": "true",
        }
        if "creator" in order["terms"]:
            params["payment_intent_data[transfer_data][destination]"] = order["terms"][
                "destination"
            ]
            params["payment_intent_data[application_fee_amount]"] = str(order["fee"])
        try:
            url = stripe("checkout/sessions", params, key)["url"]
        except HTTPException:
            with p.db.tx() as c:
                release(c, d.get(c, d.orders, key))
            raise
    return dict(
        id=key,
        amount=order["amount"],
        currency=order["currency"],
        url=url,
        mode=p.payment,
    )


def release(c, order):
    if order["status"] != "pending":
        return
    d.change(c, d.orders, order["id"], status="expired")
    coupon = d.get(c, d.coupons, order["coupon"])
    if coupon:
        d.change(c, d.coupons, order["coupon"], uses=coupon["uses"] + 1)


def fulfill(c, order, obj):
    key, owner, terms = order["id"], order["owner"], order["terms"]
    check(
        obj.get("amount_total") == order["amount"]
        and str(obj.get("currency")).upper() == order["currency"]
        and obj.get("payment_status") == "paid",
        409,
        "Payment does not match the order.",
    )
    if order["status"] != "pending":
        return
    payment = obj.get("payment_intent")
    check(
        isinstance(payment, str)
        and 0 < len(payment) < 128
        and not c.scalar(select(d.orders.c.id).where(d.orders.c.payment == payment)),
        409,
        "Missing or reused payment reference.",
    )
    d.change(c, d.orders, key, status="paid", payment=payment)
    if "credits" in terms:
        credit(c, owner, terms["credits"], "Credit pack", key, True)
    elif "plan" in terms:
        end = c.scalar(
            select(d.subscriptions.c.expiry)
            .where(
                d.subscriptions.c.owner == owner,
                d.subscriptions.c.plan == terms["plan"],
                d.subscriptions.c.active,
            )
            .order_by(d.subscriptions.c.expiry.desc())
            .limit(1)
        )
        d.put(
            c,
            d.subscriptions,
            key,
            owner=owner,
            plan=terms["plan"],
            external=payment,
            expiry=max(end or 0, d.now()) + terms["days"] * 86400,
            active=True,
        )
    else:
        item = order["item"]
        grants = d.rows(c, d.grants, d.grants.c.owner == owner, d.grants.c.item == item)
        if grants:
            d.change(c, d.grants, grants[0]["id"], active=True, order_id=key)
        else:
            d.put(c, d.grants, owner=owner, item=item, active=True, order_id=key)
        d.put(
            c,
            d.payouts,
            owner=terms["creator"],
            order_id=key,
            amount=order["amount"] - order["fee"],
            status="sandbox"
            if order["provider"] == "sandbox"
            else "destination_charge",
        )
    d.log(c, owner, "paid", key)


def reverse(c, order, status):
    if order["status"] != "paid":
        return
    key, owner, terms = order["id"], order["owner"], order["terms"]
    d.change(c, d.orders, key, status=status)
    if "credits" in terms:
        credit(c, owner, -terms["credits"], status, "reverse-" + key, True)
    elif "plan" in terms:
        sub = d.get(c, d.subscriptions, key)
        d.change(c, d.subscriptions, key, active=False)
        t = d.subscriptions
        c.execute(
            t.update()
            .where(
                t.c.owner == owner,
                t.c.plan == terms["plan"],
                t.c.expiry > sub["expiry"],
                t.c.active,
            )
            .values(expiry=t.c.expiry - terms["days"] * 86400)
        )
    else:
        item = order["item"]
        other = c.scalar(
            select(d.orders.c.id).where(
                d.orders.c.item == item,
                d.orders.c.owner == owner,
                d.orders.c.status == "paid",
            )
        )
        c.execute(
            d.grants.update()
            .where(d.grants.c.owner == owner, d.grants.c.item == item)
            .values(active=bool(other), order_id=other or key)
        )
        if not other:
            c.execute(
                d.reviews.delete().where(
                    d.reviews.c.owner == owner, d.reviews.c.listing == item
                )
            )
        d.put(
            c,
            d.payouts,
            owner=terms["creator"],
            order_id=key,
            amount=order["fee"] - order["amount"],
            status=status,
        )
    d.log(c, owner, status, key)


def receive(p, payload, signature):
    secret = (
        os.getenv("STRIPE_WEBHOOK_SECRET")
        if p.payment == "stripe-test"
        else os.getenv("SANDBOX_WEBHOOK_SECRET")
    )
    check(
        p.payment != "disabled" and secret and len(secret) >= 20,
        503,
        "Webhook signing is unavailable.",
    )
    try:
        pairs = [s.split("=", 1) for s in signature.split(",")]
        stamp = int(next(v for k, v in pairs if k == "t"))
        ok = abs(d.now() - stamp) <= 300 and any(
            hmac.compare_digest(v, signed(payload, secret, stamp))
            for k, v in pairs
            if k == "v1"
        )
        check(ok, 400, "Invalid signature.")
        event = Event.model_validate_json(payload)
        obj = event.data["object"]
        if not isinstance(obj, dict):
            raise ValueError()
    except (TypeError, KeyError, ValueError, StopIteration, ValidationError):
        raise HTTPException(400, "Malformed event.") from None
    with p.db.tx() as c:
        if d.get(c, d.webhooks, event.id):
            return {"duplicate": True}
        kind = event.type
        if kind.startswith("checkout.session."):
            meta = obj.get("metadata")
            check(isinstance(meta, dict) and isinstance(meta.get("order_id"), str), 400)
            order = d.get(c, d.orders, meta["order_id"])
        elif kind in ("charge.refunded", "charge.dispute.created"):
            payment = obj.get("payment_intent")
            check(isinstance(payment, str) and payment, 400)
            order = (
                c.execute(select(d.orders).where(d.orders.c.payment == payment))
                .mappings()
                .first()
            )
        else:
            return {"ignored": True}
        check(
            order and order["provider"] == p.payment,
            409,
            "Order unavailable. Retry delivery.",
        )
        if kind in (
            "checkout.session.completed",
            "checkout.session.async_payment_succeeded",
        ):
            if obj.get("payment_status") == "paid":
                fulfill(c, order, obj)
        elif kind in (
            "checkout.session.expired",
            "checkout.session.async_payment_failed",
        ):
            release(c, order)
        elif kind == "charge.refunded":
            check(
                obj.get("amount_refunded") == order["amount"],
                409,
                "Partial refund requires manual reconciliation.",
            )
            reverse(c, order, "refunded")
        elif kind == "charge.dispute.created":
            reverse(c, order, "disputed")
        d.put(c, d.webhooks, event.id, event=kind, order_id=order["id"])
    return {"received": True}


@router.post("/webhook")
async def webhook(r: Request):
    from starlette.concurrency import run_in_threadpool

    return await run_in_threadpool(
        receive,
        r.app.state.product,
        await r.body(),
        r.headers.get("stripe-signature", ""),
    )


def sandbox_event(p, order, refund=False):
    check(p.payment == "sandbox" and order["provider"] == "sandbox", 404)
    now = d.now()
    key = order["id"]
    obj = dict(
        payment_intent=order["payment"] or "test_" + key,
        amount_total=order["amount"],
        amount_refunded=order["amount"],
        currency=order["currency"],
        metadata=dict(order_id=key),
        payment_status="paid",
    )
    raw = json.dumps(
        dict(
            id=("refund_" if refund else "paid_") + key,
            livemode=False,
            type="charge.refunded" if refund else "checkout.session.completed",
            data=dict(object=obj),
        )
    ).encode()
    signature = signed(raw, os.getenv("SANDBOX_WEBHOOK_SECRET", ""), now)
    return receive(p, raw, f"t={now},v1={signature}")


@router.get("/sandbox/{key}")
def sandbox(r: Request, key: str):
    owner = require(r)
    p = r.app.state.product
    with p.db.tx() as c:
        order = d.get(c, d.orders, key)
        check(
            p.payment == "sandbox"
            and order
            and order["owner"] == owner
            and order["provider"] == "sandbox",
            404,
        )
    from html import escape

    return HTMLResponse(f"""<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
    <link rel="icon" href="/static/mark.svg"><link rel="stylesheet" href="/static/styles.css"><title>SpaceForge test checkout</title>
    <main class="home-shell"><section class="card"><p class="kicker">Sandbox · No real money</p>
    <h1>Test checkout</h1><h3>{escape(order["terms"]["title"])}</h3>
    <form method="post"><button class="primary">Confirm test payment · {escape(order["currency"])} {order["amount"] / 100:.2f}</button></form>
    <a href="/">Cancel</a></section></main>""")


@router.post("/sandbox/{key}")
def sandbox_payment(r: Request, key: str):
    from fastapi.responses import RedirectResponse

    owner = require(r)
    p = r.app.state.product
    with p.db.tx() as c:
        order = d.get(c, d.orders, key)
    check(order and order["owner"] == owner, 404)
    sandbox_event(p, order)
    return RedirectResponse("/?billing=return", 303)


@router.post("/refund")
def refund(r: Request, data: Id):
    owner = require(r, "admin")
    p = r.app.state.product
    with p.db.tx() as c:
        order = d.get(c, d.orders, data.id)
        check(
            order and order["status"] == "paid" and order["provider"] == p.payment,
            409,
            "Refund unavailable.",
        )
        d.log(c, owner, "refund_requested", data.id)
    if p.payment == "sandbox":
        return sandbox_event(p, order, True)
    payload = {"payment_intent": order["payment"]}
    if "creator" in order["terms"]:
        payload.update(reverse_transfer="true", refund_application_fee="true")
    stripe("refunds", payload, "refund-" + data.id)
    return {"requested": True}


@router.get("/receipt/{key}")
def receipt(r: Request, key: str):
    owner = require(r)
    with r.app.state.product.db.tx() as c:
        order = d.get(c, d.orders, key)
        check(order and order["owner"] == owner and order["payment"], 404)
        return dict(
            order_id=key,
            mode=order["provider"],
            created=order["created"],
            currency=order["currency"],
            amount_minor=order["amount"],
            item=order["terms"]["title"],
            status=order["status"],
            provider_reference=order["payment"],
        )
