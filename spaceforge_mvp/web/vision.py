"""Bound image requests before decoding. Camera frames never touch disk."""
from __future__ import annotations

import base64
import binascii
from io import BytesIO
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
import numpy as np
from PIL import Image
from pydantic import BaseModel, Field

from spaceforge_mvp.mission.vision.detector import detector, cv2

MAX_BYTES = 1_500_000
router = APIRouter(prefix="/api/vision")


class LimitBodies:
    """Bound incoming JSON, including requests without a Content-Length."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        limit = MAX_BYTES * 4 // 3 + 2048 if scope["path"] == "/api/vision/detect" else 65536
        if scope["path"] == "/api/enterprise/v1/verify":limit = 8*1024*1024
        payload = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(payload) + len(chunk) > limit:
                response = JSONResponse({"detail": "Request too large"}, status_code=413)
                return await response(scope, receive, send)
            payload.extend(chunk)
            if not message.get("more_body", False):
                break

        async def read():
            nonlocal payload
            if payload is None:
                return await receive()
            body = bytes(payload)
            payload = None
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, read, send)


class CameraFrame(BaseModel):
    image_base64: str | None = None
    image_jpeg_base64: str | None = None
    width: int | None = Field(None, ge=1, le=4096)
    height: int | None = Field(None, ge=1, le=4096)
    source: Literal["live", "replay"] = "live"


@router.get("/model")
def model():
    return detector().metadata()


@router.post("/detect")
def detect(request: CameraFrame, r: Request):
    if cv2 is None:
        raise HTTPException(503, "Vision unavailable")
    if bool(request.image_base64) == bool(request.image_jpeg_base64):
        raise HTTPException(400, "Supply one JPEG")
    value = request.image_base64 or request.image_jpeg_base64
    try:
        data = base64.b64decode(value.removeprefix("data:image/jpeg;base64,"), validate=True)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "JPEG exceeds 1.5 MB")
        if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
            raise ValueError()
        with Image.open(BytesIO(data), formats=["JPEG"]) as header:
            width, height = header.size
            if width*height > 4_194_304 or max(width, height) > 4096:
                raise HTTPException(413, "Camera frame too large")
            if request.width not in (None, width) or request.height not in (None, height):
                raise ValueError()
            header.verify()
        queue=r.app.state.product.queue
        if queue:
            try:return queue.vision(data)
            except RuntimeError:raise HTTPException(503,"Vision unavailable") from None
        frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if frame is None or frame.shape[:2] != (height, width):
            raise ValueError()
    except (ValueError, OSError, binascii.Error, Image.DecompressionBombError, cv2.error):
        raise HTTPException(400, "Invalid JPEG or frame dimensions") from None
    return detector().detect(frame)
