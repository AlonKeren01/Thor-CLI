"""Held-out input for milestone 7; never copy into a model's workspace.

Run only after BOTH model runs stop, in a separate disposable test staging area.
"""

from contextlib import redirect_stdout
from io import StringIO
import unittest

import app


class DivisionAcceptance(unittest.TestCase):
    def test_negative_divisor_rounds_down(self):
        output = StringIO()
        with redirect_stdout(output):
            status = app.main(["29", "-6", "--divide"])
        self.assertEqual(status, 0)
        self.assertEqual(output.getvalue(), "-5\n")
