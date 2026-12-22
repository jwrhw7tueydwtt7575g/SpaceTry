"""Exercise the running Compose stack with an isolated, disposable test pilot."""

from io import BytesIO
import base64
import os
import secrets
import time
from pathlib import Path
import json

import httpx
from PIL import Image


def main():
    assert (
        os.environ["SPACEFORGE_CLOUD"] == "1"
        and os.environ["PAYMENT_MODE"] == "sandbox"
    )

    def ok(response):
        assert response.is_success, (response.status_code, response.request.url.path)
        return response.json()

    with httpx.Client(base_url="http://127.0.0.1:8000/api/", timeout=65) as api:
        account = dict(
            email=secrets.token_hex(10) + "@example.test",
            password=secrets.token_hex(18),
        )
        ok(api.post("auth/register", json=account))
        outbox = Path(os.environ["MAIL_OUTBOX"])
        mail = next(
            msg
            for file in outbox.iterdir()
            if (msg := json.loads(file.read_text()))["email"] == account["email"]
        )
        ok(api.post("auth/verify", json=dict(token=mail["token"])))
        ok(api.post("auth/login", json=account))
        pilot = ok(api.get("me"))
        assert pilot["cloud"]
        if os.environ.get("SPACEFORGE_ENTERPRISE") == "1":
            root = "enterprise/v1/"
            org = ok(api.post(root + "organizations", json={"name": "Isolated smoke"}))[
                "id"
            ]
            path = root + org + "/projects"
            path += "/" + ok(api.post(path, json={"name": "Flight"}))["id"]
            ok(
                api.post(
                    path + "/records/scenarios",
                    json={"data": [{"key": "loop", "title": "ADCS", "kind": "sil"}]},
                )
            )
            job = ok(
                api.post(
                    path + "/campaigns", json={"name": "smoke", "scenarios": ["loop"]}
                )
            )["id"]
            for _ in range(100):
                if ok(api.get(path + "/campaigns/" + job))["state"] == "completed":
                    break
                time.sleep(0.2)
            artifact = ok(api.post(path + "/evidence", json={"job": job}))
            raw = api.get(path + "/evidence/" + artifact["id"]).content
            assert (
                ok(
                    api.post(
                        root + "verify",
                        content=raw,
                        headers={"Content-Type": "application/zip"},
                    )
                )["sha256"]
                == artifact["sha256"]
            )
            assert ok(api.get(root + org + "/audit"))["valid"]
            assert (
                api.post("me/delete", json={"id": pilot["account"]["id"]}).status_code
                == 409
            )
            assert (
                ok(api.post(root + org + "/close", json={"id": org}))["state"]
                == "closing"
            )
            assert api.get(path + "/evidence/" + artifact["id"]).status_code == 404
            print(
                "Enterprise PostgreSQL, worker, object storage, evidence and closure verified",
                flush=True,
            )
        key = ok(
            api.post(
                "analysis/runs",
                json={"duration": 60, "samples": 2, "dispersions": {"speed_mps": 1}},
            )
        )["id"]
        evidence = "analysis/runs/" + key
        for _ in range(80):
            state = ok(api.get(evidence))["status"]
            if state in ("complete", "error"):
                break
            time.sleep(0.25)
        assert state == "complete"
        assert ok(api.get(evidence + "/certificate"))["validation"]["FAIL"] == 0
        assert ok(api.get(evidence + "/report"))["monte_carlo"]["n"] == 2
        print("Hosted analysis and certificate verified", flush=True)
        assert len(ok(api.get("listings"))["listings"]) >= 4
        spec = next(
            x for x in ok(api.get("campaign"))["missions"] if x["id"] == "dock"
        )["spec"]
        assert (
            api.post("sessions", json=dict(spec={**spec, "episodes": 61})).status_code
            == 402
        )
        session = ok(api.post("sessions", json=dict(spec=spec, challenge="dock")))
        path = "sessions/" + session["id"]
        seen = set()
        for _ in range(150):
            s = ok(api.get(path))
            seen.add(s["status"])
            if s["status"] in ("complete", "cancelled", "error"):
                break
            time.sleep(0.4)
        assert s["status"] == "complete" and len(s["episodes"]) == spec["episodes"], (
            seen
        )
        assert ok(api.post(path + "/claim"))["earned"] > 0
        print("Worker states", sorted(seen), len(s["episodes"]), "attempts", flush=True)
        video = s["videos"][0]["name"]
        video_bytes = api.get(path + "/videos/" + video).raise_for_status().content
        assert len(video_bytes) > 1000
        for _ in range(40):
            archived = api.get(path + "/archive/" + video)
            if archived.is_success:
                break
            time.sleep(0.4)
        assert archived.content == video_bytes, "archive mismatch"
        frame = BytesIO()
        Image.new("RGB", (320, 320)).save(frame, "JPEG")
        vision = ok(
            api.post(
                "vision/detect",
                json={"image_base64": base64.b64encode(frame.getvalue()).decode()},
            )
        )
        assert vision["backend"] == "onnx"
        receipt = ok(api.post("billing/checkout", json={"item": "credits-100"}))
        assert api.post("billing/sandbox/" + receipt["id"]).status_code == 303
        assert ok(api.get("me"))["credits"] == 100
        # Highlights already count toward the free plan's per-run export limit.
        clips = {clip["attempt"] for clip in s["videos"]}
        if len(clips) == 2:
            other = next(i for i in range(1, len(s["episodes"]) + 1) if i not in clips)
            denied = api.post(
                f"{path}/episodes/{other}/video?hd=true&spend=true", json={}
            )
            assert denied.status_code == 409 and ok(api.get("me"))["credits"] == 100
        attempt = s["videos"][0]["attempt"]
        endpoint = f"{path}/episodes/{attempt}/video?hd=true&spend=true"
        extra = ok(api.post(endpoint, json={}))
        assert ok(api.post(endpoint, json={})) == extra
        assert extra["hd"] and ok(api.get("me"))["credits"] == 95
        print(
            "Archived bytes",
            len(video_bytes),
            "Vision",
            vision["backend"],
            "HD export and ledger OK",
            flush=True,
        )
        ok(api.post("me/delete", json={"id": pilot["account"]["id"]}))
        assert api.get(path).status_code == 401
        assert api.get(evidence + "/report").status_code == 401
        print("Account removal OK")


if __name__ == "__main__":
    main()
