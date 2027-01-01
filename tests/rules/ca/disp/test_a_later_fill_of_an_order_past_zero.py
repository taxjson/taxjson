"""IB stamps an order's code on each of its fills. When the first fill of a C;O
order closes the position and opens the other side, a later one only opens
(CA-DISP-04, CA-ACB-11): it was read as the close of a position from before the
files and went to the wrong pool, so the next cover had no gain (backlog TJ-6591).

By hand, one account: what the same rows give with no code on them."""
import unittest

from _support.ca_loss_runs import Z, gains, held, run_books, trade
from taxjson.rules import ids as R
from tax_rules import rule

CO = {"open_close": "C;O", "time": "10:00:00"}
CALL = "ZYQ251219C00010000.TO"


def _coded_and_not(rows):
    """The books of `rows`, and of the same rows with their codes taken off."""
    out = []
    for coded in (True, False):
        res, _said = run_books([trade(*a, **({**kw} if coded else {**kw, "open_close": ""}))
                                for a, kw in rows], year=None)
        out.append((gains(res), held(res)))
    return out


class TestALaterFill(unittest.TestCase):
    @rule(R.CA_DISP_04, R.CA_ACB_11)
    def test_the_entrys_book(self):
        # 100 at 10, 350 sold at 8 (short 250), 200 covered at 8, 25 at 7: 25.00.
        res, _said = run_books([
            trade("2025-02-08", 100, 1000, time="09:30:00"), trade("2025-04-02", -300, 2400, **CO),
            trade("2025-04-02", -50, 400, **CO), trade("2025-04-02", 200, 1600, time="11:30:00"),
            trade("2025-04-04", 25, 175, open_close="C")])
        self.assertEqual(gains(res)[-1], ("2025-04-04", 25.0))
        self.assertEqual(held(res), [(Z, -25.0, -200.0)])

    @rule(R.CA_DISP_04, R.CA_ACB_11)
    def test_other_orders_past_zero(self):
        opened = (("2025-02-03", 5, 50), {"open_close": "O"})
        short = (("2025-02-03", -5, 50), {"open_close": "O"})
        for name, rows in (
                ("three fills", [opened, (("2025-04-02", -8, 88), CO), (("2025-04-02", -2, 24), CO),
                                 (("2025-04-02", -1, 13), CO), (("2025-06-03", 6, 54), {"open_close": "C"})]),
                ("the second fill crosses", [opened, (("2025-04-02", -3, 33), CO), (("2025-04-02", -4, 48), CO),
                                             (("2025-04-02", -3, 39), CO),
                                             (("2025-06-03", 5, 45), {"open_close": "C"})]),
                ("a purchase", [short, (("2025-04-02", 8, 72), CO), (("2025-04-02", 2, 16), CO),
                                (("2025-06-03", -5, 60), {"open_close": "C"})]),
                ("two orders", [opened, (("2025-04-02", -8, 88), CO), (("2025-04-02", -2, 24), CO),
                                (("2025-06-03", 7, 63), CO), (("2025-06-03", 1, 10), CO),
                                (("2025-08-05", -3, 36), {"open_close": "C"})]),
                ("an option", [(("2025-02-03", 5, 50, "margin", CALL), {"open_close": "O"}),
                               (("2025-04-02", -8, 88, "margin", CALL), CO),
                               (("2025-04-02", -2, 24, "margin", CALL), CO),
                               (("2025-06-03", 5, 45, "margin", CALL), {"open_close": "C"})])):
            with self.subTest(name):
                coded, plain = _coded_and_not(rows)
                self.assertEqual(coded, plain)
                self.assertEqual(coded[0][-1][0], rows[-1][0][0])      # (the last row closes, with its gain)

    @rule(R.CA_ACB_11)
    def test_an_order_that_began_with_nothing_to_close_is_still_said(self):
        # The files hold nothing before it: it closed a position from before them.
        res, said = run_books([trade("2025-04-02", -8, 88, **CO), trade("2025-04-02", -2, 24, **CO)])
        self.assertTrue(res.get("manual_reporting_required") or "unknown" in said, said)


if __name__ == "__main__":
    unittest.main()
