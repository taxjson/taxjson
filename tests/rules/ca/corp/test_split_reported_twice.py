"""Regression tests for GitHub issue #92 (area `split-dedup`): one split
reported twice (two sources, adjacent dates) must be ONE corporate event
in every walk of split events — the gains engine, the record-date holding
of a [[distributions]] row, the settle-lag re-denomination of a trade
straddling the split, and the per-account apportionment of a blended
pool. All data synthetic: fake tickers, fake account ids.

Formerly: test_fix_split_dedup"""
import json
import tempfile
from pathlib import Path
import unittest

from taxjson.model.transaction import TaxTransaction
from tax_rules import rule
from tax_rules.dual import cli_both, projects_both
from taxjson.rules import ids as R

_QT_HEADER = ("Transaction Date,Settlement Date,Action,Symbol,Description,"
              "Quantity,Price,Gross Amount,Commission,Net Amount,Currency,"
              "Account #,Activity Type,Account Type\n")


def _row(action, date, symbol, qty, *, settle=None, account="margin",
         time="10:00:00", **kw):
    return dict({"action": action, "date": date, "date_settle": settle or date,
                 "time": time, "symbol": symbol, "quantity": float(qty),
                 "account": account}, **kw)


def _book(account="margin", sym="SYNTH.TO"):
    """The issue's book: buy 1000, a 200-share sale executed BEFORE a 2:1
    split and settling after it, the split reported twice (06-03 and
    06-04), then the rest sold."""
    return [
        _row("BUYSELL", "2025-01-06", sym, 1000, settle="2025-01-07",
             account=account),
        _row("BUYSELL", "2025-06-02", sym, -200, settle="2025-06-05",
             account=account),
        _row("SPLIT", "2025-06-03", sym, 2, account=account,
             time="00:00:01", symbol_new=sym),
        _row("SPLIT", "2025-06-04", sym, 2, account=account,
             time="00:00:01", symbol_new=sym),
        _row("BUYSELL", "2025-09-02", sym, -1600, settle="2025-09-03",
             account=account),
    ]


class TestSharedSplitDedup(unittest.TestCase):
    """The one corporate-event dedup serves engine rows and dict rows."""

    @rule(R.CA_CORP_12)
    @rule(R.US_CORP_13)
    def test_dicts_and_engine_rows_dedupe_alike(self):
        from taxjson.lib.corporate_timeline import (SplitTimeline,
                                                    dedupe_split_events)
        rows = _book()
        kept = [t for t in dedupe_split_events(rows)
                if t["action"] == "SPLIT"]
        self.assertEqual([t["date"] for t in kept], ["2025-06-03"])
        objs = [TaxTransaction(**{k: v for k, v in r.items()})
                for r in rows]
        kept_o = [t for t in SplitTimeline.dedupe(objs)
                  if t.action == "SPLIT"]
        self.assertEqual([t.date for t in kept_o], ["2025-06-03"])

    @rule(R.CA_CORP_12)
    @rule(R.US_CORP_13)
    def test_earliest_copy_kept_whatever_the_row_order(self):
        from taxjson.lib.corporate_timeline import dedupe_split_events
        rows = list(reversed(_book()))
        kept = [t for t in dedupe_split_events(rows)
                if t["action"] == "SPLIT"]
        self.assertEqual([t["date"] for t in kept], ["2025-06-03"])

    @rule(R.CA_CORP_12)
    @rule(R.US_CORP_13)
    def test_per_account_keeps_each_accounts_copy(self):
        from taxjson.lib.corporate_timeline import dedupe_split_events
        rows = _book("A") + _book("B")
        g = [t for t in dedupe_split_events(rows) if t["action"] == "SPLIT"]
        p = [t for t in dedupe_split_events(rows, per_account=True)
             if t["action"] == "SPLIT"]
        self.assertEqual(len(g), 1)
        self.assertEqual(sorted(t["account"] for t in p), ["A", "B"])


class TestSettleLagCountsTheSplitOnce(unittest.TestCase):
    """Issue #92: the settle-lag factor multiplied by both copies."""

    @rule(R.CA_DIST_01, R.CA_CORP_12)
    @rule(R.US_DIST_01, R.US_CORP_13)
    def test_lag_factor_is_the_ratio_once(self):
        from taxjson.lib.unit_balance import _settle_lag_factors
        rows = _book()
        f = _settle_lag_factors(rows)
        self.assertEqual(list(f.values()), [2.0])
        self.assertIn(id(rows[1]), f)

    @rule(R.CA_DIST_01, R.CA_CORP_12)
    @rule(R.US_DIST_01, R.US_CORP_13)
    def test_record_date_holding(self):
        from taxjson.lib.unit_balance import balance_on
        # (1000 - 200) x 2: the 06-02 sale is not the record holder's
        # shares on 06-06 (it settled 06-05).
        self.assertAlmostEqual(balance_on(_book(), "SYNTH.TO",
                                          "2025-06-06"), 1600.0)
        self.assertAlmostEqual(balance_on(_book(), "SYNTH.TO",
                                          "2025-12-31"), 0.0)

    @rule(R.CA_DIST_01)
    @rule(R.US_DIST_01)
    def test_control_single_report(self):
        from taxjson.lib.unit_balance import balance_on
        rows = [r for r in _book() if r["date"] != "2025-06-04"]
        self.assertAlmostEqual(balance_on(rows, "SYNTH.TO", "2025-06-06"),
                               1600.0)


class TestSplitGainsApportionment(unittest.TestCase):
    """Issue #92, second output: the per-account apportionment of a
    blended (account-less) Canadian pool walks the account's own base
    book with the same helper."""

    @rule(R.CA_CORP_12)
    def test_account_share_of_blended_pool(self):
        from taxjson.bin.taxjson_split_gains import split_for_account
        # Account A: the issue's lagged sale and duplicate split, still
        # holding 600 post-split shares; account B: 500 pre-split shares.
        a = _book("A")[:-1] + [_row("BUYSELL", "2025-09-02", "SYNTH.TO",
                                    -1000, settle="2025-09-03",
                                    account="A")]
        b = [_row("BUYSELL", "2025-01-06", "SYNTH.TO", 500,
                  settle="2025-01-07", account="B"),
             _row("SPLIT", "2025-06-03", "SYNTH.TO", 2, account="B",
                  time="00:00:01", symbol_new="SYNTH.TO")]
        combined = {"transactions": [], "inventory": [
            {"symbol": "SYNTH.TO", "qty": 1600.0, "total_cost": 16000.0}],
            "summary": {"tax_date_basis": "settle", "year": 2025}}
        inv_a = split_for_account(combined, "A", a)["inventory"]
        inv_b = split_for_account(combined, "B", b)["inventory"]
        self.assertAlmostEqual(inv_a[0]["qty"], 600.0)
        self.assertAlmostEqual(inv_a[0]["total_cost"], 6000.0)
        self.assertAlmostEqual(inv_b[0]["qty"], 1000.0)


def _engine_row(action, date, qty, price=0.0, account="margin",
                sym="QZB.TO"):
    return TaxTransaction(action=action, date=date, date_settle=date,
                          time="09:30:00", symbol=sym, account=account,
                          currency="CAD", quantity=qty, price=price,
                          net_amount=abs(qty) * price)


def _across_books(taxable_day, other_day, sym="QZB.TO"):
    """Backlog TJ-5991: 40 bought at 10 and 20 at 5 on 02-04 (after the
    split), all 100 sold at 6; the taxable copy of the 2:1 split dated
    `taxable_day`, a registered account's (12 shares) `other_day`."""
    taxable = [_engine_row("BUYSELL", "2024-10-01", 40, 10, sym=sym),
               _engine_row("BUYSELL", "2025-02-04", 20, 5, sym=sym),
               _engine_row("SPLIT", taxable_day, 2, sym=sym),
               _engine_row("BUYSELL", "2025-05-01", -100, 6, sym=sym)]
    other = [_engine_row("BUYSELL", "2024-10-01", 12, 10, "rrsp", sym=sym),
             _engine_row("SPLIT", other_day, 2, account="rrsp", sym=sym)]
    return taxable, other


class TestOneSplitAcrossTheBooks(unittest.TestCase):
    """Backlog TJ-5991: the taxable, registered and affiliated books were
    deduped in turn, taxable first, so the taxable copy kept its own date
    when a registered account's copy was earlier: the split was applied
    after a post-split purchase and doubled it (gain 183.33, 20 shares
    left)."""

    def _gains(self, taxable, other, scope="sheltered"):
        import contextlib
        import io
        from taxjson.engine.ca.taxrules import CanadaTaxRules
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            res = CanadaTaxRules().compute_gains(
                taxable, **{scope + "_transactions": other})
        return (round(res["summary"]["total_gain"], 2),
                [(r["symbol"], r["qty"]) for r in res["inventory"]],
                err.getvalue())

    @rule(R.CA_CORP_12)
    def test_registered_copy_dated_first_applies_on_its_date(self):
        # Its own ticker: the note is said once per event and process.
        gain, held, said = self._gains(*_across_books(
            "2025-02-05", "2025-02-03", sym="QZD.TO"))
        self.assertEqual((gain, held), (100.0, []))
        self.assertIn("booked on two dates (2025-02-03 and 2025-02-05)", said)
        self.assertIn("applied ONCE, on 2025-02-03", said)

    @rule(R.CA_CORP_12)
    def test_affiliated_copy_dated_first_too(self):
        self.assertEqual(self._gains(*_across_books("2025-02-05", "2025-02-03"),
                                     scope="affiliated")[:2], (100.0, []))

    @rule(R.CA_CORP_12)
    def test_controls_taxable_first_or_same_day(self):
        for taxable_day, other_day in (("2025-02-03", "2025-02-05"),
                                       ("2025-02-03", "2025-02-03")):
            with self.subTest(taxable=taxable_day, other=other_day):
                self.assertEqual(self._gains(*_across_books(
                    taxable_day, other_day))[:2], (100.0, []))

    @rule(R.CA_CORP_12)
    def test_earliest_of_three_books(self):
        from taxjson.engine.ca.taxrules import CanadaTaxRules
        taxable, rrsp = _across_books("2025-02-05", "2025-02-04")
        affiliated = [_engine_row("BUYSELL", "2024-10-01", 5, 10, "spouse"),
                      _engine_row("SPLIT", "2025-02-03", 2, account="spouse")]
        res = CanadaTaxRules().compute_gains(taxable, rrsp, affiliated)
        self.assertEqual((round(res["summary"]["total_gain"], 2),
                          res["inventory"]), (100.0, []))

    @rule(R.CA_CORP_12)
    @rule(R.US_CORP_13)
    def test_the_taxable_row_is_kept_on_the_date_every_walk_keeps(self):
        # The engines' stage and a walk over the books' rows together
        # (split_copies, per security) keep one date: the earliest.
        from taxjson.engine.splits import _dedupe_corporate_splits_across
        from taxjson.lib.corporate_timeline import dedupe_split_events
        taxable, rrsp = _across_books("2025-02-05", "2025-02-03")
        spouse = [_engine_row("SPLIT", "2025-02-04", 2, account="spouse")]
        t, s, a = _dedupe_corporate_splits_across(taxable, rrsp, spouse)
        kept = [x for x in t + s + a if x.action == "SPLIT"]
        self.assertEqual([(x.account, x.date, x.date_settle, x.id)
                          for x in kept],
                         [("margin", "2025-02-03", "2025-02-03",
                           taxable[2].id)])
        self.assertEqual([x.date for x in dedupe_split_events(
            taxable + rrsp + spouse) if x.action == "SPLIT"], ["2025-02-03"])
        self.assertEqual(taxable[2].date, "2025-02-05")   # the input row as given
        self.assertEqual((len(t), len(s), len(a)), (4, 1, 0))

    @rule(R.CA_CORP_12)
    def test_a_chain_of_copies_is_one_event(self):
        # The registered copy (02-03) is within the week of the taxable
        # one (02-07), the second taxable account's (02-11) too, but not
        # of each other: one event, as the books were always grouped.
        sym = "QZC.TO"
        taxable = [_engine_row("BUYSELL", "2024-10-01", 40, 10, sym=sym),
                   _engine_row("SPLIT", "2025-02-07", 2, sym=sym),
                   _engine_row("BUYSELL", "2024-10-01", 10, 10, "cash", sym=sym),
                   _engine_row("SPLIT", "2025-02-11", 2, account="cash", sym=sym),
                   _engine_row("BUYSELL", "2025-05-01", -100, 6, sym=sym)]
        other = [_engine_row("BUYSELL", "2024-10-01", 12, 10, "rrsp", sym=sym),
                 _engine_row("SPLIT", "2025-02-03", 2, account="rrsp", sym=sym)]
        gain, held, said = self._gains(taxable, other)
        self.assertEqual((gain, held), (100.0, []))
        self.assertIn("booked on two dates (2025-02-03 and 2025-02-11)", said)

    @rule(R.CA_CORP_12)
    def test_a_rounded_copy_names_the_ratio_and_date_applied(self):
        sym = "QZR.TO"
        taxable = [_engine_row("BUYSELL", "2024-10-01", 30, 10, sym=sym),
                   _engine_row("BUYSELL", "2025-02-04", 7, 5, sym=sym),
                   _engine_row("SPLIT", "2025-02-05", 2.333333, sym=sym),
                   _engine_row("BUYSELL", "2025-05-01", -77, 6, sym=sym)]
        other = [_engine_row("BUYSELL", "2024-10-01", 12, 10, "rrsp", sym=sym),
                 _engine_row("SPLIT", "2025-02-03", 2.333333333, account="rrsp", sym=sym)]
        gain, _held, said = self._gains(taxable, other)
        self.assertEqual(gain, 127.0)
        self.assertIn("booked twice on 2025-02-03 and 2025-02-05 with ratios "
                      "2.333333 and 2.33333333", said)
        self.assertIn("applied ONCE, x2.333333 on 2025-02-03.", said)

    @rule(R.CA_CORP_12)
    def test_a_copy_settling_later_applies_on_its_date(self):
        # A hand row's settle date after its date: the split's moment is
        # its date, not the settle date (a buy on 02-06 is post-split).
        taxable = [_engine_row("BUYSELL", "2024-10-01", 40, 10),
                   _engine_row("SPLIT", "2025-02-05", 2),
                   _engine_row("BUYSELL", "2025-02-06", 20, 5),
                   _engine_row("BUYSELL", "2025-05-01", -100, 6)]
        rrsp = [_engine_row("BUYSELL", "2024-10-01", 12, 10, "rrsp"),
                TaxTransaction(action="SPLIT", date="2025-02-03",
                               date_settle="2025-02-07", time="09:30:00",
                               symbol="QZB.TO", account="rrsp", currency="CAD",
                               quantity=2)]
        self.assertEqual(self._gains(taxable, rrsp)[:2], (100.0, []))


def _rename(day, account, *, ratio=1.0, election="", settle=None):
    """A rename row ZZQ.TO -> ZZR.TO (made up), with its election."""
    extra = ({"corp_election": election, "corp_event_id": "m-" + account}
             if election else {})
    return TaxTransaction(action="SPLIT", date=day, date_settle=settle or day,
                          time="09:30:00", symbol="ZZQ.TO", symbol_new="ZZR.TO",
                          account=account, currency="CAD", quantity=ratio,
                          **extra)


def _trade(day, qty, price, account="margin", sym="ZZQ.TO", settle=None):
    return TaxTransaction(action="BUYSELL", date=day, date_settle=settle or day,
                          time="09:30:00", symbol=sym, account=account,
                          currency="CAD", quantity=qty, price=price,
                          net_amount=abs(qty) * price)


class TestARenameOnTwoDates(unittest.TestCase):
    """A rename or merger at one ratio that the taxable account and a
    registered (or affiliated) account report on two dates: where the
    taxable account still trades the old ticker between them, its own row
    says when the shares were renamed there (CA-CORP-12 keeps the earliest
    date for a split; moved to it, the rename stranded the shares bought
    between under the old ticker and the sale of the new ones went short)."""

    def _gains(self, taxable, sheltered=(), affiliated=()):
        import contextlib
        import io
        from taxjson.engine.ca.taxrules import CanadaTaxRules
        with contextlib.redirect_stderr(io.StringIO()):
            res = CanadaTaxRules().compute_gains(
                taxable, sheltered_transactions=list(sheltered),
                affiliated_transactions=list(affiliated))
        return (round(res["summary"]["total_gain"], 2),
                [(r["symbol"], r["qty"]) for r in res["inventory"]])

    @rule(R.CA_CORP_12)
    def test_old_ticker_bought_between_keeps_the_taxable_date(self):
        # On the registered row's own date too: a trade that day follows
        # a rename at the open.
        for elected, sheltered, day in (("rollover_s_85_1_5", "sheltered_default", "2025-02-04"),
                                        ("", "", "2025-02-04"),
                                        ("rollover_s_85_1_5", "sheltered_default", "2025-02-03")):
            with self.subTest(election=elected or "none", bought=day):
                taxable = [_trade("2024-10-01", 40, 10), _trade(day, 10, 10),
                           _rename("2025-02-05", "margin", election=elected),
                           _trade("2025-05-01", -50, 12, sym="ZZR.TO")]
                rrsp = [_trade("2024-10-01", 12, 10, "rrsp"),
                        _rename("2025-02-03", "rrsp", election=sheltered)]
                self.assertEqual(self._gains(taxable, rrsp), (100.0, []))

    @rule(R.CA_CORP_12)
    def test_a_trade_settling_between_is_not_refused(self):
        # Executed 01-31, settling 02-04: under the registered row's date
        # it straddled the rename and the run stopped.
        taxable = [_trade("2024-10-01", 40, 10),
                   _trade("2025-01-31", 10, 10, settle="2025-02-04"),
                   _rename("2025-02-05", "margin", election="rollover_s_85_1_5"),
                   _trade("2025-05-01", -50, 12, sym="ZZR.TO")]
        rrsp = [_trade("2024-10-01", 12, 10, "rrsp"),
                _rename("2025-02-03", "rrsp", election="sheltered_default")]
        self.assertEqual(self._gains(taxable, rrsp), (100.0, []))

    @rule(R.CA_CORP_12, R.CA_SL_07)
    def test_a_taxable_exchange_beside_two_other_rows_computes(self):
        # The taxable account sells the old shares and buys the new on
        # 02-05; the registered row is dated 02-05, an affiliated row
        # 02-03. Moved to 02-03, the taxable shares still held then had
        # no exchange row and the loss check stopped.
        taxable = [_trade("2024-10-01", 100, 10, sym="YYS.TO"),
                   _trade("2025-01-20", -100, 5, sym="YYS.TO"),
                   _trade("2024-10-01", 40, 10), _trade("2025-02-05", -40, 12),
                   _trade("2025-02-05", 40, 12, sym="ZZR.TO")]
        rrsp = [_trade("2024-10-01", 20, 10, "rrsp"),
                _rename("2025-02-05", "rrsp", election="sheltered_default")]
        spouse = [_trade("2024-10-01", 5, 10, "spouse"),
                  _rename("2025-02-03", "spouse", election="rollover_s_85_1_5")]
        self.assertEqual(self._gains(taxable, rrsp, spouse), (-420.0, [("ZZR.TO", 40.0)]))

    @rule(R.CA_CORP_12)
    def test_new_ticker_sold_between_still_takes_the_earliest_date(self):
        # Control: the taxable rows trade the NEW ticker between the dates
        # (it was renamed there by then): the earliest date stands.
        taxable = [_trade("2024-10-01", 40, 10),
                   _rename("2025-02-05", "margin", election="rollover_s_85_1_5"),
                   _trade("2025-02-04", -40, 12, sym="ZZR.TO")]
        rrsp = [_trade("2024-10-01", 12, 10, "rrsp"),
                _rename("2025-02-03", "rrsp", election="sheltered_default")]
        self.assertEqual(self._gains(taxable, rrsp), (80.0, []))


    @rule(R.CA_CORP_12, R.CA_SL_07)
    def test_the_registered_rows_date_brings_the_exchange_into_a_window(self):
        # A loss on ZZR.TO on 01-04; the taxable exchange row is dated
        # 02-05 (day 32), the registered one 02-03 (day 30). The event is
        # on 02-03, inside the window, as with both rows on 02-03: the 60
        # shares received deny 300.00, 100.00 of it for good.
        def books(margin_day):
            taxable = [_trade("2024-10-01", 100, 10, sym="ZZR.TO"),
                       _trade("2025-01-04", -100, 5, sym="ZZR.TO"),
                       _trade("2024-10-01", 40, 10),
                       _rename(margin_day, "margin", election="rollover_s_85_1_5")]
            rrsp = [_trade("2024-10-01", 20, 10, "rrsp"),
                    _rename("2025-02-03", "rrsp", election="sheltered_default")]
            return taxable, rrsp
        import contextlib
        import io
        from taxjson.engine.ca.taxrules import CanadaTaxRules
        for margin_day in ("2025-02-05", "2025-02-03"):
            with self.subTest(taxable_row=margin_day):
                taxable, rrsp = books(margin_day)
                with contextlib.redirect_stderr(io.StringIO()):
                    res = CanadaTaxRules().compute_gains(taxable, sheltered_transactions=rrsp)
                self.assertEqual(round(res["summary"]["total_gain"], 2), -200.0)
                self.assertEqual(round(res["summary"]["total_disallowed"], 2), 300.0)
                self.assertEqual([(r["symbol"], r["qty"], round(r["total_cost"], 2))
                                  for r in res["inventory"]], [("ZZR.TO", 40.0, 600.0)])

class TestARenameOnTwoTaxableDates(unittest.TestCase):
    """A rename at one ratio that two taxable rows report on two dates
    (two accounts, or one account twice): where an account trades the
    old ticker after the earlier row and up to the later one, before
    its own rename row, the later row says when the shares were renamed;
    with the new ticker traded in that span too, the evidence conflicts:
    the earlier date stands and the run says so. An account's rows on or
    after its own rename row are its late rows, which a RENAME line's
    `late=` governs (a separate security while undeclared), not
    evidence."""

    def _gains(self, taxable, sheltered=()):
        import contextlib
        import io
        from taxjson.engine.ca.taxrules import CanadaTaxRules
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            res = CanadaTaxRules().compute_gains(taxable, sheltered_transactions=list(sheltered))
        return (round(res["summary"]["total_gain"], 2),
                [(r["symbol"], r["qty"]) for r in res["inventory"]], err.getvalue())

    @rule(R.CA_CORP_12)
    def test_old_ticker_bought_between_takes_the_later_row(self):
        # Cash's row 02-03, margin's 02-05; margin buys 10 of the old
        # ticker on 02-04: on cash's date they were stranded and the sale
        # of all 55 went 10 short (gain 90.00).
        el = "rollover_s_85_1_5"
        for case in ("two accounts", "an rrsp row earlier still",
                     "bought before, settling between", "bought on the earlier row's day",
                     "the new ticker sold on the later row's day",
                     "bought by an account with no row of its own"):
            with self.subTest(case=case):
                bought = {"bought before, settling between":
                          _trade("2025-01-31", 10, 10, settle="2025-02-04"),
                          "bought on the earlier row's day": _trade("2025-02-03", 10, 10),
                          "bought by an account with no row of its own":
                          _trade("2025-02-04", 10, 10, account="joint"),
                          }.get(case, _trade("2025-02-04", 10, 10))
                sales = ([_trade("2025-02-05", -5, 12, sym="ZZR.TO"),
                          _trade("2025-05-01", -50, 12, sym="ZZR.TO")]
                         if case.startswith("the new ticker") else
                         [_trade("2025-05-01", -55, 12, sym="ZZR.TO")])
                taxable = [_trade("2024-10-01", 40, 10), bought,
                           _rename("2025-02-05", "margin", election=el),
                           _trade("2024-10-01", 5, 10, account="cash"),
                           _rename("2025-02-03", "cash", election=el), *sales]
                rrsp = ([_trade("2024-10-01", 12, 10, "rrsp"),
                         _rename("2025-02-02", "rrsp", election="sheltered_default")]
                        if case == "an rrsp row earlier still" else [])
                gain, inv, _err = self._gains(taxable, rrsp)
                self.assertEqual((gain, inv), (110.0, []))

    @rule(R.CA_CORP_12)
    def test_an_accounts_row_after_its_own_rename_row_is_its_late_row(self):
        # The old ticker bought on or after the buying account's own
        # rename row: margin booking the rename twice (02-03 and 02-05)
        # and buying on 02-04; cash, the earlier account, buying on
        # 02-04; or margin buying on 02-05, its own row's day. That
        # purchase is the account's late row (a separate security while
        # no RENAME line says `late=fold`), not a sign the shares were
        # renamed later: the rename stays on 02-03, as before, the
        # purchase apart and the sale of all 55 10 short, with the
        # engine's line on it.
        el = "rollover_s_85_1_5"
        for case, second, buyer, day in (
                ("one account twice", "margin", "margin", "2025-02-04"),
                ("the earlier account buys", "cash", "cash", "2025-02-04"),
                ("bought on its own row's day", "cash", "margin", "2025-02-05")):
            with self.subTest(case=case):
                from taxjson.lib.once import forget_all
                forget_all()            # each case says its line
                taxable = [_trade("2024-10-01", 40, 10),
                           _trade(day, 10, 10, account=buyer),
                           _rename("2025-02-05", "margin", election=el),
                           _trade("2024-10-01", 5, 10, account=second),
                           _rename("2025-02-03", second, election=el),
                           _trade("2025-05-01", -55, 12, sym="ZZR.TO")]
                gain, inv, err = self._gains(taxable)
                self.assertEqual((gain, inv), (90.0, [("ZZR.TO", -10.0), ("ZZQ.TO", 10.0)]))
                self.assertIn(f"ZZQ.TO trades on {day}, after its rename to ZZR.TO on "
                              "2025-02-03", err)
                self.assertNotIn("the rename to ZZR.TO is booked on", err)

    @rule(R.CA_CORP_12)
    def test_a_trade_settling_after_its_own_accounts_rename_row_stops_as_before(self):
        # Bought 01-31, settling 02-04, in the account that books the
        # rename on 02-03 and again on 02-05: the trade straddles its own
        # account's earlier row, so it is no sign of the later date and
        # the run stops as it did (another account's such trade moves
        # it: test_old_ticker_bought_between_takes_the_later_row).
        from taxjson.engine.ca.taxrules import SplitStraddlesSettlementError
        el = "rollover_s_85_1_5"
        taxable = [_trade("2024-10-01", 40, 10),
                   _trade("2025-01-31", 10, 10, settle="2025-02-04"),
                   _rename("2025-02-05", "margin", election=el),
                   _rename("2025-02-03", "margin", election=el),
                   _trade("2025-05-01", -50, 12, sym="ZZR.TO")]
        with self.assertRaises(SplitStraddlesSettlementError):
            self._gains(taxable)

    @rule(R.CA_CORP_12)
    def test_a_third_row_later_still_does_not_move_it_further(self):
        # Rows on 02-03 (cash), 02-05 (margin) and 02-07 (joint); margin
        # buys the old ticker on 02-04 and sells the new one on 02-06:
        # renamed on 02-05, margin's row, the first on or after the
        # purchase (on 02-07 the sale of 02-06 would come before it).
        el = "rollover_s_85_1_5"
        taxable = [_trade("2024-10-01", 40, 10), _trade("2025-02-04", 10, 10),
                   _rename("2025-02-05", "margin", election=el),
                   _trade("2024-10-01", 5, 10, account="cash"),
                   _rename("2025-02-03", "cash", election=el),
                   _trade("2024-10-01", 5, 10, account="joint"),
                   _rename("2025-02-07", "joint", election=el),
                   _trade("2025-02-06", -10, 12, sym="ZZR.TO"),
                   _trade("2025-05-01", -50, 12, sym="ZZR.TO")]
        gain, inv, err = self._gains(taxable)
        self.assertEqual((gain, inv), (120.0, []))
        self.assertNotIn("ATTENTION", err)

    @rule(R.CA_CORP_12)
    def test_both_tickers_traded_between_keep_the_earlier_row_and_say_so(self):
        # Margin also sells 5 of the NEW ticker on 02-04: the rows
        # disagree on when it was renamed. The earlier date stands (the
        # old shares bought on 02-04 stay apart, as before) and an
        # ATTENTION line, which the run shows, names both rows.
        def tr(day, qty, price, account="margin", sym="ZZE.TO", time="09:30:00"):
            return TaxTransaction(action="BUYSELL", date=day, date_settle=day, time=time,
                                  symbol=sym, account=account, currency="CAD",
                                  quantity=qty, price=price, net_amount=abs(qty) * price)

        def rn(day, account):
            return TaxTransaction(action="SPLIT", date=day, date_settle=day, time="09:30:00",
                                  symbol="ZZE.TO", symbol_new="ZZF.TO", account=account,
                                  currency="CAD", quantity=1.0)
        # On the earlier row's own day a sale of the new ticker conflicts
        # too: moved later, it would come before the rename.
        new_sale = {"between": tr("2025-02-04", -5, 12, sym="ZZF.TO", time="10:00:00"),
                    "on the earlier row's day": TaxTransaction(
                        action="BUYSELL", date="2025-02-03", date_settle="2025-02-06",
                        time="10:00:00", symbol="ZZF.TO", account="cash", currency="CAD",
                        quantity=-5, price=12, net_amount=60)}
        for case, sale in new_sale.items():
            with self.subTest(new_ticker_sold=case):
                from taxjson.lib.once import forget_all
                forget_all()            # each case says its line
                taxable = [tr("2024-10-01", 40, 10), tr("2025-02-04", 10, 10), sale,
                           rn("2025-02-05", "margin"), tr("2024-10-01", 5, 10, account="cash"),
                           rn("2025-02-03", "cash"), tr("2025-05-01", -40, 12, sym="ZZF.TO")]
                gain, inv, err = self._gains(taxable)
                self.assertEqual((gain, inv), (90.0, [("ZZE.TO", 10.0)]))
                self.assertIn("warning: ATTENTION: split: ZZE.TO: the rename to ZZF.TO is booked "
                              "on 2025-02-03 (cash) and on 2025-02-05 (margin), and the taxable "
                              "accounts trade both ZZE.TO and ZZF.TO between: applied on "
                              "2025-02-03", err)

    @rule(R.CA_CORP_12)
    def test_a_registered_row_first_is_unchanged(self):
        # The registered row earlier, one taxable row: its own row's date
        # stands where the old ticker trades between (as before), the
        # registered date where nothing does.
        rrsp = [_trade("2024-10-01", 12, 10, "rrsp"),
                _rename("2025-02-03", "rrsp", election="sheltered_default")]
        bought = [_trade("2024-10-01", 40, 10), _trade("2025-02-04", 10, 10),
                  _rename("2025-02-05", "margin", election="rollover_s_85_1_5"),
                  _trade("2025-05-01", -50, 12, sym="ZZR.TO")]
        sold_new = [_trade("2024-10-01", 40, 10),
                    _rename("2025-02-05", "margin", election="rollover_s_85_1_5"),
                    _trade("2025-02-04", -40, 12, sym="ZZR.TO")]
        self.assertEqual(self._gains(bought, rrsp)[:2], (100.0, []))
        self.assertEqual(self._gains(sold_new, rrsp)[:2], (80.0, []))


def _project_work(files, accounts):
    """`tjs run` on made-up .tt lines: (exit code, its output, {work/
    file: its JSON document}, the project folder's TemporaryDirectory)."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    td = tempfile.TemporaryDirectory()
    accounts_files_project(td.name, accounts=accounts, files=files)
    code, out, err = inproc(td.name, "run", "--no-input")
    docs = {}
    for f in sorted(Path(td.name, "work").rglob("*.json")):
        try:
            docs[str(f.relative_to(td.name))] = json.loads(f.read_text())
        except ValueError:
            pass
    return code, out + err, docs, td


class TestTwoTaxableAccountsThroughTheRun(unittest.TestCase):
    """Two taxable accounts dating one event differently, through `tjs
    run`: each account's holdings are the pool's, and the gains files
    name a moved copy only where an account's walk needs it."""

    def _list(self, td):
        from _support.cli_inproc import inproc
        code, out, _err = inproc(td, "list", "--json")
        self.assertEqual(code, 0)
        return {(r["account"], r["symbol"]): (r["qty"], r["cost"]) for r in json.loads(out)["rows"]}

    @rule(R.CA_CORP_12, R.CA_ACB_03)
    def test_a_split_the_later_account_trades_before(self):
        code, out, docs, td = _project_work({
            "margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                           "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n",
            "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                         "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 20 CAD 5 -100 0\n"
                         "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZQ.TO 2\n"
                         "BUYSELL 2025-05-01 09:30:00 ZZQ.TO -10 CAD 6 60 0\n"},
            {"margin": "taxable", "cash": "taxable"})
        self.addCleanup(td.cleanup)
        self.assertEqual(code, 0, out[-2000:])
        self.assertNotIn("per-account split accounts for", out)
        rows = self._list(td.name)
        self.assertEqual((rows[("margin", "ZZQ.TO")], rows[("cash", "ZZQ.TO")]),
                         ((80.0, 400.0), (30.0, 150.0)))

    @rule(R.CA_CORP_12, R.CA_ACB_03)
    def test_a_rename_the_later_account_trades_the_old_ticker_before(self):
        # Cash's rename row 02-03, margin's 02-05, margin buys 10 of the
        # old ticker on 02-04: renamed on 02-05, nothing stranded; the
        # pool is 30 ZZR.TO at 300.00 (was 20 at 200.00 and 10 ZZQ.TO
        # at 100.00), each account's share the pool's, no warning. With
        # a copy of 02-03 of margin's own, the purchase follows margin's
        # own rename row: its late row, a separate security while no
        # RENAME line says otherwise (the run says so), as before.
        margin = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                  "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                  "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZR.TO 1\n"
                  "BUYSELL 2025-05-01 09:30:00 ZZR.TO -25 CAD 12 300 0\n")
        cash = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 5 CAD 10 -50 0\n"
                "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZR.TO 1\n")
        own = {"margin/z_fix.tt": "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZR.TO 1\n"}
        late = "ATTENTION: 1 trade(s) in ZZQ.TO after its rename to ZZR.TO on 2025-02-03"
        for extra, pool_now, margins in (
                ({}, [("ZZR.TO", 30.0, 300.0)], {("margin", "ZZR.TO"): (25.0, 250.0)}),
                (own, [("ZZR.TO", 20.0, 200.0), ("ZZQ.TO", 10.0, 100.0)],
                 {("margin", "ZZR.TO"): (15.0, 150.0), ("margin", "ZZQ.TO"): (10.0, 100.0)})):
            with self.subTest(margins_own_earlier_copy=bool(extra)):
                code, out, docs, td = _project_work(
                    {"margin/a.tt": margin, "cash/c.tt": cash, **extra},
                    {"margin": "taxable", "cash": "taxable"})
                self.addCleanup(td.cleanup)
                self.assertEqual(code, 0, out[-2000:])
                self.assertNotIn("per-account split accounts for", out)
                (self.assertIn if extra else self.assertNotIn)(late, out)
                pool = [(r["symbol"], r["qty"], round(r["total_cost"], 2))
                        for r in docs["work/.blend_gains_wash.json"]["inventory"]]
                self.assertEqual(pool, pool_now)
                rows = self._list(td.name)
                self.assertEqual({k: v for k, v in rows.items() if k[0] in ("margin", "cash")},
                                 {**margins, ("cash", "ZZR.TO"): (5.0, 50.0)})

    @rule(R.CA_CORP_12, R.CA_ACB_RENAME)
    def test_a_declared_late_row_beside_two_rename_rows(self):
        # Margin books the rename on 02-03 and 02-05 and buys 10 of the
        # old ticker on 02-04, after its own earlier row: a late row,
        # booked as its RENAME line says (`late=separate` the default
        # while undeclared, with the run's ATTENTION), and the rename
        # stays on 02-03.
        margin = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                  "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                  "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZR.TO 1\n"
                  "BUYSELL 2025-05-01 09:30:00 ZZR.TO -25 CAD 12 300 0\n")
        apart = {("margin", "ZZR.TO"): (15.0, 150.0), ("margin", "ZZQ.TO"): (10.0, 100.0)}
        late = "ATTENTION: 1 trade(s) in ZZQ.TO after its rename to ZZR.TO on 2025-02-03"
        for declared, held in (("late=separate", apart), ("", apart),
                               ("late=fold", {("margin", "ZZR.TO"): (25.0, 250.0)})):
            with self.subTest(declared=declared or "undeclared"):
                files = {"margin/a.tt": margin,
                         "margin/z_fix.tt": "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZR.TO 1\n"}
                if declared:
                    files["margin/renames.tt"] = f"RENAME 2025-02-03 ZZQ.TO ZZR.TO {declared}\n"
                code, out, docs, td = _project_work(files, {"margin": "taxable"})
                self.addCleanup(td.cleanup)
                self.assertEqual(code, 0, out[-2000:])
                (self.assertNotIn if declared else self.assertIn)(late, out)
                self.assertIn("applied ONCE, on 2025-02-03", out)
                self.assertEqual(self._list(td.name), held)
                pool = {("margin", r["symbol"]): (r["qty"], round(r["total_cost"], 2))
                        for r in docs["work/.blend_gains_wash.json"]["inventory"]}
                self.assertEqual(pool, held)

    @rule(R.CA_CORP_12, R.CA_ACB_RENAME)
    def test_the_earlier_accounts_late_row_stays_apart(self):
        # Cash's rename row 02-03, margin's 02-05; cash buys 5 of the old
        # ticker on 02-04, after its own row, declared `late=separate`
        # (and undeclared, the default): its late row, not a sign of
        # margin's date. The rename stays on 02-03 and the purchase
        # apart, in the pool and in cash's files alike.
        cash = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 5 CAD 10 -50 0\n"
                "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZR.TO 1\n"
                "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 5 CAD 10 -50 0\n")
        margin = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                  "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZR.TO 1\n"
                  "BUYSELL 2025-05-01 09:30:00 ZZR.TO -25 CAD 12 300 0\n")
        for declared in ("late=separate", ""):
            with self.subTest(declared=declared or "undeclared"):
                files = {"margin/a.tt": margin, "cash/c.tt": cash}
                if declared:
                    files["cash/renames.tt"] = f"RENAME 2025-02-03 ZZQ.TO ZZR.TO {declared}\n"
                code, out, docs, td = _project_work(files, {"margin": "taxable", "cash": "taxable"})
                self.addCleanup(td.cleanup)
                self.assertEqual(code, 0, out[-2000:])
                self.assertNotIn("per-account split accounts for", out)
                pool = [(r["symbol"], r["qty"], round(r["total_cost"], 2))
                        for r in docs["work/.blend_gains_wash.json"]["inventory"]]
                self.assertEqual(pool, [("ZZR.TO", 20.0, 200.0), ("ZZQ.TO", 5.0, 50.0)])
                cash_now = [(r["symbol"], r["qty"], round(r["total_cost"], 2))
                            for r in docs["work/cash_gains_wash.json"]["inventory"]]
                self.assertEqual(cash_now, [("ZZR.TO", 5.0, 50.0), ("ZZQ.TO", 5.0, 50.0)])
                self.assertEqual(self._list(td.name),
                                 {("cash", "ZZR.TO"): (5.0, 50.0), ("cash", "ZZQ.TO"): (5.0, 50.0),
                                  ("margin", "ZZR.TO"): (15.0, 150.0)})

    @rule(R.CA_CORP_12)
    def test_conflicting_rows_are_said_on_the_terminal(self):
        # Between the two rename rows margin buys the old ticker and cash
        # sells the new one: the earlier date stands, the old shares stay
        # apart (pool and account alike, so no per-account warning), and
        # the run says why on the terminal, not only in the .sum.
        code, out, docs, td = _project_work({
            "margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZG.TO 40 CAD 10 -400 0\n"
                           "BUYSELL 2025-02-04 09:30:00 ZZG.TO 10 CAD 10 -100 0\n"
                           "SPLIT 2025-02-05 00:00:00 ZZG.TO ZZH.TO 1\n",
            "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZG.TO 5 CAD 10 -50 0\n"
                         "SPLIT 2025-02-03 00:00:00 ZZG.TO ZZH.TO 1\n"
                         "BUYSELL 2025-02-04 10:00:00 ZZH.TO -3 CAD 12 36 0\n"},
            {"margin": "taxable", "cash": "taxable"})
        self.addCleanup(td.cleanup)
        self.assertEqual(code, 0, out[-2000:])
        self.assertIn("ZZG.TO: the rename to ZZH.TO is booked on 2025-02-03 (cash) and on "
                      "2025-02-05 (margin), and the taxable accounts trade both ZZG.TO and "
                      "ZZH.TO between: applied on 2025-02-03", out)
        pool = sorted((r["symbol"], r["qty"]) for r in docs["work/.blend_gains_wash.json"]["inventory"])
        self.assertEqual(pool, [("ZZG.TO", 10.0), ("ZZH.TO", 42.0)])

    @rule(R.CA_CORP_12)
    def test_an_accounts_own_two_copies_write_no_split_dates(self):
        # One account books its own split twice (02-03, 02-05), alone or
        # beside an RRSP's copy of 02-03: its walk keeps its earliest
        # copy, the engine's date, so no work/ file names a moved copy.
        own = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                              "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 20 CAD 5 -100 0\n"
                              "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZQ.TO 2\n"
                              "BUYSELL 2025-05-01 09:30:00 ZZQ.TO -50 CAD 6 300 0\n",
               "margin/z_fix.tt": "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"}
        rrsp = {"rrsp/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                             "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"}
        for files, accounts in ((own, {"margin": "taxable"}),
                                ({**own, **rrsp}, {"margin": "taxable", "rrsp": "sheltered"})):
            with self.subTest(accounts=sorted(accounts)):
                code, out, docs, td = _project_work(files, accounts)
                self.addCleanup(td.cleanup)
                self.assertEqual(code, 0, out[-2000:])
                self.assertEqual([f for f, d in docs.items()
                                  if isinstance(d, dict) and "split_dates" in d], [])
                self.assertEqual(self._list(td.name)[("margin", "ZZQ.TO")], (50.0, 250.0))

def _apportioned(accounts, taxable, rrsp):
    """Each taxable account's inventory as taxjson-split-gains apportions
    the engine's pool (the books as JSON rows, the pool's rows every
    taxable account's), with the pool's own."""
    import contextlib
    import io
    from taxjson.bin.taxjson_split_gains import split_for_account
    from taxjson.engine.ca.taxrules import CanadaTaxRules
    with contextlib.redirect_stderr(io.StringIO()):
        res = CanadaTaxRules().compute_gains(taxable, sheltered_transactions=rrsp)
    rows = [t.to_dict() for t in taxable]
    pool = [(r["symbol"], r["qty"], round(r["total_cost"], 2)) for r in res["inventory"]]
    return pool, {a: [(r["symbol"], r["qty"], round(r["total_cost"], 2))
                      for r in split_for_account(
                          res, a, [t for t in rows if t["account"] == a], rows)["inventory"]]
                  for a in accounts}


class TestTheAccountsShareIsThePools(unittest.TestCase):
    """Backlog TJ-5991, after the fix: the engine split the pool on the
    registered copy's earlier date, but each account's share was walked
    on its own copy's date, so the account held the 20 shares bought
    between twice over (70 at 350.00 beside a pool of 50 at 250.00), in
    its gains file and `tjs list`, with a warning on every run."""

    def _books(self, cash=()):
        taxable = [_engine_row("BUYSELL", "2024-10-01", 40, 10, sym="ZZQ.TO"),
                   _engine_row("BUYSELL", "2025-02-04", 20, 5, sym="ZZQ.TO"),
                   _engine_row("SPLIT", "2025-02-05", 2, sym="ZZQ.TO"),
                   _engine_row("BUYSELL", "2025-05-01", -50, 6, sym="ZZQ.TO")] + list(cash)
        rrsp = [_engine_row("BUYSELL", "2024-10-01", 12, 10, "rrsp", sym="ZZQ.TO"),
                _engine_row("SPLIT", "2025-02-03", 2, account="rrsp", sym="ZZQ.TO")]
        return taxable, rrsp

    @rule(R.CA_CORP_12, R.CA_ACB_03)
    def test_one_taxable_account_holds_the_pool(self):
        pool, each = _apportioned(("margin",), *self._books())
        self.assertEqual(pool, [("ZZQ.TO", 50.0, 250.0)])
        self.assertEqual(each, {"margin": [("ZZQ.TO", 50.0, 250.0)]})

    @rule(R.CA_CORP_12, R.CA_ACB_03)
    def test_two_taxable_accounts_add_up_to_the_pool(self):
        between = (_engine_row("BUYSELL", "2025-02-04", 10, 5, "cash", sym="ZZQ.TO"),)
        own_copy = (_engine_row("SPLIT", "2025-02-06", 2, account="cash", sym="ZZQ.TO"),)
        # Its own copy later still, or none (the pool's copy walked for it).
        for cash_buy, copy in (((), own_copy), (between, own_copy), (between, ())):
            with self.subTest(cash_trades_between=bool(cash_buy), own_copy=bool(copy)):
                cash = [_engine_row("BUYSELL", "2024-10-01", 10, 10, "cash", sym="ZZQ.TO"),
                        *cash_buy, *copy]
                pool, each = _apportioned(("margin", "cash"), *self._books(cash))
                held = each["margin"] + each["cash"]
                self.assertEqual(sum(q for _s, q, _c in held), pool[0][1])
                self.assertEqual(round(sum(c for _s, _q, c in held), 2), pool[0][2])
                self.assertEqual(each["margin"], [("ZZQ.TO", 50.0, 250.0)])

    @rule(R.CA_CORP_12)
    def test_through_tjs_run_and_list(self):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        with tempfile.TemporaryDirectory() as td:
            accounts_files_project(td, accounts={"margin": "taxable", "rrsp": "sheltered"}, files={
                "margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                               "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 20 CAD 5 -100 0\n"
                               "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZQ.TO 2\n"
                               "BUYSELL 2025-05-01 09:30:00 ZZQ.TO -50 CAD 6 300 0\n",
                "rrsp/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                             "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"})
            code, out, err = inproc(td, "run", "--no-input")
            self.assertEqual(code, 0, err[-2000:])
            self.assertNotIn("per-account split accounts for", out + err)
            code, out, _err = inproc(td, "list", "--json")
            rows = {(r["account"], r["symbol"]): (r["qty"], r["cost"])
                    for r in json.loads(out)["rows"]}
            self.assertEqual(rows[("margin", "ZZQ.TO")], (50.0, 250.0))
            # On a date: the account's shares counted on the split's
            # applied date too, as the pool's (100 at 500.00 after the
            # RRSP's copy of 02-03, the margin purchase of 02-04 included),
            # not on its own copy's 02-05 (120 at 600.00; backlog TJ-6029).
            for day in ("2025-02-04", "2025-04-01"):
                with self.subTest(date=day):
                    code, out, err = inproc(td, "list", "--date", day, "--json")
                    self.assertEqual(code, 0, err[-2000:])
                    rows = {(r["account"], r["symbol"]): (r["qty"], r["cost"])
                            for r in json.loads(out)["rows"]}
                    self.assertEqual(rows[("margin", "ZZQ.TO")], (100.0, 500.0))


    @rule(R.CA_CORP_12, R.CA_ACB_03)
    def test_list_on_a_date_walks_the_pools_copy_on_its_applied_date(self):
        # A second taxable account with no copy of its own: its shares
        # are split by the pool's copy (margin's), applied on the RRSP's
        # 02-03. On 04-01 the pool holds 130 at 650.00: margin 100 at
        # 500.00, cash 30 at 150.00 (not 40 at 200.00 on margin's 02-05).
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        with tempfile.TemporaryDirectory() as td:
            accounts_files_project(td, accounts={"margin": "taxable", "cash": "taxable",
                                                 "rrsp": "sheltered"}, files={
                "margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                               "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 20 CAD 5 -100 0\n"
                               "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZQ.TO 2\n",
                "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                             "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 10 CAD 5 -50 0\n",
                "rrsp/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                             "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"})
            code, out, err = inproc(td, "run", "--no-input")
            self.assertEqual(code, 0, err[-2000:])
            code, out, err = inproc(td, "list", "--date", "2025-04-01", "--json")
            self.assertEqual(code, 0, err[-2000:])
            rows = {(r["account"], r["symbol"]): (r["qty"], r["cost"])
                    for r in json.loads(out)["rows"]}
            self.assertEqual((rows[("margin", "ZZQ.TO")], rows[("cash", "ZZQ.TO")]),
                             ((100.0, 500.0), (30.0, 150.0)))

def _simple(account="A", sym="QZS.TO", second="2025-06-04"):
    """Buy 100, a 2:1 split reported twice (06-03 and `second`), then
    nothing else: 200 shares held after the split."""
    return [
        _row("BUYSELL", "2025-01-06", sym, 100, account=account),
        _row("SPLIT", "2025-06-03", sym, 2, account=account,
             time="00:00:01"),
        _row("SPLIT", second, sym, 2, account=account, time="00:00:01"),
    ]


class TestOtherSplitWalksCountOnce(unittest.TestCase):
    """The sweep for issue #92: every other walk that scales positions by
    a split's ratio asks the same split_copies rule."""

    @rule(R.CA_CORP_12)
    @rule(R.US_CORP_13)
    def test_positions_on_two_accounts(self):
        # `tjs sanity` walks a group of accounts keyed by symbol:
        # each account's copy of the split is the same event.
        from taxjson.lib.positions_check import positions_on
        rows = _simple("A") + _simple("B", second="2025-06-03")
        self.assertAlmostEqual(positions_on(rows, "2025-12-31")["QZS.TO"],
                               400.0)

    @rule(R.CA_CORP_12)
    def test_export_coverage_open_positions(self):
        from datetime import date
        from taxjson.lib.export_coverage import open_positions
        self.assertEqual(open_positions(_simple(), date(2025, 12, 31)),
                         [("QZS.TO", 200.0)])

    @rule(R.CA_CORP_12)
    def test_edge_cases_walk(self):
        from taxjson.lib.edge_cases import _walk
        from datetime import date
        rows = [dict(r, _acct=r["account"]) for r in _simple()]
        pos = _walk(rows, lambda r: date.fromisoformat(r["date"]))
        self.assertAlmostEqual(pos[("A", "QZS.TO")], 200.0)

    @rule(R.CA_CORP_12)
    def test_cross_listing_radar_held(self):
        from datetime import date
        from taxjson.lib.xlist_loss_radar import _held_at
        self.assertAlmostEqual(_held_at(_simple(), date(2025, 12, 31),
                                        "canada"), 200.0)

    @rule(R.CA_CORP_12)
    def test_lint_crosslistings_net(self):
        from taxjson.bin.taxjson_lint_crosslistings import _net_by_symbol
        rows = [dict(r, _src="a.json") for r in _simple()]
        net = _net_by_symbol(rows)[0]
        self.assertAlmostEqual(net["QZS.TO"], 200.0)

    @rule(R.CA_CORP_12)
    def test_renames_carried_quantity(self):
        from taxjson.lib.renames import _walk_states
        rows = _simple() + [_row("SPLIT", "2025-08-01", "QZS.TO", 1,
                                 account="A", symbol_new="QZN.TO")]
        snaps = _walk_states(rows)
        self.assertEqual(snaps[id(rows[-1])][0], 200.0)

    @rule(R.CA_CORP_12)
    @rule(R.US_CORP_13)
    def test_option_walks(self):
        from taxjson.lib.option_close_check import unbacked_option_closes
        opt = "QZS250919C00010000"
        rows = [TaxTransaction(**r) for r in (
            _row("BUYSELL", "2025-01-06", opt, 1, account="A"),
            _row("SPLIT", "2025-06-03", opt, 2, account="A"),
            _row("SPLIT", "2025-06-04", opt, 2, account="A"),
            _row("BUYSELL", "2025-07-01", opt, -3, account="A",
                 open_close="C"))]
        # 2 contracts after the one split: a close of 3 sells more than
        # is held and is flagged (with the split doubled, 4 "backed" it).
        got = unbacked_option_closes(rows)
        self.assertEqual([(g["symbol"], g["quantity"]) for g in got],
                         [(opt, -3.0)])

    @rule(R.CA_CORP_12)
    def test_splits_view_second_copy_changes_nothing(self):
        from taxjson.lib.corp_views import _held
        self.assertAlmostEqual(_held(_simple(), "QZS.TO", "2025-12-31",
                                     True), 200.0)


def _files(country):
    sym, ccy, tt_sym = (("SYNTH.TO", "CAD", "SYNTH.TO") if country == "canada"
                        else ("SYNTH", "USD", "SYNTH.US"))
    csv = _QT_HEADER + "".join(
        f"{d},{s},{a},{sym},Synthetic,{q},{p},{g},0,{n},{ccy},"
        f"99900001,Trades,Individual\n"   # pii-ok: synthetic account
        for d, s, a, q, p, g, n in (
            ("2025-01-06", "2025-01-07", "Buy", 1000, 10, 10000, -10000),
            ("2025-06-02", "2025-06-05", "Sell", -200, 15, 3000, 3000),
            ("2025-09-02", "2025-09-03", "Sell", -1600, 10, 16000, 16000)))
    tt = (f"SPLIT 2025-06-03 00:00:01 {tt_sym} {tt_sym} 2\n"
          f"SPLIT 2025-06-04 00:00:01 {tt_sym} {tt_sym} 2\n")
    return {"inputs/margin/questrade.csv": csv,
            "inputs/margin/splits.tt": tt}, tt_sym


class TestIssue92EndToEnd(unittest.TestCase):
    """The issue's synthetic repro through `tjs run`, both countries:
    duplicate split reports + a sale settling across the split + a
    reinvested per-share distribution + a later sale."""

    @rule(R.CA_DIST_01, R.CA_CORP_12)
    @rule(R.US_DIST_01, R.US_CORP_13)
    def test_distribution_and_gains(self):
        from taxjson.lib import country as C
        with tempfile.TemporaryDirectory() as td:
            projects = {}
            for c in C.COUNTRIES:
                files, tt_sym = _files(c)
                # One project per country (each with its own listing).
                p = projects_both(
                    f"{td}/{c}", files=files,
                    tail=("[[distributions]]\n"
                          f'symbol = "{tt_sym}"\n'
                          "record_date = 2025-06-06\n"
                          "per_share = 0.5\n"))
                projects[c] = p[c]
            runs = cli_both(projects, "run", "--no-input")
            for c, r in runs.items():
                self.assertEqual(r.returncode, 0, f"{c}: {r.stderr[-2000:]}")
            for c, root in projects.items():
                base = json.loads((root / "work" / "margin_base.json")
                                  .read_text())
                txs = base["transactions"] if isinstance(base, dict) \
                    else base
                adj = [t for t in txs if t.get("action") == "ADJUST"
                       and str(t.get("id") or "").startswith("DIST-")]
                self.assertEqual(len(adj), 1, c)
                self.assertAlmostEqual(abs(float(adj[0]["net_amount"])),
                                       800.0, msg=c)
                # The run's wash radar walks the same split (the radar's
                # own settle-lag step): everything was sold, so no
                # position is left — a doubled factor left a short.
                radar = json.loads((root / "reports" /
                                    "wash_radar_margin.json").read_text())
                held = [r.get("taxable_qty") for sec in radar["sections"]
                        for r in sec["rows"]
                        if abs(float(r.get("taxable_qty") or 0)) > 1e-9]
                self.assertEqual(held, [], c)
            sums = cli_both(projects, "sum", "--json")
            for c, r in sums.items():
                self.assertEqual(r.returncode, 0, f"{c}: {r.stderr[-2000:]}")
                out = r.stdout[r.stdout.index("{"):]
                acc = json.loads(out)["accounts"][0]
                self.assertAlmostEqual(acc["realized"], 8200.0, msg=c)


if __name__ == "__main__":
    unittest.main()
