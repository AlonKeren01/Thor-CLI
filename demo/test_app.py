"""Visible calculator tests. Keep these unchanged while repairing the program."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import unittest

import app


class CalculatorTests(unittest.TestCase):
    def output(self, args):
        output = StringIO()
        with redirect_stdout(output):
            code = app.main(args)
        self.assertEqual(code, 0)
        return output.getvalue()

    def test_default_addition(self):
        self.assertEqual(self.output([]), "33\n")

    def test_addition(self):
        self.assertEqual(self.output(["9", "4"]), "13\n")

    def test_multiplication(self):
        self.assertEqual(self.output(["9", "4", "--multiply"]), "36\n")

    def test_subtraction(self):
        self.assertEqual(self.output(["9", "4", "--subtract"]), "5\n")

    def test_negative_subtraction(self):
        self.assertEqual(self.output(["-3", "8", "--subtract"]), "-11\n")

    def test_zero_multiplication(self):
        self.assertEqual(self.output(["0", "8", "--multiply"]), "0\n")

    def test_default_multiplication(self):
        self.assertEqual(self.output(["--multiply"]), "242\n")

    def test_default_subtraction(self):
        self.assertEqual(self.output(["--subtract"]), "11\n")

    def assert_argument_error(self, args):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            app.main(args)
        self.assertEqual(error.exception.code, 2)

    def test_one_operand_is_rejected(self):
        self.assert_argument_error(["9"])

    def test_three_operands_are_rejected(self):
        self.assert_argument_error(["1", "2", "3"])

    def test_non_integer_is_rejected(self):
        self.assert_argument_error(["x", "2"])

    def test_conflicting_operations_are_rejected(self):
        self.assert_argument_error(["9", "4", "--multiply", "--subtract"])


if __name__ == "__main__":
    unittest.main()
