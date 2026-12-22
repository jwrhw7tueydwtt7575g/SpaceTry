# Physics validation

Mission Studio uses SI units internally. A flight is planar even when viewed in 3D. See the [source register](research.md) for constants, tables and reference equations. Record the model version, spec hash and seed from the report with each result. A matching hash identifies the inputs, without certifying real-world performance.

## Reproduce the benchmark

Run these commands from the repository root after [installation](usage.md#install). The running server exposes the same checks at `GET /api/physics`.

```bash
python3 -c 'from spaceforge_mvp.mission.verification import benchmarks; import json; b=benchmarks(); print(json.dumps(b,indent=2)); assert b["passed"]'
python3 -m pytest -q spaceforge_mvp/tests/test_studio_science.py
```

For radius r, mean surface radius R and gravitational parameter μ, acceleration is −μ **r**/r³, surface gravity is μ/R², circular speed is √(μ/r), escape speed is √(2μ/r) and period is 2π√(r³/μ). GEO uses r = 42,164 km. The sphere omits oblateness and rotation of the launch site. Earth density uses log interpolation between geometric heights spaced 5 km apart, with zero drag above 100 km. Drag magnitude is ρ Cd A v²/2 relative to the air.

The coast starts at 400 km in circular orbit, with zero throttle. Over 360 equal RK4 steps compare specific energy v²/2 − μ/r and signed angular momentum x vᵧ − y vₓ to their initial values. The convergence estimate is log₂(error at 90 steps / error at 180 steps). This checks a smooth orbit. It gives no error bound at ignition, ground contact, damage or separation.

## Measured results

All 24 checks passed for `planar-3.0` on Python 3.12. Values below are rounded for display. The test uses absolute tolerances in the units shown.

| Check | Unit | Computed | Reference | Tolerance |
|---|---|---:|---:|---:|
| Earth surface gravity | m/s² | 9.8202244 | 9.82022 | 0.0001 |
| Earth escape | m/s | 11186.128 | 11186.13 | 0.05 |
| Earth at 400 km | m/s | 7672.5938 | 7672.59 | 0.05 |
| Moon surface gravity | m/s² | 1.6242189 | 1.62422 | 0.0001 |
| Moon escape | m/s | 2375.6759 | 2375.68 | 0.05 |
| Moon at 100 km | m/s | 1633.5041 | 1633.5 | 0.05 |
| Mars surface gravity | m/s² | 3.7278661 | 3.72787 | 0.0001 |
| Mars escape | m/s | 5027.0473 | 5027.05 | 0.05 |
| Mars at 250 km | m/s | 3430.4013 | 3430.4 | 0.05 |
| 400 km period | min | 92.414424 | 92.4 | 0.03 |
| GEO period | s | 86163.571 | 86164.1 | 1 |
| USSA at 0 km | kg/m³ | 1.225 | 1.225 | 1.225e-05 |
| USSA at 10 km | kg/m³ | 0.41351 | 0.41351 | 4.1351e-06 |
| USSA at 20 km | kg/m³ | 0.08891 | 0.08891 | 8.891e-07 |
| USSA at 50 km | kg/m³ | 0.0010269 | 0.0010269 | 1.0269e-08 |
| USSA at 80 km | kg/m³ | 1.8458e-05 | 1.8458e-05 | 1.8458e-10 |
| Solar pressure at 1 au | N/m² | 4.5398073e-06 | 4.56e-06 | 3e-08 |
| Moon half ellipse | days | 4.9778188 | 4.98 | 0.02 |
| Mars half ellipse | days | 258.87058 | 258.9 | 0.2 |
| Coast position error | m | 0.099484406 | 0 | 1 |
| Max energy drift | fraction | 2.8267788e-10 | 0 | 1e-08 |
| Max angular momentum drift | fraction | 1.4133927e-10 | 0 | 1e-08 |
| RK4 position convergence | order | 4.2211888 | 4 | 0.3 |
| Stage separation mass | kg | 27000 | 27000 | 1e-06 |

## Interpreting a preview

Each stage contributes vₑ ln(m₀/m₁) before discarding dry mass. Propellant flow is thrust/vₑ. Initial thrust-to-weight is thrust/(m₀g). A positive ideal budget can still fail under drag, steering losses or a time limit. The preview runs one reference policy with the selected hazards. Its outcome is evidence about that policy only.

Earth transfers assume a circular parking orbit at 200 km. The half ellipse takes π√(a³/μ) with a = (r₁+r₂)/2. Lunar transfer uses Earth gravity and Mars transfer uses solar gravity with patched escape and arrival speeds. The trained spacecraft starts at arrival. Departure fuel, launch windows, inclination changes, third-body forces and navigation corrections are outside this budget. Docking uses linear relative motion near the target.

**Assumption (unverified)**. Test launch losses at 1,000–2,200 m/s around the 1,500 m/s default. For local arrivals compare 1.1–1.3 times circular speed around 1.18. For drag and torque sensitivity vary effective area and available torque independently by ±20% with the same seed. Solar pressure assumes continuous absorption at 1,361 W/m² divided by light speed, scaled by inverse squared distance in au. Compare the disabled and enabled settings. Wind, impact, radiation damage and equipment failures are seeded scenario rules. Compare each hazard off and on at the same seed before attributing a failure to it. Exposure scores are unsuitable for predicting accident rates.
