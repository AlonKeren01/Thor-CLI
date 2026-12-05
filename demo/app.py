"""Add, subtract, or multiply two integers, defaulting to 22 + 11."""

from __future__ import annotations

import argparse
import sys

from operations import (
    LEFT_OPERAND,
    RIGHT_OPERAND,
    compute_difference,
    compute_product,
    compute_quotient,
    compute_result,
)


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
    operation.add_argument(
        "--divide",
        action="store_true",
        help="divide the first operand by the second",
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
    elif args.divide:
        try:
            result = compute_quotient(left, right)
        except ValueError as e:
            parser.error(str(e))
    else:
        result = compute_result(left, right)
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
