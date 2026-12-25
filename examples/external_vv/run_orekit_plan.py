"""Run the three fixed Earth plans in a separate JVM. No SpaceForge imports.
Decision support only. Not flight certification.
"""

import json
import subprocess
import tempfile
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path("runs/external_vv")


def inputs(plan):
    b, f, c = plan["central_body"], plan["forces"], plan["constants"]
    knots = plan["ephemeris_knots"]
    if (
        plan["center"] != "earth"
        or f["gravity_degree"] != 2
        or f["drag"]
        or not f["srp"]
        or f["third_bodies"] != ["sun", "moon"]
        or not 2 <= len(knots) <= 4096
    ):
        raise ValueError("Expected matched Earth J2, Sun, Moon and cylindrical SRP")
    pressure = c["flux_w_m2"] * c["au_m"] ** 2 * f["srp_area_m2"] / c["c_mps"]
    values = [
        b["mu_m3_s2"],
        b["reference_radius_m"],
        f["gravity_zonals"][0],
        plan["output_contract"]["time_s"],
        f["mass_kg"],
        *plan["initial_state"],
        b["radius_m"],
        pressure,
        f["third_mu"]["sun"],
        f["third_mu"]["moon"],
        len(knots),
    ]
    for row in knots:
        values.extend([row["t_s"], *row["vectors_m"]["sun"], *row["vectors_m"]["moon"]])
    return " ".join(map(str, values))


def main():
    spec = find_spec("orekit_jpype")
    if not spec:
        raise SystemExit("Install orekit-jpype==13.1.9.1 in an isolated environment")
    jars = Path(spec.origin).parent / "jars"
    if list(jars.glob("orekit-*.jar")) != [jars / "orekit-13.1.9.jar"]:
        raise SystemExit("Expected Orekit 13.1.9")
    manifest = []
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            [
                "javac",
                "-cp",
                str(jars / "*"),
                "-d",
                tmp,
                str(HERE / "MatchedOrbit.java"),
            ],
            check=True,
            timeout=60,
        )
        for case in json.loads((HERE / "full_force_regimes.json").read_text())["cases"]:
            name = case["name"]
            path = ROOT / (name + ".plan.json")
            if path.is_symlink() or path.stat().st_size > 2097152:
                raise ValueError("Invalid plan path or size")
            plan = json.loads(path.read_text())
            if any(plan["config"][k] != v for k, v in case["config"].items()):
                raise ValueError("Wrong regime")
            run = subprocess.run(
                ["java", "-cp", f"{tmp}:{jars}/*", "MatchedOrbit"],
                text=True,
                input=inputs(plan),
                stdout=subprocess.PIPE,
                check=True,
                timeout=90,
            )
            samples = []
            for line in run.stdout.splitlines():
                t, *state = map(float, line.split())
                samples.append(dict(t_s=t, state=state))
            if len(samples) != 12 or samples[-1]["t_s"] != case["config"]["duration"]:
                raise ValueError("Incomplete propagation")
            result = dict(
                name=name,
                tool="Orekit",
                tool_version="13.1.9",
                source="MatchedOrbit.java, independent JVM propagation, shared input knots, pending review",
                command="python examples/external_vv/run_orekit_plan.py",
                generated_at=datetime.now(timezone.utc).isoformat(),
                gravity="Orekit Newtonian + J2OnlyPerturbation with plan constants",
                ephemeris="Linear plan knots, custom differential gravity and cylindrical SRP",
                integrator="Hipparchus DP853 Cartesian (1e-6, 30, 1e-9, 1e-13)",
                final_state=samples[-1]["state"],
                sample_states=samples,
                tolerance=dict(position_m=5.0, velocity_mps=0.005),
            )
            output = ROOT / (name + ".result.json")
            with output.open("x") as stream:
                json.dump(result, stream, allow_nan=False, indent=2)
            manifest.append(dict(plan=path.name, result=output.name))
    with (ROOT / "manifest.json").open("x") as stream:
        json.dump(manifest, stream)


if __name__ == "__main__":
    main()
