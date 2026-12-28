"""A merger whose accounts received different ratios, its taxable row
written without an exchange election (backlog TJ-6030): a registered
account's units in the superficial-loss rule are the ones it received,
at its own row's ratio (CA-SL-07: 12 old shares became 12 new, not 12.6
at the holdings-weighted 1.05), and its own row's exchange election makes
the shares it received inside a loss's window a replacement. A
registered holder of the old shares with no row of its own counts them at
the pool's weighted ratio where no filed figure depends on the ratio:
those books compute as they did, and its own row answers the rest (a book
where a figure differs at the rows' ratios stops:
test_merger_delivery_unknown_where_it_decides).

Made-up tickers and accounts; amounts under 1,000.
"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from tax_rules import rule
from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R


def _row(day, qty, price=0.0, *, account="margin", sym="ZZQ.TO", action="BUYSELL", **kw):
    return TaxTransaction(action=action, date=day, date_settle=day, time="09:30:00",
                          symbol=sym, account=account, currency="CAD", quantity=qty,
                          price=price, net_amount=abs(qty) * price, **kw)


def _merger(ratio, account, election="", day="2025-02-04"):
    """The account's own row of the merger ZZQ.TO -> ZZR.TO."""
    return _row(day, ratio, account=account, action="SPLIT", symbol_new="ZZR.TO",
                corp_election=election, corp_event_id="m-" + account)


def _gains(taxable, rrsp):
    with redirect_stderr(io.StringIO()):
        return CanadaTaxRules().compute_gains(taxable, sheltered_transactions=rrsp)


def _figures(r):
    """(units denied, total denied, the part lost for good, the loss's gain)."""
    loss = next(t for t in r["transactions"] if t["gain"] < 0)
    return (round(sum(w["disallowed_qty"] for w in r["wash_sales"]), 9),
            round(r["summary"]["total_disallowed"], 2),
            round(loss["permanently_disallowed"], 2), round(loss["gain"], 2))


def _book_a(rrsp_election=""):
    """Margin's 40 ZZQ.TO became 42 ZZR.TO on 02-04 (its row names no
    election); the RRSP bought 12 ZZQ.TO on 01-30, inside the window, and
    its own row says they became 12. Margin sells the 42 on 02-10 at a
    loss of 22.00."""
    return ([_row("2024-10-01", 40, 10), _merger(1.05, "margin"),
             _row("2025-02-10", -42, 9, sym="ZZR.TO")],
            [_row("2025-01-30", 12, 10, account="rrsp"),
             _merger(1.0, "rrsp", rrsp_election)])


class TestRegisteredHolderAtItsOwnRatio(unittest.TestCase):
    """The merger was a ticker change in every account's view: the RRSP's
    12 old shares bought in the window are identical property, counted at
    the ratio it received (its 12 new shares), not at the pool's folded
    ratio (12.6, 6.60 denied for good). The US engine with per-account
    lots counts the same 12."""

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_the_registered_units_at_its_own_ratio(self):
        r = _gains(*_book_a())
        self.assertEqual(_figures(r), (12.0, 6.29, 6.29, -15.71))
        self.assertEqual(r["wash_sales"][0]["trigger_lot_id"], _book_a()[1][0].id)

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_two_taxable_accounts_and_a_registered_row(self):
        # The pool: margin 40 -> 42 and cash 10 -> 10, 52 at 1.04; the
        # RRSP's 12 are 12 (it said 12.48, 7.68 denied).
        taxable, rrsp = _book_a()
        taxable[2] = _row("2025-02-10", -52, 9, sym="ZZR.TO")
        taxable += [_row("2024-10-01", 10, 10, account="cash"), _merger(1.0, "cash")]
        self.assertEqual(_figures(_gains(taxable, rrsp)), (12.0, 7.38, 7.38, -24.62))

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_a_loss_before_the_merger_and_a_registered_sale_after(self):
        # Margin sells 10 old shares on 01-28; the RRSP buys 12 old on
        # 01-30 and sells 6 new on 02-20: it holds 6 at day 30, the 6 of
        # its old shares it received (it said 6.29 at the pool's 1.05).
        taxable = [_row("2024-10-01", 50, 10), _row("2025-01-28", -10, 5),
                   _merger(1.05, "margin")]
        rrsp = [_row("2025-01-30", 12, 10, account="rrsp"), _merger(1.0, "rrsp"),
                _row("2025-02-20", -6, 10, account="rrsp", sym="ZZR.TO")]
        self.assertEqual(_figures(_gains(taxable, rrsp)), (6.0, 30.0, 30.0, -20.0))

    @rule(R.CA_SL_07, R.CA_SL_08)
    def test_its_own_row_elects_the_exchange(self):
        # The RRSP's row says sheltered_default: its old shares and the new
        # ones are distinct property, and the 12 it received on 02-04 are
        # the replacement (it said 12.6, from the purchase).
        r = _gains(*_book_a("sheltered_default"))
        self.assertEqual(_figures(r), (12.0, 6.29, 6.29, -15.71))
        self.assertTrue(r["wash_sales"][0]["trigger_lot_id"].endswith("#received:rrsp"))
        # It also holds 20 new shares bought before the window: the old
        # shares it bought in the window are no acquisition of the new
        # property, the 12 received are.
        taxable, rrsp = _book_a("sheltered_default")
        rrsp.insert(0, _row("2024-10-01", 20, 10, account="rrsp", sym="ZZR.TO"))
        self.assertEqual(_figures(_gains(taxable, rrsp)), (12.0, 6.29, 6.29, -15.71))


def _book_c(tax_ratio, rrsp_day):
    """Margin sells 100 ZZR.TO bought at 10 for 5 on 01-28 (a loss of
    500.00). Its 40 ZZQ.TO became ZZR.TO on 02-04, its row naming no
    election; the RRSP's own row (sheltered_default, its 12 became 12)
    is dated `rrsp_day`."""
    return ([_row("2024-10-01", 40, 10), _row("2024-10-01", 100, 10, sym="ZZR.TO"),
             _row("2025-01-28", -100, 5, sym="ZZR.TO"), _merger(tax_ratio, "margin")],
            [_row("2024-10-01", 12, 10, account="rrsp"),
             _merger(1.0, "rrsp", "sheltered_default", day=rrsp_day)])


class TestRegisteredRowElectsAnExchange(unittest.TestCase):
    """The RRSP's own row elects the exchange where the taxable row names
    none: the 12 shares it received on 02-04, inside the loss's window and
    held at day 30, replace 12 of the 100 sold (60.00 denied for good).
    The run booked the event on the taxable row and read its election
    alone: the loss was allowed in full. Margin's own merger stays a
    ticker change: its 42 acquire nothing."""

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_SL_09, R.CA_CORP_12)
    def test_the_registered_receipt_is_a_replacement(self):
        for tax_ratio, held in ((1.05, 42.0), (1.0, 40.0)):
            for rrsp_day in ("2025-02-03", "2025-02-04", "2025-02-05"):
                with self.subTest(taxable_ratio=tax_ratio, registered_row=rrsp_day):
                    r = _gains(*_book_c(tax_ratio, rrsp_day))
                    self.assertEqual(_figures(r), (12.0, 60.0, 60.0, -440.0))
                    self.assertEqual([(i["symbol"], i["qty"]) for i in r["inventory"]],
                                     [("ZZR.TO", held)])

    @rule(R.CA_SL_07, R.CA_SL_08)
    def test_a_loss_before_the_exchange(self):
        # Margin sells 10 old shares on 01-28; the RRSP buys 12 old on
        # 01-30 and its row exchanges them on 02-04, before day 30: it
        # holds no old shares then, and the new ones are other property,
        # as with both rows elected (it said 10 denied, 50.00 for good).
        # Its row naming no election: a ticker change, 10 denied.
        for election, want in (("sheltered_default", (0.0, 0.0, 0.0, -50.0)),
                               ("", (10.0, 50.0, 50.0, 0.0))):
            with self.subTest(election=election):
                taxable = [_row("2024-10-01", 50, 10), _row("2025-01-28", -10, 5),
                           _merger(1.05, "margin")]
                rrsp = [_row("2025-01-30", 12, 10, account="rrsp"),
                        _merger(1.0, "rrsp", election)]
                r = _gains(taxable, rrsp)
                loss = r["transactions"][0]
                self.assertEqual((round(sum(w["disallowed_qty"] for w in r["wash_sales"]), 9),
                                  round(r["summary"]["total_disallowed"], 2),
                                  round(loss["permanently_disallowed"], 2),
                                  round(loss["gain"], 2)), want)

    @rule(R.CA_SL_07, R.CA_CORP_12)
    def test_the_event_keeps_each_accounts_election(self):
        from taxjson.engine.splits import _dedupe_corporate_splits_across
        from taxjson.lib.corporate_timeline import delivered_election
        taxable, rrsp = _book_c(1.0, "2025-02-03")
        with redirect_stderr(io.StringIO()):
            t, s, _a = _dedupe_corporate_splits_across(taxable, rrsp, [])
        kept = [x for x in t + s if x.action == "SPLIT"]
        self.assertEqual([(x.account, x.date, x.corp_election) for x in kept],
                         [("margin", "2025-02-03", "")])
        self.assertEqual([delivered_election(kept[0], a) for a in ("margin", "rrsp", "tfsa")],
                         ["", "sheltered_default", ""])
        # The input rows are left as they were; moved to another copy's
        # date, the row keeps them.
        self.assertIsNone(getattr(taxable[3], "_delivered_elections", None))
        from taxjson.engine.splits import _at_copy
        moved = _at_copy(kept[0], _merger(1.0, "x", day="2025-02-01"))
        self.assertEqual((moved.date, delivered_election(moved, "rrsp")),
                         ("2025-02-01", "sheltered_default"))


def _book_b(*, sale_price=9, rrsp_sold=False, election=""):
    """Margin 40 ZZQ.TO -> 42 and cash 10 -> 10 (one pool at 1.04), the
    taxable rows' `election`; the RRSP bought 12 ZZQ.TO on 01-30 and has
    no row of the merger. Margin sells 52 ZZR.TO on 02-10 at `sale_price`
    (bought at 10)."""
    taxable = [_row("2024-10-01", 40, 10), _merger(1.05, "margin", election),
               _row("2024-10-01", 10, 10, account="cash"), _merger(1.0, "cash", election),
               _row("2025-02-10", -52, sale_price, sym="ZZR.TO")]
    rrsp = [_row("2025-01-30", 12, 10, account="rrsp")]
    if rrsp_sold:
        rrsp.append(_row("2025-02-01", -12, 10, account="rrsp"))
    return taxable, rrsp


class TestRegisteredHolderWithNoRowOfItsOwn(unittest.TestCase):
    """A registered account that held the old shares at a merger whose
    rows give different ratios, with no row of its own: the shares it
    received are unknown, and it counts them at the pool's weighted ratio
    where no filed figure depends on the ratio (backlog TJ-6030; where one
    does, the run stops: test_merger_delivery_unknown_where_it_decides).
    Its own row answers it; a book where no loss reads those units
    computes, whatever ratio its broker delivered."""

    @rule(R.CA_SL_07, R.CA_CORP_13)
    def test_its_row_answers_it(self):
        # Its own SPLIT line, at ratio 1, naming no election: the event's
        # is read. A ticker change: the 12 old shares bought in
        # the window replace; an exchange: the 12 it received do.
        for election in ("", "rollover_s_85_1_5"):
            with self.subTest(election=election):
                taxable, rrsp = _book_b(election=election)
                r = _gains(taxable, rrsp + [_merger(1.0, "rrsp")])
                self.assertEqual(_figures(r), (12.0, 7.38, 7.38, -24.62))
                trigger = r["wash_sales"][0]["trigger_lot_id"]
                self.assertEqual(trigger.endswith("#received:rrsp") if election else trigger,
                                 True if election else rrsp[0].id)

    @rule(R.CA_SL_07, R.CA_CORP_13)
    def test_a_book_where_nothing_reads_it(self):
        # A gain on the new shares; a loss on another security; the RRSP's
        # old shares sold before the merger.
        r = _gains(*_book_b(sale_price=11))
        self.assertEqual((r["wash_sales"], round(r["summary"]["total_gain"], 2)), ([], 72.0))
        taxable, rrsp = _book_b(sale_price=11)
        taxable += [_row("2025-02-01", 10, 10, sym="YYS.TO"), _row("2025-02-10", -10, 8, sym="YYS.TO")]
        r = _gains(taxable, rrsp)
        self.assertEqual((r["wash_sales"], round(r["summary"]["total_gain"], 2)), ([], 52.0))
        r = _gains(*_book_b(rrsp_sold=True))
        self.assertEqual((r["wash_sales"], round(r["summary"]["total_gain"], 2)), ([], -32.0))

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_books_where_no_loss_reads_its_units(self):
        # The same at any ratio the RRSP's own row could give: the RRSP has
        # held its 12 since 2023 and never trades (a loss seven months after
        # the merger; a loss on the new shares in 2024; one on the old
        # shares three months before it; a loss denied by margin's own
        # purchase); a TFSA holding 7 with no row beside the RRSP's row; an
        # RRSP holding -20 (its earlier history is missing, which no merger
        # line answers); its purchase of the new shares in the window and no
        # sale (it holds them at day 30 whatever it received); its purchase
        # in an old loss's window, three months before the merger; its
        # purchase and sale six months before the loss's window; a loss on
        # the old shares before the merger, the RRSP's purchase of old shares
        # in its window and no later trade (its day-30 balance converts back:
        # 12 units, 24.00 denied).
        held = [_row("2023-05-01", 12, 10, account="rrsp")]
        books = {
            "far": ([_row("2024-10-01", 40, 10), _merger(1.05, "margin"),
                     _row("2024-10-01", 10, 10, account="cash"), _merger(1.0, "cash"),
                     _row("2025-09-10", -52, 9, sym="ZZR.TO")], held, (-32.0, 0.0)),
            "a loss in 2024": ([_row("2024-01-10", 20, 10, sym="ZZR.TO"),
                                _row("2024-06-10", -20, 8, sym="ZZR.TO"),
                                _row("2024-10-01", 40, 10), _merger(1.05, "margin"),
                                _row("2024-10-01", 10, 10, account="cash"), _merger(1.0, "cash"),
                                _row("2025-09-10", -42, 12, sym="ZZR.TO"),
                                _row("2025-09-10", -10, 12, account="cash", sym="ZZR.TO")],
                               held, (84.0, 0.0)),
            "an old loss": ([_row("2024-08-01", 60, 10), _row("2024-11-01", -20, 8),
                             _merger(1.05, "margin"),
                             _row("2024-10-01", 10, 10, account="cash"), _merger(1.0, "cash"),
                             _row("2025-09-10", -42, 12, sym="ZZR.TO"),
                             _row("2025-09-10", -10, 12, account="cash", sym="ZZR.TO")],
                            held, (84.0, 0.0)),
            "own rebuy": ([_row("2024-10-01", 40, 10), _merger(1.05, "margin"),
                           _row("2024-10-01", 10, 10, account="cash"), _merger(1.0, "cash"),
                           _row("2025-06-10", -42, 9, sym="ZZR.TO"),
                           _row("2025-06-20", 10, 9, sym="ZZR.TO")], held, (-19.69, 6.15)),
            "a TFSA": ([_row("2024-10-01", 40, 10), _merger(1.05, "margin"),
                        _row("2025-09-10", -42, 9, sym="ZZR.TO")],
                       held + [_merger(1.0, "rrsp"), _row("2023-05-01", 7, 10, account="tfsa")],
                       (-22.0, 0.0)),
            "short": (_book_b()[0], [_row("2025-01-29", -25, 10, account="rrsp"),
                                     _row("2025-01-30", 5, 10, account="rrsp")], (-32.0, 0.0)),
            "its purchase after": (_book_b()[0][:4] + [_row("2025-06-10", -52, 9, sym="ZZR.TO")],
                                   held + [_row("2025-06-01", 10, 9, account="rrsp", sym="ZZR.TO")],
                                   (-25.85, 6.15)),
            "an old loss's purchase": (
                [_row("2024-08-01", 60, 10), _row("2024-11-01", -20, 8), _merger(1.05, "margin"),
                 _row("2024-10-01", 10, 10, account="cash"), _merger(1.0, "cash"),
                 _row("2025-09-10", -42, 12, sym="ZZR.TO"),
                 _row("2025-09-10", -10, 12, account="cash", sym="ZZR.TO")],
                [_row("2024-10-25", 12, 10, account="rrsp")], (108.0, 24.0)),
            "a trade outside the window": (
                _book_b()[0][:4] + [_row("2025-09-10", -52, 9, sym="ZZR.TO")],
                held + [_row("2025-02-10", 5, 10, account="rrsp", sym="ZZR.TO"),
                        _row("2025-02-12", -3, 10, account="rrsp", sym="ZZR.TO")], (-32.0, 0.0)),
            "a loss before the merger": (
                [_row("2024-10-01", 40, 10), _row("2025-01-25", -20, 8), _merger(1.05, "margin"),
                 _row("2024-10-01", 10, 10, account="cash"), _merger(1.0, "cash")],
                [_row("2025-01-20", 12, 10, account="rrsp")], (-16.0, 24.0)),
        }
        for name, (taxable, rrsp, want) in books.items():
            with self.subTest(name):
                r = _gains(taxable, rrsp)
                self.assertEqual((round(r["summary"]["total_gain"], 2),
                                  round(r["summary"]["total_disallowed"] or 0, 2)), want)


MARGIN = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
          "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO 1.05\n"
          "BUYSELL 2025-02-10 09:30:00 ZZR.TO -42 CAD 9 378 0\n")
RRSP_BUY = "BUYSELL 2025-01-30 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"


def _run(files, accounts):
    """`tjs run --no-input` on a made-up project: (its TemporaryDirectory,
    exit code, stderr)."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    td = tempfile.TemporaryDirectory()
    accounts_files_project(td.name, accounts=accounts, files=files)
    code, out, err = inproc(td.name, "run", "--no-input")
    return td, code, out + err


class TestThroughTheRun(unittest.TestCase):
    """`tjs run` over .tt books: the RRSP's own SPLIT line at its ratio,
    the denial in margin's gains file across the accounts; with no line
    of its own, where no loss reads its units, the run computes."""

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_the_gains_file_counts_the_units_received(self):
        td, code, text = _run({"margin/a.tt": MARGIN,
                               "rrsp/b.tt": RRSP_BUY + "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO 1\n"},
                              {"margin": "taxable", "rrsp": "sheltered"})
        with td:
            self.assertEqual(code, 0, text[-2000:])
            doc = json.loads(Path(td.name, "work", "margin_gains_wash.json").read_text())
            sale = doc["transactions"][0]
            # (it said 12.6 units, 6.60 lost for good)
            self.assertEqual((round(doc["wash_sales"][0]["disallowed_qty"], 9),
                              round(sale["permanently_disallowed"], 2), round(sale["gain"], 2)),
                             (12.0, 6.29, -15.71))

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_12)
    def test_the_registered_line_elects_the_exchange(self):
        # Margin's line names no election, the RRSP's sheltered_default:
        # its 12 received on 02-04 replace 12 of the 100 sold on 01-28
        # (the loss was allowed in full).
        td, code, text = _run({"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                                              "BUYSELL 2024-10-01 09:30:00 ZZR.TO 100 CAD 10 -1000 0\n"
                                              "BUYSELL 2025-01-28 09:30:00 ZZR.TO -100 CAD 5 500 0\n"
                                              "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO 1.05\n",
                               "rrsp/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                                            "SPLIT 2025-02-03 09:30:00 ZZQ.TO ZZR.TO 1 corp=zzq-merger "
                                            "election=sheltered_default\n"},
                              {"margin": "taxable", "rrsp": "sheltered"})
        with td:
            self.assertEqual(code, 0, text[-2000:])
            doc = json.loads(Path(td.name, "work", "margin_gains_wash.json").read_text())
            sale = next(t for t in doc["transactions"] if t["gain"] < 0)
            self.assertEqual((round(sum(w["disallowed_qty"] for w in doc["wash_sales"]), 9),
                              round(sale["permanently_disallowed"], 2), round(sale["gain"], 2)),
                             (12.0, 60.0, -440.0))

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_a_registered_holder_with_no_line_and_no_loss_reading_it(self):
        # It buys and sells the new shares a week after the merger, six
        # months before margin's loss and its window.
        td, code, text = _run({"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                                              "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO 1.05\n"
                                              "BUYSELL 2025-09-10 09:30:00 ZZR.TO -52 CAD 9 468 0\n",
                               "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                                            "SPLIT 2025-02-04 09:30:00 ZZQ.TO ZZR.TO 1\n",
                               "rrsp/b.tt": "BUYSELL 2023-05-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                                            "BUYSELL 2025-02-10 09:30:00 ZZR.TO 5 CAD 10 -50 0\n"
                                            "BUYSELL 2025-02-12 09:30:00 ZZR.TO -3 CAD 10 30 0\n"},
                              {"margin": "taxable", "cash": "taxable", "rrsp": "sheltered"})
        with td:
            self.assertEqual(code, 0, text[-2000:])
            doc = json.loads(Path(td.name, "work", "margin_gains_wash.json").read_text())
            self.assertEqual((doc["wash_sales"], [round(t["gain"], 2) for t in doc["transactions"]]),
                             ([], [-32.0]))


if __name__ == "__main__":
    unittest.main()
