"""Redacted local traces and a small OTLP/HTTP JSON exporter for Respan."""

from contextlib import contextmanager
import json
from pathlib import Path
import re
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import __version__
from .errors import ThorError

RESPAN_ENDPOINT = "https://api.respan.ai/api/v2/traces"


class TraceSpan:
    def __init__(self, recorder, name, parent, kind):
        self.recorder = recorder
        self.id = secrets.token_hex(8)
        self.name, self.parent, self.kind = name, parent, kind
        self.start = time.time_ns()
        self.end = self.start
        self.attributes = {}
        self.status = {"code": 1}

    def set(self, key, value):
        if value is not None:
            self.attributes[key] = self.recorder.redact(value)

    def error(self, message):
        self.status = {"code": 2, "message": self.recorder.redact(str(message))[:500]}


class TraceRecorder:
    def __init__(self, known_secrets=()):
        self.trace_id = secrets.token_hex(16)
        self.spans = []
        self.known_secrets = tuple(value for value in known_secrets if value)

    def redact(self, value):
        if isinstance(value, dict):
            return {str(key): ("[REDACTED]" if any(term in str(key).lower() for term in ("api_key", "authorization", "password")) else self.redact(item)) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.redact(item) for item in value]
        if isinstance(value, str):
            for secret in self.known_secrets:
                value = value.replace(secret, "[REDACTED]")
            value = re.sub(r"(?i)\bBearer\s+\S+", "Bearer [REDACTED]", value)
            return re.sub(r"\bsk-[A-Za-z0-9_-]+", "[REDACTED]", value)
        return value

    @contextmanager
    def span(self, name, parent=None, kind=1):
        span = TraceSpan(self, name, parent, kind)
        self.spans.append(span)
        try:
            yield span
        except Exception as error:
            span.error(error)
            raise
        finally:
            span.end = time.time_ns()

    def payload(self):
        def attribute(key, value):
            if isinstance(value, bool):
                encoded = {"boolValue": value}
            elif isinstance(value, int):
                encoded = {"intValue": str(value)}
            elif isinstance(value, float):
                encoded = {"doubleValue": value}
            else:
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                encoded = {"stringValue": text[:16384]}
            return {"key": key, "value": encoded}

        spans = []
        for span in self.spans:
            record = {"traceId": self.trace_id, "spanId": span.id, "name": self.redact(span.name),
                      "kind": span.kind, "flags": 1,
                      "startTimeUnixNano": str(span.start), "endTimeUnixNano": str(span.end),
                      "attributes": [attribute(key, value) for key, value in span.attributes.items()],
                      "status": span.status}
            if span.parent:
                record["parentSpanId"] = span.parent
            spans.append(record)
        return {"resourceSpans": [{"resource": {"attributes": [
            attribute("service.name", "Thor CLI"), attribute("service.version", __version__)
        ]}, "scopeSpans": [{"scope": {"name": "thor.agent", "version": __version__}, "spans": spans}]}]}

    def save(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.trace_id}.json"
        with path.open("x", encoding="utf-8") as output:
            json.dump(self.payload(), output, indent=2, ensure_ascii=False)
            output.write("\n")
        return path

    def export(self, api_key: str, timeout: int = 10) -> None:
        api_key = api_key.strip()
        if not api_key or not api_key.isascii() or any(char.isspace() for char in api_key) or "\x00" in api_key:
            raise ThorError("RESPAN_API_KEY is missing or contains invalid characters; local trace preserved.")
        request = Request(RESPAN_ENDPOINT, data=json.dumps(self.payload()).encode("utf-8"), headers={
            "Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
            "User-Agent": f"Thor-CLI/{__version__}",
        }, method="POST")
        try:
            with urlopen(request, timeout=timeout) as response:
                raw = response.read(65537)
        except HTTPError as error:
            code = error.code
            error.close()
            raise ThorError(f"Respan export failed with HTTP {code}; local trace preserved.") from None
        except (URLError, OSError, TimeoutError):
            raise ThorError("Respan export could not complete; local trace preserved.") from None
        try:
            result = json.loads(raw) if raw else {}
            partial = result.get("partialSuccess") or {}
            if len(raw) > 65536 or int(partial.get("rejectedSpans", 0)):
                raise ValueError
        except (ValueError, AttributeError, TypeError):
            raise ThorError("Respan did not acknowledge the complete trace; local trace preserved.") from None
