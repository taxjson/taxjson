"""An IB commission refund naming no account, in a combined statement of two
broker accounts whose alike fills are each in the account's own statement
(backlog TJ-6041). The account's cross-statement pass counted a refund's
trades by their key, which holds no broker account, statement by statement:
one fill in each of two statements read as one fill copied, and the refund
was folded into both, booked twice. Each account's rows are counted apart:
two accounts' fills are two trades, and one fill copied in an account's own
statement and in a combined one is still one. Synthetic data only; account
ids are fake (pii-ok).
"""
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from _support.ib_brokerage_base import _A, _B, _Brokerage, _Y2025, _buy, _period
from _support.ib_statement_rows import HEAD, TRADES_H

_WHEN = '2025-12-15, 10:00:00'
# The refund names no account: its Commission Adjustments section has no
# Account column.
_ADJ = ('Commission Adjustments,Header,Currency,Date,Description,Amount\n'
        'Commission Adjustments,Data,CAD,2026-01-05,'
        '"Refund (SYN, 10, 2025-12-15)",1\n')
_INFO = 'Account Information,Header,Field Name,Field Value\n'
_BOTH = _INFO + f'Account Information,Data,Accounts Included,"{_A}, {_B}"\n'
_JAN = HEAD + _period('January 1, 2026 - January 31, 2026') + _BOTH + _ADJ
_H2 = _period('July 1, 2025 - December 31, 2025')


def _own(acct, *fills, period=_Y2025, named=True):
    """An account's own statement: its rows name the account, or (named
    False) leave the Account cell blank and Account Information names it."""
    info = '' if named else _INFO + f'Account Information,Data,Account,{acct}\n'
    return HEAD + period + info + TRADES_H + ''.join(fills)


def _rows(rows):
    return sorted((t['action'], t['net_amount']) for t in rows)


class TestUnnamedRefundOfTwoAccountsFills(_Brokerage):
    """CA-ACB-COMMREFUND: a refund naming no single trade stays a separate
    FEE row, with a note; two accounts' fills are two trades, and one
    trade's copies take the refund once in the books."""

    _KEPT = "matches 2 trade(s) in the account's statements — kept as a FEE row"

    @rule(R.CA_ACB_COMMREFUND)
    def test_two_accounts_fills_in_their_own_statements_keep_the_fee_row(self):
        # The entry's case: A's and B's alike fills, each in its own
        # statement; the refund in a later combined one.
        for named in (True, False):
            with self.subTest(account_in_rows=named):
                rows, err = self._books({
                    'a25.csv': _own(_A, _buy(_A if named else '', _WHEN), named=named),
                    'b25.csv': _own(_B, _buy(_B if named else '', _WHEN), named=named),
                    'ab26.csv': _JAN})
                self.assertEqual(_rows(rows), [('BUYSELL', 101.0), ('BUYSELL', 101.0),
                                               ('FEE', -1.0)], err)
                self.assertIn(self._KEPT, err)
                self.assertNotIn('folded into its trade', err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_two_accounts_fills_also_in_a_combined_statement_keep_the_fee_row(self):
        # Each fill copied in a combined statement too: still two trades,
        # no copy takes the refund. (The parse's rows: that the books' dedup
        # keeps three of the four is an item of its own in the backlog.)
        rows, err = self._run({
            'a25.csv': _own(_A, _buy(_A, _WHEN)), 'b25.csv': _own(_B, _buy(_B, _WHEN)),
            'ab_h2.csv': HEAD + _H2 + _BOTH + TRADES_H + _buy(_A, _WHEN) + _buy(_B, _WHEN),
            'ab26.csv': _JAN})
        self.assertEqual(_rows(rows), [('BUYSELL', 101.0)] * 4 + [('FEE', -1.0)], err)
        self.assertIn(self._KEPT, err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_one_fill_copied_in_its_own_and_a_combined_statement_takes_the_refund(self):
        # A's fill in A's own statement and in a combined one (B's own
        # statement holds no such fill): one trade, folded into both copies.
        rows, err = self._books({
            'a25.csv': _own(_A, _buy(_A, _WHEN)),
            'b25.csv': _own(_B, _buy(_B, '2025-03-03, 10:00:00')),
            'ab_h2.csv': HEAD + _H2 + _BOTH + TRADES_H + _buy(_A, _WHEN),
            'ab26.csv': _JAN})
        self.assertEqual(_rows(rows), [('BUYSELL', 100.0), ('BUYSELL', 101.0)], err)
        self.assertIn('folded into its trade', err)
        self.assertNotIn('kept as a FEE row', err)


if __name__ == '__main__':
    unittest.main()
