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

from spaceforge_mvp.analysis.validation.full_force import assemble_fixture


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path)
    parser.add_argument("result", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    for path, limit, label in ((args.plan, 2 * 1024 * 1024, "plan"), (args.result, 65536, "result")):
        if not path.is_file() or path.is_symlink():
            parser.error(f"{label} file is missing or unsafe")
        if path.stat().st_size > limit:
            parser.error(f"{label} file exceeds {limit} bytes")
    plan_data = json.loads(args.plan.read_text())
    result = json.loads(args.result.read_text())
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
