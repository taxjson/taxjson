"""TJ-6644: a Questrade share exchange, posted as two `MGR` rows of units and
no cash, is the merger event RBC's rows give: asked in a taxable account,
booked with its cost carried in a registered one (CA-CORP-03, CA-CORP-04,
CA-CORP-11). Both rows were UNBOOKED: the old shares stayed held, and a sale
of the new ones left them short with no gain.
"""
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.lib.brokerages.base import row_key
from taxjson.lib.brokerages.questrade import _read_qt_rows
from taxjson.rules import ids as R
from _support import corp_projects as P
from _support.cli_inproc import inproc_let_go

ROLL = 'rollover_s_85_1_5'
TAXED = 'taxable_disposition'
OLD = 'ZYQ ENERGY CORP NEW CL A EXCHANGEABLE SUBORDINATE VOTING SHARES'
NEW = 'ZYQ ENERGY PARTNERS INC SUB VTG SHS CL A'
EVENT = '20260602-zyqex-zyqp-'


def trade(day, side, sym, qty, price):
    name = OLD if sym.startswith('ZYQEX') else NEW
    q = qty if side == 'Buy' else -qty
    return P.qt(day, side, sym, name + ' WE ACTED AS AGENT', q, -q * price, price, 'Trades')


def out(qty=100, day='2026-06-02', ratio='1:1', **kw):
    return P.qt(day, 'MGR', 'ZYQEX.TO', f'{OLD} PLAN OF ARRANGEMENT @ {ratio} FROM 00000A101 '
                'TO 00000B202', -qty, act='Corporate actions', **kw)


def into(qty=100, day='2026-06-02', sym='ZYQP.TO', **kw):
    return P.qt(day, 'MGR', sym, NEW + ' SHRS RECEIVED THRU MERGER', qty,
                act='Corporate actions', **kw)


def lieu(day, frac, cash, cur='CAD'):
    return P.qt(day, 'CIL', 'ZYQP.TO', f'{NEW} CASH IN LIEU OF {frac} SHS', 0, cash,
                act='Corporate actions', cur=cur)


BUY = trade('2026-03-03', 'Buy', 'ZYQEX.TO', 100, 20)
SELL = trade('2026-09-02', 'Sell', 'ZYQP.TO', 40, 25)
BUY_105 = trade('2026-03-03', 'Buy', 'ZYQEX.TO', 105, 20)


class TestQuestradeShareExchange(unittest.TestCase):

    def _run(self, *rows, elect=ROLL, hints=(), extra=None, **kw):
        files = {('margin', 'questrade_2026.csv'): P.QT_HEAD + ''.join(rows), **(extra or {})}
        return P.run(self, files, [(elect, list(hints))] if elect else [], **kw)

    @rule(R.CA_CORP_04)
    def test_the_rollover_carries_the_cost(self):
        ran = self._run(BUY, out(), into(), SELL)
        self.assertEqual([c for c, _o, _e in ran.outs], [3, 0])
        event, = ran.pending
        self.assertTrue(event['event_id'].startswith(EVENT), event['event_id'])
        self.assertEqual([o['election'] for o in event['options']], [TAXED, ROLL, 'ignore'])
        self.assertEqual(ran.gains(), [('ZYQP.TO', 40, 800.0, 200.0)])
        self.assertEqual(ran.held(), {'ZYQP.TO': (60, 1200.0)})
        self.assertNotIn('UNBOOKED', ran.diag())

    @rule(R.CA_CORP_03)
    def test_the_taxable_exchange(self):
        ran = self._run(BUY, out(), into(), SELL, elect=TAXED, hints=['fmv_per_share=25'])
        self.assertEqual(ran.gains(), [('ZYQEX.TO', 100, 2000.0, 500.0),
                                       ('ZYQP.TO', 40, 1000.0, 0.0)])
        self.assertEqual(ran.held(), {'ZYQP.TO': (60, 1500.0)})

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_the_event_is_the_one_rbcs_rows_give(self):
        rbc = P.run(self, {('margin', 'r.csv'): P.RBC_HEAD + P.rbc(
            '2026-06-02', 'Reorganization', 'ZYQEX', 'ZYQ ENERGY CORP', -100, 0,
            'MGR - ZYQ ENERGY CORP MERGER TO ZYQ ENERGY PARTNERS INC 1 NEW = 1 OLD')
            + P.rbc('2026-06-02', 'Reorganization', 'ZYQP', 'ZYQ ENERGY PARTNERS INC', 100, 0,
                    'MGR - ZYQ ENERGY PARTNERS INC SHRS RECEIVED THRU MERGER')}).pending[0]
        qt = self._run(BUY, out(), into(), elect=None).pending[0]
        for key in ('event_id', 'summary', 'options'):
            self.assertEqual(qt[key], rbc[key], key)

    @rule(R.CA_CORP_11)
    def test_a_registered_account_carries_the_cost_unasked(self):
        ran = P.run(self, {('rrsp', 'q.csv'): P.QT_HEAD + BUY + out() + into()},
                    accounts=P.RRSP, acct='rrsp')
        self.assertEqual((ran.code, ran.held('rrsp')), (0, {'ZYQP.TO': (100, 2000.0)}))

    @rule(R.CA_CORP_04)
    def test_a_later_split_reads_the_new_holding(self):
        # It was refused: the plan counted the sale of 40 and no 100 received.
        ran = self._run(BUY, out(), into(), SELL, P.qt(
            '2026-10-02', 'DIS', 'ZYQP.TO', NEW + ' STK SPLIT ON 60 SHS', 30))
        self.assertEqual(ran.held(), {'ZYQP.TO': (90, 1200.0)})

    @rule(R.CA_CORP_04)
    def test_a_sale_of_the_new_shares_on_the_day(self):
        ran = self._run(BUY, out(), into(), trade('2026-06-02', 'Sell', 'ZYQP.TO', 40, 25))
        self.assertEqual(ran.gains(), [('ZYQP.TO', 40, 800.0, 200.0)])

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_both_sides_under_one_ticker(self):
        rows = (BUY, out(), into(sym='ZYQEX.TO'))
        self.assertEqual(self._run(*rows).held(), {'ZYQEX.TO': (100, 2000.0)})
        ran = self._run(*rows, elect=TAXED, hints=['fmv_per_share=25'])
        self.assertEqual((ran.gains(), ran.held()), (
            [('ZYQEX.TO', 100, 2000.0, 500.0)], {'ZYQEX.TO': (100, 2500.0)}))

    @rule(R.CA_CORP_04)
    def test_shares_of_the_new_company_already_held(self):
        # 50 at 10 and 100 at 20: 150 at 2500, 40 of them cost 666.67.
        ran = self._run(BUY, trade('2026-03-04', 'Buy', 'ZYQP.TO', 50, 10), out(), into(), SELL)
        self.assertEqual(ran.gains(), [('ZYQP.TO', 40, 666.67, 333.33)])
        self.assertEqual(ran.held(), {'ZYQP.TO': (110, 1833.33)})

    @rule(R.CA_CORP_04, R.CA_CORP_05)
    def test_the_fraction_paid_in_cash(self):
        # 105 at 2100.00 for 10.5: the half costs 100.00, sold for 130.00
        # once, whichever side of the exchange the cash is posted on.
        for day in ('2026-05-31', '2026-06-02', '2026-06-12'):
            with self.subTest(day=day):
                ran = self._run(BUY_105, out(105, ratio='1:10'), into(10), lieu(day, '.5', 130))
                self.assertEqual(ran.gains(), [('ZYQP.TO', 0.5, 100.0, 30.0)])
                self.assertEqual(ran.held(), {'ZYQP.TO': (10, 2000.0)})

    @rule(R.CA_CORP_03, R.CA_CORP_05)
    def test_the_fraction_paid_in_cash_in_a_taxable_exchange(self):
        # Proceeds 10 at 250 and 125.00 in cash, on 2100.00; the new shares
        # cost their value (the parser's pair took a part of it: 405.95).
        ran = self._run(BUY_105, out(105, ratio='1:10'), into(10), lieu('2026-06-12', '.5', 125),
                        elect=TAXED, hints=['fmv_per_share=250'])
        self.assertEqual(ran.gains(), [('ZYQEX.TO', 105, 2100.0, 525.0),
                                       ('ZYQP.TO', 0.5, 125.0, 0.0)])
        self.assertEqual(ran.held(), {'ZYQP.TO': (10, 2500.0)})

    @rule(R.CA_CORP_04, R.CA_CORP_05)
    def test_a_fraction_that_is_not_the_ratios_is_left_to_the_parser(self):
        ran = self._run(BUY_105, out(105, ratio='1:10'), into(10), lieu('2026-06-12', '.25', 60))
        self.assertIn('is not the 0.5 the ratio leaves', ran.diag())
        self.assertEqual(ran.held()['ZYQP.TO'][0], 10)

    @rule(R.CA_CORP_04)
    def test_more_or_fewer_shares_than_held_are_said(self):
        ran = self._run(BUY, out(60), into(60))
        self.assertIn('NOT booked: 40 more ZYQEX.TO are held on 2026-06-02 than the 60 exchanged',
                      ran.said)
        self.assertEqual(ran.held(), {'ZYQEX.TO': (100, 2000.0)})
        for elect, hints in ((ROLL, ()), (TAXED, ['fmv_per_share=25'])):
            with self.subTest(elect=elect):
                ran = self._run(BUY, out(150), into(150), SELL, elect=elect, hints=hints)
                self.assertIn('NOT booked: 150 ZYQEX.TO were exchanged, and this account\'s exports '
                              'and .tt lines hold 50 fewer on 2026-06-02', ran.said)
                self.assertEqual(ran.held()['ZYQEX.TO'], (100, 2000.0))

    @rule(R.CA_CORP_04)
    def test_shares_not_bought_in_the_export_are_counted(self):
        # An opening balance; the export's split before the exchange.
        opening = {('margin', 'open.tt'): 'OPENING 2025-12-31 ZYQEX.TO 50 CAD 1000\n'}
        ran = self._run(BUY, out(150), into(150), extra=opening)
        self.assertEqual(ran.held(), {'ZYQP.TO': (150, 3000.0)})
        ran = self._run(BUY, P.qt('2026-04-02', 'DIS', 'ZYQEX.TO', OLD + ' STK SPLIT ON 100 SHS', 100),
                        out(200), into(200))
        self.assertEqual(ran.held(), {'ZYQP.TO': (200, 2000.0)})

    @rule(R.CA_CORP_04)
    def test_units_rounded_by_the_export_are_all_held(self):
        ran = self._run(BUY, trade('2026-04-02', 'Buy', 'ZYQEX.TO', 1.2346, 20), out(101.23464),
                        into(101.23464))
        self.assertEqual(ran.held(), {'ZYQP.TO': (101.2346, 2024.69)})

    @rule(R.CA_CORP_04)
    def test_old_shares_under_an_internal_code_nothing_resolves(self):
        rows = [BUY, out().replace('ZYQEX.TO', 'H012345'), into(), SELL]
        ran = self._run(*rows)
        self.assertIn('GLOBAL H012345.TO <TICKER>.TO, then tjs run', ran.said)
        self.assertEqual(ran.held()['ZYQEX.TO'], (100, 2000.0))
        ran = self._run(*rows, ticker_map='GLOBAL H012345.TO ZYQEX.TO\n')
        self.assertEqual(ran.gains(), [('ZYQP.TO', 40, 800.0, 200.0)])
        self.assertEqual(ran.held(), {'ZYQP.TO': (60, 1200.0)})

    @rule(R.CA_CORP_03)
    def test_no_value_beside_cash_in_lieu(self):
        # The cash is the fraction's, and no value for the other 10 shares:
        # nearly the whole cost was booked as a loss, with nothing said.
        ran = self._run(BUY_105, out(105, ratio='1:10'), into(10), lieu('2026-06-12', '.5', 130),
                        elect=TAXED, hints=['fmv_per_share=0'])
        self.assertIn('gives no value for a new share', ran.said)
        self.assertEqual(ran.held()['ZYQEX.TO'], (105, 2100.0))

    @rule(R.CA_CORP_03)
    def test_a_part_of_a_share_received(self):
        # 21 at 20 for 10.5, at 60 each.
        rows = [trade('2026-03-03', 'Buy', 'ZYQEX.TO', 21, 20), out(21, ratio='1:2'), into(10.5)]
        ran = self._run(*rows, elect=TAXED, hints=['fmv_per_share=60'])
        self.assertEqual(ran.gains(), [('ZYQEX.TO', 21, 420.0, 210.0)])
        self.assertEqual(ran.held(), {'ZYQP.TO': (10.5, 630.0)})
        self.assertEqual(self._run(*rows).held(), {'ZYQP.TO': (10.5, 420.0)})

    @rule(R.CA_CORP_04)
    def test_two_exports_that_hold_the_rows_book_them_once(self):
        text = P.QT_HEAD + BUY + out() + into()
        files = {('margin', 'a.csv'): text, ('margin', 'b.csv'): text + SELL}
        ran = P.run(self, files, [(ROLL, [])])
        self.assertEqual(ran.held(), {'ZYQP.TO': (60, 1200.0)})
        # The two sides in two exports.
        files = {('margin', 'a.csv'): P.QT_HEAD + BUY + out(day='2025-12-30'),
                 ('margin', 'b.csv'): P.QT_HEAD + into(day='2026-01-02') + SELL}
        files[('margin', 'a.csv')] = files[('margin', 'a.csv')].replace('2026-03-03', '2025-03-03')
        ran = P.run(self, files, [(ROLL, [])])
        self.assertEqual(ran.held(), {'ZYQP.TO': (60, 1200.0)})


class TestTheExchangeBookedByHandBefore(unittest.TestCase):
    """The .tt lines that booked it while the rows were UNBOOKED: the run
    stops and names them, or the exchange is booked once."""

    ROWS = P.QT_HEAD + BUY + out() + into() + SELL

    def _run(self, tt, elect=ROLL, hints=()):
        return P.run(self, {('margin', 'q.csv'): self.ROWS, ('margin', 'hand.tt'): tt},
                     [(elect, list(hints))])

    @rule(R.CA_CORP_04)
    def test_a_line_that_names_a_row_keeps_the_exchange(self):
        # The books the lines made stand, and no election is asked.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'q.csv'
            path.write_text(self.ROWS)
            keys = [row_key(path, n, row) for n, row in _read_qt_rows(path)][1:3]
        lines = [f'SPLIT 2026-06-02 09:30:00 ZYQEX.TO ZYQP.TO 1 row={k}\n' for k in keys]
        for n in (2, 1):
            with self.subTest(lines=n):
                ran = self._run(''.join(lines[:n]))
                self.assertEqual((ran.pending, len(ran.outs), ran.code), ([], 2, 0), ran.said)
                self.assertEqual(ran.held(), {'ZYQP.TO': (60, 1200.0)})
                self.assertEqual(ran.gains(), [('ZYQP.TO', 40, 800.0, 200.0)])
                # A row with no line of its own is still UNBOOKED.
                self.assertEqual('NOT booked: a row of the same exchange' in ran.said, n == 1)
                self.assertEqual(inproc_let_go(ran.root, 'run', '--no-input', '--strict')[0], 2 - n)

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_a_line_with_no_key(self):
        for line in ('RENAME 2026-06-02 ZYQEX.TO ZYQP.TO\n',
                     'SPLIT 2026-06-02 09:30:00 ZYQEX.TO ZYQP.TO 1\n'):
            with self.subTest(line=line):
                self.assertEqual(self._run(line).held(), {'ZYQP.TO': (60, 1200.0)})
                self.assertEqual(self._run(line, 'ignore').held(), {'ZYQP.TO': (60, 1200.0)})
                ran = self._run(line, TAXED, ['fmv_per_share=25'])
                self.assertEqual(ran.code, 1)
                self.assertIn('hand.tt:1 moves ZYQEX.TO to ZYQP.TO by hand', ran.said)
                self.assertIn('booked twice', ran.said)


if __name__ == '__main__':
    unittest.main()
