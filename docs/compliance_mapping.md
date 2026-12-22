# Engineering control evidence

**Controls implemented · external audit required.** This is a preliminary mapping to selected AICPA Trust Services Criteria used in SOC 2 examinations and ISO/IEC 27001:2022 Annex A concepts. It is neither an assessment of operating effectiveness nor a Statement of Applicability. Confirm the scope, criteria and exclusions with an independent assessor. See the [source register](research.md#identity-and-assurance-references).

The [machine-readable matrix](../spaceforge_mvp/enterprise/controls.json) supplies the in-app Trust Center at `/api/enterprise/v1/controls`. The following references identify where to collect evidence. Regenerate evidence on the deployed release and record its configuration, operator, date, review decisions and exceptions.

| Review objective | TSC area | Annex A topics | Evidence available | Evidence still required |
|---|---|---|---|---|
| Access control | CC6 | 5.15–5.18 | [Tenant, role, SCIM, MFA tests](../spaceforge_mvp/tests/test_enterprise.py), access-review CSV | Approved joiner and leaver records, access recertification and domain proof |
| Monitoring and integrity | CC7 | 8.15–8.16 | Audit chain verification, download events and signed ZIP tests | Independently retained chain heads, monitored alerts and response records |
| Release control | CC8 | 8.32 | [CI](../.github/workflows/ci.yml), [regression suite](../examples/verification_suite.py), baseline and manifest hashes | Change approvals, separation of duties, release and rollback evidence |
| Availability | A1 | 8.13 | [Database drills](deployment.md#enterprise-recovery-drills) | Timed restoration of database, keys, filesystem and object versions against agreed objectives |
| Confidentiality | C1 | 8.24 | TOTP encryption, scope checks, [expiry handling](../spaceforge_mvp/enterprise/lifecycle.py) | Storage, TLS and key-management configuration, deletion verification and legal holds |
| Dependency risk | CC7 | 8.8 | [Inventory and optional scanner](../compliance/readiness.py) | Current vulnerability intelligence, independent image scan, triage and remediation records |
| Response | CC7 | 5.24–5.28 | [Incident procedure and test checklist](security.md#disclosure-and-incident-response) | Named responders, reporting channel, exercises, independent penetration test and closure review |

## Collect and review

Run on a controlled build host with the intended dependencies. These commands use a new private directory. Use only release data without customer secrets for shared CI artifacts.

```bash
set -eu
umask 077
mkdir -p runs
review=$(mktemp -d "$PWD/runs/review-XXXXXX")
python3 -m pytest -q spaceforge_mvp/tests/test_enterprise.py --junitxml="$review/tests.xml"
python3 -m examples.verification_suite > "$review/regression.json"
python3 -m spaceforge_mvp.analysis --validate > "$review/analysis.json"
python3 compliance/readiness.py sbom > "$review/packages.json"
python3 compliance/readiness.py scan > "$review/scan.json"
(cd "$review" && sha256sum *.json tests.xml > sha256sums.txt && sha256sum -c sha256sums.txt)
```

The inventory lists installed Python distributions in the active interpreter. It may include unrelated host packages. It excludes OS packages, JavaScript, container layers and transitive dependency relationships. Generate a separate inventory for each final image. The scanner checks requirements.txt with offline Trivy and a previously provisioned database. Missing Trivy produces SKIPPED. A scanner error or findings produce a nonzero exit. Check freshness and scope before interpreting an empty finding list. No scan or unavailable coverage is an outstanding review item.

For each workspace, use **Audit Log → Access review** and export the unfiltered CSV and JSON audit trail. Compare active roles, service keys and identity origin with approved access. Record reviewer, date, removals and exceptions. Restrict the CSV like other personal data. Keep this evidence, recovery records, inventory and signing public keys separately from the application database. Periodically re-verify a selected signed bundle and independently stored audit head.
