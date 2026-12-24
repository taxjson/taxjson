"""Readiness reads what the pass across accounts, the one filed, says of a
row on an empty pool and no account's own pass says (lib/readiness
`conservation_lines`): a row that pass alone could not place read complete
(backlog TJ-6086). The pass's mirror beside each account
(`<acct>_blend.diag`, `<acct>_cryptoblend.diag`) is read for the account's
wash-adjusted file, against the own passes (`<acct>_gains.json.diag`) of
every account of the pass, each own pass's line taking one of the pass's
alike; one problem per symbol, the own passes' first, naming whose row it
is and what to check, which the checklist's
form-export step gives too. Its share-count lines are not read.

Made-up tickers; amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path

from taxjson.lib import checklist as cl
from taxjson.lib import readiness as RD

from _support.filing_checklist_docs import form_export_doc
from _support.filing_checklist_run_project import _ctx, _project

ROW = ("warning: ZZQ.TO ADJUST of 3.00 on 2025-06-30 hits an EMPTY pool — the position was "
       "fully sold before this ADJUST posted")
ROC = ("warning: ZZQ.TO return of capital of 2.50 on 2025-03-12 hits an EMPTY pool — the "
       "position was fully sold before it posted")
STRANDED = ("warning: conservation: ZZQ.TO pool is EMPTY but carries 3.00 of stranded "
            "basis — a row after the position closed")
COUNT = ("warning: conservation: usa share-count mismatch for ZZR: replaying the "
         "transactions gives 78.7500 but the engine's inventory holds 78.0000")
ACROSS = ("in the gains pass across accounts, the one filed, and in no account's own pass "
          "(reports/margin_wash.sum)")


def _work(td, mirrors, own=None, books=None, wash=("margin", "cash")):
    """A work/ folder: each account's wash file and mirror (`mirrors`:
    {account: text}), own-pass diag (`own`) and book's ADJUST rows
    (`books`: {account: [(symbol, date, amount)]})."""
    w = Path(td)
    for a in wash:
        (w / f"{a}_gains_wash.json").write_text("{}")
    for a, text in mirrors.items():
        (w / a).write_text(text) if a.endswith(".diag") else (w / f"{a}_blend.diag").write_text(text)
    for a, text in (own or {}).items():
        (w / f"{a}_gains.json.diag").write_text(text)
    for a, rows in (books or {}).items():
        (w / f"{a}_base.json").write_text(json.dumps({"transactions": [
            {"action": "ADJUST", "symbol": s, "date": d, "net_amount": n} for s, d, n in rows]}))
    return w


class TestWhatOnlyTheFiledPassSays(unittest.TestCase):
    def test_a_row_only_that_pass_says_once_naming_whose(self):
        with tempfile.TemporaryDirectory() as td:
            text = f"note: x\n{ROW}\n{STRANDED}\n{COUNT}\n"
            # cash's row of that day is another amount: not the row
            w = _work(td, {"margin": text, "cash": text},
                      books={"margin": [("ZZQ.TO", "2025-06-30", 3.0)],
                             "cash": [("ZZQ.TO", "2025-06-30", 1.0)]})
            got = RD.conservation_lines([w / "margin_gains_wash.json", w / "cash_gains_wash.json"])
            self.assertEqual(got, [f"ZZQ.TO: margin's ADJUST of 3.00 on 2025-06-30 hits an EMPTY "
                                   f"pool {ACROSS}: that pass holds no ZZQ.TO then, where an "
                                   f"account's own rows do"])
            issue = RD.build(conservation=got)["issues"][0]
            self.assertEqual(issue["fix"], RD.FILED_PASS_FIX)

    def test_a_return_of_capital_and_basis_left_alone(self):
        with tempfile.TemporaryDirectory() as td:
            w = _work(td, {"margin": f"{ROC}\n", "cash": f"{ROC}\n",
                           "margin_cryptoblend.diag": STRANDED.replace("ZZQ.TO", "ZZC") + "\n"},
                      books={"cash": [("ZZQ.TO", "2025-03-12", -2.5)]})
            self.assertEqual(
                [ln.split(" in the gains pass")[0] for ln in
                 RD.conservation_lines([w / "margin_gains_wash.json", w / "cash_gains_wash.json"])],
                ["ZZQ.TO: cash's return of capital of 2.50 on 2025-03-12 hits an EMPTY pool",
                 "ZZC: basis of 3.00 is left on an EMPTY pool"])

    def test_what_an_own_pass_says_stays_the_own_passes(self):
        # A row an own pass strands too (a cost row after that account's
        # sale): the own pass's line, once; the pass across accounts' sum of
        # the own passes' basis is the same problem.
        with tempfile.TemporaryDirectory() as td:
            two = ROW.replace("3.00", "2.00")
            w = _work(td, {"margin": f"{ROW}\n{two}\n{STRANDED.replace('3.00', '5.00')}\n",
                           "cash": f"{ROW}\n{two}\n{STRANDED.replace('3.00', '5.00')}\n"},
                      own={"margin": f"{ROW}\n{STRANDED}\n",
                           "cash": f"{two}\n{STRANDED.replace('3.00', '2.00')}\n"})
            got = RD.conservation_lines([w / "margin_gains_wash.json", w / "cash_gains_wash.json"])
            self.assertEqual([ln.split(" of stranded")[0] for ln in got],
                             ["ZZQ.TO pool is EMPTY but carries 3.00",
                              "ZZQ.TO pool is EMPTY but carries 2.00"])
            self.assertEqual({i["fix"] for i in RD.build(conservation=got)["issues"]},
                             {"tjs audit; check the account's rows for the symbol"})

    def test_two_rows_of_one_text_counted(self):
        # third's row of the same text its own pass strands too, margin's
        # one only the pass across accounts does: the pass says it twice,
        # the own passes once, and the row left is margin's (it read
        # ready, a set holding the line).
        with tempfile.TemporaryDirectory() as td:
            two = f"{ROW}\n{ROW}\n"
            w = _work(td, {"margin": two, "cash": two, "third": two}, own={"third": f"{ROW}\n"},
                      books={"margin": [("ZZQ.TO", "2025-06-30", 3.0)], "cash": [],
                             "third": [("ZZQ.TO", "2025-06-30", 3.0)]},
                      wash=("margin", "cash", "third"))
            paths = [w / f"{a}_gains_wash.json" for a in ("margin", "cash", "third")]
            self.assertEqual([ln.split(" hits")[0] for ln in RD.conservation_lines(paths)],
                             ["ZZQ.TO: margin's ADJUST of 3.00 on 2025-06-30"])
            # Once each in the own passes: none left.
            w = _work(td, {}, own={"margin": f"{ROW}\n", "third": f"{ROW}\n"},
                      wash=("margin", "cash", "third"))
            self.assertEqual(RD.conservation_lines(paths), [])

    def test_not_its_share_count_nor_beside_another_file(self):
        with tempfile.TemporaryDirectory() as td:
            w = _work(td, {"margin": f"{COUNT}\n", "rrsp": f"{ROW}\n"}, wash=("margin",))
            (w / "rrsp_gains.json").write_text("{}")
            self.assertEqual(RD.conservation_lines([w / "margin_gains_wash.json",
                                                    w / "rrsp_gains.json"]), [])

    def test_the_own_passes_lines_stay_whole(self):
        with tempfile.TemporaryDirectory() as td:
            w = _work(td, {}, own={"margin": COUNT + "\n"}, wash=("margin",))
            self.assertEqual(RD.conservation_lines([w / "margin_gains_wash.json"]),
                             [COUNT[len(RD.CONSERVATION_PREFIX):]])


class TestTheChecklistGivesItsFix(unittest.TestCase):
    def test_the_form_export_step(self):
        # The step said "`tjs audit`; check the account's rows for the
        # symbol" of every conservation issue: a row only the filed pass
        # cannot place is no account's rows to audit (backlog TJ-6086).
        own = {"kind": "conservation", "fix": "tjs audit; check the account's rows for the symbol",
               "detail": "ZZQ.TO pool is EMPTY but carries 3.00 of stranded basis — a row after "
                         "the position closed"}
        filed = {"kind": "conservation", "fix": RD.FILED_PASS_FIX,
                 "detail": "ZZQ.TO: margin's ADJUST of 3.00 on 2025-06-30 hits an EMPTY pool " + ACROSS}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _project(root)
            for issues, said in (([filed, own], f"(ZZQ.TO: margin's ADJUST of 3.00 on 2025-06-30 hits an "
                                                 f"EMPTY pool {ACROSS}, and 1 more) — {RD.FILED_PASS_FIX}"),
                                 ([own], "(ZZQ.TO pool is EMPTY but carries 3.00 of stranded basis) — "
                                         "`tjs audit`; check the account's rows for the symbol")):
                with self.subTest(first=issues[0]["fix"][:9]):
                    doc = form_export_doc(rows=[{}], totals={"proceeds_all": 100.0, "gain_all": 10.0},
                                          readiness={"complete": False, "issues": issues})
                    ctx = _ctx(root, {"form-export": (0, json.dumps(doc), ""),
                                      "sum": (0, json.dumps({"accounts": [{"account": "margin",
                                                                           "realized": 10.0}],
                                                             "filing": {"totals": {"proceeds": 100.0,
                                                                                   "gain": 10.0}}}), "")})
                    r = cl.d_form_export(ctx)
                    self.assertEqual(r.status, "attention")
                    self.assertTrue(r.detail.endswith(said), r.detail)


if __name__ == "__main__":
    unittest.main()
