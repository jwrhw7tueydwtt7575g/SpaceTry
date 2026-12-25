import hashlib
import json
import platform
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import numpy as np

from . import VERSION


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def identity():
    root = Path(__file__).parent.parent
    files = sorted((root / "analysis").rglob("*.py")) + [
        root / "mission" / f
        for f in ("bodies.py", "physics.py", "params.py", "scene.py", "docking.py")
    ]
    files.append(root / "analysis/IGRF14.shc")
    code = digest(
        {
            str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in files
        }
    )
    deps = {"python": platform.python_version()}
    for pkg in ("numpy", "spiceypy", "sgp4", "fastapi", "pydantic", "reportlab", "scipy", "pyerfa"):
        try:
            deps[pkg] = version(pkg)
        except PackageNotFoundError:
            deps[pkg] = np.__version__ if pkg == "numpy" else None
    fixture = root / "analysis/validation/reference.json"
    return dict(
        model=VERSION,
        code_sha256=code,
        dependencies=deps,
        dependency_sha256=digest(deps),
        fixture_sha256=hashlib.sha256(fixture.read_bytes()).hexdigest()
        if fixture.is_file()
        else None,
    )
