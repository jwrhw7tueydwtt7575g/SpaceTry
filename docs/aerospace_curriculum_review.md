# Aerospace research and university-curriculum review

**Purpose.** Evaluate SpaceForge against aerospace engineering fundamentals, university teaching expectations, research practice and flight-project constraints, then identify what the platform already serves well and which add-ons or model improvements matter most.

**Scope and honesty.** This is an engineering review and teaching map, not a certification or a claim of standards conformance. SpaceForge remains **decision support only, not flight certification**. The references below are primary or standard sources for the equations and practices discussed; they do not validate SpaceForge's assumptions unless an explicit test says so.

## 1. Reference hierarchy used in this review

1. **Primary standards and agency handbooks** — NASA-STD-7009B for models and simulations credibility, NASA systems engineering practice, ECSS verification/software/space-environment standards, CCSDS data-message and packet profiles, ITU-R P.525 for free-space attenuation, IERS/NAIF for time and ephemerides.
2. **Graduate/undergraduate textbooks** — orbital mechanics, spacecraft attitude, mission analysis, satellite orbits, estimation and spacecraft systems.
3. **Peer-reviewed papers** — rendezvous linearization, embedded Runge–Kutta integration, empirical atmosphere, gravity-field development.
4. **Agency software and data documentation** — JPL astrodynamic parameters, GMAT gravity files, NAIF SPICE, NASA Small Spacecraft Technology State of the Art.

A source citation in this document means "this is the conventional theory or constraint"; it does **not** mean SpaceForge implements every term in that source.

## 2. What the aerospace community expects from a verification tool

A credible analysis or verification tool is judged on five axes:

| Axis | Core question | Evidence a reviewer expects |
|---|---|---|
| Physics and mathematics | Are the equations, units, frames, time scales and constants correct for the intended use? | Analytic solutions, conservation checks, independent numerical fixtures, matched-model comparison |
| Software correctness | Does the implementation compute what the documentation says? | Unit/property tests, deterministic seeds, regression baselines, code/config/report hashes |
| Intended use and limitations | What decisions is this evidence allowed to support? | Capability matrix, assumptions register, skipped checks shown as skipped, explicit non-certification statement |
| Mission process | Can a team trace a requirement to a scenario, decision and change? | Requirements traceability, versioned baselines, campaign gates, audit history, signed evidence |
| Operations and assurance | Can it be operated safely, securely and reproducibly? | Threat model, access control, backup/restore drills, retention policy, independent review |

NASA-STD-7009B frames credibility around intended use, verification, validation, uncertainty and sensitivity, with acceptance criteria approved by the program/project authority. SpaceForge currently exposes intended-use limitations, measured checks, uncertainty campaigns, hashes and signed packages. It does **not** have an approved credibility assessment or independent accreditation.

## 3. Domain map: theory, constraints, current implementation, gaps and add-ons

### 3.1 Astrodynamics and orbital mechanics

**Core theory and constraints**
- Two-body motion: $\ddot{\mathbf r} = -\mu \mathbf r/r^3$; energy, angular momentum, vis-viva, Kepler equation, orbital elements.
- Perturbations: zonal harmonics $J_n$, tesseral gravity, third-body differential acceleration, drag, solar radiation pressure, tides, relativity.
- Coordinate frames and time: inertial/body-fixed transforms, Earth orientation, UTC/TAI/TT/GPS/ET, precession/nutation, leap seconds.
- Design constraints: launch site latitude/azimuth, inclination access, ground-track repeat, eclipse/eclipse season, station-keeping, collision avoidance, end-of-life disposal.

**Implemented in SpaceForge**
- 3D inertial 19-state propagation: `analysis/missions.py`, `analysis/forces/__init__.py`, `analysis/state.py`.
- Point-mass and zonal gravity degrees 0 and 2–6 for Earth, Moon and Mars, plus restricted ICGEM GFC parser: `analysis/forces/__init__.py`.
- Differential third-body term with Sun/Moon for Earth and Sun/Earth for Moon and Mars: `spaceforge_mvp/analysis/forces/__init__.py`.
- USSA Earth density table to 100 km, Mars exponential atmosphere, cylindrical shadow SRP: `analysis/forces/__init__.py`, `mission/bodies.py`.
- Frames, quaternion/rotation helpers, GMST approximation, UTC/TAI/TT/GPS scales: `analysis/frames.py`.
- Low-order design calculators added this review: J2 secular rates, sun-synchronous inclination, beta angle, eclipse fraction, Hohmann, bi-elliptic, plane change, rocket equation and propellant sizing: `analysis/design.py`.

**Caveats**
- No tesseral gravity, solid tides, relativity, precession/nutation or Earth-orientation corrections.
- Offline ephemerides are low-precision analytic approximations; opaque to targeting. SPICE can be supplied by an operator.
- Post-2017 UTC dates provisionally use TAI−UTC = 37 s; update when a new IERS Bulletin C announcement is incorporated.
- Drag is a scalar model and does not predict LEO orbital decay.

**Add-ons and improvements**
- Full-force external comparison against Orekit/GMAT/Basilisk (harness exists; fixture still required).
- High-precision ephemeris/coordinate provider interface for SPICE kernels.
- Covariance/state-transition-matrix propagation for conjunction and uncertainty.
- Ground-station visibility, lighting/eclipse timeline and ground-track tools.
- Collision probability and covariance realism are separate research-grade features; do not approximate a close-approach decision without validated covariance.

### 3.2 Attitude dynamics, determination and control (GNC)

**Core theory and constraints**
- Rigid-body kinematics $\dot q = \frac12 q\otimes[0,\omega]$ and Euler equation $I\dot\omega + \omega\times(I\omega+h)=\tau-\dot h$.
- Gravity-gradient torque, aerodynamic torque, solar-pressure torque, magnetic dipole torque, reaction wheels, CMG, RCS, gimbal/engine torque.
- Attitude determination: gyro integration, star trackers, Sun sensors, magnetometers, GNSS, Kalman/unscented filtering, alignment/calibration.
- Control constraints: actuator saturation/rate limits, wheel momentum desaturation, pointing jitter, singularity avoidance, stability margins, fault detection.

**Implemented in SpaceForge**
- Rigid-body quaternion propagation, wheel momentum, magnetorquer, RCS duty averaging, finite-engine gimbal, sampled controller: `analysis/attitude.py`, `analysis/actuators.py`, `analysis/gnc.py`, `analysis/sensors.py`.
- Optional **gravity-gradient torque** added this review: $3\mu/r^3\,\hat n\times(I\hat n)$ in body coordinates, with a validation check and `Config.gravity_gradient`.
- Quantized/optional noisy sensor model and SIL attitude bench: `analysis/sensors.py`, `analysis/sil/`.

**Caveats**
- Constant inertia, no flexible-body modes, slosh, CMG dynamics or structural coupling.
- Controller gains, sensor noise and actuator limits are generic assumptions, not a qualified GNC design.
- No attitude covariance/filter estimator or hardware calibration workflow.

**Add-ons and improvements**
- Aerodynamic and SRP torque models with center-of-pressure/area data.
- Reaction-wheel friction, saturation/desaturation planning, torque-rod magnetic field model and CMG steering laws.
- Attitude determination filter (EKF/UKF) with sensor fusion and covariance.
- Flexible-body modal dynamics and jitter analysis only if the target mission needs it.
- Flight-software-in-the-loop with actual GNC code and timing.

### 3.3 Mission analysis, maneuvers and trajectory design

**Core theory and constraints**
- Impulsive vs finite burns, gravity losses, drag losses, staging, payload margin, reserve propellant.
- Hohmann/bi-elliptic/plane-change trade studies; Lambert targeting; low-thrust spirals; launch windows and phasing.
- Rendezvous/proximity operations: Clohessy–Wiltshire/Hill equations, approach corridors, collision avoidance, keep-out zones, capture limits.
- Entry, descent and landing: aerodynamic lift/drag, heat flux, parachute/retro-propulsion, terrain-relative navigation, terminal descent.

**Implemented in SpaceForge**
- Orbit, impulse, finite burn, insertion, launch, descent, dock, stationkeeping, conjunction and SIL mission profiles: `analysis/missions.py`.
- Planar Studio trainer with CEM policy search, hazards and docking: `mission/`.
- Patched-conic Hohmann estimates for Moon/Mars and ideal rocket budgets: `mission/transfer.py`, `mission/verification.py`.
- First-order maneuver calculators and zero-revolution Lambert in `analysis/design.py`; bounded two-body finite-burn optimizer in `analysis/trajectory.py`.

**Caveats**
- Guided profiles use ideal independent thrust steering except optional body-mounted finite burn. A bounded two-body single-burn heuristic exists in `analysis/trajectory.py`, but there is no general trajectory optimizer, multi-rev Lambert targeting or optimal control.
- Conjunction is a synthetic crossing object, not a catalog conjunction assessment.
- Launch/descent are simplified game/analysis profiles, not aero-thermal vehicle qualification.

**Add-ons and improvements**
- Direct-collocation/shooting optimization, multi-rev Lambert and finite-burn targeting beyond the current heuristic.
- Low-thrust electric propulsion propagation with power/thermal coupling.
- Entry guidance / heat-flux estimates and landing footprint analysis.
- Rendezvous planner with passive safety, approach corridor and abort constraints.
- Launch window / phasing / plane-change optimization.

### 3.4 Atmosphere, aerodynamics and space environment

**Core theory and constraints**
- US Standard Atmosphere 1976 (NOAA-S/T 76-1562) and empirical thermosphere models such as NRLMSISE-00 (Picone et al., 2002).
- Drag $D=\frac12\rho C_D A v_\text{rel}^2$; lift/angle-of-attack; Mach/Reynolds effects; rarefied flow in upper atmosphere.
- Radiation belts, solar-particle events, spacecraft charging, plasma, atomic oxygen, micrometeoroids and debris.
- Thermal environment: solar flux, albedo, planetary IR, Earth shadow, beta angle, eclipse duration.

**Implemented in SpaceForge**
- USSA density knots, relative-wind drag, Mars exponential density, cylindrical shadow, solar flux and single-node thermal/power budget.
- New beta-angle and circular-orbit eclipse-fraction calculator in `analysis/design.py`.

**Caveats**
- Constant $C_D A$; zero Earth density above 100 km; no lift, weather, rarefied gas dynamics or spacecraft charging.
- Thermal model is single-node and generic.

**Add-ons and improvements**
- Optional atmosphere-provider interface (NRLMSISE-00/JB2008/DTM) with explicit model-version evidence and uncertainty.
- Piecewise Mach-dependent drag/lift database for launch/ascent/entry studies.
- Radiation dose, charging and single-event environment screening tools.
- Multi-node thermal network with radiator view factors and temperature-dependent properties.

### 3.5 Spacecraft subsystems: power, thermal, propulsion, avionics

**Core theory and constraints**
- Power: solar array $P=G A\eta\cos\theta$ (or Sun-tracking), battery capacity/DoD, load profile, eclipse fraction, degradation.
- Thermal: $Q_\text{in}=Q_\text{solar}+Q_\text{albedo}+Q_\text{IR}+Q_\text{electrical}$; radiation $\epsilon\sigma A T^4$; heater/thermostat limits.
- Propulsion: thrust, Isp, mass flow $\dot m = T/(I_{sp}g_0)$, tank residuals, blowdown, staging, finite-burn losses.
- Avionics: data budget, processor utilization, memory, power modes, watchdog/fault recovery, radiation tolerance.

**Implemented in SpaceForge**
- Single-node thermal balance, battery charge/discharge clipping, heater threshold, power/thermal budget checks: `analysis/power_thermal.py`.
- Generic vehicles (`cubesat`, `orbiter`, `lander`, `launcher`) and rocket equation checks: `analysis/spacecraft.py`.
- Attitude controller, sensor/actuator faults and bounded SIL/HIL packet bench.

**Caveats**
- Generic parameters and point-mass thermal node; no battery aging, detailed power electronics, propulsion feed system or avionics data handling.

**Add-ons and improvements**
- Solar-array geometry/incidence and battery degradation model.
- Multi-node thermal network and radiator sizing.
- Propulsion system model with throttle curve, blowdown, residuals and finite-burn Isp.
- Avionics power/thermal/data budget and fault-tree integration.

### 3.6 Communications, TT&C and ground segment

**Core theory and constraints**
- Free-space path loss $L_\text{FS}=20\log_{10}(4\pi d f/c)$ (ITU-R P.525).
- Link budget: $C/N_0=EIRP-L_\text{FS}+G/T-10\log_{10}k-L_\text{other}$; $E_b/N_0=C/N_0-10\log_{10}R_b$; margin.
- Slant range vs elevation, pass geometry, contact time, data volume, ground-station network scheduling, Doppler, modulation/coding, licensing and spectrum coordination.

**Implemented in SpaceForge (new add-on in this review)**
- `analysis/design.py`: `slant_range`, `fspl`, `link_budget` with clear free-space assumptions and SI/decibel units; exposed through `GET/POST /api/analysis/design`.
- Validation rows for FSPL and tests for C/N0, Eb/N0 and margin sign.

**Caveats**
- No rain/atmospheric attenuation, interference, antenna pattern, polarization, coding gain, Doppler or ground-station scheduling.
- No RF licensing or spectrum-coordination workflow.

**Add-ons and improvements**
- Elevation mask and pass timeline with ground-station latitude/longitude and orbit propagation.
- Antenna pattern/gain and pointing-loss model.
- Modulation/coding/Doppler data-link chain and contact-plan generator.
- Spectrum/regulatory checklist for a chosen band and jurisdiction (legal review required).

### 3.7 Navigation, sensors and estimation

**Core theory and constraints**
- Inertial navigation, gyro bias/scale factor, star-tracker/Sun-sensor/magnetometer/GNSS measurement models, coordinate frames and time tags.
- Batch least squares, Kalman filter, unscented filter, covariance realism, observability and fault detection.
- Navigation requirements drive pointing, orbit determination, conjunction and landing accuracy.

**Implemented in SpaceForge**
- Quantized gyro/star/Sun/GNSS/magnetic measurements and dropout faults: `analysis/sensors.py`.
- Deterministic truth-state reference guidance; optional noisy sensors.
- Bounded AttitudeMEKF (quaternion + gyro bias, star/sun/mag) and OrbitEKF (Cartesian position/velocity, two-body or J2, GNSS) with Joseph covariance, residuals, NIS gating and dropout tests: `analysis/estimation.py`, `GET/POST /api/analysis/estimation`.

**Caveats**
- Software analysis aid only; uncorrelated white-noise assumptions, known epoch/Sun/dipole vectors, no sensor alignment calibration, latency/time-tag error, operational navigation integrity or PPP/GNSS constellation model.

**Add-ons and improvements**
- Sensor calibration/alignment and fault detection/isolation beyond simple dropout/NIS gating.
- GNSS visibility/DOP and star-tracker occultation tools.
- Covariance-based conjunction and navigation integrity metrics.
- Unscented or factor-graph estimators for nonlinear/high-fidelity sensor suites.

### 3.8 Flight software, SIL, HIL and operations

**Core theory and constraints**
- Software requirements, traceability, configuration management, coding standards, watchdog/fault management, timing determinism, packet protocols, hardware-in-the-loop verification.
- Standards context: ECSS-E-ST-40C for space software, CCSDS packet/ODM profiles, NASA software engineering practices and independent verification expectations.
- Real-time constraints: jitter, deadline misses, command latency, packet loss/duplication, safe-mode transitions.

**Implemented in SpaceForge**
- Bounded CCSDS-inspired Space Packet codec, CRC, sequence handling and project-private service 200: `analysis/sil/ccsds.py`.
- Localhost UDP/TCP bench, deterministic replay, flight-software adapter and fixed/real-time emulator with timing/loss/duplicate counters: `analysis/sil/`, `analysis/flight_software/`.
- Bounded message-adapter contract and deterministic loopback link-fault harness (loss, duplicate, corruption, delay, jitter, watchdog): `analysis/hil.py`.
- Enterprise workbench with requirements → scenarios → campaign gates → evidence packages and hash-chained audit log.

**Caveats**
- No qualified real-time operating system, physical bus, electrical interface or hardware timing claim.
- Packet service is intentionally a subset, not full PUS/CCSDS compliance.
- ROS/Gazebo and flight-computer integrations are separate and not exercised as flight qualification.

**Add-ons and improvements**
- cFS/F´/ROS 2/Simulink adapters with recorded traces and timing budgets.
- Fault-injection framework for sensors, buses, watchdog and safe-mode.
- Processor-in-the-loop with target hardware.
- Requirements-to-test-to-evidence import/export and coverage metrics.

### 3.9 Systems engineering, V&V and assurance

**Core theory and constraints**
- Stakeholder needs → requirements → architecture → verification/validation → acceptance.
- NASA-STD-7009B M&S credibility: intended use, verification, validation, uncertainty quantification, sensitivity, assumptions, data pedigree and independent review.
- ECSS-E-ST-10-02C verification and ECSS-E-ST-40C software; configuration control, problem reporting, traceability, change impact and residual-risk acceptance.
- Reproducibility: fixed seeds, versioned inputs, source/dependency hashes, signed artifacts and independent custody of manifests.

**Implemented in SpaceForge**
- Measured validation suite with explicit skipped rows, capability matrix and open-gap reporting.
- Verification evidence pack (ZIP) with hashes, standards crosswalk and optional Ed25519 signature.
- Full-force external fixture harness with reviewed SHA-256 binding.
- Enterprise traceability/campaign/evidence/audit workflow and recovery drills.
- Roadmap: [aerospace_verification_roadmap.md](aerospace_verification_roadmap.md).

**Caveats**
- No formal credibility assessment, independent assessor, approved acceptance criteria or certified quality management system.
- Tolerances are project acceptance thresholds, not formal error bounds.
- Synthetic and shipped fixture rows are not equivalent to independent validation.

**Add-ons and improvements**
- Independent reviewer sign-off workflow for assumptions/tolerances.
- Formal requirements import/export (ReqIF/CSV), coverage reports and change-impact analysis.
- Tool-qualification package tailored to a specific customer process.
- Problem-reporting/corrective-action database linked to regression tests.
- Configuration control board / release approval workflow.

### 3.10 Safety, law, export control and sustainability

**Core theory and constraints**
- Launch/reentry licensing, spectrum licensing, remote sensing, export control (ITAR/EAR), data protection (GDPR, India DPDP), liability and insurance.
- Space debris mitigation: passivation, end-of-life disposal, collision avoidance, controlled reentry, trackability.
- Human factors and operational procedures for mission control.

**Implemented in SpaceForge**
- Security controls, tenant isolation, audit chain, retention/deletion policy, export/erasure endpoints, non-certification notices and Trust Center.
- No regulatory determination or legal advice; documentation explicitly requires counsel and authorized review.

**Caveats**
- No licensing/approval workflow, debris-compliance calculator, export classification workflow or insurance evidence pack.

**Add-ons and improvements**
- Debris-mitigation checklist and post-mission disposal estimate (with uncertainty).
- Export-control classification template and data-handling controls per customer.
- Spectrum/remote-sensing licensing checklist and audit evidence.
- Human-in-the-loop operations training mode with anomaly scripts.

## 4. University curriculum mapping

| University course / lab | Typical topics | SpaceForge support | Gap / project idea |
|---|---|---|---|
| Orbital Mechanics / Astrodynamics | Two-body, Kepler, elements, maneuvers, perturbations | 3D propagation, gravity model, validation fixtures, design calculators | Lambert, low-thrust, covariance, ground track |
| Spacecraft Dynamics & Attitude Control | Quaternion kinematics, Euler equations, gravity gradient, wheels, control | 6DOF rigid body, wheels, magnetorquer, RCS, gimbal, optional gravity gradient, SIL bench | EKF/UKF, flexible modes, actuator non-idealities |
| Space Systems Engineering / Capstone | Requirements, budgets, trade studies, reviews, verification | Requirements traceability, scenario campaigns, gates, signed evidence, capability matrix | ReqIF exchange, cost/mass/power budget tool, review workflow |
| Space Environment & Thermal | Atmosphere, radiation, eclipse, thermal balance | USSA/exponential density, SRP, beta/eclipse calculator, single-node thermal | NRLMSISE provider, multi-node thermal, radiation/charging |
| Propulsion / Rocket Propulsion | Rocket equation, staging, finite burns, losses | Ideal rocket, staging, finite/body-engine burns | Throttle curves, blowdown, nozzle/ambient pressure, finite-burn optimization |
| Communications / TT&C | FSPL, link budget, modulation, ground stations | New `link_budget`, `fspl`, `slant_range` calculators | Pass planner, antenna patterns, coding/Doppler, licensing checklist |
| Flight Software / Embedded Systems | C/D, RTOS, protocols, watchdog, HIL | Packet codec, localhost SIL/HIL, flight-software adapter, deterministic replay | cFS/F´/ROS 2 adapters, real hardware timing, fault injection |
| Mission Analysis / Space Mission Design | Orbit selection, eclipse, delta-v, power, link, risk | Analysis workspace, Monte Carlo, design calculators, evidence packs | Trade-study optimizer, cost model, launch window |
| Verification & Validation / Assurance | Credibility, independent verification, audits | Capability matrix, validation suite, signed evidence, traceability, audit chain | Formal credibility assessment, independent assessor, tool qualification |
| Space Law & Policy | Licensing, export control, debris, privacy | Policy templates and Trust Center notes | Decision checklists and records retention mapping |

### Teaching use that is already credible

- **Orbital mechanics labs:** students can derive vis-viva/J2 rates analytically, then compare with `--validate`, run propagation sensitivity and inspect residuals.
- **GNC labs:** quaternion/Euler equations, gravity-gradient response and wheel momentum exchange are executable and bounded.
- **Mission design studios:** students perform Hohmann/plane-change/power/link/eclipse trade studies and record assumptions; they must still defend distributions and model fidelity.
- **V&V seminars:** the skipped rows, capability matrix and open gaps provide a concrete example of evidence boundaries rather than a fake "all green" dashboard.
- **Capstone reviews:** requirements → scenario → campaign gate → signed evidence gives a reproducible review artifact, not just slides.

## 5. How SpaceForge serves different users

### Universities and student teams
- Free/local-first teaching sandbox and CubeSat trade-study foundation.
- Reproducible assignments and labs with known analytic checks.
- Safe place to learn the difference between a plausible simulation and verified evidence.
- Next value: course packs, assignment templates, ground-station/power/link calculators and a capstone requirements template.

### Research labs
- Extensible Python analysis core with provenance, seeds and deterministic tests.
- Clear boundary between idealized models and research extensions.
- Next value: estimator/covariance modules, atmosphere/ephemeris provider interfaces, SPICE plugins and paper-ready benchmark exports.

### Startups and small satellite teams
- Early mission screening: delta-v, eclipse, link margin, power/thermal budgets, Monte Carlo sensitivity.
- Repeatable configuration and evidence trail for design reviews and investors/customers (without pretending to certify).
- Next value: hardware/telemetry correlation, component library, launch/ licensing checklists and HIL integration.

### Prime contractors and agencies
- Not yet a replacement for qualified tools. Useful as a lightweight verification-workflow demonstrator, training bench or independent check harness.
- Requires: independent full-force validation, qualified GNC/flight software integration, security audit, configuration control and qualified personnel.
- Next value: narrow, explicitly scoped studies with independent verification evidence and a formal tool-qualification plan.

## 6. Priority add-on roadmap (implemented now vs next)

### Implemented in this review
- `analysis/design.py` — first-order design calculators with catalog, assumptions and sources, including J2 rates, sun-synchronous inclination, beta/eclipse, maneuvers, rocket sizing, slant range, FSPL, link budget and zero-revolution Lambert transfer.
- `POST /api/analysis/design/{tool}` and `GET /api/analysis/design` — bounded, rate-limited API add-on.
- `analysis.ground` and `GET/POST /api/analysis/ground` — topocentric look angles and sampled ground-station pass planning with elevation mask and sample step.
- `analysis.atmosphere` and `analysis.external_atmosphere` — pluggable atmosphere-provider interface plus optional dependency-isolated NRLMSISE-00 adapter (no silent fallback; not bundled or validated by SpaceForge).
- `analysis.estimation` — bounded AttitudeMEKF and OrbitEKF with covariance, residuals, NIS gating and dropout handling.
- `analysis.power_thermal` — multi-node conductive/radiative `ThermalNetwork` and solar-incidence factor while preserving the legacy single-node balance.
- `analysis.trajectory` — bounded two-body finite-burn bisection optimizer.
- `analysis.hil` — message-adapter contract and deterministic loopback link-fault harness.
- `simulate(..., history_samples=N)` — denser dense-output sampling for pass planning and telemetry.
- Optional gravity-gradient torque in 6DOF dynamics (`Config.gravity_gradient`) with validation check.
- New validation rows for gravity-gradient torque, Hohmann LEO–GEO delta-v, sun-synchronous inclination, Lambert circular transfer and FSPL.
- Capability matrix entries updated; sources added for design and ITU-R P.525 link calculations.

### Next highest-value add-ons
1. **Ground-station network scheduling and multi-station contact planning**, building on per-pass link/data-volume results.
2. **Validated external atmosphere evidence**: install and independently check a pinned NRLMSISE-00/DTM backend and record a reviewed comparison; the adapter itself is not validation.
3. **Multi-revolution Lambert and finite-burn targeting** beyond the current zero-rev Lambert and single-burn two-body heuristic.
4. **Real cFS/F´/ROS 2 integration and HIL fixtures** behind the message-adapter contract, with measured timing and fault campaigns.
5. **Requirements import/export and reviewer sign-off workflow**.
6. **Independent full-force fixture from Orekit/GMAT/Basilisk** and hardware/flight telemetry correlation.

### Research-grade features worth delaying until validated
- Tesseral gravity, tides and relativistic corrections.
- Covariance-based collision probability and conjunction assessment.
- CFD/entry aerothermodynamics and flexible-body aeroelasticity.
- Autonomous GNC/landing qualification claims.

Do not add these as marketing checkboxes; each needs a matched-model reference, uncertainty analysis, documented acceptance criteria and independent review.

## 7. Reference register

### Standards, handbooks and agency data
- NASA-STD-7009B, *Standard for Models and Simulations* (2024): https://standards.nasa.gov/standard/NASA/NASA-STD-7009
- NASA Systems Engineering Handbook, NASA/SP-2016-6105 Rev2 (2016).
- ECSS-E-ST-10-02C Rev.1, *Verification*: https://ecss.nl/standard/ecss-e-st-10-02c-rev-1-verification-1-february-2018/
- ECSS-E-ST-40C Rev.1, *Software*: https://ecss.nl/standard/ecss-e-st-40c-rev-1-software-30-april-2025/
- ECSS-E-ST-10-04C, *Space environment* (concept reference; no conformance claim).
- CCSDS 502.0-B-3, *Orbit Data Messages*: https://ccsds.org/Pubs/502x0b3e1.pdf
- CCSDS 133.0-B-2, *Space Packet Protocol*: https://ccsds.org/Pubs/133x0b2e2.pdf
- ECSS-E-ST-70-41C, *Telemetry and telecommand packet utilization*: https://ecss.nl/standard/ecss-e-st-70-41c-space-engineering-telemetry-and-telecommand-packet-utilization-15-april-2016/
- ITU-R P.525, *Calculation of free-space attenuation*: https://www.itu.int/rec/R-REC-P.525/en
- AIAA G-077-1998(2002), *Guide for the Verification and Validation of Computational Fluid Dynamics Simulations*: https://doi.org/10.2514/4.472855
- NOAA/NASA/USAF, *U.S. Standard Atmosphere, 1976*, NOAA-S/T 76-1562: https://ntrs.nasa.gov/citations/19770009539
- JPL Solar System Dynamics, *Astrodynamic Parameters*: https://ssd.jpl.nasa.gov/astro_par.html
- JPL, *Planetary Physical Parameters*: https://ssd.jpl.nasa.gov/planets/phys_par.html
- NASA GMAT gravity coefficient files EGM96/LP165P/Mars50c: https://github.com/nasa/GMAT
- NAIF SPICE toolkit and kernels: https://naif.jpl.nasa.gov/pub/naif/
- NASA Small Spacecraft Technology State of the Art: https://www.nasa.gov/smallsat-institute/sst-soa/

### Papers
- W. H. Clohessy and R. S. Wiltshire, *Terminal Guidance System for Satellite Rendezvous*, 1960: https://doi.org/10.2514/8.8704
- J. R. Dormand and P. J. Prince, *A family of embedded Runge-Kutta formulae*, 1980: https://doi.org/10.1016/0771-050X(80)90013-3
- J. M. Picone, A. E. Hedin, D. P. Drob and A. C. Aikin, *NRLMSISE-00 empirical model of the atmosphere: Statistical comparisons and scientific issues*, JGR Space Physics, 2002: https://doi.org/10.1029/2002JA009430
- F. G. Lemoine et al., *The Development of the Joint NASA GSFC and the National Imagery and Mapping Agency (NIMA) Geopotential Model EGM96*, NASA/TP-1998-206861 (1998).

### Textbooks (standard background, not code documentation)
- D. A. Vallado, *Fundamentals of Astrodynamics and Applications*, 4th ed., Microcosm Press, 2013.
- H. D. Curtis, *Orbital Mechanics for Engineering Students*, 4th ed., Butterworth-Heinemann, 2020.
- F. L. Markley and J. L. Crassidis, *Fundamentals of Spacecraft Attitude Determination and Control*, Springer, 2014.
- O. Montenbruck and E. Gill, *Satellite Orbits: Models, Methods and Applications*, Springer, 2000.
- J. R. Wertz and W. J. Larson (eds.), *Space Mission Analysis and Design*, 3rd ed., Microcosm/Kluwer, 1999.
- P. Fortescue, G. Swinerd and J. Stark (eds.), *Spacecraft Systems Engineering*, 4th ed., Wiley, 2011.
- B. D. Tapley, B. E. Schutz and G. H. Born, *Statistical Orbit Determination*, Elsevier, 2004.
- J. L. Crassidis and J. L. Junkins, *Optimal Estimation of Dynamic Systems*, 2nd ed., CRC Press, 2011.
- D. H. Titterton and J. L. Weston, *Strapdown Inertial Navigation Technology*, 2nd ed., IET, 2004.

## 8. Bottom line

SpaceForge already has a strong foundation for **teaching, early trade studies and verifiable workflow demonstrations**: analytic validation, a clear capability matrix, open gaps, reproducibility hashes, signed evidence and an enterprise traceability layer. The newest add-ons make it materially more useful for university mission-design courses by covering J2 design, eclipse/beta angle, maneuvers, communications link budgets and gravity-gradient attitude dynamics.

It is still **not** a certified aerospace verification tool. The path to that credibility is independent full-force and hardware correlation, formal V&V/tool-qualification process, qualified HIL/flight-software integration, independent security assessment and real customer case studies — never stronger claims layered over missing evidence.
