# Phase 2 Research Notes — Core Astrodynamics & Environment Fidelity

> **Decision support only. Not flight certification.**
> References document technical foundations and verification checks, not standards conformance or flight qualification.

## Core modules and optional providers

| Module | Foundation | Verified checks | Explicit limitations |
|---|---|---|---|
| [earth_orientation.py](../spaceforge_mvp/analysis/earth_orientation.py) | *IERS Conventions (2010)*, TN36 — [iers.org/TN36](https://www.iers.org/TN36/) (ERA Eq. 5.15, TIO locator $s'$); Lieske et al. (1977) IAU 1976 precession; NIMA TR8350.2 WGS-84 | `IERS 2010 ERA at J2000`, `IAU 1976 precession orthogonality`, `WGS-84 geodetic round-trip`, strict EOP CSV table & round-trip test | Legacy approximation omits nutation. The optional ERFA transform uses IAU 2006/2000A and requires explicit EOP. |
| [gravity_field.py](../spaceforge_mvp/analysis/gravity_field.py) | Pines (1973), *AIAA J.* 11(11):1508–1511 — [10.2514/3.50619](https://doi.org/10.2514/3.50619) | `Pines zonal degree-6 parity` vs `forces.gravity` (`< 1e-12 m/s²` including poles), `Pines tesseral polar gradient` vs potential finite differences (`< 1e-7` rel), restricted ICGEM parser (`<= 20` deg, `<= 256 KiB`) | Static field only; no bundled EGM2008/GGM05S file, no tides or relativity. Default `simulate()` runs remain zonal-only (`forces.gravity`). |
| [aerodynamics.py](../spaceforge_mvp/analysis/aerodynamics.py) | Sentman (1961), Lockheed LMSC-448514 | `Sentman edge-on skin friction`, hyperthermal `C_D -> 2`, lift/normal symmetry, monotonicity | Isolated flat plate in free-molecular flow (`Kn >> 1`) with diffuse re-emission only; no transitional flow, shadowing, or CLL scattering. |
| [atmosphere.py](../spaceforge_mvp/analysis/atmosphere.py) | Dynamic provider contract for empirical thermospheres ([NRLMSISE-00](https://doi.org/10.1029/2002JA009430), [NRLMSIS 2.0](https://doi.org/10.1029/2020EA001321), [JB2008](https://doi.org/10.2514/6.2008-6438), [DTM-2020](https://doi.org/10.1051/swsc/2021032)) | `SpaceWeather` validation and `DynamicAdapterBridge` WGS-84 height adaptation | No bundled empirical thermosphere backend; built-in Earth table still returns `0` above 100 km. |
| [io/spice.py](../spaceforge_mvp/analysis/io/spice.py), [io/tle.py](../spaceforge_mvp/analysis/io/tle.py) | NAIF SPICE aberration flag; `sgp4` cleanup | Validated `aberration in ("NONE", "LT", "LT+S")` (default `"NONE"` unchanged); removed discarded duplicate `twoline2rv` call | The optional isolated grid uses a private kernel pool. Direct `Spice` contexts retain the global lock. |

## Apophis 2029 −115.629 m diagnostic (read-only)

Read-only comparison against the pinned fixture [apophis.json](../spaceforge_mvp/mission/apophis.json) (`orbit_id = 220`, unchanged):

- Cubic Hermite minimum over 60 s Horizons nodes: `38,011.343534 km` (`t = 972.743 s`)
- Two-body Earth point-mass RK4 (`dt = 0.1 s`) from the `960 s` Horizons node: `38,011.343536 km` (`t = 972.700 s`) — differs from Hermite by **`+0.0021 m` (`2.1 mm`)**
- Closest sampled Horizons node (`960 s`): `38,011.438817 km` — already **`20.3 m` closer** than JPL CAD's reported `38,011.459163 km` (`dist = 0.000254090910419299 au`)

The [correction comparison](benchmarks/apophis_corrections.json) repeats all 31 nodes at 60 s spacing with solution 220 and Earth center 399. At the minimum, Horizons minus CAD is −115.629 m for geometric vectors, +3569.382 m for light-time correction, and +3568.942 m with stellar aberration added. Neither adjustment reconciles the products. This rules out the two tested correction switches as a complete explanation. The exact cause remains unresolved. See the [Horizons vector definitions](https://ssd.jpl.nasa.gov/horizons/manual.html) and [CAD fields](https://ssd-api.jpl.nasa.gov/doc/cad.html).

Both products use the same orbit solution. No independent asteroid validation or collision prediction follows from this diagnostic.
