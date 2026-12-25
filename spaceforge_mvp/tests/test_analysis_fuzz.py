"""Deterministic bounded fuzz cases and physical oracles for the CI mutation gate."""

import hashlib
import json
import random

import numpy as np
import pytest

from spaceforge_mvp.analysis.constants import BODIES_3D
from spaceforge_mvp.analysis.forces import gravity
from spaceforge_mvp.analysis.frames import rz
from spaceforge_mvp.analysis.io import oem, omm, tle
from spaceforge_mvp.analysis.validation.full_force import verify_fixture


def test_force_frame_oracles():
    rng = np.random.default_rng(124)
    body = BODIES_3D["earth"]
    for _ in range(200):
        r = rng.normal(size=3)
        r *= rng.uniform(6.5e6, 5e7) / np.linalg.norm(r)
        a = gravity(r, body).acceleration
        assert np.dot(a, r) == pytest.approx(-body.mu / np.linalg.norm(r))
        angle = rng.uniform(-np.pi, np.pi)
        rotated = rz(angle) @ [1.0, 0.0, 0.0]
        assert np.arctan2(rotated[1], rotated[0]) == pytest.approx(angle)
        assert np.linalg.norm(rz(angle) @ r) == pytest.approx(np.linalg.norm(r))


def test_wire_oracles():
    rng = random.Random(90)
    for _ in range(128):
        wire = rng.randbytes(rng.randrange(0, 256)).decode("latin1")
        for parse in (oem.parse, omm.parse, tle.parse):
            with pytest.raises(ValueError):
                parse(wire)
    with pytest.raises(ValueError):
        oem.lines("x" * 513)


def test_fixture_oracles():
    rng = random.Random(8)
    for _ in range(128):
        data = rng.randbytes(rng.randrange(0, 512))
        rows = verify_fixture(data, hashlib.sha256(data).hexdigest())
        assert rows and all(row["status"] == "FAIL" for row in rows)
    data = json.dumps({"schema": 1}).encode()
    assert verify_fixture(data, "0" * 64)[0]["name"] == "Full-force fixture digest"
