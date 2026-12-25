"""Append-only project definitions and reproducible comparison inputs."""

import csv
import io
import json
from typing import Literal, Annotated
from dataclasses import asdict
from fastapi import Query, Request, APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import Field, model_validator
from sqlalchemy import select, func
from ...product import db as d
from ...product.routes import Data
from ...analysis.identity import digest, identity
from ...analysis.config import Config
from .. import schema as s
from ..access import PREFIX, tx, check, audit
from ..exports import report
from ..benches import PROFILES

BASE = PREFIX + "/{org}/projects/{project}"
router = APIRouter(prefix=BASE)
Code = Annotated[str, Field(pattern="^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")]
Text = Annotated[str, Field(max_length=3000)]
Metric = Literal[
    "fuel_kg",
    "fuel_used_kg",
    "min_battery_wh",
    "max_temperature_k",
    "max_q_pa",
    "closest_m",
    "final_altitude_m",
    "altitude_error_m",
    "pointing_deg",
    "probability",
    "success",
    "runtime_s",
    "missed_deadlines",
    "max_jitter_s",
    "validation_failures",
    "range_difference_m",
    "time_difference_s",
    "max_position_error_m",
    "pass_count",
    "access_duration_s",
    "position_error_m",
    "covariance_psd",
    "delta_v_error_mps",
    "watchdog_cycles",
    "rejected_commands",
]


class Record(Data):
    key: Code
    title: str = Field(min_length=1, max_length=180)
    archived: bool = False


class Requirement(Record):
    units: Annotated[str, Field(max_length=40)] = ""
    assumptions: Text = ""
    text: Text = ""
    rationale: Text = ""
    source: Text = ""
    category: Literal[
        "functional", "performance", "safety", "interface", "environmental"
    ] = "performance"
    method: Literal["analysis", "test", "inspection", "demo"] = "analysis"
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    status: Literal["draft", "approved", "retired"] = "approved"
    scenario: Code | None = None
    metric: Metric | None = None
    op: Literal[">=", "<=", "="] = ">="
    threshold: float | None = None
    tolerance: float = Field(default=0, ge=0)
    evidence: list[Code] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def pairing(self):
        if (self.metric is None) != (self.threshold is None):
            raise ValueError("Expected metric and threshold")
        return self


class Hazard(Record):
    owner: Annotated[str, Field(max_length=120)] = ""
    reviewer: Annotated[str, Field(max_length=120)] = ""
    cause: Text
    effect: Text
    severity: int = Field(ge=1, le=5)
    likelihood: int = Field(ge=1, le=5)
    detection: int = Field(ge=1, le=5)
    mitigations: Text = ""
    requirements: list[Code] = Field(default_factory=list, max_length=32)
    tests: list[Code] = Field(default_factory=list, max_length=32)
    evidence: list[Code] = Field(default_factory=list, max_length=32)
    review: Literal["open", "reviewed", "accepted"] = "open"


class Scenario(Record):
    description: Text = ""
    expected_evidence: Text = ""
    assumptions: Text = ""
    limitations: Text = ""
    requirements: list[Code] = Field(default_factory=list, max_length=32)
    kind: Literal[
        "analysis",
        "validation",
        "sil",
        "apophis",
        "ground",
        "estimation",
        "thermal",
        "trajectory",
        "hil",
    ] = "analysis"
    config: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid(self):
        if self.kind == "analysis":
            if self.config.get("gravity_file"):
                raise ValueError("Local file references disabled")
            self.config = asdict(Config(**self.config))
        elif self.kind == "sil":
            from ...analysis.flight_software import Hardware

            self.config = Hardware.model_validate(self.config, strict=True).model_dump(
                mode="json"
            )
        elif self.kind in PROFILES:
            self.config = (
                PROFILES[self.kind]
                .model_validate(self.config, strict=True)
                .model_dump()
            )
        elif self.config:
            raise ValueError("Validation has no overrides")
        return self


class Import(Data):
    format: Literal["json", "csv"] = "json"
    data: list[dict] | str
    revise: bool = Field(False, strict=True)
    preview: bool = Field(False, strict=True)
    expected_version: int | None = Field(None, ge=0, strict=True)


class Baseline(Data):
    name: Code


KINDS = {"requirements": Requirement, "hazards": Hazard, "scenarios": Scenario}


def current(c, org, project, kind=None, offset=0, limit=None):
    t = s.records
    v = (
        func.row_number()
        .over(partition_by=(t.c.kind, t.c.code), order_by=t.c.version.desc())
        .label("rank")
    )
    q = (
        select(t, v)
        .where(
            t.c.org == org,
            t.c.project == project,
            t.c.kind.in_([kind] if kind else KINDS),
        )
        .subquery()
    )
    out: dict[str, dict] = {k: {} for k in KINDS}
    query = (
        select(q)
        .where(q.c.rank == 1, q.c.content["archived"].as_boolean().is_(False))
        .order_by(q.c.code, q.c.kind)
    )
    total = 0
    for x in c.execute(query.offset(offset).limit(limit)).mappings():
        total += len(json.dumps(x["content"]))
        check(
            total <= 4194304,
            413,
            "Definition set too large. Reduce the page or archive unused definitions.",
        )
        if not x["content"]["archived"]:
            out[x["kind"]][x["code"]] = dict(
                x["content"], version=x["version"], digest=x["digest"]
            )
    return out


def append(c, org, project, kind, key, content, revise=False):
    t = s.records
    version = (
        c.scalar(
            select(func.max(t.c.version)).filter_by(
                org=org, project=project, kind=kind, code=key
            )
        )
        or 0
    )
    check(revise or not version, 409, "Duplicate key. Select revision to update.")
    h = digest(dict(content=content, version=version + 1))
    return d.put(
        c,
        t,
        org=org,
        project=project,
        kind=kind,
        code=key,
        version=version + 1,
        content=content,
        digest=h,
    )


def read(data, model):
    line = 0
    try:
        if data.format == "csv":
            if not isinstance(data.data, str):
                raise ValueError
            reader = csv.DictReader(io.StringIO(data.data), strict=True)
            fields = reader.fieldnames
            if (
                not fields
                or not {"key", "title"} <= set(fields)
                or len(set(fields)) != len(fields)
                or not set(fields) <= set(model.model_fields)
            ):
                raise ValueError
            items = []
            for line, row in enumerate(reader, 1):
                if None in row or None in row.values():
                    raise ValueError
                item = {}
                for k, v in row.items():
                    if v == "":
                        continue
                    if k == "archived" and v in ("True", "False", "true", "false"):
                        v = v.lower() == "true"
                    elif k in (
                        "severity",
                        "likelihood",
                        "detection",
                        "threshold",
                        "tolerance",
                        "config",
                        "requirements",
                        "tests",
                        "evidence",
                    ):
                        v = json.loads(v)
                    elif v.startswith("'") and v[1:].lstrip().startswith(
                        ("=", "-", "+", "@")
                    ):
                        v = v[1:]
                    item[k] = v
                items.append(item)
                if len(items) > 200:
                    raise ValueError
        else:
            items = data.data
        if not isinstance(items, list) or not 1 <= len(items) <= 200:
            raise ValueError
        objects = []
        keys = set()
        for line, item in enumerate(items, 1):
            obj = model.model_validate(item, strict=True).model_dump(mode="json")
            if obj["key"] in keys:
                raise HTTPException(
                    422, f"Duplicate key at record {line}. No records saved."
                )
            keys.add(obj["key"])
            objects.append(obj)
        return objects
    except (
        TypeError,
        KeyError,
        ValueError,
        OverflowError,
        AttributeError,
        csv.Error,
        RecursionError,
    ):
        reason = (
            f"Check record {line} for invalid fields or types."
            if line
            else "Expected 1–200 JSON records or CSV with unique known headers including key and title."
        )
        raise HTTPException(422, reason + " No records saved.") from None


@router.post("/records/{kind}")
def save(org: str, project: str, kind: str, r: Request, data: Import):
    check(kind in KINDS, 404)
    with tx(r, org, "write", project) as c:

        def rejected(code, message):
            return JSONResponse(
                status_code=code,
                content=dict(
                    detail=message,
                    saved=0,
                    created=0,
                    updated=0,
                    skipped=0,
                    errors=[message],
                    preview=data.preview,
                ),
            )

        try:
            items = read(data, KINDS[kind])
        except HTTPException as exc:
            return rejected(exc.status_code, exc.detail)
        ids = {key for item in items for key in item.get("evidence", [])}
        if ids:
            t = s.artifacts
            valid = set(
                c.scalars(
                    select(t.c.id).where(
                        t.c.org == org,
                        t.c.project == project,
                        t.c.id.in_(ids),
                        t.c.expires > d.now(),
                    )
                )
            )
            check(ids == valid, 404, "Evidence unavailable")
        t = s.records
        versions = dict(
            c.execute(
                select(t.c.code, func.max(t.c.version))
                .where(
                    t.c.org == org,
                    t.c.project == project,
                    t.c.kind == kind,
                    t.c.code.in_([x["key"] for x in items]),
                )
                .group_by(t.c.code)
            ).all()
        )
        if versions and not data.revise:
            return rejected(
                409, "Duplicate key. Select revision to update. No records saved."
            )
        if data.expected_version is not None:
            check(
                len(items) == 1
                and versions.get(items[0]["key"], 0) == data.expected_version,
                409,
                "Revision changed. Reload before saving.",
            )
        summary = dict(
            created=len(items) - len(versions),
            updated=len(versions),
            skipped=0,
            errors=[],
            preview=data.preview,
        )
        if data.preview:
            return dict(saved=0, **summary)
        for item in items:
            key = append(c, org, project, kind, item["key"], item, data.revise)
            audit(c, org, kind + ".saved", key, r)
        return dict(saved=len(items), **summary)


@router.get("/records/{kind}")
def records(
    org: str,
    project: str,
    kind: str,
    r: Request,
    format: str = "json",
    history: bool = False,
    offset: int = Query(0, ge=0, le=1000000),
    limit: int = Query(1000, ge=1, le=1000),
    metadata: bool = False,
):
    check(kind in KINDS, 404)
    with tx(r, org, "trace", project) as c:
        if history:
            t = s.records
            return [
                dict(x)
                for x in c.execute(
                    select(t)
                    .filter_by(org=org, project=project, kind=kind)
                    .order_by(t.c.code, t.c.version.desc())
                    .offset(offset)
                    .limit(limit)
                ).mappings()
            ]
        fields = list(KINDS[kind].model_fields)
        if metadata:
            fields.extend(["version", "digest"])
        items = [
            {k: v for k, v in x.items() if k in fields}
            for x in current(c, org, project, kind, offset, limit)[kind].values()
        ]
        if kind == "hazards" and format in ("html", "pdf"):
            fields.append("rpn")
            for row in items:
                row["rpn"] = row["severity"] * row["likelihood"] * row["detection"]
        return report(kind, items, fields, format)


@router.post("/baselines")
def baseline(org: str, project: str, r: Request, data: Baseline):
    with tx(r, org, "write", project) as c:
        snap = current(c, org, project)
        check(
            len(json.dumps(snap)) <= 1048576,
            413,
            "Baseline exceeds campaign manifest limit",
        )
        key = append(c, org, project, "baseline", data.name, snap)
        audit(c, org, "baseline.created", key, r)
        return dict(id=key, digest=digest(snap))


@router.get("/baselines")
def baselines(org: str, project: str, r: Request):
    with tx(r, org, "trace", project) as c:
        return [
            dict(id=x["id"], name=x["code"], digest=digest(x["content"]))
            for x in d.rows(
                c,
                s.records,
                s.records.c.org == org,
                s.records.c.project == project,
                s.records.c.kind == "baseline",
            )
        ]


def evaluate(req, value):
    if (
        not req["metric"]
        or req["status"] != "approved"
        or req["method"] in ("demo", "inspection")
    ):
        return "SKIPPED"
    if value is None:
        return "UNAVAILABLE"
    t = req["threshold"]
    tol = req["tolerance"]
    return (
        "PASS"
        if {">=": value >= t - tol, "<=": value <= t + tol, "=": abs(value - t) <= tol}[
            req["op"]
        ]
        else "FAIL"
    )


def matrix(snap, job=None, physics=None, by_case=None, artifacts=None):
    rows = []
    links = set()
    for k, req in snap["requirements"].items():
        case = req["scenario"]
        links.add(case)
        if by_case is not None:
            job = by_case.get(case)
        cfg = job["config"] if job else {}
        old = cfg.get("snapshot", {})
        results = job["result"].get("scenarios", {}) if job else {}
        item = results.get(case, {})
        value = item.get("metrics", {}).get(req["metric"])
        status = evaluate(req, value)
        if job and (
            req["digest"] != old["requirements"].get(k, {}).get("digest")
            or (case and old["scenarios"].get(case) != snap["scenarios"].get(case))
            or (physics and cfg["identity"] != physics)
        ):
            status = "STALE"
        rows.append(
            dict(
                key=k,
                version=req["version"],
                scenario=case,
                units=req.get("units", ""),
                metric=req["metric"],
                op=req["op"],
                threshold=req["threshold"],
                tolerance=req["tolerance"],
                measured=value,
                status=status,
                run=job["id"] if item else None,
                run_hash=item.get("sha256"),
                evidence=sorted(
                    set(
                        req["evidence"]
                        + ((artifacts or {}).get(job["id"], []) if job and item else [])
                    )
                ),
            )
        )
    hazards = [
        dict(h, rpn=h["severity"] * h["likelihood"] * h["detection"])
        for h in snap["hazards"].values()
    ]
    return dict(
        rows=rows,
        hazards=hazards,
        orphan_tests=sorted(set(snap["scenarios"]) - links),
        revalidate=[
            x["key"] for x in rows if x["status"] in ("STALE", "UNAVAILABLE", "FAIL")
        ],
    )


@router.get("/matrix")
def trace(org: str, project: str, r: Request, job: str = "", format: str = "json"):
    with tx(r, org, "trace", project) as c:
        from ..campaigns import intact, review_for

        snap = current(c, org, project)
        t = s.jobs
        v = s.records
        event = s.events
        # Audit sequence orders completions even if two jobs finish in the same second.
        q = (
            select(t, v.c.content.label("anchor"))
            .join(
                v,
                (v.c.org == t.c.org)
                & (v.c.project == t.c.project)
                & (v.c.kind == "verdict")
                & (v.c.code == t.c.id),
            )
            .join(
                event,
                (event.c.org == t.c.org)
                & (event.c.resource == t.c.id)
                & (event.c.action == "campaign.completed"),
            )
            .where(
                t.c.org == org,
                t.c.project == project,
                t.c.state == "completed",
                t.c.expires > d.now(),
            )
            .order_by(event.c.seq.desc())
        )
        needed = {x["scenario"] for x in snap["requirements"].values() if x["scenario"]}
        by_case = {}
        selected = None
        if needed or job:
            for x in c.execute(q.where(t.c.id == job) if job else q).mappings():
                check(intact(c, x, x["anchor"]), 409, "Campaign integrity check failed")
                found = needed.intersection(x["config"]["specs"])
                if job or found:
                    selected = x
                    for case in found:
                        by_case[case] = x
                    needed -= found
                if not needed or job:
                    break
        check(not job or selected, 404)
        links: dict[str, list[str]] = {}
        for row in c.execute(
            select(s.artifacts.c.job, s.artifacts.c.id)
            .filter_by(org=org, project=project)
            .where(s.artifacts.c.expires > d.now())
        ):
            links.setdefault(row.job, []).append(row.id)
        result = matrix(snap, selected, identity(), None if job else by_case, links)
        from ..benches import NOTICE, boundary

        result["notice"] = NOTICE
        reviews = {
            key: review_for(c, org, project, key)
            for key in {x["id"] for x in by_case.values()}
        }
        for row in result["rows"]:
            run = by_case.get(row["scenario"])
            if run:
                row.update(
                    review=reviews[run["id"]],
                    result_sha256=run["result"]["result_sha256"],
                    gate=run["result"]["gate"],
                    boundary=boundary(
                        run["config"]["snapshot"]["scenarios"][row["scenario"]]
                    ),
                )
            else:
                row.update(
                    review=None, result_sha256=None, gate=None, boundary="No run"
                )
        if format == "json":
            return result
        for row in result["rows"]:
            row["notice"] = NOTICE
        return report(
            "traceability",
            result["rows"],
            list(result["rows"][0]) if result["rows"] else ["key", "status"],
            format,
        )
