"""Workflow audit 2026-10-22, items 1, 6, 11 and 16: a filed year closed
with its inputs frozen (close-year copied the shared exports and
tobase.map into its own folder).

- 1: `years` / `years --diff` / `align` leave a frozen year's
  inputs_dir and tobase_map out (align re-pointed the filed year at the
  shared exports); a filed year that names them again is told to delete
  the lines, never sent to `migrate`, and migrate keeps its copy.
- 6: `years --details` calls the frozen tobase.map the year's own, with
  no `migrate` hint (as the default view does).
- 11: a closed US year does not report the set of locked years as a
  frozen input that changed.
- 16: a file saved into the shared exports names the frozen filed years
  it does not reach; the docs say what the freeze does.

Synthetic data only.

Formerly: test_fix_audit_1022_a
"""
import io
import contextlib
import json
import sys
import unittest
from pathlib import Path
import _paths

sys.path.insert(0, str(_paths.TESTS))

from _support.years_multi_projects import multi, run_ok, single, tjs  # noqa: E402

REPO = _paths.REPO
_SHARED = 'inputs_dir = "../inputs"\ntobase_map = "../tobase.map"\n'


def _closed_2024():
    """A Canadian project of two year folders sharing inputs/ and
    tobase.map, 2024 closed (frozen), 2025 open."""
    top = multi("canada", years=(2024, 2025))
    (top / "tobase.map").write_text("# synthetic shared tobase.map\n")
    for y in (2024, 2025):
        p = top / str(y) / "taxjson.toml"
        p.write_text(p.read_text().replace(
            'inputs_dir = "../inputs"\n', _SHARED, 1))
    y24 = top / "2024"
    r = tjs("-C", str(y24), "run", "--no-input")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    r = tjs("-C", str(y24), "close-year", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (y24 / "tobase.map").is_file()
    assert "# inputs_dir" in (y24 / "taxjson.toml").read_text()
    return top


def _settings(folder: Path) -> dict:
    import tomllib
    return tomllib.loads((folder / "taxjson.toml").read_text()).get(
        "settings") or {}


class TestFrozenYearSettingsApart(unittest.TestCase):
    """Item 1 (and 6)."""

    @classmethod
    def setUpClass(cls):
        cls.top = _closed_2024()

    def test_years_and_diff_leave_the_frozen_keys_out(self):
        doc = json.loads(tjs("years", "--json", cwd=self.top).stdout)
        y = {r["year"]: r for r in doc["years"]}
        self.assertEqual(y[2024]["differs_from_newest"]["keys"], 0, y[2024])
        r = tjs("years", "--diff", "2024", "2025", cwd=self.top)
        self.assertNotIn("inputs_dir", r.stdout + r.stderr)
        self.assertNotIn("tobase_map", r.stdout + r.stderr)

    def test_years_details_says_frozen_copy(self):
        r = tjs("years", "--details", cwd=self.top)
        out = r.stdout + r.stderr
        self.assertIn("frozen copy of its own in 2024", out)
        self.assertNotIn("migrate", out)

    def test_align_never_rewrites_the_frozen_keys(self):
        import shutil
        top = self.top.parent / "align"
        shutil.copytree(self.top, top)
        r = tjs("-C", str(top / "2024"), "align", "--from", "2025",
                "--write", "--all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = _settings(top / "2024")
        self.assertNotIn("inputs_dir", st)
        self.assertNotIn("tobase_map", st)
        # Nor the other way: the open year keeps reading the shared ones.
        r = tjs("-C", str(top / "2025"), "align", "--from", "2024",
                "--write", "--all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = _settings(top / "2025")
        self.assertEqual(st.get("inputs_dir"), "../inputs")
        self.assertEqual(st.get("tobase_map"), "../tobase.map")


class TestFrozenYearPointedBack(unittest.TestCase):
    """Item 1: a filed year whose taxjson.toml names the shared folders
    again (an older align wrote them) is told to delete the lines."""

    def setUp(self):
        self.top = _closed_2024()
        self.y24 = self.top / "2024"
        p = self.y24 / "taxjson.toml"
        p.write_text(p.read_text().replace("[settings]\n",
                                           "[settings]\n" + _SHARED, 1))

    def test_run_names_the_lines_not_migrate(self):
        r = tjs("-C", str(self.y24), "run", "--no-input")
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn("two tobase.map files", out)
        self.assertIn("close-year froze", out)
        self.assertNotIn("tjs migrate", out)

    def test_migrate_keeps_the_frozen_copy(self):
        tjs("migrate", cwd=self.top)
        self.assertTrue((self.y24 / "tobase.map").is_file())
        self.assertFalse((self.y24 / "tobase.map.bak").exists())

    def test_drift_check_names_the_settings(self):
        # As an older migrate left it: the frozen tobase.map removed.
        (self.y24 / "tobase.map").rename(self.y24 / "tobase.map.bak")
        r = tjs("-C", str(self.y24), "check-filed")
        out = r.stdout + r.stderr
        self.assertIn("was closed with its inputs frozen, but taxjson.toml "
                      "names the shared inputs_dir (../inputs) and "
                      "tobase_map (../tobase.map) again", out)
        self.assertNotIn("restore them from your records", out)


class TestUsLockedYearsNotAFrozenInput(unittest.TestCase):
    """Item 11."""

    def test_closed_us_year_reports_no_frozen_change(self):
        root = single("usa", 2024)
        run_ok(self, root)
        r = tjs("-C", str(root), "close-year", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lock = json.loads((root / "filed" / "2024.json").read_text())
        from taxjson.lib.checklist import LOCKED_YEARS_KEY
        self.assertNotIn(LOCKED_YEARS_KEY, lock["frozen"]["inputs"])
        r = run_ok(self, root)
        self.assertNotIn("frozen input(s) changed", r.stdout + r.stderr)
        r = tjs("-C", str(root), "check-filed")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("frozen input(s) changed", r.stdout + r.stderr)
        r = tjs("-C", str(root), "compare", "filed")
        self.assertNotIn("locked years", r.stdout + r.stderr)

    def test_a_lock_written_before_the_fix_is_read_the_same(self):
        from taxjson.lib.checklist import (LOCKED_YEARS_KEY,
                                           fingerprint_changes)
        frozen = {"inputs/margin/trades.tt": "a"}
        now = {"inputs/margin/trades.tt": "a",
               LOCKED_YEARS_KEY: "locked-years:2024"}
        self.assertEqual(fingerprint_changes(frozen, now), [])
        now["inputs/margin/trades.tt"] = "b"
        self.assertEqual(fingerprint_changes(frozen, now),
                         ["inputs/margin/trades.tt"])


class TestSharedWriteNamesFrozenYears(unittest.TestCase):
    """Item 16: the note after a write into the shared exports."""

    def test_note_names_the_filed_year(self):
        from taxjson.cli import common as cli_common
        from taxjson.pipeline import run_state
        top = _closed_2024()
        f = top / "inputs" / "margin" / "opening_2025-01-01.tt"
        err = io.StringIO()
        with contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(err):
            run_state.current.shown.clear()
            cli_common._shared_inputs_note(top / "2025", f, "tjs opening")
        self.assertIn("applies to every year", err.getvalue())
        self.assertIn("Not 2024 (filed, inputs frozen)", err.getvalue())

    def test_missing_history_lines_name_the_filed_year(self):
        """TJ-5739: `find-missing-history --write-missing-history` writes into
        the shared inputs/<account>/ and said "the lines apply to every year",
        though the frozen 2024 reads its own copy. It says the one note of a
        file written there (cli/common `_shared_inputs_note`)."""
        top = _closed_2024()
        (top / "inputs" / "margin" / "zz_short.tt").write_text(
            "# synthetic: a sale with no purchase in these files\n"
            "BUYSELL 2025-03-03 10:00:00 ZZQT.TO -10 CAD 20.00 190.05 9.95\n")
        y25 = top / "2025"
        run_ok(self, y25)
        r = tjs("-C", str(y25), "find-missing-history", "margin",
                "--write-missing-history")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        tt = (top / "inputs" / "margin" / "missing_history.tt").read_text()
        self.assertIn("ZZQT.TO", tt)
        # Its header says it too (the review of TJ-5739, 2026-12-11).
        self.assertIn("# these lines apply to every year but a filed one whose\n"
                      "# inputs close-year froze, which reads its own copy.", tt)
        err = " ".join(r.stderr.split())
        self.assertIn("../inputs/margin/missing_history.tt is in the exports folder every "
                      "year's project shares: it applies to every year", err)
        self.assertIn("Not 2024 (filed, inputs frozen)", err)
        self.assertNotIn("the lines apply to every year", err)
        self.assertFalse((top / "2024" / "inputs" / "margin" / "missing_history.tt").exists())

    def test_purchase_drafts_and_downloads_name_the_filed_year(self):
        """TJ-5914: `find-missing-history --write-purchases` said its drafts
        "apply to every year" (renamed to .tt), and `tjs fetch` its downloads,
        though the frozen 2024 reads its own copy. Each says the one note
        (lib/project_layout `shared_write_note`): the drafts' once renamed,
        the downloads' through the request's `shared_write`, which the core
        says (cli/common `_shared_inputs_note`)."""
        from _support.filing_run_record import record_full_run
        from _support.ib_basis_drafts import SINGLE, _parsed
        from taxjson.cli import common as cli_common
        from taxjson.lib import project_layout as PL
        from taxjson.lib.missing_history import DRAFT_NAME
        from taxjson.pipeline import run_state
        top = _closed_2024()
        y25 = top / "2025"
        (y25 / "work").mkdir(exist_ok=True)
        (y25 / "work" / "margin_base.json").write_text(
            json.dumps({"transactions": _parsed(SINGLE)}))
        record_full_run(y25)
        r = tjs("-C", str(y25), "find-missing-history", "--write-purchases")
        # Exit 1: the tfsa account has no books, not checked.
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("account tfsa has no work/tfsa_base.json", r.stderr)
        draft = top / "inputs" / "margin" / DRAFT_NAME
        self.assertTrue(draft.is_file())
        err = " ".join(r.stderr.split())
        self.assertIn(f"../inputs/margin/{DRAFT_NAME} is in the exports folder every year's "
                      f"project shares: renamed to .tt, it applies to every year", err)
        self.assertIn("Each year's run reads it once renamed;", err)
        self.assertIn("Not 2024 (filed, inputs frozen)", err)
        self.assertNotIn("a purchase applies to every year", r.stdout + r.stderr)
        csv = top / "inputs" / "margin" / "questrade_2025.csv"
        head, details = PL.shared_write_note(y25, csv)
        self.assertEqual(head, "../inputs/margin/questrade_2025.csv is in the exports folder "
                               "every year's project shares: it applies to every year")
        self.assertIn("Not 2024 (filed, inputs frozen)", details[-1])
        self.assertIsNone(PL.shared_write_note(y25, y25 / "ticker.map"))
        self.assertIsNone(PL.shared_write_note(top / "2024", top / "2024" / "inputs" / "x.csv"))
        out = io.StringIO()
        with contextlib.redirect_stderr(out), contextlib.redirect_stdout(out):
            run_state.current.shown.clear()
            cli_common._shared_inputs_note(y25, csv, "tjs fetch")
            cli_common._shared_inputs_note(y25, csv, "tjs fetch")
        said = " ".join(out.getvalue().split())
        self.assertEqual(said.count("is in the exports folder"), 1, said)
        self.assertIn("Not 2024 (filed, inputs frozen)", said)

    def test_docs_no_longer_promise_drift_from_shared_inputs(self):
        gs = (REPO / "docs" / "getting-started.md").read_text()
        self.assertNotIn("A new export in `inputs/` can\n  change a filed "
                         "year's figures", gs)
        self.assertIn("never reaches it", gs)
        fl = (REPO / "docs" / "filing.md").read_text()
        self.assertNotIn("amended, not silently absorbed", fl)
        self.assertIn("handoff", fl)


if __name__ == "__main__":
    unittest.main()
