"""Monthly geometric, Earth-centered J2000 comparisons at common ephemeris times."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from spaceforge_mvp.analysis.forces import Analytic
from spaceforge_mvp.analysis.io.spice import isolated_grid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("leaps", type=Path)
    args = parser.parse_args()
    epochs = [
        f"{year}-{month:02d}-01T00:00:00Z"
        for year in range(2020, 2031)
        for month in range(1, 13)
    ]
    from jplephem.spk import SPK

    rows = []
    grid = isolated_grid(args.kernel, args.leaps, epochs)
    kernel = SPK.open(str(args.kernel))
    for epoch, days, ref in grid:

        def position(center, body):
            return kernel[center, body].compute(2451545.0, days)

        earth = position(3, 399)
        independent = {
            "sun": position(0, 10) - position(0, 3) - earth,
            "moon": position(3, 301) - earth,
        }
        for target, raw in ref.items():
            r = np.array(raw)
            y = Analytic().position(target, "earth", days)
            angle = np.arctan2(np.linalg.norm(np.cross(r, y)), np.dot(r, y))
            z = independent[target] * 1000
            reader_angle = np.arctan2(np.linalg.norm(np.cross(r, z)), np.dot(r, z))
            rows.append(
                dict(
                    epoch=epoch,
                    target=target,
                    reader_angle_arcsec=float(np.degrees(reader_angle) * 3600),
                    reader_error_m=float(np.linalg.norm(r - z)),
                    analytic_angle_arcsec=float(np.degrees(angle) * 3600),
                    analytic_error_m=float(np.linalg.norm(r - y)),
                )
            )
    kernel.close()
    hashes = {}
    for path in (args.kernel, args.leaps):
        with path.open("rb") as stream:
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
            hashes[path.name] = digest.hexdigest()
    print(
        json.dumps(
            dict(
                notice="Decision support only. Not flight certification.",
                kernels=hashes,
                frame="J2000",
                aberration="NONE",
                rows=rows,
            ),
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
