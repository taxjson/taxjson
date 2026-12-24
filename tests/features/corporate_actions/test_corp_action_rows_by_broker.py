"""Regression tests for the 2026-09 audit's MEDIUM corporate-action and
distributions.map findings (area `corp`, medium round; the map is
taxjson.toml's [[distributions]] now). All data
synthetic: fake tickers, fake ISINs, fake broker account ids.

Formerly: test_fix_m_corp"""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from tax_rules import rule
from taxjson.rules import ids as R
import _paths
from _qa_project import console, flat, tj
from _support.cli_init_projects import init_single_project
from _support.rbc_pairing import _rbc_row, _rbc_file, _rbc_pairing

REPO_ROOT = _paths.REPO


def _run_cli(root, *args):
    return subprocess.run(
        [sys.executable, "-m", "taxjson.bin.taxjson_run", "-C", str(root),
         *args],
        cwd=REPO_ROOT, capture_output=True, text=True,
        stdin=subprocess.DEVNULL)


def _quiet(fn, *a, **kw):
    buf = io.StringIO()
    with redirect_stderr(buf):
        out = fn(*a, **kw)
    return out, buf.getvalue()


def _dist_toml(path, sym, date, amt):
    path.write_text(f'[[distributions]]\nsymbol = "{sym}"\n'
                    f'record_date = {date}\nper_share = {amt}\n')
    return path


# ======================================================= [[distributions]]
@rule(R.CA_DIST_01)
class TestDistributionsMap(unittest.TestCase):
    def _apply(self, txs, rows, **kw):
        from taxjson.bin.taxjson_apply_distributions import (
            apply_distributions)
        (doc, n), err = _quiet(apply_distributions,
                               {"transactions": list(txs)}, rows, "m", **kw)
        adj = [t for t in doc["transactions"] if t["action"] == "ADJUST"]
        return adj, n, err

    def test_s000_06_bom_is_stripped(self):
        # An editor's byte-order mark on taxjson.toml is not part of it.
        from taxjson.bin.taxjson_apply_distributions import load_rows
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "taxjson.toml"
            p.write_bytes('[[distributions]]\nsymbol = "XYZ.TO"\n'
                          'record_date = 2025-06-30\nper_share = 0.50\n'
                          .encode("utf-8-sig"))
            self.assertEqual(load_rows(p), [("XYZ.TO", "2025-06-30", 0.5)])

    def test_s025_13_symbol_case_insensitive(self):
        from taxjson.bin.taxjson_apply_distributions import load_rows
        with tempfile.TemporaryDirectory() as tmp:
            p = _dist_toml(Path(tmp) / "taxjson.toml", "xaw.to",
                           "2025-06-30", "0.50")
            rows = load_rows(p)
        self.assertEqual(rows, [("XAW.TO", "2025-06-30", 0.5)])
        adj, n, _ = self._apply(
            [{"action": "BUYSELL", "date": "2025-01-15", "symbol": "XAW.TO",
              "quantity": 100.0}], rows)
        self.assertEqual(n, 1)
        self.assertAlmostEqual(adj[0]["net_amount"], 50.0)

    def test_s000_07_split_inside_settle_lag(self):
        # A pre-split sale traded 06-10 10:00, settling 06-11; the 2:1
        # split posts 06-10 20:25 (IB evening batch). The engine
        # re-denominates the sale to -1000 post-split shares: 1000 held.
        from taxjson.lib.unit_balance import balance_on
        txs = [
            {"action": "BUYSELL", "date": "2026-01-05", "time": "10:00:00",
             "date_settle": "2026-01-06", "symbol": "ABC.TO",
             "quantity": 1000.0},
            {"action": "BUYSELL", "date": "2026-06-10", "time": "10:00:00",
             "date_settle": "2026-06-11", "symbol": "ABC.TO",
             "quantity": -500.0},
            {"action": "SPLIT", "date": "2026-06-10", "time": "20:25:00",
             "symbol": "ABC.TO", "symbol_new": "ABC.TO", "quantity": 2.0},
        ]
        self.assertAlmostEqual(
            balance_on(txs, "ABC.TO", "2026-12-29", "settle"), 1000.0)
        # Between execution and settlement the holder of record still
        # has the pre-split 1000 shares, split to 2000.
        self.assertAlmostEqual(
            balance_on(txs, "ABC.TO", "2026-06-10", "settle"), 2000.0)
        adj, n, _ = self._apply(txs, [("ABC.TO", "2026-12-29", 0.43)])
        self.assertAlmostEqual(adj[0]["net_amount"], 430.0, places=4)

    def test_s025_10_old_ticker_key_lands_on_live_pool(self):
        txs = [
            {"action": "BUYSELL", "date": "2026-01-05", "symbol": "OLD.TO",
             "quantity": 100.0},
            {"action": "SPLIT", "date": "2026-05-01", "symbol": "OLD.TO",
             "symbol_new": "NEW.TO", "quantity": 1.0},
        ]
        adj, n, err = self._apply(txs, [("OLD.TO", "2026-06-30", 1.0)])
        self.assertEqual(n, 1)
        self.assertEqual(adj[0]["symbol"], "NEW.TO", err)
        self.assertAlmostEqual(adj[0]["net_amount"], 100.0)
        # The current ticker keyed BEFORE the rename lands on OLD.TO,
        # the pool live on that date (the rename then carries it).
        adj, n, _ = self._apply(txs, [("NEW.TO", "2026-03-31", 1.0)])
        self.assertEqual((n, adj[0]["symbol"]), (1, "OLD.TO"))

    def test_s025_22_key_goes_through_ticker_map(self):
        from taxjson.bin.taxjson_apply_distributions import main
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            base = t / "margin_base.json"
            base.write_text(json.dumps({"transactions": [
                {"action": "BUYSELL", "date": "2026-01-05",
                 "symbol": "ABC.TO", "quantity": 100.0,
                 "account": "margin"}]}))
            _dist_toml(t / "taxjson.toml", "ABC.US", "2026-06-30", "1.00")
            (t / "ticker.map").write_text("TOBASE ABC.US ABC.TO\n")
            rc, err = _quiet(main, [str(base), "--config",
                                    str(t / "taxjson.toml"),
                                    "--ticker-map", str(t / "ticker.map")])
            self.assertEqual(rc, 0)
            doc = json.loads(base.read_text())
        adj = [x for x in doc["transactions"] if x["action"] == "ADJUST"]
        self.assertEqual(len(adj), 1, err)
        self.assertEqual(adj[0]["symbol"], "ABC.TO")
        self.assertAlmostEqual(adj[0]["net_amount"], 100.0)

    def test_tj5044_a_malformed_map_line_stops_before_writing(self):
        # `GLOBAL OLD.TO NEW.TO EXTRA` drops its rule: the [[distributions]]
        # row on OLD.TO then named no holding, the book was rewritten
        # with no adjustment and the tool exited 0. `tjs run` refuses
        # the same map; the standalone tool now does, naming the line.
        from taxjson.bin.taxjson_apply_distributions import main
        from _tmpfiles import private_dir
        t = Path(private_dir())
        base = t / "margin_base.json"
        book = json.dumps({"transactions": [
            {"action": "BUYSELL", "date": "2025-02-03", "time": "10:00:00",
             "symbol": "NEW.TO", "quantity": 10.0, "net_amount": 100.0,
             "currency": "CAD", "account": "margin"}]})
        _dist_toml(t / "taxjson.toml", "OLD.TO", "2025-12-29", "0.5")
        argv = [str(base), "--config", str(t / "taxjson.toml"),
                "--account", "margin", "--country", "canada",
                "--ticker-map", str(t / "ticker.map")]
        for line, rc_want, n_adj in (("GLOBAL OLD.TO NEW.TO EXTRA", 2, 0),
                                     ("GLOBAL OLD.TO NEW.TO", 0, 1)):
            with self.subTest(line=line):
                base.write_text(book)
                (t / "ticker.map").write_text(line + "\n")
                rc, err = _quiet(main, argv)
                self.assertEqual(rc, rc_want, err)
                doc = json.loads(base.read_text())
                adj = [x for x in doc["transactions"]
                       if x["action"] == "ADJUST"]
                self.assertEqual(len(adj), n_adj, err)
        base.write_text(book)
        (t / "ticker.map").write_text("GLOBAL OLD.TO NEW.TO EXTRA\n")
        rc, err = _quiet(main, argv)
        self.assertEqual(base.read_text(), book)     # nothing written
        self.assertIn("1 problem(s) in", err)
        self.assertIn("ticker.map:1:", err)
        self.assertIn("'GLOBAL OLD.TO NEW.TO EXTRA'", err)
        self.assertIn("nothing was written", err)

    def test_tj5044_each_problem_is_headed_by_its_file(self):
        # A tobase.map line's problem was headed with the ticker.map's path
        # (the TJ-0125 class), and the reason given ("a dropped rename")
        # was untrue of a QUOTE line or of two contradictory lines.
        from taxjson.bin.taxjson_apply_distributions import main
        from _tmpfiles import private_dir
        t = Path(private_dir())
        base = t / "margin_base.json"
        book = json.dumps({"transactions": [
            {"action": "BUYSELL", "date": "2025-02-03", "time": "10:00:00",
             "symbol": "NEW.TO", "quantity": 10.0, "net_amount": 100.0,
             "currency": "CAD", "account": "margin"}]})
        # (a Canadian project's ticker.map is read with its tobase.map)
        _dist_toml(t / "taxjson.toml", "OLD.TO", "2025-12-29", "0.5")
        (t / "taxjson.toml").write_text(
            '[settings]\nyear = 2025\ncountry = "canada"\n\n'
            + (t / "taxjson.toml").read_text())
        tmap = t / "ticker.map"
        argv = [str(base), "--config", str(t / "taxjson.toml"),
                "--account", "margin", "--country", "canada",
                "--ticker-map", str(tmap)]
        base.write_text(book)
        tmap.write_text("GLOBAL OLD.TO NEW.TO\n")
        (t / "tobase.map").write_text("TOBASE QZA.US\n")
        rc, err = _quiet(main, argv)
        self.assertEqual(rc, 2, err)
        self.assertEqual(base.read_text(), book)
        self.assertIn(f"1 problem(s) in {t / 'tobase.map'}; nothing was "
                      f"written", err)
        self.assertIn("- tobase.map:1:", err)
        self.assertNotIn(f"in {tmap}", err)
        # Both files' problems, each file named once; a reason true of
        # every kind (a malformed QUOTE line, two targets for one symbol).
        tmap.write_text("GLOBAL OLD.TO NEW.TO\nGLOBAL OLD.TO OTHER.TO\n"
                        "QUOTE\n")
        rc, err = _quiet(main, argv)
        self.assertEqual(rc, 2, err)
        self.assertIn(f"3 problem(s) in {tmap} and {t / 'tobase.map'}; "
                      f"nothing was written", err)
        self.assertIn("- ticker.map:2:", err)
        self.assertIn("- ticker.map:3:", err)
        self.assertNotIn("dropped rename", err)
        self.assertIn("`tjs run` refuses these lines too", err)
        self.assertEqual(base.read_text(), book)

    def test_s026_00_income_not_counted_is_said(self):
        adj, n, err = self._apply(
            [{"action": "BUYSELL", "date": "2024-01-15", "symbol": "XIC.TO",
              "quantity": 1000.0}], [("XIC.TO", "2024-12-30", 0.5)])
        self.assertEqual(n, 1)
        self.assertIn("not counted as income", err)

    def test_run_passes_ticker_map(self):
        # End to end: TOBASE consolidates ABC.US into ABC.TO; the map
        # row keyed by the broker's listing still raises the ACB.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "inputs" / "margin").mkdir(parents=True)
            (root / "taxjson.toml").write_text(
                '[settings]\nyear = 2026\ncountry = "canada"\n'
                'base_currency = "CAD"\nsource_currencies = []\n'
                '[accounts.margin]\ntype = "taxable"\n')
            (root / "inputs" / "margin" / "book.tt").write_text(
                "BUYSELL 2026-01-05 10:00:00 ABC.US 100 CAD 10 -1000 0\n"
                "BUYSELL 2026-09-01 10:00:00 ABC.TO -100 CAD 12 1200 0\n")
            (root / "ticker.map").write_text("GLOBAL ABC.US ABC.TO\n")
            with (root / "taxjson.toml").open("a") as f:
                f.write('[[distributions]]\nsymbol = "ABC.US"\n'
                        'record_date = 2026-06-30\nper_share = 1.00\n')
            r = _run_cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertIn("+100.00 ACB adjustment", r.stderr)
            g = json.loads((root / "work" /
                            "margin_gains_wash.json").read_text())
        self.assertAlmostEqual(float(g["summary"]["total_gain"]), 100.0,
                               places=2)


# ================================================================== RBC
def _rbc_events(tmp, *rows, context=()):
    from taxjson.lib.rbc_corp_actions import parse_rbc_corporate_actions
    p = _rbc_file(tmp, "rbc.csv", *rows)
    ctx = [_rbc_file(tmp, f"ctx{i}.csv", *c) for i, c in enumerate(context)]
    evs, err = _quiet(parse_rbc_corporate_actions, p, "margin",
                      context_files=[p] + ctx)
    return evs, err


class TestRbcThousandsRatios(unittest.TestCase):
    @rule(R.CA_CORP_01)
    def test_s073_19_one_for_one_thousand(self):
        from taxjson.lib.corp_actions import _rbc_stated_ratio
        self.assertAlmostEqual(_rbc_stated_ratio(
            "REV - FOO CORP REV SPLIT TO FOO CORP NEW; 1 FOR 1,000"), 0.001)
        self.assertAlmostEqual(_rbc_stated_ratio(
            "MGR - FOO CORP MERGER TO BARCO INC 1 NEW = 1,000 OLD"), 0.001)
        self.assertAlmostEqual(_rbc_stated_ratio(
            "REV - FOO CORP REV SPLIT TO FOO CORP NEW; 1 FOR 10"), 0.1)

    @rule(R.CA_CORP_03)
    def test_s073_14_merger_ratio_with_comma(self):
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _rbc_events(
                tmp,
                _rbc_row("2025-06-02", "Buy", "FOOC", "FOO CORP", "1500",
                         "-3009.95", "USD", "FOO CORP BUY", price="2"),
                _rbc_row("2025-09-10", "Reorganization", "F012345",
                         "FOO CORP", "-1500", "0", "USD",
                         "MGR - FOO CORP MERGER TO BARCO INC "
                         "1 NEW = 1,000 OLD"),
                _rbc_row("2025-09-10", "Reorganization", "BARC",
                         "BARCO INC", "1", "0", "USD",
                         "MGR - BARCO INC SHRS RECEIVED THRU MERGER"))
        self.assertEqual(len(evs), 1, err)
        self.assertEqual((evs[0].ratio_new, evs[0].ratio_old), (1.0, 1000.0))
        self.assertIn("BARCO INC", evs[0].raw_descriptions[0])

    def test_phantom_holdings_ratio_regex(self):
        from taxjson.lib.missing_history import _RATIO_RE
        m = _RATIO_RE.search("MERGER TO BARCO INC 1 NEW = 1,000 OLD")
        self.assertEqual(m.group(2).replace(",", ""), "1000")


class TestRbcPairing(unittest.TestCase):
    def test_s071_19_xch_pairs_by_strike(self):
        rows = [
            _rbc_row("2025-02-10", "Reorganization", "8AAAAA1", "", "-1",
                     "0", "CAD", "XCH - CALL .QVM   06/20/25    41 QVM "
                     "CORP ADJ: SPCL CASH DIVD"),
            _rbc_row("2025-02-10", "Reorganization", "8AAAAA2", "", "-1",
                     "0", "CAD", "XCH - CALL .QVM   06/20/25    47 QVM "
                     "CORP ADJ: SPCL CASH DIVD"),
            # the 46.25 receipt listed first
            _rbc_row("2025-02-10", "Reorganization", "8BBBBB2", "", "1",
                     "0", "CAD", "XCH - CALL .QVM   06/20/25    46.25 QVM "
                     "CORP ADJ: SPCL CASH DIVD"),
            _rbc_row("2025-02-10", "Reorganization", "8BBBBB1", "", "1",
                     "0", "CAD", "XCH - CALL .QVM   06/20/25    40.25 QVM "
                     "CORP ADJ: SPCL CASH DIVD"),
        ]
        import itertools
        for perm in itertools.permutations(rows):
            with tempfile.TemporaryDirectory() as tmp:
                p = _rbc_pairing(tmp, *perm)
            pairs = sorted((e.removal.symbol, e.receipt.symbol)
                           for e in p.events if e.kind == 'option_adjust')
            self.assertEqual(pairs, [("8AAAAA1", "8BBBBB1"),
                                     ("8AAAAA2", "8BBBBB2")])

    def test_s071_20_no_lone_candidate_guess(self):
        rows = [
            _rbc_row("2025-12-29", "Reorganization", "A012345",
                     "ALPHA WIDGETS INC", "-100", "0", "USD", "MGR - "),
            _rbc_row("2025-12-30", "Reorganization", "B054321",
                     "BETA MINING CORP", "-50", "0", "USD",
                     "MGR - BETA MINING CORP TO BETA MINING CORP NEW"),
            _rbc_row("2025-12-30", "Reorganization", "BMC",
                     "BETA MINING CORP NEW", "50", "0", "USD",
                     "MGR - BETA MINING CORP NEW SHRS RECEIVED THRU MERGER"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            p = _rbc_pairing(tmp, *rows)
        pairs = [(e.removal.symbol, e.receipt.symbol) for e in p.events]
        self.assertEqual(pairs, [("B054321", "BMC")])
        self.assertEqual([u.symbol for u in p.unmatched], ["A012345"])

    def test_s071_20_half_token_is_not_a_name_match(self):
        rows = [
            _rbc_row("2025-12-29", "Reorganization", "A012345",
                     "ALPHA RESOURCES INC", "-100", "0", "USD", "MGR - "),
            _rbc_row("2025-12-30", "Reorganization", "AGN",
                     "ALPHA GOLD CORP", "50", "0", "USD",
                     "MGR - ALPHA GOLD CORP SHRS RECEIVED THRU MERGER"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            p = _rbc_pairing(tmp, *rows)
        self.assertEqual(p.events, [])
        self.assertEqual(len(p.unmatched), 2)

    def test_s071_24_roc_word_in_company_name_is_not_roc(self):
        rows = [
            _rbc_row("2025-05-01", "Reorganization", "R012345",
                     "ROC OIL CORP", "-100", "500.00", "CAD",
                     "MER - ROC OIL CORP DEFAULT: C$5.00 + .5 NEW SHS PER "
                     "1 OLD"),
            _rbc_row("2025-05-01", "Reorganization", "ROX", "ROC OIL CORP",
                     "50", "0", "CAD",
                     "MGR - ROC OIL CORP NEW SHRS RECEIVED THRU MER"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            p = _rbc_pairing(tmp, *rows)
        self.assertEqual(len(p.events), 1)
        self.assertEqual(p.events[0].roc_amount, 0.0)
        from taxjson.lib.corp_actions import _RBC_ROC_RE
        self.assertTrue(_RBC_ROC_RE.search(
            "MER - SAMPLE CORP COM NEW DEFAULT: ROC OF C$1.2345 "
            "+ .950000 NEW SHS PER 1 OLD"))

    @rule(R.CA_CORP_03)
    def test_s072_00_cross_issuer_xch_to_needs_election(self):
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _rbc_events(
                tmp,
                _rbc_row("2025-01-10", "Buy", "MPLE", "MAPLE ENERGY CORP",
                         "500", "-10009.95", "CAD", "MAPLE ENERGY CORP",
                         price="20"),
                _rbc_row("2025-06-02", "Reorganization", "M012345",
                         "MAPLE ENERGY CORP", "-500", "0", "CAD",
                         "MGR - MAPLE ENERGY CORP XCH TO OVERSEAS ENERGY "
                         "INC; 1 FOR 5"),
                _rbc_row("2025-06-02", "Reorganization", "OVRX",
                         "OVERSEAS ENERGY INC", "100", "0", "CAD",
                         "MGR - OVERSEAS ENERGY INC SHRS RECEIVED THRU "
                         "MERGER"))
        self.assertEqual(len(evs), 1, err)
        ev = evs[0]
        self.assertEqual(ev.action_type, "merger")
        self.assertEqual((ev.source_symbol, ev.target_symbol),
                         ("MPLE.TO", "OVRX.TO"))
        self.assertAlmostEqual(ev.ratio, 0.2)

    @rule(R.CA_CORP_02)
    def test_same_issuer_exchange_stays_a_reorg(self):
        rows = [
            _rbc_row("2024-04-30", "Reorganization", "X000009",
                     "CELESTA INC SUBORD VTG SHS", "-175", "0", "CAD",
                     "MGR - CELESTA INC SUBORD VTG SHS XCH TO CELESTA INC "
                     "1 FOR 1"),
            _rbc_row("2024-04-30", "Reorganization", "CLX",
                     "CELESTA INC COM", "175", "0", "CAD",
                     "MGR - CELESTA INC COM SHRS RECEIVED THRU MERGER"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            p = _rbc_pairing(tmp, *rows)
        self.assertEqual([e.kind for e in p.events], ["reorg"])

    def test_s071_22_short_merger_is_refused(self):
        rows = [
            _rbc_row("2025-03-03", "Reorganization", "O000001",
                     "OLDR CORPORATION", "100", "0", "CAD",
                     "MGR - OLDR CORPORATION MERGER TO NEWR CORPORATION "
                     "1 NEW = 1 OLD"),
            _rbc_row("2025-03-03", "Reorganization", "NEWR",
                     "NEWR CORPORATION", "-100", "0", "CAD",
                     "MGR - NEWR CORPORATION SHRS RECEIVED THRU MERGER"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            p = _rbc_pairing(tmp, *rows)
            evs, err = _rbc_events(tmp, *rows)
        self.assertEqual(p.events, [])
        self.assertEqual(len(p.unmatched), 2)
        self.assertEqual(evs, [])
        self.assertIn("SHORT", err)


class TestRbcSymbolResolution(unittest.TestCase):
    _SPIN = ("DIS - NEWCO HOLDINGS INC SPINOFF ON 120 SHS FROM SEC# P000001 "
             "{parent} REC 03/01/25 PAY 03/05/25")

    def _spin(self, parent, qty="30", cur="USD", date="2025-03-05"):
        return _rbc_row(date, "Reorganization", "NEWC", "NEWCO HOLDINGS INC", qty,
                        "0", cur, self._SPIN.format(parent=parent))

    def test_s019_05_parent_listing_is_its_own(self):
        # Parent bought on the TSX; the spun-off shares arrive in USD.
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _rbc_events(
                tmp,
                _rbc_row("2024-05-01", "Buy", "PAR", "PARENTCO INC", "120",
                         "-6000", "CAD", "PARENTCO INC", price="50"),
                self._spin("PARENTCO INC"))
        self.assertEqual(evs[0].source_symbol, "PAR.TO", err)
        self.assertEqual(evs[0].target_symbol, "NEWC.US")

    def test_s019_06_option_code_is_never_the_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _rbc_events(
                tmp,
                _rbc_row("2025-01-10", "Sell", "8ABCDE1",
                         "CALL .ACME 01/15/27 50 ACME TECHNOLOGIES INC",
                         "-1", "300", "USD",
                         "CALL .ACME 01/15/27 50 ACME TECHNOLOGIES INC",
                         price="3"),
                self._spin("ACME TECHNOLOGIES INC"))
        self.assertNotIn("8ABCDE1", evs[0].source_symbol)
        self.assertIn("not traded", err)

    def test_s072_02_fuzzy_parent_needs_both_names_to_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _rbc_events(
                tmp,
                _rbc_row("2025-01-10", "Buy", "BEPC",
                         "BROOKFIELD RENEWABLE CORP", "100", "-3000", "USD",
                         "BROOKFIELD RENEWABLE CORP", price="30"),
                self._spin("BROOKFIELD CORP"))
        self.assertNotEqual(evs[0].source_symbol, "BEPC.US")
        self.assertIn("not traded", err)

    def test_fuzzy_parent_still_resolves_real_shapes(self):
        # Two description shapes: 'QZ AEROSPACE' -> the 'QZ AEROSPACE
        # COMMON STOCK' line; 'QUARTZ ETHEREUM TR ETH' -> the trust's
        # 'ETF SHS' line.
        for parent, sym, symdesc in (
                ("QZ AEROSPACE", "QZAX", "QZ AEROSPACE COMMON STOCK"),
                ("QUARTZ ETHEREUM TR ETH", "QETX",
                 "QUARTZ ETHEREUM TR ETF SHS")):
            with tempfile.TemporaryDirectory() as tmp:
                evs, err = _rbc_events(
                    tmp,
                    _rbc_row("2024-01-10", "Buy", sym, symdesc, "80",
                             "-2000", "USD", symdesc, price="25"),
                    self._spin(parent))
            self.assertEqual(evs[0].source_symbol, f"{sym}.US", err)

    def test_s074_09_merger_source_by_removal_currency(self):
        # B2GOLD-style: one company traded as BTOX (CAD) and BTGX (USD);
        # the USD removal under a temporary code is the USD holding,
        # whatever the file order.
        rows = [
            _rbc_row("2025-01-10", "Buy", "BTGX", "BTWO GOLD CORP", "200",
                     "-600", "USD", "BTWO GOLD CORP", price="3"),
            _rbc_row("2025-02-10", "Buy", "BTOX", "BTWO GOLD CORP", "100",
                     "-400", "CAD", "BTWO GOLD CORP", price="4"),
            _rbc_row("2025-02-11", "Sell", "BTOX", "BTWO GOLD CORP", "-100",
                     "410", "CAD", "BTWO GOLD CORP", price="4.1"),
            _rbc_row("2025-06-02", "Reorganization", "H012345",
                     "BTWO GOLD CORP", "-200", "0", "USD",
                     "MGR - BTWO GOLD CORP MERGER TO BIGCO INC "
                     "1 NEW = 2 OLD"),
            _rbc_row("2025-06-02", "Reorganization", "BIGCO", "BIGCO INC",
                     "100", "0", "USD",
                     "MGR - BIGCO INC SHRS RECEIVED THRU MERGER"),
        ]
        for order in (rows, list(reversed(rows))):
            with tempfile.TemporaryDirectory() as tmp:
                evs, err = _rbc_events(tmp, *order)
            self.assertEqual(evs[0].source_symbol, "BTGX.US", err)

    def test_s072_04_spinoff_on_short_parent_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _rbc_events(
                tmp,
                _rbc_row("2025-01-10", "Sell", "PRB", "PARENTCO INC",
                         "-100", "6000", "CAD", "PARENTCO INC", price="60"),
                self._spin("PARENTCO INC", qty="-20", cur="CAD"))
        self.assertEqual(evs, [])
        self.assertIn("SHORT", err)


# ============================================================= Questrade
_QT_H = ('Transaction Date,Settlement Date,Action,Symbol,Description,'
         'Quantity,Price,Gross Amount,Commission,Net Amount,Currency,'
         'Activity Type,Account #,Account Type\n')


def _qt(date, action, sym, desc, qty, cur, activity, price='0',
        net='0'):
    return (f'{date} 12:00:00 AM,{date} 12:00:00 AM,{action},{sym},{desc},'
            f'{qty},{price},{net},0,{net},{cur},{activity},55500001,'  # pii-ok
            f'Individual margin\n')


def _qt_events(tmp, *files):
    from taxjson.lib.corp_extract import extract_events
    from taxjson.lib.corp_actions import parse_questrade_corporate_actions
    paths = []
    for i, (header, rows) in enumerate(files):
        p = Path(tmp) / f"qt_{i}.csv"
        p.write_text(header + ''.join(rows))
        paths.append(p)
    return _quiet(extract_events, parse_questrade_corporate_actions,
                  paths, 'margin')


_SPIN = ('WTS {tgt} SPINOFF ON 100 SHS FROM SEC# J000001 {parent} '
         'REC 03/01/25 PAY 03/05/25')


class TestQuestradeSpinoffSymbols(unittest.TestCase):
    def test_r1_141_dotted_target_gets_market_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _qt_events(tmp, (_QT_H, [
                _qt('2025-01-10', 'Buy', 'ABC', 'ABC CORP', '100', 'USD',
                    'Trades', '10', '-1000'),
                _qt('2025-03-05', 'DIS', 'ABC.WS',
                    _SPIN.format(tgt='ABC CORP', parent='ABC CORP'), '10',
                    'USD', 'Dividends')]))
        self.assertEqual((evs[0].source_symbol, evs[0].target_symbol),
                         ('ABC.US', 'ABC.WS.US'), err)

    def test_s074_07_venture_listing_like_the_parser(self):
        from taxjson.lib.brokerages.questrade import QuestradeBrokerage
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _qt_events(tmp, (_QT_H, [
                _qt('2025-01-10', 'Buy', 'ABC.VN', 'ABC MINING CORP', '100',
                    'CAD', 'Trades', '10', '-1000'),
                _qt('2025-03-05', 'DIS', 'NEWCO.VN',
                    _SPIN.format(tgt='NEWCO', parent='ABC MINING CORP'),
                    '10', 'CAD', 'Dividends')]))
        q = QuestradeBrokerage()
        self.assertEqual(
            (evs[0].source_symbol, evs[0].target_symbol),
            (q.apply_currency_suffix('ABC.VN', 'CAD'),
             q.apply_currency_suffix('NEWCO.VN', 'CAD')), err)

    def test_s020_02_padded_header(self):
        padded = ', '.join(_QT_H.strip().split(',')) + '\n'
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _qt_events(tmp, (padded, [
                _qt('2025-01-10', 'Buy', 'ABC', 'ABC CORP', '100', 'USD',
                    'Trades', '10', '-1000'),
                _qt('2025-03-05', 'DIS', 'ABCW',
                    _SPIN.format(tgt='ABC CORP', parent='ABC CORP'), '10',
                    'USD', 'Dividends')]))
        self.assertEqual(len(evs), 1, err)
        self.assertEqual(evs[0].source_symbol, 'ABC.US')

    def test_s073_05_s074_08_parent_is_the_listing_held(self):
        # QUUX bought and sold on the TSX, then bought on the NYSE: the
        # parent of a USD spin-off is the NYSE line, in either row order.
        rows = [
            _qt('2025-01-05', 'Buy', 'QUUX.TO', 'QUUX CORP', '100', 'CAD',
                'Trades', '10', '-1000'),
            _qt('2025-01-20', 'Sell', 'QUUX.TO', 'QUUX CORP', '-100', 'CAD',
                'Trades', '11', '1100'),
            _qt('2025-02-03', 'Buy', 'QUUX', 'QUUX CORP', '100', 'USD',
                'Trades', '8', '-800'),
            _qt('2025-03-05', 'DIS', 'QUUXW',
                _SPIN.format(tgt='QUUX CORP', parent='QUUX CORP'), '10',
                'USD', 'Dividends'),
        ]
        for order in (rows, list(reversed(rows))):
            with tempfile.TemporaryDirectory() as tmp:
                evs, err = _qt_events(tmp, (_QT_H, order))
            self.assertEqual(evs[0].source_symbol, 'QUUX.US', err)

    def test_s074_08_two_live_listings_not_guessed(self):
        rows = [
            _qt('2025-01-05', 'Buy', 'BTO.TO', 'BTWO GOLD CORP', '100',
                'CAD', 'Trades', '4', '-400'),
            _qt('2025-01-06', 'Buy', 'BTG', 'BTWO GOLD CORP', '100', 'USD',
                'Trades', '3', '-300'),
            _qt('2025-03-05', 'DIS', 'NEWC',
                _SPIN.format(tgt='NEWC', parent='BTWO GOLD CORP'), '10',
                'USD', 'Dividends'),
        ]
        ids = set()
        for order in (rows, list(reversed(rows))):
            with tempfile.TemporaryDirectory() as tmp:
                evs, err = _qt_events(tmp, (_QT_H, order))
            self.assertNotIn(evs[0].source_symbol, ('BTO.TO', 'BTG.US'))
            self.assertIn('several listings', err)
            ids.add(evs[0].event_id)
        self.assertEqual(len(ids), 1)

    def test_s073_09_chain_across_the_year_boundary(self):
        placeholder = _qt('2025-12-30', 'DIS', '',
                          'WTS QZD CORP SPINOFF ON 1000 SHS FROM SEC# '
                          'J000002 QZD CORP REC 12/29/25 PAY 12/30/25',
                          '100', 'USD', 'Dividends')
        release = _qt('2026-01-02', 'DIS', 'QZDW',
                      'WTS QZD CORP SPINOFF ON 1000 SHS REC 12/29/25 PAY '
                      '12/30/25 RELEASING AS RIGHTS DIST', '-100', 'USD',
                      'Dividends')
        repost = _qt('2026-01-02', 'DIS', 'QZDW',
                     'QZD CORP PENDING RTS DIST ON 1000 SHS REC 12/29/25 '
                     'PAY 12/30/25', '100', 'USD', 'Dividends')
        buy = _qt('2025-06-02', 'Buy', 'QZD', 'QZD CORP', '1000', 'USD',
                  'Trades', '1', '-1000')
        with tempfile.TemporaryDirectory() as tmp:
            one, _ = _qt_events(tmp, (_QT_H, [buy, placeholder, release,
                                             repost]))
        with tempfile.TemporaryDirectory() as tmp:
            split, err = _qt_events(tmp, (_QT_H, [buy, placeholder]),
                                    (_QT_H, [release, repost]))
        from taxjson.lib.corp_actions import combine_broker_copies
        split = combine_broker_copies(split, stream=io.StringIO())
        self.assertEqual(len(one), 1)
        self.assertEqual([(e.event_id, e.qty_received) for e in split],
                         [(one[0].event_id, 100.0)], err)
        self.assertNotIn('SKIPPED', err)


class TestQuestradeLegsTheStageBooks(unittest.TestCase):
    """One rule says which rows are a spin-off chain's legs for the parser
    (which leaves them to the corporate-action stage and says so) and for
    the stage that books them (`qt_ca_leg`: Action DIS as the parser reads
    it). A leg under Action DIV, or `dis` in lower case, was announced as
    booked by the stage, which read Action `DIS` as written alone: its
    shares were booked by no one, behind a note (backlog TJ-5901). Now a
    `dis` leg is booked, and a DIV row of a chain's words is UNBOOKED. A
    leg under Activity Type FX conversion is the stage's too; any other row
    there that moves units is UNBOOKED, never the conversion's quiet
    non-event (TJ-5902)."""

    _PARENT = _qt('2025-01-10', 'Buy', 'ZQP.TO', 'ZQP CORP', '400', 'CAD',
                  'Trades', '20', '-8000')
    _LEG = ('ZQS SPINCO LTD SPINOFF ON 400 SHS FROM SEC# K000001 ZQP CORP '
            'REC 03/01/25 PAY 03/05/25')

    def _read(self, action, kind='Dividends', sym='ZQS', leg=None, qty='40',
              net='0'):
        """(events, the parse's skip classes, the parse's UNBOOKED lines,
        the s.86.1 rows of each event at an allocated cost of 1300); the
        stage's messages in `self.stage_err`."""
        from taxjson.lib.brokerages.questrade import QuestradeBrokerage
        from taxjson.lib.corp_actions import resolve_event
        rows = [self._PARENT, _qt('2025-03-05', action, sym, leg or self._LEG,
                                  qty, 'CAD', kind, net=net)]
        with tempfile.TemporaryDirectory() as tmp:
            evs, self.stage_err = _qt_events(tmp, (_QT_H, rows))
            parser = QuestradeBrokerage()
            parser.account_context = QuestradeBrokerage.prepare_files(
                [Path(tmp) / "qt_0.csv"])
            txs, err = _quiet(parser.parse_file, Path(tmp) / "qt_0.csv")
        split = [_quiet(resolve_event, e, 'rollover_s_86_1', 'canada',
                        {'allocated_acb_cad': 1300.0})[0] for e in evs]
        unbooked = [ln for ln in err.splitlines() if 'UNBOOKED' in ln]
        return evs, txs, parser.skip_classes(), unbooked, split

    def _booked_by_the_stage(self, action='DIS', kind='Dividends'):
        evs, txs, (known, reported, rest), unbooked, split = self._read(action, kind)
        # The parser books the purchase alone, and says the leg is the stage's.
        self.assertEqual([t['symbol'] for t in txs], ['ZQP.TO'])
        self.assertEqual(
            known, {"DIS corporate-action leg (quantity-bearing; "
                    "booked by taxjson-corp-actions)": 1})
        self.assertEqual((reported, rest, unbooked), ({}, {}, []))
        # The stage books its 40 shares from the parent it holds, and the
        # s.86.1 election moves 1300 of the parent's cost to them.
        self.assertEqual(
            [(e.action_type, e.source_symbol, e.target_symbol, e.qty_received)
             for e in evs], [('spinoff', 'ZQP.TO', 'ZQS.TO', 40.0)])
        self.assertNotIn("several listings", self.stage_err)
        [rows] = split
        self.assertEqual(
            sorted((r['action'], r['symbol'], r.get('quantity'), r['net_amount'])
                   for r in rows),
            [('ADJUST', 'ZQP.TO', None, -1300.0), ('BUYSELL', 'ZQS.TO', 40.0, 1300.0)])

    @rule(R.CA_CORP_06)
    def test_a_dis_leg_in_either_case_is_the_stages_and_splits_the_cost(self):
        for action in ('DIS', 'dis'):
            with self.subTest(action=action):
                self._booked_by_the_stage(action)

    @rule(R.CA_CORP_06)
    def test_a_leg_of_shares_under_any_activity_type_is_the_stages(self):
        # Under Trades or Transfers the leg's row named the child by the
        # parent's company: the parent "traded under several listings", the
        # spin-off came from its SEC# code, and the s.86.1 cost stayed in
        # both pools (the review of TJ-5901, P1-3). Under FX conversion the
        # parser called it a conversion's leg while the stage booked it.
        for kind in ('Other', 'Transfers', 'Trades', 'Corporate actions',
                     'FX conversion'):
            with self.subTest(kind=kind):
                self._booked_by_the_stage('DIS', kind)

    def test_a_leg_under_trades_names_no_listing_of_the_child(self):
        # The child trades in USD alone; read as a trade, the CAD leg under
        # Trades gave it a CAD listing too, and the parent's (CAD) then
        # decided the child's: ZQS.TO, where its own trades are ZQS.US.
        rows = [self._PARENT,
                _qt('2025-03-05', 'DIS', 'ZQS', self._LEG, '40', 'CAD', 'Trades'),
                _qt('2025-03-10', 'Sell', 'ZQS', 'ZQS SPINCO LTD', '-10', 'USD',
                    'Trades', '5', '50')]
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _qt_events(tmp, (_QT_H, rows))
        self.assertEqual([e.target_symbol for e in evs], ['ZQS.US'], err)

    def test_a_cash_in_lieu_in_lower_case_is_the_spin_offs(self):
        # The stage reads the fraction's cash by the parser's rule (`qt_cil_row`).
        for action in ('CIL', 'cil'):
            rows = [self._PARENT,
                    _qt('2025-03-05', 'DIS', 'ZQS', self._LEG, '40', 'CAD',
                        'Dividends'),
                    _qt('2025-03-06', action, 'ZQS', 'ZQS SPINCO LTD CASH IN LIEU '
                        'OF 0.5 SHS', '0', 'CAD', 'Other', net='3.00')]
            with self.subTest(action=action), tempfile.TemporaryDirectory() as tmp:
                evs, err = _qt_events(tmp, (_QT_H, rows))
                self.assertEqual([e.cash_in_lieu for e in evs], [3.0], err)

    def test_a_leg_with_no_symbol_is_unbooked_never_skipped(self):
        # A chain of no Symbol (its placeholder alone): no one books its 100,
        # and the stage says so UNBOOKED, with its row key, so `run --strict`
        # stops; a plain warning in work/*.diag was all (P1-4).
        evs, txs, (known, _rep, _rest), _unb, _split = self._read('DIS', sym='')
        self.assertEqual(evs, [])
        [line] = [ln for ln in self.stage_err.splitlines() if 'UNBOOKED' in ln]
        self.assertIn('[row=', line)
        self.assertIn('Questrade DIS chain of 40 units has NO resolvable target symbol', line)

    def test_a_split_or_stock_dividend_in_a_chains_words_is_booked_once(self):
        # The parser books a split's or stock dividend's row itself (its
        # branches first): the stage reads no leg there (P2-3).
        for leg, booked in (
                ('ZQS SPINOFF ETF STK DIV ON 400 SHS REC 03/01/25 PAY 03/05/25',
                 ('BUYSELL', 40.0)),
                ('ZQS SPINOFF ETF STK SPLIT ON 400 SHS', ('SPLIT', 1.1)),
                ('ZQS INC STOCK DIVIDEND SPINOFF ON 400 SHS FROM SEC# K000001 ZQP '
                 'CORP REC 03/01/25 PAY 03/05/25', ('BUYSELL', 40.0))):
            with self.subTest(leg=leg):
                evs, txs, _c, _unb, _split = self._read('DIS', sym='ZQP.TO', leg=leg)
                self.assertEqual(evs, [])
                self.assertEqual([(t['action'], t['quantity']) for t in txs][1:],
                                 [booked])

    def test_a_leg_with_cash_is_refused_and_one_of_no_units_moves_nothing(self):
        # P2-4, under Activity Type Other: shares and cash on one leg are
        # refused, naming the row, as under Dividends (it was UNBOOKED); a leg
        # with a blank Quantity moves nothing (a skip, as before part 2).
        from taxjson.lib.brokerages.base import BrokerageParseError
        with self.assertRaises(BrokerageParseError) as cm:
            self._read('DIS', 'Other', net='5.00')
        self.assertIn('qt_0.csv line 3: a DIS row carries both a quantity (40) '
                      'and cash (5.00', str(cm.exception))
        evs, txs, (known, reported, rest), unbooked, _s = self._read(
            'DIS', 'Other', qty='')
        self.assertEqual((evs, [t['symbol'] for t in txs], reported, unbooked),
                         ([], ['ZQP.TO'], {}, []))

    def test_a_conversion_rows_units_are_unbooked_and_none_is_the_quiet_non_event(self):
        # TJ-5902: a row under a conversion's code or Activity Type that
        # moves units, and is no chain's leg, was the conversion's quiet
        # non-event: its 40 booked by no one, `run --strict` passing. A
        # Quantity of 0, or a blank one, stays that non-event; one that is
        # no number is refused, naming the line, as on any other branch.
        from taxjson.lib.brokerages.base import BrokerageParseError
        conv = 'CONVERSION - CAD/USD'
        for action, kind in (('FXT', 'FX conversion'), ('FXT', 'Other'),
                             ('', 'FX conversion')):
            with self.subTest(action=action, kind=kind):
                evs, txs, (known, reported, rest), unbooked, _s = self._read(
                    action, kind, sym='ZQP.TO', leg=conv, qty='-40')
                self.assertEqual((evs, [t['symbol'] for t in txs]), ([], ['ZQP.TO']))
                self.assertEqual((known, reported, rest),
                                 ({}, {f"FX conversion ({action or kind}) with units": 1}, {}))
                [line] = unbooked
                self.assertIn('[row=', line)
                self.assertIn(f"action {action or '?'!r} moves -40 ZQP.TO", line)
                # The units are what is not booked: the row's cash is
                # still the conversion's (the review of TJ-5902).
                self.assertIn("an FX conversion moves cash, not units — its units NOT "
                              "booked (its cash is still read as the conversion's, "
                              "for `tjs fx-cash`).", line)
        for qty in ('0', ''):
            with self.subTest(qty=qty):
                evs, txs, (known, reported, rest), unbooked, _s = self._read(
                    'FXT', 'FX conversion', sym='ZQP.TO', leg=conv, qty=qty)
                self.assertEqual((evs, [t['symbol'] for t in txs]), ([], ['ZQP.TO']))
                self.assertEqual((known, reported, rest, unbooked),
                                 ({"FX conversion (FXT)": 1}, {}, {}, []))
        with self.assertRaises(BrokerageParseError) as cm:
            self._read('FXT', 'FX conversion', sym='ZQP.TO', leg=conv, qty='abc')
        self.assertIn("qt_0.csv line 3: Quantity 'abc' is not a number", str(cm.exception))

    def test_a_conversion_row_of_units_stops_strict_and_moves_no_holding(self):
        # TJ-5902 end to end (`tjs init --single`, the shared builder): the
        # row is UNBOOKED with its key and `run --strict` stops; the books
        # hold the 400 bought (nothing books the row's 40).
        with tempfile.TemporaryDirectory() as d:
            root = init_single_project(d, keep=("margin",))
            (root / "inputs" / "margin" / "questrade_2025.csv").write_text(
                _QT_H + self._PARENT + _qt('2025-03-05', 'FXT', 'ZQP.TO',
                                           'CONVERSION - CAD/USD', '-40', 'CAD',
                                           'FX conversion'))
            strict = tj(root, "run", "--no-input", "--strict", check=False)
            r = tj(root, "run", "--no-input", check=False)
            doc = json.loads(tj(root, "list", "margin", "--json", check=False).stdout)
        self.assertNotEqual(strict.returncode, 0, console(strict))
        self.assertIn("Warning: UNBOOKED: [row=questrade_2025.csv:3:", console(strict))
        self.assertIn("--strict: margin: questrade input has event(s) the parser "
                      "could not book", flat(console(strict)))
        self.assertEqual(r.returncode, 0, console(r))
        self.assertEqual({row["symbol"]: row["qty"] for row in doc["rows"]},
                         {"ZQP.TO": 400})

    @rule(R.CA_CORP_06)
    def test_a_div_row_of_a_chains_words_is_unbooked_not_dropped(self):
        evs, txs, (known, reported, rest), unbooked, split = self._read('DIV')
        # Neither the parser nor the stage books its shares or moves the
        # parent's cost, and the run says the row is not booked.
        self.assertEqual([t['symbol'] for t in txs], ['ZQP.TO'])
        self.assertEqual((evs, split), ([], []))
        self.assertEqual(
            (known, reported, rest),
            ({}, {"spin-off or rights leg under Action DIV — not booked": 1}, {}))
        [line] = unbooked
        self.assertIn("DIV moves 40 ZQS with no cash", line)
        self.assertIn("a spin-off or rights leg under Action DIV, not DIS", line)


# ==================================================================== IB
_IB_HEAD = ('Statement,Header,Field Name,Field Value\n'
            'Statement,Data,BrokerName,Interactive Brokers\n'
            'Account Information,Header,Field Name,Field Value\n'
            'Account Information,Data,Account,U5550001\n'  # pii-ok
            'Account Information,Data,Base Currency,CAD\n')
_IB_CA = ('Corporate Actions,Header,Asset Category,Currency,Report Date,'
          'Date/Time,Description,Quantity,Proceeds,Value,Realized P/L,'
          'Code\n')
_MRG = ('SSX(CA0000000001) Merged(Acquisition) WITH US0000000002 1 for 16 '
        '({t}, {n}, {i})')


def _ib_ca(desc, qty, value, when='2025-10-22, 20:25:00', cur='CAD',
           report=None):
    return (f'Corporate Actions,Data,Stocks,{cur},{report or when[:10]},'
            f'"{when}","{desc}",{qty},0,{value},0,\n')


_OUT = _MRG.format(t='SSX', n='SSX GOLD LTD', i='CA0000000001')
_IN = _MRG.format(t='RGX', n='RGX GOLD INC', i='US0000000002')


def _ib_events(tmp, *bodies):
    from taxjson.lib.corp_extract import extract_events
    from taxjson.lib.corp_actions import (combine_broker_copies,
                                          parse_ib_corporate_actions)
    paths = []
    for i, b in enumerate(bodies):
        p = Path(tmp) / f"ib_{i}.csv"
        p.write_text(_IB_HEAD + _IB_CA + ''.join(b))
        paths.append(p)
    evs, err = _quiet(extract_events, parse_ib_corporate_actions, paths,
                      'margin')
    return combine_broker_copies(evs, stream=io.StringIO()), err


class TestIbMergers(unittest.TestCase):
    def test_s020_00_legs_in_two_statements(self):
        with tempfile.TemporaryDirectory() as tmp:
            one, _ = _ib_events(tmp, [_ib_ca(_OUT, -1600, -25920),
                                      _ib_ca(_IN, 100, 25840, cur='USD')])
        with tempfile.TemporaryDirectory() as tmp:
            split, err = _ib_events(
                tmp, [_ib_ca(_OUT, -1600, -25920)],
                [_ib_ca(_IN, 100, 25840, cur='USD',
                        report='2026-01-02')])
        self.assertEqual(len(one), 1)
        self.assertEqual([(e.event_id, e.qty_disposed, e.qty_received)
                          for e in split],
                         [(one[0].event_id, 1600.0, 100.0)], err)

    def test_s072_23_legs_stamped_a_day_apart(self):
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _ib_events(tmp, [
                _ib_ca(_OUT, -1600, -25920),
                _ib_ca(_IN, 100, 25840, cur='USD',
                       when='2025-10-23, 20:25:00')])
        self.assertEqual([(e.action_type, e.source_symbol,
                           e.qty_disposed, e.qty_received) for e in evs],
                         [('merger', 'SSX.TO', 1600.0, 100.0)], err)

    def test_half_event_blocks_loudly(self):
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _ib_events(tmp, [_ib_ca(_OUT, -1600, -25920)])
        self.assertEqual([e.action_type for e in evs], ['unsupported'])
        self.assertIn('no matching', err)

    def test_s020_07_two_listings_two_events(self):
        rows = [
            _ib_ca(_MRG.format(t='RGX.CAD', n='RGX GOLD INC',
                               i='US0000000002'), 100, 25840),
            _ib_ca(_OUT, -1600, -25920),
            _ib_ca(_MRG.format(t='RGX', n='RGX GOLD INC', i='US0000000002'),
                   50, 9275, cur='USD'),
            _ib_ca(_OUT, -800, -9300, cur='USD'),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _ib_events(tmp, rows)
        got = sorted((e.source_symbol, e.target_symbol, e.qty_disposed,
                      e.qty_received) for e in evs)
        self.assertEqual(got, [('SSX.TO', 'RGX.CAD.TO', 1600.0, 100.0),
                               ('SSX.US', 'RGX.US', 800.0, 50.0)], err)
        self.assertEqual(len({e.event_id for e in evs}), 2)

    def test_s072_24_short_merger_refused(self):
        d = ('OLDC(CA0000000301) Merged(Acquisition) WITH CA0000000302 '
             '1 for 1 ({t}, {n}, {i})')
        rows = [_ib_ca(d.format(t='OLDC', n='OLDC CORP', i='CA0000000301'),
                       100, 2000),
                _ib_ca(d.format(t='NEWC', n='NEWC CORP', i='CA0000000302'),
                       -100, -2000)]
        with tempfile.TemporaryDirectory() as tmp:
            evs, err = _ib_events(tmp, rows)
        self.assertEqual([e.action_type for e in evs], ['unsupported'])
        self.assertIn('SHORT', err)

    def test_s074_03_hop_listed_first_collapses_once(self):
        hop = ('RGX.CAD(US0000000002) Merged(Acquisition) WITH US0000000002 '
               '1 for 1 ({t}, RGX GOLD INC, US0000000002)')
        merger = [_ib_ca(_MRG.format(t='RGX.CAD', n='RGX GOLD INC',
                                     i='US0000000002'), 100, 25840),
                  _ib_ca(_OUT, -1600, -25920)]
        journal = [_ib_ca(hop.format(t='RGX.CAD'), -100, -25840,
                          when='2025-10-28, 20:25:00'),
                   _ib_ca(hop.format(t='RGX'), 100, 18500, cur='USD',
                          when='2025-10-28, 20:25:00')]
        for rows in (merger + journal, journal + merger,
                     list(reversed(merger + journal))):
            with tempfile.TemporaryDirectory() as tmp:
                evs, err = _ib_events(tmp, rows)
            self.assertEqual([(e.source_symbol, e.target_symbol)
                              for e in evs], [('SSX.TO', 'RGX.US')], err)


# ============================================================= elections
def _event(**kw):
    from taxjson.lib.corp_actions import CorporateAction
    base = dict(date='2025-06-02', time='09:30:00', action_type='spinoff',
                source_symbol='PAR.US', source_isin='US0000000901',
                target_symbol='SPN.US', target_isin='US0000000902',
                ratio_new=1, ratio_old=5, qty_disposed=0, qty_received=20,
                fmv=0.0, currency='USD', target_currency='USD',
                account='margin')
    base.update(kw)
    return CorporateAction(**base)


class TestElections(unittest.TestCase):
    @rule(R.CA_CORP_04)
    def test_r1_138_s85_1_rollover_described_as_automatic(self):
        from taxjson.lib.corp_actions import (CANADA_MERGER,
                                              FILING_REQUIRED_ELECTIONS)
        self.assertNotIn('rollover_s_85_1_5', FILING_REQUIRED_ELECTIONS)
        text = dict(CANADA_MERGER.options)
        self.assertNotIn('file nothing', text['taxable_disposition'])
        self.assertNotIn('MUST file', text['rollover_s_85_1_5'])
        self.assertIn('automatic', text['rollover_s_85_1_5'].lower())
        # s.85.1 needs a Canadian purchaser or a foreign target.
        self.assertIn('foreign', text['rollover_s_85_1_5'].lower())

    @rule(R.CA_CORP_06)
    def test_s072_15_s019_09_s86_1_allocates_cad_cost(self):
        from taxjson.lib.corp_actions import (HINTS_BY_ELECTION,
                                              resolve_event)
        keys = [h[0] for h in HINTS_BY_ELECTION['rollover_s_86_1']]
        self.assertEqual(keys, ['allocated_acb_cad'])
        self.assertIn('CAD', HINTS_BY_ELECTION['rollover_s_86_1'][0][1])
        rows = resolve_event(_event(), 'rollover_s_86_1',
                             hints={'allocated_acb_cad': 1300.0})
        buy = next(r for r in rows if r['action'] == 'BUYSELL')
        adj = next(r for r in rows if r['action'] == 'ADJUST')
        self.assertEqual((buy['currency'], buy['net_amount']),
                         ('CAD', 1300.0))
        self.assertEqual((adj['symbol'], adj['currency'],
                          adj['net_amount']), ('PAR.US', 'CAD', -1300.0))

    @rule(R.CA_CORP_06)
    def test_legacy_source_currency_allocation_still_books_and_warns(self):
        from taxjson.lib.corp_actions import resolve_event
        rows, err = _quiet(resolve_event, _event(), 'rollover_s_86_1',
                           hints={'allocated_acb': 1000.0})
        buy = next(r for r in rows if r['action'] == 'BUYSELL')
        self.assertEqual((buy['currency'], buy['net_amount']),
                         ('USD', 1000.0))
        self.assertIn('allocated_acb_cad', err)

    @rule(R.CA_CORP_06, R.CA_CORP_07)
    def test_s072_07_unknown_or_missing_hint_is_refused(self):
        from taxjson.lib.corp_actions import resolve_event
        with self.assertRaises(ValueError) as cm:
            resolve_event(_event(), 'taxable_deemed_dividend',
                          hints={'fmv': 1.5})
        self.assertIn('fmv_per_share', str(cm.exception))
        with self.assertRaises(ValueError):
            resolve_event(_event(), 'rollover_s_86_1',
                          hints={'allocated_ACB': 2000})
        _rows, err = _quiet(resolve_event, _event(),
                            'taxable_deemed_dividend', hints={})
        self.assertIn('no fmv_per_share', err)
        # A broker-reported value makes the hint optional.
        rows = resolve_event(_event(target_fmv=30.0),
                             'taxable_deemed_dividend', hints={})
        self.assertTrue(rows)

    def test_s072_07_cli_exits_cleanly(self):
        from taxjson.lib.corp_actions import Manifest, ElectionRecord
        d = ('SSX(CA0000000001) Merged(Acquisition) WITH US0000000002 1 for '
             '16 ({t}, {n}, {i})')
        with tempfile.TemporaryDirectory() as tmp:
            csvp = Path(tmp) / "ib.csv"
            csvp.write_text(_IB_HEAD + _IB_CA + _ib_ca(_OUT, -1600, -25920)
                            + _ib_ca(_IN, 100, 25840, cur='USD'))
            from taxjson.lib.corp_actions import parse_ib_corporate_actions
            ev = parse_ib_corporate_actions(csvp, 'margin')[0]
            mp = Path(tmp) / "m.json"
            m = Manifest()
            m.set(ElectionRecord(ev.event_id, ev.summary(),
                                 'taxable_disposition',
                                 hints={'fmv_per_shar': 5.0}))
            m.save(mp)
            r = subprocess.run(
                [sys.executable, "-m", "taxjson.bin.taxjson_corp_actions", "--country", "canada",
                 "--brokerage", "ib", "--account-name", "margin",
                 "--elections", str(mp), "--no-input", str(csvp)],
                cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("fmv_per_share", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    @rule(R.CA_CORP_03)
    def test_s020_06_s074_00_zero_fmv_with_cash_in_lieu_warns(self):
        from taxjson.lib.corp_actions import (resolve_event,
                                              zero_value_merger_rows)
        ev = _event(action_type='merger', source_symbol='MRGA.US',
                    target_symbol='MRGB.US', qty_disposed=12,
                    qty_received=12, ratio_new=1.025, ratio_old=1,
                    cash_in_lieu=41.37, cash_in_lieu_currency='USD')
        rows, err = _quiet(resolve_event, ev, 'taxable_disposition',
                           hints={'fmv_per_share': 0.0})
        self.assertIn('NO fair market value', err)
        self.assertEqual(len(zero_value_merger_rows(rows)), 1)


if __name__ == "__main__":
    unittest.main()
