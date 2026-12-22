# Verification evidence and uncertainty

**Not flight certification.** A pass tests a particular property of an implementation. A run can violate a mission constraint with every reference test passing. A physically wrong environment can conserve numerical energy. Read the [model scope](analysis_core.md) before using the results.

## Repeat and inspect

```bash
mkdir -p runs
python3 -m spaceforge_mvp.analysis --validate > runs/checks.json
pytest -q spaceforge_mvp/tests/test_analysis_*.py
python3 -m examples.benchmark_analysis
```

The CLI returns nonzero if a measured check fails. A missing external fixture produces SKIPPED. Its unexpected digest produces FAIL. CI also requires the shipped fixture checks. The public validation endpoint runs the same implementation, cached per version hash in one process. Each row records measured and reference values, absolute delta, unit, tolerance and a source key or an explicit omission. In Studio use **Analysis → Physics verification** and expand the source list.

On Python 3.12.3 with NumPy 1.26.4, the measured suite returned 72 PASS, 0 FAIL and 2 SKIPPED. The two gaps are hardware correlation and independent validation of the combined forces. Neither counts as a success. The same counts were reproduced in a Python process with only NumPy exposed among third-party packages.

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
