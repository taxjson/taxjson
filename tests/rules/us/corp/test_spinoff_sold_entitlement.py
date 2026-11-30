"""US-040: Reg. 1.358-2 allocates basis from the actual entitled shares."""
import contextlib
import io
import unittest

from tax_rules import rule
from tax_rules.dual import tx
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.lib.corp_actions import CorporateAction, resolve_event
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R


def _spin(*, ex=True, parent_qty=10):
    event = CorporateAction(
        date="2025-06-16", time="09:30:00", action_type="spinoff",
        source_symbol="PAR.US", target_symbol="NEW.US", source_isin="",
        target_isin="", ratio_new=1, ratio_old=10, qty_disposed=0,
        qty_received=1, fmv=0, currency="USD", target_currency="USD",
        account="margin", event_id="synthetic-spin", record_date="2025-06-02")
    with contextlib.redirect_stderr(io.StringIO()):
        rows = resolve_event(event, "tax_free_355", country="usa",
                             hints={"allocated_acb": 10})
    for row in rows:
        if row["action"] == "BUYSELL" and ex:
            row["ex_date"] = "2025-06-02"
        if row["action"] == "ADJUST":
            row["corp_parent_qty"] = parent_qty
    return [TaxTransaction(**row) for row in rows]


def _run(book):
    with contextlib.redirect_stderr(io.StringIO()):
        return USATaxRules().compute_gains(book, per_account_basis=True)


@rule(R.US_CORP_07)
class TestSoldEntitlement(unittest.TestCase):
    def test_sold_parent_funds_child_and_later_purchase_keeps_basis(self):
        book = [tx("BUYSELL", "2023-01-10", "PAR.US", 10, 100),
                tx("BUYSELL", "2025-06-10", "PAR.US", 10, 300),
                tx("BUYSELL", "2025-06-12", "PAR.US", -10, 200)]
        result = _run(book + _spin() + [
            tx("BUYSELL", "2025-07-03", "NEW.US", -1, 20)])
        parent, child = result["transactions"]
        self.assertEqual((parent["cost"], parent["gain"]), (90, 110))
        self.assertEqual((child["cost"], child["gain"], child["term"],
                          child["acquired_date"]),
                         (10, 10, "LONG_TERM", "2023-01-10"))
        self.assertEqual(result["inventory"][0]["total_cost"], 300)

    def test_partial_sale_and_held_lot_share_allocation(self):
        for ex in (True, False):
            with self.subTest(explicit_ex=ex):
                result = _run([
                    tx("BUYSELL", "2023-01-10", "PAR.US", 10, 100),
                    tx("BUYSELL", "2025-06-12", "PAR.US", -5, 100),
                    *_spin(ex=ex)])
                self.assertEqual(result["transactions"][0]["cost"], 45)
                held = {r["symbol"]: r["total_cost"] for r in result["inventory"]}
                self.assertEqual(held, {"PAR.US": 45, "NEW.US": 10})
                self.assertEqual(sum(held.values()) + 45, 100)

    def test_all_entitled_sold_and_no_parent_held(self):
        result = _run([tx("BUYSELL", "2023-01-10", "PAR.US", 10, 100),
                       tx("BUYSELL", "2025-06-12", "PAR.US", -10, 200),
                       *_spin()])
        self.assertEqual(result["transactions"][0]["cost"], 90)
        self.assertEqual([(r["symbol"], r["total_cost"]) for r in result["inventory"]],
                         [("NEW.US", 10)])

    def test_existing_wash_on_sold_parent_requires_reconciliation(self):
        # The June sale loses 20, replaced by a June purchase. Moving 10
        # of basis also changes that wash allocation: do not silently keep it.
        with self.assertRaisesRegex(ValueError, "wash adjustment.*unknown basis"):
            _run([tx("BUYSELL", "2023-01-10", "PAR.US", 10, 100),
                  tx("BUYSELL", "2025-06-12", "PAR.US", -10, 80),
                  tx("BUYSELL", "2025-06-13", "PAR.US", 10, 80),
                  *_spin()])

    def test_unrelated_short_opened_after_entitlement_does_not_erase_it(self):
        result = _run([tx("BUYSELL", "2023-01-10", "PAR.US", 10, 100),
                       tx("BUYSELL", "2025-06-12", "PAR.US", -15, 300),
                       *_spin(),
                       tx("BUYSELL", "2025-07-03", "NEW.US", -1, 20)])
        parent, child = result["transactions"]
        self.assertEqual((parent["qty"], parent["cost"]), (10, 90))
        self.assertAlmostEqual(parent["gain"], 110)
        self.assertEqual((child["cost"], child["gain"], child["term"]),
                         (10, 10, "LONG_TERM"))


    def test_ex_date_with_no_entitled_sale_reads_the_held_lots_as_before(self):
        def run(book):
            said = io.StringIO()
            with contextlib.redirect_stderr(said):
                result = USATaxRules().compute_gains(
                    book, per_account_basis=True, lots_at="2025-12-31")
            return result, said.getvalue()
        # Every lot is a late one: said so, not "no long lots".
        result, said = run([tx("BUYSELL", "2025-06-05", "PAR.US", 10, 100),
                            *_spin()])
        self.assertIn("every share held that day was bought on or after", said)
        self.assertNotIn("finds no long PAR.US lots", said)
        child = next(r for r in result["lots_at"] if r["symbol"] == "NEW.US")
        self.assertEqual((child["basis"], child["holding_start"]),
                         (10, "2025-06-05"))
        # A late lot beside an entitled one is named as keeping its basis.
        result, said = run([tx("BUYSELL", "2023-01-10", "PAR.US", 10, 100),
                            tx("BUYSELL", "2025-06-05", "PAR.US", 10, 300),
                            *_spin()])
        self.assertIn("are not entitled and keep their own basis", said)
        self.assertEqual(sorted(r["basis"] for r in result["lots_at"]),
                         [10, 90, 300])


if __name__ == "__main__":
    unittest.main()
