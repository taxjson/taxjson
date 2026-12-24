"""2026-09 CLI usability audit: wrong-year close-year lock, untyped
accounts, false "run first" warnings, exit codes, and argument hygiene.

Formerly: test_cli_audit_2026_09"""

import argparse
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from taxjson.cli import explain as cli_explain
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


class TestAudit(unittest.TestCase):                  # B15
    """Formerly: test_cli_audit_2026_09.TestAudit"""
    def test_unique_prefix_len(self):
        from taxjson.bin.taxjson_audit import unique_prefix_len
        self.assertEqual(unique_prefix_len(["abcdefghij1", "zz"]), 10)
        self.assertEqual(unique_prefix_len(
            ["abcdefghijKL1", "abcdefghijKL2"]), 13)

    def test_unknown_account_exits_1(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td)
            code, _o, _e = _call(cli_explain.cmd_audit, dir=str(root), account="nope",
                                 year=None, all_years=False)
        self.assertIn("not a taxable account", str(code))


if __name__ == "__main__":
    unittest.main()
