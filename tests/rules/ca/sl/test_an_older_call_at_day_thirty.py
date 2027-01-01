"""Shares bought in a loss's window and sold again by day 30, while a call on
them bought before the window is still open: whether that older right to acquire
them makes the loss superficial is not settled, so nothing is denied and the run
names the call (CA-SL-05, CA-SL-15; backlog TJ-6504).

Made-up tickers; a loss of 40.00."""
import unittest

from _support.ca_loss_runs import denied, run_books, trade
from taxjson.rules import ids as R
from tax_rules import rule

CALL = "ZYQ251219C00010000.TO"
PUT = "ZYQ251219P00010000.TO"


def _option(day, qty, symbol=CALL, account="margin"):
    return trade(day, qty, 50, account, symbol)


# 10 bought at 10.00, sold at 6.00 on January 20, 2025 (day 30: February 19).
LOSS = [trade("2024-01-10", 10, 100), trade("2025-01-20", -10, 60)]
REBUY = [trade("2025-01-28", 10, 60), trade("2025-02-11", -10, 70)]


def _run(*rows, registered=(), **req):
    res, said = run_books([*LOSS, *rows], registered, **req)
    flags = [(w["loss_date"], w["option_symbol"], w["option_acquired"], w["option_qty"])
             for w in res["option_replacement_warnings"] if w["rule"] == "older_call_vs_loss"]
    assert bool(flags) == ("older call (warn-only, numbers unchanged)" in said), said
    return denied(res), flags


class TestTheOlderCall(unittest.TestCase):
    @rule(R.CA_SL_05, R.CA_SL_15)
    def test_named_and_nothing_denied(self):
        want = (0.0, [("2025-01-20", CALL, "2024-11-04", 1.0)])
        self.assertEqual(_run(_option("2024-11-04", 1), *REBUY), want)
        self.assertEqual(_run(_option("2024-11-04", 1), *REBUY, tax_date="trade"), want)
        # Held by a registered account, or the shares were.
        self.assertEqual(_run(*REBUY, registered=[_option("2024-11-04", 1, account="plan")]), want)
        self.assertEqual(_run(_option("2024-11-04", 1), registered=[
            trade("2025-01-28", 10, 60, "plan"), trade("2025-02-11", -10, 70, "plan")]), want)

    @rule(R.CA_SL_05, R.CA_SL_15)
    def test_no_doubt_to_say(self):
        for name, rows, want in (
                ("no shares bought in the window", [_option("2024-11-04", 1)], 0.0),
                ("the shares are still held", [_option("2024-11-04", 1), REBUY[0]], 40.0),
                ("the call was sold by day 30", [_option("2024-11-04", 1), *REBUY,
                                                 _option("2025-02-18", -1)], 0.0),
                ("a put", [_option("2024-11-04", 1, PUT), *REBUY], 0.0),
                ("a call written", [_option("2024-11-04", -1), *REBUY], 0.0),
                ("a call that expired by day 30", [_option("2024-11-04", 1, "ZYQ250214C00010000.TO"),
                                                   *REBUY], 0.0),
                ("a call on another share", [_option("2024-11-04", 1, "ZXQ251219C00010000.TO"),
                                             *REBUY], 0.0),
                # Bought in the window: a replacement itself, and denied.
                ("a call bought in the window", [_option("2025-01-28", 1), *REBUY], 40.0)):
            with self.subTest(name):
                self.assertEqual(_run(*rows), (want, []))

    @rule(R.CA_SL_15, R.CA_SL_02)
    def test_the_words_hold_for_a_loss_denied_in_part(self):
        # 4 of the 10 bought are still held: 16.00 is denied, and the flag is on the rest.
        res, said = run_books([*LOSS, _option("2024-11-04", 1), REBUY[0], trade("2025-02-11", -6, 48)])
        self.assertEqual(denied(res), 16.0)
        self.assertIn("some of the shares bought in the ±30d window were sold again", said)
        self.assertIn("what the books allow of the loss stays allowed", said)


if __name__ == "__main__":
    unittest.main()
