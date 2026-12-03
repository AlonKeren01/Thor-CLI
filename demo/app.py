"""Add, subtract, or multiply two integers, defaulting to 22 + 11."""

from __future__ import annotations

import argparse
import sys

LEFT_OPERAND = 22
RIGHT_OPERAND = 11


def compute_result(left: int = LEFT_OPERAND, right: int = RIGHT_OPERAND) -> int:
    """Return the sum of the two operands."""
    return left + right


def compute_product(left: int = LEFT_OPERAND, right: int = RIGHT_OPERAND) -> int:
    """Return the product of the two operands."""
    return left * right


def compute_difference(left: int = LEFT_OPERAND, right: int = RIGHT_OPERAND) -> int:
    """Return the first operand minus the second."""
    return left - right


def main(argv: list[str] | None = None) -> int:
    """Print the result and return a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument(
        "--multiply",
        action="store_true",
        help="multiply the operands instead of adding them",
    )
    operation.add_argument(
        "--subtract",
        action="store_true",
        help="subtract the second operand from the first",
    )
    parser.add_argument("operands", metavar="N", nargs="*", type=int)
    args = parser.parse_args(argv)
    if len(args.operands) not in (0, 2):
        parser.error("provide exactly two integers or no arguments")
    left, right = args.operands or (LEFT_OPERAND, RIGHT_OPERAND)
    if args.multiply:
        result = compute_product(left, right)
    elif args.subtract:
        result = compute_difference(left, right)
    else:
        result = compute_result(left, right)
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
