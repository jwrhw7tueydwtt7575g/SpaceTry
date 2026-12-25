# External Full-Force V&V Runbook

> *Decision support only. Not flight certification.*

The [candidate](orekit_candidate.json) and [epoch residuals](orekit_residuals.json) come from a separate Orekit 13.1.9 JVM. The default validation suite keeps this comparison SKIPPED pending independent review of the assumptions, tolerances and digest. The supplied SHA-256 records file identity only.

```text
a1d9f1bc4b1ef96732546efcd8577b75585c1cd39d05b76ead9875cf90e51ec1
```

Run from the repository root with an empty `runs/external_vv` directory. Keep previous outputs in a separate directory for comparison. The Java runner requires JDK 17 and the exact Orekit JAR packaged with orekit-jpype. The Basilisk script remains an operator template.

## Step-by-step operator workflow

1. **Generate immutable plans from SpaceForge** (one per case in `full_force_regimes.json`):
   ```bash
   mkdir -p runs/external_vv
   python3 - <<'PY'
   import json, subprocess, sys
   from pathlib import Path
   data = json.loads(Path("examples/external_vv/full_force_regimes.json").read_text())
   out = Path("runs/external_vv")
   for case in data["cases"]:
       cfg = out / f"{case['name']}.config.json"
       plan = out / f"{case['name']}.plan.json"
       cfg.write_text(json.dumps(case["config"], indent=2))
       with plan.open("w") as f:
           subprocess.run([sys.executable, "-m", "spaceforge_mvp.analysis", "--full-force-plan", str(cfg)], check=True, stdout=f)
   PY
   ```

2. **Run the isolated comparison** with these commands.

   ```bash
   python3 -m venv runs/orekit
   runs/orekit/bin/python -m pip install orekit-jpype==13.1.9.1
   runs/orekit/bin/python examples/external_vv/run_orekit_plan.py
   ```

   The runner invokes `MatchedOrbit.java` and creates the three result files and manifest. It uses the plan’s fixed inertial axes and elapsed SI seconds relative to a dummy J2000 origin. No time-dependent Orekit tables are used. Orekit supplies central gravity, J2 and numerical propagation. A custom scalar force model interpolates the same geocentric Sun and Moon inputs linearly and applies differential gravity and cylindrical-shadow radiation pressure. The initial mass is 125 kg. Only the three listed non-drag Earth cases are supported. The 5 m and 0.005 m/s limits are provisional harness defaults. Rebuilding changes generation timestamps and therefore the digest.

3. **Assemble a multi-case fixture and compute its SHA-256**:
   ```bash
   # runs/external_vv/manifest.json contains:
   # [{"plan": "leo_j2_srp_3b.plan.json", "result": "leo_j2_srp_3b.result.json"}, ...]
   python3 examples/assemble_full_force_fixture.py \
     --multi runs/external_vv/manifest.json \
     --out runs/external_vv/full_force_fixture.json
   sha256sum runs/external_vv/full_force_fixture.json
   ```

4. **After independent review**, verify inside SpaceForge:
   ```bash
   SPACEFORGE_FULL_FORCE_FIXTURE=runs/external_vv/full_force_fixture.json \
   SPACEFORGE_FULL_FORCE_SHA256=<reviewed-64-char-hex-digest> \
   python3 -m spaceforge_mvp.analysis --validate
   ```
   - Matching digest + residuals inside tolerances → `PASS` rows.
   - Missing/changed digest or mismatched model → `FAIL` rows.
   - Unset → `SKIPPED`.

## Known boundary

Drag is intentionally excluded (`drag: false`) from this fixture schema until a shared, epoch- and space-weather-driven thermosphere model (e.g., NRLMSIS 2.0 or DTM-2020) is wired and reviewed. Do not tune tolerances solely to turn a failing residual green; record any rationale in `docs/vv_assumptions_register.md`.
