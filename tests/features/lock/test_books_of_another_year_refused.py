"""2026-09 CLI usability audit: wrong-year close-year lock, untyped
accounts, false "run first" warnings, exit codes, and argument hygiene.

Formerly: test_cli_audit_2026_09"""

import argparse
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from taxjson.cli import books_checks as cli_checks
from taxjson.cli import estimate as cli_estimate
from taxjson.cli import file as cli_file
from _style import CapturedWidth
from _support.suite_projects import margin_crypto_project as _project


# Captured output (TAXJSON_WIDTH=0, as scripts/ci.sh runs the suite):
# the module passes run alone too (_style.CapturedWidth).
_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


def _call(fn, **kw):
    out, err = io.StringIO(), io.StringIO()
    code = None
    # A command run in this process (load_config) sets TAXJSON_PROJECT_ROOT,
    # TAXJSON_LOCAL_TZ and TAXJSON_TICKER_MAP in os.environ, which every
    # later test's `tjs` child would inherit: put the environment back.
    saved = dict(os.environ)
    with redirect_stdout(out), redirect_stderr(err):
        try:
            fn(argparse.Namespace(**kw))
        except SystemExit as e:
            code = e.code
        finally:
            os.environ.clear()
            os.environ.update(saved)
    return code, out.getvalue(), err.getvalue()


class TestWrongYearLock(unittest.TestCase):          # B2
    """Formerly: test_cli_audit_2026_09.TestWrongYearLock"""
    def test_close_year_refuses_books_of_another_year(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, year=2025, gains_year="2024")
            code, _o, _e = _call(cli_file.cmd_close_year, dir=str(root),
                                 year=None, force=False)
            self.assertIn("rebuild with `tjs run` first", str(code).lower())
            self.assertIn("margin: 2024", str(code))
            self.assertFalse((root / "filed").exists())

    def test_sum_refuses_books_of_another_year(self):
        # It warned and printed them. Books no full run built from this
        # taxjson.toml (its year) are refused, as close-year refuses them
        # (TJ-4347).
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, year=2025, gains_year="2024")
            code, out, err = _call(cli_estimate.cmd_summary, dir=str(root),
                                   account=None, json=False)
            self.assertIn("no full `tjs run` recorded", str(code))
            self.assertEqual(out, "")

    def test_matching_year_is_quiet(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td)
            self.assertEqual(cli_checks._artifact_year_mismatch(
                {"margin": root / "work" / "margin_gains.json"}, 2024), {})


if __name__ == "__main__":
    unittest.main()
