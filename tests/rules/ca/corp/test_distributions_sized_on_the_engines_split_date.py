"""A [[distributions]] record-date count dates a split as the gains run
does (backlog TJ-6029; CA-CORP-12): on the event's earliest copy,
another account's, a registered account's. Margin buys 20 more between
the two copies' dates: counted on its own copy, those 20 were split too,
and the ADJUST was sized on 70 shares where the books held 50. The base
row sizes it once every taxable account is merged, on all their merged
books and the registered ones, and its record names them; `tjs run
--account` says when it sized on another account's book from the last
run.

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

MARGIN = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
          "BUYSELL 2025-02-04 09:30:00 ZZQ.TO 20 CAD 5 -100 0\n"
          "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZQ.TO 2\n"
          "BUYSELL 2025-05-01 09:30:00 ZZQ.TO -50 CAD 6 300 0\n")
DIST = '[[distributions]]\nsymbol = "ZZQ.TO"\nrecord_date = 2025-06-30\nper_share = 0.10\n'
# margin and its RRSP, whose copy of the split is dated 2025-02-03
WITH_RRSP = ({"margin/a.tt": MARGIN,
              "rrsp/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                           "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"},
             {"margin": "taxable", "rrsp": "sheltered"})
# a second taxable account whose copy is dated 2025-02-03
WITH_CASH = ({"margin/a.tt": MARGIN,
              "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                           "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"},
             {"margin": "taxable", "cash": "taxable"})


def _run(files, accounts, *args, dist=DIST):
    """`tjs run --no-input` on a made-up project with the distribution
    (`dist`): its TemporaryDirectory, and the run's console. After a full
    run, `tjs sum --json` finds the books ready to file: no row of the
    count is left where an account's own pass cannot place it (a
    conservation problem, backlog TJ-6058)."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    td = tempfile.TemporaryDirectory()
    accounts_files_project(td.name, accounts=accounts, files=files)
    toml = Path(td.name, "taxjson.toml")
    toml.write_text(toml.read_text() + "\n" + dist)
    code, out, err = inproc(td.name, "run", "--no-input", *args)
    assert code == 0, (out + err)[-2000:]
    if "--account" not in args:
        assert _readiness(td.name) == {"complete": True, "issues": []}, _readiness(td.name)
    return td, out + err


def _readiness(root):
    """`tjs sum --json`'s readiness."""
    from _support.cli_inproc import inproc
    code, out, err = inproc(root, "sum", "--json")
    assert code == 0, (out + err)[-2000:]
    return json.loads(out)["readiness"]


def _adjust(root, account):
    """(amount, description) of the account's [[distributions]] row."""
    rows = json.loads(Path(root, "work", f"{account}_base.json").read_text())["transactions"]
    (row,) = [r for r in rows if str(r.get("id", "")).startswith("DIST-")]
    return round(row["net_amount"], 2), row["description"]


def _pool(root, account):
    """The account's ZZQ.TO units and cost in the pass across accounts."""
    doc = json.loads(Path(root, "work", f"{account}_gains_wash.json").read_text())
    (inv,) = [r for r in doc["inventory"] if r["symbol"] == "ZZQ.TO"]
    return inv["qty"], round(inv["total_cost"], 2)


class TestTheCountTakesTheEnginesSplitDate(unittest.TestCase):
    @rule(R.CA_CORP_12)
    def test_a_registered_accounts_earlier_copy(self):
        td, _ = _run(*WITH_RRSP)
        with td:
            # 40 x 2 + 20 - 50 = 50 shares on the record date, as the books
            # hold them (it was 70: (40 + 20) x 2 - 50).
            self.assertEqual(_adjust(td.name, "margin"),
                             (5.0, "reinvested distribution (ACB up): 50 sh x 0.1/sh "
                                   "per [[distributions]]"))
            self.assertEqual(_pool(td.name, "margin"), (50.0, 255.0))

    @rule(R.CA_CORP_12)
    def test_another_taxable_accounts_earlier_copy(self):
        td, console = _run(*WITH_CASH)
        with td:
            # the merge's verdict is the base's, as the --strict gate reads it
            self.assertNotIn("no validation verdict", console)
            self.assertEqual(_adjust(td.name, "margin")[0], 5.0)
            self.assertIn(": 50 sh x 0.1/sh", _adjust(td.name, "margin")[1])
            # cash's own copy is the earliest: its count was right already
            self.assertEqual(_adjust(td.name, "cash")[0], 2.0)
            # the pool: 50 and 20 shares, 357 of cost in all (it was 359)
            self.assertEqual(_pool(td.name, "margin"), (50.0, 255.0))
            self.assertEqual(_pool(td.name, "cash"), (20.0, 102.0))

    def test_the_base_record_names_every_book_it_was_sized_with(self):
        # The base's record shows what it was sized with: every taxable
        # equity account's merged book and the registered accounts' book.
        from taxjson.lib.records import read_record
        files, accounts = WITH_CASH
        td, _ = _run(dict(files, **{"rrsp/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 1 CAD 10 -10 0\n"}),
                     dict(accounts, rrsp="sheltered"))
        with td:
            work = Path(td.name, "work")
            for acct, other in (("margin", "cash"), ("cash", "margin")):
                inputs = read_record(work / f"{acct}_base.json")["inputs"]
                self.assertIn(f"work/.{acct}_merged.json", inputs)
                self.assertIn(f"work/.{other}_merged.json", inputs)
                self.assertIn("work/sheltered_base.json", inputs)
                # the merge's sources are the merged row's, not the base's
                self.assertFalse([k for k in inputs if "_tt_" in k], inputs)
            # the registered account's book has no [[distributions]]: one merge
            self.assertFalse((work / ".rrsp_merged.json").exists())


    def test_each_accounts_steps_run_under_its_own_header(self):
        # Every taxable account is merged first; each account's
        # [[distributions]] and gains then run under its header again, not
        # under the last merged account's.
        _td, console = _run(*WITH_CASH)
        with _td:
            steps = [ln[4:] for ln in console.splitlines() if ln.startswith("==> ")]
            at = steps.index("margin  (taxable)")
            self.assertEqual([s for s in steps[at:] if s.startswith(("margin", "cash", "Applying"))],
                             ["margin  (taxable)", "cash  (taxable)",
                              "margin  (taxable, [[distributions]] and gains)",
                              "Applying [[distributions]] from taxjson.toml",
                              "cash  (taxable, [[distributions]] and gains)",
                              "Applying [[distributions]] from taxjson.toml"])
            merged = steps[at:steps.index("margin  (taxable, [[distributions]] and gains)")]
            self.assertNotIn("Calculating capital gains", merged)


class TestASplitOnlyAnotherAccountReports(unittest.TestCase):
    """cash's export reports no split of ZZQ.TO, margin's does: the gains run
    across accounts splits cash's 10 too (20 held), and so does the
    record-date count (CA-CORP-12). It walked cash's own rows: 10 sh x 0.1,
    1.00, and a warning named the split (backlog TJ-6058). A rename only
    another account reports is said, not counted: cash's own pass, which
    reads its books alone, does not take it, and would hold the count's row
    on a ticker it never reaches. Nor is a split where the account's own
    rows hold none of the security on the record date (sold): its own pass
    would hold the row on an empty pool; it is said, with the line to add."""

    FILES = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                            "SPLIT 2025-02-05 20:25:00 ZZQ.TO ZZQ.TO 2\n",
             "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"}

    @rule(R.CA_CORP_12)
    def test_the_count_holds_it(self):
        td, console = _run(self.FILES, WITH_CASH[1])
        with td:
            self.assertEqual(_adjust(td.name, "cash"),
                             (2.0, "reinvested distribution (ACB up): 20 sh x 0.1/sh "
                                   "per [[distributions]]"))
            self.assertEqual(_adjust(td.name, "margin")[0], 8.0)
            # the pool: 100 shares, 510.00 of cost (it was 509.00: cash
            # 101.80, margin 407.20)
            self.assertEqual(_pool(td.name, "cash"), (20.0, 102.0))
            self.assertEqual(_pool(td.name, "margin"), (80.0, 408.0))
            self.assertNotIn("count leaves out", console)

    @rule(R.CA_CORP_12)
    def test_a_purchase_executed_before_it_settling_after(self):
        # cash's only shares, traded 2025-02-04 and settled 2025-02-06: the
        # pool splits them (executed before the split, settling after it:
        # re-denominated, 20 held), and so does the count (it counted 10,
        # and said so: backlog TJ-6058). Traded on the split's day, after
        # its moment, they are post-split shares: 10.
        from taxjson.bin import taxjson_apply_distributions as AD
        import contextlib
        import io
        base = {"symbol": "ZZQ.TO", "currency": "CAD", "price": 10.0}
        cash = [dict(base, id="c1", account="cash", action="BUYSELL", date="2025-02-04",
                     date_settle="2025-02-06", time="09:30:00", quantity=10.0, net_amount=-100.0)]
        margin = [dict(base, id="m1", account="margin", action="BUYSELL", date="2024-10-01",
                       date_settle="2024-10-02", time="09:30:00", quantity=10.0, net_amount=-100.0),
                  dict(base, id="m2", account="margin", action="SPLIT", date="2025-02-05",
                       date_settle="2025-02-05", time="00:00:00", symbol_new="ZZQ.TO",
                       quantity=2.0, price=0.0, net_amount=0.0)]
        for day, held in (("2025-02-04", 20), ("2025-02-05", 10)):
            with self.subTest(traded=day):
                row = dict(cash[0], date=day)
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    doc, _n = AD.apply_distributions(
                        {"transactions": [row]}, [("ZZQ.TO", "2025-06-30", 0.10)], "cash",
                        country="canada", beside=AD.Beside([margin], []))
                (adj,) = [t for t in doc["transactions"] if t["action"] == "ADJUST"]
                self.assertIn(f": {held} sh x 0.1/sh", adj["description"])
                self.assertNotIn("count leaves out", err.getvalue())

    def test_not_said_where_the_account_reports_it_too(self):
        td, console = _run(*WITH_CASH)
        with td:
            self.assertNotIn("count leaves out", console)

    def test_not_said_of_shares_bought_after_it(self):
        files = dict(self.FILES, **{"cash/c.tt": "BUYSELL 2025-03-03 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"})
        td, console = _run(files, WITH_CASH[1])
        with td:
            self.assertEqual(_adjust(td.name, "cash")[0], 1.0)
            self.assertNotIn("count leaves out", console)

    @rule(R.CA_OPEN_03)
    def test_a_rename_an_opening_snapshot_stands_for(self):
        # margin bought 30 ZZQ.TO, and its opening snapshot of 2024-12-31
        # holds 50 ZZR.TO; only cash's export has the rename ZZQ.TO -> ZZR.TO
        # (2024-02-02). The count does not walk cash's rename (it says it):
        # walked with it, the 30 were counted beside the snapshot's 50 (80).
        files = {"margin/a.tt": "BUYSELL 2024-01-10 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n"
                                "OPENING 2024-12-31 ZZR.TO 50 CAD 400\n",
                 "cash/c.tt": "BUYSELL 2024-01-10 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                              "SPLIT 2024-02-02 00:00:00 ZZQ.TO ZZR.TO 1\n"}
        td, _ = _run(files, WITH_CASH[1], dist=DIST.replace('"ZZQ.TO"', '"ZZR.TO"'))
        with td:
            self.assertIn(": 50 sh x 0.1/sh", _adjust(td.name, "margin")[1])
            self.assertIn(": 10 sh x 0.1/sh", _adjust(td.name, "cash")[1])
            doc = json.loads(Path(td.name, "work", "margin_gains_wash.json").read_text())
            self.assertEqual([(r["symbol"], r["qty"]) for r in doc["inventory"]], [("ZZR.TO", 50.0)])

    @rule(R.CA_CORP_12)
    def test_a_rename_only_another_account_reports(self):
        # Only cash's export has the rename ZZQ.TO -> ZZR.TO (2025-02-02),
        # and the entry names ZZR.TO. margin's own pass, which reads its
        # books alone, holds ZZQ.TO: an ADJUST of ZZR.TO in its books hits
        # an empty pool, a conservation problem `tjs sum` reports. The
        # count says the rename and the line to add; with it, margin's 30
        # are counted and the books are ready.
        files = {"margin/a.tt": "BUYSELL 2024-01-10 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n",
                 "cash/c.tt": "BUYSELL 2024-01-10 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                              "SPLIT 2025-02-02 00:00:00 ZZQ.TO ZZR.TO 1\n"
                              "BUYSELL 2025-09-02 09:30:00 ZZR.TO -5 CAD 12 60 0\n"}
        dist = DIST.replace('"ZZQ.TO"', '"ZZR.TO"')
        td, console = _run(files, WITH_CASH[1], dist=dist)
        with td:
            self.assertIn("[[distributions]] ZZR.TO 2025-06-30: margin's count leaves out "
                          "cash's rename ZZQ.TO -> ZZR.TO of 2025-02-02", console)
            self.assertIn("add it to margin's inputs as a .tt line at cash's date and time: "
                          "SPLIT 2025-02-02 00:00:00 ZZQ.TO ZZR.TO 1", console)
            rows = json.loads(Path(td.name, "work", "margin_base.json").read_text())["transactions"]
            self.assertEqual([r for r in rows if str(r.get("id", "")).startswith("DIST-")], [])
        files["margin/a.tt"] += "SPLIT 2025-02-02 00:00:00 ZZQ.TO ZZR.TO 1\n"
        td, console = _run(files, WITH_CASH[1], dist=dist)
        with td:
            self.assertEqual(_adjust(td.name, "margin"),
                             (3.0, "reinvested distribution (ACB up): 30 sh x 0.1/sh per [[distributions]]"))
            doc = json.loads(Path(td.name, "work", "margin_gains_wash.json").read_text())
            self.assertEqual([(r["symbol"], r["qty"], round(r["total_cost"], 2)) for r in doc["inventory"]],
                             [("ZZR.TO", 30.0, 303.0)])
            self.assertNotIn("count leaves out", console)
            self.assertEqual(_readiness(td.name), {"complete": True, "issues": []})

    SPLIT_LINE = "SPLIT 2025-02-05 20:25:00 ZZQ.TO ZZQ.TO 2\n"

    @rule(R.CA_CORP_12)
    def test_an_account_that_sold_its_unsplit_count(self):
        # cash sells its 10 after margin's split, which cash's export lacks:
        # the pass across accounts holds cash's other 10, and so did the
        # count ("10 sh", 1.00), but cash's own pass, which reads its books
        # alone, holds none: the row hit an empty pool there (a
        # conservation problem, the books not ready) and no line named the
        # split (backlog TJ-6058).
        self._left_out("BUYSELL 2025-03-03 09:30:00 ZZQ.TO -10 CAD 6 60 0\n")

    @rule(R.CA_CORP_12)
    def test_a_sale_in_two_steps(self):
        # 4 sold, then 6. After the 4, cash's own rows hold 6: the count's
        # 16 (10 x 2 - 4) stand on that holding. After the 6, none.
        first = "BUYSELL 2025-03-03 09:30:00 ZZQ.TO -4 CAD 6 24 0\n"
        td, console = _run(dict(self.FILES, **{"cash/c.tt": self.FILES["cash/c.tt"] + first}),
                           WITH_CASH[1])
        with td:
            self.assertEqual(_adjust(td.name, "cash"),
                             (1.6, "reinvested distribution (ACB up): 16 sh x 0.1/sh per [[distributions]]"))
            self.assertNotIn("count leaves out", console)
        self._left_out(first + "BUYSELL 2025-04-01 09:30:00 ZZQ.TO -6 CAD 6 36 0\n")

    def _left_out(self, sales):
        """cash's count holds shares only through margin's split, its own
        rows (`sales` after its purchase) none: no row, the warning and the
        line to add, the books ready (`_run`); with the line in cash's
        inputs, "10 sh", 1.00, the books ready."""
        files = dict(self.FILES, **{"cash/c.tt": self.FILES["cash/c.tt"] + sales})
        td, console = _run(files, WITH_CASH[1])
        with td:
            rows = json.loads(Path(td.name, "work", "cash_base.json").read_text())["transactions"]
            self.assertEqual([r for r in rows if str(r.get("id", "")).startswith("DIST-")], [])
            self.assertIn("[[distributions]] ZZQ.TO 2025-06-30: cash's count leaves out margin's "
                          "x2 split of 2025-02-05", console)
            self.assertIn("so the row is not written", console)
            self.assertIn("add it to cash's inputs as a .tt line at margin's date and time: "
                          + self.SPLIT_LINE.strip(), console)
        files["cash/c.tt"] = self.FILES["cash/c.tt"] + self.SPLIT_LINE + sales
        td, console = _run(files, WITH_CASH[1])
        with td:
            self.assertEqual(_adjust(td.name, "cash"),
                             (1.0, "reinvested distribution (ACB up): 10 sh x 0.1/sh per [[distributions]]"))
            self.assertNotIn("count leaves out", console)

    @rule(R.CA_DIST_01)
    def test_a_registered_accounts_split_is_not_counted(self):
        # Canada: a split only rrsp reports leaves the taxable pool as it is
        # (margin's 10 - 4 = 6, unsplit), and so does the count.
        files = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                                "BUYSELL 2025-03-03 09:30:00 ZZQ.TO -4 CAD 12 48 0\n",
                 "rrsp/b.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                              "SPLIT 2025-02-05 20:25:00 ZZQ.TO ZZQ.TO 2\n"}
        td, console = _run(files, WITH_RRSP[1])
        with td:
            self.assertEqual(_adjust(td.name, "margin"),
                             (0.6, "reinvested distribution (ACB up): 6 sh x 0.1/sh per [[distributions]]"))
            self.assertEqual(_pool(td.name, "margin")[0], 6.0)
            self.assertNotIn("count leaves out", console)


class TestTwoCopiesOfOneDateAtTwoTimes(unittest.TestCase):
    """cash's copy of a split is stamped 00:00 and margin's 20:25, both on
    2025-02-03; margin's 6 bought at 09:30 that day settle 2025-02-05. The
    engine keeps cash's copy (the first taxable account's) and its time:
    the purchase came after the split's moment, so its 6 are post-split
    shares (CA-CORP-12; the settle lag, CA-DATE-14), and the pool holds 54.
    The count, `tjs list --date` and the per-account split read margin's own
    copy's time, took the 6 through the split, and gave margin 36 (backlog
    TJ-6061). The run says both readings: which copy's time is read is not
    decided (backlog TJ-6082)."""

    FILES = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                            "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 6 CAD 6 -36 0 settled=2025-02-05\n"
                            "SPLIT 2025-02-03 20:25:00 ZZQ.TO ZZQ.TO 2\n",
             "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                          "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"}

    @rule(R.CA_CORP_12, R.CA_DATE_14)
    def test_every_view_takes_the_kept_copys_time(self):
        from _support.cli_inproc import inproc
        td, console = _run(self.FILES, WITH_CASH[1])
        with td:
            # 12 x 2 + 6 = 30 and 12 x 2 = 24: the pool's 54 (it was 36 and 24)
            self.assertEqual(_adjust(td.name, "margin"),
                             (3.0, "reinvested distribution (ACB up): 30 sh x 0.1/sh "
                                   "per [[distributions]]"))
            self.assertEqual(_adjust(td.name, "cash")[0], 2.4)
            # 276.00 + 5.40 = 281.40, by the shares each holds (it was 188.00
            # and 125.33 of 282.00, 60 shares where the pool held 54)
            self.assertEqual(_pool(td.name, "margin"), (30.0, 156.33))
            self.assertEqual(_pool(td.name, "cash"), (24.0, 125.07))
            self.assertNotIn("per-account split accounts for", console)
            self.assertIn("warning: ATTENTION: split: ZZQ.TO x2 is booked on 2025-02-03 at "
                          "00:00:00 (cash) and at 20:25:00 (margin): applied ONCE, at 00:00:00 "
                          "(the copy kept)", console)
            self.assertIn("margin's trade of 6 executed 2025-02-03 09:30:00, settling 2025-02-05: "
                          "after it at 00:00:00 (6 units), before it at 20:25:00 (12 units)",
                          console)
            self.assertIn("Where a statement reads margin's purchase of 09:30:00 as 12 units, the "
                          "books do not", console)
            code, out, err = inproc(td.name, "list", "--date", "2025-06-30")
            self.assertEqual(code, 0, out + err)
            held = {ln.split()[0]: ln.split()[2] for ln in out.splitlines()
                    if " ZZQ.TO " in ln}
            self.assertEqual(held, {"margin": "30", "cash": "24"})
            self.assertIn("total book cost 281.40 CAD", out)
            code, out, err = inproc(td.name, "roc")
            self.assertEqual(code, 0, out + err)
            self.assertIn("margin ADJUST 2025-06-30 23:59:58 ZZQ.TO CAD 3.00", out)

    def test_one_block_for_one_event(self):
        # A .tt file of cash's books the split at 20:25 too: cash's two
        # copies and margin's are one event, said in one block (it said one
        # for each copy at 20:25, each with margin's trade).
        files = dict(self.FILES, **{"cash/d.tt": "SPLIT 2025-02-03 20:25:00 ZZQ.TO ZZQ.TO 2\n"})
        td, console = _run(files, WITH_CASH[1])
        with td:
            self.assertEqual(console.count("is booked on 2025-02-03"), 1, console)
            self.assertIn("is booked on 2025-02-03 at 00:00:00 (cash) and at 20:25:00 (cash and "
                          "margin): applied ONCE, at 00:00:00 (the copy kept)", console)
            self.assertEqual(console.count("margin's trade of 6 executed"), 1, console)

    def test_the_kept_copy_keeps_its_tt_line(self):
        # cash's copy (00:00, line 1 of c.tt) is kept, and stands for
        # margin's copy at 20:25, which its own purchase reads otherwise:
        # it scales no units, and the word names its line (it named the
        # file alone).
        files = {"cash/c.tt": "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"
                              "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 6 CAD 6 -36 0 settled=2025-02-05\n",
                 "margin/a.tt": "SPLIT 2025-02-03 20:25:00 ZZQ.TO ZZQ.TO 2\n"
                                "BUYSELL 2025-03-03 09:30:00 ZZQ.TO 5 CAD 6 -30 0\n"}
        td, console = _run(files, WITH_CASH[1])
        with td:
            self.assertIn("the SPLIT of 2 scales no units: none held on 2025-02-03 (cash: c.tt:1)",
                          console)


class TestCanadaTakesASplitAtTheOpen(unittest.TestCase):
    @rule(R.CA_DATE_14)
    def test_whatever_its_clock_stamp(self):
        # A split stamped 20:25 (IB's evening batch) is effective at the
        # open in Canada: that morning's purchase is post-split (40 x 2 +
        # 20); the US count takes the day by the clock, Canada's does not.
        from taxjson.bin import taxjson_apply_distributions as AD
        import contextlib
        import io
        base = {"symbol": "ZZQ.TO", "currency": "CAD", "account": "margin", "price": 10.0}
        own = [dict(base, id="b1", action="BUYSELL", date="2024-10-01", date_settle="2024-10-01",
                    time="09:30:00", quantity=40.0, net_amount=-400.0),
               dict(base, id="b2", action="BUYSELL", date="2025-02-05", date_settle="2025-02-05",
                    time="09:30:00", quantity=20.0, net_amount=-200.0),
               dict(base, id="s1", action="SPLIT", date="2025-02-05", date_settle="2025-02-05",
                    time="20:25:00", symbol_new="ZZQ.TO", quantity=2.0, price=0.0, net_amount=0.0)]
        with contextlib.redirect_stderr(io.StringIO()):
            doc, _n = AD.apply_distributions({"transactions": own}, [("ZZQ.TO", "2025-06-30", 0.10)],
                                             "margin", country="canada")
        (adj,) = [t for t in doc["transactions"] if t["action"] == "ADJUST"]
        self.assertIn(": 100 sh x 0.1/sh", adj["description"])


class TestTheMergedBooksGoWithTheEntries(unittest.TestCase):
    def test_a_run_without_distributions_leaves_no_merged_book(self):
        # The merged row runs only where [[distributions]] apply: the next
        # run without them merges into the base again, and the sweep takes
        # the earlier run's merged books and their diagnostics.
        from _support.cli_inproc import inproc
        td, _ = _run(*WITH_CASH)
        with td:
            work = Path(td.name, "work")
            self.assertTrue((work / ".margin_merged.json").is_file())
            toml = Path(td.name, "taxjson.toml")
            toml.write_text(toml.read_text().replace(DIST, ""))
            code, out, err = inproc(td.name, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertEqual(sorted(p.name for p in work.glob(".*_merged.json*")), [])
            rows = json.loads((work / "margin_base.json").read_text())["transactions"]
            self.assertEqual([r for r in rows if str(r.get("id", "")).startswith("DIST-")], [])


class TestARunOfOneAccount(unittest.TestCase):
    def test_it_says_it_sized_on_the_last_runs_book_of_the_other(self):
        from _support.cli_inproc import inproc
        td, _ = _run(*WITH_CASH)
        with td:
            code, out, err = inproc(td.name, "run", "--no-input", "--account", "margin")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertIn("single-account run (margin): its [[distributions]] were sized "
                          "with the books of cash as the last run left them", out + err)
            self.assertEqual(_adjust(td.name, "margin")[0], 5.0)

    @rule(R.CA_CORP_12)
    def test_it_sizes_on_the_last_runs_registered_book(self):
        # --account margin builds no registered book: it reads the last
        # run's, as it reads the other taxable accounts' (it sized on 70
        # shares, margin's own copy's date, and said nothing).
        from _support.cli_inproc import inproc
        td, _ = _run(*WITH_RRSP)
        with td:
            code, out, err = inproc(td.name, "run", "--no-input", "--account", "margin")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertIn("single-account run (margin): its [[distributions]] were sized "
                          "with the books of the registered accounts as the last run left them",
                          out + err)
            self.assertEqual(_adjust(td.name, "margin")[0], 5.0)

    def test_before_any_full_run_it_says_it_sized_on_its_own_books(self):
        # Never run before: no book of cash yet, left out, and said.
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        files, accounts = WITH_CASH
        with tempfile.TemporaryDirectory() as d:
            accounts_files_project(d, accounts=accounts, files=files)
            toml = Path(d, "taxjson.toml")
            toml.write_text(toml.read_text() + "\n" + DIST)
            code, out, err = inproc(d, "run", "--no-input", "--account", "margin")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertIn("single-account run (margin): its [[distributions]] were sized "
                          "with its own books alone (cash: no book yet, left out)", out + err)
            self.assertEqual(_adjust(d, "margin")[0], 7.0)

    def test_it_names_only_the_books_holding_a_copy(self):
        # joint holds ZZQ.TO with no copy of the split: read, but it cannot
        # move margin's count, so the warning names cash's book alone.
        from _support.cli_inproc import inproc
        files = dict(WITH_CASH[0], **{"joint/j.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 5 CAD 10 -50 0\n"})
        td, _ = _run(files, dict(WITH_CASH[1], joint="taxable"))
        with td:
            code, out, err = inproc(td.name, "run", "--no-input", "--account", "margin")
            self.assertEqual(code, 0, (out + err)[-2000:])
            (said,) = [ln for ln in (out + err).splitlines() if "were sized with" in ln]
            self.assertIn("with the books of cash as the last run left them", said)
            self.assertNotIn("joint", said)

    def test_not_said_where_no_other_book_has_a_copy(self):
        # margin's split of ZZQ.TO is the only copy: the other books cannot
        # move its count.
        from _support.cli_inproc import inproc
        files = dict(WITH_CASH[0], **{"cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"})
        td, _ = _run(files, WITH_CASH[1])
        with td:
            code, out, err = inproc(td.name, "run", "--no-input", "--account", "margin")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertNotIn("were sized with", out + err)

    def test_not_said_of_a_split_no_entry_counts(self):
        # Both accounts report the split of ZZQ.TO; the entry is ZZW.TO's.
        from _support.cli_inproc import inproc
        files = dict(WITH_CASH[0])
        files["margin/a.tt"] += "BUYSELL 2024-10-01 09:30:00 ZZW.TO 10 CAD 10 -100 0\n"
        td, _ = _run(files, WITH_CASH[1])
        with td:
            toml = Path(td.name, "taxjson.toml")
            toml.write_text(toml.read_text().replace('symbol = "ZZQ.TO"', 'symbol = "ZZW.TO"'))
            code, out, err = inproc(td.name, "run", "--no-input", "--account", "margin")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertEqual(_adjust(td.name, "margin")[0], 1.0)
            self.assertNotIn("were sized with", out + err)

    def test_a_registered_book_left_from_an_earlier_configuration_is_not_read(self):
        # No registered account is configured: the full run sizes on no
        # registered book, and so does a run of one account, whatever
        # work/sheltered_base.json an earlier configuration left.
        from _support.cli_inproc import inproc
        td, _ = _run({"margin/a.tt": MARGIN}, {"margin": "taxable"})
        with td:
            self.assertEqual(_adjust(td.name, "margin")[0], 7.0)
            row = {"date_settle": "2025-02-03", "time": "00:00:00", "symbol": "ZZQ.TO",
                   "currency": "CAD", "account": "rrsp", "price": 0.0}
            Path(td.name, "work", "sheltered_base.json").write_text(json.dumps({"transactions": [
                dict(row, id="b-rrsp", action="BUYSELL", date="2024-10-01", quantity=12.0,
                     price=10.0, net_amount=-120.0),
                dict(row, id="s-rrsp", action="SPLIT", date="2025-02-03", quantity=2.0,
                     symbol_new="ZZQ.TO", net_amount=0.0)]}))
            code, out, err = inproc(td.name, "run", "--no-input", "--account", "margin")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertEqual(_adjust(td.name, "margin")[0], 7.0)
            self.assertNotIn("were sized with", out + err)

    def test_a_split_only_the_other_book_holds_is_said(self):
        # cash's books hold no split, margin's do: margin's split is counted
        # in cash's count (backlog TJ-6058), from margin's book as the last
        # run left it, so it is said (cash's books holding no split, it was
        # not: the count left the split out).
        from _support.cli_inproc import inproc
        files = dict(WITH_CASH[0], **{"cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"})
        td, _ = _run(files, WITH_CASH[1])
        with td:
            code, out, err = inproc(td.name, "run", "--no-input", "--account", "cash")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertIn("single-account run (cash): its [[distributions]] were sized "
                          "with the books of margin as the last run left them", out + err)
            self.assertEqual(_adjust(td.name, "cash")[0], 2.0)

    def test_a_split_of_an_earlier_ticker_is_said(self):
        # cash renames ZZQ.TO to ZZR.TO, the entry's; margin's split of
        # ZZQ.TO (2025-01-10) is cash's count's too (10 x 2 = 20), from
        # margin's book as the last run left it: said (a split of the
        # entry's own ticker alone was). margin's own count leaves out
        # cash's rename, and says so.
        from _support.cli_inproc import inproc
        files = {"margin/a.tt": "BUYSELL 2024-01-10 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n"
                                "SPLIT 2025-01-10 00:00:00 ZZQ.TO ZZQ.TO 2\n",
                 "cash/c.tt": "BUYSELL 2024-01-10 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                              "SPLIT 2025-02-02 00:00:00 ZZQ.TO ZZR.TO 1\n"}
        td, _ = _run(files, WITH_CASH[1], dist=DIST.replace('"ZZQ.TO"', '"ZZR.TO"'))
        with td:
            self.assertEqual(_adjust(td.name, "cash")[0], 2.0)
            code, out, err = inproc(td.name, "run", "--no-input", "--account", "cash")
            self.assertEqual(code, 0, (out + err)[-2000:])
            self.assertIn("single-account run (cash): its [[distributions]] were sized "
                          "with the books of margin as the last run left them", out + err)
            self.assertEqual(_adjust(td.name, "cash")[0], 2.0)


class TestAFullRunSizesOnBooksItBuilt(unittest.TestCase):
    def test_a_peers_book_this_run_did_not_merge_is_refused(self):
        # A full run's peers are the accounts it merged: a book beside it
        # this run has not built is never read as the last run's.
        from unittest import mock
        from taxjson.pipeline import run_state, stage_table as ST, stages
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(run_state, "current", run_state.RunState(full_run=True)):
            ctx = ST.StageCtx(work=Path(d), account="margin", dists=True,
                              peers=("margin", "cash"))
            with self.assertRaisesRegex(LookupError, r"\.cash_merged\.json, which this run "
                                                     r"has not merged"):
                stages._distributions_build(ST.Inst("base", ctx), None)


class TestTheApplierRefuses(unittest.TestCase):
    """taxjson-apply-distributions run by hand: a book beside it holding the
    account's own rows (it would count them twice), and books beside it
    with no country to date their splits by."""

    def _book(self, d, name, account):
        p = Path(d, name)
        p.write_text(json.dumps({"transactions": [
            {"id": f"b-{account}", "action": "BUYSELL", "date": "2025-01-02",
             "date_settle": "2025-01-03", "time": "09:30:00", "symbol": "ZZQ.TO",
             "quantity": 10.0, "price": 10.0, "net_amount": -100.0, "currency": "CAD",
             "account": account}]}))
        return p

    def test_no_country_to_date_the_splits_beside_it_by(self):
        # `sized` is importable: with books beside it and no country it
        # raises, never dating the splits by a default country's engine.
        from taxjson.bin import taxjson_apply_distributions as AD
        from taxjson.lib.stock_dividend_cover import CountryRequired
        own = [{"id": "s-m", "action": "SPLIT", "date": "2025-02-05", "date_settle": "2025-02-05",
                "time": "00:00:00", "symbol": "ZZQ.TO", "symbol_new": "ZZQ.TO", "quantity": 2.0,
                "price": 0.0, "net_amount": 0.0, "currency": "CAD", "account": "margin"}]
        cash = [dict(own[0], id="s-c", date="2025-02-03", date_settle="2025-02-03", account="cash")]
        with self.assertRaises(CountryRequired):
            AD.sized(own, None, None, AD.Beside([cash], []))
        self.assertEqual(AD.sized(own, None, "canada", AD.Beside([cash], []))[0]["date"],
                         "2025-02-03")

    def test_refusals(self):
        from taxjson.bin import taxjson_apply_distributions as AD
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d, "taxjson.toml")
            cfg.write_text(DIST)
            own = self._book(d, "own.json", "margin")
            for argv, words in (
                    ([str(own), "--config", str(cfg), "--country", "canada",
                      "--book", str(self._book(d, "same.json", "margin"))], "holds rows of 'margin'"),
                    ([str(own), "--config", str(cfg),
                      "--book", str(self._book(d, "cash.json", "cash"))], "need --country")):
                import contextlib
                import io
                err = io.StringIO()
                with self.subTest(words), contextlib.redirect_stderr(err):
                    self.assertEqual(AD.main(argv), 2)
                self.assertIn(words, err.getvalue())


if __name__ == "__main__":
    unittest.main()
