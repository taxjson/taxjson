"""TJ-5484: split and combined transfers compete with individual pairs."""
import copy
import itertools
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from _support.cb_send_projects import CB_HEADER, _proj
from _paths import REPO
from _support.crypto_sends import _cli, _env
from taxjson.lib import crypto_sends as CS
from taxjson.lib.base_rates import Rates
from taxjson.rules import ids as R
from tax_rules import rule


def _rows():
    rows = []
    for index, quantity in enumerate((-100, -60, -40, 100, 55, 45)):
        rows.append(dict(
            id=f"SYN-{index}", sid=f"SYN-{index}", symbol="SYN",
            date="2025-06-02", time=f"12:00:{index:02d}",
            currency="CAD", price=1, fee=0, quantity=quantity,
            account="sender" if quantity < 0 else "receiver",
            exchange="coinbase" if quantity < 0 else "kraken",
            kind="Send" if quantity < 0 else "Receive"))
    return rows


class TestCompetingTransferGroups(unittest.TestCase):
    def _project(self, tmp, country):
        currency = "USD" if country == "usa" else "CAD"
        sender = CB_HEADER + (
            f"BUY,2025-06-01 12:00:00 UTC,Buy,SYN,200,{currency},1,200,200,0,Bought SYN\n")
        receiver = CB_HEADER
        for index, quantity in enumerate((100, 60, 40)):
            sender += (f"SEND-{index},2025-06-02 12:00:0{index} UTC,Send,SYN,"
                       f"{quantity},{currency},1,{quantity},{quantity},0,Sent SYN\n")
        for index, quantity in enumerate((100, 55, 45), 3):
            receiver += (f"RECV-{index},2025-06-02 12:00:0{index} UTC,Receive,SYN,"
                         f"{quantity},{currency},1,{quantity},{quantity},0,Received SYN\n")
        return _proj(tmp, {"sender": {"sender.csv": sender},
                           "receiver": {"receiver.csv": receiver}}, country=country)

    def _limited_cli(self, root, home, *args):
        # The normal public entry point, with a tiny deterministic search
        # budget so the recovery test does not need an expensive fixture.
        code = ("from taxjson.lib import crypto_sends as cs; "
                "cs._MATCH_GROUP_WORK = 0; "
                "from taxjson.cli.main import main; main()")
        return subprocess.run([sys.executable, "-P", "-c", code, "-C", str(root),
                               "crypto-sends", *args], cwd=REPO, env=_env(home),
                              text=True, capture_output=True)

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_combined_groups_match_every_send_without_inventing_fees(self):
        rows = _rows()
        before = copy.deepcopy(rows)
        unmatched, pairs = CS.match_transfers(rows)
        self.assertEqual(unmatched, [])
        self.assertEqual([(o["quantity"], a["quantity"]) for o, a in pairs],
                         [(-100, 100), (-60, 60), (-40, 40)])
        self.assertEqual([[a["id"] for a in CS.arrival_rows(arrival)]
                          for _, arrival in pairs],
                         [["SYN-4", "SYN-5"], ["SYN-3"], ["SYN-3"]])
        self.assertEqual(sum(a["quantity"] for _, a in pairs), 200)
        for country in ("canada", "usa"):
            with self.subTest(country=country):
                self.assertEqual(CS.network_fees(
                    pairs, "sender", Rates({}, "CAD"), None, country), [])
        self.assertEqual(rows, before)

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_input_order_does_not_change_the_unique_best_grouping(self):
        for indices in itertools.permutations(range(6)):
            rows = _rows()
            unmatched, pairs = CS.match_transfers([rows[i] for i in indices])
            self.assertEqual(unmatched, [], indices)
            self.assertEqual([(o["id"], a["quantity"]) for o, a in pairs],
                             [("SYN-0", 100), ("SYN-1", 60), ("SYN-2", 40)],
                             indices)

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_combined_send_shortfall_is_allocated_once(self):
        rows = _rows()
        rows[3]["quantity"] = 99
        unmatched, pairs = CS.match_transfers(rows)
        self.assertEqual(unmatched, [])
        self.assertEqual(sum(a["quantity"] for _, a in pairs), 199)
        for country in ("canada", "usa"):
            with self.subTest(country=country):
                fees = CS.network_fees(pairs, "sender", Rates({}, "CAD"),
                                       None, country)
                self.assertEqual([f["id"] for f in fees],
                                 ["SYN-1-fee", "SYN-2-fee"])
                self.assertAlmostEqual(sum(f["quantity"] for f in fees), 1)

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_combined_sends_cannot_cross_sending_accounts(self):
        rows = _rows()
        rows[2]["account"] = "different_sender"
        unmatched, pairs = CS.match_transfers(rows)
        self.assertEqual([o["id"] for o in unmatched], ["SYN-2"])
        self.assertEqual([(o["id"], a["quantity"]) for o, a in pairs],
                         [("SYN-0", 100), ("SYN-1", 55)])

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_each_combined_send_must_fit_the_time_window(self):
        rows = _rows()
        rows[2]["date"] = "2025-05-25"
        unmatched, pairs = CS.match_transfers(rows)
        self.assertEqual([o["id"] for o in unmatched], ["SYN-2"])
        self.assertEqual(len(pairs), 2)

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_explicit_unpair_excludes_a_send_from_every_group(self):
        unmatched, pairs = CS.match_transfers(
            _rows(), {("sender", "SYN-1")})
        self.assertIn("SYN-1", [o["id"] for o in unmatched])
        self.assertNotIn("SYN-1", [o["id"] for o, _ in pairs])
        self.assertEqual(sum(a["quantity"] for _, a in pairs), 100)

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_equal_value_batch_keeps_the_polynomial_assignment(self):
        rows = []
        source = _rows()
        for index in range(100):
            rows.extend([dict(source[0], id=f"OUT-{index}", sid=f"OUT-{index}"),
                         dict(source[3], id=f"IN-{index}", sid=f"IN-{index}")])
        with mock.patch.object(CS._TransferMatcher, "_combined",
                               side_effect=AssertionError("no split fits")):
            unmatched, pairs = CS.match_transfers(rows)
        self.assertEqual(unmatched, [])
        self.assertEqual(len(pairs), 100)
        self.assertEqual(len({id(a) for _, a in pairs}), 100)

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_search_limit_refuses_instead_of_accepting_partial_pairs(self):
        with mock.patch.object(CS, "_MATCH_GROUP_WORK", 0):
            with self.assertRaisesRegex(CS.RefusedDecision,
                                        "no inferred network fees were accepted"):
                CS.match_transfers(_rows())

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_a_busy_few_days_of_round_amounts_are_paired_not_refused(self):
        """Thirteen sends among three accounts in three days, one arriving in two parts:
        every send pairs, losing nothing (refused by the first search's 200,000 steps;
        the code review of 2026-11-29)."""
        busy = ((1, 'c', '02', '15:23:04'), (1.5, 'c', '04', '17:43:10'),
                (1.5, 'c', '04', '18:43:11'), (-1, 'a', '02', '14:23:03'),
                (0.5, 'b', '03', '06:04:26'), (-3, 'c', '02', '10:04:23'),
                (-0.5, 'b', '03', '14:18:01'), (3, 'a', '03', '15:31:20'),
                (0.5, 'c', '03', '15:18:02'), (-3, 'a', '03', '05:45:07'),
                (3, 'b', '02', '11:04:24'), (3, 'b', '03', '06:45:08'),
                (-3, 'a', '04', '00:23:21'), (-2, 'b', '04', '15:25:05'),
                (1, 'c', '02', '04:37:15'), (0.5, 'b', '04', '18:16:13'),
                (0.5, 'b', '04', '19:00:17'), (-3, 'c', '03', '14:31:19'),
                (-1, 'b', '02', '03:37:14'), (-3, 'b', '04', '16:43:09'),
                (0.5, 'b', '04', '20:00:18'), (-0.5, 'a', '04', '17:16:12'),
                (-1, 'c', '04', '18:00:16'), (3, 'c', '04', '01:23:22'),
                (2, 'a', '04', '16:25:06'), (1.5, 'a', '03', '19:36:28'),
                (-1.5, 'c', '03', '18:36:27'), (-0.5, 'c', '03', '05:04:25'))
        rows = [dict(id=f"R{n}", sid=f"R{n}", symbol="SYN", date=f"2025-06-{day}",
                     time=clock, currency="CAD", price=1, fee=0, quantity=quantity,
                     account=account, exchange="x" + account,
                     kind="Send" if quantity < 0 else "Receive")
                for n, (quantity, account, day, clock) in enumerate(busy)]
        unmatched, pairs = CS.match_transfers(rows)
        self.assertEqual(unmatched, [])
        self.assertEqual(len(pairs), 13)
        for send, arrival in pairs:
            self.assertAlmostEqual(arrival["quantity"], -send["quantity"])

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_group_at_the_inclusive_loss_boundary_is_not_lost(self):
        rows = _rows()
        rows = [dict(rows[0], quantity=-0.3),
                dict(rows[3], quantity=0.03), dict(rows[4], quantity=0.24)]
        unmatched, pairs = CS.match_transfers(rows)
        self.assertEqual(unmatched, [])
        self.assertAlmostEqual(pairs[0][1]["quantity"], 0.27)

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_public_run_and_report_book_no_false_fee_in_either_country(self):
        for country in ("canada", "usa"):
            with self.subTest(country=country), tempfile.TemporaryDirectory() as tmp:
                root, home = self._project(tmp, country)
                result = _cli(root, home, "run", "--no-input")
                self.assertEqual(result.returncode, 0, result.stderr)
                result = _cli(root, home, "crypto-sends", "--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["accounts"]["sender"]["matched"], 3)
                for account in report["accounts"].values():
                    self.assertEqual(account["sends"], [])
                    self.assertEqual(account["network_fees"], [])
                self.assertFalse((root / "inputs/sender/crypto_sends.tt").exists())

    @rule(R.CA_CRYPTO_06)
    @rule(R.US_CRYPTO_05)
    def test_limit_keeps_ids_and_decisions_accessible_but_refuses_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, home = self._project(tmp, "canada")
            result = _cli(root, home, "run", "--no-input")
            self.assertEqual(result.returncode, 0, result.stderr)
            listed = self._limited_cli(root, home, "sender", "--json")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            report = json.loads(listed.stdout)
            self.assertIn("matching_problem", report)
            sends = report["accounts"]["sender"]["sends"]
            self.assertEqual(len(sends), 3)
            self.assertEqual(report["accounts"]["sender"]["network_fees"], [])
            refused = self._limited_cli(root, home, "sender", "--write")
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("Automatic matching stopped", refused.stderr)
            self.assertNotIn("Traceback", refused.stderr)
            self.assertFalse((root / "inputs/sender/crypto_sends.tt").exists())
            decision_args = [value for send in sends
                             for value in ("--set", f"{send['id']}=payment")]
            decided = self._limited_cli(root, home, "sender", *decision_args,
                                        "--unpair")
            self.assertEqual(decided.returncode, 0, decided.stderr)
            written = self._limited_cli(root, home, "sender", "--write")
            self.assertEqual(written.returncode, 0, written.stderr)
            text = (root / "inputs/sender/crypto_sends.tt").read_text()
            self.assertEqual(sum(line.startswith("BUYSELL") for line in text.splitlines()), 3)
            self.assertNotIn("-fee", text)


if __name__ == "__main__":
    unittest.main()
