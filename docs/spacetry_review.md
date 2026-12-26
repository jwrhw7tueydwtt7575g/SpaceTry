# SpaceTry paper review and SpaceForge flight experiments

Decision support only. Not flight certification.

## Evidence reviewed

Ricardo Caldas, Keila Lima, Roberto Natella and Patrizio Pelliccione published [SpaceTry, an LLM-assisted simulation testbed for space mission autonomy engineering](https://openreview.net/forum?id=m6zozSCGwh). The [author publication list](https://ricardodcaldas.com/publications/) points to that record and [GSSI's implementation](https://github.com/gssi-robotics/SpaceTry). Those authors describe a different project from this repository. The comparison below uses the indexed [paper](https://openreview.net/pdf?id=m6zozSCGwh), including the architecture and Mars case study. The forum's interactive verification prevented access to review comments. A search of the [arXiv API](https://export.arxiv.org/api/query?search_query=all%3ASpaceTry&start=0&max_results=10) returned zero matches for SpaceTry on 2026-12-25.

## What the experiment establishes

The authors separate authoring, mission execution, fault injection and monitoring. They use mission behavior trees and Space ROS/Gazebo for a Mars rover example. Their [reported experiment](https://openreview.net/pdf/757009596b141e471c22b7b965d11c2bedb6d9f5.pdf#page=3) gives three runs with degraded sensing and an obstacle. All reached the destination. The third encountered the rock despite the shortest detection latency. Its recovery duration was unmeasured. Missing recovery time must remain unavailable rather than being treated as instantaneous recovery.

The useful result is that arrival, detection latency, contact and recovery answer different questions. Three runs can illustrate a failure missed by a goal-only score. They cannot establish an avoidance reliability rate or validate spacecraft dynamics. The authors' rover data do not supply an orbital or impact model for SpaceForge. No replication of that ROS experiment is claimed.

## How this repository applies the result

| Question | SpaceForge evidence | Limit |
|---|---|---|
| Did the pilot achieve its objective? | Terminal outcome for each replay | Goal criteria depend on mission type |
| Did the hull overlap an obstacle? | Minimum swept separation minus combined model radii, time of closest approach and impact events | Planar line segments, active simulation steps only |
| Did removing obstacles change the result? | Same serialized policy with particles removed and observation noise seed 1 | Other hazards remain enabled |
| Did the result survive a different layout? | Same policy, alternate layout seed equal to the original plus one modulo 2³² | One held-out layout cannot estimate reliability |
| Did onboard perception detect and avoid the object? | Unavailable | The 18-element observation omits obstacle tracks. The video detector is a replay overlay. |
| Did the engineering model meet requirements? | Separate 3D analysis configuration, explicit criteria and campaign evidence | Generic engineering vehicle and forces differ from the training simulation |

The passive monitor does not change the reward, controller inputs or choice of best pilot. Each tracked step minimizes the norm of relative position along its straight segment. For initial relative position **r** and step displacement **d**, the minimizing fraction is clamp(−**r**·**d** / ‖**d**‖², 0, 1). For negligible relative motion it uses the start. The time refers to closest approach within a step, not first contact. Unchecked objects remain visible in the coverage count. No impact observed is limited to the screened intervals.

## Next experiments in priority order

1. Extend the frozen layout set with multiple independent observation-noise seeds before training. Use distinct layout and sensor seeds for model selection and evaluation. Compare fixed policies across the same test cases. Publish unsuccessful and truncated trials, exposure counts and confidence intervals for a defined sampling model.
2. Extend the [track observation contract](#frozen-track-experiment) with calibrated noise and latency. Keep telemetry-only pilots compatible. Measure first detection, false alarms, evasive response and recovery only after instrumenting those events.
3. Independently review the [Orekit cross-check](../examples/external_vv/README.md) and repeat the comparison with independent force inputs. Compare residuals by epoch and reference frame. Record the input provenance, interpolation error and acceptance tolerances before running the test.
4. Test timing and failure handling on target processors, then with independently measured hardware. Preserve absent measurements as skipped. The separate arXiv paper [A Practical Framework for Incremental Testing and Technology Maturation of Spacecraft Autonomy](https://arxiv.org/abs/2610.20433) discusses staged evaluation. [NASA-STD-7009B](https://standards.nasa.gov/sites/default/files/standards/NASA/B/1/NASA-STD-7009B-Final-3-5-2024.pdf) provides a reference for recording model credibility and intended use. No conformance assessment was performed.

## Apophis reference study

Open **Apophis 2029 · JPL data** or GET `/api/studies/apophis`. The local [fixture](../spaceforge_mvp/mission/apophis.json) includes both query URLs, a JPL Horizons vector subset and the JPL close-approach response. The loader checks the pinned SHA-256. The prediction can change when JPL updates the solution. No runtime network access is needed.

The [Horizons manual](https://ssd.jpl.nasa.gov/horizons/manual.html) describes frames, centers and time scales. The study uses 31 one-minute geometric ICRF states centered on Earth for 2029-04-13 21:30–22:00 TDB. Positions use km and velocities use km/s. The [close-approach API](https://ssd-api.jpl.nasa.gov/doc/cad.html) supplies nominal distance, three-sigma distance bounds, relative speed and Julian date. Unit conversions and Earth GM follow [JPL astrodynamic parameters](https://ssd.jpl.nasa.gov/astro_par.html).

| Computed quantity | Local result |
|---|---:|
| Closest Earth-center distance by cubic Hermite interpolation | 38,011.344 km |
| Closest time on 13 April 2029 | 21:46:12.743 TDB |
| Relative speed | 7.422543 km/s |
| CAD distance | 38,011.459 km |
| Horizons interpolation minus CAD distance | −115.629 m |
| Difference in closest distance using 60 s versus 120 s sampling | +0.00173 m |
| Largest position residual of the Earth-only model at the sampled epochs | 22.411 m |

The point-mass comparison integrates the first state forward with RK4 and a 10 s step. The table shows computed precision. Neither the cadence difference nor the residual measures prediction uncertainty. Both JPL products reference orbit solution 220. The reported discrepancy remains unresolved. The CAD distance interval is geocentric. It cannot replace spacecraft-relative states and covariance for a [collision risk assessment](https://www.nasa.gov/cara/step-2-close-approach-risk-assessment/).

For a workspace campaign, select runner `apophis` with settings `{}`. The fixed profile exposes `closest_m`, signed `range_difference_m`, signed `time_difference_s` and `max_position_error_m`. Use equality to zero with an explicit tolerance for two-sided residual checks. The success flag means computation completed. It provides no independent validation verdict.

## Frozen track experiment

[TrackBank](../spaceforge_mvp/mission/tracks.py) provides an optional 8 × 6 planar observation matrix, separate from the legacy pilot input. Rows contain range in metres, world-axis bearing in radians, signed range rate in m/s, report age in seconds, an occlusion flag and a valid flag. Closing rates are negative. Slots sort by reported range and ID. An occluded object retains its last observation for at most two seconds. Unobserved objects contribute no coordinates. These are simulation truth measurements with synthetic gaps.

Run `python3 -m examples.track_evaluation` to replay the [eight held-out layouts](benchmarks/track_evaluation.json). Development seeds 7 and 12 are excluded. The baseline uses the initial policy parameters without training. An independent monitor issues at most one alert per particle, when extrapolating its current radial closing rate for five seconds reaches the rocket radius. It ignores cross-track motion and particle radius. The alert is scored against a recorded impact with that object within five seconds. If the observation window ends early without an impact, the alert is censored.

**All eight runs timed out.** There were zero successful flights and zero other terminal failures. All 56 alerts were false alarms. There were no impacts to establish detection sensitivity, and recovery time was unmeasured. This result highlights the limits of a radial-only warning rule. No active avoidance or learned policy performance is established.
