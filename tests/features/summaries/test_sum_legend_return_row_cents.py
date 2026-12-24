"""Decisions of 2026-10-26, group `cents`: the figures the return files
(each sale's cents) shown where the engine's unrounded totals were.

- TJ-0208 `tjs carryover`'s NET GAIN(LOSS) for the project year is
  the RETURN row of `tjs sum`, so its carryforward balance is the one
  close-year's lock and the estimate carry forward; a prior year's lock
  gives the RETURN row close-year recorded;
- TJ-0209 the default `sum` view says in one line that SUBTOTAL (TOTAL in
  the one-table layout) adds the account rows and RETURN each sale's
  cents, when the two differ;
- TJ-0212 close-year's CLOSED block and `years --json` show income as
  `sum`'s taxable SUBTOTAL adds it (each account's cents);
- TJ-0226 `estimate --json` carries `losses_carried_back` and
  `losses_carried_forward`; `losses_unused` stays the figure before
  the carry-back.

The project: two taxable accounts in a years layout (inputs/ beside
2023/). margin: a 100.00 loss and one unit sold of each of three 3-unit
lots (each row rounds its loss up by a third of a cent); cash: a 10.00
gain, to the cent. RETURN -93.99, the engine's total -94.00. Each
account a dividend of 10.004 (each account 10.00, the lock's total
20.01); [carryover] claimed carries 50.00 of the loss back to 2022. Synthetic data only (made-up tickers, amounts
under a thousand).

Formerly: test_decisions_2026_10_26_cents
"""
import unittest

from _support.years_projects import CarryoverClaimProject as _Project, _cli


class TestFixture(_Project):
    """Formerly: test_decisions_2026_10_26_cents.TestFixture"""
    def test_the_case_rounds_apart(self):
        """The project is the case: RETURN and the account rows differ."""
        doc = self.sum_json()
        self.assertEqual(doc["filing"]["totals"]["gain"], -93.99)
        self.assertEqual(doc["totals"]["realized"], -94.0)
        self.assertEqual(doc["totals"]["dividend"], 20.0)


class TestSumLegend(_Project):
    """Formerly: test_decisions_2026_10_26_cents.TestSumLegend"""
    def test_tj0209_default_view_names_both_sums(self):
        """TJ-0209: only `--details` explained why the TOTAL / SUBTOTAL
        row and the RETURN row differ; the default view's legend says
        it, directly above the Schedule 3 table."""
        from _style import assert_legend_first
        r = self.ok(_cli(self.y, "sum", TAXJSON_WIDTH="100"))
        line = next((ln for ln in r.stdout.splitlines()
                     if "RETURN each sale's cents" in ln), None)
        self.assertIsNotNone(line, r.stdout)
        # One table here (both accounts taxable): its total row is TOTAL.
        # Not led by a row label (a script reads "RETURN ..." as the row).
        self.assertTrue(line.startswith("The TOTAL adds the account rows"),
                        line)
        self.assertIn("a cent or two", line)
        self.assertLessEqual(len(line), 100)
        assert_legend_first(self, r.stdout, "RETURN each sale's cents")

    def test_tj0209_no_legend_when_they_agree(self):
        """An account whose sale is to the cent has nothing to explain."""
        r = self.ok(_cli(self.y, "sum", "cash", TAXJSON_WIDTH="100"))
        ret = next(ln for ln in r.stdout.splitlines()
                   if ln.startswith("RETURN "))
        self.assertTrue(ret.rstrip().endswith("10.00    0.00"), ret)
        self.assertNotIn("RETURN each sale's cents", r.stdout)


if __name__ == "__main__":
    unittest.main()
