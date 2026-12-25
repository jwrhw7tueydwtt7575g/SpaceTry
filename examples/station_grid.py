"""Offline Astropy cross-check. Both paths use ERFA and matching IERS inputs."""

import json
import numpy as np
from astropy import units as u
from astropy.coordinates import CartesianRepresentation, GCRS, ITRS, TEME
from astropy.time import Time
from astropy.utils import iers

from spaceforge_mvp.analysis.earth_orientation import (
    EopRecord,
    EopTable,
    icrf_to_itrs_matrix,
)
from spaceforge_mvp.analysis.io.tle import teme_gcrs


def main():
    iers.conf.auto_download = False
    table = iers.earth_orientation_table.get()
    rows = []
    for year in range(1990, 2026, 5):
        stamp = f"{year}-01-01T12:00:00Z"
        t = Time(stamp, scale="utc")
        records = []
        for sample in (t - 1 * u.s, t, t + 1 * u.s):
            xp, yp = table.pm_xy(sample)
            records.append(
                EopRecord(
                    float(sample.mjd),
                    float(xp.to_value(u.arcsec)),
                    float(yp.to_value(u.arcsec)),
                    float(sample.delta_ut1_utc),
                )
            )
        eop = EopTable(records)
        station = np.array([6378137.0, 0.0, 0.0])
        ref = ITRS(CartesianRepresentation(station * u.m), obstime=t).transform_to(
            GCRS(obstime=t)
        )
        est = icrf_to_itrs_matrix(stamp, eop, model="iau2006").T @ station
        sat = np.array([7e6, 1e5, 2e5])
        satref = TEME(CartesianRepresentation(sat * u.m), obstime=t).transform_to(
            GCRS(obstime=t)
        )
        satest, _ = teme_gcrs(sat, np.zeros(3), stamp, eop)
        rows.append(
            dict(
                utc=stamp,
                station_error_m=float(
                    np.linalg.norm(est - ref.cartesian.xyz.to_value(u.m))
                ),
                teme_error_m=float(
                    np.linalg.norm(satest - satref.cartesian.xyz.to_value(u.m))
                ),
            )
        )
    print(
        json.dumps(
            dict(notice="Decision support only. Not flight certification.", rows=rows),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
