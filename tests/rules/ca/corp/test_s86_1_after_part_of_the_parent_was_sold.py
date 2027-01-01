"""Books of an s.86.1 spin-off whose parent was sold in part, or in whole at a
loss, near it: the figures that are right today (CA-CORP-14).

Of a holding sold in part the whole reduction lowers the cost of the shares
held on the spin-off's day. That is right where the shares sold were not paid
on, and where the person's own .tt lines gave the sold ones their part; a fix
that gave the sales a part (TJ-6479, still open) counted both twice. Where
entitled shares were sold the figure is wrong, and no test here keeps it.
"""
import itertools
import json
import unittest

from tax_rules import rule
from taxjson.model.transaction import TaxTransaction as T
from taxjson.rules import ids as R
from _support import corp_projects as P
from _support.cli_inproc import inproc_let_go
from _support.ib_corp_projects import _IB_CA, _IB_HEAD, _IB_TRADES, _ib_buy, _ib_ca


def tx(i, day, qty, amount, account='a', **kw):
    return T(id=i, action=kw.pop('action', 'BUYSELL'), date=day,
             date_settle=kw.pop('settle', day), symbol=kw.pop('symbol', 'ZYQ.TO'), quantity=qty, net_amount=amount, currency='CAD',
             account=account, **kw)


def spin(day='2025-01-03', paid_on=100, cut=500, account='a', i='spin', record='2024-12-27',
         event='e1'):
    return tx(i, day, 0, -cut, account, action='ADJUST', corp_event_id=event, record_date=record,
              corp_election='rollover_s_86_1', corp_parent_qty=paid_on)


def hand(i, when, amount, **kw):
    """A line the person wrote, `when` a day and a time."""
    return tx(i, when[:10], 0, amount, action='ADJUST', time=when[11:], source='fix.tt', **kw)


BUY = tx('b', '2024-01-05', 100, -1000)
SALE = tx('s', '2024-12-30', -60, 900)

_DIS = P.qt('2026-06-15', 'DIS', 'ZYR.TO', 'ZYR SPINCO INC SPINOFF FROM SEC# X123456 '
            'ZYQ CORP REC 06/01/26 PAY 06/15/26 ON 100 SHS', 25)


class Books(unittest.TestCase):

    def _gains(self, book):
        """({(account, day): gain}, {symbol: cost}, what was said), both years."""
        import contextlib
        import copy
        import io
        from taxjson.lib.pipeline import GainsRequest, run_gains
        gains, err = {}, io.StringIO()
        for year in (2024, 2025):
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
                g = run_gains(copy.deepcopy(book), req=GainsRequest(
                    country='canada', year=year, taxable=True, phantom_hint=False),
                    unconverged='caller')
            for t in g['transactions']:
                gains[t['account'], t['date']] = round(t['gain'], 2)
        return gains, {h['symbol']: round(h['total_cost'], 2) for h in g['inventory']}, \
            err.getvalue()


class TestTheHoldingTakesItAll(Books):

    def _whole(self, book, gain, left, day='2024-12-30'):
        gains, held, said = self._gains(book)
        self.assertEqual((gains, held), ({('a', day): gain}, {'ZYQ.TO': left}))
        self.assertNotIn('ATTENTION: ZYQ.TO: the s.86.1', said)

    @rule(R.CA_CORP_14)
    def test_paid_on_no_more_than_is_held_moves_nothing(self):
        for paid_on in (40, 0):
            gains, left, said = self._gains([BUY, SALE, spin(paid_on=paid_on, cut=300)])
            self.assertEqual(gains, {('a', '2024-12-30'): 300.0})
            self.assertEqual(left, {'ZYQ.TO': 100.0})
            self.assertNotIn('s.86.1', said)

    @rule(R.CA_CORP_14)
    def test_bought_back_and_not_settled_that_day(self):
        # The 60 bought on the 3rd are paid on, not the 60 sold in December.
        for back, cost in ((60, 960), (90, 1440)):
            for record in ('', '2024-12-27', '2025-01-03'):
                self._whole([BUY, SALE, tx('b2', '2025-01-03', back, -cost, settle='2025-01-06'),
                             spin(paid_on=40 + back, cut=200, record=record)],
                            300.0, 400.0 + cost - 200)

    @rule(R.CA_CORP_14)
    def test_ib_bought_back_on_the_day_of_the_spin_off(self):
        def trade(day, qty, price):
            return (f'Trades,Data,Order,Stocks,CAD,ZYQ,"{day}, 11:00:00",{qty},{price},{price},'
                    f'{-qty * price:.2f},0,0,0,0,{"C" if qty < 0 else "O"}\n')
        ran = P.run(self, {('margin', 'ib.csv'): _IB_HEAD.format(acct='U1234567') + _IB_TRADES
                           + _ib_buy('ZYQ', 100, 10) + trade('2026-05-20', -60, 15)
                           + trade('2026-06-15', 60, 16) + _IB_CA
                           + _ib_ca('ZYQ(US0000000777) Spinoff  1 for 4 (ZYR, ZYR CORP, '
                                    'US0000000778)', 25, 100, when='2026-06-15, 20:25:00')},
                    [('rollover_s_86_1', ['allocated_acb_cad=200'])])
        self.assertEqual(ran.gains(), [('ZYQ.TO', 60, 600.0, 300.0)])
        self.assertEqual(ran.held()['ZYQ.TO'], (100, 1160.0))
        self.assertNotIn('sold before it', ran.diag())

    @rule(R.CA_CORP_14, R.CA_ACB_OWN_MOVE)
    def test_shares_moved_in_from_an_account_of_yours(self):
        # 100 and 60 moved in; 60 sold, then paid on the 100 left. (The record
        # date is after the sale; one before it is a count no account had.)
        def leg(i, day, qty, account):
            return tx(i, day, qty, 0, account, action='TRANSFER', type='lot_move',
                      description='own-account move #1: b -> a (test)')
        for day, record in itertools.product(('2024-03-05', '2025-01-10'),   # (a leg can post late)
                                             ('2024-12-27', '2024-12-31', '')):
            self._whole([BUY, tx('b2', '2024-01-05', 60, -600, 'b'), leg('m1', '2024-03-04', -60, 'b'),
                         leg('m2', day, 60, 'a'), SALE, spin(record=record)], 300.0, 500.0)

    @rule(R.CA_CORP_14, R.CA_ACB_OWN_MOVE)
    def test_moved_in_under_the_old_ticker(self):
        def old(i, day, qty, amount, account, **kw):
            return tx(i, day, qty, amount, account, symbol='ZYO.TO', **kw)
        kw = {'action': 'TRANSFER', 'type': 'lot_move',
              'description': 'own-account move #1: b -> a (test)'}
        for record in ('2024-12-27', '2024-12-31', ''):
            self._whole([old('b', '2024-01-05', 100, -1000, 'a'), old('b2', '2024-01-05', 60, -600, 'b'),
                         old('m1', '2024-03-04', -60, 0, 'b', **kw),
                         old('m2', '2024-03-05', 60, 0, 'a', **kw),
                         old('r', '2024-04-05', 1, 0, 'a', action='SPLIT', symbol_new='ZYQ.TO'),
                         SALE, spin(record=record)], 300.0, 500.0)

    @rule(R.CA_CORP_14, R.CA_ACB_OWN_MOVE)
    def test_a_whole_run_of_two_accounts_and_a_rename(self):
        # REC 06/01/26, after the sale of 05-20: the 100 left were paid on.
        name, why = 'ZYO CORP', 'TRANSFER OF SHARES'
        ran = P.run(self, {
            ('qa', 'a.csv'): P.QT_HEAD
            + P.qt('2026-01-05', 'Buy', 'ZYO.TO', name, 60, -600, 10, 'Trades')
            + P.qt('2026-01-20', 'TF6', 'ZYO.TO', why, -60, act='Transfers'),
            ('qb', 'b.csv'): P.QT_HEAD
            + P.qt('2026-01-06', 'Buy', 'ZYO.TO', name, 100, -1200, 12, 'Trades')
            + P.qt('2026-01-21', 'TF6', 'ZYO.TO', why, 60, act='Transfers')
            + P.qt('2026-05-20', 'Sell', 'ZYQ.TO', 'ZYQ CORP', -60, 900, 15, 'Trades')
            + P.qt('2026-06-15', 'DIS', 'ZYR.TO', 'ZYR SPINCO INC SPINOFF FROM SEC# X123456 '
                   'ZYQ CORP REC 06/01/26 PAY 06/15/26 ON 100 SHS', 25),
            ('qa', 'r.tt'): 'RENAME 2026-02-20 ZYO.TO ZYQ.TO\n',
            ('qb', 'r.tt'): 'RENAME 2026-02-20 ZYO.TO ZYQ.TO\n'},
            [('rollover_s_86_1', ['allocated_acb_cad=200'])],
            accounts='[accounts.qa]\ntype = "taxable"\n[accounts.qb]\ntype = "taxable"\n', acct='qb')
        self.assertEqual(ran.gains('qb'), [('ZYQ.TO', 60, 675.0, 225.0)])

    @rule(R.CA_CORP_14)
    def test_a_split_between_the_record_date_and_the_payment(self):
        self._whole([tx('b', '2024-01-05', 150, -1500), tx('s', '2024-12-10', -50, 750),
                     tx('x', '2024-12-20', 0.1, 0, action='SPLIT'), spin(record='2024-12-15')],
                    250.0, 500.0, '2024-12-10')


class TestCorrectedByHand(Books):
    """100 at 10.00, 60 sold at 15.00 (Friday 06-05, settled Monday 06-08), paid
    on the 100; 1.00 a share moved. A line takes it off the 100 before the sale,
    another gives it back to the 40: the 60 cost 9.00 each, and the 40 too."""

    def _by_hand(self, minus, plus, cut=100, price=15, **kw):
        gains, held, _said = self._gains([
            tx('b', '2024-01-05', 100, -1000),
            tx('s', '2024-06-07', -60, 60 * price, settle='2024-06-10'),
            spin('2024-06-17', 100, cut, record='2024-06-03'),
            hand('h1', minus, -cut, **kw), hand('h2', plus, cut, **kw)])
        each = 10 - cut / 100
        self.assertEqual((gains, held), ({('a', '2024-06-07'): 60 * (price - each)},
                                         {'ZYQ.TO': 40 * each}))

    @rule(R.CA_CORP_14)
    def test_the_first_line_between_the_trade_and_its_settlement(self):
        for cut in (100, 500):
            self._by_hand('2024-06-08 10:00:00', '2024-06-17 00:00:01', cut)

    @rule(R.CA_CORP_14)
    def test_both_lines_said_to_be_returns_of_capital(self):
        self._by_hand('2024-06-06 10:00:00', '2024-06-17 00:00:01', type='roc')

    @rule(R.CA_CORP_14)
    def test_the_second_line_long_after_the_payment(self):
        for plus in ('2024-08-16', '2024-12-31'):
            self._by_hand('2024-06-06 10:00:00', plus + ' 00:00:01')

    @rule(R.CA_CORP_14)
    def test_the_eve_of_the_sale_and_the_day_of_the_payment(self):
        for price in (15, 5):       # (a gain, then a loss without the lines)
            self._by_hand('2024-06-06 00:00:01', '2024-06-17 00:00:01', 500, price)

    @rule(R.CA_CORP_14)
    def test_in_a_whole_run(self):
        book = {('margin', 'q.csv'): P.QT_HEAD
                + P.qt('2026-01-05', 'Buy', 'ZYQ.TO', 'ZYQ CORP', 100, -1000, 10, 'Trades')
                + P.qt('2026-06-05', 'Sell', 'ZYQ.TO', 'ZYQ CORP', -60, 900, 15, 'Trades')
                + _DIS,
                ('margin', 'fix.tt'): 'ADJUST 2026-06-04 10:00:00 ZYQ.TO CAD -100.00 type=roc\n'
                                      'ADJUST 2026-12-31 00:00:01 ZYQ.TO CAD 100.00 type=roc\n'}
        ran = P.run(self, book, [('rollover_s_86_1', ['allocated_acb_cad=100'])])
        self.assertEqual(ran.gains(), [('ZYQ.TO', 60, 540.0, 360.0)])
        self.assertEqual(ran.held()['ZYQ.TO'], (40, 360.0))


class TestSoldInWholeAtALoss(Books):
    """The reduction is a gain on the spin-off's day, and a warning says it. A
    .tt line before the sale is booked beside that row, never in its place, so
    the warning gives no line to copy."""

    def _says(self, text):
        self.assertIn('cannot move the reduction to that sale', text)
        self.assertIn('booked beside this amount, not in its place', text)
        self.assertNotIn('`ADJUST', text)
        self.assertNotIn('Re-date', text)

    @rule(R.CA_CORP_14)
    def test_long_before_the_payment(self):
        for sales in ([('2024-10-04', -100)], [('2024-10-25', -40), ('2024-12-20', -60)]):
            gains, _left, said = self._gains(
                [BUY] + [tx(f's{n}', day, qty, -9 * qty) for n, (day, qty) in enumerate(sales)]
                + [spin('2025-01-03', cut=200, record='2024-10-02')])
            self.assertEqual(gains, {**{('a', day): float(qty) for day, qty in sales},
                                     ('a', '2025-01-03'): 200.0})
            self._says(said)

    @rule(R.CA_CORP_14)
    def test_the_correction_by_hand(self):
        # docs/troubleshooting.md: the election moves nothing, two lines do.
        for price, gain in ((9, 100.0), (7, -100.0)):
            ran = P.run(self, {
                ('margin', 'q.csv'): P.QT_HEAD
                + P.qt('2026-01-05', 'Buy', 'ZYQ.TO', 'ZYQ CORP', 100, -1000, 10, 'Trades')
                + P.qt('2026-06-05', 'Sell', 'ZYQ.TO', 'ZYQ CORP', -100, 100 * price, price, 'Trades')
                + _DIS,
                ('margin', 'fix.tt'): 'ADJUST 2026-06-04 00:00:01 ZYQ.TO CAD -200.00\n'
                                      'ADJUST 2026-06-15 23:00:00 ZYR.TO CAD 200.00\n'},
                [('rollover_s_86_1', ['allocated_acb_cad=0'])])
            self.assertEqual(ran.code, 0)
            self.assertEqual(ran.gains(), [('ZYQ.TO', 100, 800.0, gain)])
            self.assertEqual(ran.held()['ZYR.TO'], (25, 200.0))

    @rule(R.CA_CORP_14)
    def test_two_accounts_each_sold_out(self):
        def account(units, sold):
            return (P.QT_HEAD
                    + P.qt('2026-01-05', 'Buy', 'ZYQ.TO', 'ZYQ CORP', units, -10 * units, 10, 'Trades')
                    + P.qt(sold, 'Sell', 'ZYQ.TO', 'ZYQ CORP', -units, 9 * units, 9, 'Trades')
                    + _DIS.replace('ON 100', f'ON {units}'))
        ran = P.run(self, {('qa', 'a.csv'): account(100, '2026-06-05'),
                           ('qb', 'b.csv'): account(50, '2026-06-04')},
                    accounts='[accounts.qa]\ntype = "taxable"\n[accounts.qb]\ntype = "taxable"\n',
                    acct='qa')
        waiting = json.loads((ran.root / 'work' / 'pending_elections.json').read_text())
        for acct, moved in (('qa', 200), ('qb', 100)):
            event = waiting['accounts'][acct]['pending'][0]['event_id']
            inproc_let_go(ran.root, 'elections', acct, '--set', f'{event}=rollover_s_86_1',
                          '--hint', f'allocated_acb_cad={moved}')
        code, _out, _err = inproc_let_go(ran.root, 'run', '--no-input')
        self.assertEqual(code, 0)
        for acct in ('qa', 'qb'):
            self._says((ran.root / 'reports' / f'{acct}.sum').read_text())


if __name__ == '__main__':
    unittest.main()
