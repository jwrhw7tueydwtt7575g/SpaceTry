# Requirements, risks and verification gates

## A reproducible first study

These are illustrative inputs and acceptance criteria for a software exercise. Have the mission authority assign actual tolerances, approve models and review uncertainty before using results in a decision.

In **Requirements → Import scenarios**, choose JSON and paste the array.

```json
[{"key":"LEO","title":"Short Earth coast","kind":"analysis","config":{"mission":"leo","duration":60,"step":5,"seed":17,"samples":8,"dispersions":{"speed_mps":1}}}]
```

Under **Import requirements**, select CSV and paste the header and records.

```csv
key,title,scenario,metric,op,threshold,tolerance,method,priority,status
PWR-1,Battery reserve,LEO,min_battery_wh,>=,1,0,analysis,high,approved
ORB-1,End altitude error,LEO,altitude_error_m,<=,1000,0,analysis,medium,approved
```

Save baseline `v1`, choose it in **Campaigns**, run `LEO`, then inspect every measurement. In the scenario's **Fields** drawer, save a revised seed or dispersion. Check that current evidence becomes stale. Run current definitions and choose the original completed campaign for comparison. For example, setting `{"fuel_used_kg":0.1}` tests a maximum absolute difference of 0.1 kg. The baseline freezes definitions. The comparison reference supplies measurements.

## Records

Use `POST records/requirements`, `records/scenarios` or `records/hazards` below the [project root](enterprise.md#role-and-api-reference). Send an object with `format` set to `json` or `csv`, and `data` containing the array or CSV text. Set `revise` to true for a new version of an existing key. The limit is 200 records per import and 64 KiB per HTTP body. Split larger files. CSV requires distinct recognized columns and nested fields as JSON strings. Spreadsheet-sensitive text is apostrophe-prefixed on export. Prefer JSON for exact text fidelity. GET the same route to export, or add `?history=true` for all versions. Archive by saving a revision with `archived` true. History remains intact.

* Keys start with a letter or digit, followed by letters, digits, periods, hyphens or underscores, up to 64 characters. Keys and titles are required. A batch with a duplicate key fails atomically.
* A requirement can include text, rationale, source, category, method, priority, status, one scenario key, one metric with threshold, an operator, nonnegative tolerance and evidence IDs. The server checks artifact ownership. An unmatched scenario leaves a coverage gap. Use separate keys for separate checks.
* Analysis scenarios accept the [analysis configuration](analysis_core.md). A validation scenario uses an empty object. A SIL scenario uses the [adapter settings](sil_hil.md#flight-software-sdk). Definitions are expanded and hashed before execution.
* A hazard's title is its failure mode. Record cause, effect, severity, likelihood, detection difficulty, mitigations, linked requirements, tests and evidence. Review states are open, reviewed and accepted. The custom 1–5 scales progress from negligible to severe, rare to frequent, and easy to difficult to detect. The risk priority number is their product. Use it for sorting. It estimates neither probability nor flight risk. Hazard HTML and PDF include the computed priority. JSON and CSV preserve editable inputs.

## Reading results

For minimum checks the measured value must be at least the threshold minus tolerance. Maximum checks allow the threshold plus tolerance. Equality uses absolute error. Draft, retired, inspection, demo and unmeasured criteria without a metric are SKIPPED. A missing value is UNAVAILABLE. Requirement revision, scenario changes including vehicle settings, or changed analysis identity mark linked results STALE. Review all gaps and orphan tests. The dashboard uses the most recent completed execution of each test. Add `?job=ID` to the matrix route for a particular run against current definitions. The run report retains the frozen matrix.

| Measurement | Interpretation |
|---|---|
| fuel_kg, fuel_used_kg, min_battery_wh | Final propellant and nominal fuel use in kg, minimum battery charge in Wh |
| max_temperature_k, max_q_pa | Peak nominal temperature and estimated maximum dynamic pressure |
| closest_m, final_altitude_m, altitude_error_m | Closest modeled separation, final altitude, absolute offset from the configured starting or insertion target altitude for supported missions |
| pointing_deg | Final angular separation from the identity attitude in degrees |
| probability, success | Fraction of successful Monte Carlo trials and nominal binary success. A run without samples has no probability value. |
| runtime_s, missed_deadlines, max_jitter_s | Wall runtime and emulator timing metrics. Fixed-step timing uses simulated time. |
| validation_failures | Count of failed validation checks. Inspect skipped cases separately. |

A failed criterion, unsuccessful scenario or exceeded change limit makes the gate FAIL. Missing comparison values, unmatched tests, skipped or unavailable criteria, or no criteria require REVIEW. For a probability change beyond its limit, overlapping 95% Wilson intervals also require REVIEW. This heuristic does not establish equivalence or statistical significance. Preserve individual failures and repeat with independent seeds to investigate variability. PASS requires successful scenarios and all included criteria passing. A SKIPPED validation case remains unverified even if the failure count is zero.

Download the campaign as JSON, comparison table as CSV, HTML or PDF, or gate and requirement results as JUnit XML. PDF requires ReportLab. When unavailable choose HTML. REVIEW is a skipped JUnit case. Check the JSON gate explicitly if CI must block review cases.

## Replay and packages

Download the **Manifest** from **Runs / Reports** and run the printed command, including the trusted SHA-256. Use the same source tree, optional dependencies, environment revision and image digest. The replay command checks file and runtime identity and reruns the scenarios locally. The evidence ZIP has a separate outer manifest containing this configuration under `config`. Run `python3 -m examples.verification_suite` for local regression across orbit, transfer, descent, docking, attitude and validation.

The input manifest binds the plan, baseline snapshot, reference metrics, seeds, detector, source, dependency versions and requirements-file hash where available. The requirements file is not a complete transitive lock. Optional revision and image values are operator-supplied. Preserve the build inventory and immutable image separately. Compare fixed-step packets and trajectory hashes for reproducibility. Wall time, CPU utilization, validation timestamps, ZIP metadata and real-time jitter can vary.

A completed campaign produces one package on request. It contains campaign results with event summaries and timing captures where applicable, frozen matrix, hazards, matching job audit events, validation results from package generation, and SHA-256 checksums. Inspect `validation_runtime_matches` before associating the checks with the run. The package keeps the first 200 analysis events per scenario, Monte Carlo summaries and trajectory hashes. Use the standalone Analysis workflow for full telemetry. Follow the [verification procedure](security.md#evidence-integrity).

## Record changes and model limits

Decision support only. Not flight certification.

Use **Preview import** or send `preview: true` in the import envelope. Counts show proposed creations and revisions. No rows are written during preview. Invalid or duplicate records fail the batch. Enable `revise` for existing keys. Fetch `?metadata=true` to inspect versions and digests, then send `expected_version` in the envelope for a single-record revision. Export without metadata for reimport. Numeric JSON fields require finite numbers. CSV numeric cells use JSON number syntax.

Requirement units are descriptive. Keep thresholds and tolerances in native metric units. Record rationale, source, assumptions and priority with the criterion. Each requirement's scenario key determines its measured result. Scenario requirement lists are supplemental references. Describe expected evidence, assumptions and limitations in the scenario. Hazard owners and reviewers are descriptive fields, separate from authenticated gate review.

### Bounded software profiles

Select a runner and start with `{}`. These fixed studies supplement analysis, validation and SIL. The frozen scenario stores expanded configuration. The report includes the built-in model boundary and operator notes.

| Runner | JSON settings | Measurements and success condition |
|---|---|---|
| ground | latitude_deg ±90, longitude_deg ±180, mask_deg 0–80 | pass_count and access_duration_s over 6,000 s of sampled LEO geometry. Requires a visible pass. Zero passes can be a valid result. RF closure is outside this check. |
| estimation | sample_count 10–120, seed | position_error_m and covariance_psd. Final synthetic GNSS position error must decrease and covariance must remain positive semidefinite. |
| thermal | internal_w 0–500, max_k 250–400 | max_temperature_k for the payload in a two-node, 600 s study. Both nodes must remain within configured limits. |
| trajectory | target_mps 1–50 | delta_v_error_mps and fuel_used_kg. Requires convergence without reported violations in the 80 s finite-burn study. |
| hil | cycles 2–60, seed, loss, duplicate, corrupt | watchdog_cycles and rejected_commands. Fault probabilities range from zero to one. Uses the software loopback verdict. No hardware or RTOS timing is measured. |

A validation scenario with skipped checks keeps an otherwise passing gate in REVIEW. Check the skipped rows in validation.json before using evidence. Local gravity file references are disabled in workspace scenarios.
