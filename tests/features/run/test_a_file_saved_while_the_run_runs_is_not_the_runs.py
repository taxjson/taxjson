"""A file a stage of `tjs run` wrote, then saved over by hand before the run
completes (a report open in an editor), is not the run's: the record the run
completes with holds the digest of the bytes its stage wrote, taken at the
write, so the hand-saved bytes are no output of the run's. `tjs clean`
refuses on the file, naming it, removing nothing, and the books it would feed
are not clean until a run writes it anew (TJ-6209). Before, the run's commit
hashed each file at its place as the run ended: the hand-saved bytes were
recorded as the run's (`out`), `tjs clean` removed them as its file and the
filing checks took a hand-saved book for the run's. The commit takes the
record's note of the bytes a writer of taxjson's published last (lib/records
`note_written`), which always holds the last ones: a writer that wrote other
bytes and then the record's own again notes those again. Synthetic data only:
made-up tickers, amounts under 1,000."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _style import CapturedWidth
from _support.cli_clean_files import files
from _support.cli_inproc import inproc, inproc_let_go
from _support.config_migrate_project import project as bare_project
from _support.suite_projects import accounts_files_project

_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# An equity gain of 5.00.
GAIN_5 = ("BUYSELL 2025-01-06 10:00:00 ZZB.TO 1 CAD 10 -10 0\n"
          "BUYSELL 2025-03-06 10:00:00 ZZB.TO -1 CAD 15 15 0\n")
# A crypto gain of 150.00: a lone crypto account files from its plain gains.
COIN_150 = ("BUYSELL 2025-01-07 10:00:00 ZZC 10 CAD 10 -100 0\n"
            "BUYSELL 2025-04-07 10:00:00 ZZC -10 CAD 25 250 0\n")
NOTES = "my own notes\n"
# Why `tjs clean` refuses a file whose record holds other bytes (lib/clean).
CHANGED = "changed since `tjs run` wrote it"


def saved_before_the_commit(path: Path, text: str):
    """`tjs run` with `text` saved at `path` after every stage ran and before
    the run completes (its commit: pipeline/stage_table `commit_run`), as an
    editor saves a report the run just wrote."""
    from taxjson.pipeline import stage_table
    real = stage_table.commit_run

    def commit(*a, **kw):
        path.write_text(text)
        return real(*a, **kw)
    return mock.patch.object(stage_table, "commit_run", commit)


class _Project(unittest.TestCase):
    TRADES = GAIN_5
    CRYPTO = False

    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = accounts_files_project(
            Path(tmp.name) / "p", files={"margin/trades.tt": self.TRADES},
            settings='local_timezone = "America/Toronto"\nprovince = "ON"')
        if self.CRYPTO:
            toml = self.root / "taxjson.toml"
            toml.write_text(toml.read_text().replace(
                'type = "taxable"\n', 'type = "taxable"\ncrypto = true\n'))

    def run_ok(self, during=None):
        if during is None:
            code, out, err = inproc_let_go(self.root, "run", "--no-input")
        else:
            with saved_before_the_commit(*during):
                code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        return err

    def recorded(self, path: Path):
        from taxjson.lib.records import read_record
        return (read_record(path) or {}).get("out")

    def clean_refuses(self, path: Path):
        """`tjs clean`, a dry run and a real one: exit 2, naming the file as
        changed since the run wrote it, nothing removed."""
        rel = path.relative_to(self.root).as_posix()
        before = files(self.root)
        for args in (("--dry-run", "--json"), ("--json",)):
            with self.subTest(clean=args):
                code, out, err = inproc(self.root, "clean", *args)
                self.assertEqual((code, out), (2, ""), err[-1500:])
                self.assertIn("nothing was removed", err)
                self.assertRegex(err, rf"(?m)^ *{rel}: +{CHANGED}")
        self.assertEqual(files(self.root), before, "nothing removed")


class TestAReportSavedWhileTheRunRuns(_Project):
    """The backlog's repro: `reports/margin.sum`, which the run's `sum` row
    writes, saved over by hand before the run completes."""

    def test_its_record_holds_the_bytes_the_run_wrote(self):
        from taxjson.lib.records import sha256_file
        report = self.root / "reports" / "margin.sum"
        self.run_ok()
        written = report.read_bytes()
        self.assertEqual(self.recorded(report), sha256_file(report))
        self.run_ok(during=(report, NOTES))
        self.assertEqual(report.read_text(), NOTES)
        # The run's own bytes (the same inputs give the same report), never
        # the notes'.
        self.assertNotEqual(self.recorded(report), sha256_file(report))
        import hashlib
        self.assertEqual(self.recorded(report), hashlib.sha256(written).hexdigest())
        self.clean_refuses(report)
        self.assertEqual(report.read_text(), NOTES)
        # A run writes it anew: the run's again, `tjs clean` takes it.
        self.run_ok()
        self.assertEqual(report.read_bytes(), written)
        self.assertEqual(self.recorded(report), sha256_file(report))
        code, out, err = inproc(self.root, "clean", "--dry-run", "--json")
        self.assertEqual(code, 0, err[-1500:])

    def test_with_a_file_of_yours_at_its_records_place(self):
        """That file kept the run from noting what it wrote, so the saved
        bytes read as the run's and `tjs clean` removed them: it is moved to
        work/kept/ as the run begins (TJ-6248)."""
        from taxjson.lib.records import record_path
        report = self.root / "reports" / "margin.sum"
        self.run_ok()
        record_path(report).write_text('{"x": 1}')
        self.run_ok(during=(report, NOTES))
        self.assertEqual((self.root / "work/kept/margin.sum.json").read_text(), '{"x": 1}')
        self.clean_refuses(report)
        self.assertEqual(report.read_text(), NOTES)


class TestABookSavedWhileTheRunRuns(_Project):
    """A lone crypto account's gains book (its plain gains are its books: no
    wash pass reads them) saved over with other figures before the run
    completes: no book of the run's, so the filing commands refuse it,
    naming it, where they served the hand-saved gain of 500.00 as the run's
    clean books."""
    TRADES = COIN_150
    CRYPTO = True

    def schedule3(self):
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        return doc["totals"]["gain_all"]

    def test_refused(self):
        self.run_ok()
        self.assertEqual(self.schedule3(), 150.0)
        gains = self.root / "work" / "margin_gains.json"
        edited = gains.read_text().replace("250.0", "650.0").replace("150.0", "550.0")
        self.run_ok(during=(gains, edited))
        self.assertEqual(gains.read_text(), edited)
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual((code, out), (1, ""), err[-1000:])
        self.assertIn("margin_gains.json is not the file the last run wrote", err)
        code, out, err = inproc(self.root, "list", "--json")
        self.assertFalse(json.loads(out)["books_state"]["clean"])
        self.clean_refuses(gains)
        # A run builds it anew: 150.00, clean.
        self.run_ok()
        self.assertEqual(self.schedule3(), 150.0)


class TestTheNoteOfTheBytesPublishedLast(unittest.TestCase):
    """lib/records `note_written`, as each writer of taxjson's publishes a file
    of work/ (lib/safe_write `noted`), and the run's commit (pipeline/freshness
    `commit_records`), which takes the note as the record's `out`."""

    def setUp(self):
        from taxjson.pipeline import run_state
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "p"
        bare_project(root)          # (a taxjson.toml beside work/: its writers note)
        (root / "work").mkdir()
        self.out = root / "work" / "margin_base.json"
        patcher = mock.patch.object(run_state, "current", run_state.RunState())
        patcher.start()
        self.addCleanup(patcher.stop)

    def publish(self, text: str):
        from taxjson.lib.safe_write import write_atomic
        write_atomic(self.out, text)

    def record(self):
        from taxjson.lib.records import read_record
        return read_record(self.out) or {}

    def commit(self):
        """The run's commit of `out`, a stage's output asked about this run."""
        from taxjson.pipeline import freshness, run_state
        run_state.current.pending_records[self.out] = freshness._pending({})
        self.assertEqual(freshness.commit_records(), [])

    def test_written_and_written_back(self):
        from taxjson.lib.records import OK, sha256_file, vouched
        self.publish("first\n")
        self.commit()
        first = sha256_file(self.out)
        self.assertEqual(self.record().get("out"), first)
        # The next run's stage writes other bytes, then the first ones again
        # (a later step restating the book as it was): the note is of the
        # last (before, it stayed at the other bytes, which the commit would
        # have taken as the run's).
        self.publish("other\n")
        self.publish("first\n")
        self.assertEqual(self.record().get("pending"), first)
        self.commit()
        self.assertEqual((self.record().get("out"), vouched(self.out)), (first, OK))

    def test_the_next_runs_bytes(self):
        # The note of this run's write, never the record's earlier `out`.
        from taxjson.lib.records import OK, sha256_file, vouched
        self.publish("first\n")
        self.commit()
        self.publish("second\n")
        self.commit()
        self.assertEqual((self.record().get("out"), vouched(self.out)),
                         (sha256_file(self.out), OK))

    def test_saved_over_after_the_last_write(self):
        from taxjson.lib.records import CHANGED, sha256_file, vouched
        self.publish("ours\n")
        ours = sha256_file(self.out)
        self.out.write_text(NOTES)          # (an editor's save: no note)
        self.commit()
        self.assertEqual((self.record().get("out"), vouched(self.out)), (ours, CHANGED))

    def test_the_same_bytes_again_need_no_note(self):
        from taxjson.lib.records import sha256_file
        self.publish("ours\n")
        self.commit()
        self.publish("ours\n")
        self.assertNotIn("pending", self.record())
        self.out.write_text(NOTES)
        self.commit()
        self.assertNotEqual(self.record().get("out"), sha256_file(self.out))

    def test_no_note_no_vouching(self):
        # No note and no record (none could be written: a full disk; here a
        # file written with no writer of taxjson's): the commit vouches for
        # nothing and says the record unwritten.
        from taxjson.lib.records import record_path
        from taxjson.pipeline import freshness, run_state
        self.out.write_text("ours\n")
        run_state.current.pending_records[self.out] = freshness._pending({})
        self.assertEqual(freshness.commit_records(), [self.out])
        self.assertFalse(record_path(self.out).exists())


if __name__ == "__main__":
    unittest.main()
