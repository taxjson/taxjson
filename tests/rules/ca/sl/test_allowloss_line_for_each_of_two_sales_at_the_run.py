"""`tjs run` on an ALLOWLOSS line that names two denied sales of the same
units (one trade day, settling apart): the stop gives the line that names
each alone, and its closing paragraph says so; the advised line runs clean
and names its sale (backlog TJ-6046). Made-up `.tt` rows."""
import json
import tempfile
import unittest

from tax_rules import rule
from tax_rules.dual import cli, projects_both
from taxjson.rules import ids as R

_ROWS = ("BUYSELL 2025-01-02 10:00:00 XYZ.TO 100 CAD 10.00 1000.00 0.00\n"
         "BUYSELL 2025-02-06 09:30:00 XYZ.TO -50 CAD 8.00 400.00 0.00 "
         "settled=2025-02-07\n"
         "BUYSELL 2025-02-06 11:00:00 XYZ.TO -50 CAD 7.00 350.00 0.00 "
         "settled=2025-02-10\n"
         "BUYSELL 2025-02-20 10:00:00 XYZ.TO 100 CAD 5.00 500.00 0.00\n")


class TestTheRunGivesEachSalesLine(unittest.TestCase):

    @staticmethod
    def _project(td, line):
        return projects_both(td, files={"inputs/margin/m.tt": _ROWS + line + "\n"}
                             )["canada"]

    @rule(R.CA_SL_18, R.CA_SL_08)
    def test_the_stop_names_each_line_and_that_line_runs(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._project(td, 'ALLOWLOSS 2025-02-06 XYZ.TO 50 reason="r"')
            r = cli(root, "run", "--no-input")
            self.assertNotEqual(r.returncode, 0)
            out = " ".join((r.stdout + r.stderr).split())
            # Each sale's trade date with settled= (TJ-6063; its
            # settlement date alone before).
            self.assertIn("names 2 denied sales of XYZ.TO sold 2025-02-06 (50 units); "
                          "the line that names each alone: 2025-02-06 settling "
                          "2025-02-07 (50 units, 100.00 denied): `ALLOWLOSS 2025-02-06 "
                          "XYZ.TO 50 settled=2025-02-07 ...`; 2025-02-06 settling "
                          "2025-02-10 (50 units, 150.00 denied): `ALLOWLOSS 2025-02-06 "
                          "XYZ.TO 50 settled=2025-02-10 ...`", out)
            self.assertIn("when another such sale shares that date, the units sold", out)
            self.assertIn("For a line that names several, the message gives the line "
                          "that names each alone, or says none does.", out)
            (root / "inputs" / "margin" / "m.tt").write_text(
                _ROWS + 'ALLOWLOSS 2025-02-07 XYZ.TO 50 reason="r"\n')
            r = cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            doc = json.loads(cli(root, "sum", "--json").stdout)
        (fp,) = doc["filing_positions"]
        self.assertEqual(fp["symbol"], "XYZ.TO")
        self.assertAlmostEqual(fp["would_disallow"], 100.0)


if __name__ == "__main__":
    unittest.main()
