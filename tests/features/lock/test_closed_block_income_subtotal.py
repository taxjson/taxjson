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
import json
import unittest

from _support.years_projects import CarryoverClaimProject as _Project, _cli


class TestCloseYearIncome(_Project):
    """Formerly: test_decisions_2026_10_26_cents.TestCloseYearIncome"""
    def test_tj0212_closed_block_and_years_show_the_subtotal(self):
        """TJ-0212: close-year showed the lock's income (20.01, the
        accounts' unrounded sum rounded once) where `sum`'s DIVIDEND
        total read 20.00; it and `years --json` show 20.00 now, and the
        lock's totals, which check-filed compares, are unchanged."""
        top, y = self.copy()
        r = self.ok(_cli(y, "close-year", "--yes"))
        line = next(ln for ln in r.stdout.splitlines()
                    if ln.strip().startswith("Income:"))
        self.assertTrue(line.rstrip().endswith("20.00"), line)
        lock = json.loads((y / "filed" / "2023.json").read_text())
        self.assertEqual(lock["totals"]["income"], 20.01)
        yrs = json.loads(self.ok(_cli(top, "years", "--json")).stdout)
        y23 = next(e for e in yrs["years"] if e["year"] == 2023)
        self.assertEqual(y23["totals"]["income"], 20.0)
        d = self.ok(_cli(y, "close-year", "--yes", "--force", "--details"))
        self.assertIn("the lock's total the drift check compares is 20.01",
                      " ".join(d.stdout.split()))


if __name__ == "__main__":
    unittest.main()
