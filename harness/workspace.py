"""Read and atomically replace one Python file inside an explicit workspace."""

import os
from pathlib import Path
import tempfile

from .errors import ThorError
from .patches import patched_source

MAX_SOURCE_BYTES = 128 * 1024


class Workspace:
    def __init__(self, directory: str, filename: str = "app.py"):
        self.root = Path(directory).resolve()
        if not self.root.is_dir():
            raise ThorError("Workspace must be an existing directory.")
        if Path(__file__).resolve().is_relative_to(self.root):
            raise ThorError("Choose a demo workspace separate from the harness code.")
        # Milestone 1 only supports one top-level source file, chosen by the user.
        if (
            not filename
            or "/" in filename
            or "\\" in filename
            or ":" in filename
            or Path(filename).suffix != ".py"
            or filename.startswith(".")
        ):
            raise ThorError("File must be a top-level Python filename, such as app.py.")
        self.filename = filename
        self.path = self.root / filename

    def read(self) -> bytes | None:
        if self.path.is_symlink() or self.path.is_junction():
            raise ThorError("The source file cannot be a symbolic link or junction.")
        if not self.path.exists():
            return None
        if not self.path.is_file() or self.path.stat().st_nlink > 1:
            raise ThorError("The source must be a regular file without hard links.")
        with self.path.open("rb") as source:
            data = source.read(MAX_SOURCE_BYTES + 1)
        if len(data) > MAX_SOURCE_BYTES:
            raise ThorError("Source file exceeds the 128 KiB milestone 1 limit.")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ThorError("Source file must use UTF-8 encoding.") from exc
        return data

    def replace(self, code: str, expected: bytes | None) -> None:
        data = code.encode("utf-8")
        if not code.strip() or len(data) > MAX_SOURCE_BYTES:
            raise ThorError("Generated source is empty or exceeds 128 KiB; file unchanged.")
        try:
            compile(code, self.filename, "exec")
        except (SyntaxError, ValueError) as exc:
            raise ThorError("Generated Python has invalid syntax; file unchanged.") from exc
        if self.read() != expected:
            raise ThorError("Source changed during generation; file unchanged by Thor.")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.root, suffix=".tmp", delete=False) as output:
                temporary = Path(output.name)
                output.write(data)
            if self.read() != expected:
                raise ThorError("Source changed during generation; file unchanged by Thor.")
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def apply_diff(self, patch: str, expected: bytes | None, recount: bool = False) -> None:
        if self.read() != expected:
            raise ThorError("Source changed since the model read it; file unchanged by Thor.")
        candidate = patched_source(self.filename, expected, patch, recount=recount)
        self.replace(candidate, expected)
