"""The ALLOWLOSS line a stop of `tjs run` advises carries the sale's own
units, and the advised line, added, runs clean and names that sale: a coin
sale of 0.0000123456 was advised as 1.2346e-05 (the units cut to nine
places), which names no sale (backlog TJ-6108). Made-up `.tt` rows."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R
from _support.cli_inproc import inproc
from _support.suite_projects import accounts_files_project

_BUY = "BUYSELL 2025-01-02 10:00:00 ZZC 0.0000358023 CAD 100000000 -3580.23 0\n"
_REBUY = "BUYSELL 2025-02-20 10:00:00 ZZC 0.0000358023 CAD 100000000 -3580.23 0\n"
# Two losing sales of one trade day, settling apart: two sales (TJ-5995).
_APART = (_BUY
          + "BUYSELL 2025-02-06 10:00:00 ZZC -0.0000123456 CAD 50000000 617.28 0 "
            "settled=2025-02-07\n"
          + "BUYSELL 2025-02-06 11:00:00 ZZC -0.0000234567 CAD 50000000 1172.835 0 "
            "settled=2025-02-10\n"
          + _REBUY)
# The same units as two fills of one sale (one trade and settlement day).
_FILLS = (_BUY
          + "BUYSELL 2025-02-06 10:00:00 ZZC -0.0000123456 CAD 50000000 617.28 0\n"
          + "BUYSELL 2025-02-06 11:00:00 ZZC -0.0000234567 CAD 50000000 1172.835 0\n"
          + _REBUY)
# Shares sold in two fills of a DRIP's fractions: one sale of 15.66671
# (their float sum is 15.666709999999998).
_SHARES = ("BUYSELL 2025-01-02 10:00:00 ZZQ.TO 20 CAD 10 200 0\n"
           "BUYSELL 2025-02-06 10:00:00 ZZQ.TO -10.12346 CAD 8 80.98768 0\n"
           "BUYSELL 2025-02-06 11:00:00 ZZQ.TO -5.54325 CAD 8 44.346 0\n"
           "BUYSELL 2025-02-20 10:00:00 ZZQ.TO 20 CAD 8 160 0\n")
# One sale of ZZQ.TO in two fills, for a line that spells it ZZQ.US.
_LISTING = ("BUYSELL 2025-01-02 10:00:00 ZZQ.TO 150.623456 CAD 10 -1506.23456 0\n"
            "BUYSELL 2025-02-06 10:00:00 ZZQ.TO -120.123456 CAD 8 960.987648 0\n"
            "BUYSELL 2025-02-06 11:00:00 ZZQ.TO -30.5 CAD 8 244 0\n"
            "BUYSELL 2025-02-20 10:00:00 ZZQ.TO 150.623456 CAD 8 -1204.987648 0\n")


class TestTheAdvisedLineNamesTheSale(unittest.TestCase):

    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = accounts_files_project(
            tmp / "p", settings='local_timezone = "America/Toronto"')
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text().replace(
            'type = "taxable"', 'type = "taxable"\ncrypto = true'))

    def _run(self, rows, line):
        (self.root / "inputs" / "margin" / "a.tt").write_text(
            rows + line + ' reason="synthetic"\n')
        rc, out, err = inproc(self.root, "run", "--no-input")
        return rc, " ".join((out + err).split())

    def _follow(self, rows, line):
        """Run with `line` advised, then with it alone: the sale it names."""
        rc, words = self._run(rows, line)
        self.assertEqual(rc, 0, words[-1500:])
        rc, out, err = inproc(self.root, "sum", "--json")
        self.assertEqual(rc, 0, err[-800:])
        (fp,) = json.loads(out)["filing_positions"]
        return fp

    @rule(R.CA_SL_18, R.CA_SL_13)
    def test_the_line_for_each_of_two_sales(self):
        rc, words = self._run(_APART, "ALLOWLOSS 2025-02-06 ZZC")
        self.assertNotEqual(rc, 0)
        advised = re.findall(r"`(ALLOWLOSS 2025-02-06 ZZC \S+) \.\.\.`", words)
        self.assertEqual(len(advised), 2, words[-1500:])
        for line, units, settle in zip(advised, (0.0000123456, 0.0000234567),
                                       ("2025-02-07", "2025-02-10")):
            with self.subTest(line=line):
                fp = self._follow(_APART, line)
                self.assertEqual((fp["qty"], fp["date_settle"]), (units, settle))

    @rule(R.CA_SL_18, R.CA_SL_08)
    def test_the_units_of_a_whole_sale_for_one_fills(self):
        rc, words = self._run(_FILLS, "ALLOWLOSS 2025-02-06 ZZC 0.0000123456")
        self.assertNotEqual(rc, 0)
        m = re.search(r"write its units, (\S+), or none", words)
        self.assertIsNotNone(m, words[-1500:])
        fp = self._follow(_FILLS, f"ALLOWLOSS 2025-02-06 ZZC {m.group(1)}")
        self.assertEqual(fp["qty"], 0.0000358023)

    @rule(R.CA_SL_18, R.CA_SL_08)
    def test_a_share_sales_units_past_four_places(self):
        # The gains file cut the advised units to four places: 15.6667,
        # which names no sale of 15.66671; its record keeps them whole.
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text().replace("crypto = true\n", ""))
        rc, words = self._run(_SHARES, "ALLOWLOSS 2025-02-06 ZZQ.TO 10.12346")
        self.assertNotEqual(rc, 0)
        m = re.search(r"write its units, (\S+), or none", words)
        self.assertIsNotNone(m, words[-1500:])
        self.assertEqual(m.group(1), "15.66671")
        doc = json.loads((self.root / "work" / "margin_gains_wash.json").read_text())
        self.assertEqual([it["fill_of"] for it in doc["loss_overrides"]], [[15.66671]])
        fp = self._follow(_SHARES, f"ALLOWLOSS 2025-02-06 ZZQ.TO {m.group(1)}")
        self.assertEqual(fp["qty"], 15.66671)

    @rule(R.CA_SL_18, R.CA_SL_01)
    def test_the_units_of_each_sale_settling_apart(self):
        rc, words = self._run(_APART, "ALLOWLOSS 2025-02-06 ZZC 0.0000358023")
        self.assertNotEqual(rc, 0)
        heads = re.findall(r"(2025-02-(?:07|10)): (\S+) units", words)
        self.assertEqual([d for d, _u in heads], ["2025-02-07", "2025-02-10"],
                         words[-1500:])
        for (day, units), want in zip(heads, (0.0000123456, 0.0000234567)):
            with self.subTest(day=day):
                fp = self._follow(_APART, f"ALLOWLOSS {day} ZZC {units}")
                self.assertEqual((fp["qty"], fp["date_settle"]), (want, day))

    @rule(R.CA_SL_18, R.CA_SL_08)
    def test_the_sales_units_for_a_fill_on_another_listing(self):
        # The line spells the sale ZZQ.US with one fill's units: the hint
        # repeated them, and its line named one fill of the sale.
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text().replace("crypto = true\n", ""))
        rc, words = self._run(_LISTING, "ALLOWLOSS 2025-02-06 ZZQ.US 30.5")
        self.assertNotEqual(rc, 0)
        m = re.search(r"write `(ALLOWLOSS 2025-02-06 ZZQ\.TO \S+) \.\.\.`", words)
        self.assertIsNotNone(m, words[-1500:])
        self.assertEqual(m.group(1), "ALLOWLOSS 2025-02-06 ZZQ.TO 150.62346")
        fp = self._follow(_LISTING, m.group(1))
        self.assertEqual(fp["qty"], 150.623456)


if __name__ == "__main__":
    unittest.main()
