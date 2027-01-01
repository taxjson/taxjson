"""A `[[distributions]]` record-date count, the lines its warnings give,
and the rows the pass across accounts, the one filed, cannot place
(CA-CORP-12: one split or rename applies to every account's shares).

A row the pass across accounts, the one filed, cannot place where the
account's own pass does read ready (backlog TJ-6086): a row on a ticker
only another account's rename retired (3.00 of basis left on an empty
pool, a return of capital booked as a 3.00 gain, a later purchase on the
old ticker taking the 3.00), a sale in another account, a cost row between
two accounts' copies of one rename, a crypto token renamed in one export.
The books now read not ready, said once, with whose row it is and what to
check; the row on a retired ticker is written as before (where the pass
applies the rename after the record date, it is placed), with the line to
add. The line a warning gives for a split another account reports
carries the ratio whole, or added it is a second split (backlog TJ-6107).
An account that sold more than its unsplit count holds a short in its own
pass: no row, the line to add (backlog TJ-6058). A split booked at two
times on one day: each trade is read at its own account's copy's time; the
run's block names, for a trade of an account with no copy read otherwise,
the purchase or sale the books do not take (backlog TJ-6082).

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R

DIST = '[[distributions]]\nsymbol = "ZZQ.TO"\nrecord_date = 2025-06-30\nper_share = 0.10\n'
ACCOUNTS = {"margin": "taxable", "cash": "taxable"}


def _project(files, accounts=ACCOUNTS, dist=DIST, crypto=()):
    """`tjs run --no-input` on a made-up project with the distribution (and
    `crypto`, the crypto accounts): its TemporaryDirectory and the run's
    console."""
    from _support.cli_inproc import inproc
    from _support.suite_projects import accounts_files_project
    td = tempfile.TemporaryDirectory()
    accounts_files_project(td.name, accounts=accounts, files=files,
                           settings='local_timezone = "America/Toronto"' if crypto else "")
    toml = Path(td.name, "taxjson.toml")
    text = toml.read_text()
    for a in crypto:
        head = f'[accounts.{a}]\ntype = "taxable"\n'
        text = text.replace(head, head + "crypto = true\n")
    toml.write_text(text + "\n" + dist)
    code, out, err = inproc(td.name, "run", "--no-input")
    assert code == 0, (out + err)[-2000:]
    return td, out + err


def _sum(root):
    """`tjs sum --json`."""
    from _support.cli_inproc import inproc
    code, out, err = inproc(root, "sum", "--json")
    assert code == 0, (out + err)[-2000:]
    return json.loads(out)


def _readiness(root):
    """`tjs sum --json`'s readiness."""
    return _sum(root)["readiness"]


def _conservation(root, *view):
    """The `conservation` issues of `tjs sum --json`, or of `tjs gains-cra
    <view> --json`: (detail up to the report it names, fix)."""
    from _support.cli_inproc import inproc
    if view:
        code, out, err = inproc(root, "gains-cra", *view, "--json")
        assert code == 0, (out + err)[-2000:]
        r = json.loads(out)["readiness"]
    else:
        r = _readiness(root)
    return [(i["detail"].split(" (reports/")[0], i["fix"]) for i in r["issues"]
            if i["kind"] == "conservation"]


def _adjusts(root, account):
    """The account's [[distributions]] rows: (amount, "N sh")."""
    rows = json.loads(Path(root, "work", f"{account}_base.json").read_text())["transactions"]
    return [(round(r["net_amount"], 2), r["description"].split(": ")[1].split(" x ")[0])
            for r in rows if str(r.get("id", "")).startswith("DIST-")]


def _held(root, name):
    """(symbol, units, cost) of a gains file's inventory in work/."""
    doc = json.loads(Path(root, "work", name).read_text())
    return [(r["symbol"], round(r["qty"], 6), round(r["total_cost"], 2)) for r in doc["inventory"]]


class TestARowOnATickerAnotherAccountsRenameRetired(unittest.TestCase):
    """margin holds 30 ZZQ.TO; only cash's export has the rename ZZQ.TO ->
    ZZR.TO (x2), which the pass across accounts applies to margin's shares
    (60 ZZR.TO). margin's count, on its own rows, puts its row on ZZQ.TO,
    where that pass holds none: "hits an EMPTY pool" there, the 3.00
    stranded, and the books read ready (backlog TJ-6086). They read not
    ready, naming margin's row, until the line the warning gives is in."""

    FILES = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n",
             "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                          "SPLIT 2025-02-02 00:00:00 ZZQ.TO ZZR.TO 2\n"}
    LINE = "SPLIT 2025-02-02 00:00:00 ZZQ.TO ZZR.TO 2"
    ACROSS = "hits an EMPTY pool in the gains pass across accounts, the one filed, and in no account's own pass"

    def _said(self, console, root, row):
        from taxjson.lib.readiness import FILED_PASS_FIX
        self.assertIn("[[distributions]] ZZQ.TO 2025-06-30: margin's count leaves out "
                      "cash's rename ZZQ.TO -> ZZR.TO (x2) of 2025-02-02", console)
        self.assertIn("add it to margin's inputs as a .tt line at cash's date and time: "
                      + self.LINE, console)
        # The engine's own message sends the person to that line (TJ-6541).
        self.assertIn("the run's \"margin's count leaves out\" warning gives", console)
        self.assertEqual(_conservation(root), [(f"ZZQ.TO: margin's {row} on 2025-06-30 {self.ACROSS}",
                                                FILED_PASS_FIX)])

    def _with_line(self, dist=DIST):
        files = dict(self.FILES, **{"margin/a.tt": self.FILES["margin/a.tt"] + self.LINE + "\n"})
        return _project(files, dist=dist)

    @rule(R.CA_CORP_12)
    def test_not_ready_until_the_line_is_in(self):
        td, console = _project(self.FILES)
        with td:
            # "30 sh", 3.00, on ZZQ.TO: stranded beside the pool's 402.00
            self.assertEqual(_adjusts(td.name, "margin"), [(3.0, "30 sh")])
            self.assertEqual(_held(td.name, ".blend_gains_wash.json"), [("ZZR.TO", 80.0, 402.0)])
            self._said(console, td.name, "ADJUST of 3.00")
        td, console = self._with_line()
        with td:
            self.assertNotIn("count leaves out", console)
            self.assertEqual(_adjusts(td.name, "margin"), [(6.0, "60 sh")])
            # 400.00 + 6.00 + 2.00: the pool 80 at 408.00
            self.assertEqual(_held(td.name, ".blend_gains_wash.json"), [("ZZR.TO", 80.0, 408.0)])
            self.assertEqual(_readiness(td.name), {"complete": True, "issues": []})

    @rule(R.CA_CORP_12)
    def test_a_return_of_capital_booked_as_a_gain_is_not_ready(self):
        # "30 sh x -0.1", -3.00, on ZZQ.TO: booked as a 3.00 gain on an
        # empty pool (a Schedule 3 row); the books read ready.
        roc = DIST.replace("per_share = 0.10", "per_share = -0.10")
        td, console = _project(self.FILES, dist=roc)
        with td:
            self.assertEqual(_adjusts(td.name, "margin"), [(-3.0, "30 sh")])
            self.assertEqual(_sum(td.name)["totals"]["realized"], 3.0)
            self._said(console, td.name, "return of capital of 3.00")
        td, console = self._with_line(roc)
        with td:
            self.assertEqual(_adjusts(td.name, "margin"), [(-6.0, "60 sh")])
            self.assertEqual(_held(td.name, ".blend_gains_wash.json"), [("ZZR.TO", 80.0, 392.0)])
            self.assertEqual(_sum(td.name)["totals"]["realized"], 0.0)
            self.assertEqual(_readiness(td.name), {"complete": True, "issues": []})

    @rule(R.CA_CORP_12)
    def test_later_rows_on_the_old_ticker(self):
        # margin's export keeps the old ticker after the rename: a purchase
        # on it takes the stranded 3.00 (5 at 53.00), a sale's short in the
        # pass across accounts leaves it aside (-10 at -120.00, TJ-6414; the
        # short itself is backlog TJ-6135's), and a row of 0.03 sits on no
        # holding either.
        for later, dist, row, held in (
                ("BUYSELL 2025-09-02 09:30:00 ZZQ.TO 5 CAD 10 -50 0\n", DIST, "ADJUST of 3.00",
                 [("ZZR.TO", 80.0, 402.0), ("ZZQ.TO", 5.0, 53.0)]),
                ("BUYSELL 2025-09-02 09:30:00 ZZQ.TO -10 CAD 12 120 0\n", DIST, "ADJUST of 3.00",
                 [("ZZR.TO", 80.0, 402.0), ("ZZQ.TO", -10.0, -120.0)]),
                ("", DIST.replace("per_share = 0.10", "per_share = 0.001"), "ADJUST of 0.03",
                 [("ZZR.TO", 80.0, 400.02)])):
            with self.subTest(later=later, dist=dist[-20:]):
                files = dict(self.FILES, **{"margin/a.tt": self.FILES["margin/a.tt"] + later})
                td, console = _project(files, dist=dist)
                with td:
                    self.assertEqual(_held(td.name, ".blend_gains_wash.json"), held)
                    self._said(console, td.name, row)

    @rule(R.CA_CORP_12)
    def test_a_rename_the_pass_applies_after_the_record_date(self):
        # third buys 5 ZZQ.TO on 2025-02-03, between cash's copy of the
        # rename (02-02) and its own (02-05): the pass applies it on 02-05,
        # and on the record date 02-03 it holds every account's ZZQ.TO.
        # Each row is placed: 130 ZZR.TO at 650.00 less 6.50 (backlog
        # TJ-6160: a guard that skipped margin's row read 646.50).
        files = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n",
                 "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                              "SPLIT 2025-02-02 00:00:00 ZZQ.TO ZZR.TO 2\n",
                 "third/t.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 20 CAD 10 -200 0\n"
                               "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 5 CAD 10 -50 0\n"
                               "SPLIT 2025-02-05 00:00:00 ZZQ.TO ZZR.TO 2\n"}
        roc = ('[[distributions]]\nsymbol = "ZZQ.TO"\nrecord_date = 2025-02-03\n'
               'per_share = -0.10\n')
        td, console = _project(files, {"margin": "taxable", "cash": "taxable", "third": "taxable"},
                               dist=roc)
        with td:
            self.assertIn("applied ONCE, on 2025-02-05",
                          Path(td.name, "work", ".blend_gains_wash.json.diag").read_text())
            self.assertEqual([_adjusts(td.name, a) for a in ("margin", "cash", "third")],
                             [[(-3.0, "30 sh")], [(-1.0, "10 sh")], [(-2.5, "25 sh")]])
            self.assertEqual(_held(td.name, ".blend_gains_wash.json"), [("ZZR.TO", 130.0, 643.5)])
            self.assertEqual(_readiness(td.name), {"complete": True, "issues": []})


class TestARowOnlyTheFiledPassCannotPlace(unittest.TestCase):
    """A row the pass across accounts, the one filed, cannot place where the
    account's own pass does: "hits an EMPTY pool" there alone. The books
    read ready, with the wrong figure (backlog TJ-6086); they now read not
    ready, once, naming whose row and what to check."""

    BOX = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n",
           "cash/c.tt": "BUYSELL 2025-01-15 09:30:00 ZZQ.TO -30 CAD 12 360 0\n"}
    HEAD = ("ZZQ.TO: margin's ADJUST of 3.00 on 2025-06-30 hits an EMPTY pool in the gains pass "
            "across accounts, the one filed, and in no account's own pass")

    @rule(R.CA_CORP_12)
    def test_a_sale_in_another_account_emptied_the_pool(self):
        # cash sells 30 it never bought: the pass across accounts sells
        # margin's 30, and margin's row of the count lands on no holding
        # there; margin's own pass holds its 30 and places it.
        from _support.cli_inproc import inproc
        td, _console = _project(self.BOX)
        with td:
            self.assertEqual(_adjusts(td.name, "margin"), [(3.0, "30 sh")])
            said = _conservation(td.name)
            self.assertEqual([d for d, _f in said], [self.HEAD])
            self.assertTrue(said[0][1].startswith("that pass applies a rename, merger or split, "
                                                  "and a sale, to every account's units"), said)
            self.assertIn("count leaves out", said[0][1])
            code, out, err = inproc(td.name, "sum")
            self.assertIn("1 conservation problem in the books", out + err)

    @rule(R.CA_CORP_12)
    def test_a_view_of_another_account_names_whose_row(self):
        # third never held ZZQ.TO; its view reads the pass across accounts
        # (one pool of every account's shares) and names margin's row.
        files = dict(self.BOX, **{"third/t.tt": "BUYSELL 2024-10-01 09:30:00 ZZW.TO 5 CAD 10 -50 0\n"})
        td, _console = _project(files, {"margin": "taxable", "cash": "taxable", "third": "taxable"})
        with td:
            self.assertEqual([d for d, _f in _conservation(td.name, "third")], [self.HEAD])

    @rule(R.CA_CORP_12)
    def test_a_cost_row_between_two_accounts_copies_of_a_rename(self):
        # joint's broker pays a return of capital on ZZQ.TO on 2025-03-12;
        # joint's own copy of the rename is dated 03-14, third's 03-12 and
        # margin's 03-11. The pass applies the rename before the row: a
        # 2.50 gain, the pool 60 at 600.00 where 597.50 (backlog TJ-6136).
        files = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n"
                                "SPLIT 2025-03-11 00:00:00 ZZQ.TO ZZR.TO 1\n",
                 "joint/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 20 CAD 10 -200 0\n"
                               "ADJUST 2025-03-12 00:00:00 ZZQ.TO CAD -2.5 type=roc\n"
                               "SPLIT 2025-03-14 00:00:00 ZZQ.TO ZZR.TO 1\n",
                 "third/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                               "SPLIT 2025-03-12 00:00:00 ZZQ.TO ZZR.TO 1\n"}
        td, _console = _project(files, {"margin": "taxable", "joint": "taxable", "third": "taxable"},
                                dist="")
        with td:
            self.assertEqual(_sum(td.name)["totals"]["realized"], 2.5)
            self.assertEqual([d for d, _f in _conservation(td.name)],
                             ["ZZQ.TO: joint's return of capital of 2.50 on 2025-03-12 hits an EMPTY "
                              "pool in the gains pass across accounts, the one filed, and in no "
                              "account's own pass"])

    @rule(R.CA_CORP_12)
    def test_a_crypto_token_renamed_in_one_export(self):
        files = {"kr/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZC 2 CAD 10 -20 0\n"
                            "ADJUST 2025-06-30 00:00:00 ZZC CAD 3\n",
                 "cb/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZC 1 CAD 10 -10 0\n"
                            "SPLIT 2025-02-02 00:00:00 ZZC ZZD 1\n"}
        td, _console = _project(files, {"kr": "taxable", "cb": "taxable"}, dist="",
                                crypto=("kr", "cb"))
        with td:
            self.assertEqual([d for d, _f in _conservation(td.name)],
                             ["ZZC: kr's ADJUST of 3.00 on 2025-06-30 hits an EMPTY pool in the gains "
                              "pass across accounts, the one filed, and in no account's own pass"])

    @rule(R.CA_CORP_12)
    def test_two_rows_of_one_text(self):
        # third sold out and has a return of capital of 3.00 on 2025-06-30,
        # which its own pass says hits an EMPTY pool; margin's row of the
        # same text is on a ticker cash's rename retired. The pass across
        # accounts says the line twice, the own passes once: margin's is
        # the one left, a 3.00 gain (it read ready, the line being one an
        # own pass says).
        files = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n"
                                "ADJUST 2025-06-30 00:00:00 ZZQ.TO CAD -3 type=roc\n",
                 "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                              "SPLIT 2025-02-02 00:00:00 ZZQ.TO ZZR.TO 2\n",
                 "third/t.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n"
                               "BUYSELL 2025-01-15 09:30:00 ZZQ.TO -30 CAD 12 360 0\n"
                               "ADJUST 2025-06-30 00:00:00 ZZQ.TO CAD -3 type=roc\n"}
        td, _console = _project(files, {"margin": "taxable", "cash": "taxable", "third": "taxable"},
                                dist="")
        with td:
            self.assertEqual([d for d, _f in _conservation(td.name)],
                             ["ZZQ.TO: margin's return of capital of 3.00 on 2025-06-30 hits an "
                              "EMPTY pool in the gains pass across accounts, the one filed, and in "
                              "no account's own pass"])

    @rule(R.CA_CORP_12)
    def test_one_problem_counted_once(self):
        # Each account sells out, then has a cost row: each own pass strands
        # its row (3.00, 2.00), and the pass across accounts their sum: two
        # problems, the own passes' (it said three).
        from _support.cli_inproc import inproc
        files = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n"
                                "BUYSELL 2025-03-03 09:30:00 ZZQ.TO -30 CAD 12 360 0\n"
                                "ADJUST 2025-06-30 00:00:00 ZZQ.TO CAD 3\n",
                 "cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                              "BUYSELL 2025-03-04 09:30:00 ZZQ.TO -10 CAD 12 120 0\n"
                              "ADJUST 2025-06-30 00:00:00 ZZQ.TO CAD 2\n"}
        td, _console = _project(files, dist="")
        with td:
            self.assertEqual(sorted(d.split(" — ")[0] for d, _f in _conservation(td.name)),
                             ["ZZQ.TO pool is EMPTY but carries 2.00 of stranded basis",
                              "ZZQ.TO pool is EMPTY but carries 3.00 of stranded basis"])
            code, out, err = inproc(td.name, "sum")
            self.assertIn("2 conservation problems in the books", out + err)


class TestTheLineToAddCarriesTheRatioWhole(unittest.TestCase):
    """cash bought 12 ZZQ.TO and sold them after margin's split of
    1.166666667, which cash's export lacks: the pass across accounts holds
    cash's other 2, its own rows none, so no row, and the line to add. That
    line gave the ratio as 1.16667 (`:g`); added, it was more than the split
    dedupe's tolerance from margin's copy, so the two copies were two
    splits: the pool held 12.50007 where 9 (backlog TJ-6107)."""

    FILES = {"cash/c.tt": "BUYSELL 2025-01-07 10:00:00 ZZQ.TO 12 CAD 10 -120 0\n"
                          "BUYSELL 2025-03-04 10:00:00 ZZQ.TO -12 CAD 10 120 0\n",
             "margin/a.tt": "BUYSELL 2025-01-08 10:00:00 ZZQ.TO 6 CAD 10 -60 0\n"
                            "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 1.166666667\n"}
    LINE = "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 1.166666667"

    @rule(R.CA_CORP_12)
    def test_added_it_is_the_same_split(self):
        import re
        td, console = _project(self.FILES)
        with td:
            self.assertEqual(_adjusts(td.name, "cash"), [])
            said = re.search(r"add it to cash's inputs as a \.tt line at margin's date and time: "
                             r"(SPLIT \S+ \S+ \S+ \S+ \S+)", console)
            self.assertIsNotNone(said, console[-2000:])
        files = dict(self.FILES, **{"cash/c.tt": self.FILES["cash/c.tt"] + said.group(1) + "\n"})
        td, console = _project(files)
        with td:
            # 2 of cash's and 7 of margin's (12 x 1.166666667 - 12, 6 x 1.166666667):
            # 180.00 less the 12 sold of 21, 0.90 added (it held 12.50007)
            self.assertEqual(_held(td.name, ".blend_gains_wash.json"), [("ZZQ.TO", 9.0, 78.04)])
            self.assertEqual(_adjusts(td.name, "cash"), [(0.2, "2 sh")])
            self.assertEqual(_adjusts(td.name, "margin"), [(0.7, "7 sh")])
            self.assertNotIn("count leaves out", console)
            self.assertEqual(_readiness(td.name), {"complete": True, "issues": []})
        self.assertEqual(said.group(1), self.LINE)
        self.assertIn("cash's count leaves out margin's x1.166666667 split of 2025-02-03", said.string)

    def test_every_ratio_reads_back_as_itself(self):
        from taxjson.lib.tt_format import parse_tt_line
        from taxjson.lib.tt_format import size_text as ratio_text
        for ratio in (2.0, 0.5, 1.166666667, 1 / 3, 44 / 42, 1 / 3000000, 1234567.0, 1.05):
            with self.subTest(ratio=ratio):
                text = ratio_text(ratio)
                self.assertNotIn("e", text.lower())
                row = parse_tt_line(f"SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO {text}", "cash")
                self.assertEqual(row["quantity"], ratio)
        self.assertEqual([ratio_text(r) for r in (2.0, 0.5, 1.166666667)], ["2", "0.5", "1.166666667"])


class TestAnAccountThatSoldMoreThanItsUnsplitCount(unittest.TestCase):
    """cash bought 10 ZZQ.TO and sold 15 after margin's 2:1 split, which
    cash's export lacks: the pass across accounts holds cash's other 5; its
    own pass, which reads its books alone, holds a short of 5, and a row
    there took a short pool with no conservation line. No row: the warning
    and the line to add; with that line, "5 sh" (backlog TJ-6058)."""

    FILES = {"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 40 CAD 10 -400 0\n"
                            "SPLIT 2025-02-05 20:25:00 ZZQ.TO ZZQ.TO 2\n"}
    CASH = ("BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n",
            "BUYSELL 2025-03-03 09:30:00 ZZQ.TO -15 CAD 6 90 0\n")
    LINE = "SPLIT 2025-02-05 20:25:00 ZZQ.TO ZZQ.TO 2"

    @rule(R.CA_CORP_12)
    def test_no_row_on_the_short(self):
        td, console = _project(dict(self.FILES, **{"cash/c.tt": "".join(self.CASH)}))
        with td:
            self.assertEqual(_adjusts(td.name, "cash"), [])
            self.assertIn("[[distributions]] ZZQ.TO 2025-06-30: cash's count leaves out margin's "
                          "x2 split of 2025-02-05", console)
            self.assertIn("add it to cash's inputs as a .tt line at margin's date and time: "
                          + self.LINE, console)
            # 80 of margin's and cash's 5: 500.00 less the 15 sold of 100, margin's 8.00
            self.assertEqual(_held(td.name, ".blend_gains_wash.json"), [("ZZQ.TO", 85.0, 433.0)])
            self.assertEqual(_readiness(td.name), {"complete": True, "issues": []})
        td, console = _project(dict(self.FILES, **{
            "cash/c.tt": self.CASH[0] + self.LINE + "\n" + self.CASH[1]}))
        with td:
            self.assertEqual(_adjusts(td.name, "cash"), [(0.5, "5 sh")])
            self.assertNotIn("count leaves out", console)
            self.assertEqual(_readiness(td.name), {"complete": True, "issues": []})


class TestASplitAtThreeTimesOfOneDay(unittest.TestCase):
    """One split booked on 2025-02-03 at 00:00 (cash, the copy kept), 12:00
    (third) and 20:25 (margin); third bought 6 at 09:30 and margin 6 at
    15:00, each settling 2025-02-05. Each trade is read at its own
    account's copy's time (CA-CORP-12; the settle lag, CA-DATE-14): both
    before the split, 12 units each, and nothing is read otherwise (the
    books took both after the kept copy's 00:00, 6 units each, and the block
    said so: backlog TJ-6082). An account with no copy of its own reads the
    kept copy's time: the block names, for its trade, the purchase or the
    sale the books do not take."""

    @rule(R.CA_CORP_12, R.CA_DATE_14)
    def test_the_units_the_books_do_not_hold(self):
        files = {"cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                              "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n",
                 "third/t.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                               "BUYSELL 2025-02-03 09:30:00 ZZQ.TO 6 CAD 6 -36 0 settled=2025-02-05\n"
                               "SPLIT 2025-02-03 12:00:00 ZZQ.TO ZZQ.TO 2\n",
                 "margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                                "BUYSELL 2025-02-03 15:00:00 ZZQ.TO 6 CAD 6 -36 0 settled=2025-02-05\n"
                                "SPLIT 2025-02-03 20:25:00 ZZQ.TO ZZQ.TO 2\n"}
        td, console = _project(files, {"cash": "taxable", "margin": "taxable", "third": "taxable"},
                               dist="")
        with td:
            self.assertNotIn("is booked on 2025-02-03", console)
            # 24 + 36 + 36 (it was 24 + 30 + 30)
            self.assertEqual(_held(td.name, ".blend_gains_wash.json"), [("ZZQ.TO", 96.0, 432.0)])

    @rule(R.CA_CORP_12, R.CA_DATE_14)
    def test_a_sale(self):
        # third, with no copy of its own, sells 6 at 15:00 on the split's day,
        # settling 2025-02-05: the books (cash's 00:00 kept) take 6 units sold,
        # margin's 20:25 copy 12. A statement holds no units of a sale: the
        # block names the sale.
        files = {"cash/c.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 12 CAD 10 -120 0\n"
                              "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n",
                 "margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 20 CAD 10 -200 0\n"
                                "SPLIT 2025-02-03 20:25:00 ZZQ.TO ZZQ.TO 2\n",
                 "third/t.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 10 CAD 10 -100 0\n"
                               "BUYSELL 2025-02-03 15:00:00 ZZQ.TO -6 CAD 12 72 0 settled=2025-02-05\n"}
        td, console = _project(files, {"cash": "taxable", "margin": "taxable", "third": "taxable"},
                               dist="")
        with td:
            self.assertIn("third's trade of 6 executed 2025-02-03 15:00:00, settling 2025-02-05, "
                          "read at the kept copy's time: it has none: after it at 00:00:00 "
                          "(6 units), before it at 20:25:00 (12 units)", console)
            self.assertIn("Where a statement reads third's sale of 15:00:00 as 12 units, the books "
                          "do not: a copy of the split in third's books, at its broker's time (a "
                          ".tt SPLIT line), decides its trades.", console)
            # 24 + 40 + 20 less the 6 sold
            self.assertEqual(_held(td.name, ".blend_gains_wash.json"), [("ZZQ.TO", 78.0, 390.0)])


if __name__ == "__main__":
    unittest.main()
