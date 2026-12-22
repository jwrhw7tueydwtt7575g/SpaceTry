"""One bounded compute queue per Studio process. Atomic publication, owner-only reads."""

import json
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .missions import Cancelled
from .montecarlo import campaign

ID = re.compile("[0-9a-f]{32}")


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(data, allow_nan=False, separators=(",", ":")), encoding="utf8"
    )
    os.replace(tmp, path)


class Jobs:
    def __init__(self, root=None):
        self.root = Path(
            root
            or os.getenv("ANALYSIS_DIR")
            or (
                "/data/analysis"
                if os.getenv("SPACEFORGE_CLOUD") == "1"
                else "runs/analysis"
            )
        )
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="analysis")
        self.lock = threading.RLock()
        self.pending = {}

    def cleanup(self):
        now = time.time()
        for p in self.root.iterdir():
            if (
                ID.fullmatch(p.name)
                and p.name not in self.pending
                and not p.is_symlink()
                and p.is_dir()
                and now - p.stat().st_mtime > 7 * 86400
            ):
                marker = p / "status.json"
                if (
                    not marker.is_file()
                    or marker.is_symlink()
                    or marker.stat().st_size > 65536
                ):
                    continue
                try:
                    saved = json.loads(marker.read_text())
                except (OSError, ValueError):
                    continue
                if (
                    isinstance(saved, dict)
                    and saved.get("id") == p.name
                    and saved.get("owner")
                ):
                    shutil.rmtree(p)

    def submit(self, owner, config):
        with self.lock:
            if (
                len(self.pending) >= 6
                or sum(o == owner for o, e in self.pending.values()) >= 2
            ):
                raise OverflowError
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.cleanup()
            if sum(1 for p in self.root.iterdir() if ID.fullmatch(p.name)) >= 256:
                raise OverflowError
            key = uuid.uuid4().hex
            path = self.root / key
            path.mkdir(mode=0o700)
            event = threading.Event()
            write(
                path / "status.json",
                dict(id=key, owner=owner, status="queued", progress=0),
            )
            self.pending[key] = (owner, event)
            try:
                self.pool.submit(self.work, path, owner, event, config)
            except RuntimeError:
                self.pending.pop(key, None)
                raise
            return key

    def work(self, path, owner, event, c):
        from dataclasses import asdict

        last = -1

        def status(state, progress, **extra):
            write(
                path / "status.json",
                dict(
                    id=path.name, owner=owner, status=state, progress=progress, **extra
                ),
            )

        def tick(x):
            nonlocal last
            pct = min(99, int(x * 100))
            if pct > last:
                status("running", pct)
                last = pct

        try:
            write(path / "config.json", asdict(c))
            start = time.monotonic()

            def stop():
                if time.monotonic() - start > 180:
                    raise TimeoutError
                return event.is_set()

            results = campaign(c, stop, tick)
            from .analysis_report import publish

            if stop():
                raise Cancelled
            publish(path, c, results)
            with self.lock:
                if stop():
                    raise Cancelled
                status("complete", 100, summary=results["summary"])
        except Cancelled:
            status("cancelled", max(0, last))
        except TimeoutError:
            status(
                "error",
                max(0, last),
                detail="Compute budget exceeded. Reduce duration or sample count.",
            )
        except Exception as exc:
            status(
                "error",
                max(0, last),
                detail="Analysis failed. Check the inputs and step size.",
                error=type(exc).__name__,
            )
        finally:
            with self.lock:
                self.pending.pop(path.name, None)

    def get(self, key, owner, cancel=False):
        if not ID.fullmatch(key):
            raise KeyError
        p = self.root / key
        if p.is_symlink() or (p / "status.json").is_symlink():
            raise KeyError
        with self.lock:
            try:
                s = json.loads((p / "status.json").read_text())
            except OSError:
                raise KeyError from None
            if s.pop("owner") != owner:
                raise KeyError
            if s["status"] in ("running", "queued"):
                if key not in self.pending:
                    s.update(status="error", detail="Interrupted by process restart.")
                elif cancel:
                    self.pending[key][1].set()
            return p, s
