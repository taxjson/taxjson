"""Mutation pins for lib/crypto_sends.py (audit G1-0).

Each test kills mutants that survived the whole suite in the
2026-09-30 mutation round: send/arrival pairing (CA-CRYPTO-06 /
US-CRYPTO-05), the decisions manifest, rates and fair values
(CA-CRYPTO-07), the US-dollar/stablecoin pool and its FX gain
(CA-CRYPTO-08: the Kraken and Coinbase flow readers had no unit test at
all), network fees, the duplicate-line check and the prompt. Synthetic
data only; no network (the price source is stubbed).

Formerly: test_fix_x_mut_crypto_sends
"""
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from taxjson.lib import crypto_sends as cs
from taxjson.lib import base_rates as BR
from tax_rules import rule
from taxjson.rules import ids as R
from _support.crypto_send_flows import _kr, _UTC, CB_HEADER, _project, SIDE, USDC_ID


class TestFormatting(unittest.TestCase):
    """Formerly: test_fix_x_mut_crypto_sends.TestFormatting"""
    def test_mask_ref_strips_the_xfer_suffix_first(self):
        # m1230: the suffix is cut from the END.
        self.assertEqual(cs.mask_ref("x-xfer"), "x***")
        self.assertEqual(cs.mask_ref("-xfer"), "")
        self.assertEqual(cs.mask_ref("LG1GGG-xfer"), "LG***")

    def test_fmt_price_edge_values(self):
        # m1012 (0 and non-finite print "0"), m1046 (no decimals for a
        # 7-digit price), m1435 (negative prices format by magnitude).
        self.assertEqual(cs.fmt_price(0.0), "0")
        self.assertEqual(cs.fmt_price(float("inf")), "0")
        self.assertEqual(cs.fmt_price(float("nan")), "0")
        self.assertEqual(cs.fmt_price(1234567.89), "1234568")
        self.assertEqual(cs.fmt_price(-123.4567891), "-123.457")

    def test_send_id_of_an_unknown_exchange(self):
        # m1333: the first two letters of the exchange, "xx" if none.
        self.assertEqual(cs.send_id("binance", "2025-01-02", "03:04:05",
                                    "btc", -0.5),
                         "bi-20250102T030405-BTC-0.5")
        self.assertTrue(cs.send_id("", "2025-01-02", "03:04:05", "BTC",
                                   1).startswith("xx-"))

    def test_row_datetime_uses_its_time(self):
        # m1232.
        self.assertEqual(cs._dt({"date": "2025-01-02", "time": "10:11:12"}),
                         datetime(2025, 1, 2, 10, 11, 12))
        self.assertEqual(cs._dt({"date": "2025-01-02", "time": ""}),
                         datetime(2025, 1, 2))


class TestLoadTransferRows(unittest.TestCase):
    """Formerly: test_fix_x_mut_crypto_sends.TestLoadTransferRows"""
    def _load(self, txs, meta=None, name="a_kraken_transfers.json",
              raw=None):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / name
            p.write_text(raw if raw is not None else json.dumps({
                "metadata": meta if meta is not None else
                {"kind": "transfer_sidecar", "brokerage": "kraken"},
                "transactions": txs}))
            return cs.load_transfer_rows(Path(tmp), ["a"])

    @rule(R.CA_CRYPTO_06)
    def test_rows_and_fees(self):
        rows = self._load([
            # fee in the coin itself, from the description
            {"date": "2025-01-02", "time": "01:02:03", "symbol": "btc",
             "quantity": -0.5, "price": -40000,
             "description": "withdrawal (fee 0.0002 BTC)", "id": "AB12"},
            # fee in another currency: not part of the coins sent (m1407)
            {"date": "2025-01-03", "symbol": "ETH", "quantity": -1,
             "description": "withdrawal (fee 0.5 USD)"},
            # legacy `fee` field, signed (m1410)
            {"date": "2025-01-04", "symbol": "SOL", "quantity": 2,
             "fee": -0.01},
            # no quantity (m1405) / no date (m1234): skipped
            {"date": "2025-01-05", "symbol": "SOL"},
            {"symbol": "SOL", "quantity": 1}])
        self.assertEqual(len(rows), 3)
        btc, eth, sol = rows
        self.assertEqual((btc["exchange"], btc["symbol"], btc["fee"],
                          btc["price"], btc["kind"], btc["ref"],
                          btc["time"]),
                         ("kraken", "BTC", 0.0002, 40000.0, "withdrawal",
                          "AB***", "01:02:03"))
        self.assertEqual(eth["fee"], 0.0)
        self.assertEqual((sol["fee"], sol["time"], sol["kind"]),
                         (0.01, "00:00:00", "transfer"))

    def test_brokerage_defaults_to_the_file_name(self):
        # m1233.
        rows = self._load([{"date": "2025-01-02", "symbol": "BTC",
                            "quantity": -1}],
                          meta={"kind": "transfer_sidecar"},
                          name="a_coinbase_transfers.json")
        self.assertEqual(rows[0]["exchange"], "coinbase")

    def test_other_sidecar_kinds_are_ignored(self):
        # m1127.
        self.assertEqual(self._load([{"date": "2025-01-02", "symbol": "X",
                                      "quantity": 1}],
                                    meta={"kind": "something_else"}), [])

    def test_unreadable_sidecar_is_a_value_error(self):
        # m1124.
        with self.assertRaises(ValueError) as cm:
            self._load(None, raw="{broken")
        self.assertIn("could not read a_kraken_transfers.json",
                      str(cm.exception))


class TestDecisions(unittest.TestCase):
    """Formerly: test_fix_x_mut_crypto_sends.TestDecisions"""
    def _load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sends.json"
            p.write_text(text)
            return cs.load_decisions(p)

    def test_missing_and_schema_default(self):
        # m1143 / m1051.
        self.assertEqual(cs.load_decisions(Path("/nonexistent/sends.json")),
                         {"schema_version": 1, "sends": {}})
        self.assertEqual(self._load('{"sends": {}}')["schema_version"], 1)

    def test_malformed_manifests_are_value_errors(self):
        # m1015 (bad JSON), m1016 (not an object / sends not a table),
        # m1050 (a record that is not a table, an unknown decision).
        for text, msg in (("{x", "is not valid JSON"),
                          ("[]", "expected"),
                          ('{"sends": []}', "expected"),
                          ('{"sends": {"k": "gift"}}', "has decision"),
                          ('{"sends": {"k": {"decision": "maybe"}}}',
                           "has decision 'maybe'")):
            with self.assertRaises(ValueError, msg=text) as cm:
                self._load(text)
            self.assertIn(msg, str(cm.exception), text)

    def test_record_decision_note_and_price(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sub" / "sends.json"
            cs.record_decision(p, "k", "gift", note="for mum", price=2.5,
                               summary="Kraken withdrawal")
            # Same decision, no --price: the hand price stays.
            cs.record_decision(p, "k", "gift", note="")
            doc = json.loads(p.read_text())
            self.assertEqual(doc["sends"]["k"],
                             {"decision": "gift", "price": 2.5,
                              "summary": "Kraken withdrawal"})
            # Another decision without --price drops it (re-audit
            # A2-0572: a typo'd price was stuck for good).
            cs.record_decision(p, "k", "payment")
            doc = json.loads(p.read_text())
            self.assertEqual(doc["sends"]["k"],
                             {"decision": "payment",
                              "summary": "Kraken withdrawal"})
            with self.assertRaises(ValueError):
                cs.record_decision(p, "k", "donation")


class TestRates(unittest.TestCase):
    """Formerly: test_fix_x_mut_crypto_sends.TestRates"""
    def _load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "to_base.csv"
            p.write_text(text)
            return BR.load_rates(p)

    @rule(R.CA_CRYPTO_07)
    def test_rate_file_lines(self):
        # m1055/m1146/m1250/m1252 (a 5-column line without source is a
        # rate; a short line is not), m1056-m1059 (lines that are no row
        # skipped), m1149/m1251/m1344 (a positive finite rate below 1 is
        # kept).
        t = self._load("\n".join([
            "2025-01-02 12:00:00 USD CAD 1.35 BoC",
            "2025-01-03 12:00:00 usd cad 1.36",
            "2025-01-04 12:00:00 EUR CAD 1.49 yahoo",
            "2025-01-05 USD",
            "Jan-06 12:00:00 USD CAD 1.37"]))
        # A row whose rate reads as no number is refused naming the line
        # (it was skipped with a warning: one rule for every rates
        # reader, TJ-5045).
        with self.assertRaisesRegex(
                ValueError, "line 2: rate 'abc' for USD->CAD on 2025-01-07 "
                            "is not a plain decimal number"):
            self._load("2025-01-02 12:00:00 USD CAD 1.35 BoC\n"
                       "2025-01-07 12:00:00 USD CAD abc")
        self.assertEqual(t, {"USD": {"2025-01-02": (1.35, "boc"),
                                     "2025-01-03": (1.36, "")},
                             "EUR": {"2025-01-04": (1.49, "yahoo")}})
        self.assertEqual(t.target, "CAD")
        # A rate to another currency is refused (backlog TJ-0502).
        with self.assertRaisesRegex(ValueError, "line 2.*to USD"):
            self._load("2025-01-02 12:00:00 USD CAD 1.35 BoC\n"
                       "2025-01-04 12:00:00 CAD USD 0.73 yahoo")
        # A rate that parses but is not a positive finite number is
        # refused, as convert-currency refuses it (re-audit A2-0999).
        for bad in ("-1.0", "0", "inf", "nan"):
            with self.assertRaises(ValueError, msg=bad) as cm:
                self._load(f"2025-01-08 12:00:00 USD CAD {bad}")
            self.assertIn("not a positive finite number", str(cm.exception))

    @rule(R.CA_CRYPTO_07)
    def test_a_rate_with_an_underscore_is_refused(self):
        # Backlog TJ-5045: float("1_35") is 135.0, a send valued at 100
        # times its worth; the conversion's grammar takes no such rate.
        # Refused naming the line, never dropped: an earlier day's rate
        # would value the send without a word.
        with self.assertRaises(ValueError) as cm:
            self._load("2025-02-27 12:00:00 USD CAD 1.34 boc\n"
                       "2025-02-28 12:00:00 USD CAD 1_35 boc")
        self.assertIn("line 2: rate '1_35' for USD->CAD on 2025-02-28 is "
                      "not a plain decimal number", str(cm.exception))
        self.assertIn("refusing to value a send", str(cm.exception))
        # To another currency too (the line was refused for that), and a
        # negative one as before.
        for bad in ("2025-02-28 12:00:00 USD EUR 1_0",
                    "2025-02-28 12:00:00 USD CAD -1_0"):
            with self.assertRaises(ValueError, msg=bad):
                self._load("2025-02-27 12:00:00 USD CAD 1.34 boc\n" + bad)

    @rule(R.CA_CRYPTO_07)
    def test_a_date_that_is_no_calendar_day_is_refused(self):
        # Backlog TJ-5046: `2025-02-30` sorted after February 28 and was
        # the rate of a March 1 send.
        good = "2025-02-28 12:00:00 USD CAD 1.35 boc\n"
        for bad, date in (
                ("2025-02-30 12:00:00 USD CAD 9.99 boc", "2025-02-30"),
                ("2025-02-30 12:00:00 USD CAD nan", "2025-02-30"),
                ("2025-02-30 12:00:00 USD EUR 9.99", "2025-02-30"),
                ("2025-03-02 12:00:00 USD CAD 9.98 boc 2025-02-31",
                 "2025-02-31")):
            with self.assertRaises(ValueError, msg=bad) as cm:
                self._load(good + bad)
            self.assertIn(f"line 2: '{date}' is not a day of the calendar",
                          str(cm.exception))
            self.assertIn("refusing to value a send", str(cm.exception))
        t = self._load(good + "2025-03-03 12:00:00 USD CAD 1.36 boc "
                              "2025-02-28")
        self.assertEqual(t, {"USD": {"2025-02-28": (1.35, "boc"),
                                     "2025-03-03": (1.36, "boc")}})
        self.assertEqual(t.published, {"USD": {"2025-03-03": "2025-02-28"}})
        self.assertEqual(BR.Rates(t, "CAD").get("USD", "2025-03-01"),
                         (1.35, "2025-02-28", "Bank of Canada"))

    def test_lookup_labels_and_text(self):
        # m1152 (an unknown source keeps its own name), m1064 (the
        # "latest before" wording).
        # (A later rate closes the span: none past the last one, TJ-6213.)
        r = BR.Rates({"USD": {"2025-01-02": (1.35, "yahoo"),
                              "2025-01-06": (1.4, "boc"),
                              "2025-01-10": (1.41, "boc")}}, "cad")
        self.assertEqual(r.get("CAD", "2025-01-03"), (1.0, "2025-01-03", ""))
        self.assertEqual(r.get("usd", "2025-01-03"),
                         (1.35, "2025-01-02", "yahoo"))
        self.assertIsNone(r.get("USD", "2025-01-01"))
        self.assertEqual(cs._rate_text("USD", "CAD",
                                       r.get("USD", "2025-01-06"),
                                       "2025-01-06"),
                         "Bank of Canada USD/CAD 1.4 (2025-01-06)")
        self.assertEqual(cs._rate_text("USD", "CAD",
                                       r.get("USD", "2025-01-07"),
                                       "2025-01-07"),
                         "Bank of Canada USD/CAD 1.4 (2025-01-06, latest "
                         "before 2025-01-07)")


class TestYahooPrice(unittest.TestCase):
    """Formerly: test_fix_x_mut_crypto_sends.TestYahooPrice"""
    def _lookup(self, cache, fetch=None, offline=True):
        from taxjson.lib import crypto_prices as F
        with tempfile.TemporaryDirectory() as tmp:
            cf = Path(tmp) / "cache.json"
            cf.write_text(json.dumps(cache))
            env = {"TAXJSON_OFFLINE": "1" if offline else "0"}
            with mock.patch.object(F, "CACHE_FILE", str(cf)), \
                    mock.patch.dict(os.environ, env), \
                    mock.patch.object(F, "get_crypto_price",
                                      fetch or (lambda s, d: 0.0)):
                look = cs.yahoo_usd_price(Path(tmp))
                got = look("ZZQ", "2025-01-02")
                saved = json.loads(cf.read_text())
            return got, saved

    def test_cache_hits_and_misses(self):
        # m1066 (a missing key is a miss), m1154 (a cached 0 is a miss),
        # m1255 (a cached 0.5 is a price).
        self.assertEqual(self._lookup({})[0], (None, "ZZQ"))
        self.assertEqual(self._lookup({"ZZQ-2025-01-02": 0.0})[0],
                         (None, "ZZQ"))
        self.assertEqual(self._lookup({"ZZQ-2025-01-02": 0.5})[0],
                         (0.5, "ZZQ"))

    def test_fetch_caches_a_good_price(self):
        # m1067/m1155/m1256: a fetched 0.5 is kept and cached; a failed
        # fetch (0.0) is not.
        got, saved = self._lookup({}, fetch=lambda s, d: 0.5,
                                  offline=False)
        self.assertEqual(got, (0.5, "ZZQ"))
        self.assertEqual(saved, {"ZZQ-2025-01-02": 0.5})
        got, saved = self._lookup({}, fetch=lambda s, d: 0.0,
                                  offline=False)
        self.assertEqual((got, saved), ((None, "ZZQ"), {}))


# ------------------------------------------------- USD / stablecoin pool
class TestKrakenPoolFlows(_UTC):
    """Formerly: test_fix_x_mut_crypto_sends.TestKrakenPoolFlows"""
    def _flows(self, rows, text=None):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ledgers.csv"
            p.write_text(text if text is not None else _kr(rows))
            return [(f["dt"].strftime("%m-%d %H:%M"), f["units"], f["cad"])
                    for f in cs.kraken_pool_flows(p)]

    @rule(R.CA_CRYPTO_08)
    def test_flows(self):
        flows = self._flows([
            # CAD -> USDC: exact CAD cost (one refid, two legs)
            ("R1", "2025-01-15 15:00:00", "spend", "", "ZCAD", -1370, 0),
            ("R1", "2025-01-15 15:00:00", "receive", "", "USDC", 1000, 0),
            # custody of a coin: the sidecar's (m1267, m1268)
            ("R2", "2025-01-16 10:00:00", "withdrawal", "", "XXBT", -1, 0),
            ("R3", "2025-01-16 11:00:00", "transfer", "transferpeertopeer",
             "USDC", -50, 0),
            # a fiat USD deposit IS a pool flow (m1268)
            ("R4", "2025-01-17 10:00:00", "deposit", "", "ZUSD", 500, 0),
            # own-wallet shuffles (m1166, m1270, m1354, m1356, m1357)
            ("R5", "2025-01-18 10:00:00", "earn", "allocation", "USDC",
             -100, 0),
            ("R6", "2025-01-18 11:00:00", "hybridearnallocation", "",
             "USDC", -20, 0),
            ("R7", "2025-01-18 12:00:00", "transfer", "spottostaking",
             "USDC", -30, 0),
            # a transfer that is not a wallet move is a flow (m1353,
            # m1414, m1415, m1357)
            ("R8", "2025-01-18 13:00:00", "transfer", "airdrop", "USDC",
             3, 0),
            # an earn REWARD is a flow (m1166)
            ("R9", "2025-02-01 12:00:00", "earn", "reward", "USDC", 2, 0),
            # USDC -> BTC with the fee in USDC (m1169, m1360)
            ("RA", "2025-02-02 12:00:00", "trade", "", "USDC", -100, 0.5),
            ("RA", "2025-02-02 12:00:00", "trade", "", "XXBT", 0.001, 0),
            # CAD -> USDC with the fee in CAD (m1170, m1364)
            ("RB", "2025-02-03 12:00:00", "trade", "", "ZCAD", -200, 1),
            ("RB", "2025-02-03 12:00:00", "trade", "", "USDC", 140, 0),
            # a coin-only trade is no flow
            ("RC", "2025-02-04 12:00:00", "trade", "", "XETH", -1, 0),
            ("RC", "2025-02-04 12:00:00", "trade", "", "XXBT", 0.05, 0),
        ])
        self.assertEqual(flows, [
            ("01-15 15:00", 1000.0, -1370.0),
            ("01-17 10:00", 500.0, 0.0),
            ("01-18 13:00", 3.0, 0.0),
            ("02-01 12:00", 2.0, 0.0),
            ("02-02 12:00", -100.5, 0.0),     # m1273: spends are kept
            ("02-03 12:00", 140.0, -201.0)])

    def test_not_a_ledger_export(self):
        self.assertEqual(self._flows(None, text="txid,ordertxid,pair\n"),
                         [])


class TestCoinbasePoolFlows(_UTC):
    """Formerly: test_fix_x_mut_crypto_sends.TestCoinbasePoolFlows"""
    def _flows(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "cb.csv"
            p.write_text(text)
            return [(f["dt"].strftime("%m-%d %H:%M"), f["units"], f["cad"])
                    for f in cs.coinbase_pool_flows(p)]

    @rule(R.CA_CRYPTO_08)
    def test_flows(self):
        text = ("Transactions\n"
                "User,someone,uid\n"           # preamble (m1071, m1176)
                + CB_HEADER +
                "c1,2025-05-01 12:00:00 UTC,Buy,USDC,20,CAD,1.38,27.60,"
                "27.60,0,Bought 20 USDC\n"
                # US dollars for USDC: one currency, only the fee or
                # spread moves the pool (backlog TJ-0499).
                "c2,2025-05-02T12:00:00Z,Buy,USDC,10,USD,1,10,10.5,0.5,"
                "Bought 10 USDC\n"             # ISO stamp (m1181)
                "c3,2025-05-03 12:00:00 UTC,Sell,USDC,-5,USD,1,5,4.5,0.5,"
                "Sold 5 USDC\n"                # signed quantity (m1182)
                "c4,2025-05-04 12:00:00 UTC,Staking Income,USDC,0.5,USD,1,"
                "0.5,0.5,0,\n"
                "c5,2025-05-05 12:00:00 UTC,Send,USDC,7,USD,1,7,7,0,"
                "Sent 7 USDC\n"                # sidecar's (m1074)
                "c6,not-a-date,Buy,USDC,1,USD,1,1,1,0,x\n"
                "c7,2025-05-06 12:00:00 UTC,Convert,USDC,100,USD,1,100,100,"
                "0,Converted 100 USDC to 0.001 BTC\n"
                "c8,2025-05-07 12:00:00 UTC,Convert,USDC,10,USD,1,10,10,0,"
                "Converted 10 USDC to 10 USDT\n"
                "c9,2025-05-08 12:00:00 UTC,Convert,BTC,0.002,USD,50000,"
                "100,100,0,Converted 0.002 BTC to 99 USDC\n"
                "ca,2025-05-09 12:00:00 UTC,Advanced Trade Buy,BTC,0.001,"
                "USD,50000,50,50,0,Bought 0.001 BTC for 50.25 USDC on "
                "BTC-USDC at 50000 USDC/BTC\n"
                "cb,2025-05-10 12:00:00 UTC,Advanced Trade Sell,ETH,0.1,"
                "USD,3000,300,300,0,Sold 0.1 ETH for 299 USDC on ETH-USDC "
                "at 3000 USDC/ETH\n"
                "cc,2025-05-11 12:00:00 UTC,Advanced Trade Buy,ETH,0.1,"
                "USD,3000,300,300,0,Bought 0.1 ETH for 300 USD on ETH-USD "
                "at 3000 USD/ETH\n"
                "cd,2025-05-12 12:00:00 UTC,Buy,USDC,4,CAD,1.4,5.6,,0,"
                "Bought 4 USDC\n"              # no total: derived (m1420)
                ",,\n")
        self.assertEqual(self._flows(text), [
            ("05-01 12:00", 20.0, -27.6),     # m1417, m1460, m1461
            ("05-02 12:00", -0.5, 0.0),       # m1462
            ("05-03 12:00", -0.5, 0.0),
            ("05-04 12:00", 0.5, 0.0),
            ("05-06 12:00", -100.0, 0.0),
            ("05-08 12:00", 99.0, 0.0),
            ("05-09 12:00", -50.25, 0.0),
            ("05-10 12:00", 299.0, 0.0),
            ("05-11 12:00", -300.0, 0.0),     # US dollars paid (TJ-0499)
            # A blank Total is Subtotal + fee, as the parser derives
            # it; read as 0 it was a zero-cost buy (audit finding 74).
            ("05-12 12:00", 4.0, -5.6)])

    def test_column_order_and_missing_columns(self):
        # m1277 (a column at index 0 is read), m1178 (a column the
        # export lacks reads as empty: no Total column). A CAD buy with
        # no Total, Subtotal or price has no cost to derive: refused,
        # naming the row, never a zero-cost buy (audit finding 74).
        text = ("Timestamp,Transaction Type,Asset,Quantity Transacted,"
                "Price Currency,Notes\n"
                "2025-05-01 12:00:00 UTC,Buy,USDC,20,CAD,Bought 20 USDC\n")
        with self.assertRaisesRegex(ValueError, r"cb\.csv:2: .*blank"):
            self._flows(text)
        self.assertEqual(self._flows(text.replace(
            "Buy,USDC,20,CAD", "Staking Income,USDC,20,USD")),
            [("05-01 12:00", 20.0, 0.0)])

    def test_convert_with_unreadable_notes_is_no_flow(self):
        # m1186: a Convert row whose notes do not parse adds nothing.
        text = (CB_HEADER +
                "c1,2025-05-01 12:00:00 UTC,Convert,BTC,0.002,USD,50000,"
                "100,100,0,something else\n")
        self.assertEqual(self._flows(text), [])

    def test_no_header_no_flows(self):
        # m1023.
        self.assertEqual(self._flows("just,some,text\n1,2,3\n"), [])


# ------------------------------------------------------------- report
SOL_ID = "kr-20250202T100000-SOL-2"


class TestBuildReport(_UTC):
    """Formerly: test_fix_x_mut_crypto_sends.TestBuildReport"""
    @rule(R.CA_CRYPTO_08)
    def test_canada_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, cfg = _project(tmp, base=None, sidecar=SIDE, decisions={
                SOL_ID: {"decision": "gift"},
                "kr-20200101T000000-ETH-1": {"decision": "self"}})
            cb = Path(tmp) / "cb.csv"
            cb.write_text(CB_HEADER +
                          "c1,2025-01-15 12:00:00 UTC,Buy,USDC,150,CAD,1.38,"
                          "207,207,0,Bought 150 USDC\n")
            doc = cs.build_report(root, cfg, broker_files={
                "a": [("coinbase", cb)]})
        # m1297: the base defaults to the country's currency.
        self.assertEqual(doc["base_currency"], "CAD")
        a = doc["accounts"]["a"]
        sends = {s["id"]: s for s in a["sends"]}
        # m1392: Canada prices a stablecoin as US-dollar cash.
        self.assertIn("US-dollar cash", sends[USDC_ID]["fair_value"]
                      ["source"])
        self.assertTrue(sends[USDC_ID]["stable"])
        # m1390: the Coinbase ledger feeds the pool: 150 - 100 = 50.
        self.assertEqual(doc["pool"]["units_now"], 50.0)
        # m1308: the summary leaves the per-send results out.
        self.assertNotIn("results", doc["pool"])
        self.assertEqual(sends[USDC_ID]["fx"]["acb"], 138.0)
        # m1394: one undecided (the USDC send); m1429: the orphan.
        self.assertEqual(a["undecided"], 1)
        self.assertEqual(a["orphans"], ["kr-20200101T000000-ETH-1"])
        self.assertEqual(sends[SOL_ID]["tt"],
                         "BUYSELL 2025-02-02 10:00:00 SOL -2 CAD 150 "
                         "300.00 0")
        # m1101: only crypto accounts, and `want` filters.
        self.assertEqual(sorted(doc["accounts"]), ["a", "b"])
        with tempfile.TemporaryDirectory() as tmp:
            root, cfg = _project(tmp, sidecar=SIDE)
            doc = cs.build_report(root, cfg, want="b")
        self.assertEqual(list(doc["accounts"]), ["b"])


class TestDuplicateLines(unittest.TestCase):
    """Formerly: test_fix_x_mut_crypto_sends.TestDuplicateLines"""
    ENTRY = {"id": "kr-20260316T142241-KSM-0.25", "date": "2026-03-16",
             "time": "14:22:41", "symbol": "KSM", "quantity": 0.25}

    def test_only_hand_written_tt_sales_of_the_same_coin_and_qty(self):
        with tempfile.TemporaryDirectory() as tmp:
            inputs = Path(tmp) / "inputs"
            a, b = inputs / "a", inputs / "b"
            a.mkdir(parents=True)
            b.mkdir()
            line = "BUYSELL 2026-03-16 14:22:41 KSM -0.25 CAD 212.40 53.10 0"
            (a / "mine.tt").write_text(
                "# notes\n"
                "BUYSELL 2026-03-16\n"                       # m1326/m1327
                "DIVIDEND 2026-03-16 14:22:41 KSM -0.25 CAD 1 1 0\n"
                "BUYSELL 2026-03-16 14:22:41 KSM x CAD 1 1 0\n"  # m1328
                "BUYSELL 2026-03-16 14:22:41 ETH -0.25 CAD 1 1 0\n"  # m1329
                + line + "\n")
            (b / "other.tt").write_text(
                "BUYSELL 2026-03-16 09:00:00 ksm -0.25 CAD 1 1 0\n")
            (a / "crypto_sends.tt").write_text(line + "\n")   # m1218
            (a / "notes.txt").write_text(line + "\n")
            (a / "bad.tt").write_bytes(b"\xff\xfe BUYSELL")     # m1220
            hits = cs.duplicate_lines(a, [dict(self.ENTRY)])
        self.assertEqual(
            [(h["file"], h["line"], h["same_time"]) for h in hits],
            [("inputs/a/mine.tt", 6, True),
             ("inputs/b/other.tt", 1, False)])


class TestPrompt(unittest.TestCase):
    """Formerly: test_fix_x_mut_crypto_sends.TestPrompt"""
    def _sends(self):
        return [{"id": "k1", "summary": "Kraken withdrawal 1 USDC",
                 "decision": None, "symbol": "USDC", "stable": True,
                 "fair_value": {"price": 1.45, "currency": "CAD",
                                "value": 1.45, "source": "src"},
                 "fx": {"gain": -1.234, "superficial": True}}]

    @rule(R.CA_CRYPTO_07)
    def test_answers_and_messages(self):
        # m1037 (the given `say` is used), m1433 (the FX gain line),
        # m1225 (an unknown answer asks again).
        said = []
        with tempfile.TemporaryDirectory() as tmp:
            man = Path(tmp) / "sends.json"
            answers = iter(["zz", "s"])
            n = cs.prompt_undecided(self._sends(), man,
                                    ask=lambda q: next(answers),
                                    say=said.append)
            self.assertEqual(n, 1)
            self.assertEqual(cs.load_decisions(man)["sends"]["k1"]
                             ["decision"], "self")
        text = "\n".join(said)
        self.assertIn("FX gain -1.23 (likely superficial)", text)
        self.assertIn("answer s, g, p or k", text)

    def test_eof_and_nothing_to_do(self):
        # m1223 (EOF stops), m1116 (no undecided send).
        with tempfile.TemporaryDirectory() as tmp:
            man = Path(tmp) / "sends.json"

            def eof(q):
                raise EOFError
            self.assertEqual(cs.prompt_undecided(self._sends(), man,
                                                 ask=eof, say=lambda m: 0),
                             0)
            self.assertEqual(cs.prompt_undecided([], man), 0)
            self.assertFalse(man.exists())

    @rule(R.US_SEND_02)
    def test_us_prompt_refuses_gift(self):
        # m1226/m1331/m1332/m1227.
        said = []
        with tempfile.TemporaryDirectory() as tmp:
            man = Path(tmp) / "sends.json"
            answers = iter(["g", "p"])
            cs.prompt_undecided(self._sends(), man,
                                ask=lambda q: next(answers),
                                say=said.append, allow_gift=False)
            self.assertEqual(cs.load_decisions(man)["sends"]["k1"]
                             ["decision"], "payment")
        self.assertIn("a gift is not a sale for the donor", "\n".join(said))


if __name__ == "__main__":
    unittest.main()
