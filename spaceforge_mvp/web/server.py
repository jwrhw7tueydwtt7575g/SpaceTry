"""FastAPI server for the SpaceForge Mission Studio.

Run with::

    python3 -m spaceforge_mvp.web.server --port 8000

then open http://127.0.0.1:8000 .
"""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from spaceforge_mvp.mission.llm import _llm_config, parse_prompt
from spaceforge_mvp.mission.params import MissionSpec, validate_spec
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.mission.avatars import DESIGNS
from spaceforge_mvp.mission.scene import build_scene
from .vision import LimitBodies, router as vision_router

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ParseRequest(BaseModel):
    prompt: str = Field(max_length=4000)
    offline: bool = False


class SessionRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    spec: MissionSpec

    @field_validator("spec", mode="before")
    @classmethod
    def legacy(cls, value):
        """Keep the v1 single-field and speed aliases when validating nested inputs."""
        if not isinstance(value, dict):
            return value
        data = dict(value)
        for key in ("hazards", "mods", "rocket_livery", "hazard_timeline", "assumptions", "improvements"):
            if data.get(key) is None:
                data.pop(key, None)
        if isinstance(data.get("hazards"), dict):
            hz = data["hazards"].copy()
            fields = hz.get("asteroids", hz.get("asteroid_fields", []))
            if isinstance(fields, dict):
                fields = [fields]
            if isinstance(fields, list):
                hz["asteroids"] = [
                    {**item, "speed_mps": item["speed"]} if isinstance(item, dict)
                    and "speed" in item and "speed_mps" not in item else item for item in fields[:8]]
            data["hazards"] = hz
        return data

    def validated(self):
        try:
            return validate_spec(self.spec)
        except (ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail="Invalid mission settings. Check the goal, vehicle and hazards.") from exc


class ImprovementsRequest(BaseModel):
    ids: List[str] = Field(max_length=12)


class ReplayRequest(BaseModel):
    seed: int = Field(default=1, ge=0, le=2**32 - 1)


def create_app(manager: Optional[SessionManager] = None) -> FastAPI:
    app = FastAPI(title="SpaceForge Mission Studio", version="1.0")
    mgr = manager or SessionManager()
    app.add_middleware(LimitBodies)
    app.include_router(vision_router)

    @app.exception_handler(RequestValidationError)
    async def invalid_body(_, exc):
        # Never echo uploaded images, prompts, or non-JSON floating point tokens.
        return JSONResponse(status_code=422, content={"detail": "Check the request fields and their types."})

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
    async def parse(request: ParseRequest) -> Dict[str, Any]:
        prompt = (request.prompt or "").strip()
        if not prompt:
            raise HTTPException(status_code=400, detail="Please describe a mission first.")
        try:
            if request.offline:
                return await asyncio.to_thread(parse_prompt, prompt, offline=True)
            return await asyncio.to_thread(parse_prompt, prompt)
        except ValueError:
            raise HTTPException(status_code=400, detail="Please check your mission description.") from None
        except Exception:
            raise HTTPException(status_code=500, detail="Could not read the mission. Please try again.") from None

    @app.get("/api/avatars")
    def avatars():
        return {"avatars": DESIGNS}

    @app.post("/api/preview")
    def preview(request: SessionRequest):
        return build_scene(request.validated()).public_dict()

    @app.post("/api/sessions")
    def create_session(request: SessionRequest) -> Dict[str, Any]:
        try:
            return mgr.create_session(request.validated()).snapshot()
        except RuntimeError as exc:
            raise HTTPException(429, detail=str(exc)) from None

    @app.get("/api/sessions")
    def list_sessions() -> Dict[str, Any]:
        return {"sessions": mgr.list_sessions()}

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
        session.cancel()
        if session._thread:
            session._thread.join(3.)
        return session.snapshot()

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str):
        try:
            mgr.delete(session_id)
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
    def export_attempt(session_id: str, attempt: int):
        try:
            return mgr.get(session_id).video_for(attempt)
        except KeyError:
            raise HTTPException(404, "No recorded frames for this attempt.") from None
        except ValueError:
            raise HTTPException(409, "This attempt cannot be exported yet.") from None
        except (OSError, RuntimeError):
            raise HTTPException(503, "Video could not be saved. Try recording in the browser.") from None

    @app.get("/api/sessions/{session_id}/videos/{name}")
    def get_video(session_id: str, name: str):
        try:
            path = mgr.get(session_id).video_path(name)
        except (KeyError, OSError):
            raise HTTPException(404, "Video not found") from None
        media = {".mp4": "video/mp4", ".gif": "image/gif", ".jpg": "image/jpeg"}
        return FileResponse(path, media_type=media[path.suffix], filename=name,
                            content_disposition_type="inline", headers={"X-Content-Type-Options": "nosniff"})

    @app.post("/api/sessions/{session_id}/improvements")
    def apply_improvements(session_id: str, request: ImprovementsRequest) -> Dict[str, Any]:
        if not request.ids:
            raise HTTPException(status_code=400, detail="Choose at least one improvement.")
        try:
            child = mgr.apply_improvements(session_id, request.ids)
        except KeyError:
            raise HTTPException(status_code=404, detail="Run not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(429, detail=str(exc)) from None
        return child.snapshot()

    @app.get("/api/models")
    def list_models() -> Dict[str, Any]:
        return {"models": mgr.list_models()}

    @app.post("/api/models/{model_id}/replay")
    async def replay_model(model_id: str, request: Optional[ReplayRequest] = None) -> Dict[str, Any]:
        seed = request.seed if request is not None else 1
        try:
            return await asyncio.to_thread(mgr.replay_model, model_id, int(seed))
        except KeyError:
            raise HTTPException(status_code=404, detail="Saved model not found") from None

    @app.websocket("/api/sessions/{session_id}/stream")
    async def stream(websocket: WebSocket, session_id: str) -> None:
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
            while True:
                events, index = await asyncio.to_thread(session.wait_events, index, 15.0)
                if not events:
                    await websocket.send_json({"type": "ping"})
                    if not session.is_running():
                        break
                    continue
                for event in events:
                    await websocket.send_json(event)
                if any(event.get("type") in ("done", "error", "cancelled") for event in events) or (
                    not session.is_running() and index == session.event_index
                ):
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

    parser = argparse.ArgumentParser(description="Run the SpaceForge Mission Studio web app")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    print(f"SpaceForge Mission Studio: http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
