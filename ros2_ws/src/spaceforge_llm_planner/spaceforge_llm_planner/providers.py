"""Provider-neutral offline, OpenAI-compatible, and Gemini adapters."""
from dataclasses import dataclass
import json
import urllib.error
import urllib.request

class ProviderError(RuntimeError):
    """A provider failure that retrying cannot fix (bad request, auth, unknown model)."""


class TransientProviderError(ProviderError):
    """A provider failure worth retrying (timeout, transport, rate limit, server error)."""


def _http_error(name, exc):
    try:
        detail = json.loads(exc.read().decode()).get("error", {}).get("message", "")
    except Exception:
        detail = ""
    cls = TransientProviderError if exc.code == 429 or exc.code >= 500 else ProviderError
    return cls(f"{name} HTTP {exc.code}: {str(detail)[:200]}")


def _urlopen_json(name, request, timeout_s):
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        raise _http_error(name, exc) from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise TransientProviderError(f"{name} transport failure: {type(exc).__name__}") from None
    except json.JSONDecodeError as exc:
        raise ProviderError(f"{name} returned non-JSON: {exc}") from None


@dataclass(frozen=True)
class ProviderResponse:
    raw: object
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    provider: str = "unknown"

class OfflineMockProvider:
    """Deterministic offline backend; never performs network I/O.

    Queued items are either raw payloads (dict/str, billed with the
    constructor's token/cost defaults) or explicit
    ``(payload, input_tokens, output_tokens, cost_usd)`` tuples for exercising
    token/cost-limit paths without a network.
    """

    def __init__(self, responses=None, error=None, input_tokens: int = 0,
                 output_tokens: int = 0, cost_usd: float = 0.0):
        self.responses = list(responses or [])
        self.error = error
        self.calls = 0
        self.default_tokens = (int(input_tokens), int(output_tokens))
        self.default_cost = float(cost_usd)

    def complete(self, prompt, tools, timeout_s, token_limit, cost_limit_usd):
        del prompt, tools, timeout_s, token_limit, cost_limit_usd
        self.calls += 1
        if self.error:
            raise self.error
        if not self.responses:
            raise RuntimeError("offline mock has no response")
        value = self.responses.pop(0)
        if isinstance(value, tuple):
            payload, input_tokens, output_tokens, cost_usd = value
        else:
            payload = value
            input_tokens, output_tokens = self.default_tokens
            cost_usd = self.default_cost
        return ProviderResponse(payload, int(input_tokens), int(output_tokens), float(cost_usd), provider="offline_mock")

def _usage_cost(input_tokens, output_tokens, input_usd_per_1k, output_usd_per_1k):
    """Cost from token usage and the configured per-1k-token prices."""
    return (int(input_tokens) * float(input_usd_per_1k) + int(output_tokens) * float(output_usd_per_1k)) / 1000.0


def _tool_call_payload(message):
    """Extract a JSON payload from an OpenAI-style tool call, if present.

    With tool calling, ``content`` is present but null and the proposal lives
    in ``tool_calls[0].function.arguments`` (a JSON string).
    """
    calls = message.get("tool_calls") or []
    if not calls:
        return None
    function = (calls[0] or {}).get("function", {}) if isinstance(calls[0], dict) else {}
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        try:
            return json.loads(arguments)
        except json.JSONDecodeError:
            return arguments
    return arguments


class OpenAICompatibleProvider:
    """Lazy standard HTTP adapter; construction does not perform network I/O.

    Set ``input_usd_per_1k`` / ``output_usd_per_1k`` to the model's prices so
    the planner's cost limit is enforced on real spend; with the default 0.0
    prices the cost limit cannot trigger and only the token limit applies.
    """
    def __init__(self, endpoint, model, api_key="", input_usd_per_1k=0.0, output_usd_per_1k=0.0):
        self.endpoint = endpoint; self.model = model; self.api_key = api_key
        self.input_usd_per_1k = float(input_usd_per_1k); self.output_usd_per_1k = float(output_usd_per_1k)

    def complete(self, prompt, tools, timeout_s, token_limit, cost_limit_usd):
        body = json.dumps({"model": self.model, "messages": [{"role": "user", "content": prompt}], "tools": tools, "max_tokens": token_limit}).encode()
        request = urllib.request.Request(self.endpoint, data=body, headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + self.api_key} if self.api_key else {})})
        payload = _urlopen_json("openai_compatible", request, timeout_s)
        try:
            message = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"openai_compatible reply has no message: {exc}") from None
        choice = message.get("content")
        if choice is None:
            choice = _tool_call_payload(message)
        usage = payload.get("usage", {})
        input_tokens = int(usage.get("prompt_tokens", 0)); output_tokens = int(usage.get("completion_tokens", 0))
        cost = _usage_cost(input_tokens, output_tokens, self.input_usd_per_1k, self.output_usd_per_1k)
        return ProviderResponse(choice, input_tokens, output_tokens, cost, "openai_compatible")


class GeminiProvider:
    """Google Gemini REST adapter (stdlib only, no extra dependencies).

    Construction performs no network I/O. The API key is sent in the
    ``x-goog-api-key`` header, so it never appears in a URL, trace, log or
    exception. Read it from the environment (GEMINI_API_KEY); never commit it.
    The model name is a constructor argument.
    """

    ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self, api_key="", model="gemini-3.8-flash", input_usd_per_1k=0.0, output_usd_per_1k=0.0):
        self.api_key = api_key
        self.model = model
        self.calls = 0
        self.input_usd_per_1k = float(input_usd_per_1k)
        self.output_usd_per_1k = float(output_usd_per_1k)

    def _url(self):
        return f"{self.ENDPOINT}/{self.model}:generateContent"

    def complete(self, prompt, tools, timeout_s, token_limit, cost_limit_usd):
        declarations = [{"name": t.get("name", ""), "description": t.get("description", "")}
                        for t in (tools or []) if isinstance(t, dict)]
        body = json.dumps({
            "contents": [{"parts": [{"text": str(prompt)}]}],
            "tools": [{"functionDeclarations": declarations}] if declarations else [],
            "generationConfig": {"maxOutputTokens": int(token_limit)},
        }).encode()
        request = urllib.request.Request(
            self._url(), data=body, headers={"Content-Type": "application/json", "x-goog-api-key": self.api_key})
        self.calls += 1
        payload = _urlopen_json("gemini", request, timeout_s)
        candidates = payload.get("candidates", [])
        parts = ((candidates[0].get("content", {}) if candidates else {}).get("parts", []))
        text = "".join(str(part.get("text", "")) for part in parts if isinstance(part, dict))
        usage = payload.get("usageMetadata", {})
        input_tokens = int(usage.get("promptTokenCount", 0))
        output_tokens = int(usage.get("candidatesTokenCount", 0))
        return ProviderResponse(
            text, input_tokens, output_tokens,
            _usage_cost(input_tokens, output_tokens, self.input_usd_per_1k, self.output_usd_per_1k),
            "gemini",
        )
