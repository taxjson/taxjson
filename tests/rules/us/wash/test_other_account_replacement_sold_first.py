"""US engine work deferred from the re-audit (owner request): a wash-sale
replacement sold before the loss in another taxable account (A2-0544),
the §355 spin-off per lot (A2-0065), §356 boot per block (A2-0066), and
custody moves between your own taxable accounts that carry the lots
(A2-0032 securities, A2-0003 crypto). Synthetic data only.

Formerly: test_fix_us_engine
"""
import contextlib
import io
import unittest

from tax_rules import rule, rule_absent
from tax_rules.dual import gains_both, tx
from taxjson.rules import ids as R


def _gains(country, book, sheltered=(), **req):
    """One country's pipeline.run_gains (stderr captured)."""
    from taxjson.lib.pipeline import GainsRequest, run_gains
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        res = run_gains(list(book), list(sheltered), [],
                        req=GainsRequest(country=country, taxable=True,
                                         **req), unconverged='caller')
    res["_stderr"] = err.getvalue()
    return res


def _sales(res, **match):
    return [t for t in res["transactions"]
            if t.get("qty") and all(t.get(k) == v for k, v in match.items())]


# ---------------------------------------------------------------- A2-0544
def _sold_replacement_book(rep_buy="2025-03-03", rep_sell="2025-03-05",
                           loss="2025-03-10"):
    """margin buys 100 @50 and sells @30 (a 2,000 loss); account b buys
    100 @30 inside the window and sells them @31 BEFORE the loss."""
    return [tx("BUYSELL", "2025-01-02", "XYZ.US", 100, 5000.0,
               account="margin"),
            tx("BUYSELL", rep_buy, "XYZ.US", 100, 3000.0, account="b"),
            tx("BUYSELL", rep_sell, "XYZ.US", -100, 3100.0, account="b"),
            tx("BUYSELL", loss, "XYZ.US", -100, 3000.0, account="margin")]


class TestReplacementSoldBeforeTheLoss(unittest.TestCase):
    """A2-0544: §1091 has no still-held test — a purchase in another
    taxable account bought and sold before the loss still replaces it;
    the disallowed loss goes into that earlier sale's basis.

    Formerly: test_fix_us_engine.TestReplacementSoldBeforeTheLoss"""

    @rule(R.US_WASH_22)
    @rule_absent(R.US_WASH_22, country="canada")
    def test_us_disallows_and_moves_the_loss_canada_keeps_it(self):
        r = gains_both(_sold_replacement_book(), year=2025)
        us = r["usa"]
        loss = _sales(us, account="margin")[0]
        self.assertAlmostEqual(loss["disallowed_amount"], 2000.0, places=2)
        self.assertAlmostEqual(loss["gain"], 0.0, places=2)
        self.assertEqual(loss["wash_replacements"][0]["sold_before_loss"],
                         "2025-03-05")
        rep = _sales(us, account="b")[0]
        self.assertAlmostEqual(rep["cost"], 5000.0, places=2)
        self.assertAlmostEqual(rep["gain"], -1900.0, places=2)
        self.assertAlmostEqual(us["summary"]["total_gain"], -1900.0,
                               places=2)
        # Canada: the substituted property is not held at day 30
        # (s.54): no superficial loss.
        ca = r["canada"]
        self.assertAlmostEqual(ca["summary"]["total_disallowed"], 0.0)

    @rule(R.US_WASH_22)
    def test_holding_period_of_the_loss_shares_carries_over(self):
        # Loss shares held 2024-01-02 .. 2025-03-10 (433 days): the
        # replacement sold 2025-03-05 becomes long-term.
        book = _sold_replacement_book()
        book[0] = tx("BUYSELL", "2024-01-02", "XYZ.US", 100, 5000.0,
                     account="margin")
        us = _gains("usa", book, year=2025)
        rep = _sales(us, account="b")[0]
        self.assertEqual(rep["term"], "LONG_TERM")

    @rule(R.US_WASH_22)
    def test_partial_match_splits_the_earlier_sale(self):
        # b bought 200 and sold them; only 100 replace the loss.
        book = [tx("BUYSELL", "2025-01-02", "XYZ.US", 100, 5000.0,
                   account="margin"),
                tx("BUYSELL", "2025-03-03", "XYZ.US", 200, 6000.0,
                   account="b"),
                tx("BUYSELL", "2025-03-05", "XYZ.US", -200, 6200.0,
                   account="b"),
                tx("BUYSELL", "2025-03-10", "XYZ.US", -100, 3000.0,
                   account="margin")]
        us = _gains("usa", book, year=2025)
        rows = _sales(us, account="b")
        self.assertEqual(sorted(round(r["qty"]) for r in rows), [100, 100])
        bumped = [r for r in rows if r.get("wash_basis_added")]
        self.assertEqual(len(bumped), 1)
        self.assertAlmostEqual(bumped[0]["cost"], 5000.0, places=2)
        # b: +200 on its round trip, less the 2,000 moved into it;
        # margin's loss is disallowed.
        self.assertAlmostEqual(us["summary"]["total_gain"], -1800.0,
                               places=2)

    @rule(R.US_WASH_22)
    def test_replacement_sold_at_a_disallowed_loss_is_flagged(self):
        # b's own sale is a loss washed by b's rebuy: not matched again.
        book = [tx("BUYSELL", "2025-01-02", "XYZ.US", 100, 5000.0,
                   account="margin"),
                tx("BUYSELL", "2025-03-03", "XYZ.US", 100, 3000.0,
                   account="b"),
                tx("BUYSELL", "2025-03-05", "XYZ.US", -100, 2900.0,
                   account="b"),
                tx("BUYSELL", "2025-03-06", "XYZ.US", 100, 2900.0,
                   account="b"),
                tx("BUYSELL", "2025-03-10", "XYZ.US", -100, 3000.0,
                   account="margin")]
        us = _gains("usa", book, year=2025)
        self.assertIn("check this wash sale by hand", us["_stderr"])
        b_sale = _sales(us, account="b")[0]
        self.assertFalse(b_sale.get("wash_basis_added"))

    @rule(R.US_WASH_22)
    def test_filed_lock_preserves_the_replacement_disposition_year(self):
        book = _sold_replacement_book(rep_buy="2025-12-15",
                                      rep_sell="2025-12-17",
                                      loss="2026-01-05")
        unlocked = _gains("usa", book)
        rep = _sales(unlocked, account="b")[0]
        self.assertAlmostEqual(rep["gain"], -1900.0, places=2)
        self.assertIn("amendment (Form 1040-X)", unlocked["_stderr"])
        locked = _gains("usa", book, locked_years=(2025,))
        rep = _sales(locked, account="b")[0]
        self.assertAlmostEqual(rep["gain"], -1900.0, places=2)
        self.assertTrue(rep.get("wash_basis_added"))
        self.assertEqual(locked["transactions"], unlocked["transactions"])
        moved = [t for t in locked["transactions"] if t.get("deemed")]
        self.assertEqual(moved, [])
        self.assertIn("ATTENTION: wash sale reaches a filed year",
                      locked["_stderr"])
        self.assertIn("1040-X", locked["_stderr"])
        # Corrected 2025: 3100 proceeds less 3000 + 2000 wash basis.
        # 2026: its 2000 loss is disallowed, with no synthetic recovery.
        y25 = _gains("usa", book, locked_years=(2025,), year=2025)
        y26 = _gains("usa", book, locked_years=(2025,), year=2026)
        self.assertAlmostEqual(y25["summary"]["total_gain"], -1900.0,
                               places=2)
        self.assertAlmostEqual(y26["summary"]["total_gain"], 0.0,
                               places=2)

    @rule(R.US_WASH_22)
    def test_locked_year_flags_are_us_only(self):
        import tempfile
        from pathlib import Path
        from taxjson.lib.filed_locks import locked_year_flags
        from taxjson.lib.country import flag_country_problems
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "filed").mkdir()
            (root / "filed" / "2025.json").write_text('{"year": 2025}')
            # Each lock's file too: retain the filed figures for comparison
            # with corrected calculations (backlog TJ-0463).
            self.assertEqual(locked_year_flags(root, {"country": "usa"}),
                             ["--locked-year", "2025", "--locked-record",
                              str(root / "filed" / "2025.json")])
            self.assertEqual(locked_year_flags(root,
                                               {"country": "canada"}), [])
        self.assertTrue(flag_country_problems(
            "canada", {"--locked-year": [2025]}, tool="taxjson-gains"))


if __name__ == "__main__":
    unittest.main()
