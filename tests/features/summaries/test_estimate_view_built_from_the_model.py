"""`tjs estimate`'s default view is built from the summary's model (cli/estimate
`build_sum`, `_sum_estimate`, `_sum_view_acts`), never cut from `tjs sum`'s
captured text (backlog TJ-5676). Its one declared change: a refusal inside the
estimate block (an `[instalments]` entry it cannot use) leaves on stdout the
block's lines printed so far, no longer the summary's tables before them, which
the captured text wrote out when the refusal stopped it. The view without a
refusal is the block, its act-on lines and its pointer, as before.

A synthetic Canadian project of one taxable account (made-up ticker)."""
import tempfile
import unittest
from pathlib import Path

from _support.cli_command_runs import _run_project, _tjs

_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQE.TO 10 CAD 100.00 -1000.00 0\n"
           "BUYSELL 2025-03-06 10:00:00 ZZQE.TO -10 CAD 120.00 1200.00 0\n")
_ESTIMATE = '\n[estimate]\nother_income = 50000\n'
# An [instalments] table the estimate's reader refuses inside its block: the
# prior-year basis without last year's net tax.
_BAD_INSTALMENTS = ('\n[instalments]\nbasis = "prior_year"\npaid = [\n'
                    '  { date = "2025-03-15", amount = 400 },\n]\n')


def _project(tmp: Path, extra: str = "") -> Path:
    """The project run once; `extra` ([instalments], a planning table: no
    input of the books) added after the run."""
    root = _run_project(tmp, _TRADES, _ESTIMATE)
    toml = root / "taxjson.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + extra, encoding="utf-8")
    return root


class TestTheEstimateView(unittest.TestCase):

    def test_the_block_alone_with_its_pointer_last(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(Path(td))
            r = _tjs(root, "estimate", "--province", "ON")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertTrue(r.stdout.startswith("TAX ESTIMATE — canada/ON"), r.stdout[:300])
        self.assertNotIn("REALIZED-GAINS SUMMARY", r.stdout)
        last = r.stdout.rstrip("\n").splitlines()[-1]
        self.assertTrue(last.startswith("More: tjs estimate --details ("), last)
        self.assertTrue(last.endswith("; the return's lines: tjs sum"), last)

    def test_a_refusal_inside_the_block_prints_no_summary(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(Path(td), _BAD_INSTALMENTS)
            r = _tjs(root, "estimate", "--province", "ON")
        self.assertNotEqual(r.returncode, 0, r.stdout[-2000:])
        self.assertIn("tjs estimate: error: [instalments] basis 'prior_year' needs "
                      "prior_year_net_tax", r.stderr)
        # The block's lines so far, and nothing of `tjs sum`'s text.
        self.assertTrue(r.stdout.startswith("TAX ESTIMATE — canada/ON"), r.stdout[:300])
        self.assertNotIn("REALIZED-GAINS SUMMARY", r.stdout)
        self.assertNotIn("FOR THE RETURN", r.stdout)


if __name__ == "__main__":
    unittest.main()
