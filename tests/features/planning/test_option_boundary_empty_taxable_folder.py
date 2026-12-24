"""Workflow audit 2026-10-22, batch 2: what the views claim
(~/workflow-audit-2026-10-22.md is the maintainer's report).

- Item 5: a sale of more shares than held, the engine closing part of it
  against a long, is NOT in the totals for the units it left short.
- Item 10: the checklist flags option_grant_timing_since only where
  option-boundary (and the run) warn: the books hold a written option.
- Item 12: an empty crypto (or other) account left from the scaffold:
  option-boundary and the checklist name the empty folder, never "run
  `tjs run`" (the run skips it, so the advice looped).
- Item 15: outside a project every command says there is none and how
  to start one or where to `cd`.

Every fixture is SYNTHETIC: account 99900001, made-up tickers ZZ*.

Formerly: test_fix_audit_1022_b
"""
import tempfile
import unittest
from _support.cli_init_projects import init_single_project as _single, _tjs


class TestOnlyTaxableAccountEmpty(unittest.TestCase):
    """Item 12: option-boundary with the one taxable account's folder
    empty names the folder, not the run.

    Formerly: test_fix_audit_1022_b.TestOnlyTaxableAccountEmpty"""

    def test_names_the_empty_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _single(tmp, keep=("margin",))
            _tjs(root, "run", "--no-input")
            r = _tjs(root, "option-boundary")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("inputs/margin is empty", r.stderr)
            self.assertNotIn("`tjs run`", r.stderr)


if __name__ == "__main__":
    unittest.main()
