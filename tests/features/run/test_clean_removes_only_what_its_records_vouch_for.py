"""`tjs clean` removes a file only as taxjson wrote it (backlog TJ-6186):
every file taxjson writes into work/ or reports/ is noted with its bytes as
it is written (lib/safe_write `noted`), the export records each copy's hash
(pipeline/run `_write_exports`) and the comparison's copy of the reports
each copy's (lib/compare `take`); the clean refuses any other file at a
name a run writes, as it refuses a stage's output (TJ-4973), and a file no
record can show taxjson wrote and nothing reads now (a temp a stopped write
left, an older taxjson's file, a retired watchlist) is left, said in one
line (`--details`: why).

- A run's own files, untouched: all go (control); after a run with
  [[distributions]] too, and no record outlives its file.
- Edited since the run (the books' record of what they were built from,
  an export's copy, the comparison's copy): refused, named, nothing removed.
- A file of yours at a name a run writes (a stage's notes beside its
  output, a report only some runs write): refused, named.
- An export whose record holds no hashes (an older taxjson's): refused.
- A file of yours at a record's place: never written over by a note.
- A temp, an older taxjson's file, a retired watchlist: left, said.

All data synthetic."""
import hashlib
import json
import os
import re
import signal
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_clean_files import files, plant
from _support.cli_command_runs import REPO, _tjs
from _support.transfer_out_and_in import _QH
from _support.years_multi_projects import multi
from _tmpfiles import private_dir

from taxjson.lib import records as R
from taxjson.lib import safe_write


def _ran(runs: int = 1) -> Path:
    """The 2025 folder of a project of year folders sharing their inputs,
    its export in the folder holding the years (../exports/), built by
    `runs` runs."""
    root = multi("canada", years=(2025,)) / "2025"
    for _ in range(runs):
        r = _tjs(root, "run", "--no-input")
        if r.returncode != 0:
            raise AssertionError(r.stdout[-2000:] + r.stderr[-2000:])
    return root


def _said(path: str, why: str) -> str:
    return rf"(?m)^ *{re.escape(path)}: +{re.escape(why)}"


class _Refused(unittest.TestCase):

    def refused(self, root: Path, named: dict) -> str:
        before = files(root.parent)     # (the project and its exports)
        for args in (("--dry-run",), ()):
            r = _tjs(root, "clean", *args)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            for path, why in named.items():
                self.assertRegex(r.stderr, _said(path, why))
            self.assertEqual(files(root.parent), before)
        return r.stderr


class TestARunsOwnFiles(unittest.TestCase):

    def test_all_go(self):
        root = _ran(2)
        self.assertTrue((root / "work/compare/prev/reports").is_dir())
        self.assertTrue((root.parent / "exports/margin_holdings.toml").is_file())
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        for d in ("work", "reports"):
            self.assertFalse((root / d).exists(), d)
        self.assertEqual(sorted(p.name for p in (root.parent / "exports").iterdir())
                         if (root.parent / "exports").exists() else [], [])


    def test_all_go_after_a_run_with_distributions(self):
        """[[distributions]] stage the base book and copy its merge's notes
        beside it (pipeline/stages `_distributions_build`): the notes are
        noted as the run's, and no record outlives its file (the staged
        copy's, the run's mark's)."""
        root = multi("canada", years=(2025,)) / "2025"
        with open(root / "taxjson.toml", "a", encoding="utf-8") as fh:
            fh.write('\n[[distributions]]\nsymbol = "ZZB.TO"\n'
                     'record_date = 2025-03-03\nper_share = 0.50\n')
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        diag = root / "work/margin_base.json.diag"
        self.assertTrue(diag.is_file())
        self.assertEqual(R.vouched(diag), R.OK)
        self.assertEqual([rp.name for rp in (root / "work/.deps").glob("*.json")
                          if rp.name != "run.json"
                          and not os.path.lexists(root / "work" / rp.name[:-len(".json")])], [])
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((root / "work").exists())

    def test_no_note_outlives_a_file_a_step_removed(self):
        """A step that removes a file it wrote with no word to its record
        (the stale parse's notes and transfer evidence once its export is
        gone): the run that completes drops the note too."""
        root = multi("canada", years=(2025,)) / "2025"
        ib = root.parent / "inputs/margin/ib.csv"
        ib.write_bytes((REPO / "examples/ib_demo.csv").read_bytes())
        for _ in range(2):
            r = _tjs(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
            gone = sorted(str(rp.relative_to(root / "work/.deps"))
                          for rp in (root / "work/.deps").rglob("*.json")
                          if rp.name != "run.json"
                          and not os.path.lexists(
                              (root / "work" if rp.parent.name == ".deps" else root / "reports")
                              / rp.name[:-len(".json")]))
            self.assertEqual(gone, [])
            self.assertEqual(R.vouched(root / "work/margin_ib.json"),
                             R.OK if ib.exists() else R.ABSENT)
            ib.unlink(missing_ok=True)


class TestEditedSinceTheRun(_Refused):

    def test_the_books_record_of_their_inputs(self):
        root = _ran()
        p = root / "work/.inputs_fingerprint.json"
        self.assertEqual(R.vouched(p), R.OK)
        p.write_text(p.read_text(encoding="utf-8") + " ", encoding="utf-8")
        self.refused(root, {"work/.inputs_fingerprint.json": "changed since `tjs run` wrote it"})

    def test_an_export_copy(self):
        root = _ran()
        p = root.parent / "exports/margin_holdings.toml"
        p.write_text(p.read_text(encoding="utf-8") + "# my note\n", encoding="utf-8")
        self.refused(root, {"../exports/margin_holdings.toml": "changed since `tjs run` wrote it"})

    def test_the_comparisons_copy_of_the_reports(self):
        root = _ran(2)
        p = root / "work/compare/prev/reports/margin.sum"
        p.write_text("my copy\n", encoding="utf-8")
        self.refused(root, {"work/compare/prev/reports/margin.sum":
                            "changed since `tjs run` wrote it"})


class TestAFileOfYoursAtARunsName(_Refused):

    def test_notes_beside_a_stage_output(self):
        root = _ran()
        plant(root / "work/margin_gains.json.diag", "my notes\n")
        self.refused(root, {"work/margin_gains.json.diag": "no record says `tjs run` wrote it"})

    def test_a_report_only_some_runs_write(self):
        root = _ran()
        plant(root / "reports/fx_cash.rpt", "my report\n")
        self.refused(root, {"reports/fx_cash.rpt": "no record says `tjs run` wrote it"})

    def test_an_export_an_older_taxjson_recorded_without_hashes(self):
        root = _ran()
        rec = root.parent / "exports/.taxjson-exports.json"
        doc = json.loads(rec.read_text(encoding="utf-8"))
        doc.pop("sha256", None)     # (an older taxjson wrote none)
        rec.write_text(json.dumps(doc), encoding="utf-8")
        self.refused(root, {"../exports/margin_holdings.toml": "no record says `tjs run` wrote it"})


class TestAFileOfYoursAtARecordsPlace(unittest.TestCase):

    def test_never_written_over_by_a_note(self):
        """A file of yours where the record of a stamp goes: the run's note
        of the stamp is not written over it (lib/records `note_written`),
        and `tjs clean` names it."""
        root = _ran()
        stamp = root / "work/margin_sources.list"
        self.assertEqual(R.vouched(stamp), R.OK)
        mine = R.record_path(stamp)
        mine.write_text("my notes\n", encoding="utf-8")
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        self.assertEqual(mine.read_text(encoding="utf-8"), "my notes\n")
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertRegex(r.stderr, _said("work/.deps/margin_sources.list.json",
                                         "in the records' folder, and not a record"))
        self.assertEqual(mine.read_text(encoding="utf-8"), "my notes\n")


class TestNoRecordCanShow(unittest.TestCase):
    """Nothing reads them, and no record can show taxjson wrote them: left,
    said (it removed them by their names before)."""

    def test_left_and_said(self):
        root = _ran()
        left = {"work/.code_fingerprint": "my code note\n",
                "work/margin_base.json.0a1b2c3d.part": "half a book\n",
                "reports/exports/zzqa_SA.csv": "ZZQA.TO\n"}
        for rel, text in left.items():
            plant(root / rel, text)
        r = _tjs(root, "clean", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        for rel, text in left.items():
            self.assertEqual((root / rel).read_text(encoding="utf-8"), text, rel)
        kept = {k["path"]: k["why"] for k in json.loads(r.stdout)["kept"]}
        for rel in left:
            self.assertIn("no record says taxjson wrote it", kept.get(rel, ""), rel)
        for rel in left:
            plant(root / rel, left[rel])
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        said = " ".join((r.stdout + r.stderr).split())
        self.assertIn("left 3 file(s) no record says taxjson wrote (`tjs clean --details` "
                      "says why):", said)
        r = _tjs(root, "clean", "--details")
        said = " ".join((r.stdout + r.stderr).split())
        for rel in left:
            self.assertIn(f"{rel}:", said)


class TestAfterUpgrading(unittest.TestCase):
    """A work/ an older taxjson wrote holds no note of what it wrote. One
    completed run notes every file it writes, or finds unchanged and leaves
    as it is (the ALLOWLOSS lines' state, written only when they change):
    `tjs clean` then goes."""

    def test_one_run_then_tjs_clean_goes(self):
        root = Path(private_dir()) / "p"
        plant(root / "taxjson.toml",
              '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
              'source_currencies = []\n\n[accounts.margin]\ntype = "taxable"\n')
        plant(root / "inputs/margin/trades.tt",
              "BUYSELL 2025-01-06 10:00:00 ZZQ.TO 10 CAD 100 -1000 0\n"
              "BUYSELL 2025-03-03 10:00:00 ZZQ.TO -10 CAD 80 800 0\n"
              "BUYSELL 2025-03-10 10:00:00 ZZQ.TO 10 CAD 81 -810 0\n"
              'ALLOWLOSS 2025-03-03 ZZQ.TO reason="a made-up filing position"\n')
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        state = root / "work/loss_overrides.json"
        self.assertTrue(state.is_file())
        for rp in (root / "work/.deps").rglob("*.json"):
            if set(json.loads(rp.read_text(encoding="utf-8"))) <= {"format", R.PENDING}:
                rp.unlink()             # (a note alone: none in an older work/)
        self.assertEqual(R.vouched(state), R.NONE)
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        self.assertEqual(R.vouched(state), R.OK)
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((root / "work").exists())

    def test_the_moves_files_too(self):
        # A move between two of your accounts, and units arriving in a third
        # from outside the books: the files the run writes only when their
        # text changes (pipeline/stages, the transfer costs and own moves:
        # Canada's pooled, the US's by lot).
        for country in ("canada", "usa"):
            with self.subTest(country=country):
                root = _moves_project(Path(private_dir()) / "p", country)
                r = _tjs(root, "run", "--no-input")
                self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
                moves = sorted(p.name for p in (root / "work").iterdir() if p.name.endswith(
                    ("_own_moves.json", "_transfer_costs.json")))
                self.assertEqual(moves, ["qa_own_moves.json", "qb_own_moves.json",
                                         "qc_transfer_costs.json"])
                for rp in (root / "work/.deps").rglob("*.json"):
                    if set(json.loads(rp.read_text(encoding="utf-8"))) <= {"format", R.PENDING}:
                        rp.unlink()     # (a note alone: none in an older work/)
                r = _tjs(root, "run", "--no-input")
                self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
                for n in moves:
                    self.assertEqual(R.vouched(root / "work" / n), R.OK, n)
                r = _tjs(root, "clean")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertFalse((root / "work").exists())


def _moves_project(root: Path, country: str) -> Path:
    """qa buys 100 ZZQ and moves them to qb, which sells them; qc receives
    50 ZZR (a book value stated) from outside the books and sells them."""
    cur = "CAD" if country == "canada" else "USD"
    plant(root / "taxjson.toml",
          f'[settings]\nyear = 2024\ncountry = "{country}"\nbase_currency = "{cur}"\n'
          'source_currencies = []\n\n[accounts.qa]\ntype = "taxable"\n'
          '[accounts.qb]\ntype = "taxable"\n[accounts.qc]\ntype = "taxable"\n')
    plant(root / "inputs/qa/questrade_2024.csv", _QH
          + f"2024-01-10,2024-01-11,Buy,ZZQ,ZZQ CORP,100,2.00,-200.00,0.00,-200.00,{cur},"
          "Trades,99900001,Margin\n"
          "2024-03-01,2024-03-01,TF6,ZZQ,ZZQ CORP TRANSFER OUT,-100,0.00,0.00,0.00,0.00,"
          f"{cur},Transfers,99900001,Margin\n")
    plant(root / "inputs/qb/questrade_2024.csv", _QH
          + "2024-03-04,2024-03-04,TF6,ZZQ,ZZQ CORP TRANSFER BOOK VALUE 250.00,100,0.00,"
          f"0.00,0.00,0.00,{cur},Transfers,99900002,Margin\n"
          f"2024-06-03,2024-06-04,Sell,ZZQ,ZZQ CORP,-100,3.00,300.00,0.00,300.00,{cur},"
          "Trades,99900002,Margin\n")
    plant(root / "inputs/qc/questrade_2024.csv", _QH
          + "2024-04-02,2024-04-02,TF6,ZZR,ZZR CORP TRANSFER BOOK VALUE 150.00,50,0.00,"
          f"0.00,0.00,0.00,{cur},Transfers,99900003,Margin\n"
          f"2024-07-02,2024-07-03,Sell,ZZR,ZZR CORP,-50,4.00,200.00,0.00,200.00,{cur},"
          "Trades,99900003,Margin\n")
    return root


class TestANoteBeforeItsFile(unittest.TestCase):
    """A writer notes the bytes it publishes before its rename, the two one
    step to a Ctrl-C (lib/safe_write `publish`): a stop at any moment
    leaves the file with a record of the bytes it holds."""

    def setUp(self):
        self.root = Path(private_dir()) / "p"
        plant(self.root / "taxjson.toml", '[settings]\nyear = 2025\n')
        self.out = self.root / "work/m_notes.diag"
        self.out.parent.mkdir(parents=True)
        self.digest = hashlib.sha256(b"new\n").hexdigest()

    def test_noted_before_the_rename(self):
        real, seen = os.replace, []

        def replace(src, dst):
            if Path(dst) == self.out:
                seen.append((R.read_record(self.out) or {}).get(R.PENDING))
            real(src, dst)
        with mock.patch.object(safe_write.os, "replace", replace):
            safe_write.write_atomic(self.out, "new\n")
        self.assertEqual(seen, [self.digest])
        self.assertEqual(R.vouched(self.out), R.OK)

    def test_a_ctrl_c_as_it_notes_waits_for_the_rename(self):
        def ctrl_c(final, _digest):
            if Path(final) == self.out:
                signal.raise_signal(signal.SIGINT)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)
        with mock.patch.object(safe_write, "_NOTERS", [ctrl_c, *safe_write._NOTERS]):
            with self.assertRaises(KeyboardInterrupt):
                safe_write.write_atomic(self.out, "new\n")
        self.assertEqual(self.out.read_bytes(), b"new\n")
        self.assertEqual((R.read_record(self.out) or {}).get(R.PENDING), self.digest)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)


class TestAFileSavedAtANameYouGave(unittest.TestCase):
    """A command's file saved at a name you gave it (`--csv`) is yours,
    whatever taxjson noted of its bytes as it wrote it: `tjs clean` leaves
    it and names it, edited or not, and `tjs run` leaves it as it is. Its
    note vouches for bytes, never for a name (lib/records `note_only`)."""

    SAVED = ("reports/my_schedule3.csv", "work/my_gains.csv")

    def _saved(self) -> Path:
        root = _ran()
        for cmd, rel in (("form-export", self.SAVED[0]), ("gains-cra", self.SAVED[1])):
            r = _tjs(root, cmd, "--csv", str(root / rel))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((root / rel).is_file(), rel)
        return root

    def _left(self, root: Path, edited: bool) -> None:
        if edited:
            for rel in self.SAVED:
                with open(root / rel, "a", encoding="utf-8") as f:
                    f.write("my own line\n")
        before = {rel: (root / rel).read_bytes() for rel in self.SAVED}
        r = _tjs(root, "clean", "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(json.loads(r.stdout)["not_written"]), sorted(self.SAVED))
        self.assertEqual({rel: (root / rel).read_bytes() for rel in self.SAVED}, before)
        self.assertFalse((root / "work/margin_base.json").exists())

    def test_left_and_named_by_tjs_clean(self):
        self._left(self._saved(), edited=False)

    def test_left_and_named_edited(self):
        self._left(self._saved(), edited=True)

    def test_said_in_one_line(self):
        root = self._saved()
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = " ".join((r.stdout + r.stderr).split())
        self.assertIn("left 2 item(s) taxjson did not write: ", said)
        for rel in self.SAVED:
            self.assertIn(rel, said)

    def test_a_run_leaves_them_then_tjs_clean_too(self):
        root = self._saved()
        before = {rel: (root / rel).read_bytes() for rel in self.SAVED}
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual({rel: (root / rel).read_bytes() for rel in self.SAVED}, before)
        self._left(root, edited=False)


if __name__ == "__main__":
    unittest.main()
