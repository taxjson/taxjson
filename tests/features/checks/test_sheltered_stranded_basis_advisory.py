"""Canada: a sheltered account's basis left on an empty pool is an
advisory, in every view (backlog TJ-6239).

A TFSA's purchase, its sale, then an ADJUST of the security dated after
the sale: the engine leaves the basis on the empty pool ("conservation:
ZZQ.TO pool is EMPTY but carries 3.00 of stranded basis"). `tjs sum
--json`, which reads every account, read the project not ready on it (a
`conservation` issue), and `tjs form-export --json`, which reads the
taxable accounts, ready: two answers to one fact. The line moves no
taxable total, so a sheltered account's is now an advisory
(`stranded-basis`, `complete` unchanged), as the US engine's row of a
sheltered account is (TJ-6125); a taxable account's stays an issue.

Synthetic work folders and made-up projects; made-up tickers and
accounts, amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path

from taxjson.lib import readiness as RD
from _support.cli_inproc import inproc
from _support.suite_projects import accounts_files_project


def _stranded(sym="ZZQ.TO", amt="3.00"):
    return (f"warning: conservation: {sym} pool is EMPTY but carries {amt} of stranded basis — "
            f"either an engine chunk-math bug or an ADJUST/ROC row posted after the position was "
            f"fully closed (the latter is a taxable event needing manual review).\n")


def _work(td, diags):
    w = Path(td)
    for a, text in diags.items():
        (w / f"{a}_gains.json.diag").write_text(text)
    return [w / f"{a}_gains.json" for a in diags]


class TestWhichAccountsLineIsAnIssue(unittest.TestCase):
    def test_a_sheltered_accounts_line_is_an_advisory(self):
        with tempfile.TemporaryDirectory() as td:
            paths = _work(td, {"margin": "", "tfsa": _stranded()})
            self.assertEqual(RD.conservation_lines(paths, {"margin"}), [])
            (adv,) = RD.stranded_advisories(paths, {"margin"})
            self.assertEqual(adv, "ZZQ.TO: tfsa's basis of 3.00 is left on an EMPTY pool "
                                  "(reports/tfsa.sum), a sheltered account: in no taxable total")
            doc = RD.build(conservation=RD.conservation_lines(paths, {"margin"}),
                           stranded=[adv])
            self.assertEqual(doc, {"complete": True, "issues": [], "advisories": [
                {"kind": "stranded-basis", "detail": adv,
                 "fix": RD.STRANDED_SHELTERED_FIX}]})

    def test_a_taxable_accounts_line_stays_an_issue(self):
        with tempfile.TemporaryDirectory() as td:
            paths = _work(td, {"margin": _stranded(), "tfsa": ""})
            (issue,) = RD.conservation_lines(paths, {"margin"})
            self.assertTrue(issue.startswith("ZZQ.TO pool is EMPTY but carries 3.00"), issue)
            self.assertEqual(RD.stranded_advisories(paths, {"margin"}), [])

    def test_every_account_taxable_when_none_is_named(self):
        # (`tjs form-export` gives the taxable accounts' files alone.)
        with tempfile.TemporaryDirectory() as td:
            paths = _work(td, {"tfsa": _stranded()})
            self.assertEqual(len(RD.conservation_lines(paths)), 1)
            self.assertEqual(RD.stranded_advisories(paths), [])

    def test_a_sheltered_accounts_other_conservation_lines_stay_issues(self):
        # A share-count line is units, which the superficial-loss rule
        # reads in a registered account too: not this item's advisory.
        count = ("warning: conservation: CA share-count mismatch for ZZQ.TO: replaying the "
                 "transactions gives 30.0000 but the engine's inventory holds 20.0000\n")
        with tempfile.TemporaryDirectory() as td:
            paths = _work(td, {"margin": "", "tfsa": count + _stranded()})
            (issue,) = RD.conservation_lines(paths, {"margin"})
            self.assertIn("share-count mismatch", issue)
            self.assertEqual(len(RD.stranded_advisories(paths, {"margin"})), 1)

    def test_the_same_text_in_both_accounts_is_one_of_each(self):
        with tempfile.TemporaryDirectory() as td:
            paths = _work(td, {"margin": _stranded(), "tfsa": _stranded()})
            self.assertEqual(len(RD.conservation_lines(paths, {"margin"})), 1)
            self.assertEqual(len(RD.stranded_advisories(paths, {"margin"})), 1)


class TestTheViewsAgree(unittest.TestCase):
    def _views(self, tfsa_type):
        with tempfile.TemporaryDirectory() as d:
            accounts_files_project(
                d, accounts={"margin": "taxable", "tfsa": tfsa_type},
                files={"margin/a.tt": "BUYSELL 2025-02-03 09:30:00 ZZW.TO 10 CAD 10 -100 0\n"
                                      "BUYSELL 2025-05-05 09:30:00 ZZW.TO -10 CAD 11 110 0\n",
                       "tfsa/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ.TO 30 CAD 10 -300 0\n"
                                    "BUYSELL 2025-03-03 09:30:00 ZZQ.TO -30 CAD 11 330 0\n"
                                    "ADJUST 2025-06-30 00:00:00 ZZQ.TO CAD 3\n"})
            code, out, err = inproc(d, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            got = {}
            for view in ("sum", "form-export"):
                code, doc, err = inproc(d, view, "--json")
                self.assertEqual(code, 0, err[-2000:])
                r = json.loads(doc)["readiness"]
                got[view] = (r["complete"], [i["kind"] for i in r["issues"]],
                             [a["kind"] for a in r.get("advisories") or []])
            code, text, err = inproc(d, "sum")
        return got, err

    def test_sum_and_form_export_on_a_sheltered_accounts_line(self):
        got, err = self._views("sheltered")
        self.assertEqual(got, {"sum": (True, [], ["stranded-basis"]),
                               "form-export": (True, [], [])})
        self.assertIn("tjs sum: warning: 1 basis left on an EMPTY pool in a sheltered account, "
                      "in no filed figure\n  ZZQ.TO: tfsa's basis of 3.00 is left on an EMPTY "
                      "pool (reports/tfsa.sum)" + RD.UNAPPLIED_SHELTERED + "\n", err)

    def test_a_taxable_accounts_line_is_not_ready_in_both(self):
        got, _ = self._views("taxable")
        self.assertEqual(got["sum"][:2], (False, ["conservation"]))
        self.assertEqual(got["form-export"][:2], (False, ["conservation"]))


if __name__ == "__main__":
    unittest.main()
