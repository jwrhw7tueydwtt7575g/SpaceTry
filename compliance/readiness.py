"""Offline host evidence. No collection of environment values, keys or user data."""

import argparse, hashlib, json, shutil, sqlite3, subprocess, tempfile
from importlib.metadata import distributions
from pathlib import Path
from contextlib import closing


def inventory():
    return sorted(
        [
            dict(name=x.metadata["Name"], version=x.version)
            for x in distributions()
            if x.metadata["Name"]
        ],
        key=lambda x: (x["name"].lower(), x["version"]),
    )


def drill(source, destination):
    if not source.is_file() or destination.exists():
        raise ValueError("Supply an existing source and a new destination")
    with destination.open("xb"):
        pass
    destination.chmod(0o600)
    with (
        closing(
            sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
        ) as original,
        closing(sqlite3.connect(destination)) as backup,
    ):
        original.backup(backup)
        with (
            tempfile.TemporaryDirectory() as temp,
            closing(sqlite3.connect(Path(temp) / "restore.db")) as restored,
        ):
            backup.backup(restored)
            if restored.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Restore integrity failure")

            def fingerprint(db):
                h = hashlib.sha256()
                for line in db.iterdump():
                    h.update(line.encode() + b"\n")
                return h.hexdigest()

            mark = fingerprint(backup)
            if mark != fingerprint(restored):
                raise ValueError("Restored contents changed")
    return {"restore": "PASS", "sqlite_dump_sha256": mark}


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="mode", required=True)
    sub.add_parser("sbom")
    sub.add_parser("scan")
    command = sub.add_parser("drill")
    command.add_argument("source", type=Path)
    command.add_argument("destination", type=Path)
    a = p.parse_args()
    if a.mode == "sbom":
        result = {"scope": "Installed Python distributions", "packages": inventory()}
    elif a.mode == "drill":
        result = drill(a.source, a.destination)
    elif shutil.which("trivy"):
        raise SystemExit(
            subprocess.run(
                [
                    "trivy",
                    "fs",
                    "--offline-scan",
                    "--skip-db-update",
                    "--skip-java-db-update",
                    "--skip-check-update",
                    "--disable-version-check",
                    "--scanners",
                    "vuln",
                    "--format",
                    "json",
                    "--exit-code",
                    "1",
                    "requirements.txt",
                ],
                check=False,
            ).returncode
        )
    else:
        result = {"scan": "SKIPPED", "reason": "Offline Trivy executable unavailable"}
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
