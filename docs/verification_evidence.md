# Verification evidence and operating limits

**Decision support only. Not flight certification.**

This record distinguishes numerical agreement, measurements and open acceptance decisions. The [assumptions register](vv_assumptions_register.md) has no independent sign-off. All comparisons below use SI units unless otherwise indicated. Run the examples from the repository root.

## Choosing a model in Studio

Open **Analysis → Setup**. Profile 1 preserves the legacy cylindrical shadow and axial field. Profile 2 is an Earth-only option before 2030. It uses overlapping apparent solar and Earth discs to scale radiation pressure, solar generation and absorbed solar heat. Eclipse entry means first obscuration. Magnetic torque and magnetic sensor readings use IGRF-14 rotated with approximate GMST. Profile 2 rejects custom dipole-strength overrides. These changes can alter attitude, resource margins and trajectory. Record the selected profile in each baseline.

**Engineering tools** supplies example inputs and limits for seven calculators. The catalog is available at `GET /api/analysis/research`. Submit the exact example fields to `POST /api/analysis/research/{tool}`. The server checks field names, dimensions, numeric bounds and cloud authentication. Results carry a model boundary. The calculation does not modify a training session. Arrays use JSON syntax. The gravity tool uses Earth zonals, with the separate Pines library accepting restricted local ICGEM input.

Use **Monte Carlo and faults** to choose clipped normal, uniform or stratified Latin hypercube draws. The latter samples one point per marginal stratum. Its success fraction has no independent-binomial Wilson interval. The reported percentile envelopes describe sampled inputs. Numerical error and model-form uncertainty still require separate studies. The Sobol and subset simulation routines remain standalone. See [Saltelli et al.](https://doi.org/10.1016/j.cpc.2009.09.018) and [Au and Beck](https://doi.org/10.1016/S0266-8920(01)00019-4).

## Orbit propagation

| Evidence | Result | Decision limit |
|---|---|---|
| [Orekit candidate and instructions](../examples/external_vv/README.md) | 3 independent JVM propagations, 12 comparisons per arc. Maximum sampled position difference 0.030375 m in LEO, 5.49×10⁻⁷ m in MEO and 2.00×10⁻⁷ m in GEO. Maximum speed-vector difference 3.411×10⁻⁵ m/s. | Shared initial states, zonals, force constants and ephemeris samples. No drag. Review pending. |
| [DE440s monthly grid](benchmarks/de440s.json) | 132 dates each for Sun and Moon, January 2020 through December 2030. CSPICE and jplephem differed by at most 3.69×10⁻¹¹ arcsec. | Same kernel and times. This tests independent reading and coordinate arithmetic. Analytic peak differences of 1531 and 9222 arcsec respectively **miss the sub-arcsecond objective**. |
| [Station grid](benchmarks/stations.json) | Eight dates from 1990 through 2025. Maximum ITRS station position difference against Astropy 1.36×10⁻⁷ m. TEME to GCRS position difference below 0.000127 m. | Both implementations use ERFA and the same Earth orientation inputs. No validation of antenna location, measured pointing or TEME velocity accuracy. |
| [Apophis diagnostic](phase2_research_notes.md) | Solution 220 geometric range differs from CAD by −115.629 m. Both light-time options differ by over 3.56 km. | Cause unresolved. Do not adjust the trajectory to force agreement. |

The Orekit result uses [Orekit](https://www.orekit.org/) central and J2 forces and custom third-body and pressure terms. Compare [epoch residuals](../examples/external_vv/orekit_residuals.json) before reviewing the provisional 5 m and 0.005 m/s tolerances. The candidate is outside the default validation path.

### Circular coast benchmark

[Raw solver output](benchmarks/long_arc.json) was produced by `python3 -m examples.benchmark_integrator`. The initial altitude is 400 km, the force is central gravity alone, the step ceiling is 30 s and adaptive relative tolerance is 10⁻¹⁰. Phase is the signed endpoint angle modulo one revolution. Wall times are single local observations. [Hairer, Nørsett and Wanner](https://doi.org/10.1007/978-3-540-78862-1) cover the numerical methods.

| Solver | Orbits | Phase error (rad) | Relative energy drift | Wall time (s) |
|---|---:|---:|---:|---:|
| RK4 | 30 | 3.94e-5 | 2.38e-7 | 0.202 |
| DP5(4) | 30 | −6.39e-7 | 4.57e-9 | 0.465 |
| DOP853 | 30 | 2.08e-12 | 1.15e-14 | 0.833 |
| RK4 | 100 | 3.93e-4 | 7.93e-7 | 0.681 |
| DP5(4) | 100 | −7.16e-6 | 1.52e-8 | 1.507 |
| DOP853 | 100 | 1.80e-11 | 3.72e-14 | 2.927 |

![Phase and energy drift versus wall time](benchmarks/drift.svg)

Regenerate the chart from the committed JSON with `python3 -m examples.plot_drift`.

DOP853 reduced drift most in this smooth coast at higher cost. The default DP5(4) remains appropriate for quick screening. Repeat step refinement around thrust switches, eclipses and controller updates. The benchmark uses the integrator directly and does not raise the two-day simulation limit.

## Measured environmental comparison

The [NOAA GOES magnetometer](https://www.spaceweather.gov/products/goes-magnetometer) sample contains 1,439 consecutive minute values from GOES-19 between 2026-12-24 17:41 and 2026-12-25 17:39 UTC. The [pinned public extract](../examples/telemetry/goes19.json) records the evolving feed URL and original response hash. The [TLE](../examples/telemetry/goes19.tle) came from [CelesTrak catalog 60133](https://celestrak.org/NORAD/elements/gp.php?CATNR=60133&FORMAT=TLE). The code propagates SGP4, rotates TEME to ITRS with predicted EOP and evaluates the IGRF-14 field norm. It excludes all 74 arcjet-flagged minutes. No offset was fitted.

| Retained | Mean model minus observed | RMS residual | Largest absolute residual |
|---:|---:|---:|---:|
| 1,365 | +12.59 nT | 19.79 nT | 47.05 nT |

[Minute residuals](benchmarks/goes19_residuals.csv) expose the disagreement. This is a single public operational telemetry series at geosynchronous altitude. External magnetospheric currents, spacecraft fields, orbit error, forecast EOP and instrument uncertainty are unseparated. IGRF describes Earth's internal main field. Use this comparison to show model limitations. It does not verify a spacecraft magnetometer, dynamics, HIL timing or vehicle hardware.

The bundled [IGRF-14 SHC](../spaceforge_mvp/analysis/IGRF14.shc) is the ppigrf 2.2.0 distribution of [IAGA V-MOD coefficients](https://doi.org/10.5281/zenodo.14012302). All 5,265 epoch coefficients matched the [NOAA table](https://www.ngdc.noaa.gov/IAGA/vmod/coeffs/igrf14coeffs.txt) within 3×10⁻¹⁴ nT after deriving 2030 from secular variation. The [tests](../spaceforge_mvp/tests/test_analysis_research.py) compare Cartesian vectors at the equator, near each pole and over the South Atlantic at radius 6,771.2 km in 2025. These checks use common coefficients. See [IGRF-14](https://doi.org/10.1186/s40623-025-02360-0).

## Reproduction and updates

Install optional packages in an isolated Python 3.12 environment with the project dependencies. The suite works offline after installation. Use operator-selected local kernels only. The batch reader spawns a new process with a private kernel pool. Direct Spice contexts still require the process lock.

```bash
python3 -m pip install -e '.[analysis,enterprise]' astropy==7.2.4 astropy-iers-data==0.2026.12.21.0.35.56 jplephem==2.24 nrlmsise00==0.1.2
mkdir -p runs
python3 -m examples.goes_correlation
python3 -m examples.station_grid
python3 -m examples.ephemeris_grid runs/naif/de440s.bsp runs/analysis-tools/naif0012.tls
python3 -m examples.iers.check examples/iers/bulletin_c72.txt examples/iers/finals_excerpt.txt 60676 2
python3 -m examples.check_mutations
```

Obtain [DE440s](https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/de440s.bsp) and [NAIF leap seconds](https://naif.jpl.nasa.gov/pub/naif/generic_kernels/lsk/naif0012.tls) separately. Check both SHA-256 values against the grid before comparing. The DE440s download also matched the [NAIF published checksum](https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/aa_checksums.txt). See [Park et al.](https://doi.org/10.3847/1538-3881/abd414).

For each [IERS Bulletin C](https://hpiers.obspm.fr/iers/bul/bulc/bulletinc.dat) update, archive the bulletin and [finals2000A data](https://maia.usno.navy.mil/ser7/finals2000A.all) locally. Run the checker above with those two paths, a starting integer MJD and the number of observed days. It prints hashes and rejects missing, predicted or discontinuous coverage. The historical [Bulletin C 72](https://datacenter.iers.org/data/html/bulletinc-072.html) confirms no insertion in December 2026. Dates from January 2027 use 37 s provisionally. Review any announcement before updating DATES and UTC_PROVISIONAL_FROM and rerunning the time and frame tests. The checker never changes offsets silently. The GOES replay separately records predicted polar coordinates and DUT1, with no measured LOD claim. See the [IERS conventions](https://iers-conventions.obspm.fr/conventions_versions.php), [ERFA celestial rotation](https://github.com/liberfa/erfa/blob/master/src/c2t06a.c) and [Vallado SGP4 reference](https://celestrak.org/publications/AIAA/2006-6753/).

## Remaining limits

- The dynamic NRLMSISE-00 adapter accepts changing WGS-84 position, UTC and a weather callback through Python simulate(). The built-in atmosphere still returns zero above 100 km. A 600 s default LEO run with nrlmsise00 0.1.2, F10.7 and F10.7A both 150 and Ap 15 ended at 399,999.774 m versus 400,000.000 m for the built-in model. This checks integration only. Historical orbital decay comparison and force-matched drag remain open. See [Picone et al.](https://doi.org/10.1029/2002JA009430).
- The two-body STM accepts positive-definite 6D covariances and independent coasts up to one hour. The encounter function uses a supplied epoch and a linear Gaussian encounter plane. It does not search for closest approach or validate covariance realism, nonlinear or repeated encounters. See [NASA CARA](https://www.nasa.gov/cara/step-2-close-approach-risk-assessment/) and [Alfano](https://doi.org/10.1007/BF03546397).
- Pending work includes high-degree real gravity, tides, relativity, panel forces, higher-fidelity structures and TVAC, UKF and batch estimation, correlated campaign uncertainty budgets, trained track-aware policies (the [observation contract and baseline study](spacetry_review.md#frozen-track-experiment) are available), target-processor HIL and cross-tool CCSDS covariance/XML. The [capability matrix](validation.md), [autonomy review](spacetry_review.md) and [standards mapping](standards_mapping.md) describe the current boundaries.

## Local verification record

The baseline Python suite reported 235 passed and 7 skipped before the new work. The following commands ran with Python 3.12.3. These are local observations. No hosted CI result or independent approval is inferred.

| Check | Result |
|---|---|
| `python3 -m pytest -q` | 260 passed, 12 skipped in the base environment |
| `PYTHONPATH=runs/analysis-tools:runs/enterprise-tools runs/frames-env/bin/python -m pytest -q -rs` | 272 passed with the optional packages |
| `python3 -m pytest -q spaceforge_mvp/tests/test_enterprise.py` | 22 passed, 3 skipped. With `PYTHONPATH=runs/enterprise-tools` all 25 passed |
| `python3 -m spaceforge_mvp.analysis --validate` | [95 PASS, 0 FAIL, 2 SKIPPED](benchmarks/validation.json) |
| `python3 -m examples.verification_suite` | Six successful cases. The manifest digest was `cbbd0fbd97ac4f824d597d8c9402ddb8f93dec8919fdf649857ee18400eeb7b3` |
| `python3 -m examples.check_mutations` | Detected all four selected mutations in forces, frames, OEM input and digest verification. This small set is not a general mutation score. |
| `python3 -m pytest -q ros2_ws/src/{spaceforge_rl_env,spaceforge_observability,spaceforge_mission_ctrl}/test` | 101 passed with package roots on PYTHONPATH and the dashboard smoke dependencies installed |
| `python3 -m pytest -q ros2_ws/src/spaceforge_gazebo/test/test_{package_layout,sim_bridge_contract}.py` | Three offline checks passed |
| Focused Docker build using ROS 2 Humble and Gazebo Harmonic development libraries | Both spaceforge_cw_system and spaceforge_sim_bridge compiled. No live Gazebo simulation, callback race test or hardware timing measurement was performed. |
| `node spaceforge_mvp/tests/enterprise_smoke.cjs` | Passed both unsigned and SMOKE_SIGNED=1 runs with isolated local data and ephemeral test keys. A test signature is not issuer trust. |
| `node spaceforge_mvp/tests/encounter_smoke.cjs` | Passed on a fresh offline Studio server on port 18184. Exercised seven calculators, Apophis, prompt parsing, training and results at desktop and mobile sizes. |

The base skips include one atmosphere adapter, two SGP4 checks, CSPICE, five ERFA-dependent checks, MFA and two federation checks. The two model-validation skips remain open even with the optional software installed. See [setup and browser test commands](usage.md) for the local Playwright installation.

Use the IERS, NOAA and kernel fixtures only within the documented time and model coverage. The separate Python environment used local package directories for optional dependencies. Those directories, downloaded kernels, temporary signers, sessions and browser credentials are excluded from the repository.
