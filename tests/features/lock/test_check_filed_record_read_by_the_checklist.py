"""TJ-5720: `tjs check-filed` keeps how it ended in its record
(work/filed_check.state, lib/project_layout `filed_check_end`) on every
outcome it reaches: OK, drift, a lock it could not check, a stop before it
judged a lock (books with no record of a full run, an `--account` run, a
project guard of the dispatcher's), a failure, and no drift from books that
are not clean ("not conclusive": the re-read of 2026-12-05). The checklist's
filed-lock step decides from that record and the exit code alone: text
rewritten in any way gives the same verdict. check-filed's own output and
exit codes are as before. A stop is kept only in a project check-filed may
write: never through a work/ linked out of it, in a folder that is no
project, or in one that needs a newer taxjson (the review of TJ-5720).

The project: one made-up account, run and closed; each case a copy.
Synthetic data only."""
import contextlib
import json
import os
import shutil
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from _support.cli_inproc import inproc
from _tmpfiles import private_dir

from taxjson.cli import file as cli_file
from taxjson.cli import main as cli_main
from taxjson.lib import checklist as cl
from taxjson.lib import project_layout as PL
from taxjson.lib.sum_lines import errors_line

_TOML = ('[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
         'source_currencies = []\nprovince = "ON"\n\n[accounts.margin]\ntype = "taxable"\n')
_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQA.TO 10 CAD 100.00 -1000.00 0\n"
           "BUYSELL 2025-03-06 10:00:00 ZZQA.TO -5 CAD 110.00 550.00 0\n")
_DRIFT = "check-filed reports drift against the lock"
_NOT_DRIFT = "check-filed could not check the lock (not drift): "


def _step(root: Path, rewrite=None):
    """The filed-lock step on `root`, its check-filed run in this process;
    `rewrite(out, err)` replaces the text the step is given."""
    def sub(argv, timeout=900):
        code, out, err = inproc(root, *argv)
        return (code, *rewrite(out, err)) if rewrite else (code, out, err)
    return cl.d_filed_lock(cl.Ctx(root=root, cfg=PL.read_config(root), year=2025,
                                  today=date(2026, 9, 23), run_sub=sub))


class TestEveryOutcomeIsRecordedAndRead(unittest.TestCase):

    def test_each_outcome_through_the_step(self):
        base = Path(private_dir(prefix="taxjson-filed-check-")) / "base"
        (base / "inputs" / "margin").mkdir(parents=True)
        (base / "taxjson.toml").write_text(_TOML, encoding="utf-8")
        (base / "inputs" / "margin" / "trades.tt").write_text(_TRADES, encoding="utf-8")
        for argv in (("run", "--no-input"), ("close-year", "--yes")):
            code, _out, err = inproc(base, *argv)
            self.assertEqual(code, 0, (argv, err[-2000:]))

        def copy(name: str) -> Path:
            to = base.parent / name
            shutil.copytree(base, to, symlinks=True)
            return to

        def edit_lock(root: Path, **change) -> None:
            lock = root / "filed" / "2025.json"
            doc = json.loads(lock.read_text(encoding="utf-8"))
            for k, v in change.items():
                if k == "realized":
                    doc["accounts"]["margin"][k] = v
                else:
                    doc[k] = v
            lock.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        clean = copy("clean")
        drift = copy("drift")
        edit_lock(drift, realized=60.0)                # filed 60.00, the books 50.00
        damaged = copy("damaged")
        edit_lock(damaged, year=2024)                  # a lock that names another year
        no_record = copy("no-record")                  # books of no recorded full run
        (no_record / "work" / ".inputs_fingerprint.json").unlink()
        one_account = copy("one-account")              # the pass across accounts not run
        code, _out, err = inproc(one_account, "run", "--account", "margin", "--no-input")
        self.assertEqual(code, 0, err[-2000:])
        legacy = copy("legacy")                        # the dispatcher's guard stops it
        (legacy / "yf_ticker.map").write_text("ZZQA.TO ZZQA.TO\n", encoding="utf-8")
        # (case, root, check-filed's exit, outcome, the step's status, its detail)
        cases = (
            ("ok", clean, 0, PL.FILED_CHECK_OK, "done", "locked; no drift"),
            ("drift", drift, 1, PL.FILED_CHECK_DRIFTED, "attention", _DRIFT),
            ("damaged lock", damaged, 1, PL.FILED_CHECK_UNCHECKED, "blocked",
             _NOT_DRIFT + "filed 2025 could not be checked: filed/2025.json says year 2024"),
            ("no record", no_record, 1, PL.FILED_CHECK_REFUSED, "blocked",
             _NOT_DRIFT + "no full `tjs run` recorded what the books in work/ were built"),
            ("--account run", one_account, 1, PL.FILED_CHECK_REFUSED, "blocked",
             _NOT_DRIFT + "the last `tjs run` did not finish a full run"),
            ("guard", legacy, 2, PL.FILED_CHECK_REFUSED, "blocked",
             _NOT_DRIFT + "this project still has yf_ticker.map"),
        )
        for name, root, code, outcome, status, detail in cases:
            with self.subTest(name):
                # check-filed's exit code is as before, and its record says how
                # it ended.
                got, _out, _err = inproc(root, "check-filed")
                self.assertEqual(got, code, _err[-2000:])
                self.assertEqual(PL.filed_check_end(root)[0], outcome)
                r = _step(root)
                self.assertEqual((r.status, r.detail[:len(detail)]), (status, detail), r.detail)
                # The text is not read: rewritten, the verdict is the same.
                for rewrite in (lambda o, e: ("", ""),
                                lambda o, e: ("filed 2025: OK\n", "tjs check-filed: error: x\n"),
                                lambda o, e: (e, o + "  !! filed 2025 DRIFTED vs 2025.json\n")):
                    again = _step(root, rewrite)
                    self.assertEqual((again.status, again.detail), (r.status, r.detail))
        # No drift from books that are not clean (a run-state problem
        # check-filed warns of and does not refuse): its text says "not
        # conclusive" at exit 0, as before; its record says so, and the step
        # needs attention, never done (the re-read of 2026-12-05, finding 3).
        # The state is a real one: the closed project's own summary with a
        # validation error in its diagnostics, which the run-clean step
        # counts (no part of check-filed is replaced).
        unclean = copy("unclean")
        summary = unclean / "reports" / "margin.sum"
        text = summary.read_text(encoding="utf-8")
        self.assertEqual(text.count(" transactions validated.\n"), 1, text[:2000])
        summary.write_text(text.replace(" transactions validated.\n", " transactions validated.\n"
                                        + errors_line(1, 1) + "\n"), encoding="utf-8")
        why = "the books are not clean (1 validation error(s) in reports/*.sum)"
        got = inproc(unclean, "check-filed")
        self.assertEqual(got[0], 0, got[2][-2000:])
        self.assertIn("- 1 validation error(s) in reports/*.sum", got[2])
        self.assertIn("an OK here is not conclusive until `tjs run` is clean.", got[1])
        self.assertEqual(PL.filed_check_end(unclean), (PL.FILED_CHECK_NOT_CONCLUSIVE, why))
        self.assertIs(PL.filed_check(unclean, 2025), False)    # the year's verdict kept
        with mock.patch.object(cli_file, "_record_end"):
            self.assertEqual(inproc(unclean, "check-filed"), got)    # the text and exit as before
        r = _step(unclean)
        self.assertEqual((r.status, r.detail), (
            "attention", f"check-filed found no drift, but not conclusively: {why} — fix them, "
                         f"then `tjs run`"))
        again = _step(unclean, lambda o, e: ("filed 2025: OK\n", ""))
        self.assertEqual((again.status, again.detail), (r.status, r.detail))
        # ...and on the clean copy the same check is an OK, done.
        self.assertEqual(PL.filed_check_end(clean)[0], PL.FILED_CHECK_OK)

        # A stop keeps the verdicts of the last check that judged the locks:
        # `tjs years` still shows the drift.
        (drift / "work" / ".inputs_fingerprint.json").unlink()
        self.assertEqual(inproc(drift, "check-filed")[0], 1)
        self.assertEqual(PL.filed_check_end(drift)[0], PL.FILED_CHECK_REFUSED)
        self.assertIs(PL.filed_check(drift, 2025), True)

        # A stop that carries no line (an exit code alone): the step names it.
        with mock.patch.object(cli_file, "_check_filed", side_effect=SystemExit(2)):
            r = _step(copy("bare-stop"))
        self.assertEqual((r.status, r.detail), ("blocked", _NOT_DRIFT + "it stopped with exit 2 "
                                                "— `tjs check-filed` says why"))

        # A failure before it judged a lock: UNCHECKED, with its line.
        failing = copy("failing")
        with mock.patch.object(cli_file, "_check_filed_years",
                               side_effect=RuntimeError("made-up failure")):
            with self.assertRaises(RuntimeError):
                inproc(failing, "check-filed")
        self.assertEqual(PL.filed_check_end(failing),
                         (PL.FILED_CHECK_UNCHECKED, "RuntimeError: made-up failure"))

        # No record written (an advisory write: a full disk): the exit code
        # alone, 1 being drift or a damaged lock, which only the text tells.
        drift_again = copy("drift-again")
        edit_lock(drift_again, realized=60.0)
        for root, status in ((clean, "done"), (drift_again, "attention"),
                             (damaged, "attention"), (legacy, "blocked")):
            with self.subTest("unwritten", root=root.name):
                with mock.patch.object(PL, "_write_filed_check"):
                    r = _step(root)
                self.assertEqual(r.status, status, r.detail)


def _files(folder: Path):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))


class TestWhereAStopIsKept(unittest.TestCase):
    """The dispatcher's guards and check-filed's own stops on a project that
    needs no run: the record is written only where check-filed may write, in
    the same words at every width; output and exit code are as with no
    recorder at all."""

    @staticmethod
    def _unrecorded(root: Path):
        """check-filed with no stop recorder around its guards."""
        with mock.patch.object(cli_main, "filed_check_stops",
                               lambda root, judged=None: contextlib.nullcontext({})):
            return inproc(root, "check-filed")

    def test_where_a_stop_is_kept(self):
        top = Path(private_dir(prefix="taxjson-filed-stop-"))
        # Projects of one made-up account, none run: `newer` needs a newer
        # taxjson.
        for name in ("linked", "newer", "open", "unrun", "legacy", "shut"):
            (top / name / "work").mkdir(parents=True)
            (top / name / "taxjson.toml").write_text(_TOML.replace(
                'province = "ON"\n', 'province = "ON"\nrequires_taxjson = ">=99.0.0"\n'
                if name == "newer" else 'province = "ON"\n'), encoding="utf-8")
        linked, newer, open_year, unrun, legacy, shut = (
            top / n for n in ("linked", "newer", "open", "unrun", "legacy", "shut"))

        # Nothing written, and what the command says is as with no recorder:
        # a work/ linked out of the project, a folder that is no project, a
        # project that needs a newer taxjson.
        outside = top / "outside"
        outside.mkdir()
        (linked / "work").rmdir()
        os.symlink(outside, linked / "work")
        notproj = top / "notproj"
        (notproj / "work").mkdir(parents=True)
        for name, root, where, code in (("linked work/", linked, outside, 2),
                                        ("no project", notproj, notproj / "work", 1),
                                        ("newer", newer, newer / "work", 2)):
            with self.subTest(name):
                before = self._unrecorded(root)
                self.assertEqual(before[0], code, before[2])
                self.assertEqual(inproc(root, "check-filed"), before)
                self.assertEqual(_files(where), [])

        # No lock to check: exit 0, as before, and the record says so.
        code, out, err = inproc(open_year, "check-filed")
        self.assertEqual((code, out, err), self._unrecorded(open_year))
        self.assertEqual(code, 0, err)
        self.assertIn("No filed/<year>.json snapshots", out)
        self.assertEqual(PL.filed_check_end(open_year),
                         (PL.FILED_CHECK_NO_LOCK, "no filed/<year>.json lock to check"))

        # A stop's line is its headline at every width: an exit 1 with its
        # details (books of no recorded full run), an exit 2 a guard's.
        (unrun / "filed").mkdir()
        (unrun / "filed" / "2025.json").write_text("{}\n", encoding="utf-8")
        (legacy / "yf_ticker.map").write_text("ZZQA.TO ZZQA.TO\n", encoding="utf-8")
        for root, code, head in (
                (unrun, 1, "no full `tjs run` recorded what the books in work/ were built "
                           "from (work/.inputs_fingerprint.json)"),
                (legacy, 2, "this project still has yf_ticker.map")):
            said = set()
            for width in ("0", "100"):
                with self.subTest(root.name, width=width):
                    got = inproc(root, "check-filed", env={"TAXJSON_WIDTH": width})
                    self.assertEqual(got[0], code, got[2])
                    outcome, why = PL.filed_check_end(root)
                    self.assertEqual(outcome, PL.FILED_CHECK_REFUSED)
                    self.assertTrue(why.startswith(head), why)
                    said.add(why)
            self.assertEqual(len(said), 1, said)

        # A record that cannot be written leaves the stop's own error.
        with mock.patch.object(PL, "record_filed_check_end",
                               side_effect=PermissionError(13, "Permission denied")):
            got = inproc(unrun, "check-filed")
        self.assertEqual(got[0], 1)
        self.assertIn("no full `tjs run` recorded", got[2])
        self.assertNotIn("Permission denied", got[2])
        # ... and a work/ that cannot be looked at is a write that failed.
        os.chmod(shut, 0o600)
        try:
            PL.record_filed_check_end(shut, PL.FILED_CHECK_REFUSED, "a stop")
        finally:
            os.chmod(shut, 0o700)
        self.assertEqual(_files(shut / "work"), [])


if __name__ == "__main__":
    unittest.main()
