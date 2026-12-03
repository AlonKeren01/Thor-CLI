"""The two native model tools allowed in milestone 3."""

from collections.abc import Callable
import hashlib
import json
import re

from .errors import PatchDeclined, ThorError
from .workspace import Workspace

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "read_file", "description": "Read an existing top-level Python file in the workspace and get its SHA-256 version.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"], "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "apply_diff", "description": "Preview and atomically apply a unified diff to a Python file already read with read_file. Use the returned sha256 as base_sha256.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "diff": {"type": "string"}, "base_sha256": {"type": "string"}
        }, "required": ["path", "diff", "base_sha256"], "additionalProperties": False},
    }},
]


class ToolDispatcher:
    def __init__(self, workspace: Workspace, approve: Callable[[str], bool], known_secrets=()):
        self.root = workspace.root
        self.approve = approve
        self.snapshots = {}
        self.edits_applied = 0
        self.known_secrets = tuple(value for value in known_secrets if value)

    def execute(self, name: str, raw_arguments: str) -> dict:
        try:
            if name not in ("read_file", "apply_diff"):
                raise ThorError("Unknown tool. Only read_file and apply_diff are available.")

            def unique_object(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError
                    result[key] = value
                return result

            try:
                args = json.loads(raw_arguments, object_pairs_hook=unique_object)
            except (ValueError, TypeError):
                raise ThorError("Tool arguments must be a valid JSON object without duplicate keys.") from None
            expected = {"path"} if name == "read_file" else {"path", "diff", "base_sha256"}
            if not isinstance(args, dict) or set(args) != expected or not all(isinstance(value, str) for value in args.values()):
                raise ThorError("Tool arguments do not match the required schema.")
            workspace = Workspace(str(self.root), args["path"])
            if name == "read_file":
                source = workspace.read()
                if source is None:
                    raise ThorError("The requested file does not exist.")
                content = source.decode("utf-8")
                if any(secret in content for secret in self.known_secrets):
                    raise ThorError("File contains a configured credential and cannot be sent to the model.")
                self.snapshots[args["path"]] = source
                return {"ok": True, "path": args["path"], "content": content,
                        "sha256": hashlib.sha256(source).hexdigest()}
            if args["path"] not in self.snapshots:
                raise ThorError("Read this file with read_file before requesting an edit.")
            if any(secret in args["diff"] for secret in self.known_secrets):
                raise ThorError("Patch contains a configured credential and cannot be applied.")
            before = self.snapshots[args["path"]]
            if (not re.fullmatch(r"[0-9a-fA-F]{64}", args["base_sha256"])
                    or hashlib.sha256(before).hexdigest() != args["base_sha256"].lower()):
                raise ThorError("The supplied base_sha256 does not match the file version read.")
            if not self.approve(args["diff"]):
                raise PatchDeclined("Patch declined; file unchanged.")
            workspace.apply_diff(args["diff"], before)
            self.edits_applied += 1
            self.snapshots.pop(args["path"], None)
            after = workspace.read()
            return {"ok": True, "path": args["path"], "sha256": hashlib.sha256(after).hexdigest(),
                    "syntax_checked": True, "behavior_verified": False}
        except PatchDeclined as error:
            return {"ok": False, "error": str(error), "declined": True}
        except (ThorError, OSError) as error:
            return {"ok": False, "error": str(error)}
