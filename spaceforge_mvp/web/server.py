"""FastAPI server for the SpaceForge Mission Studio.

Run with::

    python3 -m spaceforge_mvp.web.server --port 8000

then open http://127.0.0.1:8000 .
"""

from __future__ import annotations

import argparse
from dataclasses import fields as dataclass_fields
import re
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from spaceforge_mvp.mission.llm import _llm_config, parse_prompt
from spaceforge_mvp.mission.params import (
    MissionSpec,
    validate_spec,
    AsteroidField,
    HazardsConfig,
    DesignMods,
)
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.mission.avatars import DESIGNS
from spaceforge_mvp.mission.scene import build_scene
from spaceforge_mvp.product.service import Product, require
from spaceforge_mvp.product.db import Database, runs
from spaceforge_mvp.product import campaign
from .vision import LimitBodies, router as vision_router

STATIC_DIR = Path(__file__).resolve().parent / "static"


def check_mission_input(data):
    """Validate original JSON types before the dataclass adapter coerces them."""
    if not isinstance(data, dict):
        raise ValueError("Expected mission object")

    def check_fields(obj, model, aliases=()):
        allowed = {f.name for f in dataclass_fields(model)}
        if not isinstance(obj, dict) or set(obj) - allowed - set(aliases):
            raise ValueError("Unexpected mission field")
        for key, value in obj.items():
            if key in aliases:
                continue
            default = getattr(model(), key)
            if type(default) is bool and type(value) is not bool and value not in ("true", "false"):
                raise ValueError("Expected boolean")
            if type(default) in (int, float) and type(value) not in (int, float):
                raise ValueError("Expected number")
            if type(default) is int and type(value) is not int:
                raise ValueError("Expected integer")

    check_fields(data, MissionSpec)
    hz = data.get("hazards", {})
    check_fields(hz, HazardsConfig, ("asteroid_fields",))
    check_fields(data.get("mods", {}), DesignMods)
    for key in (
        "time_limit_s",
        "target_altitude_km",
        "landing_precision_m",
        "engine_failure_time_s",
    ):
        obj = hz if key == "engine_failure_time_s" else data
        if obj.get(key) is not None and type(obj[key]) not in (int, float):
            raise ValueError("Expected number")
    entries = hz.get("asteroids", hz.get("asteroid_fields", []))
    if isinstance(entries, dict):
        entries = [entries]
    if not isinstance(entries, list) or len(entries) > 8:
        raise ValueError("Expected up to eight fields")
    for obj in entries:
        check_fields(obj, AsteroidField, ("speed",))
        if "speed" in obj and type(obj["speed"]) not in (int, float):
            raise ValueError("Expected speed")
    windows = data.get("hazard_timeline", [])
    if not isinstance(windows, list) or len(windows) > 32:
        raise ValueError("Expected up to 32 windows")
    for row in windows:
        if (
            not isinstance(row, dict)
            or set(row) != {"type", "start_s", "end_s"}
            or any(type(row[k]) not in (int, float) for k in ("start_s", "end_s"))
        ):
            raise ValueError("Invalid hazard window")
    return data


class ParseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    @field_validator("previous", mode="before")
    @classmethod
    def previous_input(cls, value):
        return None if value is None else check_mission_input(value)

    prompt: str = Field(max_length=4000)
    offline: bool = False
    spend: bool = False
    previous: MissionSpec | None = None
    locked: List[str] = Field(default_factory=list, max_length=32)


class SessionRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    spec: MissionSpec
    challenge: str = Field("", max_length=64)
    listing: str = Field("", max_length=40)
    spend: bool = False

    @field_validator("spec", mode="before")
    @classmethod
    def legacy(cls, value):
        """Keep the v1 single-field and speed aliases when validating nested inputs."""
        if not isinstance(value, dict):
            return value
        data = dict(check_mission_input(value))
        data.setdefault("provenance", {k: {"source": "User"} for k in data})
        for key in (
            "hazards",
            "mods",
            "rocket_livery",
            "hazard_timeline",
            "assumptions",
            "improvements",
        ):
            if data.get(key) is None:
                data.pop(key, None)
        if isinstance(data.get("hazards"), dict):
            hz = data["hazards"].copy()
            fields = hz.get("asteroids", hz.pop("asteroid_fields", []))
            if isinstance(fields, dict):
                fields = [fields]
            hz["asteroids"] = []
            for item in fields:
                entry = dict(item)
                if "speed" in entry:
                    entry.setdefault("speed_mps", entry.pop("speed"))
                hz["asteroids"].append(entry)
            data["hazards"] = hz
        return data

    def validated(self):
        try:
            return validate_spec(self.spec)
        except (ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(
                status_code=400,
                detail="Invalid mission settings. Check the goal, vehicle and hazards.",
            ) from exc


class ImprovementsRequest(BaseModel):
    spend: bool = False
    ids: List[str] = Field(max_length=12)


class ReplayRequest(BaseModel):
    seed: int = Field(default=1, ge=0, le=2**32 - 1)


def create_app(manager: Optional[SessionManager] = None, product=None) -> FastAPI:
    app = FastAPI(title="SpaceForge Mission Studio", version="1.0")
    product = product or Product(Database("sqlite://") if manager else None)
    mgr = manager or SessionManager()
    product.install(app, mgr)
    mgr.remote = product.queue

    @app.get("/ready")
    def ready():
        from sqlalchemy import select

        with product.db.tx() as c:
            c.execute(select(runs.c.id).limit(1))
        if product.queue:
            product.queue.ready()
        return {"ready": True}

    app.add_middleware(LimitBodies)
    app.include_router(vision_router)
    from spaceforge_mvp.analysis.api import install

    install(app)
    from spaceforge_mvp import enterprise

    enterprise.install(app, product)

    @app.exception_handler(RequestValidationError)
    async def invalid_body(_, exc):
        # Never echo uploaded images, prompts, or non-JSON floating point tokens.
        return JSONResponse(
            status_code=422,
            content={"detail": "Check the request fields and their types."},
        )

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/health", include_in_schema=False)
    @app.get("/api/health")
    def health() -> Dict[str, Any]:
        cfg = _llm_config()
        return {"ok": True, "llm_configured": bool(cfg.get("api_key"))}

    @app.post("/api/parse")
    async def parse(request: ParseRequest, r: Request) -> Dict[str, Any]:
        prompt = (request.prompt or "").strip()
        if re.search(r"\b(?:apophis|99942)\b", prompt, re.I):
            raise HTTPException(
                422,
                "Use /api/studies/apophis for the 2029 Earth flyby. Studio cannot train a real asteroid rendezvous.",
            )
        if not prompt:
            raise HTTPException(
                status_code=400, detail="Please describe a mission first."
            )
        try:
            if product.cloud and not request.offline and _llm_config().get("api_key"):
                owner = require(r)
                with product.db.tx() as c:
                    product.meter(c, owner, "llm_parse", 1, request.spend)
            parsed = await asyncio.to_thread(
                parse_prompt, prompt, **({"offline": True} if request.offline else {})
            )
            if request.locked:
                if not request.previous:
                    raise ValueError("Missing locked values")
                old = validate_spec(request.previous).to_dict()
                data = parsed["params"]
                for key in request.locked:
                    if key not in old or key in (
                        "assumptions",
                        "improvements",
                        "mods",
                        "prompt",
                        "provenance",
                        "schema_version",
                    ):
                        raise ValueError("Invalid lock")
                    data[key] = old[key]
                    data["provenance"][key] = {"source": "User-locked"}
                merged = validate_spec(MissionSpec.from_dict(data))
                parsed.update(params=merged.to_dict(), summary=merged.summary_text())
                if any(parsed["params"][k] != old[k] for k in request.locked):
                    raise HTTPException(
                        409,
                        "The new goal conflicts with locked settings. Unlock them or change the prompt.",
                    )
            return parsed
        except HTTPException:
            raise
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Please check your mission description."
            ) from None
        except Exception:
            raise HTTPException(
                status_code=500, detail="Could not read the mission. Please try again."
            ) from None

    @app.get("/api/studies/apophis")
    def apophis_study():
        from spaceforge_mvp.mission.encounters import apophis

        try:
            return apophis()
        except (OSError, ValueError):
            raise HTTPException(503, "Encounter data unavailable or changed.") from None

    @app.get("/api/physics")
    def physics():
        from spaceforge_mvp.mission.verification import benchmarks

        return benchmarks()

    @app.get("/api/avatars")
    def avatars():
        return {"avatars": DESIGNS}

    @app.post("/api/preview")
    def preview(request: SessionRequest):
        return build_scene(request.validated()).public_dict()

    @app.post("/api/sessions")
    def create_session(request: SessionRequest, r: Request) -> Dict[str, Any]:
        try:
            spec = request.validated()
            if request.challenge:
                from spaceforge_mvp.mission.provenance import flight_hash

                challenge = campaign.catalog(campaign.today()).get(request.challenge)
                if not challenge or challenge["flight_hash"] != flight_hash(spec):
                    request.challenge = ""
            with product.db.tx() as c:
                product.authorize(
                    c, r.state.owner, spec, request.listing, request.spend
                )
                session = mgr.create_session(spec)
                product.register(
                    c, r.state.owner, session, request.challenge, request.listing
                )
            return session.snapshot()
        except RuntimeError as exc:
            raise HTTPException(429, detail=str(exc)) from None

    @app.get("/api/sessions")
    def list_sessions(r: Request) -> Dict[str, Any]:
        return {"sessions": product.visible(r.state.owner, mgr.list_sessions())}

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str) -> Dict[str, Any]:
        try:
            return mgr.get(session_id).snapshot()
        except KeyError:
            raise HTTPException(status_code=404, detail="Run not found") from None

    @app.get("/api/sessions/{session_id}/episodes/{attempt}")
    def get_episode(session_id: str, attempt: int) -> Dict[str, Any]:
        try:
            return mgr.get_episode(session_id, attempt)
        except KeyError:
            raise HTTPException(status_code=404, detail="Episode not found") from None

    @app.post("/api/sessions/{session_id}/cancel")
    def cancel_session(session_id: str):
        try:
            session = mgr.get(session_id)
        except KeyError:
            raise HTTPException(404, "Run not found") from None
        if product.queue:
            product.queue.cancel(session_id)
        else:
            session.cancel()
        if session._thread:
            session._thread.join(3.0)
        return session.snapshot()

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str):
        try:
            with product.db.tx() as c:
                mgr.delete(session_id)
                c.execute(runs.delete().where(runs.c.id == session_id))
                if product.queue:
                    product.queue.enqueue(c, "purge", dict(run=session_id))
        except KeyError:
            raise HTTPException(404, "Run not found") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        except OSError:
            raise HTTPException(409, "Could not delete the run safely.") from None
        return {"deleted": session_id}

    @app.get("/api/sessions/{session_id}/videos")
    def list_videos(session_id: str):
        try:
            return {"videos": list(mgr.get(session_id).videos)}
        except KeyError:
            raise HTTPException(404, "Run not found") from None

    @app.post("/api/sessions/{session_id}/episodes/{attempt}/video")
    def export_attempt(
        session_id: str, attempt: int, r: Request, hd: bool = False, spend: bool = False
    ):
        try:
            if not product.queue:
                return mgr.get(session_id).video_for(attempt, hd=hd)
            from spaceforge_mvp.product import db as d
            from spaceforge_mvp.product.service import plan, check
            import time

            session = mgr.get(session_id)
            check(
                not session.is_running() and 1 <= attempt <= len(session.episodes),
                409,
                "Choose a completed attempt.",
            )
            current = next((v for v in session.videos if v["attempt"] == attempt), None)
            if current and (not hd or current.get("hd")):
                return current
            owner = require(r)
            with product.db.tx() as c:
                limits = product.pricing["plans"][plan(c, owner)]
                check(
                    current or len(session.videos) < limits["exports"],
                    409,
                    "Video limit reached for this run.",
                )
                if hd and not limits["hd"]:
                    product.meter(c, owner, "hd_video", 1, spend)
                product.meter(c, owner, "video_request", 1)
                job = product.queue.enqueue(
                    c,
                    "video",
                    dict(run=session_id, attempt=attempt, hd=hd),
                    priority=limits["priority"],
                )
            for _ in range(180):
                time.sleep(0.25)
                with product.db.tx() as c:
                    state = d.get(c, d.jobs, job)["state"]
                if state == "error":
                    raise HTTPException(503, "Export failed.")
                if state == "done":
                    return next(
                        v for v in mgr.get(session_id).videos if v["attempt"] == attempt
                    )
            raise HTTPException(503, "Export queued. Check Saved runs shortly.")
        except KeyError:
            raise HTTPException(404, "No recorded frames for this attempt.") from None
        except ValueError:
            raise HTTPException(409, "This attempt cannot be exported yet.") from None
        except (OSError, RuntimeError):
            raise HTTPException(
                503, "Video could not be saved. Try recording in the browser."
            ) from None

    @app.get("/api/sessions/{session_id}/archive/{name}")
    def archive(session_id: str, name: str):
        from spaceforge_mvp.product import db as d
        from fastapi.responses import StreamingResponse

        if not product.queue:
            raise HTTPException(404)
        with product.db.tx() as c:
            entry = d.get(c, d.videos, session_id + "/" + name)
        if not entry or entry["run"] != session_id or entry["name"] != name:
            raise HTTPException(404)

        def data():
            obj = product.queue.s3.get_object(product.queue.bucket, entry["object_key"])
            try:
                yield from obj.stream(65536)
            finally:
                obj.close()
                obj.release_conn()

        return StreamingResponse(data(), media_type="application/octet-stream")

    @app.get("/api/sessions/{session_id}/videos/{name}")
    def get_video(session_id: str, name: str):
        try:
            path = mgr.get(session_id).video_path(name)
        except (KeyError, OSError):
            raise HTTPException(404, "Video not found") from None
        media = {".mp4": "video/mp4", ".gif": "image/gif", ".jpg": "image/jpeg"}
        return FileResponse(
            path,
            media_type=media[path.suffix],
            filename=name,
            content_disposition_type="inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.post("/api/sessions/{session_id}/improvements")
    def apply_improvements(
        session_id: str, request: ImprovementsRequest, r: Request
    ) -> Dict[str, Any]:
        if not request.ids:
            raise HTTPException(
                status_code=400, detail="Choose at least one improvement."
            )
        try:
            from spaceforge_mvp.product.db import get

            with product.db.tx() as c:
                listing = (get(c, runs, session_id) or {}).get("listing", "")
                product.authorize(
                    c, r.state.owner, mgr.get(session_id).spec, listing, request.spend
                )
                child = mgr.apply_improvements(session_id, request.ids)
                product.register(c, r.state.owner, child, listing=listing)
        except KeyError:
            raise HTTPException(status_code=404, detail="Run not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(429, detail=str(exc)) from None
        return child.snapshot()

    @app.get("/api/models")
    def list_models(r: Request) -> Dict[str, Any]:
        return {"models": product.visible(r.state.owner, mgr.list_models())}

    @app.post("/api/models/{model_id}/replay")
    async def replay_model(
        model_id: str, request: Optional[ReplayRequest] = None
    ) -> Dict[str, Any]:
        seed = request.seed if request is not None else 1
        try:
            return await asyncio.to_thread(mgr.replay_model, model_id, int(seed))
        except KeyError:
            raise HTTPException(
                status_code=404, detail="Saved model not found"
            ) from None

    @app.websocket("/api/sessions/{session_id}/stream")
    async def stream(websocket: WebSocket, session_id: str) -> None:
        await asyncio.to_thread(product.authenticate, websocket)
        with product.db.tx() as c:
            allowed = product.origin_ok(websocket) and product.owns(
                c, websocket.state.owner, session_id
            )
        if not allowed:
            await websocket.close(code=4404)
            return
        try:
            session = mgr.get(session_id)
        except KeyError:
            await websocket.close(code=4404)
            return
        await websocket.accept()
        try:
            index = session.event_index
            snapshot = session.snapshot()
            await websocket.send_json({"type": "hello", "snapshot": snapshot})
            if snapshot["status"] in ("complete", "error", "cancelled"):
                await websocket.close()
                return
            if product.queue:
                while session.is_running():
                    await asyncio.sleep(0.4)
                    updated = await asyncio.to_thread(mgr.get, session_id)
                    if (
                        updated.updated_at != session.updated_at
                        or updated.status != session.status
                    ):
                        await websocket.send_json(
                            {"type": "hello", "snapshot": updated.snapshot()}
                        )
                    session = updated
                await websocket.close()
                return
            while True:
                events, index = await asyncio.to_thread(
                    session.wait_events, index, 15.0
                )
                if not events:
                    await websocket.send_json({"type": "ping"})
                    if not session.is_running():
                        break
                    continue
                for event in events:
                    await websocket.send_json(event)
                if any(
                    event.get("type") in ("done", "error", "cancelled")
                    for event in events
                ) or (not session.is_running() and index == session.event_index):
                    break
            await websocket.close()
        except WebSocketDisconnect:
            return
        except Exception:
            try:
                await websocket.close()
            except Exception:
                pass

    return app


app = create_app()


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(
        description="Run the SpaceForge Mission Studio web app"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    print(f"SpaceForge Mission Studio: http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
