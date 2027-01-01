"""US: which basis adjustments the engine did not apply leave the books not
ready (backlog TJ-6125, the owner's decision of 2026-12-22, and its review).
A row the filed pass leaves unapplied is an issue: the account's own pass
where it is the one filed, else the gains pass across accounts. Two kinds
move no filing figure and are advisories, `complete` unchanged:

- a sheltered account's row (a Roth's return of capital after its sale):
  `tjs sum` read the project not ready and told the owner to report a gain
  by hand, while `tjs form-export`, which reads the taxable accounts, read
  it ready;
- a row only an account's own pass leaves unapplied where the pass across
  accounts, the one filed, applies it: the issue asked to re-date a row
  dated right, or to add by hand an adjustment the filed figures hold.

Two accounts' alike rows are two issues (one only where the pass across
accounts says the line fewer times than they hold the row: it cannot say
whose). `tjs form-export`'s text says the conservation problems its
`--json` reads not ready on, and the checklist's form-export step gives
the issue its own fix.

Synthetic work folders and one made-up project; made-up tickers and
accounts, amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path

from taxjson.lib import checklist as cl
from taxjson.lib import readiness as RD
from _support.cli_inproc import inproc
from _support.filing_checklist_docs import form_export_doc
from _support.filing_checklist_run_project import _ctx, _project
from _support.filing_run_record import left_by_the_run
from _support.suite_projects import accounts_files_project


def _line(amt="+3.00", day="2025-06-30"):
    return (f"warning: ATTENTION: unapplied basis adjustment: ZZQ ADJUST of {amt} on {day} found "
            f"no open long lots (the position was closed) — a basis increase (e.g. a notional "
            f"distribution) has no lot to raise — re-date it before the sale or adjust that sale "
            f"by hand; the row was NOT applied.\n")


def _work(td, own=None, mirror=None, wash=(), books=()):
    """A work folder: each account's own pass's `.diag` (`own`), the pass
    across accounts' mirror beside each `wash` account (`mirror`), each of
    `books`' base book holding the ADJUST. The gains files the readers are
    given: the wash file of a `wash` account, else its own."""
    w = Path(td)
    accts = sorted(set(own or {}) | set(wash) | set(books))
    for a in accts:
        (w / f"{a}_gains.json.diag").write_text((own or {}).get(a, ""))
        (w / f"{a}_base.json").write_text(json.dumps({"transactions": [
            {"action": "ADJUST", "symbol": "ZZQ", "date": "2025-06-30", "net_amount": 3.0}]
            if a in books else []}))
        if a in wash:
            (w / f"{a}_gains_wash.json").write_text("{}")
            if mirror is not None:
                (w / f"{a}_blend.diag").write_text(mirror)
    return [w / (f"{a}_gains_wash.json" if a in wash else f"{a}_gains.json") for a in accts]


class TestWhichRowsAreIssues(unittest.TestCase):
    def test_a_sheltered_accounts_row_is_an_advisory(self):
        with tempfile.TemporaryDirectory() as td:
            paths = _work(td, own={"roth": _line("-3.00"), "margin": ""})
            self.assertEqual(RD.conservation_lines(paths, {"margin"}), [])
            (adv,) = RD.unapplied_advisories(paths, {"margin"})
            self.assertEqual(adv, "ZZQ: roth's ADJUST of -3.00 on 2025-06-30 was not applied in "
                                  "roth's books (reports/roth.sum), a sheltered account: in no "
                                  "taxable total")
            doc = RD.build(conservation=RD.conservation_lines(paths, {"margin"}),
                           unapplied=[adv])
            self.assertEqual(doc["complete"], True)
            self.assertEqual(doc["advisories"], [
                {"kind": "unapplied-adjustment", "detail": adv,
                 "fix": RD.UNAPPLIED_ADVISORY_FIX[RD.UNAPPLIED_SHELTERED]}])

    def test_a_row_only_an_own_pass_not_filed_says_is_an_advisory(self):
        with tempfile.TemporaryDirectory() as td:
            paths = _work(td, own={"cash": _line(), "margin": ""}, mirror="note: other\n",
                          wash=("cash", "margin"), books=("cash",))
            self.assertEqual(RD.conservation_lines(paths), [])
            self.assertEqual(RD.unapplied_advisories(paths), [
                "ZZQ: cash's ADJUST of +3.00 on 2025-06-30 was not applied in cash's own pass "
                "(reports/cash.sum), which is not the one filed: the gains pass across accounts, "
                "the one filed, applies it (reports/cash_wash.sum)"])

    def test_the_filed_pass_makes_it_an_issue(self):
        with tempfile.TemporaryDirectory() as td:
            # The account's own pass is the one filed (no wash file).
            (issue,) = RD.conservation_lines(_work(td, own={"margin": _line()}))
            self.assertTrue(issue.startswith(
                "ZZQ: margin's ADJUST of +3.00 on 2025-06-30 was NOT applied (an unapplied basis "
                "adjustment) in margin's own pass (reports/margin.sum): found no open long lots"),
                issue)
        with tempfile.TemporaryDirectory() as td:
            # The pass across accounts, the one filed, says it too.
            paths = _work(td, own={"cash": _line(), "margin": ""}, mirror=_line(),
                          wash=("cash", "margin"), books=("cash",))
            (issue,) = RD.conservation_lines(paths)
            self.assertIn("in cash's own pass and the gains pass across accounts, the one filed "
                          "(reports/cash_wash.sum)", issue)
            self.assertEqual(RD.unapplied_advisories(paths), [])


class TestAlikeRows(unittest.TestCase):
    def test_two_accounts_alike_rows_are_two_issues(self):
        with tempfile.TemporaryDirectory() as td:
            lines = RD.conservation_lines(_work(td, own={"aaa": _line(), "bbb": _line()}))
            self.assertEqual([ln.split(" was NOT")[0] for ln in lines],
                             ["ZZQ: aaa's ADJUST of +3.00 on 2025-06-30",
                              "ZZQ: bbb's ADJUST of +3.00 on 2025-06-30"])
        with tempfile.TemporaryDirectory() as td:
            # The pass across accounts says the line once a row: two.
            lines = RD.conservation_lines(_work(td, own={"aaa": "", "bbb": ""},
                                                mirror=_line() * 2, wash=("aaa", "bbb"),
                                                books=("aaa", "bbb")))
            self.assertEqual([ln.split(" was NOT")[0] for ln in lines],
                             ["ZZQ: aaa's ADJUST of +3.00 on 2025-06-30",
                              "ZZQ: bbb's ADJUST of +3.00 on 2025-06-30"])
        with tempfile.TemporaryDirectory() as td:
            # Said once for the two accounts' rows, no own pass saying it: one
            # row of either, said as what is known.
            (line,) = RD.conservation_lines(_work(td, own={"aaa": "", "bbb": ""},
                                                  mirror=_line(), wash=("aaa", "bbb"),
                                                  books=("aaa", "bbb")))
            self.assertTrue(line.startswith(
                "ZZQ: the ADJUST of +3.00 on 2025-06-30 of one of aaa and bbb (it does not say "
                "whose)" + RD.UNAPPLIED_SAID + RD.FILED_PASS_ONLY), line)

    def _said(self, **work):
        with tempfile.TemporaryDirectory() as td:
            paths = _work(td, **work)
            return ([ln.split(RD.UNAPPLIED_SAID)[0] for ln in RD.conservation_lines(paths)],
                    RD.unapplied_advisories(paths))

    def test_the_line_goes_first_to_the_own_pass_that_says_it(self):
        # aaa's own pass says the row, the pass across accounts once: aaa's
        # (bbb's row was applied in both passes; it read "aaa and bbb's").
        self.assertEqual(self._said(own={"aaa": _line(), "bbb": ""}, mirror=_line(),
                                    wash=("aaa", "bbb"), books=("aaa", "bbb")),
                         (["ZZQ: aaa's ADJUST of +3.00 on 2025-06-30"], []))

    def test_more_own_passes_than_the_line_is_said(self):
        # Both own passes say it, the pass across accounts once: one of
        # them, never an account named alone.
        self.assertEqual(self._said(own={"aaa": _line(), "bbb": _line()}, mirror=_line(),
                                    wash=("aaa", "bbb"), books=("aaa", "bbb")),
                         (["ZZQ: the ADJUST of +3.00 on 2025-06-30 of one of aaa and bbb (it does "
                           "not say whose)"], []))

    def test_a_line_no_book_holds(self):
        # No account named for it (it named the first file's), and an own
        # pass's row of it is that row, never "applies it" beside it.
        self.assertEqual(self._said(own={"aaa": "", "bbb": ""}, mirror=_line(),
                                    wash=("aaa", "bbb")),
                         (["ZZQ: an ADJUST of +3.00 on 2025-06-30 no account's books hold"], []))
        self.assertEqual(self._said(own={"aaa": "", "bbb": _line()}, mirror=_line(),
                                    wash=("aaa", "bbb")),
                         (["ZZQ: bbb's ADJUST of +3.00 on 2025-06-30"], []))


class TestAlikeRowsInARun(unittest.TestCase):
    """Two taxable accounts with the same lot and the same return of
    capital after it; aaa sold its lot before it."""
    def _issues(self, bbb_sells):
        adjust = "ADJUST 2025-06-30 00:00:00 ZZQ USD -3\n"
        with tempfile.TemporaryDirectory() as d:
            accounts_files_project(d, country="usa", accounts={"aaa": "taxable", "bbb": "taxable"},
                                   files={"aaa/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ 30 USD 10 "
                                                      "-300 0\nBUYSELL 2025-03-03 09:30:00 ZZQ "
                                                      "-30 USD 11 330 0\n" + adjust,
                                          "bbb/a.tt": "BUYSELL 2024-10-02 09:30:00 ZZQ 30 USD 10 "
                                                      "-300 0\n" + ("BUYSELL 2025-03-04 09:30:00 "
                                                                    "ZZQ -30 USD 11 330 0\n"
                                                                    if bbb_sells else "")
                                                      + adjust})
            code, out, err = inproc(d, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            code, doc, err = inproc(d, "sum", "--json")
        r = json.loads(doc)["readiness"]
        return [i["detail"].split(RD.UNAPPLIED_SAID)[0] for i in r["issues"]], r.get("advisories")

    def test_only_the_account_whose_row_was_not_applied(self):
        self.assertEqual(self._issues(bbb_sells=False),
                         (["ZZQ: aaa's ADJUST of -3.00 on 2025-06-30"], None))

    def test_both_rows_not_applied_are_two(self):
        self.assertEqual(self._issues(bbb_sells=True),
                         (["ZZQ: aaa's ADJUST of -3.00 on 2025-06-30",
                           "ZZQ: bbb's ADJUST of -3.00 on 2025-06-30"], None))


class TestTheViewsAgree(unittest.TestCase):
    def test_sum_and_form_export_on_a_sheltered_row(self):
        with tempfile.TemporaryDirectory() as d:
            accounts_files_project(d, country="usa", accounts={"margin": "taxable",
                                                               "roth": "sheltered"},
                                   files={"margin/a.tt": "BUYSELL 2025-02-03 09:30:00 ZZW 10 USD 10 "
                                                         "-100 0\nBUYSELL 2025-05-05 09:30:00 ZZW -10 "
                                                         "USD 11 110 0\n",
                                          "roth/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ 30 USD 10 "
                                                       "-300 0\nBUYSELL 2025-03-03 09:30:00 ZZQ -30 "
                                                       "USD 11 330 0\nADJUST 2025-06-30 00:00:00 ZZQ "
                                                       "USD -3\n"})
            code, out, err = inproc(d, "run", "--no-input")
            self.assertEqual(code, 0, (out + err)[-2000:])
            got = {}
            for view in ("sum", "form-export"):
                code, doc, err = inproc(d, view, "--json")
                self.assertEqual(code, 0, err[-2000:])
                r = json.loads(doc)["readiness"]
                got[view] = (r["complete"], r["issues"],
                             [a["kind"] for a in r.get("advisories") or []])
            code, text, err = inproc(d, "sum")
        self.assertEqual(got, {"sum": (True, [], ["unapplied-adjustment"]),
                               "form-export": (True, [], [])})
        # The text says it too (captured, width 0: the warning whole, its
        # row below it; a `! ` line pointing to --details on a terminal).
        self.assertIn("tjs sum: warning: 1 basis adjustment not applied, in no filed figure\n"
                      "  ZZQ: roth's ADJUST of -3.00 on 2025-06-30 was not applied in roth's books "
                      "(reports/roth.sum)" + RD.UNAPPLIED_SHELTERED + "\n", err)


class TestTheFormExportText(unittest.TestCase):
    """The form, exit 0, with a `! ` line for each problem its --json's
    readiness reads complete false on (it printed the form without a
    word), in `tjs sum`'s words."""
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        accounts_files_project(cls.root, country="usa", accounts={"margin": "taxable"},
                               files={"margin/a.tt": "BUYSELL 2024-10-01 09:30:00 ZZQ 30 USD 10 "
                                                     "-300 0\nBUYSELL 2025-03-03 09:30:00 ZZQ -30 "
                                                     "USD 11 330 0\nADJUST 2025-06-30 00:00:00 ZZQ "
                                                     "USD -3\n"})
        code, out, err = inproc(str(cls.root), "run", "--no-input")
        assert code == 0, (out + err)[-2000:]

    def _acts(self):
        code, out, err = inproc(str(self.root), "form-export")
        self.assertEqual(code, 0, err[-2000:])
        return [ln for ln in out.splitlines() if ln.startswith("! ")]

    def test_it_says_a_conservation_problem(self):
        self.assertIn("! 1 conservation problem: a cost or quantity these rows do not account for "
                      "— tjs audit", self._acts())

    def test_it_says_the_engines_other_two(self):
        # An assignment's premium in no gain and a dividend compensation
        # not settled, as the engine writes them beside the gains file.
        diag = self.root / "work" / "margin_gains.json.diag"
        kept = diag.read_text()
        try:
            diag.write_text(kept + "warning: ZZQ: 1 unconsumed option-assignment adjustment(s) of "
                                   "2.00 left in no gain\nwarning: ATTENTION: dividend "
                                   "compensation not settled: ZZQ 2025-12-15 0.50\n")
            left_by_the_run(diag)       # (else a replaced file: TJ-6075)
            acts = self._acts()
        finally:
            diag.write_text(kept)
            left_by_the_run(diag)
        self.assertIn("! option-assignment premium in no gain: an assignment's stock leg is not in "
                      "the books — tjs audit", acts)
        self.assertIn("! 1 dividend compensation payment on a short inside its 45 days: not settled "
                      "— tjs sum --details", acts)
        self.assertEqual([ln for ln in acts if len(ln) >= 100], [])


class TestTheChecklistGivesItsFix(unittest.TestCase):
    def test_the_form_export_step(self):
        issue = {"kind": "conservation", "fix": RD.UNAPPLIED_FIX,
                 "detail": "ZZQ: margin's ADJUST of -3.00 on 2025-06-30" + RD.UNAPPLIED_SAID
                           + "in margin's own pass (reports/margin.sum): found no open long lots"}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _project(root)
            doc = form_export_doc(rows=[{}], totals={"proceeds_all": 100.0, "gain_all": 10.0},
                                  readiness={"complete": False, "issues": [issue]})
            ctx = _ctx(root, {"form-export": (0, json.dumps(doc), ""),
                              "sum": (0, json.dumps({"accounts": [{"account": "margin",
                                                                   "realized": 10.0}],
                                                     "filing": {"totals": {"proceeds": 100.0,
                                                                           "gain": 10.0}}}), "")})
            r = cl.d_form_export(ctx)
        self.assertEqual(r.status, "attention")
        self.assertTrue(r.detail.endswith(f" — {RD.UNAPPLIED_FIX}"), r.detail)


if __name__ == "__main__":
    unittest.main()
