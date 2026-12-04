"""Read a saved OTLP JSON trace without inference, source edits or network."""

import json
from pathlib import Path

from .errors import ThorError
from .tracing import TraceRecorder


def attributes(span):
    result = {}
    for attribute in span.get("attributes", []):
        value = attribute["value"]
        for kind in ("stringValue", "boolValue", "intValue", "doubleValue"):
            if kind in value:
                item = value[kind]
                if kind == "intValue":
                    item = int(item)
                if kind == "stringValue" and isinstance(item, str) and item.startswith(("{", "[")):
                    try:
                        item = json.loads(item)
                    except ValueError:
                        pass  # Long trace attributes may be explicitly bounded.
                result[attribute["key"]] = item
                break
    return result


def inspect_trace(path: Path):
    try:
        if path.stat().st_size > 32 * 1024 * 1024:
            raise ThorError("Trace exceeds the inspector's 32 MiB limit.")
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        spans = [span for resource in payload["resourceSpans"] for scope in resource["scopeSpans"] for span in scope["spans"]]
        if not spans or any(not isinstance(s, dict) or not isinstance(s.get("name"), str) for s in spans):
            raise ValueError
        decoded = [(span, attributes(span)) for span in spans]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise ThorError("Cannot read a valid saved OTLP JSON trace.") from None
    root, root_attrs = next(((s, a) for s, a in decoded if s["name"] == "thor.agent"), (spans[0], {}))
    models = [(s, a) for s, a in decoded if s["name"] == "openrouter.chat"]
    tools = [(s, a) for s, a in decoded if "gen_ai.tool.name" in a]
    errors = []
    for span, attrs in decoded:
        if span.get("status", {}).get("code") != 2:
            continue
        if span["name"] in ("thor.agent", "thor.turn"):
            continue  # Avoid repeating the same nested exception.
        errors.append({"span": span["name"], "tool": attrs.get("gen_ai.tool.name"),
                       "call_id": attrs.get("gen_ai.tool.call.id"),
                       "message": span.get("status", {}).get("message", "unspecified error")})
    costs = [a.get("thor.reported_cost_usd") for _, a in models]
    tokens = [a.get("gen_ai.usage.completion_tokens") for _, a in models]
    known_costs = [c for c in costs if isinstance(c, (int, float)) and not isinstance(c, bool)]
    known_tokens = [t for t in tokens if type(t) is int]
    searches = [(s, a) for s, a in tools if a["gen_ai.tool.name"] in ("search_text", "semantic_search")]
    positive_delivered = set()
    for _, attrs in models:
        ids = attrs.get("thor.received_positive_search_call_ids", [])
        if isinstance(ids, list):
            positive_delivered.update(str(i) for i in ids)
    suggestions = []
    messages = " ".join(str(e["message"]) for e in errors).lower()
    if "429" in messages or "rate limit" in messages:
        suggestions.append("Provider rate limiting occurred. Preserve this failure; select a different model or wait before a separately budgeted new run.")
    if "patch" in messages:
        suggestions.append("Inspect the failed edit and current source. Prefer make_diff exact-text proposals so the harness builds the patch context.")
    if "required" in messages or "schema" in messages or "arguments" in messages:
        suggestions.append("Check the failed tool's named arguments against its schema; no edit occurs when validation rejects a call.")
    if root_attrs.get("thor.stop_reason") == "model-call limit reached":
        suggestions.append("The call budget was exhausted. This inspector makes no retry or additional model request.")
    try:
        elapsed = (int(root["endTimeUnixNano"]) - int(root["startTimeUnixNano"])) / 1e9
    except (KeyError, TypeError, ValueError):
        elapsed = None
    report = {"trace_id": root.get("traceId"), "models": sorted({a["gen_ai.request.model"] for _, a in models if "gen_ai.request.model" in a}),
              "stop_reason": root_attrs.get("thor.stop_reason", "unavailable"),
              "model_calls": root_attrs.get("thor.model_calls", len(models)),
              "call_limit": root_attrs.get("thor.model_call_limit"), "tool_results": len(tools),
              "edits_applied": root_attrs.get("thor.edits_applied"), "test_verification": root_attrs.get("thor.verification", "unavailable"),
              "elapsed_seconds": elapsed, "search_calls": len(searches),
              "positive_search_results_delivered": len(positive_delivered), "errors": errors,
              "reported_cost_usd": sum(known_costs) if costs and len(known_costs) == len(costs) else None,
              "reported_partial_cost_usd": sum(known_costs) if known_costs else None,
              "output_tokens": sum(known_tokens) if tokens and len(known_tokens) == len(tokens) else None,
              "reported_partial_output_tokens": sum(known_tokens) if known_tokens else None,
              "missing_usage_calls": sum(not (isinstance(c, (int, float)) and not isinstance(c, bool) and type(t) is int)
                                         for c, t in zip(costs, tokens)),
              "suggestions": suggestions, "offline": True}
    return TraceRecorder().redact(report)


def print_inspection(report):
    print(f"Trace: {report['trace_id']}; models: {', '.join(report['models']) or 'unavailable'}")
    print(f"Calls: {report['model_calls']}/{report['call_limit']}; tools: {report['tool_results']}; edits: {report['edits_applied']}")
    print(f"Stopped: {report['stop_reason']}; test verification: {report['test_verification']}")
    print(f"Search calls: {report['search_calls']}; nonempty results delivered: {report['positive_search_results_delivered']}")
    if report["reported_cost_usd"] is None:
        print(f"Total reported cost: unavailable; missing usage on {report['missing_usage_calls']} call(s).")
        if report["reported_partial_cost_usd"] is not None:
            print(f"Known reported subtotal only: ${report['reported_partial_cost_usd']:.8f}; excludes missing usage.")
    else:
        print(f"Total reported cost: ${report['reported_cost_usd']:.8f}")
    print(f"Total output tokens: {report['output_tokens'] if report['output_tokens'] is not None else 'unavailable'}")
    for error in report["errors"][:12]:
        print(f"Error ({error['tool'] or error['span']}, {error['call_id'] or 'no tool ID'}): {error['message']}")
    if len(report["errors"]) > 12:
        print(f"Showing 12 of {len(report['errors'])} errors.")
    for suggestion in report["suggestions"]:
        print(suggestion)
    print("Offline inspection only; no model calls, API requests or source changes.")
