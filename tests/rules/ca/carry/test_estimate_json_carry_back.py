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

from tax_rules import rule
from taxjson.rules import ids as R

from _support.years_projects import CarryoverClaimProject as _Project, _cli


class TestEstimateJson(_Project):
    """Formerly: test_decisions_2026_10_26_cents.TestEstimateJson"""
    @rule(R.CA_CARRY_03)
    def test_tj0226_json_carries_the_carry_back(self):
        """TJ-0226: the console took the T1A carry-back out (TJ-0084);
        the JSON's `losses_unused` still held the whole loss with no key
        for the part carried back."""
        est = json.loads(self.ok(_cli(self.y, "estimate",
                                      "--json")).stdout)["estimate"]
        self.assertEqual(est["losses_unused"], 93.99)
        self.assertEqual(est["losses_carried_back"], 50.0)
        self.assertEqual(est["losses_carried_forward"], 43.99)
        text = " ".join(self.ok(_cli(self.y, "estimate")).stdout.split())
        self.assertIn("Unused capital losses: 43.99 (carry forward; 50.00 "
                      "carried back", text)

    @rule(R.CA_CARRY_03)
    def test_tj0226_no_claim_carries_nothing_back(self):
        top, y = self.copy()
        toml = y / "taxjson.toml"
        toml.write_text(toml.read_text().replace(
            "[carryover]\nclaimed = { 2022 = 50.00 }\n", ""))
        est = json.loads(self.ok(_cli(y, "estimate",
                                      "--json")).stdout)["estimate"]
        self.assertEqual(est["losses_carried_back"], 0.0)
        self.assertEqual(est["losses_carried_forward"],
                         est["losses_unused"])


if __name__ == "__main__":
    unittest.main()
