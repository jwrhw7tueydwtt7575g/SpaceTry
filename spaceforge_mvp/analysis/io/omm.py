"""KVN Earth TEME SGP4 mean elements only. No osculating-to-mean conversion."""

import math
import re

from .oem import epoch, fields, lines

KEYS = "CCSDS_OMM_VERS CREATION_DATE ORIGINATOR OBJECT_NAME OBJECT_ID CENTER_NAME REF_FRAME TIME_SYSTEM MEAN_ELEMENT_THEORY EPOCH MEAN_MOTION ECCENTRICITY INCLINATION RA_OF_ASC_NODE ARG_OF_PERICENTER MEAN_ANOMALY EPHEMERIS_TYPE CLASSIFICATION_TYPE NORAD_CAT_ID ELEMENT_SET_NO REV_AT_EPOCH BSTAR MEAN_MOTION_DOT MEAN_MOTION_DDOT".split()


def parse(text):
    d = fields(lines(text), KEYS)
    epoch(d["EPOCH"])
    epoch(d["CREATION_DATE"], metadata=True)
    if (
        d["CCSDS_OMM_VERS"] not in ("2.0", "3.0")
        or d["CENTER_NAME"] != "EARTH"
        or d["REF_FRAME"] != "TEME"
        or d["TIME_SYSTEM"] != "UTC"
        or d["MEAN_ELEMENT_THEORY"] not in ("SGP4", "SGP/SGP4")
        or d["CLASSIFICATION_TYPE"] != "U"
    ):
        raise ValueError("Expected Earth TEME SGP4")
    for k in ("EPHEMERIS_TYPE", "NORAD_CAT_ID", "ELEMENT_SET_NO", "REV_AT_EPOCH"):
        if not re.fullmatch("[0-9]{1,9}", d[k]):
            raise ValueError(k)
    for k in KEYS[10:16] + KEYS[-3:]:
        n = float(d[k])
        if not math.isfinite(n) or abs(n) > 1e6:
            raise ValueError(k)
    if (
        not 0 < float(d["MEAN_MOTION"]) < 30
        or not 0 <= float(d["ECCENTRICITY"]) < 1
        or not 0 <= float(d["INCLINATION"]) <= 180
        or any(not 0 <= float(d[k]) < 360 for k in KEYS[13:16])
    ):
        raise ValueError("Invalid orbital elements")
    return d


def dumps(d):
    result = "".join(f"{k} = {d[k]}\n" for k in KEYS)
    parse(result)
    return result


def satellite(text):
    from sgp4 import omm
    from sgp4.api import Satrec

    d = parse(text)
    d["EPOCH"] = epoch(d["EPOCH"]).strftime("%Y-%m-%dT%H:%M:%S.%f")
    sat = Satrec()
    omm.initialize(sat, d)
    return sat
