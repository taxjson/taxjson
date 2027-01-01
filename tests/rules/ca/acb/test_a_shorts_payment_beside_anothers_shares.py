"""An amount a short seller pays is the short's (CA-ACB-14) whatever another
taxable account holds: the short is a position of its own (CA-DISP-04). It was
added to the other account's shares, so the cover's gain and their cost were both
too high by it (backlog TJ-6526).

By hand: 10 sold short at 20.00, 5.00 paid, covered at 15.00: 200 - 5 - 150 is
45.00. The other account's 10 cost 100.00 less what it received."""
import unittest

from _support.ca_loss_runs import Z, gains, held, row, run_books, trade
from taxjson.rules import ids as R
from tax_rules import rule

LONG = trade("2025-01-06", 10, 100, "holds")
SHORT = trade("2025-03-03", -10, 200, "owes", description="ZYQ SHORT.")
COVER = trade("2025-09-02", 10, 150, "owes", description="ZYQ COVER SHORT.")
_NOTE = "booked as the short seller's compensation payment"


def _paid(amount, account="owes", day="2025-06-30"):
    return row("ADJUST", day, 0, amount, account)


class TestTheShortsPayment(unittest.TestCase):
    @rule(R.CA_ACB_14, R.CA_DISP_04)
    def test_beside_the_shares_of_another_account(self):
        for req in ({}, {"tax_date": "trade"}):
            with self.subTest(**req):
                res, said = run_books([LONG, SHORT, _paid(-5, "holds"), _paid(5), COVER], **req)
                self.assertEqual(gains(res), [("2025-09-02", 45.0)])
                self.assertEqual(held(res), [(Z, 10.0, 95.0)])
                self.assertIn(_NOTE, said)

    @rule(R.CA_ACB_14)
    def test_the_accounts_own_pass_gives_the_same_gain(self):
        self.assertEqual(gains(run_books([SHORT, _paid(5), COVER])[0]), [("2025-09-02", 45.0)])

    @rule(R.CA_ACB_14)
    def test_two_payments_and_a_part_covered_between_them(self):
        # 200 - 5: 6 covered at 90.00 leave 4 at 78.00; 2.00 more paid, covered at 60.00.
        res, _said = run_books([
            LONG, SHORT, _paid(5, day="2025-04-30"),
            trade("2025-05-05", 6, 90, "owes", description="ZYQ COVER SHORT."), _paid(2),
            trade("2025-09-02", 4, 60, "owes", description="ZYQ COVER SHORT.")])
        self.assertEqual(gains(res), [("2025-05-05", 27.0), ("2025-09-02", 16.0)])
        self.assertEqual(held(res), [(Z, 10.0, 100.0)])


class TestWhatIsNotTheShorts(unittest.TestCase):
    @rule(R.CA_ACB_07, R.CA_ACB_14)
    def test_the_shares_amounts_stay_theirs(self):
        for name, rows, gain, cost in (
                # The holder's own cost row, up or down.
                ("the holder's cost", [_paid(5, "holds")], 50.0, 105.0),
                ("the holder's return of capital", [_paid(-5, "holds")], 50.0, 95.0),
                # An amount received is a return of capital, wherever it is entered.
                ("received in the short's account", [_paid(-5)], 50.0, 95.0),
                # An account that is long and short: the shares', as before.
                ("an account that holds both", [trade("2025-02-03", 1, 10, "owes"), _paid(5)], 50.0, 115.0),
                # Before the short opens, and after it is covered.
                ("before the short", [_paid(5, day="2025-02-14")], 50.0, 105.0),
                ("after the cover", [_paid(5, day="2025-10-01")], 50.0, 105.0)):
            with self.subTest(name):
                res, said = run_books([LONG, SHORT, *rows, COVER])
                self.assertEqual(gains(res), [("2025-09-02", gain)])
                self.assertEqual(sum(c for _s, _q, c in held(res)), cost)
                self.assertNotIn(_NOTE, said)


class TestAPaymentTakenBack(unittest.TestCase):
    """The broker reverses a payment: the two together are nothing, so neither the
    cover's gain nor the other account's cost moves. Only the payment was the
    short's: the gain was short by it and the shares' cost too low by it."""

    def _books(self, *rows, **req):
        res, _said = run_books([LONG, SHORT, *rows, COVER], **req)
        return gains(res), held(res)

    @rule(R.CA_ACB_14)
    def test_taken_back_whole(self):
        back = _paid(-5, day="2025-07-02")
        for name, rows in (
                ("before the cover", [_paid(5), back]),
                ("after the cover", [_paid(5), _paid(-5, day="2025-10-01")]),
                # In another currency the two days' rates differ.
                ("at another day's rate", [_paid(5), _paid(-5.1, day="2025-07-02")])):
            for req in ({}, {"tax_date": "trade"}):
                with self.subTest(name, **req):
                    got_gains, got_held = self._books(*rows, **req)
                    self.assertEqual(got_gains, [("2025-09-02", 50.0)])
                    self.assertAlmostEqual(got_held[0][2], 100.0 + sum(r.net_amount for r in rows))

    @rule(R.CA_ACB_14)
    def test_taken_back_and_paid_again(self):
        rows = [_paid(5), _paid(-5, day="2025-07-02"), _paid(5, day="2025-07-03")]
        self.assertEqual(self._books(*rows), ([("2025-09-02", 45.0)], [(Z, 10.0, 100.0)]))

    @rule(R.CA_ACB_14)
    def test_a_part_taken_back(self):
        # 200 - 5 + 2 - 150.
        rows = [_paid(5), _paid(-2, day="2025-07-02")]
        self.assertEqual(self._books(*rows), ([("2025-09-02", 47.0)], [(Z, 10.0, 100.0)]))
        # Two payments taken back in one row, or one in parts: 200 - 150.
        for rows in ([_paid(5), _paid(3, day="2025-07-01"), _paid(-8, day="2025-07-02")],
                     [_paid(5), _paid(-2, day="2025-07-01"), _paid(-3, day="2025-07-02")]):
            self.assertEqual(self._books(*rows), ([("2025-09-02", 50.0)], [(Z, 10.0, 100.0)]))
        # No more than was paid: of a third row of 2 nothing is left to take back.
        rows = [_paid(5), _paid(-2, day="2025-07-01"), _paid(-3, day="2025-07-02"),
                _paid(-2, day="2025-07-03")]
        self.assertEqual(self._books(*rows), ([("2025-09-02", 50.0)], [(Z, 10.0, 98.0)]))
        # More than was paid is not a payment taken back: the shares', as before.
        rows = [_paid(5), _paid(-8, day="2025-07-02")]
        self.assertEqual(self._books(*rows), ([("2025-09-02", 45.0)], [(Z, 10.0, 92.0)]))
        # Nor is what another account received.
        rows = [_paid(5), _paid(-5, "holds", day="2025-07-02")]
        self.assertEqual(self._books(*rows), ([("2025-09-02", 45.0)], [(Z, 10.0, 95.0)]))


if __name__ == "__main__":
    unittest.main()
