"""TJ-3450: §1233 looks across taxable accounts and limits affected units."""
import contextlib
import io
import unittest

from tax_rules import rule
from tax_rules.dual import tx
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.lib.corp_actions import CorporateAction, resolve_event
from taxjson.lib.row_types import LOT_MOVE_TYPE
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R


def _trade(day, q, cash, account, symbol='SYN.US'):
    return tx('BUYSELL', day, symbol, q, cash, account=account)


def _move(day, qty, source, destination, symbol='SYN.US'):
    description = f'own-account move #1: {source} -> {destination} (synthetic)'
    return [tx('TRANSFER', day, symbol, q, 0, account=account,
               type=LOT_MOVE_TYPE, description=description)
            for q, account in ((-qty, source), (qty, destination))]


def _run(rows, wash=False, **kw):
    with contextlib.redirect_stderr(io.StringIO()):
        return USATaxRules().compute_gains(rows, per_account_basis=True,
            detect_wash_sales=wash, lots_at='2026-12-31', **kw)


def _terms(result, account, direction=None):
    out = {}
    for row in result['transactions']:
        if row.get('account') == account and row.get('qty') and (
                direction is None or row.get('direction') == direction):
            out[row['term']] = out.get(row['term'], 0) + abs(row['qty'])
    return out


class TestShortSaleTaxpayerHoldingPeriod(unittest.TestCase):
    @rule(R.US_BASIS_05, R.US_HOLD_01)
    def test_young_holding_elsewhere_reterms_only_that_quantity_of_delivered_gain(self):
        rows = [_trade('2023-06-01', 5, 50, 'old'),
                _trade('2024-12-02', 2, 20, 'young'),
                _trade('2025-01-03', -5, 60, 'short')]
        result = _run(rows + _move('2025-03-03', 5, 'old', 'short'))
        self.assertEqual(_terms(result, 'short'), {'SHORT_TERM': 2, 'LONG_TERM': 3})
        self.assertEqual(sum(r['gain'] for r in result['transactions']), 10)

    @rule(R.US_BASIS_05, R.US_HOLD_01)
    def test_old_holding_elsewhere_reterms_only_that_quantity_of_cash_cover_loss(self):
        result = _run([_trade('2023-06-01', 2, 20, 'old'),
                       _trade('2025-01-03', -5, 50, 'short'),
                       _trade('2025-03-03', 5, 60, 'short')])
        self.assertEqual(_terms(result, 'short'), {'LONG_TERM': 2, 'SHORT_TERM': 3})
        self.assertEqual(sum(r['gain'] for r in result['transactions']), -10)

    @rule(R.US_BASIS_05, R.US_HOLD_01)
    def test_cover_restarts_only_earliest_affected_long_units(self):
        result = _run([_trade('2024-12-02', 5, 50, 'long'),
                       _trade('2025-01-03', -2, 24, 'short'),
                       _trade('2026-03-03', 2, 20, 'short'),
                       _trade('2026-05-04', -5, 60, 'long')])
        self.assertEqual(_terms(result, 'long'), {'SHORT_TERM': 2, 'LONG_TERM': 3})
        self.assertEqual(sum(r['gain'] for r in result['transactions']), 14)

    @rule(R.US_BASIS_05, R.US_HOLD_01)
    def test_disposal_before_short_close_starts_its_holding_period_on_disposal(self):
        result = _run([_trade('2024-12-02', 5, 50, 'long'),
                       _trade('2025-01-03', -2, 24, 'short'),
                       _trade('2026-02-02', -5, 60, 'long'),
                       _trade('2026-03-03', 2, 20, 'short')])
        self.assertEqual(_terms(result, 'long'), {'SHORT_TERM': 2, 'LONG_TERM': 3})

    @rule(R.US_BASIS_05, R.US_HOLD_01)
    def test_partial_covers_use_the_old_quantity_once(self):
        result = _run([_trade('2023-06-01', 3, 30, 'old'),
                       _trade('2025-01-03', -5, 50, 'short'),
                       _trade('2025-03-03', 2, 24, 'short'),
                       _trade('2025-04-03', 3, 36, 'short')])
        self.assertEqual(_terms(result, 'short'), {'LONG_TERM': 3, 'SHORT_TERM': 2})

    @rule(R.US_BASIS_05, R.US_HOLD_01, R.US_CORP_01)
    def test_acquisition_while_short_open_follows_move_and_split_rename(self):
        rows = [_trade('2025-01-03', -2, 24, 'short'),
                _trade('2025-02-03', 5, 50, 'long')]
        rows += _move('2025-03-03', 5, 'long', 'moved')
        rows += [tx('SPLIT', '2025-04-03', 'SYN.US', 2, 0,
                    symbol_new='NEW.US', account='short'),
                 _trade('2026-03-03', 4, 20, 'short', 'NEW.US'),
                 _trade('2026-05-04', -10, 60, 'moved', 'NEW.US')]
        result = _run(rows)
        self.assertEqual(_terms(result, 'moved'), {'SHORT_TERM': 4, 'LONG_TERM': 6})
        self.assertEqual(sum(r['gain'] for r in result['transactions']), 14)

    @rule(R.US_BASIS_05, R.US_HOLD_01)
    def test_sheltered_and_affiliated_holdings_do_not_change_taxable_term(self):
        for context in ('sheltered_transactions', 'affiliated_transactions'):
            with self.subTest(context=context):
                rows = [_trade('2023-06-01', 5, 50, 'old'),
                        _trade('2025-01-03', -5, 60, 'short')]
                result = _run(rows + _move('2025-03-03', 5, 'old', 'short'),
                    **{context: [_trade('2024-12-02', 2, 20, 'other')]})
                self.assertEqual(_terms(result, 'short'), {'LONG_TERM': 5})

    @rule(R.US_BASIS_05, R.US_HOLD_01, R.US_WASH_03)
    def test_later_wash_tacking_cannot_undo_the_statutory_restart(self):
        result = _run([_trade('2023-06-01', 2, 40, 'old'),
                       _trade('2025-01-03', -2, 24, 'short'),
                       _trade('2025-02-20', 2, 20, 'new'),
                       _trade('2025-03-03', 2, 20, 'short'),
                       _trade('2025-03-10', -2, 30, 'old'),
                       _trade('2026-02-02', -2, 30, 'new')], wash=True)
        self.assertEqual(_terms(result, 'new'), {'SHORT_TERM': 2})
        later, = [r for r in result['transactions'] if r['account'] == 'new']
        self.assertEqual(later['holding_period_reset'], '2025-03-03')
        self.assertEqual(later['gain'], 0)

    @rule(R.US_BASIS_05, R.US_HOLD_01, R.US_WASH_22)
    def test_wash_retroactive_add_reterms_a_cover_when_gain_becomes_loss(self):
        rows = [_trade('2023-06-01', 2, 60, 'old'),
                _trade('2025-01-03', -2, 24, 'short'),
                _trade('2025-02-20', 2, 20, 'new')]
        rows += _move('2025-03-03', 2, 'new', 'short')
        rows += [_trade('2025-03-10', -2, 20, 'old')]
        result = _run(rows, wash=True)
        cover, = [r for r in result['transactions'] if r.get('direction') == 'SHORT']
        self.assertEqual((cover['gain'], cover['term']), (-36, 'LONG_TERM'))

    @rule(R.US_BASIS_05, R.US_HOLD_01)
    def test_overlapping_shorts_and_partial_disposal_reset_only_reserved_units(self):
        result = _run([_trade('2024-12-02', 5, 50, 'long'),
                       _trade('2025-01-03', -2, 24, 'first'),
                       _trade('2025-02-03', -3, 36, 'second'),
                       _trade('2026-02-02', -1, 12, 'long'),
                       _trade('2026-03-03', 2, 20, 'first'),
                       _trade('2026-04-03', 3, 30, 'second'),
                       _trade('2026-05-04', -4, 48, 'long')])
        self.assertEqual(_terms(result, 'long'), {'SHORT_TERM': 3, 'LONG_TERM': 2})
        later = [r for r in result['transactions'] if r['account'] == 'long'
                 and r['date'] == '2026-05-04' and r['term'] == 'SHORT_TERM']
        self.assertEqual({r['holding_period_reset'] for r in later}, {'2026-04-03'})
        self.assertEqual(sum(r['gain'] for r in result['transactions']), 20)

    @rule(R.US_BASIS_05, R.US_HOLD_01, R.US_CORP_05)
    def test_tax_deferred_exchange_carries_pending_holding_period_to_new_shares(self):
        event = CorporateAction(date='2025-04-03', time='09:30:00',
            action_type='merger', source_symbol='SYN.US', source_isin='',
            target_symbol='NEW.US', target_isin='', ratio_new=1, ratio_old=2,
            qty_disposed=4, qty_received=2, fmv=0, currency='USD',
            target_currency='USD', account='long', event_id='exchange')
        with contextlib.redirect_stderr(io.StringIO()):
            converted = resolve_event(event, 'reorg_368_boot', country='usa',
                hints={'cash_boot': 0, 'fmv_per_share': 20})
        rows = [_trade('2024-12-02', 4, 40, 'long'),
                _trade('2025-01-03', -2, 24, 'short')]
        rows += [TaxTransaction(**row) for row in converted]
        rows += [_trade('2026-03-03', 2, 20, 'short'),
                 _trade('2026-05-04', -2, 50, 'long', 'NEW.US')]
        result = _run(rows)
        self.assertEqual(_terms(result, 'long'), {'SHORT_TERM': 1, 'LONG_TERM': 1})
        self.assertEqual(sum(r['gain'] for r in result['transactions']), 14)
