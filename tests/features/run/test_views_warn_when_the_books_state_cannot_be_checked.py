"""A check of the books that could not be made is a problem itself (backlog
TJ-5618). The views' banner caught any exception of the check behind it
(cli/books_checks `_run_state_problems` around lib/checklist `d_run_clean`) and any
of reading taxjson.toml (cli/command_checks `_banner_run_state`) and said nothing: every
view printed its figures at exit 0 with no word, where the filing commands
refuse what they cannot read.

A synthetic Canadian project built by `tjs run`; the check made to raise (a
made-up failure, patched in: every damaged file tried is already a problem line
of its own). The problem is "the books' state could not be checked: <error>",
in the banner of a view (exit 0, its figures printed) and among close-year's
refusals. Outside a project, and in one with no run yet (no work/), the banner
stays quiet: there are no books to judge. Synthetic data only."""
import argparse
import contextlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_command_runs import _run_project
from _support.cli_inproc import inproc

from taxjson.cli import books_checks as cli_checks
from taxjson.cli import command_checks as cli_command_checks
from taxjson.pipeline.config import load_config

_FAILURE = "a made-up failure"
_PROBLEM = f"the books' state could not be checked: {_FAILURE}"


def _check_raises():
    return mock.patch("taxjson.lib.checklist.d_run_clean", side_effect=OSError(_FAILURE))


class TestACheckThatRaisesIsAProblem(unittest.TestCase):
    """The project, built once for the class."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="taxjson-unchecked-"))
        cls.root = _run_project(cls._tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_the_problems_name_it(self):
        cfg = load_config(self.root, missing_ok=True)
        self.assertEqual(cli_checks._run_state_problems(self.root, cfg), [])
        with _check_raises():
            self.assertEqual(cli_checks._run_state_problems(self.root, cfg), [_PROBLEM])

    def test_a_view_warns_and_prints_its_figures(self):
        code, out, err = inproc(self.root, "gains")
        self.assertEqual(code, 0, err)
        self.assertNotIn("not the clean result", err)
        with _check_raises():
            code, out2, err = inproc(self.root, "gains")
        self.assertEqual(code, 0, err)
        self.assertIn("these books are not the clean result", err)
        self.assertIn(f"- {_PROBLEM}", err)
        self.assertEqual(out2, out)

    def test_close_year_refuses(self):
        with _check_raises():
            code, out, err = inproc(self.root, "close-year", "--yes")
        self.assertEqual(code, 1, err)
        self.assertIn(f"- {_PROBLEM}", err)
        self.assertIn("Nothing was written.", err)
        self.assertFalse((self.root / "filed").exists())


class TestTheBannerWhenTheConfigCannotBeRead(unittest.TestCase):
    """cli/command_checks `_banner_run_state` on its own: no project and no run are
    quiet; a taxjson.toml it cannot read is said."""

    def _banner(self, root: Path) -> str:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cli_command_checks._banner_run_state(argparse.Namespace(dir=str(root), cmd="gains"))
        return err.getvalue()

    def test_no_project_and_no_run_are_quiet(self):
        with tempfile.TemporaryDirectory(prefix="taxjson-unchecked-") as td:
            root = Path(td)
            (root / "work").mkdir()
            with mock.patch.object(cli_command_checks, "load_config", side_effect=ValueError(_FAILURE)):
                self.assertEqual(self._banner(root), "")       # no taxjson.toml
                (root / "work").rmdir()
                (root / "taxjson.toml").write_text(
                    '[settings]\nyear = 2025\ncountry = "canada"\n', encoding="utf-8")
                self.assertEqual(self._banner(root), "")       # no work/

    def test_a_config_that_cannot_be_read_is_said(self):
        with tempfile.TemporaryDirectory(prefix="taxjson-unchecked-") as td:
            root = Path(td)
            (root / "work").mkdir()
            (root / "taxjson.toml").write_text(
                '[settings]\nyear = 2025\ncountry = "canada"\n', encoding="utf-8")
            with mock.patch.object(cli_command_checks, "load_config", side_effect=ValueError(_FAILURE)):
                err = self._banner(root)
        self.assertIn("these books are not the clean result", err)
        self.assertIn(f"- {_PROBLEM}", err)


if __name__ == "__main__":
    unittest.main()
