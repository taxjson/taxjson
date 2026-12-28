"""An amended slip placed under a broker account, beside a table of no
broker account it may amend, is listed, never added beside it (TJ-1353).

`slip-audit --import-cra` matched an amended slip to the table it amends
by the broker account (its key) alone: a table of no key was never its
original, so the amended slip was added beside it, and the audit, which
groups slips by broker account, counted both. As for the same figures
(TJ-1277), it is said: which slip it amends is the person's to tell.

Synthetic data only: made-up issuers and broker-account keys.
"""
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from taxjson.lib import cra_slips as CS
from _support.ca_slip_import import _existing
from _support.ca_slip_rows import QT

KEY = "m" * 10


def _pl(boxes=None, status="amended", issuer=QT, currency="CAD",
        name="t5a.pdf"):
    return CS.Placement(CS.CraSlip(name, 2025, "T5", status, issuer,
                                   boxes=boxes or {"13": 950.0},
                                   currency=currency),
                        account="margin")


@rule(R.CA_SLIP_04)
class KeyedAmendedSlipBesideAKeylessTable(unittest.TestCase):

    def test_the_entrys_case_is_listed_and_not_added(self):
        pl = _pl()
        plan = CS.plan_import([(pl, KEY)],
                              [_existing(boxes={"13": 900.0}, keys=())])
        self.assertEqual(plan.add, [])
        self.assertEqual(plan.replace, [])
        self.assertEqual(len(plan.notes), 1)
        note = plan.notes[0]
        self.assertIn("t5a.pdf (amended)", note)
        self.assertIn("may amend [[slip]] #1", note)
        self.assertIn("names no broker account", note)
        self.assertIn("not imported", note)
        self.assertIn("--import-cra FOLDER", note)

    def test_an_amended_keyless_table_of_other_figures_is_listed_too(self):
        # The issuer's next amendment of a slip slips.toml holds amended.
        plan = CS.plan_import([(_pl(), KEY)],
                              [_existing(boxes={"13": 900.0}, keys=(),
                                         status="amended")])
        self.assertEqual(plan.add, [])
        self.assertIn("may amend [[slip]] #1", plan.notes[0])

    def test_its_own_keyed_original_is_replaced_as_before(self):
        # The table of its key is the one it amends; a table of no key
        # beside it is another broker account's.
        pl = _pl()
        mine = _existing(index=1, boxes={"13": 900.0}, keys=(KEY,))
        loose = _existing(index=2, boxes={"13": 700.0}, keys=())
        plan = CS.plan_import([(pl, KEY)], [mine, loose])
        self.assertEqual(plan.add, [])
        self.assertEqual([(e.index, k) for e, _p, k in plan.replace],
                         [(1, KEY)])
        self.assertEqual(plan.notes, [])

    def test_an_original_of_other_figures_is_added_as_before(self):
        # Two originals of other figures are two slips (another broker
        # account's); an original amends nothing.
        pl = _pl(status="original")
        plan = CS.plan_import([(pl, KEY)],
                              [_existing(boxes={"13": 900.0}, keys=())])
        self.assertEqual(plan.add, [(pl, KEY)])
        self.assertEqual(plan.notes, [])

    def test_another_issuers_keyless_table_is_no_match(self):
        pl = _pl()
        plan = CS.plan_import([(pl, KEY)],
                              [_existing(boxes={"13": 900.0}, keys=(),
                                         issuer="SYNTHETIC TRUST CO")])
        self.assertEqual(plan.add, [(pl, KEY)])
        self.assertEqual(plan.notes, [])

    def test_a_keyless_table_of_another_currency_is_no_match(self):
        pl = _pl(currency="USD")
        plan = CS.plan_import([(pl, KEY)],
                              [_existing(boxes={"13": 900.0}, keys=())])
        self.assertNotIn("may amend [[slip]] #1",
                         " ".join(plan.notes))
        self.assertEqual(plan.add, [(pl, KEY)])

    def test_the_same_figures_keep_their_own_note(self):
        # TJ-1277's case: equal figures and status say "the same figures".
        plan = CS.plan_import([(_pl(), KEY)],
                              [_existing(boxes={"13": 950.0}, keys=(),
                                         status="amended")])
        self.assertEqual(plan.add, [])
        self.assertIn("the same figures as [[slip]] #1", plan.notes[0])

    def test_a_typed_keyless_table_is_given_its_broker_account(self):
        # No file to import again for a table typed in: its fix is its
        # broker_account.
        plan = CS.plan_import([(_pl(), KEY)],
                              [_existing(boxes={"13": 900.0}, keys=(),
                                         imported=False)])
        self.assertEqual(plan.add, [])
        note = plan.notes[0]
        self.assertIn("may amend [[slip]] #1, typed with no broker "
                      "account; not imported", note)
        self.assertIn("give it its `broker_account`", note)
        self.assertNotIn("import both files together", note)

    def test_an_amended_slip_imported_with_its_original_is_added(self):
        # It amends the original beside it in the import, whose figures
        # are not the keyless table's: added, the original replaced, and
        # nothing said against the table.
        orig = _pl(boxes={"13": 900.0}, status="original", name="t5.pdf")
        amended = _pl()
        plan = CS.plan_import([(orig, KEY), (amended, KEY)],
                              [_existing(boxes={"13": 700.0}, keys=())])
        self.assertEqual(plan.add, [(amended, KEY)])
        self.assertEqual(len(plan.superseded), 1)
        self.assertEqual(plan.notes, [])

    def test_a_slip_of_no_key_amends_the_keyless_table_as_before(self):
        pl = _pl()
        plan = CS.plan_import([(pl, "")],
                              [_existing(boxes={"13": 900.0}, keys=())])
        self.assertEqual(plan.add, [])
        self.assertEqual([e.index for e, _p, _k in plan.replace], [1])


if __name__ == "__main__":
    unittest.main()
