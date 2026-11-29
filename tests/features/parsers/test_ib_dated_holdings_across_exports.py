"""TJ-5200: only reconciled, snapshot-backed account history places income."""
import unittest

from _support.ib_statement_books import A1, A2, _booked, _stmt
from _support.ib_statement_rows import CA_H, DIV_H, TRADES_H, _trade
from taxjson.lib.brokerages.ib_extractor import _listing_replay, _split_known_ext
from taxjson.parsers.toolbox.ib_holdings import StatementHoldings, holding_dates


_OP = ("Open Positions,Header,DataDiscriminator,Asset Category,Currency,"
       "Symbol,Quantity,Mult,Cost Price,Cost Basis,Close Price,Value,"
       "Unrealized P/L,Code\n")


def _position(currency, quantity):
    return (f"Open Positions,Data,Summary,Stocks,{currency},SYN,{quantity},1,"
            f"10,{quantity * 10},10,{quantity * 10},0,\n")


def _files():
    buy = _trade("SYN", "2025-01-02, 10:00:00", 5, 10, -50)
    later = (_trade("SYN", "2025-02-03, 10:00:00", 5, 10, -50, cur="CAD")
             + _trade("SYN", "2025-02-20, 10:00:00", -5, 10, 50, cur="CAD", code="C"))
    income = ('Dividends,Data,USD,2025-01-10,"SYN(CA9990000001) '
              'Return of Capital USD 1 per Share",5\n')
    return {
        "opening.csv": _stmt("December 31, 2024", "December 31, 2024", _OP),
        "buys.csv": _stmt("January 1, 2025", "December 31, 2025", TRADES_H, buy),
        "later.csv": _stmt("January 1, 2025", "December 31, 2025", TRADES_H, later),
        "closing.csv": _stmt("January 1, 2025", "December 31, 2025", _OP, _position("USD", 5)),
        "income.csv": _stmt("January 1, 2025", "December 31, 2025", DIV_H, income),
    }


def _identified_fill(q, day, ident, *, currency='USD', code='O'):
    header = TRADES_H.rstrip('\n') + ',IB Execution ID\n'
    row = _trade('SYN', day + ', 10:00:00', q, 10, -q * 10,
                 cur=currency, code=code).rstrip('\n') + f',{ident}\n'
    return _stmt('January 1, 2025', 'December 31, 2025', header, row)


class TestDatedHoldingsAcrossExports(unittest.TestCase):
    def _unproved(self, files):
        rows, said = _booked(files)
        roc, = [row for row in rows if row['action'] == 'ADJUST']
        self.assertEqual(roc['symbol'], 'SYN.TO')
        self.assertIn('may have held', said)

    def test_bracketed_history_places_the_payment_without_an_undated_warning(self):
        rows, said = _booked(_files())
        roc, = [row for row in rows if row["action"] == "ADJUST"]
        self.assertEqual(roc["symbol"], "SYN.US")
        self.assertNotIn("may have held", said)
        self.assertNotIn("undated listing", said)

    def test_overlapping_trade_exports_do_not_double_the_replay(self):
        files = _files()
        files["buys-copy.csv"] = files["buys.csv"]
        rows, said = _booked(dict(reversed(list(files.items()))))
        roc, = [row for row in rows if row["action"] == "ADJUST"]
        self.assertEqual(roc["symbol"], "SYN.US")
        self.assertNotIn("may have held", said)

    def test_both_snapshots_are_required(self):
        for missing in ('opening.csv', 'closing.csv'):
            with self.subTest(missing=missing):
                files = _files()
                del files[missing]
                self._unproved(files)

    def test_an_income_only_period_cannot_fill_a_gap_in_activity(self):
        files = _files()
        for name in ('buys.csv', 'later.csv'):
            files[name] = files[name].replace('January 1, 2025', 'January 2, 2025')
        self._unproved(files)

    def test_missing_activity_or_conflicting_snapshots_prevents_narrowing(self):
        for conflict in (False, True):
            with self.subTest(conflict=conflict):
                files = _files()
                wrong = files['closing.csv'].replace(_position('USD', 5),
                                                      _position('USD', 6))
                files['conflict.csv' if conflict else 'closing.csv'] = wrong
                self._unproved(files)

    def test_skipped_snapshot_rows_never_prove_a_listing_absent(self):
        for row in (_position('CAD', 5).replace(',5,1,', ',invalid,1,'),
                    _position('CAD', 5).replace(',Summary,', ',Lot,')):
            with self.subTest(row=row):
                files = _files()
                files['closing.csv'] += row
                self._unproved(files)

    def test_snapshots_never_borrow_another_broker_accounts_holdings(self):
        files = _files()
        for name in ('opening.csv', 'closing.csv'):
            files[name] = files[name].replace(A1, A2)
        self._unproved(files)

    def test_unknown_income_account_cannot_borrow_an_identified_accounts_proof(self):
        files = _files()
        files['income.csv'] = files['income.csv'].replace(
            f'Account Information,Data,Account,{A1}\n', '')
        self._unproved(files)

    def test_older_units_held_through_the_payment_prevent_a_silent_rebind(self):
        files = _files()
        for name in ('opening.csv', 'closing.csv'):
            files[name] += _position('CAD', 5)
        rows, said = _booked(files)
        roc, = [row for row in rows if row['action'] == 'ADJUST']
        self.assertEqual(roc['symbol'], 'SYN.TO')
        self.assertIn('held more than one listing', said)

    def test_same_file_fill_multiplicity_is_retained_across_overlap(self):
        files = _files()
        files['buys.csv'] += _trade('SYN', '2025-01-02, 10:00:00', 5, 10, -50)
        files['buys-copy.csv'] = files['buys.csv']
        files['closing.csv'] = files['closing.csv'].replace(
            _position('USD', 5), _position('USD', 10))
        rows, said = _booked(files)
        roc, = [row for row in rows if row['action'] == 'ADJUST']
        self.assertEqual(roc['symbol'], 'SYN.US')
        self.assertNotIn('may have held', said)

    def test_distinct_execution_ids_are_retained_and_copies_deduplicated(self):
        files = _files()
        files['buys.csv'] = _identified_fill(5, '2025-01-02', 'SYN-A')
        files['other-buy.csv'] = _identified_fill(5, '2025-01-02', 'SYN-B')
        files['copy.csv'] = files['buys.csv']
        files['closing.csv'] = files['closing.csv'].replace(
            _position('USD', 5), _position('USD', 10))
        rows, said = _booked(files)
        roc, = [row for row in rows if row['action'] == 'ADJUST']
        self.assertEqual(roc['symbol'], 'SYN.US')
        self.assertNotIn('may have held', said)

    def test_opposing_identified_fills_cannot_hide_a_held_listing(self):
        files = _files()
        files['opening.csv'] += _position('CAD', 5)
        files['closing.csv'] += _position('CAD', 5)
        for number in (1, 2):
            files[f'short-{number}.csv'] = _identified_fill(
                -5, '2025-01-05', f'SYN-S{number}', currency='CAD')
            files[f'cover-{number}.csv'] = _identified_fill(
                5, '2025-02-05', f'SYN-C{number}', currency='CAD', code='C')
        rows, said = _booked(files)
        roc, = [row for row in rows if row['action'] == 'ADJUST']
        self.assertEqual(roc['symbol'], 'SYN.TO')
        self.assertIn('held more than one listing', said)

    def test_a_split_uses_the_existing_quantity_replay(self):
        files = _files()
        files['buys.csv'] += (CA_H + 'Corporate Actions,Data,Stocks,USD,2025-01-05,'
                              '"2025-01-05, 20:25:00","SYN(CA9990000001) '
                              'Split 2 for 1 (SYN, SYN CORP, CA9990000001)",5,0,0,0,\n')
        files['closing.csv'] = files['closing.csv'].replace(
            _position('USD', 5), _position('USD', 10))
        rows, said = _booked(files)
        roc, = [row for row in rows if row['action'] == 'ADJUST']
        self.assertEqual(roc['symbol'], 'SYN.US')
        self.assertNotIn('may have held', said)


class TestNormalizedDatedEvents(unittest.TestCase):
    def test_rename_chain_and_transfers_reconcile_both_tickers_snapshots(self):
        opening = StatementHoldings('synthetic', '2024-12-31', '2024-12-31', [],
                                    {'OLD.US': 5}, False)
        events = [dict(action='SPLIT', symbol='OLD.US', symbol_new='SYN.US',
                       date='2025-01-02', quantity=2),
                  dict(action='TRANSFER', symbol='SYN.TO', date='2025-02-03', quantity=5),
                  dict(action='TRANSFER', symbol='SYN.TO', date='2025-02-04', quantity=-5)]
        closing = StatementHoldings('synthetic', '2025-01-01', '2025-12-31', events,
                                    {'SYN.US': 10}, True)
        held = holding_dates([opening, closing], _listing_replay, _split_known_ext)
        self.assertEqual(held('synthetic', 'SYN', '2025-01-10'), {'US'})
        conflicting = StatementHoldings('synthetic', '2024-12-31', '2024-12-31', [],
                                        {'OLD.US': 6}, False)
        held = holding_dates([opening, closing, conflicting], _listing_replay, _split_known_ext)
        self.assertIsNone(held('synthetic', 'SYN', '2025-01-10'))

    def test_a_later_short_opening_does_not_invent_a_prior_long(self):
        opening = StatementHoldings('synthetic', '2024-12-31', '2024-12-31', [],
                                    {'SYN.US': 5}, False)
        events = [dict(action='BUYSELL', symbol='SYN.TO', date='2025-02-03',
                       quantity=-5, open_close='O')]
        closing = StatementHoldings('synthetic', '2025-01-01', '2025-12-31', events,
                                    {'SYN.US': 5, 'SYN.TO': -5}, True)
        held = holding_dates([opening, closing], _listing_replay, _split_known_ext)
        self.assertEqual(held('synthetic', 'SYN', '2025-01-10'), {'US'})


if __name__ == "__main__":
    unittest.main()
