"""The lines of reports/*.sum the run-state check counts are written and
read from one definition (lib/sum_lines): the validation verdict every
account's .sum holds and an export that parsed to nothing. `tjs
checklist`'s run-clean step (lib/checklist `d_run_clean`) read them with
patterns of its own against the stages' f-strings, so a line reworded on
one side read as clean in every `books_state` key, the views' warning and
close-year's refusal; a crypto account's failed validation (taxjson-
validate's words, not merge2's) and an export whose name holds a space
read as clean already.

Each line here is written by its real writer (taxjson-merge2 --validate,
taxjson-validate, taxjson-convert-currency, a `tjs run` of an export that
parses to no row), folded into the account's .sum as the run folds it
(pipeline/diagnostics `collect_diagnostics`), and read by run-clean. A
line reworded on either side alone reads as a count unknown, never as
clean; so does a report that cannot be read. Synthetic data only."""
import io
import json
import os
import re
import subprocess
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import _paths
from _support.cli_command_runs import _tjs
from _support.cli_inproc import inproc
from _support.filing_run_record import list_books
from _support.suite_projects import settings_files_project
from _tmpfiles import private_dir

from taxjson.bin import taxjson_convert_currency as CC
from taxjson.cli import books_checks
from taxjson.lib import checklist as cl
from taxjson.lib import sum_lines as SL
from taxjson.lib.dispatch import python_module_argv
from taxjson.pipeline.config import load_config
from taxjson.pipeline.diagnostics import collect_diagnostics

# A made-up purchase; `price` -10 is one the validator counts as an error.
_ROW = {"action": "BUYSELL", "date": "2025-02-28", "date_settle": "2025-03-03",
        "time": "10:00:00", "symbol": "ZZQA.TO", "quantity": 10.0, "price": 10.0,
        "net_amount": -100.0, "fee": 0.0, "currency": "CAD", "account": "margin",
        "id": "a1"}
# A made-up coin the price lookup left at 0: taxjson-validate's
# --require-prices error, the crypto path's.
_UNPRICED = {"action": "BUYSELL", "date": "2025-02-03", "date_settle": "2025-02-03",
             "time": "10:00:00", "symbol": "ZZQK", "quantity": 1.0, "price": 0.0,
             "net_amount": 0.0, "fee": 0.0, "currency": "CAD", "account": "coins",
             "id": "c1"}
_UNKNOWN = "no validation verdict in reports/{name}.sum — its validation errors are unknown"
_QT_HEADER = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,"
              "Gross Amount,Commission,Net Amount,Currency,Activity Type,Account #,"
              "Account Type\n")
# A made-up Questrade row of an activity that books nothing.
_QT_NOTHING = ("2025-03-03 12:00:00 AM,2025-03-03 12:00:00 AM,ZZZ,ZZE.TO,SOMETHING NEW,"
               "0,0,0,0,0,CAD,Other,99900099,Individual margin\n")


def _project(name: str = "margin", crypto: bool = False) -> Path:
    """A 2025 Canadian project of one taxable account, `name`, with a base
    book of no rows in work/ (a taxable account with no books and no
    activity input is refused, TJ-6002), listed as the run's (a book no run
    lists is refused, TJ-6185), and an empty reports/."""
    root = settings_files_project(
        Path(private_dir(prefix="taxjson-sum-lines-")),
        accounts=f'[accounts.{name}]\ntype = "taxable"\n' + ("crypto = true\n" if crypto else ""))
    (root / "work").mkdir()
    (root / "work" / f"{name}_base.json").write_text('{"transactions": []}', encoding="utf-8")
    list_books(root)
    (root / "reports").mkdir()
    return root


def _tool(module: str, *argv: str, cwd: Path) -> subprocess.CompletedProcess:
    """A taxjson tool as the run starts one: its stdout and stderr."""
    env = dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
               PYTHONPATH=str(_paths.SRC))
    return subprocess.run(python_module_argv(f"taxjson.bin.{module}", list(argv)), cwd=cwd,
                          capture_output=True, text=True, env=env, timeout=300,
                          stdin=subprocess.DEVNULL, check=False)


def _book(root: Path, *rows: dict) -> str:
    p = root / "book.json"
    p.write_text(json.dumps({"transactions": list(rows)}), encoding="utf-8")
    return p.name


def _fold(root: Path, account: str, diag: str, text: str, *, edit=None) -> str:
    """`text` (a stage's captured output) as work/<diag>, folded into the
    account's reports/<account>.sum as the run folds it; `edit` rewrites
    the report after."""
    (root / "work" / diag).write_text(text, encoding="utf-8")
    report = "DIAGNOSTICS\n" + collect_diagnostics(root / "work", account) + "\n"
    if edit:
        report = edit(report)
    (root / "reports" / f"{account}.sum").write_text(report, encoding="utf-8")
    return report


def _run_clean(root: Path) -> cl.Result:
    cfg = load_config(root)
    cl.record_input_fingerprint(root, cfg)
    return cl.d_run_clean(cl.Ctx(root, cfg, 2025, date.today(), lambda *a, **k: (0, "", "")))


def _merge2(root: Path, row: dict) -> str:
    r = _tool("taxjson_merge2", "--validate", _book(root, row), cwd=root)
    assert r.returncode == 0, r.stderr[-2000:]
    return r.stderr


class TestEachWritersLinesReadBack(unittest.TestCase):

    def test_merge2s_passed_line(self):
        root = _project()
        report = _fold(root, "margin", "margin_base.json.diag", _merge2(root, _ROW))
        self.assertIn(SL.passed_line("<merged>", 1), report)
        res = _run_clean(root)
        self.assertEqual((res.status, res.problems), ("done", []), res.detail)

    def test_merge2s_errors_line(self):
        root = _project()
        report = _fold(root, "margin", "margin_base.json.diag",
                       _merge2(root, dict(_ROW, price=-10.0, net_amount=100.0)))
        self.assertIn(SL.errors_line(1, 1), report)
        res = _run_clean(root)
        self.assertEqual(res.problems, ["1 validation error(s) in reports/*.sum"], res.detail)

    def test_a_crypto_accounts_failed_validation(self):
        # taxjson-validate says it in words of its own, and its error
        # header is no line the .sum keeps: the account read as clean.
        root = _project("coins", crypto=True)
        r = _tool("taxjson_validate", "--require-prices", _book(root, _UNPRICED), cwd=root)
        self.assertEqual(r.returncode, 1, r.stderr)
        report = _fold(root, "coins", "coins_validate.diag", r.stdout + r.stderr)
        self.assertIn(SL.failed_text(1), report)
        self.assertEqual(_run_clean(root).problems, ["1 validation error(s) in reports/*.sum"])

    def test_a_crypto_accounts_passed_validation(self):
        root = _project("coins", crypto=True)
        r = _tool("taxjson_validate", "--require-prices",
                  _book(root, dict(_UNPRICED, price=5.0, net_amount=-5.0)), cwd=root)
        self.assertEqual(r.returncode, 0, r.stderr)
        report = _fold(root, "coins", "coins_validate.diag", r.stdout + r.stderr)
        self.assertIn(SL.passed_line("book.json", 1), report)
        self.assertEqual(_run_clean(root).status, "done")

    def test_convert_currencys_default_rate_rows(self):
        root = _project("coins", crypto=True)
        issues = {"TX c1 (BUYSELL ZZQK 2025-02-03)": ["FX: a made-up default-rate row"]}
        out = io.StringIO()
        with mock.patch.object(CC, "fallback_validation_issues", return_value=issues):
            self.assertEqual(CC.emit_fallback_validation("CAD", None, stream=out), 1)
        report = _fold(root, "coins", "coins_base.json.diag", out.getvalue())
        self.assertIn(SL.errors_line(1, 1), report)
        self.assertEqual(_run_clean(root).problems, ["1 validation error(s) in reports/*.sum"])

    def test_an_export_that_parsed_to_nothing_named_with_a_space(self):
        # taxjson-brokerage's warning, in a real run: the file's name was
        # read up to its first space, so the books read as clean.
        root = _project()
        (root / "inputs" / "margin").mkdir(parents=True)
        (root / "inputs" / "margin" / "q export.csv").write_text(
            _QT_HEADER + _QT_NOTHING, encoding="utf-8")
        (root / "inputs" / "margin" / "trades.tt").write_text(
            "BUYSELL 2025-01-06 10:00:00 ZZQA.TO 10 CAD 100.00 -1000.00 0\n", encoding="utf-8")
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertIn(SL.zero_rows_line("q export.csv"),
                      (root / "reports" / "margin.sum").read_text(encoding="utf-8"))
        self.assertEqual(books_checks._run_state_problems(root, load_config(root)),
                         ["q export.csv parsed to 0 transactions (its rows are not in the "
                          "books)"])


class TestACountUnknownIsNeverClean(unittest.TestCase):
    """A verdict reworded on one side alone, or none, or a report that
    cannot be read: not clean, in run-clean and in `books_state`."""

    def _unknown(self, root: Path, name: str = "margin") -> None:
        res = _run_clean(root)
        self.assertEqual(res.status, "attention", res.detail)
        self.assertIn(_UNKNOWN.format(name=name), res.problems)
        state = books_checks.books_state(books_checks._run_state_problems(root,
                                                                          load_config(root)))
        self.assertEqual(state["clean"], False)
        self.assertIn({"kind": "no-verdict", "text": _UNKNOWN.format(name=name)},
                      state["problems"])

    def test_the_writers_passed_line_reworded(self):
        root = _project()
        _fold(root, "margin", "margin_base.json.diag", _merge2(root, _ROW),
              edit=lambda t: t.replace("transactions validated.", "transactions checked."))
        self._unknown(root)

    def test_the_writers_errors_line_reworded(self):
        root = _project()
        _fold(root, "margin", "margin_base.json.diag",
              _merge2(root, dict(_ROW, price=-10.0, net_amount=100.0)),
              edit=lambda t: t.replace("1 error(s) across", "1 problem(s) across"))
        self._unknown(root)

    def test_the_readers_words_changed(self):
        # The writer as it is, the reader's patterns of other words: what
        # it cannot recognize is unknown, never 0.
        root = _project()
        _fold(root, "margin", "margin_base.json.diag", _merge2(root, _ROW))
        other = re.compile(r"(?P<errors>\d+) rows? (?:passed|failed) validation")
        with mock.patch.multiple(SL, _PASSED=other, _ERRORS=other, _FAILED=other):
            self._unknown(root)

    def test_no_verdict_at_all(self):
        root = _project()
        (root / "reports" / "margin.sum").write_text("DIAGNOSTICS\nwarning: something else\n",
                                                     encoding="utf-8")
        self._unknown(root)

    def test_a_report_that_cannot_be_read(self):
        root = _project()
        (root / "reports" / "margin.sum").mkdir()
        res = _run_clean(root)
        self.assertEqual(res.status, "attention", res.detail)
        self.assertIn("cannot read reports/margin.sum — its validation errors are unknown",
                      res.problems)


class TestTheRunsOwnCheckOfAMergedBook(unittest.TestCase):
    """merge2's verdict reworded on the writer's side alone: `tjs run`
    warns that the merged books' validation errors are unknown, and `tjs
    run --strict` stops on it; both read no verdict as no error."""

    def test_no_verdict_is_a_warning_and_a_strict_stop(self):
        def reworded(source, n):
            return f"OK: {source}: {n} transactions checked."
        for flags, code in (((), 0), (("--strict",), 1)):
            with self.subTest(flags=flags):
                root = _project()
                (root / "inputs" / "margin").mkdir(parents=True)
                (root / "inputs" / "margin" / "trades.tt").write_text(
                    "BUYSELL 2025-01-06 10:00:00 ZZQA.TO 10 CAD 100.00 -1000.00 0\n",
                    encoding="utf-8")
                with mock.patch.object(SL, "passed_line", side_effect=reworded):
                    got, _out, err = inproc(root, "run", "--no-input", *flags)
                said = " ".join(err.split())
                self.assertEqual(got, code, err[-2000:])
                self.assertIn("margin: no validation verdict in work/margin_base.json.diag — "
                              "the merged books' validation errors are unknown", said)
                if flags:
                    self.assertIn("--strict: margin: no validation verdict", said)


class TestTheDefinition(unittest.TestCase):

    def test_each_line_reads_back(self):
        self.assertEqual(SL.validation_errors(SL.errors_line(3, 2)), 3)
        self.assertEqual(SL.validation_errors(SL.passed_line("<merged>", 7)), 0)
        self.assertEqual(SL.validation_errors("taxjson-validate: error: " + SL.failed_text(2)), 2)
        self.assertIsNone(SL.validation_errors(""))
        self.assertEqual(SL.empty_exports(SL.zero_rows_line("a b.csv") + " (9 bytes input)\n"
                                          + SL.zero_rows_line("a b.csv") + "\n"), ["a b.csv"])

    def test_a_crypto_accounts_conversion_and_validation_count_once(self):
        # Its default-rate rows are in both its conversion's and its
        # validation's count: the larger, not the sum.
        text = SL.errors_line(2, 2) + "\ntaxjson-validate: error: " + SL.failed_text(3) + "\n"
        self.assertEqual(SL.validation_errors(text), 3)
        self.assertEqual(SL.validation_errors(SL.passed_line("x", 1) + "\n"
                                              + SL.errors_line(1, 1)), 1)
