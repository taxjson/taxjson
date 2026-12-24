"""An IB commission refund in a later statement that names two alike fills
(backlog TJ-5992; TJ-4561 part 4). The account's cross-statement pass took
the trades a refund names as a set of trade keys: two fills alike in one
statement (one second, symbol, quantity and price) are one key, so the
refund was folded into both and its FEE row dropped, the refund booked
twice. A key is as many trades as the statement holding the most rows of
it: copies of one fill in overlapping statements are one trade, two fills
of one statement two. Synthetic data only; account ids are fake (pii-ok).
"""
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from _support.ib_brokerage_base import _A, _Brokerage, _Y2025, _buy, _period
from _support.ib_statement_rows import HEAD, TRADES_H, _trade

_ADJ_H = ('Commission Adjustments,Header,Currency,Account,Date,Description,'
          'Amount\n')
_ADJ = (_ADJ_H + 'Commission Adjustments,Data,CAD,' + _A + ',2026-01-05,'
        '"Refund (SYN, 10, 2025-12-15)",1\n')
_WHEN = '2025-12-15, 10:00:00'
_H2 = _period('July 1, 2025 - December 31, 2025')
_JAN = HEAD + _period('January 1, 2026 - January 31, 2026') + _ADJ


def _year(*fills, period=_Y2025):
    return HEAD + period + TRADES_H + ''.join(fills)


def _rows(rows):
    """The rows as the books keep them: an overlapping statement's copy of
    a row (the same id) once, as the run's dedup keeps it."""
    return sorted({t['id']: (t['action'], t['net_amount']) for t in rows}.values())


class TestRefundOfAlikeFillsInAnotherStatement(_Brokerage):
    """CA-ACB-COMMREFUND: a refund naming no single trade stays a separate
    FEE row, with a note; one naming one trade lowers that trade's cost in
    every statement that holds a copy of it."""

    _KEPT = "matches 2 trade(s) in the account's statements — kept as a FEE row"

    @rule(R.CA_ACB_COMMREFUND)
    def test_two_alike_fills_keep_the_fee_row(self):
        # The review's case: the refund in the next statement, and the
        # same rows in one statement (its own pass, which counted rows).
        both = _buy(_A, _WHEN) * 2
        for name, files, said in (
                ('next statement', {'ib25.csv': _year(both), 'ib26.csv': _JAN}, self._KEPT),
                ('one statement', {'ib.csv': _year(both).replace(
                    'December 31, 2025', 'January 31, 2026') + _ADJ},
                 'matches 2 trade(s) in this statement — kept as a FEE row')):
            with self.subTest(name):
                rows, err = self._run(files)
                self.assertEqual(_rows(rows), [('BUYSELL', 101.0), ('BUYSELL', 101.0),
                                               ('FEE', -1.0)], err)
                self.assertIn(said, err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_two_alike_fills_in_two_overlapping_statements_keep_the_fee_row(self):
        # Each statement holds both fills: two trades, not four, and not
        # one (all four copies took the refund).
        both = _buy(_A, _WHEN) * 2
        rows, err = self._run({'ib25.csv': _year(both), 'h2.csv': _year(both, period=_H2),
                               'ib26.csv': _JAN})
        self.assertEqual(_rows(rows), [('BUYSELL', 101.0), ('BUYSELL', 101.0),
                                       ('FEE', -1.0)], err)
        self.assertIn(self._KEPT, err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_a_statement_with_one_copy_beside_one_with_both(self):
        # The statement holding the most rows of the key decides: two.
        rows, err = self._run({'ib25.csv': _year(_buy(_A, _WHEN) * 2),
                               'h2.csv': _year(_buy(_A, _WHEN), period=_H2),
                               'ib26.csv': _JAN})
        self.assertEqual(_rows(rows), [('BUYSELL', 101.0), ('BUYSELL', 101.0),
                                       ('FEE', -1.0)], err)
        self.assertIn(self._KEPT, err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_one_fill_in_two_overlapping_statements_takes_the_refund(self):
        # One trade, copied: folded into both copies, no FEE row.
        one = _buy(_A, _WHEN)
        rows, err = self._run({'ib25.csv': _year(one), 'h2.csv': _year(one, period=_H2),
                               'ib26.csv': _JAN})
        self.assertEqual(_rows(rows), [('BUYSELL', 100.0)], err)
        self.assertIn('folded into its trade', err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_two_fills_of_one_clock_at_two_prices_keep_the_fee_row(self):
        # TJ-4561 part 4: two keys (the price tells them apart), a FEE row.
        rows, err = self._run({
            'ib25.csv': _year(_buy(_A, _WHEN),
                              _trade('SYN', _WHEN, 10, 10.5, -105, -1, cur='CAD', acct=_A)),
            'ib26.csv': _JAN})
        self.assertEqual(_rows(rows), [('BUYSELL', 101.0), ('BUYSELL', 106.0),
                                       ('FEE', -1.0)], err)
        self.assertIn(self._KEPT, err)


if __name__ == '__main__':
    unittest.main()
