"""Optional planar track observations. No legacy pilot or reward changes."""

from dataclasses import dataclass
import math

import numpy as np

FIELDS = ("range_m", "bearing_rad", "range_rate_mps", "age_s", "occluded", "valid")
SLOTS = 8


@dataclass(frozen=True)
class Detection:
    """A reported relative state at acquisition, in simulation world axes."""

    key: str
    stamp_s: float
    position_m: tuple[float, float]
    velocity_mps: tuple[float, float]

    def __post_init__(self):
        if not isinstance(self.key, str) or not 1 <= len(self.key) <= 80:
            raise ValueError("Invalid track ID")
        for pair in (self.position_m, self.velocity_mps):
            if type(pair) is not tuple or len(pair) != 2:
                raise ValueError("Expected planar components")
        for x in (self.stamp_s, *self.position_m, *self.velocity_mps):
            if type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 1e10:
                raise ValueError("Expected bounded finite components")
        if self.stamp_s < 0:
            raise ValueError("Negative measurement epoch")


class TrackBank:
    """Fixed matrix, nearest reported range first. Negative rate means closing.

    A missed detection ages the prior report. Occlusion must be declared for a
    previously observed object. Never expose current hidden positions.
    """

    def __init__(self):
        self.time = -1.0
        self.records = {}

    def observe(self, now_s, detections, occluded=frozenset()):
        if (
            type(now_s) not in (int, float)
            or not math.isfinite(now_s)
            or not self.time < now_s <= 1e10
            or now_s < 0
        ):
            raise ValueError("Expected increasing nonnegative clock")
        if (
            not isinstance(detections, (tuple, list))
            or len(detections) > 256
            or not isinstance(occluded, (set, frozenset))
            or len(occluded) > 256
        ):
            raise ValueError("Invalid track batch")
        records = {k: r for k, r in self.records.items() if now_s - r.stamp_s <= 2}
        seen = set()
        for d in detections:
            if (
                not isinstance(d, Detection)
                or d.key in seen
                or d.key in occluded
                or d.stamp_s > now_s
            ):
                raise ValueError("Invalid, conflicting or future detection")
            seen.add(d.key)
            if now_s - d.stamp_s > 2 or (
                d.key in records and d.stamp_s <= records[d.key].stamp_s
            ):
                continue
            records[d.key] = d

        def distance(key):
            return math.hypot(*records[key].position_m)

        keys = sorted(records, key=lambda k: (distance(k), k))[:SLOTS]
        out = np.zeros((SLOTS, len(FIELDS)), dtype=np.float64)
        for i, key in enumerate(keys):
            d = records[key]
            r = distance(key)
            x, y = d.position_m
            vx, vy = d.velocity_mps
            out[i] = (
                r,
                math.atan2(y, x) if r else 0.0,
                (x * vx + y * vy) / r if r else 0.0,
                now_s - d.stamp_s,
                float(key in occluded),
                1.0,
            )
        self.records = {k: records[k] for k in keys}
        self.time = now_s
        return out
