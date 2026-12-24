"""A SPLIT that lands on a pool holding no units when it applies scales none, and the units it
is of keep their count: the Canadian walk says so (backlog TJ-5945, TJ-5946). A Questrade
spin-off's child that never traded, its split on its other listing; a split row under a bare
symbol resolved to a listing outside a journaled pair; a hand .tt SPLIT line dated off the
split's day. The parse cannot see the books' joins (a BRW journal pair, a .tt JOURNAL line, a
ticker.map TOBASE line), so the check is the walk's: a split on two listings the books join is
booked right and stays silent. The words never pick the listing the split is of: with another
listing of the ticker holding units both readings are said, and the missing purchase always.
Only a line the person wrote (a .tt row) answers the warning. A warning, never a figure: the
counts are the same as before. Synthetic data only: made-up tickers and account ids."""
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _qa_project import console, flat, tj
from _support.ca_engine_runs import _run, _split, _tt
from _support.cli_init_projects import init_single_project
from _support.filing_coverage_project import _project as _typed_project
from tax_rules import rule
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R

_SAID = "scales no units"
_MOVES = "scales and moves no units"
_MISSING = "their purchase is missing from the books (`tjs find-missing-history`)"


def _said(err):
    """The empty-split warnings' headlines in an engine run's stderr."""
    return [ln for ln in err.splitlines() if _SAID in ln or _MOVES in ln]


def _said_of(err, symbol):
    return [ln for ln in _said(err) if f"split: {symbol}: " in ln]


def _held(res):
    return {p['symbol']: p['qty'] for p in res['inventory']}


def _hand(date, old, new, ratio, account='margin', time='00:00:00', source='hand.tt'):
    """A hand .tt SPLIT line's row (its source a .tt file: the person's own line)."""
    return TaxTransaction(action='SPLIT', date=date, time=time, symbol=old, symbol_new=new,
                          quantity=ratio, account=account, currency='CAD', source=source)


def _export_split(date, old, new, ratio, account, time='00:00:00'):
    """An export's SPLIT row (questrade_2025.csv)."""
    return TaxTransaction(action='SPLIT', date=date, time=time, symbol=old, symbol_new=new,
                          quantity=ratio, account=account, currency='CAD',
                          source='questrade_2025.csv')


@rule(R.CA_CORP_01)
class TestASplitThatFindsNothingHeld(unittest.TestCase):
    """The walk's check, on the engine: a taxable SPLIT whose pool and short pool hold no
    units when it applies, at a ratio other than 1, is said once: the verdict first, the
    symbol, the ratio, the day the pool is read at, the row's file, and each other listing
    of the ticker that holds units, with both readings of it."""

    def test_a_hand_split_dated_before_the_purchase_is_said(self):
        # TJ-5946: the line's own date is before the holding's purchase.
        book = [_hand('2025-01-05', 'SYQ.US', 'SYQ.US', 1.5)]
        book += _tt("BUYSELL 2025-01-06 10:00:00 SYQ.US 100 USD 10 1000", 'margin')
        res, err = _run(book)
        self.assertEqual(_said(err), [
            "warning: ATTENTION: split: SYQ.US: the SPLIT of 1.5 scales no units: none held on "
            "2025-01-05 (hand.tt)"])
        self.assertIn(f"  If you held SYQ.US on the split's day: date this line on that day if "
                      f"it is not, else {_MISSING}. If you had sold them before it, no units are "
                      f"scaled and the line stays: within 30 days of a loss the superficial-loss "
                      f"rule still reads it.", err)
        self.assertNotIn("after their purchase", err)       # the split's own day, only
        self.assertEqual(_held(res), {'SYQ.US': 100})       # no figure moves

    def test_a_split_after_the_holding_was_sold_out_is_said(self):
        book = _tt("""
            BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 1000
            BUYSELL 2025-02-03 10:00:00 SYQ.TO -100 CAD 12 1200
        """)
        book.append(_split('2025-03-03', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin'))
        res, err = _run(book)
        self.assertEqual(_said(err), [
            "warning: ATTENTION: split: SYQ.TO: the SPLIT of 2 scales no units: none held "
            "on 2025-03-03"])
        self.assertIn(f"  If you held SYQ.TO on the split's day, {_MISSING}. If you had sold them "
                      f"before it, no units are scaled and the row stays: within 30 days of a "
                      f"loss the superficial-loss rule still reads it.", err)
        self.assertEqual(res['summary']['total_gain'], 200.0)

    def test_another_listing_that_holds_units_is_named_with_both_readings(self):
        # TJ-5945's shape: the child booked on YYS.US, its split on YYS.TO. Which listing the
        # split is of is not decided: the same security's units, or units not in the books.
        book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300")
        book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
        res, err = _run(book)
        self.assertEqual(_said(err), [
            "warning: ATTENTION: split: YYS.TO: the SPLIT of 1.5 scales no units: none held "
            "on 2025-04-01 while YYS.US holds units"])
        self.assertIn(f"  If YYS.US is the same security as YYS.TO, the split is of its units: "
                      f"book it on YYS.US too, as a hand .tt SPLIT line on the split's own day. "
                      f"If not, you held units of YYS.TO that the books do not: {_MISSING}.", err)
        self.assertNotIn("misdated", err)                   # an export's row, not a line
        self.assertEqual(_held(res), {'YYS.US': 100})

    def test_a_short_on_another_listing_is_named_short(self):
        book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.U.TO -40 USD 3 120")
        book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
        _res, err = _run(book)
        self.assertIn("none held on 2025-04-01 while YYS.U.TO is short", err)

    def test_a_marked_short_on_another_listing_is_named_short(self):
        # Its units are in the listing's short pool (TJ-0721), under the pool's own key.
        book = [TaxTransaction(action='BUYSELL', date='2025-02-03', time='10:00:00',
                               symbol='YYS.US', quantity=-40, price=3, net_amount=120,
                               currency='USD', account='margin', open_close='O'),
                _split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin')]
        _res, err = _run(book)
        self.assertIn("none held on 2025-04-01 while YYS.US is short", err)

    def test_a_listing_holding_units_and_short_is_named_so(self):
        book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300")
        book.append(TaxTransaction(action='BUYSELL', date='2025-02-04', time='10:00:00',
                                   symbol='YYS.US', quantity=-40, price=3, net_amount=120,
                                   currency='USD', account='margin', open_close='O'))
        book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
        _res, err = _run(book)
        self.assertIn("none held on 2025-04-01 while YYS.US holds units and is short", err)

    def test_only_a_listing_of_the_same_ticker_holding_units_is_named(self):
        # Another ticker held (ZZQ.US), the other listing sold out before the split (YYS.US),
        # and a .U listing outside the TSX (YYS.U.US: another security): none is named.
        book = _tt("""
            BUYSELL 2025-01-06 10:00:00 ZZQ.US 100 USD 3 300
            BUYSELL 2025-01-06 10:00:00 YYS.U.US 100 USD 3 300
            BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300
            BUYSELL 2025-03-03 10:00:00 YYS.US -100 USD 4 400
        """)
        book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
        _res, err = _run(book)
        self.assertEqual(_said(err), [
            "warning: ATTENTION: split: YYS.TO: the SPLIT of 1.5 scales no units: none held "
            "on 2025-04-01"])
        self.assertIn(_MISSING, err)

    def test_the_tsx_usd_line_is_a_listing_of_the_ticker(self):
        book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.U.TO 100 USD 3 300")
        book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
        _res, err = _run(book)
        self.assertIn("none held on 2025-04-01 while YYS.U.TO holds units", err)

    def test_another_tickers_trade_in_the_settle_lag_does_not_answer_it(self):
        # ZZQ.US executed before the split and settled after it: not a trade of SYQ.US.
        book = _tt("BUYSELL 2025-01-03 10:00:00 ZZQ.US 100 USD 3 300 0 2025-01-07")
        book.append(_split('2025-01-05', 'SYQ.US', 'SYQ.US', 1.5, 'margin'))
        book += _tt("BUYSELL 2025-01-06 10:00:00 SYQ.US 100 USD 10 1000")
        _res, err = _run(book)
        self.assertEqual(len(_said(err)), 1, err)

    def test_a_purchase_executed_after_the_splits_time_on_its_day_is_post_split(self):
        # Executed at 21:00 after a 20:25 split of the same day (settling the next day): not
        # inside the split's lag, so not re-denominated; the split meets nothing.
        book = _tt("BUYSELL 2025-01-10 21:00:00 SYQ.TO 100 CAD 10 1000 0 2025-01-13")
        book.append(TaxTransaction(action='SPLIT', date='2025-01-10', time='20:25:00',
                                   symbol='SYQ.TO', symbol_new='SYQ.TO', quantity=2.0,
                                   account='margin', currency='CAD'))
        res, err = _run(book)
        self.assertEqual(len(_said(err)), 1, err)
        self.assertEqual(_held(res), {'SYQ.TO': 100})

    def test_a_split_the_other_listing_books_says_this_rows_units_are_missing(self):
        # The review's e7: the export's split row on each listing, the CAD one on a listing
        # the books hold none of. The other listing's own split is booked, walked before or
        # after this row (a merger's too, its pool moved by then): this row's units are not
        # in the books. "Book it there too" is not said, and the person's own line beside
        # the export's row there does not answer it: it would silence the warning while the
        # units stay missing (the owner's rule). The line walked before or after this row,
        # and first or last in the book (CA-CORP-12 keeps the first copy of a split: the
        # line's, or the export's).
        for new, ratio, held in (('', 1.5, {'SYQ.US': 75}), ('SYR', 0.5, {'SYR.US': 25})):
            for time, hand, first in (('00:00:00', None, False), ('23:00:00', None, False),
                                      ('12:00:00', '00:00:00', True),
                                      ('12:00:00', '23:00:00', True),
                                      ('12:00:00', '00:00:00', False)):
                with self.subTest(merger=bool(new), time=time, hand=hand, first=first):
                    book = _tt("BUYSELL 2025-01-10 10:00:00 SYQ.US 50 USD 10 500")
                    book.append(_split('2025-04-01', 'SYQ.TO', f'{new or "SYQ"}.TO', ratio,
                                       'margin'))
                    book.append(TaxTransaction(
                        action='SPLIT', date='2025-04-01', time=time, symbol='SYQ.US',
                        symbol_new=f'{new or "SYQ"}.US', quantity=ratio, account='margin',
                        currency='USD', source='questrade_2025.csv'))
                    if hand:
                        book.insert(len(book) - 1 if first else len(book), _hand(
                            '2025-04-01', 'SYQ.US', f'{new or "SYQ"}.US', ratio, time=hand))
                    res, err = _run(book)
                    self.assertEqual(len(_said_of(err, 'SYQ.TO')), 1, err)
                    self.assertIn("  The same split is booked on SYQ.US: the units of SYQ.TO "
                                  "this row is of are not in the books, and their purchase is "
                                  "missing (`tjs find-missing-history`).", err)
                    self.assertNotIn("same security", err)
                    self.assertEqual(_held(res), held)

    def test_the_same_split_booked_by_another_accounts_row(self):
        # The review's e8.py T1, the pooled books of two accounts: a's export books the split
        # on YYS.US, which a and b hold; b's export books it on YYS.TO, which no one holds.
        # a's row scales the pool, b's units with it (225). Not "their purchase is missing"
        # alone: both readings of another account's row. a's row walked before or after b's.
        for a_time in ('00:00:00', '23:00:00'):
            with self.subTest(a_row=a_time):
                book = (_tt("BUYSELL 2025-02-03 10:00:00 YYS.US 50 USD 3 150", 'a')
                        + _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300", 'b'))
                book.append(_export_split('2025-04-01', 'YYS.US', 'YYS.US', 1.5, 'a', a_time))
                book.append(_export_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'b', '12:00:00'))
                res, err = _run(book)
                self.assertEqual(len(_said(err)), 1, err)
                self.assertIn(
                    "warning: ATTENTION: split: YYS.TO: the SPLIT of 1.5 scales no units: none "
                    "held on 2025-04-01 while YYS.US holds units (b: questrade_2025.csv)\n"
                    "  The same split is booked on YYS.US by another account's row: if YYS.US is "
                    "the same security as YYS.TO, its units, this account's among them, are split "
                    "and nothing is needed; if not, units of YYS.TO the books do not hold: their "
                    "purchase is missing (`tjs find-missing-history`).", err)
                self.assertEqual(_held(res), {'YYS.US': 225})

    def test_a_line_off_the_splits_day_with_a_trade_between_does_not_answer_it(self):
        # The review's e9.py: 100 YYS.US, the export's 2-for-1 row on YYS.TO on 04-01, 50 sold
        # on 04-03. The person's line on YYS.US dated 04-05 books that sale before the split
        # (100 held where 150 are): not taken as the answer. So a line dated 03-27 with 10
        # bought on 03-28 between. On the split's own day it answers (150).
        for line_day, extra, said, held in (
                ('2025-04-05', '', 1, 100), ('2025-04-01', '', 0, 150),
                ('2025-03-27', 'BUYSELL 2025-03-28 10:00:00 YYS.US 10 USD 3 30', 1, 160),
                ('2025-03-27', '', 0, 150),
                ('2025-03-27', 'BUYSELL 2025-03-28 10:00:00 ZZZ.TO 10 CAD 3 30', 0, 150)):
            with self.subTest(line=line_day, between=bool(extra)):
                book = _tt(f"""
                    BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300
                    BUYSELL 2025-04-03 10:00:00 YYS.US -50 USD 1.5 75
                    {extra}
                """)
                book.append(_export_split('2025-04-01', 'YYS.TO', 'YYS.TO', 2.0, 'margin'))
                book.append(_hand(line_day, 'YYS.US', 'YYS.US', 2.0))
                res, err = _run(book)
                self.assertEqual(len(_said_of(err, 'YYS.TO')), said, err)
                if said:
                    self.assertIn("If YYS.US is the same security as YYS.TO, the split is of "
                                  "its units: book it on YYS.US too, as a hand .tt SPLIT line on "
                                  "the split's own day.", err)
                self.assertEqual(_held(res).get('YYS.US'), held)

    def test_the_brokers_row_off_the_day_with_a_trade_between_still_books_it_there(self):
        # Not the person's line: the broker's own row on YYS.US two days after its row on
        # YYS.TO, a sale between, still books the split there (the broker's dates stand).
        book = _tt("""
            BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300
            BUYSELL 2025-04-02 10:00:00 YYS.US -50 USD 3 150
        """)
        book.append(_export_split('2025-04-01', 'YYS.TO', 'YYS.TO', 2.0, 'margin'))
        book.append(_export_split('2025-04-03', 'YYS.US', 'YYS.US', 2.0, 'margin'))
        res, err = _run(book)
        self.assertEqual(len(_said_of(err, 'YYS.TO')), 1, err)
        self.assertIn("The same split is booked on YYS.US: the units of YYS.TO this row is of are "
                      "not in the books", err)
        self.assertEqual(_held(res), {'YYS.US': 100})

    def test_a_registered_accounts_trade_between_leaves_the_line_the_answer(self):
        # A TFSA's purchase of YYS.US between margin's line and the split row is no taxable
        # trade: the line still answers (margin's 100 split to 200).
        book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300")
        book.append(_export_split('2025-04-01', 'YYS.TO', 'YYS.TO', 2.0, 'margin'))
        book.append(_hand('2025-03-27', 'YYS.US', 'YYS.US', 2.0))
        tfsa = _tt("BUYSELL 2025-03-28 10:00:00 YYS.US 10 USD 3 30", 'tfsa')
        res, err = _run(book, sheltered_transactions=tfsa)
        self.assertEqual(_said(err), [], err)
        self.assertEqual(_held(res), {'YYS.US': 200})

    def test_a_line_on_the_empty_listing_beside_the_brokers_row_is_told_to_go(self):
        # The person's own line on YYS.TO, which holds nothing, beside the export's row booking
        # the same split on YYS.US: the likely fix is to delete the line.
        book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300")
        book.append(_export_split('2025-04-01', 'YYS.US', 'YYS.US', 1.5, 'margin'))
        book.append(_hand('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, time='12:00:00'))
        res, err = _run(book)
        self.assertEqual(len(_said_of(err, 'YYS.TO')), 1, err)
        self.assertIn("If you wrote this line for the split the broker books on YYS.US, delete "
                      "it. If this line is misdated, date it on the split's own day.", err)
        self.assertEqual(_held(res), {'YYS.US': 150})

    def test_a_rename_to_another_security_does_not_answer_it(self):
        # The export's row renames ZZQ.TO, which holds nothing, to ZZB.TO; the person's line
        # renames ZZQ.US to ZZR.US the same day and scales the pool. Two renames to different
        # securities are two events: the line does not answer the row, as a plain split line
        # does not. A rename to another listing of the row's target (ZZB.US) is the same split
        # and answers it. The line walked before the row or after it.
        for new, said in (('ZZR.US', 1), ('ZZQ.US', 1), ('ZZB.US', 0)):
            for time in ('00:00:00', '23:00:00'):
                with self.subTest(line_renames_to=new, time=time):
                    book = _tt("BUYSELL 2025-02-03 10:00:00 ZZQ.US 100 USD 3 300")
                    book.append(_split('2025-04-01', 'ZZQ.TO', 'ZZB.TO', 2.0, 'margin'))
                    book.append(_hand('2025-04-01', 'ZZQ.US', new, 2.0, time=time))
                    res, err = _run(book)
                    self.assertEqual(len(_said_of(err, 'ZZQ.TO')), said, err)
                    self.assertEqual(_held(res), {new: 200})

    def test_a_merger_of_nothing_is_said(self):
        # A rename at another ratio (a merger) of a pool holding nothing moves nothing.
        book = _tt("BUYSELL 2025-01-06 10:00:00 ZZT.TO 100 CAD 10 1000")
        book.append(_split('2025-03-03', 'SYR.TO', 'SYS.TO', 0.5, 'margin'))
        _res, err = _run(book)
        self.assertEqual(_said(err), [
            "warning: ATTENTION: split: SYR.TO: the SPLIT of 0.5 into SYS.TO scales and moves no "
            "units: none held on 2025-03-03"])

    def test_the_day_the_pool_is_read_at_is_named(self):
        # The pool is read at the row's settle date; 10 were held on its trade date.
        book = _tt("""
            BUYSELL 2025-06-02 10:00:00 ZZY.US 10 USD 10 100 0 2025-06-03
            BUYSELL 2026-01-02 10:00:00 ZZY.US -10 USD 15 150 0 2026-01-02
        """)
        book.append(TaxTransaction(action='SPLIT', date='2025-12-30', date_settle='2026-01-05',
                                   time='10:00:00', symbol='ZZY.US', quantity=2.0,
                                   account='margin', currency='USD'))
        _res, err = _run(book)
        self.assertIn("none held on 2026-01-05, its settle date (the row is dated "
                      "2025-12-30)", err)

    def test_said_once_however_many_passes_the_solver_walks(self):
        # A superficial loss makes the solver walk the book twice.
        book = _tt("""
            BUYSELL 2025-01-10 10:00:00 SYQ.TO 100 CAD 10 1000
            BUYSELL 2025-03-01 10:00:00 SYQ.TO -100 CAD 8 800
            BUYSELL 2025-03-10 10:00:00 SYQ.TO 10 CAD 7 70
        """)
        book.append(_split('2025-04-01', 'SYR.TO', 'SYR.TO', 2.0, 'margin'))
        res, err = _run(book)
        self.assertGreaterEqual(res['summary']['wash_solver_iterations'], 2)
        self.assertEqual(len(_said(err)), 1, err)


@rule(R.CA_CORP_01)
class TestASplitThatScalesUnitsIsNotSaid(unittest.TestCase):
    """The controls: a split that scales units in the taxable books, or that is no split of
    anything held there by design, says nothing."""

    def _silent(self, book, **kw):
        res, err = _run(book, **kw)
        self.assertEqual(_said(err), [], err)
        return res

    def test_a_split_of_a_held_pool(self):
        book = _tt("BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 1000")
        book.append(_split('2025-03-03', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin'))
        self.assertEqual(_held(self._silent(book)), {'SYQ.TO': 200})

    def test_a_split_of_a_fractional_holding(self):
        book = _tt("BUYSELL 2025-01-06 10:00:00 SYQ.TO 0.5 CAD 10 5")
        book.append(_split('2025-03-03', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin'))
        self.assertEqual(_held(self._silent(book)), {'SYQ.TO': 1})

    def test_a_split_of_a_holding_under_the_tolerance_at_a_real_cost(self):
        # Consolidated to a millionth of a share at its cost: still a holding (pool_is_flat).
        book = _tt("BUYSELL 2025-01-06 10:00:00 SYQ.TO 1 CAD 100 100")
        book.append(_split('2025-03-03', 'SYQ.TO', 'SYQ.TO', 0.0000005, 'margin'))
        book.append(_split('2025-04-01', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin'))
        self._silent(book)

    def test_a_holding_of_the_tolerance_at_no_cost_is_none(self):
        # The pools' own reading: a millionth of a share costing nothing is no holding.
        book = _tt("BUYSELL 2025-01-06 10:00:00 SYQ.TO 0.000001 CAD 0 0")
        book.append(_split('2025-03-03', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin'))
        _res, err = _run(book)
        self.assertEqual(len(_said(err)), 1, err)

    def test_a_split_of_a_short(self):
        book = _tt("BUYSELL 2025-01-06 10:00:00 SYQ.TO -100 CAD 10 1000")
        book.append(_split('2025-03-03', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin'))
        self.assertEqual(_held(self._silent(book)), {'SYQ.TO': -200})

    def test_a_split_of_a_marked_short_whose_long_pool_is_flat(self):
        # The short's own pool (TJ-0721) holds the units; the symbol's pool holds none.
        book = [TaxTransaction(action='BUYSELL', date='2025-01-06', date_settle='2025-01-06',
                               time='10:00:00', symbol='SYQ.TO', quantity=-100, price=10,
                               net_amount=1000, currency='CAD', account='margin',
                               open_close='O')]
        book.append(_split('2025-03-03', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin'))
        self.assertEqual(sum(_held(self._silent(book)).values()), -200)

    def test_a_rename_of_nothing_at_a_ratio_of_1(self):
        book = _tt("BUYSELL 2025-01-06 10:00:00 ZZT.TO 100 CAD 10 1000")
        book.append(_split('2025-03-03', 'SYR.TO', 'SYS.TO', 1.0, 'margin'))
        self._silent(book)

    def test_an_option_series_adjustment_of_a_closed_series(self):
        # An option series' SPLIT row (the contract's adjustment) is not the shares' word.
        book = _tt("""
            BUYSELL 2025-01-06 10:00:00 SYQ251219C00010000.US 1 USD 1 100
            BUYSELL 2025-02-06 10:00:00 SYQ251219C00010000.US -1 USD 1.5 150
        """)
        book.append(_split('2025-03-03', 'SYQ251219C00010000.US', 'SYQ251219C00005000.US', 2.0,
                           'margin'))
        self._silent(book)

    def test_a_split_in_a_sheltered_account(self):
        # The TFSA's split is no row of the taxable pool, which holds nothing.
        sheltered = _tt("BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 1000", 'tfsa')
        sheltered.append(_split('2025-03-03', 'SYQ.TO', 'SYQ.TO', 2.0, 'tfsa'))
        taxable = _tt("BUYSELL 2025-01-06 10:00:00 ZZT.TO 100 CAD 10 1000")
        self._silent(taxable, sheltered_transactions=sheltered)

    def test_a_split_inside_a_purchases_settle_lag(self):
        # Executed before the split, settled after it: re-denominated through it.
        book = _tt("BUYSELL 2025-01-10 10:00:00 SYQ.TO 100 CAD 10 1000 0 2025-01-13")
        book.append(_split('2025-01-11', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin'))
        self.assertEqual(_held(self._silent(book)), {'SYQ.TO': 200})

    def test_a_split_settled_inside_a_purchases_settle_lag(self):
        # The split's place is its settle date, as the re-denomination reads it.
        book = _tt("BUYSELL 2025-01-10 10:00:00 SYQ.TO 100 CAD 10 1000 0 2025-01-13")
        book.append(TaxTransaction(action='SPLIT', date='2025-01-09', date_settle='2025-01-11',
                                   time='09:30:00', symbol='SYQ.TO', symbol_new='SYQ.TO',
                                   quantity=2.0, account='margin', currency='CAD'))
        self.assertEqual(_held(self._silent(book)), {'SYQ.TO': 200})

    def test_an_evening_split_after_a_morning_purchase_of_its_day(self):
        # IB posts the split at 20:25 dated the trade day: the 10:00 purchase was pre-split.
        book = _tt("BUYSELL 2025-01-10 10:00:00 SYQ.TO 100 CAD 10 1000 0 2025-01-13")
        book.append(TaxTransaction(action='SPLIT', date='2025-01-10', time='20:25:00',
                                   symbol='SYQ.TO', symbol_new='SYQ.TO', quantity=2.0,
                                   account='margin', currency='CAD'))
        self.assertEqual(_held(self._silent(book)), {'SYQ.TO': 200})

    def test_an_assignment_delivered_inside_the_settle_lag(self):
        book = [TaxTransaction(action='ASSIGN', date='2025-12-12', date_settle='2025-12-16',
                               time='16:00:01', symbol='SYQ.TO', quantity=100, price=12,
                               net_amount=1200, currency='CAD', account='margin'),
                _split('2025-12-15', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin')]
        self.assertEqual(_held(self._silent(book)), {'SYQ.TO': 200})

    def test_the_same_split_on_the_listing_that_holds_by_a_hand_line_either_order(self):
        # The line that answers the warning, walked before the export's row (00:00:00) or
        # after it (23:00:00), a plain split or a merger; the export's row on YYS.TO stays.
        # No export row books YYS.US's split: the line answers (beside one it does not:
        # `test_a_split_the_other_listing_books_says_this_rows_units_are_missing`).
        for new, ratio, after in (('', 1.5, {'YYS.US': 150}), ('YYT', 0.5, {'YYT.US': 50})):
            for time in ('00:00:00', '23:00:00'):
                with self.subTest(merger=bool(new), time=time):
                    book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300")
                    book.append(_split('2025-04-01', 'YYS.TO', f'{new or "YYS"}.TO', ratio,
                                       'margin'))
                    book.append(_hand('2025-04-01', 'YYS.US', f'{new or "YYS"}.US', ratio,
                                      time=time))
                    self.assertEqual(_held(self._silent(book)), after)

    def test_the_line_of_the_account_whose_row_names_the_empty_listing_answers_it(self):
        # e8.py T1b: b's own line on YYS.US answers b's row on YYS.TO, beside a's export row on
        # YYS.US (another account's: it says nothing of b's units), whichever copy CA-CORP-12
        # keeps (the accounts' names order the books: a's row first, or b's line). 225 held.
        book = (_tt("BUYSELL 2025-02-03 10:00:00 YYS.US 50 USD 3 150", 'a')
                + _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300", 'b'))
        book.append(_export_split('2025-04-01', 'YYS.US', 'YYS.US', 1.5, 'a'))
        book.append(_export_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'b', '12:00:00'))
        book.append(_hand('2025-04-01', 'YYS.US', 'YYS.US', 1.5, account='b'))
        self.assertEqual(_held(self._silent(book)), {'YYS.US': 225})

    def test_a_line_from_a_tt_file_named_in_capitals_answers_it(self):
        book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300")
        book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
        book.append(_hand('2025-04-01', 'YYS.US', 'YYS.US', 1.5, source='HAND.TT'))
        self.assertEqual(_held(self._silent(book)), {'YYS.US': 150})

    def test_the_prepare_renames_no_split_listing(self):
        # `splits_given` reads the rows as `compute_gains` is given them (review 5, round 2,
        # P3-5): the prepare keeps each SPLIT row's listing and account (a lower-case or spaced
        # spelling, the TSX USD line); the one change it makes to a SPLIT row is a merger's
        # per-account ratios folded into one row at the weighted ratio (CA-CORP-13), which the
        # record keeps as each account's own row gave it.
        from taxjson.engine.ca.taxrules import CanadaTaxRules
        from taxjson.engine.ca.walk import splits_given
        book = (_tt("BUYSELL 2025-02-03 10:00:00 YYS.US 50 USD 3 150", 'a')
                + _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300", 'b'))
        book += [_export_split('2025-04-01', 'yys.us', 'yys.us', 1.5, 'a'),
                 _export_split('2025-04-01', 'YYS.U.TO', '', 1.5, 'b'),
                 _export_split('2025-04-02', ' ZZQ.TO ', ' ZZQ.TO ', 2.0, 'b'),
                 _export_split('2025-06-01', 'YYS.US', 'YYT.US', 0.5, 'a'),
                 _export_split('2025-06-01', 'YYS.US', 'YYT.US', 0.6, 'b')]
        given = splits_given(book)
        with contextlib.redirect_stderr(io.StringIO()):
            run = CanadaTaxRules()._prepare(
                affiliated_transactions=None, cost_timeline=None, detect_wash_sales=True,
                loss_overrides=(), option_buyback_loss_superficial=False,
                option_grant_basis='settle', option_grant_since=None,
                option_premium_timing='close', pool_words=True, sheltered_transactions=None,
                trace=False, transactions=book, year_end=None, year_end_basis=None)
        walked = splits_given(run.all_txs)
        self.assertEqual({r[:3] for r in walked if not r[4]}, {r[:3] for r in given if not r[4]})
        self.assertEqual({r[:3] for r in walked if r[4]},
                         {(' ZZQ.TO ', 'b', '2025-04-02'), ('YYS.US', 'a', '2025-06-01')})

    def test_an_export_row_of_another_split_on_that_listing_leaves_the_line_the_answer(self):
        # An export's row books a later split of YYS.US (2-for-1 on 2025-08-01), not this one:
        # no export row books this split there, so the person's line still answers.
        book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300")
        book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
        book.append(_hand('2025-04-01', 'YYS.US', 'YYS.US', 1.5))
        book.append(TaxTransaction(
            action='SPLIT', date='2025-08-01', time='00:00:00', symbol='YYS.US',
            symbol_new='YYS.US', quantity=2.0, account='margin', currency='USD',
            source='questrade_2025.csv'))
        self.assertEqual(_held(self._silent(book)), {'YYS.US': 300})

    def test_the_same_split_a_few_days_apart_is_one_split(self):
        # CA-CORP-12's window: brokers date one split days apart.
        for day in ('2025-03-31', '2025-04-08'):
            with self.subTest(day=day):
                book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300")
                book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
                book.append(_hand(day, 'YYS.US', 'YYS.US', 1.5))
                self.assertEqual(_held(self._silent(book)), {'YYS.US': 150})

    def test_another_split_on_the_listing_that_holds_does_not_answer_it(self):
        # Past the window, another ratio, a merger beside a plain split, an export's row (not
        # the person's line), the TFSA's or a spouse's line (no row of the taxable pool), a
        # line on another ticker that holds units: not the same split of the taxable units,
        # walked before the export's row (00:00:00) or after it (23:00:00).
        for label, (day, sym, new, ratio, acct, scope, src) in {
                'a week and more apart': ('2025-04-09', 'YYS.US', 'YYS.US', 1.5, 'margin', 'tax',
                                          'hand.tt'),
                'another ratio': ('2025-04-01', 'YYS.US', 'YYS.US', 2.0, 'margin', 'tax',
                                  'hand.tt'),
                'a merger': ('2025-04-01', 'YYS.US', 'YYT.US', 1.5, 'margin', 'tax', 'hand.tt'),
                'an export row': ('2025-04-01', 'YYS.US', 'YYS.US', 1.5, 'margin', 'tax',
                                  'questrade_2025.csv'),
                'the tfsa': ('2025-04-01', 'YYS.US', 'YYS.US', 1.5, 'tfsa', 'shel', 'hand.tt'),
                'a spouse': ('2025-04-01', 'YYS.US', 'YYS.US', 1.5, 'sp', 'aff', 'hand.tt'),
                'another ticker': ('2025-04-01', 'ZZQ.US', 'ZZQ.US', 1.5, 'margin', 'tax',
                                   'hand.tt')}.items():
            for time in ('00:00:00', '23:00:00'):
                with self.subTest(label, time=time):
                    row = TaxTransaction(action='SPLIT', date=day, time=time, symbol=sym,
                                         symbol_new=new, quantity=ratio, account=acct,
                                         currency='USD', source=src)
                    book = _tt("""
                        BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300
                        BUYSELL 2025-02-03 10:00:00 ZZQ.US 100 USD 3 300
                    """)
                    if scope == 'shel':     # the TFSA holds its own units of the listing
                        book_other = _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 10 USD 3 30",
                                         acct) + [row]
                    else:
                        book_other = [row]
                    book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
                    kw = {'tax': {}, 'shel': {'sheltered_transactions': book_other},
                          'aff': {'affiliated_transactions': book_other}}[scope]
                    _res, err = _run(book + (book_other if scope == 'tax' else []), **kw)
                    self.assertEqual(len(_said_of(err, 'YYS.TO')), 1, err)

    def test_a_line_that_met_no_units_when_walked_does_not_answer_it(self):
        # The line on YYS.US (within CA-CORP-12's window of the export's row) comes before
        # YYS.US's purchase: it split nothing (and is said), though YYS.US holds units when
        # the export's row comes.
        book = [_hand('2025-03-28', 'YYS.US', 'YYS.US', 1.5)]
        book += _tt("BUYSELL 2025-03-31 10:00:00 YYS.US 100 USD 3 300")
        book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
        res, err = _run(book)
        self.assertEqual(len(_said_of(err, 'YYS.US')), 1, err)
        self.assertEqual(_said_of(err, 'YYS.TO'), [
            "warning: ATTENTION: split: YYS.TO: the SPLIT of 1.5 scales no units: none held "
            "on 2025-04-01 while YYS.US holds units"])
        self.assertEqual(_held(res), {'YYS.US': 100})

    def test_another_accounts_trade_in_the_settle_lag_does_not_answer_it(self):
        # The TFSA's or a spouse's purchase executed before the taxable split and settled
        # after it is re-denominated in its own book: the taxable pool still holds nothing.
        for scope in ('sheltered_transactions', 'affiliated_transactions'):
            with self.subTest(scope=scope):
                other = _tt("BUYSELL 2025-01-10 10:00:00 SYQ.TO 100 CAD 10 1000 0 2025-01-13",
                            'other')
                book = _tt("BUYSELL 2025-01-06 10:00:00 ZZT.TO 100 CAD 10 1000")
                book.append(_split('2025-01-11', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin'))
                _res, err = _run(book, **{scope: other})
                self.assertEqual(len(_said_of(err, 'SYQ.TO')), 1, err)

    def test_a_line_on_a_listing_holding_nothing_does_not_answer_it(self):
        # YYS.U.TO holds nothing: walked before or after, its line answers nothing (and is
        # said itself).
        for time in ('00:00:00', '23:00:00'):
            with self.subTest(time=time):
                book = _tt("BUYSELL 2025-02-03 10:00:00 YYS.US 100 USD 3 300")
                book.append(_split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'margin'))
                book.append(_hand('2025-04-01', 'YYS.U.TO', 'YYS.U.TO', 1.5, time=time))
                _res, err = _run(book)
                self.assertEqual(len(_said_of(err, 'YYS.TO')), 1, err)
                self.assertEqual(len(_said_of(err, 'YYS.U.TO')), 1, err)


@rule(R.CA_CORP_01)
class TestThePassThatBooksThePool(unittest.TestCase):
    """Said only by the walk that books its pool (backlog TJ-5973): an account's own pass of
    several the blend pools (`pooled_elsewhere`, taxjson-gains --pooled-elsewhere) leaves it
    to that walk; a registered account's own book is the one walk of its pool and says it
    (review 5, round 2, P2-1). No figure moves."""

    def test_an_accounts_own_pass_of_several_says_nothing_a_registered_book_says_it(self):
        book = _tt("""
            BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 1000
            BUYSELL 2025-02-03 10:00:00 SYQ.TO -100 CAD 12 1200
        """)
        book.append(_split('2025-03-03', 'SYQ.TO', 'SYQ.TO', 2.0, 'margin'))
        for kw, said in (({}, 1), ({'pooled_elsewhere': True}, 0),
                         ({'registered_book': True}, 1)):
            with self.subTest(**kw):
                res, err = _run(book, **kw)
                self.assertEqual(len(_said(err)), said, err)
                self.assertEqual(res['summary']['total_gain'], 200.0)

    def test_a_registered_accounts_split_on_a_listing_it_holds_none_of(self):
        # The review's e7.py: the TFSA's export books its 2-for-1 on SYQ.U.TO, a listing the
        # TFSA holds none of while it holds 50 SYQ.TO; that count is what the superficial-loss
        # rule reads for margin's loss. Said once in the TFSA's own book; on SYQ.TO silent.
        for sym, said, held in (('SYQ.U.TO', 1, 20.0), ('SYQ.TO', 0, 70.0)):
            with self.subTest(listing=sym):
                tfsa = _tt("""
                    BUYSELL 2025-04-15 10:00:00 SYQ.TO 50 CAD 5 250
                    BUYSELL 2025-05-01 10:00:00 SYQ.TO -30 CAD 2.5 75
                """, 'tfsa')
                tfsa.insert(1, TaxTransaction(
                    action='SPLIT', date='2025-04-20', time='09:30:00', symbol=sym,
                    symbol_new=sym, quantity=2.0, account='tfsa', currency='CAD',
                    source='questrade_2025.csv'))
                res, err = _run(tfsa, registered_book=True)
                self.assertEqual(len(_said(err)), said, err)
                if said:
                    self.assertIn("warning: ATTENTION: split: SYQ.U.TO: the SPLIT of 2 scales no "
                                  "units: none held on 2025-04-20 while SYQ.TO holds units "
                                  "(questrade_2025.csv)", err)
                self.assertEqual({p['symbol']: p['qty'] for p in res['inventory']},
                                 {'SYQ.TO': held})

    def test_the_run_passes_the_flag_by_the_projects_accounts(self):
        # `tjs run`'s gains stage (`_pooled_elsewhere`): a taxable account's own pass where
        # the project configures more than one taxable account of its kind (an account with
        # no inputs yet counts), in either country (TJ-5970: the US's split reaches every
        # account's lots in the pass across them; crypto: tests/rules/us/corp).
        from types import SimpleNamespace
        from taxjson.pipeline.stages import _pooled_elsewhere
        cases = (({"a": "taxable", "b": "taxable"}, "a", "canada", True),
                 ({"a": "taxable", "b": "taxable"}, "a", "usa", True),
                 ({"a": "taxable"}, "a", "canada", False),
                 ({"a": "taxable", "tfsa": "sheltered"}, "a", "canada", False),
                 ({"a": "taxable", "b": "taxable", "tfsa": "sheltered"}, "tfsa", "canada", False),
                 ({"a": "taxable", "coins": "taxable"}, "a", "canada", False))
        for types, name, country, want in cases:
            with self.subTest(types=types, account=name, country=country), \
                    tempfile.TemporaryDirectory() as d:
                root = _typed_project(Path(d) / "proj", 2025, types)
                if "coins" in types:
                    cfg = root / "taxjson.toml"
                    cfg.write_text(cfg.read_text().replace(
                        '[accounts."coins"]\ntype = "taxable"\n',
                        '[accounts."coins"]\ntype = "taxable"\ncrypto = true\n'))
                c = SimpleNamespace(work=root / "work", taxable=types[name] == "taxable",
                                    crypto=False)
                self.assertIs(_pooled_elsewhere(c, country), want)

    def test_the_flag_reaches_either_countrys_engine(self):
        from taxjson.bin import taxjson_gains
        from taxjson.lib import pipeline as PL
        for country, want in (('canada', True), ('usa', True)):
            with self.subTest(country=country), \
                    mock.patch.object(sys, 'argv', ['taxjson-gains', '--country', country,
                                                    '--pooled-elsewhere', 'book.json']), \
                    contextlib.redirect_stderr(io.StringIO()):
                req = taxjson_gains._request(taxjson_gains._parse_args())
                self.assertIs(req.pooled_elsewhere, True)
                self.assertEqual(PL.engine_keywords(req).get('pooled_elsewhere'), want)

    def test_the_explain_tool_takes_the_flag_as_gains_does(self):
        # TJ-5975: taxjson-explain over one taxable account's own book of a project that pools
        # several said the word `tjs run` leaves to its pass across the accounts. The tool
        # reads no project: --pooled-elsewhere, read as taxjson-gains reads it. No figure
        # moves: the trace is the same.
        from _support.cli_inproc import tool_inproc
        from taxjson.bin import taxjson_explain
        from taxjson.lib import pipeline as PL
        for country, want in (('canada', True), ('usa', True)):
            with self.subTest(country=country), \
                    mock.patch.object(sys, 'argv', ['taxjson-explain', '--country', country,
                                                    '--pooled-elsewhere', 'book.json']), \
                    contextlib.redirect_stderr(io.StringIO()):
                req = taxjson_explain._request(taxjson_explain.parse_args())
                self.assertIs(req.pooled_elsewhere, True)
                self.assertEqual(PL.engine_keywords(req).get('pooled_elsewhere'), want)
        rows = [{'action': 'BUYSELL', 'date': '2025-01-06', 'time': '10:00:00',
                 'symbol': 'SYQ.TO', 'quantity': 100, 'price': 10.0, 'net_amount': -1000.0,
                 'currency': 'CAD', 'account': 'a'},
                {'action': 'BUYSELL', 'date': '2025-02-03', 'time': '10:00:00',
                 'symbol': 'SYQ.TO', 'quantity': -100, 'price': 12.0, 'net_amount': 1200.0,
                 'currency': 'CAD', 'account': 'a'},
                {'action': 'SPLIT', 'date': '2025-03-03', 'time': '09:30:00',
                 'symbol': 'SYQ.TO', 'symbol_new': 'SYQ.TO', 'quantity': 2.0,
                 'currency': 'CAD', 'account': 'a'}]
        with tempfile.TemporaryDirectory() as d:
            book = Path(d) / "a_base.json"
            book.write_text(json.dumps({"transactions": rows}))
            (code, out, err), (code_p, out_p, err_p) = (
                tool_inproc(taxjson_explain.main, ["--country", "canada", *flag, str(book)],
                            prog="taxjson-explain")
                for flag in ((), ("--pooled-elsewhere",)))
        self.assertEqual((code, code_p), (0, 0), err + err_p)
        self.assertEqual(len(_said_of(err, "SYQ.TO")), 1, err)
        self.assertEqual(_said(err_p), [], err_p)
        self.assertIn("SYQ.TO", out)
        self.assertEqual(out_p, out)


_QT_HEAD = ('Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,'
            'Gross Amount,Commission,Net Amount,Currency,Activity Type,Account #,'
            'Account Type')
_QT_SP = ('YYS INC SPINOFF ON 100 SHS FROM SEC# K000001 ZZQ INC REC 02/01/25 '
          'PAY 02/03/25')
_FUND = 'SAMPLF US DOLLAR FUND'


def _qt(day, action, sym, desc, qty, net, cur, kind):
    """A Questrade row; a trade's Price its Net Amount per share."""
    price = abs(float(net) / float(qty))
    return (f'{day},{day},{action},{sym},"{desc}",{qty},{price:.2f},{net},0.00,{net},{cur},'
            f'{kind},99900001,Margin')


def _export(d, rows, keep=("margin",)):
    """The shared project (`tjs init --single`, margin alone, or the accounts `keep`
    names) holding `rows` as margin's Questrade export; its root."""
    root = init_single_project(d, keep=keep)
    (root / "inputs" / "margin" / "questrade_2025.csv").write_text(
        _QT_HEAD + "\n" + "\n".join(rows) + "\n")
    return root


def _list(root, account="margin"):
    doc = json.loads(tj(root, "list", account, "--json", check=False).stdout)
    return {row["symbol"]: row["qty"] for row in doc["rows"]}


@rule(R.CA_CORP_01)
class TestSaidByTheRun(unittest.TestCase):
    """End to end in a made-up Canada project (`tjs run`): the warning on the console, once
    (its verdict and the listing that holds on the one line; the rest under `--details`), in
    the gains stage's .diag and in the account's .sum; `run --strict` is not stopped by it;
    no count moves. The journal-joined pairs of the review of 2026-12-11 (round 3, P1-1) stay
    silent, 200 held after their 2-for-1. A project of several accounts says it from the
    pass across them alone (`TestTheRunsPassAcrossAccounts`)."""

    def _run(self, root, *extra):
        r = tj(root, "run", "--no-input", *extra, check=False)
        m = re.search(r"^- (\S+): \d{4}-\d\d-\d\d spinoff", console(r), re.M)
        if m:
            tj(root, "elections", "margin", "--set", f"{m.group(1)}=rollover_s_86_1",
               "--hint", "allocated_acb_cad=300", check=False)
            r = tj(root, "run", "--no-input", *extra, check=False)
        self.assertEqual(r.returncode, 0, console(r))
        return r

    def _diag(self, root):
        """The gains stage's .diag, flat ('' when the stage said nothing: none is kept)."""
        p = root / "work" / "margin_gains.json.diag"
        return flat(p.read_text()) if p.exists() else ""

    def test_a_spin_off_childs_split_on_its_other_listing(self):
        # TJ-5945 (1): the leg in CAD under a US-listed parent is booked on YYS.US; the
        # split's CAD row on YYS.TO, which holds nothing.
        with tempfile.TemporaryDirectory() as d:
            root = _export(d, [
                _qt('2025-01-10', 'Buy', 'ZZQ', 'ZZQ INC WE ACTED AS AGENT', '100',
                    '-1000.00', 'USD', 'Trades'),
                _qt('2025-02-03', 'DIS', 'YYS', _QT_SP, '100', '0.00', 'CAD', 'Dividends'),
                _qt('2025-04-01', 'DIS', 'YYS', 'YYS INC STK SPLIT ON 100 SHS', '50', '0.00',
                    'CAD', 'Dividends')])
            r = self._run(root)
            diag = self._diag(root)
            summary = flat((root / "reports" / "margin.sum").read_text())
            details = self._run(root, "--details")
            strict = tj(root, "run", "--no-input", "--strict", check=False)
            held = _list(root)
            # Booked by hand on the listing that holds, the same day: answered.
            (root / "inputs" / "margin" / "hand.tt").write_text(
                "SPLIT 2025-04-01 00:00:00 YYS.US YYS.US 1.5\n")
            answered = self._run(root)
            answered_diag = self._diag(root)
            answered_held = _list(root)
        head = ("YYS.TO: the SPLIT of 1.5 scales no units: none held on 2025-04-01 while YYS.US "
                "holds units")
        both = ("If YYS.US is the same security as YYS.TO, the split is of its units: book it "
                "on YYS.US too, as a hand .tt SPLIT line on the split's own day. If not, you "
                f"held units of YYS.TO that the books do not: {_MISSING}.")
        self.assertIn(f"Warning: Split: {head}", console(r))     # the verdict on the one line
        self.assertEqual(console(r).count("Warning: Split:"), 1)  # once: the account's own pass
        self.assertNotIn("same security", console(r))
        self.assertIn(f"Warning: Split: {head} (questrade_2025.csv) {both}",
                      flat(console(details)))
        self.assertIn(f"warning: ATTENTION: split: {head} (questrade_2025.csv) {both}", diag)
        self.assertIn(f"warning: ATTENTION: split: {head} (questrade_2025.csv) {both}", summary)
        self.assertEqual(strict.returncode, 0, console(strict))
        self.assertEqual(held["YYS.US"], 100)
        self.assertNotIn(_SAID, console(answered) + answered_diag)
        self.assertEqual(answered_held["YYS.US"], 150)

    def test_a_bare_symbol_split_row_on_a_third_listing(self):
        # TJ-5945 (2): the journal joins SAMPLF.TO with the USD line its legs name; the
        # split under bare SAMPLF on a USD row lands on SAMPLF.US, outside the pair. A crypto
        # account beside it is pooled apart: margin is the one taxable equity account, and
        # its own pass says it.
        with tempfile.TemporaryDirectory() as d:
            root = _export(d, keep=("margin", "crypto"), rows=[
                _qt('2025-06-10', 'Buy', 'SAMPLF.TO', f'{_FUND} WE ACTED AS AGENT', '100',
                    '-1300.00', 'CAD', 'Trades'),
                _qt('2025-09-02', 'BRW', 'SAMPLF', f'{_FUND} JOURNAL POSITION TO USD', '-100',
                    '0.00', 'CAD', 'Other'),
                _qt('2025-09-02', 'BRW', 'SAMPLF', f'{_FUND} JOURNAL POSITION FROM CAD BOOK '
                    'VALUE: $1000.00 CNV@ 1.3000', '100', '0.00', 'USD', 'Other'),
                _qt('2025-10-01', 'DIS', 'SAMPLF', f'{_FUND} STK SPLIT ON 100 SHS', '100',
                    '0.00', 'USD', 'Dividends')])
            r = self._run(root)
            diag = self._diag(root)
            held = _list(root)
        self.assertIn("Warning: Split: SAMPLF.US: the SPLIT of 2 scales no units: none held on "
                      "2025-10-01 while SAMPLF.TO holds units", console(r))
        self.assertIn("(questrade_2025.csv) If SAMPLF.TO is the same security as SAMPLF.US, "
                      "the split is of its units: book it on SAMPLF.TO too", diag)
        self.assertIn(_MISSING, diag)
        self.assertEqual(held, {"SAMPLF.TO": 100})

    def test_an_export_row_on_each_listing_is_no_answer(self):
        # The review's e7: a split row on each listing of one export, 100 units on the CAD
        # line the books do not hold. A second row of the export answers nothing, and as
        # SYQ.US's split is booked, the words say this row's units are missing (not "book
        # it there too"). The person's own line on SYQ.US does not answer it either (the
        # export's row books that split; nothing silent while units are missing), and moves
        # no count. On a listing whose split no export row books, the line answers
        # (`test_a_spin_off_childs_split_on_its_other_listing`: silent, 150).
        with tempfile.TemporaryDirectory() as d:
            root = _export(d, [
                _qt('2025-01-10', 'Buy', 'SYQ', 'SYQ CORP WE ACTED AS AGENT', '50', '-500.00',
                    'USD', 'Trades'),
                _qt('2025-04-01', 'DIS', 'SYQ.TO', 'SYQ CORP STK SPLIT ON 100 SHS', '50',
                    '0.00', 'CAD', 'Dividends'),
                _qt('2025-04-01', 'DIS', 'SYQ', 'SYQ CORP STK SPLIT ON 50 SHS', '25', '0.00',
                    'USD', 'Dividends')])
            r = self._run(root)
            diag = self._diag(root)
            held = _list(root)
            (root / "inputs" / "margin" / "hand.tt").write_text(
                "SPLIT 2025-04-01 00:00:00 SYQ.US SYQ.US 1.5\n")
            lined = self._run(root)
            lined_diag = self._diag(root)
            lined_held = _list(root)
        booked = ("(questrade_2025.csv) The same split is booked on SYQ.US: the units of SYQ.TO "
                  "this row is of are not in the books, and their purchase is missing "
                  "(`tjs find-missing-history`).")
        for out, d_, h in ((r, diag, held), (lined, lined_diag, lined_held)):
            self.assertEqual(console(out).count("Warning: Split: SYQ.TO: the SPLIT of 1.5 scales "
                                                "no units: none held on 2025-04-01 while SYQ.US "
                                                "holds units"), 1, console(out))
            self.assertIn(booked, d_)
            self.assertNotIn("same security", d_)
            self.assertEqual(h, {"SYQ.US": 75})

    def test_a_split_on_a_journal_joined_pair_stays_silent(self):
        # (a) a BRW pair in the export, (b) a .tt JOURNAL line, (c) a ticker.map TOBASE line:
        # the books join the two lines, and the split on the emptied one splits the units.
        brw = [_qt('2025-06-10', 'Buy', 'SAMPLF', f'{_FUND} WE ACTED AS AGENT', '100',
                   '-1000.00', 'USD', 'Trades'),
               _qt('2025-09-02', 'BRW', 'SAMPLF', f'{_FUND} JOURNAL POSITION TO CAD', '-100',
                   '0.00', 'USD', 'Other'),
               _qt('2025-09-02', 'BRW', 'SAMPLF', f'{_FUND} JOURNAL POSITION FROM USD BOOK '
                   'VALUE: $1000.00 CNV@ 1.3000', '100', '0.00', 'CAD', 'Other'),
               _qt('2025-10-01', 'DIS', 'SAMPLF', f'{_FUND} STK SPLIT ON 100 SHS', '100',
                   '0.00', 'CAD', 'Dividends')]
        hand = [_qt('2025-06-10', 'Buy', 'SAMPLF.TO', f'{_FUND} WE ACTED AS AGENT', '100',
                    '-1300.00', 'CAD', 'Trades'),
                _qt('2025-10-01', 'DIS', 'SAMPLF.U.TO', f'{_FUND} STK SPLIT ON 100 SHS', '100',
                    '0.00', 'USD', 'Dividends')]
        for join, rows in (('brw', brw), ('tt', hand), ('map', hand)):
            with self.subTest(join=join), tempfile.TemporaryDirectory() as d:
                root = _export(d, rows)
                if join == 'tt':
                    (root / "inputs" / "margin" / "hand.tt").write_text(
                        "JOURNAL 2025-09-02 SAMPLF.TO SAMPLF.U.TO 100\n")
                if join == 'map':
                    (root / "ticker.map").write_text("TOBASE SAMPLF.U.TO SAMPLF.TO\n")
                r = self._run(root)
                self.assertNotIn(_SAID, console(r) + self._diag(root))
                self.assertEqual(_list(root), {"SAMPLF.TO": 200})

    def test_a_hand_split_with_the_row_key_dated_before_the_purchase(self):
        # TJ-5946: the refused split's row= key clears its UNBOOKED line whatever the
        # line's date; dated before the purchase it splits nothing, and that is said.
        start = "BUYSELL 2025-01-06 10:00:00 SYQ.US 100 USD 10 -1000 0\n"
        with tempfile.TemporaryDirectory() as d:
            root = _export(d, [
                _qt('2025-03-03', 'Sell', 'SYQ', 'SYQ CORP WE ACTED AS AGENT', '-40',
                    '400.00', 'USD', 'Trades'),
                _qt('2025-04-01', 'DIS', 'SYQ', 'SYQ CORP STK SPLIT ON 60 SHS', '30', '0.00',
                    'USD', 'Dividends')])
            tt = root / "inputs" / "margin" / "hand.tt"
            tt.write_text(start)
            key = re.search(r"UNBOOKED: \[row=([^\]]+)\]", console(self._run(root)))
            self.assertIsNotNone(key)
            tt.write_text(start + f"SPLIT 2025-01-05 00:00:00 SYQ.US SYQ.US 1.5 "
                                  f"row={key.group(1)}\n")
            r = self._run(root)
            diag = self._diag(root)
            held = _list(root)
        self.assertNotIn("UNBOOKED", console(r))
        # The line named by its file and line (TJ-5971).
        self.assertIn("Warning: Split: SYQ.US: the SPLIT of 1.5 scales no units: none held on "
                      "2025-01-05 (hand.tt:2)", console(r))
        self.assertIn("(hand.tt:2) If you held SYQ.US on the split's day: date this line on that "
                      f"day if it is not, else {_MISSING}.", diag)
        self.assertEqual(held, {"SYQ.US": 60})


def _accounts_project(d, books, types):
    """A made-up Canada 2025 project (the shared builder) of the accounts `types` names
    ({account: its type}), each holding its .tt rows in `books`; its root."""
    root = _typed_project(Path(d) / "proj", 2025, types)
    for name, rows in books.items():
        (root / "inputs" / name / f"{name}.tt").write_text(rows)
    return root


@rule(R.CA_CORP_01)
class TestTheRunsPassAcrossAccounts(unittest.TestCase):
    """A project of several accounts (backlog TJ-5973): the split is said by the pass that
    pools the taxable accounts, once on the console, naming the account with the file, and
    by no taxable account's own pass (each is run with --pooled-elsewhere); a registered
    account's own pass says its own. `tjs run --account` runs no pass across the accounts,
    so it says it nowhere: the full run is where it is said. The review's e3 and e11."""

    _A = ("SPLIT 2025-06-10 09:30:00 SYN.TO SYN.TO 2\n"
          "BUYSELL 2025-01-05 10:00:00 ZZZ.TO 1 CAD 20 -20 0\n")

    def _run(self, root, *extra):
        r = tj(root, "run", "--no-input", *extra, check=False)
        self.assertEqual(r.returncode, 0, console(r))
        return r

    def _said_in(self, root, name):
        p = root / "work" / name
        return p.exists() and _SAID in p.read_text()

    def test_a_split_in_one_account_of_the_units_another_holds_is_silent(self):
        # e3: account a's line splits b's 20 in the pooled books; a's own book holds none.
        with tempfile.TemporaryDirectory() as d:
            root = _accounts_project(d, {"a": self._A, "b": (
                "BUYSELL 2025-01-02 10:00:00 SYN.TO 40 CAD 20 -800 0\n"
                "BUYSELL 2025-06-02 10:00:00 SYN.TO -20 CAD 10 200 0\n")},
                {"a": "taxable", "b": "taxable"})
            r = self._run(root)
            own, blend = (self._said_in(root, "a_gains.json.diag"),
                          self._said_in(root, ".blend_gains_wash.json.diag"))
            held = _list(root, "b")
        self.assertNotIn(_SAID, console(r))
        self.assertFalse(own)
        self.assertFalse(blend)
        self.assertEqual(held, {"SYN.TO": 40})

    def test_a_split_the_pooled_books_hold_nothing_of_is_said_once_by_the_pass_across(self):
        # b sold its 40 before the split: no account holds SYN.TO then.
        with tempfile.TemporaryDirectory() as d:
            root = _accounts_project(d, {"a": self._A, "b": (
                "BUYSELL 2025-01-02 10:00:00 SYN.TO 40 CAD 20 -800 0\n"
                "BUYSELL 2025-06-02 10:00:00 SYN.TO -40 CAD 10 400 0\n")},
                {"a": "taxable", "b": "taxable"})
            r = self._run(root)
            own, blend = (self._said_in(root, "a_gains.json.diag"),
                          self._said_in(root, ".blend_gains_wash.json.diag"))
            one = self._run(root, "--account", "a")
        self.assertEqual(console(r).count("Warning: Split: SYN.TO: the SPLIT of 2 scales no "
                                          "units: none held on 2025-06-10 (a: a.tt:1)"), 1,
                         console(r))
        self.assertFalse(own)
        self.assertTrue(blend)
        self.assertNotIn(_SAID, console(one))

    def test_a_second_account_with_no_inputs_yet_leaves_it_to_the_pass_across(self):
        # The project configures cash beside margin, with no file in it yet: the run skips
        # it and the pass across the accounts pools margin alone. One rule decides both
        # passes from the project's accounts: margin's own pass leaves it, that pass says it.
        with tempfile.TemporaryDirectory() as d:
            root = _accounts_project(d, {"margin": (
                "BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 -1000 0\n"
                "BUYSELL 2025-02-03 10:00:00 SYQ.TO -100 CAD 12 1200 0\n"
                "SPLIT 2025-03-03 09:30:00 SYQ.TO SYQ.TO 2\n")},
                {"margin": "taxable", "cash": "taxable"})
            r = self._run(root)
            own = self._said_in(root, "margin_gains.json.diag")
        self.assertEqual(console(r).count("Warning: Split: SYQ.TO: the SPLIT of 2 scales no "
                                          "units: none held on 2025-03-03 (margin.tt:3)"), 1,
                         console(r))
        self.assertFalse(own)

    def test_two_crypto_accounts_say_it_from_their_pass_across(self):
        # The crypto pass across two Canadian crypto accounts says a coin's split no account
        # holds, once, naming the account; a coin the other account holds is split there and
        # not said; neither account's own pass says either.
        with tempfile.TemporaryDirectory() as d:
            root = _accounts_project(d, {
                "coins": ("BUYSELL 2025-01-06 10:00:00 SYC 10 CAD 5 -50 0\n"
                          "SPLIT 2025-03-03 09:30:00 SYD SYD 2\n"
                          "SPLIT 2025-03-04 09:30:00 SYE SYE 2\n"),
                "coins2": "BUYSELL 2025-01-06 10:00:00 SYD 10 CAD 5 -50 0\n"},
                {"coins": "taxable", "coins2": "taxable"})
            cfg = root / "taxjson.toml"
            text = cfg.read_text()
            for name in ("coins", "coins2"):
                text = text.replace(f'[accounts."{name}"]\ntype = "taxable"\n',
                                    f'[accounts."{name}"]\ntype = "taxable"\ncrypto = true\n')
            cfg.write_text(text)
            r = self._run(root)
            own = self._said_in(root, "coins_gains.json.diag")
            across = self._said_in(root, ".cryptoblend_gains_wash.json.diag")
        out = console(r)
        # The file alone: a crypto account's book keeps no line map (TJ-5981).
        line = ("Warning: Split: SYE: the SPLIT of 2 scales no units: none held on 2025-03-04 "
                "(coins: coins.tt)")
        self.assertEqual(out.count(line), 1, out)
        self.assertGreater(out.index(line),
                           out.index("across crypto accounts"))
        self.assertNotIn("Split: SYD", out)
        self.assertFalse(own)
        self.assertTrue(across)

    def test_a_registered_accounts_split_after_its_sell_out_is_said_in_its_own_pass(self):
        # e11: the TFSA's own row follows its sell-out while margin holds the ticker. The TFSA's
        # own pass is the one walk of its pool: said there, once (true, and TJ-5972's noise).
        with tempfile.TemporaryDirectory() as d:
            root = _accounts_project(d, {
                "margin": ("BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 -1000 0\n"
                           "SPLIT 2025-03-03 09:30:00 SYQ.TO SYQ.TO 2\n"),
                "tfsa": ("BUYSELL 2025-01-06 10:00:00 SYQ.TO 50 CAD 10 -500 0\n"
                         "BUYSELL 2025-02-06 10:00:00 SYQ.TO -50 CAD 11 550 0\n"
                         "SPLIT 2025-03-03 09:30:00 SYQ.TO SYQ.TO 2\n")},
                {"margin": "taxable", "tfsa": "sheltered"})
            r = self._run(root)
            own = self._said_in(root, "tfsa_gains.json.diag")
            held = _list(root)
        self.assertEqual(console(r).count("Warning: Split: SYQ.TO: the SPLIT of 2 scales no "
                                          "units: none held on 2025-03-03 (tfsa.tt:3)"), 1,
                         console(r))
        self.assertTrue(own)
        self.assertEqual(held, {"SYQ.TO": 200})


if __name__ == "__main__":
    unittest.main()
