"""Replay an exported, trusted campaign manifest without a running web service."""

import argparse
import json
import hashlib
from pathlib import Path
from .campaigns import replay


def main():
    p = argparse.ArgumentParser()
    p.add_argument("manifest", type=Path)
    p.add_argument("--sha256", help="Expected digest from a trusted campaign report")
    args = p.parse_args()
    if (
        args.manifest.absolute() != args.manifest.resolve()
        or not args.manifest.is_file()
    ):
        p.error("Expected a regular manifest file without symbolic links")
    if args.manifest.stat().st_size > 1048576:
        raise ValueError("Manifest too large")
    raw = args.manifest.read_bytes()
    if args.sha256 and hashlib.sha256(raw).hexdigest() != args.sha256:
        p.error("Manifest differs from the trusted digest")
    cfg = json.loads(raw)
    print(json.dumps(replay(cfg), sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
