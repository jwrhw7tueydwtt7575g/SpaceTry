# Private VPC, on-premises and disconnected installation

## Choose a topology

| Installation | Services | Main constraints |
|---|---|---|
| Local workstation | One Python process, private SQLite database and directories | Loopback only. Personal guest data is shared locally. |
| Compose evaluation | Web, worker, scheduler, migration, PostgreSQL, Redis and MinIO | Single host, sandbox credentials and internal HTTP. Use disposable data. |
| Customer VPC or private cluster | [Helm chart](../deploy/spaceforge/Chart.yaml), managed PostgreSQL, Redis, S3-compatible storage and a shared volume | Operator supplies storage, ingress, TLS, identity, backup, monitoring, policy and credentials. |
| Air gap | Same services using internal image registry, DNS, time, trust roots, storage and IdP | Prepare and verify all artifacts before import. Block outbound traffic. |

## Prepare a disconnected bundle

On a connected staging host, review and pin base image digests and build the Studio image for the target CPU architecture. Use a clean source tree and the [isolated Compose setup](deployment.md#isolated-compose-sandbox) to define studio_compose. Resolve any image support or vulnerability findings before distribution. The bundled legacy MinIO tag is an evaluation dependency. A production operator should select and test a supported object store separately.

```bash
export CMD_API_KEY='' SPACEFORGE_ENTERPRISE=1
studio_compose build web
studio_compose pull postgres redis minio
umask 077
bundle=$(mktemp -d "$PWD/runs/offline-XXXXXX")
docker image save -o "$bundle/images.tar" spaceforge-studio:local postgres:16-alpine redis:7-alpine bitnamilegacy/minio:2024.12.18
cp docker-compose.yml "$bundle/"
cp -R deploy compliance docs "$bundle/"
(cd "$bundle" && find . -type f ! -name sha256sums.txt -print0 | sort -z | xargs -0 sha256sum > sha256sums.txt)
```

Authenticate the checksum list using an independently trusted release process. Transfer the approved archive and its provenance through the authorized import channel. Do not transfer staging credentials, user data or the developer's .env. Include the reviewed source release separately if operator scripts, example clients or test sources are needed. For an offline rebuild, preload the matching Python base image and prepare complete platform-specific wheels under runs/wheels and runs/enterprise-wheels. Test with external networking blocked. The prebuilt image avoids a target-side package installation.

Inside the imported directory, verify the trusted checksum list and load the images.

```bash
sha256sum -c sha256sums.txt
docker image load -i images.tar
```

Create a new private configuration on the target as in the Compose guide. Define the studio_compose function there. Keep CMD_API_KEY, GitHub login and Stripe credentials empty. Choose PAYMENT_MODE=disabled for non-test use. Set SPACEFORGE_ENTERPRISE=1 and the exact PUBLIC_ORIGIN. Use `studio_compose up -d --no-build --pull never --wait --wait-timeout 240`. Verify migration completion and service health, then seed only if required. For an internal registry, import the images under reviewed internal names, preserve digest mappings and configure the deployment to use the approved immutable image.

## Cluster deployment

Use a dedicated namespace. Provision a PostgreSQL database with migration rights, an isolated Redis endpoint and an S3-compatible bucket. Give the runtime only the permissions required for that bucket. Configure private DNS, trusted CAs, TLS and egress restrictions. Supply a ReadWriteMany storage class that supports UID and GID 10101 and a private backup path. The chart uses a read-only root filesystem, a temporary scratch volume, resource limits, a shared data claim, single web and scheduler deployments, bounded workers and a versioned migration Job. The application checks the schema before starting. Keep a single worker for initial validation.

Create the named runtime Secret through your secret-management system. Keys are DATABASE_URL using the postgresql+psycopg driver, REDIS_URL, S3_ENDPOINT as host and optional port without scheme, S3_ACCESS_KEY and S3_SECRET_KEY. The chart uses secure object transport by default. Optional web-only keys are ENTERPRISE_MFA_KEY, ENTERPRISE_DOMAINS and CMD_API_KEY. Leave the last absent for offline use. For signing, set signingSecret to a separate Secret containing signing.pem. Never put raw credentials in a Helm values file or command line.

Set STUDIO_ORIGIN to the HTTPS origin without a path or trailing slash and STUDIO_IMAGE to the verified internal image reference including digest. Set STUDIO_NAMESPACE to the intended private namespace and select the cluster context explicitly. Validate output and admission policies before installation.

```bash
helm lint deploy/spaceforge
helm template studio deploy/spaceforge --set-string origin="$STUDIO_ORIGIN" --set-string image="$STUDIO_IMAGE"
helm upgrade --install studio deploy/spaceforge --namespace "$STUDIO_NAMESPACE" \
  --set-string origin="$STUDIO_ORIGIN" --set-string image="$STUDIO_IMAGE" \
  --wait --wait-for-jobs --timeout 10m
```

The chart expects an operator-managed ingress routing to studio-sf on port 8000. Terminate TLS, preserve Host, enable same-origin WebSockets, restrict forwarded headers, and limit HTTP and WebSocket bodies. Expose only the intended application origin. Do not expose databases, the object store console or administrative mail. Use HTTP /health for liveness and /ready for dependencies. Check worker and scheduler heartbeats and a real disposable campaign. If seeding official content is appropriate, run `python -m spaceforge_mvp.product.manage seed` in the web container.

## Acceptance before handover

1. Allowlist only approved internal dependencies. Configure a local broker using the [signed assertion profile](security.md#federated-login), verify domain ownership independently and keep a protected local owner. Ensure clocks remain synchronized.
2. Verify offline parsing with no key, local scripts, job cancellation, tenant denial, audit integrity, evidence signature validation on an independent machine and package expiry. Review actual egress logs. No online license service is needed.
3. Exercise [backup and rollback](deployment.md#upgrade-and-rollback), sample restored files and document the operator's service objectives. Complete the [control review](compliance_mapping.md). Retain evidence with the exact build identity. Rendering a Helm chart alone cannot establish cluster readiness.
