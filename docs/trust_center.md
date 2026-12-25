# SpaceForge Trust Center

**Controls implemented · external audit required.** This repository provides technical controls and evidence collection. No SOC 2 report, ISO/IEC 27001 certificate, regulatory determination or flight certification is represented. The deployment operator is responsible for operating effectiveness and independent assurance.

## Data flow

```text
Browser ── same-origin API ── verified local account or local identity broker
                    │
                    ├── workspace definitions, access and audit ── SQLite or PostgreSQL
                    ├── campaign queue in SQL ── bounded simulation worker
                    ├── evidence ZIP ── private files or S3-compatible storage
                    ├── hosted Studio jobs ── Redis ── worker and scheduler
                    └── optional Studio text parsing ── CommandCode
```

The analysis engine and emulator run locally to the deployment. Neither requires a hosted AI service. Keep operator mail, backup copies, secrets and exported evidence outside public directories. Signed packages are optional. Require signing and independent public-key distribution for customer handoffs that need signer authentication.

## Service provider register template

Confirm the actual operators, regions, data categories, support access, onward transfers, retention and deletion terms before offering service. This list describes available integrations. It does not identify an approved vendor roster.

| Function | Data that could be handled | Operator action |
|---|---|---|
| Hosting, storage and backups | Account details, uploads, scenarios, audit, evidence, recovery copies | Identify legal entities, regions, administrators, encryption keys and deletion schedules |
| Identity and mail | Email, subject, groups, challenges and verification codes | Approve the identity broker and private SMTP delivery channel for hosted use. The development outbox remains a local-only fallback. |
| Optional CommandCode | Studio mission description and parsing context | Keep the key unset for restricted workloads. Review terms and data handling before enabling. |
| Optional Studio GitHub login and Stripe test payments | Account attributes, checkout and transaction metadata | Keep disabled in isolated deployments. Review separate integration boundaries. |

## Assurance and buyer review

Role checks, tenant filtering, audit chaining, expiry processing, bounded uploads, package verification and recovery scripts are implemented. The [control matrix](compliance_mapping.md) links review evidence. Request a dated access review, signed sample package, dependency inventory, scanner coverage, key-custody record and recovery results for the actual release. Absence of a configured scanner, signing key or external audit is an open review item.

TLS termination, at-rest encryption of disks, object storage, database and backups, infrastructure monitoring, redundancy, incident staffing and recovery objectives depend on deployment. The default sandbox is single-host. It has no guaranteed uptime, independent audit or recovery target. Review [security and incident response](security.md) and [disaster recovery](deployment.md#enterprise-recovery-drills).

Before uploading spacecraft data, obtain classification, residency, access and export-control review including ITAR and EAR where relevant. Evaluate GDPR and India's DPDP framework with counsel for the actual processing. Minimize identity data and mission details, document retention and access requests, and account for retained audit history and backups. The service does not determine jurisdiction, classify technical data or automatically resolve erasure exceptions.

## Contract outlines

Each outline is a **template — legal review required**. No commitment arises from this document.

* **Data processing agreement (DPA)** — Define roles, purpose, duration, data subjects and categories. Specify written instructions, confidentiality, safeguards, subprocessors, cross-border transfers, incident notice, rights assistance, audit evidence, return and deletion exceptions.
* **Master services agreement (MSA)** — Define permitted decision-support uses, service boundaries, customer model validation, IP and data rights, export responsibilities, payment terms, confidentiality, warranty exclusions, liability, termination, governing law and dispute handling.
* **Service level agreement (SLA)** — Agree on the monitored service boundary, measurement window, uptime formula, exclusions, maintenance notice, support channels, severity definitions, response and recovery targets, escalation, reporting and remedies. Establish values from measured service history and recovery exercises.

## Evidence and review boundary

Decision support only. Not flight certification. External audit required.

Schema 2 packages include creation time, job and project identifiers, frozen inputs, model boundaries, validation runtime comparison, capability counts, open gaps and review state. Inspect validation.json for individual failures and skipped checks. A runtime mismatch means the packaged checks describe a different analysis environment. A package created before review remains unchanged. Build again after sign-off for a separate reviewed ZIP.

Downloads recheck the stored digest and archive against the current verification policy. A configured verification key requires an Ed25519 signature. When only the signing key is configured the server can check its own signatures. Independently establish the expected issuer key through a separate trusted channel. Unsigned checksums cannot authenticate an issuer. Preserve key history and independently retained package hashes before rotating verification keys.
