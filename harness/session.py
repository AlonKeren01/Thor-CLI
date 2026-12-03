"""Generate full files or preview and apply single-file unified diffs."""

from collections.abc import Callable
import json
import time

from .errors import PatchDeclined, ThorError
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

DIFF_PROMPT = """You edit an existing runnable Python 3.12 source file.
Return ONLY a Git unified diff, including --- a/<filename>, +++ b/<filename>,
and correctly counted @@ hunks with surrounding context. Do not return the full
source file, explanations, markdown fences, tool calls, renames, or mode changes.
Edit only the filename provided. Preserve behavior except for the requested change.
Use only the Python standard library. The user message contains JSON with the
filename, current source, previous successful requests, and developer request.
"""


class Session:
    def __init__(self, workspace: Workspace, client: OpenRouterClient, max_calls: int = 5,
                 edit_mode: str = "whole", approve: Callable[[str], bool] | None = None):
        if edit_mode not in ("whole", "diff"):
            raise ThorError("Edit mode must be whole or diff.")
        self.workspace = workspace
        self.client = client
        self.max_calls = max_calls
        self.calls = 0
        self.requests: list[str] = []
        self.edit_mode = edit_mode
        self.approve = approve
        self.last_mode = "whole"

    def change(self, request: str) -> tuple[Completion, float]:
        if self.calls >= self.max_calls:
            raise ThorError("Model-call limit reached.")
        if not request.strip():
            raise ThorError("Request cannot be empty.")
        if len(request.encode("utf-8")) > 16 * 1024:
            raise ThorError("Request exceeds the 16 KiB limit.")
        before = self.workspace.read()
        self.last_mode = self.edit_mode if before is not None else "whole"
        if self.last_mode == "diff" and self.approve is None:
            raise ThorError("Diff edits require a preview and approval callback.")
        messages = [
            {"role": "system", "content": DIFF_PROMPT if self.last_mode == "diff" else SYSTEM_PROMPT},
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
        if self.last_mode == "diff":
            if not self.approve(completion.code):
                raise PatchDeclined("Patch declined; file unchanged.")
            self.workspace.apply_diff(completion.code, expected=before)
        else:
            self.workspace.replace(completion.code, expected=before)
        self.requests.append(request)
        return completion, time.perf_counter() - started
