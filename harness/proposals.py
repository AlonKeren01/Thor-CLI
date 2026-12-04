"""Construct unified diffs from exact model-proposed text replacements."""

import difflib

from .errors import ThorError
from .workspace import MAX_SOURCE_BYTES


def replacement_diff(filename: str, original: bytes, edits: list) -> str:
    if not edits or len(edits) > 12:
        raise ThorError("Supply between one and twelve exact text replacements.")
    source = original.decode("utf-8")
    candidate = source
    for index, edit in enumerate(edits, 1):
        if (not isinstance(edit, dict) or set(edit) != {"old_text", "new_text"}
                or not all(isinstance(value, str) for value in edit.values())):
            raise ThorError("Each edit needs exactly old_text and new_text strings.")
        old, new = edit["old_text"], edit["new_text"]
        if not old:
            raise ThorError("old_text must be a nonempty unique anchor. To append, replace the last existing statement with itself plus new code.")
        count = candidate.count(old)
        if count != 1:
            raise ThorError(f"Edit {index}: old_text matches {count} times; copy a unique exact anchor from a read result, preserving whitespace.")
        candidate = candidate.replace(old, new, 1)
    if candidate == source:
        raise ThorError("The proposed edits make no change.")
    if not candidate.strip() or len(candidate.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ThorError("Proposed source is empty or exceeds 128 KiB.")
    try:
        compile(candidate, filename, "exec")
    except (SyntaxError, ValueError) as error:
        line = getattr(error, "lineno", None)
        raise ThorError(f"Proposed code has invalid Python syntax near line {line}; correct the replacement text.") from None
    parts = []
    for line in difflib.unified_diff(source.splitlines(True), candidate.splitlines(True),
                                     fromfile=f"a/{filename}", tofile=f"b/{filename}"):
        if line.endswith("\n"):
            parts.append(line)
        else:
            parts.extend((line + "\n", "\\ No newline at end of file\n"))
    return "".join(parts)
