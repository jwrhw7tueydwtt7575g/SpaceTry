"""One bounded compute queue per Studio process. Atomic publication, owner-only reads."""

import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .missions import Cancelled
from .montecarlo import campaign

ID = re.compile("[0-9a-f]{32}")
MAX_JOBS_TOTAL = 256
MAX_JOBS_PER_OWNER = 32
RETENTION_S = 7 * 86400
TERMINAL_STATES = ("complete", "cancelled", "error")


def write(path, data):
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".sf-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf8") as stream:
            stream.write(json.dumps(data, allow_nan=False, separators=(",", ":")))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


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

    def _read_marker(self, p):
        marker = p / "status.json"
        if not marker.is_file() or marker.is_symlink() or marker.stat().st_size > 65536:
            return None
        try:
            saved = json.loads(marker.read_text(encoding="utf8"))
        except (OSError, ValueError):
            return None
        if (
            isinstance(saved, dict)
            and saved.get("id") == p.name
            and isinstance(saved.get("owner"), str)
            and saved.get("owner")
        ):
            return saved
        return None

    def cleanup(self, owner=None):
        now = time.time()
        candidates = []
        owner_candidates = []
        total_dirs = 0
        for p in self.root.iterdir():
            if not (ID.fullmatch(p.name) and not p.is_symlink() and p.is_dir()):
                continue
            total_dirs += 1
            if p.name in self.pending:
                continue
            saved = self._read_marker(p)
            if saved is None:
                continue
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            if now - mtime > RETENTION_S:
                shutil.rmtree(p, ignore_errors=True)
                total_dirs -= 1
                continue
            if saved.get("status") in TERMINAL_STATES:
                candidates.append((mtime, p, saved["owner"]))
                if owner is not None and saved["owner"] == owner:
                    owner_candidates.append((mtime, p))
        # Evict oldest terminal runs for the submitting owner first, then globally,
        # so one tenant cannot exhaust shared capacity for 7 days.
        if owner is not None and len(owner_candidates) >= MAX_JOBS_PER_OWNER:
            owner_candidates.sort(key=lambda item: item[0])
            for _, victim in owner_candidates[: len(owner_candidates) - MAX_JOBS_PER_OWNER + 1]:
                shutil.rmtree(victim, ignore_errors=True)
                total_dirs -= 1
                candidates = [c for c in candidates if c[1] != victim]
        if total_dirs >= MAX_JOBS_TOTAL:
            candidates.sort(key=lambda item: item[0])
            excess = total_dirs - MAX_JOBS_TOTAL + 1
            for _, victim, _ in candidates[:excess]:
                shutil.rmtree(victim, ignore_errors=True)

    def submit(self, owner, config):
        with self.lock:
            if (
                len(self.pending) >= 6
                or sum(o == owner for o, e in self.pending.values()) >= 2
            ):
                raise OverflowError
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.cleanup(owner)
            owner_count = 0
            total_count = 0
            for p in self.root.iterdir():
                if not (ID.fullmatch(p.name) and not p.is_symlink() and p.is_dir()):
                    continue
                total_count += 1
                saved = self._read_marker(p)
                if saved is not None and saved["owner"] == owner:
                    owner_count += 1
            if total_count >= MAX_JOBS_TOTAL or owner_count >= MAX_JOBS_PER_OWNER:
                raise OverflowError
            key = uuid.uuid4().hex
            path = self.root / key
            path.mkdir(mode=0o700)
            event = threading.Event()
            try:
                write(
                    path / "status.json",
                    dict(id=key, owner=owner, status="queued", progress=0),
                )
                self.pending[key] = (owner, event)
                self.pool.submit(self.work, path, owner, event, config)
            except Exception:
                self.pending.pop(key, None)
                shutil.rmtree(path, ignore_errors=True)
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
                s = json.loads((p / "status.json").read_text(encoding="utf8"))
            except (OSError, ValueError):
                raise KeyError from None
            if not isinstance(s, dict) or "owner" not in s or "status" not in s:
                raise KeyError
            if s.pop("owner") != owner:
                raise KeyError
            if s["status"] in ("running", "queued"):
                if key not in self.pending:
                    s.update(status="error", detail="Interrupted by process restart.")
                elif cancel:
                    self.pending[key][1].set()
            return p, s
