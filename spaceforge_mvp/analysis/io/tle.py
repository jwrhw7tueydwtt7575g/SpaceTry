"""Optional SGP4 adapter. Outputs TEME km and km/s."""


def parse(text):
    if len(text) > 144 or not text.isascii():
        raise ValueError("TLE length")
    rows = text.splitlines()
    if len(rows) != 2:
        raise ValueError("Two TLE lines required")
    for n, line in enumerate(rows, 1):
        if (
            len(line) != 69
            or not line.startswith(f"{n} ")
            or sum(int(c) if c.isdigit() else int(c == "-") for c in line[:-1]) % 10
            != int(line[-1])
        ):
            raise ValueError("Bad TLE checksum or layout")
    if rows[0][2:7] != rows[1][2:7]:
        raise ValueError("Satellite mismatch")
    from sgp4.api import Satrec

    sat = Satrec.twoline2rv(*rows)
    if sat.error:
        raise ValueError("SGP4 initialization failed")
    return sat


def dumps(sat):
    from sgp4.exporter import export_tle

    return "\n".join(export_tle(sat)) + "\n"


def teme_to_itrs_matrix(epoch, eop):
    """Vallado TEME → ITRS, GMST82 and polar motion without TIO locator."""
    import erfa
    from ..earth_orientation import mjd_utc, ARCSEC_TO_RAD
    from ..frames import rz

    if eop.idealized or not eop.strict:
        raise ValueError("Require explicit EOP coverage")
    mjd = mjd_utc(epoch)
    row = eop.at(mjd)
    angle = erfa.gmst82(2400000.5, mjd + row.dut1_s / 86400)
    polar = erfa.pom00(
        row.xp_arcsec * ARCSEC_TO_RAD, row.yp_arcsec * ARCSEC_TO_RAD, 0.0
    )
    return polar @ rz(-angle)


def teme_gcrs(position, velocity, epoch, eop, *, inverse=False):
    """Geocentric SI state, TEME to GCRS or reverse, with rotation rate.

    Requires EOP coverage ±0.5 s. Split arcs at leap seconds.
    """
    from datetime import timedelta
    import numpy as np
    from ..earth_orientation import icrf_to_itrs_matrix
    from ..frames import utc, LEAPS

    dt = utc(epoch)
    half = timedelta(seconds=0.5)
    if any(dt - half < day <= dt + half for day, _ in LEAPS):
        raise ValueError("Split at leap boundary")

    def rotation(at):
        stamp = at.isoformat().replace("+00:00", "Z")
        m = icrf_to_itrs_matrix(stamp, eop, model="iau2006").T @ teme_to_itrs_matrix(
            stamp, eop
        )
        return m.T if inverse else m

    rv = np.asarray([position, velocity])
    if rv.shape != (2, 3) or rv.dtype.kind not in "fiu" or not np.isfinite(rv).all():
        raise ValueError("Expected finite SI vectors")
    m = rotation(dt)
    rate = rotation(dt + half) - rotation(dt - half)
    return m @ rv[0], m @ rv[1] + rate @ rv[0]
