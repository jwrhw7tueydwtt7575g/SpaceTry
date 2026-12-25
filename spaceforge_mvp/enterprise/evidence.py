"""Bounded, flat evidence archives. No ZIP extraction or client-selected path."""

import hashlib
import io
import json
import os
import zipfile
import re
import struct
from pathlib import Path
from fastapi import Query, Request, APIRouter, HTTPException, Body
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import select
from ..product import db as d
from ..product.routes import Data
from ..analysis.validation import validation
from . import schema as s
from .access import one, PREFIX, tx, check, audit, scoped, csv_text, attachment
from .campaigns import getjob, review_for
from .benches import boundary, NOTICE
from .traceability import BASE, append

router = APIRouter()
LIMIT = 8 * 1024 * 1024
FILES = {
    "manifest.json",
    "traceability.csv",
    "campaign.json",
    "validation.json",
    "hazards.json",
    "audit.json",
    "sha256sums.txt",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return json.dumps(
        obj, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def private():
    path = os.getenv("ENTERPRISE_SIGNING_KEY_FILE")
    if not path:
        return None
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = load_pem_private_key(Path(path).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("Expected Ed25519 signing key")
    return key


def trusted():
    path = os.getenv("ENTERPRISE_VERIFY_KEY_FILE")
    if path:
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        key = load_pem_public_key(Path(path).read_bytes())
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError("Expected Ed25519 public key")
        return key
    key = private()
    return key.public_key() if key else None


def sums(files):
    return "".join(
        sha(data) + "  " + name + "\n" for name, data in sorted(files.items())
    ).encode()


def bundle(job, logs, checks):
    key = private()
    result = job["result"]
    trace = result["trace"]
    rows = trace["rows"]
    parts = {
        "campaign.json": encode(result),
        "validation.json": encode(checks),
        "hazards.json": encode(trace["hazards"]),
        "audit.json": encode(logs),
        "traceability.csv": csv_text(
            rows, list(rows[0]) if rows else ["key", "status"]
        ).encode(),
    }
    manifest = dict(
        schema=2,
        created=d.now(),
        review=job["review"],
        baseline=job["config"]["plan"]["baseline"],
        boundaries={
            k: boundary(job["config"]["snapshot"]["scenarios"][k])
            for k in job["config"]["specs"]
        },
        validation_counts=checks["counts"],
        capability_counts=checks["capabilities"]["counts"],
        open_gaps=checks["open_gaps"],
        org=job["org"],
        project=job["project"],
        job=job["id"],
        config=job["config"],
        result_sha256=result["result_sha256"],
        validation_runtime_matches=checks["identity"] == job["config"]["identity"],
        signature="Ed25519" if key else "unsigned",
        notice="Decision support only. Not flight certification.",
        files={k: sha(v) for k, v in parts.items()},
    )
    parts["manifest.json"] = encode(manifest)
    parts["sha256sums.txt"] = sums(parts)
    if key:
        parts["signature.ed25519"] = key.sign(parts["sha256sums.txt"])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as archive:
        for k, v in parts.items():
            archive.writestr(k, v)
    check(out.tell() <= LIMIT, 413, "Reduce campaign size")
    return out.getvalue()


def verify_bundle(raw, public=None):
    if len(raw) > LIMIT:
        raise ValueError("Archive too large")
    # This flat, stored-only profile has a single directory and no ZIP64 or comment.
    if len(raw) < 22 or not raw.startswith(b"PK\x03\x04"):
        raise ValueError("Invalid envelope")
    end, disk, origin, count, total, size, start, comment = struct.unpack(
        "<4s4H2LH", raw[-22:]
    )
    if (
        end != b"PK\x05\x06"
        or disk
        or origin
        or comment
        or count != total
        or count not in (len(FILES), len(FILES) + 1)
        or start + size != len(raw) - 22
        or size > 4096
    ):
        raise ValueError("Invalid archive directory")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        names = archive.namelist()
        if (
            len(names) != count
            or len(set(names)) != len(names)
            or set(names) not in (FILES, FILES | {"signature.ed25519"})
            or archive.comment
        ):
            raise ValueError("Unexpected archive entries")
        infos = archive.infolist()
        if sum(i.file_size for i in infos) > LIMIT or any(
            i.compress_type
            or i.flag_bits
            or i.extra
            or i.comment
            or i.filename != i.orig_filename
            or i.compress_size != i.file_size
            or i.external_attr >> 28 not in (0, 8)
            for i in infos
        ):
            raise ValueError("Unsafe archive")
        offset = 0
        for i in infos:
            if i.header_offset != offset:
                raise ValueError("Invalid member offset")
            offset += 30 + len(i.filename) + i.file_size
        if offset != start:
            raise ValueError("Invalid payload size")
        parts = {n: archive.read(n) for n in names}
    signature = parts.pop("signature.ed25519", None)
    listed = parts.pop("sha256sums.txt")
    if sums(parts) != listed:
        raise ValueError("Hash mismatch")
    if public is not None:
        if not signature:
            raise ValueError("Signature required")
        public.verify(signature, listed)
    elif signature is not None:
        raise ValueError("Trusted public key required")
    manifest = json.loads(parts.pop("manifest.json"))
    if (
        type(manifest["schema"]) is not int
        or manifest["schema"] not in (1, 2)
        or manifest["notice"] != NOTICE
        or manifest["signature"] != ("Ed25519" if signature else "unsigned")
        or manifest["files"] != {k: sha(v) for k, v in parts.items()}
    ):
        raise ValueError("Manifest mismatch")
    result = json.loads(parts["campaign.json"])
    if not isinstance(result, dict) or any(
        not isinstance(manifest.get(k), str)
        or not re.fullmatch("[0-9a-f]{32}", manifest[k])
        for k in ("job", "org", "project")
    ):
        raise ValueError("Invalid evidence identity")
    if (
        result.pop("result_sha256") != manifest["result_sha256"]
        or sha(encode(result)) != manifest["result_sha256"]
        or result["manifest_sha256"] != sha(encode(manifest["config"]))
    ):
        raise ValueError("Invalid result digest")
    cfg = manifest["config"]
    checks = json.loads(parts["validation.json"])
    if (
        cfg["snapshot_sha256"] != sha(encode(cfg["snapshot"]))
        or cfg["input_sha256"]
        != sha(encode({k: v for k, v in cfg.items() if k != "input_sha256"}))
        or manifest["validation_runtime_matches"]
        != (checks["identity"] == cfg["identity"])
    ):
        raise ValueError("Invalid validation or snapshot binding")
    if manifest["schema"] == 2:
        review = manifest["review"]
        if (
            manifest["boundaries"]
            != {k: boundary(cfg["snapshot"]["scenarios"][k]) for k in cfg["specs"]}
            or review["decision"] not in ("approve", "reject", "pending")
            or checks["counts"]
            != {
                status: sum(row["status"] == status for row in checks["checks"])
                for status in ("PASS", "FAIL", "SKIPPED")
            }
            or manifest["baseline"] != cfg["plan"]["baseline"]
            or manifest["validation_counts"] != checks["counts"]
            or manifest["capability_counts"] != checks["capabilities"]["counts"]
            or manifest["open_gaps"] != checks["open_gaps"]
            or (
                review["decision"] != "pending"
                and (
                    review["gate"] != result["gate"]
                    or review["snapshot_sha256"] != cfg["snapshot_sha256"]
                    or review["baseline"] != manifest["baseline"]
                    or review["result_sha256"] != manifest["result_sha256"]
                    or review["manifest_sha256"] != result["manifest_sha256"]
                )
            )
        ):
            raise ValueError("Invalid report binding")
    return dict(
        notice=NOTICE,
        review=manifest.get("review"),
        validation_counts=checks["counts"],
        validation_runtime_matches=manifest["validation_runtime_matches"],
        verified=True,
        signature=manifest["signature"],
        sha256=sha(raw),
        job=manifest["job"],
    )


def location(row):
    parts = [row[k] for k in ("org", "project", "id")]
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", x) for x in parts):
        raise ValueError("Invalid object ID")
    name = "/".join(parts) + ".zip"
    root = Path(os.getenv("ENTERPRISE_DIR") or "runs/enterprise").absolute()
    if root.resolve() != root:
        raise ValueError("Invalid storage root")
    path = root / name
    if path.resolve() != path:
        raise ValueError("Symlink rejected")
    return "enterprise/" + name, path


def store(queue, row, raw):
    name, path = location(row)
    if queue:
        queue.s3.put_object(
            queue.bucket,
            name,
            io.BytesIO(raw),
            len(raw),
            content_type="application/zip",
        )
    else:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.fdopen(
            os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
        ) as f:
            f.write(raw)


def load(queue, row):
    name, path = location(row)
    if queue:
        obj = queue.s3.get_object(queue.bucket, name)
        try:
            data = obj.read(LIMIT + 1)
        finally:
            obj.close()
            obj.release_conn()
    else:
        check(
            path.is_file() and path.stat().st_size <= LIMIT,
            409,
            "Invalid stored evidence",
        )
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
            data = f.read(LIMIT + 1)
    check(
        len(data) == row["size"] and sha(data) == row["sha256"],
        409,
        "Stored evidence failed integrity check",
    )
    return data


def remove(queue, row):
    name, path = location(row)
    if queue:
        queue.s3.remove_object(queue.bucket, name)
    else:
        path.unlink(missing_ok=True)


class Build(Data):
    job: str = Field(min_length=1, max_length=128)


def existing_package(c, org, project, job):
    # Preserve pre-review evidence while allowing a separate reviewed package.
    if job["review"]["decision"] == "pending":
        return one(c, s.artifacts, org, project=project, job=job["id"])
    marker = one(
        c, s.records, org, project=project, kind="reviewed_package", code=job["id"]
    )
    if marker:
        return scoped(
            c,
            s.artifacts,
            org,
            project=project,
            job=job["id"],
            id=marker["content"]["id"],
        )


@router.post(BASE + "/evidence")
def build(org: str, project: str, r: Request, data: Build):
    with tx(r, org, "run", project) as c:
        job = dict(
            getjob(c, org, project, data.job),
            review=review_for(c, org, project, data.job),
        )
        check(job["state"] == "completed", 409)
        logs = d.rows(
            c, s.events, s.events.c.org == org, s.events.c.resource == data.job
        )
        old = existing_package(c, org, project, job)
        if old:
            return dict(old)
    raw = bundle(job, logs, validation())
    row = dict(
        id=d.uid(),
        org=org,
        project=project,
        job=data.job,
        mime="application/zip",
        size=len(raw),
        sha256=sha(raw),
        actor=r.state.workspace_actor,
        expires=job["expires"],
    )
    with tx(r, org, "run", project) as c:
        getjob(c, org, project, data.job)
        check(
            review_for(c, org, project, data.job) == job["review"],
            409,
            "Review changed. Build again.",
        )
        old = existing_package(c, org, project, job)
        if old:
            return dict(old)
        store(r.app.state.product.queue, row, raw)
        fields = row.copy()
        key = fields.pop("id")
        d.put(c, s.artifacts, key, **fields)
        if job["review"]["decision"] != "pending":
            append(c, org, project, "reviewed_package", data.job, dict(id=key))
        audit(c, org, "evidence.created", key, r)
    return row


@router.get(BASE + "/evidence")
def evidence(
    org: str,
    project: str,
    r: Request,
    offset: int = Query(0, ge=0, le=1000000),
    limit: int = Query(200, ge=1, le=200),
):
    with tx(r, org, "evidence", project) as c:
        t = s.artifacts
        return [
            dict(x)
            for x in c.execute(
                select(t)
                .filter_by(org=org, project=project)
                .where(t.c.expires > d.now())
                .order_by(t.c.created.desc(), t.c.id.desc())
                .offset(offset)
                .limit(limit)
            ).mappings()
        ]


@router.get(BASE + "/evidence/{key}")
def download(org: str, project: str, key: str, r: Request):
    with tx(r, org, "evidence", project) as c:
        row = scoped(c, s.artifacts, org, project=project, id=key)
        check(row["expires"] > d.now(), 410)
        audit(c, org, "evidence.download", key, r)
    try:
        data = load(r.app.state.product.queue, row)
        verify_bundle(data, trusted())
    except Exception:
        raise HTTPException(
            409, "Stored package failed integrity or signature policy"
        ) from None
    return StreamingResponse(
        (data[i : i + 65536] for i in range(0, len(data), 65536)),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{key}.zip"',
            "Content-Length": str(len(data)),
        },
    )


@router.post(PREFIX + "/verify")
def validate(r: Request, raw: bytes = Body(media_type="application/zip")):
    from .access import actor

    with r.app.state.product.db.tx() as c:
        from .access import factor, federation

        if r.cookies.get("sf_federated"):
            federation(c, r)
        else:
            factor(c, r, actor(r))
    try:
        return verify_bundle(raw, trusted())
    except Exception:
        raise HTTPException(
            422, "Invalid bundle or missing trusted signature"
        ) from None


@router.get(PREFIX + "/{org}/access-review")
def review(org: str, r: Request):
    with tx(r, org, "audit") as c:
        rows = d.rows(c, s.members, s.members.c.org == org, limit=None)
        audit(c, org, "access.export", org, r)
        return attachment(
            csv_text(rows, ["email", "role", "status", "origin", "created"]),
            "text/csv",
            "access-review.csv",
        )
