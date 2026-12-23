# Marketplace and flight school

Open **Explore** and create an account under **Account**. On a private development machine retrieve your own verification code with the command below. For Compose, prefix it with `studio_compose exec web` and use `python` inside the container. Treat the result as a password.

```bash
python3 -m spaceforge_mvp.product.manage mail pilot@example.test
```

Verify and sign in. Choose a campaign mission and fly its fixed settings. Progress and leaderboard scores depend on a server-owned run. Changing the exercise can disqualify the attempt. Personal flights remain available separately.

## Publish and moderate

1. In **Create**, submit a public biography and accept the creator terms. Use material you own or have permission to distribute. Exclude private data, executable content, misleading claims and unlicensed artwork.
2. Author a mission, cosmetic avatar configuration, challenge or scenario pack. Check the preview, effective license and INR price. The API uses integer paise. A pack accepts two to six validated specs. Cosmetic designs leave thrust and mass unchanged.
3. Submit for review. A separate operator can promote a verified moderator account to administrator with `python3 -m spaceforge_mvp.product.manage admin operator@example.test`. Limit this command to trusted operators.
4. In **Admin**, inspect the preview, provenance, rights and feasibility. Approve or reject with a reason. Feature only approved releases. A revision uses the original listing ID in the previous field and retains the kind and license. Existing grants follow the listing. Takedown or withdrawal removes a listing from public browse/detail pages and stops new sales, but an existing paid entitlement remains usable by the buyer (and visible in their library) until a refund or dispute reverses it; owners retain access to their own submissions.
5. For infringement reports, record the listing, disputed work, evidence, contact details and claimed rights through the report route. Restrict access to the complaint. Preserve the audit trail, review the claim, take down when appropriate and provide a channel for appeal. Escalate formal legal notices to counsel.

## Test a purchase

Use the [sandbox](deployment.md) with a different buyer. Choose the approved item, inspect the server quote, confirm the test checkout and open **Library**. A signed event fulfills the order. Reloading the return page cannot grant access. Review the receipt and verify access again after an administrator refunds the order. Refunds cannot erase files already downloaded.

For Stripe testing set PAYMENT_MODE=stripe-test with a test secret and matching STRIPE_WEBHOOK_SECRET. Route test events to /api/billing/webhook. Use `python3 -m spaceforge_mvp.product.manage connect creator@example.test --account "$STRIPE_TEST_ACCOUNT"` only after verifying the creator's connected test account. Keep bank information with the provider. See [pricing and draft terms](business_model.md).

## API map

All paths below start with /api. Use a verified same-origin session for protected operations. Fetch the current account from GET /me. Studio API keys are issued by POST /me/key.

| Operation | Routes |
|---|---|
| Identity | POST /auth/register, /auth/verify, /auth/login, /auth/logout, /auth/forgot, /auth/reset |
| Progress | GET /campaign, /leaderboard and POST /sessions/{id}/claim |
| Releases | POST /creator and /listings, GET /listings and /listings/{id} |
| Access | GET /library and /listings/{id}/asset, POST /listings/{id}/reviews and /listings/{id}/report |
| Billing | POST /billing/checkout with item and optional coupon, GET /billing/receipt/{id}, POST /billing/refund |
| Moderation | GET /admin, POST /admin/listings/{id}, /admin/role and /admin/coupons |

Download account records with GET /api/me/export. The export covers profile, progress, orders and order items, entitlements, subscriptions, credits, credit ledger, usage events, payouts, listings and versions, videos, achievements, followers, moderation reports and the account's audit records, excluding password and token secrets. Save videos separately. To close your own account, stop training, check your ID in GET /api/me, then POST /api/me/delete with JSON containing your id. This removes the profile, progress, tokens, runs, videos, reviews, achievements, claims, leaderboard entries, friendships, teams, moderation reports and creator profile, withdraws listings and queues cloud file removal. Financial, entitlement, payout, credit and audit records are retained under the operator's legal retention policy using only the pseudonymous random account ID (no email or password); the export includes this retention note. Closure is irreversible.

Verification and reset codes are delivered through the outbox for local development by default. Set `SMTP_HOST`, `SMTP_FROM`, optional SMTP credentials and `MAIL_TRANSPORT=smtp` for an approved private mail relay; `MAIL_FAILURE_FALLBACK=1` can retain local outbox fallback for a controlled test environment. Delivery errors return HTTP 503 rather than exposing a code in a response.
