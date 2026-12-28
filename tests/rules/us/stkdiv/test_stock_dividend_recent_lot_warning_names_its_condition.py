"""US-STKDIV-04 promises the recent-lot warning the engine gives (TJ-5543).

A broker's stock-dividend row carries no record or ex-dividend date, so
its basis is spread over every lot held on the pay date (§307). The
statement promised a warning for any held lot bought within the 90 days
before the pay date, while the engine names such a lot only when more
than one lot is held (one lot: if it was not entitled, nothing held was).
The statement was narrowed to the engine's condition (TJ-5485). This pins
the two together: the statement names the multiple-lot condition, a
single recent lot is spread with no warning, and with a second lot the
recent one is named. Synthetic data only (made-up ticker SYQ, account 'b').
"""
import unittest

from tax_rules import rule
from tax_rules.dual import tx
from taxjson.lib.tax_logic import catalog
from taxjson.rules import ids as R
from _support.us_corp_engine import _engine


def _stkdiv(qty):
    """A parser's stock-dividend row of 2025-04-01, no entitlement date."""
    return tx('BUYSELL', '2025-04-01', 'SYQ', qty, 0.0, account='b',
              type='stock_dividend', time='16:00:00')


def _lots(res):
    return [(lot['date'], round(lot['qty'], 9), round(lot['basis'], 6))
            for lot in res['lots_at'] if lot['symbol'] == 'SYQ']


@rule(R.US_STKDIV_04)
class TestTheRecentLotWarningIsPromisedAsGiven(unittest.TestCase):

    def test_the_statement_names_the_multiple_lot_condition(self):
        said = ' '.join(catalog('usa')[R.US_STKDIV_04].text.split())
        self.assertIn('When multiple lots are held and one was bought within '
                      'the 90 days before the pay date a warning names it',
                      said)

    def test_a_single_recent_lot_is_spread_with_no_warning(self):
        # The audit's witness: the only lot bought 2025-03-28, four days
        # before the pay date.
        res = _engine([
            tx('BUYSELL', '2025-03-28', 'SYQ', 100, 500.0, account='b'),
            _stkdiv(10)])
        self.assertEqual(_lots(res), [('2025-03-28', 110.0, 500.0)])
        self.assertNotIn('ATTENTION', res['_stderr'])
        self.assertNotIn('within 90 days before it', res['_stderr'])

    def test_with_a_second_lot_the_recent_one_is_named(self):
        res = _engine([
            tx('BUYSELL', '2024-01-02', 'SYQ', 100, 400.0, account='b'),
            tx('BUYSELL', '2025-03-28', 'SYQ', 100, 500.0, account='b'),
            _stkdiv(20)])
        self.assertEqual(_lots(res), [('2024-01-02', 110.0, 400.0),
                                      ('2025-03-28', 110.0, 500.0)])
        self.assertIn('warning: ATTENTION: SYQ: the stock dividend of 20 '
                      'share(s) on 2025-04-01 carries no record or '
                      'ex-dividend date', res['_stderr'])
        self.assertIn('including 100 share(s) bought on 2025-03-28, within '
                      '90 days before it', res['_stderr'])


if __name__ == '__main__':
    unittest.main()
