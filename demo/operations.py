"""Pure integer arithmetic used by the calculator CLI."""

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
