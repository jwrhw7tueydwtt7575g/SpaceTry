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
    success(admin.post("/api/billing/refund", json=dict(id=order["id"])))
    assert not success(buyer.get(path))["reviews"]
    assert buyer.get(path + "/asset").status_code == 403
    assert sum(x["amount"] for x in success(seller.get("/api/library"))["payouts"]) == 0


def test_plan_meter_refund_ledger(hub):
    a = client(hub, "admin")
    p = hub.state.product
    assert a.post("/api/me/key").status_code == 403
    for item in ["studio-month", "credits-100"]:
        order = success(a.post("/api/billing/checkout", json={"item": item}))
        success(webhook(hub, a, order, order["amount"], item))
    assert success(a.get("/api/me"))["plan"] == "studio"
    assert success(a.post("/api/me/key"))["api_key"]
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
