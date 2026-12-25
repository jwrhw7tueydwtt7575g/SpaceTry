import copy
import time
import pytest
from sqlalchemy.exc import IntegrityError
from fastapi.testclient import TestClient
from spaceforge_mvp.web.server import create_app
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.product import db as d
from spaceforge_mvp.product.service import token, COOKIE
from spaceforge_mvp.enterprise import schema as s
from spaceforge_mvp.enterprise.access import PREFIX, verify


@pytest.fixture
def bench(tmp_path, monkeypatch):
    for k, v in {
        "SPACEFORGE_ENTERPRISE": "1",
        "ENTERPRISE_DIR": str(tmp_path / "files"),
        "SPACEFORGE_CLOUD": "0",
        "PUBLIC_ORIGIN": "",
    }.items():
        monkeypatch.setenv(k, v)
    app = create_app(SessionManager(tmp_path / "personal"))

    def client(name=None):
        api = TestClient(app, base_url="http://testserver" + PREFIX + "/")
        if name:
            with app.state.product.db.tx() as c:
                d.put(
                    c,
                    d.users,
                    name,
                    email=name + "@example.test",
                    password="",
                    name=name,
                    role="user",
                    verified=True,
                    settings={},
                )
                api.cookies.set(COOKIE, token(c, name, "session", 600))
        return api

    a = client("chief")
    org = ok(a.post("organizations", json=dict(name="Alpha")))["id"]
    project = ok(a.post(org + "/projects", json=dict(name="A")))["id"]
    yield app, client, a, org, org + "/projects/" + project
    if hasattr(app.state, "workbench"):
        app.state.workbench.close()


def ok(res):
    assert res.is_success, (res.status_code, res.text[:200])
    return res.json()


def join(a, b, org, name, role):
    raw = ok(
        a.post(
            org + "/invitations", json={"email": name + "@example.test", "role": role}
        )
    )["invitation"]
    ok(b.post("accept", json={"id": raw}))
    assert b.post("accept", json={"id": raw}).status_code == 403


def test_boundary(bench):
    app, client, a, org, path = bench
    outsider = client("other")
    assert outsider.get(org + "/projects").status_code == 404
    assert client().get(org + "/audit").status_code == 401
    assert (
        a.post(
            org + "/projects",
            json={"name": "No"},
            headers={"origin": "https://other.test"},
        ).status_code
        == 403
    )
    for i, role in enumerate(["viewer", "analyst", "engineer", "auditor", "admin"]):
        name = "user" + str(i)
        b = client(name)
        join(a, b, org, name, role)
        assert b.get(org + "/audit").is_success == (role in ["auditor", "admin"])
        assert b.get(org + "/admin").is_success == (role == "admin")
        assert b.post(org + "/projects", json={"name": name}).is_success == (
            role in ["engineer", "admin"]
        )
        assert (
            b.post(org + "/policy", json={"retention": 7, "quota": 2}).status_code
            == 403
        )
    rows = ok(a.get(org + "/audit"))
    assert rows["valid"]
    with app.state.product.db.tx() as c:
        tenant = d.get(c, s.orgs, org)
        changed = copy.deepcopy(rows["events"])
        changed[0]["resource"] = "tampered"
        assert not verify(changed, tenant) and not verify(changed[:-1], tenant)
        with pytest.raises(IntegrityError):
            c.execute(s.events.delete())
    raw = ok(a.post(org + "/keys", json=dict(name="read", scopes=["trace"], hours=2)))[
        "token"
    ]
    k = client()
    k.headers["authorization"] = "Bearer " + raw
    assert (
        k.get(org + "/projects").is_success and k.get(org + "/audit").status_code == 403
    )
    key = ok(a.get(org + "/admin"))["keys"][0]["id"]
    assert raw not in a.get(org + "/audit").text
    with app.state.product.db.tx() as c:
        d.change(c, s.keys, key, expiry=0)
    assert k.get(org + "/projects").status_code == 401
    ok(a.delete(org + "/keys/" + key))


def test_factor(bench, monkeypatch):
    pyotp = pytest.importorskip("pyotp")
    from cryptography.fernet import Fernet

    app, client, a, org, path = bench
    monkeypatch.setenv("ENTERPRISE_MFA_KEY", Fernet.generate_key().decode())
    secret = ok(a.post("mfa/enroll"))["secret"]
    data = dict(code=pyotp.TOTP(secret).now())
    ok(a.post("mfa/confirm", json=data))
    assert a.post("mfa/confirm", json=data).status_code == 403
    ok(a.get(org + "/admin"))
    b = client()
    with app.state.product.db.tx() as c:
        b.cookies.set(COOKIE, token(c, "chief", "session", 600))
    assert b.get("organizations").status_code == 403
    assert b.get("sessions").status_code == 403
    key = next(x for x in ok(a.get("sessions")) if not x["current"])["id"]
    ok(a.delete("sessions/" + key))
    assert b.get("organizations").status_code == 401


@pytest.mark.parametrize("protocol", ["oidc", "saml"])
def test_sso(bench, monkeypatch, protocol):
    import base64
    import json
    from datetime import datetime, timedelta, timezone

    signxml = pytest.importorskip("signxml")
    import jwt
    from cryptography.hazmat.primitives import hashes, serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography import x509
    from lxml import etree
    from spaceforge_mvp.enterprise.identity import URN

    app, client, a, org, path = bench
    start = datetime.now(timezone.utc) - timedelta(seconds=1)
    end = start + timedelta(minutes=3)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "test")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(start)
        .not_valid_after(end)
        .sign(key, hashes.SHA256())
        .public_bytes(ser.Encoding.PEM)
    )
    pem = (
        cert
        if protocol == "saml"
        else key.public_key().public_bytes(
            ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo
        )
    )
    data = dict(
        protocol=protocol,
        public_key=pem.decode(),
        issuer="test",
        domain="example.test",
        audience="studio",
        jit=True,
        mapping={"reviewers": "auditor"},
    )
    assert a.post(org + "/sso", json=data).status_code == 403
    monkeypatch.setenv("ENTERPRISE_DOMAINS", json.dumps({org: "example.test"}))
    ok(a.post(org + "/sso", json=data))
    api = client()
    api.headers["authorization"] = (
        "Bearer "
        + ok(
            a.post(org + "/keys", json=dict(name="directory", scopes=["scim"], hours=1))
        )["token"]
    )
    base = org + "/scim/v2/Users"
    m = ok(
        api.post(
            base,
            json=dict(schemas=[URN], userName="ext@example.test", externalId="ext"),
        )
    )
    assert ok(api.get(base))["totalResults"] == 1
    assert ok(api.get(base + "?startIndex=2&count=10"))["itemsPerPage"] == 0
    assert ok(api.get(base + "?count=0"))["Resources"] == []
    assert api.get(base + "?count=201").status_code == 422
    assert api.get(org + "/projects").status_code == 403
    b = client()

    def exchange(user):
        nonce = ok(b.post(org + "/sso/challenge"))["nonce"]
        if protocol == "oidc":
            value = jwt.encode(
                dict(
                    iss="test",
                    sub=user,
                    aud="studio",
                    iat=start,
                    exp=end,
                    email=user + "@example.test",
                    email_verified=True,
                    nonce=nonce,
                    groups=["reviewers"],
                ),
                key,
                "RS256",
            )
        else:
            text = f"""<Assertion xmlns="urn:oasis:names:tc:SAML:2.0:assertion" Version="2.0" ID="_abc" IssueInstant="{start.isoformat()}"><Issuer>test</Issuer><Subject><NameID>{user}</NameID><SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer"><SubjectConfirmationData Recipient="http://testserver{PREFIX}/{org}/sso/exchange" InResponseTo="{nonce}" NotOnOrAfter="{end.isoformat()}"/></SubjectConfirmation></Subject><Conditions NotBefore="{start.isoformat()}" NotOnOrAfter="{end.isoformat()}"><AudienceRestriction><Audience>studio</Audience></AudienceRestriction></Conditions><AuthnStatement AuthnInstant="{start.isoformat()}"/><AttributeStatement><Attribute Name="email"><AttributeValue>{user}@example.test</AttributeValue></Attribute><Attribute Name="groups"><AttributeValue>reviewers</AttributeValue></Attribute></AttributeStatement></Assertion>"""
            value = base64.b64encode(
                etree.tostring(
                    signxml.XMLSigner().sign(
                        etree.fromstring(text),
                        key=key,
                        cert=cert,
                        reference_uri="#_abc",
                    )
                )
            ).decode()
        return b.post(org + "/sso/exchange", json=dict(assertion=value, nonce=nonce))

    first = exchange("ext")
    ok(first)
    assert b.send(first.request).status_code == 404
    ok(b.get(org + "/projects"))
    assert api.delete(base + "/" + m["id"]).status_code == 204
    assert b.get(org + "/projects").status_code == 401
    assert exchange("ext").status_code == 403
    ok(exchange("jit"))
    ok(b.get(org + "/audit"))
    assert b.get(org + "/admin").status_code == 403
    assert exchange("chief").status_code == 403
    ok(a.post(org + "/sso", json=dict(data, mapping={})))
    assert b.get(org + "/audit").status_code == 401
    ok(exchange("jit"))
    assert b.get(org + "/audit").status_code == 403
    assert ok(b.get("organizations"))[0]["role"] == "viewer"
    assert "sso.role.viewer" in a.get(org + "/audit").text


def definitions(a, path):
    for kind, records in dict(
        requirements=[
            dict(
                key="R1",
                title="Battery",
                scenario="LEO",
                metric="min_battery_wh",
                op=">=",
                threshold=1,
            )
        ],
        scenarios=[
            dict(
                key="LEO",
                title="Coast",
                config=dict(
                    duration=2, step=1, samples=2, dispersions={"speed_mps": 1}
                ),
            )
        ],
        hazards=[
            dict(
                key="H1",
                title="Loss",
                cause="Cut",
                effect="Safe",
                severity=5,
                likelihood=2,
                detection=3,
                requirements=["R1"],
            )
        ],
    ).items():
        ok(a.post(path + "/records/" + kind, json={"data": records}))
    return ok(a.post(path + "/baselines", json={"name": "v1"}))["id"]


def test_records(bench):
    app, client, a, org, path = bench
    definitions(a, path)
    b = client("visitor")
    assert b.get(path + "/matrix").status_code == 404
    join(a, b, org, "visitor", "auditor")
    for kind in ["requirements", "scenarios", "hazards"]:
        url = path + "/records/" + kind
        rows = ok(a.get(url))
        assert a.post(url, json={"data": rows}).status_code == 409
        assert a.post(url, json={"data": rows + rows}).status_code == 422
        assert b.post(url, json={"data": rows, "revise": True}).status_code == 403
        ok(
            a.post(
                url,
                json={
                    "data": a.get(url + "?format=csv").text,
                    "format": "csv",
                    "revise": True,
                },
            )
        )
        assert rows == ok(a.get(url)) and len(ok(a.get(url + "?history=true"))) == 2
    m = ok(b.get(path + "/matrix"))
    assert m["hazards"][0]["rpn"] == 30 and m["rows"][0]["status"] == "UNAVAILABLE"
    assert "R1" in b.get(path + "/matrix?format=html").text
    assert a.post(path + "/baselines", json={"name": "v1"}).status_code == 409


def finish(a, path, plan, expected="completed"):
    key = ok(a.post(path + "/campaigns", json=plan))["id"]
    url = path + "/campaigns/" + key
    for _ in range(200):
        x = ok(a.get(url))
        if x["state"] not in ("running", "queued"):
            break
        time.sleep(0.05)
    assert x["state"] == expected, x["result"]
    return x


def test_campaign(bench):
    app, client, a, org, path = bench
    baseline = definitions(a, path)
    plan = dict(name="test", scenarios=["LEO"], baseline=baseline)
    x = finish(a, path, plan)
    assert x["result"]["gate"] == "PASS"
    y = finish(a, path, dict(plan, compare=x["id"], limits={"fuel_kg": 0}))
    assert y["result"]["gate"] == "PASS"
    assert (
        x["result"]["scenarios"]["LEO"]["sha256"]
        == y["result"]["scenarios"]["LEO"]["sha256"]
    )
    assert len(ok(a.get(path + "/campaigns"))) == 2
    url = path + "/campaigns/" + x["id"]
    for fmt in ("junit", "csv", "manifest", "html"):
        assert a.get(url + "?format=" + fmt).is_success
    for role in ("auditor", "viewer"):
        b = client(role)
        join(a, b, org, role, role)
        assert b.post(path + "/campaigns", json=plan).status_code == 403
        assert b.get(url).is_success == (role == "viewer")
    assert ok(a.get(path + "/matrix"))["rows"][0]["status"] == "PASS"
    ok(
        a.post(
            path + "/records/requirements",
            json=dict(
                revise=True,
                data=[
                    dict(
                        key="R1",
                        title="battery",
                        metric="fuel_kg",
                        scenario="LEO",
                        threshold=1e8,
                    )
                ],
            ),
        )
    )
    assert ok(a.get(path + "/matrix"))["rows"][0]["status"] == "STALE"
    assert finish(a, path, dict(plan, baseline=""))["result"]["gate"] == "FAIL"
    key = ok(a.post(path + "/campaigns", json=dict(plan, delay=50)))["id"]
    ok(a.post(path + "/campaigns/" + key + "/cancel"))
    assert ok(a.get(path + "/campaigns/" + key))["state"] == "cancelled"
    ok(
        a.post(
            path + "/records/scenarios",
            json=dict(
                data=[dict(key="LONG", title="timeout", config={"duration": 10000})]
            ),
        )
    )
    finish(a, path, dict(name="long", scenarios=["LONG"], timeout=0.01), "timeout")
    ok(a.post(org + "/policy", json=dict(retention=1, quota=1)))
    assert a.post(path + "/campaigns", json=plan).status_code == 429
    with app.state.product.db.tx() as c:
        d.change(c, s.jobs, x["id"], config={})
    assert a.get(url).status_code == 409


def test_adapter():
    import socket
    from spaceforge_mvp.analysis.flight_software import (
        exercise,
        Hardware,
        Scheduler,
        receive,
    )
    from examples.flight_adapter import main

    main()
    with socket.socketpair()[0] as sock:
        with pytest.raises(EOFError):
            receive(sock)
    a = exercise(Hardware(duplicate=1))
    assert (
        a == exercise(Hardware(duplicate=1))
        and a["duplicates_rejected"] == 40
        and not a["watchdog"]
    )
    assert exercise(Hardware(loss=1))["watchdog"] == 40
    assert exercise(Hardware(), controller=lambda *_: b"bad")["errors"] == 40
    t = [0.0]
    clock = Scheduler(0.1, lambda: t[0], lambda s: t.__setitem__(0, t[0] + s))
    clock.tick()
    t[0] += 0.25
    clock.tick()
    assert clock.report()["missed_deadlines"] == 1 and clock.report()[
        "max_jitter_s"
    ] == pytest.approx(0.15)
    with pytest.raises(ValueError):
        Hardware(channels=[])


def test_sil_case(bench):
    app, client, a, org, path = bench
    ok(
        a.post(
            path + "/records/scenarios",
            json=dict(
                data=[
                    dict(
                        key="ADCS",
                        title="Dry run",
                        kind="sil",
                        config={"cycles": 10, "loss": 1},
                    )
                ]
            ),
        )
    )
    x = finish(a, path, dict(name="hil", scenarios=["ADCS"]))
    assert (
        x["result"]["gate"] == "FAIL"
        and len(x["result"]["scenarios"]["ADCS"]["data"]["packets"]) == 10
    )


@pytest.mark.parametrize("signed", [False, True])
def test_package(bench, signed, monkeypatch, tmp_path):
    import zipfile
    import io

    app, client, a, org, path = bench
    if signed:
        pytest.importorskip("cryptography")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization as ser

        f = tmp_path / "test.pem"
        f.write_bytes(
            Ed25519PrivateKey.generate().private_bytes(
                ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()
            )
        )
        monkeypatch.setenv("ENTERPRISE_SIGNING_KEY_FILE", str(f))
    definitions(a, path)
    job = finish(a, path, dict(name="test", scenarios=["LEO"]))
    url = path + "/evidence"
    row = ok(a.post(url, json={"job": job["id"]}))
    item = url + "/" + row["id"]
    b = client("reviewer")
    assert b.get(item).status_code == 404
    join(a, b, org, "reviewer", "auditor")
    assert b.post(url, json={"job": job["id"]}).status_code == 403
    raw = b.get(item).content

    def upload(blob):
        return b.post(
            "verify", content=blob, headers={"Content-Type": "application/zip"}
        )

    v = ok(upload(raw))
    assert v["sha256"] == row["sha256"] and v["signature"] == (
        "Ed25519" if signed else "unsigned"
    )
    assert upload(raw.replace(b"campaign.json", b"../other.json")).status_code == 422
    for bad in [raw + b"append", b"prefix" + raw, raw[:-1], raw[:18], b"not a zip"]:
        assert upload(bad).status_code == 422
    if signed:
        wrong = tmp_path / "wrong.pem"
        wrong.write_bytes(
            Ed25519PrivateKey.generate()
            .public_key()
            .public_bytes(ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo)
        )
        with monkeypatch.context() as env:
            env.setenv("ENTERPRISE_VERIFY_KEY_FILE", str(wrong))
            assert upload(raw).status_code == 422
    assert upload(raw.replace(b"Battery", b"Tamper!")).status_code == 422
    assert upload(b"x" * 8388609).status_code == 413
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("../unsafe", "x" * 100000)
    assert upload(out.getvalue()).status_code == 422
    assert "evidence.download" in a.get(org + "/audit").text


def test_retention_and_export(bench):
    from spaceforge_mvp.enterprise.lifecycle import sweep

    app, client, a, org, path = bench
    definitions(a, path)
    job = finish(a, path, dict(name="demo", scenarios=["LEO"]))
    item = ok(a.post(path + "/evidence", json={"job": job["id"]}))
    assert "ent_records" in a.get(org + "/export").text
    b = client("excluded")
    assert b.get(org + "/export").status_code == 404
    with app.state.product.db.tx() as c:
        d.change(c, s.jobs, job["id"], expires=0)
    assert sweep(app.state.product.db) == 1
    from spaceforge_mvp.enterprise.evidence import location

    assert not location(item)[1].exists()
    ok(a.post(org + "/close", json=dict(id=org)))
    sweep(app.state.product.db)
    assert a.get(org + "/projects").status_code == 404
    with app.state.product.db.tx() as c:
        assert not d.rows(c, s.records, s.records.c.org == org)
        assert d.get(c, s.orgs, org)["state"] == "closed"
        assert d.rows(c, s.events, s.events.c.org == org)


def test_review_and_security(bench, monkeypatch):
    from spaceforge_mvp.enterprise.campaigns import compare
    from spaceforge_mvp.enterprise.manage import recover

    app, client, a, org, path = bench
    assert (
        a.get(org + "/projects")
        .headers["Content-Security-Policy"]
        .find("frame-ancestors 'none'")
        >= 0
    )
    for doc in ["bad", ",,,", '"unclosed', "key,key,title\nx,x,b", "key,title\nx,\n"]:
        assert (
            a.post(
                path + "/records/requirements", json=dict(format="csv", data=doc)
            ).status_code
            == 422
        )
    assert (
        a.post(
            path + "/records/scenarios",
            json=dict(data=[dict(title="invalid", key="a", config={"duration": -1})]),
        ).status_code
        == 422
    )
    ref = dict(t=dict(metrics=dict(success=1, fuel_kg=3)))
    assert (
        compare(ref, {}, dict(fuel_kg=1), {"rows": [{"status": "PASS"}]})["gate"]
        == "REVIEW"
    )
    assert (
        compare(
            ref,
            dict(t=dict(metrics=dict(fuel_kg=0))),
            dict(fuel_kg=1),
            {"rows": [{"status": "PASS"}]},
        )["gate"]
        == "FAIL"
    )
    with pytest.raises(ValueError):
        recover(app.state.product.db, "nobody@example.test")
    recover(app.state.product.db, "chief@example.test")
    assert a.get(org + "/projects").status_code == 401


def test_rate(bench):
    app, client, a, org, path = bench
    for _ in range(62):
        res = a.post("mfa/confirm", json={"code": "invalid"})
        if res.status_code == 429:
            break
    assert res.status_code == 429


def test_release_assets():
    from pathlib import Path
    import subprocess
    import shutil

    base = Path(__file__).resolve().parents[2]
    assert "SPACEFORGE_ENTERPRISE" in (base / ".env.example").read_text()
    if shutil.which("helm"):
        subprocess.run(["helm", "lint", str(base / "deploy/spaceforge")], check=True)
        data = subprocess.check_output(
            ["helm", "template", "smoke", str(base / "deploy/spaceforge")], text=True
        )
        assert (
            "kind: Job" in data
            and "kind: Secret" not in data
            and "readOnlyRootFilesystem: true" in data
        )


def test_tenant_scope_and_role_revocation(bench):
    app, client, owner, org, path = bench
    other = ok(owner.post("organizations", json={"name": "Other"}))["id"]
    key = ok(
        owner.post(org + "/keys", json=dict(name="audit", scopes=["audit"], hours=1))
    )["token"]
    machine = client()
    machine.headers["authorization"] = "Bearer " + key
    assert machine.get(other + "/audit").status_code == 401
    assert machine.get(org + "/audit").is_success
    assert machine.get(org + "/admin").status_code == 403
    assert owner.get(path.replace(org, other) + "/matrix").status_code == 404
    admin = client("admin")
    join(owner, admin, org, "admin", "admin")
    member = next(
        m for m in ok(owner.get(org + "/admin"))["members"] if m["role"] == "admin"
    )
    machine.headers["authorization"] = (
        "Bearer "
        + ok(
            admin.post(org + "/keys", json=dict(name="api", scopes=["audit"], hours=1))
        )["token"]
    )
    changed = owner.post(org + "/members", json=dict(id=member["id"], role="viewer"))
    ok(changed)
    assert machine.get(org + "/audit").status_code == 401
    assert admin.get(org + "/audit").status_code == 403
    assert (
        ok(owner.get(org + "/audit"))["events"][-1]["request_id"]
        == changed.headers["x-request-id"]
    )
    assert owner.get(other + "/admin").json()["keys"] == []
    assert (
        owner.post("http://testserver/api/me/delete", json={"id": "chief"}).status_code
        == 409
    )
    assert owner.get(org + "/admin").is_success


def test_trace_history_and_revalidation(bench, monkeypatch):
    from spaceforge_mvp.enterprise import traceability

    app, client, a, org, path = bench
    definitions(a, path)
    first = finish(a, path, dict(name="first", scenarios=["LEO"]))
    evidence = ok(a.post(path + "/evidence", json={"job": first["id"]}))
    ok(
        a.post(
            path + "/records/scenarios",
            json=dict(data=[dict(key="loop", title="ADCS", kind="sil")]),
        )
    )
    other = finish(a, path, dict(name="unrelated", scenarios=["loop"]))

    def trace():
        return ok(a.get(path + "/matrix"))["rows"][0]

    assert trace()["run"] == first["id"] and trace()["status"] == "PASS"
    assert trace()["evidence"] == [evidence["id"]]
    assert (
        ok(a.get(path + "/matrix?job=" + other["id"]))["rows"][0]["status"]
        == "UNAVAILABLE"
    )
    with monkeypatch.context() as m:
        m.setattr(traceability, "identity", lambda: {"model": "changed"})
        assert trace()["status"] == "STALE"
    case = next(x for x in ok(a.get(path + "/records/scenarios")) if x["key"] == "LEO")
    case["config"]["seed"] += 1
    ok(a.post(path + "/records/scenarios", json=dict(data=[case], revise=True)))
    assert trace()["status"] == "STALE"
    url = path + "/records/hazards"
    hazard = ok(a.get(url))[0]
    ok(a.post(url, json=dict(data=[dict(hazard, archived=True)], revise=True)))
    assert not ok(a.get(url)) and len(ok(a.get(url + "?history=true"))) == 2
    assert "R1" in a.get(path + "/matrix?format=csv").text


def test_replay_binding_and_gate(bench):
    import hashlib
    from spaceforge_mvp.enterprise.campaigns import compare, replay

    app, client, a, org, path = bench
    definitions(a, path)
    job = finish(a, path, dict(name="test", scenarios=["LEO"]))
    raw = a.get(path + "/campaigns/" + job["id"] + "?format=manifest")
    assert hashlib.sha256(raw.content).hexdigest() == job["result"]["manifest_sha256"]
    assert (
        replay(raw.json())["LEO"]["sha256"]
        == job["result"]["scenarios"]["LEO"]["sha256"]
    )
    for field in (
        "requirements_sha256",
        "image_digest",
        "enterprise_sha256",
        "detector_sha256",
    ):
        changed = raw.json()
        changed[field] = "changed"
        with pytest.raises(ValueError):
            replay(changed)
    changed = raw.json()
    changed["plan"]["workers"] = 2
    with pytest.raises(ValueError):
        replay(changed)
    row = {"metrics": {"success": 1}}
    report = compare(
        {"a": row}, {"a": row, "b": row}, {}, {"rows": [{"status": "PASS"}]}
    )
    assert report["gate"] == "REVIEW"
    key = ok(
        a.post(
            path + "/campaigns", json=dict(name="pending", scenarios=["LEO"], delay=500)
        )
    )["id"]
    with app.state.product.db.tx() as c:
        d.change(c, s.jobs, key, config=changed)
    assert a.get(path + "/campaigns/" + key).status_code == 409
    # Trigger immediate dispatch. The worker must reject the altered payload.
    with app.state.product.db.tx() as c:
        d.change(c, s.jobs, key, due=0)
    for _ in range(100):
        with app.state.product.db.tx() as c:
            state = d.get(c, s.jobs, key)["state"]
        if state == "failed":
            break
        time.sleep(0.02)
    assert state == "failed"


def test_dry_run_timing_and_watchdog():
    from spaceforge_mvp.analysis.flight_software import Hardware, exercise, reference

    t = [0.0]
    live = []

    def wait(seconds):
        t[0] += seconds

    def slow(i, obs):
        wait(0.2)
        return reference(i, obs)

    report = exercise(
        Hardware(clock="realtime", dt=0.05, timeout=0.1, cycles=3),
        controller=slow,
        now=lambda: t[0],
        sleep=wait,
        live=live.append,
    )
    assert report["watchdog"] == report["errors"] == 3
    assert report["timing"]["missed_deadlines"] == 3
    assert report["timing"]["max_command_latency_s"] == pytest.approx(0.2)
    assert report["verdict"] == "FAIL"
    assert live[-1]["cycles"] == 3 and live[-1]["watchdog"] == 3
    assert all(not p["tc"] and p["tm"] for p in report["packets"])


def test_controls_and_restore(bench, tmp_path):
    from compliance.readiness import drill
    import sqlite3
    from contextlib import closing

    app, client, a, org, path = bench
    info = ok(client().get("controls"))
    assert "external audit required" in info["status"]
    assert "No SOC 2 report" in info["scope"]
    assert all(
        row["review"] and row["evidence"] and row["annex"].startswith("A.")
        for row in info["controls"]
    )
    source = tmp_path / "sample.db"
    target = tmp_path / "copy.db"
    with closing(sqlite3.connect(source)) as connection:
        connection.execute("CREATE TABLE sample(x integer)")
        connection.execute("INSERT INTO sample VALUES (1)")
        connection.commit()
    assert drill(source, target)["restore"] == "PASS"
    with pytest.raises(ValueError):
        drill(source, target)
    assert target.stat().st_mode & 0o777 == 0o600


def test_paged_audit_export_verifies_unfiltered_chain(bench):
    import csv
    import io
    from spaceforge_mvp.enterprise.access import audit

    app, client, a, org, path = bench
    with app.state.product.db.tx() as c:
        for i in range(270):
            audit(c, org, "batch.saved", str(i), actor_id="test-operator")
    url = org + "/audit"
    filtered = ok(a.get(url, params={"search": "batch.saved"}))
    assert filtered["valid"] and len(filtered["events"]) == 270
    assert [x["seq"] for x in filtered["events"]] == list(range(3, 273))
    rows = list(csv.DictReader(io.StringIO(a.get(url + "?format=csv").text)))
    assert [int(row["seq"]) for row in rows] == list(range(1, 273))
    with app.state.product.db.tx() as c:
        d.change(c, s.orgs, org, head="corrupt")
    empty = ok(a.get(url, params={"search": "unmatched phrase"}))
    assert empty == {"events": [], "valid": False}


def test_strict_import_preview_and_conflicts(bench):
    _, _, a, _, path = bench
    url = path + "/records/requirements"
    row = dict(
        key="A",
        title="<img onerror=alert(1)>",
        metric="fuel_kg",
        threshold=1,
        units="kg",
        assumptions="nominal",
    )
    for invalid in [
        dict(threshold=True),
        dict(threshold="1"),
        dict(unknown=2),
        dict(units="x" * 41),
    ]:
        assert (
            a.post(
                url, json=dict(data=[row, dict(row, key="B", **invalid)])
            ).status_code
            == 422
        )
    for value in ("NaN", "Infinity", "-Infinity", "true"):
        assert (
            a.post(
                url,
                json=dict(
                    format="csv",
                    data="key,title,threshold,metric\nA,T," + value + ",fuel_kg",
                ),
            ).status_code
            == 422
        )
    assert ok(a.post(url, json=dict(data=[row], preview=True)))["created"] == 1
    assert ok(a.get(url)) == []
    ok(a.post(url, json=dict(data=[row])))
    assert "<img" not in a.get(url + "?format=html").text
    patch = dict(data=[row], revise=True, expected_version=1)
    assert ok(a.post(url, json=patch))["updated"] == 1
    assert a.post(url, json=patch).status_code == 409
    assert ok(a.get(url + "?metadata=true"))[0]["version"] == 2
    assert a.get(url + "?limit=1001").status_code == 422
    assert a.post(url, content=b'{"data":[').status_code == 422
    assert a.post(url, content=b"x" * 70000).status_code == 413


def test_profiles_and_campaign_validation(bench):
    _, _, a, org, path = bench
    kinds = dict(
        apophis="range_difference_m",
        ground="pass_count",
        estimation="covariance_psd",
        thermal="max_temperature_k",
        trajectory="delta_v_error_mps",
        hil="watchdog_cycles",
    )
    url = path + "/records/scenarios"
    cases = [
        dict(
            key=k,
            title=k,
            kind=k,
            assumptions="synthetic",
            expected_evidence="metrics",
            requirements=["R1"],
        )
        for k in kinds
    ]
    for case in cases:
        assert (
            a.post(url, json=dict(data=[dict(case, config={"unknown": 1})])).status_code
            == 422
        )
    ok(a.post(url, json=dict(data=cases)))
    plan = dict(name="bench", scenarios=list(kinds))
    endpoint = path + "/campaigns"
    for opts in [
        dict(workers=True),
        dict(timeout="5"),
        dict(retries=-1),
        dict(delay=604801),
        dict(limits={"success": True}),
        dict(scenarios=["hil", "hil"]),
        dict(scenarios=["missing"]),
    ]:
        assert a.post(endpoint, json=dict(plan, **opts)).status_code == 422
    for key in ("baseline", "compare"):
        assert a.post(endpoint, json=dict(plan, **{key: "a" * 32})).status_code == 404
    ok(a.post(endpoint + "?preview=true", json=plan))
    assert not ok(a.get(endpoint))
    job = finish(a, path, plan)
    for k, m in kinds.items():
        result = job["result"]["scenarios"][k]
        assert m in result["metrics"] and "synthetic" in result["boundary"]
    assert job["result"]["gate"] == "FAIL"
    headers = {"Idempotency-Key": "single"}
    first = ok(a.post(endpoint, json=dict(plan, delay=200), headers=headers))
    assert first == ok(a.post(endpoint, json=dict(plan, delay=200), headers=headers))
    assert a.post(endpoint, json=plan, headers=headers).status_code == 409


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_review_binding(bench, decision):
    import io
    import json
    import zipfile

    _, client, a, org, path = bench
    baseline = definitions(a, path)
    job = finish(a, path, dict(name="review", baseline=baseline, scenarios=["LEO"]))
    url = path + "/campaigns/" + job["id"]
    pending = ok(a.post(path + "/evidence", json=dict(job=job["id"])))
    body = dict(
        decision=decision,
        result_sha256=job["result"]["result_sha256"],
        comment="<script>unsafe</script>",
    )
    assert a.post(url + "/review", json=body).status_code == 403
    b = client("inspector")
    assert b.post(url + "/review", json=body).status_code == 404
    join(a, b, org, "inspector", "auditor")
    assert (
        b.post(url + "/review", json=dict(body, result_sha256="0" * 64)).status_code
        == 409
    )
    review = ok(b.post(url + "/review", json=body))
    assert review["baseline"] == baseline and review["reviewed_by"] == "inspector"
    assert b.post(url + "/review", json=body).status_code == 409
    assert (
        ok(a.get(url))["review"]
        == ok(b.get(path + "/matrix"))["rows"][0]["review"]
        == review
    )
    assert "campaign." + decision in a.get(org + "/audit").text
    package = ok(a.post(path + "/evidence", json=dict(job=job["id"])))
    assert pending["id"] != package["id"]
    assert (
        package["id"] == ok(a.post(path + "/evidence", json=dict(job=job["id"])))["id"]
    )
    with zipfile.ZipFile(
        io.BytesIO(a.get(path + "/evidence/" + package["id"]).content)
    ) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["review"] == review
        assert (
            manifest["validation_counts"]
            == json.loads(archive.read("validation.json"))["counts"]
        )


def test_scoped_previews_paging_and_storage(bench, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from spaceforge_mvp.enterprise.evidence import location

    app, client, a, org, path = bench
    baseline = definitions(a, path)
    plan = dict(name="preview", scenarios=["LEO"])
    endpoint = path + "/campaigns"
    preview = ok(a.post(endpoint + "?preview=true", json=plan))
    scenario = ok(a.get(path + "/records/scenarios"))[0]
    patch = dict(
        data=[dict(scenario, description="changed")], revise=True, expected_version=1
    )
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(
                lambda _: a.post(path + "/records/scenarios", json=patch).status_code,
                range(2),
            )
        )
    assert sorted(results) == [200, 409]
    assert (
        a.post(
            endpoint + "?expected_snapshot=" + preview["snapshot_sha256"], json=plan
        ).status_code
        == 409
    )
    other = (
        org + "/projects/" + ok(a.post(org + "/projects", json={"name": "Other"}))["id"]
    )
    assert (
        a.post(other + "/campaigns", json=dict(plan, baseline=baseline)).status_code
        == 404
    )
    job = finish(a, path, plan)
    assert a.get(other + "/campaigns/" + job["id"]).status_code == 404
    assert a.post(other + "/evidence", json=dict(job=job["id"])).status_code == 404
    package = ok(a.post(path + "/evidence", json=dict(job=job["id"])))
    assert a.get(other + "/evidence/" + package["id"]).status_code == 404
    _, file = location(package)
    original = file.rename(tmp_path / "stored")
    file.symlink_to(original)
    assert a.get(path + "/evidence/" + package["id"]).status_code == 409
    audit = ok(a.get(org + "/audit?limit=2&action=campaign"))
    assert audit["valid"] and len(audit["events"]) == 2
    assert all("campaign" in r["action"] for r in audit["events"])
    assert not ok(a.get(path + "/records/scenarios?offset=1"))
    assert not ok(a.get(endpoint + "?offset=1"))
    for val in ("NaN", "Infinity", "true"):
        assert (
            a.post(
                endpoint,
                content='{"name":"a","scenarios":["LEO"],"timeout":' + val + "}",
                headers={"Content-Type": "application/json"},
            ).status_code
            == 422
        )
