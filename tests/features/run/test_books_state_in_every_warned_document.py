"""A command that prints a `--json` document over books that are not the
clean result of the current inputs says so in the document too (backlog
TJ-5722, the owner's ruling of 2026-12-05; the refusing commands with it,
TJ-5801): `books_state`, one key in one shape, `{"clean": bool, "problems":
[...]}`, its value written by one function (cli/books_checks `books_state`)
and added where every document passes (lib/json_contract `versioned`).

The warning ("these books are not the clean result of the current inputs")
went to stderr only. About fifty commands print a valid document with their
usual exit code over books an input changed under, books no full run
recorded or books another taxjson built, and a script reading only the JSON
could not tell.

The commands that warn (cli/books_state WARN). A synthetic Canadian project
of one taxable account (made-up tickers), run twice (`tjs compare` reads
the run before), with a made-up price, daily history and slip file for the
commands that read one; a copy made stale by changing one made-up row after
the run. Every `--json` output of every command whose BOOKS_STATE entry
warns runs in this process on both: the outputs are lib/json_contract
SCHEMAS' ids of the table's warn entries, none named by hand, so a command
added to the table later is held here until its document carries the key.
On clean books the key is `{"clean": true, "problems": []}`; on stale books
`"clean": false` with the problems, which are the `- ` lines of the warning
the same run printed on stderr, in its order, word for word. A document's
problems do not depend on how wide the warning is shown. The tools that
print a command's document say it as a process of their own too
(TAXJSON_DISPATCH=subprocess).

The commands that refuse (REFUSE). They print nothing over the books their
refusal covers (an input changed since the run: exit 1, no document), but
they print their document, under the same warning, over a problem it does
not cover: a validation ERROR of the last run, a check that could not be
made. A per-year project (2023 closed, 2024 naming its record: `tjs
handoff` and `tjs amt YEAR` read one), and every `--json` output of every
refuse entry, by the table and the registry as above: clean books say
`{"clean": true, "problems": []}`, the reports' validation ERROR and the
check that raised say `"clean": false` with the warning's own list, in
this process and out of it. `tjs amt` and `tjs instalments` build on `tjs
estimate --json` and relay its warning: their documents say what its
document says.

A first `tjs run` that stopped (or the first after `tjs clean`) leaves no
reports and no full run's record, but books the views read (its parse, its
crypto chain): `tjs run` leaves its mark in work/ until a full run finishes,
and the views say "no full `tjs run` recorded what the books in work/ were
built from", as `tjs cash` refuses them; a project no run has touched (no
work/, or one only `tjs checklist --run` wrote in) and a run that had no
input at all say nothing. What a command hands a tool's process
(TAXJSON_BOOKS_STATE) is taken from its parent only: one inherited from
further up reaches no document and no file.

The CRA slip import (`tjs slip-audit --import-cra`, backlog TJ-5800) places
each slip by the books' income rows: it warns and says the key as the audit
does, and its --write refuses books older than the inputs, writing nothing.

Who gets no key: a command that reads no books, a mode that makes no check
of the books because it reads none and prints no warning (_NO_CHECK, the
table's `unchecked`: `tjs amt YEAR` of an earlier year's lock), a tool run on
its own, and another command's document made on the way, a command of a name
that starts the same included (`fees` and `fees-sum`: the match is the
whole command). Nothing is left said once the command line returns.
Synthetic data only."""
import argparse
import contextlib
import datetime
import io
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_command_runs import _run_project, _tjs
from _support.cli_inproc import inproc
from _support.suite_projects import canada_2024_project, settings_files_project
from _support.years_carryover_folders import _build_years
from _tmpfiles import private_dir
import _paths

from taxjson.cli import books_checks
from taxjson.cli import books_state as BS
from taxjson.cli import parser
from taxjson.lib import cra_slips as CS
from taxjson.lib import json_contract as J
from taxjson.lib.checklist import RUN_UNFINISHED
from taxjson.lib.dispatch import python_module_argv
from taxjson.lib.run_problems import RunProblem, as_doc, is_doc
from taxjson.lib.sum_lines import errors_line
from taxjson.lib.fingerprint_record import (BUILT_BY_OTHER_CODE, FINGERPRINT_FILE,
                                            NO_FULL_RUN_RECORDED, RUN_STARTED_FILE)
from taxjson.pipeline import run_state

_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQA.TO 10 CAD 100.00 -1000.00 0\n"
           "BUYSELL 2025-03-06 10:00:00 ZZQA.TO -5 CAD 110.00 550.00 0\n"
           "BUYSELL 2025-04-07 10:00:00 ZZQB.TO 10 CAD 50.00 -500.00 0\n"
           "BUYSELL 2025-06-09 10:00:00 ZZQB.TO -10 CAD 40.00 400.00 0\n")
# The made-up row changed after the run (its price), and the problem it is.
_EDIT = ("ZZQA.TO -5 CAD 110.00 550.00", "ZZQA.TO -5 CAD 111.00 555.00")
_CHANGED = "inputs changed since the last full run (changed: inputs/margin/trades.tt)"
_BANNER = "these books are not the clean result of the current inputs"
_CLEAN = {"clean": True, "problems": []}
_SLIPS = "slips.csv"
# A folder of CRA slip PDFs (`tjs slip-audit --import-cra`), empty.
_CRA = "cra"
# What an output needs on its command line to print its document, where the
# output's own words (its SCHEMAS id) are not enough. SLIPS: the slip file.
# (The outputs run in SCHEMAS' order: `compare --save` before `--delete`.)
_ARGV = {"buy-check": ("buy-check", "ZZQA.TO"), "sell-check": ("sell-check", "ZZQA.TO"),
         "reconcile-slips": ("reconcile-slips", _SLIPS),
         "slip-audit --import-cra": ("slip-audit", "--import-cra", _CRA),
         "stress": ("stress", "-10", "--beta", "ZZQA.TO=1"),
         "plot-tax": ("plot-tax", "--province", "ON"),
         "compare --save": ("compare", "--save", "zzq"),
         "compare --delete": ("compare", "--delete", "zzq")}
# The outputs of a warn or refuse entry whose mode makes no check of the
# books (the table's `unchecked`): it prints no warning, so its document
# says nothing either: {id: the entry's why}.
_NO_CHECK = {o: r.why for r in BS.BOOKS_STATE.values() for o in r.unchecked}
# The refusing commands' project: two made-up years, 2023 closed.
_YEARS_SALES = {2023: ("ZZQC", 520.0), 2024: ("ZZQD", 450.0)}
_INSTALMENTS = '\n[instalments]\nbasis = "current_year"\nwithheld = 0\n'
_ARGV_YEARS = {"amt YEAR": ("amt", "2023")}
# The made-up input added after 2024's run: every refuse entry refuses it.
_YEARS_EXTRA = ("extra.tt", "BUYSELL 2024-09-03 09:30:00 ZZQF.TO 1 CAD 5.00 -5.00 0.00\n")
# A problem of the books no refusal covers: the last run's reports count a
# validation ERROR (the diagnostics' line `tjs run` writes, in place of its
# "validated" line), and the words run-clean has for it.
_VALIDATED = re.compile(r"OK: <merged>: \d+ transactions validated\.")
_ONE_ERROR = errors_line(1, 1)
_VALIDATION = "1 validation error(s) in reports/*.sum"
# The commands that build on `tjs estimate --json` and relay its warning:
# shown with --details, the relayed warning lists its problems.
_RELAYED = ("amt", "instalments")
# A made-up package fingerprint: the shape of one, no taxjson's.
_OTHER_CODE = "0" * 64
# A first `tjs run` that stops: a made-up row in a currency with no rate
# (offline, no rate is fetched), after rows its parse and crypto chain book.
_NO_RATE_ROW = "BUYSELL 2025-02-03 10:00:00 ZZQJ 10 JPY 100.00 -1000.00 0\n"
_CRYPTO_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQC 2 CAD 100.00 -200.00 0\n"
                  "BUYSELL 2025-03-06 10:00:00 ZZQC -1 CAD 110.00 110.00 0\n" + _NO_RATE_ROW)
# The views of a stopped first run's books the review of TJ-5722 found said
# clean: the parse's rows and the crypto chain's.
_FIRST_RUN_VIEWS = (("trades", "all"), ("events", "all"), ("fees", "all"), ("transfers",),
                    ("check-dates",))

_BASE = {}


def _history() -> dict:
    """work/.history_cache.json: 300 made-up daily closes of ZZQA.TO."""
    from taxjson.lib.price_chain import HISTORY_ADJUSTED, yf_symbol_for
    day, days = datetime.date(2025, 12, 19), []
    while len(days) < 300:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day -= datetime.timedelta(days=1)
    days.reverse()
    bars = [[d, 100.0 + (i % 7) * 0.5, 101.0 + (i % 7) * 0.5, 99.0 + (i % 7) * 0.5, 10000.0]
            for i, d in enumerate(days)]
    quote = yf_symbol_for("ZZQA.TO")
    return {f"ZZQA.TO|{quote}": {
        "quote_symbol": quote, "fetched": "2025-12-22", "source": "yfinance", "currency": "CAD",
        "unit": "provider", "adjusted": HISTORY_ADJUSTED, "start": days[0], "bars": bars}}


def setUpModule():
    """The project, run twice for the module: each class works on copies."""
    root = _run_project(Path(private_dir(prefix="taxjson-books-state-key-")), trades=_TRADES)
    r = _tjs(root, "run", "--no-input")
    assert r.returncode == 0, r.stderr[-3000:]
    work = root / "work"
    (work / ".price_cache.json").write_text(json.dumps({"ZZQA.TO": {
        "price": 10, "currency": "CAD", "quote_symbol": "ZZQA.TO",
        "asof": datetime.date.today().isoformat()}}), encoding="utf-8")
    (work / ".history_cache.json").write_text(json.dumps(_history()), encoding="utf-8")
    (root / _SLIPS).write_text("symbol,quantity,proceeds\nZZQA.TO,5,550\n", encoding="utf-8")
    (root / _CRA).mkdir()
    _BASE["root"] = root


def _copy(name: str, *, stale: bool = False) -> Path:
    """A copy of the project, its made-up row changed when `stale`."""
    to = _BASE["root"].parent / name
    shutil.copytree(_BASE["root"], to, symlinks=True)
    if stale:
        _edit(to)
    return to


def _edit(root: Path) -> None:
    tt = root / "inputs" / "margin" / "trades.tt"
    text = tt.read_text(encoding="utf-8")
    assert _EDIT[0] in text
    tt.write_text(text.replace(*_EDIT), encoding="utf-8")


def _years() -> Path:
    """The per-year project the refusing commands read (built once): 2023
    run and closed, 2024, which names 2023's record, run with an
    [instalments] table."""
    if "years" not in _BASE:
        top = Path(private_dir(prefix="taxjson-books-state-key-")) / "years"
        _build_years(top, {}, _YEARS_SALES, close=(2023,))
        toml = top / "2024" / "taxjson.toml"
        toml.write_text(toml.read_text(encoding="utf-8") + _INSTALMENTS, encoding="utf-8")
        r = _tjs(top / "2024", "run", "--no-input")
        assert r.returncode == 0, r.stderr[-3000:]
        _BASE["years"] = top
    return _BASE["years"]


def _copy_years(name: str, *, stale: bool = False, validation: bool = False) -> Path:
    """The 2024 folder of a copy of the per-year project: the made-up
    input added when `stale`, its reports counting a validation ERROR
    when `validation`."""
    to = _years().parent / name
    shutil.copytree(_years(), to, symlinks=True)
    if stale:
        (to / "inputs" / "margin" / _YEARS_EXTRA[0]).write_text(_YEARS_EXTRA[1], encoding="utf-8")
    if validation:
        sums = sorted((to / "2024" / "reports").glob("*.sum"))
        assert sums
        for report in sums:
            text, n = _VALIDATED.subn(_ONE_ERROR, report.read_text(encoding="utf-8"), count=1)
            assert n == 1, report
            report.write_text(text, encoding="utf-8")
    return to / "2024"


def _outputs(state: str) -> dict:
    """{SCHEMAS id: its command} of every `--json` output of a command
    whose BOOKS_STATE entry is `state`: the table's and the registry's."""
    commands = {c for c, r in BS.BOOKS_STATE.items() if r.state == state}
    return {o: J.command_of(o) for o in J.SCHEMAS if J.command_of(o) in commands}


def _warned_outputs() -> dict:
    return _outputs(BS.WARN)


def _refused_outputs() -> dict:
    return _outputs(BS.REFUSE)


def _takes_json() -> set:
    """The commands whose parser takes --json."""
    _p, sub = parser._build_parser()
    return {c for c, sp in sub.choices.items()
            if any("--json" in a.option_strings for a in sp._actions)}


def _argv(output: str, root: Path) -> tuple:
    """The command line that prints `output`'s document in `root`."""
    words = _ARGV.get(output, tuple(output.split()))
    return tuple(str(root / w) if w in (_SLIPS, _CRA) else w for w in words) + ("--json",)


def _argv_years(output: str) -> tuple:
    """The command line that prints a refuse entry's `output`; a relayed
    warning with its lines (--details: the document is the same)."""
    words = _ARGV_YEARS.get(output, tuple(output.split())) + ("--json",)
    return words + (("--details",) if J.command_of(output) in _RELAYED else ())


def _run(root: Path, *argv: str, width: int = 0):
    """(exit code, the document or None, stderr) of `tjs argv` in `root`,
    captured (width 0: the warning's every line) unless `width`."""
    code, out, err = inproc(root, *argv, env={"TAXJSON_WIDTH": str(width)})
    try:
        doc = json.loads(out) if out.strip() else None
    except ValueError:
        raise AssertionError(f"{argv}: stdout is not JSON: {out[:300]}") from None
    return code, doc, err


def _banner_problems(err: str) -> list:
    """The problems the warning on stderr lists, as it prints them
    captured: the `- ` lines under its headline."""
    lines = err.splitlines()
    at = next((i for i, ln in enumerate(lines) if _BANNER in ln), None)
    out = []
    for ln in lines[at + 1:] if at is not None else ():
        if not ln.startswith("  - "):
            break
        out.append(ln[4:])
    return out


def _texts(state):
    """`state` (a `books_state` value) with each problem its text, each of
    a known kind (lib/run_problems: TJ-5853): as the warning lists them."""
    if not isinstance(state, dict):
        return state
    assert all(is_doc(p) for p in state["problems"]), state
    return {"clean": state["clean"], "problems": [p["text"] for p in state["problems"]]}


# A made-up problem of a kind (lib/run_problems KINDS).
_MADE_UP = RunProblem("unchecked", "made up")


class TestTheWriter(unittest.TestCase):

    def test_clean_and_not(self):
        # Each problem an object: its kind, its text, its year where it has
        # one (the owner's decision of 2026-12-09, TJ-5853).
        self.assertEqual(books_checks.books_state([]), {"clean": True, "problems": []})
        self.assertEqual(books_checks.books_state([RunProblem("inputs-changed", "b"),
                                                   RunProblem("unchecked", "a", 2024)]),
                         {"clean": False, "problems": [
                             {"kind": "inputs-changed", "text": "b"},
                             {"kind": "unchecked", "text": "a", "year": 2024}]})

    def test_a_problem_of_no_kind_is_refused(self):
        with self.assertRaises(TypeError):
            books_checks.books_state(["no kind"])
        with self.assertRaises(ValueError):
            RunProblem("no-such-kind", "x")

    def test_the_key_is_the_contracts(self):
        self.assertEqual(J.BOOKS_STATE_KEY, "books_state")


class TestEveryDocumentOfAWarnedCommand(unittest.TestCase):
    """Each `--json` output of each warn entry, on clean and stale books."""

    @classmethod
    def setUpClass(cls):
        cls.clean = _copy("docs-clean")
        cls.stale = _copy("docs-stale", stale=True)

    def test_the_outputs_are_the_tables(self):
        takes_json = _takes_json()
        warned = {c for c, r in BS.BOOKS_STATE.items() if r.state == BS.WARN}
        outputs = _warned_outputs()
        # Every warn entry that takes --json has an output held below.
        self.assertTrue(warned & takes_json)
        self.assertEqual(sorted(set(outputs.values())), sorted(warned & takes_json))
        # The hand tables name outputs of the registry, and nothing else.
        self.assertLessEqual(set(_ARGV), set(outputs))
        self.assertLessEqual(set(_NO_CHECK), set(outputs) | set(_refused_outputs()))
        self.assertFalse(set(_ARGV) & set(_NO_CHECK))

    def _check(self, output: str) -> None:
        rule = BS.BOOKS_STATE[J.command_of(output)]
        was, doc, err = _run(self.clean, *_argv(output, self.clean))
        self.assertIsInstance(doc, dict, f"no document on clean books (exit {was}): give "
                                         f"it what it needs in _ARGV: {err[-600:]}")
        self.assertNotIn(_BANNER, err)
        self.assertEqual(doc.get(J.BOOKS_STATE_KEY), _CLEAN)
        code, doc, err = _run(self.stale, *_argv(output, self.stale))
        if rule.cash == BS.CASH_LEDGER_V2 and "v2" in output.split():
            # The ledger v2 reads the cash events, as old as the books:
            # refused, nothing on stdout (the entry's `cash`).
            self.assertEqual((code, doc), (1, None), err[-600:])
            return
        self.assertEqual(code, was, err[-600:])
        self.assertIsInstance(doc, dict, err[-600:])
        if rule.quiet:
            # (said in the document only: its entry's `quiet`)
            self.assertNotIn(_BANNER, err)
            self.assertEqual(_texts(doc.get(J.BOOKS_STATE_KEY)),
                             {"clean": False, "problems": [_CHANGED]})
            return
        said = _banner_problems(err)
        self.assertIn(_CHANGED, said, err[-600:])
        self.assertEqual(_texts(doc.get(J.BOOKS_STATE_KEY)), {"clean": False, "problems": said})

    def test_each_document_on_clean_and_stale_books(self):
        for output in _warned_outputs():
            if output in _NO_CHECK:
                continue
            with self.subTest(output=output):
                self._check(output)

    def test_a_tool_run_as_its_own_process_says_it_too(self):
        # The tools that print a command's document (TOOL_OUTPUTS): in
        # this process they read what the command said; out of it the
        # command hands it to them (pipeline/dispatch `run_cmd`).
        tools = sorted(o for o in set(J.TOOL_OUTPUTS.values()) if o in _warned_outputs())
        self.assertTrue(tools)
        for output in tools:
            with self.subTest(output=output):
                r = _tjs(self.stale, *_argv(output, self.stale),
                         env_extra={"TAXJSON_DISPATCH": "subprocess"})
                self.assertEqual(_texts(json.loads(r.stdout)[J.BOOKS_STATE_KEY]),
                                 {"clean": False, "problems": _banner_problems(r.stderr)},
                                 r.stderr[-600:])
                self.assertIn(_CHANGED, _banner_problems(r.stderr))

    def test_the_problems_do_not_depend_on_the_width(self):
        # Shown to a person the warning is its headline; the document
        # still lists each problem.
        code, doc, err = _run(self.stale, "gains", "--json", width=100)
        self.assertEqual(code, 0, err[-600:])
        self.assertIn("(1 problem)", " ".join(err.split()))
        self.assertNotIn(f"- {_CHANGED}", err)
        self.assertEqual(_texts(doc[J.BOOKS_STATE_KEY]), {"clean": False, "problems": [_CHANGED]})


class TestTheCraImportChecksTheBooksItPlacesBy(unittest.TestCase):
    """`tjs slip-audit --import-cra` places each CRA slip in an account by
    the books (backlog TJ-5800): on stale books it says so, as the audit
    does, and --write refuses them with nothing written; on clean books
    both work as before. The slip is a made-up T5 the import reads in
    place of a PDF's text; no broker in the books pays it, so it goes to
    the account the command names."""

    _T5 = CS.CraSlip("t5.pdf", 2025, "T5", "original", "SAMPLE SAVINGS BANK",
                     boxes={"13": 1.24})

    def _import(self, root: Path, *flags: str, slip: bool = True):
        if slip:
            (root / _CRA / "t5.pdf").write_bytes(b"%PDF-1.4 made up\n")
        with mock.patch("taxjson.lib.cra_slips.read_pdf", return_value=[self._T5]):
            if "--json" in flags:
                return _run(root, "slip-audit", "margin", "--import-cra", str(root / _CRA),
                            *flags)
            return inproc(root, "slip-audit", "margin", "--import-cra", str(root / _CRA), *flags)

    @staticmethod
    def _files(root: Path) -> dict:
        """Every file of the project with its bytes, but the slip PDF and
        the command's own log of what it printed (logs/)."""
        return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*"))
                if p.is_file() and p.relative_to(root).parts[0] not in (_CRA, "logs")}

    def test_stale_books_are_said(self):
        root = _copy("cra-stale", stale=True)
        code, doc, err = self._import(root, "--json")
        self.assertEqual(code, 0, err[-600:])
        said = _banner_problems(err)
        self.assertEqual(said, [_CHANGED], err[-600:])
        self.assertEqual(_texts(doc[J.BOOKS_STATE_KEY]), {"clean": False, "problems": said})
        self.assertEqual(([s["account"] for s in doc["slips"]], doc["written"]),
                         (["margin"], False))

    def test_the_stale_preview_says_tjs_run_comes_first(self):
        # --write would be refused: the preview does not ask for it alone.
        root = _copy("cra-stale-preview", stale=True)
        code, out, err = self._import(root)
        self.assertEqual(code, 0, err[-600:])
        said = " ".join(out.split())
        self.assertIn("Run `tjs run` first: inputs changed since the last full run "
                      "(changed: inputs/margin/trades.tt), and --write refuses them. Then run "
                      "again with --write to add 1 slip(s)", said)
        self.assertNotIn("Run again with --write", said)

    def test_write_with_nothing_to_add_is_no_refusal(self):
        # Nothing would be written: exit 0, "Nothing to add.", as before.
        root = _copy("cra-stale-nothing", stale=True)
        code, out, err = self._import(root, "--write", slip=False)
        self.assertEqual(code, 0, err[-600:])
        self.assertIn("Nothing to add.", out)
        self.assertIn(_BANNER, err)
        self.assertFalse((root / "inputs" / "slips").exists())

    def test_write_refuses_stale_books_and_writes_nothing(self):
        root = _copy("cra-stale-write", stale=True)
        before = self._files(root)
        for flags in (("--write",), ("--write", "--json")):
            with self.subTest(flags=flags):
                code, out, err = self._import(root, *flags)
                self.assertEqual(code, 1, err[-600:])
                self.assertFalse(out)
                self.assertIn("--write: inputs changed since the last full run "
                              "(changed: inputs/margin/trades.tt)", " ".join(err.split()))
                self.assertIn("nothing was written. Run `tjs run` first.", " ".join(err.split()))
                # The refusal alone: not the views' warning before it.
                self.assertNotIn(_BANNER, err)
                self.assertEqual(self._files(root), before)
        self.assertFalse((root / "inputs" / "slips").exists())

    def test_the_refusal_rests_on_the_one_reading_it_placed_by(self):
        # The books' state read again later (a `tjs run` in another shell
        # finished in between) says current: the write is refused all the
        # same, and nothing is written, the salt above all (its stand-in
        # keyed the slips).
        root = _copy("cra-one-reading")
        before = self._files(root)
        said = iter([[RunProblem("inputs-changed", "inputs changed since the last full run (changed: made up)")]])

        def reading(*_a, **_k):
            return next(said, [])
        with mock.patch("taxjson.cli.slips._books_older_than_inputs", side_effect=reading), \
                mock.patch("taxjson.cli.books_checks._books_older_than_inputs",
                           side_effect=reading):
            code, out, err = self._import(root, "--write")
        self.assertEqual((code, out), (1, ""), err[-600:])
        self.assertIn("--write: inputs changed since the last full run (changed: made up)",
                      " ".join(err.split()))
        self.assertEqual(self._files(root), before)
        self.assertFalse((root / "work" / ".slip_key_salt").exists())

    def test_books_it_cannot_read_place_no_slip(self):
        # An account's base book damaged, one it may not read, or one that is
        # no book (`{}`): no slip is placed by the rest of the books, the
        # account is said in the text and the document, and --write is
        # refused, nothing written (TJ-5820: it was read as no books, and the
        # slip went to another account, or here to the one named "as asked",
        # with no word; the refusal and `{}`: TJ-5850's review).
        for name, spoil in (("cra-damaged", lambda p: p.write_text("{", encoding="utf-8")),
                            ("cra-unreadable", lambda p: p.chmod(0)),
                            ("cra-no-book", lambda p: p.write_text("{}", encoding="utf-8"))):
            with self.subTest(book=name):
                root = _copy(name)
                base = root / "work" / "margin_base.json"
                spoil(base)
                self.addCleanup(base.chmod, 0o600)
                code, doc, err = self._import(root, "--json")
                self.assertEqual(code, 0, err[-600:])
                why = "margin: no readable work/margin_base.json — run `tjs run`"
                self.assertEqual(doc["books_not_read"], [{"account": "margin", "text": why}])
                (slip,) = doc["slips"]
                self.assertIsNone(slip["account"])
                self.assertTrue(slip["how"].startswith(
                    "not placed: the books of margin could not be read"), slip["how"])
                # (a document's own words: no section of the text named;
                # the review of TJ-5820, its item 10)
                self.assertNotIn("(Books not read)", slip["how"])
                self.assertEqual((doc["add"], doc["written"]), ([], False))
                code, out, err = self._import(root)
                self.assertEqual(code, 0, err[-600:])
                said = " ".join(out.split())
                self.assertIn(f"Books not read - {why}", said)
                self.assertIn("Run `tjs run` first: the books of margin could not be read", said)
                salt = root / "work" / ".slip_key_salt"
                had = salt.read_bytes() if salt.exists() else None
                code, out, err = self._import(root, "--write")
                self.assertEqual((code, out), (1, ""), err[-600:])
                self.assertIn("--write: the books of margin could not be read (" + why + ")",
                              " ".join(err.split()))
                self.assertIn("nothing was written. Run `tjs run` first.", " ".join(err.split()))
                self.assertFalse((root / "inputs" / "slips").exists())
                self.assertEqual(salt.read_bytes() if salt.exists() else None, had)

    def test_an_account_with_no_input_is_no_book_unread(self):
        # A declared taxable account whose folder holds no input (the run
        # skipped it; `tjs init` makes such folders) has no books to read:
        # it never stops the import (TJ-5850's review). It was "not placed:
        # the books of spare could not be read" for every slip.
        root = _copy("cra-spare")
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text(encoding="utf-8")
                        + '\n[accounts.spare]\ntype = "taxable"\n', encoding="utf-8")
        (root / "inputs" / "spare").mkdir()
        from taxjson.pipeline.config import load_config
        _groups, unread = CS.book_groups(root, load_config(root), 2025)
        self.assertEqual(unread, [])
        (root / "inputs" / "spare" / "trades.tt").write_text(
            "BUYSELL 2025-01-06 10:00:00 ZZQS.TO 1 CAD 1.00 -1.00 0\n", encoding="utf-8")
        _groups, unread = CS.book_groups(root, load_config(root), 2025)
        self.assertEqual([a for a, _w in unread], ["spare"])

    def test_the_accounts_a_slip_can_go_to(self):
        # With no account named, another account's books unread stop every
        # slip; named, only the named account's do (TJ-5820's own case, and
        # the named import: TJ-5850's review).
        from taxjson.cli import slips as cli_slips
        unread = [("second", "second: no readable work/second_base.json — run `tjs run`")]
        self.assertEqual(cli_slips._unread_for(unread, None), ["second"])
        self.assertEqual(cli_slips._unread_for(unread, "margin"), [])
        self.assertEqual(cli_slips._unread_for(unread, "second"), ["second"])
        placed = CS.Placement(self._T5, account="margin", how="as asked")
        with mock.patch.object(CS, "place", return_value=[placed]) as place:
            got = cli_slips._place_cra_slips([self._T5], [], 2025, {}, [], None, unread)
            self.assertEqual((got[0].account, place.call_count), (None, 0))
            self.assertTrue(got[0].how.startswith("not placed: the books of second"))
            got = cli_slips._place_cra_slips([self._T5], [], 2025, {}, [], "margin", unread)
            self.assertEqual((got[0].account, place.call_count), ("margin", 1))

    def test_clean_books_as_before(self):
        root = _copy("cra-clean")
        toml = (root / "taxjson.toml").read_bytes()
        code, doc, err = self._import(root, "--json")
        self.assertEqual(code, 0, err[-600:])
        self.assertNotIn(_BANNER, err)
        self.assertEqual((doc[J.BOOKS_STATE_KEY], doc["add"], doc["written"]),
                         (_CLEAN, ["t5.pdf"], False))
        code, doc, err = self._import(root, "--write", "--json")
        self.assertEqual(code, 0, err[-600:])
        self.assertEqual((doc[J.BOOKS_STATE_KEY], doc["written"]), (_CLEAN, True))
        slips = (root / "inputs" / "slips" / "slips.toml").read_text(encoding="utf-8")
        self.assertIn('issuer = "SAMPLE SAVINGS BANK"', slips)
        self.assertEqual((root / "taxjson.toml").read_bytes(), toml)


class TestEveryDocumentOfARefusingCommand(unittest.TestCase):
    """Each `--json` output of each refuse entry (TJ-5801): no document
    over the books it refuses; over any other problem of the books its
    document, which says what the warning above it says."""

    @classmethod
    def setUpClass(cls):
        cls.clean = _copy_years("refuse-clean")
        cls.flagged = _copy_years("refuse-validation", validation=True)
        cls.stale = _copy_years("refuse-stale", stale=True)

    def _held(self) -> list:
        return [o for o in _refused_outputs() if o not in _NO_CHECK]

    def test_the_outputs_are_the_tables(self):
        takes_json = _takes_json()
        refusing = {c for c, r in BS.BOOKS_STATE.items() if r.state == BS.REFUSE}
        outputs = _refused_outputs()
        # Every refuse entry that takes --json has an output held below;
        # the others print no document.
        self.assertTrue(refusing & takes_json)
        self.assertEqual(sorted(set(outputs.values())), sorted(refusing & takes_json))
        self.assertLessEqual(set(_ARGV_YEARS), set(outputs))
        self.assertLessEqual(set(_RELAYED), refusing)
        self.assertTrue(self._held())
        # The three kinds of entry are all there is: no fourth state whose
        # documents nothing here holds.
        self.assertEqual({r.state for r in BS.BOOKS_STATE.values()},
                         {BS.WARN, BS.REFUSE, BS.NONE})

    def test_each_document_on_clean_books(self):
        for output in self._held():
            with self.subTest(output=output):
                code, doc, err = _run(self.clean, *_argv_years(output))
                self.assertIsInstance(doc, dict, f"no document on clean books (exit {code}): "
                                                 f"give it what it needs: {err[-600:]}")
                self.assertEqual(code, 0, err[-600:])
                self.assertNotIn(_BANNER, err)
                self.assertEqual(doc.get(J.BOOKS_STATE_KEY), _CLEAN)

    def test_each_document_under_a_problem_its_refusal_does_not_cover(self):
        # The last run's reports count a validation ERROR: every refuse
        # entry still prints its document, at its usual exit code.
        for output in self._held():
            with self.subTest(output=output):
                code, doc, err = _run(self.flagged, *_argv_years(output))
                self.assertEqual(code, 0, err[-600:])
                self.assertIsInstance(doc, dict, err[-600:])
                said = _banner_problems(err)
                self.assertEqual(said, [_VALIDATION], err[-600:])
                self.assertEqual(_texts(doc.get(J.BOOKS_STATE_KEY)), {"clean": False, "problems": said})

    def test_each_document_under_a_check_that_could_not_be_made(self):
        failure = OSError("a made-up failure")
        for output in self._held():
            with self.subTest(output=output):
                with mock.patch("taxjson.lib.checklist.d_run_clean", side_effect=failure):
                    code, doc, err = _run(self.clean, *_argv_years(output))
                self.assertEqual(code, 0, err[-600:])
                said = _banner_problems(err)
                self.assertEqual(said, [books_checks._state_unchecked(failure)], err[-600:])
                self.assertEqual(_texts(doc.get(J.BOOKS_STATE_KEY)), {"clean": False, "problems": said})

    def test_books_older_than_the_inputs_get_no_document(self):
        # What the refusal covers: exit 1, nothing on stdout, no key to
        # read wrongly.
        for output in self._held():
            with self.subTest(output=output):
                code, doc, err = _run(self.stale, *_argv_years(output))
                self.assertEqual((code, doc), (1, None), err[-600:])
                self.assertNotIn(_BANNER, err)

    def test_as_processes_of_their_own(self):
        # The tools that print a refuse entry's document, and the two that
        # build on `tjs estimate --json`, a process of its own here: what
        # the command's check said reaches each document.
        tools = sorted(o for o in set(J.TOOL_OUTPUTS.values()) if o in self._held())
        self.assertTrue(tools)
        for output in tools + sorted(_RELAYED):
            with self.subTest(output=output):
                r = _tjs(self.flagged, *_argv_years(output),
                         env_extra={"TAXJSON_DISPATCH": "subprocess"})
                self.assertEqual(r.returncode, 0, r.stderr[-600:])
                self.assertEqual(_banner_problems(r.stderr), [_VALIDATION], r.stderr[-600:])
                self.assertEqual(_texts(json.loads(r.stdout)[J.BOOKS_STATE_KEY]),
                                 {"clean": False, "problems": [_VALIDATION]})

    def test_the_key_and_what_sum_already_said_agree(self):
        # `tjs sum` and `tjs estimate` list the run state's problems in
        # `books_state` and in `readiness` (a `run-state` issue each, its
        # problem's kind and text): one list, said twice. A third place,
        # `run_state_problems`, is gone (the owner's decision of 2026-12-09,
        # TJ-5803: dropped at the schema-2 move).
        def run_state(doc):
            return [{"kind": i["problem"], "text": i["detail"]}
                    for i in doc["readiness"]["issues"] if i["kind"] == "run-state"]
        for cmd in ("sum", "estimate"):
            with self.subTest(cmd=cmd):
                code, doc, err = _run(self.flagged, cmd, "--json")
                self.assertNotIn("run_state_problems", doc)
                self.assertEqual(doc["schema_version"], 2)
                self.assertEqual(run_state(doc),
                                 [{"kind": "validation-errors", "text": _VALIDATION}])
                self.assertEqual(doc[J.BOOKS_STATE_KEY]["problems"], run_state(doc))
                self.assertFalse(doc["readiness"]["complete"])
                code, doc, err = _run(self.clean, cmd, "--json")
                self.assertNotIn("run_state_problems", doc)
                self.assertEqual((run_state(doc), doc[J.BOOKS_STATE_KEY]), ([], _CLEAN))

    def test_form_exports_readiness_reads_the_books_state(self):
        # `tjs form-export --json`'s readiness record reads the run state from
        # the command's `said`, the one channel: a hidden flag carried the
        # same list a second time (backlog TJ-5895). In process and as a
        # process of its own, the two agree.
        def run_state(doc):
            return [{"kind": i["problem"], "text": i["detail"]}
                    for i in doc["readiness"]["issues"] if i["kind"] == "run-state"]
        for env in ({}, {"TAXJSON_DISPATCH": "subprocess"}):
            with self.subTest(env=env):
                r = _tjs(self.flagged, "form-export", "--json", env_extra=env)
                self.assertEqual(r.returncode, 0, r.stderr[-600:])
                doc = json.loads(r.stdout)
                self.assertEqual(run_state(doc),
                                 [{"kind": "validation-errors", "text": _VALIDATION}])
                self.assertEqual(doc[J.BOOKS_STATE_KEY]["problems"], run_state(doc))
                self.assertFalse(doc["readiness"]["complete"])
                r = _tjs(self.clean, "form-export", "--json", env_extra=env)
                self.assertEqual(run_state(json.loads(r.stdout)), [])

    def test_a_relayed_warning_without_details_is_its_headline(self):
        # `tjs amt` shows the estimate's warning as its headline (the
        # lines with --details); its document lists the problems either way.
        code, doc, err = _run(self.flagged, "amt", "--json")
        self.assertEqual(code, 0, err[-600:])
        self.assertIn(_BANNER, err)
        self.assertEqual(_banner_problems(err), [])
        self.assertEqual(_texts(doc[J.BOOKS_STATE_KEY]), {"clean": False, "problems": [_VALIDATION]})


class TestEachStaleState(unittest.TestCase):
    """The states the warning names, each in the document in its words and
    of its kind, pinned by value (a maker that named another kind of the set
    passed every test but close-year's: the second review of TJ-5853): a
    view the command prints itself, one a tool prints, one with a handler."""

    VIEWS = (("gains",), ("fees-sum",), ("plot-tax", "--province", "ON"))

    def _docs(self, root: Path, problems: list) -> None:
        for argv in self.VIEWS:
            with self.subTest(argv=argv):
                code, doc, err = _run(root, *argv, "--json")
                self.assertEqual(code, 0, err[-600:])
                self.assertEqual(_banner_problems(err), [str(p) for p in problems], err[-600:])
                self.assertEqual(doc[J.BOOKS_STATE_KEY],
                                 {"clean": False, "problems": [as_doc(p) for p in problems]})

    def test_clean_books(self):
        root = _copy("state-clean")
        for argv in self.VIEWS:
            with self.subTest(argv=argv):
                code, doc, err = _run(root, *argv, "--json")
                self.assertEqual(code, 0, err[-600:])
                self.assertNotIn(_BANNER, err)
                self.assertEqual(doc[J.BOOKS_STATE_KEY], {"clean": True, "problems": []})

    def test_a_changed_input(self):
        self._docs(_copy("state-changed", stale=True), [RunProblem("inputs-changed", _CHANGED)])

    def test_no_full_run_recorded(self):
        root = _copy("state-no-record")
        (root / "work" / FINGERPRINT_FILE).unlink()
        self._docs(root, [RunProblem("no-full-run", NO_FULL_RUN_RECORDED)])

    def test_a_record_that_cannot_be_read(self):
        # What the last full run read is unknown: a kind of its own, never
        # an input that changed (the second review of TJ-5853).
        root = _copy("state-record-unreadable")
        (root / "work" / FINGERPRINT_FILE).write_text("{", encoding="utf-8")
        for argv in self.VIEWS:
            with self.subTest(argv=argv):
                code, doc, err = _run(root, *argv, "--json")
                self.assertEqual(code, 0, err[-600:])
                probs = doc[J.BOOKS_STATE_KEY]["problems"]
                self.assertEqual([p["kind"] for p in probs], ["record-unreadable"], probs)
                self.assertIn(f"work/{FINGERPRINT_FILE} cannot be read", probs[0]["text"])

    def test_built_by_another_taxjson(self):
        root = _copy("state-other-code")
        record = root / "work" / FINGERPRINT_FILE
        doc = json.loads(record.read_text(encoding="utf-8"))
        self.assertEqual(len(doc["code"]), 64)      # (a full run wrote one)
        doc["code"] = _OTHER_CODE
        record.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        self._docs(root, [RunProblem("built-by-other-code", BUILT_BY_OTHER_CODE)])

    def test_a_check_that_could_not_be_made(self):
        # The check raised (a made-up failure, patched in): its own
        # problem, in the document as in the warning (TJ-5618).
        root = _copy("state-unchecked")
        failure = OSError("a made-up failure")
        with mock.patch("taxjson.lib.checklist.d_run_clean", side_effect=failure):
            self._docs(root, [books_checks._state_unchecked(failure)])

    def test_two_problems_in_the_warnings_order(self):
        # A `tjs run --account` sets the full run's record aside; then an
        # input changes: two problems, listed as the warning lists them.
        root = _copy("state-set-aside")
        self.assertFalse((root / "work" / RUN_STARTED_FILE).exists())  # (a full run's)
        r = _tjs(root, "run", "--no-input", "--account", "margin")
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertTrue((root / "work" / RUN_STARTED_FILE).is_file())   # (no full run)
        _edit(root)
        self._docs(root, [RunProblem("inputs-changed", _CHANGED),
                          RunProblem("run-not-full", RUN_UNFINISHED)])

    def _stopped_first_run(self, name: str, account: str, trades: str) -> Path:
        """A project whose first `tjs run` stopped at the made-up row with no
        rate: no reports, no record, the run's mark and what it wrote."""
        crypto = "crypto = true\n" if account == "coins" else ""
        root = Path(private_dir(prefix="taxjson-books-state-key-")) / name
        root.mkdir()
        settings_files_project(root, accounts=f'[accounts.{account}]\ntype = "taxable"\n{crypto}',
                               files={f"inputs/{account}/trades.tt": trades})
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 1, r.stderr[-3000:])
        self.assertIn("no exchange rate", r.stderr)
        self.assertEqual(list((root / "reports").glob("*.sum")), [])
        self.assertFalse((root / "work" / FINGERPRINT_FILE).exists())
        self.assertTrue((root / "work" / RUN_STARTED_FILE).is_file())
        return root

    def _no_full_run(self, root: Path, views) -> None:
        """Each view's document and warning say the problem `tjs cash`
        refuses the same books with, word for word."""
        for argv in views:
            with self.subTest(argv=argv):
                code, doc, err = _run(root, *argv, "--json")
                self.assertEqual(code, 0, err[-600:])
                self.assertEqual(_banner_problems(err), [NO_FULL_RUN_RECORDED], err[-600:])
                self.assertEqual(doc[J.BOOKS_STATE_KEY],
                                 {"clean": False, "problems": [
                                     {"kind": "no-full-run", "text": NO_FULL_RUN_RECORDED}]})
        code, doc, err = _run(root, "cash", "--json")
        self.assertEqual((code, doc), (1, None), err[-600:])
        self.assertIn(f"error: {NO_FULL_RUN_RECORDED}", err)

    def test_a_first_run_stopped_in_the_crypto_chain(self):
        # The parse and the crypto chain written, none of the books of the
        # last stages (lib/clean PARTIAL_BOOKS): the views showed the rows
        # as clean (the review of TJ-5722).
        root = self._stopped_first_run("state-first-crypto", "coins", _CRYPTO_TRADES)
        work = root / "work"
        for name in ("coins_tt_trades.json", "coins_filled.json", "coins_sorted.json",
                     "coins_merged.json"):
            self.assertTrue((work / name).is_file(), name)
        self.assertEqual(sorted(work.glob("*_base.json")) + sorted(work.glob("*_gains*.json")),
                         [])
        self._no_full_run(root, _FIRST_RUN_VIEWS)

    def test_an_equity_first_run_stopped_after_its_parse(self):
        root = self._stopped_first_run("state-first-equity", "margin", _TRADES + _NO_RATE_ROW)
        self.assertTrue((root / "work" / "margin_tt_trades.json").is_file())
        self.assertEqual(sorted((root / "work").glob("margin_*base*.json")), [])
        self._no_full_run(root, (("check-dates",),))

    def test_the_first_run_after_a_clean_stopped(self):
        root = _copy("state-cleaned")
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        tt = root / "inputs" / "margin" / "trades.tt"
        tt.write_text(tt.read_text(encoding="utf-8") + _NO_RATE_ROW, encoding="utf-8")
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 1, r.stderr[-3000:])
        self.assertTrue((root / "work" / RUN_STARTED_FILE).is_file())
        self._no_full_run(root, (("check-dates",),))

    def test_a_run_with_no_input_after_a_stopped_first_run_keeps_its_mark(self):
        # The stopped run's rows stay in work/ when the folder is emptied and
        # run (no input: "nothing was computed"); with an export put back, no
        # run since, the views read them: said as no full run's, as `tjs cash`
        # refuses them, never clean (the review of TJ-5722). While the folder
        # is empty the commands still say the last run had no input.
        for account, trades, views in (("coins", _CRYPTO_TRADES, _FIRST_RUN_VIEWS),
                                       ("margin", _TRADES + _NO_RATE_ROW, (("check-dates",),))):
            with self.subTest(account=account):
                root = self._stopped_first_run(f"state-no-input-{account}", account, trades)
                tt = root / "inputs" / account / "trades.tt"
                tt.unlink()
                r = _tjs(root, "run", "--no-input")
                self.assertEqual(r.returncode, 0, r.stderr[-3000:])
                self.assertIn("no account had any input", r.stderr)
                self.assertTrue((root / "work" / RUN_STARTED_FILE).is_file())
                code, doc, err = _run(root, "check-dates", "--json")
                self.assertEqual((code, doc), (1, None), err[-600:])
                self.assertIn("the last run had no input", err)
                tt.write_text(_NO_RATE_ROW.replace("JPY", "CAD"), encoding="utf-8")
                self._no_full_run(root, views)

    def test_an_older_taxjsons_stopped_first_run(self):
        # A run of a release before the mark left none: the books it wrote
        # (lib/clean `holds_books`: the crypto chain, a broker export's
        # parse) still say no full run's.
        root = self._stopped_first_run("state-first-no-mark", "coins", _CRYPTO_TRADES)
        (root / "work" / RUN_STARTED_FILE).unlink()
        self._no_full_run(root, _FIRST_RUN_VIEWS)

    def test_the_mark_with_no_reports_and_a_full_runs_record(self):
        # No .sum, none of the books of the last stages: the mark, or an
        # account's books in work/, say the books are no full run's, unless a
        # full run's record is there (it removes the mark: one that stayed, a
        # removal that failed, says nothing more than the record).
        from taxjson.lib.clean import PARTIAL_BOOKS
        from taxjson.pipeline.config import load_config
        root = _copy("state-mark")
        for pattern in ("*.sum",):
            for p in (root / "reports").glob(pattern):
                p.unlink()
        for pattern in PARTIAL_BOOKS:
            for p in (root / "work").glob(pattern):
                p.unlink()
        cfg = load_config(root)
        self.assertEqual(books_checks._run_state_problems(root, cfg), [])
        (root / "work" / RUN_STARTED_FILE).write_text("", encoding="utf-8")
        self.assertEqual(books_checks._run_state_problems(root, cfg), [])
        (root / "work" / FINGERPRINT_FILE).unlink()
        self.assertEqual(books_checks._run_state_problems(root, cfg), [NO_FULL_RUN_RECORDED])
        (root / "work" / RUN_STARTED_FILE).unlink()
        self.assertEqual(books_checks._run_state_problems(root, cfg), [NO_FULL_RUN_RECORDED])
        from taxjson.lib.clean import holds_books
        for p in (root / "work").glob("margin_*.json"):
            p.unlink()
        self.assertFalse(holds_books(root / "work"))
        self.assertEqual(books_checks._run_state_problems(root, cfg), [])



class TestOneMakerPerKind(unittest.TestCase):
    """One fact has one text and one count whichever path says it (backlog
    TJ-5874): a view's warning and document (run-clean's problems) and the
    refusals' check (`tjs cash`, cli/books_checks `_books_older_than_inputs`,
    whose problems a document gets too when there are no reports). Each was
    worded twice: "the books in work/ are older than the inputs (...)" beside
    "inputs changed since the last full run (...)", a record set aside with
    changes one problem beside two, and a record that cannot be read said as
    an input that changed."""

    def _view(self, root: Path) -> list:
        code, doc, err = _run(root, "gains", "--json")
        self.assertEqual(code, 0, err[-600:])
        return doc[J.BOOKS_STATE_KEY]["problems"]

    def _refusal(self, root: Path) -> str:
        code, doc, err = _run(root, "cash", "--json")
        self.assertEqual((code, doc), (1, None), err[-600:])
        return err

    def test_a_changed_input(self):
        root = _copy("one-maker-changed", stale=True)
        self.assertEqual(self._view(root), [as_doc(RunProblem("inputs-changed", _CHANGED))])
        err = self._refusal(root)
        self.assertIn(f"error: {_CHANGED}", err)
        self.assertNotIn("older than the inputs", err)

    def test_a_record_that_cannot_be_read_is_its_own_sentence(self):
        root = _copy("one-maker-record")
        (root / "work" / FINGERPRINT_FILE).write_text("{", encoding="utf-8")
        probs = self._view(root)
        self.assertEqual([p["kind"] for p in probs], ["record-unreadable"], probs)
        self.assertTrue(probs[0]["text"].startswith(f"work/{FINGERPRINT_FILE} cannot be read ("),
                        probs[0])
        self.assertIn(f"error: {probs[0]['text']}", self._refusal(root))

    def test_a_record_set_aside_with_changes_is_two_problems_on_both_paths(self):
        root = _copy("one-maker-set-aside")
        r = _tjs(root, "run", "--no-input", "--account", "margin")
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        _edit(root)
        both = [RunProblem("inputs-changed", _CHANGED), RunProblem("run-not-full", RUN_UNFINISHED)]
        self.assertEqual(self._view(root), [as_doc(p) for p in both])
        err = self._refusal(root)
        self.assertIn(f"error: {_CHANGED}\n", err)
        self.assertIn(RUN_UNFINISHED, err)
        self.assertNotIn(f"{RUN_UNFINISHED}; inputs changed", err)

    def test_inputs_that_cannot_be_read_are_one_kind_on_both_paths(self):
        # Reading the inputs fails (a made-up failure, patched in): run-clean
        # let the error out and the views said `unchecked`, where the
        # refusals said `inputs-unreadable` (backlog TJ-5896): one maker now.
        root = _copy("one-maker-unreadable")
        failure = PermissionError(13, "Permission denied", "inputs/margin/trades.tt")
        with mock.patch("taxjson.lib.checklist.input_fingerprint", side_effect=failure):
            probs = self._view(root)
            err = self._refusal(root)
        self.assertEqual([p["kind"] for p in probs], ["inputs-unreadable"], probs)
        self.assertEqual(probs[0]["text"], f"the inputs cannot be read: {failure}")
        self.assertIn(f"error: {probs[0]['text']}", err)

    def test_the_box18_split_is_named_beside_a_change_on_both_paths(self):
        # Inputs changed and the run's T5 box 18 split stale: run-clean named
        # both, the refusals' check (and a document with no reports) the
        # change alone (backlog TJ-5896): one answer, said in full by each.
        root = _copy("one-maker-box18", stale=True)
        made_up = "work/box18 split: made up"
        with mock.patch("taxjson.lib.cg_dividends.split_state", return_value=made_up):
            probs = self._view(root)
            err = self._refusal(root)
        both = [RunProblem("inputs-changed", _CHANGED), RunProblem("box18-split", made_up)]
        self.assertEqual(probs, [as_doc(p) for p in both])
        self.assertIn(f"error: {_CHANGED}\n", err)
        self.assertIn(made_up, err)

    def test_code_it_cannot_read_is_refused_with_its_own_fix(self):
        # The running taxjson's own code cannot be read (a made-up failure,
        # patched in): which taxjson built the books cannot be told. The
        # refusals say it as run-clean does (one maker, TJ-5896), and its fix
        # is a reinstall: `tjs run` cannot help (the review of 2026-12-10).
        root = _copy("one-maker-code-unknown")
        failure = OSError("a made-up failure")
        with mock.patch("taxjson.pipeline.freshness.package_fingerprint", side_effect=failure):
            probs = self._view(root)
            err = self._refusal(root)
        self.assertEqual([p["kind"] for p in probs], ["code-unknown"], probs)
        said = " ".join(err.split())
        self.assertIn(f"error: {probs[0]['text']}", said)
        self.assertIn(books_checks.CODE_UNKNOWN_FIX, said)
        self.assertNotIn("Run `tjs run` first.", said)

    def test_with_no_reports_the_books_problems_are_run_cleans(self):
        # No reports (a run stopped before them): the problems are the
        # refusals' check's, in run-clean's words.
        from taxjson.pipeline.config import load_config
        root = _copy("one-maker-no-reports")
        for p in (root / "reports").glob("*.sum"):
            p.unlink()
        (root / "work" / FINGERPRINT_FILE).write_text("{", encoding="utf-8")
        probs = books_checks._run_state_problems(root, load_config(root))
        self.assertEqual([p.kind for p in probs], ["run-stopped", "record-unreadable"], probs)
        self.assertTrue(str(probs[1]).startswith(f"work/{FINGERPRINT_FILE} cannot be read ("),
                        probs)


class TestTheChecklistAndYearsSayKinds(unittest.TestCase):
    """`tjs checklist --json` and `tjs years --json` (NONE entries: no
    `books_state`) said the run state as prose only: the run-clean step's
    `detail`, its problems joined with "; " (one may hold "; " itself), and a
    year's `changed`, a text (backlog TJ-5872). The step gives its problems
    as every document gives one, kept with the verdict; a year the kind of
    its change."""

    def _step(self, root: Path, *argv: str) -> dict:
        code, doc, err = _run(root, "checklist", *argv, "--json")
        step, = [s for s in doc["steps"] if s["id"] == "run-clean"]
        return step

    def test_the_run_clean_steps_problems(self):
        root = _copy("checklist-kinds", stale=True)
        self.assertIsNone(self._step(root)["problems"])            # (not checked yet)
        step = self._step(root, "--run", "--only", "run-clean")
        self.assertEqual(step["status"], "attention", step)
        self.assertEqual(step["problems"], [as_doc(RunProblem("inputs-changed", _CHANGED))])
        self.assertEqual(step["detail"], _CHANGED)
        # The verdict kept: the list without --run says what --run found.
        self.assertEqual(self._step(root)["problems"], step["problems"])
        clean = _copy("checklist-kinds-clean")
        self.assertEqual(self._step(clean, "--run", "--only", "run-clean")["problems"], [])

    def test_a_step_that_judged_nothing_has_no_list(self):
        # No reports (a run that stopped before them): the step judged
        # nothing, so `problems` is null, never [] ("none found") while every
        # view says the books are no full run's (backlog TJ-5890: it said []).
        from taxjson.lib import checklist as CL
        root = _copy("checklist-kinds-blocked")
        for p in (root / "reports").glob("*.sum"):
            p.unlink()
        (root / "work" / FINGERPRINT_FILE).unlink()
        code, doc, err = _run(root, "gains", "--json")
        self.assertEqual(code, 0, err[-600:])
        self.assertEqual([p["kind"] for p in doc[J.BOOKS_STATE_KEY]["problems"]],
                         ["run-stopped", "no-full-run"])
        step = self._step(root, "--run", "--only", "run-clean")
        self.assertEqual((step["status"], step["detail"]), ("todo", "no reports/ yet"), step)
        self.assertIsNone(step["problems"], step)
        # The verdict kept: the list without --run says it too.
        step = self._step(root)
        self.assertEqual(step["status"], "todo", step)
        self.assertIsNone(step["problems"], step)
        # The detector's own verdict there (the views' check calls it): blocked,
        # with no list; each status but a judgement gives none.
        blocked = CL.Result("run-clean", "blocked", "no reports — run `tjs run`", problems=None)
        self.assertIsNone(CL._step_problems(blocked))
        for status in ("blocked", "todo"):
            with self.subTest(status=status):
                self.assertIsNone(CL._step_problems(CL.Result("run-clean", status, "x")))
                self.assertIsNone(CL._stored_problems("run-clean", {"status": status}))
        self.assertEqual(CL._step_problems(CL.Result("run-clean", "done", "x")), [])
        self.assertEqual(CL._stored_problems("run-clean", {"status": "done"}), [])

    def test_a_years_change_has_its_kind(self):
        top = _copy_years("years-kinds", stale=True).parent
        code, doc, err = _run(top, "years", "--json")
        self.assertEqual(code, 0, err[-600:])
        by = {y["year"]: y for y in doc["years"]}
        self.assertEqual(by[2024]["changed_kind"], "inputs-changed", by[2024])
        (top / "2024" / "work" / FINGERPRINT_FILE).write_text("{", encoding="utf-8")
        code, doc, err = _run(top, "years", "--json")
        by = {y["year"]: y for y in doc["years"]}
        self.assertEqual((by[2024]["stale"], by[2024]["changed_kind"]),
                         (True, "record-unreadable"), by[2024])


class TestASnapshotKeepsTheBooksState(unittest.TestCase):
    """`tjs snapshot` recorded the books' state (TJ-5822); `tjs compare
    --save`, the other way to make a snapshot, did not, nothing read the
    record, and reports with work/ removed were copied as clean books
    (backlog TJ-5876, TJ-5870)."""

    def test_compare_save_records_it_and_the_list_and_a_compare_say_it(self):
        root = _copy("snapshot-save-stale", stale=True)
        code, doc, err = _run(root, "compare", "--save", "zzs", "--json")
        self.assertEqual(code, 0, err[-600:])
        kept = json.loads((root / "work" / "compare" / "zzs" / "snapshot.json").read_text(
            encoding="utf-8"))
        self.assertEqual(kept["books_state"], {"clean": False, "problems": [
            as_doc(RunProblem("inputs-changed", _CHANGED))]})
        code, doc, err = _run(root, "compare", "--list", "--json")
        listed = {i["name"]: i for i in doc["snapshots"]}
        self.assertIs(listed["zzs"]["books_clean"], False)
        code, out, err = inproc(root, "compare", "--list")
        self.assertIn("zzs !", out)
        code, doc, err = _run(root, "compare", "zzs", "--json")
        self.assertEqual(doc["books_before"], kept["books_state"])
        said = " ".join(err.split())
        self.assertIn("snapshot zzs", said)
        self.assertIn("was taken of books that were not the clean result of their inputs - "
                      + _CHANGED, said)

    def test_a_later_taxjsons_problem_still_reads_not_clean(self):
        # A problem of a kind (or with a key) this taxjson does not know, as a
        # later one may record: the snapshot is still not clean, its text said
        # (it read as "nothing recorded": the review of 2026-12-10).
        root = _copy("snapshot-save-later", stale=True)
        code, doc, err = _run(root, "compare", "--save", "zzl", "--json")
        self.assertEqual(code, 0, err[-600:])
        record = root / "work" / "compare" / "zzl" / "snapshot.json"
        kept = json.loads(record.read_text(encoding="utf-8"))
        later = [{"kind": "a-later-kind", "text": "made up, of a later taxjson"},
                 {"kind": "inputs-changed", "text": _CHANGED, "since": "a later key"}]
        kept["books_state"] = {"clean": False, "problems": later}
        record.write_text(json.dumps(kept, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        code, doc, err = _run(root, "compare", "--list", "--json")
        self.assertIs({i["name"]: i for i in doc["snapshots"]}["zzl"]["books_clean"], False)
        code, doc, err = _run(root, "compare", "zzl", "--json")
        self.assertEqual(doc["books_before"], {"clean": False, "problems": later})
        said = " ".join(err.split())
        self.assertIn("was taken of books that were not the clean result of their inputs - "
                      "made up, of a later taxjson - " + _CHANGED, said)

    def test_clean_books_are_recorded_clean_and_say_nothing(self):
        root = _copy("snapshot-save-clean")
        code, doc, err = _run(root, "compare", "--save", "zzc", "--json")
        self.assertEqual(code, 0, err[-600:])
        code, doc, err = _run(root, "compare", "--list", "--json")
        self.assertIs({i["name"]: i for i in doc["snapshots"]}["zzc"]["books_clean"], True)
        code, doc, err = _run(root, "compare", "zzc", "--json")
        self.assertEqual(doc["books_before"], _CLEAN)
        self.assertNotIn("was taken of books", err)

    def test_reports_with_no_work_are_books_to_judge(self):
        root = _copy("snapshot-no-work")
        shutil.rmtree(root / "work")
        code, doc, err = _run(root, "snapshot", "--json")
        self.assertEqual(code, 0, err[-600:])
        self.assertIs(doc[J.BOOKS_STATE_KEY]["clean"], False, doc[J.BOOKS_STATE_KEY])

    def test_reports_with_no_work_are_judged_by_the_dispatcher_too(self):
        # The same rule for every command the dispatcher checks, not tjs
        # snapshot alone (the review of 2026-12-10): it read "no books to
        # judge", clean and no warning; it warns now, its exit code as it was
        # (tips: 2, the accounts it could not scan with no work/).
        root = _copy("dispatched-no-work")
        shutil.rmtree(root / "work")
        for argv, usual in ((("tips", "--json"), 2), (("compare", "--list", "--json"), 0)):
            with self.subTest(argv=argv):
                code, doc, err = _run(root, *argv)
                self.assertEqual(code, usual, err[-600:])
                self.assertIs(doc[J.BOOKS_STATE_KEY]["clean"], False, doc[J.BOOKS_STATE_KEY])
                self.assertIn(_BANNER, " ".join(err.split()))

class TestWhoGetsNoKey(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.clean = _copy("none-clean")
        cls.stale = _copy("none-stale", stale=True)

    def test_a_command_that_reads_no_books(self):
        # elections reads no books: no check, no key, stale or not.
        self.assertEqual(BS.BOOKS_STATE["elections"].state, BS.NONE)
        for root in (self.clean, self.stale):
            code, doc, err = _run(root, "elections", "--json")
            self.assertEqual(code, 0, err[-600:])
            self.assertNotIn(J.BOOKS_STATE_KEY, doc)

    def test_no_entry_that_reads_no_books_says_a_state(self):
        # The writer's own rule, for every such entry: whatever a check
        # found, nothing is kept for its documents.
        none = sorted(c for c, r in BS.BOOKS_STATE.items() if r.state == BS.NONE)
        self.assertTrue(none)
        for cmd in none:
            with self.subTest(cmd=cmd), mock.patch.object(run_state, "in_main", True), \
                    mock.patch.object(run_state, "current_cmd", cmd):
                args = argparse.Namespace(cmd=cmd)
                books_checks.note_books(args, [_MADE_UP])
                books_checks.relay_books(args, {J.BOOKS_STATE_KEY: _CLEAN})
                self.assertIsNone(J.said_by(args))

    def test_an_earlier_years_lock_reads_no_books(self):
        # _NO_CHECK: `tjs amt YEAR` prints what 2023's lock recorded,
        # whatever became of 2024's books: no warning, no key.
        stale = _copy_years("none-years-stale", stale=True)
        code, doc, err = _run(stale, *_argv_years("amt YEAR"))
        self.assertEqual((code, doc["recorded"], doc["year"]), (0, True, 2023), err[-600:])
        self.assertNotIn(_BANNER, err)
        self.assertNotIn(J.BOOKS_STATE_KEY, doc)

    def test_the_modes_that_make_no_check_are_the_tables(self):
        # _NO_CHECK is the table's `unchecked`: the CRA slip import is no
        # longer one (TJ-5800: TestTheCraImportChecksTheBooksItPlacesBy).
        self.assertEqual(sorted(_NO_CHECK), ["amt YEAR"])

    def test_nothing_is_left_said_when_the_command_line_returns(self):
        code, doc, err = _run(self.stale, "gains", "--json")
        self.assertEqual(doc[J.BOOKS_STATE_KEY]["clean"], False)
        # (nothing is held: the state was the command's argument, TJ-5696)
        self.assertFalse(hasattr(J, "_books_state"))
        # ...so a tool run on its own afterwards prints the command's
        # document without the key: it checked no books.
        self.assertEqual(J.versioned({"rows": []}, "gains"), {"schema_version": 1, "rows": []})

    def test_before_any_run_there_is_nothing_to_judge(self):
        # No work/: the dispatcher makes no check, and the one document a
        # warn entry still prints says what the check says of books with
        # nothing to judge.
        root = _copy("none-no-books")
        for d in ("work", "reports"):
            shutil.rmtree(root / d)
        code, doc, err = _run(root, "compare", "--list", "--json")
        self.assertEqual(code, 0, err[-600:])
        self.assertEqual(doc[J.BOOKS_STATE_KEY], _CLEAN)
        # `tjs checklist --run` writes its results in work/: still no run's.
        # Their note is all work/.deps/ holds (how `tjs clean` knows them
        # as taxjson's, TJ-6186): no record of a run.
        inproc(root, "checklist", "--run")
        self.assertEqual(sorted(p.name for p in (root / "work").iterdir()),
                         [".deps", "checklist_results.json"])
        self.assertEqual(sorted(p.name for p in (root / "work" / ".deps").iterdir()),
                         ["checklist_results.json.json"])
        code, doc, err = _run(root, "compare", "--list", "--json")
        self.assertEqual(code, 0, err[-600:])
        self.assertNotIn(_BANNER, err)
        self.assertEqual(doc[J.BOOKS_STATE_KEY], _CLEAN)

    def test_a_run_with_no_input_leaves_nothing_to_judge(self):
        # Every account's folder empty: the run computes nothing and says
        # so (exit 0), and leaves no mark of a run that stopped.
        root = canada_2024_project(
            Path(private_dir(prefix="taxjson-books-state-key-")) / "none-no-input",
            '[accounts.margin]\ntype = "taxable"\n', year=2025)
        (root / "inputs" / "margin").mkdir(parents=True)
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertIn("nothing was computed", " ".join(r.stderr.split()))
        self.assertFalse((root / "work" / RUN_STARTED_FILE).exists())
        # (The commands that read books stop with "the last run had no
        # input": cli/command_checks `_refuse_no_input_books`, TJ-0155.)
        from taxjson.pipeline.config import load_config
        self.assertEqual(books_checks._run_state_problems(root, load_config(root)), [])

    def test_a_check_made_outside_the_dispatcher_says_the_warning_only(self):
        # A command's function called as one (a test): its banner as
        # before, nothing kept for a document.
        from taxjson.pipeline.config import load_config
        self.assertFalse(run_state.in_main)
        err, args = io.StringIO(), argparse.Namespace(cmd="gains")
        with mock.patch.object(run_state, "current_cmd", "gains"), contextlib.redirect_stderr(err):
            books_checks._say_run_state(self.stale, load_config(self.stale), [_CHANGED])
            books_checks.note_books(args, [RunProblem("inputs-changed", _CHANGED)])
        self.assertEqual(_banner_problems(err.getvalue()), [_CHANGED])
        self.assertIsNone(J.said_by(args))


class TestTheContractAddsWhatTheCommandSaid(unittest.TestCase):
    """lib/json_contract: `versioned` adds the key to the documents of the
    command that checked its books, and to no other. What the command
    found is an argument (`said`, `said_of`'s), never module state
    (backlog TJ-5696)."""

    def test_none_said_no_key(self):
        self.assertEqual(J.versioned({"rows": []}, "gains"), {"schema_version": 1, "rows": []})
        self.assertEqual(J.versioned({"rows": []}, "gains", None),
                         {"schema_version": 1, "rows": []})

    def test_the_commands_own_outputs_only(self):
        said = books_checks.books_state([_MADE_UP])
        given = J.said_of("compare", said)
        for output in ("compare", "compare --list"):
            doc = J.versioned({"x": 1}, output, given)
            self.assertEqual(doc[J.BOOKS_STATE_KEY], said)
            self.assertEqual(list(doc), ["schema_version", "x", J.BOOKS_STATE_KEY])
        for output in ("gains", "wash-radar", "sum", "compare-versions"):
            self.assertNotIn(J.BOOKS_STATE_KEY, J.versioned({"x": 1}, output, given))
        # The document's value is its own copy.
        J.versioned({"x": 1}, "compare", given)[J.BOOKS_STATE_KEY]["problems"].append("more")
        self.assertEqual(J.versioned({"x": 1}, "compare", given)[J.BOOKS_STATE_KEY], said)

    def test_an_outputs_command_is_its_first_word_whole(self):
        for output, command in (("fees-sum", "fees-sum"), ("fees", "fees"),
                                ("compare --list", "compare"), ("amt YEAR", "amt"),
                                ("fx-cash --ledger v2", "fx-cash"),
                                ("gains-base", "gains-base"), ("taxjson-audit", "taxjson-audit")):
            self.assertEqual(J.command_of(output), command)
        # An output of more words than one is a mode of its command. Of
        # the commands that check their books these, and no other, get
        # the key by their first word (the one of _NO_CHECK makes no check).
        modes = sorted(o for o in J.SCHEMAS if o != J.command_of(o))
        for output in modes:
            self.assertIn(J.command_of(output), BS.BOOKS_STATE)
        self.assertEqual([o for o in modes if BS.BOOKS_STATE[J.command_of(o)].state != BS.NONE],
                         ["amt YEAR", "compare --delete", "compare --list", "compare --save",
                          "fx-cash --ledger v2", "slip-audit --import-cra",
                          "ticker-map --suggest"])

    def _sharing(self) -> list:
        """(command, output) for each `--json` output whose command's name
        starts with another command's: `fees` and `fees-sum`."""
        return sorted((c, o) for c in BS.BOOKS_STATE for o in J.SCHEMAS
                      if J.command_of(o) != c and J.command_of(o).startswith(c))

    def test_a_check_never_reaches_a_command_of_a_name_that_starts_the_same(self):
        pairs = self._sharing()
        for pair in (("fees", "fees-sum"), ("gains", "gains-base"), ("gains", "gains-cra"),
                     ("divs", "divs-sum"), ("trades", "trades-sum"), ("roc", "roc-sum"),
                     ("dil", "dil-sum"), ("leaps", "leaps-sum"), ("staking", "staking-sum")):
            self.assertIn(pair, pairs)
        said = books_checks.books_state([_MADE_UP])
        for command, output in pairs:
            with self.subTest(command=command, output=output):
                # The shorter name's check, the longer name's document...
                self.assertNotIn(J.BOOKS_STATE_KEY,
                                 J.versioned({"x": 1}, output, J.said_of(command, said)))
                # ...and the other way round.
                longer = J.said_of(J.command_of(output), said)
                for own in (o for o in J.SCHEMAS if J.command_of(o) == command):
                    self.assertNotIn(J.BOOKS_STATE_KEY, J.versioned({"x": 1}, own, longer))
                self.assertEqual(J.versioned({"x": 1}, output, longer)[J.BOOKS_STATE_KEY], said)

    def test_the_same_in_a_commands_own_run(self):
        # `tjs gains --json` and `tjs fees --json` over stale books, by
        # the dispatcher: while each runs, right after its check is kept, a
        # document of the command whose name starts the same is made in the
        # same process with what it kept. It has no key; the command's own
        # has it.
        stale = _copy("contract-sharing", stale=True)
        said_of, made = J.said_of, {}

        def kept_then_made(command, value):
            given = said_of(command, value)
            for c, o in self._sharing():
                if c == command:
                    made[o] = J.versioned({"x": 1}, o, given)
            made[command] = J.versioned({"x": 1}, command, given)
            return given

        for command, others in (("gains", ("gains-base", "gains-cra")), ("fees", ("fees-sum",))):
            with self.subTest(command=command):
                made.clear()
                with mock.patch.object(J, "said_of", side_effect=kept_then_made):
                    code, doc, err = _run(stale, command, "--json")
                self.assertEqual(code, 0, err[-600:])
                stale_state = {"clean": False, "problems": [
                    {"kind": "inputs-changed", "text": _CHANGED}]}
                self.assertEqual(doc[J.BOOKS_STATE_KEY], stale_state)
                self.assertEqual(sorted(made), sorted((command,) + others))
                self.assertEqual(made[command][J.BOOKS_STATE_KEY], stale_state)
                for other in others:
                    self.assertEqual(made[other], {"schema_version": J.SCHEMAS[other], "x": 1})

    def test_a_relayed_state_is_said_for_the_relaying_command_only(self):
        # `tjs amt` reads `tjs estimate --json`: that document's key is
        # amt's word for its own documents, inside the dispatcher only.
        said = books_checks.books_state([_MADE_UP])
        args = argparse.Namespace(cmd="amt")
        books_checks.relay_books(args, {J.BOOKS_STATE_KEY: said})
        self.assertIsNone(J.said_by(args))                      # (called as a function)
        with mock.patch.object(run_state, "in_main", True):
            for doc in ({}, {"estimate": {}}, None, [said]):
                books_checks.relay_books(args, doc)
                self.assertIsNone(J.said_by(args))              # (a document that says none)
            books_checks.relay_books(args, {J.BOOKS_STATE_KEY: said})
        self.assertEqual(J.versioned({}, "amt", J.said_by(args))[J.BOOKS_STATE_KEY], said)
        self.assertNotIn(J.BOOKS_STATE_KEY, J.versioned({}, "estimate", J.said_by(args)))

    def test_a_document_with_another_state_is_refused(self):
        given = J.said_of("gains", books_checks.books_state([]))
        again = J.versioned(J.versioned({"x": 1}, "gains", given), "gains", given)
        self.assertEqual(again[J.BOOKS_STATE_KEY], _CLEAN)
        with self.assertRaises(ValueError):
            J.versioned({J.BOOKS_STATE_KEY: {"clean": False, "problems": ["x"]}}, "gains", given)

    def test_a_value_of_another_shape_is_never_said(self):
        # The key has one shape, the writer's: nothing else is passed on.
        for value in ({}, {"clean": True}, {"clean": True, "problems": ["x"]},
                      {"clean": False, "problems": []}, {"clean": 1, "problems": []},
                      {"clean": False, "problems": [1]}, {"clean": False, "problems": "x"},
                      {"clean": False, "problems": ["x"], "more": 1},
                      # a problem is an object of a known kind (TJ-5853)
                      {"clean": False, "problems": ["x"]},
                      {"clean": False, "problems": [{"kind": "no-such-kind", "text": "x"}]},
                      {"clean": False, "problems": [{"kind": "unchecked"}]},
                      {"clean": False, "problems": [{"kind": "unchecked", "text": "x",
                                                     "year": "2024"}]},
                      {"clean": False, "problems": [{"kind": "unchecked", "text": "x",
                                                     "more": 1}]}):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    J.said_of("gains", value)

    def test_the_state_is_each_commands_argument_never_module_state(self):
        # Two commands' arguments keep each its own; nothing is held by the
        # contract, so a command started after another (a chain's next, one
        # run inside another) has none of the other's (TJ-5696: the module
        # global it replaced was forgotten and given back by hand).
        for name in ("_books_state", "say_books_state", "forget_books_state",
                     "books_state_scope"):
            self.assertFalse(hasattr(J, name), name)
        outer, inner = argparse.Namespace(cmd="audit"), argparse.Namespace(cmd="sanity")
        with mock.patch.object(run_state, "in_main", True):
            books_checks.note_books(outer, [RunProblem("unchecked", "outer")])
            books_checks.note_books(inner, [])
        self.assertEqual(J.versioned({}, "sanity", J.said_by(inner))[J.BOOKS_STATE_KEY], _CLEAN)
        self.assertEqual(J.versioned({}, "audit", J.said_by(outer))[J.BOOKS_STATE_KEY],
                         books_checks.books_state([RunProblem("unchecked", "outer")]))
        self.assertNotIn(J.BOOKS_STATE_KEY, J.versioned({}, "audit", J.said_by(inner)))

    def test_handed_to_a_tools_process_and_taken_out_of_its_environment(self):
        # The value names the process that set it: the tool's parent (the
        # tool passes its os.getppid(), which is this process here).
        self.assertEqual(J.books_state_env(None), {})
        said = books_checks.books_state([_MADE_UP])
        env = dict(J.books_state_env(J.said_of("harvest", said)))
        self.assertEqual(list(env), [J.BOOKS_STATE_ENV])
        self.assertEqual(json.loads(env[J.BOOKS_STATE_ENV]), [os.getpid(), "harvest", said])
        taken = J.take_books_state(env, os.getpid())
        self.assertEqual(env, {})
        self.assertEqual(J.versioned({}, "harvest", taken)[J.BOOKS_STATE_KEY], said)
        # Set by another process (the parent's parent: exported further
        # up), or text that is not the command's: dropped, no key.
        mine = json.dumps(["harvest", said])[1:-1]
        for junk, parent in ((f"[{os.getpid()}, {mine}]", os.getppid()),
                             (f"[{os.getpid()}, {mine}]", 0),
                             (f"[true, {mine}]", 1), (f'["{os.getpid()}", {mine}]', os.getpid()),
                             (f"[{mine}]", os.getpid()),
                             ("", 1), ("{", 1), ("[1, 2]", 1), ('[1, "harvest", "clean"]', 1),
                             ('"harvest"', 1), ('[1, "harvest", {"clean": true}]', 1),
                             ('[1, "harvest", {"clean": true, "problems": ["made up"]}]', 1),
                             ('[1, "harvest", {"clean": false, "problems": [1]}]', 1),
                             ('[1, "harvest", {"clean": 0, "problems": ["made up"]}]', 1),
                             ('[1, "harvest", {"clean": false, "problems": ["x"], "more": 1}]', 1)):
            with self.subTest(junk=junk, parent=parent):
                env = {J.BOOKS_STATE_ENV: junk}
                self.assertIsNone(J.take_books_state(env, parent))
                self.assertEqual(env, {})
        self.assertNotIn(J.BOOKS_STATE_ENV, os.environ)


class TestAnInheritedHandOff(unittest.TestCase):
    """TAXJSON_BOOKS_STATE that no command running the tool set (exported in
    a shell, passed on by a process between) reaches no document and no
    file: `tjs` drops it at its start (cli/main `main`), pipeline/dispatch
    `run_cmd` passes a child only what the command said (its `said`), and a
    tool takes it from its parent process only (bin/_entry)."""

    @classmethod
    def setUpClass(cls):
        cls.stale = _copy("inherited-stale", stale=True)

    @staticmethod
    def _value(pid: int, command: str = "fees-sum") -> str:
        return json.dumps([pid, command, _CLEAN])

    def test_tjs_drops_it_at_its_start(self):
        # What the environment holds while the command runs, when its check
        # of the books is kept: the inherited value is gone.
        said_of, held = J.said_of, []

        def kept(command, value):
            held.append(os.environ.get(J.BOOKS_STATE_ENV))
            return said_of(command, value)
        with mock.patch.dict(os.environ, {J.BOOKS_STATE_ENV: self._value(os.getpid(), "gains")}), \
                mock.patch.object(J, "said_of", side_effect=kept):
            code, doc, err = _run(self.stale, "gains", "--json")
        self.assertEqual(code, 0, err[-600:])
        self.assertEqual(held, [None])
        self.assertEqual(_texts(doc[J.BOOKS_STATE_KEY]), {"clean": False, "problems": [_CHANGED]})

    def test_a_child_gets_what_the_command_said_and_nothing_else(self):
        from taxjson.pipeline import dispatch
        seen = []

        def ran(cmd, **kw):
            seen.append(kw.get("env"))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        tool = python_module_argv("taxjson.bin.taxjson_fees", ["made-up.json"])
        said = books_checks.books_state([_MADE_UP])
        with mock.patch.dict(os.environ, {J.BOOKS_STATE_ENV: self._value(os.getppid())}), \
                mock.patch.object(dispatch, "_use_subprocess", return_value=True), \
                mock.patch.object(dispatch.subprocess, "run", side_effect=ran):
            dispatch.run_cmd(tool, capture_output=True)         # nothing said
            dispatch.run_cmd(["true"])                          # no tool
            dispatch.run_cmd(tool, capture_output=True,
                             said=J.said_of("fees-sum", said))  # said: its own
            dispatch.run_cmd(["true"], said=J.said_of("fees-sum", said))   # no tool: none
        self.assertEqual(len(seen), 4)
        for env in (seen[0], seen[1], seen[3]):
            self.assertIsInstance(env, dict)
            self.assertNotIn(J.BOOKS_STATE_ENV, env)
        self.assertEqual(json.loads(seen[2][J.BOOKS_STATE_ENV]), [os.getpid(), "fees-sum", said])

    def _tool(self, value: str) -> dict:
        """`taxjson-fees-sum`'s document, the tool run as a process of its
        own (bin/_entry, as pipeline/dispatch runs it) with `value` in its
        environment; this process is its parent."""
        env = dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0")
        env["PYTHONPATH"] = os.pathsep.join(
            [str(_paths.REPO / "src")] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        env[J.BOOKS_STATE_ENV] = value
        r = subprocess.run(python_module_argv("taxjson.bin._entry", [
            "taxjson_fees", "work/margin_base.json", "--json"]), cwd=self.stale, env=env,
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=600)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        return json.loads(r.stdout)

    def test_a_tool_takes_it_from_its_parent_only(self):
        # Set by the parent's parent, or in a form no taxjson sets: no key.
        for value in (self._value(os.getppid()), json.dumps(["fees-sum", _CLEAN])):
            with self.subTest(value=value):
                self.assertNotIn(J.BOOKS_STATE_KEY, self._tool(value))
        # Set by its parent: the hand-off, taken.
        self.assertEqual(self._tool(self._value(os.getpid()))[J.BOOKS_STATE_KEY], _CLEAN)

    def test_a_run_writes_it_into_no_file(self):
        # A full run whose tools run as processes of their own, the variable
        # exported to it: no document a stage writes carries the key.
        root = _copy("inherited-run")
        for value in (self._value(os.getpid(), "wash-radar"),
                      json.dumps(["wash-radar", _CLEAN])):
            with self.subTest(value=value):
                r = _tjs(root, "run", "--no-input",
                         env_extra={"TAXJSON_DISPATCH": "subprocess", J.BOOKS_STATE_ENV: value})
                self.assertEqual(r.returncode, 0, r.stderr[-3000:])
                self.assertTrue((root / "reports" / "wash_radar_margin.json").is_file())
                for p in sorted((root / "reports").glob("*.json")) + sorted(
                        (root / "work").glob("*.json")):
                    doc = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(doc, dict):
                        self.assertNotIn(J.BOOKS_STATE_KEY, doc, p.name)


if __name__ == "__main__":
    unittest.main()
