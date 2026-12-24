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
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

from _support.years_projects import CarryoverClaimProject as _Project, _cli


class TestCarryover(_Project):
    """Formerly: test_decisions_2026_10_26_cents.TestCarryover"""
    @rule(R.CA_RPT_10)
    def test_tj0208_open_year_net_is_the_return_row(self):
        """TJ-0208: the ledger's net was the engine's unrounded total
        (-94.00), its carryforward a cent above the estimate's; it is
        the RETURN row now, the engine's total beside it."""
        ret = self.sum_json()["filing"]["totals"]["gain"]
        doc = json.loads(self.ok(_cli(self.y, "carryover",
                                      "--json")).stdout)
        row = next(r for r in doc["rows"] if r["year"] == 2023)
        self.assertEqual(row["net_gain"], ret)
        self.assertEqual(row["net_source"], "return_row")
        self.assertEqual(row["engine_net_gain"], -94.0)
        self.assertEqual(row["carried_back"], 50.0)
        est = json.loads(self.ok(_cli(self.y, "estimate",
                                      "--json")).stdout)["estimate"]
        self.assertEqual(doc["final_carryforward"],
                         est["losses_carried_forward"])
        self.assertEqual(doc["final_carryforward"], 43.99)
        det = self.ok(_cli(self.y, "carryover", "--details")).stdout
        self.assertIn("RETURN row of `tjs sum`", " ".join(det.split()))
        self.assertIn("-94.00", det)

    @rule(R.CA_RPT_10)
    def test_tj0208_closed_year_agrees_with_its_lock(self):
        """After close-year the ledger, the lock and check-filed agree."""
        top, y = self.copy()
        self.ok(_cli(y, "close-year", "--yes"))
        lock = json.loads((y / "filed" / "2023.json").read_text())
        ncl = lock["carryforwards"]["net_capital_loss"]
        doc = json.loads(self.ok(_cli(y, "carryover", "--json")).stdout)
        row = next(r for r in doc["rows"] if r["year"] == 2023)
        self.assertEqual(row["net_gain"], lock["return_row"]["realized"])
        self.assertEqual(row["filed_source"], "return_row")
        self.assertFalse(row.get("differs_from_filed"))
        self.assertEqual(doc["final_carryforward"], ncl["closing"])
        self.assertIn("filed 2023: OK",
                      self.ok(_cli(y, "check-filed")).stdout)

    @rule(R.CA_RPT_10)
    def test_tj0208_prior_lock_gives_its_return_row(self):
        """A lock before the project year: the RETURN row it recorded
        before its per-account gain lines; an older lock without one
        keeps the gain lines."""
        from taxjson.bin.taxjson_carryover import lock_figure
        lock = {"year": 2023, "country": "canada",
                "totals": {"realized": -104.0},
                "return_row": {"realized": -103.99, "disallowed": 0.0},
                "accounts": {"margin": {"form_lines": {
                    "13199": 406.0, "13200": -103.98}}}}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "2023.json"
            p.write_text(json.dumps(lock))
            fig = lock_figure(p, "canada")
            self.assertEqual((fig["source"], fig["figure"]),
                             ("return_row", -103.99))
            del lock["return_row"]
            p.write_text(json.dumps(lock))
            fig = lock_figure(p, "canada")
            self.assertEqual((fig["source"], fig["figure"]),
                             ("form_lines", -103.98))


if __name__ == "__main__":
    unittest.main()
