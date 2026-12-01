"""Minimal runnable program that prints the result of 22 + 11."""

from __future__ import annotations

import sys

LEFT_OPERAND = 22
RIGHT_OPERAND = 11


def compute_result(left: int = LEFT_OPERAND, right: int = RIGHT_OPERAND) -> int:
    """Return the sum of the two operands."""
    return left + right


def main(argv: list[str] | None = None) -> int:
    """Print the result of 22 + 11 and return a process exit code."""
    del argv  # No command-line options are accepted.
    print(compute_result())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
