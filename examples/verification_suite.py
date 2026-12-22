"""Offline regression suite with the same runner as the workbench."""

import json, sys
from spaceforge_mvp.enterprise.campaigns import Run, manifest, replay
from spaceforge_mvp.enterprise.traceability import Scenario
from spaceforge_mvp.analysis.identity import digest


def run():
    cases = {}
    for kind, mission, options in [
        ("analysis", "leo", {}),
        ("analysis", "impulse", {}),
        ("analysis", "descent", dict(body="moon", preset="lander", altitude_km=0.1)),
        ("analysis", "dock", {}),
        ("sil", "adcs", {}),
        ("validation", "validation", {}),
    ]:
        cfg = (
            dict(
                mission=mission,
                duration=70 if mission == "dock" else 20,
                seed=17,
                **options,
            )
            if kind == "analysis"
            else {}
        )
        cases[mission] = Scenario(
            key=mission, title=mission, kind=kind, config=cfg
        ).model_dump()
    data = manifest(
        dict(scenarios=cases, requirements={}, hazards={}),
        Run(name="regression", scenarios=list(cases)),
    )
    rows = replay(data)
    return dict(manifest=data, sha256=digest(data), results=rows)


if __name__ == "__main__":
    result = run()
    print(json.dumps(result, sort_keys=True))
    sys.exit(
        int(any(not item["metrics"]["success"] for item in result["results"].values()))
    )
