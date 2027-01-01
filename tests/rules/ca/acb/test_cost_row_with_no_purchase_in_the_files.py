"""A return of capital or a cost adjustment that finds no holding is said by
`tjs run` on its console, once for the row, and told apart: a purchase
missing from the files (never held, or never as many units as the row names:
the readiness record is not complete, and `tjs find-missing-history` lists
the row) from a position sold before the row (its gain stands, ITA s.40(3):
the record is as it was). It was in a .sum file only: a 30.00 return of
capital on a security the files never bought was a filed gain, the books read
ready (backlog TJ-6541); so was the pass across accounts' own line of a row
only it cannot place (backlog TJ-6136's silence).

Made-up tickers and accounts; amounts under 1,000."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from dataclasses import replace
from pathlib import Path

from taxjson.engine.by_country import get_tax_rules
from taxjson.lib import empty_pool as EP
from taxjson.lib import readiness as RD
from taxjson.model.transaction import TaxTransaction
from tax_rules import rule
from taxjson.rules import ids as R

Z = "ZXQ.TO"
BOTH = {"margin": "taxable", "cash": "taxable"}
OTHER = ("BUYSELL 2025-01-07 09:30:00 ZYQ.TO 10 CAD 10 -100 0\n"
         "BUYSELL 2025-03-03 09:30:00 ZYQ.TO -10 CAD 25 250 0\n")
ROC = f"ADJUST 2025-06-30 00:00:00 {Z} CAD -30 type=roc\n"
HEAD = f"warning: ATTENTION: cost adjustment: {Z} return of capital of 30.00 on 2025-06-30 hits an EMPTY pool"


def _buy(day, qty, price, sym=Z):
    net = -qty * price
    return f"BUYSELL {day} 09:30:00 {sym} {qty} CAD {price} {net} 0\n"


def _t(action, day, qty=0.0, net=0.0, symbol=Z, account="margin", **kw):
    return TaxTransaction(action=action, date=day, time="10:00:00",
                          date_settle=kw.pop("settle", day), symbol=symbol, quantity=qty,
                          net_amount=net, currency="CAD", account=account, **kw)


def _says(book, **kw):
    """What the Canadian engine says of the book's cost rows on an empty
    pool, read back (lib/empty_pool)."""
    err = io.StringIO()
    with redirect_stderr(err):
        get_tax_rules("canada").compute_gains(book, **kw)
    return [r for r in map(EP.read_line, err.getvalue().splitlines()) if r]


class TestWhyNothingIsHeld(unittest.TestCase):
    """The engine's reason, by the books before the row."""

    BUY = _t("BUYSELL", "2025-01-07", 100, -500.0)
    SELL = _t("BUYSELL", "2025-03-03", -100, 600.0)

    def _how(self, *book, **kw):
        (row,) = _says(list(book), **kw)
        return row.how

    def _roc(self, net=-30.0, **kw):
        return _t("ADJUST", kw.pop("day", "2025-06-30"), net=net, **kw)

    @rule(R.CA_ACB_07)
    def test_never_held(self):
        self.assertEqual(self._how(_t("BUYSELL", "2025-01-07", 1, -5.0, "ZYQ.TO"), self._roc()),
                         EP.NEVER)
        # a purchase after the payment is no holding on it
        self.assertEqual(self._how(self._roc(), _t("BUYSELL", "2025-08-05", 10, -50.0)), EP.NEVER)
        # nor is a short, sold and covered
        self.assertEqual(self._how(_t("BUYSELL", "2025-01-07", -10, 50.0),
                                   _t("BUYSELL", "2025-03-03", 10, -40.0), self._roc()), EP.NEVER)

    @rule(R.CA_ACB_07)
    def test_fewer_than_the_row_names(self):
        def paid(n):
            return self._roc(description=f"ZXQ FUND RETURN OF CAPITAL ON {n} SHS REC 06/20/25")
        self.assertEqual(self._how(self.BUY, self.SELL, paid("100")), EP.SOLD)
        self.assertEqual(self._how(self.BUY, self.SELL, paid("1,000")), EP.FEW)
        # A consolidation after the record date: the units before it count.
        half = _t("SPLIT", "2025-02-03", 0.1)
        self.assertEqual(self._how(self.BUY, half, _t("BUYSELL", "2025-03-03", -10, 600.0),
                                   paid("100")), EP.SOLD)

    @rule(R.CA_ACB_07, R.CA_ACB_13)
    def test_sold_before_it(self):
        self.assertEqual(self._how(self.BUY, self.SELL, self._roc()), EP.SOLD)
        self.assertEqual(self._how(self.BUY, self.SELL, self._roc(30.0)), EP.SOLD)
        old = _t("OPENING_BALANCE", "2025-01-02", 100)
        self.assertEqual(self._how(old, self.SELL, self._roc()), EP.SOLD)

    @rule(R.CA_CORP_12)
    def test_units_under_another_ticker(self):
        ren = _t("SPLIT", "2025-02-03", 1.0, symbol_new="ZXR.TO")
        (row,) = _says([self.BUY, ren, self._roc()])
        self.assertEqual((row.how, row.now), (EP.RENAMED, "ZXR.TO"))
        # sold under the new ticker before the row: sold
        self.assertEqual(self._how(self.BUY, ren, _t("BUYSELL", "2025-03-03", -100, 600.0, "ZXR.TO"),
                                   self._roc()), EP.SOLD)
        # the row's account sold out before another account's units were renamed
        cash = _t("BUYSELL", "2025-01-07", 50, -250.0, account="cash")
        self.assertEqual(self._how(self.BUY, cash, _t("BUYSELL", "2025-01-20", -100, 600.0), ren,
                                   self._roc()), EP.SOLD)

    @rule(R.CA_CORP_12)
    def test_a_chain_of_renames_gives_one_line_for_each(self):
        first = _t("SPLIT", "2025-02-03", 1.0, symbol_new="ZXR.TO")
        then = _t("SPLIT", "2025-03-04", 0.5, symbol="ZXR.TO", symbol_new="ZXS.TO")
        (row,) = _says([self.BUY, first, then, self._roc()])
        self.assertEqual((row.now, row.later), ("ZXS.TO", ("", "")))
        self.assertIn("its units are ZXS.TO since the rename of 2025-03-04", row.text)
        self.assertIn(f"add the .tt lines `RENAME 2025-02-03 {Z} ZXR.TO late=fold` and "
                      f"`RENAME 2025-03-04 ZXR.TO ZXS.TO late=fold`, in place of any "
                      f"RENAME line you have for it, then tjs run", row.text)

    @rule(R.CA_CORP_12)
    def test_when_the_books_hold_the_units_it_belongs_to(self):
        ren = _t("SPLIT", "2025-02-03", 1.0, symbol_new="ZXR.TO")
        def sold(day, qty, sym="ZXR.TO", **kw):
            return _t("BUYSELL", day, qty, -6.0 * qty, sym, **kw)
        for rest, later in (((), ("", "")), ((sold("2025-08-05", -40),), ("", "")),
                            ((sold("2025-08-05", -100), sold("2025-09-05", 10)), ("", "2025-08-05")),
                            # (a superficial loss carries the cost to units back in 30 days)
                            ((sold("2025-08-05", -100), sold("2025-09-04", 10)), ("", "")),
                            ((sold("2025-12-31", -100, settle="2026-01-02"),), ("", "2026-01-02")),
                            ((_t("SPLIT", "2025-08-05", 1.0, symbol="ZXR.TO", symbol_new="ZXS.TO"),
                              sold("2025-09-05", -100, "ZXS.TO")), ("", "2025-09-05"))):
            with self.subTest(rest=len(rest), later=later):
                (row,) = _says([self.BUY, ren, self._roc(), *rest])
                self.assertEqual(row.later, later)
        # Units bought after a row on a security never held: from when.
        (row,) = _says([self._roc(30.0), sold("2026-01-07", 10, Z), sold("2026-03-03", -10, Z)])
        self.assertEqual(row.later, ("2026-01-07", "2026-03-03"))
        self.assertFalse(row.reaches(2024) or row.reaches(2025) or row.reaches(2027))
        self.assertTrue(row.reaches(2026) and row.moves(2026) and row.moves(2025))
        (row,) = _says([self._roc(30.0)])
        self.assertIsNone(row.later)
        # A gain with no purchase: the missing units may be in any later holding.
        again = [sold("2025-08-05", 10, Z), sold("2025-09-05", -10, Z), sold("2026-01-07", 10, Z)]
        for net, last in ((-30.0, ""), (30.0, "2025-09-05")):
            (row,) = _says([self._roc(net), *again])
            self.assertEqual(row.later, ("2025-08-05", last))

    @rule(R.CA_ACB_07)
    def test_units_another_accounts_short_offsets_are_no_missing_purchase(self):
        short = _t("BUYSELL", "2025-01-06", -100, 600.0, account="cash")
        self.assertEqual(self._how(short, self.BUY, self._roc()), EP.CLOSED)

    @rule(R.CA_CORP_06)
    def test_a_spin_offs_reduction_on_a_parent_never_held(self):
        spin = self._roc(corp_event_id="ev1", corp_election="rollover_s_86_1")
        (row,) = _says([spin])
        self.assertEqual((row.how, row.kind), (EP.NEVER, EP.S861))
        self.assertEqual(_says([self.BUY, self.SELL, spin]), [])     # the sale takes it

    @rule(R.CA_ACB_07)
    def test_an_own_pass_of_several_and_a_registered_book_say_whose(self):
        (row,) = _says([self._roc()], pooled_elsewhere=True)
        self.assertIn("margin's own books never held", row.text)
        self.assertNotIn("ATTENTION", row.text)
        (row,) = _says([self._roc()], registered_book=True)
        self.assertIn("in no taxable total", row.text)
        self.assertIn("ATTENTION", row.text)
        (row,) = _says([self.BUY, self.SELL, self._roc()], registered_book=True)
        self.assertNotIn("ATTENTION", row.text)


class TestTheLineAndItsReader(unittest.TestCase):
    def test_each_reason_reads_back(self):
        renamed = dict(now="ZXR.TO", since="2025-02-03")
        hop = EP.Hop("2025-02-03", Z, "ZXR.TO")
        cases = [EP.Held(EP.RENAMED, **renamed, hops=(replace(hop, late="2025-02-05"),)),
                 EP.Held(EP.RENAMED, **renamed, hops=(hop,), counted=True, later=("", "")),
                 EP.Held(EP.RENAMED, **renamed, hops=(replace(hop, line="a.tt"),), later=("", "2025-09-03")),
                 EP.Held(EP.NEVER, later=("2025-08-05", "")),
                 EP.Held(EP.FEW, most=10, paid=100, later=("2025-08-05", "2025-09-03")),
                 EP.Held(EP.SOLD), EP.Held(EP.CLOSED), EP.Held(EP.NEVER),
                 EP.Held(EP.FEW, most=10, paid=100), EP.Held(EP.RENAMED, **renamed, hops=(hop,)),
                 EP.Held(EP.JOURNALED, now="ZXQ.US", since="2025-02-03")]
        for h in cases:
            for kind in (EP.ROC, EP.ADJUST, EP.S861):
                for kw in ({}, {"filed": False}, {"registered": True}):
                    with self.subTest(how=h.how, kind=kind, **kw):
                        ln = EP.line_text(Z, kind, 30, "2024-12-31", "2025-01-02", "margin", h, **kw)
                        r = EP.read_line(ln)
                        self.assertEqual((r.key, r.how, r.now, r.settle),
                                         ((Z, kind, "30.00", "2024-12-31", "margin"), h.how, h.now,
                                          "2025-01-02"))
                        self.assertTrue(r.in_year(2024) and r.in_year(2025) and not r.in_year(2023))
                        if not kw and h.how in EP.MISSING + EP.MOVED:
                            self.assertEqual(r.later, h.later)
                        self.assertLessEqual(len(EP.concise(ln)), 116)

    def test_the_one_line_form_keeps_its_command_at_80_columns(self):
        from taxjson.lib.stage_msg import console_lines
        hop = EP.Hop("2025-02-03", Z, "ZXR.TO")
        for h, cmd in ((EP.Held(EP.NEVER), "`tjs find-missing-history`"), (EP.Held(EP.SOLD), "`tjs run --details`"),
                       (EP.Held(EP.RENAMED, now="ZXR.TO", since="2025-02-03", hops=(hop,)), "`tjs run --details`")):
            for kind in (EP.ROC, EP.ADJUST, EP.S861):
                for sym in (Z, "ZXQ250117C00150000.TO"):
                    with self.subTest(how=h.how, kind=kind, sym=sym):
                        ln = EP.line_text(sym, kind, 300, "2025-06-30", "", "margin", h)
                        (one,) = console_lines(ln, width_=80, concise=True)
                        self.assertLessEqual(len(one), 80)
                        self.assertTrue(one.startswith(f"Warning: {sym}: ") and one.endswith(cmd), one)

    def test_an_older_releases_line(self):
        r = EP.read_line(f"warning: {Z} return of capital of 30.00 on 2025-06-30 hits an EMPTY pool "
                         f"— the position was fully sold before it posted, so there is no ACB")
        self.assertEqual((r.key, r.how), ((Z, EP.ROC, "30.00", "2025-06-30", ""), ""))
        self.assertIsNone(EP.concise(r.text))
        self.assertIsNone(EP.read_line("warning: conservation: x"))


class TestTheProject(unittest.TestCase):
    """`tjs run`, then what `tjs sum`, `tjs form-export` and `tjs
    find-missing-history` read."""

    def _project(self, files, accounts=None, year=2025):
        from _support.suite_projects import accounts_files_project
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        accounts_files_project(td.name, accounts=accounts or {"margin": "taxable"}, files=files, year=year)
        return td.name

    def _said_by(self, root, *args, width=0):
        from _support.cli_inproc import inproc
        code, out, err = inproc(root, *args, env={"TAXJSON_WIDTH": str(width)})
        self.assertEqual(code, 0, (out + err)[-2000:])
        return out, err

    def _booked(self, files, accounts=None, *args):
        """(the project, its console's lines of cost rows)."""
        root = self._project(files, accounts)
        out, err = self._said_by(root, "run", "--no-input", *args)
        return root, [ln.strip() for ln in (out + err).splitlines() if "hits an EMPTY pool" in ln]

    def _ready(self, root, cmd="sum"):
        r = json.loads(self._said_by(root, cmd, "--json")[0])["readiness"]
        return (r["complete"], [(i["kind"], i["detail"].split(" (reports/")[0], i["fix"])
                                for i in r["issues"]],
                [(i["kind"], i["detail"].split(" (reports/")[0]) for i in r.get("advisories", ())])

    def _affects(self, root):
        doc = json.loads(self._said_by(root, "find-missing-history", "--json")[0])
        return [(r["symbol"], r["account"], r["section"]) for r in doc["affects"]]

    ISSUE = (f"{Z}: margin's return of capital of 30.00 on 2025-06-30 hits an EMPTY pool: a purchase "
             f"is missing from the files, and the figures filed book it")

    @rule(R.CA_ACB_07)
    def test_never_bought(self):
        root, said = self._booked({"margin/a.tt": OTHER + ROC})
        (line,) = said                          # once, for two passes
        self.assertTrue(line.startswith(f"{HEAD} — the books never held {Z} before it (margin)"), line)
        self.assertIn("`tjs find-missing-history` lists it", line)
        want = (False, [("conservation", self.ISSUE, RD.COST_ROW_FIX)], [])
        self.assertEqual(self._ready(root), want)
        self.assertEqual(self._ready(root, "form-export"), want)
        self.assertEqual(self._affects(root), [(Z, "margin", "cost_row")])
        text = self._said_by(root, "find-missing-history")[0]
        self.assertIn(f"{Z}  margin   2025-06-30   30.00  return of capital", text)
        self.assertNotIn("No missing-cost-basis issues", text)

    @rule(R.CA_ACB_07)
    def test_sold_before_it_the_gain_stands(self):
        root, said = self._booked({"margin/a.tt": _buy("2025-01-07", 100, 5) + _buy("2025-03-03", -100, 6)
                                + ROC})
        (line,) = said
        self.assertTrue(line.startswith(f"{HEAD} — the position was fully sold before it posted"), line)
        self.assertEqual(self._ready(root), (True, [], []))
        self.assertEqual(self._affects(root), [])

    @rule(R.CA_ACB_13)
    def test_a_basis_increase_counted_once(self):
        # Its 30.00 is left on the pool too (a conservation line): one issue.
        root, _said = self._booked({"margin/a.tt": OTHER + ROC.replace("-30 type=roc", "30 type=dist")})
        complete, issues, _adv = self._ready(root)
        self.assertEqual((complete, len(issues), issues[0][2]), (False, 1, RD.COST_ROW_FIX))

    @rule(R.CA_ACB_07)
    def test_another_years_row_does_not_block_this_year(self):
        root, said = self._booked({"margin/a.tt": OTHER + ROC.replace("2025", "2024")})
        self.assertEqual(len(said), 1)
        self.assertEqual(self._ready(root), (True, [], [
            ("cost-adjustment", self.ISSUE.replace("2025", "2024").split(", and the")[0]
             + ", in another year than 2025")]))
        self.assertEqual(self._affects(root), [])
        self.assertIn("NOT relevant to 2025", self._said_by(root, "find-missing-history")[0])

    @rule(R.CA_ACB_07)
    def test_an_earlier_years_row_only_the_filed_pass_strands(self):
        # cash's short offsets margin's purchase in the pooled books, so the
        # filed pass finds no units for margin's row of 2024, and margin's
        # sale of 2025 is a short there, in no total: not ready, whatever the
        # row's year.
        root, said = self._booked(
            {"cash/a.tt": _buy("2023-05-01", -100, 6) + OTHER,
             "margin/a.tt": _buy("2023-06-01", 100, 5) + ROC.replace("2025", "2024")
             + _buy("2025-03-03", -100, 8)}, BOTH)
        (line,) = said
        self.assertNotIn("a purchase is missing", line)
        for cmd in ("sum", "form-export"):
            complete, issues, adv = self._ready(root, cmd)
            self.assertEqual((complete, [i[2] for i in issues], adv), (False, [RD.FILED_PASS_FIX], []))
            self.assertIn(RD.FILED_PASS_ONLY, issues[0][1])

    @rule(R.CA_CORP_12)
    def test_an_earlier_years_row_in_the_cost_of_units_sold_this_year(self):
        # 2025's gain is 300.00 where 330.00 is right.
        ren = f"SPLIT 2024-03-04 00:00:00 {Z} ZXR.TO 1\n"
        held = _buy("2024-01-08", 100, 5) + ren + ROC.replace("2025", "2024")
        for sale, issue in ((_buy("2025-02-03", -100, 8, "ZXR.TO"), True), ("", True),
                            (_buy("2024-09-03", -100, 8, "ZXR.TO"), False)):
            with self.subTest(sale=sale[:20]):
                root, _said = self._booked({"margin/a.tt": held + sale + OTHER})
                complete, issues, adv = self._ready(root)
                self.assertEqual((complete, len(issues), len(adv)), (not issue, int(issue), int(not issue)))
                text = "".join(self._said_by(root, "sum", width=100))
                self.assertEqual("with no holding, in no filed 2025 figure" in text, not issue)
                if issue:
                    self.assertTrue(issues[0][1].endswith("units in the 2025 books have a cost it makes wrong"))
                    # The one command, in the fix and in `tjs sum`.
                    self.assertTrue(issues[0][2].startswith("tjs run --details: "))
                    self.assertIn("the totals do not account for — tjs run --details\n", text)

    @rule(R.CA_ACB_13, R.CA_ACB_07)
    def test_an_earlier_years_row_with_no_purchase_and_units_sold_this_year(self):
        # An ADJUST is in the 2025 sale's cost: an issue. A return of capital
        # was a 2024 gain, and whether the missing units are in the 2025 cost
        # cannot be told: an advisory that says it may move the year.
        later = _buy("2024-09-03", 100, 5) + _buy("2025-02-03", -100, 8)
        root, _said = self._booked({"margin/a.tt": ROC.replace("2025", "2024").replace("-30 type=roc", "30 type=dist")
                                    + later})
        complete, issues, adv = self._ready(root)
        self.assertEqual((complete, [i[2] for i in issues], adv), (False, [RD.COST_ROW_FIX], []))
        self.assertEqual(self._affects(root), [(Z, "margin", "cost_row")])
        root, _said = self._booked({"margin/a.tt": ROC.replace("2025", "2024") + later})
        complete, issues, adv = self._ready(root)
        self.assertEqual((complete, issues, len(adv)), (True, [], 1))
        self.assertIn(RD.COST_ROW_MAY_MOVE, adv[0][1])
        text = "".join(self._said_by(root, "sum"))
        self.assertIn("1 return of capital or cost change with no holding may move 2025 figures", text)
        self.assertNotIn("in no filed", text)

    @rule(R.CA_ACB_13)
    def test_an_amount_waiting_on_the_filed_pool_reads_the_same_from_one_account_and_two(self):
        # 50.00 posted after the sale of 2024, then a short, covered in 2025 by
        # the same account or by another: it is in no cost, and the books of
        # the year say so either way. Another account's larger purchase takes it.
        first = (_buy("2024-01-08", 10, 10) + _buy("2024-02-06", -10, 12)
                 + ROC.replace("2025-06-30", "2024-03-04").replace("-30 type=roc", "50 type=dist")
                 + _buy("2024-04-01", -10, 20))
        one, _said = self._booked({"margin/a.tt": first + _buy("2025-05-01", 10, 18)})
        two, _said = self._booked({"margin/a.tt": first, "cash/a.tt": _buy("2025-05-01", 10, 18)}, BOTH)
        want = self._ready(one)
        self.assertEqual((want[0], len(want[1])), (False, 1))
        self.assertIn(f"{Z} pool is EMPTY but carries 50.00", want[1][0][1])
        self.assertEqual(self._ready(two), want)
        more, _said = self._booked({"margin/a.tt": first, "cash/a.tt": _buy("2025-05-01", 15, 18)}, BOTH)
        self.assertEqual(self._ready(more), (True, [], []))
        # margin's own pass gives it to margin's cover-sized purchase, the pass
        # filed, where that covers cash's short, to none.
        three, _said = self._booked(
            {"margin/a.tt": first.split("BUYSELL 2024-04-01")[0] + _buy("2025-05-01", 10, 18),
             "cash/a.tt": _buy("2024-04-01", -10, 20)}, BOTH)
        complete, issues, _adv = self._ready(three)
        self.assertEqual((complete, [i[1].split(" in the gains")[0] for i in issues if i[0] == "conservation"]),
                         (False, [f"{Z}: margin's basis of 50.00 is left on an EMPTY pool"]))

    @rule(R.CA_CORP_12)
    def test_a_rename_line_that_says_separate_is_changed_not_added_to(self):
        sep = f"RENAME 2025-03-03 {Z} ZXR.TO late=separate"
        root, said = self._booked({"margin/a.tt": _buy("2025-01-07", 100, 5) + sep + "\n" + ROC})
        (line,) = said
        fix = sep.replace("separate", "fold")
        self.assertIn(f"make your RENAME line (a.tt) read `{fix}`", line)
        self.assertNotIn("add the .tt line", line)
        self.assertFalse(self._ready(root)[0])
        p = Path(root, "inputs", "margin", "a.tt")
        p.write_text(p.read_text().replace(sep, fix))
        out, err = self._said_by(root, "run", "--no-input")
        self.assertNotIn("hits an EMPTY pool", out + err)
        self.assertEqual(self._ready(root), (True, [], []))

    @rule(R.CA_ACB_07)
    def test_two_accounts_neither_holds_it(self):
        root, said = self._booked({"margin/a.tt": OTHER + ROC, "cash/c.tt": ROC}, BOTH)
        self.assertEqual(sorted(ln.split("before it (")[1].split(")")[0] for ln in said),
                         ["cash", "margin"])
        complete, issues, adv = self._ready(root)
        self.assertEqual((complete, [i[1].split("'s")[0] for i in issues], adv),
                         (False, [f"{Z}: cash", f"{Z}: margin"], []))

    @rule(R.CA_ACB_07)
    def test_another_account_holds_it(self):
        # The pass filed takes 30.00 off cash's shares: margin's own books
        # alone find none. Said once; an advisory, as TJ-6125's row.
        root, said = self._booked({"margin/a.tt": OTHER + ROC, "cash/c.tt": _buy("2025-01-07", 100, 5)},
                               BOTH)
        (line,) = said
        self.assertTrue(line.startswith(f"{HEAD} — margin's own books never held {Z}"), line)
        complete, issues, adv = self._ready(root)
        self.assertEqual((complete, issues, [k for k, _d in adv]), (True, [], ["cost-adjustment"]))
        self.assertEqual(self._affects(root), [])
        # An own pass alone says it too.
        out, err = self._said_by(root, "run", "--no-input", "--account", "margin")
        self.assertEqual((out + err).count("hits an EMPTY pool"), 1)

    @rule(R.CA_ACB_07)
    def test_a_registered_account(self):
        root, said = self._booked({"margin/a.tt": OTHER, "tfsa/t.tt": _buy("2025-01-07", 1, 10, "ZYW.TO") + ROC},
                               {"margin": "taxable", "tfsa": "sheltered"})
        (line,) = said
        self.assertIn("in no taxable total", line)
        complete, issues, adv = self._ready(root)
        self.assertEqual((complete, issues, [k for k, _d in adv]), (True, [], ["cost-adjustment"]))
        self.assertEqual(self._ready(root, "form-export"), (True, [], []))
        self.assertEqual(self._affects(root), [])

    @rule(R.CA_CORP_12)
    def test_its_units_are_under_the_new_ticker(self):
        root, said = self._booked({"margin/a.tt": _buy("2025-01-07", 100, 5)
                                + f"SPLIT 2025-03-03 00:00:00 {Z} ZXR.TO 1\n" + ROC})
        (line,) = said
        fix = f"RENAME 2025-03-03 {Z} ZXR.TO late=fold"
        self.assertIn(f"`{fix}`", line)
        complete, issues, _adv = self._ready(root)
        self.assertEqual((complete, issues[0][2]), (False, RD.COST_ROW_MOVED_FIX))
        # The line it offers puts the 30.00 on the new ticker's cost.
        p = Path(root, "inputs", "margin", "a.tt")
        p.write_text(fix + "\n" + p.read_text())
        out, err = self._said_by(root, "run", "--no-input")
        self.assertNotIn("hits an EMPTY pool", out + err)
        self.assertEqual(self._ready(root), (True, [], []))
        doc = json.loads(Path(root, "work", "margin_gains_wash.json").read_text())
        self.assertEqual([(i["symbol"], round(i["total_cost"], 2)) for i in doc["inventory"]],
                         [("ZXR.TO", 470.0)])

    @rule(R.CA_CORP_12)
    def test_a_row_only_the_pass_across_accounts_cannot_place(self):
        # cash's payment falls between margin's copy of the rename and its
        # own: cash's own pass places it, the pass filed books a 2.50 gain.
        # The books read not ready already; the console was silent (TJ-6136).
        root, said = self._booked(
            {"margin/a.tt": _buy("2024-10-01", 30, 10, "ZZQ.TO") + "SPLIT 2025-03-11 00:00:00 ZZQ.TO ZZR.TO 1\n",
             "cash/c.tt": _buy("2024-10-01", 20, 10, "ZZQ.TO")
             + "ADJUST 2025-03-12 00:00:00 ZZQ.TO CAD -2.5 type=roc\n"
             + "SPLIT 2025-03-14 00:00:00 ZZQ.TO ZZR.TO 1\n",
             "third/t.tt": _buy("2024-10-01", 10, 10, "ZZQ.TO")
             + "SPLIT 2025-03-12 00:00:00 ZZQ.TO ZZR.TO 1\n"}, dict(BOTH, third="taxable"))
        (line,) = said
        self.assertIn("ZZQ.TO return of capital of 2.50 on 2025-03-12", line)
        # No RENAME line is offered: one would leave the figure as it is.
        self.assertIn("cash's own copy of the rename is dated 2025-03-14", line)
        self.assertNotIn("late=fold", line)
        complete, issues, _adv = self._ready(root)
        self.assertEqual((complete, [i[2] for i in issues]), (False, [RD.FILED_PASS_FIX]))


class TestRightBooksPaidOnAnotherCountThanTheFilesHold(unittest.TestCase):
    """A return of capital that names more units than the files hold on its
    record date, in books that are right: nothing is said of the count, and
    the books are ready. A purchase missing from the files leaves rows like
    these too (backlog TJ-6586, open): a check of the count has to tell each
    of these books from that one."""

    def _row(self, day, act, qty=0, price=0, text="", acct="99900099", settle="", sym=Z, cur="CAD", net=None):
        net = -qty * price if net is None else net
        kind = {"DIV": "Dividends"}.get(act, "Trades")
        return (f"{day},{settle or day},{act},{sym},ZXQ FUND UNIT{text},{qty},{price},{net:.2f},0,{net:.2f},{cur},"
                f"{acct},{kind},Individual\n")

    def _roc(self, day, units, net, rec, **kw):
        return self._row(day, "DIV", net=net, text=f" RETURN OF CAPITAL ON {units} SHS" + (rec and f" REC {rec}"), **kw)

    def _check(self, files, realized, cost, corporate=True):
        """Each file's rows, the gain of 2025, and the cost left on ZXQ."""
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        head = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,Gross Amount,"
                "Commission,Net Amount,Currency,Account #,Activity Type,Account Type\n")
        with tempfile.TemporaryDirectory() as td:
            accounts_files_project(
                td, accounts={"margin": "taxable"}, year=2025,
                files={f"margin/{n}": ("" if n.endswith(".tt") else head) + "".join(rows) for n, rows in files.items()},
                settings=f'corporate_distributions = ["{Z}"]\n' if corporate else "")
            toml = Path(td, "taxjson.toml")
            toml.write_text(toml.read_text().replace("source_currencies = []", 'source_currencies = ["USD"]'))
            code, out, err = inproc(td, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertEqual([ln for ln in (out + err).splitlines() if "units" in ln and "paid on" in ln], [])
            self.assertNotIn("return of capital", out + err)
            code, out, err = inproc(td, "sum", "--json")
            self.assertEqual(code, 0, err[-2000:])
            doc = json.loads(out)
            ready = doc["readiness"]
            self.assertEqual((ready["complete"], ready["issues"], ready.get("advisories", [])), (True, [], []))
            self.assertAlmostEqual(doc["totals"]["realized"], realized, 2)
            books = json.loads(Path(td, "work", "margin_gains_wash.json").read_text())
            self.assertAlmostEqual(sum(i["total_cost"] for i in books["inventory"] if i["symbol"].startswith("ZXQ")),
                                   cost, 2)

    @rule(R.CA_ACB_07, R.CA_OPEN_01)
    def test_an_opening_line_of_the_record_date(self):
        # 120 held, 100 sold on the ex-date, the day of the snapshot: it
        # states the 20 left at the day's end, and the 120 were paid.
        for name, opening, day, rec, corporate in (
                ("record date of T+1", "2024-06-28", "2024-07-15", "06/28/24", True),
                ("a trust's, booked on its record date", "2024-06-28", "2024-07-15", "06/28/24", False),
                ("paid in the next year", "2024-12-30", "2025-01-15", "12/30/24", True)):
            with self.subTest(name):
                self._check({"o.tt": [f"OPENING {opening} {Z} 20 CAD 100.00\n"],
                             "q.csv": [self._roc(day, 120, 36.0, rec),
                                       self._row("2025-03-04", "Sell", -20, 7, settle="2025-03-05")]},
                            realized=76.0, cost=0.0, corporate=corporate)

    @rule(R.CA_ACB_07, R.CA_OPEN_01)
    def test_an_opening_line_after_the_record_date(self):
        # A US listing's payment is booked on its pay date, after the
        # snapshot that states the units.
        self._check({"o.tt": ["OPENING 2024-12-31 ZXQ.US 100 USD 500\n"],
                     "q.csv": [self._roc("2025-01-15", 100, 30.0, "12/30/24", sym="ZXQ", cur="USD"),
                               self._row("2025-09-03", "Sell", -100, 6, sym="ZXQ", cur="USD")]},
                    realized=175.5, cost=0.0)

    @rule(R.CA_ACB_07)
    def test_two_broker_accounts_in_one_folder_and_one_export_that_starts_later(self):
        # The second broker account sold its 100 before its export starts.
        self._check({"q1.csv": [self._row("2024-03-05", "Buy", 20, 5), self._roc("2025-01-15", 20, 6.0, "12/30/24")],
                     "q2.csv": [self._roc("2025-01-15", 100, 30.0, "12/30/24", acct="99900044"),
                                self._row("2025-02-04", "Buy", 10, 5, acct="99900044", sym="ZYQ.TO")]},
                    realized=0.0, cost=64.0)

    @rule(R.CA_ACB_07)
    def test_a_payment_on_a_wrong_count_taken_back_and_posted_right(self):
        for rec in ("06/20/25", ""):
            with self.subTest(rec=rec):
                self._check({"q.csv": [self._row("2025-01-07", "Buy", 100, 5), self._roc("2025-06-30", 1000, 300.0, rec),
                                       self._roc("2025-07-03", 1000, -300.0, rec),
                                       self._roc("2025-07-03", 100, 30.0, rec)]},
                            realized=0.0, cost=470.0)


if __name__ == "__main__":
    unittest.main()
