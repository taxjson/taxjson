"""TJ-5621: the T5 box 18 capital-gains dividends [[capital_gains_dividends]]
names come from one split (lib/cg_dividends.box18_split), so divs-sum, the
estimate, carryover (and close-year) and slip-audit give one figure, and an
account without an entry keeps its dividends. A base book holding a named
row that is missing stops carryover with exit 2, naming the book and `tjs
run`, as an unreadable one stops the estimate: carryover left the box 18
out of the year's net without a word (tax-logic CA-INC-06).

All data is synthetic (made-up tickers and account numbers).
"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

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
}
# All of margin's Mar-10 payment and 40.00 of its Apr-10 one: 140.00 of
# box 18 in margin; cash's 50.00 (same security, same day) stays a dividend.
_ENTRIES = ('\n[[capital_gains_dividends]]\naccount = "margin"\n'
            'amount  = "all"\ndate    = 2025-03-10\nsymbol  = "ZZS.TO"\n'
            '\n[[capital_gains_dividends]]\naccount = "margin"\n'
            'amount  = 40.00\ndate    = 2025-04-10\nsymbol  = "ZZS.TO"\n')


def _project(root, accounts):
    for acct in accounts:
        (root / "inputs" / acct).mkdir(parents=True)
        (root / "inputs" / acct / "questrade.csv").write_text(
            _QT + "\n".join(_ROWS[acct]) + "\n")
    (root / "taxjson.toml").write_text(
        '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
        'source_currencies = []\nprovince = "ON"\n'
        + "".join(f'[accounts.{a}]\ntype = "taxable"\n' for a in accounts))
    r = cli(root, "run", "--no-input")
    assert r.returncode == 0, r.stderr[-2000:]
    # Added after the run: only the income views read the table.
    with (root / "taxjson.toml").open("a") as f:
        f.write(_ENTRIES)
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
    2) where it skipped the account's box 18 without a word. The estimate
    and close-year stop before, on books older than the last full run;
    their box 18 reader stops the same way. A missing book with no named
    row is not asked for."""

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

    def _says_missing(self, code, err, acct="margin"):
        self.assertEqual(code, 2, err[-2000:])
        text = " ".join(err.split())
        self.assertIn(f"work/{acct}_base.json is missing", text)
        self.assertEqual(text.count(f"{acct}_base.json"), 1, text)
        self.assertIn("[[capital_gains_dividends]]", text)
        self.assertIn("`tjs run`", text)

    @rule(R.CA_INC_06)
    def test_carryover_stops_naming_the_book(self):
        r = cli(self._without("margin"), "carryover")
        self._says_missing(r.returncode, r.stderr.split("error:", 1)[-1])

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
    def test_their_box18_readers_stop_naming_the_book(self):
        import contextlib
        import io
        from taxjson.cli import file as cli_file
        from taxjson.cli import summaries as cli_summaries
        root = self._without("margin")
        calls = (
            ("estimate", lambda: cli_summaries._box18_into_estimate(
                root, {"div_ca": 200.0, "div_foreign": 0.0},
                ["margin", "cash"], 2025, {})),
            ("carryover, close-year",
             lambda: cli_file._box18_by_year(root, ["margin", "cash"])))
        for name, call in calls:
            with self.subTest(reader=name):
                err = io.StringIO()
                with contextlib.redirect_stderr(err), \
                        self.assertRaises(SystemExit) as cm:
                    call()
                self._says_missing(cm.exception.code, err.getvalue())

    @rule(R.CA_INC_06)
    def test_a_book_with_no_named_row_is_not_asked_for(self):
        root = self._without("cash")
        r = cli(root, "carryover")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertNotIn("is missing", r.stderr)
        rows = {x["year"]: x for x in json.loads(cli(
            root, "carryover", "--json").stdout)["rows"]}
        self.assertAlmostEqual(rows[2025]["slip_gains"], 140.0)


if __name__ == "__main__":
    unittest.main()
