# Mission Studio business model

All checkout is disabled or in test mode. The figures below describe proposed prices and modeled costs. No sales or customer demand are implied.

## Business Model Canvas

| Area | Proposal |
|---|---|
| Customers | Independent learners, educators, simulation creators and small studios |
| Value | Reproducible flights with telemetry, visual replay and reusable exercises |
| Channels | Local installation, hosted studio and curated catalog |
| Relationships | Self-service flight school, creator review and operator support |
| Revenue | Fixed-term access, prepaid compute and commission on creator releases |
| Resources | Simulator, detector, private storage, workers and moderation staff |
| Activities | Validate dynamics, run jobs, review releases and reconcile orders |
| Partners | Payment and hosting providers, instructors and rights holders |
| Costs | CPU, optional GPU training, inference tokens, encoding, storage, transfer, payment fees and support |

## Prices and gates

[pricing.json](../spaceforge_mvp/product/pricing.json) stores integer paise. Set PRICING_FILE to an alternate JSON path before startup and restart after edits. Existing orders retain their terms. Durations are prepaid 30 or 365 days with no automatic renewal.

| Plan | INR per 30 / 365 days | Attempts per hosted run | Saved runs | Exports per run | Extra access |
|---|---:|---:|---:|---:|---|
| Free | 0 / 0 | 60 | 3 | 2 | Standard queue |
| Plus | 399 / 3,990 | 180 | 50 | 20 | Priority and HD |
| Studio | 1,299 / 12,990 | 300 | 250 | 100 | Priority, HD and API keys |

Automatic highlights count as exports. Local training follows the spec limits and bypasses cloud metering. A listing's license still governs its use. The commercial plan flag alone confers no rights to third-party content. Education seats, private cohorts, SSO, shared team administration and recurring subscriptions remain proposals.

A pack of 100 credits costs ₹199. A hosted CommandCode request costs 1 credit, each attempt over quota costs 1, a new run over the saved-run allowance costs 10 and an HD upgrade without included HD costs 5. Spending requires consent. The parser charge occurs before the provider call, even if parsing falls back. Archive bytes are recorded at zero credits. The default commission is 2,500 basis points, leaving the creator 75% before other costs. Purchases never change vehicle performance.

## Monthly unit economics

For one ₹399 payment, payment cost at 2% is ₹7.98. Gross contribution equals receipts minus processing and direct costs. Margin divides that contribution by receipts. For marketplace orders subtract creator share too.

**Assumption (unverified)**. These monthly direct costs in INR are sensitivity inputs for a single Plus user. They exclude tax, overhead, refunds and additional Connect fees.

| Scenario | Simulation CPU/GPU | Encoding | Storage and transfer | LLM | Support | Contribution | Margin |
|---|---:|---:|---:|---:|---:|---:|---:|
| Conservative | 140 | 65 | 45 | 20 | 80 | 41.02 | 10.3% |
| Base | 80 | 35 | 20 | 10 | 40 | 206.02 | 51.6% |
| Optimistic | 40 | 15 | 10 | 5 | 20 | 301.02 | 75.4% |

Replace assumptions with measured worker hours × hourly rates, encoding seconds × cost per second, GB-months × storage rate, requests and egress × regional rates, and tickets × handling cost. Convert USD at the invoiced exchange rate.

* [Stripe India](https://stripe.com/in/pricing) lists 2% for India-issued cards. [Razorpay](https://razorpay.com/pricing/) lists 2% plus GST for standard domestic transactions and is a comparison only.
* [CommandCode DeepSeek V4 Flash](https://commandcode.ai/models/deepseek-v4-flash) lists USD 0.15 per million input tokens and USD 0.60 per million output tokens. Multiply each token count by its rate and divide by one million.
* [AWS's replication example](https://aws.amazon.com/blogs/storage/monitor-data-transfer-costs-related-to-amazon-s3-replication/) uses USD 0.023 per GB-month. Reprice against the [regional S3 schedule](https://aws.amazon.com/s3/pricing/) before budgeting. Compose uses MinIO.

## Draft terms for review

Creator agreement template — I control the submitted material, grant distribution under the selected license, accept the displayed commission and authorize reversals for refunds or disputes. I will address rights complaints and supply updates to existing buyers.

Refund policy template — Send the order ID and reason to the operator. Review duplicate charges, unavailable downloads and rights complaints against provider records. A confirmed full refund revokes the grant and reverses the ledger. Keep a record of the decision.

These drafts need legal and tax review. Before live sales determine GST treatment, configure provider tax collection and invoices, establish refund deadlines and reconcile payouts. A sandbox receipt is unsuitable as a tax invoice.
