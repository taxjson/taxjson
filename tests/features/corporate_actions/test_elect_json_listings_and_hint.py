"""2026-09 CLI usability audit: wrong-year close-year lock, untyped
accounts, false "run first" warnings, exit codes, and argument hygiene.

Formerly: test_cli_audit_2026_09"""

import json
import subprocess
import sys
import tempfile
import unittest
from _style import CapturedWidth
import _paths
from _support.suite_projects import margin_crypto_project as _project

REPO_ROOT = _paths.REPO


# Captured output (TAXJSON_WIDTH=0, as scripts/ci.sh runs the suite):
# the module passes run alone too (_style.CapturedWidth).
_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


def _tj(root, *args):
    return subprocess.run(
        [sys.executable, "-m", "taxjson.bin.taxjson_run", "-C", str(root),
         *args], cwd=REPO_ROOT, capture_output=True, text=True)


class TestElect(unittest.TestCase):                  # B12 + polish
    """Formerly: test_cli_audit_2026_09.TestElect"""
    def _root(self, td):
        root = _project(td)
        return root

    def test_pending_json_when_nothing_pending(self):
        with tempfile.TemporaryDirectory() as td:
            r = _tj(self._root(td), "elections", "--pending", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        # schema_version 2 since v3.0.0 (an account's `manifest` key is
        # `elections_file`). `wrong_country` is there for none too, an
        # added key: left out, a reader could not tell none from a key it
        # no longer knew (the re-read of 2026-12-05, its second review).
        self.assertEqual(json.loads(r.stdout),
                         {"schema_version": 2, "accounts": {}, "wrong_country": []})

    def test_account_listing_json(self):
        with tempfile.TemporaryDirectory() as td:
            r = _tj(self._root(td), "elections", "margin", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout),
                         {"schema_version": 1, "accounts": {}})

    def test_hint_without_set_is_an_error(self):
        with tempfile.TemporaryDirectory() as td:
            r = _tj(self._root(td), "elections", "margin", "--hint", "a=1")
        # A usage error: exit 2 (backlog TJ-0539).
        self.assertEqual(r.returncode, 2)
        self.assertIn("--hint only applies with --set", r.stderr)


if __name__ == "__main__":
    unittest.main()
