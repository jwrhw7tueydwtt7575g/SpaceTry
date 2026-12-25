"""Standalone evidence artifacts. Hashes detect edits, they do not authenticate a signer."""

import csv
import hashlib
import json
import textwrap
from dataclasses import asdict
from datetime import datetime, timezone
from html import escape
from importlib.util import find_spec
from pathlib import Path

from . import NOTICE
from .constants import BODIES_3D, SOURCES
from .identity import digest, identity
from .jobs import write
from .validation import validation

ASSUMPTIONS = [
    "Engineering assumptions include generic vehicle hardware, fixed inertia, tank separation mass, thermal thresholds, controller gains and all uncertainty distributions.",
    "Geocentric spherical contact, approximate Earth rotation (UTC as UT1), idealized non-Earth pole and zero meridian. No tides, relativistic or flexible-body corrections.",
    "Low-order geometric ephemerides, profile 1 uses cylindrical shadow and legacy axial dipole. Earth profile 2 uses uniform-disc penumbra and rotating IGRF-14 with approximate GMST, no weather. Earth density is zero above 100 km. Mars density and dipole field are engineering approximations.",
    "Independent ideal thrust steering except optional body-mounted finite burns. No structural or navigation qualification. Conjunction uses a synthetic crossing object.",
    "Success means no configured constraint tripped within the simulated interval. Confidence intervals describe these trials only. Sampled peaks and crossings can miss short transients.",
    "Benchmarks apply to the implementation at reference settings. The submitted trajectory has no independent flight-data validation.",
]


def sections(data):
    yield (
        "Run",
        dict(
            notice=NOTICE,
            generated=data["generated"],
            reproduce=data["reproduce"],
            spec_sha256=data["spec_sha256"],
            result_sha256=data["result_sha256"],
            **data["identity"],
        ),
    )
    for k in ("summary", "stats", "events", "sensitivity"):
        yield k.title(), data[k]
    if "monte_carlo" in data:
        yield (
            "Monte Carlo",
            {
                k: v
                for k, v in data["monte_carlo"].items()
                if k not in ("trials", "extremes")
            },
        )
    for k in ("config", "vehicle", "body", "provenance", "assumptions", "sources"):
        yield k.title(), data[k]


def html_report(data):
    rows = "".join(
        "<tr>"
        + "".join(
            "<td>" + escape(str(r.get(k, ""))) + "</td>"
            for k in (
                "status",
                "name",
                "measured",
                "reference",
                "delta",
                "tolerance",
                "unit",
                "source",
                "reason",
            )
        )
        + "</tr>"
        for r in data["validation"]["checks"]
    )
    body = "".join(
        "<h2>"
        + name
        + "</h2><pre>"
        + escape(json.dumps(obj, indent=2, ensure_ascii=False))
        + "</pre>"
        for name, obj in sections(data)
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Mission analysis evidence</title>
<style>body{{font:16px system-ui;max-width:1100px;margin:4% auto;padding:1em;color:#162738}}h1,h2{{color:#154e62}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f2f6f7;padding:1em}}td,th{{padding:6px;text-align:left;border-bottom:1px solid #ccc;overflow-wrap:anywhere}}table{{border-collapse:collapse;font-size:13px;table-layout:fixed;width:100%}}strong{{color:#963c10}}</style>
<h1>Mission analysis &amp; validation evidence</h1><strong>{NOTICE}</strong>{body}
<h2>Reference checks · {data["validation"]["generated"]}</h2>
<table><thead><tr><th>Status<th>Check<th>Measured<th>Reference<th>Delta<th>Tolerance<th>Unit<th>Source<th>Reason</tr></thead><tbody>{rows}</tbody></table></html>"""


def pdf_report(path, data):
    from reportlab.pdfgen.canvas import Canvas

    pdf = Canvas(str(path), pagesize=(612, 792))
    y = 0

    def line(s):
        nonlocal y
        for chunk in textwrap.wrap(s, width=99):
            if y < 45:
                if y:
                    pdf.showPage()
                pdf.setFont("Helvetica-Bold", 12)
                pdf.drawString(32, 754, NOTICE)
                pdf.setFont("Courier", 9)
                y = 730
            pdf.drawString(32, y, chunk.replace("−", "-").replace("·", "-"))
            y -= 12

    line("MISSION ANALYSIS AND VALIDATION EVIDENCE")
    for name, obj in sections(data):
        line(name.upper())
        for s in json.dumps(obj, indent=2).splitlines():
            line(s)
    line("BENCHMARKS " + data["validation"]["generated"])
    for r in data["validation"]["checks"]:
        line(json.dumps(r, ensure_ascii=True))
    pdf.save()


def publish(path, c, results):
    path = Path(path)
    config = asdict(c)
    data = dict(
        notice=NOTICE,
        generated=datetime.now(timezone.utc).isoformat(),
        identity=identity(),
        reproduce="python3 -m spaceforge_mvp.analysis --config config.json --out runs/reproduced",
        spec_sha256=digest(config),
        result_sha256=digest(results),
        config=config,
        vehicle=asdict(c.craft()),
        body=asdict(BODIES_3D[c.body]),
        provenance=dict(
            vehicle="Engineering assumption · " + c.preset,
            overrides=sorted(c.vehicle),
            studio_hash="Client supplied cross-reference only",
            gravity="user_gfc"
            if c.gravity_file
            else {"earth": "zonals", "moon": "moon_zonals", "mars": "mars_zonals"}[
                c.body
            ]
            if c.degree
            else "mu",
            atmosphere="density" if c.body == "earth" else "assumption",
            ephemeris="Analytic · low precision",
            control="Engineering assumption",
            resource_model="Engineering assumption",
        ),
        assumptions=ASSUMPTIONS,
        sources=SOURCES,
        validation=validation(),
        **results,
    )
    write(path / "config.json", config)
    write(path / "events.json", data["events"])
    with (path / "telemetry.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=data["history"][0])
        writer.writeheader()
        writer.writerows(data["history"])
    from .io.oem import trajectory

    oem = trajectory(c, data["history"])
    if oem:
        (path / "orbit.oem").write_text(oem, encoding="ascii")
    data["oem"] = bool(oem)
    if find_spec("reportlab"):
        pdf_report(path / "report.pdf", data)
    data["pdf"] = (path / "report.pdf").is_file()
    write(path / "report.json", data)
    (path / "report.html").write_text(html_report(data), encoding="utf8")
    hashes = {
        f.name: hashlib.sha256(f.read_bytes()).hexdigest()
        for f in path.iterdir()
        if f.name not in ("status.json", "certificate.json")
        and not f.name.endswith(".tmp")
    }
    write(
        path / "certificate.json",
        dict(
            title="Mission analysis evidence certificate",
            notice=NOTICE,
            generated=data["generated"],
            identity=data["identity"],
            spec_sha256=data["spec_sha256"],
            result_sha256=data["result_sha256"],
            validation=data["validation"]["counts"],
            summary=data["summary"],
            sha256=hashes,
            assumptions=ASSUMPTIONS,
        ),
    )
