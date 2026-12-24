"""A `.sum`'s INCOME SUMMARY counts each dividend and payment in lieu at
its gains file's figure, one source with the ticker table above it, `tjs
sum`, the estimate and the year's lock (backlog TJ-6138, the owner's
decision of 2026-12-22): it added the base book's six places, the other
views the gains file's four, a cent apart near a half cent. At the
tests' four-place rates (fx4, USD 1.3457) a USD 0.94 dividend is 1.264958
in the base book and 1.2650 in the gains file: beside a CAD 13.51 one the
INCOME SUMMARY read 1.26 and 14.77, the ticker table 1.27 and 14.78. A
row a [[capital_gains_dividends]] entry names whole counts at its part
either way (TJ-6106). Its TAX and interest rows, which the gains file
does not hold, are still the base book's. The account's report.json
gives the same figures. The two fields it reads go through the row
checks first: a damaged one is the file's error, not a traceback.

Synthetic data only: made-up tickers and accounts, amounts under 1,000.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import _hermetic
import _paths
from _support.suite_projects import accounts_files_project
from taxjson.lib.dispatch import python_module_argv


def _div(day, sym, cur, amount):
    return f"DIVIDEND {day} 09:30:00 {sym} 0 {cur} 0 {amount}\n# aaa\n"


ORDINARY = _div("2025-06-12", "ZZX.US", "USD", "0.94")
WHOLE = ('[[capital_gains_dividends]]\nsymbol = "ZZQ.US"\nyear = 2025\namount = "all"\n')


class TestOneFigure(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.env = dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
                        **_hermetic.home_env(str(self.tmp / "home"), "fx4"))
        self.env["PYTHONPATH"] = os.pathsep.join(
            [str(_paths.SRC)] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))

    def _run(self, name, rows, entries=""):
        """A taxable account aaa of `rows`, USD a source currency, run
        under the fx4 HOME (the rate file is read where the process
        starts): (the .sum's ticker table TOTAL, its INCOME SUMMARY rows
        {symbol: gross div}, SUBTOTAL and TOTAL NET INCOME, the report's)."""
        root = accounts_files_project(self.tmp / name, accounts={"aaa": "taxable"},
                                      files={"aaa/d.tt": rows},
                                      settings='province = "ON"\n' + entries)
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text().replace("source_currencies = []",
                                                 'source_currencies = ["USD"]'))
        r = subprocess.run(python_module_argv("taxjson.bin.taxjson_run",
                                              ["-C", str(root), "run", "--no-input"]),
                           capture_output=True, text=True, env=self.env,
                           stdin=subprocess.DEVNULL, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout[-1000:] + r.stderr[-1000:])
        text = (root / "reports" / "aaa.sum").read_text()
        head, income = text.split("INCOME SUMMARY", 1)
        table = [ln.split() for ln in head.splitlines()]
        rows = [ln.split() for ln in income.splitlines()]
        report = json.loads((root / "work" / "aaa_report.json").read_text())
        stats = report["income"]["ticker_stats"]
        return ([w[1] for w in table if w[:1] == ["TOTAL"] and w[1][0].isdigit()],
                {w[0]: w[1] for w in rows if w and w[0].startswith("ZZ")},
                [w[-1] for w in rows if w[:1] in (["SUBTOTAL"], ["TOTAL"])],
                {s: round(c["div"], 6) for s, by in stats.items() for c in by.values()})

    def test_the_income_summary_reads_the_gains_files_figure(self):
        got = self._run("p", ORDINARY + _div("2025-07-12", "ZZY.TO", "CAD", "13.51"))
        self.assertEqual(got, (["14.78"], {"ZZX.US": "1.27", "ZZY.TO": "13.51"},
                               ["14.78", "14.78"], {"ZZX.US": 1.265, "ZZY.TO": 13.51}))

    def test_a_row_named_whole_counts_at_its_part(self):
        # USD 10.04 named whole: 13.510828 in the base book, its part 13.51.
        got = self._run("w", ORDINARY + _div("2025-05-12", "ZZQ.US", "USD", "10.04"), WHOLE)
        self.assertEqual(got, (["14.78"], {"ZZQ.US": "13.51", "ZZX.US": "1.27"},
                               ["14.78", "14.78"], {"ZZQ.US": 13.51, "ZZX.US": 1.265}))


class TestADamagedFigure(unittest.TestCase):
    """The two fields it reads, on the rows the book holds, go through the
    row checks first, as the §263(h) share's: a damaged one is the file's
    one-line error (exit 2), where it read nothing; a row the book does not
    hold is not read."""

    def test_a_damaged_dividend_of_a_row_the_book_holds_is_the_files_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "taxjson.toml").write_text('[settings]\ncountry = "canada"\n')
            (root / "work").mkdir()
            row = {"id": "99900001", "action": "DIVIDEND", "symbol": "ZZQ", "date": "2025-03-14",
                   "currency": "CAD", "gross_amount": 10.0, "net_amount": 10.0}
            book = root / "work" / "aaa_base.json"
            book.write_text(json.dumps({"transactions": [row]}))
            gains = root / "work" / "aaa_gains.json"
            env = dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
                       **_hermetic.home_env(str(root / "home")))
            env["PYTHONPATH"] = os.pathsep.join(
                [str(_paths.SRC)] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))
            got = {}
            # The book's row, then a row the book does not hold (not read).
            for gains_id in ("99900001", "99900002"):
                gains.write_text(json.dumps({"transactions": [dict(row, id=gains_id, dividend="abc")]}))
                r = subprocess.run(python_module_argv("taxjson.bin.taxjson_sum_income",
                                                      ["--gains", str(gains), str(book)]),
                                   capture_output=True, text=True, env=env, cwd=root,
                                   stdin=subprocess.DEVNULL, timeout=300)
                got[gains_id] = (r.returncode, r.stderr)
        code, err = got["99900001"]
        self.assertEqual(code, 2, err)
        self.assertIn("aaa_gains.json", err)
        self.assertIn("dividend is 'abc', not a number", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(got["99900002"], (0, ""))

    def test_a_missing_or_null_figure_is_refused(self):
        # Read as 0.00 before, exit 0: the row's own figure, missing or
        # null, is the file's one-line error too.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "taxjson.toml").write_text('[settings]\ncountry = "canada"\n')
            (root / "work").mkdir()
            row = {"id": "99900001", "action": "DIVIDEND", "symbol": "ZZQ", "date": "2025-03-14",
                   "currency": "CAD", "gross_amount": 10.0, "net_amount": 10.0}
            book = root / "work" / "aaa_base.json"
            book.write_text(json.dumps({"transactions": [row]}))
            gains = root / "work" / "aaa_gains.json"
            env = dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
                       **_hermetic.home_env(str(root / "home")))
            env["PYTHONPATH"] = os.pathsep.join(
                [str(_paths.SRC)] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))
            got = []
            for g in (dict(row, dividend=None), dict(row)):
                gains.write_text(json.dumps({"transactions": [g]}))
                r = subprocess.run(python_module_argv("taxjson.bin.taxjson_sum_income",
                                                      ["--gains", str(gains), str(book)]),
                                   capture_output=True, text=True, env=env, cwd=root,
                                   stdin=subprocess.DEVNULL, timeout=300)
                got.append((r.returncode, "dividend is missing or null" in r.stderr,
                            "Traceback" in r.stderr))
        self.assertEqual(got, [(2, True, False), (2, True, False)])

if __name__ == "__main__":
    unittest.main()
