"""A fraction a fractional-delivery broker (IB) delivers is kept with its
whole cost, however small (TJ-5537).

A fraction under 0.01 share on whole shares was taken for the broker's
rounding residue and dropped with its cost: a merger delivering 100.005
new shares booked 100, the cost of the 0.005 vanished, and a sale of the
100.005 left a short of 0.005 with nothing said. Only a later
cross-listing journal that moves fewer shares on tells the residue (IB
journals 100 of a delivered 100.0026 to the final listing), in the
statement of the merger or another of the account's: then the delivery
is read as before, a fraction under 0.01 snapped to cash in lieu and any
other kept. A small fraction with no such journal is kept as delivered,
and said once.

Every fixture is SYNTHETIC (tickers ZZO / ZZN / ZZJ, account U1234567).
"""
import contextlib
import io
import unittest

from tax_rules import rule
from taxjson.rules import ids as R


def _event(**kw):
    from taxjson.lib.corp_actions import CorporateAction
    d = dict(date='2025-06-16', time='10:00:00', action_type='merger',
             source_symbol='ZZO.TO', source_isin='CA0000000091',
             target_symbol='ZZN.TO', target_isin='CA0000000092',
             ratio_new=100.005, ratio_old=100, qty_disposed=100.0,
             qty_received=100.005, fmv=200.01, target_fmv=200.01,
             currency='CAD', target_currency='CAD', account='margin',
             fractional_delivery=True)
    d.update(kw)
    return CorporateAction(**d)


def _resolve(ev, election='taxable_disposition'):
    from taxjson.lib.corp_actions import resolve_event
    from taxjson.lib.once import forget_all
    forget_all()
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rows = resolve_event(ev, election, country='canada', hints={})
    return rows, err.getvalue()


def _gains(rows):
    from taxjson.engine.ca.taxrules import CanadaTaxRules
    from taxjson.model.transaction import TaxTransaction
    book = [TaxTransaction(action='BUYSELL', date='2023-01-10',
                           time='10:00:00', date_settle='2023-01-10',
                           symbol='ZZO.TO', quantity=100.0, price=1.0,
                           net_amount=100.0, currency='CAD',
                           account='margin')]
    book += [TaxTransaction(**r) for r in rows]
    book.append(TaxTransaction(action='BUYSELL', date='2025-07-03',
                               time='10:00:00', date_settle='2025-07-03',
                               symbol='ZZN.TO', quantity=-100.005,
                               price=3.0, net_amount=300.015,
                               currency='CAD', account='margin'))
    with contextlib.redirect_stderr(io.StringIO()), \
            contextlib.redirect_stdout(io.StringIO()):
        return CanadaTaxRules().compute_gains(book)


@rule(R.CA_CORP_03)
class DeliveredFractionUnderAHundredthIsKept(unittest.TestCase):
    """The audit's case: 100 old shares, 100.005 new delivered (IB), the
    exchange taxable at 200.01, and all 100.005 sold later for 300.015."""

    def test_the_buy_holds_every_delivered_share_at_its_whole_value(self):
        rows, _err = _resolve(_event())
        buy = next(r for r in rows if r['action'] == 'BUYSELL'
                   and r['quantity'] > 0)
        self.assertAlmostEqual(buy['quantity'], 100.005, places=9)
        self.assertAlmostEqual(buy['net_amount'], 200.01, places=6)
        self.assertNotIn('cash-in-lieu', buy['description'])
        self.assertNotIn('corp_cash', rows[0])

    def test_the_sale_of_every_share_leaves_no_short_and_its_full_cost(self):
        res = _gains(_resolve(_event())[0])
        sale = next(t for t in res['transactions']
                    if t['symbol'] == 'ZZN.TO')
        self.assertAlmostEqual(sale['qty'], 100.005, places=6)
        self.assertAlmostEqual(sale['cost'], 200.01, places=2)
        self.assertAlmostEqual(sale['gain'], 100.005, places=2)
        left = [i for i in res['inventory'] if i['symbol'] == 'ZZN.TO'
                and abs(i['qty']) > 1e-9]
        self.assertEqual(left, [])

    def test_a_small_fraction_kept_with_no_journal_is_said_once(self):
        ev = _event()
        _rows, err = _resolve(ev)
        self.assertIn(ev.event_id, err)
        self.assertIn('100.005 ZZN.TO', err)
        self.assertIn('kept as delivered', err)
        self.assertEqual(err.count('kept as delivered'), 1)

    def test_a_fraction_of_a_hundredth_or_more_is_kept_and_not_said(self):
        rows, err = _resolve(_event(qty_received=100.5, ratio_new=100.5,
                                    target_fmv=201.0))
        buy = next(r for r in rows if r['action'] == 'BUYSELL'
                   and r['quantity'] > 0)
        self.assertAlmostEqual(buy['quantity'], 100.5, places=9)
        self.assertNotIn('kept as delivered', err)

    def test_whole_shares_with_float_noise_are_whole(self):
        rows, err = _resolve(_event(qty_received=99.99999998))
        buy = next(r for r in rows if r['action'] == 'BUYSELL'
                   and r['quantity'] > 0)
        self.assertEqual(buy['quantity'], 100.0)
        self.assertAlmostEqual(buy['net_amount'], 200.01, places=6)
        self.assertNotIn('kept as delivered', err)

    def test_a_broker_of_whole_shares_still_pays_the_fraction_in_cash(self):
        # No fractional_delivery: the broker's semantics are unknown and
        # the fraction is snapped to cash in lieu, as before.
        rows, _err = _resolve(_event(fractional_delivery=False))
        buy = next(r for r in rows if r['action'] == 'BUYSELL'
                   and r['quantity'] > 0)
        self.assertEqual(buy['quantity'], 100.0)
        self.assertIn('cash-in-lieu', buy['description'])


@rule(R.CA_CORP_03)
class AJournalThatMovedFewerSharesLeavesTheResidue(unittest.TestCase):
    """IB's cross-listing chain: the merger delivers 100.005 ZZN on its
    intermediate listing and the journal moves 100 to the final one."""

    def _collapsed(self, moved, delivered=100.005):
        from taxjson.lib.corp_actions import (
            CorporateAction, _collapse_cross_listing_chains)
        merger = _event(target_symbol='ZZJ.CAD', target_isin='US0000000093',
                        qty_received=delivered, ratio_new=delivered)
        journal = CorporateAction(
            date='2025-06-16', time='10:01:00', action_type='merger',
            source_symbol='ZZJ.CAD', source_isin='US0000000093',
            target_symbol='ZZJ.US', target_isin='US0000000093',
            ratio_new=1, ratio_old=1, qty_disposed=moved, qty_received=moved,
            fmv=200.0, currency='CAD', target_currency='USD',
            account='margin', fractional_delivery=True)
        out = _collapse_cross_listing_chains([merger, journal])
        self.assertEqual(len(out), 1)
        return out[0]

    def test_the_collapsed_event_records_what_the_journal_moved(self):
        self.assertAlmostEqual(self._collapsed(100.0).journal_qty, 100.0)
        # A journal of every delivered share leaves nothing behind.
        self.assertEqual(self._collapsed(100.005).journal_qty, 0.0)

    def test_the_buy_lands_on_what_the_journal_moved(self):
        rows, err = _resolve(self._collapsed(100.0))
        buy = next(r for r in rows if r['action'] == 'BUYSELL'
                   and r['quantity'] > 0)
        self.assertEqual(buy['symbol'], 'ZZJ.US')
        self.assertAlmostEqual(buy['quantity'], 100.0, places=9)
        # Its share of the value; the residue's share is its cash.
        self.assertAlmostEqual(buy['net_amount'], 200.01 * 100 / 100.005,
                               places=6)
        self.assertIn('cash-in-lieu for 0.005', buy['description'])
        self.assertNotIn('kept as delivered', err)

    def test_a_journal_of_every_share_keeps_the_fraction(self):
        rows, _err = _resolve(self._collapsed(100.005))
        buy = next(r for r in rows if r['action'] == 'BUYSELL'
                   and r['quantity'] > 0)
        self.assertAlmostEqual(buy['quantity'], 100.005, places=9)
        self.assertAlmostEqual(buy['net_amount'], 200.01, places=6)

    def test_a_residue_of_a_hundredth_or_more_is_kept_as_before(self):
        # 120 of a delivered 120.5 moved: all 120.5 land, at the whole
        # value, as they did before TJ-5537 (IB's cash-in-lieu row of
        # the 0.5 is its sale).
        rows, err = _resolve(self._collapsed(120.0, delivered=120.5))
        buy = next(r for r in rows if r['action'] == 'BUYSELL'
                   and r['quantity'] > 0)
        self.assertAlmostEqual(buy['quantity'], 120.5, places=9)
        self.assertAlmostEqual(buy['net_amount'], 200.01, places=6)
        self.assertNotIn('cash-in-lieu', buy['description'])
        self.assertNotIn('kept as delivered', err)

    def test_two_broker_accounts_land_their_own_journals(self):
        # One copy journaled 100 of 100.005, the other journaled nothing
        # (its 50.25 delivered on the final listing): 150.25 land.
        import dataclasses
        from taxjson.lib.corp_actions import combine_broker_copies
        a = dataclasses.replace(self._collapsed(100.0),
                                broker_account='99900099')
        b = dataclasses.replace(a, qty_received=50.25, qty_disposed=50.0,
                                fmv=100.0, target_fmv=100.0, journal_qty=0.0,
                                broker_account='99900009')
        with contextlib.redirect_stderr(io.StringIO()):
            out = combine_broker_copies([a, b])
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0].qty_received, 150.255)
        self.assertAlmostEqual(out[0].journal_qty, 150.25)


@rule(R.CA_CORP_03)
class AJournalReadsTheDeliveryAsBefore(unittest.TestCase):
    """End to end: a journal that moved fewer shares on, of the merger's
    statement or the next one's, leaves the books as before TJ-5537."""

    def setUp(self):
        from _support import ca_ib_journal_chain as J
        self.J = J

    def test_half_a_share_sold_as_cash_in_lieu_with_the_listings_joined(self):
        # 120.5 delivered, 120 journaled, IB's cash in lieu of the 0.5
        # for 128.00 CAD, the 120 sold at 200.00 USD; the two listings
        # one symbol in ticker.map.
        J = self.J
        cil = [('CAD', 'ZZJ.CAD(US0000000093) Cash in Lieu of Fractional '
                'Shares (ZZJ.CAD, ZZJ GOLD INC, US0000000093)',
                '2025-10-27, 20:25:00', -0.5, 128.0, -128.0)]
        body = J.statement(
            [('CAD', 'ZZO', '2025-01-10', 1928, 10.0),
             ('USD', 'ZZJ', '2025-11-20', -120, 200.0)],
            J.merger(1928, 120.5, 31000.0) + J.journal(120, 22700.0) + cil)
        gain, held = J.elected_books({'ib.csv': body},
                                     'GLOBAL ZZJ.CAD.TO ZZJ.US\n')
        self.assertAlmostEqual(gain, 11720.00 - 0.63 + 1528.63, places=2)
        self.assertEqual(held, {})

    def test_a_journal_in_the_next_statement_leaves_no_residue(self):
        # The merger on 2025-12-30 (100.0026 delivered), the journal of
        # 100 on 2026-01-02 in the 2026 statement, the 100 sold.
        J = self.J
        books = {
            'ib2025.csv': J.statement(
                [('CAD', 'ZZO', '2025-01-10', 1600.0416, 10.0)],
                J.merger(1600.0416, 100.0026, 25840.67,
                         when='2025-12-30, 20:25:00')),
            'ib2026.csv': J.statement(
                [('USD', 'ZZJ', '2026-03-20', -100, 200.0)],
                J.journal(100, 19000.0, when='2026-01-02, 20:25:00'),
                period='January 1, 2026 - December 31, 2026')}
        gain, held = J.elected_books(books, year=2026)
        self.assertAlmostEqual(gain, -190.00 + 1350.00, places=2)
        self.assertEqual(held, {})


if __name__ == '__main__':
    unittest.main()
