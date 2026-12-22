"""Generate independent samples with local CSPICE and an operator-supplied DE432s SPK."""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import spiceypy as spice


def reference(kernel):
    spice.furnsh(str(kernel))
    try:
        initial = np.array([7000.0, 0, 0, 0, 7.3, 1.2])
        mu = 398600.435507
        return dict(
            tool=spice.tkvrsn("TOOLKIT"),
            wrapper=spice.__version__,
            kernel=kernel.name,
            sha256=hashlib.sha256(kernel.read_bytes()).hexdigest(),
            mu_km=mu,
            initial=initial.tolist(),
            coast=[
                dict(t=t, state=spice.prop2b(mu, initial, t).tolist())
                for t in (60.0, 1200.0, 3600.0, 7200.0)
            ],
            vectors=[
                dict(
                    days=d,
                    body=b,
                    km=spice.spkpos(b, d * 86400.0, "J2000", "NONE", "EARTH")[
                        0
                    ].tolist(),
                )
                for d in (0.0, 7.0, 30.0, 9125.0)
                for b in ("sun", "moon")
            ],
        )
    finally:
        spice.unload(str(kernel))


if __name__ == "__main__":
    print(json.dumps(reference(Path(sys.argv[1])), indent=2))
