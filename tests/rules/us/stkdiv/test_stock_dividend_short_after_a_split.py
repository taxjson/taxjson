"""TJ-5477: split-adjusted shorts decide whether a dividend books shares.

Synthetic books compare the real engine, its no-share decision and the
pre-gains reader. A split preserves proceeds and changes only units;
no new tax treatment is introduced (US-CORP-01 / US-STKDIV-06).
"""
import contextlib
import io
import unittest
from dataclasses import replace

from tax_rules import rule
from taxjson.rules import ids as R
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.lib.stock_dividend_cover import no_share_rows_of, presized
from taxjson.model.transaction import TaxTransaction


def _t(i, day, q, cash=0, account='m', symbol='SYQ', **kw):
    return TaxTransaction(id=i, action='BUYSELL', date=day, date_settle=day,
                          time='10:00:00', account=account, symbol=symbol,
                          quantity=q, net_amount=cash, currency='USD',
                          price=abs(cash / q) if q else 0, **kw)


def _split(ratio, day='2025-03-10', account='m', symbol='SYQ', new='', i='split'):
    return TaxTransaction(id=i, action='SPLIT', date=day, date_settle=day,
                          time='09:30:00', account=account, symbol=symbol,
                          symbol_new=new, quantity=ratio, currency='USD')


def _div(account='m', symbol='SYQ', **kw):
    return _t('d', '2025-04-01', 10, account=account, symbol=symbol,
              type='stock_dividend', ex_date='2025-03-20', **kw)


def _run(book, pooled=False, sheltered=()):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        result = USATaxRules().compute_gains(
            list(book), sheltered_transactions=list(sheltered),
            per_account_basis=not pooled, lots_at='2025-12-31')
    result['_stderr'] = err.getvalue()
    return result


class TestStockDividendShortAfterASplit(unittest.TestCase):

    def assert_flat_gain(self, result, gain, after_cover, conserved=True):
        self.assertEqual(result['inventory'], [])
        self.assertEqual(result['lots_at'], [])
        self.assertAlmostEqual(sum(t['gain'] for t in result['transactions']), gain)
        self.assertEqual(result.get('stock_dividends_after_cover', []), after_cover)
        if conserved:
            self.assertNotIn('conservation', result['_stderr'])

    @rule(R.US_STKDIV_06, R.US_CORP_01)
    def test_partial_cover_after_forward_or_reverse_split_matches_no_split(self):
        for ratio, initial, covered, rest in ((2, 100, 100, 110), (0.5, 200, 50, 60)):
            for rename in ('', 'SYR'):
                with self.subTest(ratio=ratio, rename=rename):
                    target = rename or 'SYQ'
                    tail = [_t('c', '2025-03-25', covered, -220, symbol=target),
                            _div(symbol=target),
                            _t('final', '2025-06-02', rest, -220, symbol=target)]
                    result = _run([_t('s', '2025-03-03', -initial, 500),
                                   _split(ratio, new=rename)] + tail)
                    control = _run([_t('s', '2025-03-03', -initial * ratio, 500,
                                       symbol=target)] + tail)
                    self.assert_flat_gain(control, 60, [])
                    self.assert_flat_gain(result, 60, [])
                    self.assertNotIn('booked as no shares', result['_stderr'])

    @rule(R.US_STKDIV_06, R.US_CORP_01)
    def test_full_cover_after_forward_or_reverse_split_books_delivery_cost(self):
        for ratio, initial in ((2, 100), (0.5, 200)):
            with self.subTest(ratio=ratio):
                result = _run([_t('s', '2025-03-03', -initial, 500), _split(ratio),
                               _t('c', '2025-03-25', initial * ratio, -440),
                               _div(delivered_cost=20)])
                self.assert_flat_gain(result, 40, ['d'])
                self.assertIn(f'short {initial * ratio:g} share(s)', result['_stderr'])

    @rule(R.US_STKDIV_06, R.US_CORP_01)
    def test_split_after_entitlement_preserves_the_entitlement_units(self):
        book = [_t('s', '2025-03-03', -100, 500),
                _split(2, day='2025-03-24'),
                _t('c', '2025-03-25', 200, -440), _div(delivered_cost=20)]
        gone, near = no_share_rows_of(book, 'usa')
        self.assertEqual((gone['d']['short'], gone['d']['cover']), (100, 'c'))
        self.assertEqual(near, {})
        self.assert_flat_gain(_run(book), 40, ['d'])

    @rule(R.US_STKDIV_06, R.US_CORP_02)
    def test_rename_split_does_not_scale_existing_target_holdings(self):
        # 100 OLD owed become 200 NEW owed beside 50 NEW already owed.
        # A scalar final-symbol balance would turn 150 into 300 instead.
        for day, entitled in (('2025-03-10', 250), ('2025-03-24', 150)):
            with self.subTest(split_day=day):
                book = [_t('s', '2025-03-03', -100, 400),
                        _t('s-target', '2025-03-04', -50, 100, symbol='SYR'),
                        _split(2, day=day, new='SYR'),
                        _t('c', '2025-03-25', 250, -440, symbol='SYR'),
                        _div(symbol='SYR', delivered_cost=20)]
                self.assert_flat_gain(_run(book), 40, ['d'])
                self.assertEqual(no_share_rows_of(book, 'usa')[0]['d']['short'], entitled)

    @rule(R.US_STKDIV_06, R.US_CORP_02)
    def test_empty_source_rename_does_not_erase_targets_entitlement_history(self):
        book = [_t('s', '2025-03-03', -100, 500, symbol='SYR'),
                _split(2, day='2025-03-24', new='SYR'),
                _t('c', '2025-03-25', 100, -440, symbol='SYR'),
                _div(symbol='SYR', delivered_cost=20)]
        self.assert_flat_gain(_run(book), 40, ['d'])
        gone, _ = no_share_rows_of([t.to_dict() for t in book], 'usa')
        self.assertEqual(gone['d']['short'], 100)

    @rule(R.US_STKDIV_06, R.US_CORP_02)
    def test_zero_ratio_rename_preserves_the_short(self):
        for cover, final, gone, gain in ((50, 60, [], 60), (100, 0, ['d'], 40)):
            with self.subTest(cover=cover):
                book = [_t('s', '2025-03-03', -100, 500), _split(0, new='SYR'),
                        _t('c', '2025-03-25', cover, -220 if final else -440,
                           symbol='SYR'),
                        _div(symbol='SYR', **({} if final else {'delivered_cost': 20}))]
                if final:
                    book.append(_t('final', '2025-06-02', final, -220, symbol='SYR'))
                self.assert_flat_gain(_run(book), gain, gone)

    @rule(R.US_STKDIV_06, R.US_CORP_13)
    def test_duplicate_splits_in_raw_rows_and_pooled_accounts_apply_once(self):
        for pooled in (False, True):
            with self.subTest(pooled=pooled):
                book = [_t('s', '2025-03-03', -100, 500),
                        _split(2, account='elsewhere', new='SYQ'),
                        _split(2, day='2025-03-12', i='copy'),
                        _t('c', '2025-03-25', 200, -440), _div(delivered_cost=20)]
                raw = [t.to_dict() for t in book]
                gone, _ = no_share_rows_of(raw, 'usa', pooled=pooled)
                self.assertEqual(sorted(gone), ['d'])
                self.assertEqual(gone['d']['short'], 200)
                self.assert_flat_gain(_run(book, pooled=pooled), 40, ['d'])
                if not pooled:
                    self.assertEqual(presized(raw, None, 'usa')[1], ['d'])

    @rule(R.US_STKDIV_06, R.US_CORP_14)
    def test_each_account_uses_its_own_merger_ratio(self):
        book = [_t('s-m', '2025-03-03', -100, 500),
                _t('s-n', '2025-03-03', -100, 500, account='n'),
                _split(2, new='SYR'),
                _split(0.5, new='SYR', account='n', i='split-n'),
                _t('c-m', '2025-03-25', 200, -440, symbol='SYR'),
                _t('c-n', '2025-03-25', 50, -440, symbol='SYR', account='n'),
                replace(_div(symbol='SYR', delivered_cost=20), id='dm'),
                replace(_div(account='n', symbol='SYR', delivered_cost=20), id='dn')]
        result = _run(book)
        # The independent conservation replay does not yet mirror the
        # US engine's per-account merger ratios (TJ-5479).
        self.assert_flat_gain(result, 80, ['dm', 'dn'], conserved=False)
        raw = [t.to_dict() for t in book]
        gone, _ = no_share_rows_of(raw, 'usa')
        self.assertEqual({i: f['short'] for i, f in gone.items()}, {'dm': 200, 'dn': 50})

    @rule(R.US_STKDIV_06, R.US_DATE_13)
    def test_same_time_split_precedes_cover_but_later_clock_does_not(self):
        for clock, gone in (('10:00:00', []), ('11:00:00', ['d'])):
            with self.subTest(clock=clock):
                # Input deliberately lists the cover before the split.
                book = [_t('s', '2025-03-03', -100, 500),
                        _t('c', '2025-03-25', 100, -220),
                        replace(_split(2, day='2025-03-25'), time=clock), _div()]
                result = _run(book)
                self.assertEqual(result.get('stock_dividends_after_cover', []), gone)
                raw = [t.to_dict() for t in book]
                self.assertEqual(sorted(no_share_rows_of(raw, 'usa')[0]), gone)

    @rule(R.US_STKDIV_06)
    @rule(R.CA_STKDIV_02)
    def test_country_and_account_boundaries_remain_separate(self):
        partial = [_t('s', '2025-03-03', -100, 500), _split(2),
                   _t('c', '2025-03-25', 100, -220), _div()]
        full = [_t('s', '2025-03-03', -200, 500), _split(0.5),
                _t('c', '2025-03-25', 100, -440), _div()]
        for country in ('usa', 'canada'):
            with self.subTest(country=country):
                self.assertEqual(no_share_rows_of(partial, country)[0], {})
                self.assertEqual(sorted(no_share_rows_of(full, country)[0]), ['d'])
                self.assertEqual(no_share_rows_of(full, country, registered=True), ({}, {}))
        other = full[:-1] + [_div(account='n')]
        self.assertEqual(no_share_rows_of(other, 'usa')[0], {})
        self.assertEqual(sorted(no_share_rows_of(other, 'usa', pooled=True)[0]), ['d'])


if __name__ == '__main__':
    unittest.main()
