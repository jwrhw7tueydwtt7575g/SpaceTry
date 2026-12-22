"""Bounded KVN OEM profile. UTC, inertial axes, km and km/s on the wire."""

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np

from ..frames import utc


def lines(text):
    if not isinstance(text, str) or not text.isascii() or len(text) > 1048576:
        raise ValueError("Need ASCII message up to 1 MiB")
    result = []
    for line in text.splitlines():
        if len(line) > 512 or any(ord(c) < 32 and c != "\t" for c in line):
            raise ValueError("Invalid record")
        line = line.strip()
        if line and not line.startswith("COMMENT "):
            result.append(line)
    if not result or len(result) > 10000:
        raise ValueError("Invalid record count")
    return result


def epoch(s, metadata=False):
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z?", s):
        raise ValueError("Expected ISO calendar UTC")
    if metadata:
        return datetime.fromisoformat(s.rstrip("Z") + "Z")
    return utc(s.rstrip("Z") + "Z")


def stamp(dt):
    if dt.tzinfo != timezone.utc:
        raise ValueError("Require UTC")
    return dt.replace(tzinfo=None).isoformat(timespec="microseconds")


def fields(rows, required, optional=()):
    data = {}
    for row in rows:
        k, sep, v = row.partition("=")
        k = k.strip()
        v = v.strip()
        if not sep or not v or k in data or k not in (*required, *optional) or "=" in v:
            raise ValueError("Missing, duplicate or unsupported metadata")
        data[k] = v
    if not set(required) <= data.keys():
        raise ValueError("Incomplete metadata")
    return data


@dataclass
class Segment:
    meta: dict
    samples: list

    def at(self, dt):
        if dt < self.samples[0][0] or dt > self.samples[-1][0]:
            raise ValueError("Extrapolation disabled")
        for (a, x), (b, y) in zip(self.samples, self.samples[1:]):
            if a <= dt <= b:
                u = (dt - a) / (b - a)
                return (1 - u) * np.array(x) + u * np.array(y)
        raise ValueError("No data")


META = "OBJECT_NAME OBJECT_ID CENTER_NAME REF_FRAME TIME_SYSTEM START_TIME STOP_TIME".split()


def parse(text):
    rows = lines(text)
    if "META_START" not in rows:
        raise ValueError("Expected META_START")
    i = rows.index("META_START")
    if rows[0].partition("=")[0].strip() != "CCSDS_OEM_VERS":
        raise ValueError("OEM version must be first")
    head = fields(rows[:i], ["CCSDS_OEM_VERS", "CREATION_DATE", "ORIGINATOR"])
    epoch(head["CREATION_DATE"], metadata=True)
    if head["CCSDS_OEM_VERS"] not in ("2.0", "3.0"):
        raise ValueError("OEM version")
    segments = []
    while i < len(rows):
        if len(segments) >= 64 or rows[i] != "META_START":
            raise ValueError("Unexpected segment")
        j = rows.index("META_STOP", i)
        meta = fields(rows[i + 1 : j], META, ["INTERPOLATION", "INTERPOLATION_DEGREE"])
        if (
            meta["CENTER_NAME"] not in ("EARTH", "MARS", "MOON")
            or meta["REF_FRAME"] not in ("EME2000", "ICRF")
            or meta["TIME_SYSTEM"] != "UTC"
            or meta.get("INTERPOLATION", "LINEAR") != "LINEAR"
            or meta.get("INTERPOLATION_DEGREE", "1") != "1"
        ):
            raise ValueError("Unsupported frame, clock or interpolation")
        samples = []
        i = j + 1
        while i < len(rows) and rows[i] != "META_START":
            parts = rows[i].split()
            i += 1
            if len(parts) != 7:
                raise ValueError("Expected epoch plus six components")
            dt = epoch(parts[0])
            if any(
                not re.fullmatch(
                    r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", x
                )
                for x in parts[1:]
            ):
                raise ValueError("Invalid state component")
            state = tuple(float(x) for x in parts[1:])
            if not all(math.isfinite(x) and abs(x) < 1e12 for x in state) or (
                samples and dt <= samples[-1][0]
            ):
                raise ValueError("Invalid epoch or state")
            samples.append((dt, state))
        if (
            len(samples) < 2
            or epoch(meta["START_TIME"]) != samples[0][0]
            or epoch(meta["STOP_TIME"]) != samples[-1][0]
        ):
            raise ValueError("Segment bounds disagree")
        if segments and (
            samples[0][0] < segments[-1].samples[-1][0]
            or meta["OBJECT_ID"] != segments[0].meta["OBJECT_ID"]
        ):
            raise ValueError("Overlapping or unrelated segments")
        segments.append(Segment(meta, samples))
    return segments


def dumps(segments):
    rows = [
        "CCSDS_OEM_VERS = 3.0",
        "CREATION_DATE = " + stamp(datetime.now(timezone.utc)),
        "ORIGINATOR = SPACEFORGE",
    ]
    for s in segments:
        rows.append("META_START")
        for k in [*META, "INTERPOLATION", "INTERPOLATION_DEGREE"]:
            if k in s.meta:
                rows.append(k + " = " + s.meta[k])
        rows.append("META_STOP")
        for dt, y in s.samples:
            rows.append(stamp(dt) + " " + " ".join(format(float(x), ".17g") for x in y))
    text = "\n".join(rows) + "\n"
    parse(text)
    return text


def trajectory(c, history):
    origin = utc(c.epoch)
    samples = []
    for x in history:
        dt = origin + timedelta(seconds=x["t"])
        if samples and dt == samples[-1][0]:
            samples.pop()
        samples.append((dt, tuple(v / 1000 for v in x["r"] + x["v"])))
    if len(samples) < 2:
        return None
    return dumps(
        [
            Segment(
                dict(
                    OBJECT_NAME="SPACEFORGE SIMULATION",
                    OBJECT_ID="SPACEFORGE-SIM",
                    CENTER_NAME=c.body.upper(),
                    REF_FRAME="EME2000",
                    TIME_SYSTEM="UTC",
                    START_TIME=stamp(samples[0][0]),
                    STOP_TIME=stamp(samples[-1][0]),
                    INTERPOLATION="LINEAR",
                    INTERPOLATION_DEGREE="1",
                ),
                samples,
            )
        ]
    )
