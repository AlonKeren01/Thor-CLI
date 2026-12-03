"""Load local OpenRouter settings without evaluating shell expressions."""

from collections.abc import MutableMapping
import os
from pathlib import Path

from .errors import ThorError

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
ALLOWED_SETTINGS = {"OPENROUTER_API_KEY", "OPENROUTER_MODEL", "RESPAN_API_KEY"}
MAX_ENV_BYTES = 64 * 1024


def load_local_env(path: Path | None = None, environ: MutableMapping[str, str] | None = None) -> None:
    """Load literal KEY=value settings; existing environment values take priority."""
    destination = os.environ if environ is None else environ
    settings_path = ENV_FILE if path is None else path
    try:
        with settings_path.open("rb") as source:
            raw = source.read(MAX_ENV_BYTES + 1)
    except FileNotFoundError:
        return
    except OSError:
        raise ThorError("Cannot read the local .env file. Check its permissions.") from None
    if len(raw) > MAX_ENV_BYTES:
        raise ThorError("Local .env exceeds the 64 KiB size limit.")
    try:
        contents = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ThorError("Local .env must use UTF-8 encoding.") from None

    updates = {}
    for number, line in enumerate(contents.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        name = name.strip()
        if name not in ALLOWED_SETTINGS or name in destination:
            continue
        if not separator:
            raise ThorError(f"Invalid .env setting on line {number}: expected KEY=value.")
        value = value.strip()
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise ThorError(f"Unclosed quote in .env on line {number}; value hidden.")
            value = value[1:-1]
        if "\x00" in value:
            raise ThorError(f"Invalid character in .env on line {number}; value hidden.")
        updates[name] = value
    # A malformed file never leaves partially loaded settings behind.
    destination.update(updates)
