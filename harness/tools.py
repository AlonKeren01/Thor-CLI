"""Validated file, patch, and pinned unittest tools."""

from collections.abc import Callable
import hashlib
import json
import re

from .errors import PatchDeclined, ThorError
from .workspace import Workspace
from .unit_tests import TestSuite

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "read_file", "description": "Read an existing top-level Python file in the workspace and get its SHA-256 version.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"], "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "apply_diff", "description": "Apply a Git unified diff (including --- a/filename, +++ b/filename and @@ hunk headers) to the selected program already read. Use its sha256 as base_sha256. Automatically runs the full pinned unittest suite and returns its result. Tests cannot be edited.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "diff": {"type": "string"}, "base_sha256": {"type": "string"}
        }, "required": ["path", "diff", "base_sha256"], "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "run_tests", "description": "Run the full pinned unittest suite in Docker using the configured timeout. Returns output, counts, failure names and errors, and exit status. Takes no arguments.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    }},
]


class ToolDispatcher:
    def __init__(self, workspace: Workspace, approve: Callable[[str], bool], known_secrets=(),
                 test_suite: TestSuite | None = None):
        self.root = workspace.root
        self.workspace = workspace
        self.approve = approve
        self.snapshots = {}
        self.edits_applied = 0
        self.known_secrets = tuple(value for value in known_secrets if value)
        self.test_suite = test_suite or TestSuite(workspace, known_secrets=known_secrets)
        self.last_tests = None

    def run_tests(self):
        self.last_tests = self.test_suite.run()
        return self.last_tests

    def verification(self):
        if self.last_tests is None:
            return "NOT RUN"
        try:
            source = self.workspace.read()
            self.test_suite.check_unchanged()
            if source is None or hashlib.sha256(source).hexdigest() != self.last_tests.get("source_sha256"):
                return "UNVERIFIED"
        except (ThorError, OSError):
            return "UNVERIFIED"
        return self.last_tests["status"]

    def execute(self, name: str, raw_arguments: str) -> dict:
        try:
            if name not in ("read_file", "apply_diff", "run_tests"):
                raise ThorError("Unknown tool. Only read_file, apply_diff, and run_tests are available.")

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
            expected = set() if name == "run_tests" else {"path"} if name == "read_file" else {"path", "diff", "base_sha256"}
            if not isinstance(args, dict) or set(args) != expected or not all(isinstance(value, str) for value in args.values()):
                raise ThorError("Tool arguments do not match the required schema.")
            if name == "run_tests":
                tests = self.run_tests()
                result = {"ok": tests["status"] == "PASS", "tests": tests}
                if not result["ok"]:
                    result["error"] = tests["reason"]
                return result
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
            if args["path"] != self.workspace.filename:
                raise ThorError("Only the selected program source can be edited; unit tests stay unchanged during repair.")
            self.test_suite.check_unchanged()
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
            tests = self.run_tests()
            return {"ok": True, "path": args["path"], "sha256": hashlib.sha256(after).hexdigest(),
                    "syntax_checked": True, "behavior_verified": self.verification() == "PASS", "tests": tests}
        except PatchDeclined as error:
            return {"ok": False, "error": str(error), "declined": True}
        except (ThorError, OSError) as error:
            return {"ok": False, "error": str(error)}
