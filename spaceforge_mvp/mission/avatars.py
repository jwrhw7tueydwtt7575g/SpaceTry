"""Visual design catalogue. A livery never selects or modifies a physical vehicle."""
from __future__ import annotations

import re

DEFAULTS = {"light": "pipit", "medium": "alba", "heavy": "kiln"}


def _design(key, name, tagline, colors, stripe, nose, fins, nozzle, widths, plume,
            tanks, cockpit, keywords):
    return {
        "id": key, "name": name, "tagline": tagline,
        "rocket_types": list(DEFAULTS), "stage_counts": [1, 2, 3],
        "primary": colors[0], "secondary": colors[1], "accent": colors[2],
        "stripe": stripe, "nose": nose, "fins": fins, "nozzle": nozzle,
        "stage_proportions": widths, "plume": plume,
        "internals": {"tanks": tanks, "engine": "base", "sensor": "shoulder",
                      "crew": "nose", "battery": "spine"},
        "cockpit": cockpit, "keywords": keywords,
    }


# Every skin has variants for one, two and three stages, including the side
# boosters on heavy vehicles. Proportions are normalized over the active stages.
DESIGNS = [
    _design("alba", "Alba", "White interceptor", ("#f4f7fc", "#223350", "#ff782b"),
            "chevron", "ogive", "delta", "twin", [1.22, 1, .72], "#ff9247",
            "tandem", "panorama", ["white", "sleek", "interceptor"]),
    _design("kiln", "Kiln", "Industrial lifter", ("#ee7734", "#34373b", "#ffc750"),
            "bands", "blunt", "canard", "cluster", [1.4, .82, .7], "#ff7743",
            "paired", "armored", ["industrial", "lifter"]),
    _design("pipit", "Pipit", "Retro capsule", ("#f3e6c9", "#b1312d", "#ff643c"),
            "checks", "capsule", "swept", "bell", [1, .94, .76], "#ffe89f",
            "tandem", "porthole", ["retro", "capsule", "vintage"]),
    _design("cairn", "Cairn", "Lunar lander", ("#d6dce8", "#3d4552", "#fbb638"),
            "foil", "module", "legs", "quad", [.88, 1, .86], "#89dfff",
            "paired", "porthole", ["lander", "lunar landing"]),
    _design("farwake", "Farwake", "Deep space explorer", ("#b6e5eb", "#145d72", "#58ffee"),
            "spine", "dome", "array", "twin", [1.18, .96, .64], "#53edff",
            "tandem", "panorama", ["explorer", "science", "sci-fi"]),
    _design("rush", "Rush", "Racing rocket", ("#f63744", "#302638", "#fff0cf"),
            "race", "needle", "swept", "bell", [1.25, 1.14, .84], "#f6c2ff",
            "single", "visor", ["racing", "racer", "red rocket"]),
    _design("tundra", "Tundra", "Armored hauler", ("#a79a79", "#444837", "#d3fc71"),
            "bands", "freight", "pods", "quad", [1.32, .7, .8], "#ffbf57",
            "paired", "armored", ["hauler", "rugged", "cargo"]),
    _design("vesper", "Vesper", "Stealth cruiser", ("#282f43", "#10172b", "#b797ff"),
            "chevron", "facet", "cranked", "twin", [1.08, .92, .64], "#ab85ff",
            "single", "visor", ["stealth", "black", "dark ops"]),
]
AVATARS = {item["id"]: item for item in DESIGNS}


def infer_avatar(prompt: str, rocket: str, supplied: str = "") -> str:
    text = prompt.lower()
    for design in DESIGNS:
        if re.search(r"\b" + design["id"] + r"\b", text):
            return design["id"]
    for design in DESIGNS:
        if any(re.search(r"\b" + word + r"\b", text) for word in design["keywords"]):
            return design["id"]
    return supplied if supplied in AVATARS else DEFAULTS[rocket]


def livery(colors):
    if not isinstance(colors, dict):
        raise ValueError("Livery must be an object")
    return {k: v for k, v in colors.items() if k in ("primary", "secondary", "accent")
            and isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)}
