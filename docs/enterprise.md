# Verification workspaces

SpaceForge records what a particular model, configuration and controller did in a test. A passing gate applies only to the recorded criteria. It gives no flight authorization or certification.

## Start a private evaluation

Use Python 3.12 and the [base installation](usage.md#install). These settings select a private local database and keep the optional parser offline. Install packages during preparation, or use a prebuilt [offline image](onprem.md).

```bash
python3 -m pip install -e '.[analysis,enterprise]'
umask 077
mkdir -p runs/workbench
export SPACEFORGE_ENTERPRISE=1 SPACEFORGE_CLOUD=0 CMD_API_KEY=''
export DATABASE_URL="sqlite:///$PWD/runs/workbench/studio.db"
export ENTERPRISE_DIR="$PWD/runs/workbench/evidence"
export MAIL_OUTBOX="$PWD/runs/workbench/mail"
python3 -m spaceforge_mvp.web.server --port 8000
```

1. Open [Studio](http://127.0.0.1:8000), then **Explore → Account**. Register an address you control. Retrieve the development verification code privately with the [mail command](marketplace.md) in a shell using the same MAIL_OUTBOX. Verify and sign in.
2. Select **Verification workspaces** above the Studio heading. In **Projects**, create a workspace, copy its ID for the operator, then create a project. Use the selectors in the header to switch contexts.
3. In **Requirements**, create a scenario and import its criteria using the [worked example](traceability.md). Save a named baseline. Run it from **Campaigns** and review **Runs / Reports**. A completed job can have a failing gate.
4. Inspect **Traceability**. Build and download the package in **Evidence**, verify it and compare its SHA-256 against an independently retained digest. Review **Audit Log** and export the access review.
5. In **Admin / Settings**, invite a second verified account as auditor. Deliver the single-use code privately. The recipient chooses **Projects → Accept invitation** within 24 hours. They can open the matrix and evidence without permission to run tests.

The server exposes only the feature status when the switch is off. Enable the same flag on hosted web and worker services. Workspace membership is organization-wide. Teams group people for administration and grant no extra permissions. Create separate organizations for distinct security domains. Personal runs, videos, payments, listings and Studio administrator rights retain their existing account boundaries.

## Role and API reference

| Role | Authorized workspace operations |
|---|---|
| Viewer | Project list, definitions, traceability, campaign status and reports |
| Auditor | Project context, definitions, traceability, evidence, audit and access review |
| Analyst | Viewer operations, run and cancel tests, build and read evidence |
| Engineer | Analyst operations plus new projects, scenarios, requirements, hazards and baselines |
| Admin | Engineer operations plus audit, members, teams, invitations, keys and SCIM |
| Owner | Admin operations plus SSO configuration, policy, workspace export and closure |

Use the served OpenAPI document at `/openapi.json` on the enabled instance. Prefix the following routes with `/api/enterprise/v1`. Reads use GET, mutations use POST unless marked. Request bodies are JSON except for ZIP verification.

| Scope | Routes |
|---|---|
| Sign-in | `organizations`, `accept`, `mfa/enroll`, `mfa/confirm`, `sessions`, `DELETE sessions/{key}`, `sso/logout` |
| Organization | `{org}/projects`, `admin`, `members`, `teams`, `invitations`, `policy`, `keys`, `DELETE keys/{key}`, `sso`, `sso/challenge`, `sso/exchange`, `scim/v2/Users`, `audit`, `access-review`, `export`, `close` all under the organization ID |
| Project | Under `{org}/projects/{project}/` use `records/{kind}`, `baselines`, `matrix`, `campaigns`, `campaigns/{id}`, `campaigns/{id}/cancel`, `evidence`, `evidence/{id}` |
| Review | `controls` returns public control descriptions. POST `verify` accepts an application/zip body with an authenticated session. |

The UI shows API tokens once. Send one in the Authorization header using Bearer authentication. The token grants the intersection of its scopes and its issuer's current role in exactly one organization. Supported scopes are `read`, `trace`, `write`, `run`, `evidence`, `audit` and `scim`. Use a dedicated SCIM key. No key can exercise owner-only or key-management rights. Keys expire after 1–8,760 hours. Role changes and suspension revoke issued keys. See [identity and recovery](security.md).

## Job and evidence lifecycle

The SQL queue runs in the local server or hosted worker. One worker process claims one campaign at a time, with one or two scenario threads. Each workspace can have eight outstanding campaigns. The default lifetime submission allowance is 100. An owner can change this to 1–10,000. Cancellation and retries do not refund submissions. A plan accepts 1–12 distinct scenarios, a delay of up to seven days, up to two retries on exceptions and a shared 0.01–1,800 second cooperative deadline. Long individual operations can finish after the deadline. A restarted worker expires abandoned running leases. Inspect the outcome before resubmitting.

Retention defaults to 30 days after scheduled start, adjustable from 1–3,650 days for new submissions. Expired downloads are denied immediately. The worker checks for expired payloads roughly once per minute between jobs, at most 64 jobs per sweep. Keep the worker running. Workspace export streams NDJSON records, including active campaign payloads and artifact metadata. Download ZIP files separately. Exports omit credentials and are not transactionally consistent backups.

Closure requires owner confirmation through POST `{org}/close` with the matching workspace ID in the JSON field `id`. Export first and stop running campaigns. Closure immediately revokes access and schedules evidence and definition removal. Audit events and artifact metadata remain, including actor IDs, IP addresses and hashes. Backups, downloaded copies and personal records follow separate policies. Resolve legal holds and retention obligations before closure. A local owner must close owned workspaces before deleting their account.

See [deployment and recovery](deployment.md), [Trust Center](trust_center.md) and [control evidence](compliance_mapping.md).
