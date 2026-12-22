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
    args = parser.parse_args()
    if args.validate:
        v = validation()
        print(json.dumps(v, indent=2))
        return int(v["counts"]["FAIL"] > 0)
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
