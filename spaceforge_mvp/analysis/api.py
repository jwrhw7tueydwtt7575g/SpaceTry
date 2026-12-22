"""Owner and cloud authentication are shared with the Studio product layer."""

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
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
