"""TJ-5621: the T5 box 18 capital-gains dividends [[capital_gains_dividends]]
names come from one split (lib/cg_dividends.box18_split), so divs-sum, the
estimate, carryover (and close-year) and slip-audit give one figure, and an
account without an entry keeps its dividends. A missing base book stops
carryover with exit 2: it left the box 18 out of the year's net without a
word (tax-logic CA-INC-06).

TJ-5674: that split is the run's (work/box18.json): every view reads it,
none splits the entries again; a missing or stale one is stale books, as
each command's entry of the stale-books table treats them. The .sum, `tjs
sum`, the estimate and close-year's lock say one figure for an entry shared
over two accounts.

TJ-5722: the views that warn on those books and go on without a box 18 part
(divs-sum, plot-tax, slip-audit) say so in their --json: `box18_split`,
{"applied": false, "why": "missing" | "stale" | "unreadable" | "no_entries"},
one shape written by one helper (cg_dividends `split_applied`); {"applied":
true, "why": null} when they took the run's split.

TJ-5651: `tjs run` writes the split (work/box18.json) once every account's
books are built; each account's .sum keeps the broker's gross dividend and
says how much of it is box 18, and `tjs sum` shows it in a CG-DIV column out
of DIVIDEND (the two add to the gross), its --json under
`capital_gains_dividends`. Without an entry nothing of it is there.

A run that builds only some accounts' books (TJ-5651's review): one that
defers an account at corp-action elections applies no entry, says so, and
ends at the elections (exit 3); `tjs run --account` leaves out an entry
reaching an account with no books, naming it. Neither records a full run.
Its split records what it left out, and that it is an `--account` run's
(`left_out`, `elections_pending`, `account_run`; a full run's has none of
the keys), and is no full run's split to any reader: after a `tjs run
--account` that left an entry out the three views say {"applied": false,
"why": "partial"} and show no box 18 part, where they said the split was
applied over dividends it left whole (TJ-5722's review); after a run
stopped at elections they say "stale", as before (that run did not finish).
Every `--account` run's split is such a one, whether or not it left an
entry out: after `tjs run --account margin` and then `tjs run --account
cash` the second run's split left nothing out and read as a whole one
(margin 60.00), beside margin's .sum, which kept the first run's 40.00
(its second review). The lock's reader refuses such a split too
(filed_locks `box18_of_run`).

All data is synthetic (made-up tickers and account numbers).
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import _paths
from taxjson.lib import cg_dividends as CGD
from tax_rules import rule
from tax_rules.dual import cli
from taxjson.rules import ids as R

_QT = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,"
       "Price,Gross Amount,Commission,Net Amount,Currency,Account #,"
       "Activity Type,Account Type\n")
_DESC = "ZZS SPLIT CORP CL A"


def _trade(day, action, qty, price, acct):
    gross = -qty * price if action == "Buy" else qty * price
    return (f"2025-{day} 09:30:00 AM,2025-{day} 12:00:00 AM,{action},ZZS.TO,"
            f"{_DESC} WE ACTED AS AGENT,{qty if action == 'Buy' else -qty},"
            f"{price:.2f},{gross:.2f},0.00,{gross:.2f},CAD,{acct},Trades,"
            f"Individual margin")


def _div(day, amount, acct):
    return (f"2025-{day} 12:00:00 AM,2025-{day} 12:00:00 AM,DIV,ZZS.TO,"
            f"{_DESC} DIV ON 1000 SHS,0,0.00,0.00,0.00,{amount:.2f},CAD,"
            f"{acct},Dividends,Individual margin")


# Made-up account numbers (two digits only: the PII check's synthetic form).
_ACCTS = {"margin": "99900099", "cash": "99909900"}
_ROWS = {
    "margin": [_trade("01-03", "Buy", 1000, 10.0, _ACCTS["margin"]),
               _div("03-10", 100.0, _ACCTS["margin"]),
               _div("04-10", 100.0, _ACCTS["margin"]),
               _trade("06-02", "Sell", 1000, 11.0, _ACCTS["margin"])],
    "cash": [_trade("01-06", "Buy", 500, 10.0, _ACCTS["cash"]),
             _div("03-10", 50.0, _ACCTS["cash"])],
    # One 100.00 dividend each, bbb's a day after the others' (TJ-5993).
    "aaa": [_div("05-12", 100.0, "90099900")],
    "bbb": [_div("05-13", 100.0, "99099009")],
    "ccc": [_div("05-12", 100.0, "90909099")],
    "ddd": [_div("05-12", 100.0, "99990009")],
    # Twelve monthly dividends each, 40.00 and 35.00 (TJ-5993's review),
    # in CAD and in USD.
    "mon": [_div(f"{m:02d}-15", 40.0, "90990099") for m in range(1, 13)],
    "nth": [_div(f"{m:02d}-15", 35.0, "99009090") for m in range(1, 13)],
    "usa": [_div(f"{m:02d}-15", 40.0, "90990990").replace(",ZZS.TO,", ",ZZU,")
            .replace(",CAD,", ",USD,") for m in range(1, 13)],
    "usb": [_div(f"{m:02d}-15", 35.0, "99090909").replace(",ZZS.TO,", ",ZZU,")
            .replace(",CAD,", ",USD,") for m in range(1, 13)],
}
# All of margin's Mar-10 payment and 40.00 of its Apr-10 one: 140.00 of
# box 18 in margin; cash's 50.00 (same security, same day) stays a dividend.
_ENTRIES = ('\n[[capital_gains_dividends]]\naccount = "margin"\n'
            'amount  = "all"\ndate    = 2025-03-10\nsymbol  = "ZZS.TO"\n'
            '\n[[capital_gains_dividends]]\naccount = "margin"\n'
            'amount  = 40.00\ndate    = 2025-04-10\nsymbol  = "ZZS.TO"\n')


def _project(root, accounts, entries=_ENTRIES):
    """A Questrade project of `accounts` (taxable), taxjson.toml naming
    `entries` before the run: the run splits them into each account's .sum
    and report (TJ-5651)."""
    _project_files(root, accounts, entries)
    r = cli(root, "run", "--no-input")
    assert r.returncode == 0, r.stderr[-2000:]
    (root.parent / f"{root.name}.run.out").write_text(r.stdout)
    return root


def _project_files(root, accounts, entries=_ENTRIES):
    """`_project`'s files, not run."""
    for acct in accounts:
        (root / "inputs" / acct).mkdir(parents=True)
        (root / "inputs" / acct / "questrade.csv").write_text(
            _QT + "\n".join(_ROWS[acct]) + "\n")
    (root / "taxjson.toml").write_text(
        '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
        'source_currencies = []\nprovince = "ON"\n'
        + "".join(f'[accounts.{a}]\ntype = "taxable"\n' for a in accounts)
        + entries)
    return root


def _json(root, *args):
    r = cli(root, *args, "--json")
    assert r.returncode == 0, (args, r.stderr[-2000:])
    return json.loads(r.stdout)


class TestOneFigureEverywhere(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project(Path(cls._td.name) / "two", ("margin", "cash"))

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_divs_sum_estimate_carryover_and_slip_audit_agree(self):
        d = _json(self.root, "divs-sum")
        self.assertEqual(d["capital_gains_dividends"]["totals"],
                         {"CAD": 140.0})
        self.assertEqual(d["capital_gains_dividends"]["totals_taxable"],
                         {"CAD": 140.0})
        # margin's 200 less 140, and cash's 50 untouched.
        self.assertEqual(d["totals"], {"CAD": 110.0})
        self.assertEqual(_json(self.root, "divs-sum", "2025", "margin")[
            "totals"], {"CAD": 60.0})
        self.assertEqual(_json(self.root, "divs-sum", "2025", "cash")[
            "totals"], {"CAD": 50.0})

        e = _json(self.root, "estimate")["estimate"]
        self.assertAlmostEqual(e["capital_gains_dividends"], 140.0)

        rows = {r["year"]: r for r in _json(self.root, "carryover")["rows"]}
        self.assertAlmostEqual(rows[2025]["slip_gains"], 140.0)

        from taxjson.lib import slip_audit
        from taxjson.pipeline.config import load_config
        cfg = load_config(self.root)
        books, problems = slip_audit.load_books(self.root, cfg, 2025,
                                                ["margin", "cash"])
        self.assertEqual(problems, [])
        by_acct = {}
        for b in books:
            by_acct[b.account] = by_acct.get(b.account, 0.0) + b.cg_part
        self.assertAlmostEqual(by_acct["margin"], 140.0)
        self.assertAlmostEqual(by_acct["cash"], 0.0)

    @rule(R.CA_INC_06)
    def test_each_view_says_it_took_the_runs_split(self):
        # TJ-5722: the same key, the same shape, in each view's document.
        for args in (("divs-sum",), ("plot-tax",), ("slip-audit",)):
            with self.subTest(args=args):
                r = cli(self.root, *args, "--json")
                self.assertEqual(json.loads(r.stdout)[CGD.SPLIT_KEY],
                                 {"applied": True, "why": None}, r.stderr[-2000:])

    @rule(R.CA_INC_06)
    def test_the_split_by_account_year_and_currency(self):
        from taxjson.lib.income_dating import IncomeRules
        from taxjson.pipeline.config import load_config
        from taxjson.project.settings import settings_of
        cfg = load_config(self.root)
        work = self.root / "work"
        natives = {a: json.loads((work / f"{a}_raw.json").read_text())[
            "transactions"] for a in ("margin", "cash")}
        rules = IncomeRules.from_settings(settings_of(cfg))
        for base in (None, work):
            with self.subTest(base_books=base):
                s = CGD.box18_split(cfg, natives, date_of=rules.income_date,
                                    base_books=base)
                # Only margin's rows are named; cash has none.
                self.assertEqual({a for a, _i in s.rows}, {"margin"})
                self.assertEqual(sorted(round(r.box18, 2)
                                        for r in s.rows.values()),
                                 [40.0, 100.0])
                self.assertEqual(s.by_year(), {2025: 140.0})
                self.assertEqual(len(s.of_year(2025)), 2)
                self.assertEqual(s.of_year(2024), [])
        only_cash = CGD.box18_split(cfg, natives, date_of=rules.income_date,
                                    accounts=["cash"], base_books=work)
        self.assertEqual(only_cash.rows, {})
        no_table = {k: v for k, v in cfg.items()
                    if k != "capital_gains_dividends"}
        self.assertIsNone(CGD.box18_split(no_table, natives,
                                          date_of=rules.income_date))


class TestMissingBaseBook(unittest.TestCase):
    """The base book of an account with a named row: carryover stops (exit
    2), as on any missing base book (TJ-5617), where it skipped the
    account's box 18 without a word. The box 18 readers take the run's
    split (work/box18.json), never the books (TJ-5674): with the book gone
    they still give the run's figure. The estimate and close-year stop
    before, on books older than the last full run."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.two = _project(Path(cls._td.name) / "two", ("margin", "cash"))

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def _without(self, acct):
        copy = Path(self._td.name) / f"no-{acct}-{self.id().split('.')[-1]}"
        shutil.copytree(self.two, copy)
        (copy / "work" / f"{acct}_base.json").unlink()
        return copy

    @rule(R.CA_INC_06)
    def test_carryover_stops_naming_the_book(self):
        r = cli(self._without("margin"), "carryover")
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr[-2000:])
        text = " ".join(r.stderr.split())
        self.assertIn("no base file for taxable account(s) margin in work/", text)
        self.assertIn("`tjs run`", text)

    @rule(R.CA_INC_06)
    def test_estimate_and_close_year_stop_too(self):
        root = self._without("margin")
        for args in (("estimate",), ("close-year", "--yes")):
            with self.subTest(args=args):
                r = cli(root, *args)
                self.assertEqual(r.returncode, 1, r.stderr[-2000:])
                self.assertIn("`tjs run`", r.stderr)
        self.assertFalse((root / "filed").exists())

    @rule(R.CA_INC_06)
    def test_their_box18_readers_take_the_runs_split(self):
        from taxjson.cli import common as cli_common
        from taxjson.cli import estimate_inputs as cli_estimate_inputs
        from taxjson.cli import carry_ledger
        root = self._without("margin")
        est = {"div_ca": 200.0, "div_foreign": 0.0}
        cli_estimate_inputs._box18_into_estimate(
            root, est, ["margin", "cash"], 2025, {},
            split=cli_common._box18_split(root, refuse=False))
        self.assertAlmostEqual(est["cg_div"], 140.0)
        self.assertAlmostEqual(est["div_ca"], 60.0)
        self.assertEqual(carry_ledger._box18_by_year(root, ["margin", "cash"], refuse=True), {2025: 140.0})
        self.assertEqual(carry_ledger._box18_by_year(root, ["cash"], refuse=True), {})

    @rule(R.CA_INC_06)
    def test_a_book_with_no_named_row_is_not_asked_for(self):
        """Not by the box 18 reader. carryover stops on it all the same, exit
        2, as on any missing base book (owner's ruling, TJ-5617; it printed
        the ledger with a warning at exit 0)."""
        from taxjson.cli import carry_ledger
        root = self._without("cash")
        self.assertAlmostEqual(
            carry_ledger._box18_by_year(root, ["margin", "cash"], refuse=True)[2025], 140.0)
        r = cli(root, "carryover")
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr[-2000:])
        self.assertNotIn("is missing", r.stderr)
        self.assertIn("no base file for taxable account(s) cash in work/",
                      " ".join(r.stderr.split()))


# Of the run's .sum: the lines under a row (a ticker's, the TOTAL's, the
# SUBTOTAL's) saying how much of its dividend is box 18.
_OF_WHICH = "  of which T5 box 18"


def _box18_lines(text):
    return [ln for ln in text.splitlines() if ln.startswith(_OF_WHICH)]


def _rows(doc):
    return {r["account"]: r for r in doc["accounts"]}


def _words(r):
    """A command's stdout as one line of words: its sentences however the
    width (TAXJSON_WIDTH, or 120 piped) wraps them."""
    return " ".join(r.stdout.split())


class TestTheSummariesSayBox18(unittest.TestCase):
    """margin names 140.00 of its 200.00 of ZZS.TO dividends; cash names
    none of its 50.00."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project(Path(cls._td.name) / "two", ("margin", "cash"))

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def _sum_file(self, acct):
        return (self.root / "reports" / f"{acct}.sum").read_text()

    @rule(R.CA_INC_06)
    def test_the_sum_file_keeps_the_gross_and_says_box18(self):
        lines = self._sum_file("margin").splitlines()
        # Under ZZS.TO and the TOTAL in the ticker table, under ZZS.TO and
        # the SUBTOTAL in the income summary: each figure under the column
        # of the dividend it is part of (DIVIDEND, GROSS DIV).
        for header, col in (("SYMBOL ", "DIVIDEND"), ("SYMBOL ", "GROSS DIV")):
            h = next(n for n, ln in enumerate(lines)
                     if ln.startswith(header) and col in ln)
            end = lines[h].index(col) + len(col)
            got = [ln for ln in lines[h:h + 12] if ln.startswith(_OF_WHICH)][:2]
            self.assertEqual(len(got), 2, (col, lines[h:h + 12]))
            for ln in got:
                self.assertEqual(ln.split()[-1], "140.00")
                self.assertEqual(len(ln.rstrip()), end, ln)
            row = next(ln for ln in lines[h:] if ln.startswith("ZZS.TO "))
            self.assertIn("200.00", row.split())
        self.assertEqual(len(_box18_lines("\n".join(lines))), 4)
        text = "\n".join(lines)
        self.assertRegex(text, r"TOTAL DIVIDENDS / STAKING: +200\.00 CAD\n"
                               r"  \(OF WHICH T5 BOX 18\): +140\.00 CAD\n"
                               r"  \(capital-gains dividends .*line 17400")
        self.assertIn("(of which T5 box 18: capital-gains dividends, Schedule 3 "
                      "line 17400", text)
        cash = self._sum_file("cash")
        self.assertNotIn("box 18", cash.lower())

    @rule(R.CA_INC_06)
    def test_the_report_model_carries_it(self):
        rep = json.loads((self.root / "work" / "margin_report.json").read_text())
        for part in ("gains", "income"):
            with self.subTest(part=part):
                st = rep[part]["ticker_stats"]["ZZS.TO"]["CAD"]
                self.assertAlmostEqual(st["div"], 200.0)
                self.assertAlmostEqual(st["box18"], 140.0)
        cash = json.loads((self.root / "work" / "cash_report.json").read_text())
        self.assertNotIn("box18", cash["gains"]["ticker_stats"]["ZZS.TO"]["CAD"])

    @rule(R.CA_INC_06)
    def test_tjs_sum_takes_box18_out_of_dividend(self):
        doc = _json(self.root, "sum")
        rows = _rows(doc)
        gross = {"margin": 200.0, "cash": 50.0}
        for acct, cg in (("margin", 140.0), ("cash", 0.0)):
            with self.subTest(account=acct):
                r = rows[acct]
                self.assertEqual(r["capital_gains_dividends"], cg)
                self.assertEqual(r["dividend"], gross[acct] - cg)
                self.assertAlmostEqual(r["dividend"] + r["capital_gains_dividends"],
                                       gross[acct])
                # TOTAL keeps the gross: REALIZED + DIVIDEND + CG-DIV + PIL.
                self.assertAlmostEqual(r["total"], r["realized"] + gross[acct] + r["pil"])
        for part in (doc["totals"], doc["subtotals"]["taxable"]):
            self.assertEqual(part["capital_gains_dividends"], 140.0)
            self.assertEqual(part["dividend"], 110.0)
        r = cli(self.root, "sum")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        lines = r.stdout.splitlines()
        head = next(ln for ln in lines if ln.startswith("ACCOUNT "))
        self.assertEqual(head.split()[4:7], ["DIVIDEND", "CG-DIV", "PIL"])
        margin = next(ln for ln in lines if ln.startswith("margin "))
        self.assertEqual(margin.split()[4:6], ["60.00", "140.00"])
        self.assertIn("TOTAL = REALIZED + DIVIDEND + CG-DIV + PIL", _words(r))
        self.assertIn("CG-DIV: the T5 box 18 capital-gains dividends", _words(r))

    @rule(R.CA_INC_06)
    def test_the_footer_says_where_box18_is(self):
        r = cli(self.root, "sum")
        self.assertIn("Not in the rows: T3/T5 slip capital gains (lines 17600, "
                      "17400), the named T5 box 18 ones in CG-DIV.", _words(r))
        d = _words(cli(self.root, "sum", "--details"))
        self.assertIn("[[capital_gains_dividends]] names are the account tables' "
                      "CG-DIV (140.00 in the taxable accounts), out of DIVIDEND", d)
        self.assertNotIn("(the books carry those distributions as dividends)", d)

    @rule(R.CA_INC_06)
    def test_divs_sum_estimate_sum_and_the_sum_file_agree(self):
        self.assertEqual(_json(self.root, "divs-sum")["capital_gains_dividends"][
            "totals"], {"CAD": 140.0})
        doc = _json(self.root, "sum", "--other-income", "0")
        self.assertEqual(doc["totals"]["capital_gains_dividends"], 140.0)
        e = doc["estimate"]
        self.assertAlmostEqual(e["capital_gains_dividends"], 140.0)
        self.assertAlmostEqual(_json(self.root, "estimate")["estimate"][
            "capital_gains_dividends"], 140.0)
        # Box 18 taken out of the dividends once: the 250.00 of dividends
        # less 140.00, grossed up 38% (not the 0 of a second subtraction).
        self.assertAlmostEqual(e["grossed_eligible"], 110.0 * 1.38)
        self.assertIn("(OF WHICH T5 BOX 18):                140.00 CAD",
                      self._sum_file("margin"))

    def test_the_tools_refuse_a_damaged_split(self):
        from taxjson.lib.dispatch import python_module_argv
        bad = Path(self._td.name) / "bad" / "box18.json"
        bad.parent.mkdir()
        bad.write_text('{"rows": [{"account": "margin"}]}')
        env = dict(os.environ, PYTHONPATH=str(_paths.SRC))
        gains = str(self.root / "work" / "margin_gains.json")
        for tool in ("taxjson.bin.taxjson_sum_gains", "taxjson.bin.taxjson_sum_income"):
            with self.subTest(tool=tool):
                r = subprocess.run(python_module_argv(tool, [
                    "--box18", str(bad), "--account", "margin", gains]),
                    capture_output=True, text=True, env=env,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("box18.json: row 0 is not a box 18 row", r.stderr)
                r = subprocess.run(python_module_argv(tool, [
                    "--box18", str(bad), gains]), capture_output=True, text=True,
                    env=env, stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("--box18 and --account go together", r.stderr)


class TestAnEntryAcrossAccounts(unittest.TestCase):
    """An amount with no account is shared over the matching dividends of
    every taxable account: 60.00 of the 150.00 paid on 2025-03-10, 40.00 of
    margin's 100.00 and 20.00 of cash's 50.00. Each account's .sum shows its
    own rows' part, whichever account the run builds last."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project(
            Path(cls._td.name) / "two", ("margin", "cash"),
            entries='\n[[capital_gains_dividends]]\namount = 60.00\n'
                    'date   = 2025-03-10\nsymbol = "ZZS.TO"\n')

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_each_account_shows_its_share(self):
        split = CGD.read_split(self.root / "work" / CGD.SPLIT_FILE)
        self.assertEqual({a: round(r.box18, 2) for (a, _i), r in split.rows.items()},
                         {"margin": 40.0, "cash": 20.0})
        for acct, part in (("margin", "40.00"), ("cash", "20.00")):
            with self.subTest(account=acct):
                text = (self.root / "reports" / f"{acct}.sum").read_text()
                self.assertEqual([ln.split()[-1] for ln in _box18_lines(text)],
                                 [part] * 4)
        rows = _rows(_json(self.root, "sum"))
        self.assertEqual((rows["margin"]["dividend"],
                          rows["margin"]["capital_gains_dividends"]), (160.0, 40.0))
        self.assertEqual((rows["cash"]["dividend"],
                          rows["cash"]["capital_gains_dividends"]), (30.0, 20.0))
        self.assertAlmostEqual(_json(self.root, "estimate")["estimate"][
            "capital_gains_dividends"], 60.0)

    @rule(R.CA_INC_06)
    def test_a_run_of_one_account_reads_the_others_books(self):
        # --account cash: margin's books are the last run's; the share is
        # still cash's 20.00 of the 60.00, never all of it.
        copy = Path(self._td.name) / "one"
        shutil.copytree(self.root, copy)
        r = cli(copy, "run", "--no-input", "--account", "cash")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        text = (copy / "reports" / "cash.sum").read_text()
        self.assertEqual([ln.split()[-1] for ln in _box18_lines(text)], ["20.00"] * 4)


class TestTheFourOutputsOfASharedEntry(unittest.TestCase):
    """TJ-5674: one figure for box 18. The entry of TestAnEntryAcrossAccounts
    (60.00 shared over margin's and cash's 2025-03-10 dividends) as each
    output that carries it says it: each account's .sum, `tjs sum --json`,
    the estimate and close-year's lock. Every one reads the run's split
    (work/box18.json); none splits the entries again."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project(
            Path(cls._td.name) / "two", ("margin", "cash"),
            entries='\n[[capital_gains_dividends]]\namount = 60.00\n'
                    'date   = 2025-03-10\nsymbol = "ZZS.TO"\n')

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_the_sum_file_sum_estimate_and_lock_say_one_figure(self):
        split = CGD.read_split(self.root / "work" / CGD.SPLIT_FILE).by_account(2025)
        want = {a: round(v, 2) for a, v in split.items()}
        self.assertEqual(want, {"margin": 40.0, "cash": 20.0})
        sums = {a: {float(ln.split()[-1]) for ln in _box18_lines(
            (self.root / "reports" / f"{a}.sum").read_text())} for a in want}
        tjs_sum = {a: r["capital_gains_dividends"]
                   for a, r in _rows(_json(self.root, "sum")).items()}
        estimate = _json(self.root, "estimate")["estimate"]["capital_gains_dividends"]
        lockable = Path(self._td.name) / "lock"
        shutil.copytree(self.root, lockable)
        r = cli(lockable, "close-year", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        lock = json.loads((lockable / "filed" / "2025.json").read_text())
        locked = {a: v["capital_gains_dividends"] for a, v in lock["accounts"].items()}
        self.assertEqual(sums, {a: {v} for a, v in want.items()})
        self.assertEqual(tjs_sum, want)
        self.assertEqual(locked, want)
        self.assertAlmostEqual(estimate, sum(want.values()))


class TestAnOddCentOfASharedEntry(unittest.TestCase):
    """TJ-5993 (the owner's ruling): an entry's amount is shared over its
    rows in whole cents, once, at the split (the largest remainders take
    the cents left; between equal ones the earliest date, then the account
    name, then the row id) and stored so: every view adds whole cents to
    the entry's amount. Each row's share was kept unrounded (12.505) and
    `tjs sum` rounded it per account, so 25.01 shared by two accounts read
    12.50 + 12.50 = 25.00 in its table, its return note and each .sum,
    25.01 in divs-sum, carryover and the estimate; 25.00 over three read
    8.33 x 3 = 24.99."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.views = {}
        for accounts, amount in ((("aaa", "bbb"), "25.01"), (("bbb", "ccc"), "25.01"),
                                 (("aaa", "ccc", "ddd"), "25.00")):
            root = _project(
                Path(cls._td.name) / "-".join(accounts), accounts,
                entries=f'\n[[capital_gains_dividends]]\namount = {amount}\n'
                        'year   = 2025\nsymbol = "ZZS.TO"\n')
            cls.views[accounts] = cls._views(root, accounts)

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @staticmethod
    def _views(root, accounts):
        """{view: its box 18 figures} of the project at ROOT."""
        k = "capital_gains_dividends"
        tjs_sum, estimate, divs = (_json(root, v) for v in ("sum", "estimate", "divs-sum"))
        return {
            "rows": {a: (r["dividend"], r[k]) for a, r in _rows(tjs_sum).items()},
            "sum": (tjs_sum["totals"][k], tjs_sum["totals"]["dividend"]),
            "estimate": (estimate["totals"][k], estimate["estimate"][k]),
            "carryover": _json(root, "carryover")["rows"][0]["slip_gains"],
            "divs-sum": (divs[k]["totals"]["CAD"], divs["totals"]["CAD"]),
            ".sum": {a: {ln.split()[-1] for ln in _box18_lines(
                (root / "reports" / f"{a}.sum").read_text())} for a in accounts}}

    @rule(R.CA_INC_06)
    def test_two_accounts_share_25_01(self):
        self.assertEqual(self.views[("aaa", "bbb")], {
            "rows": {"aaa": (87.49, 12.51), "bbb": (87.5, 12.5)},
            "sum": (25.01, 174.99), "estimate": (25.01, 25.01), "carryover": 25.01,
            "divs-sum": (25.01, 174.99), ".sum": {"aaa": {"12.51"}, "bbb": {"12.50"}}})

    @rule(R.CA_INC_06)
    def test_equal_remainders_the_earlier_dividend_takes_the_cent(self):
        # ccc's dividend (May 12) is a day before bbb's: it takes the cent,
        # whatever the accounts' names.
        got = self.views[("bbb", "ccc")]
        self.assertEqual(got["rows"], {"bbb": (87.5, 12.5), "ccc": (87.49, 12.51)})
        self.assertEqual((got["sum"], got[".sum"]),
                         ((25.01, 174.99), {"bbb": {"12.50"}, "ccc": {"12.51"}}))

    @rule(R.CA_INC_06)
    def test_three_accounts_share_25_00(self):
        # One date: the account name takes the cent.
        got = self.views[("aaa", "ccc", "ddd")]
        self.assertEqual(got["rows"], {"aaa": (91.66, 8.34), "ccc": (91.67, 8.33),
                                       "ddd": (91.67, 8.33)})
        self.assertEqual((got["sum"], got["estimate"], got["carryover"], got["divs-sum"]),
                         ((25.0, 275.0), (25.0, 25.0), 25.0, (25.0, 275.0)))


class TestAnEntryOverManyDividendsPerAccount(unittest.TestCase):
    """TJ-5993's review: 1.92 over two accounts of twelve monthly
    dividends each (40.00 and 35.00 a month) is 1.024 and 0.896 pro rata.
    The split is in two levels, the accounts first (1.02 and 0.90, as
    before the whole-cent split), then each account's rows. Split by rows
    alone, mon's twelve remainders (0.53 each) beat nth's (0.47) and mon
    took every cent left: 1.08 and 0.84, so a year locked before drifted
    by 0.06 in `tjs check-filed`."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project(
            Path(cls._td.name) / "monthly", ("mon", "nth"),
            entries='\n[[capital_gains_dividends]]\namount = 1.92\n'
                    'year   = 2025\nsymbol = "ZZS.TO"\n')

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_each_account_within_a_cent_and_a_lock_still_matches(self):
        split = CGD.read_split(self.root / "work" / CGD.SPLIT_FILE)
        self.assertEqual({a: round(v, 2) for a, v in split.by_account(2025).items()},
                         {"mon": 1.02, "nth": 0.90})
        self.assertTrue(all(round(r.box18 * 100, 6).is_integer()
                            for r in split.rows.values()))
        lockable = Path(self._td.name) / "lock"
        shutil.copytree(self.root, lockable)
        r = cli(lockable, "close-year", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        lock = json.loads((lockable / "filed" / "2025.json").read_text())
        # The figures a lock made before the whole-cent split records.
        self.assertEqual({a: v["capital_gains_dividends"]
                          for a, v in lock["accounts"].items()},
                         {"mon": 1.02, "nth": 0.90})
        r = cli(lockable, "check-filed")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])

    @rule(R.CA_INC_06)
    def test_an_entry_in_usd_rounds_each_account_once(self):
        # 29.92 USD over the same monthly book in USD: the CAD figures are
        # the entry's exact shares at each row's own rate, their total
        # rounded once, then shared over the accounts and their rows as
        # the US cents are. Rounded row by row (usa's twelve 1.33 USD at
        # 1.35 are 1.7955 each, 1.80 rounded), usa read 21.60 where a
        # lock made before recorded 21.54; rounded per account, the
        # year's CAD total could move by a cent.
        root = _project_files(Path(self._td.name) / "usd", ("usa", "usb"),
                              entries='\n[[capital_gains_dividends]]\namount = 29.92\n'
                                      'year   = 2025\nsymbol = "ZZU.US"\n')
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text().replace("source_currencies = []",
                                                 'source_currencies = ["USD"]'))
        r = cli(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        split = CGD.read_split(root / "work" / CGD.SPLIT_FILE)
        native = {}
        for (a, _rid), r in split.native.items():
            native[a] = round(native.get(a, 0.0) + r.box18, 2)
        self.assertEqual(native, {"usa": 15.96, "usb": 13.96})
        usd = sum(r.amount for r in split.native.values())
        cad = sum(r.amount for r in split.rows.values())
        self.assertEqual(round(sum(r.box18 for r in split.rows.values()), 2),
                         round(29.92 / usd * cad + 1e-9, 2))
        for acct in ("usa", "usb"):
            rows = [r for k, r in split.rows.items() if k[0] == acct]
            self.assertTrue(all(round(r.box18 * 100, 6).is_integer() for r in rows))
            # A lock made before recorded the account's exact share of
            # the entry, in CAD, to the cent.
            before = round(29.92 / usd * sum(r.amount for r in rows) + 1e-9, 2)
            now = round(sum(r.box18 for r in rows), 2)
            self.assertLessEqual(abs(now - before), 0.01 + 1e-9, (acct, now, before))
        r = cli(root, "close-year", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        lock_file = root / "filed" / "2025.json"
        lock = json.loads(lock_file.read_text())
        for acct in ("usa", "usb"):
            rows = [r for k, r in split.rows.items() if k[0] == acct]
            lock["accounts"][acct]["capital_gains_dividends"] = round(
                29.92 / usd * sum(r.amount for r in rows) + 1e-9, 2)
        lock_file.write_text(json.dumps(lock))
        r = cli(root, "check-filed")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])


class TestTheViewsReadTheRunsSplit(unittest.TestCase):
    """TJ-5674: a missing or stale work/box18.json is stale books, as each
    command's entry of the stale-books table treats them: `tjs sum` and
    carryover refuse (exit 1, naming `tjs run`), divs-sum warns and shows
    no box 18 part (never a split of its own), the checklist's run-clean
    step names it. slip-audit leaves an account whose native book it cannot
    read uncompared, said (exit 1, as for a base book it cannot read): it
    compared that account's income in the base currency, with no word."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.two = _project(Path(cls._td.name) / "two", ("margin", "cash"))

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def _copy(self, name):
        copy = Path(self._td.name) / name
        shutil.copytree(self.two, copy)
        return copy

    def _stale(self, root, why, code):
        for args in (("sum",), ("carryover",)):
            with self.subTest(args=args):
                r = cli(root, *args)
                self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr[-2000:])
                text = " ".join(r.stderr.split())
                self.assertIn(why, text)
                self.assertIn("Run `tjs run` first.", text)
        r = cli(root, "divs-sum", "--json")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn(f"- {why}", " ".join(r.stderr.split()))
        doc = json.loads(r.stdout)
        self.assertIsNone(doc["capital_gains_dividends"])
        self.assertEqual(doc["totals"], {"CAD": 250.0})
        # ...and its document says box 18 was not applied, and why, as
        # plot-tax's and slip-audit's do: the same key, one shape (TJ-5722).
        said = {"applied": False, "why": code}
        self.assertEqual(doc[CGD.SPLIT_KEY], said)
        for args in (("plot-tax",), ("slip-audit",)):
            with self.subTest(args=args):
                r = cli(root, *args, "--json")
                self.assertIn(f"- {why}", " ".join(r.stderr.split()))
                self.assertEqual(json.loads(r.stdout)[CGD.SPLIT_KEY], said)
        r = cli(root, "checklist", "--run", "--only", "run-clean", "--json")
        step, = [s for s in json.loads(r.stdout)["steps"] if s["id"] == "run-clean"]
        self.assertEqual(step["status"], "attention")
        self.assertIn(why, step["detail"])

    @rule(R.CA_INC_06)
    def test_a_missing_split(self):
        root = self._copy("missing")
        (root / "work" / CGD.SPLIT_FILE).unlink()
        self._stale(root, "work/box18.json is missing", CGD.SPLIT_MISSING)

    @rule(R.CA_INC_06)
    def test_a_split_changed_since_the_run(self):
        root = self._copy("changed")
        p = root / "work" / CGD.SPLIT_FILE
        p.write_text(p.read_text().replace('"box18": 40.0', '"box18": 45.0'))
        self._stale(root, "work/box18.json is not the T5 box 18 split the last `tjs run` wrote",
                    CGD.SPLIT_STALE)

    @rule(R.CA_INC_06)
    def test_a_split_of_the_run_damaged_since(self):
        # Its record holds the bytes the run wrote: damaged, it is stale books
        # like an edited one (the stale-books table's rule), never read.
        root = self._copy("damaged")
        p = root / "work" / CGD.SPLIT_FILE
        p.write_text(p.read_text()[:40])
        self._stale(root, "work/box18.json is not the T5 box 18 split the last `tjs run` wrote",
                    CGD.SPLIT_UNREADABLE)

    @rule(R.CA_INC_06)
    def test_a_split_of_an_older_taxjson(self):
        # No native-currency rows (NATIVE_KEY): stale books and "stale" in
        # the views' key, with the record of those bytes (a work/ an older
        # taxjson built) and with none (one copied without work/.deps/).
        from taxjson.lib.records import read_record, record_path, sha256_file, write_record
        why = ("work/box18.json was written by an older taxjson: it has no "
               "native-currency amounts")
        for name, recorded in (("older", True), ("older-unrecorded", False)):
            with self.subTest(recorded=recorded):
                root = self._copy(name)
                p = root / "work" / CGD.SPLIT_FILE
                doc = json.loads(p.read_text())
                del doc[CGD.NATIVE_KEY]
                p.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
                if recorded:
                    write_record(p, dict(read_record(p) or {}, out=sha256_file(p)))
                else:
                    record_path(p).unlink()
                self.assertIs(read_record(p) is not None, recorded)
                self._stale(root, why, CGD.SPLIT_STALE)

    @rule(R.CA_INC_06)
    def test_a_split_that_says_it_left_an_entry_out(self):
        # The bytes its record holds, in books a full run's record vouches
        # for, saying an entry was left out: no full run's split whatever
        # else is current. The filing commands refuse by it, the views say
        # "partial" (TJ-5722's review).
        from taxjson.lib.records import read_record, sha256_file, write_record
        root = self._copy("left-out")
        p = root / "work" / CGD.SPLIT_FILE
        doc = json.loads(p.read_text())
        doc.update({CGD.LEFT_OUT_KEY: [{"entry": 2, "accounts": ["cash"]}],
                    CGD.PENDING_KEY: False})
        p.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
        write_record(p, dict(read_record(p) or {}, out=sha256_file(p)))
        self._stale(root, "work/box18.json leaves out [[capital_gains_dividends]] #2 (cash not "
                          "built): the run that wrote it was a `tjs run --account`",
                    CGD.SPLIT_PARTIAL)

    @rule(R.CA_INC_06)
    def test_a_split_that_says_it_is_an_account_runs(self):
        # ...and one that left no entry out and says a `tjs run --account`
        # wrote it: no full run's either (TJ-5722's second review).
        from taxjson.lib.records import read_record, sha256_file, write_record
        root = self._copy("account-run")
        p = root / "work" / CGD.SPLIT_FILE
        doc = json.loads(p.read_text())
        doc.update({CGD.LEFT_OUT_KEY: [], CGD.PENDING_KEY: False, CGD.ACCOUNT_RUN_KEY: True})
        p.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
        write_record(p, dict(read_record(p) or {}, out=sha256_file(p)))
        self._stale(root, _ACCOUNT_RUN, CGD.SPLIT_PARTIAL)

    @rule(R.CA_INC_06)
    def test_a_missing_split_is_named_beside_inputs_that_changed(self):
        # The views' warning and the run-clean step name the split in every
        # stale state: with an input changed since the full run they said
        # that alone, over a document saying {"applied": false, "why":
        # "missing"} (TJ-5722's second review).
        root = self._copy("missing-and-changed")
        (root / "work" / CGD.SPLIT_FILE).unlink()
        csv = root / "inputs" / "cash" / "questrade.csv"
        csv.write_text(csv.read_text() + _div("05-12", 5.0, _ACCTS["cash"]) + "\n")
        r = cli(root, "divs-sum", "--json")
        text = " ".join(r.stderr.split())
        self.assertEqual(json.loads(r.stdout)[CGD.SPLIT_KEY],
                         {"applied": False, "why": CGD.SPLIT_MISSING})
        self.assertIn("- inputs changed since the last full run", text)
        self.assertIn("- work/box18.json is missing", text)
        r = cli(root, "checklist", "--run", "--only", "run-clean", "--json")
        step, = [x for x in json.loads(r.stdout)["steps"] if x["id"] == "run-clean"]
        self.assertIn("inputs changed since the last full run", step["detail"])
        self.assertIn("work/box18.json is missing", step["detail"])

    @rule(R.CA_INC_06)
    def test_a_view_shows_the_runs_figure_not_a_recompute(self):
        # A split whose margin figure is not what the books and taxjson.toml
        # give today, recorded as the run's (its record holds these bytes):
        # every view shows it. A view that split the entries again showed
        # 140.00, the books' figure.
        from taxjson.lib.records import read_record, sha256_file, write_record
        root = self._copy("figure")
        p = root / "work" / CGD.SPLIT_FILE
        p.write_text(p.read_text().replace('"box18": 40.0', '"box18": 45.0'))
        write_record(p, dict(read_record(p) or {}, out=sha256_file(p)))
        self.assertEqual(_rows(_json(root, "sum"))["margin"]["capital_gains_dividends"], 145.0)
        self.assertAlmostEqual(_json(root, "estimate")["estimate"]["capital_gains_dividends"], 145.0)
        self.assertEqual(_json(root, "divs-sum")["capital_gains_dividends"]["totals"],
                         {"CAD": 145.0})
        rows = {r["year"]: r for r in _json(root, "carryover")["rows"]}
        self.assertAlmostEqual(rows[2025]["slip_gains"], 145.0)

    @rule(R.CA_INC_06)
    def test_slip_audit_leaves_out_a_native_book_it_cannot_read_and_says_so(self):
        # Not compared (exit 1), as an account whose base book cannot be read
        # (TJ-0305); margin's share of box 18 does not move.
        root = self._copy("native")
        (root / "work" / "cash_raw.json").write_text('{"transac')
        r = cli(root, "slip-audit", "--json")
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        rep = json.loads(r.stdout)
        self.assertEqual(rep["status"], "incomplete")
        self.assertEqual([(e["kind"], e["account"], e["text"]) for e in rep["not_compared"]],
                         [("no-books", "cash", "cash: no readable work/cash_raw.json — run "
                                               "`tjs run`")])


class TestAnEmptyTable(unittest.TestCase):
    """`capital_gains_dividends = []` names no entry, for the run and every
    reader alike (cg_dividends `has_entries`): the run writes no split and
    no command asks for one. A reader that took the empty table for entries
    asked for a split the run never writes, and every filing command refused
    the books for good, `tjs run` or not."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project(Path(cls._td.name) / "two", ("margin", "cash"), entries="")
        toml = cls.root / "taxjson.toml"
        toml.write_text("capital_gains_dividends = []\n" + toml.read_text())
        cls.ran = cli(cls.root, "run", "--no-input")

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_no_split_is_written_or_asked_for(self):
        self.assertEqual(self.ran.returncode, 0, self.ran.stderr[-2000:])
        self.assertFalse((self.root / "work" / CGD.SPLIT_FILE).exists())
        self.assertFalse(CGD.has_entries({"capital_gains_dividends": []}))
        for args in (("sum",), ("estimate",), ("carryover",), ("divs-sum",)):
            with self.subTest(args=args):
                r = cli(self.root, *args)
                self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                self.assertNotIn("box18.json", r.stderr)
        self.assertNotIn("capital_gains_dividends", _rows(_json(self.root, "sum"))["margin"])
        doc = _json(self.root, "divs-sum")
        self.assertIsNone(doc["capital_gains_dividends"])
        # Nothing to apply, said (TJ-5722).
        self.assertEqual(doc[CGD.SPLIT_KEY], {"applied": False, "why": CGD.SPLIT_NO_ENTRIES})


class TestNoEntry(unittest.TestCase):
    """Without an entry the run writes no split and every summary is as it
    was: each account's .sum in its own stage, no box 18 line, no CG-DIV
    column or `capital_gains_dividends` key in `tjs sum` (the golden books,
    tests/test_golden_views.py, hold their bytes)."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project(Path(cls._td.name) / "two", ("margin", "cash"), entries="")
        cls.named = _project(Path(cls._td.name) / "named", ("margin", "cash"))

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_nothing_of_it_is_there(self):
        self.assertFalse((self.root / "work" / CGD.SPLIT_FILE).exists())
        for acct in ("margin", "cash"):
            text = (self.root / "reports" / f"{acct}.sum").read_text()
            self.assertNotIn("box 18", text.lower())
        doc = _json(self.root, "sum")
        for part in doc["accounts"] + [doc["totals"], doc["subtotals"]["taxable"]]:
            self.assertNotIn("capital_gains_dividends", part)
        self.assertEqual(_rows(doc)["margin"]["dividend"], 200.0)
        r = cli(self.root, "sum")
        self.assertNotIn("CG-DIV", r.stdout)
        self.assertIn("TOTAL = REALIZED + DIVIDEND + PIL.", _words(r))
        self.assertIn("Not in the rows: T3/T5 slip capital gains (lines 17600, "
                      "17400). More:", _words(r))

    def test_the_summaries_are_written_where_they_were(self):
        # Without an entry, each account's in its own stage; with one, all
        # of them after the split, which follows every account's books.
        def steps(root):
            out = (root.parent / f"{root.name}.run.out").read_text()
            return [ln for ln in out.splitlines() if ln.startswith("==> ")]
        plain = steps(self.root)
        self.assertNotIn("==> Applying [[capital_gains_dividends]] from taxjson.toml", plain)
        self.assertLess(plain.index("==> Writing summary reports/margin.sum"),
                        plain.index("==> cash  (taxable)"))
        named = steps(self.named)
        split_at = named.index("==> Applying [[capital_gains_dividends]] from taxjson.toml")
        self.assertGreater(split_at, named.index("==> cash  (taxable)"))
        for acct in ("margin", "cash"):
            self.assertGreater(named.index(f"==> Writing summary reports/{acct}.sum"),
                               split_at)


# The demo's margin account: 100.00 USD of its 500.00 USD PARNT.US dividend
# of 2024 (135.00 of 675.00 CAD), a made-up entry.
_PARNT = ('\n[[capital_gains_dividends]]\naccount = "margin"\n'
          'amount  = 100.00\nsymbol  = "PARNT.US"\nyear    = 2024\n')


def _demo(top, entries=_PARNT):
    """`tjs init --demo` in `top`, `entries` added to its 2024
    taxjson.toml: that year's folder, not run."""
    r = cli(top, "init", "--demo", str(top))
    assert r.returncode == 0, r.stderr[-2000:]
    root = top / "2024"
    with (root / "taxjson.toml").open("a") as f:
        f.write(entries)
    return root


def _sums(root):
    """{name: text} of every .sum in reports/."""
    return {p.name: p.read_text() for p in sorted((root / "reports").glob("*.sum"))}


class TestTheDemoProject(unittest.TestCase):
    """`tjs init --demo` with a made-up PARNT.US entry (margin, 100.00 USD
    of its 500.00 USD dividend: 135.00 of 675.00 CAD): the .sum and the
    wash-adjusted one say it, a crypto account's own superficial-loss check
    still runs (after the split), and `tjs sum` and the estimate agree."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _demo(Path(cls._td.name) / "demo")
        r = cli(cls.root, "run", "--no-input")
        assert r.returncode == 0, r.stderr[-2000:]
        cls.stdout = r.stdout

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_every_summary_and_view_says_135(self):
        for name in ("margin.sum", "margin_wash.sum"):
            with self.subTest(report=name):
                text = (self.root / "reports" / name).read_text()
                self.assertEqual([ln.split()[-1] for ln in _box18_lines(text)],
                                 ["135.00"] * 4)
                self.assertIn("TOTAL DIVIDENDS / STAKING:             675.00 CAD", text)
        for name in ("ib.sum", "crypto.sum", "tfsa.sum"):
            self.assertNotIn("box 18", (self.root / "reports" / name).read_text().lower())
        m = _rows(_json(self.root, "sum"))["margin"]
        self.assertEqual((m["dividend"], m["capital_gains_dividends"]), (540.0, 135.0))
        self.assertAlmostEqual(_json(self.root, "estimate")["estimate"][
            "capital_gains_dividends"], 135.0)

    def test_the_crypto_check_runs_after_the_split(self):
        steps = [ln for ln in self.stdout.splitlines() if ln.startswith("==> ")]
        split_at = steps.index("==> Applying [[capital_gains_dividends]] from taxjson.toml")
        self.assertGreater(steps.index("==> Checking crypto for superficial losses "
                                       "with the sheltered accounts"), split_at)
        self.assertTrue((self.root / "reports" / "crypto_wash.sum").is_file())


# What a refusal of books no full run recorded says (cli/common
# `_books_older_than_inputs`).
_NO_FULL_RUN = "no full `tjs run` recorded"
_ELECTIONS_BLOCK = "tjs run: error: 1 account needs corp-action elections"
_AFTER_ELECTIONS = "the [[capital_gains_dividends]] entries are applied after the elections"


def _record(root):
    """The last full run's record of what the books were built from."""
    return (root / "work" / ".inputs_fingerprint.json").exists()


def _split_doc(root):
    """The run's split as written (work/box18.json), None when not."""
    p = root / "work" / CGD.SPLIT_FILE
    return json.loads(p.read_text()) if p.is_file() else None


class TestAPendingElection(unittest.TestCase):
    """margin defers its PARNT spin-off (its elections.json removed), and the
    entry names margin's PARNT.US dividend: the run applies no entry (an
    empty split, every .sum without box 18), says so once, and ends at its
    elections, exit 3, the block as without the entry. It stopped with exit
    1 ("matches no dividend in account 'margin'") and never showed the
    block. Once the election is made (the file as the demo ships it), the
    next run applies the entry."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        top = Path(cls._td.name) / "demo"
        cls.root = _demo(top, entries="")
        elections = top / "inputs" / "margin" / "elections.json"
        shipped = elections.read_bytes()
        elections.unlink()
        plain = Path(cls._td.name) / "plain"
        shutil.copytree(top, plain)
        cls.plain = cli(plain / "2024", "run", "--no-input")
        with (cls.root / "taxjson.toml").open("a") as f:
            f.write(_PARNT)
        cls.pending = cli(cls.root, "run", "--no-input")
        cls.split = _split_doc(cls.root)
        cls.pending_sums = _sums(cls.root)
        cls.recorded = _record(cls.root)
        cls.refused = cli(cls.root, "sum")
        cls.pending_divs = cli(cls.root, "divs-sum", "--json")
        elections.write_bytes(shipped)
        cls.made = cli(cls.root, "run", "--no-input")

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_the_run_ends_at_its_elections_and_says_why_no_entry_applies(self):
        r = self.pending
        self.assertEqual(r.returncode, 3, r.stderr[-2000:])
        self.assertEqual(self.plain.returncode, 3, self.plain.stderr[-2000:])
        block = r.stderr[r.stderr.index(_ELECTIONS_BLOCK):]
        self.assertRegex(block, r"\n  tjs elections margin --set \S+=<[a-z0-9_|]+>\n")
        self.assertEqual(
            block, self.plain.stderr[self.plain.stderr.index(_ELECTIONS_BLOCK):])
        self.assertEqual(r.stderr.count(_AFTER_ELECTIONS), 1, r.stderr[-3000:])
        self.assertLess(r.stderr.index(_AFTER_ELECTIONS), r.stderr.index(_ELECTIONS_BLOCK))
        self.assertNotIn("matches no dividend", r.stderr)

    @rule(R.CA_INC_06)
    def test_no_entry_is_applied_and_the_books_are_refused(self):
        # (the split says it applies no entry, and which it left out: every one)
        self.assertEqual(self.split, {"native": [], "rows": [], "schema_version": 1,
                                      "left_out": [{"entry": 1, "accounts": []}],
                                      "elections_pending": True, "account_run": False})
        self.assertIn("ib.sum", self.pending_sums)
        self.assertNotIn("margin.sum", self.pending_sums)
        for name, text in self.pending_sums.items():
            self.assertNotIn("box 18", text.lower(), name)
        # Exit 3 records no full run: the filing commands refuse the books.
        self.assertFalse(self.recorded)
        self.assertEqual(self.refused.returncode, 1, self.refused.stderr[-2000:])
        self.assertIn(_NO_FULL_RUN, " ".join(self.refused.stderr.split()))

    @rule(R.CA_INC_06)
    def test_a_view_says_the_split_was_not_applied(self):
        # A run that stops at its elections did not finish: its split's
        # record is not a finished run's, so the split is stale to a view
        # ("stale", no box 18 part), never {"applied": true} over
        # dividends the run left whole. The split says of itself that it
        # applies no entry (`elections_pending`): read with no record (a
        # work/ copied without work/.deps/), it is "partial".
        doc = json.loads(self.pending_divs.stdout)
        self.assertEqual(doc[CGD.SPLIT_KEY], {"applied": False, "why": CGD.SPLIT_STALE})
        self.assertIsNone(doc["capital_gains_dividends"])
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / CGD.SPLIT_FILE).write_text(json.dumps(self.split))
            cfg = {"capital_gains_dividends": [{"symbol": "PARNT.US", "year": 2024,
                                                "amount": 100.0, "account": "margin"}]}
            self.assertEqual(CGD.split_status(Path(td), cfg), (
                CGD.SPLIT_PARTIAL, "work/box18.json applies no [[capital_gains_dividends]] "
                                   "entry: the run that wrote it stopped at corp-action elections"))

    @rule(R.CA_INC_06)
    def test_the_next_run_applies_the_entry(self):
        r = self.made
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertNotIn(_AFTER_ELECTIONS, r.stderr)
        self.assertEqual(sorted(_split_doc(self.root)), ["native", "rows", "schema_version"])
        text = (self.root / "reports" / "margin.sum").read_text()
        self.assertEqual([ln.split()[-1] for ln in _box18_lines(text)], ["135.00"] * 4)
        split = CGD.read_split(self.root / "work" / CGD.SPLIT_FILE)
        self.assertEqual({a for a, _i in split.rows}, {"margin"})
        self.assertAlmostEqual(sum(x.box18 for x in split.rows.values()), 135.0)
        self.assertTrue(_record(self.root))


# An entry naming a dividend margin does not have.
_NOTHING = ('\n[[capital_gains_dividends]]\naccount = "margin"\n'
            'amount  = "all"\nsymbol  = "ZZNONE.US"\nyear    = 2024\n')


class TestAnAccountRunWithoutTheNamedBooks(unittest.TestCase):
    """No work/ yet and an entry naming margin: `tjs run --account ib`
    leaves the entry out of its split, one note naming it (it stopped with
    exit 1, "matches no dividend in account 'margin'", where the run before
    the split stage ended 0), and records no full run. A full run applies
    the entry; with an entry that matches nothing a full run still stops
    (exit 1), and so does `--account ib` once margin has books."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _demo(Path(cls._td.name) / "demo")
        assert not (cls.root / "work").exists()
        cls.one = cli(cls.root, "run", "--no-input", "--account", "ib")
        cls.split = _split_doc(cls.root)
        cls.one_sums = _sums(cls.root)
        cls.recorded = _record(cls.root)
        cls.refused = cli(cls.root, "sum")
        cls.full = cli(cls.root, "run", "--no-input")
        cls.full_margin = (cls.root / "reports" / "margin.sum").read_text()

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_the_account_run_leaves_the_entry_out_and_says_so(self):
        r = self.one
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        note = ("taxjson.toml [[capital_gains_dividends]] #1 left out: margin not "
                "built in this run")
        self.assertEqual(r.stderr.count(note), 1, r.stderr[-2000:])
        self.assertIn("PARNT.US 2024 is not in this run's T5 box 18 split",
                      " ".join(r.stderr.split()))
        self.assertNotIn("matches no dividend", r.stderr)
        # (the split records the entry it left out, and the account not built)
        self.assertEqual(self.split, {"native": [], "rows": [], "schema_version": 1,
                                      "left_out": [{"entry": 1, "accounts": ["margin"]}],
                                      "elections_pending": False, "account_run": True})
        self.assertEqual(list(self.one_sums), ["ib.sum"])
        self.assertNotIn("box 18", self.one_sums["ib.sum"].lower())

    @rule(R.CA_INC_06)
    def test_the_account_run_is_no_full_run(self):
        # The views split the entries themselves, and refuse these books.
        self.assertFalse(self.recorded)
        self.assertEqual(self.refused.returncode, 1, self.refused.stderr[-2000:])
        self.assertIn(_NO_FULL_RUN, " ".join(self.refused.stderr.split()))

    @rule(R.CA_INC_06)
    def test_a_full_run_applies_it(self):
        r = self.full
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertNotIn("left out", r.stderr)
        self.assertEqual([ln.split()[-1] for ln in _box18_lines(self.full_margin)],
                         ["135.00"] * 4)

    @rule(R.CA_INC_06)
    def test_an_entry_that_matches_nothing_still_stops_the_run(self):
        copy = Path(self._td.name) / "nothing"
        shutil.copytree(self.root.parent, copy)
        root = copy / "2024"
        with (root / "taxjson.toml").open("a") as f:
            f.write(_NOTHING)
        want = ("taxjson.toml [[capital_gains_dividends]] #2: ZZNONE.US 2024 matches "
                "no dividend in account 'margin'")
        base = root / "work" / "margin_base.json"
        said = {}
        for args in (("--account", "ib"), ()):
            with self.subTest(args=args):
                before = base.stat().st_mtime_ns
                r = cli(root, "run", "--no-input", *args)
                self.assertEqual(r.returncode, 1, r.stderr[-2000:])
                self.assertIn(want, " ".join(r.stderr.split()))
                self.assertNotIn("left out", r.stderr)
                said[args] = [ln for ln in r.stderr.splitlines() if "error:" in ln]
                if not args:
                    # TJ-5662: the full run refuses it after the parse, the
                    # books as they were.
                    self.assertEqual(base.stat().st_mtime_ns, before)
                    self.assertNotIn("Applying [[capital_gains_dividends]]", r.stderr)
        # The same refusal, early (the full run) or late (the account run's
        # split, margin's books there).
        self.assertEqual(said[()], said[("--account", "ib")])


# margin's Apr-10 payment, 40.00 of it (named: applied by a run of margin
# alone), and 30.00 of the Mar-10 payments of every taxable account (shared:
# margin's 100.00 and cash's 50.00, so 20.00 and 10.00 once both have books).
_NAMED_AND_SHARED = ('\n[[capital_gains_dividends]]\naccount = "margin"\n'
                     'amount  = 40.00\ndate    = 2025-04-10\nsymbol  = "ZZS.TO"\n'
                     '\n[[capital_gains_dividends]]\n'
                     'amount  = 30.00\ndate    = 2025-03-10\nsymbol  = "ZZS.TO"\n')
_LEFT_OUT = ("work/box18.json leaves out [[capital_gains_dividends]] #2 (cash not built): the "
             "run that wrote it was a `tjs run --account`")


def _cg_by_account(root):
    """{account: the box 18 part slip-audit compares} of 2025's books."""
    from taxjson.lib import slip_audit
    from taxjson.pipeline.config import load_config
    books, _problems = slip_audit.load_books(root, load_config(root), 2025, ["margin", "cash"])
    out = {}
    for b in books:
        out[b.account] = round(out.get(b.account, 0.0) + b.cg_part, 2)
    return out


class TestAnAccountRunWithoutASharedEntrysBooks(unittest.TestCase):
    """TJ-5722's review. No work/ yet, an entry with no `account` (shared
    over the taxable accounts) and `tjs run --account margin`: cash has no
    books, so the run leaves the shared entry out, and its split records
    that (`left_out`). The split is the run's, intact, with a matching
    record, yet it is no full run's: divs-sum, plot-tax and slip-audit said
    {"applied": true} while they counted that box 18 as plain dividends
    (slip-audit's box 18 of margin 0.00 for 20.00). They say "partial" and
    show no box 18 part, the entry the run did apply included; the run's
    own .sum keeps that one, as on a stale split. A full run applies both."""

    VIEWS = (("divs-sum",), ("plot-tax",), ("slip-audit",))

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project_files(Path(cls._td.name) / "two", ("margin", "cash"),
                                  _NAMED_AND_SHARED)
        cls.one = cli(cls.root, "run", "--no-input", "--account", "margin")
        cls.split = _split_doc(cls.root)
        cls.one_read = CGD.read_split(cls.root / "work" / CGD.SPLIT_FILE)
        from taxjson.pipeline.config import load_config
        work, cfg = cls.root / "work", load_config(cls.root)
        cls.one_status = CGD.split_status(work, cfg)
        try:
            cls.one_run_split = CGD.run_split(work, cfg)
        except CGD.SplitStale as e:
            cls.one_run_split = e
        cls.one_margin_sum = (cls.root / "reports" / "margin.sum").read_text()
        cls.one_views = {a: cli(cls.root, *a, "--json") for a in cls.VIEWS}
        cls.one_cg = _cg_by_account(cls.root)
        cls.one_sum = cli(cls.root, "sum")
        cls.one_clean = cli(cls.root, "checklist", "--run", "--only", "run-clean", "--json")
        cls.full = cli(cls.root, "run", "--no-input")
        cls.full_split = _split_doc(cls.root)
        cls.full_views = {a: cli(cls.root, *a, "--json") for a in cls.VIEWS}
        cls.full_cg = _cg_by_account(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_the_account_run_records_the_entry_it_left_out(self):
        r = self.one
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertEqual(r.stderr.count("taxjson.toml [[capital_gains_dividends]] #2 left out: "
                                        "cash not built in this run"), 1, r.stderr[-2000:])
        doc = self.split
        self.assertEqual(sorted(doc), ["account_run", "elections_pending", "left_out", "native",
                                       "rows", "schema_version"])
        self.assertEqual((doc["schema_version"], doc["left_out"], doc["elections_pending"],
                          doc["account_run"]), (1, [{"entry": 2, "accounts": ["cash"]}], False, True))
        # The entry naming margin is applied, and the file reads as before:
        # the run's own summaries take it (margin's .sum says its 40.00).
        self.assertEqual([(x["account"], x["box18"]) for x in doc["rows"]], [("margin", 40.0)])
        self.assertEqual([round(x.box18, 2) for x in self.one_read.rows.values()], [40.0])
        self.assertEqual((self.one_read.left_out, self.one_read.pending,
                          self.one_read.account_run, self.one_read.partial),
                         ([(2, ["cash"])], False, True, True))
        self.assertEqual({ln.split()[-1] for ln in _box18_lines(self.one_margin_sum)}, {"40.00"})

    @rule(R.CA_INC_06)
    def test_its_split_is_no_full_runs(self):
        self.assertEqual(self.one_status, (CGD.SPLIT_PARTIAL, _LEFT_OUT))
        self.assertIsInstance(self.one_run_split, CGD.SplitStale)
        self.assertEqual((self.one_run_split.code, str(self.one_run_split)),
                         (CGD.SPLIT_PARTIAL, _LEFT_OUT))
        # ...and the key's one writer never says a split that left entries
        # out was applied, whoever read it.
        self.assertEqual(CGD.split_applied(self.one_read),
                         {CGD.SPLIT_KEY: {"applied": False, "why": "partial"}})

    @rule(R.CA_INC_06)
    def test_each_view_says_the_split_was_not_applied(self):
        for args, r in self.one_views.items():
            with self.subTest(args=args):
                self.assertEqual(json.loads(r.stdout)[CGD.SPLIT_KEY],
                                 {"applied": False, "why": "partial"}, r.stderr[-2000:])
                self.assertIn(f"- {_LEFT_OUT}", " ".join(r.stderr.split()))
        # No box 18 part: every dividend of the books there is a dividend.
        doc = json.loads(self.one_views[("divs-sum",)].stdout)
        self.assertIsNone(doc["capital_gains_dividends"])
        self.assertEqual(doc["totals"], {"CAD": 200.0})
        self.assertEqual(self.one_cg, {"margin": 0.0})

    @rule(R.CA_INC_06)
    def test_the_filing_commands_refuse_and_run_clean_names_it(self):
        self.assertEqual(self.one_sum.returncode, 1, self.one_sum.stderr[-2000:])
        self.assertIn(_NO_FULL_RUN, " ".join(self.one_sum.stderr.split()))
        step, = [x for x in json.loads(self.one_clean.stdout)["steps"] if x["id"] == "run-clean"]
        self.assertEqual(step["status"], "attention")
        self.assertIn(_LEFT_OUT, step["detail"])

    @rule(R.CA_INC_06)
    def test_a_full_run_applies_both_entries(self):
        r = self.full
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertNotIn("left out", r.stderr)
        # (a full run's split has none of the keys: its bytes are what they were)
        self.assertEqual(sorted(self.full_split), ["native", "rows", "schema_version"])
        for args, v in self.full_views.items():
            with self.subTest(args=args):
                self.assertEqual(json.loads(v.stdout)[CGD.SPLIT_KEY],
                                 {"applied": True, "why": None}, v.stderr[-2000:])
        doc = json.loads(self.full_views[("divs-sum",)].stdout)
        self.assertEqual(doc["capital_gains_dividends"]["totals"], {"CAD": 70.0})
        self.assertEqual(doc["totals"], {"CAD": 180.0})
        self.assertEqual(self.full_cg, {"margin": 60.0, "cash": 10.0})

    @rule(R.CA_INC_06)
    def test_applied_is_the_runs_split_taken_not_a_current_one(self):
        # An entry edited since the full run: the views still take the
        # run's split whole ({"applied": true}, 70.00, under their warning
        # that the inputs changed), while `tjs sum` refuses the books.
        copy = Path(self._td.name) / "edited"
        shutil.copytree(self.root, copy)
        toml = copy / "taxjson.toml"
        toml.write_text(toml.read_text().replace("amount  = 30.00", "amount  = 25.00"))
        r = cli(copy, "divs-sum", "--json")
        doc = json.loads(r.stdout)
        self.assertEqual(doc[CGD.SPLIT_KEY], {"applied": True, "why": None})
        self.assertEqual(doc["capital_gains_dividends"]["totals"], {"CAD": 70.0})
        self.assertIn("inputs changed since the last full run", " ".join(r.stderr.split()))
        r = cli(copy, "sum")
        self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr[-2000:])
        self.assertIn("inputs changed since the last full run", " ".join(r.stderr.split()))


_ACCOUNT_RUN = ("work/box18.json was written by a `tjs run --account`: the reports of the "
                "accounts that run did not build may hold another split")


class TestAccountRunsOfTwoAccountsInTurn(unittest.TestCase):
    """TJ-5722's second review. No work/ yet, `tjs run --account margin`,
    then `tjs run --account cash`: the second run finds margin's books, so
    it leaves no entry out and splits the shared one over both accounts
    (margin 40.00 + 20.00, cash 10.00). margin's reports are the first
    run's, built on that run's split (40.00: the shared entry left out).
    The second split read as a whole one: the views said {"applied": true}
    with margin at 60.00 beside a margin.sum saying 40.00. A split written
    by any `--account` run says so (`account_run`) and is no full run's:
    "partial", no box 18 part in the views, until a full run. The same
    after a full run: an `--account` run's split is never taken whole."""

    VIEWS = (("divs-sum",), ("plot-tax",), ("slip-audit",))

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project_files(Path(cls._td.name) / "two", ("margin", "cash"),
                                  _NAMED_AND_SHARED)
        cls.first = cli(cls.root, "run", "--no-input", "--account", "margin")
        cls.second = cli(cls.root, "run", "--no-input", "--account", "cash")
        cls.split = _split_doc(cls.root)
        from taxjson.pipeline.config import load_config
        cls.status = CGD.split_status(cls.root / "work", load_config(cls.root))
        cls.sums = {a: (cls.root / "reports" / f"{a}.sum").read_text() for a in ("margin", "cash")}
        cls.views = {a: cli(cls.root, *a, "--json") for a in cls.VIEWS}
        cls.sum = cli(cls.root, "sum")
        cls.clean = cli(cls.root, "checklist", "--run", "--only", "run-clean", "--json")
        cls.full = cli(cls.root, "run", "--no-input")
        cls.full_margin = (cls.root / "reports" / "margin.sum").read_text()
        cls.full_views = {a: cli(cls.root, *a, "--json") for a in cls.VIEWS}
        cls.again = cli(cls.root, "run", "--no-input", "--account", "cash")
        cls.again_split = _split_doc(cls.root)
        cls.again_divs = cli(cls.root, "divs-sum", "--json")

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_the_second_run_leaves_nothing_out_and_says_it_is_an_account_run(self):
        for r in (self.first, self.second):
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn("#2 left out: cash not built in this run", self.first.stderr)
        self.assertNotIn("left out", self.second.stderr)
        doc = self.split
        self.assertEqual((doc["left_out"], doc["elections_pending"], doc["account_run"]),
                         ([], False, True))
        by_account: dict = {}
        for x in doc["rows"]:
            by_account[x["account"]] = round(by_account.get(x["account"], 0.0) + x["box18"], 2)
        self.assertEqual(by_account, {"margin": 60.0, "cash": 10.0})
        # margin's .sum is the first run's (the shared entry left out); the
        # second run's own account says its part.
        self.assertEqual({ln.split()[-1] for ln in _box18_lines(self.sums["margin"])}, {"40.00"})
        self.assertEqual({ln.split()[-1] for ln in _box18_lines(self.sums["cash"])}, {"10.00"})

    @rule(R.CA_INC_06)
    def test_its_split_is_no_full_runs(self):
        self.assertEqual(self.status, (CGD.SPLIT_PARTIAL, _ACCOUNT_RUN))
        for args, r in self.views.items():
            with self.subTest(args=args):
                self.assertEqual(json.loads(r.stdout)[CGD.SPLIT_KEY],
                                 {"applied": False, "why": "partial"}, r.stderr[-2000:])
                self.assertIn(f"- {_ACCOUNT_RUN}", " ".join(r.stderr.split()))
        doc = json.loads(self.views[("divs-sum",)].stdout)
        self.assertIsNone(doc["capital_gains_dividends"])
        self.assertEqual(doc["totals"], {"CAD": 250.0})
        self.assertEqual(self.sum.returncode, 1, self.sum.stderr[-2000:])
        self.assertIn(_NO_FULL_RUN, " ".join(self.sum.stderr.split()))
        step, = [x for x in json.loads(self.clean.stdout)["steps"] if x["id"] == "run-clean"]
        self.assertEqual(step["status"], "attention")
        self.assertIn(_ACCOUNT_RUN, step["detail"])

    @rule(R.CA_INC_06)
    def test_a_full_run_applies_it_and_an_account_run_after_it_is_partial_again(self):
        self.assertEqual(self.full.returncode, 0, self.full.stderr[-2000:])
        self.assertEqual({ln.split()[-1] for ln in _box18_lines(self.full_margin)}, {"60.00"})
        for args, v in self.full_views.items():
            with self.subTest(args=args):
                self.assertEqual(json.loads(v.stdout)[CGD.SPLIT_KEY],
                                 {"applied": True, "why": None}, v.stderr[-2000:])
        # After the full run, `tjs run --account cash`: every account has
        # books and no entry is left out, and still the split is that
        # run's alone.
        self.assertEqual(self.again.returncode, 0, self.again.stderr[-2000:])
        self.assertEqual((self.again_split["left_out"], self.again_split["account_run"]),
                         ([], True))
        doc = json.loads(self.again_divs.stdout)
        self.assertEqual(doc[CGD.SPLIT_KEY], {"applied": False, "why": "partial"})
        self.assertIsNone(doc["capital_gains_dividends"])
        self.assertIn(_ACCOUNT_RUN, " ".join(self.again_divs.stderr.split()))


class TestTheSplitIsNamedWithoutAFullRunsRecord(unittest.TestCase):
    """TJ-5722's second review. After a `tjs run --account` (no full run's
    record) the views' warning and the run-clean step named the split only
    when it was one that left entries out: with the file removed, edited or
    damaged since, a view's document said {"applied": false, "why":
    "missing"} (or "stale", "unreadable") under a warning that did not name
    the file. They name it whichever it is."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project_files(Path(cls._td.name) / "two", ("margin", "cash"),
                                  _NAMED_AND_SHARED)
        r = cli(cls.root, "run", "--no-input", "--account", "margin")
        assert r.returncode == 0, r.stderr[-2000:]

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_each_state_of_the_split_is_named(self):
        changed = "work/box18.json is not the T5 box 18 split the last `tjs run` wrote"
        for name, change, why, code in (
                ("missing", lambda p: p.unlink(), "work/box18.json is missing", CGD.SPLIT_MISSING),
                ("edited", lambda p: p.write_text(p.read_text().replace(
                    '"box18": 40.0', '"box18": 45.0')), changed, CGD.SPLIT_STALE),
                ("damaged", lambda p: p.write_text(p.read_text()[:40]), changed,
                 CGD.SPLIT_UNREADABLE)):
            with self.subTest(split=name):
                root = Path(self._td.name) / name
                shutil.copytree(self.root, root)
                change(root / "work" / CGD.SPLIT_FILE)
                r = cli(root, "divs-sum", "--json")
                self.assertEqual(json.loads(r.stdout)[CGD.SPLIT_KEY],
                                 {"applied": False, "why": code}, r.stderr[-2000:])
                text = " ".join(r.stderr.split())
                self.assertIn(f"- {why}", text)
                self.assertIn(_NO_FULL_RUN, text)
                r = cli(root, "checklist", "--run", "--only", "run-clean", "--json")
                step, = [x for x in json.loads(r.stdout)["steps"] if x["id"] == "run-clean"]
                self.assertEqual(step["status"], "attention")
                self.assertIn(why, step["detail"])


class TestTheSplitsRecordOfWhatItLeftOut(unittest.TestCase):
    """cg_dividends `split_doc` / `read_split`: `left_out`,
    `elections_pending` and `account_run` are written only by a run that
    was no full one, read back, and refused when they are not of that
    shape."""

    def _file(self, doc):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / CGD.SPLIT_FILE
        p.write_text(json.dumps(doc))
        return p

    @rule(R.CA_INC_06)
    def test_a_full_runs_document_has_none_of_the_keys(self):
        doc = CGD.split_doc(CGD.Box18Split())
        self.assertEqual(doc, {"schema_version": 1, "rows": [], "native": []})
        s = CGD.read_split(self._file(doc))
        self.assertEqual((s.left_out, s.pending, s.account_run, s.partial),
                         ([], False, False, False))
        self.assertEqual(CGD.split_applied(s), {CGD.SPLIT_KEY: {"applied": True, "why": None}})

    @rule(R.CA_INC_06)
    def test_a_partial_one_says_which_and_why(self):
        for split, want in (
                (CGD.Box18Split(left_out=[(2, ["cash"]), (3, ["cash", "tfsa"])], account_run=True),
                 {"left_out": [{"entry": 2, "accounts": ["cash"]},
                               {"entry": 3, "accounts": ["cash", "tfsa"]}],
                  "elections_pending": False, "account_run": True}),
                (CGD.Box18Split(left_out=[(1, [])], pending=True),
                 {"left_out": [{"entry": 1, "accounts": []}], "elections_pending": True,
                  "account_run": False}),
                (CGD.Box18Split(pending=True),
                 {"left_out": [], "elections_pending": True, "account_run": False}),
                # (an `--account` run that left no entry out)
                (CGD.Box18Split(account_run=True),
                 {"left_out": [], "elections_pending": False, "account_run": True})):
            with self.subTest(want=want):
                doc = CGD.split_doc(split)
                self.assertEqual(doc, {"schema_version": 1, "rows": [], "native": [], **want})
                back = CGD.read_split(self._file(doc))
                self.assertEqual((back.left_out, back.pending, back.account_run, back.partial),
                                 (split.left_out, split.pending, split.account_run, True))
                self.assertEqual(CGD.split_applied(back),
                                 {CGD.SPLIT_KEY: {"applied": False, "why": "partial"}})

    @rule(R.CA_INC_06)
    def test_what_split_state_says_of_each(self):
        cfg = {"accounts": {"margin": {"type": "taxable"}},
               "capital_gains_dividends": [{"symbol": "ZZS.TO", "year": 2025, "amount": "all"}]}
        for split, said in (
                (CGD.Box18Split(left_out=[(2, ["cash"]), (3, ["cash", "tfsa"])]),
                 "work/box18.json leaves out [[capital_gains_dividends]] #2 (cash not built), "
                 "#3 (cash, tfsa not built): the run that wrote it was a `tjs run --account`"),
                (CGD.Box18Split(left_out=[(1, [])], pending=True),
                 "work/box18.json applies no [[capital_gains_dividends]] entry: the run that "
                 "wrote it stopped at corp-action elections"),
                (CGD.Box18Split(account_run=True), _ACCOUNT_RUN),
                # (what it left out comes first: the reader's next step)
                (CGD.Box18Split(left_out=[(2, ["cash"])], account_run=True), _LEFT_OUT)):
            with self.subTest(said=said):
                work = self._file(CGD.split_doc(split)).parent
                self.assertEqual(CGD.split_status(work, cfg), (CGD.SPLIT_PARTIAL, said))
                self.assertEqual(CGD.split_state(work, cfg), said)
        work = self._file(CGD.split_doc(CGD.Box18Split())).parent
        self.assertEqual(CGD.split_status(work, cfg), ("", ""))

    @rule(R.CA_INC_06)
    def test_a_record_of_another_shape_is_refused(self):
        from taxjson.lib.json_input import InputFileError
        base = {"schema_version": 1, "rows": [], "native": []}
        for bad in ({"left_out": "2"}, {"left_out": [2]}, {"left_out": [{"entry": "2"}]},
                    {"left_out": [{"entry": 2, "accounts": "cash"}]},
                    {"left_out": [{"entry": True, "accounts": []}]},
                    {"elections_pending": "yes"}, {"account_run": "yes"}, {"account_run": 1}):
            with self.subTest(bad=bad):
                with self.assertRaises(InputFileError) as e:
                    CGD.read_split(self._file({**base, **bad}))
                self.assertIn("do not say which entries the run left out", str(e.exception))


class TestEntriesWithoutBooks(unittest.TestCase):
    """cg_dividends `entries_without_books`: the entries reaching an account
    outside the books, each with those accounts (the one it names; without
    `account`, each it is shared over), and box18_split's `omit`."""

    _CFG = {"accounts": {"margin": {"type": "taxable"}, "cash": {"type": "taxable"},
                         "tfsa": {"type": "sheltered"}},
            "capital_gains_dividends": [
                {"symbol": "ZZS.TO", "year": 2025, "amount": "all", "account": "margin"},
                {"symbol": "ZZS.TO", "year": 2024, "amount": 10.0},
                {"symbol": "ZZT.TO", "year": 2025, "amount": "all", "account": "tfsa"}]}

    def _without(self, cfg, booked):
        return [(e.line, m) for e, m in CGD.entries_without_books(cfg, booked)]

    @rule(R.CA_INC_06)
    def test_which_entries_reach_an_account_without_books(self):
        self.assertEqual(self._without(self._CFG, ["cash", "tfsa"]),
                         [(1, ["margin"]), (2, ["margin"])])
        self.assertEqual(self._without(self._CFG, ["margin", "cash"]), [(3, ["tfsa"])])
        self.assertEqual(self._without(self._CFG, ["tfsa"]),
                         [(1, ["margin"]), (2, ["margin", "cash"])])
        self.assertEqual(self._without(self._CFG, ["margin", "cash", "tfsa"]), [])
        # No account typed: an entry without one is shared over every account.
        untyped = {"accounts": {"a": {}, "b": {}}, "capital_gains_dividends": [
            {"symbol": "ZZS.TO", "year": 2025, "amount": "all"}]}
        self.assertEqual(self._without(untyped, ["a"]), [(1, ["b"])])
        self.assertEqual(self._without({"accounts": {"a": {}}}, []), [])

    @rule(R.CA_INC_06)
    def test_an_omitted_entry_is_left_out_of_the_split(self):
        cfg = {"accounts": {"margin": {"type": "taxable"}},
               "capital_gains_dividends": [
                   {"symbol": "ZZS.TO", "year": 2025, "amount": "all"},
                   {"symbol": "ZZQ.TO", "year": 2025, "amount": "all"}]}
        natives = {"margin": [{"id": "d1", "action": "DIVIDEND", "symbol": "ZZS.TO",
                               "date": "2025-03-10", "currency": "CAD",
                               "net_amount": 100.0}]}
        with self.assertRaises(CGD.CgDividendMapError):
            CGD.box18_split(cfg, natives, date_of=lambda t: t["date"])
        s = CGD.box18_split(cfg, natives, date_of=lambda t: t["date"], omit=[2])
        self.assertEqual([(a, i, r.box18) for (a, i), r in s.rows.items()],
                         [("margin", "d1", 100.0)])
        self.assertEqual(CGD.box18_split(cfg, natives, date_of=lambda t: t["date"],
                                         omit=[1, 2]).rows, {})


class TestAnEntryNoExportNames(unittest.TestCase):
    """TJ-5662: no work/ yet and an entry whose symbol (ZZNONE.US) no export
    of the demo names: a full run refuses it right after the parse, with
    the refusal the box 18 split gives (exit 1), before any account's books
    are built; `tjs run --account ib` leaves it out as before (margin has no
    books), naming it."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _demo(Path(cls._td.name) / "demo", entries=_NOTHING)
        cls.full = cli(cls.root, "run", "--no-input")
        cls.work = sorted(p.name for p in (cls.root / "work").iterdir())
        cls.one = cli(cls.root, "run", "--no-input", "--account", "ib")

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_a_full_run_refuses_it_before_any_book_is_built(self):
        r = self.full
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertIn("taxjson.toml [[capital_gains_dividends]] #1: ZZNONE.US 2024 matches "
                      "no dividend in account 'margin' — check the symbol",
                      " ".join(r.stderr.split()))
        self.assertNotIn("Applying [[capital_gains_dividends]]", r.stderr)
        built = [n for n in self.work if n.endswith(("_raw.json", "_filled.json",
                                                     "_base.json", "_gains.json"))
                 or n == CGD.SPLIT_FILE]
        self.assertEqual(built, [])
        self.assertTrue(any(n.endswith("_detect.diag") for n in self.work), self.work)

    @rule(R.CA_INC_06)
    def test_an_account_run_leaves_it_out_as_before(self):
        r = self.one
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertEqual(r.stderr.count("taxjson.toml [[capital_gains_dividends]] #1 left "
                                        "out: margin not built in this run"), 1,
                         r.stderr[-2000:])
        self.assertNotIn("matches no dividend", r.stderr)


class TestUnnamedEntries(unittest.TestCase):
    """cg_dividends `unnamed_entries` (TJ-5662): an entry is refused early
    only when its symbol's word is in no parsed row's symbol and in no file
    the books are built from (read only when needed); a bare symbol that
    reaches a crypto account not parsed yet is not judged."""

    _CFG = {"accounts": {"margin": {"type": "taxable"},
                         "kr": {"type": "taxable", "crypto": True}},
            "capital_gains_dividends": [
                {"symbol": "ZZS.TO", "year": 2025, "amount": "all", "account": "margin"},
                {"symbol": "ZZQ.TO", "year": 2025, "amount": "all", "account": "margin"}]}

    def _unnamed(self, cfg, symbols, texts=(), **kw):
        return [e.symbol for e in CGD.unnamed_entries(cfg, symbols, lambda: texts, **kw)]

    @rule(R.CA_INC_06)
    def test_the_word_an_export_spells_a_symbol_with(self):
        self.assertEqual([CGD.symbol_word(s) for s in
                          ("PARNT.US", "zzs.to", "BRK-B.US", "F:ZZQZ6", "", ".")],
                         ["PARNT", "ZZS", "BRK", "ZZQZ6", "", ""])

    @rule(R.CA_INC_06)
    def test_a_symbol_a_row_or_a_file_names_is_kept(self):
        self.assertEqual(self._unnamed(self._CFG, ["ZZS.TO"]), ["ZZQ.TO"])
        self.assertEqual(self._unnamed(self._CFG, ["ZZS.TO"], ["DIV,ZZQ,ZZQ CORP"]), [])
        # ticker.map's or a .tt's spelling of the book's symbol.
        self.assertEqual(self._unnamed(self._CFG, [], ["ZZOLD.TO ZZS.TO\n", "zzq.to 1"]), [])
        self.assertEqual(self._unnamed(self._CFG, ["ZZSX.TO"], ["ZZQA"]),
                         ["ZZS.TO", "ZZQ.TO"])

    @rule(R.CA_INC_06)
    def test_the_files_are_read_only_when_the_rows_leave_one(self):
        def unread():
            raise AssertionError("read")
        self.assertEqual(CGD.unnamed_entries(self._CFG, ["ZZS.TO", "ZZQ.TO"], unread), [])
        self.assertEqual(CGD.unnamed_entries({"accounts": {}}, [], unread), [])

    @rule(R.CA_INC_06)
    def test_a_bare_symbol_reaching_an_unparsed_crypto_account_is_not_judged(self):
        cfg = {"accounts": self._CFG["accounts"], "capital_gains_dividends": [
            {"symbol": "ZZC", "year": 2025, "amount": "all"},
            {"symbol": "ZZC.TO", "year": 2025, "amount": "all"},
            {"symbol": "ZZC", "year": 2025, "amount": "all", "account": "margin"}]}
        self.assertEqual(self._unnamed(cfg, [], unparsed_crypto=["kr"]), ["ZZC.TO", "ZZC"])
        self.assertEqual(self._unnamed(cfg, []), ["ZZC", "ZZC.TO", "ZZC"])

    @rule(R.CA_INC_06)
    def test_the_message_is_the_splits(self):
        cfg = {"accounts": {"margin": {"type": "taxable"}}, "capital_gains_dividends": [
            {"symbol": "ZZQ.TO", "year": 2025, "amount": "all"}]}
        (e,) = CGD.unnamed_entries(cfg, [], lambda: ())
        with self.assertRaises(CGD.CgDividendMapError) as cm:
            CGD.box18_split(cfg, {"margin": []}, date_of=lambda t: t["date"])
        self.assertEqual(str(cm.exception), CGD.no_dividend_message(e))


class TestTheNativeBookIsOfTheAccountsKind(unittest.TestCase):
    """The box18 row reads each account's native book of the kind this run
    gives it (crypto: the crypto chain's _filled.json; else the equity
    merge's _raw.json), never the other kind's file an earlier run left (an
    account renamed into the other kind under the same name)."""

    @rule(R.CA_INC_06)
    def test_the_kind_decides_not_the_files_there(self):
        from taxjson.pipeline import run as RUN
        from taxjson.pipeline import stage_table as ST
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            for n in ("a_raw.json", "a_filled.json", "b_raw.json", "b_filled.json"):
                (work / n).write_text('{"transactions": []}\n')
            ctx = ST.StageCtx(work=work, crypto_members=frozenset({"b"}))
            self.assertEqual(RUN._native_book(ctx, "a"), work / "a_raw.json")
            self.assertEqual(RUN._native_book(ctx, "b"), work / "b_filled.json")
            (work / "b_filled.json").unlink()
            self.assertEqual(RUN._native_book(ctx, "b"), work / "b_filled.json")


class TestAnUnnamedEntryWithAnElectionPending(unittest.TestCase):
    """TJ-5662's review: margin defers its PARNT spin-off (its elections.json
    removed) and an entry names a symbol no export spells (ZZNONE.US). A run
    no one can answer the elections in does not refuse the entry early: it
    applies no entry and ends at the elections (exit 3, the block, the
    pending files written), as without the entry. Once the election is
    made, the next run refuses the entry (exit 1) before any book is built."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        top = Path(cls._td.name) / "demo"
        cls.root = _demo(top, entries=_NOTHING)
        elections = top / "inputs" / "margin" / "elections.json"
        shipped = elections.read_bytes()
        elections.unlink()
        cls.pending = cli(cls.root, "run", "--no-input")
        cls.work = sorted(p.name for p in (cls.root / "work").iterdir())
        elections.write_bytes(shipped)
        cls.made = cli(cls.root, "run", "--no-input")

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_the_run_ends_at_its_elections(self):
        r = self.pending
        self.assertEqual(r.returncode, 3, r.stderr[-2000:])
        self.assertRegex(r.stderr[r.stderr.index(_ELECTIONS_BLOCK):],
                         r"\n  tjs elections margin --set \S+=<[a-z0-9_|]+>\n")
        self.assertEqual(r.stderr.count(_AFTER_ELECTIONS), 1, r.stderr[-3000:])
        self.assertNotIn("matches no dividend", r.stderr)
        self.assertIn("margin_pending_elections.json", self.work)
        self.assertIn("pending_elections.json", self.work)

    @rule(R.CA_INC_06)
    def test_after_the_elections_the_entry_is_refused(self):
        r = self.made
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertIn("taxjson.toml [[capital_gains_dividends]] #1: ZZNONE.US 2024 matches "
                      "no dividend in account 'margin' — check the symbol",
                      " ".join(r.stderr.split()))
        self.assertNotIn("Applying [[capital_gains_dividends]]", r.stderr)


def _qt_row(day, action, symbol, desc, qty, price, net):
    """A Questrade row of margin (2025-`day`): a Buy of `qty` at `price`, or
    a DIV of `net`."""
    kind = "Trades" if action == "Buy" else "Dividends"
    gross = -qty * price if action == "Buy" else 0.0
    return (f"2025-{day} 12:00:00 AM,2025-{day} 12:00:00 AM,{action},{symbol},{desc},"
            f"{qty},{price:.2f},{gross:.2f},0.00,{gross if action == 'Buy' else net:.2f},"
            f"CAD,{_ACCTS['margin']},{kind},Individual margin")


def _one_account(root, csv, *, encoding="utf-8", files=(), settings="", accounts="",
                 entries=""):
    """A one-account Questrade project (margin, taxable; no first pass: the
    early check reads the files only), its export `csv` saved in `encoding`,
    each (path, text) of `files` written under the root (its folder made);
    run."""
    (root / "inputs" / "margin").mkdir(parents=True)
    (root / "inputs" / "margin" / "questrade.csv").write_bytes(csv.encode(encoding))
    for rel, text in files:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    (root / "taxjson.toml").write_text(
        '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
        'source_currencies = []\nprovince = "ON"\n' + settings
        + '[accounts.margin]\ntype = "taxable"\n' + accounts + entries)
    return cli(root, "run", "--no-input")


def _entry(symbol, day):
    return (f'\n[[capital_gains_dividends]]\naccount = "margin"\namount  = "all"\n'
            f'date    = 2025-{day}\nsymbol  = "{symbol}"\n')


class TestTheEarlyCheckReadsTheFilesAsTheRunDoes(unittest.TestCase):
    """TJ-5662's review: `_refuse_unnamed_box18` on real files. One entry's
    symbol only ticker.map spells (a GLOBAL rename of the export's ZZOLD.TO
    to ZZS.TO), one only a .tt DIVIDEND line names (ZZT.TO), one only the
    export names, saved as UTF-16 with its BOM (RBC's "Unicode text"; ZZU.TO),
    read as the parsers read it: none is refused, and the run applies each.
    The UTF-16 export read as UTF-8 named no word, and its entry was refused."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = Path(cls._td.name) / "files"
        csv = _QT + "\n".join([
            _qt_row("01-03", "Buy", "ZZOLD.TO", "OLDCO CL A", 1000, 10.0, 0),
            _qt_row("01-06", "Buy", "ZZU.TO", "UTILCO TRUST UNITS", 500, 10.0, 0),
            _qt_row("03-10", "DIV", "ZZOLD.TO", "OLDCO CL A DIST", 0, 0, 100.0),
            _qt_row("04-10", "DIV", "ZZU.TO", "UTILCO TRUST DIST", 0, 0, 20.0)]) + "\n"
        cls.ran = _one_account(
            cls.root, csv, encoding="utf-16",
            files=[("ticker.map", "GLOBAL ZZOLD.TO ZZS.TO\n"),
                   ("inputs/margin/hand.tt",
                    "DIVIDEND 2025-05-12 09:30:00 ZZT.TO 0 CAD 0 30.00\n")],
            entries=_entry("ZZS.TO", "03-10") + _entry("ZZT.TO", "05-12")
            + _entry("ZZU.TO", "04-10"))

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_no_entry_is_refused_and_each_is_applied(self):
        r = self.ran
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        split = CGD.read_split(self.root / "work" / CGD.SPLIT_FILE)
        self.assertEqual(sorted(round(x.box18, 2) for x in split.rows.values()),
                         [20.0, 30.0, 100.0])

    def test_the_words_come_from_every_file_decoded_as_the_parsers_do(self):
        from taxjson.pipeline import run as RUN
        from taxjson.pipeline.config import load_config
        words = " ".join(RUN._input_texts(self.root, load_config(self.root, missing_ok=True)))
        for w in ("ZZOLD", "ZZU", "ZZS", "ZZT"):
            self.assertIn(w, words)

    def test_a_renames_new_symbol_is_a_parsed_symbol(self):
        from taxjson.pipeline import run as RUN
        p = self.root.parent / "margin_questrade.json"
        p.write_text(json.dumps({"transactions": [
            {"action": "SPLIT", "symbol": "ZZOLD.TO", "symbol_new": "ZZNEW.TO"},
            {"action": "DIVIDEND", "symbol": "ZZU.TO"}]}))
        self.assertEqual(sorted(s for s in RUN._parsed_symbols([p]) if s),
                         ["ZZNEW.TO", "ZZOLD.TO", "ZZU.TO"])


class TestTheViewsReadTheBookOfTheAccountsKind(unittest.TestCase):
    """TJ-5662's review: kr is a crypto account and work/ still holds
    kr_raw.json, an equity book an earlier run left, with a ZZS.TO dividend
    the entry (no account: every taxable account) reaches. In `bare` kr has
    no input, so no book of its kind; in `root` it has an empty .tt (no
    trades yet), so a book of its kind with none of kr_raw.json's rows.
    divs-sum takes each account's native book of its kind (lib/cg_dividends
    native_book), as the run's split and the lock do: its box 18 is the
    run's 100.00. Read by the names, kr_raw.json came first, and divs-sum
    said 130.00 beside a lock of 100.00. A taxable account with nothing a
    run builds books from is refused by the filing commands while
    EMPTY_TAXABLE_FOLDER_REFUSED is on (TJ-6002): `bare`'s sum and lock are
    read with it off."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = Path(cls._td.name) / "kinds" / "2025"
        csv = _QT + "\n".join(_ROWS["margin"]) + "\n"
        kw = dict(settings='local_timezone = "America/Toronto"\n',
                  accounts='[accounts.kr]\ntype = "taxable"\ncrypto = true\n',
                  entries='\n[[capital_gains_dividends]]\namount  = "all"\n'
                          'date    = 2025-03-10\nsymbol  = "ZZS.TO"\n')
        stale = json.dumps({"transactions": [
            {"id": "zz-stale-1", "action": "DIVIDEND", "symbol": "ZZS.TO",
             "date": "2025-03-10", "currency": "CAD", "quantity": 0,
             "net_amount": 30.0}]})
        cls.bare = Path(cls._td.name) / "bare" / "2025"
        for root, files in ((cls.root, (("inputs/kr/none.tt", ""),)), (cls.bare, ())):
            r = _one_account(root, csv, files=files, **kw)
            assert r.returncode == 0, r.stderr[-3000:]
            (root / "work" / "kr_raw.json").write_text(stale)
        cls.close = cli(cls.root, "close-year", "--yes")
        cls.lock = json.loads((cls.root / "filed" / "2025.json").read_text())

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_sum_divs_sum_and_the_lock_say_one_box18(self):
        self.assertEqual(self.close.returncode, 0, self.close.stderr[-2000:])
        m = _rows(_json(self.root, "sum"))["margin"]
        self.assertEqual((m["dividend"], m["capital_gains_dividends"]), (100.0, 100.0))
        self.assertEqual(_json(self.root, "divs-sum")["capital_gains_dividends"]["totals"],
                         {"CAD": 100.0})
        self.assertEqual(self.lock["slip_gains"], 100.0)
        self.assertEqual(_sum_income(self.root), _years_income(self.root))

    @rule(R.CA_INC_06)
    def test_the_shared_choice(self):
        from taxjson.pipeline import run as RUN
        work = self.root / "work"
        self.assertEqual(CGD.native_book(work, "kr", True), work / "kr_filled.json")
        # kr's own book, built from its empty .tt: none of kr_raw.json's rows.
        self.assertEqual(json.loads(CGD.native_book(work, "kr", True).read_text())
                         ["transactions"], [])
        self.assertEqual(RUN._native_tx_file(work, "margin", False), work / "margin_raw.json")
        # An account the config does not name: the names probed, as before.
        self.assertEqual(RUN._native_tx_file(work, "kr"), work / "kr_raw.json")

    @rule(R.CA_INC_06)
    def test_an_account_with_no_book_of_its_kind(self):
        from unittest import mock
        from _support.cli_inproc import inproc
        from taxjson.lib import checklist
        self.assertFalse(CGD.native_book(self.bare / "work", "kr", True).is_file())
        got = {}
        saved = dict(os.environ)     # (load_config sets the project's)
        try:
            for refused, cmd, flag in ((True, "divs-sum", "--json"), (False, "divs-sum", "--json"),
                                       (False, "sum", "--json"), (False, "close-year", "--yes")):
                with mock.patch.object(checklist, "EMPTY_TAXABLE_FOLDER_REFUSED", refused):
                    got[refused, cmd] = inproc(self.bare, cmd, flag)
                os.environ.clear()
                os.environ.update(saved)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        for key, (code, _out, err) in got.items():
            self.assertEqual(code, 0, (key, err[-2000:]))
        for refused in (True, False):
            self.assertEqual(json.loads(got[refused, "divs-sum"][1])
                             ["capital_gains_dividends"]["totals"], {"CAD": 100.0})
        m = _rows(json.loads(got[False, "sum"][1]))["margin"]
        self.assertEqual((m["dividend"], m["capital_gains_dividends"]), (100.0, 100.0))
        lock = json.loads((self.bare / "filed" / "2025.json").read_text())
        self.assertEqual(lock["slip_gains"], 100.0)


# The demo's PARNT.US entry without an account: shared over every taxable
# account's PARNT.US dividends of 2024 (margin's 500.00 USD alone).
_PARNT_ANY = '\n[[capital_gains_dividends]]\namount  = 100.00\nsymbol  = "PARNT.US"\nyear    = 2024\n'


class TestTheDemoLockAndAStaleBookOfTheOtherKind(unittest.TestCase):
    """The demo's PARNT.US dividend is in USD in a CAD project: the lock
    records margin's box 18 as the run's split has it, in the base currency
    (135.00 CAD of 100.00 USD), and close-year --details names it on a line
    of its own, apart from rounding (TJ-5660's review). work/ also holds
    crypto_raw.json, an equity book an earlier run left of the crypto
    account (renamed into crypto), with a PARNT.US dividend the entry would
    reach: `tjs sum` takes each account's native book of its kind, as the
    run's split and the lock do (TJ-5662's review). Read by the names,
    crypto_raw.json came first, and `tjs sum` said 67.50 beside a lock of
    135.00."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _demo(Path(cls._td.name) / "demo", entries=_PARNT_ANY)
        r = cli(cls.root, "run", "--no-input")
        assert r.returncode == 0, r.stderr[-2000:]
        (cls.root / "work" / "crypto_raw.json").write_text(json.dumps({"transactions": [
            {"id": "zz-stale-1", "action": "DIVIDEND", "symbol": "PARNT.US",
             "date": "2024-06-14", "currency": "USD", "quantity": 0, "net_amount": 500.0}]}))
        cls.sum = _json(cls.root, "sum")
        cls.close = cli(cls.root, "close-year", "--yes", "--details")
        cls.lock = json.loads((cls.root / "filed" / "2024.json").read_text())

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    @rule(R.CA_INC_06)
    def test_the_lock_records_cad(self):
        self.assertEqual(self.close.returncode, 0, self.close.stderr[-2000:])
        a = self.lock["accounts"]
        self.assertEqual(a["margin"]["capital_gains_dividends"], 135.0)
        self.assertEqual({n: v["capital_gains_dividends"] for n, v in a.items()
                          if n != "margin"}, {n: 0.0 for n in a if n != "margin"})
        self.assertEqual(self.lock["slip_gains"], 135.0)

    @rule(R.CA_INC_06)
    def test_sum_agrees_with_the_lock(self):
        self.assertEqual({n: r["capital_gains_dividends"] for n, r in _rows(self.sum).items()
                          if r["capital_gains_dividends"]}, {"margin": 135.0})
        self.assertEqual(self.sum["totals"]["capital_gains_dividends"], 135.0)
        self.assertEqual(_sum_income(self.root), _years_income(self.root))

    def test_close_year_details_say_box18_apart_from_rounding(self):
        lines = self.close.stdout.splitlines()
        self.assertEqual([ln.split()[:3] for ln in lines if ln.split()[:2] == ["Box", "18:"]],
                         [["Box", "18:", "135.00"]], self.close.stdout)
        self.assertFalse(any("box 18" in ln.lower() for ln in lines
                             if ln.split()[:1] == ["Rounding:"]), self.close.stdout)


def _closed(top, entries=_ENTRIES):
    """`_project` in `top`/2025 closed (close-year --yes --details): (root,
    the close-year result, its lock)."""
    root = _project(top / "2025", ("margin", "cash"), entries=entries)
    r = cli(root, "close-year", "--yes", "--details")
    assert r.returncode == 0, r.stdout + r.stderr[-2000:]
    return root, r, json.loads((root / "filed" / "2025.json").read_text())


def _sum_income(root):
    """`tjs sum`'s taxable SUBTOTAL income: DIVIDEND (box 18 out) and PIL."""
    sub = _json(root, "sum")["subtotals"]["taxable"]
    return round(sub["dividend"] + sub["pil"], 2)


def _years_totals(root):
    """`tjs years --json`'s `totals` of the year `root` is."""
    (y,) = [y for y in _json(root, "years")["years"] if str(y["year"]) == root.name]
    return y["totals"]


def _years_income(root):
    return _years_totals(root)["income"]


def _amend(root, old, new):
    """taxjson.toml's `old` text made `new`, then `tjs run` (the filed-year
    check warns; exit 0)."""
    p = root / "taxjson.toml"
    text = p.read_text()
    assert text.count(old) == 1, old
    p.write_text(text.replace(old, new))
    r = cli(root, "run", "--no-input")
    assert r.returncode == 0, r.stderr[-2000:]


class TestTheLockLeavesBox18OutOfIncome(unittest.TestCase):
    """TJ-5660: close-year records each account's box 18 beside its gross
    dividend (`capital_gains_dividends`, from the run's split); its Income
    and `tjs years`' leave it out as `tjs sum`'s taxable SUBTOTAL does, and
    check-filed compares it. A lock closed before (no such key) checks as it
    did: the gross on both sides, no box 18."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.top = Path(cls._td.name) / "top"
        cls.root, cls.close, cls.lock = _closed(cls.top)
        cls.check = cli(cls.root, "check-filed")

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def _copy(self, name):
        shutil.copytree(self.top, Path(self._td.name) / name)
        return Path(self._td.name) / name / "2025"

    @rule(R.CA_INC_06)
    def test_the_lock_records_each_accounts_box18_beside_the_gross(self):
        a = self.lock["accounts"]
        self.assertEqual((a["margin"]["capital_gains_dividends"],
                          a["cash"]["capital_gains_dividends"]), (140.0, 0.0))
        self.assertEqual((a["margin"]["dividend"], a["cash"]["dividend"]), (200.0, 50.0))
        self.assertEqual(self.lock["totals"]["income"], 250.0)
        self.assertNotIn("capital_gains_dividends", self.lock["totals"])
        self.assertEqual(self.lock["slip_gains"], 140.0)

    @rule(R.CA_INC_06)
    def test_close_year_years_and_sum_say_one_income(self):
        self.assertEqual(_sum_income(self.root), 110.0)
        self.assertEqual(_years_income(self.root), 110.0)
        # Beside it, the box 18 it leaves out: the net, said (schema 3).
        self.assertEqual(_years_totals(self.root)["capital_gains_dividends"], 140.0)
        (line,) = [ln for ln in self.close.stdout.splitlines()
                   if ln.split()[:1] == ["Income:"]]
        self.assertEqual(line.split()[-1], "110.00", self.close.stdout)

    def test_close_year_details_say_box18_on_a_line_of_its_own(self):
        lines = self.close.stdout.splitlines()
        (b18,) = [ln for ln in lines if ln.split()[:2] == ["Box", "18:"]]
        self.assertEqual(b18.split()[2], "140.00", self.close.stdout)
        self.assertIn("140.00 T5 capital-gains dividends, out of Income as in `tjs sum`",
                      " ".join(self.close.stdout.split()))
        # Income and the lock's total are 140.00 apart, all of it box 18: no cents.
        self.assertFalse([ln for ln in lines if ln.split()[:1] == ["Rounding:"]], self.close.stdout)

    @rule(R.CA_INC_06)
    def test_check_filed_agrees(self):
        self.assertEqual(self.check.returncode, 0, self.check.stdout + self.check.stderr)
        self.assertIn("filed 2025: OK", self.check.stdout + self.check.stderr)

    @rule(R.CA_INC_06)
    def test_a_moved_entry_drifts_on_box18_alone(self):
        root = self._copy("moved")
        _amend(root, "amount  = 40.00", "amount  = 30.00")
        r = cli(root, "check-filed")
        said = " ".join((r.stdout + r.stderr).split())
        self.assertEqual(r.returncode, 1, said[-2000:])
        self.assertIn("margin: capital_gains_dividends filed 140.00 -> now 130.00", said)
        self.assertNotIn("margin: dividend filed", said)
        self.assertNotIn("margin: income filed", said)

    @rule(R.CA_INC_06)
    def test_a_lock_closed_before_keeps_its_meaning(self):
        root = self._copy("old")
        p = root / "filed" / "2025.json"
        lock = json.loads(p.read_text())
        for a in lock["accounts"].values():
            del a["capital_gains_dividends"]
        p.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
        self.assertEqual(_years_income(root), 250.0)
        # The gross, said: no box 18 left out (`tjs years --json` schema 3).
        self.assertIsNone(_years_totals(root)["capital_gains_dividends"])
        _amend(root, "amount  = 40.00", "amount  = 30.00")
        r = cli(root, "check-filed")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("filed 2025: OK", r.stdout + r.stderr)
        self.assertNotIn("capital_gains_dividends", r.stdout + r.stderr)


class TestALockWithoutEntries(unittest.TestCase):
    """TJ-5660: without [[capital_gains_dividends]] the lock records no box
    18 key, and its income, `tjs years`' and `tjs sum`'s are the gross."""

    @rule(R.CA_INC_06)
    def test_nothing_of_box18_is_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            root, close, lock = _closed(Path(d) / "top", entries="")
            self.assertNotIn("capital_gains_dividends", json.dumps(lock))
            self.assertNotIn("slip_gains", lock)
            self.assertEqual(lock["totals"]["income"], 250.0)
            self.assertEqual((_sum_income(root), _years_income(root)), (250.0, 250.0))
            self.assertIsNone(_years_totals(root)["capital_gains_dividends"])
            r = cli(root, "check-filed")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestLockBox18Figures(unittest.TestCase):
    """filed_locks: income_as_summed takes each account's box 18 out when the
    lock records it; a damaged one is a damaged lock; box18_now adds the
    figure only to the check of a lock that records it."""

    @rule(R.CA_INC_06)
    def test_income_as_summed(self):
        from taxjson.lib import filed_locks as FL
        new = {"accounts": {"m": {"dividend": 200.0, "pil": 1.0,
                                  "capital_gains_dividends": 140.0},
                            "c": {"dividend": 50.0, "capital_gains_dividends": 0.0}}}
        self.assertEqual(FL.income_as_summed(new), 111.0)
        old = {"accounts": {"m": {"dividend": 200.0, "pil": 1.0}, "c": {"dividend": 50.0}}}
        self.assertEqual(FL.income_as_summed(old), 251.0)
        # What `tjs years --json` says beside the income: the box 18 left
        # out, or None for a lock that records none (its income the gross).
        self.assertEqual(FL.box18_left_out(new), 140.0)
        self.assertIsNone(FL.box18_left_out(old))
        self.assertEqual(FL.box18_left_out({"accounts": {"c": {"dividend": 50.0,
                                                               "capital_gains_dividends": 0.0}}}), 0.0)
        new["accounts"]["c"]["capital_gains_dividends"] = "x"
        self.assertIsNone(FL.income_as_summed(new))
        self.assertIn("accounts.c.capital_gains_dividends", FL.lock_shape_problem(
            {"year": 2025, "accounts": new["accounts"]}, 2025) or "")

    @rule(R.CA_INC_06)
    def test_box18_now_only_for_a_lock_that_records_it(self):
        from taxjson.lib import filed_locks as FL
        cfg = {"accounts": {"m": {"type": "taxable"}}}
        cur = {"m": {"dividend": 200.0}, "gone": None}
        FL.box18_now({"accounts": {"m": {"dividend": 200.0}}}, cfg, Path("/nonexistent"),
                     2025, cur)
        self.assertEqual(cur, {"m": {"dividend": 200.0}, "gone": None})
        # Recorded, and no entry now: 0 for each recomputed account (a drift).
        FL.box18_now({"accounts": {"m": {"capital_gains_dividends": 140.0}}}, cfg,
                     Path("/nonexistent"), 2025, cur)
        self.assertEqual(cur, {"m": {"dividend": 200.0, "capital_gains_dividends": 0.0},
                               "gone": None})

    @rule(R.CA_INC_06)
    def test_the_locks_reader_refuses_the_split_of_a_run_that_was_no_full_one(self):
        # box18_of_run: what close-year records and check-filed compares.
        # A full run's split by account; the split of a `tjs run --account`
        # (whether or not it left an entry out) or of a run stopped at
        # corp-action elections refused, naming the file (it was read as a
        # whole one).
        from taxjson.lib import filed_locks as FL
        from taxjson.lib.json_input import InputFileError
        cfg = {"accounts": {"m": {"type": "taxable"}, "c": {"type": "taxable"}},
               "capital_gains_dividends": [{"symbol": "ZZS.TO", "year": 2025, "amount": "all"}]}
        rows = {(a, "r1"): CGD.Box18Row(a, "r1", "ZZS.TO", "CAD", "2025-03-10", amount, part, True)
                for a, amount, part in (("m", 100.0, 40.0), ("c", 50.0, 20.0))}
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)

            def write(**what):
                (work / CGD.SPLIT_FILE).write_text(json.dumps(CGD.split_doc(
                    CGD.Box18Split(rows=dict(rows), native=dict(rows), **what))))
            write()
            self.assertEqual(FL.box18_of_run(cfg, work, 2025), {"m": 40.0, "c": 20.0})
            self.assertEqual(FL.box18_of_run(cfg, work, 2024), {})
            for what in ({"account_run": True}, {"left_out": [(1, ["c"])], "account_run": True},
                         {"left_out": [(1, [])], "pending": True}):
                with self.subTest(split=what):
                    write(**what)
                    with self.assertRaises(InputFileError) as e:
                        FL.box18_of_run(cfg, work, 2025)
                    self.assertIn(f"{work / CGD.SPLIT_FILE}: the T5 box 18 split of a run "
                                  "that was no full run", str(e.exception))
                    # (close-year's and check-filed's readers stand on it)
                    with self.assertRaises(InputFileError):
                        FL.record_box18(cfg, work, 2025, {"m": {}, "c": {}})
                    with self.assertRaises(InputFileError):
                        FL.box18_now({"accounts": {"m": {"capital_gains_dividends": 40.0}}},
                                     cfg, work, 2025, {"m": {}})
            # Without an entry no split is read, whatever is there.
            self.assertIsNone(FL.box18_of_run({"accounts": cfg["accounts"]}, work, 2025))


if __name__ == "__main__":
    unittest.main()
