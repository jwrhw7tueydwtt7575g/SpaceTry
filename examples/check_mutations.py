"""Single-change mutation checks in disposable copies. Never edit the working tree."""

import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

CASES = [
    ("forces/__init__.py", "a = -body.mu / d**2", "a = body.mu / d**2", "force_frame"),
    ("frames.py", "[sin(a), cos(a), 0]", "[-sin(a), cos(a), 0]", "force_frame"),
    ("io/oem.py", "len(line) > 512", "len(line) > 513", "wire"),
    (
        "validation/full_force.py",
        "if digest != expected:",
        "if digest == expected:",
        "fixture",
    ),
]


def run(folder, oracle, expected):
    target = f"spaceforge_mvp/tests/test_analysis_fuzz.py::test_{oracle}_oracles"
    outcome = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", target],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if outcome.returncode != expected or (
        expected
        and (
            "1 failed" not in outcome.stdout
            or "AssertionError" not in outcome.stdout
            and "DID NOT RAISE" not in outcome.stdout
        )
    ):
        raise SystemExit(f"Unexpected baseline or surviving mutation for {oracle}")


def main():
    for file, before, after, oracle in CASES:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "spaceforge_mvp"
            shutil.copytree(
                "spaceforge_mvp",
                root,
                ignore=shutil.ignore_patterns(
                    "__pycache__", "*.pyc", "*.db", "*.env", "static"
                ),
            )
            path = root / "analysis" / file
            source = path.read_text()
            if source.count(before) != 1:
                raise SystemExit(f"Update mutation target in {file}")
            run(tmp, oracle, 0)
            path.write_text(source.replace(before, after))
            for cache in root.rglob("__pycache__"):
                shutil.rmtree(cache)
            run(tmp, oracle, 1)
            print(f"Detected mutation in {file}")


if __name__ == "__main__":
    main()
