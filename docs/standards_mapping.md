# Standards and evidence boundaries

**Not flight certification.** This is a conceptual crosswalk for review. No standards body, independent assessor or customer has approved this implementation. The project makes no conformance, readiness or safety-integrity claim. The same crosswalk and the capability matrix are available as machine-readable JSON at `GET /api/analysis/capabilities`, inside the verification pack at `GET /api/analysis/evidence`, and in Studio under **Analysis → Physics verification**.

| Reference | Evidence available | Remaining gap |
|---|---|---|
| [NASA-STD-7009, Standard for Models and Simulations](https://standards.nasa.gov/standard/NASA/NASA-STD-7009) | The requested 7009A concepts inform intended use, assumptions, input provenance, independent comparisons, uncertainty and reproducibility. [Revision B](https://standards.nasa.gov/sites/default/files/standards/NASA/B/1/NASA-STD-7009B-Final-3-5-2024.pdf) identifies the superseded A revision. | No formal credibility assessment, decision authority, approved acceptance criteria or independent model accreditation. |
| [AIAA G-077-1998(2002)](https://doi.org/10.2514/4.472855) | Numerical refinement, independent mathematical solutions and distinction between solving equations and validating against observations. | The guide concerns CFD. SpaceForge uses a scalar drag approximation and performs no CFD validation. |
| [ECSS-E-ST-10-02C Rev.1](https://ecss.nl/standard/ecss-e-st-10-02c-rev-1-verification-1-february-2018/) and [ECSS-E-ST-40C Rev.1](https://ecss.nl/standard/ecss-e-st-40c-rev-1-software-30-april-2025/) | Executable checks, versioned input, controlled fixtures, software test evidence and recorded residual limitations. | No qualified toolchain, formal requirements baseline, configuration control board, independent verification or hardware qualification. |
| [CCSDS 502.0-B-3 Orbit Data Messages](https://ccsds.org/Pubs/502x0b3e1.pdf) | Restricted OEM and OMM KVN exchange, explicit clock and frame, multi-segment OEM tests. | No general ODM compliance, covariance, arbitrary frames, XML or cross-agency interoperability testing. |
| [CCSDS 133.0-B-2 Space Packet Protocol](https://ccsds.org/Pubs/133x0b2e2.pdf) and [ECSS-E-ST-70-41C](https://ecss.nl/standard/ecss-e-st-70-41c-space-engineering-telemetry-and-telecommand-packet-utilization-15-april-2016/) | Bounded packet fields, sequence handling, local checksum and a documented custom service. | No complete PUS service implementation, mission-specific data link, time distribution or physical bus validation. |

## Traceability for reviewers

| Decision question | Source and tests | Evidence to retain |
|---|---|---|
| Does the numerical kernel preserve a two-body orbit? | integrator.py, forces, validation, test_analysis_dynamics.py | Error, drift, step statistics and CSPICE fixture hash |
| Does the simulated vehicle stay within assumed limits? | missions.py, attitude.py, power_thermal.py, test_analysis_missions.py | Config, event times, telemetry, energy, contact and mass summary |
| How sensitive is the outcome? | montecarlo.py, test_analysis_campaign.py | Seed, distribution widths, individual draws, common-time envelope and failure counts |
| Can another operator verify the run? | analysis_report.py, identity.py, test_analysis_api.py | Exact bytes, manifest, dependency and source hashes, result hash and command |
| Can a controller exchange data? | io, sil, test_analysis_io.py | Packet recording, interface configuration and deterministic playback comparison |

Before extending the intended use, define a specific decision, independent reference data, acceptable discrepancy and reviewer. Keep a dated rationale for every changed threshold. Record missing data as skipped and failed comparisons as failures. The [verification roadmap](aerospace_verification_roadmap.md) turns these gaps into phased deliverables and exit criteria.
