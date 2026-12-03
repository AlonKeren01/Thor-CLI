"""Direct OpenRouter Chat Completions client using the standard library."""

from dataclasses import dataclass
import json
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import __version__
from .errors import ThorError

ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
KEY_ENDPOINT = "https://openrouter.ai/api/v1/key"
MODELS_ENDPOINT = "https://openrouter.ai/api/v1/models"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class Completion:
    code: str
    model: str
    output_tokens: int | None
    cost: float | None


@dataclass(frozen=True)
class AttemptUsage:
    output_tokens: int | None
    cost: float | None
    model: str | None


class OpenRouterClient:
    def __init__(self, api_key: str, model: str, max_tokens: int = 4096, timeout: float = 60):
        if not api_key.strip():
            raise ThorError("Set OPENROUTER_API_KEY locally before using chat.")
        if not api_key.strip().isascii() or any(character.isspace() for character in api_key.strip()):
            raise ThorError("OPENROUTER_API_KEY contains invalid characters. Check it locally.")
        if not model.strip():
            raise ThorError("Choose an OpenRouter model ID with --model or OPENROUTER_MODEL.")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.:/-]*", model.strip()):
            raise ThorError("Model ID must look like provider/model, for example particle-ai/particle-1:free. Enter your coding request at thor>, after model selection.")
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.usage: list[AttemptUsage] = []

    def complete(self, messages: list[dict[str, str]]) -> Completion:
        data = None
        try:
            data = self._request_json(ENDPOINT, {
                "model": self.model,
                "messages": messages,
                "max_tokens": self.max_tokens,
                "stream": False,
            })
        finally:
            usage = (data.get("usage") or {}) if isinstance(data, dict) else {}
            if not isinstance(usage, dict):
                usage = {}
            tokens, cost = usage.get("completion_tokens"), usage.get("cost")
            self.usage.append(AttemptUsage(
                tokens if type(tokens) is int else None,
                cost if type(cost) in (int, float) else None,
                data.get("model") if isinstance(data, dict) else None,
            ))
        try:
            if not isinstance(data, dict) or data.get("error"):
                raise ValueError
            choice = data["choices"][0]
            if choice.get("error") or choice.get("finish_reason") != "stop":
                raise ThorError("Model did not finish a complete file or patch; file unchanged. Check the output-token limit or choose another model.")
            code = choice["message"]["content"]
            if not isinstance(code, str) or not code.strip():
                raise ValueError
            code = self._source(code)
            usage = data.get("usage") or {}
            tokens = usage.get("completion_tokens")
            cost = usage.get("cost")
            return Completion(
                code=code,
                model=data.get("model") or self.model,
                output_tokens=tokens if type(tokens) is int else None,
                cost=cost if type(cost) in (int, float) else None,
            )
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise ThorError("OpenRouter returned an invalid or empty completion; file unchanged.") from None

    def check_key(self) -> dict:
        """Authenticate with the metadata endpoint; do not request inference."""
        result = self._request_json(KEY_ENDPOINT)
        if not isinstance(result, dict) or not isinstance(result.get("data"), dict) or result.get("error"):
            raise ThorError("OpenRouter returned invalid key-check data.")
        # Never return the key label, account identifiers, or raw response.
        data = result["data"]
        return {field: data.get(field) for field in ("limit_remaining", "usage")}

    def check_network(self) -> None:
        """Check the public catalog without sending a key or asking for inference."""
        result = self._request_json(MODELS_ENDPOINT, authenticated=False)
        if not isinstance(result, dict) or not isinstance(result.get("data"), list):
            raise ThorError("The public API did not return the expected model catalog.")

    def _request_json(self, endpoint: str, payload: dict | None = None, authenticated: bool = True) -> dict:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"Thor-CLI/{__version__}",
            "X-OpenRouter-Title": "Thor CLI",
        }
        if authenticated:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = Request(endpoint, data=body, headers=headers, method="POST" if payload is not None else "GET")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            reasons = {
                400: "The HTTP request was rejected.",
                401: "Authentication failed; check OPENROUTER_API_KEY locally.",
                402: "Insufficient balance. Stop and check the course portal.",
                403: "Access denied for this model or account.",
                404: "Model unavailable; choose another model ID.",
                429: "Rate limit reached at OpenRouter or its provider. No automatic retry was made.",
            }
            reason = reasons.get(exc.code, "Provider unavailable; try another model or retry later.")
            try:
                hint = self._error_hint(exc)
                if hint:
                    reason = f"{reason} {hint}"
                if exc.code == 429:
                    retry_after = exc.headers.get("Retry-After", "") if exc.headers else ""
                    if re.fullmatch(r"[0-9]{1,6}", retry_after):
                        reason += f" Retry-After: wait at least {int(retry_after)} seconds before retrying."
            finally:
                exc.close()
            raise ThorError(f"OpenRouter HTTP {exc.code}: {reason}") from None
        except (TimeoutError, socket.timeout):
            raise ThorError("OpenRouter request timed out. No automatic retry was made.") from None
        except URLError:
            raise ThorError("Cannot reach OpenRouter. Check your network connection.") from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ThorError("OpenRouter response exceeded the size limit; file unchanged.")
        try:
            return json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise ThorError("OpenRouter returned invalid JSON; no file was written.") from None

    def _error_hint(self, error: HTTPError) -> str | None:
        """Prefer fixed hints, then show a bounded, redacted top-level message."""
        try:
            raw = error.read(16 * 1024 + 1)
        except OSError:
            return "The error response could not be read."
        try:
            if len(raw) > 16 * 1024:
                return "The error response exceeded 16 KiB; its body is hidden."
            details = json.loads(raw)["error"]
            message = details.get("message", "")
            if not isinstance(message, str):
                return None
            message = message.lower()
            metadata = details.get("metadata") or {}
            error_type = metadata.get("error_type")
        except (ValueError, TypeError, KeyError, AttributeError):
            # Do not display arbitrary HTML/text: it can echo Authorization.
            text = raw.decode("utf-8", errors="replace").lower()
            if any(term in text for term in ("header too large", "header or cookie too large", "header field too long")):
                return "The server rejected oversized headers. Recopy only the API key, without surrounding text."
            if "cloudflare" in text:
                return "Received a non-JSON Cloudflare response. This is not a normal OpenRouter API error; check network filtering or proxy settings."
            if "proxy" in text:
                return "Received a non-JSON response mentioning a proxy. Check the terminal's proxy or network configuration."
            if not raw:
                return "The server returned an empty error body. Authentication is not verified."
            return "The server did not return the expected JSON error format; body hidden. Run doctor --network to check connectivity."
        # Prefer known categories. metadata.raw is never displayed.
        if any(term in message for term in ("not a valid model", "invalid model", "unknown model", "model not found")):
            return "Unknown model ID. Copy an exact ID from OpenRouter and pass it with --model."
        if "no endpoints" in message:
            return "No provider is available for this model with the current account settings. Choose another model or check routing and privacy settings."
        if error_type == "context_length_exceeded" or "context length" in message:
            return "The request exceeds the model context limit. Reduce the source or --max-tokens."
        if "max_tokens" in message or "max_completion_tokens" in message:
            return "The provider rejected the output-token setting. Check the model limits and adjust --max-tokens."
        if "unsupported parameter" in message or "unsupported parameters" in message:
            return "This model does not support a requested parameter. Choose another model or check its supported parameters."
        if error_type == "invalid_prompt":
            return "The provider rejected the message format or role. Try another model and report the selected model ID."
        original = details.get("message", "")
        if not original.strip():
            return None
        safe = original.replace(self.api_key, "[REDACTED]")
        safe = re.sub(r"(?i)\bBearer\s+\S+", "Bearer [REDACTED]", safe)
        safe = re.sub(r"\bsk-[A-Za-z0-9_-]+", "[REDACTED]", safe)
        safe = " ".join("".join(character for character in safe if character.isprintable() or character.isspace()).split())
        return f"Server message: {safe[:320]}"

    @staticmethod
    def _source(content: str) -> str:
        source = content.strip("\r\n")
        lines = source.splitlines(keepends=True)
        if lines[0].strip().lower() in ("```python", "```py", "```diff", "```patch", "```") and lines[-1].strip() == "```":
            source = "".join(lines[1:-1])
        return source if source.endswith("\n") else source + "\n"
