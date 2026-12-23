# Security and identity operations

## Deployment boundary

Keep workstation mode on loopback. Use a single trusted HTTPS origin for hosted operation. Configure PUBLIC_ORIGIN with the exact scheme and host, restrict Host and forwarding headers at the ingress, and accept forwarded addresses only from trusted proxies. Studio checks the Origin header when present on mutations and WebSocket handshakes. The server also accepts non-browser requests without Origin. Do not enable permissive credentialed CORS. Restrict access to the operator outbox, admin shell, backup service and database roles.

Use a password manager, private secret mounts and separate identities for web, jobs and backups. Do not commit keys or copy production data to development. Local databases, exports and ZIP files are plaintext. Use encrypted disks and volumes, encrypted object storage, TLS connections and encrypted backups. Verify deletion and snapshot policies for each. The application encrypts enrolled TOTP seeds only. Studio uses bcrypt passwords. Treat verification and reset codes, invited user addresses, logs, captures and exports as sensitive.

The API applies per-client, per-minute request budgets, using Redis when hosted and local memory otherwise. Enterprise mutations and specified exports share 60 requests per minute. Studio authentication has a separate budget of 24. In cloud mode (`SPACEFORGE_CLOUD=1`) verified accounts are required before the CPU-bearing `/api/preview` and `/api/vision/detect` routes; local guest mode keeps its development behavior. Do not put an untrusted client address directly into proxy headers. Apply per-user throttling, body and frame limits, concurrent connection limits and network isolation at ingress. The server caps normal JSON at 64 KiB and verification ZIPs at 8 MiB. LimitBodies also bounds streamed requests. A restrictive CSP covers Studio and the workspace page. Serve all scripts locally. Do not expose arbitrary filesystem paths or the loopback bench through the gateway.

Configure the private mail relay through `SMTP_HOST` and `MAIL_TRANSPORT=smtp` before opening hosted registration or password reset. Codes are sent after the database transaction commits; failed delivery returns HTTP 503 and is never echoed. Keep `MAIL_OUTBOX` and `MAIL_FAILURE_FALLBACK` disabled or private in production. For signed analysis verification packs, mount an Ed25519 private key at `ANALYSIS_SIGNING_KEY_FILE` and distribute the public key separately; otherwise the pack is unsigned and hashes only detect edits.

## Local owner and MFA

Keep a verified local owner separate from federated users. Provision a persistent Fernet key as ENTERPRISE_MFA_KEY in the web service secret store before enrollment. A test shell can generate a temporary key using the following command. Losing it prevents enrolled users from completing the challenge.

```bash
export ENTERPRISE_MFA_KEY="$(python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
```

In **Admin / Settings**, enroll an authenticator, transfer the secret privately and confirm its six-digit code. Use a synchronized clock. Codes are single-use per 30-second step. Each new local Studio session needs confirmation to enter workspaces. The proof lasts up to eight hours and depends on the Studio session. This additional check covers workspace access. Studio login and marketplace operations remain separate. Federated MFA belongs at the identity provider. List and revoke local sessions using the sessions routes.

For break-glass recovery, verify the owner and record incident authorization through a separate channel. An operator with host and database access can run `python3 -m spaceforge_mvp.enterprise.manage recover-owner "$OWNER_EMAIL"` with the correct DATABASE_URL. The command requires a verified local owner. It removes that user's TOTP enrollment, revokes Studio tokens and workspace sessions and keys, and records owner recovery in active memberships. It grants no new role. Reset the password through verified mail, enroll again, review the audit trail and rotate affected credentials.

## Federated login

This implementation accepts signed assertions from a trusted local identity broker. It does not initiate authorization redirects, discover IdP metadata, fetch remote keys or implement every OIDC or SAML binding. The local tests use signed fixtures. Validate the actual provider, clock, revocation process and broker before enabling users.

1. Verify control of the requested domain out of band. For example, issue a per-request random DNS challenge and confirm it independently. Record the proof and expiry. Bind the exact lowercase domain to the workspace ID in the web secret ENTERPRISE_DOMAINS as a JSON object. Restart web. This allowlist is an operator attestation.
2. As owner, save a connection in **Admin / Settings**. Supply protocol `oidc` or `saml`, issuer, audience, domain, public_key, jit and mapping. Use a PEM RSA public key for OIDC or PEM X.509 signing certificate for SAML, at least 2,048 bits. Pin and rotate keys through a trusted channel. Issuer, protocol and domain are immutable. Changing the connection clears outstanding challenges and federated sessions.
3. Under **Projects → Federated sign-in**, request a challenge. A same-browser, single-use nonce lasts 180 seconds. Have the broker obtain a signed assertion bound to that challenge and POST nonce and assertion to `/api/enterprise/v1/{org}/sso/exchange`. Never place a token in a URL. The resulting HTTP-only cookie is organization-specific and lasts one hour.
4. OIDC accepts RS256 ID tokens with a single matching audience, issuer, subject, expiry, recent issue time, nonce, email and a true email_verified claim. SAML accepts a base64-encoded signed 2.0 Assertion with a valid Conditions window, matching Audience, Issuer, NameID, AuthnStatement, email attribute and bearer SubjectConfirmationData. Use the exchange URL as Recipient and challenge as InResponseTo. Both profiles accept groups. An address must match the bound domain and cannot take over a local member.
5. JIT is off by default. If enabled, the first matching group in mapping selects engineer, analyst, auditor or viewer. Unmatched identities get viewer. JIT permissions refresh at login. For immediate suspension deactivate the membership. Provisioned SCIM identities use assigned roles. Treat a change in domain ownership as an incident and revoke affected sessions and keys.

## SCIM Users subset

Use a workspace Bearer key with only the scim scope. Under `/api/enterprise/v1/{org}/scim/v2/Users`, GET lists directory-managed users with one-based startIndex and count up to 200. POST creates a viewer with the following example structure. Replace the example values with broker-managed identities for your verified domain.

```json
{"schemas":["urn:ietf:params:scim:schemas:core:2.0:User"],"userName":"pilot@example.test","externalId":"pilot-17","active":true}
```

Match externalId to the case-sensitive IdP subject or NameID. GET by returned ID to read the resource. PATCH that URL with the following body to deactivate it and revoke sessions and keys. DELETE also deactivates and preserves the identity binding. Reactivation uses the same PATCH with true. This subset excludes Groups, search filters, bulk operations and arbitrary attribute replacement.

```json
{"schemas":["urn:ietf:params:scim:api:messages:2.0:PatchOp"],"Operations":[{"op":"replace","path":"active","value":false}]}
```

## Evidence integrity

Without signing, SHA-256 detects changes only when the expected digest is independently trusted. For origin authentication mount an Ed25519 PKCS#8 PEM private key read-only at ENTERPRISE_SIGNING_KEY_FILE on web. The loader expects an unencrypted PEM inside that protected mount. Distribute the public key separately as a SubjectPublicKeyInfo PEM. Set ENTERPRISE_VERIFY_KEY_FILE on the offline review machine. A configured verifier requires a valid signature. A signed bundle without a trusted key is rejected.

```bash
python3 -m spaceforge_mvp.enterprise.manage verify "$BUNDLE"
```

The verifier reads an allowlisted, uncompressed flat ZIP without extraction. It checks directory bounds, member names, lengths, checksums, manifest and result digests, and the optional signature over the exact checksum list. Match the returned package hash and job ID with the retained record. Keep historical verification keys for older packages. A signature does not establish model validity or signer authority beyond the configured key.

Each workspace chains canonical sorted JSON event fields using SHA-256 and an increasing sequence. The audit endpoint recomputes the entire chain against its stored head before filtering. SQL triggers protect audit, artifact metadata and definition history. A privileged database operator can change the database or its triggers. Preserve heads and signed packages in a separate restricted archive. Restrict access to IP addresses and actor identifiers.

## Disclosure and incident response

Report suspected issues privately to the deployment security contact. Provide UTC time, affected release, request ID and redacted observations. Never send account secrets, actual mission data or raw assertions. The operator must publish a monitored contact before onboarding.

1. Assign an incident lead. Record who observed what, scope, customer impact and uncertainty. Restrict access to the case file.
2. Isolate affected endpoints or jobs, revoke sessions and keys, and preserve a read-only snapshot, audit heads, image digests and access logs. Maintain evidence custody.
3. Assess cross-tenant exposure and affected records. Engage the owner, counsel, privacy lead and export-control officer for notification decisions. Record deadlines and completed notices.
4. Restore a known-good build into an isolated environment, rotate affected secrets, verify evidence and rehearse tenant access and recovery checks before reopening.
5. Document root cause, corrective actions, review owner and due dates. Re-test and retain closure evidence.

For independent security testing agree on scope, approved test identities, disposable data, stop conditions and a reporting channel. Review organization boundaries, role removal, sign-in verification, origin checks, downloads, retention, backup access and incident escalation. Record findings and retest fixes. No independent assessment is claimed.
