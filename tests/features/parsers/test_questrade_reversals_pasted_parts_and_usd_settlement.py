"""Three Questrade readings the parser took from the wrong place:

- a reversal cancels the row it reverses, not the replacement posted later
  the same day, where the clocks (of a day one download shows whole) or the
  dates its words state say so; where only the order of the file does, or
  nothing, or a second broker account holds the same payment, the books
  cancel the row of the reversal's own day and say so (backlog TJ-6532);
- a second download pasted under the first is read through its own header,
  or refused naming the line where that header lacks a column (TJ-6470);
- a share trade priced in CAD and settled in US dollars books the cash paid
  where the row's amounts agree with its rate, or is refused, and no other
  row of the listing is read another way for it (TJ-6471).

All data synthetic: made-up tickers (ZYQ, ZXW), accounts 99900099 and
99900011.
"""
import contextlib
import csv
import io
import tempfile
import unittest
from pathlib import Path

from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.lib.brokerages.base import BrokerageParseError, fill_identity
from taxjson.lib.brokerages.questrade import QuestradeBrokerage
from taxjson.lib.corp_actions import parse_questrade_corporate_actions
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R
from _support.qt_parse import QH, qrow, qt_parse
from tax_rules import rule

A, B = '99900099', '99900011'
COLS = QH.strip().split(',')
FIRST, SECOND = '03/10/25', '03/17/25'


def _row(day, action, qty, price, net, desc, kind='Trades', clock='12:00:00 AM'):
    return (f'{day} {clock},{day} 12:00:00 AM,{action},ZYQ.TO,{desc},{qty},{price},{net},'
            f'0.00,{net},CAD,{A},{kind},Individual margin\n')


def _rei(day, qty, pay=FIRST, clock='12:00:00 AM'):
    return _row(day, 'REI', qty, '4.00', f'{-4 * qty:.2f}',
                f'ZYQ FUND REINV@C$4.00 REC 03/03/25 PAY {pay}', 'Dividend reinvestment', clock)


BUY = _row('2025-03-03', 'Buy', 10, '10.00', '-100.00', 'ZYQ FUND WE ACTED AS AGENT')
SELL = _row('2025-03-12', 'Sell', -5, '12.00', '60.00', 'ZYQ FUND WE ACTED AS AGENT')
ORIGINAL = _rei('2025-03-10', 5)


@rule(R.CA_ACB_01)
class TestAReversalCancelsTheRowItReverses(unittest.TestCase):
    """10 bought at 10.00; 5 reinvested at 4.00 on 03-10; 5 sold at 12.00 on
    03-12; on 03-17 the reinvestment reversed and posted again. By hand: the
    03-10 row gone, the sale is of 10 units at 100.00: cost 50.00, gain 10.00.
    With the 03-10 row kept, 15 units at 120.00: cost 40.00, gain 20.00."""
    RIGHT, OTHER = ('2025-03-17', 50.0, 10.0), ('2025-03-10', 40.0, 20.0)

    def _books(self, body, **files):
        txs, err = qt_parse({'a.csv': body, **{f'{k}.csv': v for k, v in files.items()}},
                            country='canada')
        fields = TaxTransaction.__dataclass_fields__
        rows = [TaxTransaction(**{k: v for k, v in t.items() if k in fields}) for t in txs]
        kept = [t.date for t in rows if t.quantity == 5]
        self.assertEqual(len(kept), 1, kept)
        sale, = [t for t in CanadaTaxRules().compute_gains(rows)['transactions'] if t.get('gain')]
        said = [ln for ln in err.splitlines() if ln.startswith('warning: ATTENTION:')]
        return (kept[0], round(sale['cost'], 2), round(sale['gain'], 2)), said

    def test_the_clock_orders_the_day(self):
        for pay in (SECOND, FIRST):
            with self.subTest(pay=pay):
                self.assertEqual(self._books(
                    BUY + ORIGINAL + SELL + _rei('2025-03-17', -5, clock='09:00:00 AM')
                    + _rei('2025-03-17', 5, pay, clock='11:00:00 AM')), (self.RIGHT, []))

    def test_with_no_clock_the_dates_stated_settle_it(self):
        rev, new = _rei('2025-03-17', -5), _rei('2025-03-17', 5, SECOND)
        self.assertEqual(self._books(BUY + ORIGINAL + SELL + rev + new), (self.RIGHT, []))
        # Newest first, as the website writes them.
        self.assertEqual(self._books(new + rev + SELL + ORIGINAL + BUY), (self.RIGHT, []))
        # The same with a word more in the reversal, and in two downloads.
        rev = rev.replace(FIRST, FIRST + ' CANCEL')
        self.assertEqual(self._books(new + rev + SELL + ORIGINAL + BUY), (self.RIGHT, []))
        self.assertEqual(self._books(BUY + ORIGINAL + SELL + rev, b=new), (self.RIGHT, []))

    def test_the_order_of_the_file_alone_moves_nothing(self):
        # One layout, two stories: the reversal of 03-10 and its replacement, or
        # (a download that keeps a day's rows as posted) 03-17's own row taken back.
        rev, new = _rei('2025-03-17', -5), _rei('2025-03-17', 5)
        for body in (BUY + ORIGINAL + SELL + rev + new, new + rev + SELL + ORIGINAL + BUY):
            got, said = self._books(body)
            self.assertEqual((got, len(said)), (self.OTHER, 1))
            self.assertIn('2025-03-10', said[0])

    def test_words_that_name_the_days_own_row_keep_it(self):
        own = _rei('2025-03-17', 5, SECOND)
        for word in ('', ' CANCEL'):
            rev = _rei('2025-03-17', -5, SECOND + word)
            for body in (own + rev + SELL + ORIGINAL + BUY, BUY + ORIGINAL + SELL + rev + own,
                         rev + own + SELL + ORIGINAL + BUY):
                with self.subTest(word, body=body):
                    self.assertEqual(self._books(body), (self.OTHER, []))
            # Even where the clocks say otherwise.
            rev = _rei('2025-03-17', -5, SECOND + word, clock='09:00:00 AM')
            got, _ = self._books(BUY + ORIGINAL + SELL + rev
                                 + _rei('2025-03-17', 5, SECOND, clock='09:01:00 AM'))
            self.assertEqual(got, self.OTHER)

    def test_a_row_reversed_posted_again_and_reversed_again(self):
        # The row of 03-10 stands: both reversals are of 03-17's own rows. A
        # file that lists the newest day first does not tell a day's order: said.
        new = _rei('2025-03-17', 5)
        for words in (FIRST, FIRST + ' CANCEL'):
            rev = _rei('2025-03-17', -5, words)
            rows = [BUY, ORIGINAL, SELL, new, rev, new, rev]
            for name, order, lines in (('oldest first', 1, 0), ('newest first', -1, 1)):
                with self.subTest(name, words=words):
                    got, said = self._books(''.join(rows[::order]))
                    self.assertEqual((got, len(said)), (self.OTHER, lines))

    def test_quiet_where_the_file_lists_the_row_before_its_reversal(self):
        for pay in (FIRST, SECOND):
            rows = [BUY, ORIGINAL, SELL, _rei('2025-03-17', 5, pay), _rei('2025-03-17', -5, pay)]
            with self.subTest(pay):
                self.assertEqual(self._books(''.join(rows)), (self.OTHER, []))
                # Newest day first: the dates in its words alone tell.
                got, said = self._books(''.join(rows[::-1]))
                self.assertEqual((got, len(said)), (self.OTHER, int(pay == FIRST)))

    def test_words_against_the_order_are_said(self):
        got, said = self._books(BUY + ORIGINAL + SELL + _rei('2025-03-17', 5, SECOND)
                                + _rei('2025-03-17', -5))
        self.assertEqual((got, len(said)), (self.OTHER, 1))       # today's reading
        self.assertIn('2025-03-10', said[0])

    def test_two_payments_posted_again_name_the_rows_reversed(self):
        # 03-10 and 03-14 both taken back and posted again on 04-17, each by its
        # own words: the lines name those rows, never the ones posted after.
        def books(rows):
            txs, err = qt_parse({'a.csv': ''.join(rows)}, country='canada')
            return ([t['date'] for t in txs if t['quantity'] == 5],
                    [ln for ln in err.splitlines() if 'ATTENTION' in ln])
        rows = [BUY, ORIGINAL, SELL, _rei('2025-03-14', 5, SECOND),
                _rei('2025-04-17', -5), _rei('2025-04-17', -5, SECOND),
                _rei('2025-04-17', 5), _rei('2025-04-17', 5, SECOND)]
        got, said = books(rows)
        self.assertEqual((got, len(said)), (['2025-03-10', '2025-03-14'], 2), said)
        for ln, day, other in zip(said, ('2025-03-10', '2025-03-14'), ('03-14', '03-10')):
            self.assertIn(day, ln)
            self.assertNotIn('2025-' + other, ln)
        # Done as the lines say (each row named goes with its reversal).
        self.assertEqual(books([r for i, r in enumerate(rows) if i not in (1, 3, 4, 5)]),
                         (['2025-04-17', '2025-04-17'], []))

    def test_the_line_opens_with_the_doubt(self):
        _, (ln,) = self._books(BUY + ORIGINAL + SELL + _rei('2025-03-17', -5)
                               + _rei('2025-03-17', 5))
        head = ln.replace('warning: ATTENTION: ', 'Warning: ')[:117]
        self.assertIn('2025-03-10', head)
        self.assertIn('2025-03-17', head)

    def test_two_downloads_with_no_clock_are_said(self):
        got, said = self._books(BUY + ORIGINAL + SELL + _rei('2025-03-17', -5),
                                b=_rei('2025-03-17', 5))
        self.assertEqual((got, len(said)), (self.OTHER, 1))

    def test_a_chain_of_two_reversals_keeps_the_last_row(self):
        got, said = self._books(
            BUY + ORIGINAL + SELL + _rei('2025-03-17', -5, clock='09:00:00 AM')
            + _rei('2025-03-17', 5, clock='11:00:00 AM')
            + _rei('2025-03-18', -5, clock='09:00:00 AM')
            + _rei('2025-03-18', 5, clock='10:00:00 AM'))
        self.assertEqual((got, said), (('2025-03-18', 50.0, 10.0), []))

    # 03-17's own row posted, taken back and posted again; the 03-10 row stands.
    LATER = _row('2025-06-20', 'Sell', -5, '12.00', '60.00', 'ZYQ FUND WE ACTED AS AGENT')

    def _day(self, *clocks):
        return [_rei('2025-03-17', q, clock=c) for q, c in zip((5, -5, 5), clocks)]

    def _sales(self, a, b):
        """(cost, gain) of each sale on two downloads' rows, a row in both
        once, and the lines on the reversals."""
        txs, err = qt_parse({'a.csv': ''.join(a), 'b.csv': ''.join(b)}, country='canada')
        fields = TaxTransaction.__dataclass_fields__
        rows = {(t['date'], t['time'], fill_identity(t), t['broker_account']): t for t in txs}
        out = CanadaTaxRules().compute_gains(
            [TaxTransaction(**{k: v for k, v in t.items() if k in fields})
             for _k, t in sorted(rows.items(), key=lambda x: x[0][:2])])['transactions']
        return ([(round(t['cost'], 2), round(t['gain'], 2)) for t in out if t.get('gain')],
                [ln for ln in err.splitlines() if 'ATTENTION' in ln and 'reversal of' in ln])

    def test_a_clock_on_part_of_a_day_moves_nothing_in_two_downloads(self):
        # By hand: 15 units at 120.00, 5 sold: 40.00 / 20.00. (The later sale is
        # read as before, its copies of 03-17's row told apart by their places.)
        rows = [BUY, ORIGINAL, SELL]
        posted, rev, again = day = self._day('12:00:00 AM', '09:03:00 AM', '09:23:00 AM')
        for name, a, b, lines in (
                ('newest first, the second of that day alone',
                 (rows + day + [self.LATER])[::-1], day[::-1], 1),
                ('newest first, the second oldest first',
                 (rows + day + [self.LATER])[::-1], day, 1),
                # The first lists 03-17's own row before the reversal; the
                # second does not hold it, so the two do not tell: said.
                ('oldest first, the second after the first posting',
                 rows + day, [rev, again, self.LATER], 1)):
            for name, one, two in ((name, a, b), (name + ', exchanged', b, a)):
                with self.subTest(name):
                    got, said = self._sales(one, two)
                    self.assertEqual((got[0], len(said)), ((40.0, 20.0), lines))
                    self.assertTrue(all('2025-03-10' in ln for ln in said))

    def test_a_row_with_a_clock_in_one_download_alone_moves_nothing(self):
        # The merge keeps both copies of the row posted again, one with a clock
        # and one without: the reversal takes both, as before, and it is said.
        rows = [BUY, ORIGINAL, SELL]
        for pay in (FIRST, SECOND):
            plain, clocked = ([_rei('2025-03-17', -5, clock=c), _rei('2025-03-17', 5, pay, clock=d)]
                              for c, d in (('12:00:00 AM', '12:00:00 AM'),
                                           ('09:00:00 AM', '11:00:00 AM')))
            for a, b in ((rows + plain, clocked), (rows + clocked, plain)):
                with self.subTest(pay, a=a):
                    got, said = self._sales(a + [self.LATER], b)
                    self.assertEqual((got, len(said)), ([(40.0, 20.0), (40.0, 20.0)], 1))
        # With 03-17's own row before it in both, the same.
        plain = self._day('12:00:00 AM', '12:00:00 AM', '12:00:00 AM')
        clocked = self._day('12:00:00 AM', '09:03:00 AM', '09:23:00 AM')
        for a, b in ((plain, clocked), (clocked, plain)):
            for order in (1, -1):
                with self.subTest(order, a=a):
                    got, _ = self._sales((rows + a + [self.LATER])[::order], b[::order])
                    self.assertEqual(got[0], (40.0, 20.0))

    def test_two_downloads_cut_inside_the_day_move_nothing(self):
        rows = [BUY, ORIGINAL, SELL]
        for clocks in (('12:00:00 AM', '09:03:00 AM', '09:23:00 AM'),
                       ('08:50:00 AM', '09:03:00 AM', '09:23:00 AM')):
            posted, rev, again = self._day(*clocks)
            with self.subTest(clocks):
                got, said = self._sales(rows + [posted], [rev, again])
                self.assertEqual((got, len(said)), ([(40.0, 20.0)], 1))
        # Two rows of one second, on either side of the cut.
        posted, rev, again = self._day('08:02:00 AM', '08:22:00 AM', '08:25:00 AM')
        got, _ = self._sales(rows + [posted, _rei('2025-03-17', -5, clock='08:02:00 AM')],
                             [posted, rev, again])
        self.assertEqual(got, [(40.0, 20.0)])

    def test_the_clocks_of_a_day_one_download_shows_whole_order_it(self):
        # 03-10's row reversed and posted again: 50.00 / 10.00, where one file
        # holds the whole of 03-17 and a day before it, whatever the other holds.
        rows = [BUY, ORIGINAL, SELL]
        _, rev, new = self._day('', '09:00:00 AM', '11:00:00 AM')
        for name, a, b, want in (
                ('both whole', rows + [rev, new], [SELL, rev, new], (50.0, 10.0)),
                ('newest first', [new, rev] + rows[::-1], [new, rev, SELL], (50.0, 10.0)),
                ('the first ends before', rows, [SELL, rev, new], (50.0, 10.0)),
                # Not shown whole: read as before, and said.
                ('the second starts on the day', rows, [rev, new], (40.0, 20.0)),
                ('the first ends inside the day', rows + [rev], [new], (40.0, 20.0))):
            with self.subTest(name):
                got, said = self._sales(a, b)
                self.assertEqual((got, len(said)), ([want], int(want[0] == 40)))


    def test_the_same_payment_in_a_second_account_is_booked_once(self):
        # 10 at 100.00 and 5 at 20.00 in each of two accounts; one payment
        # taken back and posted again. By hand: 30 units at 240.00, 5 sold:
        # 40.00 / 20.00. One payment booked twice: 35 at 260.00, 37.14.
        buys = [BUY, BUY.replace(A, B)]
        posted, rev, again = self._day(*['12:00:00 AM'] * 3)
        other = posted.replace(A, B)
        for name, a, b in (
                ('newest day first, each day as posted',
                 [posted, other, *buys], [self.LATER, posted, other, rev, again, *buys]),
                ('the second from that day on',
                 [posted, other, *buys], [self.LATER, posted, other, rev, again]),
                ('newest first, the second after the first posting',
                 [again, rev, other, posted, *buys], [self.LATER, again, rev, other]),
                ('oldest first, the same',
                 [*buys, posted, rev, again, other], [rev, again, other, self.LATER])):
            for name, one, two in ((name, a, b), (name + ', exchanged', b, a)):
                with self.subTest(name):
                    self.assertEqual(self._sales(one, two), ([(40.0, 20.0)], []))

    def test_dates_that_name_an_earlier_row_move_nothing_beside_a_second_account(self):
        # 03-10's payment taken back on 03-17, when both accounts are paid 03-17's:
        # the day would keep two equal rows where the download of the second
        # account's alone keeps one. Read as before, and said.
        rows = [BUY, BUY.replace(A, B), ORIGINAL]
        rev, own = _rei('2025-03-17', -5), _rei('2025-03-17', 5, SECOND)
        other = own.replace(A, B)
        got, said = self._sales([*rows, rev, own, other], [other, self.LATER])
        self.assertEqual((got, len(said)), ([(40.0, 20.0)], 1))
        self.assertIn("may be of 2025-03-10's row, not 2025-03-17's", said[0])
        self.assertIn('in a file of their own', said[0])
        # Done as the line says: 30 units at 240.00, and the sale of 5.
        got, said = self._sales([BUY, own, self.LATER], [BUY.replace(A, B), other])
        self.assertEqual((got, said), ([(40.0, 20.0)], []))
        # The payment in one account alone: 03-10's row goes.
        got, said = self._sales([BUY, ORIGINAL, SELL, rev, own], [own, self.LATER])
        self.assertEqual((got, said), ([(50.0, 10.0), (35.0, 25.0)], []))

    def test_two_equal_payments_of_one_day_in_two_downloads(self):
        # 10 at 100.00 and two payments of 5 at 20.00, one taken back and posted
        # again. By hand: 20 units at 140.00, 5 sold: 35.00 / 25.00. With one
        # payment lost, 15 at 120.00: 40.00 / 20.00.
        first = _rei('2025-03-17', 5, clock='08:00:00 AM')
        posted, rev, again = self._day('08:10:00 AM', '08:20:00 AM', '08:30:00 AM')
        for a, b in (([BUY, first], [posted, rev, again, self.LATER]),
                     ([BUY, first, posted], [rev, again, self.LATER]),
                     ([BUY, first, posted, rev, again, self.LATER], [])):
            for order in (1, -1):
                with self.subTest(order, a=a):
                    self.assertEqual(self._sales(a[::order], b[::order]),
                                     ([(35.0, 25.0)], []))


def _under(text, order):
    """`text` (rows in the usual order) as a download of its own header."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator='\n')
    w.writerow(order)
    for r in csv.DictReader(io.StringIO(QH + text)):
        w.writerow([r.get(c, '') for c in order])
    return out.getvalue()


def _parse_text(text):
    """One export of the whole text given, its first header in it."""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / 'a.csv'
        p.write_text(text, encoding='utf-8')
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            par = QuestradeBrokerage()
            par.account_context = QuestradeBrokerage.prepare_files([p])
            return par.parse_file(p), err.getvalue()


def _exchanged(a, b):
    cols = list(COLS)
    i, j = cols.index(a), cols.index(b)
    cols[i], cols[j] = b, a
    return cols


class TestAPastedPartIsReadThroughItsOwnHeader(unittest.TestCase):
    ONE = qrow(acct=A)
    TWO = qrow(td='2025-05-05', sym='ZYQ', desc='ZYQ CORP', qty='10', price='20',
               gross='-200', net='-200', acct=A)

    def _second(self, part):
        txs, err = qt_parse({'a.csv': self.ONE + part})
        self.assertNotIn('ATTENTION', err)
        t, = [t for t in txs if t['symbol'].startswith('ZYQ')]
        return t['quantity'], t['price'], t['net_amount']

    def _refused(self, part):
        with self.assertRaises(BrokerageParseError) as cm:
            qt_parse({'a.csv': self.ONE + part})
        return str(cm.exception)

    def test_each_order_reads_the_same(self):
        for name, order in (('price before quantity', _exchanged('Quantity', 'Price')),
                            ('account, activity', _exchanged('Account #', 'Activity Type')),
                            ('reversed', COLS[::-1]), ('the same', COLS),
                            ('one column more', COLS[:3] + ['Note'] + COLS[3:])):
            with self.subTest(name):
                self.assertEqual(self._second(_under(self.TWO, order)), (10.0, 20.0, 200.0))

    def test_a_third_part_goes_back_to_the_first_order(self):
        txs, _ = qt_parse({'a.csv': self.ONE + _under(self.TWO, _exchanged('Quantity', 'Price'))
                           + QH + qrow(td='2025-06-05', acct=A)})
        self.assertEqual([(t['quantity'], t['price']) for t in txs],
                         [(10.0, 10.0), (10.0, 20.0), (10.0, 10.0)])

    def test_a_header_without_a_column_is_refused_naming_the_line(self):
        for col in ('Commission', 'Account #'):
            with self.subTest(col):
                msg = self._refused(_under(self.TWO, [c for c in COLS if c != col]))
                self.assertIn('line 3', msg)
                self.assertIn(repr(col), msg)

    def test_a_header_that_names_a_column_twice_is_refused(self):
        self.assertIn('line 3', self._refused(_under(self.TWO, COLS + ['Quantity'])))

    def test_a_header_cut_short_or_in_other_letters_is_read(self):
        # Account Type alone missing: the row is booked and said, as in a file
        # of its rows (`_read_qt_rows`, the short row).
        head = QH.replace(',Account Type', '')
        for part in (_under(self.TWO, COLS[:-1]), head + self.TWO):     # the rows cut too, or whole
            txs, err = qt_parse({'a.csv': self.ONE + part})
            self.assertEqual([(t['quantity'], t['price']) for t in txs],
                             [(10.0, 10.0), (10.0, 20.0)])
            self.assertIn('no Account Type cell', err)
        for name, spell in (('one name', lambda h: h.replace('Net Amount', 'Net amount')),
                            ('upper case', str.upper), ('lower case', str.lower)):
            for order in (COLS, _exchanged('Quantity', 'Price')):
                head, _, rows = _under(self.TWO, order).partition('\n')
                with self.subTest(name, order=order):
                    self.assertEqual(self._second(spell(head) + '\n' + rows), (10.0, 20.0, 200.0))

    def test_a_blank_column_in_one_header_alone(self):
        for first, second in ((COLS + [''], COLS), (COLS, COLS + [''])):
            head, _, rows = _under(self.ONE, first).partition('\n')
            txs, err = _parse_text(head + '\n' + rows + _under(self.TWO, second))
            self.assertEqual([(t['quantity'], t['price']) for t in txs],
                             [(10.0, 10.0), (10.0, 20.0)], err)

    def test_an_overlap_in_another_order_is_refused(self):
        self.assertIn('line', self._refused(
            self.TWO + _under(self.TWO, _exchanged('Quantity', 'Price'))))

    # A spin-off of 10 ZXW.TO on 10 ZYQ, and later trades of ZXW in USD.
    LEG = qrow(td='2025-05-06', action='DIS', sym='ZXW', qty='10', price='0', gross='0',
               net='0', acct=A, act='Dividends',
               desc='ZXW CORP WTS SPINOFF ON 10 SHS FROM SEC# S999001 ZYQ CORP REC 05/01/25')
    CHILD = qrow(td='2025-05-20', sym='ZXW', desc='ZXW CORP WTS', qty='10', price='3',
                 gross='-30', net='-30', cur='USD', acct=A)

    def _events(self, **files):
        """What the corporate-action stage reads of each file, the others its context."""
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for name, body in files.items():
                paths.append(Path(d) / f'{name}.csv')
                paths[-1].write_text(QH + body, encoding='utf-8')
            with contextlib.redirect_stderr(io.StringIO()):
                QuestradeBrokerage.prepare_files(paths)
                return sorted({(e.date, e.source_symbol, e.target_symbol, e.qty_received)
                               for p in paths for e in parse_questrade_corporate_actions(
                                   p, 'margin', context_files=paths)})

    def test_the_spin_off_step_reads_each_part_the_same_way(self):
        want = [('2025-05-06', 'ZYQ.TO', 'ZXW.US', 10.0)]
        for name, order in (('the same', COLS), ('symbol, description', _exchanged('Symbol', 'Description')),
                            ('account, activity', _exchanged('Account #', 'Activity Type')),
                            ('price before quantity', _exchanged('Quantity', 'Price')),
                            ('one column more', COLS[:3] + ['Note'] + COLS[3:])):
            with self.subTest(name):
                # The leg, the parent's trade or the child's in the second part.
                self.assertEqual(self._events(
                    a=self.TWO + self.CHILD + _under(self.LEG, order)), want)
                self.assertEqual(self._events(
                    a=self.LEG + self.CHILD, b=self.ONE + _under(self.TWO, order)), want)
                self.assertEqual(self._events(
                    a=self.TWO + self.LEG, b=self.ONE + _under(self.CHILD, order)), want)
                # One leg in two downloads is one leg, a trailing comma in one or not.
                comma = (QH + self.TWO + self.LEG).replace('\n', ',\n') + QH + self.CHILD
                self.assertEqual(self._events(
                    a=self.TWO + self.CHILD + self.LEG, b=self.ONE + _under(self.LEG, order),
                    c=comma[len(QH.strip()):]), want)
                self.assertEqual(self._events(
                    a=self.TWO + self.CHILD + self.LEG, b=self.ONE + _under(self.LEG, order)), want)


def _usd(rate='0.7000', **kw):
    """10 ZYQ.TO at 50.00 CAD and 5.00 commission, paid 353.50 USD: 505.00
    CAD at 0.70."""
    d = dict(sym='ZYQ.TO', desc=f'ZYQ INC WE ACTED AS AGENT EXCHANGE RATE {rate}', qty='10',
             price='50.00', gross='-500.00', comm='-5.00', net='-353.50', cur='USD', acct=A)
    return qrow(**{**d, **kw})


@rule(R.CA_ACB_01)
class TestATradePricedInCadAndPaidInUsd(unittest.TestCase):

    def _booked(self, row):
        t, = qt_parse({'q.csv': row}, country='canada')[0]
        return (t['symbol'], t['currency'], round(t['price'], 4), round(t['commission'], 2),
                round(t['net_amount'], 2))

    def test_the_cash_paid_is_booked(self):
        self.assertEqual(self._booked(_usd()), ('ZYQ.TO', 'USD', 35.0, 3.5, 353.5))
        self.assertEqual(self._booked(_usd(action='Sell', qty='-10', gross='500.00',
                                           net='346.50')),
                         ('ZYQ.TO', 'USD', 35.0, 3.5, 346.5))
        self.assertEqual(self._booked(_usd(comm='0', net='-350.00')),
                         ('ZYQ.TO', 'USD', 35.0, 0.0, 350.0))

    def test_a_row_of_no_conversion_and_the_cad_side_are_as_before(self):
        self.assertEqual(self._booked(_usd('1.0000', net='-505.00')),
                         ('ZYQ.TO', 'USD', 50.0, 5.0, 505.0))
        sym, cur, _p, _c, net = self._booked(_usd('1.3500', cur='CAD', sym='ZYQ',
                                                  net='-681.75'))
        self.assertEqual((sym, cur, net), ('ZYQ.US', 'CAD', 681.75))

    def test_the_listings_other_rows_are_read_as_before(self):
        # Two purchases of one listing in USD, one stating a rate: a payment
        # under a code, a dotted code or no Symbol is that listing's.
        unit = dict(sym='ZYQ.U.TO', price='8', gross='-80', net='-80', comm='0', cur='USD', acct=A)
        for first in (qrow(desc='ZYQ INC WE ACTED AS AGENT EXCHANGE RATE 1.0000', **unit),
                      _usd(sym='ZYQ.TO')):
            sym = first.split(',')[3]
            second = qrow(td='2025-03-03', desc='ZYQ INC WE ACTED AS AGENT', **{**unit, 'sym': sym})
            for code in ('S123456', '.ZYQ', ''):
                with self.subTest(sym, code=code):
                    txs, err = qt_parse({'q.csv': first + second + qrow(
                        td='2025-04-08', action='RTC', sym=code, cur='USD', acct=A, qty='0',
                        price='0', gross='0', net='10', act='Dividends',
                        desc='ZYQ INC RETURN OF CAPITAL ON 20 SHS')}, country='canada')
                    self.assertEqual({t['symbol'] for t in txs}, {sym})
                    self.assertNotIn('several traded symbols', err)

    def test_amounts_that_do_not_agree_are_refused_naming_the_row(self):
        for name, row in (('net not converted', _usd(net='-505.00')),
                          ('rate the other way', _usd('1.4286')),
                          ('rate 0', _usd('0.0000')), ('net 0', _usd(net='0.00')),
                          ('a rate over 1', _usd('1.3500', net='-681.75')),
                          ('no listing named', _usd(sym='ZYQ')),
                          ('a US-dollar unit', _usd(sym='ZYQ.U.TO')),
                          ('another currency', _usd(cur='EUR'))):
            with self.subTest(name), self.assertRaises(BrokerageParseError) as cm:
                qt_parse({'q.csv': row}, country='canada')
            self.assertRegex(str(cm.exception), r'q\.csv')


if __name__ == '__main__':
    unittest.main()
