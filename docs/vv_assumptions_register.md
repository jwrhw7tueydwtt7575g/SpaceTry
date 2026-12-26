# Verification, Validation & Assumptions Register

> **Decision support only. Not flight certification.**
> This register records SpaceForge's intended-use boundaries, tolerance rationale, and known model-form omissions using the concepts of NASA-STD-7009B, AIAA G-077-1998(2002), ECSS-E-ST-10-02C Rev.1, and Oberkampf & Roy (2010, [10.1017/CBO9780511760396](https://doi.org/10.1017/CBO9780511760396)). Recording a reference does **not** imply standards conformance or independent accreditation.

**Baseline date:** 2026-12-25 (Phase 1 — numerical & V&V foundation)

## 1. Evidence Taxonomy

Every row in `python3 -m spaceforge_mvp.analysis --validate` (`docs/benchmarks/validation.json`) belongs to one distinct category so numerical checks are never confused with physical validation:

| Category | Meaning | What it cannot prove |
|---|---|---|
| `code_verification` | Compares an implementation against an exact analytic formula, algebraic identity, or published constant (e.g., vis-viva, Kepler, J2 secular rate, rocket equation, FSPL, dense-output order). | Cannot prove the modeled physics matches real flight environments. |
| `solution_verification` | Quantifies numerical discretization/truncation behavior (e.g., RK4 halving order, DOPRI5 quartic dense-output order, adaptive error ratio, energy/momentum drift). | Cannot detect a missing force term or wrong physical constant. |
| `model_form` | Checks simplified environment/system models against tabulated standards or external ephemeris snapshots (e.g., USSA 1976 table, CSPICE PROP2B, DE432s 4-epoch checks). | Sampled checks do not establish global accuracy bounds outside exercised regimes. |
| `external_pending` | Harness and operator workflow exist, but the external reference or its approval is outstanding (`External full-force validation`). | Never counts as a pass while `SKIPPED`. |
| `not_supported` | Requires external flight/lab measurements not bundled in this repository (`Hardware correlation`). | Never counts as a pass while `SKIPPED`. |

## 2. Numerical Tolerance Rationale

Tolerances below are engineering acceptance thresholds, **not** formal error bounds across discontinuities or unmodeled disturbances. Do not relax a tolerance solely to turn a failing row green; record any change with date, rationale, and reviewer sign-off.

| Check family | Threshold | Rationale |
|---|---|---|
| Planetary radii / GM / surface $g$ / speeds | `0.1 m`, `1e-6 km³/s²`, `1e-4 m/s²`, `0.05 m/s` | Matches published JPL rounding digits in `mission/bodies.py` and `constants.py`. |
| RK4 halving order | `4 ± 0.3` | Asymptotic 4th-order convergence over finite orbit step sizes (`period/100` vs `period/200`). |
| DOPRI5 quartic dense-output order | `>= 4.0` (measured ~4.7–4.9 local on `y'=y`) | Verifies sign and order of the Hairer–Nørsett–Wanner (1993) continuous-extension bubble coefficients at `u ∈ {0.25, 0.5, 0.75}`. |
| DOPRI5 endpoint consistency (`C0`) | `<= 1e-12` relative / `1e-12` state scale | Confirms continuous extension preserves `y0` and `y1` at step boundaries. |
| Adaptive error ratio (`1e-10 / 1e-6`) | `<= 0.05` | Verifies tighter `rtol` yields substantial global error reduction on two-body LEO. |
| Energy & angular momentum drift (10 circular orbits) | `<= 2e-8` fractional | Project regression bound for DOPRI5 at `tol=1e-10` with `ORBIT_ATOL` (measured ~`1.1e-9` / `5.6e-10`). |
| Kepler position (`e=0.1` and `e=0.7`) | `<= 0.1 m` (`e=0.1`), `<= 0.5 m` (`e=0.7`) | Checks non-apsidal elliptic propagation with per-state `ORBIT_ATOL = [1e-3 m, 1e-6 m/s]`. |
| Small-state coupled attitude/wheel tracking | `<= 1e-7 rad/s` / `<= 1e-7 N m s` | Catches regressions where the old scalar `1 + |y|` floor masked `omega ≈ 1e-4 rad/s` and `h ≈ 1e-3 N m s`. |
| J2 nodal rate (4 orbits) | `±2.5%` of first-order secular rate | Covers short-period oscillations omitted by the secular analytic approximation. |
| CSPICE PROP2B (7,200 s) | `0.2 m`, `0.0002 m/s` | Checks point-mass coast parity against pinned N0067 fixture (`d3c5e683...`). |
| DE432s 4-epoch Sun/Moon vectors | `1%` (Sun), `3%` (Moon) | Reflects low-order `Analytic` ephemeris precision and J2000-vs-date frame mismatch. |
| External full-force fixture cap (`full_force.py`) | `position_m <= 100 m`, `velocity_mps <= 0.1 m/s` | Upper safety cap on operator-supplied tolerances; tighter per-case tolerances encouraged (default `5 m`, `0.005 m/s`). |

### Per-state `STATE_ATOL` rationale (`analysis/state.py`)

Applied in `missions.py` (`scale_i = atol_i + rtol * max(|y_i|, |y_{n+1,i}|)`, max-norm):

- Position `1e-3 m` (1 mm), velocity `1e-6 m/s` (1 µm/s)
- Quaternion `1e-9`, angular rate `1e-9 rad/s`, wheel angular momentum `1e-9 N·m·s`
- Fuel mass `1e-6 kg` (1 mg), battery energy `1e-6 Wh`, temperature `1e-6 K`

## 3. Known Model-Form Omissions (Phase 2+ Backlog)

| Omission | Impact / regime where it matters | Planned research reference |
|---|---|---|
| GMST-only Earth rotation (no precession/nutation, `dUT1`, polar motion) | Ground-station look angles and future tesserals drift across years | *IERS Conventions (2010)*, TN36 — [iers.org/TN36](https://www.iers.org/TN36/) |
| From 2027 provisional `TAI-UTC = 37 s` | Incorrect if a future leap second is inserted without updating `frames.py` | IERS Bulletin C |
| Static zonal gravity only (`deg 0, 2–6`); no tesserals, tides, or relativity | LEO/GEO longitudinal resonance and long-arc drift | Pines (1973), [10.2514/3.50619](https://doi.org/10.2514/3.50619) |
| Built-in USSA Earth table hits `0` above 100 km; the legacy height-only NRLMSISE-00 path holds inputs fixed. Python dynamic mode accepts weather and updates position and UTC | Orbital decay above 100 km is **not** predicted by default | Picone et al. (2002), [10.1029/2002JA009430](https://doi.org/10.1029/2002JA009430); Emmert et al. (2021), [10.1029/2020EA001321](https://doi.org/10.1029/2020EA001321); Bowman et al. (2008), [10.2514/6.2008-6438](https://doi.org/10.2514/6.2008-6438); Bruinsma & Boniface (2021), [10.1051/swsc/2021032](https://doi.org/10.1051/swsc/2021032) |
| Constant scalar $C_D$ and rigid co-rotating air | VLEO drag/lift and aero torque | Sentman (1961), LMSC-448514 |
| Profile 1 cylindrical umbra, profile 2 uniform-disc overlap. Neither models panel BRDF or albedo/IR pressure | Eclipse transitions, high area-to-mass ratios, GEO/MEO | Full-force comparison (Orekit/Basilisk) |
| Profile 1 legacy dipole polarity, profile 2 IGRF-14 with approximate rotation | Polar/SAA magnetometer and magnetorquer torque | IGRF-14, Beggan et al. (2025), [10.1186/s40623-025-02360-0](https://doi.org/10.1186/s40623-025-02360-0) |
| Low-order `Analytic` ephemerides; circular Mars; Apophis −115.629 m Horizons-vs-CAD offset unresolved | Multi-day/interplanetary targeting | DE440/DE441, Park et al. (2021), [10.3847/1538-3881/abd414](https://doi.org/10.3847/1538-3881/abd414) |
| Independent or stratified MC draws (`n <= 128`). The standalone encounter-plane model requires supplied covariance or a short linearized transport | Rare failures and operational collision risk | Alfano (2005), [10.1007/BF03546397](https://doi.org/10.1007/BF03546397); Saltelli et al. (2010), [10.1016/j.cpc.2009.09.018](https://doi.org/10.1016/j.cpc.2009.09.018); Au & Beck (2001), [10.1016/S0266-8920(01)00019-4](https://doi.org/10.1016/S0266-8920(01)00019-4) |
| No characterized vehicle hardware or reviewed full-force acceptance | Real-world mission/hardware accuracy | `examples/external_vv/README.md` |

## 4. Independent Reviewer Sign-Off

| Scope | Reviewer name / org | Date | Status | Notes |
|---|---|---|---|---|
| Phase 1 integrator `STATE_ATOL` / `ORBIT_ATOL` & dense output | *(unassigned)* | — | Pending — unreviewed | Automated tests passing does not substitute for independent review. |
| Phase 1 validation tolerances (Section 2) | *(unassigned)* | — | Pending — unreviewed | Review before customer study reliance. |
| External full-force fixture (`examples/external_vv/`) | *(unassigned)* | — | Pending independent review of the [Orekit candidate](../examples/external_vv/orekit_candidate.json) | Check force matching, tolerances and SHA-256. |
| Vehicle hardware correlation | *(unassigned)* | — | Pending | The GOES-19 environmental comparison does not establish vehicle or sensor performance. |

The [evidence report](verification_evidence.md) links the underlying measurements, comparison code and residual tables. No tolerance or model limit in this revision has independent sign-off.
