"""Replay the pinned GOES-19 scalar field comparison. All data are public."""

import csv
import json
import math
from pathlib import Path

import numpy as np

from spaceforge_mvp.analysis.earth_orientation import EopTable, EopRecord
from spaceforge_mvp.analysis.frames import utc
from spaceforge_mvp.analysis.geomagnetic import (
    igrf14,
    magnetic_potential_and_field_ecef,
)
from spaceforge_mvp.analysis.io.tle import parse, teme_to_itrs_matrix

DATA = Path(__file__).with_name("telemetry")

# IERS finals2000A prediction rows from astropy-iers-data 0.2026.12.21.0.35.56.
FORECAST = EopTable(
    [
        EopRecord(61398, 0.084810, 0.353575, -0.1128021),
        EopRecord(61399, 0.084207, 0.354573, -0.1134136),
        EopRecord(61400, 0.083627, 0.355570, -0.1142370),
    ]
)


def compare():
    from sgp4.api import jday

    sat = parse((DATA / "goes19.tle").read_text())
    values = json.loads((DATA / "goes19.json").read_text())
    if sat.satnum != 60133 or values["satellite"] != 19 or len(values["rows"]) != 1439:
        raise ValueError("Wrong spacecraft or coverage")
    rows = []
    flagged = 0
    previous = None
    for epoch, total, arcjet in values["rows"]:
        dt = utc(epoch)
        if previous and (dt - previous).total_seconds() != 60:
            raise ValueError("Missing or duplicate minute")
        previous = dt
        if (
            type(arcjet) is not bool
            or type(total) not in (int, float)
            or not 0 < total < 10000
        ):
            raise ValueError("Invalid telemetry")
        if arcjet:
            flagged += 1
            continue
        error, r, _ = sat.sgp4(
            *jday(dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second)
        )
        if error:
            raise ValueError("SGP4 failed")
        ecef = teme_to_itrs_matrix(epoch, FORECAST) @ np.array(r) * 1000
        if not 41e6 < np.linalg.norm(ecef) < 43e6:
            raise ValueError("Unexpected GEO radius")
        year = 2026 + (dt - utc("2026-01-01T00:00:00Z")).total_seconds() / (365 * 86400)
        predicted = float(
            np.linalg.norm(magnetic_potential_and_field_ecef(ecef, igrf14(), year)[1])
            * 1e9
        )
        if not math.isfinite(predicted):
            raise ValueError("Invalid prediction")
        rows.append([epoch, total, predicted, predicted - total])
    return rows, flagged


def main():
    rows, flagged = compare()
    errors = np.asarray([r[-1] for r in rows])
    print(
        json.dumps(
            dict(
                notice="Decision support only. Not flight certification.",
                retained=len(rows),
                excluded_arcjet=flagged,
                bias_nt=float(errors.mean()),
                rmse_nt=float(np.mean(errors**2) ** 0.5),
                max_absolute_nt=float(abs(errors).max()),
            ),
            indent=2,
        )
    )
    with Path("runs/goes19_residuals.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["utc", "measured_nt", "igrf14_nt", "model_minus_measured_nt"])
        writer.writerows(rows)


if __name__ == "__main__":
    main()
