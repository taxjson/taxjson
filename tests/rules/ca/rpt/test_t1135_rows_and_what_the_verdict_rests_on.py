"""Which row of the T1135 a holding is, the units an account abroad holds
long, what cash in transit costs each day, and the costs the threshold test
may rest on (backlog TJ-6506, TJ-6507, TJ-6509, TJ-6511, TJ-6512, TJ-6514,
TJ-6515, TJ-6516, TJ-6520, TJ-6521, TJ-1129).

Every book is SYNTHETIC: made-up tickers, ids and small amounts. The gains
and the cost timeline are the engine's own.
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tax_rules import rule
from taxjson.rules import ids as R
from _support.fx_cash_build import build, tt

from taxjson.bin import taxjson_t1135 as T
from taxjson.lib import t1135_cash as TC
from taxjson.lib.country import CANADA
from taxjson.lib.pipeline import (UNCONVERGED_CALLER, engine_request,
                                  run_gains)
from taxjson.lib.t1135_rows import Rows
from taxjson.lib.tx_load import coerce_transaction_row

ABROAD = {"a": "USA"}
A, B, C = "a/manual", "b/manual", "c/manual"


def _row(action, date, symbol, qty, net, account="a", settle=None, **kw):
    return {"action": action, "date": date, "date_settle": settle or date,
            "time": "10:00:00", "symbol": symbol, "quantity": qty,
            "net_amount": net, "currency": "CAD", "account": account,
            "price": abs(net / qty) if qty else 0,
            "id": f"{action}-{date}-{symbol}-{qty}-{account}", **kw}


def buy(date, symbol, qty, price, account="a", **kw):
    return _row("BUYSELL", date, symbol, qty, -qty * price, account, **kw)


def sell(date, symbol, qty, price, account="a", **kw):
    return _row("BUYSELL", date, symbol, -qty, qty * price, account, **kw)


def dividend(date, symbol, amount, account="a"):
    return _row("DIVIDEND", date, symbol, 0, amount, account, dividend=amount)


def split(date, symbol, new, ratio=1.0, account="a"):
    return _row("SPLIT", date, symbol, ratio, 0, account, symbol_new=new)


def report(rows, custody=None, overrides=None, cash=None, basis="settle",
           **kw):
    """build_report over `rows`, with the gains file the engine gives."""
    txs = [coerce_transaction_row(dict(t), i, "x") for i, t in enumerate(rows)]
    with contextlib.redirect_stderr(io.StringIO()):
        gains = run_gains(txs, [], (), engine_request(
            None, country=CANADA, year=2025, taxable=True, phantom_hint=False,
            cost_timeline=True, tax_date=basis), unconverged=UNCONVERGED_CALLER)
    with tempfile.TemporaryDirectory() as td:
        bases, files = [], []
        for acct in sorted({t["account"] for t in rows}):
            base = Path(td) / f"{acct}_base.json"
            base.write_text(json.dumps({"transactions": [
                t for t in rows if t["account"] == acct]}))
            bases.append(base)
            out = Path(td) / f"{acct}_gains.json"
            out.write_text(json.dumps({
                "metadata": {"account": acct},
                "transactions": [e for e in gains["transactions"]
                                 if (e.get("account") or acct) == acct]},
                default=str))
            files.append(out)
        with contextlib.redirect_stderr(io.StringIO()):
            return T.build_report(bases, files, 2025, dict(overrides or {}),
                                  "CAD", today="2026-06-01", tax_date=basis,
                                  custody=custody, cash=cash, **kw)


def rows_of(rep):
    """[(symbol, account, max, year end, income, gain)] of the form."""
    return [(p["symbol"], p.get("custody_account") or "", p["max_cost"],
             p["year_end_cost"], p["income"], p["gain"])
            for p in rep["properties"]]


class TestUnitsHeldLongAbroad(unittest.TestCase):
    """The units of an account whose custodian is outside Canada."""

    CALL = "ZYQ260116C00030000.TO"

    @rule(R.CA_RPT_02)
    def test_its_own_short_takes_nothing_off_its_long(self):
        """TJ-6507: 100 shares at 8 beside 40 sold short (marked O): the
        form had 60 of them, 480."""
        rep = report([buy("2024-01-03", "ZYQ.TO", 100, 8),
                      sell("2024-02-05", "ZYQ.TO", 40, 8, open_close="O")],
                     ABROAD)
        self.assertEqual(rows_of(rep),
                         [("ZYQ.TO", "a", 800.0, 800.0, 0.0, 0.0)])
        self.assertEqual(rep["max_total_cost"], 800.0)

    @rule(R.CA_RPT_02)
    def test_a_move_of_the_short_inside_the_year(self):
        """The short opened and covered in the year: the long costs the same
        on every day of it, and the row has the cover's gain."""
        rep = report([buy("2024-02-05", "ZYQ.TO", 100, 8),
                      buy("2024-02-05", "ZYQ.TO", 100, 8, "c"),
                      sell("2025-02-05", "ZYQ.TO", 40, 8, open_close="O"),
                      buy("2025-03-05", "ZYQ.TO", 40, 6, open_close="C")],
                     ABROAD)
        self.assertEqual(rows_of(rep),
                         [("ZYQ.TO", "a", 800.0, 800.0, 0.0, 80.0)])

    @rule(R.CA_RPT_02)
    @rule(R.CA_RPT_17)
    def test_a_canadian_option_abroad_is_counted_and_named(self):
        """TJ-6509 (the owner's decision): 4 contracts' 400 units at 2; the
        same option in an account in Canada is not foreign property."""
        rows = [buy("2025-02-03", self.CALL, 400, 2),
                buy("2025-02-03", self.CALL, 400, 2, "c")]
        rep = report(rows, ABROAD)
        self.assertEqual(rows_of(rep),
                         [(self.CALL, "a", 800.0, 800.0, 0.0, 0.0)])
        p, = rep["properties"]
        self.assertEqual((p["country"], p["category"], p["country_source"]),
                         ("USA", 6, "custodian"))
        self.assertIn(f"{self.CALL} (a): a Canadian issuer held with a "
                      f"custodian outside Canada",
                      " ".join(T.render_brief(rep).split()))
        self.assertEqual(rows_of(report(rows)), [])

    @rule(R.CA_RPT_19)
    def test_a_written_option_abroad_is_named_not_a_row(self):
        rep = report([buy("2025-02-03", self.CALL, 400, 2),
                      sell("2025-02-04", "ZYQ260116P00030000.TO", 100, 1,
                           open_close="O"),
                      buy("2025-03-04", "ZYQ260116P00030000.TO", 100, 0.5,
                          open_close="C")], ABROAD)
        self.assertEqual([r[0] for r in rows_of(rep)], [self.CALL])
        self.assertEqual(rep["short_only_symbols"], ["ZYQ260116P00030000.TO"])

    @rule(R.CA_RPT_02)
    def test_a_marked_close_of_a_position_from_before_the_files(self):
        """TJ-6520: 20 sold (coded C) that the files never bought took 20 off
        the 20 bought in 2025: no row, a maximum of nil. Partly backed, the
        backed units alone leave the account; and the units of a sale that
        settles after a split are those of before it."""
        late = buy("2025-03-03", "ZXQ.TO", 20, 40)
        for name, before in (
                ("none held", [sell("2024-02-05", "ZXQ.TO", 20, 40,
                                    open_close="C")]),
                ("5 held", [buy("2023-02-06", "ZXQ.TO", 5, 40),
                            sell("2024-02-05", "ZXQ.TO", 20, 40,
                                 open_close="C")]),
                ("across a split", [
                    buy("2023-02-06", "ZXQ.TO", 5, 40),
                    sell("2024-02-05", "ZXQ.TO", 20, 40, open_close="C",
                         settle="2024-02-07"),
                    split("2024-02-06", "ZXQ.TO", "ZXQ.TO", 2)])):
            for basis in ("settle", "trade"):
                with self.subTest(before=name, basis=basis):
                    rep = report(before + [late], ABROAD, basis=basis)
                    self.assertEqual(
                        rows_of(rep),
                        [("ZXQ.TO", "a", 800.0, 800.0, 0.0, 0.0)])

    @rule(R.CA_RPT_02)
    def test_a_marked_cover_of_a_short_from_before_the_files(self):
        """The mirror of TJ-6520: 40 bought to cover (coded C) a short the
        files never opened add no long to the books (CA-ACB-11). Beside 100
        the account in Canada holds, 40 of those were counted as held
        abroad; with none there the form had no row, and so it has none."""
        cover = buy("2025-02-03", "ZYQ.TO", 40, 8, open_close="C")
        home = buy("2024-01-03", "ZYQ.TO", 100, 8, "c")
        self.assertEqual(rows_of(report([cover], ABROAD)), [])
        self.assertEqual(rows_of(report([home, cover], ABROAD)), [])
        # What is bought beside it is held, at the pool's cost.
        rep = report([home, cover, buy("2025-04-03", "ZYQ.TO", 20, 8)],
                     ABROAD)
        self.assertEqual([r[:3] for r in rows_of(rep)],
                         [("ZYQ.TO", "a", 160.0)])

    @rule(R.CA_RPT_02)
    def test_a_close_the_account_backs_leaves_it(self):
        rep = report([buy("2023-02-06", "ZXQ.TO", 25, 40),
                      sell("2024-02-05", "ZXQ.TO", 20, 40, open_close="C"),
                      buy("2025-03-03", "ZXQ.TO", 10, 40)], ABROAD)
        self.assertEqual(rows_of(rep),
                         [("ZXQ.TO", "a", 600.0, 600.0, 0.0, 0.0)])


class TestRowsThroughChanges(unittest.TestCase):
    """A ticker change carries the row whole; a merger does not."""

    @rule(R.CA_RPT_19)
    def test_one_row_after_a_ticker_change(self):
        """TJ-6511: the income and gain from before the change had a row of
        their own at no cost."""
        rep = report([buy("2025-02-03", "ZYQ.US", 100, 8),
                      dividend("2025-03-14", "ZYQ.US", 20),
                      sell("2025-04-10", "ZYQ.US", 40, 10),
                      split("2025-06-02", "ZYQ.US", "ZYR.US")])
        self.assertEqual(rows_of(rep),
                         [("ZYR.US", "", 800.0, 480.0, 20.0, 80.0)])

    @rule(R.CA_RPT_19)
    def test_two_changes_and_a_change_back(self):
        for last in ("ZYP.US", "ZYQ.US"):
            with self.subTest(last=last):
                rep = report([buy("2024-02-05", "ZYQ.US", 100, 8),
                              dividend("2025-01-14", "ZYQ.US", 5),
                              split("2025-02-03", "ZYQ.US", "ZYR.US"),
                              dividend("2025-03-14", "ZYR.US", 7),
                              split("2025-06-02", "ZYR.US", last),
                              dividend("2025-09-15", last, 9)])
                self.assertEqual(rows_of(rep),
                                 [(last, "", 800.0, 800.0, 21.0, 0.0)])

    @rule(R.CA_RPT_19)
    def test_the_old_ticker_bought_again_is_another_security(self):
        """What came in before the change is the changed holding's; what
        came in after the ticker was bought again, the new one's."""
        rep = report([buy("2024-02-05", "ZYQ.US", 100, 8),
                      dividend("2025-01-14", "ZYQ.US", 5),
                      split("2025-02-03", "ZYQ.US", "ZYR.US"),
                      buy("2025-05-05", "ZYQ.US", 10, 3),
                      dividend("2025-07-14", "ZYQ.US", 6),
                      sell("2025-08-05", "ZYQ.US", 10, 4)])
        self.assertEqual(sorted(rows_of(rep)), [
            ("ZYQ.US", "", 30.0, 0.0, 6.0, 10.0),
            ("ZYR.US", "", 800.0, 800.0, 5.0, 0.0)])

    @rule(R.CA_RPT_19)
    def test_a_dividend_that_trails_an_earlier_years_change(self):
        rep = report([buy("2023-02-06", "ZYQ.US", 100, 8),
                      split("2024-06-03", "ZYQ.US", "ZYR.US"),
                      dividend("2025-01-14", "ZYQ.US", 5)])
        self.assertEqual(rows_of(rep),
                         [("ZYR.US", "", 800.0, 800.0, 5.0, 0.0)])

    @rule(R.CA_RPT_19)
    def test_a_ticker_change_in_an_account_abroad(self):
        rep = report([buy("2024-02-05", "ZYQ.TO", 100, 8),
                      dividend("2025-01-14", "ZYQ.TO", 5),
                      split("2025-02-03", "ZYQ.TO", "ZYR.TO"),
                      dividend("2025-04-14", "ZYR.TO", 7),
                      sell("2025-05-14", "ZYR.TO", 50, 9)], ABROAD)
        self.assertEqual(rows_of(rep),
                         [("ZYR.TO", "a", 800.0, 400.0, 12.0, 50.0)])

    @rule(R.CA_RPT_19)
    def test_sold_out_renamed_and_bought_again(self):
        rep = report([buy("2024-02-05", "ZYQ.US", 100, 8),
                      sell("2025-03-03", "ZYQ.US", 100, 9),
                      split("2025-06-02", "ZYQ.US", "ZYR.US"),
                      buy("2025-08-08", "ZYR.US", 50, 8)])
        self.assertEqual(rows_of(rep),
                         [("ZYR.US", "", 800.0, 400.0, 0.0, 100.0)])

    @rule(R.CA_RPT_19)
    def test_a_merger_keeps_the_old_row(self):
        """TJ-6512: 600 of ZYQ merged into 100 ZYP held at 200, after 90 of
        it were sold: one row, ZYP's, at 600."""
        rep = report([buy("2024-02-05", "ZYQ.US", 100, 6),
                      buy("2024-02-05", "ZYP.US", 100, 2),
                      sell("2025-03-03", "ZYQ.US", 90, 6),
                      dividend("2025-04-14", "ZYQ.US", 3),
                      split("2025-06-02", "ZYQ.US", "ZYP.US")])
        self.assertEqual(sorted(rows_of(rep)), [
            ("ZYP.US", "", 260.0, 260.0, 0.0, 0.0),
            ("ZYQ.US", "", 600.0, 0.0, 3.0, 0.0)])
        self.assertEqual(rep["max_total_cost"], 800.0)

    @rule(R.CA_RPT_19)
    def test_shares_of_the_new_ticker_bought_days_before_its_change(self):
        """One broker trades the new ticker days before another posts the
        change: a ticker change still, one row."""
        rep = report([buy("2024-02-05", "ZYQ.US", 100, 8),
                      buy("2025-05-30", "ZYR.US", 10, 8),
                      split("2025-06-02", "ZYQ.US", "ZYR.US")])
        self.assertEqual(rows_of(rep),
                         [("ZYR.US", "", 880.0, 880.0, 0.0, 0.0)])

    @rule(R.CA_RPT_19)
    def test_a_change_into_shares_that_are_not_foreign(self):
        """TJ-6512: the maximum was 800 and the form had no row."""
        rep = report([buy("2025-02-03", "ZYQ.US", 100, 8),
                      dividend("2025-03-14", "ZYQ.US", 5),
                      split("2025-06-02", "ZYQ.US", "ZYP.TO"),
                      dividend("2025-08-14", "ZYP.TO", 7)])
        self.assertEqual(rows_of(rep),
                         [("ZYQ.US", "", 800.0, 0.0, 5.0, 0.0)])

    @rule(R.CA_RPT_19)
    def test_a_change_into_foreign_shares_counts_from_that_day(self):
        rep = report([buy("2024-02-05", "ZYQ.TO", 100, 8),
                      dividend("2025-01-14", "ZYQ.TO", 5),
                      split("2025-02-03", "ZYQ.TO", "ZYQ.US"),
                      dividend("2025-04-14", "ZYQ.US", 7)])
        self.assertEqual(rows_of(rep),
                         [("ZYQ.US", "", 800.0, 800.0, 7.0, 0.0)])

    def test_the_isin_joins_two_symbols_held_together(self):
        rows = Rows({("ZYQ.US", "ZYR.US")})
        for seen in (rows, Rows()):
            seen.pool("ZYR.US", "2024-01-03", True)
        self.assertFalse(rows.merges("ZYQ.US", "ZYR.US", "2025-06-02"))
        self.assertTrue(seen.merges("ZYQ.US", "ZYR.US", "2025-06-02"))
        self.assertTrue(seen.merged("ZYQ.US", "ZYR.US"))


class TestWhatIsNoRow(unittest.TestCase):
    """Held only short, or held at no time in the year."""

    @rule(R.CA_RPT_19)
    def test_shares_held_only_short_abroad(self):
        """TJ-6514: another account's long pool made the short a row."""
        rep = report([buy("2024-01-03", "ZYQ.TO", 100, 8, "c"),
                      sell("2025-02-05", "ZYQ.TO", 100, 8, open_close="O"),
                      buy("2025-03-05", "ZYQ.TO", 100, 6, open_close="C")],
                     ABROAD)
        self.assertEqual(rows_of(rep), [])
        self.assertEqual(rep["short_only_symbols"], ["ZYQ.TO"])

    @rule(R.CA_RPT_19)
    def test_a_futures_contract_held_only_short(self):
        """TJ-6515; one held long at any time in the year is a row."""
        short = [sell("2025-03-03", "F:ZYZ5.US", 1, 900),
                 buy("2025-03-10", "F:ZYZ5.US", 1, 400)]
        rep = report(short)
        self.assertEqual(rows_of(rep), [])
        self.assertEqual(rep["short_only_symbols"], ["F:ZYZ5.US"])
        rep = report(short + [buy("2025-04-03", "F:ZYZ5.US", 1, 400),
                              sell("2025-05-12", "F:ZYZ5.US", 1, 900)])
        self.assertEqual(rows_of(rep),
                         [("F:ZYZ5.US", "", 0.0, 0.0, 0.0, 1000.0)])

    @rule(R.CA_RPT_19)
    def test_a_dividend_after_the_last_sale(self):
        """TJ-6516: ZYQ sold out in 2024, its dividend paid in January."""
        rows = [buy("2024-02-05", "ZYQ.US", 100, 8),
                sell("2024-12-05", "ZYQ.US", 100, 9),
                dividend("2025-01-15", "ZYQ.US", 40)]
        rep = report(rows)
        self.assertEqual(rows_of(rep), [])
        self.assertEqual(rep["not_held_symbols"], ["ZYQ.US"])
        self.assertIn("! ZYQ.US: income or gain, but not held in 2025: not a "
                      "row", T.render_brief(rep))
        self.assertIn("Not held in 2025 (ZYQ.US)",
                      " ".join(T.render_report(rep).split()))
        # Held at some time of the year, before or after it: a row.
        for more in (buy("2025-10-15", "ZYQ.US", 10, 9),
                     buy("2024-12-20", "ZYQ.US", 10, 9)):
            with self.subTest(bought=more["date"]):
                self.assertEqual(rows_of(report(rows + [more])),
                                 [("ZYQ.US", "", 90.0, 90.0, 40.0, 0.0)])

    @rule(R.CA_RPT_19)
    def test_a_dividend_with_no_purchase_in_the_files_keeps_its_row(self):
        rep = report([dividend("2025-01-15", "ZYQ.US", 40),
                      buy("2020-01-03", "ZXQ.TO", 1, 1)])
        self.assertEqual(rows_of(rep),
                         [("ZYQ.US", "", 0.0, 0.0, 40.0, 0.0)])
        self.assertEqual(rep["not_held_symbols"], [])


def _book(book, units, cost, end):
    return [tt(f"CASHOPEN 2025-01-01 USD {units} {cost}", book),
            tt(f"CASHBAL 2025-12-31 USD {end}", book)]


def _deposit(units):
    return {"kind": "CASHMOVE", "origin": "broker", "book": A, "label": "a",
            "date": "2025-04-03", "settle": "2025-04-03", "currency": "USD",
            "amount": float(units), "where": "x.csv:1"}


ELSEWHERE = [buy("2020-01-03", "ZXQ.TO", 1, 1, "c")]
LIMITS = {"threshold": 1000.0, "detailed_threshold": 2500.0}


class TestCashOnItsWay(unittest.TestCase):
    """What cash between two of your accounts costs on each day."""

    @rule(R.CA_RPT_20)
    def test_in_transit_at_the_year_end(self):
        """TJ-6506: 700 dollars leave a on Dec 19 and reach b in January;
        c, in Canada, buys 700 more on Dec 30 at another cost. The 700 on
        their way cost what the pool costs on each day; at the closing 945
        on every day, 40 of shares made 985 where 1,020 was held (or 950)."""
        shares = [buy("2025-12-22", "ZYQ.US", 1, 40, "c"),
                  sell("2025-12-23", "ZYQ.US", 1, 40, "c")]
        for opening, bought, most, due in ((980, 910, 1020.0, True),
                                           (910, 980, 950.0, False)):
            with self.subTest(opening=opening):
                led = build(_book(A, 700, opening, 0) + _book(B, 0, 0, 0)
                            + _book(C, 0, 0, 700)
                            + [tt("CASHMOVE 2025-12-19 USD -700 own", A),
                               tt("CASHMOVE 2026-01-02 USD 700 own", B),
                               tt(f"CASHMOVE 2025-12-30 USD 700 cost={bought}",
                                  C)], holdings=True)
                self.assertEqual(led["status"], "computed", led["problems"])
                (way,) = led["holdings"]["transit"]
                self.assertEqual(way["points"], [
                    ["2025-12-19", 700.0, float(opening)],
                    ["2025-12-30", 700.0, 945.0]])
                self.assertEqual(way["cost"], 945.0)
                rep = report(shares, cash=TC.cash_doc(
                    led, {"a": "USA", "b": "USA"}, 2025, "CAD"), **LIMITS)
                self.assertEqual((rep["max_total_cost"],
                                  rep["filing_required"]), (most, due))

    @rule(R.CA_RPT_20)
    def test_another_accounts_sale_traded_meanwhile(self):
        """TJ-1129: 100 dollars (125) move Jun 2 to Jun 6; c sells for 1,000
        (at 2.00) on Jun 3, settled Jun 5. On trade dates the pool's average
        is 2,125 / 1,100 from Jun 3, for the 100 on their way too."""
        native = [{"action": "BUYSELL", "type": "", "date": "2025-06-03",
                   "date_settle": "2025-06-05", "time": "09:30:00",
                   "symbol": "ZYQ.US", "quantity": -1, "currency": "USD",
                   "net_amount": 1000.0, "price": 1000.0, "description": "t",
                   "account": "c", "_book": C}]
        lines = (_book(A, 100, 125, 0) + _book(B, 0, 0, 100)
                 + _book(C, 0, 0, 1000)
                 + [tt("CASHMOVE 2025-06-02 USD -100 own", A),
                    tt("CASHMOVE 2025-06-06 USD 100 own", B)])
        for basis, day in (("trade", "2025-06-03"), ("settle", "2025-06-05")):
            with self.subTest(basis=basis):
                led = build(lines, native, 2.0, holdings=True,
                            holdings_basis=basis)
                (span,) = led["holdings"]["transit_spans"]
                self.assertEqual(span["points"], [
                    ["2025-06-02", 100.0, 125.0], [day, 100.0, 193.18],
                    ["2025-06-06", 0.0, 0.0]])
                rep = report(ELSEWHERE, basis=basis, cash=TC.cash_doc(
                    led, {"a": "USA", "b": "USA", "c": "USA"}, 2025, "CAD",
                    basis=basis))
                self.assertEqual((rep["max_total_cost"],
                                  rep["max_total_date"]), (2125.0, day))


class TestWhatTheVerdictRestsOn(unittest.TestCase):
    """TJ-6521: cash of unknown cost proves no filing."""

    def _rep(self, lines, events=(), rows=ELSEWHERE):
        from taxjson.lib import fx_cash_v2 as V2
        led = V2.build([], {"events": list(events), "lines": lines,
                            "problems": [], "stablecoins_as_cash": True},
                       "CAD", 2025, lambda _c, _d: 1.35, country="canada",
                       holdings=True)
        self.assertEqual(led["status"], "not_computed")
        return report(list(rows), cash=TC.cash_doc(
            led, {"a": "USA"}, 2025, "CAD"), **LIMITS)

    def _said(self, rep):
        return (rep["max_total_cost"], rep["max_total_cost_stated"],
                rep["filing_required"], rep["simplified_method_available"])

    @rule(R.CA_RPT_20)
    def test_a_deposit_of_no_cost_given(self):
        """800 dollars came in, no cost declared: at the day's 1.35 it is
        1,080, over a threshold of 1,000; it may have cost 960."""
        rep = self._rep(_book(A, 0, 0, 800), [_deposit(800)])
        self.assertEqual(self._said(rep), (1080.0, 0.0, None, None))
        self.assertIs(rep["over_threshold_as_counted"], True)
        self.assertIs(rep["total_settled"], False)
        for text in (T.render_brief(rep), T.render_report(rep)):
            said = " ".join(text.split())
            self.assertIn("NOT SETTLED: over 1,000.00 CAD only "
                          "with a cost the books do not give (0.00 CAD "
                          "without it)", said)
            self.assertNotIn("FILING REQUIRED", said)

    @rule(R.CA_RPT_20)
    def test_the_stated_costs_alone_are_over(self):
        for name, lines, events, said in (
                ("a deposit beside 1,200 stated", _book(A, 900, 1200, 1000),
                 [_deposit(100)], (1335.0, 1200.0, True, None)),
                ("over the detailed threshold only with it",
                 _book(A, 900, 1200, 2000), [_deposit(1100)],
                 (2685.0, 1200.0, True, None)),
                ("both thresholds stated", _book(A, 2000, 2600, 2100),
                 [_deposit(100)], (2735.0, 2600.0, True, False)),
                ("no statement balance to check against",
                 [tt("CASHOPEN 2025-01-01 USD 900 1200", A),
                  tt("CASHMOVE 2025-04-03 USD 10 cost=13", A)], [],
                 (1213.0, 1213.0, True, None))):
            with self.subTest(name):
                self.assertEqual(self._said(self._rep(lines, events)), said)

    @rule(R.CA_RPT_20)
    def test_other_property_over_it_needs_no_cash(self):
        rep = self._rep(_book(A, 0, 0, 100), [_deposit(100)],
                        rows=[buy("2025-02-03", "ZYQ.US", 100, 12, "c")])
        self.assertEqual(self._said(rep), (1335.0, 1200.0, True, None))

    @rule(R.CA_RPT_20)
    def test_units_the_statement_does_not_show(self):
        """1,000 dollars bought for 1,300 in April, and a statement that
        shows 100 at the year end: 130 is stated."""
        rep = self._rep([tt("CASHOPEN 2025-01-01 USD 0 0", A),
                         tt("CASHBAL 2025-12-31 USD 100", A),
                         tt("CASHMOVE 2025-04-03 USD 1000 cost=1300", A)])
        self.assertEqual(self._said(rep), (1300.0, 130.0, None, None))

    @rule(R.CA_RPT_20)
    def test_an_arrival_that_left_nowhere(self):
        rep = self._rep(_book(A, 0, 0, 900)
                        + [tt("CASHMOVE 2025-04-03 USD 900 own", A)])
        self.assertEqual(self._said(rep), (1215.0, 0.0, None, None))



OPT = "ZYQ260116C00030000.US"


class TestTradesMarkedCloseLeftOut(unittest.TestCase):
    """TJ-6520: a trade marked CLOSE that closed nothing in the files is
    named on the form, and a firm "no T1135 required" stands with the
    purchases among them held long too."""

    def _short_of(self, rows, custody=None, **kw):
        """The report of `rows` against a threshold of 1,000."""
        return report(rows, custody, threshold=1000.0, **kw)

    @rule(R.CA_RPT_19)
    def test_every_shape_of_a_purchase_left_out_is_named_and_not_settled(self):
        shapes = {
            "a Canadian share abroad beside one at home":
                ([buy("2024-02-01", "ZYQ.TO", 100, 6, "c")], "ZYQ.TO", "a", ABROAD),
            "a Canadian share, the account abroad alone": ([], "ZYQ.TO", "a", ABROAD),
            "a foreign share at home": ([], "ZYQ.US", "c", None),
            "a foreign share beside another account's":
                ([buy("2024-02-01", "ZYQ.US", 50, 6, "a")], "ZYQ.US", "c", None),
            "a foreign share beside the account's own":
                ([buy("2024-02-01", "ZYQ.US", 50, 6, "c"),
                  sell("2024-03-01", "ZYQ.US", 50, 6, "c")], "ZYQ.US", "c", None),
            "an option": ([], OPT, "c", None)}
        for code in ("C", "C;O"):
            for name, (before, symbol, account, custody) in shapes.items():
                with self.subTest(code=code, shape=name):
                    rep = self._short_of(before + [
                        buy("2025-02-05", symbol, 200, 6, account, open_close=code)], custody)
                    self.assertIsNone(rep["filing_required"])
                    self.assertEqual(rep["closes_not_counted"], [{
                        "account": account, "symbol": symbol, "date": "2025-02-05",
                        "action": "buy", "units": 200.0, "cost": 1200.0,
                        "open_close": code, "also_opens": code == "C;O"}])
                    self.assertGreaterEqual(rep["max_total_cost_with_closes"], 1200.0)
                    self.assertLess(rep["max_total_cost"], 1000.0)

    @rule(R.CA_RPT_19)
    def test_an_earlier_years_purchase_is_named_while_its_units_would_be_held(self):
        bought = [buy("2024-02-05", "ZYQ.US", 200, 6, "c", open_close="C")]
        rep = self._short_of(bought)
        self.assertIsNone(rep["filing_required"])
        self.assertEqual([e["date"] for e in rep["closes_not_counted"]], ["2024-02-05"])
        gone = self._short_of(bought + [sell("2024-06-05", "ZYQ.US", 200, 6, "c")])
        self.assertIs(gone["filing_required"], False)
        self.assertEqual(gone["closes_not_counted"], [])
        # Its sale takes the units off the year's purchase: 200 left out.
        later = self._short_of(bought + [sell("2024-06-05", "ZYQ.US", 200, 6, "c"),
                                         buy("2025-03-05", "ZYQ.US", 200, 6, "c")])
        self.assertEqual(later["max_total_cost_with_closes"], 1200.0)
        self.assertIsNone(later["filing_required"])
        self.assertEqual([e["date"] for e in later["closes_not_counted"]], ["2024-02-05"])

    @rule(R.CA_RPT_19)
    def test_under_the_threshold_with_them_the_verdict_stands_and_they_are_named(self):
        rep = self._short_of([buy("2025-02-05", "ZYQ.US", 20, 6, "c", open_close="C;O")])
        self.assertIs(rep["filing_required"], False)
        self.assertEqual(rep["max_total_cost_with_closes"], 120.0)
        self.assertIn("! ZYQ.US (c) 2025-02-05: 20 bought, coded C;O (opened too): not counted",
                      T.render_brief(rep))

    @rule(R.CA_RPT_19)
    def test_a_required_is_never_taken_back(self):
        over = [buy("2024-02-01", "ZXQ.US", 200, 6, "c")]
        for extra in (buy("2025-02-05", "ZYQ.US", 200, 6, "c", open_close="C"),
                      sell("2025-02-05", "ZYQ.US", 200, 6, "c", open_close="C")):
            rep = self._short_of(over + [extra])
            self.assertIs(rep["filing_required"], True)
            self.assertEqual(len(rep["closes_not_counted"]), 1)

    @rule(R.CA_RPT_19)
    def test_the_part_of_the_form_is_open_only_where_they_could_change_it(self):
        over = [buy("2024-02-01", "ZXQ.US", 200, 6, "c")]
        cover = buy("2025-02-05", "ZYQ.US", 200, 6, "c", open_close="C")
        for rows, detailed, part in ((over, 2000.0, True), (over + [cover], 5000.0, True),
                                     (over + [cover], 2000.0, None)):
            rep = self._short_of(rows, detailed_threshold=detailed)
            self.assertIs(rep["filing_required"], True)
            self.assertIs(rep["simplified_method_available"], part)
        self.assertIn("Part A or Part B open (2,400.00 CAD with the purchases marked "
                      "CLOSE (below))", T.render_brief(rep))

    @rule(R.CA_RPT_19)
    def test_the_short_it_closes_once_in_the_files_settles_it(self):
        rep = self._short_of([
            _row("OPENING_BALANCE", "2024-12-02", "ZYQ.US", -200, 0, "c", type="unknown"),
            buy("2025-02-05", "ZYQ.US", 200, 6, "c", open_close="C")])
        self.assertIs(rep["filing_required"], False)
        self.assertEqual(rep["closes_not_counted"], [])

    @rule(R.CA_RPT_19)
    def test_a_canadian_share_in_canada_is_no_property_and_not_named(self):
        rep = self._short_of([buy("2025-02-05", "ZYQ.TO", 200, 6, "c", open_close="C")])
        self.assertIs(rep["filing_required"], False)
        self.assertEqual(rep["closes_not_counted"], [])

    @rule(R.CA_RPT_19)
    def test_a_canadian_share_sold_abroad_marked_close_was_held_at_an_unknown_cost(self):
        # As a foreign share sold so always was.
        for code in ("C", "C;O"):
            rep = self._short_of([sell("2025-02-05", "ZYQ.TO", 200, 6, open_close=code)], ABROAD)
            self.assertIsNone(rep["filing_required"])
            self.assertEqual([(p["custody_account"], p["unknown_acb"])
                              for p in rep["properties"]], [("a", True)])
            self.assertEqual([(e["action"], e["cost"]) for e in rep["closes_not_counted"]],
                             [("sell", None)])

    @rule(R.CA_RPT_19)
    def test_the_cost_with_them_is_the_engines_of_the_same_book_unmarked(self):
        # Held, the first purchase backs the sale after it, which is then no
        # short for the second to cover: both are held. 40 at 6, 40 sold,
        # 200 at 6: 1,200 at the most, and no 240 left over.
        rows = [buy("2025-01-10", "ZYQ.US", 40, 6, "c", open_close="C"),
                sell("2025-02-10", "ZYQ.US", 40, 7, "c"),
                buy("2025-03-10", "ZYQ.US", 200, 6, "c", open_close="C")]
        rep = self._short_of(rows)
        plain = self._short_of([{k: v for k, v in t.items() if k != "open_close"} for t in rows])
        self.assertEqual(plain["max_total_cost"], 1200.0)
        self.assertEqual(rep["max_total_cost_with_closes"], 1200.0)
        self.assertIsNone(rep["filing_required"])

    @rule(R.CA_RPT_19)
    def test_books_the_engine_cannot_read_with_them_are_not_settled(self):
        # Held long, the 20 would merge into another security held short,
        # which the engine refuses: no figure, and no firm answer.
        rep = self._short_of([
            buy("2025-02-05", "ZYQ.US", 20, 6, "c", open_close="C"),
            sell("2025-02-06", "ZXQ.US", 30, 6, "c"),
            split("2025-03-05", "ZYQ.US", "ZXQ.US", account="c")])
        self.assertIsNone(rep["max_total_cost_with_closes"])
        self.assertIsNone(rep["filing_required"])
        self.assertEqual([e["symbol"] for e in rep["closes_not_counted"]], ["ZYQ.US"])
        self.assertIn("=> NOT SETTLED: below 1,000.00 CAD, but the purchases marked "
                      "CLOSE (below) could take it over", T.render_brief(rep))
        self.assertIn("could take it over", T.render_report(rep))

    @rule(R.CA_RPT_19)
    def test_with_them_held_a_row_of_unknown_cost_is_no_firm_answer(self):
        # Account b's 10 were bought before the files, so the pool the 20
        # would join is of unknown cost: 120 is not the most they can be.
        rep = self._short_of([
            _row("OPENING_BALANCE", "2024-01-02", "ZYQ.TO", 10, 0, "b", type="unknown"),
            buy("2025-02-05", "ZYQ.TO", 20, 6, "a", open_close="C")], ABROAD)
        self.assertEqual([p["symbol"] for p in rep["properties"]], [])
        self.assertIsNone(rep["max_total_cost_with_closes"])
        self.assertIsNone(rep["filing_required"])

    @rule(R.CA_RPT_19)
    def test_a_cheap_one_in_another_account_does_not_hide_a_dear_one_abroad(self):
        # c's a true cover and a's held: 1,010, over. Both held, a's 100 cost
        # 963.64, the pool's average: no figure, and no firm answer.
        cheap = buy("2025-02-03", "ZYQ.TO", 10, 5, "c", open_close="C")
        dear = buy("2025-02-05", "ZYQ.TO", 100, 10.10, "a", open_close="C")
        for name, rows in {
                "both of the year": [cheap, dear],
                "the cheap one of a year before, and sold in it": [
                    buy("2024-02-03", "ZYQ.TO", 10, 5, "c", open_close="C"),
                    sell("2024-03-03", "ZYQ.TO", 5, 5, "c"), dear],
                "under two tickers of one security": [
                    cheap, split("2025-02-04", "ZYQ.TO", "ZXQ.TO", account="c"),
                    dict(dear, symbol="ZXQ.TO")]}.items():
            with self.subTest(name):
                rep = self._short_of(rows, ABROAD)
                self.assertIsNone(rep["max_total_cost_with_closes"])
                self.assertIsNone(rep["filing_required"])
                self.assertEqual({e["account"] for e in rep["closes_not_counted"]},
                                 {"a", "c"})
        # The reading that is over, in the files: c's short, a's code corrected.
        plain = self._short_of([
            _row("OPENING_BALANCE", "2024-12-02", "ZYQ.TO", -10, 0, "c", type="unknown"),
            cheap, {k: v for k, v in dear.items() if k != "open_close"}], ABROAD)
        self.assertEqual((plain["max_total_cost"], plain["filing_required"]), (1010.0, True))

    @rule(R.CA_RPT_19)
    def test_cheap_ones_in_canada_do_not_hide_a_dear_one_beside_shares_abroad(self):
        # a holds 100 at 9. With the 100 at 14 held alone they cost 1,150,
        # over; with the 1,000 at 1 held too, less than the 900 counted.
        plain = [buy("2024-02-01", "ZYQ.TO", 100, 9, "a")]
        dear = buy("2025-02-05", "ZYQ.TO", 100, 14, "c")
        self.assertEqual(self._short_of(plain + [dear], ABROAD)["max_total_cost"], 1150.0)
        cheap = {b: buy("2025-02-03", "ZYQ.TO", 1000, 1, b, open_close="C") for b in "bc"}
        for name, rows in {
                "one account in Canada": [cheap["c"], dict(dear, open_close="C")],
                "two accounts in Canada": [cheap["b"], dict(dear, open_close="C")],
                "the dear one another security": [
                    cheap["c"], buy("2025-02-05", "ZXQ.US", 30, 7, "c", open_close="C")]}.items():
            with self.subTest(name):
                rep = self._short_of(plain + rows, ABROAD)
                self.assertLess(rep["max_total_cost"], 1000.0)
                self.assertIsNone(rep["max_total_cost_with_closes"])
                self.assertIsNone(rep["filing_required"])
        for code, qty, most in (("one of them alone", 20, 966.67), ("a cheap one alone", 1000, 900.0)):
            with self.subTest(code):
                one = buy("2025-02-05", "ZYQ.TO", qty, 13 if qty == 20 else 1, "c", open_close="C")
                rep = self._short_of(plain + [one], ABROAD)
                self.assertEqual(rep["max_total_cost_with_closes"], most)
                self.assertIs(rep["filing_required"], False)

    @rule(R.CA_RPT_19)
    def test_one_that_covers_only_the_short_the_first_leaves_is_in_doubt_too(self):
        # The 10 cover a short that is there only while the 50 are not held.
        # With the 50 held alone the year's most is 1,064 (their marks
        # taken off one by one); with both, 991.8.
        rows = [buy("2024-04-02", "ZYQ.TO", 50, 28, "a", open_close="C;O"),
                sell("2024-04-18", "ZYQ.TO", 25, 7, "a"),
                buy("2024-04-21", "ZYQ.TO", 10, 63, "a", open_close="C"),
                sell("2024-10-19", "ZYQ.TO", 35, 7, "a"),
                buy("2024-11-08", "ZYQ.TO", 50, 84, "c"),
                buy("2024-11-20", "ZYQ.TO", 10, 14, "b"),
                sell("2025-07-03", "ZYQ.TO", 25, 35, "c")]
        abroad = {"a": "USA", "b": "GBR"}
        first = [{k: v for k, v in rows[0].items() if k != "open_close"}] + rows[1:]
        self.assertGreater(self._short_of(first, abroad)["max_total_cost"], 1000.0)
        rep = self._short_of(rows, abroad)
        self.assertIsNone(rep["max_total_cost_with_closes"])
        self.assertIsNone(rep["filing_required"])

    @rule(R.CA_RPT_19)
    def test_one_sold_before_the_year_counts_where_it_leaves_the_years_pool_another(self):
        # Read as a cover, its sale is a short that takes 200 off the year's
        # purchase in another account: 1,200 held, and nothing counted.
        rows = [buy("2024-01-16", "ZYQ.US", 200, 1, "c", open_close="C"),
                sell("2024-08-23", "ZYQ.US", 200, 2, "c"),
                buy("2025-07-30", "ZYQ.US", 200, 6, "b")]
        rep = self._short_of(rows)
        self.assertEqual(rep["max_total_cost_with_closes"], 1200.0)
        self.assertIsNone(rep["filing_required"])
        self.assertEqual([e["date"] for e in rep["closes_not_counted"]], ["2024-01-16"])

    @rule(R.CA_RPT_19)
    def test_no_other_shape_of_two_of_them_loses_its_verdict(self):
        def two(first, second):
            return [buy("2025-02-03", *first, open_close="C"),
                    buy("2025-02-05", *second, open_close="C")]
        for name, rows, most in (
                ("a foreign security in two accounts in Canada",
                 two(("ZYQ.US", 10, 5, "b"), ("ZYQ.US", 90, 10, "c")), 950.0),
                ("a foreign security, one account abroad",
                 two(("ZYQ.US", 10, 5, "c"), ("ZYQ.US", 90, 10, "a")), 950.0),
                ("one account abroad alone",
                 two(("ZYQ.TO", 10, 5, "a"), ("ZYQ.TO", 90, 10, "a")), 950.0),
                ("two Canadian securities",
                 two(("ZXQ.TO", 10, 5, "c"), ("ZYQ.TO", 90, 10, "a")), 900.0),
                ("one of them not marked",
                 [buy("2025-02-03", "ZYQ.TO", 10, 5, "c"),
                  buy("2025-02-05", "ZYQ.TO", 90, 10, "a", open_close="C")], 855.0),
                ("a Canadian security in accounts in Canada",
                 two(("ZYQ.TO", 10, 5, "b"), ("ZYQ.TO", 90, 10, "c")), 0.0)):
            with self.subTest(name):
                rep = self._short_of(rows, ABROAD)
                self.assertEqual(rep["max_total_cost_with_closes"], most)
                self.assertIs(rep["filing_required"], False)

    def test_the_brief_view_names_them_and_fits_the_terminal(self):
        rows = [buy(f"2025-0{m}-05", OPT, 100, 6, "margin-usd", open_close="C;O")
                for m in range(2, 7)]
        rep = self._short_of(rows)
        for width in (80, 117, 160):
            with self.subTest(width=width), mock.patch.dict(
                    "os.environ", {"TAXJSON_WIDTH": str(width)}):
                lines = T.render_brief(rep).splitlines()
                at = next(i for i, x in enumerate(lines) if x.startswith("=> NOT SETTLED"))
                verdict = lines[at:lines.index("", at)]
                self.assertLessEqual(max(map(len, verdict)), width)
                self.assertIn("3,000.00 CAD with the purchases marked CLOSE",
                              " ".join(verdict))
                acts = [x for x in lines if x.startswith("! ")]
                self.assertEqual(sum("coded C;O (opened too): not counted" in x
                                     for x in acts), 3)
                self.assertTrue(any(x.startswith("! 2 more marked CLOSE") for x in acts))
                self.assertLessEqual(max(map(len, acts)), 100)
        self.assertEqual(T.render_report(rep).count("The code says the fill also opened"), 5)

    def test_the_usual_verdicts_are_one_line(self):
        thr = {"threshold": 100000.0}
        for name, rows, kw, said in (
                ("a purchase", [buy("2025-02-05", "ZYQ.US", 20000, 6, "c", open_close="C")], thr,
                 "120,000.00 CAD with the purchases marked CLOSE (below)"),
                ("no figure with them", [
                    buy("2025-02-05", "ZYQ.US", 20, 6, "c", open_close="C"),
                    sell("2025-02-06", "ZXQ.US", 30, 6, "c"),
                    split("2025-03-05", "ZYQ.US", "ZXQ.US", account="c")], thr,
                 "the purchases marked CLOSE (below) could take it over"),
                ("a sale", [sell("2025-02-05", "ZYQ.US", 9, 6, "c", open_close="C")], thr,
                 "the cost of ZYQ.US is unknown — tjs find-missing-history")):
            with self.subTest(name), mock.patch.dict("os.environ", {"TAXJSON_WIDTH": "100"}):
                self.assertIn(f"=> NOT SETTLED: below 100,000.00 CAD, but {said}",
                              T.render_brief(report(rows, **kw)).splitlines())

    @rule(R.CA_RPT_19)
    def test_a_sale_on_the_unknown_acb_line_is_said_once_and_no_other(self):
        def acts(rep):
            return [x for x in T.render_brief(rep).splitlines() if x.startswith("! ")]
        sold = [sell("2025-02-05", f"ZY{c}.US", 9, 6, "c", open_close="C") for c in "QRST"]
        rep = report(sold[:1] + [buy("2025-02-06", "ZXQ.US", 9, 6, "c", open_close="C"),
                                 buy("2025-02-07", "ZYQ.US", 5, 6, "c", open_close="C")])
        self.assertEqual([a.split(" — ")[0] for a in acts(rep) if "ZXQ" in a or "ZYQ" in a], [
            "! ZXQ.US (c) 2025-02-06: 9 bought, coded C: not counted",
            "! ZYQ.US (c) 2025-02-07: 5 bought, coded C: not counted",
            "! ZYQ.US: unknown ACB, cost understated"])
        self.assertEqual(len(rep["closes_not_counted"]), 3)
        self.assertIn("9 sold are coded C", " ".join(T.render_report(rep).split()))
        # Three names fit the line: the fourth is "+1 more", so it has its own.
        lines = acts(report(sold))
        self.assertIn("! ZYT.US (c) 2025-02-05: 9 sold, coded C: cost unknown", lines)
        self.assertEqual(sum("sold, coded C" in a for a in lines), 1)
        # The line itself behind "N more": every sale has its own.
        rep = report(sold[:1])
        with mock.patch.object(T, "_country_acts", return_value=["w", "x", "y", "z"]):
            lines = acts(rep)
        self.assertFalse(any("unknown ACB" in a for a in lines))
        self.assertIn("! ZYQ.US (c) 2025-02-05: 9 sold, coded C: cost unknown", lines)

    def test_the_unknown_cost_verdict_wraps_too(self):
        rep = self._short_of([sell("2025-02-05", f"ZY{c}.US", 9, 6, "c") for c in "QRST"]
                             + [sell("2025-02-05", "ZXQ.US", 9, 6, "c", open_close="C")])
        with mock.patch.dict("os.environ", {"TAXJSON_WIDTH": "80"}):
            lines = T.render_brief(rep).splitlines()
        at = next(i for i, x in enumerate(lines) if x.startswith("=> NOT SETTLED"))
        self.assertGreater(lines.index("", at) - at, 1)
        self.assertLessEqual(max(map(len, lines[at:lines.index("", at)])), 80)


if __name__ == "__main__":
    unittest.main()
