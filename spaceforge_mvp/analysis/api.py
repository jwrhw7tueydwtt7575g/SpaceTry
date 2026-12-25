"""Owner and cloud authentication are shared with the Studio product layer."""

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from pydantic import RootModel, model_validator

from spaceforge_mvp.product.service import require

from .config import Config
from .jobs import Jobs
from .sil.bridge import Bridge


class AnalysisInput(RootModel[dict]):
    @model_validator(mode="after")
    def validate_config(self):
        try:
            Config(**self.root)
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            IndexError,
            AttributeError,
        ) as e:
            raise ValueError("Invalid analysis settings") from e
        return self


def owner(r):
    if r.app.state.product.cloud:
        return require(r)
    return r.state.owner


def install(app):
    jobs = app.state.analysis = Jobs()
    router = APIRouter(prefix="/api/analysis")

    def run(key, r, cancel=False):
        try:
            return jobs.get(key, owner(r), cancel)
        except KeyError:
            raise HTTPException(404, "Analysis unavailable") from None

    @router.post("/runs", status_code=202)
    @router.post("/montecarlo", status_code=202)
    def submit(data: AnalysisInput, r: Request):
        c = Config(**data.root)
        if r.url.path.endswith("/montecarlo") and not c.samples:
            raise HTTPException(422, "Provide samples")
        try:
            return dict(id=jobs.submit(owner(r), c))
        except OverflowError:
            raise HTTPException(429, "Analysis capacity reached. Try later.") from None

    @router.get("/runs/{key}")
    @router.get("/montecarlo/{key}")
    def get(key: str, r: Request):
        return run(key, r)[1]

    @router.post("/runs/{key}/cancel")
    def cancel(key: str, r: Request):
        return run(key, r, True)[1]

    @router.get("/runs/{key}/report")
    def report(key: str, r: Request, format: Literal["json", "html", "pdf"] = "json"):
        return download(key, r, "report." + format)

    @router.get("/runs/{key}/certificate")
    def certificate(key: str, r: Request):
        return download(key, r, "certificate.json")

    @router.get("/runs/{key}/export")
    def export(
        key: str, r: Request, format: Literal["oem", "csv", "config", "events"] = "oem"
    ):
        return download(
            key,
            r,
            {
                "oem": "orbit.oem",
                "csv": "telemetry.csv",
                "config": "config.json",
                "events": "events.json",
            }[format],
        )

    def download(key, r, name):
        path, s = run(key, r)
        if s["status"] != "complete":
            raise HTTPException(409, "Evidence not available")
        f = path / name
        if f.is_symlink() or not f.is_file():
            raise HTTPException(404, "Format unavailable. Use JSON or HTML.")
        return FileResponse(
            f,
            filename=key + "-" + name,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/config")
    def config():
        from dataclasses import asdict

        from .config import KINDS, VARIABLES
        from .spacecraft import PRESETS

        return dict(
            defaults=asdict(Config()),
            missions=KINDS,
            variables=VARIABLES,
            presets={k: asdict(v) for k, v in PRESETS.items()},
        )

    @router.get("/validation")
    def benchmarks():
        from .validation import validation

        return validation()

    @router.get("/capabilities")
    def capabilities():
        from .validation.capabilities import capability_matrix

        return capability_matrix()

    @router.get("/research")
    def research_catalog():
        from .research import catalog
        return catalog()

    @router.post("/research/{tool}")
    def research_calculate(tool: str, data: dict, r: Request):
        from .research import calculate
        from numpy.linalg import LinAlgError
        owner(r)
        try:
            return calculate(tool, data)
        except (ValueError, TypeError, ArithmeticError, LinAlgError):
            raise HTTPException(422, "Check fields, units and ranges against the example. IAU 2006 requires pyerfa.") from None

    @router.get("/design")
    def design_catalog():
        from .design import catalog

        return catalog()

    @router.post("/design/{tool}")
    def design_calculate(tool: str, data: dict):
        from .design import calculate

        try:
            return calculate(tool, data)
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            ZeroDivisionError,
        ):
            raise HTTPException(422, "Check design calculator inputs.") from None

    @router.get("/ground")
    def ground_info():
        from .ground import NOTICE

        return dict(
            notice=NOTICE,
            route="/api/analysis/ground/passes",
            contacts_route="/api/analysis/ground/contacts",
            network_route="/api/analysis/ground/network",
            request=dict(
                config="bounded analysis Config object",
                station=dict(
                    lat_deg="geocentric latitude in [-90, 90]",
                    lon_deg="east longitude in [-180, 180]",
                    elevation_mask_deg="0–90 degrees, default 10",
                ),
                sample_step_s="sampling interval in seconds; bounded to 20,000 samples",
                link="for /ground/contacts: eirp_dbw, g_over_t_dbk, frequency_hz, data_rate_bps, required_eb_n0_db, optional other_losses_db",
            ),
            assumptions=[
                "spherical body and geocentric station coordinates",
                "idealized rotation: USNO GMST for Earth, constant spin for Moon/Mars",
                "same force model, ephemeris provider and atmosphere provider as analysis",
                "linear crossing interpolation between samples; refine with a smaller sample_step_s",
                "contacts add free-space link budget (ITU-R P.525) assuming ideal tracking and no rain/interference/polarization loss unless supplied",
            ],
        )

    @router.post("/ground/passes")
    def ground_passes(data: dict):
        from .ground import parse_request, plan_passes

        try:
            request = parse_request(data)
            return plan_passes(**request)
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            ZeroDivisionError,
        ):
            raise HTTPException(
                422, "Check ground-station request and analysis settings."
            ) from None

    @router.post("/ground/contacts")
    def ground_contacts(data: dict):
        from .ground import parse_contact_request, plan_contacts

        try:
            request = parse_contact_request(data)
            return plan_contacts(**request)
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            ZeroDivisionError,
        ):
            raise HTTPException(
                422, "Check contact-planning request, link inputs and analysis settings."
            ) from None

    @router.post("/ground/network")
    def ground_network(data: dict):
        from .ground import parse_network_request, plan_network_contacts

        try:
            request = parse_network_request(data)
            return plan_network_contacts(**request)
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            ZeroDivisionError,
        ):
            raise HTTPException(
                422,
                "Check multi-station contact request, scheduling options and analysis settings.",
            ) from None

    @router.get("/estimation")
    def estimation_info():
        from .estimation import ASSUMPTIONS, NOTICE

        return dict(
            notice=NOTICE,
            routes={
                "attitude": "/api/analysis/estimation/attitude",
                "orbit": "/api/analysis/estimation/orbit",
            },
            limits=dict(
                sample_count=[5, 2000],
                attitude_duration_s=3600.0,
                orbit_duration_s=86400.0,
                max_dropouts=16,
            ),
            assumptions=list(ASSUMPTIONS),
        )

    @router.post("/estimation/{kind}")
    def estimation_run(kind: Literal["attitude", "orbit"], data: dict):
        from .estimation import parse_estimation_request, run_attitude_mekf, run_orbit_ekf

        try:
            request = parse_estimation_request(kind, data)
            return (
                run_attitude_mekf(**request)
                if kind == "attitude"
                else run_orbit_ekf(**request)
            )
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            ZeroDivisionError,
        ):
            raise HTTPException(
                422, "Check estimation request and analysis settings."
            ) from None

    @router.get("/trajectory")
    def trajectory_info():
        from .trajectory import ASSUMPTIONS, NOTICE

        return dict(
            notice=NOTICE,
            route="/api/analysis/trajectory/finite-burn",
            apoapsis_route="/api/analysis/trajectory/apoapsis",
            limits=dict(
                duration_s=3600.0,
                iterations=[4, 32],
                tolerance_mps=[1e-4, 100.0],
                tolerance_km=[1e-3, 1000.0],
            ),
            assumptions=list(ASSUMPTIONS),
        )

    @router.post("/trajectory/finite-burn")
    def finite_burn_optimizer(data: dict):
        from .trajectory import optimize_finite_burn, parse_request

        try:
            request = parse_request(data)
            return optimize_finite_burn(**request)
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            ZeroDivisionError,
        ):
            raise HTTPException(
                422, "Check finite-burn config, target and optimizer settings."
            ) from None

    @router.post("/trajectory/apoapsis")
    def finite_burn_apoapsis(data: dict):
        from .trajectory import parse_apoapsis_request, target_apoapsis_burn

        try:
            request = parse_apoapsis_request(data)
            return target_apoapsis_burn(**request)
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            ZeroDivisionError,
        ):
            raise HTTPException(
                422, "Check apoapsis-targeting config, target and optimizer settings."
            ) from None

    @router.get("/hil")
    def hil_info():
        from .hil import ADAPTERS, ASSUMPTIONS, NOTICE

        return dict(
            notice=NOTICE,
            route="/api/analysis/hil/run",
            adapters=sorted(ADAPTERS),
            limits=dict(cycles=[1, 500], dt_s=[0.001, 1.0], timeout_s=[0.001, 5.0]),
            assumptions=list(ASSUMPTIONS),
        )

    @router.post("/hil/run")
    def hil_run(data: dict):
        from .hil import parse_request, run_loopback

        try:
            request = parse_request(data)
            return run_loopback(**request)
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            ZeroDivisionError,
        ):
            raise HTTPException(
                422, "Check HIL adapter profile and fault-injection settings."
            ) from None

    @router.get("/evidence")
    def evidence_pack():
        from .evidence_pack import build_pack

        try:
            raw = build_pack()
        except (ValueError, OSError):
            raise HTTPException(503, "Verification evidence pack unavailable") from None
        return Response(
            raw,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="spaceforge-verification-evidence.zip"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    router.add_api_websocket_route("/sil", sil_socket)
    app.include_router(router)


async def sil_socket(ws: WebSocket):
    product = ws.app.state.product
    if not product.origin_ok(ws):
        await ws.close(code=1008)
        return
    if product.cloud:
        from starlette.concurrency import run_in_threadpool

        await run_in_threadpool(product.authenticate, ws)
        if not ws.state.account or not ws.state.account["verified"]:
            await ws.close(code=1008)
            return
    await ws.accept()
    bridge = Bridge()
    try:
        for _ in range(600):
            try:
                msg = await asyncio.wait_for(ws.receive(), bridge.timeout)
            except asyncio.TimeoutError:
                await ws.send_bytes(bridge.step(expired=True))
                await ws.close(code=1000)
                return
            if msg["type"] == "websocket.disconnect":
                return
            await ws.send_bytes(bridge.step(msg.get("bytes", b"")))
            await asyncio.sleep(0.01)
        await ws.close(code=1000)
    except ValueError:
        await ws.close(code=1003)
    except WebSocketDisconnect:
        return
