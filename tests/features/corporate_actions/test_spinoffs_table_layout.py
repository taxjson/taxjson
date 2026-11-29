"""`tjs spinoffs` as a table per account (TJ-5494). Made-up tickers and amounts."""
import unittest

from taxjson.lib import corp_views as CV

class TestSpinoffsLayout(unittest.TestCase):
    """`tjs spinoffs` as a table per account (the owner's request of 2026-11-29,
    TJ-5494): what an election means is said once, a registered account's "no tax
    effect" on its heading, a flag's reason under its own spin-off."""

    def item(self, account, child, **kw):
        base = dict(date="2025-03-03", account=account, parent="PRNT.TO", child=child,
                    ratio="0.1 new per share (1 for 10)", flags=[], sheltered=False,
                    election="taxable_deemed_dividend", fmv_per_share=2.5,
                    fmv_currency="CAD", currency="CAD", value_from_broker=True,
                    income=25.0, new_qty=10, new_cost=25.0, held_now=10,
                    why=[CV._FMV_ELECTIONS["taxable_deemed_dividend"]])
        return dict(base, **kw)

    def test_meaning_once_registered_on_the_heading_flag_under_its_row(self):
        meaning = CV._FMV_ELECTIONS["taxable_deemed_dividend"]
        doc = {"stale": [], "spinoffs": [
            self.item("margin", "KIDA.TO"),
            self.item("margin", "KIDB.TO", flags=["ZERO-VALUE"], fmv_per_share=0,
                      why=[meaning, "booked at $0"]),
            self.item("tfsa", "KIDA.TO", sheltered=True,
                      why=["registered account: no tax effect", meaning])]}
        lines = CV.render_spinoffs(doc, width_=0)
        text = "\n".join(lines)
        self.assertEqual(lines[0], "SPIN-OFFS: 3 in the books")
        self.assertEqual(text.count(meaning), 1)
        self.assertEqual(text.count("no tax effect"), 1)
        self.assertIn("ACCOUNT tfsa (1), registered account: no tax effect", text)
        self.assertIn("- 2025-03-03 PRNT.TO → KIDB.TO [ZERO-VALUE]: booked at $0", text)
        self.assertIn("taxable_deemed_dividend !", text)
        self.assertIn("! flagged: its line below says why.", text)
        self.assertIn("1 spin-off(s) need attention.", text)
        header = next(ln for ln in lines if ln.lstrip().startswith("DATE"))
        self.assertEqual(header.split(), ["DATE", "PARENT", "→", "CHILD", "RATIO", "ELECTION",
                                          "VALUE/SHARE", "INCOME", "NEW", "COST", "HELD"])
        self.assertLessEqual(max(map(len, lines[:lines.index("ACCOUNT tfsa (1), registered "
                                                             "account: no tax effect")])), 117)

    def test_a_narrow_terminal_stacks_the_rows_and_keeps_every_column(self):
        doc = {"stale": [], "spinoffs": [self.item("margin", "KIDA.TO")]}
        text = "\n".join(CV.render_spinoffs(doc, width_=80)).lower()
        for column in ("ratio", "election", "value/share", "income", "new", "cost", "held"):
            self.assertIn(column, text)

    def test_none_in_the_books(self):
        lines = CV.render_spinoffs({"stale": [], "spinoffs": []}, width_=0)
        self.assertEqual(lines[0], "SPIN-OFFS")
        self.assertIn("None in the books.", lines)


if __name__ == "__main__":
    unittest.main()
