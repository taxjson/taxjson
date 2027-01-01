"""Which commands refuse, warn of or say nothing about stale books is one table
(backlog TJ-5617): cli/books_state `BOOKS_STATE`, every command once. It was
three hand-kept places (the dispatcher's banner set, the handlers that refused
and the ones that warned themselves), so a new command that reads work/ said
nothing by default, and `tjs carryover`, a balance that goes on a return, only
warned.

A synthetic Canadian project of one taxable account (made-up tickers), run
once; a copy made stale by changing one made-up row of its .tt file after the
run, and another closed (`close-year`) before that change, which check-filed
reads to. `tjs handoff` reads a per-year project instead: 2023 closed, 2024
claiming part of its loss back to 2023 (`[carryover] claimed`), an input added
after 2024's run. Every command of the table runs in this process on a stale
copy: a "refuse" command exits 1 naming the changed file and prints nothing on
stdout; a "warn" command prints the banner on stderr and exits as it does on
the clean project. The table names every function that checks the books
itself. The owner's rulings of 2026-12-04: carryover refuses stale books and
exits 2 on a missing base book, with or without [[capital_gains_dividends]];
with no full run's record at all the views warn in the filing commands' words
(the file times called the books clean); handoff, a filing-facing report,
refuses stale books (it exited 2 when its claim check's ledger refused them).
The follow-ups (TJ-5664): the checklist's handoff step names the problem; a
record a run set aside is said in one text by every refusal; ticker-map
--suggest warns; the no-input refusal is the table's; the cash commands check
the cash events once; carryover's missing book comes before a box 18 entry the
books cannot apply. Synthetic data only."""
import ast
import importlib
import json
import shutil
import unittest
from pathlib import Path
from unittest import mock

import _paths
from _support.cli_command_runs import _tjs
from _support.cli_inproc import inproc
from _support.years_shared_tobase_runs import shared_tobase_years
from _tmpfiles import private_dir

from taxjson.cli import books_checks as cli_checks
from taxjson.cli import books_state as BS
from taxjson.cli import command_checks as cli_command_checks
from taxjson.cli import listings as cli_listings
from taxjson.cli import main as cli_main
from taxjson.cli import parser
from taxjson.cli import summaries as cli_summaries
from taxjson.lib import json_contract
from taxjson.lib.checklist import RUN_UNFINISHED
from taxjson.lib.fingerprint_record import FINGERPRINT_FILE, NO_FULL_RUN_RECORDED

CLI = _paths.SRC / "taxjson" / "cli"
_TOML = ('[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
         'source_currencies = []\nprovince = "ON"\n\n'
         '[accounts.margin]\ntype = "taxable"\n\n'
         '[instalments]\nbasis = "current_year"\nwithheld = 0\n')
_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQA.TO 10 CAD 100.00 -1000.00 0\n"
           "BUYSELL 2025-03-06 10:00:00 ZZQA.TO -5 CAD 110.00 550.00 0\n"
           "BUYSELL 2025-04-07 10:00:00 ZZQB.TO 10 CAD 50.00 -500.00 0\n"
           "BUYSELL 2025-06-09 10:00:00 ZZQB.TO -10 CAD 40.00 400.00 0\n")
# The made-up row changed after the run (its price), and what a refusal names.
_EDIT = ("ZZQA.TO -5 CAD 110.00 550.00", "ZZQA.TO -5 CAD 111.00 555.00")
_CHANGED = "changed: inputs/margin/trades.tt"
_BANNER = "these books are not the clean result of the current inputs"
# A dated RENAME line in ticker.map (made up): `tjs format-map` moves it to
# a .tt file, the one mode of it that reads the books.
_MAP = "RENAME ZZQA.TO ZZQR.TO 2025-09-01\n"
# What a command needs on its command line to run at all.
_ARGS = {"buy-check": ("ZZQA.TO",), "sell-check": ("ZZQA.TO",),
         "reconcile-slips": ("slips.csv",), "close-year": ("--yes",),
         "ticker-map": ("--suggest",)}

# The checks a command makes of its books.
_CHECKS = {"_warn_run_state", "_run_state_problems", "_books_older_than_inputs",
           "_refuse_books_older_than_inputs", "_refuse_cash_older_than_inputs",
           "_refuse_sum_books", "_refuse_t1135_books", "_refuse_stale_write",
           "_warn_years_run_state", "_year_run_state"}
# The functions that call one and are no command's own.
_MECHANISM = {
    "books_checks._refuse_cash_older_than_inputs": "a check",
    "books_checks._refuse_books_older_than_inputs": "a check",
    "books_checks._warn_run_state": "the banner",
    "books_checks._year_run_state": "one year's check for the warning over the books of "
                                    "several years (update-tobase-map's, format-map's): "
                                    "`_warn_years_run_state`",
    "books_checks._warn_years_run_state": "the warning over the books of several years: "
                                          "each year's check (`_year_run_state`), then said "
                                          "(`_say_years`)",
    "books_checks._refuse_stale_write": "a write flag's refusal of books older than the "
                                        "inputs (find-missing-history's, the CRA slip "
                                        "import's)",
    "books_checks._no_reports_problems": "the banner's check with no reports yet: books a "
                                         "run left, said in the refusal's words",
    "estimate._refuse_sum_books": "sum's check (gains-base's too)",
    "estimate._fx_cash_v2_status": "the ledger v2's status for sum, the checklist and "
                                   "fx-cash --json: its refusal is the ledger's own",
    "command_checks._banner_run_state": "the dispatcher's, and a command's that another runs "
                                        "for its document (the harvest `tjs watch` reads)",
    "books._refuse_stale_books_write": "find-missing-history's write flags (its entry's "
                                       "`why`), under the dispatcher's banner",
}
# A handler that checks nothing itself: it relays the estimate's refusal.
_RELAYS = "through `tjs estimate --json`"


# The per-year project handoff reads: 2023 closed with a gain, 2024's loss
# carried back to it, 40.00 of it claimed on 2023's return.
_YEAR_TOML = ('[settings]\nyear = {year}\ncountry = "canada"\nbase_currency = "CAD"\n'
              'source_currencies = []\ntax_date = "settle"\nprovince = "ON"\n'
              'inputs_dir = "../inputs"\n\n[accounts.margin]\ntype = "taxable"\n\n'
              '[estimate]\nother_income = 50000\n')
_YEAR_TRADES = ("BUYSELL 2023-02-01 09:30:00 ZZQD.TO 10 CAD 10.00 -100.00 0.00\n"
                "BUYSELL 2023-08-01 09:30:00 ZZQD.TO -10 CAD 30.00 300.00 0.00\n"
                "BUYSELL 2024-02-01 09:30:00 ZZQE.TO 10 CAD 20.00 -200.00 0.00\n"
                "BUYSELL 2024-08-01 09:30:00 ZZQE.TO -10 CAD 10.00 100.00 0.00\n")
_CLAIM = "\n[carryover]\nclaimed = { 2023 = 40.00 }\n"
_PRIOR = Path("2023") / "filed" / "2023.json"
# The made-up input added after 2024's run, and what a refusal names.
_YEARS_EXTRA = ("extra.tt", "BUYSELL 2024-09-03 09:30:00 ZZQF.TO 1 CAD 5.00 -5.00 0.00\n")
_YEARS_CHANGED = "added: inputs/margin/extra.tt"

_BASE = {}


def setUpModule():
    """The project, run once for the module: each class works on copies."""
    root = Path(private_dir(prefix="taxjson-books-state-")) / "base"
    (root / "inputs" / "margin").mkdir(parents=True)
    (root / "taxjson.toml").write_text(_TOML, encoding="utf-8")
    (root / "inputs" / "margin" / "trades.tt").write_text(_TRADES, encoding="utf-8")
    r = _tjs(root, "run", "--no-input")
    assert r.returncode == 0, r.stderr[-3000:]
    _BASE["root"] = root
    # The same project with the map, run with it (the run takes the line).
    with_map = root.parent / "base-map"
    shutil.copytree(root, with_map, symlinks=True)
    (with_map / "ticker.map").write_text(_MAP, encoding="utf-8")
    r = _tjs(with_map, "run", "--no-input")
    assert r.returncode == 0, r.stderr[-3000:]
    _BASE["map"] = with_map


def _copy(name: str, *, stale: bool, base: str = "root") -> Path:
    """A copy of the project run once (`base`: "map", the one with the
    dated RENAME line), its made-up row changed when `stale`."""
    root = _BASE[base]
    to = root.parent / name
    shutil.copytree(root, to, symlinks=True)
    if stale:
        tt = to / "inputs" / "margin" / "trades.tt"
        text = tt.read_text(encoding="utf-8")
        assert _EDIT[0] in text
        tt.write_text(text.replace(*_EDIT), encoding="utf-8")
    return to


def _years() -> Path:
    """The per-year project (built once): 2023 run and closed, 2024 run, naming
    2023's record: it says what 2023's return applied, so the ledger doesn't ask
    what met the claim (TJ-6557)."""
    if "years" not in _BASE:
        root = Path(private_dir(prefix="taxjson-books-state-")) / "years"
        (root / "inputs" / "margin").mkdir(parents=True)
        (root / "inputs" / "margin" / "trades.tt").write_text(_YEAR_TRADES, encoding="utf-8")
        for year, extra in ((2023, ""), (2024, _CLAIM)):
            (root / str(year)).mkdir()
            toml = _YEAR_TOML.format(year=year) + extra
            (root / str(year) / "taxjson.toml").write_text(toml if year == 2023 else toml.replace(
                "[accounts.margin]", f'prior_year_record = "../{_PRIOR}"\n\n[accounts.margin]'),
                encoding="utf-8")
        for year, argv in ((2023, ("run", "--no-input")), (2023, ("close-year", "--yes")),
                           (2024, ("run", "--no-input"))):
            r = _tjs(root / str(year), *argv)
            assert r.returncode == 0, (argv, r.stderr[-3000:])
        _BASE["years"] = root
    return _BASE["years"]


def _shared_years() -> Path:
    """A per-year project (built once) whose years, 2023 and 2024, share one
    tobase.map, each run."""
    if "shared" not in _BASE:
        _BASE["shared"] = shared_tobase_years(
            Path(private_dir(prefix="taxjson-books-state-")) / "shared", _YEAR_TRADES)
    return _BASE["shared"]


def _copy_years(name: str, *, stale: bool) -> Path:
    """A copy of the per-year project, the made-up input added when `stale`."""
    to = _years().parent / name
    shutil.copytree(_years(), to, symlinks=True)
    if stale:
        (to / "inputs" / "margin" / _YEARS_EXTRA[0]).write_text(_YEARS_EXTRA[1],
                                                               encoding="utf-8")
    return to


def _said(text: str) -> str:
    return " ".join(text.split())


class TestEveryCommandHasOneEntry(unittest.TestCase):

    def test_the_table_is_every_command(self):
        names = [n for _title, ns in parser._COMMAND_GROUPS for n in ns]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(sorted(BS.BOOKS_STATE), sorted(names))
        _p, sub = parser._build_parser()
        self.assertEqual(set(sub.choices), set(names))

    def test_no_key_twice_in_the_source(self):
        # A dict literal's repeated key replaces the first in silence.
        tree = ast.parse((CLI / "books_state.py").read_text(encoding="utf-8"))
        table, = [n.value for n in tree.body if isinstance(n, ast.AnnAssign)
                  and getattr(n.target, "id", "") == "BOOKS_STATE"]
        keys = [k.value for k in table.keys]
        self.assertEqual(len(keys), len(set(keys)))

    def test_each_entry_is_well_formed(self):
        for cmd, rule in BS.BOOKS_STATE.items():
            with self.subTest(cmd=cmd):
                self.assertIn(rule.state, (BS.REFUSE, BS.WARN, BS.NONE))
                self.assertIn(rule.cash, ("", BS.CASH_ALWAYS, BS.CASH_LEDGER_V2,
                                          BS.CASH_ABROAD))
                if rule.state == BS.NONE:
                    self.assertEqual((rule.cash, rule.handler, rule.no_books, rule.no_input,
                                      rule.no_input_flag, rule.unchecked),
                                     ("", (), (), "", "", ()))
                for output in rule.unchecked:
                    # A mode of this command with a `--json` id, said in `why`.
                    self.assertIn(output, json_contract.SCHEMAS)
                    self.assertEqual(json_contract.command_of(output), cmd)
                    self.assertNotEqual(output, cmd)
                    self.assertTrue(rule.why)
                if rule.no_input_flag:
                    # A flag of the command's: the dispatcher stops it only with it.
                    self.assertFalse(rule.no_input)
                    self.assertTrue(getattr(parser._build_parser()[0].parse_args(
                        [cmd, f"--{rule.no_input_flag}"]), rule.no_input_flag))
                if rule.no_books:
                    # Only where the dispatcher acts with books: the cash events' check.
                    self.assertTrue(rule.cash and not rule.handler and rule.why)
                if rule.cash == BS.CASH_ALWAYS:
                    # Its cash events' check refuses books older than the inputs.
                    self.assertEqual(rule.state, BS.REFUSE)
                if rule.handler:
                    self.assertTrue(rule.why)
                for h in rule.handler + rule.no_books:
                    module, name = h.split(".")
                    self.assertTrue(callable(getattr(
                        importlib.import_module(f"taxjson.cli.{module}"), name)))

    def test_the_dispatcher_acts_for_the_entries_with_no_handler(self):
        self.assertEqual(cli_main._RUN_STATE_BANNER_CMDS, frozenset(
            c for c, r in BS.BOOKS_STATE.items() if r.state != BS.NONE and not r.handler))

    def test_the_no_input_refusal_is_the_tables(self):
        # A hand list that left out estimate, amt, instalments, plot-tax,
        # slip-audit, check-filed and close-year (TJ-5664): every entry that
        # reads books now, but those whose `no_input` says why not.
        self.assertEqual(cli_command_checks._NO_INPUT_REPORT_CMDS, frozenset(
            c for c, r in BS.BOOKS_STATE.items() if r.state != BS.NONE and not r.no_input))
        self.assertLessEqual({"estimate", "instalments", "plot-tax", "slip-audit",
                              "close-year", "sum", "gains"},
                             cli_command_checks._NO_INPUT_REPORT_CMDS)
        self.assertEqual(sorted(c for c, r in BS.BOOKS_STATE.items() if r.no_input),
                         ["amt", "check-filed", "check-tt", "format-map", "snapshot", "tips",
                          "update-tobase-map"])
        self.assertIn("ticker-map", cli_command_checks._NO_INPUT_REPORT_CMDS)

    def test_each_write_flag_has_its_answer(self):
        # What a write flag does on books older than the inputs is the
        # table's `write`, for every command with a --write flag and no
        # other (the owner's decision of 2026-12-09, TJ-5854): refused where
        # what it writes carries the books' data, through the one refusal
        # (`_refuse_stale_write`) or the command's own check; warned where
        # it writes none of it, or the owner decided so (format-map,
        # TJ-5821); NONE where it reads no books.
        # The column is every flag that writes a user file, by its dest: each
        # `--write*` flag, and the others (TJ-5877: `tjs elections --set`
        # had no row), each a flag of the command's.
        _p, sub = parser._build_parser()
        dests = {c: {a.dest for a in sp._actions if a.option_strings}
                 for c, sp in sub.choices.items()}
        named = {c: {a.dest for a in sp._actions
                     if any(o.startswith("--write") for o in a.option_strings)}
                 for c, sp in sub.choices.items()}
        for c, r in BS.BOOKS_STATE.items():
            with self.subTest(cmd=c):
                self.assertIn(r.write, ("", BS.REFUSE, BS.WARN, BS.NONE))
                self.assertEqual(bool(r.write), bool(r.write_flags))
                self.assertLessEqual(named.get(c, set()), set(r.write_flags))
                self.assertLessEqual(set(r.write_flags), dests.get(c, set()))
                if r.write == BS.WARN:
                    self.assertNotEqual(r.state, BS.NONE)
                if r.write_keeps:
                    self.assertEqual(r.write, BS.REFUSE)
        self.assertEqual({c: r.write for c, r in BS.BOOKS_STATE.items() if r.write}, {
            "find-missing-history": BS.REFUSE, "slip-audit": BS.REFUSE,
            "ticker-map": BS.REFUSE, "crypto-sends": BS.REFUSE,
            "format-map": BS.WARN, "update-tobase-map": BS.WARN,
            "align": BS.NONE, "format": BS.NONE, "migrate": BS.NONE,
            "elections": BS.NONE, "checklist": BS.NONE})
        self.assertEqual({c: r.write_flags for c, r in BS.BOOKS_STATE.items()
                          if set(r.write_flags) - named[c]}, {
            "elections": ("set", "redo", "reset"), "crypto-sends": ("write", "set"),
            "checklist": ("done", "undo", "reset")})
        # Each refusal is the one refusal of a write flag, but crypto-sends'
        # own check of its evidence (its entry's `why`).
        refusers = {"find-missing-history": ("books", "_refuse_stale_books_write"),
                    "slip-audit": ("slips", "_stale_import"),
                    "ticker-map": ("maps", "cmd_ticker_map")}
        for c, (module, name) in refusers.items():
            with self.subTest(refuser=c):
                tree = ast.parse((CLI / f"{module}.py").read_text(encoding="utf-8"))
                fn, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
                self.assertIn("_refuse_stale_write", {
                    getattr(n.func, "id", getattr(n.func, "attr", "")) for n in _own_calls(fn)})
        self.assertEqual(sorted(list(refusers) + ["crypto-sends"]), sorted(
            c for c, r in BS.BOOKS_STATE.items() if r.write == BS.REFUSE))
        self.assertIn("stale_evidence", BS.BOOKS_STATE["crypto-sends"].why)

    def test_every_function_that_checks_the_books_is_an_entrys_handler(self):
        callers = set()
        for p in sorted(CLI.glob("*.py")):
            for fn in ast.parse(p.read_text(encoding="utf-8")).body:
                if not isinstance(fn, ast.FunctionDef):
                    continue
                called = {getattr(n.func, "id", getattr(n.func, "attr", ""))
                          for n in ast.walk(fn) if isinstance(n, ast.Call)}
                if called & _CHECKS:
                    callers.add(f"{p.stem}.{fn.name}")
        self.assertLessEqual(set(_MECHANISM), callers)
        named = {h: r for r in BS.BOOKS_STATE.values() for h in r.handler}
        no_books = {h for r in BS.BOOKS_STATE.values() for h in r.no_books}
        self.assertEqual(sorted(callers - set(_MECHANISM) - set(named) - no_books), [])
        self.assertEqual(sorted(h for h, r in named.items() if h not in callers),
                         sorted(h for h, r in named.items() if r.why.startswith(_RELAYS)))
        self.assertLessEqual(no_books, callers)


class TestEachEntryOnStaleBooks(unittest.TestCase):
    """Copies of the project: clean, stale, and closed then made stale."""

    @classmethod
    def setUpClass(cls):
        cls.clean = _copy("views-clean", stale=False)
        cls.stale = _copy("views-stale", stale=True)
        cls.locked = _copy("views-locked", stale=False)
        r = _tjs(cls.locked, "close-year", "--yes")
        assert r.returncode == 0, r.stderr[-3000:]
        tt = cls.locked / "inputs" / "margin" / "trades.tt"
        tt.write_text(tt.read_text(encoding="utf-8").replace(*_EDIT), encoding="utf-8")
        cls.years = _copy_years("views-years-stale", stale=True)
        cls.clean_map = _copy("views-clean-map", stale=False, base="map")
        cls.stale_map = _copy("views-stale-map", stale=True, base="map")

    def test_the_write_refusal_reads_the_table(self):
        # The refusal is the entry's (TJ-5877): a flag it does not name is a
        # bug, and an entry whose `write` is not REFUSE refuses nothing.
        from taxjson.pipeline.config import load_config
        cfg = load_config(self.stale)
        with self.assertRaises(ValueError):
            cli_checks._refuse_stale_write("ticker-map", "no_such_flag", self.stale, cfg, "x")
        with self.assertRaises(SystemExit):
            cli_checks._refuse_stale_write("ticker-map", "write", self.stale, cfg, "x")
        warned = BS.BOOKS_STATE["ticker-map"]._replace(write=BS.WARN)
        with mock.patch.dict(BS.BOOKS_STATE, {"ticker-map": warned}):
            cli_checks._refuse_stale_write("ticker-map", "write", self.stale, cfg, "x")

    def _where(self, cmd: str):
        """(the stale copy a command reads, its command line, what a refusal
        names). check-filed reads the closed copy; handoff the per-year one,
        past its own checks of the prior record (with none it exits 2, stale
        books or not)."""
        if cmd == "check-filed":
            return self.locked, (cmd,), _CHANGED
        if cmd == "handoff":
            return (self.years / "2024", (cmd, "--prior", str(self.years / _PRIOR)),
                    _YEARS_CHANGED)
        if cmd == "format-map":
            return self.stale_map, (cmd,), _CHANGED
        return self.stale, (cmd,) + _ARGS.get(cmd, ()), _CHANGED

    def _check(self, cmd: str, rule: BS.BooksState) -> None:
        root, argv, changed = self._where(cmd)
        code, out, err = inproc(root, *argv)
        if rule.state == BS.REFUSE:
            self.assertEqual((code, out), (1, ""), err[-2000:])
            self.assertIn(changed, _said(err))
            return
        was, _out, before = inproc(self.clean_map if cmd == "format-map" else self.clean, *argv)
        self.assertNotIn(_BANNER, _said(before))
        self.assertEqual(code, was, err[-2000:])
        if rule.quiet:
            # Said in its document (and the lines it bears on), never as the
            # views' banner: it prints no figure (TJ-5850's review).
            self.assertNotIn(_BANNER, _said(err))
            jcode, out, err = inproc(root, *argv, "--json")
            self.assertEqual(jcode, was, err[-2000:])
            self.assertEqual(json.loads(out)["books_state"], {"clean": False, "problems": [
                {"kind": "inputs-changed",
                 "text": f"inputs changed since the last full run ({_CHANGED})"}]})
            return
        self.assertIn(_BANNER, _said(err))
        self.assertIn(f"- inputs changed since the last full run ({_CHANGED})", _said(err))

    def test_each_refuse_and_warn_entry(self):
        for cmd, rule in sorted(BS.BOOKS_STATE.items()):
            if rule.state != BS.NONE:
                with self.subTest(cmd=cmd, state=rule.state):
                    self._check(cmd, rule)

    def test_an_entry_the_dispatcher_refuses_for(self):
        # The dispatcher's own refusal: the entries that refuse today act in
        # their handlers or through the cash events' check.
        with mock.patch.dict(BS.BOOKS_STATE, {"gains": BS.BooksState(BS.REFUSE)}):
            code, out, err = inproc(self.stale, "gains")
        self.assertEqual((code, out), (1, ""), err[-2000:])
        self.assertIn(f"inputs changed since the last full run ({_CHANGED})", _said(err))
        self.assertNotIn(_BANNER, _said(err))


class TestFormatMapWarnsAndWrites(unittest.TestCase):
    """`tjs format-map`'s move of a dated RENAME line reads the books (the
    accounts that hold each symbol, the events they book): the owner's
    decision of 2026-12-08 (backlog TJ-5821), warn and mark: their state
    is said, and the move is written all the same; the other country's
    books are one more problem, never a stop. A legacy JOURNAL line's
    advice reads the last run's holdings: checked the same way (TJ-5850)."""

    def test_stale_books_are_said_and_the_move_written(self):
        root = _copy("fmap-stale", stale=True, base="map")
        code, out, err = inproc(root, "format-map", "--write")
        self.assertEqual(code, 0, err[-2000:])
        self.assertIn(_BANNER, _said(err))
        self.assertIn(f"- inputs changed since the last full run ({_CHANGED})", _said(err))
        self.assertIn("RENAME 2025-09-01 ZZQA.TO ZZQR.TO",
                      (root / "inputs" / "margin" / "renames.tt").read_text(encoding="utf-8"))

    def test_the_other_countrys_books_are_a_problem_not_a_stop(self):
        root = _copy("fmap-other-country", stale=False, base="map")
        record = root / "work" / FINGERPRINT_FILE
        doc = json.loads(record.read_text(encoding="utf-8"))
        doc["country"] = "usa"
        record.write_text(json.dumps(doc), encoding="utf-8")
        code, out, err = inproc(root, "format-map")
        self.assertEqual(code, 0, err[-2000:])
        self.assertIn('- the books in work/ were built by the last full run for country = "usa", '
                      'but taxjson.toml now says "canada"', _said(err))

    def test_a_legacy_journal_lines_advice_is_said_under_the_warning(self):
        # Its advice (`JOURNAL <date> FROM TO <qty>` where the holdings
        # show the two listings long and short) reads the last run's
        # holdings reports: the books are checked first and their state
        # said (TJ-5850). They were read with no word.
        root = _copy("fmap-journal", stale=True)
        (root / "ticker.map").write_text("JOURNAL ZZQA.TO ZZQB.TO\n", encoding="utf-8")
        # The last run's holdings show the two listings long and short (a
        # made-up report, as the run writes one), so the advice is given.
        (root / "reports" / "margin_holdings.toml").write_text(
            '[[holding]]\nsymbol = "ZZQA.TO"\nquantity = 5\n\n'
            '[[holding]]\nsymbol = "ZZQB.TO"\nquantity = -5\n', encoding="utf-8")
        code, out, err = inproc(root, "format-map")
        self.assertEqual(code, 0, err[-2000:])
        said = _said(err)
        self.assertIn("1 JOURNAL line(s) rewritten as TOBASE", said)
        advice = "margin: the holdings show ZZQA.TO long and ZZQB.TO short by 5"
        self.assertIn(advice, said)
        self.assertIn("JOURNAL <date> ZZQA.TO ZZQB.TO 5", said)
        self.assertLess(said.index(_BANNER), said.index(advice))

    def test_a_map_with_nothing_to_move_reads_no_books_and_says_nothing(self):
        root = _copy("fmap-nothing", stale=True)
        (root / "ticker.map").write_text("TOBASE ZZQA.US ZZQA.TO\n", encoding="utf-8")
        code, out, err = inproc(root, "format-map")
        self.assertEqual(code, 0, err[-2000:])
        self.assertNotIn(_BANNER, _said(err))


class TestCheckTtSaysTheBooksInItsDocument(unittest.TestCase):
    """`tjs check-tt` checks the books of the project whose files it reads,
    the FILE form's too, and says their state in its document only: the
    lines it bears on say it themselves (TJ-5850 and its review)."""

    def test_the_quiet_entries(self):
        self.assertEqual(sorted(c for c, r in BS.BOOKS_STATE.items() if r.quiet), ["check-tt"])
        for c, r in BS.BOOKS_STATE.items():
            if r.quiet:
                self.assertEqual(r.state, BS.WARN)

    def test_a_file_of_the_project_is_checked_too(self):
        root = _copy("ctt-file", stale=True)
        code, out, err = inproc(root, "check-tt", "inputs/margin/trades.tt", "--json")
        self.assertEqual(code, 0, err[-2000:])
        self.assertNotIn(_BANNER, _said(err))
        self.assertEqual([p["kind"] for p in json.loads(out)["books_state"]["problems"]],
                         ["inputs-changed"])

    def test_the_files_of_two_projects_each_name_their_folder(self):
        # Two projects of no year layout, both of [settings] year 2025: each
        # problem names its project's folder, never the same year twice
        # (the second review of TJ-5853).
        one, two = _copy("ctt-one", stale=True), _copy("ctt-two", stale=True)
        code, out, err = inproc(one, "check-tt", "inputs/margin/trades.tt",
                                str(two / "inputs" / "margin" / "trades.tt"), "--json")
        self.assertEqual(code, 0, err[-2000:])
        probs = json.loads(out)["books_state"]["problems"]
        self.assertEqual([(p["kind"], "year" in p) for p in probs],
                         [("inputs-changed", False), ("inputs-changed", False)])
        self.assertEqual(len({p["project"] for p in probs}), 2, probs)
        self.assertTrue(probs[1]["project"].endswith("ctt-two"), probs)

    def test_a_file_of_no_project_says_none(self):
        folder = Path(private_dir(prefix="taxjson-books-state-"))
        (folder / "x.tt").write_text(_TRADES, encoding="utf-8")
        code, out, err = inproc(folder, "check-tt", str(folder / "x.tt"), "--json")
        self.assertEqual(code, 0, err[-2000:])
        self.assertNotIn("books_state", json.loads(out))


class TestTickerMapWriteRefusesStaleBooks(unittest.TestCase):
    """`tjs ticker-map --suggest --write` appends the last run's suggestions
    to ticker.map, and a line there changes the next run's books: on books
    older than the inputs it is refused, exit 1, nothing written, as the
    other write flags of the books' data are (the owner's decision of
    2026-12-09, backlog TJ-5854). It wrote under the warning."""

    def test_refused_alone_and_nothing_written(self):
        root = _copy("tmap-write-stale", stale=True)
        before = (root / "ticker.map").read_bytes() if (root / "ticker.map").exists() else None
        for flags in (("--write", "--all"), ("--write", "--all", "--json")):
            with self.subTest(flags=flags):
                code, out, err = inproc(root, "ticker-map", "--suggest", *flags)
                self.assertEqual((code, out), (1, ""), err[-2000:])
                self.assertIn(f"--write: inputs changed since the last full run ({_CHANGED})",
                              _said(err))
                self.assertIn("nothing was written. Run `tjs run` first.", _said(err))
                self.assertNotIn(_BANNER, _said(err))
        after = (root / "ticker.map").read_bytes() if (root / "ticker.map").exists() else None
        self.assertEqual(after, before)

    def test_its_own_lines_written_before_do_not_count(self):
        # A change of ticker.map itself, here by hand (an earlier --write's
        # the same), is no staleness of the books for a --write: the
        # suggestions are matched against the map as it is now.
        root = _copy("tmap-write-own", stale=False)
        with (root / "ticker.map").open("a", encoding="utf-8") as f:
            f.write("TOBASE ZZQX.US ZZQX.TO\n")
        code, _out, err = inproc(root, "ticker-map", "--suggest", "--write", "--all")
        self.assertEqual(code, 0, err[-2000:])
        self.assertNotIn("nothing was written", _said(err))

    def test_without_write_it_warns_as_before(self):
        root = _copy("tmap-list-stale", stale=True)
        code, _out, err = inproc(root, "ticker-map", "--suggest")
        self.assertEqual(code, 0, err[-2000:])
        self.assertIn(_BANNER, _said(err))


class TestSnapshotIsNeverRefused(unittest.TestCase):
    """`tjs snapshot` is a backup: never refused, whatever the books' state
    (the owner's decision of 2026-12-09, backlog TJ-5822). On books that are
    not the clean result of the current inputs it warns, copies them all the
    same, and records their state in the copy's snapshot.json and in its
    `--json` document (`books_state`); the other country's books are one
    more problem. It copied with no word."""

    @staticmethod
    def _manifest(root: Path) -> dict:
        (snap,) = [p for p in (root / "snapshot").iterdir() if not p.name.startswith(".")]
        return json.loads((snap / "snapshot.json").read_text(encoding="utf-8"))

    def test_stale_books_are_said_copied_and_recorded(self):
        root = _copy("snap-stale", stale=True)
        code, out, err = inproc(root, "snapshot", "--json")
        self.assertEqual(code, 0, err[-2000:])
        self.assertIn(_BANNER, _said(err))
        state = {"clean": False, "problems": [{
            "kind": "inputs-changed",
            "text": f"inputs changed since the last full run ({_CHANGED})"}]}
        self.assertEqual(json.loads(out)["books_state"], state)
        self.assertEqual(self._manifest(root)["books_state"], state)

    def test_clean_books_say_clean(self):
        root = _copy("snap-clean", stale=False)
        code, out, err = inproc(root, "snapshot", "--json")
        self.assertEqual(code, 0, err[-2000:])
        self.assertNotIn(_BANNER, _said(err))
        self.assertEqual(self._manifest(root)["books_state"], {"clean": True, "problems": []})

    def test_the_other_countrys_books_are_a_problem_not_a_stop(self):
        root = _copy("snap-other-country", stale=False)
        record = root / "work" / FINGERPRINT_FILE
        doc = json.loads(record.read_text(encoding="utf-8"))
        doc["country"] = "usa"
        record.write_text(json.dumps(doc), encoding="utf-8")
        code, _out, err = inproc(root, "snapshot")
        self.assertEqual(code, 0, err[-2000:])
        self.assertEqual([p["kind"] for p in self._manifest(root)["books_state"]["problems"]],
                         ["other-country"])


class TestUpdateTobaseMapBeforeAnyRun(unittest.TestCase):
    """Before any run no book names a symbol: `tjs update-tobase-map --json`
    says the books are not built (`books_built` false) and gives null where
    it listed what the pairs change in them, never an empty list read from
    no books beside a clean `books_state` (the owner's decision of
    2026-12-09, backlog TJ-5851; schema 2)."""

    def test_no_book_no_list(self):
        root = _copy("tobase-no-run", stale=False)
        shutil.rmtree(root / "work")
        shutil.rmtree(root / "reports")
        code, out, err = inproc(root, "update-tobase-map", "--json")
        self.assertEqual(code, 0, err[-2000:])
        doc = json.loads(out)
        self.assertEqual((doc["schema_version"], doc["exists"], doc["books_built"],
                          doc["changes_books"]), (2, False, False, None))
        code, out, err = inproc(root, "update-tobase-map", "--write", "--json")
        self.assertEqual(code, 0, err[-2000:])
        code, out, err = inproc(root, "update-tobase-map", "--json")
        doc = json.loads(out)
        self.assertEqual((doc["exists"], doc["books_built"], doc["added_in_books"]),
                         (True, False, None))

    def test_a_holdings_file_is_no_book(self):
        # A positions file taxjson.toml lists names symbols before any run:
        # they made the books "built" (the second review of TJ-5851). The
        # books are the run's, in work/.
        root = _copy("tobase-holdings", stale=False)
        shutil.rmtree(root / "work")
        shutil.rmtree(root / "reports")
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text(encoding="utf-8").replace(
            '[accounts.margin]\ntype = "taxable"\n',
            '[accounts.margin]\ntype = "taxable"\nholdings = ["positions.toml"]\n'), encoding="utf-8")
        self.assertIn("positions.toml", toml.read_text(encoding="utf-8"))
        (root / "positions.toml").write_text('[[holding]]\nsymbol = "ZZQA.TO"\nquantity = 5\n',
                                             encoding="utf-8")
        code, out, err = inproc(root, "update-tobase-map", "--json")
        self.assertEqual(code, 0, err[-2000:])
        doc = json.loads(out)
        self.assertEqual((doc["books_built"], doc["changes_books"]), (False, None))

    def test_built_books_list(self):
        root = _copy("tobase-built", stale=False)
        code, out, err = inproc(root, "update-tobase-map", "--json")
        self.assertEqual(code, 0, err[-2000:])
        doc = json.loads(out)
        self.assertIs(doc["books_built"], True)
        self.assertIsInstance(doc["changes_books"], list)


class TestUpdateTobaseMapOverSeveralYears(unittest.TestCase):
    """`tjs update-tobase-map` reads the books of every year that shares its
    tobase.map (backlog TJ-5804), run here in the folder holding the years:
    each year's problems under its year, in the warning and the document;
    what stops one year's check (a taxjson.toml it cannot read, books the
    other country's law built) is that year's problem, never a stop; shown
    to a person, the headline names each year with its count and its
    check, and what the brief form names, read on each year's own words."""

    def _copy(self, name: str, *, stale: bool = True) -> Path:
        to = _shared_years().parent / name
        shutil.copytree(_shared_years(), to, symlinks=True)
        if stale:
            (to / "inputs" / "margin" / _YEARS_EXTRA[0]).write_text(_YEARS_EXTRA[1],
                                                                   encoding="utf-8")
        return to

    def _problems(self, top: Path, **env) -> list:
        code, out, err = inproc(top, "update-tobase-map", "--json", env=env or None)
        self.assertEqual(code, 0, err[-2000:])
        return json.loads(out)["books_state"]["problems"]

    def _doc(self, top: Path) -> dict:
        code, out, err = inproc(top, "update-tobase-map", "--json")
        self.assertEqual(code, 0, err[-2000:])
        return json.loads(out)

    @staticmethod
    def _listed(doc: dict):
        return doc["added_in_books"] if doc["exists"] else doc["changes_books"]

    def test_a_year_not_built_is_named_and_built_is_null(self):
        # 2023 never run, 2024 run: `books_built` was true and the lists held
        # 2024's symbols with nothing naming 2023 (backlog TJ-5875).
        top = self._copy("tobase-years-one-built", stale=False)
        doc = self._doc(top)
        self.assertEqual((doc["books_built"], doc["books_not_built"], doc["books_unread"]),
                         (True, [], []))
        shutil.rmtree(top / "2023" / "work")
        shutil.rmtree(top / "2023" / "reports")
        doc = self._doc(top)
        self.assertEqual((doc["books_built"], doc["books_not_built"]), (None, ["2023"]))
        self.assertIsInstance(self._listed(doc), list)
        code, out, err = inproc(top, "update-tobase-map")
        self.assertIn("The books of 2023 are not built yet", _said(out))

    def test_a_book_it_cannot_read_is_named(self):
        # A source book it could not read was skipped: the lists short of its
        # symbols, with no word (TJ-5875).
        from taxjson.lib.ticker_map_suggest import book_source_files
        top = self._copy("tobase-years-unread", stale=False)
        book = sorted(book_source_files(top / "2024"))[0]
        book.write_text("{", encoding="utf-8")
        doc = self._doc(top)
        self.assertEqual(doc["books_unread"], [f"2024/work/{book.name}"])
        code, out, err = inproc(top, "update-tobase-map")
        self.assertIn(f"Could not read 2024/work/{book.name}", _said(out))

    def test_each_years_problems_under_its_year(self):
        # Each problem an object of its kind, its year beside its text
        # (TJ-5853): the text no longer starts "2023: ".
        top = self._copy("tobase-years-stale")
        self.assertEqual(self._problems(top), [
            {"kind": "inputs-changed", "year": y,
             "text": f"inputs changed since the last full run ({_YEARS_CHANGED})"}
            for y in (2023, 2024)])

    def test_a_years_config_it_cannot_read_is_that_years_problem(self):
        top = self._copy("tobase-years-config", stale=False)
        toml = top / "2023" / "taxjson.toml"
        toml.write_text(toml.read_text(encoding="utf-8").replace(
            'tax_date = "settle"', 'tax_date = "settlement"'), encoding="utf-8")
        self.assertEqual(self._problems(top), [{
            "kind": "unchecked", "year": 2023,
            "text": "the books' state could not be checked: [settings] tax_date must be "
                    "settle|trade, got 'settlement'"}])

    def test_the_other_countrys_books_are_that_years_problem(self):
        top = self._copy("tobase-years-country", stale=False)
        record = top / "2023" / "work" / FINGERPRINT_FILE
        doc = json.loads(record.read_text(encoding="utf-8"))
        doc["country"] = "usa"
        record.write_text(json.dumps(doc), encoding="utf-8")
        self.assertEqual(self._problems(top), [{
            "kind": "other-country", "year": 2023,
            "text": 'the books in work/ were built by the last full run for country = "usa", '
                    'but taxjson.toml now says "canada" — their figures follow the other '
                    'country\'s law'}])

    def test_a_problem_of_several_lines_is_one(self):
        # load_config's refusal of a project of the other country's
        # settings lists each under "taxjson.toml:": one problem line.
        top = self._copy("tobase-years-lines", stale=False)
        toml = top / "2023" / "taxjson.toml"
        toml.write_text(toml.read_text(encoding="utf-8").replace(
            'country = "canada"', 'country = "usa"'), encoding="utf-8")
        problems = self._problems(top)
        self.assertEqual(len(problems), 1, problems)
        (one,) = problems
        self.assertEqual((one["kind"], one["year"]), ("unchecked", 2023))
        self.assertNotIn("\n", one["text"])
        self.assertTrue(one["text"].startswith(
            "the books' state could not be checked: taxjson.toml: "), one)
        self.assertIn("; ", one["text"])

    def _headline(self, top: Path, typed: str) -> str:
        """The warning at a terminal's width, of `tjs -C <typed>` typed in
        the folder beside the years' folder: 2023's config cannot be
        read, and another taxjson built 2024's books."""
        toml = top / "2023" / "taxjson.toml"
        toml.write_text(toml.read_text(encoding="utf-8").replace(
            'tax_date = "settle"', 'tax_date = "settlement"'), encoding="utf-8")
        record = top / "2024" / "work" / FINGERPRINT_FILE
        doc = json.loads(record.read_text(encoding="utf-8"))
        doc["code"] = "0" * 64
        record.write_text(json.dumps(doc), encoding="utf-8")
        r = _tjs(None, "-C", typed, "update-tobase-map", cwd=top.parent,
                 env_extra={"TAXJSON_WIDTH": "110"})
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return _said(r.stderr)

    def test_the_headline_names_each_year_and_its_check(self):
        top = self._copy("tobase-years-headline", stale=False)
        said = self._headline(top, top.name)
        self.assertIn("these books are not the clean result of the current inputs (2023: 1 "
                      "problem; 2024: 1 problem; built by another taxjson): `tjs -C "
                      "tobase-years-headline/2023 checklist --run`, `tjs -C "
                      "tobase-years-headline/2024 checklist --run`", said)
        self.assertNotIn("- 2023:", said)

    def test_each_years_check_runs_where_the_command_was_typed(self):
        # `-C` names a year folder: each check is that folder's sibling as
        # typed, never relative to it.
        top = self._copy("tobase-years-typed", stale=False)
        said = self._headline(top, f"{top.name}/2024")
        self.assertIn("`tjs -C tobase-years-typed/2023 checklist --run`, `tjs -C "
                      "tobase-years-typed/2024 checklist --run`", said)
        self.assertNotIn("../2023", said)


class TestCarryover(unittest.TestCase):
    """The owner's rulings of 2026-12-04 for `tjs carryover`."""

    @classmethod
    def setUpClass(cls):
        cls.root = _copy("carry-clean", stale=False)

    def test_clean_books_print_the_ledger(self):
        code, out, err = inproc(self.root, "carryover")
        self.assertEqual(code, 0, err[-2000:])
        self.assertIn("CAPITAL-LOSS CARRYOVER LEDGER", out)
        self.assertNotIn(_BANNER, _said(err))

    def test_stale_books_are_refused(self):
        stale = _copy("carry-stale", stale=True)
        for argv in (("carryover",), ("carryover", "--json")):
            with self.subTest(argv=argv):
                code, out, err = inproc(stale, *argv)
                self.assertEqual((code, out), (1, ""), err[-2000:])
                self.assertIn(f"inputs changed since the last full run ({_CHANGED}) "
                              f"Run `tjs run` first.", _said(err))

    def test_a_missing_base_book_exits_2(self):
        # It was a warning and exit 0 unless the account held a
        # [[capital_gains_dividends]] payment; first, stale books or not.
        for name, stale in (("carry-missing", False), ("carry-missing-stale", True)):
            with self.subTest(stale=stale):
                root = _copy(name, stale=stale)
                (root / "work" / "margin_base.json").unlink()
                code, out, err = inproc(root, "carryover", "--json")
                self.assertEqual((code, out), (2, ""), err[-2000:])
                self.assertIn("no base file for taxable account(s) margin in work/",
                              _said(err))

    def test_a_missing_base_book_before_an_entry_the_books_cannot_apply(self):
        # A [[capital_gains_dividends]] entry that matches no dividend exited
        # 1 ("matches no dividend") before the missing book's exit 2 (TJ-5664):
        # what it is matched against is not all there.
        root = _copy("carry-missing-entry", stale=False)
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text(encoding="utf-8")
                        + '\n[[capital_gains_dividends]]\naccount = "margin"\n'
                          'amount = "all"\ndate = 2025-05-12\nsymbol = "ZZQA.TO"\n',
                        encoding="utf-8")
        (root / "work" / "margin_base.json").unlink()
        code, out, err = inproc(root, "carryover", "--json")
        self.assertEqual((code, out), (2, ""), err[-2000:])
        self.assertIn("no base file for taxable account(s) margin in work/", _said(err))
        self.assertNotIn("matches no dividend", err)

    def test_a_missing_book_holding_a_box_18_payment_is_named(self):
        # The control: with an entry the books apply, the missing book that
        # holds its payment is named as any missing base book is, exit 2: the
        # box 18 reader reads the run's split, never the base books (TJ-5674).
        root = _copy("carry-missing-paid", stale=False)
        tt, toml = root / "inputs" / "margin" / "trades.tt", root / "taxjson.toml"
        tt.write_text(tt.read_text(encoding="utf-8")
                      + "DIVIDEND 2025-05-12 10:00:00 ZZQA.TO 0 CAD 0 80.00 0\n",
                      encoding="utf-8")
        toml.write_text(toml.read_text(encoding="utf-8")
                        + '\n[[capital_gains_dividends]]\naccount = "margin"\n'
                          'amount = "all"\ndate = 2025-05-12\nsymbol = "ZZQA.TO"\n',
                        encoding="utf-8")
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        (root / "work" / "margin_base.json").unlink()
        code, out, err = inproc(root, "carryover", "--json")
        self.assertEqual((code, out), (2, ""), err[-2000:])
        self.assertIn("no base file for taxable account(s) margin in work/", _said(err))

    def test_a_book_missing_at_pending_elections_names_the_elections(self):
        # The fix as `tjs sum` gives it (cli/books_checks `_rebuild_first`): a run
        # with --no-input defers the account again. The last run's deferral
        # stands in as the file it leaves (work/<account>_pending_elections.json).
        root = _copy("carry-deferred", stale=False)
        (root / "work" / "margin_base.json").unlink()
        (root / "work" / "margin_pending_elections.json").write_text("[]\n", encoding="utf-8")
        code, out, err = inproc(root, "carryover")
        self.assertEqual((code, out), (2, ""), err[-2000:])
        self.assertIn("no base file for taxable account(s) margin in work/ The ledger would "
                      "leave out the sales in a missing book. The last `tjs run` deferred "
                      "margin at pending elections (`tjs elections --pending`): make the "
                      "elections, then run `tjs run`.", _said(err))
        self.assertNotIn("Run `tjs run` first", err)
        # The checklist's step: the error naming the account; the fix, its Next line.
        code, out, err = inproc(root, "checklist", "--run", "--only", "carryover", "--json")
        step, = [s for s in json.loads(out)["steps"] if s["id"] == "carryover"]
        self.assertEqual((step["status"], step["detail"]),
                         ("blocked", "no base file for taxable account(s) margin in work/"))
        self.assertIn("make the elections", json.loads(out)["next"]["do"])

    def test_stale_books_are_refused_before_the_box_18_reader(self):
        # A dividend added to the input with its [[capital_gains_dividends]]
        # entry, no run since: the books hold no such dividend, and the box 18
        # reader, which read them first, called the entry wrong.
        root = _copy("carry-box18", stale=False)
        tt, toml = root / "inputs" / "margin" / "trades.tt", root / "taxjson.toml"
        tt.write_text(tt.read_text(encoding="utf-8")
                      + "DIVIDEND 2025-05-12 10:00:00 ZZQA.TO 0 CAD 0 80.00 0\n",
                      encoding="utf-8")
        toml.write_text(toml.read_text(encoding="utf-8")
                        + '\n[[capital_gains_dividends]]\naccount = "margin"\n'
                          'amount = "all"\ndate = 2025-05-12\nsymbol = "ZZQA.TO"\n',
                        encoding="utf-8")
        code, out, err = inproc(root, "carryover")
        self.assertEqual((code, out), (1, ""), err[-2000:])
        # The change, and beside it the split no full run wrote, as run-clean
        # and the views name it (backlog TJ-5896: the refusal said the change
        # alone), then the fix.
        self.assertIn("inputs changed since the last full run (changed: "
                      "inputs/margin/trades.tt, taxjson.toml) work/box18.json is missing: "
                      "the T5 box 18 split", _said(err))
        self.assertTrue(_said(err).endswith("Run `tjs run` first."), _said(err))
        self.assertNotIn("matches no dividend", err)
        # The entry is right: once the books are rebuilt it is read.
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        code, out, err = inproc(root, "carryover")
        self.assertEqual(code, 0, err[-2000:])

    def test_books_of_the_other_country_say_so(self):
        # The more telling reason, as sum gives it: not "older than the inputs
        # (changed: taxjson.toml)".
        root = _copy("carry-country", stale=False)
        (root / "taxjson.toml").write_text(
            '[settings]\nyear = 2025\ncountry = "usa"\nbase_currency = "USD"\n'
            'source_currencies = []\n\n[accounts.margin]\ntype = "taxable"\n',
            encoding="utf-8")
        for cmd in ("carryover", "sum"):
            with self.subTest(cmd=cmd):
                code, out, err = inproc(root, cmd)
                self.assertEqual((code, out), (1, ""), err[-2000:])
                self.assertIn('the books in work/ were built by the last full run for '
                              'country = "canada", but taxjson.toml now says "usa"', _said(err))


class TestHandoff(unittest.TestCase):
    """`tjs handoff` compares this project with the closed year's record, its
    `[carryover] claimed` entry for that year by the carryover ledger, which
    refuses books older than the inputs. It refuses them itself now (exit 1,
    nothing on stdout), as sum and carryover do, before it reads anything;
    under a warn entry it exited 2, "one check could not run", the ledger's
    refusal in a note ("Run `tjs run` first.." with two periods)."""

    def _prior(self, root: Path) -> str:
        return str(root / _PRIOR)

    def test_clean_books_compare_the_claim(self):
        root = _copy_years("handoff-clean", stale=False)
        code, out, err = inproc(root / "2024", "handoff", "--prior", self._prior(root))
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertIn("CARRY-FORWARD INPUTS VS THE 2023 RECORD (0)", out)
        self.assertNotIn("not compared", out)
        self.assertNotIn(_BANNER, _said(err))
        code, out, err = inproc(root / "2024", "handoff", "--json", "--prior",
                                self._prior(root))
        self.assertEqual(code, 0, err[-2000:])
        doc = json.loads(out)
        self.assertEqual((doc["problems"], doc.get("carry_unchecked")), (0, None))

    def test_stale_books_are_refused(self):
        root = _copy_years("handoff-stale", stale=True)
        for argv in (("handoff",), ("handoff", "--json")):
            with self.subTest(argv=argv):
                code, out, err = inproc(root / "2024", *argv, "--prior", self._prior(root))
                self.assertEqual((code, out), (1, ""), err[-2000:])
                self.assertIn(f"inputs changed since the last full run ({_YEARS_CHANGED}) "
                              f"Run `tjs run` first.", _said(err))
                self.assertNotIn("first..", err)
                self.assertNotIn(_BANNER, _said(err))

    def test_the_checklists_step_names_the_problem(self):
        # Its detail was the refusal's last line, "Run `tjs run` first."
        # (TJ-5664): the line naming the problem now, the fix its Next line.
        root = _copy_years("handoff-checklist", stale=True)
        (root / "2024" / "taxjson.toml").write_text(
            _YEAR_TOML.format(year=2024).replace(
                'inputs_dir = "../inputs"\n',
                'inputs_dir = "../inputs"\nprior_year_record = "../2023/filed/2023.json"\n')
            + _CLAIM, encoding="utf-8")
        code, out, err = inproc(root / "2024", "checklist", "--run", "--only", "handoff",
                                 "--json")
        doc = json.loads(out)
        step, = [s for s in doc["steps"] if s["id"] == "handoff"]
        self.assertEqual(step["status"], "blocked", step)
        self.assertTrue(step["detail"].startswith(
            "inputs changed since the last full run ("), step)
        self.assertIn(_YEARS_CHANGED, step["detail"])
        self.assertEqual(doc["next"]["do"], "Run `tjs run` first.")

    def test_its_own_checks_come_first(self):
        # A missing prior record is a named input: exit 2, stale books or not.
        root = _copy_years("handoff-no-record", stale=True)
        code, out, err = inproc(root / "2024", "handoff", "--prior", str(root / "none.json"))
        self.assertEqual((code, out), (2, ""), err[-2000:])
        self.assertIn("no prior-year record at", err)
        self.assertNotIn("inputs changed since the last full run", err)


class TestNoRecordAtAll(unittest.TestCase):
    """Books with no full run's record: the views and run-clean say so in the
    filing commands' words, which refuse them."""

    @classmethod
    def setUpClass(cls):
        cls.root = _copy("record-clean", stale=False)
        cls.bare = _copy("record-bare", stale=False)
        (cls.bare / "work" / FINGERPRINT_FILE).unlink()

    def test_a_view_warns_and_prints_the_same_figures(self):
        code, before, err = inproc(self.root, "gains")
        self.assertEqual(code, 0, err[-2000:])
        self.assertNotIn(_BANNER, _said(err))
        code, out, err = inproc(self.bare, "gains")
        self.assertEqual(code, 0, err[-2000:])
        self.assertIn(_BANNER, _said(err))
        self.assertIn(f"- {NO_FULL_RUN_RECORDED}", _said(err))
        self.assertEqual(out, before)

    def test_the_filing_commands_refuse_in_the_same_words(self):
        code, out, err = inproc(self.bare, "sum")
        self.assertEqual((code, out), (1, ""), err[-2000:])
        self.assertIn(NO_FULL_RUN_RECORDED, _said(err))

    def test_a_record_a_run_set_aside_is_said_in_one_text(self):
        # A `tjs run --account` sets the last full run's record aside: the
        # filing commands and the cash events' check said "no full `tjs run`
        # recorded", where the write flags named the unfinished run and what
        # changed since the last full one (TJ-5664). One text now, and the
        # same two problems as the warning's, each on its line (TJ-5874).
        from taxjson.lib.fingerprint_record import SET_ASIDE_FILE
        root = _copy("record-aside", stale=False)
        r = _tjs(root, "run", "--no-input", "--account", "margin")
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertTrue((root / "work" / SET_ASIDE_FILE).is_file())
        tt = root / "inputs" / "margin" / "trades.tt"
        tt.write_text(tt.read_text(encoding="utf-8").replace(*_EDIT), encoding="utf-8")
        said = f"inputs changed since the last full run ({_CHANGED}) {RUN_UNFINISHED}"
        for argv in (("sum",), ("carryover", "--json"), ("cash",), ("gains-cra",),
                     ("fx-cash", "--ledger", "v2")):
            with self.subTest(argv=argv):
                code, out, err = inproc(root, *argv)
                self.assertEqual((code, out), (1, ""), err[-2000:])
                self.assertIn(said, _said(err))
                self.assertNotIn(NO_FULL_RUN_RECORDED, _said(err))
        code, _out, err = inproc(root, "find-missing-history", "--write-missing-history")
        self.assertEqual(code, 1, err[-2000:])
        self.assertIn(f"--write-missing-history: {said}", _said(err))

    def test_run_clean_names_it(self):
        import json
        code, out, err = inproc(self.bare, "checklist", "--run", "--only", "run-clean",
                                "--json")
        step, = [s for s in json.loads(out)["steps"] if s["id"] == "run-clean"]
        self.assertEqual((step["status"], step["detail"]), ("attention", NO_FULL_RUN_RECORDED))


class TestTheCashEventsCheckedOnce(unittest.TestCase):
    """`tjs cash` and `tjs fx-cash --ledger v2` made the cash events' check
    twice when books exist, the dispatcher's and then their own (TJ-5664):
    the dispatcher marks the command's arguments (books_state CASH_CHECKED),
    and an entry's `no_books` function checks only when it did not."""

    def _checks(self, root: Path, *argv: str):
        """(exit code, stderr, how many times the check was made)."""
        made = []
        real = cli_checks._refuse_cash_older_than_inputs

        def counted(*a, **k):
            made.append(a)
            return real(*a, **k)
        with mock.patch.object(cli_command_checks, "_refuse_cash_older_than_inputs", counted), \
                mock.patch.object(cli_listings, "_refuse_cash_older_than_inputs", counted), \
                mock.patch.object(cli_summaries, "_refuse_cash_older_than_inputs", counted):
            code, _out, err = inproc(root, *argv)
        return code, err, len(made)

    def test_once_with_books_or_before_any_run(self):
        clean = _copy("cash-once-clean", stale=False)
        stale = _copy("cash-once-stale", stale=True)
        bare = _copy("cash-once-no-books", stale=False)
        for d in ("work", "reports"):
            shutil.rmtree(bare / d)
        for argv in (("cash",), ("fx-cash", "--ledger", "v2")):
            for root, code in ((clean, 0), (stale, 1), (bare, 1)):
                with self.subTest(argv=argv, root=root.name):
                    got, err, n = self._checks(root, *argv)
                    self.assertEqual((got, n), (code, 1), err[-2000:])


class TestNoInputAtAll(unittest.TestCase):
    """The last run had no input (every account's folder empty, no books):
    the commands that read books say so, naming the empty folder, not "Run
    `tjs run` first" (TJ-0155). The table gives them now (TJ-5664): estimate,
    instalments, plot-tax, slip-audit and close-year were left out, and
    ticker-map --suggest said "no books in work/"; amt relays the
    estimate's; check-filed with no lock checks nothing."""

    @classmethod
    def setUpClass(cls):
        cls.root = Path(private_dir(prefix="taxjson-books-state-")) / "no-input"
        (cls.root / "inputs" / "margin").mkdir(parents=True)
        (cls.root / "taxjson.toml").write_text(_TOML, encoding="utf-8")
        r = _tjs(cls.root, "run", "--no-input")
        assert r.returncode == 0, r.stderr[-3000:]

    def test_the_commands_that_were_left_out(self):
        said = "the last run had no input: inputs/margin is empty, so it made no books"
        for argv in (("estimate",), ("instalments",), ("plot-tax",), ("slip-audit",),
                     ("close-year", "--yes"), ("amt",)):
            with self.subTest(argv=argv):
                code, out, err = inproc(self.root, *argv)
                self.assertEqual((code, out), (1, ""), err[-2000:])
                self.assertIn(said, _said(err))
                self.assertNotIn("`tjs run`", err)
        code, out, err = inproc(self.root, "check-filed")
        self.assertEqual(code, 0, err[-2000:])
        self.assertNotIn("had no input", err)

    def test_the_estimate_call_refuses_as_the_estimate_does(self):
        # TJ-5915: the estimate amt, instalments and close-year call (cli/
        # estimate `_estimate_doc`) makes the dispatcher's refusal itself:
        # amt's entry leaves it to the estimate (its `no_input`).
        from taxjson.cli.estimate import EstimateFailed, _estimate_doc
        code, _out, err = inproc(self.root, "estimate")
        with self.assertRaises(EstimateFailed) as cm:
            _estimate_doc(self.root)
        self.assertEqual((cm.exception.code, code), (1, 1), err[-2000:])
        said = "the last run had no input: inputs/margin is empty, so it made no books"
        self.assertIn(said, cm.exception.why)
        self.assertIn(said, err)

    def test_watch_harvest_refuses_as_the_dispatcher_does(self):
        # TJ-5920: the harvest `tjs watch --harvest` reads (cli/plan
        # `_harvest_run`) makes neither the no-input refusal nor the country
        # check: watch's dispatcher refuses first, in `tjs harvest`'s words,
        # and the harvest is not run. The country check gives the same answer
        # for both: neither command is one country's, and the harvest's
        # arguments carry no country's flag.
        from taxjson.cli import plan as cli_plan
        from taxjson.lib.country import command_country, given_flags
        said = "the last run had no input: inputs/margin is empty, so it made no books"
        code, out, err = inproc(self.root, "harvest", "--json", "--no-ibkr")
        self.assertEqual((code, out), (1, ""), err[-2000:])
        self.assertIn(said, _said(err))
        with mock.patch.object(cli_plan, "_harvest_run",
                               side_effect=AssertionError("the harvest ran")):
            code, out, err = inproc(self.root, "watch", "--harvest", "--json", "--no-ibkr")
        self.assertEqual((code, out), (1, ""), err[-2000:])
        self.assertIn(said, _said(err))
        self.assertEqual({command_country("watch"), command_country("harvest")}, {None})
        for no_ibkr in (False, True):
            self.assertLessEqual(set(given_flags(cli_plan._harvest_args(
                self.root, no_ibkr=no_ibkr)).values()), {None, False, ""})

    def test_format_maps_journal_advice_reads_the_holdings_an_earlier_run_left(self):
        # Its `no_input` said there were no books to read; the holdings
        # report an earlier run wrote stays, and a legacy JOURNAL line's
        # advice reads it, never a stop (the review of TJ-5850, its item 8).
        root = Path(private_dir(prefix="taxjson-books-state-")) / "no-input-journal"
        shutil.copytree(self.root, root)
        (root / "ticker.map").write_text("JOURNAL ZZQA.TO ZZQB.TO\n", encoding="utf-8")
        (root / "reports").mkdir(exist_ok=True)
        (root / "reports" / "margin_holdings.toml").write_text(
            '[[holding]]\nsymbol = "ZZQA.TO"\nquantity = 5\n\n'
            '[[holding]]\nsymbol = "ZZQB.TO"\nquantity = -5\n', encoding="utf-8")
        code, out, err = inproc(root, "format-map")
        self.assertEqual(code, 0, err[-2000:])
        self.assertIn("margin: the holdings show ZZQA.TO long and ZZQB.TO short by 5", _said(err))
        self.assertIn("the holdings an earlier run left", BS.BOOKS_STATE["format-map"].no_input)

    def test_ticker_map_says_it_after_its_usage_error(self):
        code, out, err = inproc(self.root, "ticker-map", "--suggest")
        self.assertEqual((code, out), (1, ""), err[-2000:])
        self.assertIn("the last run had no input: inputs/margin is empty, so it made no books",
                      _said(err))
        self.assertNotIn("no books in work/", err)
        # Without --suggest, its usage error (exit 2) comes first.
        code, out, err = inproc(self.root, "ticker-map")
        self.assertEqual(code, 2, err[-2000:])
        self.assertIn("say what to do: --suggest", err)
        self.assertNotIn("had no input", err)


class TestNoBooksYet(unittest.TestCase):
    """Before any run (no work/) the dispatcher does not act: an entry's
    `no_books` functions refuse, after the command's own argument checks."""

    @classmethod
    def setUpClass(cls):
        cls.root = _copy("no-books", stale=False)
        for d in ("work", "reports"):
            shutil.rmtree(cls.root / d)

    def test_the_cash_commands_refuse_after_their_own_checks(self):
        for cmd, rule in sorted(BS.BOOKS_STATE.items()):
            if not rule.no_books:
                continue
            argv = (cmd,) + (("--ledger", "v2") if rule.cash == BS.CASH_LEDGER_V2 else ())
            with self.subTest(cmd=cmd):
                code, out, err = inproc(self.root, *argv)
                self.assertEqual((code, out), (1, ""), err[-2000:])
                self.assertIn(NO_FULL_RUN_RECORDED, _said(err))
        code, out, err = inproc(self.root, "cash", "2025-13")
        self.assertEqual((code, out), (2, ""), err[-2000:])
        self.assertIn("invalid time period", err)


def _own_calls(fn):
    """The calls in function `fn`'s own body, not in a function inside it."""
    todo = list(ast.iter_child_nodes(fn))
    while todo:
        n = todo.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(n, ast.Call):
            yield n
        todo.extend(ast.iter_child_nodes(n))


class TestEachBox18ReaderSaysItsRefusal(unittest.TestCase):
    """cli/common `_box18_split` (and `_box18_view`, which gives a warned
    view's --json its word on the split too: TJ-5722) stops on a stale T5
    box 18 split only when its caller says so (`refuse=`), never by the
    command on the stack (the 2026-12-05 re-read: an in-process caller under
    another command's name read that command's entry). Each call's literal
    is its commands' entry here; a new caller is added to CALLERS with the
    commands reaching it."""

    # (cli module, the function making the call): the commands reaching it.
    CALLERS = {("estimate.py", "_account_rows"): ("sum", "estimate"),
               ("totals.py", "cmd_divs_sum"): ("divs-sum",),
               ("summaries.py", "cmd_plot_tax"): ("plot-tax",),
               ("carry_ledger.py", "_carryover_filing_flags"): ("carryover",)}
    # The helpers that pass their caller's `refuse` on, as they took it.
    PASS_ON = {("carry_ledger.py", "_box18_by_year"), ("common.py", "_box18_split")}
    READERS = ("_box18_split", "_box18_view", "_box18_by_year")

    def test_each_call_passes_its_commands_entry(self):
        seen = set()
        for p in sorted((_paths.REPO / "src" / "taxjson" / "cli").glob("*.py")):
            for fn in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if not isinstance(fn, ast.FunctionDef):
                    continue
                for c in _own_calls(fn):
                    # A name or an attribute (`cli_common._box18_split(...)`).
                    called = getattr(c.func, "id", None) or getattr(c.func, "attr", None)
                    if called not in self.READERS:
                        continue
                    site = (p.name, fn.name)
                    seen.add(site)
                    arg = {k.arg: k.value for k in c.keywords}.get("refuse")
                    with self.subTest(site=site):
                        self.assertIsNotNone(arg, f"{site}: {called}(..., refuse=...)")
                        if site in self.PASS_ON:
                            self.assertEqual(getattr(arg, "id", None), "refuse")
                            continue
                        self.assertIn(site, self.CALLERS, "a new reader of the box 18 split: "
                                      "add it to CALLERS with the commands reaching it")
                        states = {BS.BOOKS_STATE[cmd].state for cmd in self.CALLERS[site]}
                        self.assertEqual(len(states), 1, f"{site}: its commands' entries differ")
                        self.assertIsInstance(arg, ast.Constant)
                        self.assertIs(arg.value, states.pop() == BS.REFUSE)
        self.assertEqual(seen, set(self.CALLERS) | self.PASS_ON)

    def test_an_attribute_call_is_seen(self):
        tree = ast.parse("def f():\n    cli_common._box18_split(root)\n    g()\n")
        fn = tree.body[0]
        self.assertEqual([getattr(c.func, "id", None) or getattr(c.func, "attr", None)
                          for c in _own_calls(fn)
                          if (getattr(c.func, "id", None) or getattr(c.func, "attr", None))
                          in self.READERS], ["_box18_split"])


if __name__ == "__main__":
    unittest.main()
