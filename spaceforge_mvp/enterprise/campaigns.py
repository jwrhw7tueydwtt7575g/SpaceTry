"""Bounded, durable SQL work queue shared by the local server and cloud worker."""

import hashlib
import math
import os
import json
import time
import threading
import logging
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree as ET
from typing import Literal
from fastapi import Query, Request, APIRouter
from pydantic import Field, StrictFloat
from sqlalchemy import select, func
from ..analysis.identity import digest, identity
from ..analysis.config import Config
from ..analysis.missions import Cancelled
from ..analysis.montecarlo import campaign
from ..analysis.validation import validation
from ..product import db as d
from ..product.routes import Data
from . import schema as s
from .access import tx, check, audit, scoped, attachment, one
from .traceability import BASE, Code, Metric, current, matrix, append
from .exports import report
from .benches import PROFILES, bench, boundary, NOTICE

router = APIRouter(prefix=BASE + "/campaigns")


class Run(Data):
    name: Code
    scenarios: list[Code] = Field(min_length=1, max_length=12)
    baseline: str = Field("", pattern="^(?:[a-f0-9]{32})?$")
    compare: str = Field("", pattern="^(?:[a-f0-9]{32})?$")
    limits: dict[Metric, StrictFloat] = Field(default_factory=dict)
    workers: int = Field(1, strict=True, ge=1, le=2)
    timeout: float = Field(300.0, strict=True, ge=0.01, le=1800)
    retries: int = Field(0, strict=True, ge=0, le=2)
    delay: int = Field(0, strict=True, ge=0, le=604800)


def filehash(p):
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def manifest(snapshot, data, reference=None):
    root = Path(__file__).resolve().parents[1]
    cfg = dict(
        version=1,
        reference=reference or {},
        identity=identity(),
        snapshot=snapshot,
        snapshot_sha256=digest(snapshot),
        plan=data.model_dump(),
        specs={
            k: dict(
                sha256=digest(snapshot["scenarios"][k]),
                seed=snapshot["scenarios"][k]["config"].get("seed"),
            )
            for k in data.scenarios
        },
        detector_sha256=filehash(root / "mission/vision/models/asteroid_yolo.onnx"),
        requirements_sha256=filehash(root.parent / "requirements.txt"),
        enterprise_sha256=digest(
            {
                str(p.relative_to(root)): filehash(p)
                for p in sorted((root / "enterprise").rglob("*.py"))
            }
        ),
        image_digest=os.getenv("SPACEFORGE_IMAGE_DIGEST") or None,
        git_revision=os.getenv("SPACEFORGE_REVISION") or None,
    )

    if any(snapshot["scenarios"][k]["kind"] == "apophis" for k in data.scenarios):
        cfg["encounter_files"] = {
            name: filehash(root / "mission" / name)
            for name in ("encounters.py", "apophis.json")
        }
    return dict(cfg, input_sha256=digest(cfg))


def validate_manifest(cfg):
    if not isinstance(cfg, dict) or cfg.get("input_sha256") != digest(
        {k: v for k, v in cfg.items() if k != "input_sha256"}
    ):
        raise ValueError("Changed manifest")
    plan = Run(**cfg["plan"])
    from .traceability import Scenario

    if (
        len(set(plan.scenarios)) != len(plan.scenarios)
        or any(v < 0 for v in plan.limits.values())
        or (plan.limits and not plan.compare)
    ):
        raise ValueError("Invalid replay plan")
    for name in plan.scenarios:
        scenario = cfg["snapshot"]["scenarios"][name]
        Scenario.model_validate(
            {k: v for k, v in scenario.items() if k not in ("version", "digest")},
            strict=True,
        )
    if manifest(cfg["snapshot"], plan, cfg["reference"]) != cfg:
        raise ValueError("Changed manifest or runtime")
    return plan


def execute(case, cancel, progress, live=None):
    start = time.monotonic()
    if case["kind"] == "validation":
        payload = validation()
        metrics = dict(
            validation_failures=payload["counts"]["FAIL"],
            success=int(payload["counts"]["FAIL"] == 0),
        )
    elif case["kind"] in PROFILES:
        payload, metrics = bench(case["kind"], case["config"])
    elif case["kind"] == "sil":
        from ..analysis.flight_software import Hardware, exercise

        payload = exercise(
            Hardware.model_validate(case["config"]), cancel, progress, live=live
        )
        metrics = dict(success=int(payload["verdict"] == "PASS"), **payload["timing"])
    else:
        cfg = Config(**case["config"])
        x = campaign(cfg, cancel, progress)
        h = x["history"][-1]
        summary = x["summary"]
        mc = x.get("monte_carlo", {})
        metrics = dict(
            success=int(summary["success"]),
            fuel_kg=h["fuel_kg"],
            min_battery_wh=summary["min_battery_wh"],
            fuel_used_kg=summary["fuel_used_kg"],
            final_altitude_m=summary["final_altitude_m"],
            max_temperature_k=summary["temperature_k"][1],
            closest_m=summary["closest_m"],
            max_q_pa=max(
                [p["pressure_pa"] for p in x["history"]]
                + [e["pressure_pa"] for e in x["events"] if "pressure_pa" in e]
            ),
            pointing_deg=math.degrees(2 * math.acos(min(1, abs(h["q"][0])))),
            probability=mc.get("probability"),
        )
        if cfg.mission in ("leo", "meo", "orbit", "insertion"):
            metrics["altitude_error_m"] = abs(
                h["altitude_m"]
                - 1000 * {"leo": 400, "meo": 20200}.get(cfg.mission, cfg.altitude_km)
            )
        payload = dict(
            summary=summary,
            events=x["events"][:200],
            sensitivity=x["sensitivity"],
            monte_carlo={
                k: v for k, v in mc.items() if k not in ("extremes", "trials")
            },
            trajectory_sha256=digest(x["history"]),
        )
    progress(1)
    return dict(
        metrics=dict(metrics, runtime_s=time.monotonic() - start),
        data=payload,
        boundary=boundary(case),
        notice=NOTICE,
        sha256=digest(payload),
    )


def compare(results, reference, limits, trace):
    checks = [x["status"] for x in trace["rows"]]
    verdict = (
        "FAIL"
        if "FAIL" in checks
        or any(not x["metrics"]["success"] for x in results.values())
        else "REVIEW"
        if any(x != "PASS" for x in checks) or not checks
        else "PASS"
    )
    if verdict == "PASS" and any(
        i.get("data", {}).get("counts", {}).get("SKIPPED") for i in results.values()
    ):
        verdict = "REVIEW"
    rows = []
    for name, item in results.items():
        other = reference.get(name, {})
        for k in sorted(set(item["metrics"]) | set(limits)):
            val = item["metrics"].get(k)
            old = other.get("metrics", {}).get(k)
            diff = val - old if val is not None and old is not None else None
            status = "OBSERVED"
            if k in limits:
                status = (
                    "REVIEW"
                    if diff is None
                    else "PASS"
                    if abs(diff) <= limits[k]
                    else "FAIL"
                )
                if k == "probability" and status == "FAIL":
                    a, b = (z["data"]["monte_carlo"]["wilson95"] for z in (item, other))
                    if a is None or b is None or max(a[0], b[0]) <= min(a[1], b[1]):
                        status = "REVIEW"
            elif reference and not other:
                status = "REVIEW"
            if status == "FAIL" or status == "REVIEW" and verdict == "PASS":
                verdict = status
            rows.append(
                dict(
                    scenario=name,
                    metric=k,
                    baseline=old,
                    candidate=val,
                    delta=diff,
                    limit=limits.get(k),
                    status=status,
                )
            )
    for name in sorted(set(reference) - set(results)):
        rows.append(
            dict(
                scenario=name,
                metric="missing scenario",
                baseline=None,
                candidate=None,
                delta=None,
                limit=None,
                status="REVIEW",
            )
        )
        if verdict == "PASS":
            verdict = "REVIEW"
    return dict(gate=verdict, comparison=rows)


def replay(cfg, cancel=lambda: False, notify=lambda n: None, live=None):
    plan = validate_manifest(cfg)
    snapshot = cfg["snapshot"]
    fractions = dict.fromkeys(plan.scenarios, 0.0)
    lock = threading.Lock()

    def run(k):
        if cancel():
            raise Cancelled

        def progress(x):
            with lock:
                fractions[k] = x
                notify(int(99 * sum(fractions.values()) / len(fractions)))

        return execute(snapshot["scenarios"][k], cancel, progress, live)

    with ThreadPoolExecutor(plan.workers) as pool:
        return dict(zip(plan.scenarios, pool.map(run, plan.scenarios)))


class Workbench:
    def __init__(self, db, queue=None):
        self.queue = queue
        self.swept = 0.0
        self.db = db
        self.stop = threading.Event()
        self.thread = threading.Thread(
            target=self.loop, daemon=True, name="enterprise-queue"
        )

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join(4)

    def loop(self):
        while not self.stop.wait(0.2):
            try:
                if time.monotonic() - self.swept > 60:
                    from .lifecycle import sweep

                    self.swept = time.monotonic()
                    sweep(self.db, self.queue)
                with self.db.tx() as c:
                    t = s.jobs
                    expired = select(t).where(t.c.state == "running", t.c.due < d.now())
                    for x in c.execute(expired).mappings():
                        d.change(c, t, x["id"], state="timeout")
                        audit(
                            c,
                            x["org"],
                            "campaign.timeout",
                            x["id"],
                            actor_id=x["actor"],
                        )
                    job = (
                        c.execute(
                            select(t)
                            .where(t.c.state == "queued", t.c.due <= d.now())
                            .order_by(t.c.due, t.c.created)
                            .limit(1)
                        )
                        .mappings()
                        .first()
                    )
                    if not job:
                        continue
                    anchor = one(
                        c,
                        s.records,
                        job["org"],
                        project=job["project"],
                        kind="submission",
                        code=job["id"],
                    )
                    if not anchor or anchor["content"] != dict(
                        manifest_sha256=digest(job["config"]), actor=job["actor"]
                    ):
                        d.change(
                            c,
                            t,
                            job["id"],
                            state="failed",
                            result={"error": "Submission integrity failure"},
                        )
                        audit(
                            c,
                            job["org"],
                            "campaign.rejected",
                            job["id"],
                            actor_id="worker",
                        )
                        continue
                    d.change(
                        c,
                        t,
                        job["id"],
                        state="running",
                        due=d.now() + math.ceil(job["config"]["plan"]["timeout"]) + 15,
                    )
                self.process(job)
            except Exception as e:
                logging.getLogger(__name__).error(
                    "Campaign queue error %s", type(e).__name__
                )
                self.stop.wait(2)

    def process(self, job):
        key = job["id"]
        org = job["org"]
        cfg = job["config"]
        plan = cfg["plan"]
        deadline = time.monotonic() + plan["timeout"]
        last = 0.0
        progress = 0
        abort = False

        def cancel():
            nonlocal last, abort
            now = time.monotonic()
            if now - last > 0.15:
                with self.db.tx() as c:
                    row = d.get(c, s.jobs, key)
                    m = one(c, s.members, org, user_id=job["actor"], status="active")
                    abort = (
                        not m
                        or m["role"] in ("viewer", "auditor")
                        or row["cancel"]
                        or row["state"] != "running"
                        or d.get(c, s.orgs, org)["state"] != "active"
                    )
                last = now
            return abort or now >= deadline or self.stop.is_set()

        def notify(n):
            nonlocal progress
            if n > progress + 1:
                with self.db.tx() as c:
                    d.change(c, s.jobs, key, progress=n)
                progress = n

        def live(values):
            with self.db.tx() as c:
                d.change(c, s.jobs, key, result={"live": values})

        state = "failed"
        result = {}
        for attempt in range(plan["retries"] + 1):
            try:
                results = replay(cfg, cancel, notify, live)
                if cancel():
                    raise Cancelled
                result = dict(
                    scenarios=results,
                    notice=NOTICE,
                    attempts=attempt + 1,
                    manifest_sha256=digest(cfg),
                    reproduce="python3 -m spaceforge_mvp.enterprise.replay manifest.json --sha256 "
                    + digest(cfg),
                )
                trace = matrix(cfg["snapshot"], dict(job, result=result))
                result.update(
                    trace=trace,
                    **compare(results, cfg["reference"], plan["limits"], trace),
                )
                result["result_sha256"] = digest(result)
                state = "completed"
                break
            except Cancelled:
                state = "timeout" if time.monotonic() >= deadline else "cancelled"
                break
            except Exception as exc:
                result = dict(error=type(exc).__name__, attempts=attempt + 1)
        with self.db.tx() as c:
            row = d.get(c, s.jobs, key)
            if row["state"] != "running":
                return
            if row["cancel"]:
                state = "cancelled"
                result = {}
            if state == "completed":
                append(
                    c,
                    org,
                    job["project"],
                    "verdict",
                    key,
                    dict(
                        result_sha256=result["result_sha256"],
                        manifest_sha256=digest(cfg),
                        gate=result["gate"],
                    ),
                )
            d.change(
                c,
                s.jobs,
                key,
                result=result,
                state=state,
                progress=100 if state == "completed" else progress,
            )
            audit(c, org, "campaign." + state, key, actor_id=job["actor"])


def intact(c, x, anchor=None):
    if x["state"] != "completed":
        return False
    anchor = (
        anchor
        or scoped(
            c, s.records, x["org"], project=x["project"], kind="verdict", code=x["id"]
        )["content"]
    )
    submission = scoped(
        c, s.records, x["org"], project=x["project"], kind="submission", code=x["id"]
    )["content"]
    if (
        submission != dict(manifest_sha256=digest(x["config"]), actor=x["actor"])
        or x["result"].get("manifest_sha256") != anchor["manifest_sha256"]
    ):
        return False
    return anchor["manifest_sha256"] == digest(x["config"]) and anchor[
        "result_sha256"
    ] == x["result"].get("result_sha256") == digest(
        {k: v for k, v in x["result"].items() if k != "result_sha256"}
    )


def getjob(c, org, project, key):
    x = scoped(c, s.jobs, org, project=project, id=key)
    check(x["expires"] > d.now(), 410, "Retention expired")
    if x["state"] == "completed":
        check(intact(c, x), 409, "Campaign integrity check failed")
    elif x["state"] in ("running", "queued"):
        anchor = scoped(c, s.records, org, project=project, kind="submission", code=key)
        check(
            anchor["content"]
            == dict(manifest_sha256=digest(x["config"]), actor=x["actor"]),
            409,
            "Submission integrity failure",
        )
    return x


@router.post("", status_code=202)
def submit(
    org: str,
    project: str,
    r: Request,
    data: Run,
    preview: bool = False,
    expected_snapshot: str = Query("", pattern="^(?:[a-f0-9]{64})?$"),
):
    with tx(r, org, "run", project) as c:
        token = r.headers.get("Idempotency-Key")
        if token is not None:
            import re

            check(
                re.fullmatch(r"[A-Za-z0-9_-]{1,64}", token),
                422,
                "Invalid idempotency key",
            )
            request_id = digest([r.state.workspace_actor, token])
            prior = one(
                c, s.records, org, project=project, kind="request", code=request_id
            )
            if prior and not preview:
                check(
                    prior["content"]["plan"] == digest(data.model_dump()),
                    409,
                    "Key reused with different plan",
                )
                return dict(id=prior["content"]["job"])
        tenant = d.get(c, s.orgs, org)
        check(tenant["used"] < tenant["quota"], 429, "Submission quota exhausted")
        check(
            c.scalar(
                select(func.count())
                .select_from(s.jobs)
                .where(s.jobs.c.org == org, s.jobs.c.state.in_(["queued", "running"]))
            )
            < 8,
            429,
            "Queue full",
        )
        snap = (
            scoped(
                c, s.records, org, id=data.baseline, project=project, kind="baseline"
            )["content"]
            if data.baseline
            else current(c, org, project)
        )
        check(
            len(set(data.scenarios)) == len(data.scenarios)
            and set(data.scenarios) <= snap["scenarios"].keys(),
            422,
            "Unknown or repeated scenario",
        )
        check(
            all(v >= 0 for v in data.limits.values())
            and (not data.limits or data.compare),
            422,
            "Use nonnegative changes with a reference run",
        )
        reference = {}
        if data.compare:
            ref = getjob(c, org, project, data.compare)
            check(ref["state"] == "completed", 409)
            for k, x in ref["result"]["scenarios"].items():
                reference[k] = dict(
                    metrics=x["metrics"],
                    sha256=x["sha256"],
                    data=dict(monte_carlo=x["data"].get("monte_carlo", {})),
                )
        cfg = manifest(snap, data, reference)
        check(len(json.dumps(cfg)) <= 1048576, 413)
        check(
            not expected_snapshot or expected_snapshot == cfg["snapshot_sha256"],
            409,
            "Definitions changed. Preview again.",
        )
        if preview:
            return dict(
                snapshot_sha256=cfg["snapshot_sha256"], scenarios=data.scenarios
            )
        key = d.put(
            c,
            s.jobs,
            org=org,
            project=project,
            actor=r.state.workspace_actor,
            state="queued",
            progress=0,
            due=d.now() + data.delay,
            cancel=0,
            result={},
            config=cfg,
            expires=d.now() + data.delay + tenant["retention"] * 86400,
        )
        append(
            c,
            org,
            project,
            "submission",
            key,
            dict(manifest_sha256=digest(cfg), actor=r.state.workspace_actor),
        )
        d.change(c, s.orgs, org, used=tenant["used"] + 1)
        if token:
            append(
                c,
                org,
                project,
                "request",
                request_id,
                dict(job=key, plan=digest(data.model_dump())),
            )
        audit(c, org, "campaign.queued", key, r)
        return dict(id=key)


@router.get("")
def jobs(
    org: str,
    project: str,
    r: Request,
    offset: int = Query(0, ge=0, le=1000000),
    limit: int = Query(100, ge=1, le=100),
):
    with tx(r, org, "read", project) as c:
        t = s.jobs
        q = (
            select(
                t.c.id,
                t.c.state,
                t.c.progress,
                t.c.created,
                t.c.config["plan"]["name"].as_string().label("name"),
                t.c.result["gate"].as_string().label("gate"),
            )
            .filter_by(org=org, project=project)
            .where(t.c.expires > d.now())
            .order_by(t.c.created.desc(), t.c.id)
            .offset(offset)
            .limit(limit)
        )
        return list(map(dict, c.execute(q).mappings()))


@router.post("/{key}/cancel")
def stop(org: str, project: str, key: str, r: Request):
    with tx(r, org, "run", project) as c:
        x = getjob(c, org, project, key)
        check(x["state"] in ("queued", "running"), 409)
        d.change(
            c,
            s.jobs,
            key,
            cancel=1,
            state="cancelled" if x["state"] == "queued" else "running",
        )
        audit(c, org, "campaign.cancel", key, r)
        return dict(cancel=True)


class Decision(Data):
    decision: Literal["approve", "reject"]
    comment: str = Field(min_length=1, max_length=1500)
    result_sha256: str = Field(pattern="^[a-f0-9]{64}$")


def review_for(c, org, project, key):
    item = one(c, s.records, org, project=project, kind="decision", code=key)
    return item["content"] if item else {"decision": "pending"}


@router.post("/{key}/review")
def decide(org: str, project: str, key: str, r: Request, data: Decision):
    with tx(r, org, "audit", project) as c:
        check(
            not r.headers.get("authorization"),
            403,
            "Use an interactive reviewer session",
        )
        x = getjob(c, org, project, key)
        check(
            x["state"] == "completed"
            and x["result"]["result_sha256"] == data.result_sha256,
            409,
            "Refresh the completed result",
        )
        check(
            x["actor"] != r.state.workspace_actor,
            403,
            "An independent reviewer is required",
        )
        cfg = x["config"]
        record = dict(
            **data.model_dump(),
            reviewed_by=r.state.workspace_actor,
            created=d.now(),
            baseline=cfg["plan"]["baseline"],
            snapshot_sha256=cfg["snapshot_sha256"],
            manifest_sha256=digest(cfg),
            gate=x["result"]["gate"],
            notice=NOTICE,
        )
        append(c, org, project, "decision", key, record)
        audit(c, org, "campaign." + data.decision, key, r)
        return record


@router.get("/{key}")
def fetch(org: str, project: str, key: str, r: Request, format: str = "json"):
    with tx(r, org, "read", project) as c:
        x = getjob(c, org, project, key)
        if format == "json":
            return dict(x, review=review_for(c, org, project, key), notice=NOTICE)
        if format == "manifest":
            return attachment(
                json.dumps(
                    x["config"], sort_keys=True, separators=(",", ":"), allow_nan=False
                ),
                "application/json",
                "manifest.json",
            )
        check(x["state"] == "completed", 409)
        result = x["result"]
        review = review_for(c, org, project, key)
        rows = [
            dict(
                row,
                boundary=boundary(x["config"]["snapshot"]["scenarios"][row["scenario"]])
                if row["scenario"] in x["config"]["specs"]
                else "Missing scenario",
                decision=review["decision"],
                reviewed_by=review.get("reviewed_by"),
                notice=NOTICE,
            )
            for row in result["comparison"]
        ]
        if format == "junit":
            suite = ET.Element("testsuite", name="SpaceForge")
            ET.SubElement(suite, "system-out").text = json.dumps(
                dict(
                    notice=NOTICE,
                    review=review,
                    boundaries=sorted({r["boundary"] for r in rows}),
                )
            )
            for name, verdict in [("Gate", result["gate"])] + [
                (row["key"], row["status"]) for row in result["trace"]["rows"]
            ]:
                case = ET.SubElement(suite, "testcase", name=name)
                if verdict != "PASS":
                    ET.SubElement(
                        case,
                        "failure" if verdict == "FAIL" else "skipped",
                        message=verdict,
                    )
            return attachment(ET.tostring(suite), "application/xml", "campaign.xml")
        return report("campaign-" + result["gate"], rows, list(rows[0]), format)
