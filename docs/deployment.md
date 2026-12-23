# Mission Studio operations

## Local workstation

Follow [installation](usage.md#install). Run `python3 -m spaceforge_mvp.web.server --port 8000` and open http://127.0.0.1:8000. SQLite creates `runs/studio.db`. Keep the service on loopback because guests share local data. Leave CMD_API_KEY unset for offline use. The optional CommandCode key belongs in the ignored .env file. Export other local settings in the shell before starting Python.

## Isolated Compose sandbox

Start in the repository root with Docker Compose v2. The following creates a new private configuration once. Reuse the same file for the lifetime of these volumes. Never copy real credentials into example files.

```bash
mkdir -p runs
(umask 077
 set -C
 {
   echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)"
   echo "MINIO_ROOT_USER=studio_local"
   echo "MINIO_ROOT_PASSWORD=$(openssl rand -hex 24)"
   echo "SANDBOX_WEBHOOK_SECRET=$(openssl rand -hex 32)"
   echo PAYMENT_MODE=sandbox
   echo STUDIO_PORT=18080
   echo PUBLIC_ORIGIN=http://127.0.0.1:18080
 } > runs/studio.env)
studio_compose() { docker compose -p studio --env-file runs/studio.env "$@"; }
studio_compose build web
studio_compose up -d --no-build --wait --wait-timeout 240
studio_compose exec -T web python -m spaceforge_mvp.product.manage seed
curl -fsS http://127.0.0.1:18080/ready
studio_compose exec -T web python - < spaceforge_mvp/tests/cloud_smoke.py
```

Open http://127.0.0.1:18080 using that exact origin. The smoke test creates a disposable account, runs a flight, checks archived bytes, exercises ONNX and sandbox credit spending, then closes the account. Use only a test database because audit and transaction records persist. The seed command skips existing official titles. The migration service runs `alembic upgrade head` before application startup. For upgrades, back up first, rebuild web, then run `studio_compose run --rm migrate` before bringing services back up. Stop with `studio_compose stop` to retain volumes.

The Docker image uses CPU OpenCV and NumPy training. Legacy PPO and ROS remain host workflows. A local runs/wheels directory selects offline installation and must contain all Studio dependencies for the target architecture. The default build otherwise downloads Python packages.

## Operate and recover

* Check `/health` for process health and `/ready` for dependencies. Inspect `studio_compose ps` and `studio_compose logs --tail=100 worker scheduler`. Correlate job IDs with JSON job_finished, job_error and vision_error events. Restrict access to logs. Never attach cookies, outbox contents or keys to tickets.
* PostgreSQL owns the job outbox and ledger. Redis handles dispatch, cancellation and heartbeats. Check worker and scheduler health before retrying a job. A partially trained run may be interrupted after restart. Inspect metering before resubmitting.
* Set VIDEO_RETENTION_DAYS before deployment. The hourly scheduler expires archived clips after 30 days by default and removes expired tokens and completed jobs older than a week. Session data, outbox files, audit records and backups require separate retention policies.
* For a consistent backup, quiesce web traffic and drain work. Stop application writers. Run `studio_compose exec -T postgres pg_dump -U studio -Fc studio > runs/studio.dump` under a private umask. Snapshot the stopped studio and MinIO volumes together. Encrypt backups, store them off-host and protect the configuration separately.
* Rehearse restoration under a new project name with empty volumes and matching versions. Restore the file snapshots, start PostgreSQL and run `pg_restore -U studio -d studio --exit-on-error` inside that new database container with the dump on stdin. Use fresh Redis storage. Migrate, then verify readiness, balances, ownership and archived checksums before routing traffic.

## Exposure limits

This is a single-host test stack. MinIO uses a legacy image and internal HTTP. In development the operator outbox writes verification and reset codes to disk. For public hosted operation configure the SMTP adapter (`SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, optional `SMTP_USER`/`SMTP_PASSWORD`, `SMTP_STARTTLS`/`SMTP_SSL`, `MAIL_TRANSPORT=smtp`) through a private secret mount; do not enable outbox fallback in production. Review image support and vulnerabilities, configure TLS and scoped service credentials, test backup recovery and connect monitored alerts. Keep live billing disabled. See [marketplace operations](marketplace.md).

## Analysis worker

The analysis API runs a bounded in-process worker in the Studio web process. Use one web process per analysis volume. The training Redis worker continues to handle game sessions. Analysis evidence is stored in `runs/analysis/<id>` locally or `/data/analysis/<id>` on the Compose studio volume. Set ANALYSIS_DIR in the web process to change the root. Provision a private writable directory outside static content. The current deployment does not replicate these files to MinIO.

A process accepts six outstanding jobs, at most two per owner. Jobs run serially and can be cancelled between integration steps. The worker checks a 180 s wall budget. Inputs are limited to 64 KiB, 128 trials and 120,000 estimated steps across nominal, sensitivity and sampled runs. A single trajectory stops after 50,000 accepted steps. Telemetry uses 360 sampling intervals and an event cap of 512. A restarted process marks unfinished records interrupted when read. Run again from the saved configuration.

The next submission sweeps inactive directories older than seven days. Capacity stops at 256 retained directories. With no submissions the files can remain longer. Account closure prevents authenticated retrieval, while retained evidence and backups follow their own retention schedules. For strict erasure, locate the owner's status records under the private root, quiesce jobs and apply your approved deletion policy to matching evidence and backups. Keep original manifests outside the working volume for tamper detection.

The hosted product requires a verified account for runs and private artifacts, and also gates the CPU-bearing preview and vision-detect routes in cloud mode. Local guests share a single owner. Analysis adds no billing or paid-asset import. The same-origin guard and per-client limits apply to submissions. A private certificate and verification pack are available after completion or from the public validation endpoint for the measurement suite. No API accepts a local SPICE kernel path. Administrators should restrict ingress, set a WebSocket frame limit, cap CPU and disk resources and isolate the loopback bench before hosting. The default Docker image omits optional extras and serves HTML and JSON evidence.

## Enterprise services

For a private workstation follow the [workbench quick start](enterprise.md#start-a-private-evaluation). For the isolated stack above export `SPACEFORGE_ENTERPRISE=1` before building and starting services. Set `CMD_API_KEY=''` for offline tests. The shared non-root Studio image includes identity and signing libraries. Optional analysis adapters and PDF rendering remain host extras. The Docker build excludes host databases, keys, environment files and runtime caches. Inspect build inputs and final layers before distributing a release.

```bash
export SPACEFORGE_ENTERPRISE=1 CMD_API_KEY=''
export SPACEFORGE_REVISION="$(git rev-parse HEAD)"
studio_compose config --quiet
studio_compose build web
studio_compose up -d --no-build --wait --wait-timeout 240
studio_compose exec -T web python -m spaceforge_mvp.product.manage seed
curl -fsS http://127.0.0.1:18080/api/enterprise/status
```

Use a clean checkout for an authoritative revision. Set SPACEFORGE_IMAGE_DIGEST to the verified build digest when available. Keep these identical on web and workers. The campaign runs in the worker and persists state in PostgreSQL. Evidence uses the same private bucket under an enterprise prefix with organization and project IDs. Keep web and worker on identical source and dependency builds. A mismatched manifest blocks replay. Use one web process for personal analysis. The scheduler and worker readiness indicators are Redis heartbeats. Monitor queue age and campaign completion separately.

For signing in Compose, mount the protected operator key into the web service read-only and set ENTERPRISE_SIGNING_KEY_FILE to its container path in a private Compose override. The default stack signs nothing. Supply ENTERPRISE_MFA_KEY and ENTERPRISE_DOMAINS privately as needed. See [security](security.md) and [on-premises installation](onprem.md). Use a separate sandbox for the cloud smoke test. It provisions, closes and removes disposable accounts and workspace payloads. Retained records remain in that sandbox.

## Enterprise recovery drills

Never target a live database with a restore drill. Use an existing SQLite source and a new backup filename. For PostgreSQL the script restores into a temporary, network-isolated container with a preloaded postgres:16-alpine image. Supply a new dump filename. Check that the expected schema revision and audit count match the source at backup time.

```bash
umask 077
drill=$(mktemp -d "$PWD/runs/recovery-XXXXXX")
python3 compliance/readiness.py drill runs/workbench/studio.db "$drill/studio.db"
```

For a Compose source, use Bash with the existing studio_compose function.

```bash
set -o pipefail
studio_compose exec -T postgres pg_dump --no-owner --no-acl -Fc -U studio studio |
  SPACEFORGE_DUMP_STDIN=1 sh compliance/postgres-drill.sh "$drill/studio.dump"
```

Alternatively set PGHOST, PGUSER, PGDATABASE and a protected PGPASSFILE. Run `sh compliance/postgres-drill.sh "$drill/studio.dump"` with a matching local pg_dump client. The drill checks database restoration only. Capture a consistent private object snapshot, files, protected configuration and key versions at the same recovery point. Store encrypted copies in a separate failure domain. Rehearse restoring them under isolated DNS, new credentials and disabled outbound traffic. Check login, cross-tenant denials, campaign status, a signed package, audit heads and a sample video before returning service. Measure recovery time and age of the newest recovered transaction. Agree on targets with the customer.

## Upgrade and rollback

1. Inventory the current image digest, schema, git revision, queued work, active users, broker settings and key versions. Drain active jobs and pause external submissions. Rehearse the change on a copy and retain a verified recovery point.
2. Migrate once with `alembic upgrade head` against the intended database. Revision 002 adds separate enterprise tables and immutability triggers after 001. A repeated upgrade at head is safe. Start matched workers, scheduler and web, verify readiness, then open traffic gradually. Use the seed command only when official marketplace examples are wanted.
3. If verification fails, stop submissions and isolate writers. Roll back to a compatible previously verified image while leaving additive tables intact. Revision 002 rejects destructive downgrade. If schema or data are incompatible, restore the approved pre-upgrade database, volumes, object versions and keys into a separate environment. Reconcile intervening writes and ledger events before cutover. Record the decision and test results.
