"""Validated file, patch, and pinned unittest tools."""

from collections.abc import Callable
import hashlib
import json
import re

from .errors import PatchDeclined, ThorError
from .workspace import Workspace
from .unit_tests import TestSuite
from .project import Project
from .proposals import replacement_diff

SEMANTIC_TOOL_SCHEMA = {"type": "function", "function": {
    "name": "semantic_search", "description": "Search local code embeddings with a natural-language question or code name. Returns distinct functions/short blocks with path, inclusive start_line/end_line, score and full-file SHA-256. Index refreshes automatically; use read_lines to inspect a result before editing.",
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string"}, "top_k": {"type": "integer", "minimum": 1, "maximum": 10}
    }, "required": ["query"], "additionalProperties": False},
}}

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "read_file", "description": "Read a top-level project Python file and its SHA-256. For a missing file returns exists=false and sha256=null, permitting a new-file diff.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"], "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "apply_diff", "description": "Apply a prepared make_diff proposal by proposal_id, or a raw unified diff, to a module already read. Supply exactly one of proposal_id or diff. Both routes preview/validate the diff and automatically run pinned tests. Tests cannot be edited.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "diff": {"type": "string"}, "proposal_id": {"type": "string"},
            "base_sha256": {"type": ["string", "null"]}
        }, "required": ["path", "base_sha256"], "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "make_diff", "description": "Prepare a unified diff without changing a file. Supply exact unique old_text/new_text replacements for a previously read source module. Use small anchors copied from reads; to append, replace the final existing statement with itself plus the new code. Returns a proposal_id for apply_diff; do not rewrite the generated patch manually.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "base_sha256": {"type": "string"},
            "edits": {"type": "array", "minItems": 1, "maxItems": 12,
                      "items": {"type": "object", "properties": {
                          "old_text": {"type": "string"}, "new_text": {"type": "string"}
                      }, "required": ["old_text", "new_text"], "additionalProperties": False}}
        }, "required": ["path", "base_sha256", "edits"], "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "run_tests", "description": "Run the full pinned unittest suite in Docker using the configured timeout. Returns output, counts, failure names and errors, and exit status. Takes no arguments.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "list_files", "description": "List accessible top-level Python source and visible test files. Hidden files, secrets, directories, links, dependencies, caches and generated output are excluded.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "read_lines", "description": "Read an inclusive 1-based range of at most 200 lines. Returns path, numbered lines, total line count and full-file SHA-256 for a later patch.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "start_line": {"type": "integer", "minimum": 1},
            "end_line": {"type": "integer", "minimum": 1}
        }, "required": ["path", "start_line", "end_line"], "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "search_text", "description": "Search a literal string with ripgrep across allowed Python modules and tests. Returns path, 1-based line_number, and matching line for each hit; at most 100 hits, with an explicit truncation flag.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "case_sensitive": {"type": "boolean"}
        }, "required": ["query"], "additionalProperties": False},
    }},
]


class ToolDispatcher:
    def __init__(self, workspace: Workspace, approve: Callable[[str], bool], known_secrets=(),
                 test_suite: TestSuite | None = None, semantic_index=None):
        self.root = workspace.root
        self.workspace = workspace
        self.approve = approve
        self.snapshots = {}
        self.edits_applied = 0
        self.known_secrets = tuple(value for value in known_secrets if value)
        self.project = Project(workspace, self.known_secrets)
        self.test_suite = test_suite or TestSuite(workspace, known_secrets=known_secrets)
        self.last_tests = None
        self.proposals = {}
        self.semantic_index = semantic_index

    def run_tests(self):
        self.last_tests = self.test_suite.run()
        return self.last_tests

    def verification(self):
        if self.last_tests is None:
            return "NOT RUN"
        try:
            source = self.workspace.read()
            self.test_suite.check_unchanged()
            if (source is None or hashlib.sha256(source).hexdigest() != self.last_tests.get("source_sha256")
                    or Project.hashes(self.project.snapshot()) != self.last_tests.get("project_sha256")):
                return "UNVERIFIED"
        except (ThorError, OSError):
            return "UNVERIFIED"
        return self.last_tests["status"]

    def execute(self, name: str, raw_arguments: str) -> dict:
        try:
            schemas = TOOL_SCHEMAS + [SEMANTIC_TOOL_SCHEMA]
            if name not in {item["function"]["name"] for item in schemas}:
                raise ThorError("Unknown tool. Use one of the advertised file, search, patch, or test tools.")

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
            schema = next(item["function"]["parameters"] for item in schemas if item["function"]["name"] == name)
            if not isinstance(args, dict):
                raise ThorError("Tool arguments do not match the required schema.")
            missing = sorted(set(schema.get("required", ())) - set(args))
            if missing:
                raise ThorError("Missing required tool arguments: " + ", ".join(missing) + ". Include these named fields in the next call.")
            if not set(args) <= set(schema["properties"]):
                raise ThorError("Tool arguments contain unsupported fields; use only the advertised schema.")
            for key, value in args.items():
                expected = schema["properties"][key]["type"]
                kinds = expected if isinstance(expected, list) else [expected]
                if not any((kind == "string" and isinstance(value, str)) or (kind == "integer" and type(value) is int)
                           or (kind == "boolean" and type(value) is bool) or (kind == "null" and value is None)
                           or (kind == "array" and isinstance(value, list)) for kind in kinds):
                    raise ThorError("Tool arguments do not match the required schema.")
            if name == "list_files":
                return {"ok": True, "files": list(self.project.snapshot()), "scope": "top-level Python files"}
            if name == "search_text":
                return self.project.search(args["query"], args.get("case_sensitive", True))
            if name == "semantic_search":
                if self.semantic_index is None:
                    raise ThorError("Local embedding search is disabled; set up the index and start agent with --semantic-search.")
                return self.semantic_index.search(args["query"], args.get("top_k", 3))
            if name == "run_tests":
                tests = self.run_tests()
                result = {"ok": tests["status"] == "PASS", "tests": tests}
                if not result["ok"]:
                    result["error"] = tests["reason"]
                return result
            workspace = self.project.file(args["path"])
            if name in ("read_file", "read_lines"):
                source = self.project.read(args["path"])
                if source is None and name == "read_lines":
                    raise ThorError("The requested file does not exist.")
                content = source.decode("utf-8") if source is not None else None
                digest = hashlib.sha256(source).hexdigest() if source is not None else None
                if name == "read_lines":
                    start, end = args["start_line"], args["end_line"]
                    lines = content.splitlines()
                    if start < 1 or end < start or end - start >= 200 or start > len(lines):
                        return {"ok": False, "path": args["path"], "total_lines": len(lines),
                                "error": f"File has {len(lines)} lines. Use an inclusive 1-based range within those lines, with at most 200 lines."}
                    end = min(end, len(lines))
                    self.snapshots[args["path"]] = source
                    return {"ok": True, "path": args["path"], "start_line": start, "end_line": end,
                            "total_lines": len(lines), "sha256": digest,
                            "lines": [{"line_number": number, "line": lines[number - 1]} for number in range(start, end + 1)]}
                self.snapshots[args["path"]] = source
                return {"ok": True, "exists": source is not None, "path": args["path"], "content": content,
                        "sha256": digest, "total_lines": len(content.splitlines()) if content is not None else 0,
                        "ends_with_newline": source.endswith(b"\n") if source is not None else None}
            if args["path"].casefold().startswith("test_"):
                raise ThorError("Unit tests stay unchanged during repair; edit a program module instead.")
            self.test_suite.check_unchanged()
            if args["path"] not in self.snapshots:
                raise ThorError("Read this file with read_file or read_lines before requesting an edit.")
            before = self.snapshots[args["path"]]
            digest = args["base_sha256"]
            if (before is None and digest is not None) or (before is not None and
                    (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest)
                     or hashlib.sha256(before).hexdigest() != digest.lower())):
                raise ThorError("The supplied base_sha256 does not match the file version read.")
            if name == "make_diff":
                if before is None:
                    raise ThorError("make_diff edits existing modules; use a raw creation diff for a missing file.")
                if workspace.read() != before:
                    raise ThorError("Source changed after it was read; read it again before proposing an edit.")
                patch = replacement_diff(args["path"], before, args["edits"])
                if any(secret in patch for secret in self.known_secrets):
                    raise ThorError("Proposal contains a configured credential.")
                if len(self.proposals) >= 64:
                    raise ThorError("This run's 64-proposal limit was reached.")
                proposal_id = f"diff-{len(self.proposals) + 1}"
                self.proposals[proposal_id] = {"path": args["path"], "before": before, "diff": patch}
                return {"ok": True, "proposal_id": proposal_id, "path": args["path"], "base_sha256": digest,
                        "diff": patch, "applied": False, "next": "Call apply_diff with this path, base_sha256 and proposal_id."}
            if ("diff" in args) == ("proposal_id" in args):
                raise ThorError("Supply exactly one of diff or proposal_id.")
            if "proposal_id" in args:
                proposal = self.proposals.get(args["proposal_id"])
                if not proposal or proposal["path"] != args["path"] or proposal["before"] != before:
                    raise ThorError("Unknown proposal or its path/source version no longer matches. Make a new proposal after reading the current file.")
                patch = proposal["diff"]
            else:
                patch = args["diff"]
            if any(secret in patch for secret in self.known_secrets):
                raise ThorError("Patch contains a configured credential and cannot be applied.")
            newline_added = not patch.endswith("\n")
            if newline_added:
                patch += "\n"
            if not self.approve(patch):
                raise PatchDeclined("Patch declined; file unchanged.")
            try:
                workspace.apply_diff(patch, before, recount=True)
            except ThorError as error:
                # Give the model actual EOF context instead of forcing it to
                # guess line numbers or assume blank lines after the last line.
                diagnostic = {"ok": False, "error": str(error), "path": args["path"],
                              "hunk_counts_recounted": True, "patch_final_newline_added": newline_added}
                try:
                    current = self.project.read(args["path"])
                except (ThorError, OSError):
                    return diagnostic
                if current is not None:
                    lines = current.decode("utf-8").splitlines()
                    diagnostic.update(sha256=hashlib.sha256(current).hexdigest(), total_lines=len(lines),
                                      ends_with_newline=current.endswith(b"\n"),
                                      last_lines=[{"line_number": number, "line": lines[number - 1]}
                                                  for number in range(max(1, len(lines) - 9), len(lines) + 1)],
                                      hint="Use exact file context and correct hunk counts. A final newline does not imply an extra blank line after EOF. Reread if the source version changed.")
                    if lines:
                        diagnostic["append_context"] = {
                            "old_start": max(1, len(lines) - 2), "old_count": min(3, len(lines)),
                            "lines": [" " + line for line in lines[-3:]],
                            "hint": "For an EOF append, use these exact context lines. Any new blank lines must start with +, not a space. Git recounts hunk counts."}
                return diagnostic
            self.edits_applied += 1
            self.snapshots.pop(args["path"], None)
            after = workspace.read()
            tests = self.run_tests()
            return {"ok": True, "path": args["path"], "sha256": hashlib.sha256(after).hexdigest(),
                    "syntax_checked": True, "behavior_verified": self.verification() == "PASS", "tests": tests,
                    "hunk_counts_recounted": True, "patch_final_newline_added": newline_added}
        except PatchDeclined as error:
            return {"ok": False, "error": str(error), "declined": True}
        except (ThorError, OSError) as error:
            return {"ok": False, "error": str(error)}
