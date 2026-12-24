"""A SPLIT that meets no lots when it applies scales none, and the units it is of keep their
count: the US walk says so, in the Canadian engine's words (backlog TJ-5970; Canada's,
TJ-5945, TJ-5946). A hand .tt SPLIT line dated before the purchase, a split after a sell-out,
a split row on a listing the books hold none of beside another listing that holds units, a
merger of nothing. Not said: a split that meets lots, long or short; a rename at a ratio of
1; an option series' row; a sheltered book's split row the taxable walk applies to its lots
(that account's own pass says its own); the person's own .tt line booking the same split on
the listing that holds the lots, unless the account's export row books it there too; a
row of a rename to another security (TJ-5945's family). Where the project has several
taxable accounts, each one's own pass leaves the word to the pass across the accounts
(--pooled-elsewhere, TJ-5973's rule for both countries), which says it once on the console,
naming the account. A warning, never a figure: the counts are the same as before. Synthetic
data only: made-up tickers."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from _qa_project import console, project, tj
from _support.filing_coverage_project import _project as _typed_project
from tax_rules import rule
from taxjson.engine.us.taxrules import USATaxRules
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


def _run(book, sheltered=(), **kw):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        res = USATaxRules().compute_gains(list(book), sheltered_transactions=list(sheltered),
                                          **kw)
    return res, err.getvalue()


def _held(res):
    return {p['symbol']: p['qty'] for p in res['inventory']}


def _trade(date, symbol, qty, net, account='margin', time='10:00:00', source=''):
    return TaxTransaction(action='BUYSELL', date=date, time=time, symbol=symbol,
                          quantity=qty, price=abs(net / qty), net_amount=net,
                          currency='USD', account=account, source=source)


def _split(date, old, new, ratio, account='margin', time='09:30:00',
           source='broker_2025.csv'):
    """A SPLIT row: an export's (`source` an export's name) or the person's .tt line."""
    return TaxTransaction(action='SPLIT', date=date, time=time, symbol=old, symbol_new=new,
                          quantity=ratio, account=account, currency='USD', source=source)


def _hand(date, old, new, ratio, account='margin', time='00:00:00'):
    return _split(date, old, new, ratio, account, time, source='hand.tt')


@rule(R.US_CORP_01)
class TestASplitThatMeetsNoLots(unittest.TestCase):
    """The US walk's check, on the engine: a taxable SPLIT whose lots, long and short, hold no
    units when it applies, at a ratio other than 1, is said once: the verdict first, the
    symbol, the ratio, the day, the row's file, each other listing of the ticker that holds
    units with both readings of it, and a split after a sell-out still read by the wash-sale
    rule."""

    def test_a_hand_split_dated_before_the_purchase_is_said(self):
        # The backlog's repro: 100 held, the line a day before the purchase.
        book = [_trade('2025-01-06', 'SYQ.US', 100, -1000, source='hand.tt'),
                _hand('2025-01-05', 'SYQ.US', 'SYQ.US', 1.5)]
        res, err = _run(book)
        self.assertEqual(_said(err), [
            "warning: ATTENTION: split: SYQ.US: the SPLIT of 1.5 scales no units: none held on "
            "2025-01-05 (hand.tt)"])
        self.assertIn(f"  If you held SYQ.US on the split's day: date this line on that day if "
                      f"it is not, else {_MISSING}. If you had sold them before it, no units are "
                      f"scaled and the line stays: within 30 days of a loss the wash-sale rule "
                      f"still reads it.", err)
        self.assertNotIn("superficial", err)
        self.assertEqual(_held(res), {'SYQ.US': 100})       # no figure moves

    def test_a_split_after_the_holding_was_sold_out_is_said(self):
        book = [_trade('2025-01-06', 'SYQ.US', 100, -1000),
                _trade('2025-02-03', 'SYQ.US', -100, 1200),
                _split('2025-03-03', 'SYQ.US', 'SYQ.US', 2.0)]
        res, err = _run(book)
        self.assertEqual(_said(err), [
            "warning: ATTENTION: split: SYQ.US: the SPLIT of 2 scales no units: none held on "
            "2025-03-03 (broker_2025.csv)"])
        self.assertIn(f"  If you held SYQ.US on the split's day, {_MISSING}. If you had sold them "
                      f"before it, no units are scaled and the row stays: within 30 days of a "
                      f"loss the wash-sale rule still reads it.", err)
        self.assertEqual(res['summary']['total_gain'], 200.0)

    def test_another_listing_that_holds_units_is_named_with_both_readings(self):
        book = [_trade('2025-02-03', 'YYS.US', 100, -300),
                _split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5)]
        res, err = _run(book)
        self.assertEqual(_said(err), [
            "warning: ATTENTION: split: YYS.TO: the SPLIT of 1.5 scales no units: none held on "
            "2025-04-01 while YYS.US holds units (broker_2025.csv)"])
        self.assertIn(f"  If YYS.US is the same security as YYS.TO, the split is of its units: "
                      f"book it on YYS.US too, as a hand .tt SPLIT line on the split's own day. "
                      f"If not, you held units of YYS.TO that the books do not: {_MISSING}.", err)
        self.assertEqual(_held(res), {'YYS.US': 100})

    def test_another_listing_short_is_named_short(self):
        book = [_trade('2025-02-03', 'YYS.US', -40, 120),
                _split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5)]
        _res, err = _run(book)
        self.assertIn("none held on 2025-04-01 while YYS.US is short", err)

    def test_only_a_listing_of_the_same_ticker_holding_units_is_named(self):
        book = [_trade('2025-01-06', 'ZZQ.US', 100, -300),
                _trade('2025-02-03', 'YYS.US', 100, -300),
                _trade('2025-03-03', 'YYS.US', -100, 400),
                _split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5)]
        _res, err = _run(book)
        self.assertEqual(_said(err), [
            "warning: ATTENTION: split: YYS.TO: the SPLIT of 1.5 scales no units: none held on "
            "2025-04-01 (broker_2025.csv)"])

    def test_a_merger_of_nothing_is_said(self):
        book = [_trade('2025-01-06', 'ZZT.US', 100, -1000),
                _split('2025-03-03', 'SYR.US', 'SYS.US', 0.5)]
        _res, err = _run(book)
        self.assertEqual(_said(err), [
            "warning: ATTENTION: split: SYR.US: the SPLIT of 0.5 into SYS.US scales and moves no "
            "units: none held on 2025-03-03 (broker_2025.csv)"])

    def test_a_split_the_other_listing_books_says_this_rows_units_are_missing(self):
        # The export's split row on each listing, the TO one on a listing holding nothing,
        # walked before or after the US one; the person's line beside the export's row there
        # does not answer it (nothing silent while units are missing, TJ-5974).
        for us_time in ('00:00:00', '23:00:00'):
            for hand in (False, True):
                with self.subTest(us_row=us_time, hand=hand):
                    book = [_trade('2025-01-10', 'SYQ.US', 50, -500),
                            _split('2025-04-01', 'SYQ.TO', 'SYQ.TO', 1.5, time='12:00:00'),
                            _split('2025-04-01', 'SYQ.US', 'SYQ.US', 1.5, time=us_time)]
                    if hand:
                        book.insert(1, _hand('2025-04-01', 'SYQ.US', 'SYQ.US', 1.5))
                    res, err = _run(book)
                    self.assertEqual(len(_said_of(err, 'SYQ.TO')), 1, err)
                    self.assertIn("  The same split is booked on SYQ.US: the units of SYQ.TO this "
                                  "row is of are not in the books, and their purchase is missing "
                                  "(`tjs find-missing-history`).", err)
                    self.assertNotIn("same security", err)
                    self.assertEqual(_held(res), {'SYQ.US': 75})

    def test_the_same_split_booked_by_another_accounts_row(self):
        # Lots per account: a's export books the split on YYS.US, which a and b hold; b's
        # export books it on YYS.TO, which no one holds. The walk names b's account.
        for a_time in ('00:00:00', '23:00:00'):
            with self.subTest(a_row=a_time):
                book = [_trade('2025-02-03', 'YYS.US', 50, -150, account='a'),
                        _trade('2025-02-03', 'YYS.US', 100, -300, account='b'),
                        _split('2025-04-01', 'YYS.US', 'YYS.US', 1.5, 'a', a_time),
                        _split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'b', '12:00:00')]
                res, err = _run(book, per_account_basis=True)
                self.assertEqual(len(_said(err)), 1, err)
                self.assertIn(
                    "warning: ATTENTION: split: YYS.TO: the SPLIT of 1.5 scales no units: none "
                    "held on 2025-04-01 while YYS.US holds units (b: broker_2025.csv)\n"
                    "  The same split is booked on YYS.US by another account's row: if YYS.US is "
                    "the same security as YYS.TO, its units, this account's among them, are split "
                    "and nothing is needed; if not, units of YYS.TO the books do not hold: their "
                    "purchase is missing (`tjs find-missing-history`).", err)
                self.assertEqual(sum(_held_rows(res, 'YYS.US')), 225)

    def test_a_line_off_the_splits_day_with_a_trade_between_does_not_answer_it(self):
        # The person's line on YYS.US dated 04-05 books the 04-03 sale before the split: no
        # answer to the export's row on YYS.TO. On the split's own day it answers.
        for line_day, said, held in (('2025-04-05', 1, 100), ('2025-04-01', 0, 150)):
            with self.subTest(line=line_day):
                book = [_trade('2025-02-03', 'YYS.US', 100, -300),
                        _trade('2025-04-03', 'YYS.US', -50, 75),
                        _split('2025-04-01', 'YYS.TO', 'YYS.TO', 2.0),
                        _hand(line_day, 'YYS.US', 'YYS.US', 2.0)]
                res, err = _run(book)
                self.assertEqual(len(_said_of(err, 'YYS.TO')), said, err)
                self.assertEqual(_held(res).get('YYS.US'), held)

    def test_a_line_on_the_empty_listing_beside_the_brokers_row_is_told_to_go(self):
        book = [_trade('2025-02-03', 'YYS.US', 100, -300),
                _split('2025-04-01', 'YYS.US', 'YYS.US', 1.5),
                _hand('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, time='12:00:00')]
        res, err = _run(book)
        self.assertEqual(len(_said_of(err, 'YYS.TO')), 1, err)
        self.assertIn("If you wrote this line for the split the broker books on YYS.US, delete "
                      "it. If this line is misdated, date it on the split's own day.", err)
        self.assertEqual(_held(res), {'YYS.US': 150})

    def test_said_once_beside_the_compensation_planners_walk(self):
        # A payment in lieu on a short makes the engine walk the book twice (the planner's
        # silent walk, then the booking walk): the word is the booking walk's, once.
        book = [_trade('2025-01-06', 'ZZS.US', -100, 1000),
                TaxTransaction(action='DIVIDEND_IN_LIEU', date='2025-01-15', symbol='ZZS.US',
                               net_amount=-20, gross_amount=-20, currency='USD',
                               account='margin'),
                _trade('2025-01-21', 'ZZS.US', 100, -900),
                _split('2025-04-01', 'SYQ.US', 'SYQ.US', 2.0)]
        _res, err = _run(book)
        self.assertEqual(len(_said(err)), 1, err)

    def test_another_accounts_line_does_not_answer_it(self):
        # b's line books the split on YYS.US, which b holds; a's export row on YYS.TO is a's.
        book = [_trade('2025-02-03', 'YYS.US', 100, -300, account='b'),
                _split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, 'a', '12:00:00'),
                _hand('2025-04-01', 'YYS.US', 'YYS.US', 1.5, 'b')]
        _res, err = _run(book, per_account_basis=True)
        self.assertEqual(len(_said_of(err, 'YYS.TO')), 1, err)

    def test_a_rename_to_another_security_does_not_answer_it(self):
        # A row renaming ZZQ.TO to ZZB.TO meets nothing; the person's line renaming ZZQ.US to
        # ZZR.US the same day scales the holding. Two renames to different securities are two
        # events: the line does not answer the row, as a plain split line does not. A rename
        # to another listing of the row's target (ZZB.US) is the same split and answers it.
        for new, said in (('ZZR.US', 1), ('ZZQ.US', 1), ('ZZB.US', 0)):
            with self.subTest(line_renames_to=new):
                res, err = _run([_trade('2025-02-03', 'ZZQ.US', 100, -300),
                                 _split('2025-04-01', 'ZZQ.TO', 'ZZB.TO', 2.0, time='12:00:00'),
                                 _hand('2025-04-01', 'ZZQ.US', new, 2.0)])
                self.assertEqual(len(_said_of(err, 'ZZQ.TO')), said, err)
                self.assertEqual(_held(res), {new: 200})

    def test_a_rename_line_moved_to_the_open_keeps_its_line(self):
        # The person's line renaming YYM.US into YYN.US, whose target traded earlier that day:
        # the walk takes it at the open (`renames_at_open`, US-DATE-13), as a copy that kept
        # the loader's line mark: named by its line, as Canada names it (TJ-5971).
        for buy_time, place in (('10:00:00', 'hand.tt:3'), ('18:00:00', 'hand.tt:3')):
            with self.subTest(target_bought=buy_time):
                line = _hand('2025-05-02', 'YYM.US', 'YYN.US', 2.0, time='16:00:00')
                line._tt_lines = (('/made/up/margin/hand.tt', 3),)
                _res, err = _run([_trade('2025-05-02', 'YYN.US', 10, -100, time=buy_time),
                                  line])
                said = _said_of(err, 'YYM.US')
                self.assertEqual(len(said), 1, err)
                self.assertTrue(said[0].endswith(f'({place})'), said[0])

    def test_a_pass_that_applies_no_wash_sale_rule_names_none(self):
        # A crypto account's pass applies no wash-sale rule (§1091 reaches no digital asset:
        # --no-wash): the split after a sell-out is said without the rule's clause.
        book = [_trade('2025-01-06', 'SYQ.US', 100, -1000), _trade('2025-02-03', 'SYQ.US', -100, 1200),
                _hand('2025-03-03', 'SYQ.US', 'SYQ.US', 2.0)]
        for wash, clause in ((True, True), (False, False)):
            with self.subTest(detect_wash_sales=wash):
                _res, err = _run(book, detect_wash_sales=wash)
                self.assertEqual(len(_said(err)), 1, err)
                self.assertEqual("wash-sale rule" in err, clause, err)
                self.assertEqual("If you had sold them before it, no units are scaled." in err,
                                 not clause, err)


def _held_rows(res, symbol):
    return [p['qty'] for p in res['inventory'] if p['symbol'] == symbol]


@rule(R.US_CORP_01)
class TestASplitThatScalesLotsIsNotSaid(unittest.TestCase):
    """Silent where the split meets lots, where it scales nothing by design, where it is
    another book's, and where the person's own line books it on the listing holding the
    lots."""

    def test_a_split_of_held_lots(self):
        res, err = _run([_trade('2025-01-06', 'SYQ.US', 100, -1000),
                         _split('2025-03-03', 'SYQ.US', 'SYQ.US', 2.0)])
        self.assertEqual(_said(err), [])
        self.assertEqual(_held(res), {'SYQ.US': 200})

    def test_a_split_of_a_short(self):
        res, err = _run([_trade('2025-01-06', 'SYQ.US', -100, 1000),
                         _split('2025-03-03', 'SYQ.US', 'SYQ.US', 2.0)])
        self.assertEqual(_said(err), [])

    def test_a_rename_of_nothing_at_a_ratio_of_1(self):
        _res, err = _run([_trade('2025-01-06', 'ZZT.US', 100, -1000),
                          _split('2025-03-03', 'SYR.US', 'SYS.US', 1.0)])
        self.assertEqual(_said(err), [])

    def test_an_option_series_adjustment_of_a_closed_series(self):
        # The contract's adjustment of a series closed before it: not the shares' word.
        _res, err = _run([_trade('2025-01-06', 'SYQ251219C00010000.US', 1, -100),
                          _trade('2025-02-06', 'SYQ251219C00010000.US', -1, 150),
                          _split('2025-03-03', 'SYQ251219C00010000.US', 'SYQ251219C00005000.US',
                                 2.0)])
        self.assertEqual(_said(err), [])

    def test_a_sheltered_books_split_row(self):
        # An IRA's split row reaches the taxable walk (US-CORP-13), which holds none: the
        # IRA's own pass says its own.
        ira = [_trade('2025-01-06', 'SYQ.US', 100, -1000, account='ira'),
               _split('2025-03-03', 'SYQ.US', 'SYQ.US', 2.0, account='ira')]
        _res, err = _run([_trade('2025-01-06', 'ZZT.US', 100, -1000)], sheltered=ira)
        self.assertEqual(_said(err), [])

    def test_the_same_split_on_the_listing_that_holds_by_a_hand_line_either_order(self):
        for hand_time in ('00:00:00', '23:00:00'):
            with self.subTest(hand=hand_time):
                res, err = _run([_trade('2025-02-03', 'YYS.US', 100, -300),
                                 _split('2025-04-01', 'YYS.TO', 'YYS.TO', 1.5, time='12:00:00'),
                                 _hand('2025-04-01', 'YYS.US', 'YYS.US', 1.5, time=hand_time)])
                self.assertEqual(_said(err), [], err)
                self.assertEqual(_held(res), {'YYS.US': 150})


def _two_accounts(b_book):
    return ('[accounts.b]\ntype = "taxable"\n', {
        "margin/hand.tt": ("SPLIT 2024-06-10 09:30:00 SYN.US SYN.US 2\n"
                           "BUYSELL 2024-01-05 10:00:00 ZZZ.US 1 USD 20 -20 0\n"),
        "b/b.tt": b_book})


@rule(R.US_CORP_01)
class TestSaidByTheRun(unittest.TestCase):
    """End to end in a made-up US project (`tjs run`): the warning on the console once, in
    the account's own gains .diag and its .sum; `run --strict` is not stopped by it; no count
    moves. Several taxable accounts: a split reaches every account's lots in the pass across
    the accounts, which says it where no account holds the units, once on the console,
    naming the account; each account's own pass leaves it there (--pooled-elsewhere, TJ-5973's
    rule for both countries)."""

    def _run(self, root, *extra):
        r = tj(root, "run", "--no-input", *extra, check=False)
        self.assertEqual(r.returncode, 0, console(r))
        return r

    def test_one_account(self):
        with tempfile.TemporaryDirectory() as d:
            root = project(d, "p", {"margin/hand.tt": (
                "BUYSELL 2024-01-06 10:00:00 SYQ.US 100 USD 10 -1000 0\n"
                "SPLIT 2024-01-05 00:00:00 SYQ.US SYQ.US 1.5\n")}, country="usa")
            r = self._run(root)
            diag = (root / "work" / "margin_gains.json.diag").read_text()
            summary = (root / "reports" / "margin.sum").read_text()
            strict = tj(root, "run", "--no-input", "--strict", check=False)
            held = tj(root, "list", "margin")
        head = "SYQ.US: the SPLIT of 1.5 scales no units: none held on 2024-01-05"
        self.assertEqual(console(r).count(f"Warning: Split: {head}"), 1, console(r))
        # The line named by its file and line (TJ-5971).
        self.assertIn(f"warning: ATTENTION: split: {head} (hand.tt:2)", diag)
        self.assertIn(f"warning: ATTENTION: split: {head} (hand.tt:2)", summary)
        self.assertEqual(strict.returncode, 0, console(strict))
        self.assertRegex(console(held), r"SYQ\.US\s+100\s")

    def test_two_accounts_the_pass_across_says_it(self):
        # margin's line splits SYN.US, which only b holds. While b holds some, the books the
        # figures come from scale b's lots by it (`tjs list b`: 40): nothing is said, by
        # margin's own pass either (the review's us2). Once b sold out before it, it scales
        # nothing in any account: said once, by the pass across, naming the account (us2x).
        head = "SYN.US: the SPLIT of 2 scales no units: none held on 2024-06-10"
        for b_sold, said, b_held in ((20, False, 40), (40, True, None)):
            with self.subTest(b_sold=b_sold):
                with tempfile.TemporaryDirectory() as d:
                    extra, files = _two_accounts(
                        "BUYSELL 2024-01-02 10:00:00 SYN.US 40 USD 20 -800 0\n"
                        f"BUYSELL 2024-06-02 10:00:00 SYN.US -{b_sold} USD 10 {b_sold * 10} 0\n")
                    root = project(d, "p", files, country="usa", extra_accounts=extra)
                    r = self._run(root)
                    own, blend = (p.read_text() if p.exists() else "" for p in (
                        root / "work" / "margin_gains.json.diag",
                        root / "work" / ".blend_gains_wash.json.diag"))
                    own_sum = (root / "reports" / "margin.sum").read_text()
                    wash = (root / "reports" / "b_wash.sum").read_text()
                    held = console(tj(root, "list", "b"))
                self.assertEqual(console(r).count("Warning: Split:"), int(said), console(r))
                self.assertEqual(f"Warning: Split: {head} (margin: hand.tt:1)" in console(r),
                                 said, console(r))
                # Neither account's own pass says it: the pass across the accounts does.
                self.assertNotIn(_SAID, own)
                self.assertNotIn(_SAID, own_sum)
                self.assertEqual(f"split: {head} (margin: hand.tt:1)" in blend, said, blend)
                self.assertEqual("(margin: hand.tt:1)" in wash, said, wash)
                if b_held:
                    self.assertRegex(held, rf"SYN\.US\s+{b_held}\s")


@rule(R.US_CORP_01)
class TestThePassAcrossTheAccountsSaysIt(unittest.TestCase):
    """One fact, one answer in a run (TJ-5973's rule, both countries'): an account's own pass
    of several taxable accounts (`pooled_elsewhere`, taxjson-gains --pooled-elsewhere) leaves
    the word to the pass across the accounts. `tjs run` passes the flag to a taxable
    account's own pass where the project configures more than one taxable equity account, or
    more than one crypto account once a move of coins joins them (US-CRYPTO-05); otherwise
    each crypto account's own pass says its own. No figure moves."""

    _BOOK = [_trade('2025-01-06', 'SYQ.US', 100, -1000),
             _trade('2025-02-03', 'SYQ.US', -100, 1200),
             _split('2025-03-03', 'SYQ.US', 'SYQ.US', 2.0)]

    def test_an_accounts_own_pass_leaves_it(self):
        res, err = _run(self._BOOK)
        res_p, err_p = _run(self._BOOK, pooled_elsewhere=True)
        self.assertEqual(len(_said_of(err, 'SYQ.US')), 1, err)
        self.assertEqual(_said(err_p), [], err_p)
        self.assertEqual(json.dumps(res, sort_keys=True, default=str),
                         json.dumps(res_p, sort_keys=True, default=str))

    def test_the_run_passes_the_flag_by_the_projects_accounts(self):
        from taxjson.pipeline.stages import _pooled_elsewhere
        # Crypto accounts: passed across only once a move of coins joins them (a moves
        # file, `tjs run`'s own test), and not one that keeps its TRANSFER rows.
        two = {"a": "taxable", "b": "taxable"}
        cases = ((two, "a", False, (), False, True),
                 ({"a": "taxable"}, "a", False, (), False, False),
                 ({"a": "taxable", "ira": "sheltered"}, "a", False, (), False, False),
                 ({"a": "taxable", "b": "taxable", "ira": "sheltered"}, "ira", False, (), False,
                  False),
                 (two, "a", True, (), False, False),
                 (two, "a", True, ("b",), False, True),
                 (two, "a", True, ("b",), True, False),
                 ({"a": "taxable"}, "a", True, ("a",), False, False))
        for types, name, crypto, moved, transfers, want in cases:
            with self.subTest(types=types, account=name, crypto=crypto, moved=moved,
                              transfers=transfers), tempfile.TemporaryDirectory() as d:
                root = _typed_project(Path(d) / "proj", 2025, types)
                if crypto:
                    cfg = root / "taxjson.toml"
                    cfg.write_text(cfg.read_text().replace(
                        'type = "taxable"\n', 'type = "taxable"\ncrypto = true\n'))
                for n in moved:
                    (root / "work").mkdir(exist_ok=True)
                    (root / "work" / f"{n}_own_moves.json").write_text("{}\n")
                c = SimpleNamespace(work=root / "work", taxable=types[name] == "taxable",
                                    crypto=crypto, transfers=transfers)
                self.assertIs(_pooled_elsewhere(c, "usa"), want)

    def test_the_gains_tool_takes_the_flag(self):
        from _support.cli_inproc import tool_inproc
        from taxjson.bin import taxjson_gains
        from taxjson.lib import pipeline as PL
        with mock.patch.object(sys, 'argv', ['taxjson-gains', '--country', 'usa',
                                             '--pooled-elsewhere', 'book.json']), \
                contextlib.redirect_stderr(io.StringIO()):
            req = taxjson_gains._request(taxjson_gains._parse_args())
        self.assertIs(PL.engine_keywords(req).get('pooled_elsewhere'), True)
        rows = [t.to_dict() for t in self._BOOK]
        with tempfile.TemporaryDirectory() as d:
            book = Path(d) / "a_base.json"
            book.write_text(json.dumps({"transactions": rows}))
            (code, out, err), (code_p, out_p, err_p) = (
                tool_inproc(taxjson_gains.main,
                            ["--country", "usa", "--taxable", *flag, str(book)],
                            prog="taxjson-gains")
                for flag in ((), ("--pooled-elsewhere",)))
        self.assertEqual((code, code_p), (0, 0), err + err_p)
        self.assertEqual(len(_said_of(err, "SYQ.US")), 1, err)
        self.assertEqual(_said(err_p), [], err_p)
        self.assertEqual(out, out_p)



def _crypto_project(d, move, acoin_sold):
    """Two taxable US crypto accounts (Coinbase rows, made-up coins): bkr's hand line splits
    SYD, which only acoin holds (bought 2025-06-02; sold 2025-07-15 if `acoin_sold`); with
    `move`, bkr sends acoin 1 SYC, so the run carries lots across the two (US-CRYPTO-05)."""
    from _support.cb_send_projects import CB_HEADER, _proj
    bkr = [CB_HEADER, "u1,2025-05-01 12:00:00 UTC,Buy,SYC,1,USD,100,100,100,0,Bought 1 SYC\n"]
    acoin = [CB_HEADER]
    if move:
        bkr.append("u2,2025-07-01 12:00:00 UTC,Send,SYC,1,USD,105,105,105,0,Sent 1 SYC\n")
        acoin.append("v1,2025-07-01 13:00:00 UTC,Receive,SYC,1,USD,105,105,105,0,"
                     "Received 1 SYC\n")
    acoin.insert(1, "v2,2025-06-02 12:00:00 UTC,Buy,SYD,10,USD,5,50,50,0,Bought 10 SYD\n")
    if acoin_sold:
        acoin.append("v3,2025-07-15 12:00:00 UTC,Sell,SYD,10,USD,6,60,60,0,Sold 10 SYD\n")
    return _proj(d, {"bkr": {"cb_bkr.csv": "".join(bkr),
                             "hand.tt": "SPLIT 2025-08-01 09:30:00 SYD SYD 2\n"},
                     "acoin": {"cb_acoin.csv": "".join(acoin)}}, country="usa")


@rule(R.US_CORP_01)
class TestCryptoAccountsJoinedByAMove(unittest.TestCase):
    """US crypto accounts are passed across together only once a move of coins joins them
    (`tjs run`'s own test, stages `us_crypto_carried`): then the split reaches every
    account's lots there, and that pass says the word, as for equity accounts; without a
    move each account's own pass says its own. No wash-sale rule applies to crypto, so the
    word names none."""

    def test_the_pass_across_says_it_where_the_run_carries_lots(self):
        from _support.crypto_sends import _cli
        head = "SYD: the SPLIT of 2 scales no units: none held on 2025-08-01"
        for move, acoin_sold, said, across, held in ((True, False, 0, False, 20),
                                                     (True, True, 1, True, None),
                                                     (False, False, 1, False, 10)):
            with self.subTest(move=move, acoin_sold=acoin_sold):
                with tempfile.TemporaryDirectory() as d:
                    root, home = _crypto_project(d, move, acoin_sold)
                    r = _cli(root, home, "run", "--no-input")
                    out = r.stdout + r.stderr
                    own = root / "work" / "bkr_gains.json.diag"
                    own = own.read_text() if own.exists() else ""
                    listed = _cli(root, home, "list", "acoin")
                self.assertEqual(r.returncode, 0, out[-3000:])
                self.assertEqual(out.count(f"split: {head}"), said, out[-3000:])
                if said:
                    self.assertIn(f"split: {head} ({'bkr: ' if across else ''}hand.tt", out)
                    self.assertNotIn("wash-sale rule still reads it", out)
                # Where the run carries lots across, bkr's own pass leaves it to that pass.
                self.assertEqual(_SAID in own, said == 1 and not across, own)
                if held:
                    self.assertRegex(listed.stdout, rf"SYD\s+{held}\s", listed.stdout)


if __name__ == "__main__":
    unittest.main()
