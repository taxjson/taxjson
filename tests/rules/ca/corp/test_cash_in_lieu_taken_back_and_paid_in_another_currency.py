"""TJ-6429 (Questrade) and TJ-6430 (RBC): a spin-off's cash in lieu paid in
one currency, taken back and paid in the other is one sale, for the cash that
stands (CA-CORP-05). The rows were added across the currencies under the
first row's: 15.00 CAD, -15.00 CAD and 10.00 USD sold the fraction for
10.00 CAD where 10.00 USD is 15.00.

45 ZYQ.TO at 10; s.86.1 moves 90.00 to the 4.5 ZYR.TO (20 a share), so the
0.5 paid in cash costs 10.00.
"""
import re
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from _support import corp_projects as P

ELECT = [('rollover_s_86_1', ['allocated_acb_cad=90'])]
DIVIDEND = [('taxable_deemed_dividend', ['fmv_per_share=20'])]


def income(ran, acct='margin'):
    """The dividends of the account's books."""
    return [r['net_amount'] for r in ran._doc(f'{acct}_base.json')['transactions']
            if r['action'] == 'DIVIDEND']


def qt_book(paid):
    """`paid`: (month-day, amount, currency) of each cash-in-lieu row."""
    return {('margin', 'q.csv'): P.QT_HEAD
            + P.qt('2026-01-05', 'Buy', 'ZYQ.TO', 'ZYQ PARENT CORP WE ACTED AS AGENT', 45,
                   net=-450, price=10, act='Trades')
            + P.qt('2026-06-15', 'DIS', 'ZYR.TO', 'ZYR SPINCO INC SPINOFF FROM SEC# X123456 '
                   'ZYQ PARENT CORP REC 06/01/26 PAY 06/15/26 ON 45 SHS', 4)
            + ''.join(P.qt(f'2026-{d}', 'CIL', 'ZYR.TO', 'ZYR SPINCO INC CASH IN LIEU OF .5 SHS',
                           0, net=f'{v:.2f}', act='Other', cur=c) for d, v, c in paid)}


def rbc_book(paid, words='0.5 SHS'):
    return {('margin', 'r.csv'): P.RBC_HEAD
            + P.rbc('2026-01-05', 'Buy', 'ZYQ', 'ZYQ PARENT CORP', 45, '-450',
                    'ZYQ PARENT CORP', price='10')
            + P.rbc('2026-06-15', 'Reorganization', 'ZYR', 'ZYR SPINCO INC', 4, 0,
                    'DIS - ZYR SPINCO INC SPINOFF ON 45 SHS FROM SEC# X123456 ZYQ PARENT CORP '
                    'REC 06/01/26 PAY 06/15/26')
            + ''.join(P.rbc(f'2026-{d}', 'Reorganization', 'ZYR', 'ZYR SPINCO INC', 0, f'{v:.2f}',
                            f'CIL - ZYR SPINCO INC CASH IN LIEU OF {words}', cur=c)
                      for d, v, c in paid)}


class TestTakenBackInAnotherCurrency(unittest.TestCase):

    def _both(self, paid, gains, held):
        for book in (qt_book, rbc_book):
            with self.subTest(book=book.__name__, paid=paid):
                ran = P.run(self, book(paid), ELECT)
                self.assertEqual(ran.code, 0, ran.said)
                self.assertEqual(ran.gains(), gains)
                self.assertEqual(ran.held(), held)

    @rule(R.CA_CORP_05)
    def test_the_cash_that_stands_is_the_sale(self):
        left = {'ZYQ.TO': (45, 360.0), 'ZYR.TO': (4, 80.0)}
        for paid in ([('06-18', 15, 'CAD'), ('06-18', -15, 'CAD'), ('06-18', 10, 'USD')],
                     [('06-18', 10, 'USD'), ('06-20', -10, 'USD'), ('06-22', 15, 'CAD')]):
            self._both(paid, [('ZYR.TO', 0.5, 10.0, 5.0)], left)

    @rule(R.CA_CORP_05)
    def test_one_currency_reads_as_before(self):
        left = {'ZYQ.TO': (45, 360.0), 'ZYR.TO': (4, 80.0)}
        self._both([('06-18', 15, 'CAD'), ('06-20', -15, 'CAD'), ('06-22', 15, 'CAD')],
                   [('ZYR.TO', 0.5, 10.0, 5.0)], left)

    @rule(R.CA_CORP_05)
    def test_all_of_it_taken_back_sells_nothing(self):
        self._both([('06-18', 10, 'USD'), ('06-20', -10, 'USD')], [],
                   {'ZYQ.TO': (45, 360.0), 'ZYR.TO': (4, 90.0)})

    @rule(R.CA_CORP_05)
    def test_two_currencies_left_are_no_one_sale(self):
        # The reversal of one may be in an export not here: said, never added.
        paid = [('06-18', 10, 'USD'), ('06-22', 15, 'CAD')]
        ran = P.run(self, rbc_book(paid), ELECT)
        self.assertEqual(ran.gains(), [])
        self.assertRegex(ran.diag(), r'UNBOOKED: \[row=r\.csv:4:\w+\].*'
                                     r'cash in lieu 10\.00 USD and 15\.00 CAD .*NOT booked')
        ran = P.run(self, qt_book(paid), ELECT)
        self.assertIn('is paid in two currencies (10.00 USD and 15.00 CAD)', ran.diag())

    @rule(R.CA_CORP_05)
    def test_under_the_dividend_the_fraction_is_bought_and_sold(self):
        # The 4 delivered are left: a sale alone, as was advised, left 3.5.
        paid = [('06-18', 10, 'USD'), ('06-22', 15, 'CAD')]
        ran = P.run(self, rbc_book(paid), DIVIDEND)
        self.assertRegex(ran.diag(), 'a BUY of the fraction at its value and its SELL for the cash')
        key = re.search(r'\[(row=[^]]+)\]', ran.diag()).group(1)
        files = rbc_book(paid)
        files['margin', 'f.tt'] = ('BUYSELL 2026-06-15 10:00:00 ZYR.TO 0.5 CAD 20 10 0\n'
                                   f'BUYSELL 2026-06-22 10:00:00 ZYR.TO -0.5 CAD 60 30 0 {key}\n')
        ran = P.run(self, files, DIVIDEND)
        self.assertEqual(ran.held()['ZYR.TO'], (4, 80.0))
        self.assertNotIn('UNBOOKED: [', ran.diag())


class TestTwoBrokerAccounts(unittest.TestCase):
    """Two RBC accounts of 45 in one taxjson account, their copies kept apart
    by the cash's currency: the equal rows were taken for one row reported
    twice, and half the new shares and of the 90.00 moved were gone."""

    def _run(self, first, second):
        other = rbc_book(second)['margin', 'r.csv'].replace(P.ACCT, '99900088')
        return P.run(self, {**rbc_book(first), ('margin', 's.csv'): other}, ELECT)

    @rule(R.CA_CORP_05, R.CA_CORP_06)
    def test_one_paid_in_each_currency(self):
        ran = self._run([('06-18', 15, 'CAD')], [('06-18', 10, 'USD')])
        # 10.00 a new share: each half costs 5.00 and is sold for 15.00
        self.assertEqual(ran.gains(), [('ZYR.TO', 0.5, 5.0, 10.0)] * 2)
        self.assertEqual(ran.held(), {'ZYQ.TO': (90, 810.0), 'ZYR.TO': (8, 80.0)})

    @rule(R.CA_CORP_06)
    def test_lines_that_added_the_second_account_are_named(self):
        # The book above, right before with the second account's 4.5 and its
        # amount by hand: 12.5 held now, and nothing said so.
        for amount in ('45.00', '45.01'):       # shared 22.50 and 22.51
            hand = ('BUYSELL 2026-06-15 10:00:00 ZYR.TO 4.5 CAD 0 0 0\n'
                    f'ADJUST 2026-06-15 10:00:00 ZYQ.TO CAD -{amount}\n'
                    f'ADJUST 2026-06-15 10:00:01 ZYR.TO CAD {amount}\n')
            files = {**rbc_book([('06-18', 15, 'CAD')]),
                     ('margin', 's.csv'): rbc_book([('06-18', 10, 'USD')])[
                         'margin', 'r.csv'].replace(P.ACCT, '99900088')}
            elect = [('rollover_s_86_1', [f'allocated_acb_cad={amount}'])]
            with self.subTest(amount=amount):
                ran = P.run(self, {**files, ('margin', 'f.tt'): hand}, elect)
                self.assertIn(
                    'ATTENTION: dedup: .tt lines may count a holding twice: '
                    'f.tt 2026-06-15 BUYSELL ZYR.TO 4.5; '
                    f'f.tt 2026-06-15 ADJUST ZYQ.TO -{amount}; '
                    f'f.tt 2026-06-15 ADJUST ZYR.TO {amount}. The corporate action of '
                    '2026-06-15 (ZYQ.TO, ZYR.TO) has the same rows in two broker accounts',
                    ran.diag())
                self.assertIn('.tt lines may count a holding', ' '.join(ran.said.split()))
                ran = P.run(self, files, elect)
                self.assertNotIn('ATTENTION: dedup', ran.diag())
                self.assertIn('moved once, shared by them: check that it is the amount for all',
                              ran.diag())

    @rule(R.CA_CORP_06)
    def test_books_read_back_from_a_tt_file_are_not_two_accounts(self):
        # (made by hand: such books keep the event id and the words)
        from taxjson.bin.taxjson_merge2 import _two_accounts_rows
        from taxjson.model.transaction import TaxTransaction
        def rows(source):
            return [TaxTransaction(action='BUYSELL', date='2026-06-15', symbol='ZYR.TO', quantity=4,
                                   corp_event_id='E', source=source, description=d)
                    for d in ('Spinoff', 'Spinoff (holding 2)')]
        self.assertEqual(len(_two_accounts_rows(rows('r.csv'))), 2)
        self.assertEqual(_two_accounts_rows(rows('f.tt')), [])

    @rule(R.CA_CORP_05, R.CA_CORP_06)
    def test_each_paid_in_both(self):
        both = [('06-18', 15, 'CAD'), ('06-18', 10, 'USD')]
        ran = self._run(both, both)
        self.assertEqual(ran.held(), {'ZYQ.TO': (90, 810.0), 'ZYR.TO': (8, 90.0)})

    @rule(R.CA_CORP_07)
    def test_each_paid_in_both_under_the_dividend(self):
        # 4 shares at 20.00 in each account: one of the two was dropped.
        both = rbc_book([('06-18', 15, 'CAD'), ('06-18', 10, 'USD')])['margin', 'r.csv']
        ran = P.run(self, {('margin', 'r.csv'): both,
                           ('margin', 's.csv'): both.replace(P.ACCT, '99900088')}, DIVIDEND)
        self.assertEqual(income(ran), [80.0, 80.0])

    @rule(R.CA_CORP_05, R.CA_CORP_06)
    def test_a_fraction_one_account_states_is_not_sold_for_the_others_cash(self):
        # The first account's cash has no fraction ("FRAC SHARES"): said. The
        # second's half is sold for its own 10.00 (15.00 CAD), at 90 / 8.5 a
        # share, or at its value as a dividend.
        for first in ([('06-18', 5, 'CAD'), ('06-18', 7, 'USD'), ('06-19', -5, 'CAD')],
                      [('06-18', 7, 'USD')], [('06-18', 7, 'CAD')]):
            second = [('06-18', 15, 'CAD') if first[0][2] == 'CAD' and len(first) == 1
                      else ('06-18', 10, 'USD')]
            files = {('margin', 'r.csv'): rbc_book(first, 'FRAC SHARES')['margin', 'r.csv'],
                     ('margin', 's.csv'): rbc_book(second)['margin', 'r.csv'].replace(
                         P.ACCT, '99900088')}
            for elect, sale, left in (
                    (ELECT, ('ZYR.TO', 0.5, 5.29, 9.71),
                     {'ZYQ.TO': (90, 810.0), 'ZYR.TO': (8, 84.71)}),
                    (DIVIDEND, ('ZYR.TO', 0.5, 10.0, 5.0),
                     {'ZYQ.TO': (90, 900.0), 'ZYR.TO': (8, 160.0)})):
                with self.subTest(first=first, elect=elect):
                    ran = P.run(self, files, elect)
                    self.assertEqual([g for g in ran.gains() if g[1]], [sale])
                    self.assertEqual(ran.held(), left)
                    self.assertRegex(ran.diag(), r'UNBOOKED: \[row=r\.csv:\d:\w+\].* cash in '
                                                 rf'lieu 7\.00 {first[-1][2] if len(first) == 1 else "USD"}')

    @rule(R.CA_CORP_05, R.CA_CORP_07)
    def test_a_line_that_names_one_accounts_cash_leaves_the_others_sale(self):
        # The UNBOOKED line followed to the word: both halves are sold, each
        # for its own cash. The line was read for the other account as well:
        # its stated sale and its fraction's 10.00 of dividend were gone, and
        # it asked for the key to be moved to its own row.
        for cash in (('06-18', 10, 'CAD'), ('06-18', 10, 'USD')):
            files = {('margin', 'r.csv'): rbc_book([('06-18', 12, 'CAD')])['margin', 'r.csv'],
                     ('margin', 's.csv'): rbc_book([cash], 'FRAC SHARES')[
                         'margin', 'r.csv'].replace(P.ACCT, '99900088')}
            with self.subTest(cash=cash):
                ran = P.run(self, files, DIVIDEND)
                key = re.search(r'UNBOOKED: \[(row=s\.csv:[^]]+)\]', ran.diag()).group(1)
                files['margin', 'f.tt'] = (
                    'BUYSELL 2026-06-15 10:00:00 ZYR.TO 0.5 CAD 20 -10 0\n'
                    f'BUYSELL 2026-06-18 10:00:00 ZYR.TO -0.5 CAD 20 10 0 {key}\n')
                ran = P.run(self, files, DIVIDEND)
                self.assertEqual(sorted(g for g in ran.gains() if g[1]),
                                 [('ZYR.TO', 0.5, 10.0, 0.0), ('ZYR.TO', 0.5, 10.0, 2.0)])
                self.assertEqual(income(ran), [90.0, 80.0])
                self.assertEqual(ran.held()['ZYR.TO'], (8, 160.0))
                self.assertNotIn('UNBOOKED: [', ran.diag())

    @rule(R.CA_CORP_05)
    def test_a_line_that_names_both_accounts_row_is_read_for_each(self):
        # (made by hand: the row in two exports; its own key always counts)
        from types import SimpleNamespace as N
        from taxjson.lib.corp_actions import tt_sales_for
        one, two = 'r.csv:4:' + 'a' * 16, 's.csv:4:' + 'b' * 16
        first = N(event_id='E', cil_row_key=one)
        second = N(event_id='E', cil_row_key=two, cil_row_copies=(one,))
        other = N(event_id='F', cil_row_key=two)
        lines = [{'source': 'f.tt:1', 'row': one}, {'source': 'f.tt:2', 'row': two},
                 {'source': 'f.tt:3', 'quantity': -0.5}]
        def read(event, events):
            return [r['source'] for r in tt_sales_for(event, events, lines)]
        self.assertEqual(read(first, [first, second]), ['f.tt:1', 'f.tt:3'])
        self.assertEqual(read(second, [first, second]), ['f.tt:1', 'f.tt:2', 'f.tt:3'])
        self.assertEqual(read(first, [first, other]), ['f.tt:1', 'f.tt:2', 'f.tt:3'])
        self.assertEqual(tt_sales_for(first, [first], None), [])

    @rule(R.CA_CORP_05)
    def test_a_copy_taken_back_joins_one_paid_in_the_other_currency(self):
        # Its key stays good on a .tt line, and so does the paid one's.
        back = [('06-18', 15, 'CAD'), ('06-19', -15, 'CAD')]
        files = {('margin', 'r.csv'): rbc_book(back)['margin', 'r.csv'],
                 ('margin', 's.csv'): rbc_book([('06-18', 10, 'USD')], 'FRAC SHARES')[
                     'margin', 'r.csv'].replace(P.ACCT, '99900088')}
        ran = P.run(self, files, ELECT)
        self.assertEqual(ran.held(), {'ZYQ.TO': (90, 810.0), 'ZYR.TO': (8, 90.0)})
        key = re.search(r'UNBOOKED: \[(row=s\.csv:[^]]+)\].* lieu 10\.00 USD', ran.diag()).group(1)
        files['margin', 'f.tt'] = ('BUYSELL 2026-06-15 10:00:00 ZYR.TO 0.5 CAD 0 0 0\n'
                                   f'BUYSELL 2026-06-18 10:00:00 ZYR.TO -0.5 CAD 30 15 0 {key}\n')
        ran = P.run(self, files, ELECT)
        self.assertEqual((ran.code, ran.held()['ZYR.TO'][0]), (0, 8))
        self.assertNotIn('UNBOOKED: [', ran.diag())

    @rule(R.CA_CORP_06)
    def test_one_account_in_two_exports_is_still_one(self):
        paid = [('06-18', 15, 'CAD')]
        files = {**rbc_book(paid), ('margin', 's.csv'): rbc_book(paid)['margin', 'r.csv']}
        ran = P.run(self, files, ELECT)
        self.assertEqual(ran.held(), {'ZYQ.TO': (45, 360.0), 'ZYR.TO': (4, 80.0)})


class TestTwoBrokers(unittest.TestCase):
    """45 ZYQ.TO at Questrade and 45 at RBC in one taxjson account: the two
    spin-offs' rows are equal field for field, and the merge took RBC's for
    Questrade's repeated. The 45.00 elected is moved at each."""

    def _run(self, questrade, rbc, elect=(('rollover_s_86_1', ['allocated_acb_cad=45']),),
             acct='margin', **how):
        files = {(acct, 'q.csv'): qt_book(questrade)['margin', 'q.csv'],
                 (acct, 's.csv'): rbc_book(rbc)['margin', 'r.csv'].replace(P.ACCT, '99900088')}
        return P.run(self, files, elect, acct=acct, **how)

    @rule(R.CA_CORP_05, R.CA_CORP_06)
    def test_both_holdings_are_booked(self):
        half = [('06-18', 15, 'CAD')]
        both = [('06-18', 15, 'CAD'), ('06-20', 10, 'USD')]
        for questrade, rbc, new, sales in (
                ([], [], 90.0, []),
                (half, half, 80.0, [('ZYR.TO', 0.5, 5.0, 10.0)] * 2),
                # Questrade's own rows: each half bought at 0 on its day
                (both, [], 79.72, [('ZYR.TO', 0.5, 5.29, 9.71), ('ZYR.TO', 0.5, 4.98, 10.02)])):
            with self.subTest(questrade=questrade, rbc=rbc):
                ran = self._run(questrade, rbc)
                self.assertEqual(ran.held(), {'ZYQ.TO': (90, 810.0), 'ZYR.TO': (8, new)})
                self.assertEqual(ran.gains(), sales)
                self.assertIn('has the same rows at two brokers: both are booked', ran.diag())

    @rule(R.CA_CORP_07)
    def test_both_dividends_are_income(self):
        ran = self._run([], [], DIVIDEND)
        self.assertEqual(income(ran), [80.0, 80.0])
        self.assertEqual(ran.held()['ZYR.TO'], (8, 160.0))

    def _by_hand(self, lines, elect, **how):
        """The book with `lines` in a .tt file: its run, the lines named."""
        files = {('margin', 'q.csv'): qt_book([])['margin', 'q.csv'],
                 ('margin', 's.csv'): rbc_book([])['margin', 'r.csv'].replace(P.ACCT, '99900088'),
                 ('margin', 'f.tt'): ''.join(f'{x}\n' for x in lines)}
        ran = P.run(self, files, elect, **how)
        said = re.search(r'ATTENTION: dedup: \.tt lines may count a holding twice: (.*?)\. '
                         r'The corporate action of 2026-06-15 ', ran.diag())
        # On the console too, as the run's width has it.
        self.assertEqual(bool(said), '.tt lines may count a holding'
                         in ' '.join(ran.said.split()))
        return ran, said.group(1).split('; ') if said else []

    @rule(R.CA_CORP_06, R.CA_CORP_07)
    def test_lines_that_added_the_second_holding_are_named(self):
        # Right before, and counted twice now: said on the console, every
        # line of them, so that taking them out gives the right book.
        rollover = [('rollover_s_86_1', ['allocated_acb_cad=45'])]
        for elect, lines, named in (
                (rollover, ['BUYSELL 2026-06-15 10:00:00 ZYR.TO 4 CAD 0 0 0',
                            'ADJUST 2026-06-15 10:00:00 ZYQ.TO CAD -45.00',
                            'ADJUST 2026-06-15 10:00:01 ZYR.TO CAD 45.00'],
                 ['f.tt 2026-06-15 BUYSELL ZYR.TO 4', 'f.tt 2026-06-15 ADJUST ZYQ.TO -45.00',
                  'f.tt 2026-06-15 ADJUST ZYR.TO 45.00']),
                (rollover, ['ADJUST 2026-06-14 10:00:00 ZYQ.TO CAD -45.00',
                            'BUYSELL 2026-06-16 10:00:00 ZYR.TO 4 CAD 11.25 -45 0'],
                 ['f.tt 2026-06-14 ADJUST ZYQ.TO -45.00', 'f.tt 2026-06-16 BUYSELL ZYR.TO 4']),
                (DIVIDEND, ['BUYSELL 2026-06-15 10:00:00 ZYR.TO 4 CAD 20 -80 0'],
                 ['f.tt 2026-06-15 BUYSELL ZYR.TO 4'])):
            with self.subTest(lines=lines):
                ran, said = self._by_hand(lines, elect)
                self.assertEqual(ran.held()['ZYR.TO'][0], 12)
                self.assertEqual(said, named)

    @rule(R.CA_CORP_06)
    def test_an_amount_given_for_both_is_asked_about(self):
        # 90.00 for the two, the second's shares by hand: right before. With
        # the line taken out as it says, 180.00 is moved.
        line, one = 'BUYSELL 2026-06-15 10:00:00 ZYR.TO 4 CAD 0 0 0', 'the amount for one holding'
        for lines in ([line], []):
            ran, said = self._by_hand(lines, ELECT)
            self.assertEqual(len(said), len(lines))
            self.assertEqual(ran.held()['ZYQ.TO'], (90, 720.0))
            self.assertIn(one, ran.diag())
        self.assertNotIn(one, self._by_hand([], DIVIDEND)[0].diag())

    @rule(R.CA_CORP_07)
    def test_a_line_under_the_name_the_map_gives_is_named(self):
        _ran, said = self._by_hand(['BUYSELL 2026-06-15 10:00:00 ZYRX.TO 4 CAD 20 -80 0'],
                                   DIVIDEND, ticker_map='GLOBAL ZYR.TO ZYRX.TO\n')
        self.assertEqual(said, ['f.tt 2026-06-15 BUYSELL ZYRX.TO 4'])

    @rule(R.CA_CORP_07)
    def test_other_trades_by_hand_are_not_named(self):
        for line in ('BUYSELL 2026-09-15 10:00:00 ZYR.TO 10 CAD 20 -200 0',
                     'BUYSELL 2026-06-15 10:00:00 ZYQ.TO 4 CAD 20 -80 0',
                     'BUYSELL 2026-04-15 10:00:00 ZYR.TO 4 CAD 20 -80 0',
                     'BUYSELL 2026-06-20 10:00:00 ZYR.TO -4 CAD 20 80 0'):
            with self.subTest(line=line):
                self.assertEqual(self._by_hand([line], DIVIDEND)[1], [])

    @rule(R.CA_CORP_11)
    def test_in_a_registered_account(self):
        ran = self._run([], [], (), 'rrsp', accounts=P.RRSP)
        self.assertEqual(ran.held('rrsp'), {'ZYQ.TO': (90, 900.0), 'ZYR.TO': (8, 0.0)})

    @rule(R.CA_CORP_06)
    def test_a_second_download_of_each_changes_nothing(self):
        files = {('margin', 'q.csv'): qt_book([])['margin', 'q.csv'],
                 ('margin', 's.csv'): rbc_book([])['margin', 'r.csv'].replace(P.ACCT, '99900088')}
        files['margin', 'q2.csv'], files['margin', 's2.csv'] = files.values()
        ran = P.run(self, files, [('rollover_s_86_1', ['allocated_acb_cad=45'])])
        self.assertEqual(ran.held(), {'ZYQ.TO': (90, 810.0), 'ZYR.TO': (8, 90.0)})
        # No row of the books says it is of a broker account of its own.
        self.assertFalse([r for r in ran._doc('margin_base.json')['transactions']
                          if str(r.get('source_account', '')).startswith('corp:')])

    @rule(R.CA_CORP_06)
    def test_two_documents_of_one_broker_are_read_as_before(self):
        # (made by hand: a run makes one a broker)
        from taxjson.bin.taxjson_merge2 import _two_brokers_rows
        from taxjson.model.transaction import TaxTransaction
        def stamped(*brokers):
            rows = [TaxTransaction(action=a, date='2026-06-15', symbol='ZYR.TO', quantity=4)
                    for _b in brokers for a in ('BUYSELL', 'SPLIT')]
            return [(t.action, t.source_account) for t in _two_brokers_rows(rows, [
                {'count': 2, 'original_metadata': {'source': 'taxjson-corp-actions',
                                                   **({'brokerage': b} if b else {})}}
                for b in brokers])]
        self.assertEqual(stamped('questrade', 'questrade'), [])
        self.assertEqual(stamped('questrade', ''), [])      # an older release's document
        self.assertEqual(stamped('questrade', 'rbc_direct'),
                         [('BUYSELL', 'corp:questrade'), ('BUYSELL', 'corp:rbc_direct')])


if __name__ == '__main__':
    unittest.main()
