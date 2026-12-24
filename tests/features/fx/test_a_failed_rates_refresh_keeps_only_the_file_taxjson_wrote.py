"""A refresh of the rates that fails (its helper stops) keeps work/to_base.csv
whole, as before, only when the record of the run that completed and wrote
it holds its bytes; any other file stops the run, exit 2, naming it (TJ-6184).
A file the run kept is not noted as written by it: its record stays as it
was, where the run noted the kept bytes as its own and `tjs clean` took them
for a stopped run's (TJ-6188): a rates file the run refuses, `tjs clean`
refuses too (exit 2, naming it), removing nothing, and so it does a rates
file only a run that did not complete noted. Before, the run kept the file
whatever its bytes with a console warning only: an edited rate, or a rate a
run that stopped wrote, reached a complete Schedule 3 with `books_state`
clean.

A run that kept the earlier rates leaves the books not clean (kind
`rates-not-refreshed`): its rates may end before a date of the exports, where
the converter takes a rate of up to five days before it, so every filing
command refuses until a run refreshes them, and the next run asks for them
again. Why it kept them is in its list (work/.deps/run.json, which each run
writes whole); the rates' record stays as the run that wrote them left it,
and a list with no such field (an older run's) is a run's that refreshed them. One currency's failure keeps the whole file, the other's fetched rates
too, as before. A refresh whose helper gives no rate (an offline cache with
none) is no failed one: its answer is the file, as before, unless it ends
before the file taxjson wrote, which it then never replaces (TJ-6213: kept,
said, the books as that file's last run left them).

A rates file edited, replaced or removed after the run, or put back with its
own older record, is refused by every filing command and listed in
`books_state` (kind `rates-changed`): the books' records name the rates they
were converted at, and the views that read the rates again would not read
those. The rates are the offline synthetic ones of tests/_hermetic. Synthetic
data only: made-up tickers, amounts under 1,000."""
import contextlib
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _style import CapturedWidth
from _support.cli_clean_files import files
from _support.cli_inproc import inproc, inproc_let_go
from _support.suite_projects import accounts_files_project

# Captured output (TAXJSON_WIDTH=0, as scripts/ci.sh runs the suite).
_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# 10 ZZQ.US bought at 100 USD, 4 sold at 90: at the synthetic 1.35, a loss
# of 54.00; at 2.00 on the sale's day, a gain of 180.00.
BUY = "BUYSELL 2025-01-06 10:00:00 ZZQ.US 10 USD 100 -1000 0\n"
SALE = "BUYSELL 2025-03-06 10:00:00 ZZQ.US -4 USD 90 360 0\n"
TRADES = BUY + SALE
# A CAD gain of 5.00, no rate needed.
SMALL = ("BUYSELL 2025-01-06 10:00:00 ZZB.TO 1 CAD 10 -10 0\n"
         "BUYSELL 2025-03-06 10:00:00 ZZB.TO -1 CAD 15 15 0\n")
CASH = ("CASHOPEN 2025-01-01 USD 500 675\n"
        "CASHMOVE 2025-03-06 USD -500 spot\n"
        "CASHBAL 2025-12-31 USD 0\n")
RBC = ("Account Activity Detail Report\n"
       '"Account Number: 99900099"\n\n'
       "Date,Activity,Symbol,Description,Quantity,Price,Settlement Date,Currency,Value,Amount\n"
       "06-Jan-25,Buy,ZZQ.US,ZZQ - Buy,10,100,06-Jan-25,USD,-1000,-1000\n")
RBC_SALE = "06-Mar-25,Sell,ZZQ.US,ZZQ - Sell,4,90,06-Mar-25,USD,360,360\n"
RATE = "2025-03-06 12:00:00 USD CAD 1.3500 boc"
EDITED = "2025-03-06 12:00:00 USD CAD 2.0000 boc"
FAILURE = "synthetic FX refresh failure"
KEPT = f"FX rate refresh failed (USD: {FAILURE}); keeping the existing to_base.csv"
# The filing commands' refusal of rates a failed refresh kept (TJ-6184).
NOT_REFRESHED = ("work/to_base.csv holds an earlier run's rates: the last `tjs run` could "
                 "not refresh them (its refresh failed), so they may end before the dates "
                 "the books need")
# Why `tjs clean` refuses the rates file (lib/clean `_unproven`).
CHANGED = "changed since `tjs run` wrote it"
NO_RECORD = "no record says `tjs run` wrote it"
STOPPED = "noted only by a `tjs run` that did not complete"
# ... the rates file's, with its cure.
STOPPED_RATES = STOPPED + " (a `tjs run` online writes it anew)"


def refused(why: str = f"USD: {FAILURE}") -> str:
    return (f"tjs run: error: FX rate refresh failed ({why}), and work/to_base.csv is "
            f"not the file taxjson wrote: its rates are not used")


def refused_stopped(why: str = f"USD: {FAILURE}") -> str:
    """The refusal of rates only a run that did not complete noted: what is
    true of them, and the cure that works (pass 4 said they were not the
    file taxjson wrote, and that a run online moves them aside)."""
    return (f"tjs run: error: FX rate refresh failed ({why}), and work/to_base.csv is "
            f"noted only by a `tjs run` that did not complete: its rates are not used")


def through(day: str):
    """The helper's answer as a rate cache that ends on `day` gives it: no
    USD rate after it."""
    stop = day.encode()
    return lambda b: b"".join(ln for ln in b.splitlines(True)
                              if b" USD " not in ln or ln[:10] <= stop)


def high(b: bytes) -> bytes:
    """The helper's answer with a rate of 2.00 on the sale's day."""
    return b.replace(RATE.encode(), EDITED.encode())


def empty(_b: bytes) -> bytes:
    """The helper's answer with a rate cache that holds none: no row."""
    return b""


def refresh(fail=None, edit=None, calls=None):
    """The run's call of the rates helper: for a currency in `fail`, its
    exception raised, as offline or on a network error; the others' the
    helper's own output, through `edit` when given. `calls`: a list each
    call's currencies are added to."""
    from taxjson.pipeline import stages
    real = stages.run_capture

    def call(cmd, *a, **kw):
        if calls is not None:
            calls.append(cmd)
        for cur, exc in (fail or {}).items():
            if cur in cmd:
                # A new one each call: the one given, raised, would hold the
                # run's frames (and the run lock's file) in a cycle until a
                # collection, and a `tjs clean` after it would find it busy.
                raise type(exc)(*exc.args)
        got = real(cmd, *a, **kw)
        return edit(got) if edit else got
    return mock.patch.object(stages, "run_capture", call)


class _Project(unittest.TestCase):
    SOURCES = '["USD"]'
    SETTINGS = ""

    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = root = accounts_files_project(
            self.tmp / "p", files={"margin/trades.tt": TRADES},
            settings='local_timezone = "America/Toronto"' + self.SETTINGS)
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text().replace(
            "source_currencies = []", f"source_currencies = {self.SOURCES}"))
        self.rates = root / "work" / "to_base.csv"
        self.record = root / "work" / ".deps" / "to_base.csv.json"
        self.tt = root / "inputs" / "margin" / "trades.tt"

    def run_tjs(self, *, fail=False, edit=None, calls=None):
        with (refresh({"USD": OSError(FAILURE)} if fail else None, edit, calls)
              if fail or edit or calls is not None else contextlib.nullcontext()):
            return inproc_let_go(self.root, "run", "--no-input")

    def run_ok(self, **kw):
        code, out, err = self.run_tjs(**kw)
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        return err

    def ask_again(self):
        """A settings change: the next run asks for the rates again."""
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text() + "# a note\n")

    @property
    def run_list(self) -> Path:
        return self.root / "work" / ".deps" / "run.json"

    def kept_why(self):
        """Why the last run kept the rates, as its list holds it (lib/
        report_model RATES_KEPT_FIELD), or None: no mark."""
        from taxjson.lib.report_model import RATES_KEPT_FIELD
        doc = json.loads(self.run_list.read_text()) if self.run_list.is_file() else {}
        return doc.get(RATES_KEPT_FIELD)

    def as_a_run_wrote(self, text: str):
        """work/to_base.csv holds `text`, as a run that completed wrote it."""
        from taxjson.lib.records import set_record_field, sha256_file
        self.rates.write_text(text)
        set_record_field(self.rates, "out", sha256_file(self.rates))

    def clean_refused(self, why: str):
        """`tjs clean`, a dry run and a real one, refuses, exit 2, naming
        work/to_base.csv and `why`; nothing removed (TJ-6188)."""
        before = files(self.root)
        for args in (("--dry-run", "--json"), ("--json",)):
            with self.subTest(clean=args):
                code, out, err = inproc(self.root, "clean", *args)
                self.assertEqual((code, out), (2, ""), err[-1500:])
                self.assertIn("nothing was removed", err)
                self.assertRegex(err, rf"(?m)^ *work/to_base\.csv: +{re.escape(why)}")
        self.assertEqual(files(self.root), before, "nothing removed")

    def schedule3(self):
        """Schedule 3's gain, complete and clean; exit 0."""
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["readiness"]["complete"], doc["readiness"])
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        return doc["totals"]["gain_all"]

    def schedule3_refused(self, said: str = ""):
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual((code, out), (1, ""), err[-1000:])
        self.assertIn(said, err)

    def not_refreshed(self):
        """The kept rates refused: every filing command, exit 1, naming the
        file and the cure; `books_state` lists them; close-year locks
        nothing, --force neither; the mark in the run's list."""
        self.assertIsInstance(self.kept_why(), str)
        for argv in (("form-export", "--form", "schedule3"), ("sum",), ("gains-cra",)):
            with self.subTest(argv):
                code, out, err = inproc(self.root, *argv, "--json")
                self.assertEqual((code, out), (1, ""), err[-1500:])
                self.assertIn(NOT_REFRESHED, err)
                self.assertIn("Run it online, so that it refreshes the rates.", err)
        code, out, err = inproc(self.root, "list", "--json")
        state = json.loads(out)["books_state"]
        self.assertFalse(state["clean"])
        self.assertIn({"kind": "rates-not-refreshed", "text": NOT_REFRESHED},
                      state["problems"])
        code, out, err = inproc_let_go(self.root, "close-year", "--yes", "--force")
        self.assertEqual(code, 1, out[-1000:] + err[-1000:])
        filed = self.root / "filed"
        self.assertFalse(filed.exists() and any(filed.iterdir()))

    def refreshed(self, gain: float, **kw):
        """An ordinary run, no settings change: it asks for the rates again
        and the mark goes; Schedule 3 clean at `gain`."""
        calls: list = []
        self.run_ok(calls=calls, **kw)
        self.assertTrue(any("USD" in c for c in calls), "the rates asked for again")
        self.assertIsNone(self.kept_why())
        self.assertEqual(self.schedule3(), gain)


class TestAFailedRefreshOfTheRates(_Project):

    def setUp(self):
        super().setUp()
        self.run_ok()
        self.assertEqual(self.schedule3(), -54.0)
        self.assertIn(RATE, self.rates.read_text())

    def test_an_edited_rates_file_stops_the_run(self):
        self.rates.write_text(self.rates.read_text().replace(RATE, EDITED))
        record = self.record.read_bytes()
        code, out, err = self.run_tjs(fail=True)
        self.assertEqual(code, 2, out[-2000:] + err[-2000:])
        self.assertIn(refused(), err)
        self.assertIn("Run `tjs run` again online", err)
        self.assertNotIn(KEPT, err)
        # Its record as the last completed run left it (TJ-6188), the file
        # as it is, the books no full run's: refused.
        self.assertEqual(self.record.read_bytes(), record)
        self.assertIn(EDITED, self.rates.read_text())
        self.schedule3_refused()
        self.clean_refused(CHANGED)
        # Online, or with the rate cache: the rates fetched again.
        self.run_ok()
        self.assertEqual(self.schedule3(), -54.0)

    def test_an_untouched_rates_file_is_kept_and_refused_until_refreshed(self):
        self.ask_again()
        record, kept = self.record.read_bytes(), self.rates.read_bytes()
        err = self.run_ok(fail=True)
        self.assertIn(f"tjs: warning: {KEPT}", err)
        self.assertIn("the filing commands refuse the books until a run refreshes them", err)
        self.assertNotIn("tjs run: error", err)
        # Kept whole, not written: its record byte for byte the run's that
        # wrote it (TJ-6188); why the run kept it, in the run's list.
        self.assertEqual(self.rates.read_bytes(), kept)
        self.assertEqual(self.record.read_bytes(), record)
        self.assertEqual(self.kept_why(), f"USD: {FAILURE}")
        self.not_refreshed()
        self.refreshed(-54.0)

    def test_a_list_with_no_mark_is_a_refreshed_runs(self):
        # An older run's list has no such field: the rates it converted the
        # books at are the ones it refreshed, as before.
        from taxjson.lib.report_model import RATES_KEPT_FIELD
        self.ask_again()
        self.run_ok(fail=True)
        self.not_refreshed()
        doc = json.loads(self.run_list.read_text())
        del doc[RATES_KEPT_FIELD]
        self.run_list.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
        self.assertEqual(self.schedule3(), -54.0)

    def test_an_older_taxjsons_note_of_bytes_it_kept(self):
        # An older taxjson that kept an edited file after a failed refresh
        # noted its bytes as a stopped run's (`pending`) beside the completed
        # run's (`out`): no run that completed wrote them.
        from taxjson.lib.records import set_record_field, sha256_file
        self.rates.write_text(self.rates.read_text().replace(RATE, EDITED))
        set_record_field(self.rates, "pending", sha256_file(self.rates))
        code, out, err = self.run_tjs(fail=True)
        self.assertEqual(code, 2, out[-2000:] + err[-2000:])
        self.stopped_said(err)
        self.assertIn(EDITED, self.rates.read_text())
        # `tjs clean` took the note for a stopped run's and removed the file.
        self.clean_refused(STOPPED_RATES)

    def test_the_file_a_run_that_stopped_wrote(self):
        from taxjson.lib.records import read_record, sha256_file
        self.ask_again()
        self.tt.write_text(TRADES + "BUYSELL not a line\n")
        # Its rates fetched (a rate of 2.00), then the run stops on the line.
        code, out, err = self.run_tjs(edit=high)
        self.assertNotEqual(code, 0, out[-2000:] + err[-2000:])
        rec = read_record(self.rates)
        self.assertEqual(rec["pending"], sha256_file(self.rates))
        self.assertNotEqual(rec["out"], sha256_file(self.rates))
        self.tt.write_text(TRADES)
        code, out, err = self.run_tjs(fail=True)
        self.assertEqual(code, 2, out[-2000:] + err[-2000:])
        self.stopped_said(err)
        self.clean_refused(STOPPED_RATES)
        # The cure it names: a run online writes the rates over them, its
        # note vouching for them (nothing moved to work/kept/).
        self.run_ok()
        self.assertFalse((self.root / "work" / "kept").exists())
        self.assertEqual(self.schedule3(), -54.0)

    def stopped_said(self, err: str):
        said = " ".join(err.split())
        self.assertIn(refused_stopped(), said)
        self.assertIn("A refresh that fails keeps only the rates of a run that completed: these "
                      "a run that stopped wrote (or an older taxjson kept after its own refresh "
                      "failed). Run `tjs run` again online: it writes the rates anew.", said)
        self.assertNotIn("not the file taxjson wrote", said)
        self.assertNotIn("work/kept", said)

    def test_an_emptied_file_holds_no_rates_to_keep(self):
        # Truncated: as before, no rates to keep, so the failure (the helper
        # raising or exiting 1) stops the run; the file as it is.
        for exc in (OSError(FAILURE),
                    subprocess.CalledProcessError(1, ["taxjson-to-base-curr", "USD"])):
            with self.subTest(exc=type(exc).__name__):
                self.rates.write_text("")
                with refresh({"USD": exc}):
                    code, out, err = inproc_let_go(self.root, "run", "--no-input")
                self.assertNotEqual(code, 0, out[-2000:] + err[-2000:])
                self.assertNotIn("keeping the existing", err)
                self.assertEqual(self.rates.read_text(), "")
                self.assertIsNone(self.kept_why())
        self.schedule3_refused()
        self.clean_refused(CHANGED)

    def test_rates_that_end_before_a_date_of_the_exports(self):
        # The file a run wrote when the Bank's rates reached March 5: the
        # sale of March 6 takes March 5's rate (the five days' look-back),
        # as before; the books are refused until a run refreshes the rates.
        self.as_a_run_wrote("".join(ln for ln in self.rates.read_text().splitlines(True)
                                    if ln[:10] <= "2025-03-05"))
        kept = self.rates.read_text()
        self.ask_again()
        err = self.run_ok(fail=True)
        self.assertIn(f"tjs: warning: {KEPT}", err)
        self.assertEqual(self.rates.read_text(), kept)
        self.not_refreshed()
        # Kept: `tjs clean` takes it for the run's (its record's `out`).
        code, out, err = inproc(self.root, "clean", "--dry-run", "--json")
        self.assertEqual(code, 0, err[-1500:])
        self.refreshed(-54.0)
        self.assertIn(RATE, self.rates.read_text())

    def test_a_cache_with_no_rate_is_no_failed_refresh(self):
        # Offline, a rate cache with none: the helper exits 0 with no row.
        # Its answer, shorter than the run's file, no longer empties it (the
        # conversion then stopped, exit 1): kept, said, the books clean
        # (TJ-6213).
        from taxjson.lib import rate_cache
        none = self.tmp / "empty_cache.json"
        none.write_text("{}")
        kept = self.rates.read_bytes()
        self.ask_again()
        with mock.patch.object(rate_cache, "CACHE_FILE", str(none)):
            code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertNotIn("FX rate refresh failed", err)
        self.assertIn("note: kept work/to_base.csv: the refresh gave less (its USD rates end "
                      "on no day", out)
        self.assertEqual(self.rates.read_bytes(), kept)
        self.assertEqual(self.schedule3(), -54.0)


class TestAFileOfYoursWhereTheRatesGo(_Project):

    def setUp(self):
        super().setUp()
        self.rates.parent.mkdir()

    def test_it_is_neither_used_nor_noted_as_the_runs(self):
        # TJ-6188's repro: no record, a refresh that fails. The run noted the
        # notes' hash as its own (`pending`) and went on with them.
        self.rates.write_text("my own notes\n")
        code, out, err = self.run_tjs(fail=True)
        self.assertEqual(code, 2, out[-2000:] + err[-2000:])
        self.assertIn(refused(), err)
        self.assertEqual(self.rates.read_text(), "my own notes\n")
        self.assertFalse(self.record.exists())
        # The review's repro (finding 8): `tjs clean` removed the notes.
        self.clean_refused(NO_RECORD)

    def test_no_file_and_a_failed_refresh(self):
        # No file to keep: the failure stops the run, nothing written.
        self.rates.parent.rmdir()
        code, out, err = self.run_tjs(fail=True)
        self.assertNotEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertIn(FAILURE, err)
        self.assertFalse(self.rates.exists())

    def test_a_file_of_yours_in_work(self):
        # The last re-check's 1: the mark of kept rates is no file in work/,
        # so a file of yours at any name there (this one an earlier fix
        # wrote) stays through a run, one that keeps the rates too, and both
        # `tjs clean` modes, named as not the run's, as before.
        mine = self.rates.parent / "rates_not_refreshed.state"
        mine.write_text("my own notes\n")
        self.run_ok()
        self.assertTrue(mine.is_file(), "a run keeps a file of yours in work/")
        self.ask_again()
        self.run_ok(fail=True)
        self.assertEqual(mine.read_text(), "my own notes\n")
        self.assertIsInstance(self.kept_why(), str)
        for args in (("--dry-run", "--json"), ("--json",)):
            with self.subTest(clean=args):
                code, out, err = inproc(self.root, "clean", *args)
                self.assertEqual(code, 0, err[-1500:])
                self.assertIn(f"work/{mine.name}", json.loads(out)["not_written"])
                self.assertEqual(mine.read_text(), "my own notes\n")


class TestTheRatesFileChangedAfterTheRun(_Project):
    """The books converted at the run's rates; work/to_base.csv no longer the
    file the run wrote: the filing commands refuse, exit 1, naming it and the
    cure, `tjs close-year --force` locks nothing, and the views' `books_state`
    lists it. Before: complete and clean, exit 0."""

    SAID = ("work/to_base.csv is not the file the last `tjs run` wrote (edited, replaced or "
            "removed since, or its record gone)")

    def setUp(self):
        super().setUp()
        self.run_ok()

    def refused_everywhere(self):
        for argv in (("form-export", "--form", "schedule3"), ("sum",), ("gains-cra",),
                     ("estimate", "--province", "ON")):
            with self.subTest(argv):
                code, out, err = inproc(self.root, *argv, "--json")
                self.assertEqual((code, out), (1, ""), err[-1500:])
                self.assertIn(self.SAID, err)
                self.assertIn("tjs run", err)
        code, out, err = inproc(self.root, "list", "--json")
        state = json.loads(out)["books_state"]
        self.assertFalse(state["clean"])
        self.assertIn("rates-changed", [p["kind"] for p in state["problems"]])
        code, out, err = inproc_let_go(self.root, "close-year", "--yes", "--force")
        self.assertEqual(code, 1, out[-1000:] + err[-1000:])
        filed = self.root / "filed"
        self.assertFalse(filed.exists() and any(filed.iterdir()))

    def test_a_rate_edited(self):
        self.rates.write_text(self.rates.read_text().replace(RATE, EDITED))
        self.refused_everywhere()
        # A run writes it anew: its figures again.
        self.run_ok()
        self.assertEqual(self.schedule3(), -54.0)

    def test_the_file_removed(self):
        self.rates.unlink()
        self.refused_everywhere()

    def test_its_record_removed(self):
        self.record.unlink()
        self.refused_everywhere()

    def test_put_back_with_its_own_record(self):
        # The re-check's repro (5): the rates and their record of an earlier
        # run put back over the ones the books were converted at.
        saved = self.rates.read_bytes(), self.record.read_bytes()
        self.ask_again()
        self.run_ok(edit=high)
        self.assertEqual(self.schedule3(), 180.0)
        self.rates.write_bytes(saved[0])
        self.record.write_bytes(saved[1])
        self.refused_everywhere()

    def test_the_file_and_its_record_moved_out(self):
        # The run listed the rates: their absence is a change too.
        self.rates.rename(self.tmp / "to_base.csv")
        self.record.rename(self.tmp / "to_base.csv.json")
        self.refused_everywhere()


class TestAMergeNoBookReads(_Project):
    """The [[distributions]] merge reads the rates, and the base book the
    merge: its rates are asked only when the base book's record names it.
    The last re-check's 3: one an earlier run wrote, left in work/ (no list
    to sweep it, as after an upgrade) once the table and the source currency
    are gone, is no book's, and Schedule 3 is served, as before."""
    DISTRIBUTION = ('\n[[distributions]]\nsymbol = "ZZB.TO"\nrecord_date = 2025-02-01\n'
                    'per_share = 0.25\n')

    def test_served(self):
        self.tt.write_text(SMALL)
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text() + self.DISTRIBUTION)
        self.run_ok()
        self.assertTrue((self.root / "work" / ".margin_merged.json").is_file())
        (self.root / "work" / ".deps" / "run.json").rename(self.tmp / "run.json")
        toml.write_text(toml.read_text().replace(self.DISTRIBUTION, "").replace(
            f"source_currencies = {self.SOURCES}", "source_currencies = []"))
        for _ in range(2):
            self.run_ok()
            self.assertTrue((self.root / "work" / ".margin_merged.json").is_file())
            self.assertEqual(self.schedule3(), 5.0)

    def test_the_merge_a_base_book_read(self):
        # With the table, the merge reads the rates and the base book the
        # merge: an earlier run's rates put back with their record are not
        # the ones the books were converted at.
        toml = self.root / "taxjson.toml"
        toml.write_text(toml.read_text() + self.DISTRIBUTION)
        self.run_ok()
        saved = self.rates.read_bytes(), self.record.read_bytes()
        self.ask_again()
        self.run_ok(edit=high)
        self.assertNotEqual(self.rates.read_bytes(), saved[0])
        self.rates.write_bytes(saved[0])
        self.record.write_bytes(saved[1])
        self.schedule3_refused("work/to_base.csv is not the file the last `tjs run` wrote")


class TestTheListedRatesGone(unittest.TestCase):
    """The check alone: the rates absent where the last run's list names
    them are a change with no book's record left to name them, and none
    with neither (no run wrote any)."""

    def test_named_by_the_list_alone(self):
        from taxjson.lib.records import RECORD_FORMAT
        from taxjson.lib.report_model import rates_replaced
        entry = {"row": "rates", "account": None, "broker": None, "tt": None, "tag": None}
        with tempfile.TemporaryDirectory() as d:
            work = Path(d) / "work"
            (work / ".deps").mkdir(parents=True)
            for listed, said in (({"work/to_base.csv": entry}, True), ({}, False)):
                with self.subTest(listed=bool(listed)):
                    (work / ".deps" / "run.json").write_text(json.dumps(
                        {"format": RECORD_FORMAT, "instances": listed}), encoding="utf-8")
                    self.assertIs(rates_replaced(work), said)


class TestTwoCurrencies(_Project):
    """One currency's refresh fails: the whole file is kept, as before, the
    rates of the other currency fetched or not (the re-check's 1 and 2)."""
    SOURCES = '["USD", "EUR"]'

    def test_the_whole_file_kept(self):
        self.run_ok(edit=high)
        self.assertEqual(self.schedule3(), 180.0)
        kept = self.rates.read_bytes()
        # The USD rates fetched now end on March 5; EUR's refresh fails.
        self.ask_again()
        with refresh({"EUR": OSError(FAILURE)}, edit=through("2025-03-05")):
            code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertIn(f"tjs: warning: FX rate refresh failed (EUR: {FAILURE}); keeping the "
                      f"existing to_base.csv", err)
        self.assertEqual(self.rates.read_bytes(), kept)
        self.not_refreshed()
        self.refreshed(180.0, edit=high)

    def test_the_next_run_asks_again(self):
        self.run_ok()
        self.ask_again()
        with refresh({"USD": OSError(FAILURE)}):
            code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertIn(KEPT, err)
        self.not_refreshed()
        # No settings change: the next run asks for both again.
        self.refreshed(180.0, edit=high)
        self.assertIn(" EUR CAD ", self.rates.read_text())


class TestARefreshThatGivesNoRate(_Project):
    """A helper that gives no rate of a window (a rate cache that holds
    none, or none past a day) did not fail: its answer is the file, and a
    sale with no rate within five days of it stops the conversion, exit 1,
    as before, whatever date a file of the exports holds (the re-check's 3,
    4, 11, 12, 13 and 14). An answer that ends before the file a run wrote
    never replaces it: the file is kept and said, and the books are as its
    last run would leave them (TJ-6213), where the sale's conversion stopped
    for want of the rates the answer emptied."""

    def test_a_gap_where_a_sale_falls(self):
        self.tt.write_text(BUY)
        self.run_ok(edit=lambda b: b"".join(ln for ln in b.splitlines(True)
                                            if not ln.startswith(b"2025-03-06")))
        kept = self.rates.read_bytes()
        self.tt.write_text(TRADES)
        self.ask_again()
        code, out, err = self.run_tjs(edit=empty)
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertEqual(self.rates.read_bytes(), kept)
        self.assertEqual(self.schedule3(), -54.0)

    def test_an_rbc_export(self):
        self.tt.unlink()
        rbc = self.root / "inputs" / "margin" / "rbc.csv"
        rbc.write_text(RBC)
        self.run_ok(edit=through("2025-03-05"))
        rbc.write_text(RBC + RBC_SALE)
        code, out, err = self.run_tjs(edit=empty)
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        # The kept file ends on March 5: the sale of March 6 takes its rate,
        # and the books are not clean until a run's rates hold March 6's own
        # (the owner's decision of 2026-12-23, TJ-6213).
        late = "1 row dated after 2025-03-05, the last published USD->CAD rate, converted at it"
        self.assertIn(f"tjs: warning: {late}\n", err)
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual((code, out), (1, ""), err[-1000:])
        self.assertIn(late, " ".join(err.split()))

    def test_an_empty_first_run(self):
        self.tt.unlink()
        self.run_ok(edit=empty)
        self.assertEqual(self.rates.read_bytes(), b"")
        self.tt.write_text(SMALL)
        self.run_ok(edit=empty)
        self.assertEqual(self.schedule3(), 5.0)

    def test_a_first_run_that_stopped(self):
        self.tt.write_text(SMALL + "BUYSELL not a line\n")
        code, out, err = self.run_tjs(edit=empty)
        self.assertNotEqual(code, 0, out[-2000:] + err[-2000:])
        self.tt.write_text(SMALL)
        self.run_ok(edit=empty)
        self.assertEqual(self.schedule3(), 5.0)

    def test_no_rate_needed(self):
        self.tt.write_text(SMALL)
        self.run_ok(edit=through("2025-03-05"))
        self.assertEqual(self.schedule3(), 5.0)
        self.ask_again()
        self.run_ok(edit=empty)
        self.assertEqual(self.schedule3(), 5.0)

    def test_a_cad_sale_after_the_rates_end(self):
        # Both USD trades have their rate; the CAD sale of June 6 needs none.
        self.tt.write_text(TRADES + SMALL.replace("2025-03-06", "2025-06-06"))
        self.run_ok(edit=through("2025-03-06"))
        self.assertEqual(self.schedule3(), -49.0)
        self.ask_again()
        self.assertIn(KEPT, self.run_ok(fail=True))
        self.not_refreshed()
        self.refreshed(-49.0, edit=through("2025-03-06"))

    def test_a_pair_no_rate_was_kept_for(self):
        # The rates file of a project that needed none: empty, no rates to
        # keep. A USD trade and a refresh that fails: the run stops, as before.
        for settings, rows in (("", TRADES), ('fx_cash_ledger = "v2"\n', SMALL + CASH)):
            with self.subTest(rows=rows):
                self.setUp()
                toml = self.root / "taxjson.toml"
                toml.write_text(toml.read_text().replace("[accounts.", settings + "[accounts.", 1))
                self.tt.write_text(SMALL)
                self.run_ok(edit=empty)
                self.assertEqual(self.rates.read_bytes(), b"")
                self.tt.write_text(rows)
                code, out, err = self.run_tjs(fail=True)
                self.assertNotEqual(code, 0, out[-2000:] + err[-2000:])
                self.assertIn(FAILURE, err)
                self.assertNotIn("keeping the existing", err)
                self.assertEqual(self.rates.read_bytes(), b"")
                self.schedule3_refused()

    def test_clean_after_the_conversion_stopped(self):
        # The run that stopped at the conversion noted the file it wrote; no
        # run that completed wrote it: `tjs clean` refuses it until one does.
        # (Rates through February 1, then through February 20: written, and
        # the sale of March 6 has none in the five days before it.)
        self.tt.write_text(BUY)
        self.run_ok(edit=through("2025-02-01"))
        self.tt.write_text(TRADES)
        code, out, err = self.run_tjs(edit=through("2025-02-20"))
        self.assertEqual(code, 1, out[-2000:] + err[-2000:])
        self.clean_refused(STOPPED_RATES)
        self.run_ok()
        code, out, err = inproc(self.root, "clean", "--json")
        self.assertEqual(code, 0, err[-1500:])
        self.assertFalse(self.rates.exists())


if __name__ == "__main__":
    unittest.main()
