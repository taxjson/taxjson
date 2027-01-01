"""Marked shorts and the units a loss's denial counts. A taxable account's marked short
goes through a split at the split's ratio, as its pool does (CA-DISP-04), so its cover
buys nothing past it. Where a registered account is short, a transfer's shares cannot be
told from the ones it owes: none is taken as on its way between two accounts on day 30, or
as held outside the files (CA-SL-16; backlog TJ-6491, TJ-6492, TJ-6495).

Made-up tickers and accounts; 20 shares, amounts under 1,000."""
import unittest

from _support.ca_loss_runs import denied, row, run_books, trade
from taxjson.rules import ids as R
from tax_rules import rule

# A loss of 80.00 on June 3, 2025 (day 30: July 3).
LOSS = [trade("2025-01-02", 20, 200), trade("2025-06-03", -20, 120)]
_OPENS, _CLOSES = {"open_close": "O"}, {"open_close": "C"}


def _short(day, qty, account="plan"):
    return trade(day, -qty, qty * 7, account, **_OPENS)


def _cover(day, qty, account="plan"):
    return trade(day, qty, qty * 7, account, **_CLOSES)


class TestATaxableShortThroughASplit(unittest.TestCase):
    @rule(R.CA_SL_07, R.CA_DISP_04)
    def test_the_cover_of_the_split_short_buys_nothing(self):
        # The short is 40 after the 2 for 1, and the cover buys 40.
        res, _said = run_books([
            *LOSS, trade("2025-02-03", 20, 100, "margin2"), _short("2025-06-12", 20, "margin2"),
            row("SPLIT", "2025-06-16", 2, 0, time="09:00:00"),
            trade("2025-06-18", 40, 140, "margin2", **_CLOSES)])
        self.assertEqual(denied(res), 0.0)


class TestARegisteredShortBesideATransfer(unittest.TestCase):
    """20 older shares held, a short sale and its cover, and a transfer of the 20."""

    @rule(R.CA_SL_07, R.CA_SL_16)
    def test_older_shares_sent_after_the_cover(self):
        rows = [trade("2025-02-03", 20, 100, "plan", **_OPENS), _short("2025-05-30", 30),
                _cover("2025-06-18", 30), row("TRANSFER", "2025-07-01", -20, 0, "plan")]
        arrived = row("TRANSFER", "2025-07-08", 20, 0, "other")
        for name, more in (
                ("in transit on day 30", [arrived]),
                ("in transit, and the receiver once got shares from outside",
                 [arrived, row("TRANSFER", "2024-03-04", 60, 0, "other")]),
                ("sent outside the files", [])):
            with self.subTest(name):
                res, said = run_books(LOSS, [*rows, *more])
                self.assertEqual(denied(res), 0.0)
                self.assertNotIn("taken as still held", said)

    @rule(R.CA_SL_07, R.CA_SL_16)
    def test_shares_that_left_an_account_whose_transfers_are_not_shown(self):
        # plan's 20 left with no row; the broker codes the sale O since it held none.
        rows = [trade("2025-06-05", 20, 140, "plan", **_OPENS), _short("2025-06-20", 20),
                _cover("2025-08-20", 20)]
        self.assertEqual(denied(run_books(LOSS, rows)[0]), 0.0)

    @rule(R.CA_SL_07, R.CA_SL_02)
    def test_shares_bought_in_the_window_still_replace(self):
        for name, codes in (("no mark", ("", "")), ("coded as a sale and a purchase", ("C", "O"))):
            with self.subTest(name):
                rows = [trade("2025-02-03", 20, 100, "plan"),
                        trade("2025-06-12", -20, 140, "plan", open_close=codes[0]),
                        trade("2025-06-18", 20, 140, "plan", open_close=codes[1])]
                self.assertEqual(denied(run_books(LOSS, rows)[0]), 80.0)
                self.assertEqual(denied(run_books(LOSS, (), rows)[0]), 80.0)


if __name__ == "__main__":
    unittest.main()
