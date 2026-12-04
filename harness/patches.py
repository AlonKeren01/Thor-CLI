"""Validate a single-file unified diff with Git in a disposable directory."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

from .errors import ThorError


def patched_source(filename: str, original: bytes | None, patch: str, recount: bool = False) -> str:
    if len(patch.encode("utf-8")) > 512 * 1024:
        raise ThorError("Patch exceeds 512 KiB; file unchanged.")
    lines = patch.splitlines()
    forbidden = ("old mode ", "new mode ", "deleted file mode ",
                 "rename from ", "rename to ", "copy from ", "copy to ",
                 "GIT binary patch", "Binary files ")
    if any(line.startswith(forbidden) for line in lines):
        raise ThorError("Only text edits to the selected source file are supported; file unchanged.")
    if any(line.startswith("new file mode ") and (original is not None or line != "new file mode 100644") for line in lines):
        raise ThorError("Only ordinary Python file creation is supported; file unchanged.")
    headers = None
    for index, line in enumerate(lines):
        if line.startswith("@@"):
            break
        if line.startswith("--- ") and index + 1 < len(lines) and lines[index + 1].startswith("+++ "):
            headers = [item[4:].split("\t", 1)[0] for item in lines[index:index + 2]]
            try:
                headers = [shlex.split(item)[0] if item.startswith('"') else item for item in headers]
            except (ValueError, IndexError):
                raise ThorError("Invalid patch paths; file unchanged.") from None
            break
    if original is None and headers == ["/dev/null", f"b/{filename}"]:
        strip = "-p1"
    elif original is None:
        raise ThorError("A new file patch must use --- /dev/null and +++ b/filename.")
    elif headers == [f"a/{filename}", f"b/{filename}"]:
        strip = "-p1"
    elif headers == [filename, filename]:
        strip = "-p0"
    else:
        raise ThorError("Patch must edit only the selected filename; file unchanged.")
    git = shutil.which("git")
    if not git:
        raise ThorError("Git is required to validate unified diffs.")
    data = patch.encode("utf-8")
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    with tempfile.TemporaryDirectory(prefix="thor-patch-") as folder:
        target = Path(folder, filename)
        if original is not None:
            target.write_bytes(original)

        def run(*options: str) -> bytes:
            try:
                result = subprocess.run(
                    [git, "-c", "core.autocrlf=false", "-c", "core.eol=lf",
                     "apply", strip, "--whitespace=nowarn", *(["--recount"] if recount else []), *options, "-"],
                    cwd=folder, input=data, capture_output=True, timeout=10,
                    env=environment, check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                raise ThorError("Git patch validation could not run; file unchanged.") from None
            if result.returncode:
                reason = result.stderr.decode("utf-8", errors="replace").strip()[:500]
                raise ThorError(f"Patch rejected by Git: {reason}; file unchanged.")
            return result.stdout

        entries = [entry for entry in run("--numstat", "-z").split(b"\0") if entry]
        if len(entries) != 1 or entries[0].split(b"\t", 2)[-1] != filename.encode("utf-8"):
            raise ThorError("Patch touches an unexpected path or multiple files; file unchanged.")
        if entries[0].startswith(b"-\t"):
            raise ThorError("Binary patches are unsupported; file unchanged.")
        run("--check")
        run()
        if target.is_symlink() or not target.is_file() or set(Path(folder).iterdir()) != {target}:
            raise ThorError("Patch changed the file layout; file unchanged.")
        try:
            return target.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise ThorError("Patched source must be UTF-8; file unchanged.") from None
