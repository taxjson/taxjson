"""TJ-5480: security-wide splits have one scope in every US pass."""
import contextlib
import io
import unittest
from dataclasses import replace

from tax_rules import rule
from taxjson.rules import ids as R
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.model.transaction import TaxTransaction


def _trade(i, day, qty, cash, account='margin', symbol='SYN', **kw):
    return TaxTransaction(id=i, action='BUYSELL', date=day, date_settle=day,
                          time='10:00:00', account=account, symbol=symbol,
                          quantity=qty, net_amount=cash, currency='USD',
                          price=abs(cash / qty) if qty else 0, **kw)


def _split(ratio=2, account='sheltered', new=''):
    return TaxTransaction(id='split-' + account, action='SPLIT', date='2025-03-10',
                          date_settle='2025-03-10', time='09:30:00', account=account,
                          symbol='SYN', symbol_new=new, quantity=ratio, currency='USD')


def _run(rows, context=(), scope='sheltered', pooled=False):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        result = USATaxRules().compute_gains(
            rows, **{scope + '_transactions': list(context)},
            per_account_basis=not pooled, lots_at='2025-12-31')
    return result, err.getvalue()


class TestContextSplitScope(unittest.TestCase):
    @rule(R.US_CORP_01, R.US_CORP_13)
    def test_forward_reverse_and_rename_context_match_taxable_source(self):
        for ratio in (2, 0.5):
            for new in ('', 'NEW'):
                for scope in ('sheltered', 'affiliated'):
                    for pooled in (False, True):
                        with self.subTest(ratio=ratio, new=new, scope=scope, pooled=pooled):
                            rows = [_trade('s', '2025-03-03', -100, 500),
                                    _trade('c', '2025-03-25', 100 * ratio, -440,
                                           symbol=new or 'SYN')]
                            split = _split(ratio, new=new)
                            actual, err = _run(rows, [split], scope, pooled)
                            control, _ = _run(rows + [replace(split, account='margin')],
                                              pooled=pooled)
                            self.assertEqual(actual['inventory'], [])
                            self.assertEqual(actual['lots_at'], [])
                            self.assertEqual(actual['summary'], control['summary'])
                            self.assertEqual(sum(t['gain'] for t in actual['transactions']), 60)
                            self.assertNotIn('conservation', err)

    @rule(R.US_CORP_01, R.US_CORP_13, R.US_STKDIV_06)
    def test_stock_dividend_classifier_uses_context_split(self):
        rows = [_trade('s', '2025-03-03', -100, 500),
                _trade('c', '2025-03-25', 100, -220),
                _trade('d', '2025-04-01', 10, 0, type='stock_dividend',
                       ex_date='2025-03-20'),
                _trade('f', '2025-06-02', 110, -220)]
        actual, err = _run(rows, [_split()])
        self.assertEqual(actual['inventory'], [])
        self.assertEqual(sum(t['gain'] for t in actual['transactions']), 60)
        self.assertNotIn('stock_dividends_after_cover', actual)
        self.assertNotIn('conservation', err)

    @rule(R.US_CORP_13, R.US_WASH_02)
    def test_duplicate_split_and_sheltered_trades_do_not_enter_taxable_book(self):
        rows = [_trade('b', '2025-03-03', 100, -500), _split(account='margin'),
                _trade('s', '2025-03-25', -200, 440)]
        context = [_split(), _trade('r', '2025-03-26', 200, -400, account='sheltered'),
                   _trade('unrelated', '2025-04-01', 10, -900, account='sheltered', symbol='ELSE')]
        result, err = _run(rows, context)
        self.assertEqual(result['inventory'], [])
        self.assertEqual(sum(t['gain'] for t in result['transactions']), 0)
        self.assertNotIn('conservation', err)

    @rule(R.US_CORP_14)
    def test_taxable_ratio_wins_for_its_account_when_context_ratio_differs(self):
        rows = [_trade('s', '2025-03-03', -100, 500),
                _split(2, account='margin', new='NEW'),
                _trade('c', '2025-03-25', 200, -440, symbol='NEW')]
        result, _ = _run(rows, [_split(0.5, new='NEW')])
        self.assertEqual(result['inventory'], [])
        self.assertEqual(sum(t['gain'] for t in result['transactions']), 60)
