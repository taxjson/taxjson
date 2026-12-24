"""Re-audit-2 fixes, filing-reports list (helper D): the run pipeline
(crypto-sends stage, raw pass phantoms, blended .sum diagnostics, run
state banner), `sum`/`estimate` account handling and flag guards,
instalment dates, and the estimate's Canadian-issuer test and wording.

All data is synthetic (fake account ids, invented tickers).

Formerly: test_fix_a2_filrep_d
"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path


class TestAbortedFirstRunBanner(unittest.TestCase):
    """A2-0658: a first run that aborted after writing work/ (no .sum in
    reports/) leaves books the report commands still read; the 'not the
    clean result' banner fires for them.

    Formerly: test_fix_a2_filrep_d.TestAbortedFirstRunBanner"""

    def test_partial_books_without_reports_are_flagged(self):
        from taxjson.cli import books_checks as cli_checks
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "work").mkdir()
            (root / "reports").mkdir()
            cfg = {"settings": {"year": 2025, "country": "canada"},
                   "accounts": {"margin": {"type": "taxable"}}}
            self.assertEqual(cli_checks._run_state_problems(root, cfg), [])
            (root / "work" / "margin_gains.json").write_text(
                '{"transactions": [], "summary": {}}')
            probs = cli_checks._run_state_problems(root, cfg)
            # The books, then what the filing commands refuse them for:
            # no full run recorded what they were built from (the same
            # words, the review of TJ-5722).
            from taxjson.lib.fingerprint_record import NO_FULL_RUN_RECORDED
            self.assertEqual(probs, [cli_checks._RUN_UNFINISHED, NO_FULL_RUN_RECORDED])
            self.assertIn("did not finish", probs[0])
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                cli_checks._warn_run_state(root, cfg)
            self.assertIn("not the clean result", err.getvalue())


if __name__ == "__main__":
    unittest.main()
