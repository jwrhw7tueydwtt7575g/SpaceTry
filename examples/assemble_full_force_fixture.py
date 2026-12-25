"""Assemble an external full-force fixture from a SpaceForge plan.

The operator supplies final_state from an independent tool (Orekit/GMAT/
Basilisk). This script validates the plan and fixture schema but never invents
or verifies the external trajectory itself.

Example result JSON:
{
  "name": "meo_combined",
  "tool": "Orekit",
  "tool_version": "12.x",
  "source": "independent reference run",
  "command": "exact command/script executed",
  "generated_at": "2026-12-23T00:00:00Z",
  "gravity": "EGM96 zonal degree 2",
  "ephemeris": "vectors supplied at fixture knots",
  "integrator": "tool integrator settings",
  "final_state": [x, y, z, vx, vy, vz],
  "tolerance": {"position_m": 5.0, "velocity_mps": 0.005}
}
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from spaceforge_mvp.analysis.validation.full_force import (
    assemble_fixture,
    assemble_multi_fixture,
)


def _read_json(path: Path, limit: int, label: str, parser: argparse.ArgumentParser):
    if not path.is_file() or path.is_symlink():
        parser.error(f"{label} file is missing or unsafe")
    if path.stat().st_size > limit:
        parser.error(f"{label} file exceeds {limit} bytes")
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path, nargs="?")
    parser.add_argument("result", type=Path, nargs="?")
    parser.add_argument(
        "--multi",
        type=Path,
        help="JSON list of {\"plan\": ..., \"result\": ...} pairs (1–4 cases)",
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if args.multi:
        if args.plan or args.result:
            parser.error("Use either positional plan/result or --multi, not both")
        manifest = _read_json(args.multi, 65536, "multi manifest", parser)
        if not isinstance(manifest, list) or not 1 <= len(manifest) <= 4:
            parser.error("--multi manifest must contain 1–4 entries")
        base_dir = args.multi.resolve().parent
        pairs = []
        for idx, entry in enumerate(manifest):
            if not isinstance(entry, dict) or set(entry) != {"plan", "result"}:
                parser.error(f"Invalid manifest entry {idx}")
            plan_path = Path(entry["plan"])
            result_path = Path(entry["result"])
            if not plan_path.is_absolute():
                plan_path = base_dir / plan_path
            if not result_path.is_absolute():
                result_path = base_dir / result_path
            pairs.append(
                (
                    _read_json(plan_path, 2 * 1024 * 1024, f"plan[{idx}]", parser),
                    _read_json(result_path, 262144, f"result[{idx}]", parser),
                )
            )
        fixture = assemble_multi_fixture(pairs)
    else:
        if not args.plan or not args.result:
            parser.error("Supply plan and result files, or --multi manifest.json")
        plan_data = _read_json(args.plan, 2 * 1024 * 1024, "plan", parser)
        result = _read_json(args.result, 262144, "result", parser)
        fixture = assemble_fixture(plan_data, result)
    raw = (json.dumps(fixture, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    if args.out.exists() and not args.force:
        parser.error("output exists; use a new path or --force")
    if args.out.is_symlink():
        parser.error("output symlink rejected")
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if args.force else os.O_EXCL)
    with os.fdopen(os.open(args.out, flags, 0o600), "wb") as stream:
        stream.write(raw)
    print(
        json.dumps(
            dict(
                path=str(args.out),
                bytes=len(raw),
                sha256=hashlib.sha256(raw).hexdigest(),
                notice="Review tool metadata and tolerances before using this fixture.",
            )
        )
    )


if __name__ == "__main__":
    main()
