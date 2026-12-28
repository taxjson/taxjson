"""The second reading of Questrade split rows changes no figure, line,
refusal, readiness verdict or exit code (tax-logic CA-XLIST-02; backlog
TJ-5947): it runs in the account's base merge on a copy of the rows, from
evidence the parse writes in a file of its own
(work/<account>_questrade_split_evidence.state), and writes its findings to
a file of their own (work/<account>_split_findings.state), never to the
books or their .diag. A fault of its own (an exception, an exit, a cut or
missing file) is one finding that the check did not run, and the books are
as before.

Each test runs a book twice: as it is, and with the merge's second reading
turned off (`_say_questrade_split_readings` a no-op, the base's merge), and compares
what the runs wrote: every work/ and reports/ file but the check's own
two, byte for byte, the .diag files with them.

Synthetic data only: made-up tickers and account ids, amounts under 1,000.
"""
import contextlib
import json
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_inproc import inproc, inproc_let_go
from _support.qt_split_readings import (FUND, MARK, US, books, buy, drop, journal, project,
                                        run_books, split, tt_buy, work_files, write)
from tax_rules import rule
from taxjson.lib.questrade_split_readings import TO_THE_STATEMENT
from taxjson.rules import ids as R

_START_TO = [tt_buy('2025-01-06', 'SYQ.TO', 100, 'CAD')]
_TJ5947 = [buy('2025-01-10', 'SYQ', US, 50, 'USD'),
           split('2025-04-01', 'SYQ', US, 100, 50, 'CAD'),
           split('2025-04-01', 'SYQ', US, 50, 25, 'USD')]
_TJ6260 = [buy('2025-06-10', 'SAMPLF.TO', FUND, 100, 'CAD', px=13),
           *journal('2025-09-02', 'SAMPLF', FUND, 100),
           split('2025-10-01', 'SAMPLF', FUND, 100, 100, 'USD')]
_TJ5948 = [buy('2025-06-10', 'SAMPLF.TO', FUND, 100, 'CAD', px=13),
           *journal('2025-09-02', 'SAMPLF', FUND, 55),
           split('2025-10-01', 'SAMPLF', FUND, 45, 22, 'CAD'),
           split('2025-10-01', 'SAMPLF', FUND, 55, 27, 'USD')]
_NO_SPLIT = [buy('2025-01-10', 'SYQ', US, 50, 'USD')]
_LISTED = [buy('2025-01-10', 'SYQ.TO', US, 100, 'CAD'),
           split('2025-04-01', 'SYQ.TO', US, 100, 100, 'CAD')]
_FAILED = "the Questrade split-row check did not run ({}); books as before (CA-XLIST-02)"
_OFF = "taxjson.bin.taxjson_merge2._say_questrade_split_readings"


def _readiness(summary: dict) -> dict:
    rd = dict(summary.get("readiness") or {})
    rd["advisories"] = [a for a in rd.get("advisories") or []
                        if a.get("kind") != "questrade-split-reading"]
    return rd


class _Own(Exception):
    """An error class of the kind taxjson's own are: straight from Exception."""


class _Twice(unittest.TestCase):
    def run_both(self, rows, tt=None, ticker_map="", **patches):
        """(the books with the second reading, the books without it, their
        work/ and reports/ files): the second run in a project made again at
        the first's path."""
        got = []
        root = None
        for off in (False, True):
            root = project(at=root)
            write(root, rows, tt=tt, ticker_map=ticker_map)
            if not off:
                self.addCleanup(drop, root)
            ctx = [mock.patch(_OFF, lambda *a, **k: None)] if off else []
            ctx += [] if off else [mock.patch(k, v) for k, v in patches.items()]
            for c in ctx:
                c.start()
            try:
                b = books(root)
            finally:
                for c in reversed(ctx):
                    c.stop()
            got.append((b, work_files(root)))
        (on, on_files), (off, off_files) = got
        return on, off, on_files, off_files

    def assert_same_books(self, on, off, on_files, off_files):
        self.assertEqual(on.rc, off.rc, on.console)
        self.assertEqual(sorted(on_files), sorted(off_files))
        for rel in on_files:
            self.assertEqual(on_files[rel], off_files[rel], rel)
        self.assertEqual(on.diag, off.diag)
        self.assertNotIn(MARK, on.diag)
        self.assertEqual(on.held, off.held)
        self.assertEqual(on.splits, off.splits)
        self.assertEqual(_readiness(on.summary), _readiness(off.summary))


@rule(R.CA_XLIST_02)
class TestTheBooksAreTheBases(_Twice):
    def test_every_file_is_the_one_the_run_without_the_reading_writes(self):
        for name, rows, tt in (("TJ-5947", _TJ5947, _START_TO), ("TJ-6260", _TJ6260, None),
                               ("TJ-5948", _TJ5948, None), ("no split", _NO_SPLIT, None)):
            with self.subTest(name):
                on, off, on_files, off_files = self.run_both(rows, tt)
                self.assert_same_books(on, off, on_files, off_files)
                self.assertEqual(off.readings(), [])
                self.assertEqual(bool(on.readings()), name != "no split")
                # The findings, in a file of their own: none, no file.
                self.assertEqual(on.findings_file, name != "no split")
                self.assertFalse(off.findings_file)

    def test_an_account_with_no_evidence_has_none_of_the_checks_files(self):
        # No split row in the account's export: no evidence file, no findings file, no
        # record of either, and the books' record names neither: work/ as the base writes
        # it (TJ-5947, TJ-6344).
        b = run_books(_NO_SPLIT, keep=True)
        self.addCleanup(drop, b.root)
        work = b.root / "work"
        names = [p.name for p in work.rglob("*")]
        self.assertEqual([n for n in names
                          if "split_evidence" in n or "split_findings" in n], [], names)
        rec = json.loads((work / ".deps" / "margin_base.json.json").read_text())
        self.assertEqual([k for k in rec["inputs"] if "split_" in k], [], rec["inputs"])
        self.assertIsNone(b.evidence)
        self.assertEqual(b.readings(), [])

    def test_the_findings_file_is_the_books_companion(self):
        # Written beside the base books, gone with them (tjs clean), and the merge's
        # constant is the reading module's.
        from taxjson.bin import taxjson_merge2
        from taxjson.lib import clean, questrade_split_readings
        from taxjson.pipeline import stage_table
        self.assertEqual(taxjson_merge2._FINDINGS_KIND, questrade_split_readings.FINDINGS_KIND)
        self.assertIn("{a}_split_findings.state", clean.ACCOUNT_WORK)
        for row, out in (("base", "margin_base.json"), ("merged", ".margin_merged.json")):
            with self.subTest(row=row):
                self.assertIn("margin_split_findings.state",
                              [p.name for p in stage_table.companions(row, Path("work") / out)])
        b = run_books(_TJ5947, tt=_START_TO, keep=True)
        self.addCleanup(drop, b.root)
        doc = json.loads((b.root / "work" / "margin_split_findings.state").read_text())
        self.assertEqual(doc["kind"], "split_findings")
        self.assertEqual([f["head"] for f in doc["findings"]], b.readings())

    def test_an_earlier_runs_findings_go_with_its_export(self):
        # The export gone from the account (a start file left): the run reads no split row,
        # and the findings an earlier run wrote are not said as this run's.
        b = run_books(_TJ5947, tt=_START_TO, keep=True)
        self.addCleanup(drop, b.root)
        self.assertTrue(b.findings_file)
        (b.root / "inputs" / "margin" / "questrade_2025.csv").unlink()
        again = books(b.root)
        self.assertEqual(again.held, {"SYQ.TO": 100})
        self.assertFalse(again.findings_file)
        self.assertEqual(again.readings(), [])
        self.assertNotIn("Split:", again.console)

    def test_no_row_of_the_books_carries_the_evidence(self):
        b = run_books(_TJ5947, tt=_START_TO, keep=True)
        self.addCleanup(drop, b.root)
        self.assertTrue(b.readings())
        for p in sorted((b.root / "work").glob("*.json")):
            self.assertNotIn('"listing_evidence"', p.read_text(errors="replace"), p.name)
        # (nor is it a field the parse's row drops: nothing says it)
        for p in sorted((b.root / "work").glob("*.diag")):
            self.assertNotIn("listing_evidence", p.read_text(errors="replace"), p.name)
        side = json.loads((b.root / "work" / "margin_questrade_split_evidence.state").read_text())
        self.assertEqual(side["kind"], "split_evidence")
        self.assertEqual([sorted(r) for r in side["rows"]],
                         [["evidence", "id", "source", "source_key"]] * 2)

    def test_the_parse_writes_the_same_rows_with_or_without_the_evidence(self):
        # The parse's own output, with the evidence written beside it and without
        # (no --split-evidence-out: the base's parse command).
        texts = []
        root = None
        for off in (False, True):
            root = project(at=root)
            write(root, _TJ5947, tt=_START_TO)
            if not off:
                self.addCleanup(drop, root)
            if off:
                with mock.patch("taxjson.pipeline.stages._split_evidence_path",
                                lambda out: None), \
                        mock.patch("taxjson.pipeline.stages._split_readings_args",
                                   lambda *a, **k: []):
                    books(root)
            else:
                books(root)
            texts.append({p.name: p.read_bytes() for p in (root / "work").glob("margin_questrade*")
                          if "split_evidence" not in p.name})
        self.assertEqual(texts[0], texts[1])
        self.assertIn("margin_questrade.json", texts[0])

    def test_only_the_base_merge_reads_the_split_rows_again(self):
        from taxjson.pipeline import stages
        seen = []
        real = stages.run_to_file

        def record(cmd, out, *a, **k):
            seen.append((list(map(str, cmd)), Path(out).name))
            return real(cmd, out, *a, **k)

        root = project()
        write(root, _TJ5947, tt=_START_TO)
        self.addCleanup(drop, root)
        with mock.patch.object(stages, "run_to_file", record):
            books(root)
        flagged = [out for cmd, out in seen if "--split-readings" in cmd]
        merges = [out for cmd, out in seen if any("merge" in c for c in cmd[:4])]
        self.assertEqual(flagged, ["margin_base.json"], merges)
        # the raw merge and the merge across accounts: the base's commands
        self.assertIn("margin_raw.json", merges)
        self.assertIn(".blend_base.json", merges)

    def test_a_strict_run_refuses_nothing_more(self):
        on, off, _a, _b = self.run_both(_TJ5947, _START_TO)
        self.assertTrue(on.readings())
        for b in (on, off):
            rc, _o, _e = inproc_let_go(b.root, "run", "--no-input", "--strict")
            self.assertEqual(rc, 0)


@rule(R.CA_XLIST_02)
class TestAFaultOfTheCheckChangesNothing(_Twice):
    def assert_did_not_run(self, on, off, on_files, off_files, exc, cause=None):
        self.assert_same_books(on, off, on_files, off_files)
        said = on.said("split-row check did not run")
        self.assertEqual(said[0], _FAILED.format(exc))
        self.assertEqual(said[1], "the books are booked as before; the cause:")
        if cause:
            self.assertIn(cause, said[2])
        self.assertEqual(len(on.readings()), 1)
        self.assertEqual(on.held, off.held)

    def test_the_reading_raises(self):
        self.assert_did_not_run(*self.run_both(
            _TJ5947, _START_TO, **{"taxjson.lib.questrade_split_readings.readings":
                                   mock.Mock(side_effect=RuntimeError("a made-up fault"))}),
            "RuntimeError", "a made-up fault")

    def test_the_reading_exits(self):
        self.assert_did_not_run(*self.run_both(
            _TJ5947, _START_TO, **{"taxjson.lib.questrade_split_readings.readings":
                                   mock.Mock(side_effect=SystemExit(3))}), "SystemExit")

    def test_the_evidence_file_cut_short(self):
        from taxjson.lib import listing_evidence as LE
        real = LE.sidecar_text
        self.assert_did_not_run(*self.run_both(
            _TJ5947, _START_TO, **{"taxjson.lib.listing_evidence.sidecar_text":
                                   lambda rows: real(rows)[:40]}), "ReadingError")

    def test_the_evidence_joins_no_split_row(self):
        from taxjson.lib import listing_evidence as LE
        real = LE.sidecar_text
        self.assert_did_not_run(*self.run_both(
            _TJ5947, _START_TO, **{"taxjson.lib.listing_evidence.sidecar_text": lambda rows: real(
                [{**r, "id": f"made-up-{r['id']}"} for r in rows])}), "ReadingError")

    def test_the_parsers_evidence_raises(self):
        on, off, on_files, off_files = self.run_both(
            _TJ5947, _START_TO, **{"taxjson.lib.brokerages.questrade.QuestradeBrokerage._evidence":
                                   mock.Mock(side_effect=KeyError("made-up"))})
        self.assert_did_not_run(on, off, on_files, off_files, "ReadingError")
        # The parse's own rows as before (the evidence is never in a row).
        self.assertEqual(on_files["work/margin_questrade.json"],
                         off_files["work/margin_questrade.json"])

    def _part_way(self, target):
        """`target` (a module attribute) as it is on its first call, raising an error class
        of taxjson's own kind (one deriving straight from Exception) on its second."""
        import importlib
        mod, _, name = target.rpartition(".")
        try:
            owner = importlib.import_module(mod)
        except ImportError:
            m, _, cls = mod.rpartition(".")
            owner = getattr(importlib.import_module(m), cls)
        real = getattr(owner, name)
        calls = []

        def once_then_own(*a, **k):
            calls.append(1)
            if len(calls) > 1:
                raise _Own("a made-up fault part-way through")
            return real(*a, **k)
        return once_then_own, calls

    def test_its_own_error_class_part_way_through_the_reading(self):
        for target in ("taxjson.lib.listing_placement._classify",
                       "taxjson.lib.questrade_split_readings._Ctx.units",
                       "taxjson.lib.questrade_split_readings._Ctx.pool_of"):
            with self.subTest(target=target):
                fn, calls = self._part_way(target)
                self.assert_did_not_run(*self.run_both(_TJ5947, _START_TO, **{target: fn}),
                                        "_Own", "a made-up fault part-way through")
                self.assertGreater(len(calls), 1)

    def test_its_own_error_class_in_writing_the_findings(self):
        self.assert_did_not_run(*self.run_both(
            _TJ5947, _START_TO, **{"taxjson.lib.questrade_split_readings.write_findings":
                                   mock.Mock(side_effect=_Own("a made-up fault"))}),
            "_Own", "a made-up fault")

    def test_its_own_error_class_part_way_through_the_parsers_evidence(self):
        for target in ("taxjson.lib.brokerages.questrade.QtAccountContext.line_names",
                       "taxjson.lib.listing_evidence.evidence_text"):
            with self.subTest(target=target):
                fn, calls = self._part_way(target)
                on, off, on_files, off_files = self.run_both(_TJ5947, _START_TO, **{target: fn})
                self.assert_did_not_run(on, off, on_files, off_files, "ReadingError")
                self.assertEqual(on_files["work/margin_questrade.json"],
                                 off_files["work/margin_questrade.json"])
                self.assertGreater(len(calls), 1)

    def test_rows_that_name_their_listing_are_read_and_change_nothing(self):
        # A split row that names its listing in its own currency writes its evidence as
        # every split row does, and the merge reads it (here: nothing to say): the books as
        # without the check (TJ-6344).
        on, off, on_files, off_files = self.run_both(_LISTED)
        self.assertEqual(on.evidence, 1)
        self.assertFalse(on.findings_file)
        self.assert_same_books(on, off, on_files, off_files)
        self.assertEqual(on.readings(), [])

    def test_an_earlier_runs_evidence_is_never_read_as_this_runs(self):
        # This run's parse writes no evidence: the file the earlier run left (whose rows
        # give a reading) is gone before the parse, never read as this run's; with none,
        # the merge reads nothing again.
        b = run_books(_TJ5947, tt=_START_TO, keep=True)
        self.addCleanup(drop, b.root)
        self.assertTrue((b.root / "work" / "margin_questrade_split_evidence.state").exists())
        self.assertEqual(len(b.readings()), 1)
        with mock.patch("taxjson.bin.taxjson_brokerage._write_split_evidence",
                        lambda *a, **k: None):
            again = books(b.root)
        self.assertEqual(again.held, b.held)
        self.assertFalse((b.root / "work" / "margin_questrade_split_evidence.state").exists())
        self.assertEqual(again.readings(), [])

    def test_the_books_record_names_the_evidence(self):
        # The account's merge reads the evidence: its record names the file, so the books
        # read as built from it (pipeline/freshness), as from every file a stage reads.
        b = run_books(_TJ5947, tt=_START_TO, keep=True)
        self.addCleanup(drop, b.root)
        rec = json.loads((b.root / "work" / ".deps" / "margin_base.json.json").read_text())
        self.assertTrue([k for k in rec["inputs"]
                         if k.endswith("margin_questrade_split_evidence.state")], rec["inputs"])

    def test_the_evidence_file_not_written(self):
        # The parse cannot write the evidence: no file, so the merge reads nothing again
        # (none of the check's files, as an account with no split row); the books as before.
        from taxjson.lib import cli_diag
        real = cli_diag.write_text_atomic

        def full(path, text, *a, **k):
            if Path(path).name.endswith("_split_evidence.state"):
                raise OSError("a made-up full disk")
            return real(path, text, *a, **k)

        on, off, on_files, off_files = self.run_both(
            _TJ5947, _START_TO, **{"taxjson.lib.cli_diag.write_text_atomic": full})
        self.assert_same_books(on, off, on_files, off_files)
        self.assertIsNone(on.evidence)
        self.assertFalse(on.findings_file)
        self.assertEqual(on.readings(), [])

    def test_the_findings_file_not_written(self):
        # The findings cannot be written: the merge leaves the one line that the check did
        # not run in its .diag (the books' rows and figures as before), and it is said.
        from taxjson.lib import cli_diag
        real = cli_diag.write_text_atomic

        def full(path, text, *a, **k):
            if Path(path).name.endswith("_split_findings.state"):
                raise OSError("a made-up full disk")
            return real(path, text, *a, **k)

        on, off, on_files, off_files = self.run_both(
            _TJ5947, _START_TO, **{"taxjson.lib.cli_diag.write_text_atomic": full})
        self.assertEqual(sorted(on_files), sorted(off_files))
        for rel in on_files:
            if rel == "work/margin_base.json.diag" or rel.endswith(".sum"):
                # (the line, and the .sum's copy of the .diag's warnings)
                self.assertEqual([ln for ln in on_files[rel].decode().splitlines()
                                  if "split-row check" not in ln and not ln.startswith("  ")],
                                 [ln for ln in off_files[rel].decode().splitlines()
                                  if not ln.startswith("  ")], rel)
            else:
                self.assertEqual(on_files[rel], off_files[rel], rel)
        self.assertEqual(on.held, off.held)
        self.assertFalse(on.findings_file)
        mine = [ln for ln in on.diag.splitlines() if ln.startswith(MARK)]
        self.assertEqual(len(mine), 1, on.diag)
        self.assertIn("did not run (OSError)", mine[0])
        self.assertEqual([ln for ln in on.diag.splitlines() if not ln.startswith((MARK, "  "))],
                         [ln for ln in off.diag.splitlines() if not ln.startswith("  ")])
        self.assertEqual(on.diag.count("\n") - off.diag.count("\n"), 2)
        self.assertIn("  the findings could not be written: OSError\n", on.diag)
        self.assertNotIn("a made-up full disk", on.diag)
        self.assertIn("split-row check did not run", on.console)


@rule(R.CA_XLIST_02)
class TestTheSearchesStopAtTheirCaps(unittest.TestCase):
    # The caps (listing_placement _CAP_POOLS, _CAP_HAND) set to the book's own size: TJ-5947's
    # CAD row tries its count on one line (SYQ.TO; SYQ.US is named), the hand line 9 days
    # before is one; one less is a book over the cap.

    def test_a_book_at_the_lines_cap_and_one_over_it(self):
        from taxjson.lib import listing_placement as LP
        with mock.patch.object(LP, "_CAP_POOLS", 1):
            at = run_books(_TJ5947, tt=_START_TO)
        self.assertEqual(at.readings(),
                         ["2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 (CA-XLIST-02)"])
        with mock.patch.object(LP, "_CAP_POOLS", 0):
            over = run_books(_TJ5947, tt=_START_TO)
        self.assertEqual(over.held, at.held)
        self.assertEqual(over.readings(), [
            "2025-04-01: booked SYQ.US 75; which lines of SYQ split is not told (CA-XLIST-02)"])

    def test_a_book_at_the_hand_lines_cap_and_one_over_it(self):
        from taxjson.lib import listing_placement as LP
        rows = [buy('2025-01-10', 'WVX.TO', 'WVX MINES LTD', 130, 'CAD'),
                split('2025-04-01', 'WVX', 'WVX MINES LTD', 130, 260, 'CAD')]
        tt = ['SPLIT 2025-03-23 00:00:00 WVX.TO WVX.TO 3']
        with mock.patch.object(LP, "_CAP_HAND", 1):
            at = run_books(rows, tt=tt)
        self.assertEqual(at.readings(),
                         ["2025-04-01: booked WVX.TO 1170; could be WVX.TO 390 (CA-XLIST-02)"])
        with mock.patch.object(LP, "_CAP_HAND", 0):
            over = run_books(rows, tt=tt)
        self.assertEqual(over.held, at.held)
        self.assertEqual(over.readings(), [
            "2025-04-01: booked WVX.TO 1170; which lines of WVX split is not told (CA-XLIST-02)"])


@rule(R.CA_XLIST_02)
class TestWhereTheWarningIsSaid(unittest.TestCase):
    def test_tjs_sum_and_the_json_advisory(self):
        b = run_books(_TJ5947, tt=_START_TO, keep=True)
        self.addCleanup(drop, b.root)
        advisory = [a for a in b.summary["readiness"]["advisories"]
                    if a["kind"] == "questrade-split-reading"]
        self.assertEqual(advisory, [{
            "kind": "questrade-split-reading",
            "detail": "margin: 2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 (CA-XLIST-02)",
            "fix": ("Check the broker's statement for the units on each line after the split; "
                    "tjs run --details shows both readings, the rows and the reason. No line is "
                    "offered for it: the books are booked as before.")}])
        rc, out, err = inproc(b.root, "sum", env={"TAXJSON_WIDTH": "120"})
        self.assertEqual(rc, 0, err)
        act = [ln for ln in (out + err).splitlines() if "split to check" in ln]
        self.assertEqual(act, ["! 1 split to check against the broker's statement — "
                               "tjs sum --details"])
        self.assertLessEqual(len(act[0]), 100)
        rc, out, err = inproc(b.root, "sum", "--details")
        self.assertIn("tjs sum: warning: 1 split to check against the broker's statement\n"
                      "  margin: 2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 "
                      "(CA-XLIST-02)\n"
                      "  Both readings, the rows and the reason of each: tjs run --details.", err)
        rc, out, _e = inproc(b.root, "form-export", "--json")
        doc = json.loads(out)
        self.assertIn("questrade-split-reading",
                      [a["kind"] for a in doc["readiness"]["advisories"]])

    def test_the_run_says_it_in_its_closing_block_and_with_details_at_its_end(self):
        # The headline once, in the closing block; with --details, the finding again at the
        # run's end with its detail (the rows, the reason, the statement), never a line to
        # write.
        head = "2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 (CA-XLIST-02)"
        b = run_books(_TJ5947, tt=_START_TO, keep=True)
        self.addCleanup(drop, b.root)
        self.assertEqual(b.console.count(head), 1, b.console)
        self.assertIn(f"Warning: [margin] Split: {head}", b.console)
        self.assertNotIn("Booked, as before:", b.console)
        self.assertNotIn(TO_THE_STATEMENT, b.console)
        d = books(b.root, "--details")
        self.assertEqual(d.console.count(head), 2, d.console)
        # (one label order: the closing block's, `[margin] Split: `)
        self.assertEqual(d.console.count(f"[margin] Split: {head}"), 2, d.console)
        self.assertIn("Booked, as before: SYQ.TO 100 after the split.", d.console)
        self.assertIn(TO_THE_STATEMENT, d.console)
        self.assertNotIn("EXTRACT", d.console)


    def test_with_details_the_finding_comes_after_the_bases_notes(self):
        # A second taxable account holding the line: the base's note on it, then, last, the
        # finding with its detail; the base's lines in the base's order.
        from _support.qt_split_readings import A2, sell
        root = project(accounts={"margin": "taxable", "third": "taxable"})
        self.addCleanup(drop, root)
        write(root, _TJ5947, tt=_START_TO)
        write(root, [buy('2025-02-03', 'SYQ.TO', US, 40, 'CAD', acct=A2),
                     sell('2025-09-05', 'SYQ.TO', US, 10, 'CAD', acct=A2, px=9)], account="third")
        rc, _out, err = inproc_let_go(root, "run", "--no-input", "--details")
        self.assertEqual(rc, 0, err)
        note = err.find("traded in more than one TAXABLE account")
        mine = err.find("[margin] Split: 2025-04-01: booked SYQ.TO")
        self.assertGreater(note, 0, err)
        self.assertGreater(mine, note, err)

    def test_a_sheltered_accounts_finding_is_not_in_the_closing_block(self):
        # As in `tjs sum` and the JSON advisory: the taxable accounts' findings only; the
        # sheltered account's is in `tjs run --details`.
        root = project(accounts={"margin": "taxable", "tfsa": "sheltered"})
        self.addCleanup(drop, root)
        write(root, _TJ5947, tt=_START_TO, account="tfsa")
        write(root, [buy('2025-02-03', 'QZK.TO', 'QZK INC', 40, 'CAD')])
        b = books(root, account="tfsa")
        self.assertTrue(b.findings_file)
        self.assertNotIn("Split:", b.console)
        self.assertNotIn("questrade-split-reading",
                         [a["kind"] for a in (b.summary.get("readiness") or {})
                          .get("advisories") or []])
        d = books(root, "--details", account="tfsa")
        self.assertIn("[tfsa] Split: 2025-04-01: booked SYQ.TO 100", d.console)


_VBN, _ZRT, _PLQ = 'VBN US DOLLAR FUND', 'ZRT BANK OF SOMEWHERE', 'PLQ ENERGY INC'
_A3 = '99900099'


def _two_accounts_and_another_broker():
    """Two taxable accounts, another broker's export beside one: the base's
    closing block is a Warning and two Info lines; the check says one
    split."""
    from _support.qt_split_readings import qt, sell, webull
    cash = [sell('2025-01-18', 'VBN', _VBN, 10, 'USD', px=14),
            split('2025-04-01', 'VBN', _VBN, 10, -2.5, 'USD'),
            buy('2025-06-14', 'VBN', _VBN, 5, 'USD', px=21),
            qt('2025-06-23', 'DIV', 'VBN', f'{_VBN} CASH DIV ON 10 SHS', '0', '12.34', 'USD',
               'Dividends')]
    own = [buy('2025-01-23', 'PLQ', _PLQ, 10, 'USD', acct=_A3),
           buy('2025-02-04', 'ZRT.TO', _ZRT, 130, 'CAD', acct=_A3),
           buy('2025-02-06', 'ZRT', _ZRT, 20, 'USD', px=21, acct=_A3),
           buy('2025-02-09', 'VBN.TO', _VBN, 200, 'CAD', px=21, acct=_A3),
           buy('2025-02-11', 'VBN', _VBN, 25, 'USD', px=21, acct=_A3),
           split('2025-04-01', 'ZRT', _ZRT, 130, -117, 'CAD', acct=_A3),
           split('2025-04-01', 'ZRT', _ZRT, 20, -18, 'USD', acct=_A3),
           split('2025-05-31', 'PLQ', _PLQ, 10, -5, 'USD', acct=_A3),
           sell('2025-06-24', 'PLQ', _PLQ, 5, 'USD', px=30, acct=_A3),
           sell('2025-07-20', 'ZRT.TO', _ZRT, 65, 'CAD', px=11, acct=_A3),
           split('2025-10-18', 'VBN', _VBN, 200, 100, 'CAD', acct=_A3),
           sell('2025-10-19', 'VBN', _VBN, 5, 'USD', px=11, acct=_A3),
           split('2025-12-18', 'VBN', _VBN, 20, 10, 'USD', acct=_A3)]
    wb = webull([('USD', '15-01-2025', 'BUY', 'VBN', _VBN, 30, 10.0),
                 ('USD', '20-08-2025', 'SELL', 'VBN', _VBN, 10, 12.0)])
    return {"cash-2": (cash, None, None), "qt": (own, None, wb)}


def _four_splits_and_a_short():
    """One account: four securities in TJ-5947's shape (four findings), a
    fifth sold short of its purchases, no holdings file."""
    from _support.qt_split_readings import sell
    rows, tt = [], []
    for i, root in enumerate(['SYQ', 'WVX', 'PLQ', 'JXW']):
        tt.append(tt_buy('2025-01-06', f'{root}.TO', 100, 'CAD'))
        rows += [buy('2025-01-10', root, f'{root} CORP', 50, 'USD'),
                 split(f'2025-04-0{i + 1}', root, f'{root} CORP', 100, 50, 'CAD'),
                 split(f'2025-04-0{i + 1}', root, f'{root} CORP', 50, 25, 'USD')]
    rows += [buy('2025-02-03', 'ZRT.TO', _ZRT, 100, 'CAD'),
             sell('2025-06-12', 'ZRT.TO', _ZRT, 120, 'CAD', px=9)]
    return {"margin": (sorted(rows), tt, None)}


def _closing(text):
    """The closing block's messages, each on one line (unwrapped), the
    heading first."""
    import re
    i = text.find("==> Before you trust")
    if i < 0:
        return []
    block = text[i:].split("\nInfo: Then ")[0]
    return [" ".join(m.split()) for m in re.split(r"\n(?=(?:Warning|Info): )", block)]


@rule(R.CA_XLIST_02)
class TestTheClosingBlockKeepsEveryBaseLine(unittest.TestCase):
    """The closing block's one-line list (lib/first_run `_checks_fit`,
    `_split_fit`): the check's lines never fold, change or reorder a base
    line, at a terminal's widths: after the base's and the other checks'
    lines, its headlines where each is one line at the width and they fit,
    else one line counting them, else none."""

    def _blocks(self, book):
        got = {}
        root = None
        for off in (False, True):
            root = project(at=root, accounts={a: "taxable" for a in book})
            for a, (rows, tt, wb) in book.items():
                write(root, rows, tt=tt, account=a)
                if wb:
                    (root / "inputs" / a / "webull.csv").write_text(wb)
            if not off:
                self.addCleanup(drop, root)
            with contextlib.ExitStack() as st:
                if off:
                    st.enter_context(mock.patch(_OFF, lambda *a, **k: None))
                for w in (80, 117, 160):
                    rc, out, err = inproc_let_go(root, "run", "--no-input",
                                                 env={"TAXJSON_WIDTH": str(w)})
                    got[off, w] = _closing(out + err)
        return got

    def assert_kept(self, got, want, at80=None):
        for w in (80, 117, 160):
            with self.subTest(width=w):
                on, off = got[False, w], got[True, w]
                self.assertTrue(off, "the base prints a closing block")
                self.assertEqual([m for m in on if "] Split: " not in m], off)
                mine = at80 if w == 80 and at80 is not None else want
                self.assertEqual([m for m in on if "] Split: " in m], mine)
                # after the base's lines
                self.assertEqual(on[len(on) - len(mine):], mine)

    def test_a_headline_beside_the_bases_lines(self):
        # (at 80 columns the base's own lines wrap and leave no line free: none)
        self.assert_kept(self._blocks(_two_accounts_and_another_broker()), [
            "Warning: [qt] Split: 2025-04-01: booked ZRT.TO 130; could be ZRT.TO 13 "
            "(CA-XLIST-02)"], [])

    def test_the_heading_names_the_bases_step(self):
        # The base's block is the holdings line alone (step 6, against the broker); the
        # check's line is to check against the broker's statement too: the heading stays.
        got = self._blocks({"margin": (_TJ5947, _START_TO, None)})
        self.assert_kept(got, [
            "Warning: [margin] Split: 2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 "
            "(CA-XLIST-02)"], ["Warning: [margin] Split: 1 split to check — `tjs run --details`"])
        self.assertIn("step 6", got[False, 117][0])

    def test_four_headlines_counted_in_one_line(self):
        self.assert_kept(self._blocks(_four_splits_and_a_short()), [
            "Warning: [margin] Split: 4 splits to check — `tjs run --details`"])

    def test_the_lines_the_check_may_add(self):
        """`_checks_fit` with the check's findings alone: in the lines the
        base leaves (`used`: the text lines of the base's entries and the
        closing line), its headlines where each is one line at the width and
        they fit; else one line counting them, its accounts named while they
        fit, else counted, then the command goes; else none."""
        from taxjson.lib import first_run as FR
        one = [("margin", "split: 2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 "
                          "(CA-XLIST-02)")]
        two = one + [("joint", "split: 2025-05-01: booked ZRT.TO 50; could be ZRT.TO 100 "
                               "(CA-XLIST-02)")]
        heads = [("Warning", f"[{a}] S{t[1:]}") for a, t in two]
        count = ("Warning", "[margin, joint] Split: 2 splits to check — `tjs run --details`")
        self.assertEqual(FR._checks_fit(1, [], [], splits=two), heads)
        self.assertEqual(FR._checks_fit(4, [], [], splits=two), heads)
        self.assertEqual(FR._checks_fit(5, [], [], splits=two), [count])
        self.assertEqual(FR._checks_fit(6, [], [], splits=two), [])
        self.assertEqual(FR._checks_fit(7, [], [], splits=two), [])
        self.assertEqual(FR._checks_fit(1, [], [], splits=[]), [])
        self.assertEqual(FR._checks_fit(1, [], [], 117, splits=one), heads[:1])
        self.assertEqual(FR._checks_fit(1, [], [], 80, splits=one), [
            ("Warning", "[margin] Split: 1 split to check — `tjs run --details`")])
        self.assertEqual(FR._checks_fit(5, [], [], 60, splits=two), [
            ("Warning", "[margin, joint] Split: 2 splits to check")])
        long = [(f"a-taxable-account-with-a-long-name-{i}", t) for i, (_a, t) in enumerate(two, 1)]
        self.assertEqual(FR._checks_fit(5, [], [], 80, splits=long), [
            ("Warning", "[2 accounts] Split: 2 splits to check — `tjs run --details`")])
        self.assertEqual(FR._checks_fit(5, [], [], 40, splits=two), [
            ("Warning", "Split: 2 splits to check")])
        self.assertEqual(FR._checks_fit(5, [], [], 30, splits=two), [])

    # The other two checks' lines beside these (made-up): the call series check's
    # two losses (engine/ca/call_reading, TJ-6246) and the assignment check's two
    # underlyings (engine/ca/assign_check, TJ-3223).
    CALLS = ("call series: 0 units denied as booked, 100 read the other way: "
             "ZZR.TO loss of 2025-02-10 (margin).",
             "call series: 0 units denied as booked, 100 read the other way: "
             "ZZR.TO loss of 2025-02-11 (cash).")
    ASSIGN = ("assignment delivery: QXZ.TO in margin: 2025 gains 80.00 booked, 70.00 the other "
              "way. The rows are made up.",
              "assignment delivery: QZQ.TO in margin: 2025 gains 60.00 booked, 50.00 the other "
              "way. The rows are made up.")
    SPLITS = (("margin", "split: 2025-04-01: booked SYQ.TO 100; could be SYQ.TO 150 (CA-XLIST-02)"),
              ("joint", "split: 2025-05-01: booked ZRT.TO 50; could be ZRT.TO 100 (CA-XLIST-02)"))

    def test_the_three_checks_in_the_room_the_base_leaves(self):
        """With the call series' and the assignment check's lines, base
        lines (Warnings, which never fold) leaving 0 to 4 of the block's
        slots, at 80, 117 and 160 columns: the base's lines as without the
        checks; the checks' after them, before the closing line, the call
        series' first, then the assignment check's, then this check's in
        what is left; each one line at the width; the block within its six
        lines (lib/first_run `_checks_fit`)."""
        from taxjson.lib import first_run as FR
        order = ("call", "assign", "split")
        marks = ("] Call series: ", "Warning: Assignment delivery: ", "] Split: ")

        def kind(b):
            return next((k for k, m in zip(order, marks) if m in b[0]), None)

        def docs(free, n):
            base = [{"account": "m", "text": f"made-up topic {i}: a parser's warning"}
                    for i in range(5 - free)]
            ws = (base + [{"account": a, "text": t} for a, t in zip(("margin", "cash"), self.CALLS)]
                  + [{"account": "margin", "text": t} for t in self.ASSIGN]
                  + [{"account": a, "text": t} for a, t in self.SPLITS[:n]])
            return {"year": 2025, "parser_warnings": ws}, {"year": 2025, "parser_warnings": base}
        for w in (80, 117, 160):
            for free in range(5):
                for n in (1, 2):
                    with self.subTest(width=w, free=free, splits=n):
                        said, base = (FR.render_blocks(d, concise=True, width_=w, details_hint=True)
                                      for d in docs(free, n))
                        checks = [b for b in said if kind(b)]
                        self.assertEqual([b for b in said if not kind(b)], base)
                        self.assertEqual(said[len(base) - 1:-1], checks)
                        for b in checks:
                            self.assertEqual(len(b), 1, b)
                            self.assertLessEqual(len(b[0]), w, b)
                        # (the base's own block may pass the cap: then nothing is added)
                        self.assertLessEqual(sum(map(len, said[1:])),
                                             max(FR.CONCISE_BUDGET, sum(map(len, base[1:]))))
                        if checks:
                            self.assertLessEqual(sum(map(len, said[1:])), FR.CONCISE_BUDGET)
                        # the text lines free (the closing line takes two at 80)
                        lines = max(free - (len(base[-1]) - 1), 0)
                        c = min(lines, 1)
                        a = 2 if lines - c >= 2 else min(lines - c, 1)
                        left = lines - c - a
                        # (this check's headlines are one line at 117 and 160, not at 80)
                        sp = n if w > 100 and left >= n else min(left, 1)
                        self.assertEqual([kind(b) for b in checks],
                                         ["call"] * c + ["assign"] * a + ["split"] * sp)
                        if sp and w == 80:
                            self.assertEqual(checks[-1], [
                                f"Warning: [{', '.join(x for x, _t in self.SPLITS[:n])}] Split: "
                                f"{n} split{'s' if n > 1 else ''} to check — `tjs run --details`"])


@rule(R.CA_XLIST_02)
class TestNoBaseReaderTakesItsText(unittest.TestCase):
    """A base .diag reader (tjs ticker-map --suggest, the checklist's
    ticker.map step: lib/ticker_map_suggest `from_diag`) takes nothing of
    what the check says, of any shape, in a .diag or out of it."""

    def _texts(self):
        out = []
        two = run_books(_TJ5947, tt=_START_TO)
        cannot = run_books([buy('2025-01-10', 'SYQ', US, 50, 'USD'),
                            split('2025-04-01', 'SYQ', US, 70, 35, 'CAD')], tt=_START_TO)
        F = 'WVX INCOME FUND'
        count = run_books([split('2025-04-01', 'WVX', F, 30, 60, 'USD'),
                           split('2025-04-10', 'WVX', F, 60, 120, 'CAD'),
                           *journal('2025-07-15', 'WVX', F, 180)],
                          tt=[tt_buy('2024-11-06', 'WVX.TO', 60, 'CAD'),
                              tt_buy('2024-11-06', 'WVX.U.TO', 30, 'USD')])
        with mock.patch("taxjson.lib.questrade_split_readings.readings",
                        mock.Mock(side_effect=RuntimeError("a made-up fault"))):
            failed = run_books(_TJ5947, tt=_START_TO)
        for name, b, want in (("two", two, "; could be "), ("cannot", cannot, " is not told"),
                              ("count", count, " split stated on "),
                              ("did not run", failed, " did not run ")):
            with self.subTest(name):
                said = [ln for h in b.readings() if want in h for ln in b.said(h)]
                self.assertTrue(said, b.readings())
                out.append((name, said))
        return out

    def test_from_diag_takes_nothing_of_any_shape(self):
        from taxjson.lib import ticker_map_suggest as TMS
        from taxjson.lib.out import END_OF_RUN_MARK
        from taxjson.lib.stage_msg import SPLIT_READING
        texts = self._texts()
        # Each finding as the merge's .diag holds one it could not write (its marked
        # headline, the detail indented), bare, and every line marked for the run's end.
        forms = {
            "marked": [SPLIT_READING + said[0] + "".join("\n  " + ln for ln in said[1:])
                       for _n, said in texts],
            "bare": [ln for _n, said in texts for ln in said],
            "end of run": [END_OF_RUN_MARK + ln for _n, said in texts for ln in said],
        }
        for form, lines in forms.items():
            with self.subTest(form=form):
                d = Path(self.enterContext(_tmpdir()))
                (d / "margin_base.json.diag").write_text("\n".join(lines) + "\n")
                got = TMS.from_diag(d / "margin_base.json.diag", "work/margin_base.json.diag")
                self.assertEqual(got, [])
                self.assertNotIn(END_OF_RUN_MARK.strip(), repr(got))

    def test_the_fallback_line_carries_no_text_of_a_fault(self):
        # The findings file cannot be written: the .diag line names the exceptions' classes
        # only, never a cause's or a path's text, so a hostile one gives a .diag reader
        # nothing to take (TJ-5947).
        import argparse
        import io

        from taxjson.bin import taxjson_merge2 as M
        from taxjson.lib import cli_diag
        from taxjson.lib import questrade_split_readings as SR
        from taxjson.lib import ticker_map_suggest as TMS
        hostile = ["a made-up fault", "cannot read `GLOBAL SYQ.US SYQ.TO`",
                   "add to ticker.map: GLOBAL SYQ.US SYQ.TO", "GLOBAL SYQ.US SYQ.TO",
                   "EXTRACT SYQ CORP STK SPLIT ON 100 SHS | CAD | SYQ.TO",
                   "add to a .tt file of this account: RENAME 2025-04-01 SYQ.TO SYQX.TO",
                   "x\n  TOBASE SYQ.US SYQ.TO\n", "`DELETE SYQ.US`", "`DISTINCT SYQ.US SYQ.TO`"]
        d = Path(self.enterContext(_tmpdir()))
        args = argparse.Namespace(split_readings=[str(d / "margin_questrade_split_evidence.state")],
                                  split_findings=str(d / "margin_split_findings.state"),
                                  country="canada", map_file=None, target_currency="CAD")
        for text in hostile:
            for where in ("the cause", "the write"):
                with self.subTest(text=text, where=where):
                    fault = SR.ReadingError(text) if where == "the cause" else RuntimeError("plain")
                    full = OSError("plain" if where == "the cause" else text)
                    err = io.StringIO()
                    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err), \
                            mock.patch.object(SR, "read_sidecars", mock.Mock(side_effect=fault)), \
                            mock.patch.object(cli_diag, "write_text_atomic",
                                              mock.Mock(side_effect=full)):
                        M._say_questrade_split_readings(args, [], [], [])
                    got = err.getvalue()
                    self.assertEqual(got.count("\n"), 2, got)
                    self.assertTrue(got.endswith("  the findings could not be written: OSError\n"),
                                    got)
                    self.assertNotIn("SYQ", got)
                    (d / "margin_base.json.diag").write_text(got)
                    self.assertEqual(TMS.from_diag(d / "margin_base.json.diag",
                                                   "work/margin_base.json.diag"), [])

    def test_the_checklist_and_suggest_take_nothing_of_a_run_that_says_it(self):
        b = run_books(_TJ5947, tt=_START_TO, keep=True)
        self.addCleanup(drop, b.root)
        self.assertTrue(b.readings())
        rc, out, err = inproc(b.root, "ticker-map", "--suggest", "--all")
        self.assertNotIn("SYQ CORP STK SPLIT", out + err)
        self.assertNotIn("[end of run]", out + err)
        rc, out, err = inproc(b.root, "ticker-map", "--suggest", "--write")
        self.assertEqual((b.root / "ticker.map").read_text(), "")


def _tmpdir():
    import contextlib
    import shutil

    from _tmpfiles import private_dir

    @contextlib.contextmanager
    def made():
        d = private_dir("qt-split-diag-")
        try:
            yield d
        finally:
            shutil.rmtree(d, ignore_errors=True)
    return made()


if __name__ == "__main__":
    unittest.main()
