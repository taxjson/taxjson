"""`tjs run`, `init`, `format`, `migrate` and `fetch` in the house
output style (docs/output-style.md), and the stage messages they show:
lib/stage_msg (captured text unchanged, wrapped for a person at display
time), the run's "before you trust these numbers" summary.

Layout is pinned with out.lint at width 100 on the synthetic style
projects (tests/_style.py); the captured forms (.diag, width 0) are
pinned byte for byte. Every fixture is synthetic."""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _style import Project, assert_styled, env, project

from taxjson.lib.run_problems import RunProblem
from taxjson.lib import out
from _run_patch import patch_run
from taxjson.pipeline import run_state
import _paths

REPO_ROOT = _paths.REPO


class _Width(unittest.TestCase):
    """Each test sets TAXJSON_WIDTH itself (the suite runs with 0)."""

    def setUp(self):
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("TAXJSON_WIDTH", None)


def _flat(text: str) -> str:
    return " ".join(text.split())


# ------------------------------------------------------- lib/stage_msg
class TestStageMessages(_Width):
    LONG = ("warning: ATTENTION: x.csv: the statement has no Cash Report "
            "— parsed money is NOT reconciled against the broker's own "
            "totals. Include the Cash Report section in the export.")

    def test_say_keeps_the_captured_text(self):
        from taxjson.lib.stage_msg import say
        err = io.StringIO()
        with out.unwrapped(), contextlib.redirect_stderr(err):
            say("note", "head", ["detail " * 30], legacy="NOTE: one line")
        self.assertEqual(err.getvalue(), "NOTE: one line\n")

    def test_say_for_a_person_is_headline_and_details(self):
        from taxjson.lib.stage_msg import say
        err = io.StringIO()
        # (as the process's own stderr: a buffer a caller reads gets the
        # captured form, test_a_redirected_stream_is_captured)
        with contextlib.redirect_stderr(err), \
                mock.patch.object(sys, "__stderr__", err):
            say("note", "3 rows rewritten", ["detail " * 30],
                legacy="NOTE: one line")
        lines = err.getvalue().splitlines()
        self.assertEqual(lines[0], "Info: 3 rows rewritten")
        # The details flush-left; one message of more than one line.
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(ln and not ln[0].isspace() for ln in lines))
        self.assertEqual(out.lint(err.getvalue()), [])
        self.assertEqual(out.console_lint(err.getvalue()), [])

    def test_a_redirected_stream_is_captured(self):
        # An in-process caller reading a stage's stderr line by line
        # (t1135, wash-radar) gets the lines it always got.
        from taxjson.lib.stage_msg import emit_line, say
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            emit_line(self.LONG)
            say("note", "head", ["detail"], legacy="NOTE: one line")
        self.assertEqual(err.getvalue(), self.LONG + "\nNOTE: one line\n")

    def test_emit_line_is_identity_when_captured(self):
        from taxjson.lib.stage_msg import emit_line
        err = io.StringIO()
        with out.unwrapped(), contextlib.redirect_stderr(err):
            emit_line(self.LONG)
            emit_line("NOTE: kept as captured")
        self.assertEqual(err.getvalue(),
                         self.LONG + "\nNOTE: kept as captured\n")

    def test_console_lines_keep_the_marker_first_line(self):
        from taxjson.lib.stage_msg import console_lines
        lines = console_lines(self.LONG, "", width_=100)
        # Shown: the label first (the ATTENTION word is the captured
        # form's); the message words follow it unchanged.
        self.assertEqual(lines[0], "Warning: x.csv: the "
                                   "statement has no Cash Report")
        self.assertTrue(lines[1].startswith("Parsed money is NOT"))
        self.assertEqual(out.console_lint("\n".join(lines)), [])
        self.assertEqual(_flat(" ".join(lines)).replace("Parsed", "parsed"),
                         _flat(self.LONG.replace(" —", "")
                               .replace("warning: ATTENTION:", "Warning:",
                                        1)))
        # Nothing wraps (captured, or TAXJSON_WIDTH=0): the one line.
        self.assertEqual(console_lines(self.LONG, "  ", width_=0),
                         ["  " + self.LONG])
        # A retired prefix the captured text keeps is shown as its label.
        self.assertEqual(console_lines("NOTE: x", "", width_=100),
                         ["Info: x"])
        # A captured line from another program keeps it as the source;
        # a program's own line (emit_line) drops it.
        self.assertEqual(console_lines("taxjson-gains: error: x", "",
                                       width_=100),
                         ["Error: taxjson-gains: x"])
        self.assertEqual(console_lines("taxjson-gains: error: x", "",
                                       width_=100, source=False),
                         ["Error: x"])


# ------------------------------------------- the run's closing summary
class TestFirstRunSummaryCount(_Width):
    def _doc(self, n):
        return {"year": 2024, "unchecked_accounts": [
            {"account": f"acct{i}", "positions": i + 1} for i in range(n)]}

    def test_every_counted_account_is_named(self):
        # The line said "5 account(s)" and named four (display cut).
        from taxjson.lib.first_run import render
        text = _flat("\n".join(render(self._doc(5), width_=100)))
        self.assertIn("5 accounts with open positions", text)
        for i in range(5):
            self.assertIn(f"acct{i} ({i + 1})", text)
        self.assertNotIn("more", text)

    def test_a_long_list_says_how_many_more(self):
        from taxjson.lib.first_run import render
        text = _flat("\n".join(render(self._doc(9), width_=100)))
        self.assertIn("9 accounts", text)
        self.assertIn("acct5 (6) +3 more", text)
        self.assertNotIn("acct6", text)

    def test_layout(self):
        from taxjson.lib.first_run import render
        lines = render(self._doc(9), width_=100)
        self.assertTrue(lines[0].startswith("==> Before you trust"))
        self.assertTrue(lines[1].startswith("Info: 9 accounts"))
        self.assertEqual(out.console_lint("\n".join(lines)), [])
        self.assertEqual(out.lint("\n".join(lines)), [])
        # Unwrapped: one line per finding.
        self.assertEqual(len(render(self._doc(9), width_=0)), 3)


# ------------------------------- report commands' book-state warnings
class TestBookStateWarnings(_Width):
    def _err(self, fn):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            fn()
        return err.getvalue()

    def test_artifact_year_and_run_state_brief(self):
        # Shown to a person without --details: one line each
        # (docs/output-style.md, Essentials first).
        from taxjson.cli import books_checks as cli_checks
        with mock.patch.object(run_state, "current_cmd", "sum"), \
                patch_run("_artifact_year_mismatch",
                                  return_value={"margin": 2023}):
            text = self._err(lambda: cli_checks._warn_artifact_year({}, 2024))
        self.assertEqual(text.strip().splitlines(), [
            "Warning: these figures are NOT 2024's: work/ was built for "
            "another year — run `tjs run`"])
        with mock.patch.object(run_state, "current_cmd", "sum"), \
                patch_run("_refuse_other_country_books"), \
                patch_run("_run_state_problems",
                                  return_value=[RunProblem("unchecked", "a stale wash pass"),
                                                RunProblem("unchecked", "default FX " * 12)]):
            text = self._err(lambda: cli_checks._warn_run_state(Path("."), {}))
        self.assertEqual(text.strip().splitlines(), [
            "Warning: these books are not the clean result of the "
            "current inputs (2 problems): `tjs checklist --run`"])

    @mock.patch("taxjson.pipeline.run_state.current_details", True)
    def test_artifact_year_and_run_state(self):
        from taxjson.cli import books_checks as cli_checks
        with mock.patch.object(run_state, "current_cmd", "sum"), \
                patch_run("_artifact_year_mismatch",
                                  return_value={"margin": 2023}):
            text = self._err(lambda: cli_checks._warn_artifact_year({}, 2024))
        self.assertTrue(_flat(text).startswith(
            "Warning: [settings].year is 2024 but the work/ "
            "books were built for another tax year: margin (2023)"), text)
        self.assertEqual(out.lint(text), [])
        with mock.patch.object(run_state, "current_cmd", "sum"), \
                patch_run("_refuse_other_country_books"), \
                patch_run("_run_state_problems",
                                  return_value=[RunProblem("unchecked", "a stale wash pass"),
                                                RunProblem("unchecked", "default FX " * 12)]):
            text = self._err(lambda: cli_checks._warn_run_state(Path("."), {}))
        lines = text.splitlines()
        self.assertEqual(lines[0], "Warning: these books are "
                                   "not the clean result of the current "
                                   "inputs")
        self.assertEqual(lines[1], "- a stale wash pass")
        self.assertEqual(out.lint(text), [])
        self.assertNotIn("WARNING", text)


# --------------------------------------------------- the commands, live
class TestRunStyle(unittest.TestCase):
    """A full run on a copy of the synthetic projects, piped (width 100)."""

    def _copy(self, country, pending=False):
        src = project(country, pending=pending)
        tmp = tempfile.mkdtemp(prefix="taxjson_style_run_")
        self.addCleanup(shutil.rmtree, tmp, True)
        dst = Path(tmp) / country
        shutil.copytree(src.root, dst)
        return Project(dst, country)

    def test_run_console(self):
        for country in ("canada", "usa"):
            with self.subTest(country=country):
                p = self._copy(country)
                r = p.run("run", "--no-input")
                self.assertEqual(r.returncode, 0, r.stderr)
                assert_styled(self, r.stdout)
                assert_styled(self, r.stderr)
                # Files the run wrote are named relative to the project.
                self.assertIn("\n==> Writing summary reports/margin.sum\n",
                              r.stdout)
                self.assertNotIn(str(p.root), r.stdout)
                self.assertIn("\n==> Done. Reports are in reports/\n",
                              r.stdout)
                # An ATTENTION line is a Warning at column 0; no line
                # starts with a captured lower-case label.
                self.assertRegex(r.stdout, r"\nWarning: \S")
                self.assertNotIn("ATTENTION", r.stdout + r.stderr)
                self.assertNotRegex(r.stdout + r.stderr,
                                    r"(?m)^\s*(note|warning|error):")

    def test_pending_run(self):
        for country in ("canada", "usa"):
            with self.subTest(country=country):
                p = self._copy(country, pending=True)
                r = p.run("run", "--no-input")
                self.assertEqual(r.returncode, 3, r.stderr)
                assert_styled(self, r.stdout)
                assert_styled(self, r.stderr, allow=("tjs elections ",))

    def test_captured_stage_text_is_unchanged(self):
        # The .diag keeps the one-line ATTENTION text the console wraps.
        # (--details: the default console shows each message as one
        # line, Essentials first)
        p = self._copy("canada")
        r = p.run("run", "--no-input", "--details")
        self.assertEqual(r.returncode, 0, r.stderr)
        diag = (p.root / "work" / "margin_ib.json.diag").read_text()
        long = [ln for ln in diag.splitlines()
                if ln.startswith("warning: ATTENTION:") and len(ln) > 100]
        self.assertTrue(long, diag)
        self.assertIn("Warning: " + long[0].split(" — ")[0][
            len("warning: ATTENTION: "):], r.stdout)
        # The work/ .diag keeps the captured (lower-case) label.
        self.assertTrue(long[0].startswith("warning: ATTENTION: "))

    def test_init(self):
        for country in ("canada", "usa"):
            with self.subTest(country=country), \
                    tempfile.TemporaryDirectory() as tmp:
                r = subprocess.run(
                    [sys.executable, "-m", "taxjson.bin.taxjson_run", "init",
                     "--single", "--country", country, "--year", "2024",
                     str(Path(tmp) / "p")], capture_output=True, text=True,
                    env=env(), cwd=tmp, stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0, r.stderr)
                # The project's path cannot wrap; its length is the
                # temp folder's (the gate's no-extras stage nests it).
                assert_styled(self, r.stdout,
                              allow=("tjs -C ", str(Path(tmp) / "p")))
                assert_styled(self, r.stderr)
                # The next steps, one line each (docs/output-style.md,
                # Essentials first): the commands to copy.
                self.assertIn("  3. tjs -C ", r.stdout)
                self.assertIn("  4. tjs -C ", r.stdout)
                if country == "usa":
                    self.assertTrue(r.stderr.lstrip().startswith(
                        "Info: the US engine is "
                        "EXPERIMENTAL"), r.stderr)

    def test_fetch_list(self):
        r = project("canada").run("fetch", "--list")
        if r.returncode == 2:
            # No fetcher plugin installed here: one error, one message.
            # (the install hint's wording belongs to lib/fetchers)
            self.assertTrue(r.stderr.startswith(
                "Error: no fetcher is installed"), r.stderr)
            return
        self.assertEqual(r.returncode, 0, r.stderr)
        assert_styled(self, r.stdout)


if __name__ == "__main__":
    unittest.main()
