import json
import secrets
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func
from spaceforge_mvp.web.server import create_app
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.product import db as d, campaign
from spaceforge_mvp.product.billing import signed
from spaceforge_mvp.product.service import Product, balance, plan


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    secret = secrets.token_hex(32)
    monkeypatch.setenv("PAYMENT_MODE", "sandbox")
    monkeypatch.setenv("SANDBOX_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("MAIL_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setenv("MISSION_TRAIN_PACE", "0")
    monkeypatch.setenv("SPACEFORGE_CLOUD", "0")
    app = create_app(
        SessionManager(tmp_path / "runs"), Product(d.Database("sqlite://"))
    )
    app.secret = secret
    app.outbox = tmp_path / "outbox"
    return app


def client(app, role="user"):
    api = TestClient(app)
    credentials = dict(email=role + "@example.test", password=secrets.token_hex(12))
    assert api.post("/api/auth/register", json=credentials).is_success
    assert api.post("/api/auth/login", json=credentials).status_code == 403
    msg = next(
        json.loads(f.read_text())
        for f in app.outbox.iterdir()
        if json.loads(f.read_text())["email"] == credentials["email"]
    )
    assert api.post("/api/auth/verify", json={"token": msg["token"]}).is_success
    assert api.post("/api/auth/verify", json={"token": msg["token"]}).status_code == 400
    assert api.post("/api/auth/login", json=credentials).is_success
    api.owner = api.get("/api/me").json()["account"]["id"]
    if role == "admin":
        with app.state.product.db.tx() as c:
            d.change(c, d.users, api.owner, role=role)
    if role == "creator":
        assert api.post(
            "/api/creator", json={"body": "I design landing challenges."}
        ).is_success
    return api


def success(r):
    assert r.is_success, r.text[:500]
    return r.json()


def webhook(hub, api, order, amount, event_id="evt_1", stamp=None):
    payload = json.dumps(
        dict(
            id=event_id,
            livemode=False,
            type="checkout.session.completed",
            data=dict(
                object=dict(
                    metadata={"order_id": order["id"]},
                    amount_total=amount,
                    currency="inr",
                    payment_intent="pi_" + order["id"],
                    payment_status="paid",
                )
            ),
        )
    ).encode()
    stamp = stamp or d.now()
    sig = signed(payload, hub.secret, stamp)
    return api.post(
        "/api/billing/webhook",
        content=payload,
        headers={"Stripe-Signature": f"t={stamp},v1={sig}"},
    )


def test_auth_reset_and_origin(hub):
    a = client(hub)
    assert a.get("/api/admin").status_code == 403
    assert (
        a.post(
            "/api/auth/logout", headers={"origin": "https://other.invalid"}
        ).status_code
        == 403
    )
    profile = success(a.get("/api/me/export"))["profile"]
    assert "password" not in profile
    success(a.post("/api/auth/forgot", json={"email": profile["email"]}))
    msg = next(
        json.loads(f.read_text())
        for f in hub.outbox.iterdir()
        if json.loads(f.read_text())["purpose"] == "reset"
    )
    pw = secrets.token_hex(12)
    success(a.post("/api/auth/reset", json=dict(token=msg["token"], password=pw)))
    assert a.get("/api/library").status_code == 401
    success(a.post("/api/auth/login", json=dict(email=profile["email"], password=pw)))
    success(a.post("/api/me/delete", json={"id": profile["id"]}))
    assert a.get("/api/library").status_code == 401


def test_listing_order_signature_access_revision_refund(hub):
    seller, admin, buyer = (client(hub, k) for k in ("creator", "admin", "buyer"))
    data = dict(
        kind="mission",
        title="Lunar landing",
        description="Guide a lander to the surface.",
        specs=[dict(goal_type="landing", target="moon")],
        price_minor=10000,
    )
    assert buyer.post("/api/listings", json=data).status_code == 403
    assert (
        seller.post(
            "/api/listings", json={**data, "specs": [{"mods": {"thrust_mult": 1.3}}]}
        ).status_code
        == 422
    )
    item = success(seller.post("/api/listings", json=data))
    key = item["id"]
    path = "/api/listings/" + key
    assert not success(buyer.get("/api/listings"))["listings"]
    assert (
        seller.post(
            "/api/admin/listings/" + key, json={"action": "approve"}
        ).status_code
        == 403
    )
    success(admin.post("/api/admin/listings/" + key, json={"action": "approve"}))
    assert buyer.get(path + "/asset").status_code == 403
    assert "physics_spec" not in success(buyer.get(path))
    assert (
        buyer.post(path + "/reviews", json=dict(rating=5, body="test")).status_code
        == 403
    )
    success(
        admin.post(
            "/api/admin/coupons",
            json=dict(id="LAUNCH", percent=20, expiry=d.now() + 100, uses=1),
        )
    )
    assert (
        buyer.post(
            "/api/billing/checkout", json=dict(item=key, price_minor=1)
        ).status_code
        == 422
    )
    order = success(
        buyer.post("/api/billing/checkout", json=dict(item=key, coupon="LAUNCH"))
    )
    assert order["amount"] == 8000
    assert (
        buyer.post(
            "/api/billing/checkout", json=dict(item=key, coupon="LAUNCH")
        ).status_code
        == 422
    )
    assert buyer.post("/api/billing/webhook", content=b"{}").status_code == 400
    assert webhook(hub, buyer, order, 8000, stamp=d.now() - 310).status_code == 400
    assert webhook(hub, buyer, order, 10).status_code == 409
    assert success(webhook(hub, buyer, order, 8000))["received"]
    assert success(webhook(hub, buyer, order, 8000))["duplicate"]
    success(webhook(hub, buyer, order, 8000, "evt2"))
    assert len(success(seller.get("/api/library"))["payouts"]) == 1
    assert success(seller.get("/api/library"))["payouts"][0]["amount"] == 6000
    success(buyer.post(path + "/reviews", json=dict(rating=4, body="Reviewed")))
    success(
        seller.post(
            "/api/listings", json={**data, "previous": key, "title": "Lunar descent"}
        )
    )
    assert success(buyer.get(path + "/asset"))["version"] == 1
    success(admin.post("/api/admin/listings/" + key, json={"action": "approve"}))
    assert success(buyer.get(path + "/asset"))["version"] == 2
    assert seller.get("/api/billing/receipt/" + order["id"]).status_code == 404
    # Purchased license persists through moderation takedown; only refund or
    # dispute reverses the entitlement and revokes access.
    success(
        admin.post(
            path.replace("/api/listings/", "/api/admin/listings/"),
            json={"action": "takedown", "reason": "Policy review"},
        )
    )
    assert buyer.get(path).status_code == 404
    assert success(buyer.get(path + "/asset"))["version"] == 2
    assert any(x["id"] == key for x in success(buyer.get("/api/library"))["items"])
    success(admin.post("/api/billing/refund", json=dict(id=order["id"])))
    assert buyer.get(path + "/asset").status_code == 403
    assert not any(x["id"] == key for x in success(buyer.get("/api/library"))["items"])
    with hub.state.product.db.tx() as c:
        assert not d.rows(
            c,
            d.reviews,
            d.reviews.c.owner == buyer.owner,
            d.reviews.c.listing == key,
        )
    assert sum(x["amount"] for x in success(seller.get("/api/library"))["payouts"]) == 0


def test_plan_meter_refund_ledger(hub):
    a = client(hub, "admin")
    p = hub.state.product
    assert a.post("/api/me/key").status_code == 403
    for item in ["studio-month", "credits-100"]:
        order = success(a.post("/api/billing/checkout", json={"item": item}))
        success(webhook(hub, a, order, order["amount"], item))
    assert success(a.get("/api/me"))["plan"] == "studio"
    key = success(a.post("/api/me/key"))["api_key"]
    headers = {"Authorization": "Bearer " + key}
    assert a.post("/api/me/key", headers=headers).status_code == 403
    assert a.post("/api/me/delete", headers=headers, json={"id": a.owner}).status_code == 403
    with p.db.tx() as c:
        assert balance(c, a.owner) == 100
        p.meter(c, a.owner, "hd_video", 2, True)
        assert balance(c, a.owner) == 90
    success(a.post("/api/billing/refund", json=dict(id=order["id"])))
    with p.db.tx() as c:
        assert (
            balance(c, a.owner) == -10 == c.scalar(select(func.sum(d.ledger.c.delta)))
        )
        assert plan(c, a.owner) == "studio"


def test_verified_progress_ownership_and_determinism(hub):
    a = client(hub)
    guest = TestClient(hub)
    mission = campaign.catalog(campaign.today())["dock"]
    snap = success(
        a.post("/api/sessions", json={"spec": mission["spec"], "challenge": "dock"})
    )
    key = snap["id"]
    session = hub.state.manager.get(key)
    session._thread.join(35)
    assert session.status == "complete"
    path = "/api/sessions/" + key
    assert (
        guest.get(path).status_code == 404
        and not success(guest.get("/api/sessions"))["sessions"]
    )
    assert guest.get(path + "/videos").status_code == 404
    with pytest.raises(Exception) as ex:
        with guest.websocket_connect(path + "/stream"):
            pass
    assert getattr(ex.value, "code", None) == 4404
    assert guest.post("/api/models/" + key + "/replay", json={}).status_code == 404
    first = campaign.verify(session)
    assert first == campaign.verify(session)
    model = session.session_dir() / "model.json"
    saved = model.read_text()
    changed = json.loads(saved)
    changed["params"][0] += 0.1
    model.write_text(json.dumps(changed))
    assert a.post(path + "/claim").status_code == 409
    model.write_text(saved)
    assert success(a.post(path + "/claim"))["earned"] > 0
    assert success(a.post(path + "/claim"))["earned"] == 0
    entries = success(a.get("/api/leaderboard"))["entries"]
    assert len(entries) == int(first["success"])
    if entries:
        assert entries[0]["score"] == round(first["reward"] * 1000)


def test_export_complete_and_deletion_policy(hub):
    a = client(hub)
    owner = a.owner
    order = success(a.post("/api/billing/checkout", json={"item": "credits-100"}))
    success(webhook(hub, a, order, order["amount"], "evt-export"))
    with hub.state.product.db.tx() as c:
        hub.state.product.meter(c, owner, "hd_video", 1, True)
    exported = success(a.get("/api/me/export"))
    for key in (
        "profile",
        "progress",
        "retention",
        "orders",
        "order_items",
        "entitlements",
        "subscriptions",
        "credit_ledger",
        "usage_events",
        "usage_credits",
        "audit_logs",
        "videos",
        "achievements",
        "followers",
        "moderation_reports",
    ):
        assert key in exported, key
    assert exported["usage_credits"][0]["balance"] == 95
    assert exported["orders"] and exported["order_items"]
    assert exported["retention"]["note"]
    assert "password" not in exported["profile"]
    assert "$2b$" not in json.dumps(exported)

    success(a.post("/api/me/delete", json={"id": owner}))
    with hub.state.product.db.tx() as c:
        assert not d.get(c, d.users, owner)
        assert not d.rows(c, d.runs, d.runs.c.owner == owner)
        assert not d.rows(c, d.tokens, d.tokens.c.owner == owner)
        # Retained financial/payout/credit and audit records are pseudonymous.
        assert d.rows(c, d.orders, d.orders.c.owner == owner)
        assert d.rows(c, d.ledger, d.ledger.c.owner == owner)
        assert d.get(c, d.credits, owner)
        assert d.rows(c, d.audit, d.audit.c.owner == owner)
        retained = d.rows(c, d.orders, d.orders.c.owner == owner)[0]
        assert retained["owner"] == owner
        assert "@example.test" not in json.dumps(retained)


def test_smtp_delivery_adapter_and_fallback(tmp_path, monkeypatch):
    calls = []
    fail = {"send": False}

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port))

        def ehlo(self):
            return None

        def starttls(self, context):
            return None

        def login(self, user, password):
            calls.append(("login", user))

        def send_message(self, message):
            if fail["send"]:
                raise OSError("smtp down")
            calls.append(("send", message["To"], message["Subject"], message.get_content()))

        def quit(self):
            return None

    from spaceforge_mvp.product import mail

    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSMTP)
    for k, v in {
        "SPACEFORGE_CLOUD": "0",
        "PAYMENT_MODE": "disabled",
        "MISSION_TRAIN_PACE": "0",
        "SMTP_HOST": "smtp.example.test",
        "SMTP_PORT": "2525",
        "SMTP_FROM": "no-reply@example.test",
        "MAIL_TRANSPORT": "smtp",
        "MAIL_FAILURE_FALLBACK": "0",
        "MAIL_OUTBOX": str(tmp_path / "outbox"),
    }.items():
        monkeypatch.setenv(k, v)
    app = create_app(SessionManager(tmp_path / "runs"), Product(d.Database("sqlite://")))
    api = TestClient(app)
    credentials = dict(email="smtp@example.test", password=secrets.token_hex(12))
    assert api.post("/api/auth/register", json=credentials).is_success
    sent = [c for c in calls if c[0] == "send"]
    assert len(sent) == 1 and sent[0][1] == credentials["email"]
    assert "verify" in sent[0][2].lower()
    assert not (tmp_path / "outbox").exists() or not list((tmp_path / "outbox").iterdir())

    fail["send"] = True
    for address in (credentials["email"], "missing@example.test"):
        response = api.post("/api/auth/forgot", json={"email": address})
        assert response.status_code == 200 and response.json() == {"requested": True}
    retry = dict(credentials, email="retry@example.test")
    assert api.post("/api/auth/register", json=retry).status_code == 503
    fail["send"] = False
    assert api.post("/api/auth/register", json=retry).is_success
    fail["send"] = True
    delivery = dict(email="again@example.test", purpose="reset", token="x", expires=d.now())
    from spaceforge_mvp.product.mail import DeliveryError, deliver_code

    with pytest.raises(DeliveryError):
        deliver_code(*delivery.values())
    monkeypatch.setenv("MAIL_FAILURE_FALLBACK", "1")
    assert deliver_code(*delivery.values()) == "outbox"
    assert (tmp_path / "outbox").is_dir() and list((tmp_path / "outbox").iterdir())


def test_cloud_mode_requires_account_for_hosted_cpu_routes(tmp_path):
    app = create_app(SessionManager(tmp_path / "runs"))
    app.state.product.cloud = True
    api = TestClient(app)
    assert api.post("/api/preview", json={"spec": {"goal_type": "docking"}}).status_code == 401
    assert (
        api.post("/api/vision/detect", json={"image_base64": "AAAA"}).status_code == 401
    )


def test_paid_listing_withdrawal_policy_privacy_and_delete_resilience(hub):
    seller, admin, buyer = (client(hub, k) for k in ("creator", "admin", "buyer"))
    listing = success(
        seller.post(
            "/api/listings",
            json=dict(
                kind="mission",
                title="Persistent orbit",
                description="Paid mission to verify post-takedown access policy.",
                specs=[dict(goal_type="landing", target="moon")],
                price_minor=5000,
            ),
        )
    )["id"]
    success(admin.post(f"/api/admin/listings/{listing}", json={"action": "approve"}))
    success(admin.post(f"/api/admin/listings/{listing}", json={"action": "feature"}))
    order = success(buyer.post("/api/billing/checkout", json={"item": listing}))
    success(webhook(hub, buyer, order, order["amount"], "evt-persist"))

    # Buyer files a moderation report; creator export must not disclose reporter ID.
    success(
        buyer.post(
            f"/api/listings/{listing}/report",
            json={"body": "Checking privacy handling of reporter metadata."},
        )
    )
    seller_export = success(seller.get("/api/me/export"))
    creator_reports = [
        r for r in seller_export["moderation_reports"] if r["listing"] == listing
    ]
    assert creator_reports and all("owner" not in r for r in creator_reports)

    # Takedown removes public visibility, but paid entitlement persists until refund.
    success(
        admin.post(
            f"/api/admin/listings/{listing}",
            json={"action": "takedown", "reason": "Policy review"},
        )
    )
    assert buyer.get(f"/api/listings/{listing}/asset").status_code == 200
    lib_ids = [x["id"] for x in success(buyer.get("/api/library"))["items"]]
    assert listing in lib_ids

    # Refund revokes entitlement and blocks asset access.
    success(admin.post("/api/billing/refund", json={"id": order["id"]}))
    assert buyer.get(f"/api/listings/{listing}/asset").status_code == 403

    # Account deletion tolerates a missing run directory and unfeatures/withdraws pending drafts.
    with hub.state.product.db.tx() as c:
        d.put(
            c,
            d.runs,
            "missing-run-dir-01",
            owner=seller.owner,
            spec_hash="0" * 64,
            listing="",
            challenge="",
        )
        d.change(c, d.listings, listing, status="approved", featured=True)
    draft_id = success(
        seller.post(
            "/api/listings",
            json=dict(
                kind="mission",
                title="Pending draft",
                description="Draft awaiting review when creator closes account.",
                specs=[dict(goal_type="landing", target="moon")],
                price_minor=0,
            ),
        )
    )["id"]
    success(seller.post("/api/me/delete", json={"id": seller.owner}))
    with hub.state.product.db.tx() as c:
        assert d.get(c, d.listings, listing)["featured"] is False
        assert d.get(c, d.listings, listing)["status"] == "withdrawn"
        vers = d.rows(c, d.versions, d.versions.c.listing == draft_id, limit=None)
        assert vers and vers[0]["snapshot"]["status"] == "withdrawn"
