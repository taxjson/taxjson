"""US-001/002/003: acquisition identity, loss priority and merger units.

Expected results come from Rev. Rul. 56-602 and Reg. 1.1091-1(b)-(e).
Every book is synthetic; account names and row batching are not tax facts.
"""
import contextlib
import io
import json
import tempfile
import unittest

from tax_rules import rule, rule_absent
from tax_rules.dual import cli, gains_both, projects_both, tx
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.lib.row_types import LOT_MOVE_TYPE
from taxjson.rules import ids as R


def trade(day, quantity, amount, account="margin", symbol="SYN.US", **kw):
    return tx("BUYSELL", day, symbol, quantity, amount, account=account, **kw)


def calculate(rows, **kw):
    with contextlib.redirect_stderr(io.StringIO()):
        return USATaxRules().compute_gains(
            rows, per_account_basis=True, lots_at="2026-12-31", **kw)


@rule(R.US_WASH_17)
class TestAcquisitionIdentity(unittest.TestCase):
    def test_partial_sale_of_only_purchase_does_not_wash_itself(self):
        result = calculate([trade("2025-03-09", 5, 60),
                            trade("2025-03-14", -3, 27)])
        sale, = result["transactions"]
        held, = result["lots_at"]
        self.assertEqual((sale["gain"], sale["disallowed_amount"]), (-9, 0))
        self.assertEqual((held["qty"], held["basis"], held["holding_start"]),
                         (2, 24, "2025-03-09"))

    def test_fills_of_one_order_are_one_purchase(self):
        # How the broker filled the buy never decides the loss (TJ-5591):
        # same account, security, day and second is one order.
        def book(*buys):
            result = calculate(list(buys) + [
                trade("2025-03-14", -100, 700, time="10:00:00")])
            sale = result["transactions"]
            return (sum(r["gain"] for r in sale),
                    sum(r["disallowed_amount"] for r in sale),
                    sorted(r["basis"] for r in result["lots_at"]))
        one = book(trade("2025-03-09", 200, 2000, time="10:00:00"))
        two = book(trade("2025-03-09", 100, 1000, time="10:00:00"),
                   trade("2025-03-09", 100, 1000, time="10:00:00"))
        self.assertEqual(one, (-300, 0, [1000]))
        self.assertEqual(two, one)
        # Another second, another account or no clock time: a separate
        # purchase, which still replaces.
        for buys in ((trade("2025-03-09", 100, 1000, time="10:00:00"),
                      trade("2025-03-09", 100, 1000, time="11:00:00")),
                     (trade("2025-03-09", 100, 1000, time="10:00:00"),
                      trade("2025-03-09", 100, 1000, "other", time="10:00:00")),
                     (trade("2025-03-09", 100, 1000, time=""),
                      trade("2025-03-09", 100, 1000, time=""))):
            with self.subTest(buys=[(b.account, b.time) for b in buys]):
                self.assertEqual(book(*buys), (0, 300, [1300]))

    def test_retained_origin_does_not_consume_a_separate_purchase(self):
        result = calculate([trade("2025-03-09", 5, 60),
                            trade("2025-03-14", -3, 27),
                            trade("2025-03-20", 1, 10)])
        sale, = result["transactions"]
        self.assertEqual((sale["gain"], sale["disallowed_amount"]), (-6, 3))
        self.assertEqual([r["basis"] for r in result["lots_at"]], [24, 13])

    def test_origin_survives_partial_transfer_and_split(self):
        rows = [trade("2025-03-09", 5, 60, "sender"),
                tx("TRANSFER", "2025-03-10", "SYN.US", -3, 0,
                   account="sender", type=LOT_MOVE_TYPE,
                   description="own-account move #1: sender -> receiver"),
                tx("TRANSFER", "2025-03-10", "SYN.US", 3, 0,
                   account="receiver", type=LOT_MOVE_TYPE,
                   description="own-account move #1: sender -> receiver"),
                tx("SPLIT", "2025-03-12", "SYN.US", 2, 0, account="sender"),
                trade("2025-03-14", -6, 27, "receiver")]
        result = calculate(rows)
        sale, = result["transactions"]
        held, = result["lots_at"]
        self.assertEqual((sale["gain"], sale["disallowed_amount"]), (-9, 0))
        self.assertEqual((held["qty"], held["basis"]), (4, 24))

    @rule_absent(R.US_WASH_17, country="canada")
    def test_country_rules_remain_separate(self):
        result = gains_both([trade("2025-03-09", 5, 60),
                             trade("2025-03-14", -3, 27)], year=2025)
        self.assertEqual(result["usa"]["summary"]["total_disallowed"], 0)
        self.assertEqual(result["canada"]["summary"]["total_disallowed"], 6)


@rule(R.US_WASH_20)
class TestUntimedLossPriority(unittest.TestCase):
    def test_account_rename_and_input_order_cannot_choose_loss(self):
        for old, young in (("z", "a"), ("a", "z")):
            for backwards in (False, True):
                with self.subTest(old=old, backwards=backwards):
                    rows = [trade("2024-01-02", 10, 200, old),
                            trade("2025-01-02", 10, 150, young),
                            trade("2025-06-02", -10, 100, young, time=""),
                            trade("2025-06-02", -10, 100, old, time=""),
                            trade("2025-06-03", 10, 100, "replacement")]
                    result = calculate(list(reversed(rows)) if backwards else rows)
                    by_account = {e["account"]: e for e in result["transactions"]}
                    self.assertEqual(by_account[old]["disallowed_amount"], 100)
                    self.assertEqual(by_account[young]["gain"], -50)
                    held, = result["lots_at"]
                    self.assertEqual((held["basis"], held["holding_start"]),
                                     (200, "2024-01-03"))

    def test_individual_lots_interleave_between_accounts(self):
        rows = [trade("2023-01-02", 1, 30, "a"),
                trade("2024-01-02", 1, 20, "b"),
                trade("2025-01-02", 1, 15, "a"),
                trade("2025-06-02", -2, 20, "a", time=""),
                trade("2025-06-02", -1, 10, "b", time=""),
                trade("2025-06-03", 2, 20, "replacement")]
        result = calculate(rows)
        by_date = {e["acquired_date"]: e for e in result["transactions"]}
        self.assertEqual(by_date["2023-01-02"]["disallowed_amount"], 20)
        self.assertEqual(by_date["2024-01-02"]["disallowed_amount"], 10)
        self.assertEqual(by_date["2025-01-02"]["gain"], -5)
        self.assertEqual(sum(e["basis"] for e in result["lots_at"]), 50)

    def test_real_sale_times_take_priority_over_acquisition(self):
        rows = [trade("2024-01-02", 10, 200, "old"),
                trade("2025-01-02", 10, 150, "young"),
                trade("2025-06-02", -10, 100, "young", time="09:00:00"),
                trade("2025-06-02", -10, 100, "old", time="10:00:00"),
                trade("2025-06-03", 10, 100, "replacement")]
        result = calculate(rows)
        by_account = {e["account"]: e for e in result["transactions"]}
        self.assertEqual(by_account["young"]["disallowed_amount"], 50)
        self.assertEqual(by_account["old"]["gain"], -100)

    def test_same_real_timestamp_uses_acquisition_not_account_name(self):
        for old, young in (("z", "a"), ("a", "z")):
            rows = [trade("2024-01-02", 10, 200, old),
                    trade("2025-01-02", 10, 150, young),
                    trade("2025-06-02", -10, 100, young, time="10:00:00"),
                    trade("2025-06-02", -10, 100, old, time="10:00:00"),
                    trade("2025-06-03", 10, 100, "replacement")]
            result = calculate(rows)
            by_account = {e["account"]: e for e in result["transactions"]}
            self.assertEqual(by_account[old]["disallowed_amount"], 100)
            self.assertEqual(by_account[young]["gain"], -50)

    def test_mixed_execution_evidence_does_not_silently_choose_priority(self):
        rows = [trade("2024-01-02", 10, 200, "old"),
                trade("2025-01-02", 10, 150, "young"),
                trade("2025-06-02", -10, 100, "young", time=""),
                trade("2025-06-02", -10, 100, "old", time="10:00:00"),
                trade("2025-06-03", 10, 100, "replacement")]
        with self.assertRaisesRegex(ValueError, "mix known and unknown execution times"):
            calculate(rows)
        # Without wash matching, timestamps do not change this book's FIFO.
        result = calculate(rows, detect_wash_sales=False)
        self.assertEqual(result["summary"]["total_gain"], -150)
        # No replacement, or a profitable counter-sale: no competing loss
        # needs the missing clock, so both remain supported.
        self.assertEqual(calculate(rows[:-1])["summary"]["total_gain"], -150)
        profitable = list(rows)
        profitable[3] = trade("2025-06-02", -10, 250, "old", time="10:00:00")
        self.assertEqual(calculate(profitable)["summary"]["total_gain"], 50)

    def test_pending_loss_passes_on_a_newly_tacked_holding_period(self):
        for old, middle in (("a", "b"), ("z", "a")):
            rows = [trade("2023-01-02", 10, 200, old),
                    trade("2025-05-30", 10, 100, middle),
                    trade("2025-06-02", -10, 100, old, time=""),
                    trade("2025-06-02", -10, 110, middle, time=""),
                    trade("2025-06-03", 10, 100, "replacement")]
            result = calculate(rows)
            sale = next(e for e in result["transactions"] if e["account"] == middle)
            self.assertEqual((sale["raw_gain"], sale["days_held"], sale["term"]),
                             (-90, 885, "LONG_TERM"))
            held, = result["lots_at"]
            self.assertEqual((held["basis"], held["holding_start"]),
                             (190, "2022-12-31"))

    def test_pending_losses_finish_before_year_end_snapshot(self):
        rows = [trade("2024-01-02", 10, 200, "old"),
                trade("2025-01-02", 10, 150, "young"),
                trade("2025-12-30", 10, 100, "replacement"),
                trade("2025-12-31", -10, 100, "young", time="00:00:00"),
                trade("2025-12-31", -10, 100, "old", time="")]
        result = calculate(rows, year_end="2025-12-31")
        self.assertEqual(result["summary"]["total_disallowed"], 100)
        self.assertEqual(result["lots_at"][0]["basis"], 200)


@rule(R.US_WASH_20, R.US_CORP_14)
class TestMergerReplacementUnits(unittest.TestCase):
    def test_merger_does_not_scale_existing_surviving_company_shares(self):
        for later_rename in (False, True):
            rows = [trade("2025-01-02", 10, 200, "old", "OLD.US"),
                    trade("2025-02-03", 10, 100, "new", "NEW.US"),
                    tx("SPLIT", "2025-02-10", "OLD.US", 2, 0,
                       account="old", symbol_new="NEW.US"),
                    trade("2025-02-14", -20, 100, "old", "NEW.US")]
            if later_rename:
                rows.append(tx("SPLIT", "2025-07-01", "NEW.US", 3, 0,
                               account="old", symbol_new="END.US"))
            result = calculate(rows)
            sale, = result["transactions"]
            held, = result["lots_at"]
            self.assertEqual((sale["disallowed_amount"], sale["gain"]), (50, -50))
            self.assertEqual(held["basis"], 150)
            self.assertEqual(held["qty"], 30 if later_rename else 10)

    def test_later_target_purchase_is_converted_back_to_source_units(self):
        rows = [trade("2024-01-02", 10, 200, "old", "OLD.US"),
                trade("2025-02-01", -10, 100, "old", "OLD.US"),
                tx("SPLIT", "2025-02-10", "OLD.US", 2, 0,
                   account="old", symbol_new="NEW.US"),
                trade("2025-02-14", 10, 100, "new", "NEW.US")]
        result = calculate(rows)
        sale, = result["transactions"]
        self.assertEqual((sale["disallowed_amount"], sale["gain"]), (50, -50))
        self.assertEqual(result["lots_at"][0]["basis"], 150)

    def test_other_source_merger_does_not_scale_native_replacement(self):
        rows = [trade("2025-01-02", 10, 200, "old", "OLD.US"),
                trade("2025-01-02", 10, 100, "other", "OTH.US"),
                trade("2025-02-03", 10, 100, "new", "NEW.US"),
                tx("SPLIT", "2025-02-10", "OLD.US", 2, 0,
                   account="old", symbol_new="NEW.US"),
                tx("SPLIT", "2025-02-10", "OTH.US", 3, 0,
                   account="other", symbol_new="NEW.US"),
                trade("2025-02-14", -20, 100, "old", "NEW.US")]
        result = calculate(rows)
        sale, = result["transactions"]
        self.assertEqual(sale["disallowed_amount"], 50)


@rule(R.US_WASH_17, R.US_WASH_20)
class TestPublicExport(unittest.TestCase):
    def test_cli_run_and_form_export_use_correct_loss_priority(self):
        accounts = "".join(f'[accounts.{a}]\ntype = "taxable"\n'
                           for a in ("old", "young", "replacement"))
        files = {
            "inputs/old/trades.tt":
                "BUYSELL 2024-01-02 10:00:00 SYN.US 10 USD 20 200 0\n"
                "BUYSELL 2025-06-02 00:00:00 SYN.US -10 USD 10 100 0\n",
            "inputs/young/trades.tt":
                "BUYSELL 2025-01-02 10:00:00 SYN.US 10 USD 15 150 0\n"
                "BUYSELL 2025-06-02 00:00:00 SYN.US -10 USD 10 100 0\n",
            "inputs/replacement/trades.tt":
                "BUYSELL 2025-06-03 10:00:00 SYN.US 10 USD 10 100 0\n"}
        with tempfile.TemporaryDirectory() as td:
            root = projects_both(td, accounts=accounts, files=files)["usa"]
            run = cli(root, "run", "--no-input")
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            exported = cli(root, "form-export", "--json")
            self.assertEqual(exported.returncode, 0, exported.stdout + exported.stderr)
            doc = json.loads(exported.stdout)
            self.assertEqual(sum(e["adjustment"] for e in doc["part_II"]), 100)
            self.assertEqual(sum(e["adjustment"] for e in doc["part_I"]), 0)


if __name__ == "__main__":
    unittest.main()
