"""What a Questrade row leaves in doubt is said on the console of `tjs run`,
not in work/*.diag alone:

- two listings of one company name that the books keep as two securities,
  with the ticker.map line that decides, and only while no line does and no
  journal joined them (backlog TJ-6315); so is a Questrade code of several
  listings, and not a dotted ticker of one of them;
- a .tt SPLIT line beside the broker's row of the same split (TJ-6315);
- a dividend, return of capital or stock dividend booked under a bare symbol
  on one listing where the row states the units another line held and the
  booked one never did: the books stay as the export's one traded listing
  has them (TJ-6302).

All data synthetic: made-up tickers (SYQ, SAMPLF), account 99900001.
"""
import contextlib
import io
import json
import unittest

from _support.cli_inproc import inproc_let_go
from _support.qt_split_readings import FUND, buy, project, qt, sell, split, write
from taxjson.bin.taxjson_merge2 import warn_duplicate_splits
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R
from tax_rules import rule

N = 'SYQ CORP'
PAIR = 'may be one security'
MOVED = 'booked on SYQ.US may be SYQ.TO'


def _pay(action, sym, name, cur, words='CASH DIV', on=100, qty='0', net='5.00',
         day='2025-10-01'):
    return qt(day, action, sym, f'{name} {words} ON {on} SHS', qty, net, cur, 'Dividends')


class _Run(unittest.TestCase):

    def run_book(self, rows, tt=None, ticker_map='', accounts=None):
        root = project('canada', accounts=accounts)
        write(root, rows, tt=tt, ticker_map=ticker_map)
        rc, out, err = inproc_let_go(root, 'run', '--no-input')
        self.assertEqual(rc, 0, out + err)
        rows = json.loads((root / 'work/margin_base.json').read_text())['transactions']
        return out + err, [(t['action'], t['symbol'], round(t['net_amount'], 2)) for t in rows]


class TestTwoListingsOfOneName(_Run):
    BOTH = [buy('2025-01-08', 'SYQ.TO', N, 10, 'CAD'), buy('2025-01-09', 'SYQ', N, 10, 'USD'),
            _pay('DIV', 'SYQ', N, 'USD', on=10)]

    def test_said_once_with_the_line_that_decides(self):
        con, _ = self.run_book(self.BOTH)
        self.assertEqual(con.count(PAIR), 1, con)
        # The line that decides is in the headline (docs/output-style.md).
        self.assertIn('ATTENTION: margin: SYQ.US and SYQ.TO may be one security: if so, add '
                      '`TOBASE SYQ.US SYQ.TO` to ticker.map. ', con)
        self.assertIn('`TOBASE SYQ.US SYQ.TO`', con)
        self.assertIn('`DISTINCT SYQ.US SYQ.TO`', con)

    def test_quiet_once_ticker_map_decides(self):
        for line in ('TOBASE SYQ.US SYQ.TO', 'DISTINCT SYQ.TO SYQ.US',
                     'GLOBAL SYQ.US SYQX.TO\nGLOBAL SYQ.TO SYQX.TO'):
            with self.subTest(line):
                self.assertNotIn(PAIR, self.run_book(self.BOTH, ticker_map=line + '\n')[0])

    def test_quiet_in_a_sheltered_account(self):
        self.assertNotIn(PAIR, self.run_book(self.BOTH, accounts={'margin': 'sheltered'})[0])


class TestACodeOfSeveralListings(_Run):
    BOTH = [buy('2025-01-08', 'SYQ.TO', N, 30, 'CAD'), buy('2025-01-09', 'SYQ', N, 20, 'USD')]
    SAID = 'matches several traded symbols'

    def test_a_dotted_ticker_of_one_of_them_is_quiet(self):
        rows = self.BOTH + [_pay('DIV', '.SYQ', N, 'CAD', on=30, net='3.00'),
                            _pay('DIV', '.SYQ', N, 'USD', on=20, net='2.00')]
        for line in ('', 'TOBASE SYQ.US SYQ.TO\n', 'DISTINCT SYQ.US SYQ.TO\n'):
            with self.subTest(line):
                con, booked = self.run_book(rows, ticker_map=line)
                self.assertNotIn(self.SAID, con)
                self.assertEqual(sorted(b[2] for b in booked if b[0] == 'DIVIDEND'), [2.7, 3.0])

    def test_a_code_of_questrades_is_said(self):
        con, _ = self.run_book(self.BOTH + [_pay('DIV', 'S123456', N, 'USD', on=20)])
        self.assertIn("ATTENTION: questrade_2025.csv: 'S123456'", con)
        self.assertIn(self.SAID, con)


class TestASplitBookedByHandToo(_Run):
    ROWS = [buy('2025-01-08', 'SYQ.TO', N, 100, 'CAD', px=1),
            split('2025-04-01', 'SYQ.TO', N, 100, 50, 'CAD')]

    def test_the_tt_line_to_delete_is_named(self):
        for day in ('2025-04-01', '2025-04-03'):
            with self.subTest(day):
                con, _ = self.run_book(self.ROWS, tt=[f'SPLIT {day} 00:00:00 SYQ.TO SYQ.TO 1.5'])
                self.assertIn('ATTENTION: duplicate split: SYQ.TO', con)
                self.assertIn('delete the .tt line (start.tt line 1)', con)

    def test_two_rows_of_a_broker_ask_for_no_line_to_be_deleted(self):
        # TJ-6304: there is no line of the user's to delete.
        rows = [TaxTransaction(account='margin', action='SPLIT', date='2025-04-01', time=t,
                               symbol='SYQ.US', quantity=1.5, price=0.0, net_amount=0.0,
                               currency='CAD', source='questrade_2025.csv')
                for t in ('00:00:00', '09:30:00')]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            warn_duplicate_splits(rows, lines={})
        self.assertIn('warning: duplicate split: SYQ.US', err.getvalue())
        self.assertNotIn('delete', err.getvalue())


@rule(R.CA_XLIST_02)
class TestAPaymentOnTheOtherListing(_Run):
    """100 SYQ.TO held from a .tt file, 50 SYQ bought in USD by the export."""
    TT = ['BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 -1000 0']
    USD = [buy('2025-02-03', 'SYQ', N, 50, 'USD')]

    def test_each_kind_is_said_and_left(self):
        for action, words, qty, net, booked in (
                ('DIV', 'CASH DIV', '0', '5.00', ('DIVIDEND', 'SYQ.US', 5.0)),
                ('RTC', 'RETURN OF CAPITAL', '0', '5.00', ('ADJUST', 'SYQ.US', -5.0)),
                ('DIS', 'STOCK DIVIDEND', '5', '0', ('BUYSELL', 'SYQ.US', 0.0))):
            with self.subTest(action):
                con, rows = self.run_book(
                    self.USD + [_pay(action, 'SYQ', N, 'CAD', words, qty=qty, net=net)], self.TT)
                self.assertIn(booked, rows)
                self.assertIn('1 payment ' + MOVED, con)
                self.assertIn('paid on 100 units, what SYQ.TO held', con)

    def test_quiet_where_the_row_is_of_the_booked_line(self):
        for name, rows, tt, tmap in (
                ('its own units, paid in CAD', self.USD + [_pay('DIV', 'SYQ', N, 'CAD', on=50)],
                 self.TT, ''),
                ('the other line sold', self.USD + [_pay('DIV', 'SYQ', N, 'CAD')],
                 self.TT + ['BUYSELL 2025-05-06 10:00:00 SYQ.TO -100 CAD 12 1200 0'], ''),
                ('one line held', self.USD + [_pay('DIV', 'SYQ', N, 'CAD')], None, ''),
                ('joined', self.USD + [_pay('DIV', 'SYQ', N, 'CAD')], self.TT,
                 'TOBASE SYQ.US SYQ.TO\n'),
                ('its units sold since the record date', self.USD + [
                    sell('2025-09-20', 'SYQ', N, 10, 'USD'), _pay('DIV', 'SYQ', N, 'USD', on=50)],
                 ['BUYSELL 2025-01-06 10:00:00 SYQ.TO 50 CAD 10 -500 0'], ''),
                ('no units stated, paid in CAD', self.USD + [
                    qt('2025-10-01', 'DIV', 'SYQ', N + ' CASH DIV', '0', '5.00', 'CAD', 'Dividends')],
                 self.TT, ''),
                ('its units in a .tt line of unknown cost', [
                    buy('2025-02-03', 'SYQ.TO', N, 100, 'CAD'),
                    _pay('DIV', 'SYQ', N, 'USD')],
                 ['OPENING 2024-12-31 SYQ.US 100 cost=unknown'], 'DISTINCT SYQ.US SYQ.TO\n'),
                ('a line each, both of the units, both in USD', [
                    buy('2025-02-03', 'SYQ.TO', N, 30, 'CAD'), buy('2025-02-03', 'SYQ', N, 30, 'USD'),
                    _pay('DIV', 'SYQ.TO', N, 'USD', on=30), _pay('DIV', 'SYQ', N, 'USD', on=30)],
                 None, 'DISTINCT SYQ.US SYQ.TO\n')):
            with self.subTest(name):
                self.assertNotIn('payment booked on', self.run_book(rows, tt, tmap)[0])

    def test_no_tobase_line_against_the_users_distinct_one(self):
        rows = self.USD + [_pay('DIV', 'SYQ', N, 'CAD')]
        for tmap, offered in (('', True), ('DISTINCT SYQ.TO SYQ.US\n', False)):
            con, _ = self.run_book(rows, self.TT, tmap)
            line, = [ln for ln in con.splitlines() if MOVED in ln]
            self.assertEqual('TOBASE' in line, offered, line)

    def test_a_holding_journaled_to_its_usd_side(self):
        rows = [buy('2025-06-10', 'SAMPLF.TO', FUND, 100, 'CAD'),
                qt('2025-09-02', 'BRW', 'SAMPLF', FUND + ' JOURNAL POSITION TO USD', '-100', '0',
                   'CAD', 'Other'),
                qt('2025-09-02', 'BRW', 'SAMPLF', FUND + ' JOURNAL POSITION FROM CAD', '100', '0',
                   'USD', 'Other'),
                _pay('RTC', 'SAMPLF', FUND, 'USD', 'RETURN OF CAPITAL')]
        con, booked = self.run_book(rows)
        self.assertIn(('ADJUST', 'SAMPLF.US', -6.75), booked)
        self.assertIn('`TOBASE SAMPLF.US SAMPLF.TO`', con)
        # The line it offers puts the payment on the holding's cost.
        _, booked = self.run_book(rows, ticker_map='TOBASE SAMPLF.US SAMPLF.TO\n')
        self.assertIn(('ADJUST', 'SAMPLF.TO', -6.75), booked)


if __name__ == '__main__':
    unittest.main()
