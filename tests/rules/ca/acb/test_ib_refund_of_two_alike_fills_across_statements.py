"""An IB commission refund naming a trade key the account's statements hold
two alike fills of, where one overlapping statement holds one copy (backlog
TJ-6096). That statement folded the refund into its one copy on its own, and
the folded copy no longer matched the other statement's rows: a purchase was
booked once more (30 shares where 20 were bought), or, with the refund in
that statement alone, it came off one of the two purchases and no FEE row was
left. A refund naming no single trade of the account stays a FEE row in
every copy (CA-ACB-COMMREFUND). Synthetic data only; account ids are fake
(pii-ok).
"""
import json
import tempfile
import unittest
from pathlib import Path

from _support.cli_inproc import inproc
from _support.ib_brokerage_base import _A, _Brokerage, _buy, _period
from _support.ib_statement_rows import HEAD, TRADES_H
from _support.suite_projects import accounts_files_project
from tax_rules import rule
from taxjson.rules import ids as R

_WHEN = '2025-12-15, 10:00:00'
_ADJ = ('Commission Adjustments,Header,Currency,Account,Date,Description,Amount\n'
        f'Commission Adjustments,Data,CAD,{_A},2026-01-05,"Refund (SYN, 10, 2025-12-15)",1\n')
_YEAR = HEAD + _period('January 1, 2025 - December 31, 2025') + TRADES_H
_SPAN = HEAD + _period('July 1, 2025 - January 31, 2026') + TRADES_H
_JAN = HEAD + _period('January 1, 2026 - January 31, 2026')
_A1 = _buy(_A, _WHEN)
_KEPT = ("matches 2 trade(s) in the account's statements — kept as a FEE row, "
         "outside the trade's cost")


def _rows(rows):
    return sorted((t['action'], t['net_amount']) for t in rows)


class TestRefundOfTwoAlikeFillsAcrossStatements(_Brokerage):
    """CA-ACB-COMMREFUND: a refund that names no single trade of the
    account's statements stays a FEE row; a statement holding one copy of
    two alike fills does not fold it (TJ-6096)."""

    @rule(R.CA_ACB_COMMREFUND)
    def test_a_statement_of_one_copy_beside_one_of_both_keeps_the_fee_row(self):
        # The entry's case: both statements hold the refund.
        rows, err = self._books({'both.csv': _SPAN + _A1 + _A1 + _ADJ,
                                 'partial.csv': _SPAN + _A1 + _ADJ})
        self.assertEqual(_rows(rows), [('BUYSELL', 101.0), ('BUYSELL', 101.0),
                                       ('FEE', -1.0)], err)
        # The statement of one copy said it folded the refund: the undo is said.
        self.assertIn('note: partial.csv: commission adjustment of +1.00 CAD on 2026-01-05 '
                      '(SYN 10 on 2025-12-15) ' + _KEPT + " (its fold into this statement's "
                      'copy undone); adjust the trade by hand', err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_the_refund_in_the_statement_of_one_copy_alone(self):
        # The statement of both fills holds no refund: it came off one of
        # the two purchases, and no FEE row was left.
        files = {'year.csv': _YEAR + _A1 + _A1, 'partial.csv': _SPAN + _A1 + _ADJ}
        rows, err = self._books(files)
        self.assertEqual(_rows(rows), [('BUYSELL', 101.0), ('BUYSELL', 101.0),
                                       ('FEE', -1.0)], err)
        self.assertIn(_KEPT, err)
        # No copy keeps the refund's cash either (the FX-on-cash ledger
        # walks a row's refunds).
        parsed, err = self._run(files)
        self.assertEqual([t.get('commission_refunds') for t in parsed
                          if t['action'] == 'BUYSELL' and t.get('commission_refunds')], [], err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_a_later_copy_of_a_kept_refund_is_kept_too(self):
        # January's copy of the refund names none of its own trades: it is
        # the refund kept, said once.
        rows, err = self._books({'year.csv': _YEAR + _A1 + _A1,
                                 'partial.csv': _SPAN + _A1 + _ADJ,
                                 'jan.csv': _JAN + _ADJ})
        self.assertEqual(_rows(rows), [('BUYSELL', 101.0), ('BUYSELL', 101.0),
                                       ('FEE', -1.0)], err)
        self.assertEqual(err.count(_KEPT), 1, err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_every_statement_of_one_copy_is_undone(self):
        # Two statements of one copy each folded it; the year holds both fills.
        rows, err = self._books({'year.csv': _YEAR + _A1 + _A1,
                                 'p1.csv': _SPAN + _A1 + _ADJ,
                                 'p2.csv': _SPAN + _A1 + _ADJ})
        self.assertEqual(_rows(rows), [('BUYSELL', 101.0), ('BUYSELL', 101.0),
                                       ('FEE', -1.0)], err)
        self.assertEqual(err.count(_KEPT), 1, err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_one_fill_in_each_statement_takes_the_refund(self):
        # One trade of the key in the account: folded, in every copy.
        for name, texts in (
                ('both hold the refund', {'a.csv': _SPAN + _A1 + _ADJ,
                                          'b.csv': _SPAN + _A1 + _ADJ}),
                ('one holds it', {'year.csv': _YEAR + _A1, 'partial.csv': _SPAN + _A1 + _ADJ}),
                ('a later statement holds it', {'year.csv': _YEAR + _A1, 'jan.csv': _JAN + _ADJ})):
            with self.subTest(name):
                rows, err = self._books(texts)
                self.assertEqual(_rows(rows), [('BUYSELL', 100.0)], err)
                self.assertNotIn('kept as a FEE row', err)

    @rule(R.CA_ACB_COMMREFUND)
    def test_a_later_statements_refund_of_two_alike_fills_keeps_the_fee_row(self):
        rows, err = self._books({'year.csv': _YEAR + _A1,
                                 'both.csv': _SPAN + _A1 + _A1 + _ADJ,
                                 'jan.csv': _JAN + _ADJ})
        self.assertEqual(_rows(rows), [('BUYSELL', 101.0), ('BUYSELL', 101.0),
                                       ('FEE', -1.0)], err)


class TestRefundOfTwoAlikeFillsInTheRun(unittest.TestCase):
    """TJ-6096 through `tjs run`: the holding is the two purchases' 20
    shares at 202.00, where 30 at 302.00 were booked."""

    @rule(R.CA_ACB_COMMREFUND)
    def test_the_run_books_two_purchases(self):
        with tempfile.TemporaryDirectory() as td:
            root = accounts_files_project(Path(td) / 'p', files={
                'margin/ib_both.csv': _SPAN + _A1 + _A1 + _ADJ,
                'margin/ib_partial.csv': _SPAN + _A1 + _ADJ})
            rc, out, err = inproc(root, 'run', '--no-input')
            self.assertEqual(rc, 0, out[-700:] + err[-900:])
            rc, out, err = inproc(root, 'list', '--json')
            self.assertEqual(rc, 0, err[-650:])
            got = [(t['symbol'], t['qty'], t['cost']) for t in json.loads(out)['rows']]
        self.assertEqual(got, [('SYN.TO', 20, 202)], out[-700:])


if __name__ == '__main__':
    unittest.main()
