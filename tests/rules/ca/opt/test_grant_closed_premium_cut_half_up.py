"""A grant-timed write's premium, on the close that ends it, is cut as money
is: six places, half up, by the money module's `present` (backlog TJ-3069).

The premium of the contracts a close ends (`grant_closed`: {write year:
{units, premium}}) is a sum of each lot's units times its premium per unit,
a quotient. Both places that write it out cut it beside the units: the walk,
for a close at nothing (no disposition, the slip view's nil close), and the
finish, for a buy-back's record. Each was a bare round( before exact money
was the engine's only mode (TJ-3310); round( of a Decimal cuts in the
caller's context and knows nothing of a quotient's residue.

The book: three contracts written for 400.0000015 in all and closed
together. A third of that premium has no end, so three times it is
400.0000014999..., a residue below the half at the sixth place; cut as
money the premium is 400.000002 (the half it is), where round( wrote
400.000001. Synthetic data only; the series is made up.
"""
import unittest

from _support.engine_ca_pool_books import contract, run_canada
from tax_rules import rule
from taxjson.rules import ids as R

SERIES = 'SYQ260116C00020000.TO'
GRANT = dict(option_premium_timing='grant', option_grant_since=2025)
PREMIUM = 400.0000015


def _closed(close_for):
    """The engine's result for the three contracts written 2025-02-03 for
    PREMIUM and closed 2025-06-02 for `close_for` dollars."""
    res, err = run_canada([contract('2025-02-03', -3, PREMIUM, SERIES),
                           contract('2025-06-02', 3, close_for, SERIES)], **GRANT)
    return res, err


class TestTheClosedGrantPremiumIsCutHalfUp(unittest.TestCase):

    @rule(R.CA_OPT_01)
    def test_a_close_at_nothing(self):
        # The walk's cut (`_walk_trade`): no record, a nil close.
        res, err = _closed(0.0)
        self.assertEqual(err, '')
        self.assertEqual([r['date'] for r in res['transactions']], ['2025-02-03'])
        nil, = res['grant_nil_closes']
        self.assertEqual(nil['grant_closed'], {'2025': {'units': 3.0, 'premium': 400.000002}})

    @rule(R.CA_OPT_01)
    def test_a_buy_back(self):
        # The finish's cut (`CanadaTaxRules._finish`): the buy-back's record.
        res, err = _closed(90.0)
        self.assertEqual(err, '')
        self.assertFalse(res.get('grant_nil_closes'))     # a record, so no nil close
        write, buy_back = res['transactions']
        self.assertIsNone(write.get('grant_closed'))
        self.assertEqual((buy_back['date'], buy_back['gain']), ('2025-06-02', -90.0))
        self.assertEqual(buy_back['grant_closed'], {'2025': {'units': 3.0, 'premium': 400.000002}})

    @rule(R.CA_OPT_01)
    def test_a_premium_with_no_residue_is_as_written(self):
        res, _ = run_canada([contract('2025-02-03', -3, 400.0, SERIES),
                             contract('2025-06-02', 3, 0.0, SERIES)], **GRANT)
        nil, = res['grant_nil_closes']
        self.assertEqual(nil['grant_closed'], {'2025': {'units': 3.0, 'premium': 400.0}})


if __name__ == '__main__':
    unittest.main()
