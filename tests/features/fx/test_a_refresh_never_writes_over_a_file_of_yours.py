"""A refresh of the rates writes work/to_base.csv only over bytes a record of
taxjson's holds (the run's, or a run's that stopped after writing them), an
empty file, or none. Any other file at the name (yours, the run's edited
since, one a record no longer holds: a work/.deps/ gone or damaged, an older
taxjson's, a link) is moved to work/kept/, as the sweeps move what they cannot
vouch for, with a line saying where it went, and the rates are written anew:
never a stop, never a write over bytes no record holds (TJ-6212). Before, the
run wrote its answer over a file of yours with a record beside it, and stopped
once, exit 2, for each project whose record was missing. `tjs clean` and the
filing commands read the file the same way. A refresh that fails keeps only
the run's own file, and its error names the cure that works (TJ-6184). The
rates are the offline synthetic ones of tests/_hermetic. Synthetic data only:
made-up tickers, amounts under 1,000."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _style import CapturedWidth
from _support.cli_inproc import inproc, inproc_let_go
from _support.suite_projects import accounts_files_project

_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# A loss of 54.00 at the synthetic 1.35.
TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQ.US 10 USD 100 -1000 0\n"
          "BUYSELL 2025-03-06 10:00:00 ZZQ.US -4 USD 90 360 0\n")
NOTES = "my own notes\n"
RATE = "2025-03-06 12:00:00 USD CAD 1.3500 boc"
MOVED = ("note: moved work/to_base.csv to work/kept/to_base.csv ({why}); this run writes its "
         "own: taxjson reads nothing in work/kept/ and deletes nothing there")


class _Project(unittest.TestCase):
    def setUp(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = accounts_files_project(
            self.tmp / "p", files={"margin/trades.tt": TRADES},
            settings='local_timezone = "America/Toronto"')
        self.toml = self.root / "taxjson.toml"
        self.toml.write_text(self.toml.read_text().replace(
            "source_currencies = []", 'source_currencies = ["USD"]'))
        self.rates = self.root / "work" / "to_base.csv"
        self.kept = self.root / "work" / "kept" / "to_base.csv"
        self.record = self.root / "work" / ".deps" / "to_base.csv.json"

    def run_tjs(self, cache=None):
        """`tjs run`, with the rate cache `cache` (JSON text) when given."""
        if cache is None:
            return inproc_let_go(self.root, "run", "--no-input")
        from taxjson.lib import rate_cache
        path = self.tmp / "rate_cache.json"
        path.write_text(cache)
        with mock.patch.object(rate_cache, "CACHE_FILE", str(path)):
            return inproc_let_go(self.root, "run", "--no-input")

    def completed(self):
        code, out, err = self.run_tjs()
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])

    def moved(self, why: str, kept: str):
        """A run that moves the file at the name to work/kept/ (`kept` its
        text there), says so, writes the rates anew and completes."""
        code, out, err = self.run_tjs()
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertIn(MOVED.format(why=why), " ".join(out.split()))
        self.assertEqual(self.kept.read_text(), kept)
        self.assertIn(RATE, self.rates.read_text())
        self.assertEqual(self.schedule3(), -54.0)

    def schedule3(self) -> float:
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        return doc["totals"]["gain_all"]


class TestAFileOfYoursAtTheRatesName(_Project):

    def setUp(self):
        super().setUp()
        self.rates.parent.mkdir()
        self.rates.write_text(NOTES)

    def test_a_refresh_that_gives_rates(self):
        # Pass 1: exit 2 until the file was moved out by hand; before it,
        # written over with the rates, the notes lost.
        self.moved("no record shows taxjson wrote it", NOTES)

    def test_an_offline_cache_with_no_rate(self):
        # The backlog's repro: before, the notes emptied by the answer.
        code, out, err = self.run_tjs(cache="{}")
        self.assertEqual(self.kept.read_text(), NOTES, out[-2000:] + err[-2000:])
        self.assertNotEqual(self.rates.read_text() if self.rates.exists() else "", NOTES)

    def test_with_a_record_of_other_bytes(self):
        # The review's X1: the run's record beside a file of yours. Before,
        # written over with no word.
        self.rates.unlink()
        self.completed()
        self.rates.write_text(NOTES)
        self.moved("edited since taxjson wrote it", NOTES)

    def test_a_link(self):
        # A link at the name, with a record of taxjson's beside it that holds
        # the bytes it leads to: still no file taxjson wrote. The link is
        # moved, leading where it led; the file it leads to is untouched.
        from taxjson.lib import records
        mine = self.tmp / "mine.csv"
        mine.write_text(NOTES)
        self.rates.unlink()
        self.rates.symlink_to(mine)
        records.write_record(self.rates, {"out": records.sha256_file(mine), "inputs": {},
                                          "config": None, "code": "test"})
        self.moved("a link", NOTES)
        self.assertTrue(self.kept.is_symlink())
        self.assertFalse(self.rates.is_symlink())
        self.assertEqual(mine.read_text(), NOTES)


class TestTheRunsFileARecordNoLongerHolds(_Project):
    """The run's own rates with their record gone, damaged or an older
    taxjson's, or edited since: moved aside once, and the run completes,
    where pass 1 stopped once, exit 2 (the review's finding 4), or wrote
    over an edit with no word."""

    def setUp(self):
        super().setUp()
        self.completed()
        self.written = self.rates.read_text()

    def test_work_deps_gone(self):
        # A project the stable line ran, or a work/.deps/ removed.
        shutil.rmtree(self.root / "work" / ".deps")
        self.moved("no record shows taxjson wrote it", self.written)

    def test_a_damaged_record(self):
        self.record.write_text("{not json\n")
        # (the damaged record is moved first, as the run begins: TJ-6248)
        self.moved("no record shows taxjson wrote it", self.written)

    def test_an_older_taxjsons_record(self):
        rec = json.loads(self.record.read_text())
        self.record.write_text(json.dumps({**rec, "format": 1}) + "\n")
        # (none, as a note reads it: lib/records `older_record`)
        self.moved("no record shows taxjson wrote it", self.written)

    def test_the_runs_file_edited(self):
        edited = self.written.replace(RATE, RATE.replace("1.35", "2.00"))
        self.rates.write_text(edited)
        self.moved("edited since taxjson wrote it", edited)

    def test_an_empty_file_is_written_over(self):
        self.rates.write_text("")
        self.toml.write_text(self.toml.read_text() + "# a note\n")
        code, out, err = self.run_tjs()
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertFalse(self.kept.exists())
        self.assertEqual(self.schedule3(), -54.0)


class TestOneReadingOfTheFile(_Project):
    """The run, `tjs clean` and the filing commands read the file one way:
    bytes no record holds as a completed run's, a link among them."""

    def test_a_link_to_the_runs_own_bytes(self):
        # Before, the filing commands read the record through the link and
        # called the books clean; the run moves the link aside.
        self.completed()
        copy = self.tmp / "copy.csv"
        shutil.copy(self.rates, copy)
        self.rates.unlink()
        self.rates.symlink_to(copy)
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual((code, out), (1, ""), err[-1000:])
        self.assertIn("work/to_base.csv is not the file the last `tjs run` wrote", err)
        code, out, err = inproc(self.root, "clean", "--dry-run")
        self.assertEqual(code, 2, out[-1000:] + err[-1000:])
        self.assertIn("work/to_base.csv: a symlink", " ".join(err.split()))
        self.moved("a link", copy.read_text())

    def test_the_runs_own_bytes_with_no_record(self):
        # Its record gone: no command takes the file for the run's.
        self.completed()
        written = self.rates.read_text()
        self.record.unlink()
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual((code, out), (1, ""), err[-1000:])
        self.assertIn("work/to_base.csv is not the file the last `tjs run` wrote", err)
        code, out, err = inproc(self.root, "clean", "--dry-run")
        self.assertEqual(code, 2, out[-1000:] + err[-1000:])
        self.assertIn("work/to_base.csv", err)
        self.moved("no record shows taxjson wrote it", written)


class TestARefreshThatFails(_Project):
    """The review's V1: the run's rates with work/.deps/ gone, and a refresh
    that fails. The error names the cure that works; that cure, a run online,
    moves the file aside and completes (pass 1's cure ended in its stop)."""

    def test_the_cure_named_works(self):
        self.completed()
        written = self.rates.read_text()
        shutil.rmtree(self.root / "work" / ".deps")
        self.toml.write_text(self.toml.read_text() + "# a note\n")
        from taxjson.pipeline import stages

        def fails(*a, **kw):
            raise OSError("network down")
        with mock.patch.object(stages, "run_capture", fails):
            code, out, err = self.run_tjs()
        self.assertEqual(code, 2, out[-2000:] + err[-2000:])
        said = " ".join(err.split())
        self.assertIn("Run `tjs run` again online: it moves the file to work/kept/ and "
                      "writes the rates anew.", said)
        self.assertEqual(self.rates.read_text(), written)
        self.moved("no record shows taxjson wrote it", written)


if __name__ == "__main__":
    unittest.main()
