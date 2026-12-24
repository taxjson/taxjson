"""One IB fill in an Order-level statement and in an overlapping statement of
the account exported at the Trade (execution) level (backlog TJ-6042). Each
statement was read at its own level and the books' dedup matches copies row
by row, so the Order row and its execution rows were both booked: 20 shares
where 10 were bought. The execution rows are set aside where the other
statement's Order rows match them exactly (category, symbol, currency, broker
account, day, and the units, proceeds and fees bought and sold); anything less
is refused, naming the two statements. A cancellation (`Ca`) of the fill in
either statement, or another statement's of its execution rows, is held to
what each statement books after it. One statement at both levels is held to
the same test (TJ-6088): equal daily nets took a round trip for one leg of it.
Synthetic data only; account ids are fake (pii-ok).
"""
import unittest

from _support.ib_brokerage_base import _A, _B, _Brokerage, _Y2025, _period
from _support.ib_statement_rows import HEAD, TRADES_H, _parse_ib, _trade
from taxjson.cli.main import _FAIL_HEAD_MAX, _failure_headline
from taxjson.lib.brokerages.base import BrokerageParseError

_DAY = '2025-12-15'
_DEC = _period('December 1, 2025 - December 31, 2025')
_JAN = _period('January 1, 2026 - January 31, 2026')
_INFO = 'Account Information,Header,Field Name,Field Value\n'
_BOTH = _INFO + f'Account Information,Data,Accounts Included,"{_A}, {_B}"\n'
_FILL = 'SYN (CAD, account U1***) on 2025-12-15: '


def _row(qty, when='10:00:00', disc='Order', acct=_A, price=10, comm=None, code='O'):
    return _trade('SYN', f'{_DAY}, {when}', qty, price, -price * qty,
                  -abs(qty) / 10 if comm is None else comm,
                  code=code, cur='CAD', acct=acct, disc=disc)


def _ca(qty, when='10:00:00', disc='Order', comm=None):
    """A cancellation (Ca) of `qty` units bought, its commission refunded."""
    return _row(qty, when, disc, comm=abs(qty) / 10 if comm is None else comm, code='Ca')


_ORDER = _row(10)
_EXECS = _row(4, '09:59:00', 'Trade') + _row(6, disc='Trade')


def _stmt(*rows, period=_Y2025, head=''):
    return HEAD + period + head + TRADES_H + ''.join(rows)


def _units(rows):
    return sorted(t['quantity'] for t in rows if t['action'] == 'BUYSELL')


class TestOneFillAtTwoDetailLevels(_Brokerage):
    """A fill is booked once whatever detail level each statement holding
    it was exported at; a match short of exact is refused."""

    _SET_ASIDE = ("2 execution-level Trades row(s) of SYN (CAD) on 2025-12-15 are "
                  "the fill year.csv lists at the Order level — set aside: one fill, "
                  "booked once")

    def test_the_order_row_stands_for_its_execution_rows_in_another_statement(self):
        # The entry's case: the year at the Order level, December at the
        # Trade level. Either order of the files.
        for names in (('year.csv', 'dec.csv'), ('dec.csv', 'year.csv')):
            with self.subTest(first=names[0]):
                texts = {'year.csv': _stmt(_ORDER), 'dec.csv': _stmt(_EXECS, period=_DEC)}
                rows, err = self._books({n: texts[n] for n in names})
                self.assertEqual(_units(rows), [10.0], err)
                self.assertEqual([t['net_amount'] for t in rows], [101.0], err)
                self.assertIn(self._SET_ASIDE, err)

    def test_a_statement_at_both_levels_beside_one_at_the_trade_level(self):
        rows, err = self._books({'year.csv': _stmt(_ORDER, _EXECS),
                                 'dec.csv': _stmt(_EXECS, period=_DEC)})
        self.assertEqual(_units(rows), [10.0], err)

    def test_two_statements_at_one_level_are_left_to_the_books(self):
        # Copies of one level: the books' dedup keeps one, nothing set aside.
        for level, want in (('Order', [10.0]), ('Trade', [4.0, 6.0])):
            with self.subTest(level):
                rows = _ORDER if level == 'Order' else _EXECS
                kept, err = self._books({'year.csv': _stmt(rows),
                                         'dec.csv': _stmt(rows, period=_DEC)})
                self.assertEqual(_units(kept), want, err)
                self.assertNotIn('set aside', err)

    def test_another_accounts_fill_is_its_own(self):
        # B's execution rows in its own statement beside a combined
        # statement's Order row of A: two fills, both booked.
        rows, err = self._books({
            'ab.csv': _stmt(_ORDER, head=_BOTH),
            'b_dec.csv': _stmt(_row(4, '09:59:00', 'Trade', _B), _row(6, disc='Trade', acct=_B),
                               period=_DEC)})
        self.assertEqual(_units(rows), [4.0, 6.0, 10.0], err)
        self.assertNotIn('set aside', err)

    def test_a_partial_cover_is_refused(self):
        # The execution rows add up to less, or more, than the Order row,
        # or another split of bought and sold: no row dropped, none doubled.
        # The reason comes first: the run's last line repeats the error's
        # headline, cut to its width.
        for name, execs, said in (
                ('less', _row(4, '09:59:00', 'Trade'),
                 'the execution rows buy 4 and sell 0, the Order rows 10 and 0'),
                ('more', _EXECS + _row(5, '10:01:00', 'Trade'),
                 'the execution rows buy 15 and sell 0, the Order rows 10 and 0'),
                ('sides', _row(4, '09:59:00', 'Trade') + _row(-4, '10:01:00', 'Trade'),
                 'the execution rows buy 4 and sell 4, the Order rows 10 and 10'),
                # The units alike, the money not (TJ-6088).
                ('proceeds', _row(4, '09:59:00', 'Trade', price=11)
                 + _row(6, disc='Trade', price=11),
                 "the execution rows' proceeds are -110.00 on buys and "
                 "0.00 on sells, the Order rows' -100.00 and 0.00")):
            with self.subTest(name):
                order = _ORDER + (_row(-10, '10:02:00') if name == 'sides' else '')
                r = self._parse({'year.csv': _stmt(order), 'dec.csv': _stmt(execs, period=_DEC)})
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertEqual(_failure_headline(r.stderr), _FILL + said)
                self.assertLessEqual(len(_FILL + said), _FAIL_HEAD_MAX)
                self.assertIn(said + ' — dec.csv lists these Trades Stocks rows at the '
                              'execution level (Trade rows) and year.csv at the Order level, '
                              'statements that overlap on that day', r.stderr)
                self.assertIn('Export both statements at one detail level (Order)', r.stderr)

    def test_units_are_written_whole(self):
        # Seven digits each, one apart: `:g` wrote both as 1.23457e+06.
        r = self._parse({'year.csv': _stmt(_row(1234568)),
                         'dec.csv': _stmt(_row(1234567, disc='Trade'), period=_DEC)})
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn('the execution rows buy 1,234,567 and sell 0, the Order rows '
                      '1,234,568 and 0', r.stderr)

    def test_rows_naming_no_account_in_a_statement_of_two_are_refused(self):
        # A combined statement's execution rows with a blank Account: they
        # may be B's fill, not A's.
        r = self._parse({
            'year.csv': _stmt(_ORDER),
            'ab_dec.csv': _stmt(_row(4, '09:59:00', 'Trade', ''), _row(6, disc='Trade', acct=''),
                                period=_DEC, head=_BOTH)})
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn('a statement of several accounts names none on these rows', r.stderr)

    @staticmethod
    def _refund(qty, amount):
        return ('Commission Adjustments,Header,Currency,Account,Date,Description,Amount\n'
                f'Commission Adjustments,Data,CAD,{_A},2025-12-20,'
                f'"Refund (SYN, {qty}, 2025-12-15)",{amount}\n')

    def test_a_refund_folded_into_an_execution_row_is_refused(self):
        # The refund names the 4-share execution: its own statement folds it
        # there, and dropping the row would drop the refund.
        r = self._parse({'year.csv': _stmt(_ORDER),
                         'dec.csv': _stmt(_EXECS, period=_DEC) + self._refund(4, 0.1)})
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn(_FILL + 'a commission refund names one of the execution rows',
                      r.stderr)

    def test_a_refund_kept_beside_its_fold_in_the_other_statement_is_refused(self):
        # Two alike executions: their statement keeps the refund as its FEE
        # row, and the Order-level statement folds the same refund into its
        # Order row. Setting the executions aside left the refund booked
        # twice: 20 at 201.50 and a FEE row of -0.50.
        order = _trade('SYN', f'{_DAY}, 10:00:00', 20, 10, -200, -2, cur='CAD', acct=_A)
        execs = (_row(10, disc='Trade') + _row(10, '10:00:01', 'Trade'))
        r = self._parse({'year.csv': _stmt(order) + self._refund(10, 0.5),
                         'dec.csv': _stmt(execs, period=_DEC) + self._refund(10, 0.5)})
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn(_FILL + 'a commission refund names one of the execution rows',
                      r.stderr)
        # The refund in the execution-level statement alone: its FEE row is
        # the one copy, booked once beside the Order row.
        rows, err = self._books({'year.csv': _stmt(order),
                                 'dec.csv': _stmt(execs, period=_DEC) + self._refund(10, 0.5)})
        self.assertEqual(sorted((t['action'], t['quantity'], t['net_amount']) for t in rows),
                         [('BUYSELL', 20.0, 202.0), ('FEE', 0.0, -0.5)], err)

    def test_a_refund_both_statements_keep_is_booked_once(self):
        # Two alike orders of one execution each, the refund naming 10 in
        # both statements: each keeps it as its FEE row, copies of one
        # another, the dedup books one. Not a refund booked twice.
        rows, err = self._books({
            'year.csv': _stmt(_ORDER, _ORDER) + self._refund(10, 0.5),
            'dec.csv': _stmt(_row(10, disc='Trade'), _row(10, disc='Trade'), period=_DEC)
            + self._refund(10, 0.5)})
        self.assertEqual(sorted((t['action'], t['quantity'], t['net_amount']) for t in rows),
                         [('BUYSELL', 10.0, 101.0), ('BUYSELL', 10.0, 101.0),
                          ('FEE', 0.0, -0.5)], err)
        self.assertIn(self._SET_ASIDE, err)
        # Beside them an order of 5 the year folds another refund into:
        # not the refund the executions keep.
        rows, err = self._books({
            'year.csv': _stmt(_ORDER, _ORDER, _row(5, '11:00:00'))
            + self._refund(10, 0.5) + self._refund(5, 0.2).split('\n', 1)[1],
            'dec.csv': _stmt(_row(10, disc='Trade'), _row(10, disc='Trade'),
                             _row(5, '11:00:00', 'Trade'), period=_DEC) + self._refund(10, 0.5)})
        self.assertEqual(sorted((t['action'], t['quantity'], t['net_amount']) for t in rows),
                         [('BUYSELL', 5.0, 50.3), ('BUYSELL', 10.0, 101.0),
                          ('BUYSELL', 10.0, 101.0), ('FEE', 0.0, -0.5)], err)


class TestCancellationsAtTwoDetailLevels(_Brokerage):
    """TJ-6042: a fill at two detail levels across statements, with a
    cancellation (`Ca`). Each statement nets its own cancellations, and the
    account's pass removes the copies another statement cancelled. The
    execution rows as read are set aside (the Order-level statement holds
    them, and its own cancellations); where a cancellation is among them
    or changed them, every row their statement booked of the fill is set
    aside only where it comes to what the Order-level statement books
    (units and money bought and sold, the commission kept). Deciding on
    the rows read set aside one execution and left a reduced one, or lost
    a cancellation with the row it was applied to, with a note saying
    "booked once"."""

    def _refused(self, files, said):
        r = self._parse(files)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn(_FILL + said + ' — d.csv lists these Trades Stocks rows at the execution '
                      'level (Trade rows) and y.csv at the Order level', r.stderr)

    def test_a_cancellation_is_applied_once(self):
        for name, files, want in (
                # IB cancelled 2 of the 6-share execution: each statement
                # alone books 8 at 80.80; the change booked 12 at 121.20.
                ('part of one execution',
                 {'y.csv': _stmt(_ORDER, _ca(-2, comm=0.2)),
                  'd.csv': _stmt(_EXECS, _ca(-2, disc='Trade', comm=0.2), period=_DEC)},
                 [('BUYSELL', 8.0, 80.8)]),
                # A cancellation and its rebooking at a new price.
                ('cancelled and rebooked',
                 {'y.csv': _stmt(_ORDER, _ca(-10), _row(10, '10:00:05', price=9.9)),
                  'd.csv': _stmt(_row(10, disc='Trade'), _ca(-10, disc='Trade'),
                                 _row(10, '10:00:05', 'Trade', price=9.9), period=_DEC)},
                 [('BUYSELL', 10.0, 100.0)]),
                # The month exported before the bust, the year after it: the
                # year's Order rows hold all the month's do, and the bust.
                ('in the Order-level statement alone',
                 {'y.csv': _stmt(_ORDER, _ca(-10)), 'd.csv': _stmt(_EXECS, period=_DEC)},
                 []),
                # The whole fill busted, half its commission kept: once, not
                # the executions' kept commissions beside the order's.
                ('busted, commission kept',
                 {'y.csv': _stmt(_ORDER, _ca(-10, comm=0.5)),
                  'd.csv': _stmt(_EXECS, _ca(-4, '09:59:00', 'Trade', comm=0.2),
                                 _ca(-6, disc='Trade', comm=0.3), period=_DEC)},
                 [('FEE', 0.0, 0.5)])):
            with self.subTest(name):
                rows, err = self._books(files)
                self.assertEqual(sorted((t['action'], t['quantity'], t['net_amount'])
                                        for t in rows), want, err)

    def test_a_cancellation_of_the_execution_rows_alone_is_refused(self):
        for name, files, said in (
                # A January statement cancels the 4-share execution (dated
                # back): applied to it, then the rest of the executions set
                # aside, the cancellation lost: 10 where 6 are held.
                ('another statement', {
                    'y.csv': _stmt(_ORDER), 'd.csv': _stmt(_EXECS, period=_DEC),
                    'j.csv': _stmt(_ca(-4, '09:59:00', 'Trade'), period=_JAN)},
                 'after the cancellations (Ca), the execution rows book 6 bought and '
                 '0 sold, the Order rows 10 and 0'),
                ('the execution-level statement', {
                    'y.csv': _stmt(_ORDER),
                    'd.csv': _stmt(_EXECS, _ca(-4, '09:59:00', 'Trade'), period=_DEC)},
                 'after the cancellations (Ca), the execution rows book 6 bought and '
                 '0 sold, the Order rows 10 and 0'),
                # Every execution cancelled: no row of the fill is left to
                # find it by, and the Order row stood alone.
                ('the execution-level statement, every execution', {
                    'y.csv': _stmt(_ORDER),
                    'd.csv': _stmt(_EXECS, _ca(-4, '09:59:00', 'Trade'), _ca(-6, disc='Trade'),
                                   period=_DEC)},
                 'after the cancellations (Ca), the execution rows book 0 bought and '
                 '0 sold, the Order rows 10 and 0'),
                # A cancellation at another price pairs none of the
                # executions: read as a sale of 6, which the year lacks.
                ('the execution-level statement, a cancellation pairing none', {
                    'y.csv': _stmt(_ORDER),
                    'd.csv': _stmt(_EXECS, _row(-6, disc='Trade', price=10.5, comm=0.6, code='Ca'),
                                   period=_DEC)},
                 'after the cancellations (Ca), the execution rows book 10 bought and '
                 '6 sold, the Order rows 10 and 0')):
            with self.subTest(name):
                self._refused(files, said)

    def test_cancellations_booked_otherwise_at_the_two_levels_are_refused(self):
        for name, files, said in (
                # IB kept half the cancelled execution's commission, and none
                # of the order's: the year's book would lose the FEE row.
                ('the commission kept', {
                    'y.csv': _stmt(_ORDER, _ca(-6)),
                    'd.csv': _stmt(_EXECS, _ca(-6, disc='Trade', comm=0.3), period=_DEC)},
                 'after the cancellations (Ca), the commission kept on cancelled trades is '
                 '0.30 at the execution level and 0.00 at the Order level'),
                # The executions cost 37.00 and 63.00 (the order's 100.00);
                # the month cancels the dearer, the year 6 at the average.
                ('another execution cancelled', {
                    'y.csv': _stmt(_ORDER, _ca(-6)),
                    'd.csv': _stmt(_row(4, '09:59:00', 'Trade', price=9.25),
                                   _row(6, disc='Trade', price=10.5),
                                   _row(-6, disc='Trade', price=10.5, comm=0.6, code='Ca'),
                                   period=_DEC)},
                 'after the cancellations (Ca), the execution rows book 37.40 on buys and '
                 '0.00 on sells, the Order rows 40.40 and 0.00')):
            with self.subTest(name):
                self._refused(files, said)

    def test_a_cancellation_alone_lists_no_fill_at_its_level(self):
        # A statement whose rows of the fill on a day of its period are a
        # cancellation alone holds no listing of the fill at that level: its
        # rows are read as before TJ-6042's pass, the cancellation's leg
        # beside the fill.
        for name, files, want in (
                ('at the Order level', {
                    'y.csv': _stmt(_ca(-10)), 'd.csv': _stmt(_EXECS, period=_DEC)},
                 [('BUYSELL', -10.0, 101.0), ('BUYSELL', 4.0, 40.4), ('BUYSELL', 6.0, 60.6)]),
                ('at the execution level', {
                    'y.csv': _stmt(_ORDER),
                    'd.csv': _stmt(_ca(-4, '09:59:00', 'Trade'), period=_DEC)},
                 [('BUYSELL', -4.0, 40.4), ('BUYSELL', 10.0, 101.0)])):
            with self.subTest(name):
                rows, err = self._books(files)
                self.assertEqual(sorted((t['action'], t['quantity'], t['net_amount'])
                                        for t in rows), want, err)
                self.assertNotIn('statements that overlap', err)

    def test_a_bust_and_rebooking_beside_an_older_export_of_the_original(self):
        # One execution, busted and rebooked at 9.90 in the later statement:
        # the older one's copy of the original went for the bust, and it
        # books nothing of the fill. Either way round, 10 at 100.00.
        for name, files in (
                ('at the Order level', {
                    'y.csv': _stmt(_ORDER, _ca(-10), _row(10, '10:00:05', price=9.9)),
                    'd.csv': _stmt(_row(10, disc='Trade'), period=_DEC)}),
                ('at the execution level', {
                    'y.csv': _stmt(_ORDER),
                    'd.csv': _stmt(_row(10, disc='Trade'), _ca(-10, disc='Trade'),
                                   _row(10, '10:00:05', 'Trade', price=9.9), period=_DEC)})):
            with self.subTest(name):
                rows, err = self._books(files)
                self.assertEqual([(t['quantity'], t['net_amount']) for t in rows],
                                 [(10.0, 100.0)], err)
                self.assertNotIn('statements that overlap', err)
        bust = (_ORDER, _ca(-10), _row(10, '10:00:05', price=9.9))
        for name, files, said in (
                # Two executions: the bust names the order, no copy of them;
                # the month's executions are no copy of the year's rows either.
                ('two executions', {'y.csv': _stmt(*bust), 'd.csv': _stmt(_EXECS, period=_DEC)},
                 'the execution rows buy 10 and sell 0, the Order rows 20 and 0'),
                # The month busts another order, of two executions, the year
                # does not: its 10 would stay beside the rebooking.
                ('another order busted in the month alone', {
                    'y.csv': _stmt(*bust, _row(10, '11:00:00')),
                    'd.csv': _stmt(_row(10, disc='Trade'), _row(4, '11:00:00', 'Trade'),
                                   _row(6, '11:00:01', 'Trade'), _ca(-4, '11:00:00', 'Trade'),
                                   _ca(-6, '11:00:01', 'Trade'), period=_DEC)},
                 'the execution rows buy 20 and sell 0, the Order rows 30 and 0'),
                # The month still books a cancellation of its own, pairing
                # none of its rows: it would stay beside the rebooking.
                ('a cancellation the month books', {
                    'y.csv': _stmt(*bust),
                    'd.csv': _stmt(_row(10, disc='Trade'),
                                   _row(-6, disc='Trade', price=10.5, comm=0.6, code='Ca'),
                                   period=_DEC)},
                 'the execution rows buy 10 and sell 0, the Order rows 20 and 0')):
            with self.subTest(name):
                self._refused(files, said)

    def test_a_later_statements_rows_dated_back_are_no_copy_of_the_fill(self):
        # January's Order-level rows of December 15 correct the fill; they
        # are not an Order-level listing of it beside December's executions.
        for name, files, want in (
                # The order cancelled: a cancellation leg, nothing held.
                ('a cancellation', {'d.csv': _stmt(_EXECS, period=_DEC),
                                    'j.csv': _stmt(_ca(-10, comm=1), period=_JAN)},
                 [-10.0, 4.0, 6.0]),
                ('a cancellation and its rebooking', {
                    'd.csv': _stmt(_row(10, disc='Trade'), period=_DEC),
                    'j.csv': _stmt(_ca(-10), _row(10, '10:00:05', price=9.9), period=_JAN)},
                 [10.0]),
                # The same at the execution level, beside an Order-level month.
                ('at the execution level', {
                    'd.csv': _stmt(_ORDER, period=_DEC),
                    'j.csv': _stmt(_ca(-10, disc='Trade'),
                                   _row(10, '10:00:05', 'Trade', price=9.9), period=_JAN)},
                 [10.0])):
            with self.subTest(name):
                rows, err = self._books(files)
                self.assertEqual(_units(rows), want, err)
                self.assertNotIn('statements that overlap', err)
        # With the year at the Order level too, the order January cancels
        # is the year's: the executions set aside, nothing held.
        rows, err = self._books({'y.csv': _stmt(_ORDER), 'd.csv': _stmt(_EXECS, period=_DEC),
                                 'j.csv': _stmt(_ca(-10, comm=1), period=_JAN)})
        self.assertEqual(_units(rows), [], err)
        self.assertIn('2 execution-level Trades row(s) of SYN (CAD) on 2025-12-15 are the fill '
                      'y.csv lists at the Order level — set aside', err)


class TestOneStatementAtBothLevels(_Brokerage):
    """TJ-6088: in one statement, the Order rows stand for the execution
    rows of a fill only where they are those rows exactly: the units, the
    proceeds and the fees of the buys and of the sells. Equal daily nets
    took a round trip for one leg of it, and the round trip was lost."""

    _TRIP = _row(10, '10:00:00', 'Trade') + _row(-10, '10:01:00', 'Trade', price=12)

    def _refused(self, *rows):
        r = self._parse({'ib.csv': _stmt(*rows)})
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn('ib.csv: Trades Stocks SYN (CAD, account U1***) on 2025-12-15: ', r.stderr)
        self.assertIn('the two detail levels disagree; refusing to pick one or to book both. '
                      'Export one detail level (Order) only.', r.stderr)
        return r.stderr

    def test_a_round_trip_beside_an_order_row_of_its_net_is_refused(self):
        # Bought 10 and sold 10 at the Trade level; an Order row of the net
        # (0), of one leg, or of one leg whose net is the executions' too.
        for name, rows, said in (
                ('net 0', (self._TRIP, _row(0, '10:01:00')),
                 'the execution rows buy 10 and sell 10, the Order rows 0 and 0'),
                ('one leg', (self._TRIP, _row(10)),
                 'the execution rows buy 10 and sell 10, the Order rows 10 and 0'),
                ('one leg, equal nets', (self._TRIP, _row(10, '10:02:00', 'Trade'),
                                         _row(10, '10:02:00')),
                 'the execution rows buy 20 and sell 10, the Order rows 10 and 0')):
            with self.subTest(name):
                self.assertIn(said, self._refused(*rows))

    def test_equal_units_with_other_money_are_refused(self):
        for name, execs, said in (
                ('proceeds', _row(10, disc='Trade', price=12),
                 "the execution rows' proceeds are -120.00 on buys and 0.00 on sells, "
                 "the Order rows' -100.00 and 0.00"),
                ('fees', _trade('SYN', f'{_DAY}, 10:00:00', 10, 10, -100, -2, cur='CAD',
                                acct=_A, disc='Trade'),
                 "the execution rows' fees are -2.00 on buys and 0.00 on sells, "
                 "the Order rows' -1.00 and 0.00")):
            with self.subTest(name):
                self.assertIn(said, self._refused(_ORDER, execs))

    def test_the_order_rows_of_a_round_trip_stand_for_its_executions(self):
        # Exactly its executions: each Order row booked once, its money its own.
        rows, err = self._books({'ib.csv': _stmt(
            _ORDER, _row(-10, '10:01:00', price=12), _EXECS,
            _row(-10, '10:01:00', 'Trade', price=12))})
        self.assertEqual(sorted((t['quantity'], t['net_amount']) for t in rows),
                         [(-10.0, 119.0), (10.0, 101.0)], err)

    def test_each_rows_rounding_to_the_cent_is_one_fill(self):
        # Three executions' fees of 0.33 beside the Order row's 1.00.
        execs = ''.join(_trade('SYN', f'{_DAY}, 10:00:0{k}', 3, 10, -30, -0.33, cur='CAD',
                               acct=_A, disc='Trade') for k in range(3))
        order = _trade('SYN', f'{_DAY}, 10:00:00', 9, 10, -90, -1, cur='CAD', acct=_A)
        rows, err = self._books({'ib.csv': _stmt(order, execs)})
        self.assertEqual([(t['quantity'], t['net_amount']) for t in rows], [(9.0, 91.0)], err)

    def test_units_are_written_whole(self):
        # A conversion of 1,000,001 beside an Order row of 1,000,000: `:g`
        # wrote both as 1e+06.
        def fx(qty, disc):
            return _trade('USD.CAD', f'{_DAY}, 10:00:00', qty, 1.5, -1.5 * qty, cat='Forex',
                          cur='CAD', acct=_A, disc=disc)
        with self.assertRaises(BrokerageParseError) as cm:
            _parse_ib(_stmt(fx(-1000000, 'Order'), fx(-1000001, 'Trade')))
        self.assertIn('the execution rows buy 0 and sell 1,000,001, the Order rows 0 and '
                      '1,000,000', str(cm.exception))

    def test_a_currency_round_trip_beside_an_order_row_of_its_last_leg_is_refused(self):
        # The review's case: USD 1000 sold, 1000 and 100 bought at 1.5; an
        # Order row of the last purchase alone left one conversion of three.
        def fx(when, qty, disc='Trade'):
            return _trade('USD.CAD', f'{_DAY}, {when}', qty, 1.5, -1.5 * qty, cat='Forex',
                          cur='CAD', acct=_A, disc=disc)
        trip = fx('10:00:00', -1000) + fx('10:01:00', 1000) + fx('10:02:00', 100)
        parser, _txs, err = _parse_ib(_stmt(trip))
        self.assertEqual(sorted(e['to_amt'] for e in parser.cash_events
                                if e['kind'] == 'FXCONV'), [100.0, 1000.0, 1500.0], err)
        for name, rows, said in (
                ('the last leg', (trip, fx('10:02:00', 100, 'Order')),
                 'the execution rows buy 1,100 and sell 1,000, the Order rows 100 and 0'),
                # The review's second case: an Order row of the first of
                # three executions left one conversion of three.
                ('the first leg', (fx('10:00:00', -1000, 'Order'), fx('10:00:00', -1000),
                                   fx('11:00:00', -1000), fx('12:00:00', 1000)),
                 'the execution rows buy 1,000 and sell 2,000, the Order rows 0 and 1,000')):
            with self.subTest(name):
                with self.assertRaises(BrokerageParseError) as cm:
                    _parse_ib(_stmt(*rows))
                self.assertIn('Trades Forex USD.CAD (CAD, account U1***) on 2025-12-15: ' + said,
                              str(cm.exception))


if __name__ == '__main__':
    unittest.main()
