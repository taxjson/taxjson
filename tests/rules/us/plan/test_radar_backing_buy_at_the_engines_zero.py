"""The US wash radar: a buy backs a loss sale today above the US engine's
zero, 1e-8 units (engine/us/terms `US_EPSILON`), as the engine matches a
replacement (US-PLAN-01: the radar's verdict is the engine's own). A buy
of 5e-9 units met no loss sale in the engine (no wash sale) while the
radar's own 1e-9 counted it as a recent buy (backlog TJ-6047).

Made-up ticker and accounts.
"""
import unittest

from tax_rules import rule
from taxjson.rules import ids as R


class TestABuyUnderTheEnginesZero(unittest.TestCase):

    @rule(R.US_PLAN_01)
    def test_backs_no_loss_sale_today(self):
        from _support.planning_radar_checks import _row, _rows
        for qty, category in ((5e-9, "CLEAR"), (1e-8, "CLEAR"),
                              (2e-8, "EXITABLE"), (1e-7, "EXITABLE")):
            book = [_row("2026-01-05", "XYZ.US", 10, -500.0, rid="b1", currency="USD"),
                    _row("2026-09-25", "XYZ.US", qty, -qty * 50, rid="b2",
                         currency="USD", account="cash2")]
            with self.subTest(qty=qty):
                row = _rows(book, "2026-09-28", country="usa")["XYZ.US"]
                self.assertEqual(row["category"], category, row.get("advisory"))

    @rule(R.US_PLAN_01)
    def test_an_ira_buy_under_it_backs_nothing(self):
        # An IRA's buy of 1e-8 units or less read CAUTION (a buy the IRA
        # no longer holds); the engine records no wash sale: CLEAR.
        from _support.planning_radar_checks import _row, _rows
        for qty in (5e-9, 1e-8):
            book = [_row("2026-01-05", "XYZ.US", 10, -500.0, rid="b1", currency="USD")]
            shel = [_row("2026-09-25", "XYZ.US", qty, -qty * 50, rid="b2",
                         currency="USD", account="ira")]
            with self.subTest(qty=qty):
                row = _rows(book, "2026-09-28", sheltered=shel,
                            country="usa")["XYZ.US"]
                self.assertEqual(row["category"], "CLEAR", row.get("advisory"))


if __name__ == "__main__":
    unittest.main()
