"""Interactive Brokers: a fill cancelled in part (`Ca`) beside its older
copy in an overlapping statement of the account (backlog TJ-6149), and the
books that an attempt to read more of the cancellations got wrong: they
are read as they were (TJ-6116, TJ-6280, TJ-6626, TJ-6628).

Each figure is worked by hand from the events behind the rows. Synthetic
data only; account ids are fake (pii-ok).
"""
import unittest

from _support.ib_brokerage_base import _A, _B, _Brokerage, _period
from _support.ib_statement_rows import HEAD, TRADES_H, _trade
from taxjson.lib.trade_cancel import pair_cancellations

_TEN, _LATE = '10:00:00', '14:30:00'
_NOV, _DEC = 'November 1, 2025 - November 30, 2025', 'December 1, 2025 - December 31, 2025'
_Q4, _H2 = 'October 1, 2025 - December 31, 2025', 'July 1, 2025 - December 31, 2025'
_YEAR, _NEXT = 'January 1, 2025 - December 31, 2025', 'January 1, 2026 - December 31, 2026'
_MID = 'July 1, 2025 - June 30, 2026'
_ADJ = ('Commission Adjustments,Header,Currency,Date,Description,Amount\n'
        'Commission Adjustments,Data,CAD,2025-12-16,'
        '"Refund (SYN, 10, 2025-12-15)",0.5\n')


def _st(period, *rows, accts=(_A,)):
    """A statement naming `accts` (none: no Account column either)."""
    info = ''
    if accts:
        info = ('Account Information,Header,Field Name,Field Value\n'
                'Account Information,Data,'
                + (f'Account,{accts[0]}\n' if len(accts) == 1 else
                   f'Accounts Included,"{", ".join(accts)}"\n'))
    body = TRADES_H + ''.join(rows)
    if not accts:
        body = body.replace('Account,', '').replace(f'CAD,{_A},', 'CAD,')
    return HEAD + _period(period) + info + body


def _tr(qty, at=_TEN, day='2025-12-15', price=10, comm=None, code='O',
        acct=_A, disc='Order'):
    """`qty` SYN at `price`, a dime a share of commission."""
    comm = -abs(qty) / 10 if comm is None else comm
    return _trade('SYN', f'{day}, {at}', qty, price, -qty * price, comm,
                  cur='CAD', acct=acct, code=code, disc=disc)


def _ca(qty, *a, comm=None, **k):
    """IB's cancellation: `qty` with its sign, its commission back."""
    return _tr(qty, *a, comm=abs(qty) / 10 if comm is None else comm,
               code='Ca', **k)


class _Held(_Brokerage):

    def _rows(self, files):
        """The units of SYN the books keep after the run's netting of the
        account's rows, and stderr."""
        rows, err = self._books(files)
        kept, _pairs, _left = pair_cancellations(rows)
        return sorted(t['quantity'] for t in kept
                      if t['action'] == 'BUYSELL'), err


class TestAFillCancelledInPartBesideItsOlderCopy(_Held):
    """The statement holding IB's cancellation of part of a fill books what
    is left; one of the account taken before the cancellation holds the
    fill whole: its stale copy goes."""

    def test_an_order_row(self):
        for dec, q4 in (('dec.csv', 'q4.csv'), ('z_dec.csv', 'a_q4.csv')):
            with self.subTest(first=min(dec, q4)):
                got, err = self._rows({dec: _st(_DEC, _tr(10), _ca(-2)),
                                       q4: _st(_Q4, _tr(10))})
                self.assertEqual(got, [8.0], err)      # was 18 units
                self.assertIn(f'note: {q4}: part of the SYN.TO trade of 10 @ '
                              f'10 on 2025-12-15 was cancelled (Ca) by IB in '
                              f'{dec}', err)

    def test_a_sale(self):
        got, err = self._rows({'dec.csv': _st(_DEC, _tr(-10), _ca(2)),
                               'q4.csv': _st(_Q4, _tr(-10))})
        self.assertEqual(got, [-8.0], err)

    def test_an_execution_row_of_a_larger_order(self):
        early = _tr(4, '09:59:00', disc='Trade')
        fill = _tr(6, disc='Trade')
        got, err = self._rows({
            'dec.csv': _st(_DEC, early, fill, _ca(-2, disc='Trade')),
            'q4.csv': _st(_Q4, early, fill)})
        self.assertEqual(got, [4.0, 4.0], err)         # was 14 units

    def test_three_statements(self):
        got, err = self._rows({'dec.csv': _st(_DEC, _tr(10), _ca(-2)),
                               'q4.csv': _st(_Q4, _tr(10)),
                               'h2.csv': _st(_H2, _tr(10))})
        self.assertEqual(got, [8.0], err)

    def test_the_older_statement_holds_one_of_two_cancellations(self):
        for theirs, ours, left in ((-2, (-2, -3), 5.0), (-3, (-2, -3), 5.0),
                                   (-2, (-2, -2), 6.0)):
            with self.subTest(theirs=theirs, ours=ours):
                got, err = self._rows({
                    'dec.csv': _st(_DEC, _tr(10), *map(_ca, ours)),
                    'q4.csv': _st(_Q4, _tr(10), _ca(theirs))})
                self.assertEqual(got, [left], err)

    def test_the_rest_of_the_order_cancelled_after_a_part(self):
        got, err = self._rows({
            'dec.csv': _st(_DEC, _tr(10), _ca(-2), _ca(-8)),
            'q4.csv': _st(_Q4, _tr(10), _ca(-2))})
        self.assertEqual(got, [], err)

    def test_an_alike_fill_of_another_second_stays(self):
        early = _tr(10, '09:59:00')
        got, err = self._rows({
            'dec.csv': _st(_DEC, early, _tr(10), _ca(-2)),
            'q4.csv': _st(_Q4, early, _tr(10))})
        self.assertEqual(got, [8.0, 10.0], err)

    def test_the_same_cancellation_in_both_statements_moves_nothing(self):
        both = (_tr(10), _ca(-2))
        got, err = self._rows({'dec.csv': _st(_DEC, *both),
                               'q4.csv': _st(_Q4, *both)})
        self.assertEqual(got, [8.0], err)
        self.assertNotIn('dropped from this overlapping', err)

    def test_left_as_read_where_it_could_be_another_trade(self):
        # Booked as before: whose row, or which of two trades, the
        # statements do not say.
        cut = (_tr(10), _ca(-2))
        for name, files, left in (
                ('no account named',
                 {'dec.csv': _st(_DEC, *cut),
                  'q4.csv': _st(_Q4, _tr(10), accts=())}, [8.0, 10.0]),
                ('two accounts',
                 {'dec.csv': _st(_DEC, *cut),
                  'q4.csv': _st(_Q4, _tr(10), _tr(10, acct=_B),
                                accts=(_A, _B))}, [8.0, 10.0, 10.0]),
                ('two alike', {
                    'dec.csv': _st(_DEC, _tr(10, comm=0), *cut),
                    'q4.csv': _st(_Q4, _tr(10, comm=0), _tr(10))},
                 [-2.0, 10.0, 10.0]),
                ('a cancellation each', {
                    'dec.csv': _st(_DEC, *cut),
                    'q4.csv': _st(_Q4, _tr(10), _ca(-3))}, [7.0, 8.0]),
                ('a refund of the older copy', {
                    'dec.csv': _st(_DEC, *cut),
                    'q4.csv': _st(_Q4, _tr(10)) + _ADJ}, [8.0, 10.0]),
                # (the year's statement lists the trade the cancellation is
                # of, and December's, without it, took it off the 6: 6 units
                # are held, and the 6 and its stale 4 were read as the 4)
                ('of a trade one statement lacks', {
                    'dec.csv': _st(_DEC, _tr(6), _ca(-2)),
                    'year.csv': _st(_YEAR, _tr(6), _tr(2), _ca(-2))}, [4.0, 6.0]),
                ('the same beside one of the fill', {
                    'dec.csv': _st(_DEC, _tr(6), _ca(-2), _ca(-3)),
                    'year.csv': _st(_YEAR, _tr(6), _tr(2), _ca(-2), _ca(-3))},
                 [1.0, 3.0])):
            with self.subTest(name):
                got, err = self._rows(files)
                self.assertEqual(got, left, err)
                self.assertNotIn('part of the SYN.TO trade', err)

    def test_an_order_cancelled_whole_and_by_one_of_its_executions(self):
        # Of two sales of 10 alike but for the second (the hour, the
        # size), one is cancelled: IB lists the whole order's cancellation
        # and one execution's. The second is booked against the other sale
        # in the year's statement; the older statement's row of that sale
        # is right, and was dropped with nothing said. As before: both are
        # booked, and the run says the two files disagree.
        sale = _tr(-10, price=12)
        for other in (_tr(-10, '10:00:01', price=12),
                      _tr(-10, '11:30:00', price=12), _tr(-12, price=12)):
            with self.subTest(other=other):
                got, err = self._rows({
                    'a_ytd.csv': _st('January 1, 2025 - December 15, 2025',
                                     sale, other),
                    'b_year.csv': _st(_YEAR, sale, _ca(10, price=12),
                                      _ca(4, price=12), other)})
                whole = -12.0 if other == _tr(-12, price=12) else -10.0
                self.assertEqual(got, [whole, whole + 4], err)
                self.assertNotIn('part of the SYN.TO trade', err)

    def test_a_symbol_with_a_lower_case_letter(self):
        # Ten less 2 less 3 is 5. The cancellation of 3 is in January's
        # statement too, which is a book left as read; SYNa was not: the
        # older copy went and the 3 came off twice (2 held).
        for sym in ('SYN', 'SYNa'):
            with self.subTest(sym=sym):
                got, err = self._rows({n: t.replace('SYN', sym) for n, t in {
                    'a.csv': _st(_YEAR, _tr(10), _ca(-2)),
                    'b.csv': _st(_DEC, _tr(10), _ca(-2), _ca(-3)),
                    'c.csv': _st(_NEXT, _ca(-3))}.items()})
                self.assertEqual(got, [-3.0, 5.0, 8.0], err)
                self.assertNotIn('dropped from this overlapping', err)

    def test_a_cancellation_listed_again_by_a_later_statement(self):
        # The year's row whole, the mid-year statement's less 4, and next
        # year's listing the cancellation again: dropping the year's copy
        # left the relisted one to take 4 more (2 where 6), with nothing
        # said. As before: three rows, and the run says the cancellation
        # has no trade.
        got, err = self._rows({
            'm.csv': _st(_NEXT, _ca(-4)),
            's.csv': _st(_YEAR, _tr(10)),
            't.csv': _st(_MID, _ca(-4), _tr(10))})
        self.assertNotEqual(got, [2.0], err)
        self.assertNotIn('part of the SYN.TO trade of 10 @ 10 on 2025-12-15 '
                         'was cancelled', err)


class TestBooksReadAsTheyWere(_Held):
    """Books a further reading of cancellations got wrong, silently or by
    stopping the run; each is right, or reported, as read before."""

    def _check(self, files, want):
        got, err = self._rows(files)
        self.assertEqual(got, want, err)
        return err

    def test_rebooked_twice_at_other_commissions(self):
        # Sold 10 (1.50), cancelled, sold (1.35), cancelled in December,
        # sold (1.00): one sale of 10. Two were booked.
        for s in (-10, 10):
            one, two, three = (_tr(s, day='2025-11-10', price=12, comm=c)
                               for c in (-1.5, -1.35, -1.0))
            off1, off2 = (_ca(-s, day='2025-11-10', price=12, comm=c)
                          for c in (1.5, 1.35))
            with self.subTest(units=s):
                self._check({
                    'nov.csv': _st(_NOV, one, off1, two),
                    'dec.csv': _st(_DEC, off2, three),
                    'yr.csv': _st(_YEAR, one, off1, two, off2, three)},
                    [float(s)])

    def test_a_second_cancellation_of_an_alike_trade(self):
        # A's 10 (1.40) cancelled and rebooked (1.60) as B's 10 is (1.60),
        # cancelled again, rebooked at 10.05: 20 held, not 30.
        two = (_A, _B)
        self._check({
            '2025.csv': _st(_YEAR, _tr(10, comm=-1.4),
                            _tr(10, comm=-1.6, acct=_B), accts=two),
            '2026.csv': _st(_NEXT, _ca(-10, comm=1.4), _tr(10, comm=-1.6),
                            _ca(-10, comm=1.6), _tr(10, price=10.05),
                            accts=two)}, [10.0, 10.0])
        # Three months: B's 10 cancelled and rebooked in December, the
        # rebooked one cancelled in January. A's 10 is held.
        mine, his = (_tr(10, day='2025-11-10', acct=a) for a in two)
        off = _ca(-10, day='2025-11-10', acct=_B)
        self._check({
            'nov.csv': _st(_NOV, mine, his, accts=two),
            'dec.csv': _st(_DEC, off, his, accts=two),
            'jan.csv': _st(_NEXT, off, accts=two)}, [10.0])

    def test_an_order_cancelled_whole_and_in_all_its_parts(self):
        # Two orders of 10 alike, one cancelled whole and by both
        # executions: 10 held. The rows leave a reversing trade, which the
        # run reports; nothing was booked and nothing said.
        buy, whole, half = (_tr(10, day='2025-11-10'),
                            _ca(-10, day='2025-11-10'),
                            _ca(-5, day='2025-11-10'))
        err = self._check({
            'nov.csv': _st(_NOV, buy, buy),
            'dec.csv': _st(_DEC, whole, half, half),
            'yr.csv': _st(_YEAR, buy, whole, half, buy, half)},
            [-10.0, -5.0, -5.0])
        self.assertNotIn('covered', err)

    def test_part_cancellations_listed_again_beside_anothers_order(self):
        # A's 10 cancelled in parts of 8 and 2, B's alike 10 held. The next
        # year's statement lists A's two cancellations again: 10 held,
        # by a purchase too many and the two as sales. Nothing was held.
        two = (_A, _B)
        for accts in ((), (_A,)):
            with self.subTest(accts=accts):
                self._check({
                    'm.csv': _st(_MID, _tr(10), _ca(-8), _ca(-2),
                                 _tr(10, acct=_B), accts=two),
                    's.csv': _st(_YEAR, _tr(10), _tr(10, acct=_B), accts=two),
                    't.csv': _st(_NEXT, _ca(-8), _ca(-2), accts=accts)},
                    [-8.0, -2.0, 10.0, 10.0])

    def test_the_rows_of_an_order_listed_in_two_orders(self):
        # A's 14 cancelled whole and by parts of 10 and 4, and rebooked;
        # B's 14 less 10: 18 held. The run was refused.
        a, off = _tr(14, comm=-1.4), _ca(-14, comm=2)
        first, ten, four = _tr(14, comm=-2), _ca(-10), _ca(-4, comm=1)
        b, b_off = _tr(14, acct=_B), _ca(-10, acct=_B)
        early = 'January 1, 2025 - December 20, 2025'
        got, err = self._rows({
            'm.csv': _st(early, first, off, ten, four, a),
            'p.csv': _st(_YEAR, ten, off, b, four, first, b_off, a,
                         accts=(_A, _B)),
            's.csv': _st(early, b, accts=(_B,))})
        self.assertEqual(sum(got), 18.0, err)

    def test_a_cancellation_naming_no_account_beside_anothers_sale(self):
        # Two statements naming no account: 10 sold twice (1.00 and 0.35),
        # the first cancelled, rebooked at 10.05 and cancelled. B's own
        # statement sells an alike 10. 20 sold; B's was dropped.
        sale, other = _tr(-10, _LATE), _tr(-10, _LATE, comm=-0.35)
        self._check({
            's.csv': _st('December 1, 2025 - February 28, 2026', sale,
                         _ca(10, _LATE), _tr(-10, _LATE, price=10.05),
                         _ca(10, _LATE, price=10.05), other, accts=()),
            't0.csv': _st(_YEAR, sale, other, accts=()),
            't1.csv': _st(_YEAR, _tr(-10, _LATE, acct=_B), accts=(_B,))},
            [-10.0, -10.0])

    def test_a_cancellation_of_the_years_fill_in_a_later_statement(self):
        # On the 1st A sold 10 and 10 (6 of them cancelled), B 10 and 10
        # (4 cancelled, and listed again by B's January statement): 30
        # sold. 34 sold and 4 bought were booked.
        day = '2025-12-01'
        a = (_tr(-10, day=day), _tr(-10, '10:00:01', day),
             _ca(6, '10:00:01', day))
        b = (_tr(-10, day=day, acct=_B),) * 2 + (_ca(4, day=day, acct=_B),)
        got, err = self._rows({
            'a1.csv': _st(_NEXT, _ca(4, day=day, acct=_B), accts=(_B,)),
            'b2.csv': _st(_YEAR, *a),
            'z0.csv': _st(_YEAR, *a, *b, accts=(_A, _B))})
        self.assertEqual([q for q in got if q > 0], [], err)
        self.assertEqual(sum(got), -30.0, err)


if __name__ == '__main__':
    unittest.main()
