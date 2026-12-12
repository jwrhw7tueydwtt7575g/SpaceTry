# SpaceForge llm_planner

A planner that may only propose semantic goals. It has no thrust, torque, acceleration or actuator
API. Every proposal becomes a `mission_ctrl` GoalSpec and is judged by `MissionController`.

- **Schema** (`LLM_PLANNER_CONTRACT.md`): versioned proposals with goals APPROACH, DOCK, INSPECT,
  SAFE_HOLD, RETREAT, ABORT. Unknown fields, actuator fields (force, thrust, command, ...), prompt
  injection markers, contradictory goals and wrong schema versions are rejected, and the planner
  falls back to SAFE_HOLD. The injection check is a keyword list; mission_ctrl, not that list, is
  the actual safety boundary.
- **Providers:** `OfflineMockProvider` (default, no network), `OpenAICompatibleProvider` and
  `GeminiProvider` (stdlib HTTP, constructed lazily). Set the model and per-1k-token prices so the
  cost limit applies to real spend. The Gemini key is read by the caller (for example from
  `GEMINI_API_KEY`) and sent in the `x-goog-api-key` header, never in a URL or trace.
- **Retries:** timeouts, transport failures, HTTP 429 and 5xx (`TransientProviderError`) retry up
  to `max_retries`. Other HTTP errors such as a bad key, and every deterministic failure, go
  straight to SAFE_HOLD.
- **Emergencies:** low fuel or stale telemetry skip the provider entirely.
- **Traces:** every decision records prompt and schema versions, each provider attempt, the raw and
  parsed output, token and cost totals, and mission_ctrl's verdict.

All tests run offline; the live Gemini probe runs only with `SPACEFORGE_GEMINI_API_KEY` set.
