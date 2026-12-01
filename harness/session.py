"""The milestone 1 request loop: one full-file completion per request."""

import json
import time

from .errors import ThorError
from .openrouter import Completion, OpenRouterClient
from .workspace import Workspace

SYSTEM_PROMPT = """You write a single runnable Python 3.12 source file for a developer.
Return the ENTIRE updated file, including unchanged code. Return only Python source,
without explanations, markdown fences, patches, or tool calls.
Use only the Python standard library. Include a command-line entry point.
Preserve existing behavior unless the developer requests a change.
The user message contains JSON with the filename, current source (null if new),
previous successful requests, and the current developer request.
"""


class Session:
    def __init__(self, workspace: Workspace, client: OpenRouterClient, max_calls: int = 5):
        self.workspace = workspace
        self.client = client
        self.max_calls = max_calls
        self.calls = 0
        self.requests: list[str] = []

    def change(self, request: str) -> tuple[Completion, float]:
        if self.calls >= self.max_calls:
            raise ThorError("Model-call limit reached.")
        if not request.strip():
            raise ThorError("Request cannot be empty.")
        if len(request.encode("utf-8")) > 16 * 1024:
            raise ThorError("Request exceeds the 16 KiB limit.")
        before = self.workspace.read()
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps({
                "filename": self.workspace.filename,
                "current_source": before.decode("utf-8") if before is not None else None,
                "previous_requests": self.requests,
                "request": request,
            })},
        ]
        self.calls += 1
        started = time.perf_counter()
        completion = self.client.complete(messages)
        self.workspace.replace(completion.code, expected=before)
        self.requests.append(request)
        return completion, time.perf_counter() - started
