"""Append-only project definitions and reproducible comparison inputs."""

import csv, io, json
from typing import Literal, Annotated
from dataclasses import asdict
from fastapi import Request, APIRouter, HTTPException
from pydantic import Field, model_validator
from sqlalchemy import select, func
from ...product import db as d
from ...product.routes import Data
from ...analysis.identity import digest, identity
from ...analysis.config import Config
from .. import schema as s
from ..access import PREFIX, tx, check, audit
from ..exports import report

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
]


class Record(Data):
    key: Code
    title: str = Field(min_length=1, max_length=180)
    archived: bool = False


class Requirement(Record):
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
    kind: Literal["analysis", "validation", "sil"] = "analysis"
    config: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid(self):
        if self.kind == "analysis":
            self.config = asdict(Config(**self.config))
        elif self.kind == "sil":
            from ...analysis.flight_software import Hardware

            self.config = Hardware.model_validate(self.config).model_dump(mode="json")
        elif self.config:
            raise ValueError("Validation has no overrides")
        return self


class Import(Data):
    format: Literal["json", "csv"] = "json"
    data: list[dict] | str
    revise: bool = False


class Baseline(Data):
    name: Code


KINDS = {"requirements": Requirement, "hazards": Hazard, "scenarios": Scenario}


def current(c, org, project):
    t = s.records
    v = (
        func.row_number()
        .over(partition_by=(t.c.kind, t.c.code), order_by=t.c.version.desc())
        .label("rank")
    )
    q = (
        select(t, v)
        .where(t.c.org == org, t.c.project == project, t.c.kind.in_(KINDS))
        .subquery()
    )
    out: dict[str, dict] = {k: {} for k in KINDS}
    for x in c.execute(select(q).where(q.c.rank == 1).order_by(q.c.code)).mappings():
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
    try:
        if data.format == "csv":
            if not isinstance(data.data, str):
                raise ValueError
            reader = csv.DictReader(io.StringIO(data.data), strict=True)
            fields = reader.fieldnames
            if (
                not fields
                or len(set(fields)) != len(fields)
                or not set(fields) <= set(model.model_fields)
            ):
                raise ValueError
            items = []
            for row in reader:
                if None in row or None in row.values():
                    raise ValueError
                item = {}
                for k, v in row.items():
                    if v == "":
                        continue
                    if k in ("config", "requirements", "tests", "evidence"):
                        v = json.loads(v)
                    elif v.startswith("'") and v[1:].lstrip().startswith(
                        ("=", "-", "+", "@")
                    ):
                        v = v[1:]
                    item[k] = v
                items.append(item)
        else:
            items = data.data
        if not isinstance(items, list) or not 1 <= len(items) <= 200:
            raise ValueError
        objects = [model.model_validate(x).model_dump(mode="json") for x in items]
        if len({x["key"] for x in objects}) != len(objects):
            raise ValueError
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
        raise HTTPException(422, "Invalid record or duplicate key") from None


@router.post("/records/{kind}")
def save(org: str, project: str, kind: str, r: Request, data: Import):
    check(kind in KINDS, 404)
    with tx(r, org, "write", project) as c:
        items = read(data, KINDS[kind])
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
        for item in items:
            key = append(c, org, project, kind, item["key"], item, data.revise)
            audit(c, org, kind + ".saved", key, r)
        return dict(saved=len(items))


@router.get("/records/{kind}")
def records(
    org: str,
    project: str,
    kind: str,
    r: Request,
    format: str = "json",
    history: bool = False,
):
    check(kind in KINDS, 404)
    with tx(r, org, "trace", project) as c:
        if history:
            return d.rows(
                c,
                s.records,
                s.records.c.org == org,
                s.records.c.project == project,
                s.records.c.kind == kind,
                limit=None,
            )
        fields = list(KINDS[kind].model_fields)
        items = [
            {k: v for k, v in x.items() if k in fields}
            for x in current(c, org, project)[kind].values()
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
        from ..campaigns import intact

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
        if format == "json":
            return result
        return report(
            "traceability",
            result["rows"],
            list(result["rows"][0]) if result["rows"] else ["key", "status"],
            format,
        )
