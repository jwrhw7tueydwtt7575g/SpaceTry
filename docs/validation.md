# Verification evidence and uncertainty

**Decision support only. Not flight certification.** A pass tests a particular property of an implementation. A run can violate a mission constraint with every reference test passing. A physically wrong environment can conserve numerical energy. Read the [model scope](analysis_core.md) and the [verification roadmap](aerospace_verification_roadmap.md) before making external claims.

See the [external comparisons and operating limits](verification_evidence.md) for the Orekit candidate, measured GOES-19 residuals, DE440s grid and long-arc study.

## Repeat and inspect

```bash
mkdir -p runs
python3 -m spaceforge_mvp.analysis --validate > runs/checks.json
python3 -m spaceforge_mvp.analysis --evidence-pack runs/verification-evidence.zip
pytest -q spaceforge_mvp/tests/test_analysis_*.py
python3 -m examples.benchmark_analysis
```

The CLI returns nonzero if a measured check fails. A missing external fixture produces SKIPPED. Its unexpected digest produces FAIL. CI also requires the shipped fixture checks. The public validation endpoint runs the same implementation, cached per version/input identity in one process. Each row records measured and reference values, absolute delta, unit, tolerance and a source key or an explicit omission. In Studio use **Analysis → Physics verification** and expand the source list.

On Python 3.12.3 with NumPy 1.26.4, the measured suite returned 95 PASS, 0 FAIL and 2 SKIPPED (`version_hash`: `0593174f6e9d865bb19a04461e96baaec29563a5dd9a79ea32f98d3ca753261f`). The two gaps are hardware correlation (`not_supported`) and independent validation of the combined forces (`external_pending`). Neither counts as a success. Each row carries an explicit `category` (`code_verification`, `solution_verification`, `model_form`, `external_pending`, or `not_supported`) matching the [V&V assumptions and tolerance register](vv_assumptions_register.md). Phase 3 rows added checks for Alfano (2005) isotropic 2D $P_c$ (`6.94e-17` delta), Alfano dilution bound, Saltelli (2010)/Jansen (1999) Sobol indices on Ishigami (`max_err = 0.0353`), chi-square 95% upper quantile (`dof=6`, `1.52e-11` delta), Schmidt geomagnetic SH gradient (`8.87e-10` rel), and multi-seed `OrbitEKF` NIS consistency. Phase 2 rows added checks for IERS 2010 ERA at J2000, IAU 1976 precession orthogonality, WGS-84 geodetic round-trip (`9.31e-10 m`), Pines (1973) zonal degree-6 parity (`3.55e-15 m/s²`), Pines tesseral polar gradient (`3.92e-10` rel), and Sentman (1961) edge-on skin friction; see [Phase 2 research notes](phase2_research_notes.md). Phase 1 rows added checks for DOPRI5 quartic dense-output order (`4.573`), endpoint consistency (`0.0`), eccentric `e=0.7` Kepler propagation (`0.00560 m`), and mixed-unit small-state tracking (`3.48e-11 rad/s`). Previous rows cover Mars third-body composition (Sun + Earth), provisional 2030 TAI−UTC, gravity-gradient torque, Hohmann LEO–GEO delta-v, sun-synchronous inclination, Lambert circular transfer and FSPL. See the [aerospace curriculum review](aerospace_curriculum_review.md) for the theory, university-course mapping, ground-pass planner, atmosphere-provider interface and design-calculator add-ons.

## Capability matrix and verification pack

`GET /api/analysis/capabilities` returns the explicit capability matrix with support status, verification level, scope, limitation and evidence for each item. `GET /api/analysis/evidence` returns a stored-ZIP verification pack containing `README.md`, `validation.json`, `capabilities.json`, `standards.json`, `open_gaps.json`, `sources.json`, `identity.json`, `manifest.json` and `sha256sums.txt`, plus an optional `signature.ed25519` when `ANALYSIS_SIGNING_KEY_FILE` is configured. In Studio the **Analysis → Physics verification** tab offers **Download verification pack**. The pack never turns skipped or external-pending items into passes. It records them in `open_gaps.json` and the README. Hashes bind the archive to its files; signer authentication still needs an independently distributed public key.

## Independent full-force fixture

The combined-force trajectory row remains SKIPPED until an operator supplies a reviewed fixture and digest. The [Orekit candidate and residuals](../examples/external_vv/README.md) are available for independent review.

1. Generate a bounded plan with `python3 -m spaceforge_mvp.analysis --full-force-plan examples/full_force.json > runs/full-force-plan.json`. The plan fixes the initial state, epoch, force configuration, ephemeris knots and output contract. It supports unforced orbital cases (`leo`, `meo`, `geo`, `orbit`) with point-mass/zonal gravity, SRP and third bodies. Drag is excluded because matching the 5 km USSA table requires a separately controlled density implementation.
2. Run an independent tool such as Orekit, GMAT or Basilisk with the same central body, zonals, initial state, solar-pressure area, cylindrical shadow and ephemeris vectors. Use a tight integrator tolerance and record the tool version, command and model settings.
3. Assemble a fixture matching the schema documented in `spaceforge_mvp/analysis/validation/full_force.py`: an `independent` metadata block, `model` declaration, and 1–4 cases with `config`, `initial_state`, `final_state`, optional `sample_states` (up to 256 intermediate `{t_s, state}` entries for epoch-by-epoch residual checks), `ephemeris` knots and bounded tolerances. The helper `examples/assemble_full_force_fixture.py` supports single-case assembly and `--multi manifest.json` (1–4 matched cases). Ready-to-run operator templates live under [examples/external_vv/](../examples/external_vv/README.md) (`full_force_regimes.json`, `run_orekit_plan.py`, `run_basilisk_plan.py`). None of these tools compute or validate the external state. Compute `sha256sum` of the reviewed fixture file.
4. Verify with `python3 -m spaceforge_mvp.analysis --full-force-verify fixture.json --sha256 <digest>`, or set `SPACEFORGE_FULL_FORCE_FIXTURE` and `SPACEFORGE_FULL_FORCE_SHA256` before validation. A matching digest and comparison produce PASS rows; a missing digest or changed fixture produces FAIL. A fixture produced by SpaceForge itself is rejected as non-independent and is only a regression harness test.

Acceptance bounds are intentionally finite (position ≤ 100 m, velocity ≤ 0.1 m/s per case, at most four cases and two days total). Tighten them only with a dated rationale. An external fixture does not validate the other skipped hardware row or remove the model limitations in the capability matrix.

| Reference case | Observed | Acceptance |
|---|---:|---:|
| Maximum fractional energy drift, ten circular orbits | 1.121 × 10⁻⁹ | ≤ 2 × 10⁻⁸ |
| Maximum fractional angular momentum drift | 5.605 × 10⁻¹⁰ | ≤ 2 × 10⁻⁸ |
| RK4 order from step halving | 4.20378 | 4 ± 0.3 |
| Position error ratio at relative tolerances 10⁻¹⁰ and 10⁻⁶ | 0.0005032 | ≤ 0.05 |
| Elliptic Kepler position error | 0.000560 m | ≤ 0.1 m |
| Four-orbit mean ascending node rate with J2 | −6.48314 × 10⁻⁷ rad/s | within 2.5% of first-order rate |
| 60 s coast versus planar Studio | 7.63 × 10⁻⁷ m | ≤ 0.01 m |
| 7,200 s position versus CSPICE PROP2B | 0.003502 m | ≤ 0.2 m |
| 7,200 s velocity versus CSPICE PROP2B | 4.49 × 10⁻⁶ m/s | ≤ 0.0002 m/s |

The long coast uses the 400 km circular initial speed and point gravity. The unperturbed eccentric solution solves E − e sin E = M independently. The secular node estimate is −1.5 n J₂ (R/p)² cos i with p = a(1 − e²). The degree-zero rate must be near zero. Heterogeneous tolerances cover numerical integration, rounded tabular references or short-period terms. They are engineering acceptance thresholds, not uncertainty guarantees. The four DE432s epochs check approximate Sun and Moon vector errors against 1% and 3% thresholds. They provide no assurance at other epochs.

Additional rows exercise mass flow, impulse budgets, finite thrust, separation, vacuum descent, rigid-body invariants, actuator response, atmosphere, pressure, shadow and battery discharge. The [checked-in samples](../spaceforge_mvp/analysis/validation/README.md) identify the independent tool, kernel and regeneration command. Inspect raw data and the reason for each change before refreshing a golden file. Do not tune a tolerance solely to turn a failure green.

## Uncertainty campaign

Each run propagates a nominal flight, then a pair at ±one configured spread per variable, then up to 128 trials from NumPy's seeded generator. The queue serializes the trajectories. Normal draws are clipped at ±3 standard deviations. Uniform draws use the configured half-width. Position changes along the initial radial vector in m, speed along velocity in m/s and gyro bias in rad/s. Dry mass, propellant, thrust, Isp, Cd, Cr and atmospheric density use fractional multipliers. For example, 0.05 means a 5% spread. The UI converts percentages to fractions. Sorted variable names stabilize sampling. Sensor noise uses the same controller seed for paired comparisons.

Sensor and actuator dropout and hazard loss are independent Bernoulli inputs. Sensor loss disables gyro feedback. Actuator loss disables thrust and control. Hazard loss marks a failed trial without predicting an impact. A forecast requires justified distributions and correlations, which these inputs do not supply. The reported proportion counts trials with no violations. The [Wilson interval](https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm) uses z = 1.959964 for 95% nominal coverage. Counts by failure can overlap. No Sobol indices are computed.

Normalized sensitivity is (high altitude − low altitude) / (2 × max(1 m, absolute nominal final altitude)). End times may differ after a terminal event. The P05/P50/P95 altitude envelopes use 51 times over the common completed interval with linear resampling. Best and worst rank success, fewer violations and then smaller absolute deviation from the nominal altitude. Full histories are retained only for nominal, best and worst.

## Reproduction and integrity

Save the Configuration download as config.json and run the command printed in the report with a fresh output path. The certificate contains SHA-256 hashes for exact output bytes. Downloaded names have a run-ID prefix. Strip that prefix when matching manifest keys. The result hash covers canonical sorted JSON for simulated history, events, statistics, summary and uncertainty outputs. It excludes report creation time. The spec hash covers the fully resolved request. The code hash covers the analysis Python sources and shared physics-related modules. Dependency identity records Python and the listed package versions, without claiming a full OS or compiler inventory.

The packaged wheel reproduced the result hash of examples/analysis.json on the test host. Arithmetic and random streams can change across libraries or platforms. Whole report files can differ because of timestamps. Keep the original manifest independently. Hashes alone cannot authenticate an issuer or protect against replacing both a file and its manifest.

## Performance

On an Intel Core i5-12450H, a 5,400 s Earth orbit with J2, 30 s maximum step and 10⁻⁸ relative tolerance took a median 0.2302 s over five timed runs after one warm-up. The run used 206 accepted and 55 rejected steps, about 895 accepted steps/s. This local measurement includes telemetry and excludes reports and validation. It is sensitive to host contention, controller cadence, force selection and tolerances. See [deployment limits](deployment.md#analysis-worker).
