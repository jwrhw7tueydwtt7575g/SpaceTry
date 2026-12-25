"""Offline review of an operator-downloaded IERS Bulletin C and finals2000A file."""

import argparse
import hashlib
import re
from pathlib import Path

from spaceforge_mvp.analysis.earth_orientation import EopTable
from spaceforge_mvp.analysis.frames import LEAPS, UTC_PROVISIONAL_FROM


def check_bulletin(text):
    if len(text) > 65536:
        raise ValueError("Bulletin too large")
    notice = re.findall(
        r"NO leap second will be introduced at the end of (June|December) (\d{4})", text
    )
    offset = re.findall(r"UTC-TAI\s*=\s*(-?\d+)\s*s", text)
    if len(notice) != 1 or offset != [str(-LEAPS[-1][1])]:
        raise ValueError("Review leap announcement and update frames.LEAPS before use")
    month, year = notice[0]
    boundary = (int(year) + (month == "December"), 1 if month == "December" else 7)
    if boundary != (UTC_PROVISIONAL_FROM.year, UTC_PROVISIONAL_FROM.month):
        raise ValueError("Check bulletin date and review UTC_PROVISIONAL_FROM")
    return boundary


def read(path, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Invalid input file")
    data = path.read_bytes()
    print(path.name, hashlib.sha256(data).hexdigest())
    return data.decode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bulletin", type=Path)
    parser.add_argument("finals", type=Path)
    parser.add_argument("start_mjd", type=int)
    parser.add_argument("days", type=int)
    args = parser.parse_args()
    if not 2 <= args.days <= 10000:
        parser.error("Select 2 to 10000 consecutive observed days")
    print("Provisional from", check_bulletin(read(args.bulletin, 65536)))
    rows = [
        line
        for line in read(args.finals, 8000000).splitlines()
        if args.start_mjd <= float(line[7:15]) < args.start_mjd + args.days
    ]
    table = EopTable.from_finals("\n".join(rows))
    if len(table.records) != args.days:
        parser.error("Missing EOP coverage")
    print("Observed EOP days", len(rows))
    print("Decision support only. Not flight certification.")


if __name__ == "__main__":
    main()
