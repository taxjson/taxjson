"""TJ-5369: broker-marked closes never manufacture FIFO acquisitions."""
import contextlib
import copy
import io
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.lib.pipeline import GainsRequest, run_gains
from taxjson.lib.row_types import LOT_MOVE_TYPE
from taxjson.model.transaction import TaxTransaction


def _t(i, day, q, cash, code='', account='m', symbol='SYN.US', **kw):
    return TaxTransaction(id=i, action='BUYSELL', date=day, date_settle=day,
                          time='10:00:00', account=account, symbol=symbol,
                          quantity=q, net_amount=cash, currency='USD',
                          price=abs(cash / q) if q else 0, open_close=code, **kw)


def _run(rows, pooled=False, context=()):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        result = USATaxRules().compute_gains(copy.deepcopy(rows),
            sheltered_transactions=copy.deepcopy(list(context)),
            per_account_basis=not pooled, lots_at='2025-12-31')
    result['_stderr'] = err.getvalue()
    return result


def _move(day, quantity, incoming=None):
    return [TaxTransaction(id=identifier, action='TRANSFER', date=day, date_settle=day,
        time='10:00:00', symbol='SYN.US', currency='USD', account=account,
        quantity=q, type=LOT_MOVE_TYPE,
        description='own-account move #1: a -> b (synthetic)')
        for identifier, account, q in [('out', 'a', -quantity),
            ('in', 'b', quantity if incoming is None else incoming)]]


class TestUSMarkedClose(unittest.TestCase):
    @rule(R.US_BASIS_04)
    def test_unbacked_purchase_and_sale_do_not_create_positions(self):
        for sign in (-1, 1):
            for symbol in ('SYN.US', 'SYN251219C00030000.US'):
                with self.subTest(sign=sign, symbol=symbol):
                    rows = [_t('unknown', '2025-04-01', sign * 2, -sign * 20, 'C', symbol=symbol),
                            _t('open', '2025-05-01', sign * 2, -sign * 24, 'O', symbol=symbol),
                            _t('close', '2025-06-02', -sign * 2, sign * 28, 'C', symbol=symbol)]
                    result = _run(rows)
                    known = [r for r in result['transactions'] if not r.get('tainted')]
                    manual = [r for r in result['transactions'] if r.get('tainted')]
                    self.assertEqual(result['inventory'], [])
                    self.assertEqual(len(manual), 1)
                    self.assertEqual(sum(t['gain'] for t in known), sign * 4)
                    self.assertEqual(result['unbacked_close_openings'][0]['quantity'], -sign * 2)
                    self.assertNotIn('conservation', result['_stderr'])

    @rule(R.US_BASIS_04)
    def test_partial_close_retains_known_chunk_and_money(self):
        for sign in (-1, 1):
            with self.subTest(sign=sign):
                result = _run([_t('open', '2025-03-03', -sign, sign * 30, 'O'),
                               _t('close', '2025-04-01', sign * 3, -sign * 60, 'C', fee=3)])
                known = [r for r in result['transactions'] if not r.get('tainted')]
                unknown = [r for r in result['transactions'] if r.get('tainted')]
                self.assertEqual(result['inventory'], [])
                self.assertEqual(sum(r['gain'] for r in known), sign * 10)
                self.assertEqual(sum(abs(r['qty']) for r in unknown), 2)
                self.assertEqual(abs(sum(r['proceeds'] for r in known + unknown)), 60)

    @rule(R.US_BASIS_04)
    def test_close_open_order_fills_keep_their_original_backing(self):
        rows = [_t('old', '2025-03-03', -1, 30, 'O'),
                _t('first', '2025-04-01', 1, -20, 'C;O'),
                _t('rest', '2025-04-01', 2, -40, 'C;O')]
        result = _run(rows)
        self.assertEqual(result['inventory'][0]['qty'], 2)
        self.assertFalse(any(r.get('tainted') for r in result['transactions']))
        empty = _run(rows[1:])
        self.assertEqual(empty['inventory'], [])
        self.assertEqual(sum(abs(r['qty']) for r in empty['transactions'] if r.get('tainted')), 3)

    @rule(R.US_BASIS_04)
    def test_another_accounts_position_never_backs_an_unbacked_close(self):
        rows = [_t('other', '2025-03-03', 2, -30, 'O', account='n'),
                _t('unknown', '2025-04-01', -2, 40, 'C')]
        for pooled in (False, True):
            with self.subTest(pooled=pooled):
                result = _run(rows, pooled)
                self.assertEqual(sum(r['qty'] for r in result['inventory']), 2)
                self.assertEqual(sum(r['total_cost'] for r in result['inventory']), 30)
                self.assertTrue(all(r.get('tainted') for r in result['transactions']))

    @rule(R.US_BASIS_04, R.US_WASH_01)
    def test_unbacked_close_never_replaces_another_accounts_loss_in_pooled_mode(self):
        for sign in (-1, 1):
            with self.subTest(sign=sign):
                rows = [_t('held', '2025-02-03', sign * 4, -sign * 40, 'O', account='n'),
                        _t('loss', '2025-03-20', -sign * 2,
                           10 if sign > 0 else -30, 'C', account='n'),
                        _t('unknown', '2025-04-01', sign * 2, -sign * 20, 'C')]
                result = _run(rows, pooled=True)
                loss = [r for r in result['transactions'] if r['id'] == 'loss']
                self.assertEqual(sum(r['disallowed_amount'] for r in loss), 0)
                self.assertEqual(sum(r['gain'] for r in loss), -10)
                self.assertEqual(sum(abs(r['qty']) for r in result['inventory']), 2)

    @rule(R.US_BASIS_04, R.US_BASIS_05)
    def test_close_uses_only_units_an_own_move_actually_delivered(self):
        for held in (0, 40, 100):
            with self.subTest(held=held):
                rows = ([_t('buy', '2025-01-02', held, -held * 10, 'O', account='a')]
                        if held else [])
                result = _run(rows + _move('2025-03-03', 100) + [
                    _t('close', '2025-04-01', -100, 800, 'C', account='b')])
                self.assertEqual(result['inventory'], [])
                known = [r for r in result['transactions'] if not r.get('tainted')]
                self.assertEqual(sum(r['gain'] for r in known), -held * 2)
                self.assertEqual(sum(abs(r['qty']) for r in result['transactions']
                                     if r.get('tainted')), 100 - held)

    @rule(R.US_BASIS_04, R.US_BASIS_05)
    def test_rejected_move_cannot_back_a_marked_sale(self):
        result = _run([_t('buy', '2025-01-02', 40, -400, 'O', account='a')]
            + _move('2025-03-03', 40, incoming=100)
            + [_t('close', '2025-04-01', -100, 800, 'C', account='b')])
        self.assertEqual(sum(r['qty'] for r in result['inventory']), 40)
        self.assertTrue(all(r.get('tainted') for r in result['transactions']))
        self.assertEqual(sum(abs(r['qty']) for r in result['transactions']), 100)

    @rule(R.US_BASIS_04, R.US_BASIS_05, R.US_STKDIV_06)
    def test_unaccepted_move_units_do_not_back_a_dividend_or_later_close(self):
        dividend = _t('dividend', '2025-04-03', 5, 0, account='b', type='stock_dividend',
                      ex_date='2025-03-03')
        result = _run([_t('short', '2025-02-03', -5, 60, 'O', account='b')]
            + _move('2025-03-04', 20)
            + [_t('cover', '2025-04-01', 5, -50, 'C', account='a'), dividend,
               _t('later', '2025-05-01', -5, 50, 'C', account='b')])
        self.assertEqual(result['inventory'], [])
        self.assertTrue(all(r.get('tainted') for r in result['transactions']))

    @rule(R.US_BASIS_04, R.US_BASIS_05)
    def test_single_account_transfer_view_keeps_a_long_beside_its_short(self):
        incoming = _move('2025-03-03', 10)[1]
        result = _run([_t('short', '2025-02-03', -5, 60, 'O', account='b'), incoming,
                       _t('close', '2025-04-01', 5, -50, 'C', account='b')])
        self.assertEqual(sum(r['qty'] for r in result['inventory']), 10)
        self.assertEqual(sum(r['gain'] for r in result['transactions']), 10)
        self.assertFalse(any(r.get('tainted') for r in result['transactions']))

    @rule(R.US_BASIS_04, R.US_BASIS_05, R.US_STKDIV_06)
    def test_incoming_long_remains_entitled_beside_a_partly_covered_short(self):
        from taxjson.lib.stock_dividend_cover import no_share_rows_of, presized
        for paid in ('2025-03-31', '2025-04-03'):
            with self.subTest(paid=paid):
                book = [_t('short', '2025-02-03', -5, 60, 'O', account='b'),
                    _move('2025-03-03', 2)[1],
                    _t('cover', '2025-04-01', 3, -30, 'C', account='b'),
                    _t('dividend', paid, 1, 0, account='b', type='stock_dividend',
                       ex_date='2025-03-10')]
                result = _run(book)
                self.assertEqual(sorted(r['qty'] for r in result['inventory']), [-2, 3])
                self.assertEqual(sum(r['gain'] for r in result['transactions']), 6)
                self.assertFalse(result.get('stock_dividends_after_cover'))
                self.assertEqual(no_share_rows_of(book, 'usa')[0], {})
                self.assertEqual(presized([row.to_dict() for row in book], None, 'usa')[1], [])

    @rule(R.US_BASIS_04, R.US_CORP_01)
    def test_split_changes_backing_and_context_rows_keep_their_scope(self):
        split = TaxTransaction(id='split', action='SPLIT', date='2025-03-10',
            date_settle='2025-03-10', symbol='SYN.US', quantity=2,
            account='sheltered', currency='USD')
        rows = [_t('s', '2025-03-03', -1, 30, 'O'),
                _t('c', '2025-04-01', 2, -20, 'C')]
        result = _run(rows, context=[split, _t('context-close', '2025-04-02', 5, -50, 'C', account='sheltered')])
        self.assertEqual(result['inventory'], [])
        self.assertEqual(sum(r['gain'] for r in result['transactions']), 10)
        self.assertFalse(any(r.get('tainted') for r in result['transactions']))

    @rule(R.US_BASIS_04)
    def test_pipeline_marks_missing_close_manual_without_phantom_later_basis(self):
        rows = [_t('unknown', '2025-04-01', 2, -20, 'C'),
                _t('open', '2025-05-01', 2, -24, 'O'),
                _t('close', '2025-06-02', -2, 28, 'C')]
        with contextlib.redirect_stderr(io.StringIO()):
            result = run_gains(rows, req=GainsRequest(country='usa', year=2025,
                                                     taxable=True, phantom_hint=False), unconverged='caller')
        self.assertEqual(result['summary']['total_gain'], 4)
        self.assertEqual(result['inventory'], [])
        self.assertEqual(len(result['manual_reporting_required']), 1)
