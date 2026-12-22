# Mission Analysis & Validation Core

**Decision support only. Not flight certification.** The workspace evaluates an idealized vehicle and reference scenarios. Use independent trajectory, environmental and hardware data before making a mission decision.

## Run a study

Start [Studio](usage.md#mission-studio) and select **Analysis**. From Customize or a flight, the workspace takes a validated preview as a starting point. It copies mission family, target body, seed, duration, solar-pressure setting and target altitude where applicable. Descent starts at 1 km. The source hash is a cross-reference supplied by the client. Vehicle hardware, game improvements, trained policy, paid assets, XP and game hazards do not transfer. Inspect the selected fields and vehicle before running.

Start with a short nominal orbit. Add a force, change one assumption and compare the result hash, closing state and budget margins. Open **Monte Carlo and faults** to sample input uncertainty. In Results rotate the projected inertial trajectory or inspect a longitude/latitude track on a 30° grid. White marks the start and orange the endpoint. The entire track is shown through the sphere. A short arc can look like a single point at planetary scale. Check the CSV for precise values.

The numerical core uses Python 3.12, NumPy and the repository's existing constants. Optional installs are isolated from the baseline dependency set.

```bash
python3 -m pip install -e '.[analysis]'
python3 -m spaceforge_mvp.analysis --validate
python3 -m spaceforge_mvp.analysis --config examples/analysis.json --out runs/analysis-example
python3 -m spaceforge_mvp.analysis --config examples/finite_burn.json --out runs/analysis-burn
```

Choose a new output directory each time. Without extras, JSON, HTML, OEM, CSV and certificate generation remain available. The PDF uses ReportLab when installed. No kernels or packages download at runtime. See [validation](validation.md), [interchange and SIL](sil_hil.md) and [references](research.md).

## Mathematical scope

Coordinates are body-centered inertial Cartesian SI in nominal equatorial axes. Time is seconds from the UTC epoch. The state has 19 components, ordered as position, velocity, scalar-first body-to-inertial quaternion, body angular rate, three wheel momenta, propellant kg, battery Wh and node temperature K. Dry mass changes at prescribed separation. Inertia stays constant. Units for command torques are N m.

* `frames` provides active rotations, inertial↔fixed velocity with ω×r, RTN basis and elliptic elements in radians. At zero inclination the node defaults to +X. At zero eccentricity the periapsis defaults to the node. Earth uses the USNO reduced GMST expression with UTC substituted for UT1 and constant spin thereafter. Lunar and Martian poles align with simulation +Z and meridians start at zero. These are idealized axes. Ground locations use geocentric latitude. No precession, nutation, Earth orientation corrections or map terrain.
* UTC ISO strings end in Z. Coverage runs from 1972 through 2026. TAI adds the tabulated leap offset, TT adds another 32.184 s, GPS subtracts 19 s from TAI from 1980-01-06 onward. Leap-second labels are unsupported. Split propagation before a leap insertion. Runs spanning an insertion are rejected. ET requires SPICE. See `frames.leap_table` for the ordered effective-month loader.
* Potential U = μ/r [1 − Σ Jₙ (R/r)ⁿ Pₙ(z/r)]. Acceleration is ∇U. Jₙ = −√(2n+1) C̄ₙ₀. Select degree 0 or 2 through 6. Earth, lunar and Mars multipole radii are 6,378,136.3, 1,738,000 and 3,394,200 m. Contact uses the separate mean radius. Solar gravity is a point mass. Flattening is informational. No tesseral terms, tides, relativity or pole drift. The optional Earth gravity_file field accepts static ICGEM text, an explicit norm, matching radius and GM scale, and all five zonals. Other orders are ignored. No path is opened.
* `forces.perturbations` builds callables returning acceleration and a provenance key. The differential third-body term is μ₃ [(s−r)/|s−r|³ − s/|s|³]. Sun and Moon are used for Earth, Sun and Earth for the Moon. Mars defaults to the Sun and a distant Moon using a circular Mars ephemeris. Planetary geometry is low precision. The model mixes mean axes of date and approximate J2000 axes. Do not use these ephemerides for targeting.
* Atmospheric acceleration is −ρ Cd A |u|u/(2m) with u = v − ω×r. Earth uses the existing 5 km USSA log-density table through 100 km. It cannot estimate LEO decay. Mars uses 0.020 exp(−h/11100) kg/m³ to 120 km. The Moon has no air. Radiation acceleration points away from the Sun with pressure 1361/c at one au scaled by inverse distance squared and Cr A/m. A cylindrical shadow disables radiation and solar generation. No penumbra.
* The attitude model solves I ω̇ = τ − ḣ − ω×(Iω+h), q̇ = q⊗[0,ω]/2. Accepted quaternions are normalized. The ADCS controller samples at 1 s, holds torque and respects wheel speed and torque bounds. Magnetorquer torque is m×B in a centered axial dipole. RCS duty is averaged over a 1 s PWM period with a minimum impulse cutoff. A finite body-engine burn rotates its thrust vector by the commanded body-Z gimbal angle and applies lever-arm torque. Other guided profiles use independent ideal steering. Translation sensors are available to callers. Default guidance uses truth state. No CMG, slosh, flex, detailed feed system or thrust transients.
* `sensors.measure` models quantized gyro, star quaternion, Sun direction, Cartesian navigation and magnetic measurements. Default quantization is 10⁻⁷ in native units. Independent Gaussian standard deviations are configurable for the gyro and assumed 10⁻⁵ for star components, 10⁻³ for Sun components, 0.1 for position and velocity, 10⁻⁸ T for magnetic components. Sensor dropout sets an observation to null. No occultation or GNSS coverage analysis.
* Stored energy integrates (solar − loads − heater)/3600 with capacity clipping. The single thermal node integrates absorbed sunlight, albedo, planetary IR and electrical heat minus εσAT⁴, divided by heat capacity. The view factor is (R/r)². The Sun-tracking array ignores bus orientation. Heater threshold is 270 K. Zero charge or temperatures outside 250–340 K fail budget checks. Results omit battery aging and conduction between components.

## Inputs and assumptions

`Config(**settings)` validates inputs. `simulate(config)` returns sampled history, events, solver statistics and summary. `campaign(config)` adds sensitivity and trial evidence. `GET /api/analysis/config` lists defaults, variables, mission names and resolved generic vehicles. Use `vehicle` for overrides or `load_vehicle(text, "csv")` for two-column key and JSON-value rows. JSON and CSV are supported. The inertia matrix must be symmetric positive definite and thrust axes unit length. Antenna gain is inventory metadata only.

| Generic design | Dry / fuel kg | Main thrust N | Isp s | Intended exercise |
|---|---:|---:|---:|---|
| cubesat | 10 / 1 | 0.25 | 200 | Low-power attitude studies |
| orbiter | 100 / 25 | 250 | 310 | Coasts and burns |
| lander | 650 / 450 | 18000 | 330 | Powered descent |
| launcher | 7500 / 99000 | 1700000 | 350 | Illustrative gravity turn |

**Engineering assumptions (unverified)** apply to every preset. NASA subsystem background is linked in [research](research.md). Vary dry mass, fuel, thrust, Isp, Cd and Cr independently by ±10% and thermal capacity, radiator area and load by ±20%. For environmental sensitivity use density factors 0.5–1.5, equatorial field 20–60 μT, albedo 0.1–0.5 and IR 150–300 W/m². Compare disabled and enabled SRP. Reference g₀ = 9.80665 m/s², c = 299792458 m/s and σ = 5.670374419×10⁻⁸ W/m²/K⁴. Shape and spin approximations include 27.321661 days for the Moon, 25.38 days for the Sun and spherical Moon and Sun. Treat these last conventions as assumptions and compare ±1% spin for ground tracks.

## Scenario objectives

| Mission keys | Meaning and pass criteria in addition to resource and contact limits |
|---|---|
| leo, meo, geo, orbit | 400 km, 20,200 km, synchronous equatorial, or custom periapsis. Coast success only establishes survival over the requested duration. |
| impulse, finite | Along-track velocity jump with Isp mass cost, or thrust for burn_s. An incomplete burn fails. Optional stage_s drops drop_kg of inert mass once. |
| insertion, launch | Brake from circular plus excess speed, or turn from vertical toward east over 145 s after 5 s vertical. Final altitude error ≤20 km, speed error ≤100 m/s and radial speed ≤50 m/s. No trajectory optimization. |
| descent | Starts at −30 m/s radial speed. Proportional thrust follows a height-dependent descent speed. Contact at ≤2 m/s relative to the inertial center is accepted. No rotating pad tracking or landing gear model. |
| dock, stationkeeping | Offset 20 m behind a circular reference. Capture radius 0.5 m at ≤0.1 m/s or terminal station error ≤5 m respectively. |
| conjunction | A synthetic object crosses along inertial Z at 100 m/s with a radial offset at mid-run. Sampled miss distance is compared to min_separation. No catalog, collision probability or covariance. |
| sil | Internal attitude controller and rigid-body dynamics. Use the separate [packet bench](sil_hil.md) for external clients. |

DP5(4) limits the maximum componentwise embedded error scaled by tolerance × (1 + max absolute component). Fixed RK4 ignores tolerance. Steps are shortened for control, burn, separation and final boundaries. Cubic Hermite interpolation localizes bracketed crossings to 0.1 μs in interpolation time. This is a root-search stopping criterion, not an accuracy guarantee. Max-q uses endpoint comparisons and a bounded interior search. Discrete events and narrow crossings can be missed. Rerun with half the maximum step and tighter tolerance. Shorten long runs when the compute budget is exceeded.
