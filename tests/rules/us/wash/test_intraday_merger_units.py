"""TJ-5590: loss and replacement quantities use actual corporate-event order.

Synthetic predecessor/successor shares are declared substantially identical.
Reg. 1.1091-1(c)-(e): compare equal units, and consume each replacement once.
"""
import contextlib
import io
import json
import tempfile
import unittest

from tax_rules import rule, rule_absent
from tax_rules.dual import cli, gains_both, projects_both, tx
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.lib.corporate_timeline import SplitTimeline, UsPriority
from taxjson.lib.row_types import LISTING_JOURNAL_TYPE, LOT_MOVE_TYPE
from taxjson.rules import ids as R


def trade(day, quantity, amount, *, symbol="OLD.US", account="loss", time="10:00:00",
          no_clock=""):
    return tx("BUYSELL", day, symbol, quantity, amount, account=account, time=time,
              no_clock=no_clock)


def merger(day="2025-06-02", time="12:00:00", *, source="OLD.US", target="NEW.US",
           ratio=2, account="loss", no_clock=""):
    return tx("SPLIT", day, source, ratio, 0, symbol_new=target,
              account=account, time=time, no_clock=no_clock)


def calculate(rows):
    with contextlib.redirect_stderr(io.StringIO()):
        return USATaxRules().compute_gains(rows, per_account_basis=True,
                                          lots_at="2026-12-31")


@rule(R.US_CORP_14, R.US_DATE_13)
class TestIntradayUnits(unittest.TestCase):
    def base(self, *, sale_time="09:00:00", event_time="12:00:00"):
        return [trade("2024-01-02", 10, 200),
                trade("2025-06-02", -10, 100, time=sale_time),
                merger(time=event_time),
                trade("2025-06-03", 10, 100, symbol="NEW.US", account="replacement")]

    def test_sale_before_merger_uses_pre_event_units(self):
        result = calculate(self.base())
        sale, = result["transactions"]
        held, = result["lots_at"]
        # Ten successor shares equal five predecessor shares: half the loss.
        self.assertEqual((sale["gain"], sale["disallowed_amount"]), (-50, 50))
        self.assertEqual((held["qty"], held["basis"], held["deferred"]), (10, 150, 50))

    def test_plain_intraday_split_uses_the_same_execution_boundary(self):
        rows = self.base()
        rows[2] = merger(target="OLD.US")
        rows[-1] = trade("2025-06-03", 10, 100, account="replacement")
        result = calculate(rows)
        self.assertEqual(result["transactions"][0]["disallowed_amount"], 50)
        self.assertEqual(result["lots_at"][0]["basis"], 150)

    def test_profitable_same_stamp_disposals_use_booked_capacity(self):
        for short in (False, True):
            for no_clock in ("", "file"):
                with self.subTest(short=short, no_clock=no_clock):
                    rows = [trade("2024-01-02", -10 if short else 10, 100),
                            merger(time="10:00:00", target="OLD.US", no_clock=no_clock),
                            trade("2025-06-02", 10 if short else -10,
                                  40 if short else 60, no_clock=no_clock)]
                    result = calculate(rows)
                    self.assertEqual(result["transactions"][0]["gain"], 10)
                    self.assertEqual(result["transactions"][0]["disallowed_amount"], 0)
                    self.assertEqual(result["inventory"][0]["qty"], -10 if short else 10)

    def test_equal_stamp_loss_matching_remains_evidence_sensitive(self):
        rows = [trade("2024-01-02", 10, 200),
                merger(time="10:00:00", target="OLD.US"),
                trade("2025-06-02", -10, 80),
                trade("2025-06-03", 10, 80, account="replacement")]
        # Capacity can be booked by the existing split-before-trade
        # phase; that convention is not evidence for the wash pairing.
        with self.assertRaisesRegex(ValueError, "actual trade and SPLIT execution order"):
            calculate(rows)

    def test_no_clock_custody_uses_book_order_for_a_profitable_disposal(self):
        rows = [trade("2025-06-01", 5, 50, account="source")]
        rows += [tx("TRANSFER", "2025-06-02", "OLD.US", sign * 5, 0,
                    account=account, time="10:00:00", no_clock="file", type=LOT_MOVE_TYPE,
                    description="own-account move: source -> destination")
                 for sign, account in ((-1, "source"), (1, "destination"))]
        rows += [merger(account="source", ratio=2, no_clock="file"),
                 merger(account="destination", ratio=3, no_clock="file"),
                 trade("2025-06-02", -5, 50, symbol="NEW.US", account="destination",
                       time="14:00:00", no_clock="file")]
        result = calculate(rows)
        self.assertAlmostEqual(result["transactions"][0]["gain"], 100 / 3)
        held, = result["lots_at"]
        self.assertEqual(held["qty"], 10)
        self.assertAlmostEqual(held["basis"], 100 / 3)

    def test_sale_after_merger_uses_post_event_units(self):
        rows = self.base()
        rows[1] = trade("2025-06-02", -20, 100, symbol="NEW.US", time="13:00:00")
        result = calculate(rows)
        sale, = result["transactions"]
        self.assertEqual((sale["qty"], sale["gain"], sale["disallowed_amount"]),
                         (20, -50, 50))
        self.assertEqual(result["lots_at"][0]["basis"], 150)

    def test_same_day_replacement_before_and_after_event(self):
        for symbol, quantity, time in (("OLD.US", 5, "10:00:00"),
                                       ("NEW.US", 10, "13:00:00")):
            with self.subTest(symbol=symbol):
                rows = self.base()
                rows[-1] = trade("2025-06-02", quantity, 100, symbol=symbol,
                                 account="replacement", time=time)
                result = calculate(rows)
                sale, = result["transactions"]
                self.assertEqual((sale["gain"], sale["disallowed_amount"]), (-50, 50))
                self.assertEqual((result["lots_at"][0]["qty"],
                                  result["lots_at"][0]["basis"]), (10, 150))

    def test_native_survivor_does_not_follow_source_conversion(self):
        rows = self.base()
        rows[-1] = trade("2025-06-02", 10, 100, symbol="NEW.US",
                         account="replacement", time="10:00:00")
        # Both tickers trade before the corporate stamp, so its known
        # position stays in force. Native NEW units are never doubled.
        result = calculate(rows)
        self.assertEqual(result["transactions"][0]["disallowed_amount"], 50)
        self.assertEqual(result["lots_at"][0]["basis"], 150)

    def test_multiple_conversions_respect_known_order_and_input_permutation(self):
        rows = self.base()
        rows[2] = merger(target="MID.US")
        rows.insert(3, merger(time="15:00:00", source="MID.US", ratio=3))
        rows[-1] = trade("2025-06-03", 15, 150, symbol="NEW.US", account="replacement")
        for book in (rows, list(reversed(rows))):
            result = calculate(book)
            self.assertEqual(result["transactions"][0]["disallowed_amount"], 25)
            self.assertEqual(result["transactions"][0]["gain"], -75)
            self.assertEqual(result["lots_at"][0]["basis"], 175)

    def test_partial_disposal_consumes_capacity_before_conversion(self):
        rows = [trade("2024-01-02", 10, 200),
                trade("2025-06-01", 5, 50, account="replacement"),
                trade("2025-06-02", -2, 30, account="replacement", time="09:00:00"),
                merger(),
                trade("2025-06-02", -20, 100, symbol="NEW.US", time="15:00:00")]
        result = calculate(rows)
        loss = next(r for r in result["transactions"] if r["account"] == "loss")
        # The sold portion still replaces across accounts, but only six
        # successor units remain held. Their basis add is exactly 30.
        self.assertEqual((loss["gain"], loss["disallowed_amount"]), (-50, 50))
        self.assertEqual((result["lots_at"][0]["qty"],
                          result["lots_at"][0]["basis"]), (6, 60))

    def test_each_account_uses_its_own_empirical_conversion_ratio(self):
        rows = [trade("2024-01-02", 10, 200, account="z_loss"),
                trade("2024-01-02", 10, 400, account="a_other"),
                trade("2025-06-02", -10, 100, account="z_loss", time="09:00:00"),
                merger(account="a_other", ratio=3), merger(account="z_loss", ratio=2),
                trade("2025-06-03", 10, 100, symbol="NEW.US", account="replacement")]
        result = calculate(rows)
        self.assertEqual(result["transactions"][0]["disallowed_amount"], 50)
        held = {r["account"]: r for r in result["lots_at"]}
        self.assertEqual((held["a_other"]["qty"], held["a_other"]["basis"]), (30, 400))
        self.assertEqual(held["replacement"]["basis"], 150)

    def test_moved_lot_slices_keep_the_actual_event_account(self):
        def move(day, quantity, source, target, symbol="OLD.US", time="14:00:00"):
            return [tx("TRANSFER", day, symbol, sign * quantity, 0,
                       account=account, time=time, type=LOT_MOVE_TYPE,
                       description=f"own-account move: {source} -> {target}")
                    for sign, account in ((-1, source), (1, target))]

        for kind, denial, basis in (("full", 75, 125), ("partial", 65, 115),
                                    ("multihop", 75, 125), ("after", 50, 100),
                                    ("uniform", 50, 100)):
            with self.subTest(kind=kind):
                rows = [trade("2024-01-02", 10, 200),
                        trade("2025-06-01", 5, 50, account="source")]
                if kind == "after":
                    rows += move("2025-06-02", 10, "source", "destination", symbol="NEW.US")
                elif kind == "multihop":
                    rows += move("2025-06-01", 5, "source", "middle", time="12:00:00")
                    rows += move("2025-06-01", 5, "middle", "destination")
                else:
                    rows += move("2025-06-01", 3 if kind == "partial" else 5,
                                 "source", "destination")
                rows += [merger(account="source"), merger(account="loss"),
                         merger(account="destination", ratio=2 if kind == "uniform" else 3),
                         trade("2025-06-03", -20, 100, symbol="NEW.US")]
                result = calculate(rows)
                self.assertEqual(result["transactions"][0]["disallowed_amount"], denial)
                self.assertEqual(sum(r["basis"] for r in result["lots_at"]), basis)

    def test_delivery_cover_reads_the_moved_lots_event_account(self):
        # A delivery's cover row is a copy of the move's in-leg: its place in
        # the book is that row's, so the replacement moved before the merger
        # keeps its destination's ratio (5 OLD -> 15 NEW of the 20 lost).
        def move(day, quantity, source, target, symbol, number):
            return [tx("TRANSFER", day, symbol, sign * quantity, 0,
                       account=account, time="14:00:00", type=LOT_MOVE_TYPE,
                       description=f"own-account move #{number}: {source} -> {target}")
                    for sign, account in ((-1, source), (1, target))]

        rows = [trade("2024-01-02", 10, 200),
                trade("2025-06-01", 5, 50, account="source"),
                *move("2025-06-01", 5, "source", "destination", "OLD.US", 1),
                merger(account="source"), merger(account="loss"),
                merger(account="destination", ratio=3),
                trade("2025-06-03", -20, 100, symbol="NEW.US", account="shorty"),
                *move("2025-06-10", 20, "loss", "shorty", "NEW.US", 2)]
        covers = [r for r in calculate(rows)["transactions"] if r.get("qty")]
        self.assertEqual(sorted((r["qty"], r["gain"], r["disallowed_amount"])
                                for r in covers), [(5, -25, 0), (15, 0, 75)])

    def test_listing_journal_lots_keep_the_date_only_conversion(self):
        # No SPLIT row links a journal's two tickers (US-XLIST-01): another
        # security's split in the book must not stop the journaled lot's sale.
        journal = [tx("TRANSFER", "2025-03-03", symbol, quantity, 0, account="loss",
                      type=LISTING_JOURNAL_TYPE, journal_pair="j1")
                   for symbol, quantity in (("OLD.TO", -10), ("OLD.US", 10))]
        rows = [trade("2025-01-02", 10, 100, symbol="OLD.TO"), *journal,
                trade("2025-03-10", -5, 30), trade("2025-03-12", 5, 30),
                trade("2025-01-05", 10, 100, symbol="OTHER.US"),
                tx("SPLIT", "2025-02-03", "OTHER.US", 2, 0, account="loss",
                   time="20:25:00")]
        sale, = [r for r in calculate(rows)["transactions"] if r.get("qty")]
        self.assertEqual((sale["gain"], sale["disallowed_amount"]), (0, 20))

    def test_file_order_stamps_are_not_actual_execution_times(self):
        for index in (1, 2):
            with self.subTest(no_clock_row=index):
                rows = self.base()
                rows[index].no_clock = "file"
                with self.assertRaisesRegex(ValueError, "actual trade and SPLIT execution order"):
                    calculate(rows)
        rows = self.base()
        rows[-1] = trade("2025-06-02", 10, 100, symbol="NEW.US",
                         account="replacement", time="10:00:00", no_clock="file")
        self.assertEqual(calculate(rows)["transactions"][0]["disallowed_amount"], 50)

    def test_missing_and_equal_execution_times_refuse_only_ambiguous_quantity(self):
        with self.assertRaisesRegex(ValueError, "actual trade and SPLIT execution order"):
            calculate(self.base(sale_time=""))
        # The same missing clocks on another security have no bearing
        # on this loss; native surviving-company quantities do not scale.
        rows = [trade("2024-01-02", 10, 200, symbol="NEW.US"),
                trade("2025-06-02", -10, 100, symbol="NEW.US", time=""),
                merger(time=""),
                trade("2025-06-03", 10, 100, symbol="NEW.US", account="replacement")]
        result = calculate(rows)
        self.assertEqual(result["transactions"][0]["disallowed_amount"], 100)

    @rule_absent(R.US_DATE_13, country="canada")
    def test_canadian_date_phase_rule_keeps_its_existing_result(self):
        rows = self.base()
        rows[1] = trade("2025-06-01", -10, 100)
        rows[-1] = trade("2025-06-02", 10, 100, symbol="NEW.US",
                         account="replacement", time="13:00:00")
        result = gains_both(rows, year=2025)
        for country in ("canada", "usa"):
            self.assertEqual(result[country]["summary"]["total_disallowed"], 50)
            self.assertEqual(result[country]["summary"]["total_gain"], -50)


@rule(R.US_DATE_13, R.US_CORP_14)
class TestTimelineCoordinates(unittest.TestCase):
    def test_book_phase_applies_at_both_endpoints_without_becoming_evidence(self):
        for no_clock in ("", "file"):
            with self.subTest(no_clock=no_clock):
                timeline = SplitTimeline.from_transactions([
                    merger(time="10:00:00", target="OLD.US", no_clock=no_clock)])
                kwargs = dict(from_time="10:00:00", ref_time="10:00:00",
                              book_order=True, from_priority=UsPriority.OTHER,
                              ref_priority=UsPriority.OTHER)
                # A same-stamp purchase is already post-split; an older
                # purchase has doubled by a same-stamp disposition.
                self.assertEqual(timeline.lineage_factor_at("OLD.US", "2025-06-02",
                                 "OLD.US", "2025-06-03", **kwargs), 1)
                self.assertEqual(timeline.lineage_factor_at("OLD.US", "2025-06-01",
                                 "OLD.US", "2025-06-02", **kwargs), 2)
                with self.assertRaisesRegex(ValueError, "actual trade and SPLIT execution order"):
                    timeline.lineage_factor_at("OLD.US", "2025-06-01", "OLD.US", "2025-06-02",
                                               from_time="10:00:00", ref_time="10:00:00")

    def test_missing_or_equal_event_coordinate_does_not_invent_units(self):
        for sale_time, event_time in (("", "12:00:00"), ("09:00:00", ""),
                                      ("12:00:00", "12:00:00")):
            with self.subTest(sale=sale_time, event=event_time):
                timeline = SplitTimeline.from_transactions([merger(time=event_time)])
                with self.assertRaisesRegex(ValueError, "actual trade and SPLIT execution order"):
                    timeline.lineage_factor_at("NEW.US", "2025-06-03", "OLD.US",
                        "2025-06-02", from_time="10:00:00", ref_time=sale_time)

    def test_date_only_interface_keeps_its_boundary(self):
        timeline = SplitTimeline.from_transactions([merger()])
        self.assertEqual(timeline.lineage_factor("NEW.US", "2025-06-03",
                                                "OLD.US", "2025-06-02"), 1)
        self.assertEqual(timeline.lineage_factor_at("NEW.US", "2025-06-03",
                         "OLD.US", "2025-06-02", from_time="10:00:00",
                         ref_time="09:00:00"), .5)

    def test_unknown_future_order_cancels_for_same_pre_event_denomination(self):
        timeline = SplitTimeline.from_transactions([merger(time=""),
                    merger(time="13:00:00", source="NEW.US", target="END.US", ratio=3)])
        self.assertEqual(timeline.lineage_factor_at("OLD.US", "2025-05-30",
                         "OLD.US", "2025-05-31", from_time="", ref_time=""), 1)

    def test_future_account_specific_deliveries_do_not_change_prior_units(self):
        rows = [merger(account="one", ratio=2), merger(account="two", ratio=3)]
        timeline = SplitTimeline.from_transactions(
            rows, event_covers=lambda event: lambda account: account == event.account)
        self.assertEqual(timeline.lineage_factor_at("OLD.US", "2025-05-30",
                         "OLD.US", "2025-05-31", from_time="10:00:00", ref_time="10:00:00",
                         from_account="one", ref_account="two"), 1)


@rule(R.US_DATE_13, R.US_CORP_14)
class TestPublicMergerExport(unittest.TestCase):
    def test_run_and_form_export_match_manual_unit_conversion(self):
        files = {"inputs/loss/trades.tt":
                 "BUYSELL 2024-01-02 10:00:00 OLD.US 10 USD 20 200 0\n"
                 "BUYSELL 2025-06-02 09:00:00 OLD.US -10 USD 10 100 0\n"
                 "SPLIT 2025-06-02 12:00:00 OLD.US NEW.US 2\n",
                 "inputs/replacement/trades.tt":
                 "BUYSELL 2025-06-03 10:00:00 NEW.US 10 USD 10 100 0\n"}
        accounts = '[accounts.loss]\ntype = "taxable"\n[accounts.replacement]\ntype = "taxable"\n'
        with tempfile.TemporaryDirectory() as td:
            root = projects_both(td, accounts=accounts, files=files)["usa"]
            run = cli(root, "run", "--no-input")
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            exported = cli(root, "form-export", "--json")
            self.assertEqual(exported.returncode, 0, exported.stdout + exported.stderr)
            rows = json.loads(exported.stdout)["part_II"]
            self.assertEqual(sum(r["adjustment"] for r in rows), 50)
            self.assertEqual(sum(r["gain"] for r in rows), -50)
            loss_file = root / "inputs/loss/trades.tt"
            loss_file.write_text(loss_file.read_text().replace("09:00:00", "00:00:00"))
            refused = cli(root, "run", "--no-input")
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("actual trade and SPLIT execution order", refused.stdout + refused.stderr)
            self.assertNotEqual(cli(root, "form-export", "--json").returncode, 0)
