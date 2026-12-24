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

    @rule(R.US_CORP_13)
    def test_context_copy_dated_first_applies_on_its_date(self):
        # Backlog TJ-5991: the taxable copy (03-12) was kept on its own
        # date, after a post-split purchase on 03-11, which it doubled
        # (gain 150, 20 shares left).
        rows = [_trade('b1', '2024-10-01', 40, -400), _trade('b2', '2025-03-11', 20, -100),
                replace(_split(account='margin'), date='2025-03-12', date_settle='2025-03-12'),
                _trade('s1', '2025-05-01', -100, 600)]
        context = [_trade('c1', '2024-10-01', 12, -120, account='sheltered'), _split()]
        for scope in ('sheltered', 'affiliated'):
            for pooled in (False, True):
                with self.subTest(scope=scope, pooled=pooled):
                    result, err = _run(rows, context, scope, pooled)
                    self.assertEqual(result['inventory'], [])
                    self.assertEqual(sum(t['gain'] for t in result['transactions']), 100)
                    self.assertNotIn('conservation', err)

    @rule(R.US_CORP_13)
    def test_a_chain_of_copies_is_one_event(self):
        # The context copy (03-03) is within the week of the taxable one
        # (03-07), the second account's (03-11) too, not of each other:
        # one split, as the books were always grouped (it was applied
        # twice: gain 350, 100 shares left).
        rows = [_trade('b1', '2024-10-01', 40, -400),
                replace(_split(account='margin'), id='sm', date='2025-03-07', date_settle='2025-03-07'),
                _trade('b2', '2024-10-01', 10, -100, account='cash'),
                replace(_split(account='cash'), id='sc', date='2025-03-11', date_settle='2025-03-11'),
                _trade('s1', '2025-05-01', -80, 480), _trade('s2', '2025-05-01', -20, 120, account='cash')]
        context = [_trade('c1', '2024-10-01', 12, -120, account='sheltered'),
                   replace(_split(), date='2025-03-03', date_settle='2025-03-03')]
        for pooled in (False, True):
            with self.subTest(pooled=pooled):
                result, err = _run(rows, context, 'sheltered', pooled)
                self.assertEqual(result['inventory'], [])
                self.assertEqual(sum(t['gain'] for t in result['transactions']), 100)
                self.assertNotIn('conservation', err)

    @rule(R.US_CORP_13)
    def test_old_ticker_bought_between_keeps_the_taxable_rename_date(self):
        # A rename at one ratio, the context copy first: the taxable
        # account buys the old ticker between the dates, so its own row
        # says when it was renamed there (on the context date: 10 SYN
        # stranded, the sale of 50 SYM 10 short, gain 80).
        rows = [_trade('b1', '2024-10-01', 40, -400), _trade('b2', '2025-03-11', 10, -100),
                replace(_split(1, account='margin', new='SYM'), date='2025-03-12',
                        date_settle='2025-03-12'),
                _trade('s1', '2025-05-01', -50, 600, symbol='SYM')]
        context = [_trade('c1', '2024-10-01', 12, -120, account='sheltered'), _split(1, new='SYM')]
        for pooled in (False, True):
            with self.subTest(pooled=pooled):
                result, err = _run(rows, context, 'sheltered', pooled)
                self.assertEqual(result['inventory'], [])
                self.assertEqual(sum(t['gain'] for t in result['transactions']), 100)
                self.assertNotIn('conservation', err)

    @rule(R.US_CORP_13)
    def test_old_ticker_bought_between_two_taxable_rename_rows(self):
        # The rename booked by two taxable accounts: cash on 03-10,
        # margin on 03-12; margin buys the old ticker on 03-11, so its
        # row says when it was renamed (on cash's date: 10 SYN stranded,
        # the sale of all 55 SYM 10 short, gain 90).
        rows = [_trade('b1', '2024-10-01', 40, -400), _trade('b2', '2025-03-11', 10, -100),
                replace(_split(1, account='margin', new='SYM'), date='2025-03-12',
                        date_settle='2025-03-12'),
                _trade('c1', '2024-10-01', 5, -50, account='cash'),
                _split(1, account='cash', new='SYM'),
                _trade('s1', '2025-05-01', -50, 600, symbol='SYM'),
                _trade('s2', '2025-05-01', -5, 60, account='cash', symbol='SYM')]
        for pooled in (False, True):
            with self.subTest(pooled=pooled):
                result, err = _run(rows, pooled=pooled)
                self.assertEqual(result['inventory'], [])
                self.assertEqual(sum(t['gain'] for t in result['transactions']), 110)
                self.assertNotIn('conservation', err)

    @rule(R.US_CORP_14)
    def test_taxable_ratio_wins_for_its_account_when_context_ratio_differs(self):
        rows = [_trade('s', '2025-03-03', -100, 500),
                _split(2, account='margin', new='NEW'),
                _trade('c', '2025-03-25', 200, -440, symbol='NEW')]
        result, _ = _run(rows, [_split(0.5, new='NEW')])
        self.assertEqual(result['inventory'], [])
        self.assertEqual(sum(t['gain'] for t in result['transactions']), 60)
