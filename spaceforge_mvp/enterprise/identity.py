"""Offline signed-assertion exchange. Federated principals never become Studio users."""

import base64, os, secrets, json
from datetime import datetime, timezone
from typing import Literal
from fastapi import APIRouter, Request, Response, HTTPException
from pydantic import Field
from sqlalchemy import select, func
from ..product import db as d
from ..product.routes import Data, Email
from ..product.service import check, require, hash_token, COOKIE
from . import schema as s
from .access import PREFIX, audit, tx, one, scoped, revoke, factor

router = APIRouter(prefix=PREFIX)
SSO_COOKIE = "sf_federated"


class Code(Data):
    code: str = Field(pattern=r"^\d{6}$")


def cipher():
    from cryptography.fernet import Fernet

    key = os.getenv("ENTERPRISE_MFA_KEY")
    if not key:
        raise HTTPException(503, "MFA encryption key unavailable")
    try:
        return Fernet(key.encode())
    except ValueError:
        raise HTTPException(503, "Invalid MFA key configuration") from None


def local(r):
    check(not r.headers.get("authorization") and r.cookies.get(COOKIE), 401)
    return require(r)


@router.post("/mfa/enroll")
def enroll(r: Request):
    try:
        import pyotp
    except ImportError:
        raise HTTPException(503, "Install the enterprise extra") from None
    user = local(r)
    with r.app.state.product.db.tx() as c:
        entry = d.get(c, s.mfa, user)
        check(not entry or not entry["enabled"], 409)
        secret = pyotp.random_base32()
        values = dict(
            cipher=cipher().encrypt(secret.encode()).decode(), last=-1, enabled=0
        )
        (d.change if entry else d.put)(c, s.mfa, user, **values)
        return dict(secret=secret)


@router.post("/mfa/confirm")
def confirm(r: Request, data: Code):
    try:
        import pyotp
    except ImportError:
        raise HTTPException(503, "Install the enterprise extra") from None
    user = local(r)
    with r.app.state.product.db.tx() as c:
        entry = d.get(c, s.mfa, user)
        check(entry, 404)
        step = d.now() // 30
        check(
            step > entry["last"]
            and pyotp.TOTP(cipher().decrypt(entry["cipher"]).decode()).verify(
                data.code, for_time=step * 30
            ),
            403,
            "Invalid or already used code",
        )
        d.change(c, s.mfa, user, enabled=1, last=step)
        session = hash_token(r.cookies[COOKIE])
        c.execute(s.sessions.delete().where(s.sessions.c.id == session))
        d.put(
            c,
            s.sessions,
            session,
            org="",
            user_id=user,
            expiry=d.now() + 28800,
            purpose="mfa",
        )
    return dict(verified=True)


@router.get("/sessions")
def sessions(r: Request):
    user = local(r)
    with r.app.state.product.db.tx() as c:
        factor(c, r, user)
        return [
            dict(
                id=t["id"][:24],
                expires=t["expiry"],
                current=t["id"] == hash_token(r.cookies[COOKIE]),
            )
            for t in d.rows(
                c,
                d.tokens,
                d.tokens.c.owner == user,
                d.tokens.c.purpose == "session",
                d.tokens.c.expiry > d.now(),
            )
        ]


@router.delete("/sessions/{key}")
def end_session(r: Request, key: str):
    user = local(r)
    with r.app.state.product.db.tx() as c:
        factor(c, r, user)
        item = next(
            (
                t
                for t in d.rows(
                    c,
                    d.tokens,
                    d.tokens.c.owner == user,
                    d.tokens.c.purpose == "session",
                )
                if t["id"][:24] == key
            ),
            None,
        )
        if not item:
            raise HTTPException(404, "Session unavailable")
        c.execute(d.tokens.delete().where(d.tokens.c.id == item["id"]))
        c.execute(
            s.sessions.delete().where(
                s.sessions.c.id == item["id"], s.sessions.c.user_id == user
            )
        )
    return dict(revoked=True)


class Connection(Data):
    protocol: Literal["oidc", "saml"]
    issuer: str = Field(min_length=3, max_length=300)
    audience: str = Field(min_length=2, max_length=300)
    domain: str = Field(max_length=180, pattern=r"^[a-z0-9.-]+\.[a-z]{2,}$")
    public_key: str = Field(min_length=100, max_length=8192)
    mapping: dict[str, Literal["engineer", "viewer", "auditor", "analyst"]] = Field(
        default_factory=dict, max_length=30
    )
    jit: bool = False


class Exchange(Data):
    nonce: str = Field(max_length=90, min_length=24)
    assertion: str = Field(min_length=10, max_length=48000)


def verified(org, domain):
    try:
        bindings = json.loads(os.getenv("ENTERPRISE_DOMAINS") or "{}")
    except ValueError:
        return False
    return isinstance(bindings, dict) and bindings.get(org) == domain


@router.post("/{org}/sso")
def configure(org: str, r: Request, data: Connection):
    try:
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
        from cryptography.x509 import load_pem_x509_certificate

        __import__("jwt" if data.protocol == "oidc" else "signxml")
    except ImportError:
        raise HTTPException(503, "Install the enterprise extra") from None
    with tx(r, org, "own") as c:
        check(
            verified(org, data.domain),
            403,
            "Operator must verify and bind this domain first",
        )
        try:
            key = (
                load_pem_public_key(data.public_key.encode())
                if data.protocol == "oidc"
                else load_pem_x509_certificate(data.public_key.encode()).public_key()
            )
            check(isinstance(key, RSAPublicKey) and key.key_size >= 2048, 422)
        except ValueError:
            raise HTTPException(422, "Invalid RSA public key or certificate") from None
        old = one(c, s.sso, org)
        if old:
            check(
                old["settings"]["protocol"] == data.protocol
                and old["settings"]["issuer"] == data.issuer
                and old["settings"]["domain"] == data.domain,
                409,
                "Identity namespace is immutable",
            )
            d.change(c, s.sso, old["id"], settings=data.model_dump())
            c.execute(s.sessions.delete().where(s.sessions.c.org == org))
            c.execute(s.challenges.delete().where(s.challenges.c.org == org))
        else:
            d.put(c, s.sso, org=org, settings=data.model_dump())
        audit(c, org, "sso.configured", data.protocol, r)
    return dict(saved=True)


@router.post("/{org}/sso/challenge")
def challenge(org: str, r: Request, response: Response):
    with r.app.state.product.db.tx() as c:
        cfg = scoped(c, s.sso, org)["settings"]
        nonce = "_" + secrets.token_urlsafe(32)
        c.execute(s.challenges.delete().where(s.challenges.c.expiry <= d.now()))
        d.put(c, s.challenges, hash_token(nonce), org=org, expiry=d.now() + 180)
        response.set_cookie(
            "sf_challenge",
            nonce,
            max_age=180,
            httponly=True,
            samesite="strict",
            secure=r.app.state.product.origin.startswith("https"),
        )
        return dict(
            nonce=nonce,
            issuer=cfg["issuer"],
            audience=cfg["audience"],
            protocol=cfg["protocol"],
        )


def claims(cfg, data, recipient):
    if cfg["protocol"] == "oidc":
        import jwt

        obj = jwt.decode(
            data.assertion,
            cfg["public_key"],
            algorithms=["RS256"],
            audience=cfg["audience"],
            issuer=cfg["issuer"],
            options={
                "require": [
                    "exp",
                    "iat",
                    "iss",
                    "aud",
                    "sub",
                    "nonce",
                    "email",
                    "email_verified",
                ],
                "strict_aud": True,
            },
        )
        check(
            obj["nonce"] == data.nonce
            and obj["email_verified"] is True
            and obj["iat"] >= d.now() - 180
        )
        return obj["sub"], obj["email"], obj.get("groups", [])
    from signxml import XMLVerifier, SignatureConfiguration
    from lxml import etree

    xml = base64.b64decode(data.assertion, validate=True)
    check(b"<!" not in xml and b"\x00" not in xml)
    node = etree.fromstring(
        xml,
        parser=etree.XMLParser(load_dtd=False, resolve_entities=False, no_network=True),
    )
    x = (
        XMLVerifier()
        .verify(
            node,
            x509_cert=cfg["public_key"],
            expect_config=SignatureConfiguration(location="./"),
        )
        .signed_xml
    )
    ns = "{urn:oasis:names:tc:SAML:2.0:assertion}"
    check(
        x.tag == ns + "Assertion"
        and x.get("Version") == "2.0"
        and x.findtext(ns + "Issuer") == cfg["issuer"]
    )

    def single(parent, tag):
        nodes = parent.findall(ns + tag)
        check(len(nodes) == 1)
        return nodes[0]

    conditions = single(x, "Conditions")
    check(
        single(single(conditions, "AudienceRestriction"), "Audience").text
        == cfg["audience"]
    )
    subject = single(x, "Subject")
    bearer = single(subject, "SubjectConfirmation")
    check(bearer.get("Method") == "urn:oasis:names:tc:SAML:2.0:cm:bearer")
    conf = single(bearer, "SubjectConfirmationData")
    check(conf.get("InResponseTo") == data.nonce and conf.get("Recipient") == recipient)
    now = datetime.now(timezone.utc)
    check(
        datetime.fromisoformat(conditions.get("NotBefore"))
        <= now
        < min(
            datetime.fromisoformat(item.get("NotOnOrAfter"))
            for item in (conditions, conf)
        )
    )
    single(x, "AuthnStatement")
    attrs = {
        a.get("Name"): [v.text for v in a.findall(ns + "AttributeValue")]
        for a in single(x, "AttributeStatement").findall(ns + "Attribute")
    }
    return single(subject, "NameID").text, attrs["email"][0], attrs.get("groups", [])


@router.post("/{org}/sso/exchange")
def exchange(org: str, data: Exchange, r: Request, response: Response):
    check(r.cookies.get("sf_challenge") == data.nonce, 401)
    db = r.app.state.product.db
    with db.tx() as c:
        nonce = scoped(c, s.challenges, org, id=hash_token(data.nonce))
        check(nonce["expiry"] > d.now(), 401)
        c.execute(s.challenges.delete().where(s.challenges.c.id == nonce["id"]))
        cfg = scoped(c, s.sso, org)["settings"]
        check(verified(org, cfg["domain"]))
    try:
        origin = r.app.state.product.origin or str(r.base_url).rstrip("/")
        sub, email, groups = claims(
            cfg, data, origin + PREFIX + "/" + org + "/sso/exchange"
        )
        email = Email(email=email).email
        check(
            isinstance(sub, str)
            and 0 < len(sub) <= 255
            and isinstance(groups, list)
            and all(isinstance(x, str) for x in groups)
        )
        check(email.split("@")[-1] == cfg["domain"])
    except Exception:
        raise HTTPException(401, "Identity assertion rejected") from None
    with db.tx() as c:
        check(
            scoped(c, s.sso, org)["settings"] == cfg
            and d.get(c, s.orgs, org)["state"] == "active"
        )
        m = one(c, s.members, org, email=email)
        role = next((v for k, v in cfg["mapping"].items() if k in groups), "viewer")
        if not m:
            check(cfg["jit"] and not one(c, s.members, org, external=sub))
            user = d.uid()
            d.put(
                c,
                s.members,
                org=org,
                user_id=user,
                email=email,
                origin="sso",
                role=role,
                status="active",
                external=sub,
            )
        else:
            check(
                m["status"] == "active"
                and m["origin"] in ("sso", "scim")
                and m["external"] == sub
            )
            user = m["user_id"]
            if m["origin"] == "sso" and m["role"] != role:
                revoke(c, org, user)
                d.change(c, s.members, m["id"], role=role)
                audit(c, org, "sso.role." + role, m["id"], r, user)
        raw = secrets.token_urlsafe(32)
        d.put(
            c,
            s.sessions,
            hash_token(raw),
            org=org,
            user_id=user,
            expiry=d.now() + 3600,
            purpose="sso",
        )
        response.set_cookie(
            SSO_COOKIE,
            raw,
            httponly=True,
            samesite="strict",
            secure=origin.startswith("https:"),
            max_age=3600,
        )
        audit(c, org, "sso.login", user, r, user)
        return dict(id=org)


@router.post("/sso/logout")
def logout(r: Request, response: Response):
    with r.app.state.product.db.tx() as c:
        c.execute(
            s.sessions.delete().where(
                s.sessions.c.id == hash_token(r.cookies.get(SSO_COOKIE, "")),
                s.sessions.c.purpose == "sso",
            )
        )
    response.delete_cookie(SSO_COOKIE)
    return dict(signed_out=True)


class Scim(Data):
    schemas: list[str]
    userName: str
    externalId: str = Field(min_length=1, max_length=255)
    active: bool = True
    displayName: str = ""


class Patch(Data):
    schemas: list[str]
    Operations: list[dict] = Field(min_length=1, max_length=1)


URN = "urn:ietf:params:scim:schemas:core:2.0:User"
BASE = "/{org}/scim/v2/Users"


def scim_row(m):
    return dict(
        schemas=[URN],
        id=m["id"],
        userName=m["email"],
        externalId=m["external"],
        active=m["status"] == "active",
    )


def scim_only(r):
    check(r.headers.get("authorization", "").startswith("Bearer sfw_"), 401)


@router.get(BASE)
def users(org: str, r: Request, startIndex: int = 1, count: int = 100):
    scim_only(r)
    check(1 <= startIndex <= 2**31 - 1 and 0 <= count <= 200, 422)
    with tx(r, org, "scim") as c:
        t = s.members
        scope = (t.c.org == org, t.c.origin == "scim")
        total = c.scalar(select(func.count()).select_from(t).where(*scope))
        page = (
            select(t)
            .where(*scope)
            .order_by(t.c.created, t.c.id)
            .offset(startIndex - 1)
            .limit(count)
        )
        members = [scim_row(x) for x in c.execute(page).mappings()]
        return dict(
            schemas=["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
            startIndex=startIndex,
            totalResults=total,
            itemsPerPage=len(members),
            Resources=members,
        )


@router.post(BASE, status_code=201)
def provision(org: str, r: Request, data: Scim):
    scim_only(r)
    with tx(r, org, "scim") as c:
        cfg = scoped(c, s.sso, org)["settings"]
        try:
            email = Email(email=data.userName).email
        except ValueError:
            raise HTTPException(422, "Invalid SCIM address") from None
        check(verified(org, cfg["domain"]))
        check(data.schemas == [URN] and email.split("@")[-1] == cfg["domain"], 422)
        check(
            not one(c, s.members, org, email=email)
            and not one(c, s.members, org, external=data.externalId),
            409,
        )
        key = d.put(
            c,
            s.members,
            org=org,
            user_id=d.uid(),
            email=email,
            role="viewer",
            status="active" if data.active else "inactive",
            origin="scim",
            external=data.externalId,
        )
        audit(c, org, "scim.created", key, r)
        return scim_row(scoped(c, s.members, org, id=key))


@router.get(BASE + "/{key}")
def get_user(org: str, key: str, r: Request):
    scim_only(r)
    with tx(r, org, "scim") as c:
        return scim_row(scoped(c, s.members, org, id=key, origin="scim"))


def active(org, key, r, enabled):
    scim_only(r)
    with tx(r, org, "scim") as c:
        m = scoped(c, s.members, org, id=key, origin="scim")
        d.change(c, s.members, key, status="active" if enabled else "inactive")
        revoke(c, org, m["user_id"])
        audit(c, org, "scim.activated" if enabled else "scim.deactivated", key, r)
        return scim_row(scoped(c, s.members, org, id=key))


@router.patch(BASE + "/{key}")
def patch(org: str, key: str, r: Request, data: Patch):
    op = data.Operations[0]
    check(
        data.schemas == ["urn:ietf:params:scim:api:messages:2.0:PatchOp"]
        and str(op.get("op")).lower() == "replace"
        and op.get("path") == "active"
        and type(op.get("value")) is bool,
        422,
    )
    return active(org, key, r, op["value"])


@router.delete(BASE + "/{key}", status_code=204)
def deprovision(org: str, key: str, r: Request):
    active(org, key, r, False)
