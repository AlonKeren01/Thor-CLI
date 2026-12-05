"""Visible feature specification, copied into the isolated demo as a test file.

Run only with the calculator in Docker, not as part of the harness's offline suite.
"""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import unittest

import app
import operations


class IntegerDivisionTests(unittest.TestCase):
    def output(self, args):
        output = StringIO()
        with redirect_stdout(output):
            status = app.main(args)
        self.assertEqual(status, 0)
        return output.getvalue()

    def test_reusable_arithmetic(self):
        self.assertEqual(operations.compute_quotient(17, 5), 3)
        self.assertEqual(operations.compute_quotient(-17, 5), -4)
        with self.assertRaisesRegex(ValueError, 'division by zero'):
            operations.compute_quotient(17, 0)

    def test_positive_division(self):
        self.assertEqual(self.output(['17', '5', '--divide']), '3\n')

    def test_negative_division_rounds_down(self):
        self.assertEqual(self.output(['-17', '5', '--divide']), '-4\n')

    def test_default_operands(self):
        self.assertEqual(self.output(['--divide']), '2\n')

    def test_division_by_zero_is_an_argument_error(self):
        error = StringIO()
        with redirect_stderr(error), self.assertRaises(SystemExit) as stopped:
            app.main(['17', '0', '--divide'])
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn('division by zero', error.getvalue().lower())

    def test_division_is_mutually_exclusive(self):
        for other in ('--multiply', '--subtract'):
            error = StringIO()
            with redirect_stderr(error), self.assertRaises(SystemExit) as stopped:
                app.main(['17', '5', '--divide', other])
            self.assertEqual(stopped.exception.code, 2)
            self.assertIn('not allowed with argument', error.getvalue().lower())


if __name__ == '__main__':
    unittest.main()
