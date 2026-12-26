# Becoming an aerospace verification tool

**Current position:** SpaceForge is a research-grade mission-analysis and verification workbench with measured internal checks, reproducible evidence, explicit limitations and a bounded enterprise review layer. It is **not** a certified aerospace verification tool and must not be marketed as one.

Use this roadmap with the [capability matrix](standards_mapping.md), [validation evidence](validation.md), [aerospace curriculum review](aerospace_curriculum_review.md) and [Trust Center](trust_center.md). Each phase ends with evidence a customer or assessor can inspect. Do not skip to a trust claim before the prerequisite evidence exists.

## Phase 0 — Lock the claim and the evidence boundary

- Keep every report and contract labeled **"Decision support only. Not flight certification."**
- Publish one capability matrix (`GET /api/analysis/capabilities`, verification pack, docs) and make no claim outside it.
- Separate **game/Studio features** from **analysis/engineering configuration** in code, UI and docs.
- Define who can approve an engineering decision. Today SpaceForge is not that authority.
- Keep a dated assumptions register and never publish fabricated results, customers, certifications or social proof.

**Exit criteria:** one public capability statement, one non-certification notice across reports/UI/docs/contracts, and a reviewed list of open gaps.

The [evidence report](verification_evidence.md) records the current implementation and remaining gaps. Roadmap items describe objectives.

## Phase 1 — Independent numerical and physical verification

This closes the largest credibility gap.

1. **Full-force cross-tool comparison.** Generate fixtures with Orekit, GMAT and/or Basilisk using the harness in `spaceforge_mvp/analysis/validation/full_force.py`, `python3 -m spaceforge_mvp.analysis --full-force-plan`, and the operator runbook in [examples/external_vv/README.md](../examples/external_vv/README.md) (`full_force_regimes.json`, multi-case `--multi` assembly, optional multi-epoch `sample_states`, Orekit/Basilisk templates). Compare point-mass/J2, third-body Sun/Moon/Earth composition and SRP/shadow where models are matched. Commit only reviewed fixtures with SHA-256, tool version, script and force-model settings. *(Status: harness & templates ready; external fixture still pending.)*
   - **Numerical foundation (Phase 1 complete locally):** per-state physical-unit `STATE_ATOL` / `ORBIT_ATOL` / `ATTITUDE_ATOL`, Hairer–Nørsett–Wanner DOPRI5 quartic dense output, `examples/benchmark_integrator.py`, validation row `category` taxonomy, and [V&V assumptions & tolerance register](vv_assumptions_register.md) (independent reviewer sign-off still pending).
2. **Drag and atmosphere correlation.** Either add a controlled alternate density profile (for example NRLMSISE-00 via an independently verified provider) or keep drag out of external claims. Validate density tables, Mars exponential atmosphere and relative-wind sign.
3. **Ephemeris and time fidelity.** Compare analytic Sun/Moon/Mars vectors against SPICE over a defined epoch grid; document the 2027 onward provisional UTC leap-offset assumption and update it when IERS Bulletin C changes. Add a leap-second update checklist.
4. **Attitude, GNC and actuator verification.** Add independent quaternion/momentum fixtures, wheel saturation, gimbal torque, RCS minimum impulse, sensor quantization/noise and closed-loop pointing cases. State that generic gains are assumptions unless a customer supplies qualified GNC.
5. **Hardware and flight-data correlation.** Partner with a lab or mission for bench sensor/actuator data, thermal-vacuum or on-orbit attitude/orbit telemetry. Publish anonymized residuals and conditions; keep the row `SKIPPED` until real data exists.
6. **Uncertainty honesty.** Require justified distributions/correlations before interpreting Monte Carlo outcomes. Add convergence checks and distinguish numerical error, model-form uncertainty and input uncertainty.

**Exit criteria:** at least one external full-force fixture with PASS rows, documented residual error, reproducible commands, and independent review of tolerances. Hardware correlation remains explicitly open until measured data exists.

## Phase 2 — Verification process and tool qualification

- Define a requirements baseline and a requirement-to-test-to-evidence traceability matrix for customer studies.
- Adopt controlled configuration management: versioned source, dependency lock, signed releases, immutable artifacts and change approval.
- Create a problem-reporting and corrective-action process with regression tests for every fixed defect.
- Map the process to NASA-STD-7009B concepts (intended use, assumptions, verification, validation, uncertainty, credibility) and ECSS-E-ST-10-02C / ECSS-E-ST-40C **without claiming conformance or accreditation** until an independent assessor signs.
- Complete a formal credibility assessment for a bounded intended use. A credible claim is narrow and evidence-backed, for example "preliminary orbit/attitude trade studies at defined fidelity", not "flight qualification".
- Add a tool-qualification plan if the tool will be used inside a customer's flight-software assurance flow.

**Exit criteria:** controlled baseline, traceable requirement set, independent review report, approved acceptance criteria and a dated residual-risk register.

## Phase 3 — Flight software, SIL/HIL and real interfaces

- Extend the local bench into a customer-in-the-loop workflow: cFS, F´, ROS 2 or Simulink adapter with deterministic packet recording and replay.
- Add bus, timing, watchdog, packet loss/duplication and time-sync tests on isolated lab hardware; measure jitter and deadline misses.
- Integrate real sensor/actuator interfaces in a controlled HIL rig and document electrical, calibration and safety boundaries.
- Add a processor-in-the-loop path where flight code runs on target hardware.
- Keep the distinction clear between **desktop SIL**, **software bench**, **HIL** and **flight qualification**.

**Exit criteria:** at least one customer or partner HIL/SIL integration with measured timing and failure-mode results; no claim beyond the exercised interface.

## Phase 4 — Security, privacy, export control and operations

- Complete a threat model and independent penetration test covering tenant isolation, authentication, SSO/SCIM, evidence downloads, webhooks, file uploads and hosted workers.
- Move hosted email from the local outbox to an approved SMTP relay; keep delivery errors generic and never echo codes.
- Complete data mapping, retention/deletion policy, DPAs, residency and access-request procedures; test export/erasure including retained financial/audit records.
- Obtain SOC 2 Type II or ISO/IEC 27001 only through an accredited auditor if customers require it; publish the scope and date.
- Review export control (ITAR/EAR), classification and data handling with counsel before accepting customer spacecraft data.
- Implement observability, incident response, backup/restore drills, key rotation and vulnerability scanning with dates and owners.

**Exit criteria:** independent security assessment, operational runbooks, tested recovery, signed legal/privacy documents and export-control disposition for the target market.

## Phase 5 — Design partners and published case studies

- Pick 2–3 partners with bounded problems: a CubeSat university team, a small launch/space startup, or a lab needing orbit/attitude trade studies and repeatable evidence packages.
- Run a paid or supervised pilot with agreed acceptance criteria, baseline comparison and a signed-off report.
- Publish anonymized case studies with inputs, model versions, residuals, limitations and reviewer identity (with permission).
- Collect reference letters only after real work; never invent logos, testimonials or customer counts.
- Establish a reproducibility test: an independent reviewer reruns a saved manifest/pack and gets identical hashes and decisions.

**Exit criteria:** reproducible external study, verified evidence package, customer acceptance record and honest public benchmark.

## Phase 6 — Sustainable product and marketplace separation

- Keep the marketplace (missions, avatars, challenges) and the verification workbench as separate product surfaces with separate billing, entitlements and claims.
- Add creator self-service payout onboarding (provider-hosted KYC) instead of an operator-only CLI for hosted marketplace use.
- Define SLA, support and incident commitments from measured service history; templates are not commitments.
- Price analysis/verification by seats, compute/credits or studies; do not price based on unvalidated "certification" promises.

**Exit criteria:** measured availability/support data, audited billing, creator onboarding and no engineering claim tied to game purchases.

## What not to do

- Do not label simulation output as "flight-qualified", "certified", "NASA-approved" or "ECSS-compliant".
- Do not replace a skipped validation row with a self-generated fixture and call it independent.
- Do not claim hardware correlation without hardware data.
- Do not publish invented customers, certificates, benchmarks or safety cases.
- Do not let game upgrades, paid assets or XP affect engineering analysis inputs.
- Do not tune tolerances solely to turn a failure green; record the rationale and reviewer.

## Practical first 90 days

1. Wire the full-force fixture harness into CI with one externally generated, reviewed fixture (Orekit or GMAT) and publish the residual.
2. Add an independent SPICE ephemeris comparison grid and a leap-second update checklist.
3. Complete an independent security review of the hosted boundary and switch on SMTP delivery.
4. Recruit two design partners and run one bounded study each with traceability, signed evidence and a written limitations section.
5. Publish the capability matrix, verification pack and a public "what we do not claim" page.
6. Put a qualified reviewer (independent of implementation) on the tolerance/assumption register.

The goal is not to make the tool sound certified. The goal is to make its intended use, evidence, residuals and failure boundaries so clear that a customer can decide whether to trust a specific result.
