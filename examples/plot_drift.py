"""Generate a self-contained phase/drift versus cost chart from recorded timings."""

import json
import math
from pathlib import Path

COLORS = {"RK4": "#b34317", "DP54": "#1f66ac", "DOP853": "#006852"}


def main():
    directory = Path("docs/benchmarks")
    rows = json.loads((directory / "long_arc.json").read_text())[
        "long_arc_circular_400km"
    ]
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="520" viewBox="0 0 960 520" role="img" aria-labelledby="title desc">',
        '<title id="title">Circular 400 km orbit · error versus compute time</title>',
        '<desc id="desc">DOP853 had lowest phase and energy errors and longest run times. Circle markers indicate 30 orbits. Squares indicate 100 orbits.</desc>',
        '<rect width="960" height="520" fill="#f7fafc"/>',
        '<g font-family="sans-serif" fill="#182e45" font-size="14">',
        '<text x="30" y="38" font-size="23" font-weight="bold">Circular 400 km orbit · Error versus compute time</text>',
        '<text x="30" y="70">Two-body coast, 30 s step ceiling. Circles show 30 orbits and squares show 100 orbits.</text>',
    ]
    for left, metric, title in [
        (88, "phase_rad", "Absolute phase error (rad)"),
        (556, "energy_rel_drift", "Relative energy drift"),
    ]:
        out.append(f'<text x="{left}" y="111" font-weight="bold">{title}</text>')
        for exp in range(-14, -1, 2):
            y = 135 + (-2 - exp) * 21
            out.append(
                f'<path stroke="#cad7e3" d="M{left} {y}h360"/><text x="{left - 12}" y="{y + 5}" text-anchor="end">1e{exp}</text>'
            )
        for tick in range(4):
            x = left + tick * 120
            out.append(f'<text x="{x}" y="413" text-anchor="middle">{tick}</text>')
        out.append(
            f'<text x="{left + 180}" y="443" text-anchor="middle">Wall time (s)</text>'
        )
        for row in rows:
            color = COLORS[row["method"]]
            x = left + row["wall_s"] * 120
            y = 135 + (-2 - math.log10(abs(row[metric]))) * 21
            marker = (
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6"'
                if row["orbits"] == 30
                else f'<rect x="{x - 6:.1f}" y="{y - 6:.1f}" width="12" height="12"'
            )
            out.append(marker + f' fill="{color}"/>')
            shift = 10 if row["wall_s"] < 2.5 else -72
            out.append(
                f'<text x="{x + shift:.1f}" y="{y + 4:.1f}" fill="{color}" font-weight="bold">{row["method"]}</text>'
            )
    out.append(
        '<text x="30" y="491">Decision support only. Not flight certification.</text></g></svg>'
    )
    (directory / "drift.svg").write_text("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
