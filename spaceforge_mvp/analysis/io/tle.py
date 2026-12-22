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
    from sgp4.earth_gravity import wgs72
    from sgp4.io import twoline2rv

    twoline2rv(*rows, wgs72)
    sat = Satrec.twoline2rv(*rows)
    if sat.error:
        raise ValueError("SGP4 initialization failed")
    return sat


def dumps(sat):
    from sgp4.exporter import export_tle

    return "\n".join(export_tle(sat)) + "\n"
