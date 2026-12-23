import argparse
import json
from pathlib import Path

from .analysis_report import publish
from .config import Config
from .montecarlo import campaign
from .validation import validation


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--evidence-pack", type=Path)
    parser.add_argument("--full-force-plan", type=Path)
    parser.add_argument("--full-force-verify", type=Path)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    if args.validate:
        v = validation()
        print(json.dumps(v, indent=2))
        return int(v["counts"]["FAIL"] > 0)
    if args.evidence_pack:
        from .evidence_pack import build_pack

        raw = build_pack()
        args.evidence_pack.write_bytes(raw)
        v = validation()
        print(
            json.dumps(
                dict(
                    path=str(args.evidence_pack),
                    bytes=len(raw),
                    counts=v["counts"],
                )
            )
        )
        return int(v["counts"]["FAIL"] > 0)
    if args.full_force_plan:
        from .validation.full_force import plan

        if args.full_force_plan.stat().st_size > 65536:
            parser.error("Configuration must be at most 64 KiB")
        c = Config(**json.loads(args.full_force_plan.read_text()))
        print(json.dumps(plan(c), indent=2))
        return 0
    if args.full_force_verify:
        from .validation.full_force import verify_fixture

        raw = args.full_force_verify.read_bytes()
        rows = verify_fixture(raw, args.sha256 or "")
        print(json.dumps(rows, indent=2))
        return int(any(row["status"] == "FAIL" for row in rows))
    if not args.config or not args.out or args.config.stat().st_size > 65536:
        parser.error("Supply --config (≤64 KiB) and a new --out directory")
    c = Config(**json.loads(args.config.read_text()))
    result = campaign(c)
    args.out.mkdir(parents=True, exist_ok=False)
    publish(args.out, c, result)
    print(json.dumps(result["summary"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
