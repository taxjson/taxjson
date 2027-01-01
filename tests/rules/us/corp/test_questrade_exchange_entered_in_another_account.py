"""TJ-6644: a Questrade share exchange of a US book that the person entered in
another account's .tt file (US-CORP-03, US-CORP-04). Each account has its own
lots, but a line there can still have the exchange in the books: its rows stay
UNBOOKED, and the line is named.
"""
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from _support import corp_projects as P
from _support.cli_inproc import inproc_let_go

DAY = '2026-06-02'
JOINT = '[accounts.joint]\ntype = "taxable"\n'


def row(day, action, sym, qty, price=0, acct=P.ACCT):
    name = 'ZYQ ENERGY CORP' if sym == 'ZYQ' else 'ZYQ PARTNERS INC'
    words, act = (' WE ACTED AS AGENT', 'Trades') if price else (
        ' PLAN OF ARRANGEMENT @ 1:1' if qty < 0 else ' SHRS RECEIVED THRU MERGER',
        'Corporate actions')
    return P.qt(day, action, sym, name + words, qty, -qty * price, price, act,
                'USD').replace(P.ACCT, acct)


class TestTheExchangeEnteredInAnotherAccount(unittest.TestCase):

    def _run(self, tt, elect, hints):
        margin = (row('2026-03-03', 'Buy', 'ZYQ', 100, 20) + row(DAY, 'MGR', 'ZYQ', -100)
                  + row(DAY, 'MGR', 'ZXQ', 100) + row('2026-09-02', 'Sell', 'ZXQ', -40, 30))
        return P.run(self, {('margin', 'q.csv'): P.QT_HEAD + margin, ('joint', 'h.tt'): tt,
                            ('joint', 'j.csv'): P.QT_HEAD + row('2026-03-03', 'Buy', 'ZYQ', 100,
                                                                10, '99900011')},
                     [(elect, hints)], accounts=P.MARGIN + JOINT, country=P.USA)

    @rule(R.US_CORP_03, R.US_CORP_04)
    def test_its_rows_stay_unbooked_until_the_lines_are_gone(self):
        for elect, hints, price, cost in (('reorg_368', [], 20, 1200.0),
                                          ('taxable_exchange', ['fmv_per_share=25'], 25, 1500.0)):
            with self.subTest(elect=elect):
                ran = self._run(f'BUYSELL {DAY} 10:00:00 ZYQ.US -100 USD {price} {price}00 0\n'
                                f'BUYSELL {DAY} 10:01:00 ZXQ.US 100 USD {price} {price}00 0\n',
                                elect, hints)
                self.assertEqual(ran.code, 0, ran.said)
                self.assertIn('NOT booked: inputs/joint/h.tt:1 (BUYSELL', ran.said)
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 1)
                (ran.root / 'inputs' / 'joint' / 'h.tt').write_text('')
                code, _o, err = inproc_let_go(ran.root, 'run', '--no-input', '--strict')
                self.assertEqual(code, 0, err)
                self.assertEqual(sum(g[3] for g in ran.gains()), (30 - price) * 40
                                 + (price - 20) * 100)
                self.assertEqual(ran.held(), {'ZXQ.US': (60, cost)})
                self.assertEqual(ran.held('joint'), {'ZYQ.US': (100, 1000.0)})


class TestALossWhereALineMakesTheTwoOne(unittest.TestCase):

    @rule(R.US_CORP_03)
    def test_the_line_is_to_go(self):
        rows = (row('2026-03-03', 'Buy', 'ZYQ', 100, 20) + row(DAY, 'MGR', 'ZYQ', -100)
                + row(DAY, 'MGR', 'ZXQ', 100) + row('2026-09-02', 'Sell', 'ZXQ', -40, 30))
        ran = P.run(self, {('margin', 'q.csv'): P.QT_HEAD + rows},
                    [('taxable_exchange', ['fmv_per_share=15'])], country=P.USA,
                    ticker_map='RENAME ZYQ.US ZXQ.US\n')
        self.assertIn('ticker.map makes ZYQ.US and ZXQ.US one security', ran.said)
        self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 1)
        (ran.root / 'ticker.map').write_text('')
        self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 0)
        self.assertEqual(sum(g[3] for g in ran.gains()), -500.0 + 600.0)

    @rule(R.US_CORP_03)
    def test_the_broker_gives_both_one_ticker(self):
        # 100 at 20: at 15 the loss is a wash sale with the shares received.
        rows = (row('2026-03-03', 'Buy', 'ZYQ', 100, 20) + row(DAY, 'MGR', 'ZYQ', -100)
                + row(DAY, 'MGR', 'ZYQ', 100))
        for price, said in ((15, True), (25, False)):
            with self.subTest(price=price):
                ran = P.run(self, {('margin', 'q.csv'): P.QT_HEAD + rows},
                            [('taxable_exchange', [f'fmv_per_share={price}'])], country=P.USA)
                self.assertEqual('before it, is a wash sale' in ran.said, said, ran.said)
                self.assertEqual(sum(g[3] for g in ran.gains()), 0.0 if said else 500.0)
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0],
                                 int(said))


if __name__ == '__main__':
    unittest.main()
