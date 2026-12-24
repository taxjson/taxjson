"""An elected exchange acquires its received shares; a rename does not.

Made-up shares and amounts only (TJ-4992 / ITA s.85.1(5), s.54).
"""
import contextlib
import io
import unittest

from tax_rules import rule
from taxjson.lib.pipeline import GainsRequest, run_gains
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R


def trade(day, symbol, quantity, amount, account="a"):
    return TaxTransaction(action="BUYSELL", date=day, date_settle=day,
                          symbol=symbol, quantity=quantity, net_amount=amount,
                          price=abs(amount / quantity), currency="CAD", account=account)


def exchange(day="2025-01-25", ratio=1, account="a", election="rollover_s_85_1_5"):
    return TaxTransaction(action="SPLIT", date=day, date_settle=day,
                          symbol="OLD.TO", symbol_new="SYN.TO", quantity=ratio,
                          currency="CAD", account=account, corp_election=election,
                          corp_event_id="20250125-old-syn-demo")


def run(book, sheltered=(), affiliated=()):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        result = run_gains(book, list(sheltered), list(affiliated),
                           req=GainsRequest(country="canada", year=2025, taxable=True), unconverged='caller')
    return result, err.getvalue()


def gains(result):
    return [(r["date"], r["symbol"], round(float(r["gain"]), 2))
            for r in result["transactions"]]


class TestShareExchangeReplacements(unittest.TestCase):
    @rule(R.CA_SL_05, R.CA_SL_07)
    def test_acquirers_shares_do_not_replace_old_company_shares(self):
        result, _ = run([trade("2024-11-06", "OLD.TO", 200, -200),
                         trade("2025-01-20", "OLD.TO", -100, 80), exchange()])
        self.assertEqual(gains(result), [("2025-01-20", "OLD.TO", -20)])

    @rule(R.CA_SL_01, R.CA_SL_07, R.CA_SL_09)
    def test_exchange_defers_loss_into_received_shares(self):
        book = [trade("2024-11-06", "OLD.TO", 100, -50),
                trade("2024-11-07", "SYN.TO", 100, -100),
                trade("2025-01-20", "SYN.TO", -100, 80), exchange(),
                trade("2025-04-01", "SYN.TO", -100, 50)]
        result, said = run(book)
        self.assertEqual(gains(result), [("2025-01-20", "SYN.TO", 0),
                                         ("2025-04-01", "SYN.TO", -20)])
        self.assertNotIn("share exchange:", said)
        self.assertEqual(book[3].quantity, 1)
        self.assertEqual(book[3].symbol, "OLD.TO")

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_SL_09)
    def test_ratio_counts_received_units_and_merges_existing_pool(self):
        book = [trade("2024-11-06", "OLD.TO", 20, -50),
                trade("2024-11-07", "SYN.TO", 150, -150),
                trade("2025-01-20", "SYN.TO", -100, 80), exchange(ratio=2),
                trade("2025-04-01", "SYN.TO", -90, 100)]
        result, _ = run(book)
        self.assertEqual(gains(result), [("2025-01-20", "SYN.TO", -12),
                                         ("2025-04-01", "SYN.TO", -8)])

    @rule(R.CA_SL_07, R.CA_SL_09)
    def test_registered_exchange_denies_without_taxable_basis_bump(self):
        book = [trade("2024-11-07", "SYN.TO", 100, -100),
                trade("2025-01-20", "SYN.TO", -100, 80)]
        plan = [trade("2024-11-06", "OLD.TO", 100, -50, "plan"),
                exchange(account="plan", election="sheltered_default")]
        result, said = run(book, sheltered=plan)
        self.assertEqual(gains(result), [("2025-01-20", "SYN.TO", 0)])
        self.assertNotIn("share exchange:", said)
        self.assertEqual(result["transactions"][0]["permanently_disallowed"], 20)

    @rule(R.CA_SL_07, R.CA_SL_09, R.CA_SL_10)
    def test_exchange_before_loss_adds_cost_after_loss_sale(self):
        result, _ = run([trade("2024-11-06", "OLD.TO", 100, -50),
                         trade("2024-11-07", "SYN.TO", 100, -100),
                         exchange("2025-01-10"),
                         trade("2025-01-20", "SYN.TO", -100, 60),
                         trade("2025-04-01", "SYN.TO", -100, 75)])
        self.assertEqual(gains(result), [("2025-01-20", "SYN.TO", 0),
                                         ("2025-04-01", "SYN.TO", -15)])

    @rule(R.CA_SL_02, R.CA_SL_07)
    def test_window_edges_and_held_at_day30(self):
        for day, exit_day, denied in (("2024-12-21", "2025-04-01", True),
                                     ("2024-12-20", "2025-04-01", False),
                                     ("2025-02-19", "2025-04-01", True),
                                     ("2025-02-20", "2025-04-01", False),
                                     ("2025-01-25", "2025-02-19", False),
                                     ("2025-01-25", "2025-02-20", True)):
            with self.subTest(day=day, exit_day=exit_day):
                book = [trade("2024-11-06", "OLD.TO", 100, -100),
                        trade("2024-11-07", "SYN.TO", 100, -100), exchange(day),
                        trade("2025-01-20", "SYN.TO", -100, 80),
                        trade(exit_day, "SYN.TO", -100, 100)]
                result, _ = run(book)
                self.assertEqual(result["transactions"][0]["disallowed_amount"],
                                 20 if denied else 0)

    @rule(R.CA_SL_07, R.CA_SL_09)
    def test_loss_and_exchange_in_different_taxable_accounts(self):
        result, _ = run([trade("2024-11-06", "OLD.TO", 100, -50, "b"),
                         trade("2024-11-07", "SYN.TO", 100, -100),
                         trade("2025-01-20", "SYN.TO", -100, 80),
                         exchange(account="b"),
                         trade("2025-04-01", "SYN.TO", -100, 50, "b")])
        self.assertEqual(gains(result), [("2025-01-20", "SYN.TO", 0),
                                         ("2025-04-01", "SYN.TO", -20)])
        trigger = result["transactions"][0]["wash_trigger"]
        self.assertEqual(trigger["trigger_account"], "b")
        self.assertEqual(trigger["trigger_qty"], 100)
        self.assertEqual(trigger["trigger_kind"], "share_exchange")

    @rule(R.CA_SL_07, R.CA_SL_09, R.CA_SL_10)
    def test_deduplicated_exchange_keeps_each_holders_acquisition(self):
        own = [trade("2024-11-06", "OLD.TO", 40, -20),
               trade("2024-11-07", "SYN.TO", 100, -100),
               trade("2025-01-20", "SYN.TO", -100, 80), exchange(),
               trade("2025-04-01", "SYN.TO", -40, 20)]
        plan = [trade("2024-11-06", "OLD.TO", 60, -30, "plan"),
                exchange(account="plan", election="sheltered_default")]
        result, _ = run(own, sheltered=plan)
        self.assertEqual(gains(result), [("2025-01-20", "SYN.TO", 0),
                                         ("2025-04-01", "SYN.TO", -8)])
        sale = result["transactions"][0]
        self.assertEqual(sale["permanently_disallowed"], 12)
        self.assertEqual(len(set(sale["replacement_lot_ids"])), 2)
        triggers = [r for r in sale["wash_window"]["transactions"] if r["role"] == "trigger"]
        self.assertEqual({r["account"] for r in triggers}, {"a", "plan"})
        self.assertEqual({r["qty"] for r in triggers}, {40, 60})
        self.assertEqual({r["source_tx_id"] for r in triggers}, {own[3].id})

    @rule(R.CA_SL_04, R.CA_SL_09)
    def test_affiliated_holder_receives_its_own_acquisition(self):
        result, _ = run([trade("2024-11-07", "SYN.TO", 100, -100),
                         trade("2025-01-20", "SYN.TO", -100, 80)],
                        affiliated=[trade("2024-11-06", "OLD.TO", 100, -50, "partner"),
                                    exchange(account="partner")])
        sale = result["transactions"][0]
        self.assertEqual(sale["gain"], 0)
        self.assertEqual(sale["permanently_disallowed"], 20)
        self.assertTrue(sale["wash_trigger"]["trigger_affiliated"])

    @rule(R.CA_SL_07, R.CA_SL_09)
    def test_same_day_sale_after_exchange_uses_added_cost(self):
        receipt = exchange()
        sold = trade("2025-01-25", "SYN.TO", -50, 35)
        result, _ = run([trade("2024-11-06", "OLD.TO", 100, -50),
                         trade("2024-11-07", "SYN.TO", 100, -100),
                         trade("2025-01-20", "SYN.TO", -100, 80), receipt, sold,
                         trade("2025-04-01", "SYN.TO", -50, 30)])
        self.assertEqual(gains(result), [("2025-01-20", "SYN.TO", -10),
                                         ("2025-01-25", "SYN.TO", 5),
                                         ("2025-04-01", "SYN.TO", 0)])

    @rule(R.CA_SL_07)
    def test_no_long_received_acquires_nothing(self):
        for old_quantity in (0, -100):
            with self.subTest(old_quantity=old_quantity):
                book = ([trade("2024-11-06", "OLD.TO", old_quantity, 50)]
                        if old_quantity else [])
                result, _ = run(book + [trade("2024-11-07", "SYN.TO", 100, -100),
                                         trade("2025-01-20", "SYN.TO", -100, 80), exchange()])
                self.assertEqual(result["transactions"][0]["disallowed_amount"], 0)

    @rule(R.CA_SL_07, R.CA_SL_09)
    def test_a_later_pure_rename_preserves_received_property_identity(self):
        rename = TaxTransaction(action="SPLIT", date="2025-02-01", symbol="SYN.TO",
                                symbol_new="NEW.TO", quantity=2, currency="CAD", account="a",
                                corp_election="rename")
        result, _ = run([trade("2024-11-06", "OLD.TO", 100, -50),
                         trade("2024-11-07", "SYN.TO", 100, -100),
                         trade("2025-01-20", "SYN.TO", -100, 80), exchange(), rename,
                         trade("2025-04-01", "NEW.TO", -200, 50)])
        self.assertEqual(gains(result), [("2025-01-20", "SYN.TO", 0),
                                         ("2025-04-01", "NEW.TO", -20)])

    @rule(R.CA_SL_07)
    def test_missing_taxable_event_refuses_instead_of_using_registered_cost(self):
        book = [trade("2024-11-06", "OLD.TO", 100, -50),
                trade("2024-11-07", "SYN.TO", 100, -100),
                trade("2025-01-20", "SYN.TO", -100, 80)]
        plan = [trade("2024-11-06", "OLD.TO", 100, -50, "plan"),
                exchange(account="plan", election="sheltered_default")]
        with self.assertRaisesRegex(ValueError, "taxable books hold.*no exchange row"):
            run(book, sheltered=plan)

    @rule(R.CA_SL_07)
    def test_taxable_books_that_sell_the_old_shares_that_day_are_not_refused(self):
        """A registered account's exchange row beside taxable books that booked the
        merger as a sale and a purchase (a taxable disposition, or rows by hand): the
        taxable rows move the taxable units (the code review of 2026-11-29)."""
        book = [trade("2024-11-06", "OLD.TO", 100, -100),
                trade("2025-01-25", "OLD.TO", -100, 120),
                trade("2025-01-25", "SYN.TO", 100, -120),
                trade("2024-06-03", "ZZQ.TO", 10, -50),
                trade("2025-03-03", "ZZQ.TO", -10, 25)]
        plan = [trade("2024-11-06", "OLD.TO", 100, -50, "plan"),
                exchange(account="plan", election="sheltered_default")]
        result, _ = run(book, sheltered=plan)
        self.assertEqual(gains(result), [("2025-01-25", "OLD.TO", 20),
                                         ("2025-03-03", "ZZQ.TO", -25)])

    @rule(R.CA_SL_07)
    def test_taxable_books_that_sell_only_part_that_day_are_still_refused(self):
        plan = [trade("2024-11-06", "OLD.TO", 10, -5, "plan"),
                exchange(account="plan", election="sheltered_default")]
        for sold in ([trade("2025-01-25", "OLD.TO", -1, 1.2)],
                     [trade("2025-01-25", "OLD.TO", -5, 6, "b")],
                     [trade("2025-01-25", "OLD.TO", -100, 120),
                      trade("2025-01-25", "OLD.TO", 100, -120)]):
            with self.subTest(sold=len(sold)):
                book = [trade("2024-11-06", "OLD.TO", 100, -100),
                        trade("2024-11-07", "SYN.TO", 100, -100),
                        trade("2025-01-20", "SYN.TO", -100, 80)] + sold
                with self.assertRaisesRegex(ValueError, "no exchange row"):
                    run(book, sheltered=plan)

    @rule(R.CA_SL_07, R.CA_SL_09)
    def test_taxable_fact_names_its_event_account_and_pooled_scope(self):
        for old_a in (0, 40):
            with self.subTest(old_a=old_a):
                book = [trade("2024-10-01", "OLD.TO", 10, -10),
                        trade("2024-10-02", "OLD.TO", -10, 10),
                        trade("2024-11-06", "OLD.TO", 100, -50, "b"),
                        trade("2024-11-07", "SYN.TO", 100, -100),
                        trade("2025-01-20", "SYN.TO", -100, 80),
                        exchange(account="b")]
                if old_a:
                    book.append(trade("2024-11-06", "OLD.TO", old_a, -20))
                result, _ = run(book)
                trigger = result["transactions"][0]["wash_trigger"]
                self.assertEqual(trigger["trigger_account"], "b")
                self.assertEqual(trigger["trigger_scope"], "taxable_pool")
                self.assertEqual(trigger["trigger_qty"], 100 + old_a)

    @rule(R.CA_SL_07)
    def test_pure_rename_and_empty_election_acquire_nothing(self):
        for election in ("rename", ""):
            with self.subTest(election=election):
                result, _ = run([
                    trade("2024-11-06", "OLD.TO", 100, -50),
                    trade("2024-11-07", "SYN.TO", 100, -100),
                    trade("2025-01-20", "SYN.TO", -100, 80),
                    exchange(election=election)])
                self.assertEqual(gains(result), [("2025-01-20", "SYN.TO", -20)])
