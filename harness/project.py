"""One consistent inventory for a flat, multi-module Python demo workspace."""

import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import json
import fnmatch
import re
import os

from .errors import ThorError
from .workspace import Workspace

MAX_FILES = 200
MAX_PROJECT_BYTES = 2 * 1024 * 1024
MAX_HITS = 100
RESERVED = {"__thor_unittest__.py", "__thor_main__.py", "secrets.py", "secret.py", "credentials.py"}
GENERATED_NAMES = ("generated_*.py", "*_generated.py", "*_pb2.py", "*_pb2_grpc.py")
LOCAL_RG = Path(__file__).resolve().parent.parent / ".local" / "tools" / ("rg.exe" if os.name == "nt" else "rg")


def find_ripgrep() -> str | None:
    """Prefer PATH, then the operator-owned ignored local tools directory."""
    found = shutil.which("rg")
    if found:
        return found
    if LOCAL_RG.is_file() and not LOCAL_RG.is_symlink() and not LOCAL_RG.is_junction():
        return str(LOCAL_RG)
    return None


def check_ripgrep() -> str:
    executable = find_ripgrep()
    if not executable:
        raise ThorError("Text search requires ripgrep (rg). Install it on PATH or place it in .local/tools/; run python -m harness doctor --tools before another model run.")
    try:
        result = subprocess.run([executable, "--version"], capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise ThorError("ripgrep could not start; no model call is needed to fix this local dependency.") from None
    if result.returncode or not result.stdout.lower().startswith(b"ripgrep "):
        raise ThorError("The configured ripgrep executable failed its version check.")
    return executable


class ExcludedFile(ThorError):
    """A file intentionally omitted from every model-facing inventory."""


class Project:
    """Expose only ordinary top-level Python files, never directories or secrets."""

    def __init__(self, workspace: Workspace, known_secrets=()):
        self.root = workspace.root
        self.known_secrets = tuple(value for value in known_secrets if value)

    def file(self, path: str) -> Workspace:
        file = Workspace(str(self.root), path)
        stem = Path(path).stem.casefold()
        devices = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
        if (path.casefold() in RESERVED or any(fnmatch.fnmatchcase(path.casefold(), pattern) for pattern in GENERATED_NAMES)
                or path.casefold().startswith(("secret_", "secrets_", "credentials_"))):
            raise ExcludedFile("File is excluded from the project inventory.")
        if stem in devices or not Path(path).stem.isidentifier():
            raise ThorError("File is excluded or is not an importable Python module.")
        # Keep actual on-disk spelling as the version key, also on Windows.
        for candidate in self.root.iterdir():
            if candidate.name.casefold() == path.casefold() and candidate.name != path:
                raise ThorError("Use the exact filename spelling returned by list_files.")
        return file

    def read(self, path: str) -> bytes | None:
        data = self.file(path).read()
        if data is not None and any(secret.encode() in data for secret in self.known_secrets):
            raise ExcludedFile("File contains a configured credential and is excluded.")
        if data is not None:
            text = data.decode("utf-8")
            if (re.search(r"\bsk-(?:or-v1-)?[A-Za-z0-9_-]{12,}", text)
                    or re.search(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----", text)):
                raise ExcludedFile("File contains credential material and is excluded.")
            header = text[:4096]
            if re.search(r"(?im)^#.*(?:generated.*do not edit|do not edit.*generated|automatically generated|auto-generated)", header):
                raise ExcludedFile("Generated source is excluded from the project inventory.")
        return data

    def snapshot(self) -> dict[str, bytes]:
        files = {}
        size = 0
        for path in sorted(self.root.iterdir()):
            # No directory is entered: Git data, hidden folders, dependencies,
            # generated output, and caches cannot enter this stage's inventory.
            if path.suffix != ".py" or path.name.startswith("."):
                continue
            if path.is_symlink() or path.is_junction() or not path.is_file() or path.stat().st_nlink > 1:
                continue
            try:
                data = self.read(path.name)
            except ExcludedFile:
                continue
            if data is None:
                raise ThorError("Project changed while reading its inventory; try again.")
            files[path.name] = data
            size += len(data)
            if len(files) > MAX_FILES or size > MAX_PROJECT_BYTES:
                raise ThorError("Project exceeds the limit of 200 Python files or 2 MiB.")
        return files

    @staticmethod
    def hashes(files: dict[str, bytes]) -> dict[str, str]:
        return {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}

    def search(self, query: str, case_sensitive: bool = True) -> dict:
        if not query or len(query.encode("utf-8")) > 256 or "\n" in query or "\r" in query or "\x00" in query:
            raise ThorError("Search query must be one nonempty line of at most 256 UTF-8 bytes.")
        files = self.snapshot()
        if not files:
            return {"ok": True, "query": query, "hits": [], "truncated": False, "backend": "ripgrep"}
        executable = check_ripgrep()
        # Search reviewed byte snapshots rather than allowing rg to traverse the
        # actual workspace or read newly introduced links/private files.
        with tempfile.TemporaryDirectory(prefix="thor-search-") as folder:
            for name, data in files.items():
                Path(folder, name).write_bytes(data)
            command = [executable, "--no-config", "--json", "--fixed-strings", "--line-number",
                       "--case-sensitive" if case_sensitive else "--ignore-case", "--", query, *files]
            try:
                result = subprocess.run(command, cwd=folder, capture_output=True, timeout=10, check=False)
            except (OSError, subprocess.TimeoutExpired):
                raise ThorError("Text search could not run or exceeded its 10-second timeout.") from None
        if result.returncode not in (0, 1):
            raise ThorError("ripgrep could not search the staged source files.")
        hits = []
        try:
            for line in result.stdout.splitlines():
                event = json.loads(line)
                if event["type"] != "match":
                    continue
                data = event["data"]
                path = data["path"]["text"]
                if path not in files:
                    raise ValueError
                hits.append({"path": path, "line_number": data["line_number"],
                             "line": data["lines"]["text"].rstrip("\r\n"),
                             "sha256": hashlib.sha256(files[path]).hexdigest()})
        except (ValueError, TypeError, KeyError):
            raise ThorError("ripgrep returned an invalid search response.") from None
        hits.sort(key=lambda hit: (hit["path"], hit["line_number"]))
        result = {"ok": True, "query": query, "case_sensitive": case_sensitive,
                  "hits": hits[:MAX_HITS], "truncated": len(hits) > MAX_HITS, "backend": "ripgrep"}
        if not hits:
            result["hint"] = "Search is literal. Retry a shorter term, or separate queries for alternatives; | does not mean OR."
        return result
