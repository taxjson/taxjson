"""The FX-on-cash ledgers say where a dividend's foreign tax was inferred
at an assumed withholding rate (backlog TJ-6178, left open by TJ-5548).

An RBC Direct dividend marked NON-RES TAX WITHHELD gives only its net
(80 USD): the parser books a gross of 94.12 and a tax of 14.12 at an
assumed 15%. Foreign cash is property, so the ledger acquires the gross
at the day's rate and spends the tax: the FX gain on that spend (3.53
CAD) and the pool's cost carried into the next year (1200.585) follow
from the rate. Where the payer withheld 20%, the same receipt as an
explicit 100 / 20 pair gives a gain of 5.00 on the tax, a reportable
307.49 against 306.02 and a carried cost of 1202.055. The calculation is
unchanged, and so are the income views (`tjs run --details`, the
account's report, `tjs divs-sum`, `tjs slip-audit`: their own pairing of
a payment's legs, as before); what this pins is the word:

- the ledger v2's event of the spend carries the row's mark
  (`withholding_basis`); its document lists each marked TAX leg it
  walked as one payment (`assumed_withholding`), as the row gives it and
  never joined to a dividend row (two alike, in two broker accounts or
  one, keep their own gains; a leg without an id, or without its
  dividend, is listed, never refused), dated as the income views date
  it, with what it was withheld on, the gain on its own spend, whether
  the year's gain rests on it, and whether the opening carried it and
  the close carries it on; its verdict line says what the figure rests
  on, `reliable` stays the reconciliation's, and the report has a table
  of the payments;
- what the close carries follows the cost: a TAX leg that moved a pool
  rests on it until the pool has no units (a pool spent to nothing and
  bought again carries none), one that moved a debt until the debt is
  repaid; only a computed ledger's close carries anything (`tjs
  close-year` records no other); the next year takes a payment only
  where an opening took units, in a book or in transit, or the debt,
  from the close (never a zero row or a balance a CASHOPEN line
  replaced), and its report groups them by what they rest on;
- a close's list is checked whole by one validator, for `tjs
  check-filed` and the next year's carry alike;
- `tjs sum` qualifies its FX line within 100 columns, and its detail
  names each payment, told from every other (spent or come back, a
  dividend or a payment in lieu, the row where two read alike); the gain
  only where a spend of the year rests on them; `tjs close-year` records
  them with the close and says them (a preview past two);
- the default ledger (v1) marks its event too.

The control, an explicit TAX row and a plain dividend, says nothing new.
All data synthetic: made-up tickers ZZQX, ZZQY and ZZQZ, broker ids of 9s.
"""
import json
import math
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from _support.fx_cash_build import A, build as v2_build, tt
from _support.rbc_assumed_withholding import (BROKER_IDS, buy, build, div, export, plain,
                                              slips, t5, taxrow, tjs)

from taxjson.bin.taxjson_fx_cash import build_ledger, render_events
from taxjson.lib.assumed_withholding import sum_words as _fx_assumed_words
from taxjson.lib import assumed_withholding as AW
from taxjson.lib import fx_cash_v2 as V2
from taxjson.lib.income_dating import IncomeRules
from taxjson.pipeline.run import _fx_cash_carry
from taxjson.project.settings import Settings

_SAID = "resting on 1 dividend at an assumed 15% withholding"
# The verdict where none of the year's gain rests on a payment, its cost does.
_COST = "; the cost of its cash rests on 1 dividend at an assumed 15% withholding; review it"
_SET = 'fx_cash_ledger = "v2"\n'
_FLOAT = "CASHOPEN 2024-01-01 USD 3000 3300 at=rbc\nCASHBAL 2024-12-31 USD 1070.05 at=rbc\n"
B = "b/manual"
_NAME = "ZZQX HOLDINGS PLC"


def _flat(text):
    return " ".join(text.split())


def _row(action, n, **kw):
    """A native books row of book A, settled on its date."""
    d = kw.pop("date", "2024-03-14")
    r = dict(action=action, date=d, date_settle=d, time="09:30:00", symbol="ZZQX.US",
             currency="USD", account="margin", source="rbc.csv", id=f"id{n}", _book=A)
    r.update(kw)
    return r


def _pay(n, net, *, words="", marked=True, **kw):
    """One payment's two legs as the RBC parser emits them (its TAX row
    first, described as the dividend with " (Implied Tax)"): marked, the
    gross inferred from `net` at 15%; else the payer's own, gross `net`
    / 0.8."""
    keep = 0.85 if marked else 0.8
    gross = round(net / keep, 2)
    desc = f"{_NAME} {words + ' ' if words else ''}NON-RES TAX WITHHELD ON 100 SHS"
    mark = {"withholding_basis": "assumed"} if marked else {}
    return [_row("TAX", n, net_amount=round(gross - net, 2), quantity=100.0, type="tax",
                 description=desc + " (Implied Tax)", **mark, **kw),
            _row("DIVIDEND", n + 1, gross_amount=gross, net_amount=net, quantity=100.0,
                 type="dividend", description=desc, **mark, **kw)]


def _buy(n=1, net=2009.95, **kw):
    return _row("BUYSELL", n, date="2024-01-10", quantity=100.0, net_amount=net,
                gross_amount=2000.0, **kw)


def _rows(marked=True, gross=94.12, tax=14.12, buy_net=2009.95):
    """The entry's books: a buy, then a dividend and its TAX leg (marked:
    the parser's inferred 94.12 / 14.12; else the payer's own figures)."""
    mark = {"withholding_basis": "assumed"} if marked else {}
    return [_buy(net=buy_net),
            _row("TAX", 2, net_amount=tax, quantity=100.0, type="tax", **mark),
            _row("DIVIDEND", 3, gross_amount=gross, net_amount=round(gross - tax, 2),
                 quantity=100.0, type="dividend", **mark)]


def _year(native, *lines, year=2024, **kw):
    return v2_build([ln if isinstance(ln, dict) else tt(ln, n=i + 1)
                     for i, ln in enumerate(lines)], native, rate=1.35, year=year, **kw)


def _ledger(marked=True, **kw):
    return _year(_rows(marked, **kw), "CASHOPEN 2024-01-01 USD 3000 3300",
                 "CASHBAL 2024-12-31 USD 1070.05")


def _tax_gains(doc):
    """The gains of the year's TAX spends, in the events' order."""
    return [e["gain"] for e in doc["events"] if e["what"].startswith("TAX ")]


def _status(doc):
    """`tjs sum`'s FX status of a ledger (what `sum_words` reads)."""
    return {"year": doc["year"], "assumed_withholding": doc["assumed_withholding"]}


class TestTheLedgerCarriesTheMark(unittest.TestCase):
    """The ledger v2 itself (lib/fx_cash_v2 `build`)."""

    def test_the_event_and_the_payment(self):
        doc = _ledger()
        self.assertEqual([(e["what"], e.get("withholding_basis")) for e in doc["events"]],
                         [("BUYSELL ZZQX.US", None), ("TAX ZZQX.US", "assumed")])
        self.assertFalse([k for e in doc["events"] for k in e if k.startswith("_")])
        self.assertEqual([(e["symbol"], e["date"], e["book"], e["action"], e["tax"], e["id"],
                           e["fx_gain"], e["in_gain"], e["opening"], e["closing"], e["pool"])
                          for e in doc["assumed_withholding"]],
                         [("ZZQX.US", "2024-03-14", A, "DIVIDEND", 14.12, "id2", 3.53, True,
                           False, True, True)])
        self.assertEqual(sorted(doc["assumed_withholding"][0]), sorted(AW.FX_KEYS))
        verdict = {"reportable": 306.02}
        self.assertIn(f"reportable 306.02, {_SAID}; review it", V2.headline(doc, verdict))
        kept = doc["close"]["assumed_withholding"]
        self.assertEqual(sorted(kept[0]), sorted(AW.CLOSE_KEYS))
        self.assertEqual([(e["symbol"], e["book"], e["tax"], e["pool"], e["debt"]) for e in kept],
                         [("ZZQX.US", A, 14.12, True, False)])
        self.assertIsNone(V2.close_problem(doc["close"], 2024))
        self.assertTrue(doc["reliable"])

    def test_the_figures_do_not_move(self):
        marked, plain_ = _ledger(), _ledger(marked=False)
        for k in ("status", "reliable", "net_gain", "per_currency", "pools_year_end",
                  "reconciliation", "opening"):
            self.assertEqual(marked[k], plain_[k], k)
        self.assertEqual(marked["close"]["books"], plain_["close"]["books"])
        self.assertEqual((marked["net_gain"], marked["close"]["books"][A]["USD"]["cost"]),
                         (506.02, 1200.585))
        self.assertEqual([{k: v for k, v in e.items() if k != "withholding_basis"}
                          for e in marked["events"]], plain_["events"])

    def test_the_payers_own_figures_say_nothing(self):
        doc = _ledger(marked=False, gross=100.0, tax=20.0)
        self.assertEqual((doc["net_gain"], doc["close"]["books"][A]["USD"]["cost"]),
                         (507.49, 1202.055))
        self.assertEqual(doc["assumed_withholding"], [])
        self.assertNotIn("assumed_withholding", doc["close"])
        self.assertFalse(any("withholding_basis" in e for e in doc["events"]))
        self.assertNotIn("assumed", V2.headline(doc, {"reportable": 307.49}))
        self.assertNotIn("ASSUMED", V2.render(doc, None, "canada", width_=0))

    def test_the_report_names_each_payment(self):
        text = V2.render(_ledger(), {"reportable": 306.02, "rule": "s.39(1.1)", "note": ""},
                         "canada", width_=0)
        self.assertIn("ASSUMED WITHHOLDING — 1 dividend at an assumed 15% withholding", text)
        self.assertRegex(text, r"\n2024-03-14 +a/manual +ZZQX\.US +USD +14\.12 +3\.53 +yes\n")
        self.assertIn("The FX gain and the USD cost carried into 2025 rest on the rate, right "
                      "only where the payer withheld 15%.", text)

    def test_the_next_years_opening_says_it(self):
        y24 = _ledger()
        doc = _year(_rows(), "CASHBAL 2025-12-31 USD 1070.05", year=2025,
                    carry=dict(y24["close"]))
        self.assertEqual(doc["status"], "computed", doc["problems"])
        self.assertEqual(doc["opening"][f"{A} USD"]["assumed_withholding"], True)
        self.assertEqual([(e["date"], e["opening"], e["closing"], e["fx_gain"], e["in_gain"])
                          for e in doc["assumed_withholding"]],
                         [("2024-03-14", True, True, None, False)])
        said = V2.headline(doc, {"reportable": 0.0})
        self.assertIn(_COST, said)
        self.assertNotIn(_SAID, said)
        text = V2.render(doc, None, "canada", width_=0)
        self.assertIn("The opening cost rests on 1 dividend at an assumed 15% withholding that "
                      "the close of 2024 carried", text)
        self.assertRegex(text, r"\nUSD units \(a/manual\) +2024-03-14 +a/manual +ZZQX\.US +USD "
                               r"+14\.12 +yes\n")
        # Carried on while the pool holds units.
        self.assertEqual([e["date"] for e in doc["close"]["assumed_withholding"]],
                         ["2024-03-14"])

    def test_a_cashopen_line_replaces_the_carried_balance(self):
        y24 = _ledger()
        doc = _year(_rows(), "CASHOPEN 2025-01-01 USD 1070.05 1300",
                    "CASHBAL 2025-12-31 USD 1070.05", year=2025, carry=dict(y24["close"]))
        self.assertEqual(doc["assumed_withholding"], [])
        self.assertNotIn("assumed_withholding", doc["opening"][f"{A} USD"])

    def test_a_pool_spent_to_nothing_carries_none(self):
        doc = _year(_rows(buy_net=3080.0), "CASHOPEN 2024-01-01 USD 3000 3300",
                    "CASHBAL 2024-12-31 USD 0")
        self.assertEqual(len(doc["assumed_withholding"]), 1)
        self.assertNotIn("assumed_withholding", doc["close"])

    def test_a_damaged_list_is_refused(self):
        close = dict(_ledger()["close"], assumed_withholding=[{"symbol": "ZZQX.US"}])
        self.assertEqual(V2.close_problem(close, 2024),
                         "fx_cash_v2.assumed_withholding[0] has no account")
        doc = _year(_rows(), "CASHBAL 2025-12-31 USD 1070.05", year=2025,
                    carry=dict(close, assumed_withholding="ZZQX.US"))
        self.assertEqual((doc["status"], doc["reliable"]), ("not_computed", False))
        self.assertIn("close of 2024: its assumed_withholding is 'ZZQX.US', not a list of "
                      "payments", doc["problems"][-1]["text"])


def _legs(doc, native):
    """The year's payments as (row id, tax, fx_gain), and the TAX rows'
    own (id, tax, the gain of that row's event) in the walk's order."""
    taxes = [r for r in native if r["action"] == "TAX"]
    return ([(e["id"], e["tax"], e["fx_gain"]) for e in doc["assumed_withholding"]],
            [(r["id"], r["net_amount"], g) for r, g in zip(taxes, _tax_gains(doc))])


class TestEachTaxLegIsAPayment(unittest.TestCase):
    """Each marked TAX leg the ledger walks is one payment, as its row
    gives it: never joined to a dividend row, so no rank of amounts, no
    order of the rows and no id one side lacks can swap two payments'
    gains, and a leg without its dividend is no refusal."""

    def test_two_alike_in_one_book_keep_their_own_gains(self):
        # 80.01 then 80.00: two taxes of 14.12; in the export's order, and
        # with the legs in another.
        o_tax, o_div = _pay(2, 80.01, words="ORDINARY")
        s_tax, s_div = _pay(4, 80.00, words="SPECIAL")
        for order in ([o_tax, o_div, s_tax, s_div], [s_tax, o_div, o_tax, s_div]):
            with self.subTest(first=order[0]["description"]):
                native = [_buy()] + [dict(r) for r in order]
                doc = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300",
                            "CASHBAL 2024-12-31 USD 1150.06")
                self.assertEqual(doc["status"], "computed", doc["problems"])
                got, want = _legs(doc, native)
                self.assertNotEqual(want[0][2], want[1][2])
                self.assertEqual(got, want)

    def test_three_alike_in_words_keep_their_own_taxes(self):
        # One description, three payments of a day (the second 14.12 the
        # parser marks [fill #2]): each leg its own tax and gain.
        legs = _pay(2, 80.01) + _pay(4, 80.00) + _pay(6, 34.00)
        legs[2]["description"] += " [fill #2]"
        native = [_buy()] + legs
        doc = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300", "CASHBAL 2024-12-31 USD 1184.06")
        self.assertEqual(doc["status"], "computed", doc["problems"])
        got, want = _legs(doc, native)
        self.assertEqual(got, want)
        self.assertEqual([t for _i, t, _g in got], [14.12, 14.12, 6.0])

    def test_two_broker_accounts_keep_their_own_books(self):
        # One account label, two broker accounts (books A and B), the same
        # words; in the export's order, and with the legs in another.
        b_tax, b_div = _pay(2, 80.01, _book=B, source_account="bb")
        a_tax, a_div = _pay(4, 80.00, source_account="aa")
        for order in ([b_tax, b_div, a_tax, a_div], [a_tax, b_div, b_tax, a_div]):
            with self.subTest(first=order[0]["_book"]):
                native = [_buy()] + [dict(r) for r in order] + [_buy(6, _book=B)]
                doc = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300",
                            "CASHBAL 2024-12-31 USD 1070.05",
                            tt("CASHOPEN 2024-01-01 USD 3000 3300", book=B, n=3),
                            tt("CASHBAL 2024-12-31 USD 1070.06", book=B, n=4))
                self.assertEqual(doc["status"], "computed", doc["problems"])
                gain = {e["book"]: e["gain"] for e in doc["events"]
                        if e["what"].startswith("TAX ")}
                self.assertNotEqual(gain[A], gain[B])
                self.assertEqual(sorted((e["book"], e["id"], e["fx_gain"])
                                        for e in doc["assumed_withholding"]),
                                 [(A, "id4", gain[A]), (B, "id2", gain[B])])

    def test_a_tax_leg_alone_is_a_payment(self):
        # No dividend row beside it (another export's, or none): the leg is
        # listed, the ledger computed.
        doc = _year(_rows()[:2], "CASHOPEN 2024-01-01 USD 3000 3300",
                    "CASHBAL 2024-12-31 USD 975.93")
        self.assertEqual((doc["status"], doc["problems"]), ("computed", []))
        self.assertEqual([(e["symbol"], e["tax"], e["fx_gain"])
                          for e in doc["assumed_withholding"]], [("ZZQX.US", 14.12, 3.53)])

    def test_a_row_without_an_id_still_joins(self):
        native = _rows()
        for r in native[1:]:
            del r["id"]
        doc = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300", "CASHBAL 2024-12-31 USD 1070.05")
        self.assertEqual([(e["symbol"], e["id"], e["fx_gain"])
                          for e in doc["assumed_withholding"]], [("ZZQX.US", "rbc.csv #1", 3.53)])
        self.assertEqual(doc["close"]["assumed_withholding"][0]["symbol"], "ZZQX.US")

    def test_the_tax_of_a_reversal_is_no_spend(self):
        # A reversal: the gross goes out (its gain stays in the ledger's
        # total), the tax comes back in.
        native = [_buy()] + _pay(2, -80.00)
        doc = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300", "CASHBAL 2024-12-31 USD 910.05")
        self.assertEqual(doc["status"], "computed", doc["problems"])
        self.assertEqual([(e["what"], e["units"], e["gain"]) for e in doc["events"]][1:],
                         [("DIVIDEND ZZQX.US", 94.12, 23.2)])
        self.assertEqual([(e["tax"], e["fx_gain"]) for e in doc["assumed_withholding"]],
                         [(-14.12, None)])
        self.assertAlmostEqual(doc["net_gain"], 502.49 + 23.2, places=6)
        text = V2.render(doc, None, "canada", width_=0)
        self.assertRegex(text, r"\n2024-03-14 +a/manual +ZZQX\.US +USD +-14\.12 +- ")
        self.assertIn("spent (a reversal's negative: it came back)", text)

    def test_a_december_distribution_beside_a_dividend_of_its_day(self):
        # A trust's distribution of record 2024-12-30, paid 2025-01-08 with
        # another (unmarked) dividend: the income views date its income
        # 2024-12-30, its tax 2025-01-08 (`withholding_dates` leaves a
        # day of two income dates on the pay date), and so does the list.
        native = _pay(2, 80.00, symbol="ZZQX.TO", date="2025-01-08")
        native[1].update(income_label="distribution", record_date="2024-12-30")
        native.append(_row("DIVIDEND", 9, date="2025-01-08", symbol="ZZQX.TO", gross_amount=20.0,
                           net_amount=20.0, quantity=100.0, type="dividend"))
        rules = IncomeRules.from_settings(Settings.from_table({"country": "canada"}))
        doc = _year(native, "CASHOPEN 2025-01-01 USD 1000 1100", "CASHBAL 2025-12-31 USD 1100",
                    year=2025, income_rules=rules)
        self.assertEqual(doc["status"], "computed", doc["problems"])
        self.assertEqual([(e["date"], e["income_date"], e["tax_date"])
                          for e in doc["assumed_withholding"]],
                         [("2025-01-08", "2024-12-30", "2025-01-08")])
        divs = AW.payments(native, income_date=rules.income_date,
                           tax_date=lambda r: rules.withholding_dates(native).get(id(r)))
        self.assertEqual([(e["income_date"], e["tax_date"]) for e in divs],
                         [("2024-12-30", "2025-01-08")])

    def test_the_income_views_dates(self):
        # A Canadian trust's distribution, dated by its record date (as
        # `tjs divs-sum` dates it, its tax with it); `date` stays the day
        # the cash came.
        native = [_buy(symbol="ZZQX.TO")] + _pay(2, 80.00, symbol="ZZQX.TO")
        native[2].update(income_label="distribution", record_date="2024-02-28")
        rules = IncomeRules.from_settings(Settings.from_table({"country": "canada"}))
        self.assertEqual(rules.income_date(native[2]), "2024-02-28")
        for name in ("with ids", "without"):
            with self.subTest(name):
                if name == "without":
                    # (the income views' `payments` cannot name the leg:
                    # IncomeRules `withholding_dates` dates it)
                    for r in native:
                        r.pop("id", None)
                doc = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300",
                            "CASHBAL 2024-12-31 USD 1070.05", income_rules=rules)
                self.assertEqual([(e["date"], e["income_date"], e["tax_date"])
                                  for e in doc["assumed_withholding"]],
                                 [("2024-03-14", "2024-02-28", "2024-02-28")])


class TestTheCloseCarriesWhatTheCostHolds(unittest.TestCase):
    """What the close carries follows the cost: a pool until it has no
    units, a debt until it is repaid, and only a computed ledger's close;
    the next year takes only what an opening took from the close."""

    def test_a_debt_carries_its_payment(self):
        flt = ("CASHOPEN 2024-01-01 USD -1000 1100", "CASHBAL 2024-12-31 USD -920")
        y24 = _year(_pay(2, 80.00), *flt)
        self.assertEqual((y24["status"], y24["close"]["books"][A]["USD"]),
                         ("computed", {"units": -920.0, "cost": 1015.202382}))
        self.assertIn("assumed_withholding", y24["close"])
        self.assertEqual([(e["book"], e["pool"], e["debt"])
                          for e in y24["close"]["assumed_withholding"]], [(A, False, True)])
        self.assertIsNone(V2.close_problem(y24["close"], 2024))
        control = _year(_pay(2, 80.00, marked=False), *flt)
        self.assertEqual(control["close"]["books"][A]["USD"]["cost"], 1016.509804)
        self.assertNotIn("assumed_withholding", control["close"])
        y25 = _year(_pay(2, 80.00), "FXCONV 2025-02-03 CAD 1242 USD 920",
                    "CASHBAL 2025-12-31 USD 0", year=2025, carry=dict(y24["close"]))
        self.assertEqual(y25["status"], "computed", y25["problems"])
        self.assertTrue(y25["opening"][f"{A} USD"]["assumed_withholding"])
        self.assertEqual([(e["opening"], e["closing"], e["debt"], e["in_gain"])
                          for e in y25["assumed_withholding"]], [(True, False, True, True)])
        self.assertNotIn("assumed_withholding", y25["close"])
        self.assertRegex(V2.render(y25, None, "canada", width_=0),
                         r"\na/manual USD debt +2024-03-14 +a/manual +ZZQX\.US +USD +14\.12 +-\n")

    def test_a_debt_repaid_with_cash_brought_in_beside_the_pool(self):
        # 200 brought in at a declared cost join the pool that holds the
        # payment before they repay the debt of another account (TJ-6524): as
        # many units as before, and the year's gain rests on it all the same.
        doc = _year([], tt("CASHOPEN 2025-01-01 USD -200 260", B),
                    tt("CASHMOVE 2025-03-03 USD 200 cost=240", B),
                    tt("CASHBAL 2025-12-31 USD 0", B), year=2025,
                    carry=dict(_ledger()["close"], year=2024, currency="CAD"))
        self.assertEqual(doc["status"], "computed", doc["problems"])
        self.assertEqual([(e["in_gain"], e["closing"]) for e in doc["assumed_withholding"]],
                         [(True, True)])

    def test_a_pool_spent_to_nothing_and_bought_again_carries_none(self):
        doc = _year(_rows(), "CASHOPEN 2024-01-01 USD 3000 3300",
                    "FXCONV 2024-05-14 USD 1070.05 CAD 1444.57",
                    "FXCONV 2024-06-14 CAD 700 USD 500", "CASHBAL 2024-12-31 USD 500")
        self.assertEqual(doc["close"]["books"][A]["USD"], {"units": 500.0, "cost": 700.0})
        self.assertNotIn("assumed_withholding", doc["close"])
        self.assertEqual([(e["fx_gain"], e["closing"]) for e in doc["assumed_withholding"]],
                         [(3.53, False)])

    def test_a_move_short_by_a_rounding_leaves_none(self):
        # Book A moves its units to B, which receives 0.50 less (within the
        # tolerance) and converts them all: the pool's last 0.50 leaves it
        # after the walk, and the close records no units.
        doc = _year(_rows(), "CASHOPEN 2024-01-01 USD 3000 3300",
                    "CASHMOVE 2024-06-03 USD -1070.05 own", "CASHBAL 2024-12-31 USD 0",
                    tt("CASHOPEN 2024-01-01 USD 0 0", B, n=4),
                    tt("CASHMOVE 2024-06-03 USD 1069.55 own", B, n=5),
                    tt("FXCONV 2024-07-02 USD 1069.55 CAD 1400", B, n=6),
                    tt("CASHBAL 2024-12-31 USD 0", B, n=7))
        self.assertEqual(doc["status"], "computed", doc["problems"])
        self.assertNotIn("assumed_withholding", doc["close"])
        self.assertIsNone(V2.close_problem(doc["close"], 2024))

    def test_a_zero_opening_takes_nothing(self):
        # Book A spends its pool to nothing; B holds units at the close.
        native = _rows() + [_buy(6, _book=B, account="other")]
        y24 = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300",
                    "FXCONV 2024-05-14 USD 1070.05 CAD 1444.57", "CASHBAL 2024-12-31 USD 0",
                    tt("CASHOPEN 2024-01-01 USD 3000 3300", book=B, n=4),
                    tt("CASHBAL 2024-12-31 USD 990.05", book=B, n=5))
        self.assertEqual(y24["status"], "computed", y24["problems"])
        self.assertEqual([e["book"] for e in y24["close"]["assumed_withholding"]], [A])
        # The next year: A opens at zero from the close, B from a CASHOPEN line.
        y25 = _year(native, "CASHBAL 2025-12-31 USD 0",
                    tt("CASHOPEN 2025-01-01 USD 990.05 1275", book=B, n=2),
                    tt("CASHBAL 2025-12-31 USD 990.05", book=B, n=3),
                    year=2025, carry=dict(y24["close"]))
        self.assertEqual(y25["status"], "computed", y25["problems"])
        self.assertEqual(y25["opening"][f"{A} USD"]["units"], 0.0)
        self.assertFalse([k for k, v in y25["opening"].items() if v.get("assumed_withholding")])
        self.assertEqual(y25["assumed_withholding"], [])
        self.assertNotIn("assumed_withholding", y25["close"])

    def test_a_refused_ledger_carries_nothing(self):
        # A gap of 130.00: not computed, so `tjs close-year` records no
        # close; the year's list stays, and nothing says it is carried.
        doc = _year(_rows(), "CASHOPEN 2024-01-01 USD 3000 3300", "CASHBAL 2024-12-31 USD 1200.05")
        self.assertEqual(doc["status"], "not_computed")
        self.assertEqual([(e["symbol"], e["fx_gain"], e["closing"], e["pool"])
                          for e in doc["assumed_withholding"]], [("ZZQX.US", 3.53, False, False)])
        self.assertNotIn("assumed_withholding", doc["close"])
        text = V2.render(doc, None, "canada", width_=0)
        self.assertIn("IN 2025: none — the ledger is not computed, so no close is recorded and "
                      "nothing is carried into 2025.", text)
        self.assertRegex(text, r"\n2024-03-14 +a/manual +ZZQX\.US +USD +14\.12 +3\.53 +-\n")
        self.assertNotIn("carried into 2025 rest", text)
        self.assertIn("The FX gain rests on the rate", text)
        self.assertNotIn("carries into", _fx_assumed_words(_status(doc)))

    def test_a_kept_withdrawal_puts_no_gain_on_it(self):
        # The opening's USD, whose cost rests on the payment, leaves at its
        # cost (kept); the year's only gain is a EUR conversion's.
        y24 = _ledger()
        eur = ("CASHOPEN 2025-01-01 EUR 1000 1000", "FXCONV 2025-05-19 EUR 1000 CAD 1500",
               "CASHBAL 2025-12-31 EUR 0")
        doc = _year(_rows(), "CASHBAL 2025-12-31 USD 0", "CASHMOVE 2025-03-17 USD -1070.05 kept",
                    *eur, year=2025, carry=dict(y24["close"]))
        self.assertEqual((doc["status"], doc["net_gain"]), ("computed", 500.0), doc["problems"])
        self.assertEqual([(e["opening"], e["in_gain"], e["closing"])
                          for e in doc["assumed_withholding"]], [(True, False, False)])
        said = V2.headline(doc, {"reportable": 300.0})
        self.assertIn(_COST, said)
        self.assertNotIn(_SAID, said)
        words = _fx_assumed_words(_status(doc))
        self.assertNotIn("Its gain rests", words)
        self.assertIn("Its opening cost rests on 1 dividend", words)
        # Kept, not withdrawn: still none of the gain rests on it.
        held = _year(_rows(), "CASHBAL 2025-12-31 USD 1070.05", *eur, year=2025,
                     carry=dict(y24["close"]))
        self.assertEqual([(e["in_gain"], e["closing"]) for e in held["assumed_withholding"]],
                         [(False, True)])
        self.assertIn(_COST, V2.headline(held, {"reportable": 300.0}))

    def test_the_opening_names_each_pool_it_rests_on(self):
        # USD in transit between books A and B at the close, EUR in A: each
        # payment under the pool its tax moved, the transit named.
        native = ([_buy()] + _pay(2, 80.00)
                  + _pay(4, 34.00, date="2024-04-11", symbol="ZZQY.US", currency="EUR")
                  + [_buy(6, _book=B, account="other")])
        y24 = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300", "CASHBAL 2024-12-31 USD 0",
                    "CASHMOVE 2024-12-31 USD -1070.05 own", "CASHOPEN 2024-01-01 EUR 100 110",
                    "CASHBAL 2024-12-31 EUR 134",
                    tt("CASHOPEN 2024-01-01 USD 2009.95 2100", B, n=6),
                    tt("CASHBAL 2024-12-31 USD 0", B, n=7),
                    tt("CASHMOVE 2025-01-02 USD 1070.05 own", B, n=8))
        self.assertEqual(y24["status"], "computed", y24["problems"])
        self.assertIn("USD", y24["close"]["transit"])
        y25 = _year(native, "CASHBAL 2025-12-31 USD 0", "CASHBAL 2025-12-31 EUR 134",
                    tt("CASHBAL 2025-12-31 USD 1070.05", B, n=3),
                    tt("CASHMOVE 2025-01-02 USD 1070.05 own", B, n=4),
                    year=2025, carry=dict(y24["close"]))
        self.assertEqual(y25["status"], "computed", y25["problems"])
        self.assertEqual(sorted((e["symbol"], e["currency"], e["pool"], e["transit"])
                                for e in y25["assumed_withholding"]),
                         [("ZZQX.US", "USD", True, True), ("ZZQY.US", "EUR", True, False)])
        self.assertEqual([k for k, v in y25["opening"].items() if v.get("assumed_withholding")],
                         [f"{A} EUR"])
        text = V2.render(y25, None, "canada", width_=0)
        self.assertRegex(text, r"\nEUR units \(a/manual\) +2024-04-11 +a/manual +ZZQY\.US +EUR "
                               r"+6\.00 +yes\n")
        self.assertRegex(text, r"\nUSD units \(in transit\) +2024-03-14 +a/manual +ZZQX\.US "
                               r"+USD +14\.12 +yes\n")
        self.assertEqual(len(re.findall(r"\n\S+ units \(", text)), 2)


class TestOneCheckOfACloseList(unittest.TestCase):
    """A close's `assumed_withholding` is checked whole, by `tjs
    check-filed` (close_problem) and the next year's carry alike."""

    def _close(self, value):
        return dict(_ledger()["close"], assumed_withholding=value)

    def test_damage_is_refused_by_both(self):
        good = _ledger()["close"]["assumed_withholding"][0]
        cases = {
            "null": (None, "assumed_withholding is None, not a list of payments"),
            "short": ([{"symbol": "ZZQX.US", "date": "2024-03-14", "currency": "USD"}],
                      "assumed_withholding[0] has no account"),
            "another currency": ([dict(good, currency="EUR")],
                                 "assumed_withholding[0] rests on the EUR units, and the "
                                 "close holds none"),
            "no debt": ([dict(good, pool=False, debt=True)],
                        "assumed_withholding[0] rests on a/manual's USD debt, and the close "
                        "records none"),
            "not finite": ([dict(good, tax=math.inf)],
                           "assumed_withholding[0] has the tax inf, not a finite number"),
            "a bad date": ([dict(good, tax_date="2024-02-30")],
                           "assumed_withholding[0] has the tax_date '2024-02-30', not a date "
                           "(YYYY-MM-DD)"),
        }
        for name, (value, said) in cases.items():
            with self.subTest(name):
                close = self._close(value)
                self.assertEqual(V2.close_problem(close, 2024), f"fx_cash_v2.{said}")
                # Even where a CASHOPEN line replaces the carried balance.
                doc = _year(_rows(), "CASHOPEN 2025-01-01 USD 1070.05 1300",
                            "CASHBAL 2025-12-31 USD 1070.05", year=2025, carry=close)
                self.assertEqual((doc["status"], doc["reliable"]), ("not_computed", False))
                self.assertIn(f"close of 2024: its {said} — the prior-year record is damaged",
                              doc["problems"][-1]["text"])

    def test_an_older_close_has_none(self):
        close = _ledger()["close"]
        del close["assumed_withholding"]
        self.assertIsNone(V2.close_problem(close, 2024))
        doc = _year(_rows(), "CASHBAL 2025-12-31 USD 1070.05", year=2025, carry=close)
        self.assertEqual((doc["status"], doc["assumed_withholding"]), ("computed", []))

    def test_a_key_written_twice_is_refused_by_the_carry(self):
        close = _ledger()["close"]
        text = json.dumps({"year": 2024, "country": "canada", "fx_cash_v2": close})
        at = text.index('"fx_cash_v2": {') + len('"fx_cash_v2": {')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            (root / "filed").mkdir(parents=True)
            (root / "filed" / "2024.json").write_text(
                text[:at] + '"assumed_withholding": [], ' + text[at:])
            carry = _fx_cash_carry(root, Settings.from_table({}), 2025, country="canada")
        self.assertIn("problem", carry)
        self.assertIn("the key 'assumed_withholding' is written twice in one object",
                      carry["problem"])


    def test_a_lock_with_a_byte_order_mark_is_read_as_check_filed_reads_it(self):
        # One reader for the record (filed_locks `load_lock_json`): a lock
        # saved with a UTF-8 byte order mark carries what the same lock
        # without it carries.
        close = _ledger()["close"]
        text = json.dumps({"year": 2024, "country": "canada", "fx_cash_v2": close})
        got = {}
        for name, encoding in (("plain", "utf-8"), ("with a mark", "utf-8-sig")):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "project"
                (root / "filed").mkdir(parents=True)
                (root / "filed" / "2024.json").write_text(text, encoding=encoding)
                head = (root / "filed" / "2024.json").read_bytes()[:3]
                self.assertEqual(head == b"\xef\xbb\xbf", encoding == "utf-8-sig")
                got[name] = _fx_cash_carry(root, Settings.from_table({}), 2025, country="canada")
        self.assertNotIn("problem", got["plain"])
        self.assertEqual(got["with a mark"], got["plain"])
        self.assertEqual(got["plain"]["books"][A]["USD"], {"units": 1070.05, "cost": 1200.585})


class TestTheWordsNameEachPayment(unittest.TestCase):
    """`tjs sum --details` and the reports name every payment, told from
    every other, by what its tax did; only a short notice previews, and
    says so."""

    def test_what_the_opening_alone_rests_on(self):
        y25 = _year(_rows(), "CASHBAL 2025-12-31 USD 1070.05", year=2025,
                    carry=dict(_ledger()["close"]))
        words = _flat(_fx_assumed_words(_status(y25)))
        self.assertEqual(words, "Its opening cost rests on 1 dividend at an assumed 15% "
                         "withholding that the close of 2024 carried: ZZQX.US 2024-03-14 "
                         "(a/manual, USD 14.12 tax). The cost it carries into 2026 rests on "
                         "each of them. The tax of each was inferred from its net, right only "
                         "where the payer withheld 15%.")

    def test_no_word_of_a_cost_carried_on_where_the_close_holds_none(self):
        doc = _year(_rows(), "CASHOPEN 2024-01-01 USD 3000 3300",
                    "FXCONV 2024-05-14 USD 1070.05 CAD 1444.57", "CASHBAL 2024-12-31 USD 0")
        words = _fx_assumed_words(_status(doc))
        self.assertIn("Its gain rests on 1 dividend at an assumed 15% withholding: ZZQX.US "
                      "2024-03-14 (a/manual, USD 14.12 tax spent).", words)
        self.assertNotIn("carries into", words)

    def test_each_tax_said_as_it_moved(self):
        # March spent its tax; April's reversal got its tax back.
        native = ([_buy()] + _pay(2, 80.00)
                  + _pay(4, -34.00, date="2024-04-11", symbol="ZZQY.US"))
        doc = _year(native, "CASHOPEN 2024-01-01 USD 4100 4592", "CASHBAL 2024-12-30 USD 2136.05")
        self.assertEqual(doc["status"], "computed", doc["problems"])
        self.assertEqual([(e["symbol"], e["tax"], e["fx_gain"])
                          for e in doc["assumed_withholding"]],
                         [("ZZQX.US", 14.12, 3.25), ("ZZQY.US", -6.0, None)])
        words = _flat(_fx_assumed_words(_status(doc)))
        self.assertIn("ZZQX.US 2024-03-14 (a/manual, USD 14.12 tax spent); ZZQY.US 2024-04-11 "
                      "(a/manual, USD 6.00 tax came back)", words)
        self.assertNotIn("spends that tax", words)
        self.assertNotIn("each were inferred", words)

    def test_a_zero_tax_is_said_as_none_spent(self):
        # A net of 0.01: a tax of 0.00, no cash; its gross alone came in,
        # and the cost the close carries rests on it.
        alone = _year([_buy()] + _pay(2, 0.01), "CASHOPEN 2024-01-01 USD 3000 3300",
                      "CASHBAL 2024-12-31 USD 990.06")
        self.assertEqual([(e["tax"], e["fx_gain"], e["in_gain"], e["closing"])
                          for e in alone["assumed_withholding"]], [(0.0, None, False, True)])
        self.assertEqual(_flat(_fx_assumed_words(_status(alone))),
                         "The cost it carries into 2025 rests on ZZQX.US 2024-03-14 (a/manual, "
                         "USD 0.00 tax, none spent). The tax of each was inferred from its net, "
                         "right only where the payer withheld 15%.")
        self.assertIn("0.00: none spent, the payment's gross alone moved the cash",
                      _flat(V2.render(alone, None, "canada", width_=0)))
        # A reversal of 0.02: its gross leaves, a disposal with a gain.
        rev = _year([_buy()] + _pay(2, -0.02), "CASHOPEN 2024-01-01 USD 3000 3000",
                    "CASHBAL 2024-12-31 USD 990.03")
        self.assertEqual([(e["what"], e["gain"]) for e in rev["events"]][1:],
                         [("DIVIDEND ZZQX.US", 0.01)])
        self.assertEqual([(e["tax"], e["fx_gain"], e["in_gain"])
                          for e in rev["assumed_withholding"]], [(0.0, None, True)])
        self.assertIn("Its gain rests on 1 dividend at an assumed 15% withholding: ZZQX.US "
                      "2024-03-14 (a/manual, USD 0.00 tax, none spent).",
                      _fx_assumed_words(_status(rev)))
        # Beside a real one, each.
        both = _year([_buy()] + _pay(2, 80.00) + _pay(4, 0.01, date="2024-04-11",
                                                       symbol="ZZQY.US"),
                     "CASHOPEN 2024-01-01 USD 3000 3300", "CASHBAL 2024-12-31 USD 1070.06")
        self.assertEqual([(e["symbol"], e["tax"], e["fx_gain"])
                          for e in both["assumed_withholding"]],
                         [("ZZQX.US", 14.12, 3.53), ("ZZQY.US", 0.0, None)])
        # Its rows without ids (the income views cannot name its gross):
        # listed still, from the row.
        legs = _pay(2, 0.01)
        for r in legs:
            del r["id"]
        bare = _year([_buy()] + legs, "CASHOPEN 2024-01-01 USD 3000 3300",
                     "CASHBAL 2024-12-31 USD 990.06")
        self.assertEqual([(e["tax"], e["id"], e["closing"]) for e in bare["assumed_withholding"]],
                         [(0.0, "rbc.csv #1", False)])

    def test_a_dividend_and_a_payment_in_lieu_told_apart(self):
        native = ([_buy()] + _pay(2, 80.00)
                  + _pay(4, 80.00, words="PAYMENT IN LIEU OF DIVIDEND"))
        doc = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300", "CASHBAL 2024-12-31 USD 1150.05")
        self.assertEqual(doc["status"], "computed", doc["problems"])
        got, want = _legs(doc, native)
        self.assertEqual(got, want)
        self.assertEqual([(e["action"], e["fx_gain"]) for e in doc["assumed_withholding"]],
                         [("DIVIDEND", want[0][2]), ("DIVIDEND_IN_LIEU", want[1][2])])
        names = AW.payment_names(doc["assumed_withholding"])
        self.assertEqual(names, ["ZZQX.US 2024-03-14 (dividend, a/manual, USD 14.12 tax spent)",
                                 "ZZQX.US 2024-03-14 (payment in lieu, a/manual, USD 14.12 tax "
                                 "spent)"])
        text = V2.render(doc, None, "canada", width_=0)
        self.assertRegex(text, rf"\n2024-03-14 +a/manual +ZZQX\.US +USD +dividend +14\.12 "
                               rf"+{want[0][2]:.2f} +yes\n")
        self.assertRegex(text, rf"\n2024-03-14 +a/manual +ZZQX\.US +USD +payment in lieu "
                               rf"+14\.12 +{want[1][2]:.2f} +yes\n")
        y25 = _year(native, "CASHBAL 2025-12-31 USD 1150.05", year=2025, carry=dict(doc["close"]))
        rows = [ln for ln in V2.render(y25, None, "canada", width_=0).splitlines()
                if ln.startswith("USD units")]
        self.assertEqual(len(set(rows)), 2, rows)

    def test_two_alike_named_by_their_rows(self):
        native = [_buy()] + _pay(2, 80.00) + _pay(4, 80.00)
        doc = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300", "CASHBAL 2024-12-31 USD 1150.05")
        names = AW.payment_names(doc["assumed_withholding"])
        self.assertEqual(names, ["ZZQX.US 2024-03-14 (a/manual, USD 14.12 tax spent, row id2)",
                                 "ZZQX.US 2024-03-14 (a/manual, USD 14.12 tax spent, row id4)"])
        self.assertIn(names[1], _fx_assumed_words(_status(doc)))
        text = V2.render(doc, None, "canada", width_=0)
        self.assertRegex(text, r"\n2024-03-14 +a/manual +ZZQX\.US +USD +14\.12 +id4 +\d")

    def test_two_alike_without_ids_named_by_their_place(self):
        # No ids (or one shared): the export and each leg's place in it,
        # through the close into the next year's opening.
        legs = _pay(2, 80.01) + _pay(4, 80.00)
        for r in legs:
            del r["id"]
        y24 = _year([_buy()] + legs, "CASHOPEN 2024-01-01 USD 3000 3300",
                    "CASHBAL 2024-12-31 USD 1150.06")
        self.assertEqual([(e["id"], e["fx_gain"]) for e in y24["assumed_withholding"]],
                         [("rbc.csv #1", 3.53), ("rbc.csv #2", 3.22)])
        self.assertEqual(AW.payment_names(y24["assumed_withholding"]),
                         ["ZZQX.US 2024-03-14 (a/manual, USD 14.12 tax spent, row rbc.csv #1)",
                          "ZZQX.US 2024-03-14 (a/manual, USD 14.12 tax spent, row rbc.csv #2)"])
        self.assertEqual([e["id"] for e in y24["close"]["assumed_withholding"]],
                         ["rbc.csv #1", "rbc.csv #2"])
        self.assertIsNone(V2.close_problem(y24["close"], 2024))
        y25 = _year(_rows(), "CASHBAL 2025-12-31 USD 1150.06", year=2025, carry=dict(y24["close"]))
        rows = [ln for ln in V2.render(y25, None, "canada", width_=0).splitlines()
                if ln.startswith("USD units")]
        self.assertEqual(len(rows), 2)
        self.assertRegex(rows[0], r" rbc\.csv #1 +yes$")
        self.assertRegex(rows[1], r" rbc\.csv #2 +yes$")
        # One id shared by two rows: the same.
        shared = _pay(2, 80.01) + _pay(4, 80.00)
        shared[0]["id"] = shared[2]["id"] = "id9"
        doc = _year([_buy()] + shared, "CASHOPEN 2024-01-01 USD 3000 3300",
                    "CASHBAL 2024-12-31 USD 1150.06")
        self.assertEqual([e["id"] for e in doc["assumed_withholding"]],
                         ["rbc.csv #1", "rbc.csv #2"])

    def test_three_payments_each_named(self):
        native = ([_buy()] + _pay(2, 80.00) + _pay(4, 34.00, date="2024-04-11", symbol="ZZQY.US")
                  + _pay(6, 17.00, date="2024-05-08", symbol="ZZQZ.US"))
        y24 = _year(native, "CASHOPEN 2024-01-01 USD 3000 3300", "CASHBAL 2024-12-31 USD 1121.05")
        kept = y24["close"]["assumed_withholding"]
        self.assertEqual(len(kept), 3)
        self.assertEqual(AW.close_words(kept),
                         "the cost of the USD units rests on 3 dividends at an assumed 15% "
                         "withholding (ZZQX.US 2024-03-14, ZZQY.US 2024-04-11, +1 more — a "
                         "preview: `tjs fx-cash` lists each)")
        y25 = _year(native, "CASHBAL 2025-12-31 USD 1121.05", year=2025, carry=dict(y24["close"]))
        words = _fx_assumed_words(_status(y25))
        text = V2.render(y25, None, "canada", width_=0)
        for sym, when, tax in (("ZZQX.US", "2024-03-14", "14.12"),
                               ("ZZQY.US", "2024-04-11", "6.00"),
                               ("ZZQZ.US", "2024-05-08", "3.00")):
            self.assertIn(f"{sym} {when} (a/manual, USD {tax} tax)", words)
            self.assertRegex(text, rf"\nUSD units \(a/manual\) +{when} +a/manual +{sym} +USD "
                                   rf"+{tax} +yes\n")

    def test_two_alike_are_a_preview(self):
        kept = [{"symbol": "ZZQX.US", "date": "2024-03-14", "currency": "USD", "book": b,
                 "pool": True, "debt": False, "action": "DIVIDEND"} for b in (A, B)]
        self.assertIn("(ZZQX.US 2024-03-14, ZZQX.US 2024-03-14 — a preview: `tjs fx-cash` "
                      "lists each)", AW.close_words(kept))


class TestTheDefaultLedgerMarksItsEvent(unittest.TestCase):

    def test_v1(self):
        for marked, said in ((True, ["assumed"]), (False, [])):
            doc = build_ledger(_rows(marked), "CAD", {}, 2024, rate_of=lambda c, d: 1.35)
            self.assertEqual([e["withholding_basis"] for e in doc["events"]
                              if "withholding_basis" in e], said)
            text = "\n".join(render_events(doc["events"], width_=0))
            self.assertEqual("ZZQX.US (assumed 15% withholding)" in text, marked)


def _project(tmp, name, rows, year=2024, flt=_FLOAT, settings=""):
    root = build(tmp, name, {"margin/rbc.csv": export(*rows), "margin/float.tt": flt,
                             "slips/slips.toml": slips(t5(), year=year)},
                 settings=_SET + settings, year=year)
    tjs(root, "run")
    return root


class TestTheEntrysCase(unittest.TestCase):
    """The backlog entry's projects through `tjs`: the net-only dividend
    (case) and the payer's own 100 / 20 (control)."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.case = _project(cls._tmp.name, "case", [div("March 14, 2024", "80.00"), buy()])
        cls.control = _project(cls._tmp.name, "control", [
            taxrow("March 14, 2024", "-20.00"), plain("March 14, 2024", "100.00"), buy()])

    def test_fx_cash(self):
        doc = json.loads(tjs(self.case, "fx-cash", "--events", "--json")[1])
        self.assertEqual((doc["status"], doc["reliable"], doc["net_gain"], doc["reportable"]),
                         ("computed", True, 506.02, 306.02))
        self.assertEqual(doc["close"]["books"]["margin/rbc"]["USD"]["cost"], 1200.585)
        self.assertEqual([e.get("withholding_basis") for e in doc["events"]], [None, "assumed"])
        self.assertEqual([(e["account"], e["book"], e["symbol"], e["action"], e["tax"],
                           e["fx_gain"]) for e in doc["assumed_withholding"]],
                         [("margin", "margin/rbc", "ZZQX.US", "DIVIDEND", 14.12, 3.53)])
        self.assertIn(_SAID, doc["headline"])
        text = tjs(self.case, "fx-cash", "--events", width=100)[1]
        self.assertIn(_SAID, _flat(text))
        self.assertRegex(text, r"\n2024-03-14 +margin/rbc +ZZQX\.US +USD +14\.12 +3\.53 +yes\n")
        self.assertRegex(text, r"\+3\.53 +TAX ZZQX\.US \(assumed 15% withholding\)\n")

    def test_fx_cash_control(self):
        doc = json.loads(tjs(self.control, "fx-cash", "--events", "--json")[1])
        self.assertEqual((doc["reliable"], doc["net_gain"], doc["reportable"]),
                         (True, 507.49, 307.49))
        self.assertEqual(doc["close"]["books"]["margin/rbc"]["USD"]["cost"], 1202.055)
        self.assertEqual(doc["assumed_withholding"], [])
        self.assertNotIn("assumed", tjs(self.control, "fx-cash", "--events")[1])

    def test_sum(self):
        text = tjs(self.case, "sum", width=100)[1]
        act = ("! FX on foreign cash (line 15300), not in the rows: reportable 306.02; tax "
               "assumed — tjs fx-cash")
        self.assertIn(act + "\n", text)
        self.assertLessEqual(len(act), 100)
        self.assertIn("Its gain rests on 1 dividend at an assumed 15% withholding: ZZQX.US "
                      "2024-03-14 (margin/rbc, USD 14.12 tax spent). The cost it carries into "
                      "2025 rests on each of them. The tax of each was inferred from its net, "
                      "right only where the payer withheld 15%.",
                      _flat(tjs(self.case, "sum", "--details")[1]))
        fx = json.loads(tjs(self.case, "sum", "--json")[1])["filing"]["fx_cash"]
        self.assertEqual((fx["reliable"], fx["reportable"]), (True, 306.02))
        self.assertEqual([(e["symbol"], e["tax"], e["closing"]) for e in fx["assumed_withholding"]],
                         [("ZZQX.US", 14.12, True)])
        self.assertIn(_SAID, fx["headline"])

    def test_sum_control(self):
        text = tjs(self.control, "sum", width=100)[1]
        self.assertIn("! FX on foreign cash (line 15300), not in the rows: reportable 307.49 "
                      "— tjs fx-cash\n", text)
        fx = json.loads(tjs(self.control, "sum", "--json")[1])["filing"]["fx_cash"]
        self.assertEqual(fx["assumed_withholding"], [])

    def test_close_year_and_the_next_opening(self):
        root = self.case.parent / "closed"
        shutil.copytree(self.case, root, copy_function=shutil.copy2)
        text = _flat(tjs(root, "close-year", "--yes")[1])
        self.assertIn("Recorded the FX-on-cash ledger v2's close for the 2025 opening pool; the "
                      "cost of the USD units rests on 1 dividend at an assumed 15% withholding "
                      "(ZZQX.US 2024-03-14).", text)
        close = json.loads((root / "filed" / "2024.json").read_text())["fx_cash_v2"]
        self.assertEqual(close["books"]["margin/rbc"]["USD"]["cost"], 1200.585)
        self.assertEqual([(e["symbol"], e["date"], e["tax"], e["book"], e["pool"], e["debt"])
                          for e in close["assumed_withholding"]],
                         [("ZZQX.US", "2024-03-14", 14.12, "margin/rbc", True, False)])
        self.assertEqual(tjs(root, "check-filed")[0], 0)
        nxt = build(self.case.parent, "next", {
            "margin/rbc.csv": export(div("March 14, 2024", "80.00"), buy(), as_of="Feb 3, 2026"),
            "margin/float.tt": "CASHBAL 2025-12-31 USD 1070.05 at=rbc\n"}, settings=_SET,
            year=2025)
        (nxt / "filed").mkdir()
        shutil.copy2(root / "filed" / "2024.json", nxt / "filed" / "2024.json")
        tjs(nxt, "run")
        doc = json.loads(tjs(nxt, "fx-cash", "--json")[1])
        self.assertEqual(doc["opening"]["margin/rbc USD"]["assumed_withholding"], True)
        self.assertEqual([(e["date"], e["opening"], e["fx_gain"])
                          for e in doc["assumed_withholding"]], [("2024-03-14", True, None)])
        self.assertIn(_COST, doc["headline"])
        self.assertIn("The opening cost rests on 1 dividend at an assumed 15% withholding that "
                      "the close of 2024 carried", _flat(tjs(nxt, "fx-cash")[1]))
        # Its detail: the opening's payment, no spend of the year.
        said = _flat(tjs(nxt, "sum", "--details")[1])
        self.assertIn("Its opening cost rests on 1 dividend at an assumed 15% withholding that "
                      "the close of 2024 carried: ZZQX.US 2024-03-14 (margin/rbc, USD 14.12 tax).",
                      said)
        self.assertNotIn("Its gain rests", said)

    def test_close_year_control(self):
        root = self.control.parent / "closed_control"
        shutil.copytree(self.control, root, copy_function=shutil.copy2)
        text = tjs(root, "close-year", "--yes")[1]
        self.assertIn("Recorded the FX-on-cash ledger v2's close for the 2025 opening pool.",
                      _flat(text))
        self.assertNotIn("assumed", text)
        close = json.loads((root / "filed" / "2024.json").read_text())["fx_cash_v2"]
        self.assertNotIn("assumed_withholding", close)


# The income views' payments, by their own pairing, which the FX
# ledger's list leaves as it was (each as `_income` reads it).
_THREE = [(34.0, 40.0, 6.0), (80.0, 94.12, 14.12), (80.01, 94.13, 14.12)]
_THREE_CAD = ["net 45.90, gross 54.00, foreign tax 8.10 CAD",
              "net 108.00, gross 127.06, foreign tax 19.06 CAD",
              "net 108.01, gross 127.08, foreign tax 19.06 CAD"]
THREE_AS_BEFORE = (_THREE, _THREE, _THREE_CAD, _THREE_CAD)
TWO_AS_BEFORE = (_THREE[1:], _THREE[1:], _THREE_CAD[1:], _THREE_CAD[1:])
_ROUNDS = [(79.91, 94.01, 14.1), (79.91, 94.02, 14.11)]
ROUNDS_AS_BEFORE = (_ROUNDS, _ROUNDS, ["net 107.88, gross 126.91, foreign tax 19.04 CAD",
                                       "net 107.88, gross 126.93, foreign tax 19.05 CAD"],
                    ["net 107.88, gross 126.91, foreign tax 19.04 CAD",
                     "net 107.88, gross 126.93, foreign tax 19.05 CAD"])
# The FX ledger's three TAX legs: (tax, fx_gain) in the walk's order.
THREE_TAX_LEGS = [(14.12, 3.53), (14.12, 3.22), (6.0, 1.26)]


class TestADebtCarriedIntoAnotherBook(unittest.TestCase):
    """A debt the close of 2024 carries on, in a 2025 whose `margin/rbc`
    is another broker account: the old account's book opens owing it
    (`margin/rbc:0d7c`), and the payment is named by that book."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        y24 = _project(cls._tmp.name, "debt", [div("March 14, 2024", "80.00"), buy(cur="CAD")],
                       flt="CASHOPEN 2024-01-01 USD -1000 1100 at=rbc\n"
                           "CASHBAL 2024-12-31 USD -920 at=rbc\n")
        tjs(y24, "close-year", "--yes")
        cls.root = build(cls._tmp.name, "debt_2025", {
            "margin/rbc.csv": export(buy("January 8, 2025", acct=BROKER_IDS[1]),
                                     as_of="Feb 3, 2026"),
            "margin/float.tt": "CASHOPEN 2025-01-01 USD 3000 3300 at=rbc\n"
                               "CASHBAL 2025-12-31 USD 990.05 at=rbc\n"}, settings=_SET,
            year=2025)
        (cls.root / "filed").mkdir()
        shutil.copy2(y24 / "filed" / "2024.json", cls.root / "filed" / "2024.json")
        tjs(cls.root, "run")

    def test_the_book_that_opens_owing_it(self):
        doc = json.loads(tjs(self.root, "fx-cash", "--json")[1])
        self.assertEqual(doc["status"], "computed", doc["problems"])
        self.assertEqual(doc["opening"]["margin/rbc:0d7c USD"]["units"], -920.0)
        self.assertEqual([(e["book"], e["opening"], e["debt"], e["closing"])
                          for e in doc["assumed_withholding"]],
                         [("margin/rbc:0d7c", True, True, True)])
        self.assertRegex(tjs(self.root, "fx-cash", width=120)[1],
                         r"\nmargin/rbc:0d7c USD debt +2024-03-14 +margin/rbc:0d7c +ZZQX\.TO +USD "
                         r"+14\.12 +yes\n")


def _income(root):
    """Each payment of the income views, as (net, gross, tax) in `tjs
    divs-sum --json`, `tjs slip-audit --json`, and the lines of `tjs run
    --details` and the account's report (in CAD, as they print it)."""
    pick = ("net", "gross", "tax")
    divs = json.loads(tjs(root, "divs-sum", "--json")[1])["assumed_withholding"]
    audit = json.loads(tjs(root, "slip-audit", "--json", check=False)[1])["assumed_withholding"]
    lines = [ln.split(": ", 1)[1] for ln in tjs(root, "run", "--details")[1].splitlines()
             if "(rbc.csv, paid in" in ln]
    report = [ln.split(": ", 1)[1] for ln in (root / "reports" / "margin.sum").read_text()
              .splitlines() if "(rbc.csv, paid in" in ln]
    return ([tuple(e[k] for k in pick) for e in divs],
            [tuple(e[k] for k in pick) for e in audit], lines, report)


class TestTheIncomeViewsStayAsTheyWere(unittest.TestCase):
    """The income views pair a payment's legs as before, whatever the FX
    ledger lists: three payments of a day in one description (80.01,
    80.00, 34.00), two of them alone, and two whose nets round alike
    (79.905 and 79.915); the FX ledger computes each, its TAX legs
    listed as they are."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = cls._tmp.name
        pay = [div("March 14, 2024", "80.01"), div("March 14, 2024", "80.00"),
               div("March 14, 2024", "34.00")]
        cls.three = _project(tmp, "three", pay + [buy()], flt=_FLOAT.replace("1070.05", "1184.06"))
        cls.two = _project(tmp, "two", pay[:2] + [buy()], flt=_FLOAT.replace("1070.05", "1150.06"))
        cls.rounds = _project(tmp, "rounds", [
            div("March 14, 2024", "79.905", words="ORDINARY"),
            div("March 14, 2024", "79.915", words="SPECIAL"), buy()],
            flt=_FLOAT.replace("1070.05", "1149.87"))
        cls.cad = _project(tmp, "cad", [
            div("March 14, 2024", "80.01", cur="CAD"), div("March 14, 2024", "80.00", cur="CAD"),
            div("March 14, 2024", "34.00", cur="CAD"), buy()],
            flt=_FLOAT.replace("1070.05", "990.05"))

    def test_three_payments_of_a_day(self):
        self.assertEqual(_income(self.three), THREE_AS_BEFORE)

    def test_two_payments_of_a_day(self):
        self.assertEqual(_income(self.two), TWO_AS_BEFORE)

    def test_two_nets_that_round_alike(self):
        self.assertEqual(_income(self.rounds), ROUNDS_AS_BEFORE)

    def test_the_fx_ledger_computes_each(self):
        doc = json.loads(tjs(self.three, "fx-cash", "--events", "--json")[1])
        self.assertEqual((doc["status"], doc["net_gain"], doc["reportable"]),
                         ("computed", 510.49, 310.49))
        self.assertEqual([(e["tax"], e["fx_gain"]) for e in doc["assumed_withholding"]],
                         THREE_TAX_LEGS)
        self.assertEqual([e["fx_gain"] for e in doc["assumed_withholding"]], _tax_gains(doc))
        root = self.three.parent / "three_closed"
        shutil.copytree(self.three, root, copy_function=shutil.copy2)
        tjs(root, "close-year", "--yes")
        close = json.loads((root / "filed" / "2024.json").read_text())["fx_cash_v2"]
        self.assertEqual(close["books"]["margin/rbc"]["USD"], {"units": 1184.06,
                                                               "cost": 1358.974066})
        self.assertEqual(len(close["assumed_withholding"]), 3)
        cad = json.loads(tjs(self.cad, "fx-cash", "--json")[1])
        self.assertEqual((cad["status"], cad["reportable"], cad["assumed_withholding"]),
                         ("computed", 302.49, []))


class TestTheProjectsOfEachLegAndTheWidth(unittest.TestCase):
    """Through `tjs`: two broker accounts in one export whose payments
    are alike in amount, a dividend and a payment in lieu of a day, a
    trust's distribution dated by its record date, a ledger that does not
    reconcile, and the FX act-on lines of `tjs sum` and `tjs estimate` at
    100 columns (an earlier year's warning, the report's path, a large
    figure)."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = cls._tmp.name
        two = BROKER_IDS[1]
        cls.accounts = _project(tmp, "accounts", [
            div("March 14, 2024", "80.01", acct=two), div("March 14, 2024", "80.00"), buy(),
            buy(acct=two)], flt=(
                "CASHOPEN 2024-01-01 USD 3000 3300 at=rbc:0d7c\n"
                "CASHBAL 2024-12-31 USD 1070.05 at=rbc:0d7c\n"
                "CASHOPEN 2024-01-01 USD 3000 3300 at=rbc:0c2b\n"
                "CASHBAL 2024-12-31 USD 1070.06 at=rbc:0c2b\n"))
        cls.kinds = _project(tmp, "kinds", [
            div("March 14, 2024", "80.00"),
            div("March 14, 2024", "80.00", words="PAYMENT IN LIEU OF DIVIDEND"), buy()],
            flt=_FLOAT.replace("1070.05", "1150.05"))
        cls.trust = _project(tmp, "trust", [
            div("March 14, 2024", "80.00", activity="Distribution",
                words="REC 02/28/24 DIST ON 100 SHS"), buy(cur="CAD")],
            flt="CASHOPEN 2024-01-01 USD 1000 1100 at=rbc\nCASHBAL 2024-12-31 USD 1080 at=rbc\n")
        cls.gap = _project(tmp, "gap", [div("March 14, 2024", "80.00"), buy()],
                           flt=_FLOAT.replace("1070.05", "1200.05"))
        early = "CASHMOVE 2023-01-03 USD 100 spot at=rbc row=rbc.csv:99\n"
        cls.wide = {
            "a warning": _project(tmp, "warned", [div("March 14, 2024", "80.00"), buy()],
                                  flt=_FLOAT + early),
            "its report": _project(tmp, "report", [div("March 14, 2024", "80.00"), buy()],
                                   flt=_FLOAT + early, settings="fx_cash_gains = true\n"),
            "a large figure": _project(tmp, "large", [div("March 14, 2024", "80.00"), buy()],
                                       flt=_FLOAT.replace("3300", "165000")),
        }

    def test_two_accounts_keep_their_own_gains(self):
        doc = json.loads(tjs(self.accounts, "fx-cash", "--events", "--json")[1])
        self.assertEqual(doc["status"], "computed", doc["problems"])
        gain = {e["book"]: e["gain"] for e in doc["events"]
                if e.get("withholding_basis") and e["what"].startswith("TAX ")}
        self.assertEqual(len(set(gain.values())), 2, gain)
        got = {(e["book"], e["tax"], e["fx_gain"]) for e in doc["assumed_withholding"]}
        self.assertEqual(got, {("margin/rbc:0c2b", 14.12, gain["margin/rbc:0c2b"]),
                               ("margin/rbc:0d7c", 14.12, gain["margin/rbc:0d7c"])})
        fx = json.loads(tjs(self.accounts, "sum", "--json")[1])["filing"]["fx_cash"]
        self.assertEqual({(e["book"], e["tax"], e["fx_gain"]) for e in fx["assumed_withholding"]},
                         got)

    def test_a_dividend_and_a_payment_in_lieu(self):
        doc = json.loads(tjs(self.kinds, "fx-cash", "--events", "--json")[1])
        self.assertEqual(doc["status"], "computed", doc["problems"])
        self.assertEqual([(e["action"], e["fx_gain"]) for e in doc["assumed_withholding"]],
                         [("DIVIDEND", 3.53), ("DIVIDEND_IN_LIEU", 3.22)])
        self.assertEqual(_tax_gains(doc), [3.53, 3.22])
        text = tjs(self.kinds, "fx-cash", width=100)[1]
        self.assertRegex(text, r"\n2024-03-14 +margin/rbc +ZZQX\.US +USD +dividend +14\.12 "
                               r"+3\.53 +yes\n")
        self.assertRegex(text, r"\n2024-03-14 +margin/rbc +ZZQX\.US +USD +payment in lieu "
                               r"+14\.12 +3\.22 +yes\n")
        said = _flat(tjs(self.kinds, "sum", "--details")[1])
        self.assertIn("ZZQX.US 2024-03-14 (dividend, margin/rbc, USD 14.12 tax spent); ZZQX.US "
                      "2024-03-14 (payment in lieu, margin/rbc, USD 14.12 tax spent)", said)

    def test_the_trusts_dates_are_the_income_views(self):
        divs = json.loads(tjs(self.trust, "divs-sum", "--json")[1])["assumed_withholding"]
        doc = json.loads(tjs(self.trust, "fx-cash", "--json")[1])
        fx = json.loads(tjs(self.trust, "sum", "--json")[1])["filing"]["fx_cash"]
        est = json.loads(tjs(self.trust, "estimate", "--province", "ON", "--json")[1])
        want = [(e["symbol"], e["date"], e["income_date"], e["tax_date"]) for e in divs]
        self.assertEqual(want, [("ZZQX.TO", "2024-03-14", "2024-02-28", "2024-02-28")])
        for got in (doc["assumed_withholding"], fx["assumed_withholding"],
                    est["filing"]["fx_cash"]["assumed_withholding"]):
            self.assertEqual([(e["symbol"], e["date"], e["income_date"], e["tax_date"])
                              for e in got], want)

    def test_a_ledger_that_does_not_reconcile_carries_nothing(self):
        doc = json.loads(tjs(self.gap, "fx-cash", "--json")[1])
        self.assertEqual(doc["status"], "not_computed")
        self.assertEqual([(e["symbol"], e["fx_gain"], e["closing"])
                          for e in doc["assumed_withholding"]], [("ZZQX.US", 3.53, False)])
        self.assertNotIn("assumed_withholding", doc.get("close") or {})
        text = _flat(tjs(self.gap, "fx-cash", width=100)[1])
        self.assertIn("IN 2025: none — the ledger is not computed, so no close is recorded and "
                      "nothing is carried into 2025", text)
        self.assertNotIn("carried into 2025 rest", text)
        fx = json.loads(tjs(self.gap, "sum", "--json")[1])["filing"]["fx_cash"]
        self.assertEqual([e["closing"] for e in fx["assumed_withholding"]], [False])
        self.assertNotIn("carries into 2025", tjs(self.gap, "sum", "--details")[1])

    def test_every_fx_line_fits_100_columns(self):
        for name, root in self.wide.items():
            for cmd in (("sum",), ("estimate", "--province", "ON")):
                with self.subTest(name, cmd=cmd[0]):
                    out = tjs(root, *cmd, width=100)[1]
                    fx = [ln for ln in out.splitlines() if ln.startswith("! FX")]
                    self.assertEqual(len(fx), 1, out)
                    self.assertLessEqual(len(fx[0]), 100, fx[0])
                    self.assertIn("tax assumed", fx[0])
                    self.assertTrue(fx[0].endswith(" — tjs fx-cash"), fx[0])
                    if name != "a large figure":
                        self.assertIn("; 1 warning", fx[0])


if __name__ == "__main__":
    unittest.main()
