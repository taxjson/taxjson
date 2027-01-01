"""TJ-6644: a Questrade share exchange beside the rows that share its books:
the person's own .tt lines for it, a trade of the old ticker on its day, the
new shares sold that day, and another broker's exchange of as many shares
(CA-CORP-03, CA-CORP-04, CA-CORP-11). What cannot be booked as elected is
left UNBOOKED and said, and the figures the books had stay.
"""
import re
import unittest
from datetime import date, timedelta

from tax_rules import rule
from taxjson.rules import ids as R
from _support import corp_projects as P
from _support import ib_corp_projects as IB
from _support.cli_inproc import inproc_let_go

ROLL = 'rollover_s_85_1_5'
TAXED = 'taxable_disposition'
AT_25 = ['fmv_per_share=25']
DAY = '2026-06-02'
JOINT = '[accounts.joint]\ntype = "taxable"\n'


def trade(day, side, sym, qty, price, lag=0):
    """A trade settling LAG days after it."""
    name = 'ZYQ ENERGY CORP' if sym == 'ZYQ.TO' else 'ZYQ PARTNERS INC'
    q = qty if side == 'Buy' else -qty
    settled = (date.fromisoformat(day) + timedelta(days=lag)).isoformat()
    return P.qt(day, side, sym, name + ' WE ACTED AS AGENT', q, -q * price, price,
                'Trades').replace(f',{day} 12', f',{settled} 12')


def exchange(qty=100, got=None, ratio='1:1'):
    return (P.qt(DAY, 'MGR', 'ZYQ.TO', f'ZYQ ENERGY CORP PLAN OF ARRANGEMENT @ {ratio}', -qty,
                 act='Corporate actions')
            + P.qt(DAY, 'MGR', 'ZXQ.TO', 'ZYQ PARTNERS INC SHRS RECEIVED THRU MERGER', got or qty,
                   act='Corporate actions'))


BUY = trade('2026-03-03', 'Buy', 'ZYQ.TO', 100, 20)
SELL = trade('2026-09-02', 'Sell', 'ZXQ.TO', 40, 30)


class _Projects(unittest.TestCase):

    def _run(self, rows, tt='', elect=ROLL, hints=(), files=None, **kw):
        files = {('margin', 'q.csv'): P.QT_HEAD + rows, **(files or {})}
        if tt:
            files[('margin', 'hand.tt')] = tt
        return P.run(self, files, [(elect, list(hints))] if elect else [], **kw)

    def _left_unbooked(self, ran, *words, acct='margin'):
        """The run ends, both rows are UNBOOKED for WORDS, and --strict refuses."""
        self.assertEqual(ran.code, 0, ran.said)
        self.assertEqual(len(re.findall(r"UNBOOKED: \[row=q\.csv:\d+:\w+\] \S+ action 'MGR'",
                                        ran.diag(acct))), 2, ran.diag(acct))
        for w in words:
            self.assertIn(w, ran.said)
        self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 1)

    def _keys(self, ran, acct='margin'):
        return list(dict.fromkeys(re.findall(r'UNBOOKED: \[(row=[^\]]+)\]', ran.diag(acct))))


class TestTheLinesAlreadyInTheBooks(_Projects):

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_a_purchase_or_an_opening_of_the_new_shares(self):
        for line in ('BUYSELL 2026-03-03 10:00:00 ZXQ.TO 100 CAD 20 2000 0\n',
                     'BUYSELL 2026-03-03 10:00:00 ZXQ.TO 40 CAD 20 800 0\n',
                     'OPENING 2025-12-31 ZXQ.TO 100 CAD 2000\n'):
            for elect, hints in ((ROLL, ()), (TAXED, AT_25)):
                with self.subTest(line=line, elect=elect):
                    ran = self._run(BUY + exchange() + SELL, line, elect, hints)
                    self._left_unbooked(ran, 'NOT booked: inputs/margin/hand.tt:1')
                    self.assertEqual(ran.gains(), [('ZXQ.TO', 40, 800.0, 400.0)])
                    self.assertEqual(ran.held()['ZYQ.TO'], (100, 2000.0))

    @rule(R.CA_CORP_03)
    def test_a_sale_and_a_purchase(self):
        pair = (f'BUYSELL {DAY} 10:00:00 ZYQ.TO -100 CAD 25 2500 0\n'
                f'BUYSELL {DAY} 10:01:00 ZXQ.TO 100 CAD 25 2500 0\n')
        rows = BUY.replace(',100,20', ',300,20').replace('-2000', '-6000') + exchange() + SELL
        want = [('ZYQ.TO', 100, 2000.0, 500.0), ('ZXQ.TO', 40, 1000.0, 200.0)]
        ran = self._run(rows, pair, TAXED, AT_25)
        self._left_unbooked(ran, 'they would count twice')
        self.assertEqual(ran.gains(), want)
        self.assertEqual(ran.held(), {'ZYQ.TO': (200, 4000.0), 'ZXQ.TO': (60, 1500.0)})
        # `ignore` keeps the lines, and nothing is left to say.
        ran = self._run(rows, pair, 'ignore')
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(ran.gains(), want)

    @rule(R.CA_CORP_04)
    def test_a_rename_and_a_split(self):
        rows = (trade('2026-03-03', 'Buy', 'ZYQ.TO', 1000, 1) + exchange(1000, 100, '1:10')
                + trade('2026-09-02', 'Sell', 'ZXQ.TO', 10, 15))
        ran = self._run(rows, f'RENAME {DAY} ZYQ.TO ZXQ.TO\n'
                              f'SPLIT {DAY} 16:00:00 ZXQ.TO ZXQ.TO 0.1\n')
        self._left_unbooked(ran, 'hand.tt:2 (SPLIT')
        self.assertEqual(ran.gains(), [('ZXQ.TO', 10, 100.0, 50.0)])
        self.assertEqual(ran.held(), {'ZXQ.TO': (90, 900.0)})
        # One line that does both is the event's own split, counted once.
        ran = self._run(rows, f'SPLIT {DAY} 09:30:00 ZYQ.TO ZXQ.TO 0.1\n')
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(ran.held(), {'ZXQ.TO': (90, 900.0)})

    @rule(R.CA_CORP_03)
    def test_shares_of_the_new_company_the_exports_hold_are_no_line(self):
        ran = self._run(trade('2026-03-02', 'Buy', 'ZXQ.TO', 10, 10) + BUY + exchange(),
                        'BUYSELL 2026-03-04 10:00:00 ZWQ.TO 5 CAD 10 50 0\n', TAXED, AT_25)
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(ran.held()['ZXQ.TO'], (110, 2600.0))

    @rule(R.CA_CORP_03)
    def test_a_ticker_change_given_elsewhere_stops_a_taxed_exchange(self):
        line = f'RENAME {DAY} ZYQ.TO ZXQ.TO\n'
        joint = {('joint', 'j.csv'): (P.QT_HEAD + trade('2026-03-03', 'Buy', 'ZWQ.TO', 10, 20)
                                      ).replace(P.ACCT, '99900011'), ('joint', 'j.tt'): line}
        for where, kw in (('inputs/joint/j.tt:1', {'files': joint,
                                                   'accounts': P.MARGIN + JOINT}),
                          ('ticker.map:1', {'ticker_map': f'RENAME ZYQ.TO ZXQ.TO {DAY}\n'})):
            with self.subTest(where=where):
                ran = self._run(BUY + exchange() + SELL, elect=TAXED, hints=AT_25, **kw)
                self.assertEqual(ran.code, 1)
                self.assertIn(f'{where} moves ZYQ.TO to ZXQ.TO by hand', ran.said)

    @rule(R.CA_CORP_03)
    def test_a_ticker_change_after_the_exchange(self):
        # It moves the 5 old shares bought after it, not those exchanged.
        ran = self._run(BUY + exchange() + trade('2026-06-10', 'Buy', 'ZYQ.TO', 5, 26),
                        'RENAME 2026-06-20 ZYQ.TO ZXQ.TO\n', TAXED, AT_25)
        self.assertEqual(ran.code, 0, ran.said)
        self.assertEqual(ran.gains(), [('ZYQ.TO', 100, 2000.0, 500.0)])
        self.assertEqual(ran.held(), {'ZXQ.TO': (105, 2630.0)})


class TestATradeOfTheOldTickerOnTheDay(_Projects):

    @rule(R.CA_CORP_04, R.CA_CORP_11)
    def test_the_carried_cost_is_left_to_the_person(self):
        for lag in (0, 1):
            rows = (BUY + trade(DAY, 'Sell', 'ZYQ.TO', 40, 25, lag) + exchange(60))
            for acct, accounts in (('margin', P.MARGIN), ('rrsp', P.RRSP)):
                with self.subTest(lag=lag, acct=acct):
                    files = {(acct, 'q.csv'): P.QT_HEAD + rows}
                    elect = [(ROLL, [])] if acct == 'margin' else []
                    ran = P.run(self, files, elect, accounts=accounts, acct=acct)
                    self._left_unbooked(ran, f'ZYQ.TO was traded on {DAY}', acct=acct)
                    self.assertEqual(ran.held(acct), {'ZYQ.TO': (60, 1200.0)})
                    if acct == 'margin':
                        self.assertEqual(ran.gains(), [('ZYQ.TO', 40, 800.0, 200.0)])
                    # As the line says: the pair at cost, a row= key on each.
                    old, new = self._keys(ran, acct)
                    (ran.root / 'inputs' / acct / 'hand.tt').write_text(
                        f'BUYSELL {DAY} 10:00:00 ZYQ.TO -60 CAD 20 1200 0 {old}\n'
                        f'BUYSELL {DAY} 10:01:00 ZXQ.TO 60 CAD 20 1200 0 {new}\n')
                    code, _o, err = inproc_let_go(ran.root, 'run', '--no-input', '--strict')
                    self.assertEqual((code, ran.held(acct)), (0, {'ZXQ.TO': (60, 1200.0)}), err)

    @rule(R.CA_CORP_04)
    def test_another_accounts_trade_and_one_of_the_day_before(self):
        joint = {('joint', 'j.csv'): P.QT_HEAD + (
            trade('2026-03-03', 'Buy', 'ZYQ.TO', 40, 20)
            + trade(DAY, 'Sell', 'ZYQ.TO', 40, 25, 1)).replace(P.ACCT, '99900011')}
        ran = self._run(BUY + exchange(), files=joint, accounts=P.MARGIN + JOINT)
        self._left_unbooked(ran, 'was traded on')
        self.assertEqual(ran.gains('joint'), [('ZYQ.TO', 40, 800.0, 200.0)])
        # Settled on the day, before the exchange: the cost carries.
        ran = self._run(BUY + trade('2026-06-01', 'Sell', 'ZYQ.TO', 40, 25, 1) + exchange(60))
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(ran.held(), {'ZXQ.TO': (60, 1200.0)})
        self.assertEqual(ran.gains(), [('ZYQ.TO', 40, 800.0, 200.0)])

    @rule(R.CA_CORP_04)
    def test_a_trade_in_a_line_and_a_name_the_map_gives(self):
        ran = self._run(BUY + exchange(60), f'BUYSELL {DAY} 10:00:00 ZYQ.TO -40 CAD 25 1000 0\n')
        self._left_unbooked(ran, f'ZYQ.TO was traded on {DAY} (inputs/margin/hand.tt:1)')
        self.assertEqual(ran.gains(), [('ZYQ.TO', 40, 800.0, 200.0)])
        ran = self._run(BUY + exchange() + SELL,
                        'BUYSELL 2026-03-03 10:00:00 ZWQ.TO 40 CAD 20 800 0\n',
                        ticker_map='GLOBAL ZXQ.TO ZWQ.TO\n')
        self._left_unbooked(ran, 'NOT booked: inputs/margin/hand.tt:1')
        self.assertEqual(ran.gains(), [('ZWQ.TO', 40, 800.0, 400.0)])

    @rule(R.CA_CORP_04)
    def test_a_line_that_books_another_row_of_the_day(self):
        odd = P.qt(DAY, 'ZZZ', 'ZYQ.TO', 'ZYQ ENERGY CORP ODD LOT PROGRAM', -40,
                   act='Corporate actions')
        ran = self._run(BUY + odd + exchange(60))
        key = re.search(r"\[(row=[^\]]+)\] \S+ action 'ZZZ'", ran.diag()).group(1)
        (ran.root / 'inputs' / 'margin' / 'hand.tt').write_text(
            f'BUYSELL {DAY} 16:00:00 ZYQ.TO -40 CAD 25 1000 0 {key}\n')
        code, out, err = inproc_let_go(ran.root, 'run', '--no-input')
        self.assertEqual(code, 0, err)
        self.assertIn(f'ZYQ.TO was traded on {DAY} (inputs/margin/hand.tt:1)', out + err)
        self.assertEqual(ran.gains(), [('ZYQ.TO', 40, 800.0, 200.0)])
        self.assertEqual(ran.held(), {'ZYQ.TO': (60, 1200.0)})

    @rule(R.CA_CORP_04, R.CA_CORP_11)
    def test_a_line_that_is_no_plain_trade_of_the_day(self):
        for acct, line, said in (
                ('margin', f'ASSIGN {DAY} 10:00:00 ZYQ.TO 20 CAD 20 400 0\n', 'was traded on'),
                ('margin', 'BUYSELL 2026-06-01 10:00:00 ZYQ.TO 20 CAD 20 400 0 '
                           'settled=2026-06-03\n', 'was traded on 2026-06-01'),
                ('rrsp', f'TRANSFER {DAY} 10:00:00 ZYQ.TO 20 CAD 20 400\n', 'was traded on'),
                ('rrsp', f'ACQUIRED 2026-01-05 10:00:00 ZYQ.TO 20 CAD 20 400 ARRIVED {DAY}\n',
                 f'arrived on {DAY}')):
            with self.subTest(line=line):
                files = {(acct, 'q.csv'): P.QT_HEAD + BUY + exchange(120), (acct, 'hand.tt'): line}
                taxable = acct == 'margin'
                ran = P.run(self, files, [(ROLL, [])] if taxable else [], acct=acct,
                            accounts=P.MARGIN if taxable else P.RRSP)
                self._left_unbooked(ran, f'NOT booked: ZYQ.TO {said}', acct=acct)
                self.assertNotIn('ZXQ.TO', ran.held(acct))

    @rule(R.CA_CORP_03)
    def test_a_taxed_exchange_is_booked(self):
        ran = self._run(BUY + trade(DAY, 'Sell', 'ZYQ.TO', 40, 25, 1) + exchange(60),
                        elect=TAXED, hints=AT_25)
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(sorted(ran.gains()), [('ZYQ.TO', 40, 800.0, 200.0),
                                               ('ZYQ.TO', 60, 1200.0, 300.0)])
        self.assertEqual(ran.held(), {'ZXQ.TO': (60, 1500.0)})


class TestTheNewSharesOnTheDay(_Projects):

    @rule(R.CA_CORP_03)
    def test_a_sale_that_day_has_the_cost_of_those_received(self):
        # 20 at 200 and 100 at 3000: 15 of the 120 cost 400.
        for lag in (0, 1):
            with self.subTest(lag=lag):
                ran = self._run(trade('2026-03-02', 'Buy', 'ZXQ.TO', 20, 10) + BUY + exchange()
                                + trade(DAY, 'Sell', 'ZXQ.TO', 15, 35, lag),
                                elect=TAXED, hints=['fmv_per_share=30'])
                self.assertIn(('ZXQ.TO', 15, 400.0, 125.0), ran.gains())
                self.assertEqual(ran.held(), {'ZXQ.TO': (105, 2800.0)})


class TestLinesInOtherLotsAndOnOtherDays(_Projects):

    def _lines(self, *lines, price=25):
        return ''.join(f'BUYSELL {day} 10:00:0{i} {sym} {q} CAD {price} {abs(q) * price} 0\n'
                       for i, (day, sym, q) in enumerate(lines))

    @rule(R.CA_CORP_03)
    def test_the_whole_exchange_in_lots_or_on_a_later_day(self):
        rows = trade('2026-03-03', 'Buy', 'ZYQ.TO', 300, 20) + exchange() + SELL
        old, new, after, late = 'ZYQ.TO', 'ZXQ.TO', '2026-06-03', '2026-08-31'
        for lines in (((after, old, -60), (after, old, -40), (after, new, 60), (after, new, 40)),
                      ((after, old, -100), (after, new, 60), (after, new, 40)),
                      ((late, old, -100), (late, new, 100))):
            with self.subTest(lines=lines):
                ran = self._run(rows, self._lines(*lines), TAXED, AT_25)
                # Every line is named: each has to go.
                self._left_unbooked(ran, *(f'hand.tt:{i + 1} (BUYSELL {d} {sym} {q})'
                                           for i, (d, sym, q) in enumerate(lines)))
                self.assertEqual(sum(g[3] for g in ran.gains()), 700.0)
                self.assertEqual(ran.held(), {'ZYQ.TO': (200, 4000.0), 'ZXQ.TO': (60, 1500.0)})
                (ran.root / 'inputs' / 'margin' / 'hand.tt').write_text('')
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
                self.assertEqual(ran.held(), {'ZYQ.TO': (200, 4000.0), 'ZXQ.TO': (60, 1500.0)})

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_a_purchase_of_the_shares_sold(self):
        # What `tjs find-missing-history` advised for the 40, on any day.
        for line in ('BUYSELL 2026-06-03 10:00:00 ZXQ.TO 40 CAD 20 800 0\n',
                     'BUYSELL 2026-09-01 10:00:00 ZXQ.TO 40 CAD 20 800 0\n',
                     'OPENING 2025-12-31 ZXQ.TO 40 cost=unknown\n'):
            for elect, hints in ((ROLL, ()), (TAXED, AT_25)):
                with self.subTest(line=line, elect=elect):
                    ran = self._run(BUY + exchange() + SELL, line, elect, hints)
                    self._left_unbooked(ran, 'NOT booked: inputs/margin/hand.tt:1')
                    self.assertEqual(ran.held(), {'ZYQ.TO': (100, 2000.0)})

    @rule(R.CA_CORP_04)
    def test_a_rename_and_a_split_later_or_in_steps(self):
        rows = (trade('2026-03-03', 'Buy', 'ZYQ.TO', 1000, 1) + exchange(1000, 100, '1:10')
                + trade('2026-09-02', 'Sell', 'ZXQ.TO', 10, 15))
        for day, ratios in (('2026-08-30', (0.1,)), (DAY, (0.2, 0.5))):
            with self.subTest(day=day, ratios=ratios):
                ran = self._run(rows, f'RENAME {day} ZYQ.TO ZXQ.TO\n' + ''.join(
                    f'SPLIT {day} 16:0{i}:00 ZXQ.TO ZXQ.TO {r}\n' for i, r in enumerate(ratios)))
                self._left_unbooked(ran, 'hand.tt:2 (SPLIT')
                self.assertEqual(ran.gains(), [('ZXQ.TO', 10, 100.0, 50.0)])
                self.assertEqual(ran.held(), {'ZXQ.TO': (90, 900.0)})

    @rule(R.CA_CORP_03)
    def test_both_sides_under_one_name(self):
        # 300 at 20, 100 of them sold and bought back at 25: 300 at 6500.
        rows = trade('2026-03-03', 'Buy', 'ZYQ.TO', 300, 20) + exchange()
        pair = self._lines((DAY, 'ZYQ.TO', -100), (DAY, 'ZXQ.TO', 100))
        ran = self._run(rows, pair, TAXED, AT_25, ticker_map='RENAME ZYQ.TO ZXQ.TO\n')
        self._left_unbooked(ran, 'hand.tt:1', 'hand.tt:2')
        self.assertEqual(ran.gains(), [('ZXQ.TO', 100, 2000.0, 500.0)])
        self.assertEqual(ran.held(), {'ZXQ.TO': (300, 6500.0)})

    @rule(R.CA_CORP_03)
    def test_the_lines_can_stay_with_the_rows_keys(self):
        # Another broker's exchange of the same day has the same event id:
        # `ignore` would drop it too, so it is not offered.
        old, new = 'ZYQ ENERGY CORP', 'ZYQ PARTNERS INC'
        rbc = P.RBC_HEAD + ''.join((
            P.rbc('2026-03-02', 'Buy', 'ZYQ', old, 100, -2000, old, 20),
            P.rbc(DAY, 'Reorganization', 'ZYQ', old, -100, 0,
                  f'MGR - {old} MERGER TO {new} 1 NEW = 1 OLD'),
            P.rbc(DAY, 'Reorganization', 'ZXQ', new, 100, 0,
                  f'MGR - {new} SHRS RECEIVED THRU MERGER')))
        lines = self._lines((DAY, 'ZYQ.TO', -100), (DAY, 'ZXQ.TO', 100))
        ran = self._run(BUY + exchange(), lines, TAXED, AT_25, {('margin', 'r.csv'): rbc})
        self._left_unbooked(ran, 'hand.tt:1', 'hand.tt:2')
        self.assertNotIn('=ignore', ran.said)
        want = 1000.0, {'ZXQ.TO': (200, 5000.0)}
        self.assertEqual((sum(g[3] for g in ran.gains()), ran.held()), want)
        (ran.root / 'inputs' / 'margin' / 'hand.tt').write_text(''.join(
            f'{line} {key}\n' for line, key in zip(lines.splitlines(), self._keys(ran))))
        code, _o, err = inproc_let_go(ran.root, 'run', '--no-input', '--strict')
        self.assertEqual(code, 0, err)
        self.assertEqual((sum(g[3] for g in ran.gains()), ran.held()), want)


OTHER = {('joint', 'j.csv'): (P.QT_HEAD + trade('2026-01-05', 'Buy', 'ZYQ.TO', 100, 50)
                              + trade('2026-02-10', 'Sell', 'ZYQ.TO', 100, 50)
                              ).replace(P.ACCT, '99900011')}
# Books whose exchange, or a sale before it, is at a loss that no purchase of
# the account at a dearer price shows: (the rows before it, the price, the
# account's gains with two tickers, the other account's files).
HIDDEN = {
    'bought in US dollars': (trade('2026-03-03', 'Buy', 'ZYQ.TO', 100, 20).replace(
        ',CAD,', ',USD,'), 25, -500.0, {}),
    'transferred in at 50': (P.qt('2026-02-10', 'TF6', 'ZYQ.TO',
                                  'ZYQ ENERGY CORP TRANSFER BOOK VALUE 5000', 100,
                                  act='Transfers'), 25, -2500.0, {}),
    'averaged with another account': (trade('2026-01-05', 'Buy', 'ZYQ.TO', 100, 20), 25, -1000.0,
                                      OTHER),
    'a denied loss in the cost': (
        BUY + trade('2026-04-20', 'Sell', 'ZYQ.TO', 100, 10)
        + trade('2026-04-25', 'Buy', 'ZYQ.TO', 100, 19), 22, -700.0, {}),
    'a loss sale before it': (trade('2026-03-03', 'Buy', 'ZYQ.TO', 200, 20)
                              + trade('2026-05-20', 'Sell', 'ZYQ.TO', 100, 10), 22, -800.0, {}),
}


class TestALossWhereALineMakesTheTwoOne(_Projects):
    """100 at 20, exchanged at 15: a loss of 500 that one ticker would deny."""

    @rule(R.CA_CORP_03)
    def test_the_line_is_to_go(self):
        for where, tt, tmap in (('hand.tt:1', 'RENAME 2026-05-29 ZYQ.TO ZXQ.TO late=fold\n', ''),
                                ('ticker.map', '', 'RENAME ZYQ.TO ZXQ.TO\n')):
            with self.subTest(where=where):
                ran = self._run(BUY + exchange() + SELL, tt, TAXED, ['fmv_per_share=15'],
                                ticker_map=tmap)
                self._left_unbooked(ran, f'{where} makes ZYQ.TO and ZXQ.TO one security',
                                    'remove that line')
                self.assertEqual(ran.gains(), [('ZXQ.TO', 40, 800.0, 400.0)])
                (ran.root / 'ticker.map').write_text('')
                (ran.root / 'inputs' / 'margin' / 'hand.tt').write_text('')
                self.assertEqual(
                    inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
                self.assertEqual(sum(g[3] for g in ran.gains()), -500.0 + 600.0)
                self.assertEqual(ran.held(), {'ZXQ.TO': (60, 900.0)})

    @rule(R.CA_CORP_03)
    def test_a_loss_no_dearer_purchase_shows(self):
        for name, (rows, price, gain, files) in HIDDEN.items():
            with self.subTest(name=name):
                ran = self._run(rows + exchange(), '', TAXED, [f'fmv_per_share={price}'], files,
                                accounts=P.MARGIN + (JOINT if files else ''),
                                ticker_map='RENAME ZYQ.TO ZXQ.TO\n')
                self._left_unbooked(ran, 'ticker.map makes ZYQ.TO and ZXQ.TO one security')
                (ran.root / 'ticker.map').write_text('')
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input')[0], 0)
                self.assertNotIn('UNBOOKED', ran.diag())
                self.assertEqual(sum(g[3] for g in ran.gains()), gain)
                self.assertEqual(ran.held(), {'ZXQ.TO': (100, price * 100.0)})


class TestTickerMapMakesTheTwoOne(_Projects):

    @rule(R.CA_CORP_03)
    def test_a_taxed_exchange_is_booked_once_the_line_is_gone(self):
        # At a gain too: what the old shares cost is not known there.
        for line in ('RENAME ZYQ.TO ZXQ.TO\n', 'TOBASE ZYQ.TO ZXQ.TO\n'):
            with self.subTest(line=line):
                ran = self._run(BUY + exchange() + SELL, elect=TAXED, hints=AT_25, ticker_map=line)
                self._left_unbooked(ran, f'one security ({line.strip()})', 'remove that line')
                self.assertEqual(ran.gains(), [('ZXQ.TO', 40, 800.0, 400.0)])
                (ran.root / 'ticker.map').write_text('')
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
                self.assertEqual(ran.gains(), [('ZYQ.TO', 100, 2000.0, 500.0),
                                               ('ZXQ.TO', 40, 1000.0, 200.0)])
                self.assertEqual(ran.held(), {'ZXQ.TO': (60, 1500.0)})

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_new_shares_held_before_are_not_part_of_it(self):
        # 40 at 10 and 200 for 100 at 20: scaled too, they were 280.
        rows = BUY + trade('2026-03-04', 'Buy', 'ZXQ.TO', 40, 10) + exchange(100, 200, '2:1')
        for elect, hints, cost in ((ROLL, (), 2400.0), (TAXED, AT_25, 5400.0)):
            with self.subTest(elect=elect):
                ran = self._run(rows, elect=elect, hints=hints,
                                ticker_map='RENAME ZYQ.TO ZXQ.TO\n')
                self._left_unbooked(ran, 'one security (RENAME ZYQ.TO ZXQ.TO)')
                self.assertEqual(ran.held(), {'ZXQ.TO': (140, 2400.0)})
                (ran.root / 'ticker.map').write_text('')
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
                self.assertEqual(ran.held(), {'ZXQ.TO': (240, cost)})


    @rule(R.CA_CORP_04)
    def test_as_many_shares_under_a_rollover(self):
        # Nothing moves, so the books are right where no other share of either
        # was in the one pool: 40 new at 10 bought before, or 50 old kept, were.
        sold = trade('2026-04-20', 'Sell', 'ZYQ.TO', 50, 30)
        old = trade('2026-03-03', 'Buy', 'ZYQ.TO', 150, 20)
        for rows, gain, apart in (
                (BUY + exchange(), 400.0, None),
                (old + trade('2026-03-04', 'Buy', 'ZXQ.TO', 40, 10) + sold + exchange(),
                 1089.47, 1014.29),
                (old + exchange() + trade('2026-07-02', 'Buy', 'ZXQ.TO', 40, 27), 341.05, None)):
            with self.subTest(gain=gain):
                ran = self._run(rows + SELL, ticker_map='RENAME ZYQ.TO ZXQ.TO\n')
                self.assertAlmostEqual(sum(g[3] for g in ran.gains()), gain, 2)
                if gain == 400.0:
                    self.assertNotIn('UNBOOKED', ran.diag())
                    continue
                self._left_unbooked(ran, 'ticker.map makes ZYQ.TO and ZXQ.TO one security')
                (ran.root / 'ticker.map').write_text('')
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input')[0], 0)
                if apart:
                    self.assertAlmostEqual(sum(g[3] for g in ran.gains()), apart, 2)
                else:               # (50 more are held: the pair to enter)
                    self.assertIn('50 more ZYQ.TO are held', ran.diag())


class TestOneTickerForBothSidesTradedThatDay(_Projects):
    """120 at 16: 20 sold at 40 on the day, 100 exchanged at 25. The gains are
    480 and 900, and 100 are held at 2500; averaged, 330 and 900."""

    ROWS = (trade('2026-03-03', 'Buy', 'ZYQ.TO', 120, 16) + trade(DAY, 'Sell', 'ZYQ.TO', 20, 40, 1)
            + exchange())
    HELD = {'ZXQ.TO': (100, 2500.0)}

    @rule(R.CA_CORP_03)
    def test_a_line_of_the_persons_makes_them_one(self):
        for tmap in ('RENAME ZYQ.TO ZXQ.TO\n', f'RENAME ZYQ.TO ZXQ.TO {DAY} late=fold\n'):
            with self.subTest(tmap=tmap):
                ran = self._run(self.ROWS, elect=TAXED, hints=AT_25, ticker_map=tmap)
                self._left_unbooked(ran, 'makes ZYQ.TO and ZXQ.TO one security')
                self.assertEqual(sum(g[3] for g in ran.gains()), 480.0)
                (ran.root / 'ticker.map').write_text('')
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
                self.assertEqual(sum(g[3] for g in ran.gains()), 1380.0)
                self.assertEqual(ran.held(), self.HELD)

    @rule(R.CA_CORP_03)
    def test_the_export_gives_both_one(self):
        ran = self._run(self.ROWS.replace('ZXQ.TO', 'ZYQ.TO'), elect=TAXED, hints=AT_25)
        self._left_unbooked(ran, f'NOT booked: ZYQ.TO was traded on {DAY}')
        self.assertEqual(ran.gains(), [('ZYQ.TO', 20, 320.0, 480.0)])
        old, new = self._keys(ran)
        (ran.root / 'inputs' / 'margin' / 'hand.tt').write_text(
            f'BUYSELL 2026-06-03 10:00:00 ZYQ.TO -100 CAD 25 2500 0 {old}\n'
            f'BUYSELL 2026-06-03 10:01:00 ZYQ.TO 100 CAD 25 2500 0 {new}\n')
        self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
        self.assertEqual(sum(g[3] for g in ran.gains()), 1380.0)
        self.assertEqual(ran.held(), {'ZYQ.TO': (100, 2500.0)})


class TestALineThatMovesMoreOrLessThanTheExchange(_Projects):

    @rule(R.CA_CORP_04)
    def test_a_rename_alone_of_an_exchange_at_a_ratio(self):
        # The line left the carry-over nothing to scale: 100 new, not 200.
        rows = BUY + exchange(100, 200, '2:1')
        for day in ('2026-03-10', '2026-05-20', DAY):
            with self.subTest(day=day):
                ran = self._run(rows, f'RENAME {day} ZYQ.TO ZXQ.TO\n')
                self._left_unbooked(ran, 'hand.tt:1 (RENAME')
                (ran.root / 'inputs' / 'margin' / 'hand.tt').write_text('')
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
                self.assertEqual(ran.held(), {'ZXQ.TO': (200, 2000.0)})

    @rule(R.CA_CORP_03)
    def test_old_shares_kept_or_new_ones_held_beside_a_taxed_exchange(self):
        kept = trade('2026-03-03', 'Buy', 'ZYQ.TO', 150, 20) + exchange()
        prior = BUY + trade('2026-03-04', 'Buy', 'ZXQ.TO', 40, 10) + exchange()
        later, fold = 'RENAME 2026-08-10 ZYQ.TO ZXQ.TO\n', 'RENAME {} ZYQ.TO ZXQ.TO late=fold\n'
        for rows, tt, tmap, said in (
                (kept, later, '', 'hand.tt:1 (RENAME'),
                (kept, fold.format('2026-05-20'), '', 'hand.tt:1 (RENAME'),
                (kept, '', 'RENAME ZYQ.TO ZXQ.TO\n', 'one security (RENAME ZYQ.TO ZXQ.TO)'),
                (prior, fold.format('2026-05-20'), '', 'hand.tt:1 makes ZYQ.TO and ZXQ.TO one')):
            with self.subTest(tt=tt, tmap=tmap, said=said):
                ran = self._run(rows, tt, TAXED, AT_25, ticker_map=tmap)
                self._left_unbooked(ran, said)
                self.assertEqual(ran.gains(), [])
        # Nothing kept: the later line moves nothing.
        ran = self._run(BUY + exchange(), later, TAXED, AT_25)
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(ran.held(), {'ZXQ.TO': (100, 2500.0)})


class TestAnotherAccountOfThePool(_Projects):

    @rule(R.CA_CORP_04)
    def test_old_shares_the_other_account_keeps_or_exchanges(self):
        # One pool: 100 at 20 and joint's 100 at 10 cost 15 each.
        bought = trade('2026-03-03', 'Buy', 'ZYQ.TO', 100, 10)
        for joint, gains in ((bought, []), (bought + exchange(), [('ZXQ.TO', 40, 600.0, 600.0)])):
            with self.subTest(exchanged=bool(gains)):
                ran = P.run(self, {('margin', 'q.csv'): P.QT_HEAD + BUY + exchange() + SELL,
                                   ('joint', 'j.csv'): (P.QT_HEAD + joint).replace(
                                       P.ACCT, '99900011')},
                            [(ROLL, [])], accounts=P.MARGIN + JOINT)
                if gains:           # (joint is asked too: the one event)
                    inproc_let_go(ran.root, 'elections', 'joint', '--set',
                                  f"{ran.pending[0]['event_id']}={ROLL}")
                    self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
                self.assertEqual(ran.gains(), gains)
                if gains:
                    self.assertNotIn('UNBOOKED', ran.diag())
                else:               # a carry-over would average those kept
                    self._left_unbooked(ran, f'joint holds ZYQ.TO on {DAY}')


class TestLinesInAnotherAccountOfThePool(_Projects):
    """joint buys 100 of the old ticker at 20 and keeps them."""

    KEPT = {('joint', 'j.csv'): (P.QT_HEAD + trade('2026-03-03', 'Buy', 'ZYQ.TO', 100, 20)
                                 ).replace(P.ACCT, '99900011')}
    PAIR = (f'BUYSELL {DAY} 10:00:00 ZYQ.TO -100 CAD 25 2500 0\n'
            f'BUYSELL {DAY} 10:01:00 ZXQ.TO 100 CAD 25 2500 0\n')

    def _joint(self, tt, elect, hints, **kw):
        return self._run(BUY + exchange() + SELL, '', elect, hints,
                         {**self.KEPT, ('joint', 'h.tt'): tt}, accounts=P.MARGIN + JOINT, **kw)

    def _held(self, ran):
        """The units of the two accounts together."""
        out = {}
        for acct in ('margin', 'joint'):
            for sym, (qty, _cost) in ran.held(acct).items():
                out[sym] = out.get(sym, 0) + qty
        return {sym: qty for sym, qty in out.items() if qty}

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_the_exchange_entered_there(self):
        buy, split = self.PAIR.splitlines(True)[1], f'SPLIT {DAY} 09:30:00 ZYQ.TO ZXQ.TO 1\n'
        for name, tt, held in (('pair', self.PAIR, {'ZYQ.TO': 100, 'ZXQ.TO': 60}),
                               ('purchase', buy, {'ZYQ.TO': 200, 'ZXQ.TO': 60}),
                               ('split', split, None)):
            for elect, hints in ((ROLL, ()), (TAXED, AT_25)):
                with self.subTest(name=name, elect=elect):
                    ran = self._joint(tt, elect, hints)
                    self._left_unbooked(ran, 'NOT booked: inputs/joint/h.tt:1')
                    if held:
                        self.assertEqual(self._held(ran), held)
                    # A taxed one is booked once the lines are gone.
                    self.assertEqual('Delete each line' in ran.said, elect == TAXED)
                    if elect == TAXED:
                        (ran.root / 'inputs' / 'joint' / 'h.tt').write_text('')
                        self.assertEqual(
                            inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
                        self.assertEqual(sum(g[3] for g in ran.gains()), 700.0)
                        self.assertEqual(self._held(ran), {'ZYQ.TO': 100, 'ZXQ.TO': 60})

    @rule(R.CA_CORP_03)
    def test_a_later_ticker_change_moves_the_shares_kept_there(self):
        day = '2026-06-03'
        line = f'RENAME {day} ZYQ.TO ZXQ.TO\n'
        for where, files, tmap in (
                ('inputs/margin/hand.tt:1', {('margin', 'hand.tt'): line}, ''),
                ('inputs/joint/h.tt:1', {('joint', 'h.tt'): line}, ''),
                ('ticker.map:1', {}, f'RENAME ZYQ.TO ZXQ.TO {day}\n')):
            with self.subTest(where=where):
                ran = self._run(BUY + exchange() + SELL, '', TAXED, AT_25, {**self.KEPT, **files},
                                accounts=P.MARGIN + JOINT, ticker_map=tmap)
                self._left_unbooked(ran, f'NOT booked: {where} (RENAME {day} ZYQ.TO to ZXQ.TO)')
                self.assertEqual(ran.gains(), [('ZXQ.TO', 40, 800.0, 400.0)])
        # With no line the exchange is booked, and joint keeps its shares.
        ran = self._joint('', TAXED, AT_25)
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(sum(g[3] for g in ran.gains()), 700.0)
        self.assertEqual(self._held(ran), {'ZYQ.TO': 100, 'ZXQ.TO': 60})


class TestPartOfAHoldingExchanged(_Projects):
    """160 held at 20, 100 exchanged: a carry-over moves the 60 kept too."""

    ROWS = trade('2026-03-03', 'Buy', 'ZYQ.TO', 160, 20) + exchange() + SELL
    PAIR = (f'BUYSELL {DAY} 10:00:00 ZYQ.TO -100 CAD 20 2000 0',
            f'BUYSELL {DAY} 10:01:00 ZXQ.TO 100 CAD 20 2000 0')
    HELD = {'ZYQ.TO': (60, 1200.0), 'ZXQ.TO': (60, 1200.0)}

    @rule(R.CA_CORP_04, R.CA_CORP_11)
    def test_the_cost_is_left_to_the_person(self):
        said = f'NOT booked: 60 more ZYQ.TO are held on {DAY} than the 100 exchanged'
        for acct, accounts in (('margin', P.MARGIN), ('rrsp', P.RRSP)):
            with self.subTest(acct=acct):
                ran = P.run(self, {(acct, 'q.csv'): P.QT_HEAD + self.ROWS},
                            [(ROLL, [])] if acct == 'margin' else [], accounts=accounts, acct=acct)
                self._left_unbooked(ran, said, acct=acct)
                self.assertNotIn('moves all', ran.said)
                self.assertEqual(ran.held(acct)['ZYQ.TO'], (160, 3200.0))
                # As the line says: the pair at cost, a row= key on each.
                (ran.root / 'inputs' / acct / 'hand.tt').write_text(''.join(
                    f'{line} {key}\n' for line, key in zip(self.PAIR, self._keys(ran, acct))))
                code, _o, err = inproc_let_go(ran.root, 'run', '--no-input', '--strict')
                self.assertEqual((code, ran.held(acct)), (0, self.HELD), err)

    @rule(R.CA_CORP_04)
    def test_the_pair_with_no_key_is_not_to_be_deleted(self):
        ran = self._run(self.ROWS, '\n'.join(self.PAIR) + '\n')
        self._left_unbooked(ran, 'hand.tt:1 (BUYSELL', 'hand.tt:2 (BUYSELL',
                            'and 60 more ZYQ.TO are held', 'in place of each line you entered')
        self.assertNotIn('Delete each line', ran.said)
        self.assertEqual((ran.gains(), ran.held()),
                         ([('ZYQ.TO', 100, 2000.0, 0.0), ('ZXQ.TO', 40, 800.0, 400.0)],
                          self.HELD))

    @rule(R.CA_CORP_04)
    def test_a_ticker_change_moves_the_rest_too(self):
        # Left in place beside the keyed pair, it moves the 60 kept.
        for day in (DAY, '2026-06-03'):
            with self.subTest(day=day):
                ran = self._run(self.ROWS, f'RENAME {day} ZYQ.TO ZXQ.TO\n')
                self._left_unbooked(ran, f'hand.tt:1 (RENAME {day} ZYQ.TO to ZXQ.TO)',
                                    'in place of each line you entered')
                (ran.root / 'inputs' / 'margin' / 'hand.tt').write_text(''.join(
                    f'{line} {key}\n' for line, key in zip(self.PAIR, self._keys(ran))))
                self.assertEqual(
                    inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
                self.assertEqual(ran.held(), self.HELD)

    @rule(R.CA_CORP_03)
    def test_a_taxed_one_keeps_the_rest(self):
        ran = self._run(self.ROWS, elect=TAXED, hints=AT_25)
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(ran.held(), {'ZYQ.TO': (60, 1200.0), 'ZXQ.TO': (60, 1500.0)})

    @rule(R.CA_CORP_04)
    def test_a_row_two_exports_hold_is_not_a_second_holding(self):
        rows = BUY + exchange()
        ran = self._run(rows, files={('margin', 'later.csv'): P.QT_HEAD + rows + SELL})
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(ran.held(), {'ZXQ.TO': (60, 1200.0)})


class TestUnitsNotKnown(_Projects):
    """120 exchanged of the 200 that 100 bought and something but a trade
    gave: how many are kept is not counted, so the cost is the person's."""

    SPLIT = 'SPLIT 2026-03-20 09:30:00 ZYQ.TO ZYQ.TO 2\n'
    ROWS = BUY + exchange(120) + SELL
    PAIR = (f'BUYSELL {DAY} 10:00:00 ZYQ.TO -120 CAD 10 1200 0',
            f'BUYSELL {DAY} 10:01:00 ZXQ.TO 120 CAD 10 1200 0')
    HELD = {'ZYQ.TO': (80, 800.0), 'ZXQ.TO': (80, 800.0)}

    def _by_keys(self, ran, acct, pair, keep=''):
        """PAIR entered as the line says, a row= key on each, in place of the
        person's lines but KEEP; --strict passes."""
        (ran.root / 'inputs' / acct / 'hand.tt').write_text(keep + ''.join(
            f'{line} {key}\n' for line, key in zip(pair, self._keys(ran, acct))))
        code, _o, err = inproc_let_go(ran.root, 'run', '--no-input', '--strict')
        self.assertEqual(code, 0, err)

    @rule(R.CA_CORP_04, R.CA_CORP_11)
    def test_a_split_entered_by_hand(self):
        where = 'hand.tt:1 (SPLIT 2026-03-20 ZYQ.TO to ZYQ.TO) leaves it not known how many more'
        for acct, accounts in (('margin', P.MARGIN), ('rrsp', P.RRSP)):
            with self.subTest(acct=acct):
                ran = P.run(self, {(acct, 'q.csv'): P.QT_HEAD + self.ROWS,
                                   (acct, 'hand.tt'): self.SPLIT},
                            [(ROLL, [])] if acct == 'margin' else [], accounts=accounts, acct=acct)
                self._left_unbooked(ran, where, 'a sale of the 120 old shares', acct=acct)
                self.assertNotIn('moves all', ran.said)
                self.assertEqual(ran.held(acct)['ZYQ.TO'], (200, 2000.0))
                self._by_keys(ran, acct, self.PAIR, self.SPLIT)
                self.assertEqual(ran.held(acct), self.HELD)

    @rule(R.CA_CORP_04)
    def test_the_persons_pair_beside_the_split(self):
        ran = self._run(self.ROWS, self.SPLIT + '\n'.join(self.PAIR) + '\n')
        self._left_unbooked(ran, 'hand.tt:2 (BUYSELL', 'in place of each line you entered')
        self.assertNotIn('Delete each', ran.said)
        self.assertEqual(ran.held(), self.HELD)
        # Deleted all the same, nothing is moved in silence.
        (ran.root / 'inputs' / 'margin' / 'hand.tt').write_text(self.SPLIT)
        self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input')[0], 0)
        self.assertEqual(ran.held()['ZYQ.TO'], (200, 2000.0))
        self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 1)

    @rule(R.CA_CORP_04, R.CA_CORP_11)
    def test_shares_transferred_in(self):
        tf = P.qt('2026-04-10', 'TF6', 'ZYQ.TO', 'ZYQ ENERGY CORP TRANSFER BOOK VALUE 1600', 80,
                  act='Transfers')
        pair = [x.replace('120 CAD 10 1200', '100 CAD 20 2000') for x in self.PAIR]
        for acct, accounts in (('margin', P.MARGIN), ('rrsp', P.RRSP)):
            with self.subTest(acct=acct):
                ran = P.run(self, {(acct, 'q.csv'): P.QT_HEAD + BUY + tf + exchange() + SELL},
                            [(ROLL, [])] if acct == 'margin' else [], accounts=accounts, acct=acct)
                self._left_unbooked(ran, f'inputs/{acct}/q.csv (TRANSFER 2026-04-10 ZYQ.TO 80)',
                                    acct=acct)
                self._by_keys(ran, acct, pair)
                self.assertEqual(ran.held(acct)['ZXQ.TO'], (60, 1200.0))
                # (a registered plan's transfer in is custody, not a cost)
                if acct == 'margin':
                    self.assertEqual(ran.held()['ZYQ.TO'], (80, 1600.0))

    @rule(R.CA_CORP_04)
    def test_another_account_of_the_pool(self):
        # joint's 100 at 20, split by hand, and 120 sold: 80 kept.
        joint = (trade('2026-03-03', 'Buy', 'ZYQ.TO', 100, 20)
                 + trade('2026-04-15', 'Sell', 'ZYQ.TO', 120, 15))
        ran = self._run(trade('2026-04-20', 'Buy', 'ZYQ.TO', 100, 10) + exchange() + SELL, '',
                        files={('joint', 'j.csv'): (P.QT_HEAD + joint).replace(
                            P.ACCT, '99900011'), ('joint', 'h.tt'): self.SPLIT},
                        accounts=P.MARGIN + JOINT)
        self._left_unbooked(ran, f'joint may hold ZYQ.TO on {DAY} (inputs/joint/h.tt:1 (SPLIT')

    @rule(R.CA_CORP_04)
    def test_a_later_opening_balance_or_two_broker_accounts_splits(self):
        # Each counts shares twice: no number is said, as none is known.
        ran = self._run(BUY + exchange() + SELL, 'OPENING 2026-05-30 ZYQ.TO 100 CAD 2000\n')
        self._left_unbooked(ran, 'hand.tt:1 (OPENING 2026-05-30 ZYQ.TO 100) leaves it not known')
        one = (BUY + P.qt('2026-04-10', 'DIS', 'ZYQ.TO', 'ZYQ ENERGY CORP STK SPLIT ON 100 SHS '
                          'REC 04/08/26 PAY 04/10/26', 100) + exchange(200))
        ran = self._run(one + one.replace(P.ACCT, '99900011'))
        self.assertIn('q.csv (SPLIT 2026-04-10 ZYQ.TO 2) leaves it not known', ran.said)
        ran = self._run(one)            # (one broker account's is counted)
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(ran.held(), {'ZXQ.TO': (200, 2000.0)})

    @rule(R.CA_CORP_03)
    def test_a_taxed_exchange_needs_no_count(self):
        ran = self._run(self.ROWS, self.SPLIT, TAXED, AT_25)
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(ran.held(), {'ZYQ.TO': (80, 800.0), 'ZXQ.TO': (80, 2000.0)})


class TestRowsOfAGenericCsv(_Projects):
    """The exchange entered in a CSV read by a column mapping."""

    TOML = ('[columns]\ndate = "Date"\naction = "Type"\nsymbol = "Symbol"\nquantity = "Qty"\n'
            'price = "Price"\namount = "Net"\ncurrency = "Cur"\n'
            '[actions]\nBUY = "buy"\nSELL = "sell"\n')
    HEAD = 'Date,Type,Symbol,Qty,Price,Net,Cur\n'

    def _with(self, rows, text, elect, hints=(), acct='margin', name='', **kw):
        """The run beside TEXT, the rows of a generic CSV of ACCT."""
        files = {**kw.pop('files', {}), (acct, 'generic_hand.csv'): self.HEAD + text,
                 (acct, 'generic_hand.csv.toml'): self.TOML + (
                     f'[broker]\nname = "{name}"\n' if name else '')}
        return self._run(rows, '', elect, hints, files, **kw)

    def _gone(self, ran, acct='margin'):
        """The CSV's rows deleted, as the line says; --strict passes."""
        (ran.root / 'inputs' / acct / 'generic_hand.csv').unlink()
        (ran.root / 'inputs' / acct / 'generic_hand.csv.toml').unlink()
        code, _o, err = inproc_let_go(ran.root, 'run', '--no-input', '--strict')
        self.assertEqual(code, 0, err)

    @rule(R.CA_CORP_03)
    def test_the_pair_beside_a_taxed_exchange(self):
        rows = trade('2026-03-03', 'Buy', 'ZYQ.TO', 300, 20) + exchange() + SELL
        want = {'ZYQ.TO': (200, 4000.0), 'ZXQ.TO': (60, 1500.0)}
        for day, name in ((DAY, ''), ('2026-06-03', ''), (DAY, 'questrade')):
            with self.subTest(day=day, name=name):
                ran = self._with(rows, f'{day},SELL,ZYQ.TO,-100,25,2500,CAD\n'
                                       f'{day},BUY,ZXQ.TO,100,25,-2500,CAD\n', TAXED, AT_25,
                                 name=name)
                self._left_unbooked(
                    ran, f'inputs/margin/generic_hand.csv (BUYSELL {day} ZYQ.TO -100)',
                    f'inputs/margin/generic_hand.csv (BUYSELL {day} ZXQ.TO 100)',
                    'Delete each line or CSV row')
                self.assertEqual((sum(g[3] for g in ran.gains()), ran.held()), (700.0, want))
                self._gone(ran)
                self.assertEqual((sum(g[3] for g in ran.gains()), ran.held()), (700.0, want))

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_a_purchase_of_the_new_shares_alone(self):
        for elect, hints, gain, cost in ((ROLL, (), 400.0, 1200.0), (TAXED, AT_25, 700.0, 1500.0)):
            with self.subTest(elect=elect):
                ran = self._with(BUY + exchange() + SELL,
                                 '2026-03-03,BUY,ZXQ.TO,100,20,-2000,CAD\n', elect, hints)
                self._left_unbooked(ran, 'generic_hand.csv (BUYSELL 2026-03-03 ZXQ.TO 100)')
                self.assertEqual(ran.gains(), [('ZXQ.TO', 40, 800.0, 400.0)])
                self._gone(ran)
                self.assertEqual(sum(g[3] for g in ran.gains()), gain)
                self.assertEqual(ran.held(), {'ZXQ.TO': (60, cost)})

    @rule(R.CA_CORP_03)
    def test_the_pair_in_the_brokers_own_layout(self):
        rows = trade('2026-03-03', 'Buy', 'ZYQ.TO', 300, 20) + exchange() + SELL
        sale = trade(DAY, 'Sell', 'ZYQ.TO', 100, 25, 1)
        pair = sale + trade(DAY, 'Buy', 'ZXQ.TO', 100, 25, 1)
        want = {'ZYQ.TO': (200, 4000.0), 'ZXQ.TO': (60, 1500.0)}
        ran = self._run(rows, '', TAXED, AT_25, {('margin', 'q_hand.csv'): P.QT_HEAD + pair})
        self._left_unbooked(ran, f'inputs/margin/q_hand.csv (BUYSELL {DAY} ZYQ.TO -100)',
                            f'inputs/margin/q_hand.csv (BUYSELL {DAY} ZXQ.TO 100)')
        self.assertEqual((sum(g[3] for g in ran.gains()), ran.held()), (700.0, want))
        (ran.root / 'inputs' / 'margin' / 'q_hand.csv').unlink()
        self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
        self.assertEqual((sum(g[3] for g in ran.gains()), ran.held()), (700.0, want))
        # In lots, on one day or on two, and days off the exchange's.
        for day, other in ((DAY, DAY), (DAY, '2026-06-03'), ('2026-06-12', '2026-06-12')):
            with self.subTest(day=day, other=other):
                lots = ''.join(trade(d, 'Sell', 'ZYQ.TO', n, 25, 1)
                               + trade(d, 'Buy', 'ZXQ.TO', n, 25, 1)
                               for d, n in ((day, 60), (other, 40)))
                ran = self._run(rows, '', TAXED, AT_25, {('margin', 'q_hand.csv'):
                                                         P.QT_HEAD + lots})
                self._left_unbooked(ran, f'(BUYSELL {day} ZYQ.TO -60)',
                                    f'(BUYSELL {other} ZXQ.TO 40)')
                self.assertEqual((sum(g[3] for g in ran.gains()), ran.held()), (700.0, want))
        # A sale alone is a trade of its own.
        ran = self._run(rows + sale, '', TAXED, AT_25)
        self.assertNotIn('UNBOOKED', ran.diag())
        self.assertEqual(ran.held()['ZYQ.TO'], (100, 2000.0))

    @rule(R.CA_CORP_03)
    def test_the_pair_in_another_accounts_csv(self):
        joint = (P.QT_HEAD + trade('2026-03-03', 'Buy', 'ZYQ.TO', 100, 20)).replace(
            P.ACCT, '99900011')
        ran = self._with(BUY + exchange() + SELL, f'{DAY},SELL,ZYQ.TO,-100,25,2500,CAD\n'
                         f'{DAY},BUY,ZXQ.TO,100,25,-2500,CAD\n', TAXED, AT_25, acct='joint',
                         files={('joint', 'j.csv'): joint}, accounts=P.MARGIN + JOINT)
        self._left_unbooked(ran, f'inputs/joint/generic_hand.csv (BUYSELL {DAY} ZYQ.TO -100)')
        self._gone(ran, 'joint')
        self.assertEqual(sum(g[3] for g in ran.gains()), 700.0)

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_rows_of_other_shares_are_no_sign(self):
        for elect, hints, cost in ((ROLL, (), 1200.0), (TAXED, AT_25, 1500.0)):
            with self.subTest(elect=elect):
                ran = self._with(BUY + exchange() + SELL,
                                 '2026-03-05,BUY,ZWQ.TO,10,10,-100,CAD\n', elect, hints)
                self.assertNotIn('UNBOOKED', ran.diag())
                self.assertEqual(ran.held(), {'ZWQ.TO': (10, 100.0), 'ZXQ.TO': (60, cost)})


class TestATickerChangeWhileAnotherAccountKeepsOldShares(_Projects):
    """joint buys 100 of the old ticker and keeps them."""

    def _runs(self, price, lines, *elect):
        kept = {('joint', 'j.csv'): (P.QT_HEAD + trade('2026-03-03', 'Buy', 'ZYQ.TO', 100, price)
                                     ).replace(P.ACCT, '99900011')}
        for day, late in lines:
            line = f'RENAME {day} ZYQ.TO ZXQ.TO{late}\n'
            for where, files, tmap in (
                    ('inputs/margin/hand.tt:1', {('margin', 'hand.tt'): line}, ''),
                    ('inputs/joint/h.tt:1', {('joint', 'h.tt'): line}, ''),
                    ('ticker.map:1', {}, f'RENAME ZYQ.TO ZXQ.TO {day}{late}\n')):
                with self.subTest(where=where, day=day):
                    ran = self._run(BUY + exchange() + SELL, '', *elect, {**kept, **files},
                                    accounts=P.MARGIN + JOINT, ticker_map=tmap)
                    self._left_unbooked(ran, f'NOT booked: {where} (RENAME {day}')
                    yield ran

    @rule(R.CA_CORP_03)
    def test_one_that_folds_the_later_rows_beside_a_taxed_exchange(self):
        for ran in self._runs(20, ((DAY, ' late=fold'), ('2026-05-29', ' late=fold')),
                              TAXED, AT_25):
            self.assertEqual(ran.gains(), [('ZXQ.TO', 40, 800.0, 400.0)])

    @rule(R.CA_CORP_04)
    def test_one_beside_a_carried_cost(self):
        for ran in self._runs(10, (('2026-05-29', ''), (DAY, ''), (DAY, ' late=fold')), ROLL, ()):
            self.assertIn(f'joint holds ZYQ.TO on {DAY} that its exports do not exchange by then',
                          ran.said)
            self.assertEqual(ran.gains(), [('ZXQ.TO', 40, 600.0, 600.0)])


class TestATickerChangeThroughAThirdTicker(_Projects):

    @rule(R.CA_CORP_03, R.CA_CORP_04, R.CA_CORP_11)
    def test_the_run_ends_and_the_two_lines_are_named(self):
        two = 'RENAME 2026-06-01 ZYQ.TO ZWQ.TO\nRENAME 2026-06-03 ZWQ.TO ZXQ.TO\n'
        tmap = f'RENAME ZYQ.TO ZWQ.TO {DAY}\nRENAME ZWQ.TO ZXQ.TO {DAY}\n'
        q = P.QT_HEAD + BUY + exchange() + SELL
        for acct, elect, tt, map_ in (('margin', ROLL, two, ''), ('margin', ROLL, '', tmap),
                                      ('rrsp', None, two, ''), ('margin', TAXED, two, '')):
            with self.subTest(acct=acct, elect=elect, map_=map_):
                files = {(acct, 'q.csv'): q, **({(acct, 'hand.tt'): tt} if tt else {})}
                ran = P.run(self, files, [(elect, AT_25 if elect == TAXED else [])] if elect
                            else [], accounts=P.MARGIN if elect else P.RRSP, acct=acct,
                            ticker_map=map_)
                where = f'inputs/{acct}/hand.tt' if tt else 'ticker.map'
                self._left_unbooked(ran, f'NOT booked: {where}:1 (RENAME', f'{where}:2 (RENAME',
                                    acct=acct)
                self.assertEqual(ran.held(acct), {'ZXQ.TO': (60, 1200.0)})
                if elect == TAXED:
                    (ran.root / 'inputs' / acct / 'hand.tt').write_text('')
                    self.assertEqual(
                        inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
                    self.assertEqual(ran.held(acct), {'ZXQ.TO': (60, 1500.0)})


class TestARenameThatMovedNothingHere(_Projects):

    def _rbc(self, bought):
        old, new = 'ZYQ ENERGY CORP', 'ZYQ PARTNERS INC'
        return P.RBC_HEAD + ''.join((
            P.rbc(bought, 'Buy', 'ZYQ', old, 100, -2000, old, 20),
            P.rbc(DAY, 'Reorganization', 'ZYQ', old, -100, 0,
                  f'MGR - {old} MERGER TO {new} 1 NEW = 1 OLD'),
            P.rbc(DAY, 'Reorganization', 'ZXQ', new, 100, 0,
                  f'MGR - {new} SHRS RECEIVED THRU MERGER')))

    @rule(R.CA_CORP_03)
    def test_shares_bought_after_another_accounts_rename(self):
        line = 'RENAME 2026-05-20 ZYQ.TO ZXQ.TO\n'
        joint = {('joint', 'j.csv'): (P.QT_HEAD + trade('2026-03-03', 'Buy', 'ZYQ.TO', 10, 20)
                                      ).replace(P.ACCT, '99900011'), ('joint', 'j.tt'): line}
        questrade = P.QT_HEAD + trade('2026-05-25', 'Buy', 'ZYQ.TO', 100, 20) + exchange()
        for name, text in (('r.csv', self._rbc('2026-05-25')), ('q.csv', questrade)):
            with self.subTest(name=name):
                ran = P.run(self, {('margin', name): text, **joint}, [(TAXED, AT_25)],
                            accounts=P.MARGIN + JOINT)
                self.assertEqual(ran.code, 0, ran.said)
                self.assertEqual(ran.gains(), [('ZYQ.TO', 100, 2000.0, 500.0)])
                self.assertEqual(ran.held(), {'ZXQ.TO': (100, 2500.0)})
                self.assertEqual(ran.held('joint'), {'ZXQ.TO': (10, 200.0)})
        # Held when the line renames it: twice, so the run stops.
        ran = P.run(self, {('margin', 'r.csv'): self._rbc('2026-03-02'), **joint},
                    [(TAXED, AT_25)], accounts=P.MARGIN + JOINT)
        self.assertEqual(ran.code, 1)
        self.assertIn('inputs/joint/j.tt:1 moves ZYQ.TO to ZXQ.TO by hand', ran.said)

    @rule(R.CA_CORP_03)
    def test_a_rename_that_books_the_later_rows_under_the_new_ticker(self):
        fold = {('margin', 'h.tt'): 'RENAME 2026-05-20 ZYQ.TO ZXQ.TO late=fold\n'}
        ran = P.run(self, {('margin', 'r.csv'): self._rbc('2026-03-02'), **fold}, [(TAXED, AT_25)])
        self.assertEqual(ran.code, 0, ran.said)
        self.assertEqual(ran.gains(), [('ZXQ.TO', 100, 2000.0, 500.0)])
        self.assertEqual(ran.held(), {'ZXQ.TO': (100, 2500.0)})
        # Questrade's rows can wait for the line to go (they make one ticker).
        ran = self._run(BUY + exchange(), '', TAXED, AT_25, fold)
        self._left_unbooked(ran, 'h.tt:1 makes ZYQ.TO and ZXQ.TO one security')
        self.assertEqual((ran.gains(), ran.held()), ([], {'ZXQ.TO': (100, 2000.0)}))

    @rule(R.CA_CORP_03)
    def test_shares_bought_after_a_rename_where_a_line_split_the_ones_before(self):
        # margin: 50 at 20 split by hand, the 100 sold at 10, 100 more bought
        # after joint's rename and exchanged at 25.
        old = 'ZYQ ENERGY CORP'
        before = (P.rbc('2026-01-05', 'Buy', 'ZYQ', old, 50, -1000, old, 20)
                  + P.rbc('2026-03-02', 'Sell', 'ZYQ', old, -100, 1000, old, 10))
        files = {('margin', 'r.csv'): self._rbc('2026-05-25') + before,
                 ('margin', 'split.tt'): 'SPLIT 2026-02-10 09:30:00 ZYQ.TO ZYQ.TO 2\n',
                 ('joint', 'j.csv'): (P.QT_HEAD + trade('2026-03-03', 'Buy', 'ZYQ.TO', 10, 20)
                                      ).replace(P.ACCT, '99900011')}
        for late, strict in (('', 1), (' late=separate', 0)):
            with self.subTest(late=late):
                ran = P.run(self, {**files, ('joint', 'j.tt'):
                                   f'RENAME 2026-05-20 ZYQ.TO ZXQ.TO{late}\n'},
                            [(TAXED, AT_25)], accounts=P.MARGIN + JOINT)
                self.assertEqual(ran.code, 0, ran.said)
                self.assertEqual('trade(s) in ZYQ.TO after its rename' in ran.said, bool(strict))
                self.assertEqual(sum(g[3] for g in ran.gains()), 500.0)
                self.assertEqual(ran.held(), {'ZXQ.TO': (100, 2500.0)})
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0],
                                 strict)

    @rule(R.CA_CORP_03)
    def test_a_questrade_exchange_waits_where_a_line_split_the_shares_renamed(self):
        # 50 at 40 split by hand, and the 100 renamed: booked too, 160 and -100.
        split = 'SPLIT 2026-04-10 09:30:00 ZYQ.TO ZYQ.TO 2\n'
        rows = trade('2026-03-03', 'Buy', 'ZYQ.TO', 50, 40) + exchange() + SELL
        joint = {('joint', 'j.csv'): (P.QT_HEAD + trade('2026-03-03', 'Buy', 'ZWQ.TO', 10, 20)
                                      ).replace(P.ACCT, '99900011')}
        for day, late, there in ((DAY, '', False), ('2026-05-28', ' late=separate', False),
                                 ('2026-05-28', '', True), (DAY, ' late=separate', True)):
            with self.subTest(day=day, late=late, there=there):
                line = f'RENAME {day} ZYQ.TO ZXQ.TO{late}\n'
                ran = self._run(rows, split + ('' if there else line), TAXED, AT_25,
                                {**joint, **({('joint', 'j.tt'): line} if there else {})},
                                accounts=P.MARGIN + JOINT)
                self._left_unbooked(ran, ('joint/j.tt:1' if there else 'margin/hand.tt:2')
                                    + f' (RENAME {day} ZYQ.TO to ZXQ.TO) may have its shares')
                self.assertEqual(ran.gains(), [('ZXQ.TO', 40, 800.0, 400.0)])
                self.assertEqual(ran.held(), {'ZXQ.TO': (60, 1200.0)})
        # The line gone, as the message says: 500 and 200.
        ran = self._run(rows, split, TAXED, AT_25)
        self.assertEqual(sum(g[3] for g in ran.gains()), 700.0)
        self.assertEqual(ran.held(), {'ZXQ.TO': (60, 1500.0)})
        self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)


class TestOneTickerOnBothSides(_Projects):

    @rule(R.CA_CORP_03)
    def test_a_loss_is_said_to_be_denied(self):
        rows = BUY + exchange().replace('ZXQ.TO', 'ZYQ.TO')
        for fmv, said in ((15, True), (25, False)):
            with self.subTest(fmv=fmv):
                ran = self._run(rows, elect=TAXED, hints=[f'fmv_per_share={fmv}'])
                self.assertEqual('one ticker on both sides' in ran.said, said, ran.said)
                self.assertEqual(ran.gains()[0][3], 0.0 if said else 500.0)
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0],
                                 int(said))

    @rule(R.CA_CORP_03)
    def test_a_loss_no_dearer_purchase_shows(self):
        # No line to remove: booked, and said.
        for name, (rows, price, _gain, files) in HIDDEN.items():
            with self.subTest(name=name):
                ran = self._run(rows + exchange().replace('ZXQ.TO', 'ZYQ.TO'), '', TAXED,
                                [f'fmv_per_share={price}'], files,
                                accounts=P.MARGIN + (JOINT if files else ''))
                self.assertIn('one ticker on both sides', ran.said)
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 1)

    @rule(R.CA_CORP_03)
    def test_old_shares_kept_or_sold_at_a_gain(self):
        # 150 at 20: 50 kept are averaged with the new; sold before, they are not.
        rows = trade('2026-03-03', 'Buy', 'ZYQ.TO', 150, 20)
        one = exchange().replace('ZXQ.TO', 'ZYQ.TO')
        for sold, said in (('', True), (trade('2026-04-20', 'Sell', 'ZYQ.TO', 50, 30), False)):
            with self.subTest(said=said):
                ran = self._run(rows + sold + one, '', TAXED, AT_25)
                self.assertEqual('one ticker on both sides' in ran.said, said, ran.said)
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0],
                                 int(said))


class TestAsManySharesAtTwoBrokers(_Projects):

    def _books(self, rbc_qty, elect, hints):
        rbc = ''.join((
            P.rbc('2026-03-02', 'Buy', 'ZYQ', 'ZYQ ENERGY CORP', rbc_qty, -20 * rbc_qty,
                  'ZYQ ENERGY CORP', 20),
            P.rbc(DAY, 'Reorganization', 'ZYQ', 'ZYQ ENERGY CORP', -rbc_qty, 0,
                  'MGR - ZYQ ENERGY CORP MERGER TO ZYQ PARTNERS INC 1 NEW = 1 OLD'),
            P.rbc(DAY, 'Reorganization', 'ZXQ', 'ZYQ PARTNERS INC', rbc_qty, 0,
                  'MGR - ZYQ PARTNERS INC SHRS RECEIVED THRU MERGER')))
        return self._run(BUY + exchange(), elect=elect, hints=hints,
                         files={('margin', 'r.csv'): P.RBC_HEAD + rbc})

    @rule(R.CA_CORP_03)
    def test_a_taxed_exchange_is_booked_at_each(self):
        for qty in (100, 90):
            with self.subTest(qty=qty):
                ran = self._books(qty, TAXED, AT_25)
                self.assertEqual(sum(g[3] for g in ran.gains()), 5 * (100 + qty))
                self.assertEqual(ran.held(), {'ZXQ.TO': (100 + qty, 25.0 * (100 + qty))})

    @rule(R.CA_CORP_04, R.CA_CORP_05)
    def test_the_cash_of_a_fraction_at_each(self):
        # 105 at 20, 1 for 10: 10 shares and half of one paid 130 at each.
        old = 'ZYQ ENERGY CORP'
        rbc = ''.join((
            P.rbc('2026-03-02', 'Buy', 'ZYQ', old, 105, -2100, old, 20),
            P.rbc(DAY, 'Reorganization', 'ZYQ', old, -105, 0,
                  f'MGR - {old} MERGER TO ZYQ PARTNERS INC 1 NEW = 10 OLD'),
            P.rbc(DAY, 'Reorganization', 'ZXQ', 'ZYQ PARTNERS INC', 10, 0,
                  'MGR - ZYQ PARTNERS INC SHRS RECEIVED THRU MERGER'),
            P.rbc(DAY, 'Reorganization', 'ZXQ', 'ZYQ PARTNERS INC', 0, 130,
                  'CIL - ZYQ PARTNERS INC CASH IN LIEU OF 0.5 SHS')))
        qt = (trade('2026-03-03', 'Buy', 'ZYQ.TO', 105, 20) + exchange(105, 10, '1:10')
              + P.qt(DAY, 'CIL', 'ZXQ.TO', 'ZYQ PARTNERS INC CASH IN LIEU OF 0.5 SHS', 0, 130,
                     act='Corporate actions'))
        ran = self._run(qt, files={('margin', 'r.csv'): P.RBC_HEAD + rbc})
        self.assertEqual(ran.gains(), [('ZXQ.TO', 0.5, 100.0, 30.0)] * 2)
        self.assertEqual(ran.held(), {'ZXQ.TO': (20, 4000.0)})

    @rule(R.CA_CORP_04)
    def test_a_carried_cost_is_moved_once(self):
        self.assertEqual(self._books(100, ROLL, ()).held(), {'ZXQ.TO': (200, 4000.0)})

    @rule(R.CA_CORP_03)
    def test_one_election_that_gives_no_value(self):
        # IB's rows state a value, so its election asks for none: Questrade's
        # old shares were sold for 0 (a loss of 2000.00), --strict ending well.
        says = ('ZYQ(CA0000000777) Merged(Acquisition) WITH CA0000000778 1 for 1 '
                '({0}, {0} CORP, CA000000077{1})')
        when = f'{DAY}, 20:25:00'
        ib = (IB._IB_HEAD.format(acct='U1234567') + IB._IB_TRADES
              + IB._ib_buy('ZYQ', 100, 20, when='2026-03-03, 10:00:00') + IB._IB_CA
              + IB._ib_ca(says.format('ZXQ', 8), 100, 2500, when=when)
              + IB._ib_ca(says.format('ZYQ', 7), -100, -2500, when=when))
        ran = self._run(BUY + exchange(), elect=TAXED, files={('margin', 'ib.csv'): ib})
        self._left_unbooked(ran, 'NOT booked: the election taxes it, and gives no value')
        self.assertEqual(ran.gains(), [('ZYQ.TO', 100, 2000.0, 500.0)])
        self.assertEqual(ran.held(), {'ZYQ.TO': (100, 2000.0), 'ZXQ.TO': (100, 2500.0)})
        told = re.search(r'tjs (elections margin --set \S+ --hint fmv_per_share=)<value>', ran.said)
        for argv in ((told.group(1) + '25').split(), ['run', '--no-input', '--strict']):
            code, _out, err = inproc_let_go(ran.root, *argv)
            self.assertEqual(code, 0, err)
        self.assertEqual(sum(g[3] for g in ran.gains()), 1000)
        self.assertEqual(ran.held(), {'ZXQ.TO': (200, 5000.0)})


if __name__ == '__main__':
    unittest.main()
