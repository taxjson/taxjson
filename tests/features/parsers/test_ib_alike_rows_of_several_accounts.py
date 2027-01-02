"""Interactive Brokers: rows of two broker accounts that are alike in every
booked field, in overlapping statements of one account label, and an order
listed two ways where a statement names no detail level (backlog TJ-6116,
TJ-6128, TJ-6274, TJ-6275, TJ-6276, TJ-6277, TJ-6278, TJ-6279, TJ-6280,
TJ-6630).

Where the statements settle how many such rows each account has, the
copies of one row in two statements are one row to the books and two
accounts' alike rows never are; elsewhere the rows are read as they were.
Each figure here is worked by hand from the statements' rows. Synthetic
data only; account ids are fake (pii-ok).
"""
import tempfile
import unittest

from _support.ib_statement_rows import HEAD, TRADES_H, _trade
from _support.ib_brokerage_base import _A, _B, _Brokerage, _period

_C = '99900099'
_WHEN = '2025-12-15, 10:00:00'
_YEAR = _period('January 1, 2025 - December 31, 2025')
_H2 = _period('July 1, 2025 - December 31, 2025')
_Q4 = _period('October 1, 2025 - December 31, 2025')
_DEC = _period('December 1, 2025 - December 31, 2025')
_JAN = _period('January 1, 2026 - January 31, 2026')
_FEB = _period('February 1, 2026 - February 28, 2026')
_INFO_H = 'Account Information,Header,Field Name,Field Value\n'
_XID_H = TRADES_H.rstrip('\n') + ',IB Execution ID\n'
_NO_ACCT_H = TRADES_H.replace('Account,', '')
_NO_LEVEL_H = TRADES_H.replace('DataDiscriminator,', '')
_EARLY = '2025-12-15, 09:59:00'
_DIV_H = 'Dividends,Header,Currency,Account,Date,Description,Amount\n'
_WHT_H = 'Withholding Tax,Header,Currency,Account,Date,Description,Amount\n'
_CORP_H = ('Corporate Actions,Header,Account,Asset Category,Currency,Report '
           'Date,Date/Time,Description,Quantity,Proceeds,Value,'
           'Realized P/L,Code\n')
_XFER_H = ('Transfers,Header,Account,Asset Category,Currency,Symbol,Date,Type,'
           'Direction,Xfer Company,Xfer Account,Qty,Xfer Price,Market Value,'
           'Realized P/L,Cash Amount,Code\n')
_FII = ('Financial Instrument Information,Header,Asset Category,Symbol,'
        'Description,Conid,Security ID,Underlying,Listing Exch,Multiplier,'
        'Expiry,Delivery Month,Type,Strike,Code\n'
        'Financial Instrument Information,Data,Stocks,"SYN",SYN CORP,'
        '990000001,CA9990001001,,TSE,1,,,COMMON,,\n')


def _stmt(period, accts, *sections):
    """A statement whose Account Information names `accts` (none for ())."""
    info = ''
    if len(accts) == 1:
        info = _INFO_H + f'Account Information,Data,Account,{accts[0]}\n'
    elif accts:
        info = (_INFO_H + 'Account Information,Data,Accounts Included,"'
                + ', '.join(accts) + '"\n')
    return HEAD + period + info + ''.join(sections)


def _fill(acct, qty=10, disc='Order', when=_WHEN, comm=None, xid=None,
          col=True):
    """A purchase of SYN at 10.00, a dime a share of commission. `acct` ''
    leaves the Account cell blank; `col` False: a header with no Account
    column."""
    row = _trade('SYN', when, qty, 10, -10 * qty,
                 -qty / 10 if comm is None else comm, cur='CAD', acct=acct,
                 disc=disc)
    if not col:
        row = row.replace(f'CAD,{acct},', 'CAD,', 1)
    return row if xid is None else row.rstrip('\n') + f',{xid}\n'


def _ca(acct, qty, disc='Order', when=_WHEN, col=True):
    """IB's cancellation (`Ca`) of `qty` of a `_fill`, its commission back."""
    row = _trade('SYN', when, -qty, 10, 10 * qty, qty / 10, code='Ca',
                 cur='CAD', acct=acct, disc=disc)
    return row if col else row.replace(f'CAD,{acct},', 'CAD,', 1)


def _unlevelled(*rows):
    """Trades rows for a header with no DataDiscriminator column."""
    return ''.join(r.replace('Trades,Data,Order,', 'Trades,Data,', 1)
                   .replace('Trades,Data,Trade,', 'Trades,Data,', 1)
                   for r in rows)


def _div(acct, amount=5, what='Cash Dividend'):
    return (f'Dividends,Data,CAD,{acct},2025-12-15,"SYN(CA9990001001) {what} '
            f'CAD 0.5 per Share (Ordinary Dividend)",{amount:.2f}\n')


def _wht(acct, amount=-0.75):
    return (f'Withholding Tax,Data,CAD,{acct},2025-12-15,"SYN(CA9990001001) '
            f'Cash Dividend CAD 0.5 per Share - CA Tax",{amount:.2f}\n')


class _Books(_Brokerage):

    def _bought(self, files):
        """The quantities of the purchases the books keep, and stderr."""
        rows, err = self._books(files)
        return sorted(t['quantity'] for t in rows
                      if t['action'] == 'BUYSELL'), err


class TestAlikeFillsInOwnAndCombinedStatements(_Books):
    """TJ-6116: A and B each buy 10 SYN at 10.00 in one second. Their own
    statements and a combined one of the half year list the two fills:
    B's was "[fill #2]" beside A's in the combined statement and unmarked
    in its own, so the books kept three."""

    def _own(self):
        return {'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A)),
                'b25.csv': _stmt(_YEAR, [_B], TRADES_H, _fill(_B))}

    def test_own_statements_and_a_combined_one(self):
        got, err = self._bought({**self._own(), 'ab_h2.csv': _stmt(
            _H2, [_A, _B], TRADES_H, _fill(_A), _fill(_B))})
        self.assertEqual(got, [10.0, 10.0], err)       # was 30 units

    def test_the_other_account_listed_first(self):
        got, err = self._bought({**self._own(), 'ab_h2.csv': _stmt(
            _H2, [_A, _B], TRADES_H, _fill(_B), _fill(_A))})
        self.assertEqual(got, [10.0, 10.0], err)

    def test_a_combined_statement_with_no_account_information(self):
        # The Account column alone names the two accounts.
        got, err = self._bought({**self._own(), 'ab_h2.csv': _stmt(
            _H2, [], TRADES_H, _fill(_A), _fill(_B))})
        self.assertEqual(got, [10.0, 10.0], err)

    def test_three_accounts(self):
        got, err = self._bought({
            **self._own(),
            'c25.csv': _stmt(_YEAR, [_C], TRADES_H, _fill(_C)),
            'abc_h2.csv': _stmt(_H2, [_A, _B, _C], TRADES_H, _fill(_C),
                                _fill(_A), _fill(_B))})
        self.assertEqual(got, [10.0, 10.0, 10.0], err)

    def test_one_account_holds_two_of_them(self):
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A), _fill(_A)),
            'b25.csv': _stmt(_YEAR, [_B], TRADES_H, _fill(_B)),
            'ab_h2.csv': _stmt(_H2, [_A, _B], TRADES_H, _fill(_A), _fill(_B),
                               _fill(_A))})
        self.assertEqual(got, [10.0, 10.0, 10.0], err)

    def test_a_second_export_of_the_combined_statement(self):
        both = _stmt(_H2, [_A, _B], TRADES_H, _fill(_A), _fill(_B))
        got, err = self._bought({**self._own(), 'ab_h2.csv': both,
                                 'ab_h2_again.csv': both})
        self.assertEqual(got, [10.0, 10.0], err)

    def test_a_combined_statement_alone_reads_as_before(self):
        rows, err = self._books({'ab_h2.csv': _stmt(
            _H2, [_A, _B], TRADES_H, _fill(_A), _fill(_B))})
        self.assertEqual(sorted(t['description'] for t in rows),
                         ['SYN', 'SYN [fill #2]'], err)

    def test_own_statements_alone_read_as_before(self):
        rows, err = self._books(self._own())
        self.assertEqual([t['description'] for t in rows], ['SYN', 'SYN'],
                         err)
        self.assertEqual(len({t['id'] for t in rows}), 1)

    def test_one_accounts_overlapping_statements_do_not_move(self):
        # The ordinary book: one account, the year, the half year and the
        # month, two alike fills in each.
        two = _fill(_A) + _fill(_A)
        rows, err = self._books({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, two),
            'a_h2.csv': _stmt(_H2, [_A], TRADES_H, two),
            'a_dec.csv': _stmt(_DEC, [_A], _NO_ACCT_H,
                               _fill(_A, col=False), _fill(_A, col=False))})
        self.assertEqual(sorted(t['description'] for t in rows),
                         ['SYN', 'SYN [fill #2]'], err)
        self.assertNotIn('dropped', err)


class TestARowRemovedBesideAnotherAccounts(_Books):
    """TJ-6274: a pass of the account's statements (the other detail level)
    removed A's row from a combined statement, and B's row kept the number
    it had beside it."""

    def test_the_other_level_books_the_first_accounts_fill(self):
        # (1) A's own statement lists the fill at the Order level, the
        # combined one both accounts' at the execution level, B's first.
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A)),
            'ab_h2.csv': _stmt(_H2, [_A, _B], TRADES_H,
                               _fill(_B, disc='Trade'),
                               _fill(_A, disc='Trade'))})
        self.assertEqual(got, [10.0, 10.0], err)       # was 10 units

    def test_the_other_accounts_own_statement_beside_it(self):
        # (2) with B's own statement too, at the execution level.
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A)),
            'ab_h2.csv': _stmt(_H2, [_A, _B], TRADES_H,
                               _fill(_A, disc='Trade'),
                               _fill(_B, disc='Trade')),
            'b25.csv': _stmt(_YEAR, [_B], TRADES_H, _fill(_B, disc='Trade'))})
        self.assertEqual(got, [10.0, 10.0], err)       # was 30 units

    def test_the_fills_at_two_levels_of_three_accounts(self):
        # Each account's own statement at the Order level, the combined
        # one at the execution level: three fills, each booked once.
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A)),
            'b25.csv': _stmt(_YEAR, [_B], TRADES_H, _fill(_B)),
            'c25.csv': _stmt(_YEAR, [_C], TRADES_H, _fill(_C)),
            'abc_h2.csv': _stmt(_H2, [_A, _B, _C], TRADES_H,
                                _fill(_C, disc='Trade'),
                                _fill(_B, disc='Trade'),
                                _fill(_A, disc='Trade'))})
        self.assertEqual(got, [10.0, 10.0, 10.0], err)


class TestAlikeIncomeOfTwoAccounts(_Books):
    """TJ-6275: the same for income rows. A and B are each paid 5.00 on one
    day: 10.00, not 15.00."""

    def _files(self, row, extra=None):
        more = (lambda a: '') if extra is None else extra
        return {
            'a25.csv': _stmt(_YEAR, [_A], _FII, _DIV_H, row(_A), more(_A)),
            'b25.csv': _stmt(_YEAR, [_B], _FII, _DIV_H, row(_B), more(_B)),
            'ab_h2.csv': _stmt(_H2, [_A, _B], _FII, _DIV_H, row(_A), row(_B),
                               more(_A + '+' + _B))}

    def _paid(self, files, action):
        rows, err = self._books(files)
        return round(sum(t['net_amount'] for t in rows
                         if t['action'] == action), 2), err

    def test_dividends(self):
        got, err = self._paid(self._files(_div), 'DIVIDEND')
        self.assertEqual(got, 10.0, err)               # was 15.00

    def test_payments_in_lieu(self):
        got, err = self._paid(self._files(
            lambda a: _div(a, what='Payment in Lieu of Dividend')),
            'DIVIDEND_IN_LIEU')
        self.assertEqual(got, 10.0, err)               # was 15.00

    def test_withholding(self):
        def tax(a):
            return _WHT_H + ''.join(_wht(x) for x in a.split('+'))
        files = self._files(_div, tax)
        got, err = self._paid(files, 'TAX')
        self.assertEqual(got, 1.5, err)                # was 2.25
        self.assertEqual(self._paid(files, 'DIVIDEND')[0], 10.0)

    def test_each_accounts_dividend_keeps_its_own_tax(self):
        # A's 5.00 less 0.75 and B's 5.00 less 1.25, where a third
        # statement names both: B's rows carry a fill mark, and its
        # dividend and tax were no longer paired (`tjs divs`: no net).
        from taxjson.bin.taxjson_merge2 import reconcile_dividend_tax
        rows, err = self._books({
            'a.csv': _stmt(_Q4, [_A], _FII, _DIV_H, _div(_A), _WHT_H,
                           _wht(_A)),
            'b.csv': _stmt(_Q4, [_B], _FII, _DIV_H, _div(_B), _WHT_H,
                           _wht(_B, -1.25)),
            'ab_nov.csv': _stmt(
                _period('November 1, 2025 - November 30, 2025'), [_A, _B],
                TRADES_H, _fill(_A, when='2025-11-10, 10:00:00'))})
        reconcile_dividend_tax(rows)
        self.assertEqual(sorted(t['net_amount'] for t in rows
                                if t['action'] == 'DIVIDEND'),
                         [3.75, 4.25], err)

    def test_one_account_paid_twice_and_the_other_once(self):
        got, err = self._paid({
            'a25.csv': _stmt(_YEAR, [_A], _FII, _DIV_H, _div(_A), _div(_A)),
            'b25.csv': _stmt(_YEAR, [_B], _FII, _DIV_H, _div(_B)),
            'ab_h2.csv': _stmt(_H2, [_A, _B], _FII, _DIV_H, _div(_B),
                               _div(_A), _div(_A))}, 'DIVIDEND')
        self.assertEqual(got, 15.0, err)

    def test_one_accounts_dividend_alone_reads_as_before(self):
        got, err = self._paid({
            'a25.csv': _stmt(_YEAR, [_A], _FII, _DIV_H, _div(_A)),
            'a_h2.csv': _stmt(_H2, [_A], _FII, _DIV_H, _div(_A))},
            'DIVIDEND')
        self.assertEqual(got, 5.0, err)


class TestRowsOfNoStatedAccount(_Books):
    """TJ-6276: rows whose statement does not give their account are the
    accounts' rows where it lists as many as the accounts it names have."""

    def _own(self):
        return {'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A)),
                'b25.csv': _stmt(_YEAR, [_B], TRADES_H, _fill(_B))}

    def test_blank_account_cells_in_a_combined_statement(self):
        # (2) of the entry: 20 units, not 30.
        got, err = self._bought({**self._own(), 'ab_h2.csv': _stmt(
            _H2, [_A, _B], TRADES_H, _fill(''), _fill(''))})
        self.assertEqual(got, [10.0, 10.0], err)

    def test_no_account_column_in_a_combined_statement(self):
        got, err = self._bought({**self._own(), 'ab_h2.csv': _stmt(
            _H2, [_A, _B], _NO_ACCT_H, _fill(_A, col=False),
            _fill(_A, col=False))})
        self.assertEqual(got, [10.0, 10.0], err)

    def test_one_cell_blank_and_one_given(self):
        got, err = self._bought({**self._own(), 'ab_h2.csv': _stmt(
            _H2, [_A, _B], TRADES_H, _fill(''), _fill(_A))})
        self.assertEqual(got, [10.0, 10.0], err)

    def test_a_row_is_its_execution_ids_accounts(self):
        ids = _stmt(_H2, [_A, _B], _XID_H, _fill(_A, xid='0001.aaa.01'),
                    _fill(_B, xid='0001.aaa.02'))
        blank = _stmt(_H2, [_A, _B], _XID_H, _fill('', xid='0001.aaa.02'),
                      _fill('', xid='0001.aaa.01'))
        got, err = self._bought({'ab.csv': ids, 'ab_blank.csv': blank})
        self.assertEqual(got, [10.0, 10.0], err)

    def test_a_row_with_another_execution_id_is_another_fill(self):
        # Its id is neither A's nor B's execution: no copy of either.
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], _XID_H,
                             _fill(_A, xid='0001.aaa.01')),
            'b25.csv': _stmt(_YEAR, [_B], _XID_H,
                             _fill(_B, xid='0001.aaa.02')),
            'ab_h2.csv': _stmt(_H2, [_A, _B], _XID_H,
                               _fill('', xid='0001.aaa.03'))})
        self.assertEqual(got, [10.0, 10.0, 10.0], err)

    def test_a_statement_naming_no_account_is_read_as_before(self):
        # One that lists both accounts' rows, beside each account's own
        # statement: read as before (20 when its file is the first), and
        # never refused.
        both = _stmt(_DEC, [], _NO_ACCT_H, _fill(_A, col=False),
                     _fill(_A, col=False))
        got, err = self._bought({**self._own(), '0_all.csv': both})
        self.assertEqual(got, [10.0, 10.0], err)
        self._books({**self._own(), 'x_all.csv': both})

    def test_a_statement_naming_no_account_beside_one_account(self):
        # A label of one account: the statement is its (TJ-2477).
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A), _fill(_A)),
            'x_dec.csv': _stmt(_DEC, [], _NO_ACCT_H, _fill(_A, col=False),
                               _fill(_A, col=False))})
        self.assertEqual(got, [10.0, 10.0], err)


class TestExecutionIdsInOneStatementOnly(_Books):
    """TJ-6278: execution ids number one account's alike fills, each
    account as if the label held it alone."""

    def test_ids_in_one_accounts_own_statement(self):
        # A one, B two (with ids in its own statement), C two: 50 units.
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A)),
            'b25.csv': _stmt(_YEAR, [_B], _XID_H,
                             _fill(_B, xid='0001.aaa.01'),
                             _fill(_B, xid='0001.aaa.02')),
            'c25.csv': _stmt(_YEAR, [_C], TRADES_H, _fill(_C), _fill(_C)),
            'abc_h2.csv': _stmt(_H2, [_A, _B, _C], TRADES_H, _fill(_A),
                                _fill(_B), _fill(_B), _fill(_C), _fill(_C))})
        self.assertEqual(got, [10.0] * 5, err)         # was 70 units

    def test_no_ids_at_all(self):
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A)),
            'b25.csv': _stmt(_YEAR, [_B], TRADES_H, _fill(_B), _fill(_B)),
            'ab_h2.csv': _stmt(_H2, [_A, _B], TRADES_H, _fill(_A), _fill(_B),
                               _fill(_B))})
        self.assertEqual(got, [10.0] * 3, err)         # was 40 units

    def test_ids_in_the_combined_statement(self):
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A)),
            'b25.csv': _stmt(_YEAR, [_B], TRADES_H, _fill(_B), _fill(_B)),
            'ab_h2.csv': _stmt(_H2, [_A, _B], _XID_H,
                               _fill(_A, xid='0001.aaa.01'),
                               _fill(_B, xid='0001.aaa.02'),
                               _fill(_B, xid='0001.aaa.03'))})
        self.assertEqual(got, [10.0] * 3, err)         # was 40 units

    def test_ids_in_every_statement(self):
        got, err = self._bought({
            'b25.csv': _stmt(_YEAR, [_B], _XID_H,
                             _fill(_B, xid='0001.aaa.03'),
                             _fill(_B, xid='0001.aaa.02')),
            'ab_h2.csv': _stmt(_H2, [_A, _B], _XID_H,
                               _fill(_A, xid='0001.aaa.01'),
                               _fill(_B, xid='0001.aaa.02'),
                               _fill(_B, xid='0001.aaa.03'))})
        self.assertEqual(got, [10.0] * 3, err)

    def test_one_accounts_ids_read_as_before(self):
        rows, err = self._books({
            'b25.csv': _stmt(_YEAR, [_B], _XID_H,
                             _fill(_B, xid='0001.aaa.02')),
            'b_dec.csv': _stmt(_DEC, [_B], _XID_H,
                               _fill(_B, xid='0001.aaa.01'),
                               _fill(_B, xid='0001.aaa.02'))})
        self.assertEqual(sorted(t['description'] for t in rows),
                         ['SYN', 'SYN [fill #2]'], err)

    def test_an_id_left_out_beside_cancelled_trades(self):
        # A bought 10 (id 01), and B 10 five times, three of them cancelled
        # (02, 04, 05): 30 held. The quarter lists all; December, in a
        # statement of both and in B's own, lists B's cancellations and
        # rebooks again, one id left out of the first. The cancellations
        # listed again take B's rows out of the quarter's: the row with no
        # id was the one left of its fill, and was read as another's copy
        # (20; TJ-6629's rule is for a security with no cancellation).
        when = '2025-11-10, 10:00:00'

        def buy(n, acct=_B):
            return _fill(acct, when=when, disc='Trade', xid=n)

        def off(n):
            return _ca(_B, 10, when=when, disc='Trade').rstrip('\n') + f',{n}\n'
        again = (off('02') + buy('{}') + off('04') + buy('05') + off('05')
                 + buy('06'))
        got, err = self._bought({
            'q4.csv': _stmt(_Q4, [_A, _B], _XID_H, buy('01', _A), buy('02'),
                            off('02'), buy('03'), buy('04'), off('04'),
                            buy('05'), off('05'), buy('06')),
            'd_dec.csv': _stmt(_DEC, [_A, _B], _XID_H, again.format('')),
            'k_dec.csv': _stmt(_DEC, [_B], _XID_H, again.format('03'))})
        self.assertEqual(got, [10.0] * 3, err)


class TestStatementsThatDoNotSettleIt(_Books):
    """Where the statements do not agree how many such rows each account
    has, or may give one account two numbers, every row is read as it was:
    a wrong reading books a trade twice or loses it."""

    def _gain(self, *rows):
        """Ten bought and sold by A, and by B, in `rows`' accounts."""
        return ''.join(_fill(a) + _trade(
            'SYN', '2025-12-20, 11:00:00', -10, 12, 120, -1, code='C',
            cur='CAD', acct=a, disc='Order') for a in rows)

    def test_one_number_in_the_heading_over_two_accounts_rows(self):
        # Both statements are headed by A's number alone; December's cells
        # give A's rows and B's, the year's has no Account column: the
        # same four rows. Six were booked.
        head = _stmt(_DEC, [_A], TRADES_H, self._gain(_A, _B))
        year = _stmt(_YEAR, [_A], _NO_ACCT_H, self._gain(_A, _A).replace(
            f'CAD,{_A},', 'CAD,'))
        got, err = self._bought({'dec.csv': head, 'yr.csv': year})
        self.assertEqual(got, [-10.0, -10.0, 10.0, 10.0], err)

    def test_execution_ids_of_three_fills(self):
        # A and B in one statement, A and C in the other, three ids: 30
        # bought. B's and C's were read as one account's.
        got, err = self._bought({
            'ab.csv': _stmt(_YEAR, [_A, _B], _XID_H,
                            _fill(_A, xid='0001.aaa.01'),
                            _fill(_B, xid='0001.aaa.02')),
            'ac.csv': _stmt(_YEAR, [_A, _C], _XID_H,
                            _fill(_A, xid='0001.aaa.01'),
                            _fill(_C, xid='0001.aaa.03'))})
        self.assertEqual(got, [10.0] * 3, err)
        self.assertNotIn('read as one account', err)

    def test_an_account_given_a_new_number(self):
        # The older statement gives the row to B; the year's names A and
        # B, covers the day and lists it under A: one row, one dividend.
        year = _stmt(_YEAR, [_A, _B], TRADES_H, _fill(_A), _DIV_H, _div(_A))
        for accts in ([_B], [_A, _B]):
            with self.subTest(accts=len(accts)):
                rows, err = self._books({
                    'q4.csv': _stmt(_Q4, accts, TRADES_H, _fill(_B), _DIV_H,
                                    _div(_B)), 'y25.csv': year})
                self.assertEqual(len(rows), 2, err)

    def test_two_statements_sharing_an_account_that_has_no_such_row(self):
        # (A, B) lists A's row, (B, C) C's: two accounts' rows (TJ-6279,
        # open), or one account's that IB gave a new number. Once.
        got, err = self._bought({
            'ab_h2.csv': _stmt(_H2, [_A, _B], TRADES_H, _fill(_A)),
            'bc_q4.csv': _stmt(_Q4, [_B, _C], TRADES_H, _fill(_C))})
        self.assertEqual(got, [10.0], err)

    def test_a_cell_that_is_not_the_number(self):
        # The Account cell holds an alias, or the number written another
        # way; Account Information names the account. 10 bought, 5 paid.
        for cell in ('Main', _A.lower(), 'U***4567', f'{_A} (Main)'):
            for accts in ([_A], [_A, _B]):
                with self.subTest(cell=cell, accts=len(accts)):
                    rows, err = self._books({
                        'q4.csv': _stmt(_Q4, [_A], TRADES_H, _fill(_A),
                                        _DIV_H, _div(_A)),
                        'y25.csv': _stmt(_YEAR, accts, TRADES_H, _fill(cell),
                                         _DIV_H, _div(cell))})
                    self.assertEqual(len(rows), 2, err)

    def test_one_statement_lists_more_of_an_accounts_rows(self):
        # December's statement of both gives B two rows, B's own of the
        # year one: they do not agree, and the rows keep their marks.
        rows, err = self._books({
            'b25.csv': _stmt(_YEAR, [_B], TRADES_H, _fill(_B)),
            'ab_dec.csv': _stmt(_DEC, [_A, _B], TRADES_H, _fill(_B),
                                _fill(_A), _fill(_B))})
        self.assertEqual(sorted(t['description'] for t in rows),
                         ['SYN', 'SYN [fill #2]', 'SYN [fill #3]'], err)

    def test_a_security_with_a_cancelled_trade(self):
        # A's fill is cancelled in A's own statement, B's alike fill is
        # in the other two: 20 where 10 (TJ-6274, open), as before. The
        # cancelled trade of another security changes nothing.
        ab = _stmt(_H2, [_A, _B], TRADES_H, _fill(_A), _fill(_B))
        b = _stmt(_YEAR, [_B], TRADES_H, _fill(_B))
        got, err = self._bought({
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, _fill(_A), _ca(_A, 10)),
            'ab_h2.csv': ab, 'b25.csv': b})
        self.assertEqual(got, [10.0, 10.0], err)
        other = (_fill(_A) + _ca(_A, 10)).replace('SYN', 'ZYQ')
        got, err = self._bought({
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, _fill(_A), other),
            'ab_h2.csv': ab, 'b25.csv': b})
        self.assertEqual(got, [10.0, 10.0], err)

    def test_a_cancelled_trade_of_a_symbol_with_a_lower_case_letter(self):
        # A bought 10 and sold 10. B's 10 is cancelled in January and
        # rebooked alike, the rebook cancelled in February: none is held.
        # Ten were where the export writes SYNa, and not for SYN.
        ca = _trade('SYN', _WHEN, -10, 10, 100, 1, code='Ca', cur='CAD',
                    acct=_B, disc='Order')
        sold = _trade('SYN', '2025-12-20, 11:00:00', -10, 12, 120, -1,
                      code='C', cur='CAD', acct=_A, disc='Order')
        for sym in ('SYN', 'SYNa'):
            with self.subTest(sym=sym):
                got, err = self._bought({n: t.replace('SYN', sym) for n, t in {
                    'a.csv': _stmt(_DEC, [_A, _B], TRADES_H, _fill(_A),
                                   _fill(_B), sold),
                    'b.csv': _stmt(_JAN, [_A, _B], TRADES_H, ca, _fill(_B)),
                    'c.csv': _stmt(_FEB, [_B], TRADES_H, ca)}.items()})
                self.assertEqual(sum(got), 0.0, err)

    def test_a_corporate_action_with_a_cancelled_one(self):
        # One statement lists a takeover (or a stock dividend) of 10 for A
        # and for B, a later one A's cancellation of it, B's own statement
        # B's: one row of 10. The undo takes B's row, alike to A's, out of
        # the first; the one left was numbered as A's, beside B's own. The
        # cancellation is dated as the event, or days after it.
        for what, sign in (('Merged(Acquisition) FOR CAD 12.00 PER SHARE', -1),
                           ('Stock Dividend CA9990001001 11 for 10', 1)):
            for when in ('2025-12-15', '2026-01-20'):
                with self.subTest(what=what, when=when):
                    def row(acct, n, on='2025-12-15', code=''):
                        return (f'Corporate Actions,Data,{acct},Stocks,CAD,'
                                f'{on},"{on}, 20:25:00","SYN(CA9990001001) '
                                f'{what} (SYN, SYN CORP, CA9990001001)",'
                                f'{n * sign},{max(0, -12 * n * sign)},'
                                f'{max(0, 12 * n * sign)},0,{code}\n')
                    got, err = self._bought({
                        'ab.csv': _stmt(_DEC, [_A, _B], _CORP_H, row(_A, 10),
                                        row(_B, 10)),
                        'b_12m.csv': _stmt(_YEAR, [_B], _CORP_H, row(_B, 10)),
                        'jan.csv': _stmt(_JAN, [_A], _CORP_H,
                                         row(_A, -10, when, 'Ca'))})
                    self.assertEqual(got, [10.0 * sign], err)

    def test_a_transfer_with_a_cancelled_one(self):
        # A and B each move 10 in on the 15th. B's is cancelled and entered
        # again in January; February cancels A's, enters it again and
        # cancels B's for good: 10 moved in. 20 were booked.
        def row(acct, n, code=''):
            return (f'Transfers,Data,{acct},Stocks,CAD,SYN,2025-12-15,ATON,'
                    f'In,OTHER CO,99900099,{n},--,{12 * n},0,0,{code}\n')
        rows, err = self._books({
            'x_feb.csv': _stmt(_FEB, [_A, _B], _XFER_H, row(_A, -10, 'Ca'),
                               row(_A, 10), row(_B, -10, 'Ca')),
            'a_dec.csv': _stmt(_DEC, [_A, _B], _XFER_H, row(_A, 10),
                               row(_B, 10)),
            'z_jan.csv': _stmt(_JAN, [_B], _XFER_H, row(_B, -10, 'Ca'),
                               row(_B, 10))}, '--transfers')
        self.assertEqual([(t['action'], t['quantity']) for t in rows],
                         [('TRANSFER', 10.0)], err)


class TestAnOrderListedTwoWaysWhereNoLevelIsNamed(_Books):
    """TJ-6128, TJ-6277: a statement whose Trades rows name no detail
    level lists an order's row, another the order's executions. No pass
    reads the two as one fill and both are booked, as before: which rows
    are right is not decided here. It is said, in one ATTENTION line
    naming the two statements, the security and the day."""

    SAID = ' — the same order may be booked twice.'

    def _year(self, *rows, accts=(_A,)):
        """The year's statement, its Trades header with no level column."""
        return _stmt(_YEAR, list(accts), _NO_LEVEL_H, _unlevelled(*rows))

    def _execs(self, acct=_A, when=_WHEN):
        return (_fill(acct, 4, 'Trade', when=when.replace('10:00', '09:59')),
                _fill(acct, 6, 'Trade', when=when))

    def test_an_order_row_beside_its_executions(self):
        got, err = self._bought({
            'a25.csv': self._year(_fill(_A)),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, *self._execs())})
        self.assertEqual(got, [4.0, 6.0, 10.0], err)   # 20 where 10, as before
        self.assertIn('warning: ATTENTION: a25.csv and a_dec.csv: SYN.TO on '
                      '2025-12-15' + self.SAID, err)
        self.assertIn('export both statements again at one named detail '
                      'level (Order)', err)

    def test_a_blank_level_cell(self):
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A, disc='')),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, *self._execs())})
        self.assertEqual(got, [4.0, 6.0, 10.0], err)
        self.assertIn(self.SAID, err)

    def test_the_executions_at_no_named_level(self):
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A)),
            'a_dec.csv': _stmt(_DEC, [_A], _NO_LEVEL_H,
                               _unlevelled(*self._execs()))})
        self.assertEqual(got, [4.0, 6.0, 10.0], err)
        self.assertIn(self.SAID, err)

    def test_neither_statement_names_a_level(self):
        # TJ-6277.
        got, err = self._bought({
            'a25.csv': self._year(_fill(_A)),
            'a_dec.csv': _stmt(_DEC, [_A], _NO_LEVEL_H,
                               _unlevelled(*self._execs()))})
        self.assertEqual(got, [4.0, 6.0, 10.0], err)
        self.assertEqual(err.count(self.SAID), 1, err)

    def test_beside_a_combined_statement_holding_anothers_alike_rows(self):
        # A's order is listed two ways. B's purchases are alike to A's
        # order row and to A's execution; the statements do not agree on
        # A's rows, so B's 10 of 10:00 is read as the order's copy, as
        # before (TJ-6116).
        got, err = self._bought({
            'a25.csv': self._year(_fill(_A)),
            'ab_h2.csv': _stmt(_H2, [_A, _B], TRADES_H, *self._execs(),
                               _fill(_B, 10, 'Trade', when=_EARLY),
                               _fill(_B, 10, 'Trade'))})
        self.assertEqual(got, [4.0, 6.0, 10.0, 10.0], err)
        self.assertIn('ATTENTION: a25.csv and ab_h2.csv: SYN.TO on '
                      '2025-12-15' + self.SAID, err)

    def test_beside_a_third_statement_that_is_a_copy_of_one(self):
        got, err = self._bought({
            'a25.csv': self._year(_fill(_A)),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, *self._execs()),
            'a_q4.csv': _stmt(_Q4, [_A], TRADES_H, *self._execs())})
        self.assertEqual(got, [4.0, 6.0, 10.0], err)
        self.assertIn('ATTENTION: a25.csv and a_dec.csv:', err)
        self.assertIn('ATTENTION: a25.csv and a_q4.csv:', err)
        self.assertEqual(err.count(self.SAID), 2, err)

    def test_statements_naming_no_account(self):
        got, err = self._bought({
            'x25.csv': _stmt(_YEAR, [], _NO_LEVEL_H.replace('Account,', ''),
                             _unlevelled(_fill(_A, col=False))),
            'x_dec.csv': _stmt(_DEC, [], _NO_ACCT_H, *(
                r.replace(f'CAD,{_A},', 'CAD,', 1) for r in self._execs()))})
        self.assertEqual(got, [4.0, 6.0, 10.0], err)
        self.assertIn(self.SAID, err)

    def test_two_days_are_one_line(self):
        later = '2025-12-16, 10:00:00'
        got, err = self._bought({
            'a25.csv': self._year(_fill(_A), _fill(_A, when=later)),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, *self._execs(),
                               *self._execs(when=later))})
        self.assertEqual(sum(got), 40.0, err)
        self.assertIn('a25.csv and a_dec.csv: SYN.TO on 2025-12-15 (and 1 '
                      'more of the kind)' + self.SAID, err)
        self.assertEqual(err.count(self.SAID), 1, err)

    def test_what_a_cancellation_left_is_compared(self):
        # The year's row of 10 less 2 cancelled; December's executions,
        # the second cancelled in part too: 8 and 8.
        got, err = self._bought({
            'a25.csv': self._year(_fill(_A), _ca(_A, 2)),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, *self._execs(),
                               _ca(_A, 2, 'Trade'))})
        self.assertEqual(got, [4.0, 4.0, 8.0], err)
        self.assertIn(self.SAID, err)

    # --- nothing said -----------------------------------------------------

    def test_true_copies_at_no_named_level_say_nothing(self):
        rows = _unlevelled(*self._execs())
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], _NO_LEVEL_H, rows),
            'a_dec.csv': _stmt(_DEC, [_A], _NO_LEVEL_H, rows)})
        self.assertEqual(got, [4.0, 6.0], err)
        self.assertNotIn('booked twice', err)

    def test_a_cancellation_in_one_of_the_two_listings(self):
        # The order's row of 10 with IB's cancellation of 2 (8 booked)
        # beside its executions, listed before the cancellation: 18
        # booked where 8 are held. The totals differ by the
        # cancellation alone (nothing was said).
        for ca_in, got in (('a25.csv', [4.0, 6.0, 8.0]),
                           ('a_dec.csv', [4.0, 4.0, 10.0])):
            with self.subTest(ca_in=ca_in):
                year = [_fill(_A)] + ([_ca(_A, 2)] if ca_in == 'a25.csv'
                                      else [])
                dec = list(self._execs()) + (
                    [_ca(_A, 2, 'Trade')] if ca_in == 'a_dec.csv' else [])
                rows, err = self._bought({
                    'a25.csv': self._year(*year),
                    'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, *dec)})
                self.assertEqual(rows, got, err)
                self.assertEqual(err.count(self.SAID), 1, err)
                self.assertIn('of the same units and amount, before the '
                              'cancellations (Ca) that one of them holds (an '
                              "order's row in one", ' '.join(err.split()))

    def test_a_cancellation_in_both_listings_reads_as_before(self):
        # 8 in each: said as it was, in the same words.
        got, err = self._bought({
            'a25.csv': self._year(_fill(_A), _ca(_A, 2)),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, *self._execs(),
                               _ca(_A, 2, 'Trade'))})
        self.assertEqual(got, [4.0, 4.0, 8.0], err)
        self.assertEqual(err.count(self.SAID), 1, err)
        self.assertNotIn('before the cancellations', err)

    def test_a_fill_cancelled_in_part_beside_its_whole_copy_is_no_order(self):
        # One row in each, alike as listed: the fill cancelled in part
        # beside its older copy (TJ-6149), not an order listed two ways.
        got, err = self._bought({
            'a25.csv': self._year(_fill(_A), _ca(_A, 2)),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, _fill(_A))})
        self.assertNotIn(self.SAID, err)

    def test_the_same_rows_at_a_named_level_say_nothing(self):
        got, err = self._bought({
            'a25.csv': self._year(*self._execs()),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, *self._execs())})
        self.assertEqual(got, [4.0, 6.0], err)
        self.assertNotIn('booked twice', err)

    def test_another_accounts_rows_say_nothing(self):
        got, err = self._bought({
            'a25.csv': self._year(_fill(_A)),
            'b_dec.csv': _stmt(_DEC, [_B], TRADES_H, *self._execs(_B))})
        self.assertEqual(got, [4.0, 6.0, 10.0], err)
        self.assertNotIn('booked twice', err)

    def test_two_named_levels_say_nothing(self):
        # The Order row covers its executions exactly (pass 5).
        got, err = self._bought({
            'a25.csv': _stmt(_YEAR, [_A], TRADES_H, _fill(_A)),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, *self._execs())})
        self.assertEqual(got, [10.0], err)
        self.assertNotIn('booked twice', err)

    def test_rows_of_other_totals_say_nothing(self):
        # Another order of the day: 10 and 12 are not one order twice.
        got, err = self._bought({
            'a25.csv': self._year(_fill(_A)),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H,
                               _fill(_A, 12, 'Trade', when=_EARLY))})
        self.assertEqual(got, [10.0, 12.0], err)
        self.assertNotIn('booked twice', err)


class TestTheDoubtsOnTheConsoleOfARun(unittest.TestCase):
    """A plain `tjs run` shows a warning as one line: its headline and a
    command. The line says there what is doubted, within the width, and
    the command that checks it; the rest is in --details."""

    CASES = {
        'the same order': (2025, {
            'a25.csv': _stmt(_YEAR, [_A], _NO_LEVEL_H,
                             _unlevelled(_fill(_A))),
            'a_dec.csv': _stmt(_DEC, [_A], TRADES_H, _fill(_A, 4, 'Trade'),
                               _fill(_A, 6, 'Trade'))},
            'Warning: SYN.TO on 2025-12-15 may be booked twice',
            ': the same order (a25.csv and a_dec.csv) — `tjs sanity`',
            'export both statements again at one named detail level'),
    }

    def _run(self, name, *args, width):
        from _support.cli_inproc import inproc_let_go
        from _support.suite_projects import accounts_files_project
        year, files, _doubt, _more, _rest = self.CASES[name]
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        accounts_files_project(
            td.name, year=year,
            files={f'margin/{fn}': text for fn, text in files.items()})
        code, out, err = inproc_let_go(td.name, 'run', '--no-input', *args,
                                       env={'TAXJSON_WIDTH': str(width)})
        self.assertEqual(code, 0, (out + err)[-2000:])
        return out + err

    def test_the_one_line_says_the_doubt_and_the_command(self):
        for name, (_y, _f, doubt, more, rest) in self.CASES.items():
            for width in (80, 117):
                with self.subTest(case=name, width=width):
                    said = [ln for ln in self._run(name, width=width)
                            .splitlines() if 'SYN.TO on 2025-12-15' in ln]
                    self.assertEqual(len(said), 1, said)
                    (one,) = said
                    self.assertLessEqual(len(one), width, one)
                    # The doubt, whole, before anything is cut.
                    if width == 117:
                        self.assertEqual(one, doubt + more)
                    else:
                        self.assertTrue(one.startswith(doubt), one)
                        self.assertTrue(one.endswith(' ... — `tjs sanity`'),
                                        one)
                    self.assertNotIn(rest, one)

    def test_the_rest_is_in_details(self):
        for name, (_y, _f, _doubt, _more, rest) in self.CASES.items():
            with self.subTest(case=name):
                text = ' '.join(self._run(name, '--details',
                                          width=117).split())
                self.assertIn(rest, text)
                self.assertIn('`tjs sanity`', text)
