"""Thread-safe live runs and bounded replay storage for Mission Studio."""
from __future__ import annotations

from collections import OrderedDict, deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
from typing import Any, Dict, List, Optional, Sequence
import uuid

from .params import MissionSpec, validate_spec
from .policies import FlightPolicy, run_policy_episode
from .report import apply_recommendations, build_training_curves
from .scene import MissionScene, build_scene
from .trainer import downsample_frames, train_session
from .videos import VIDEO_NAME, highlights, render_video

RUN_NAME = re.compile(r"run_[0-9]{8}_[0-9]{6}_[0-9a-f]{6}")
TRACE_NAME = re.compile(r"[1-9][0-9]{0,2}\.json")
FINISHED = ("complete", "error", "cancelled")


def _runs_dir() -> Path:
    return Path(os.environ.get("MISSION_RUNS_DIR") or
                Path(__file__).resolve().parents[2] / "runs" / "mission_sessions")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"run_{stamp}_{uuid.uuid4().hex[:6]}"


def _atomic(path: Path, data) -> None:
    """Readers see either the last committed JSON or the complete new file."""
    encoded = json.dumps(data, allow_nan=False, separators=(",", ":"))
    with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent,
                                     prefix=".studio-", suffix=".tmp", delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read(path: Path):
    if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
        raise KeyError(path.name)
    return json.loads(path.read_text(encoding="utf8"))


def _summary(data, spec):
    final = (data.get("report") or {}).get("final_performance", {})
    clips = data.get("videos") or []
    return {
        "id": data["id"], "status": data["status"], "created_at": data["created_at"],
        "summary": spec.summary_text(), "mission": spec.resolved_kind(), "target": spec.target,
        "rocket_type": spec.rocket_type, "avatar": spec.avatar, "rocket_livery": spec.rocket_livery,
        "episodes": len(data.get("episodes", [])), "episodes_total": spec.episodes,
        "success_rate": final.get("success_rate"), "best_reward": (data.get("best") or {}).get("reward"),
        "has_model": bool(data.get("model_id")), "parent_id": data.get("parent_id"),
        "thumbnail": clips[0].get("thumbnail") if clips else None,
        "final_replay": (data.get("final_replay") or {}).get("outcome_label"),
        "final_replay_frames": bool(data.get("final_replay")),
    }


class Session:
    def __init__(self, session_id: str, spec: MissionSpec, scene: MissionScene,
                 parent_id=None, applied_improvements=None, status="queued", created_at=None):
        if not RUN_NAME.fullmatch(session_id):
            raise ValueError("Invalid run identifier")
        self.id = session_id
        self.spec, self.scene = spec, scene
        self.parent_id = parent_id
        self.applied_improvements = list(applied_improvements or spec.improvements or [])
        self.status = status
        self.created_at = created_at or _now_iso()
        self.updated_at = self.created_at
        self.error: Optional[str] = None
        self.episodes: List[Dict[str, Any]] = []
        self.videos: List[Dict[str, Any]] = []
        self.report = self.final_replay = self.model_id = None
        self.best = self.best_params = self.curve = None
        self.events = deque(maxlen=16)
        self.event_index = 0
        self.runs_dir = _runs_dir()
        self._condition = threading.Condition()
        self._files = threading.RLock()
        self._thread = None
        self.stop = threading.Event()
        self.remote = False

    def is_running(self):
        return self.status not in FINISHED

    def cancel(self):
        with self._condition:
            if self.is_running():
                self.stop.set()
                self._condition.notify_all()
            return self.status

    def emit(self, event: Dict[str, Any]) -> None:
        with self._condition:
            self.event_index += 1
            self.events.append(event)
            self.updated_at = _now_iso()
            self._condition.notify_all()

    def wait_events(self, index: int, timeout=15.0):
        with self._condition:
            self._condition.wait_for(lambda: self.event_index > index or not self.is_running(), timeout)
            count = self.event_index-index
            if count > len(self.events):
                return [{"type": "hello", "snapshot": self.snapshot()}], self.event_index
            return list(self.events)[-count:] if count > 0 else [], self.event_index

    def snapshot(self):
        with self._condition:
            return {
                "id": self.id, "status": self.status, "error": self.error,
                "created_at": self.created_at, "updated_at": self.updated_at,
                "spec": self.spec.to_dict(), "scene": self.scene.public_dict(),
                "episodes": list(self.episodes), "videos": list(self.videos),
                "curve": self.curve or build_training_curves(self.episodes),
                "progress": round(len(self.episodes)/self.spec.episodes, 3),
                "episodes_total": self.spec.episodes, "best": self.best, "report": self.report,
                "final_replay": ({k: v for k, v in self.final_replay.items() if k != "frames"}
                                 if self.final_replay else None),
                "model_id": self.model_id, "parent_id": self.parent_id,
                "applied_improvements": self.applied_improvements, "has_model": bool(self.model_id),
            }

    def session_dir(self) -> Path:
        directory = self.runs_dir / self.id
        if directory.is_symlink():
            raise KeyError(self.id)
        return directory

    def initialize(self):
        directory = self.session_dir()
        directory.mkdir(parents=True, exist_ok=False)
        (directory / "episodes").mkdir()
        _atomic(directory / "session.json", self.snapshot())

    def save_episode(self, episode, best):
        directory = self.session_dir() / "episodes"
        if directory.is_symlink():
            raise ValueError("Invalid trace directory")
        _atomic(directory / f"{episode['attempt']}.json", episode)
        with self._condition:
            self.best = best
            self.episodes.append({k: v for k, v in episode.items() if k != "frames"})
        if self.remote or episode["attempt"] % 12 == 0:
            _atomic(self.session_dir() / "session.json", self.snapshot())

    def episode(self, attempt):
        if not 1 <= attempt <= len(self.episodes):
            raise KeyError(attempt)
        try:
            return _read(self.session_dir() / "episodes" / f"{attempt}.json")
        except KeyError:
            # Old sessions predate persisted traces. The best policy remains replayable.
            return dict(self.episodes[attempt-1])

    def _clip(self, attempt, label,hd=False):
        episode = self.episode(attempt)
        if not episode.get("frames"):
            raise KeyError("No saved frames")
        return render_video(self.session_dir() / "videos", self.scene, episode, label,
                            self.stop.is_set if self.is_running() else lambda: False, hd=hd)

    def generate_highlights(self, report):
        clips = []
        for label, summary in highlights(self.episodes):
            try:
                clips.append(self._clip(summary["attempt"], label))
            except InterruptedError:
                raise
            except (OSError, RuntimeError, ValueError, KeyError):
                report["video_error"] = "A highlight could not be encoded. Its replay is still available."
        report["videos"] = clips

    def video_for(self, attempt: int,hd=False):
        with self._files:
            if self.is_running():
                raise ValueError("Video export becomes available when training stops.")
            for item in self.videos:
                if item["attempt"] == attempt and (not hd or item.get("hd")) and self.video_path(item["name"]).is_file():
                    return item
            label=next((x["label"] for x in self.videos if x["attempt"]==attempt),f"Attempt {attempt}")
            clip = self._clip(attempt, label, hd=hd)
            with self._condition:
                self.videos = [v for v in self.videos if v["attempt"] != attempt] + [clip]
                if self.report:
                    self.report = {**self.report, "videos": self.videos}
                    _atomic(self.session_dir() / "report.json", self.report)
                _atomic(self.session_dir() / "session.json", self.snapshot())
            return clip

    def video_path(self, name):
        if not VIDEO_NAME.fullmatch(name):
            raise KeyError(name)
        if not any(name in (v.get("name"), v.get("thumbnail")) for v in self.videos):
            raise KeyError(name)
        folder = self.session_dir() / "videos"
        file = folder / name
        if folder.is_symlink() or file.is_symlink() or not file.is_file() or file.stat().st_nlink != 1:
            raise KeyError(name)
        return file

    def finish(self, policy, report, final_replay):
        directory = self.session_dir()
        from .provenance import digest, MODEL
        model = policy.to_model()
        report["model_hash"] = digest(model)
        model.update(model_hash=report["model_hash"], model_version=MODEL, spec_hash=report["verification"]["spec_hash"])
        model.update({
            "model_id": self.id, "session_id": self.id, "created_utc": _now_iso(),
            "mission_summary": self.spec.summary_text(), "spec": self.spec.to_dict(),
            "best_attempt": self.best["attempt"], "best_reward": self.best["reward"],
            "final_replay": {k: v for k, v in final_replay.items() if k != "frames"},
        })
        # The snapshot is the commit point. No client can see "complete"
        # before the model, report and videos are readable.
        with self._condition:
            if self.stop.is_set():
                raise InterruptedError
            self.updated_at = _now_iso()
            self.curve = report["curves"]
            state = {**self.snapshot(), "status": "complete", "has_model": True, "model_id": self.id,
                     "final_replay": model["final_replay"], "report": report, "videos": report["videos"]}
            _atomic(directory / "model.json", model)
            _atomic(directory / "report.json", report)
            _atomic(directory / "session.json", state)
            self.model_id, self.report, self.videos = self.id, report, report["videos"]
            self.final_replay = final_replay
            self.status = "complete"
            self.emit({"type": "done", "session_id": self.id, "model_id": self.id, "status": "complete",
                       "report": report, "final_replay": final_replay, "best": self.best,
                       "curve": self.curve, "episodes_total": self.spec.episodes})

    def interrupt(self, error=None):
        with self._condition:
            self.error = error
            self.status = "error" if error else "cancelled"
            self.updated_at = _now_iso()
            try:
                _atomic(self.session_dir() / "session.json", self.snapshot())
            except (OSError, KeyError, ValueError):
                self.error = "The session could not be saved. Check the local runs directory."
                self.status = "error"
            self.emit({"type": self.status, "status": self.status, "error": self.error,
                       "session_id": self.id})

    @classmethod
    def from_disk(cls, directory: Path, live=False):
        data, spec = _saved(directory,live)
        session = cls(directory.name, spec, build_scene(spec), data.get("parent_id"),
                      data.get("applied_improvements"), data["status"], data.get("created_at"))
        session.runs_dir = directory.parent
        session.updated_at = data.get("updated_at", session.created_at)
        session.episodes = data.get("episodes", [])
        session.videos = data.get("videos", [])
        for attr in ("report", "final_replay", "model_id", "best", "curve", "error"):
            setattr(session, attr, data.get(attr))
        return session


def _saved(directory,live=False):
    if not RUN_NAME.fullmatch(directory.name) or directory.is_symlink():
        raise KeyError(directory.name)
    data = _read(directory / "session.json")
    if data["id"] != directory.name:
        raise KeyError(directory.name)
    spec = validate_spec(MissionSpec.from_dict(data["spec"]))
    if not live and data.get("status") not in FINISHED:
        # A hard shutdown can leave up to eleven completed traces beyond
        # the last generation snapshot. Only accept contiguous atomic writes.
        episodes = data.setdefault("episodes", [])
        for attempt in range(len(episodes) + 1, spec.episodes + 1):
            try:
                episode = _read(directory / "episodes" / f"{attempt}.json")
                if episode["attempt"] != attempt or not episode["frames"]:
                    break
                best = data.get("best")
                if not best or (episode["success"], episode["reward"]) > (best["success"], best["reward"]):
                    data["best"] = {k: episode[k] for k in ("attempt", "success", "reward")}
                episodes.append({k: v for k, v in episode.items() if k != "frames"})
            except (KeyError, ValueError, OSError, TypeError):
                break
        data.update(status="cancelled", model_id=None, error="Training was interrupted.",
                    curve=build_training_curves(episodes))
    if data.get("model_id") != directory.name or not (directory / "model.json").is_file():
        data["model_id"] = None
    data["videos"] = [item for item in data.get("videos", []) if isinstance(item, dict)
                      and all(VIDEO_NAME.fullmatch(str(item.get(k))) for k in ("name", "thumbnail"))]
    return data, spec


class SessionManager:
    """Index every saved run. Only active runs and a small recent set hold scenes."""

    def __init__(self, runs_dir: Optional[Path] = None):
        self.runs_dir = Path(runs_dir or _runs_dir()).resolve()
        self._sessions: OrderedDict[str, Session] = OrderedDict()
        self.remote = None
        self._index = {}
        self._lock = threading.RLock()
        if self.runs_dir.is_dir():
            for directory in self.runs_dir.iterdir():
                try:
                    data, spec = _saved(directory)
                    self._index[directory.name] = _summary(data, spec)
                    self._clean_partial_files(directory)
                except (KeyError, ValueError, OSError, TypeError, AttributeError, OverflowError):
                    continue

    @staticmethod
    def _clean_partial_files(directory):
        # Clean only Studio's abandoned writes, never user-created files.
        import time
        for folder in (directory, directory / "episodes", directory / "videos"):
            if folder.is_symlink() or not folder.is_dir():
                continue
            for item in folder.iterdir():
                if item.is_symlink() or time.time()-item.stat().st_mtime < 3600:
                    continue
                if re.fullmatch(r"\.studio-[a-z0-9_]+\.tmp", item.name):
                    item.unlink()
                elif re.fullmatch(r"\.encoding-[a-z0-9_]+", item.name) and item.is_dir():
                    if all(VIDEO_NAME.fullmatch(f.name) and not f.is_symlink() for f in item.iterdir()):
                        shutil.rmtree(item)

    def _cache(self, session):
        self._sessions[session.id] = session
        self._sessions.move_to_end(session.id)
        for key in list(self._sessions):
            if len(self._sessions) <= 8:
                break
            old = self._sessions[key]
            if not old.is_running() and old._files.acquire(blocking=False):
                try:
                    self._index[key] = _summary(old.snapshot(), old.spec)
                    del self._sessions[key]
                finally:
                    old._files.release()

    def create_session(self, spec: MissionSpec, parent_id: Optional[str] = None,
                       applied_improvements: Optional[Sequence[str]] = None,
                       pace_s: Optional[float] = None):
        spec = validate_spec(spec)
        session = Session(_new_id(), spec, build_scene(spec), parent_id, applied_improvements)
        session.runs_dir = self.runs_dir
        if pace_s is None:
            try:
                pace_s = float(os.environ.get("MISSION_TRAIN_PACE", "0.25"))
            except ValueError:
                pace_s = .25
        with self._lock:
            if not self.remote and sum(s.is_running() for s in self._sessions.values()) >= 4:
                raise RuntimeError("Four runs are already training. Stop one or wait for it to finish.")
            session.initialize()
            self._cache(session)
            if self.remote:return session
            session._thread = threading.Thread(target=train_session, args=(session, max(0., pace_s)),
                                               name=f"mission-train-{session.id}", daemon=True)
            session._thread.start()
        return session

    def get(self, session_id: str):
        with self._lock:
            session = self._sessions.get(session_id)
            if self.remote:
                if not RUN_NAME.fullmatch(session_id):raise KeyError(session_id)
                path=self.runs_dir / session_id
                status_file = path / "session.json"
                if not status_file.is_file():
                    raise KeyError(session_id)
                st = status_file.stat()
                stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
                if session is None or getattr(session,"stamp",None)!=stamp:
                    session=Session.from_disk(path,live=True)
                    session.stamp=stamp
                    self._cache(session)
                return session
            if session is None:
                if session_id not in self._index:
                    raise KeyError(session_id)
                session = Session.from_disk(self.runs_dir / session_id)
                self._cache(session)
            self._sessions.move_to_end(session_id)
            return session

    def list_sessions(self):
        with self._lock:
            if self.remote:
                index={}
                for path in self.runs_dir.iterdir() if self.runs_dir.exists() else ():
                    try:
                        data,spec=_saved(path,True)
                        index[path.name]=_summary(data,spec)
                    except (KeyError,ValueError,OSError,TypeError):continue
                return sorted(index.values(),key=lambda row:row["created_at"],reverse=True)
            index = dict(self._index)
            for key, session in self._sessions.items():
                index[key] = _summary(session.snapshot(), session.spec)
        return sorted(index.values(), key=lambda row: row["created_at"], reverse=True)

    def list_models(self):
        return [{**item, "model_id": item["id"], "session_id": item["id"]}
                for item in self.list_sessions() if item["has_model"]]

    def get_episode(self, session_id, attempt):
        return self.get(session_id).episode(attempt)

    def delete(self, session_id):
        with self._lock:
            session = self.get(session_id)
            if session.is_running():
                raise ValueError("Stop training before deleting this run.")
            with session._files:
                directory = session.session_dir()
                if directory.parent != self.runs_dir or _read(directory / "session.json").get("id") != session_id:
                    raise ValueError("Run has moved.")
                for item in directory.iterdir():
                    if item.is_symlink():
                        raise ValueError("This run contains a symbolic link.")
                    if item.name in ("model.json", "report.json", "session.json") and item.is_file():
                        continue
                    pattern = {"videos": VIDEO_NAME, "episodes": TRACE_NAME}.get(item.name)
                    if not pattern or not item.is_dir() or any(
                        obj.is_symlink() or not obj.is_file() or not pattern.fullmatch(obj.name)
                        for obj in item.iterdir()
                    ):
                        raise ValueError("This folder contains files outside the saved run.")
                shutil.rmtree(directory)
                self._sessions.pop(session_id, None)
                self._index.pop(session_id, None)

    def replay_model(self, session_id, seed=1):
        session = self.get(session_id)
        if not session.model_id:
            raise KeyError(session_id)
        model = _read(session.session_dir() / "model.json")
        policy = FlightPolicy.from_model(session.scene, model)
        result = run_policy_episode(session.scene, policy, seed=seed, record_frames=True)
        result["frames"] = downsample_frames(result["frames"], max_frames=150)
        result["attempt"] = model.get("best_attempt", 1)
        result.pop("telemetry", None)
        return {"session_id": session.id, "model_id": session.id,
                "spec": session.spec.to_dict(), "scene": session.scene.public_dict(),
                "result": result, "report": session.report}

    def apply_improvements(self, session_id, rec_ids: Sequence[str], pace_s=None):
        session = self.get(session_id)
        if not session.report:
            raise ValueError("This run has no completed report yet.")
        possible = {rec["id"] for rec in session.report["improvements"]}
        if not rec_ids or not set(rec_ids).issubset(possible):
            raise ValueError("Choose improvements from this report.")
        ids = list(dict.fromkeys(rec_ids))
        new_spec = apply_recommendations(session.spec, session.report, ids)
        return self.create_session(new_spec, session.id, ids, pace_s)
