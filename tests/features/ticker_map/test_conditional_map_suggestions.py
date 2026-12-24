"""`tjs ticker-map --suggest`: a parser hint phrased as a condition
("Only if the position is really held under the other listing …, add to
ticker.map: TOBASE QZLR.US QZLR.TO") is offered only when the project's
books hold every symbol the line names. RBC books a dividend on a symbol
no file of the account trades under the payment currency's listing and
says how to move it to the other listing; for a Nasdaq stock that listing
does not exist, and `--suggest --write` wrote the wrong line. A suggestion
that another suggestion covers is listed under its own heading, not as
"answered by ticker.map". Synthetic data only (invented QZ tickers).

Formerly: test_fix_suggest_conditional_hints
"""
import json
import tempfile
import unittest
from pathlib import Path

from taxjson.lib import ticker_map_suggest as TS

from _support.symbols_suggest_hints import _book, _project, _tx

# A project configuring the account whose parse work/ holds: only a
# configured account's files are evidence (backlog TJ-5039).
_CFG = ('[settings]\nyear = 2025\ncountry = "canada"\n\n'
        '[accounts.margin]\ntype = "taxable"\n')


class TestConditionalHint(unittest.TestCase):
    def test_gather_still_reads_it(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td)
            s, = [s for s in TS.gather(root)
                  if s.line == "TOBASE QZLR.US QZLR.TO"]
            self.assertTrue(s.conditional)

    def test_no_other_listing_in_the_books_no_suggestion(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, other_rows=[_tx("QZLR.US", 5)])
            offer, skipped = TS.pending(root)
        self.assertEqual([s.line for s in offer], [])
        self.assertEqual(skipped, [])

    def test_other_listing_in_another_account_is_offered(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, other_rows=[_tx("QZLR.TO")])
            offer, _ = TS.pending(root)
        self.assertEqual([s.line for s in offer], ["TOBASE QZLR.US QZLR.TO"])

    def test_an_option_on_the_other_listing_is_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, other_rows=[_tx("QZLR270115C00050000.TO",
                                                1)])
            offer, _ = TS.pending(root)
        self.assertEqual([s.line for s in offer], ["TOBASE QZLR.US QZLR.TO"])

    def test_an_opening_balance_is_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td)
            # (the conversion of a .tt the account still reads)
            (root / "inputs" / "tfsa").mkdir(parents=True)
            (root / "inputs" / "tfsa" / "start.tt").write_text("")
            _book(root / "work", "tfsa_tt_start.json",
                  [_tx("QZLR.TO", 20, action="OPENING")])
            offer, _ = TS.pending(root)
        self.assertEqual([s.line for s in offer], ["TOBASE QZLR.US QZLR.TO"])

    def test_a_holdings_file_is_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, holdings=(
                '[[holding]]\nsymbol = "QZLR.TO"\nquantity = 20\n'))
            offer, _ = TS.pending(root)
        self.assertEqual([s.line for s in offer], ["TOBASE QZLR.US QZLR.TO"])

    def test_a_derived_book_is_not_evidence(self):
        # The merged books carry ticker.map's renames: never evidence.
        with tempfile.TemporaryDirectory() as td:
            root = _project(td)
            _book(root / "work", "tfsa_base.json", [_tx("QZLR.TO")])
            offer, _ = TS.pending(root)
        self.assertEqual(offer, [])

    def test_a_stale_or_hidden_file_is_not_evidence(self):
        # TJ-5039: a parse left in work/ by an account taxjson.toml no
        # longer has (removed or renamed; tfsa_closed beside the
        # configured tfsa), a copy (a backup, an old name), a dot-file or
        # the conversion of a .tt no longer in inputs/ made `pending`
        # offer the TOBASE line with certainty "evidence".
        for name in ("removed_ib.json", "tfsa_closed_ib.json",
                     "tfsa_old_questrade.json", "tfsa_ib.json.bak.json",
                     ".margin_ib.json", ".tfsa_ib.json.bak.json",
                     "tfsa_tt_gone.json"):
            with self.subTest(file=name):
                with tempfile.TemporaryDirectory() as td:
                    root = _project(td)
                    _book(root / "work", name, [_tx("QZLR.TO")])
                    offer, _ = TS.pending(root)
                    self.assertEqual(offer, [])
                    self.assertNotIn("QZLR.TO", TS.books_symbols(root))
                    self.assertNotIn(root / "work" / name,
                                     TS.book_source_files(root))
        # The same rows in a configured account's own books are evidence:
        # an export group's parse, corporate-action rows or transfer
        # evidence (a parser's or a generic mapping's group).
        for name in ("tfsa_ib.json", "tfsa_questrade_corp.json",
                     "tfsa_generic-qzbank_transfers.json"):
            with self.subTest(file=name):
                with tempfile.TemporaryDirectory() as td:
                    root = _project(td)
                    _book(root / "work", name, [_tx("QZLR.TO")])
                    offer, _ = TS.pending(root)
                    self.assertEqual([s.line for s in offer],
                                     ["TOBASE QZLR.US QZLR.TO"])
                    self.assertIn(root / "work" / name,
                                  TS.book_source_files(root))

    def test_cli_shows_nothing(self):
        from tax_rules.dual import cli
        with tempfile.TemporaryDirectory() as td:
            root = _project(td)
            r = cli(root, "ticker-map", "--suggest")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("— 0 from the last run", r.stdout)
            self.assertNotIn("QZLR", r.stdout)
            js = json.loads(cli(root, "ticker-map", "--suggest",
                                "--json").stdout)
            # (`books_state`: what the command's check of the books it
            # reads said, TJ-5722. These hand-made books were recorded by
            # no full run, so it says what the refusing commands say.)
            self.assertEqual(js, {"schema_version": 1,
                                  "suggestions": [], "verify": [],
                                  "skipped": [],
                              "unused": [], "unused_unread": [],
                              "covered": [], "map_gap_unread": [],
                              "books_state": {"clean": False, "problems": [{
                                  "kind": "no-full-run",
                                  "text": "no full `tjs run` recorded what the books in "
                                          "work/ were built from "
                                          "(work/.inputs_fingerprint.json)"}]}})


class TestOtherConditionalSources(unittest.TestCase):
    """Every source that turns a conditional hint into a suggestion."""

    def _pending(self, diag, rows):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "work").mkdir()
            (root / "taxjson.toml").write_text(_CFG)
            (root / "work" / "margin_ib.json.diag").write_text(diag)
            _book(root / "work", "margin_ib.json", [_tx(s) for s in rows])
            return [s.line for s in TS.pending(root)[0]]

    def test_rbc_option_adjustment_needs_the_new_description(self):
        diag = ("note: option adjustment 2025-05-01: QZOP250620C00010000.US "
                "continues as QZOP250620C00010000.US (RBC now describes it "
                "as QZOQ250620C00010000); if a later export closes it as "
                "QZOQ250620C00010000, add to ticker.map:  GLOBAL "
                "QZOQ250620C00010000.US QZOP250620C00010000.US — nothing "
                "to book\n")
        self.assertEqual(self._pending(diag, ["QZOP250620C00010000.US"]), [])
        self.assertEqual(
            self._pending(diag, ["QZOP250620C00010000.US",
                                 "QZOQ250620C00010000.US"]),
            ["GLOBAL QZOQ250620C00010000.US QZOP250620C00010000.US"])

    def test_ib_currency_tag_hint_needs_the_listing(self):
        diag = ("warning: IB corporate action 1: symbol 'QZTG.USD' ends in "
                "the currency/venue tag .USD — booked as QZTG.USD.US, a "
                "security of its own apart from QZTG. If it is the same "
                "security, join it in ticker.map with the listing that "
                "holds it (e.g. `GLOBAL QZTG.USD.US QZTG.US` or "
                "`QZTG.TO`).\n")
        self.assertEqual(self._pending(diag, ["QZTG.USD.US"]), [])
        self.assertEqual(self._pending(diag, ["QZTG.USD.US", "QZTG.US"]),
                         ["GLOBAL QZTG.USD.US QZTG.US"])

    def test_trailing_condition(self):
        diag = ("warning: q.csv: TFI row keeps internal symbol code — add "
                "`GLOBAL X000002.TO QZN.TO` to ticker.map if it is the same "
                "security.\n")
        self.assertEqual(self._pending(diag, ["X000002.TO"]), [])
        self.assertEqual(self._pending(diag, ["X000002.TO", "QZN.TO"]),
                         ["GLOBAL X000002.TO QZN.TO"])

    def test_a_rename_hint_names_two_symbols_of_the_books(self):
        diag = ("warning: ATTENTION: q.csv: Questrade symbol QZSA.TO looks "
                "renamed to QZSB.TO — if they are one security add to "
                "ticker.map:  GLOBAL QZSA.TO QZSB.TO  — QZSA.TO stops on "
                "2025-02-03 with 5 share(s) still open.\n")
        self.assertEqual(self._pending(diag, ["QZSA.TO", "QZSB.TO"]),
                         ["GLOBAL QZSA.TO QZSB.TO"])

    def test_an_unconditional_hint_is_offered_as_before(self):
        diag = ("warning: ATTENTION: x: IB lists one stock (contract id 1) "
                "under several symbols: QZOA, QZNB — a ticker change. Each "
                "symbol is booked as its own security until ticker.map "
                "records the change as a dated event, e.g. `RENAME QZOA.US "
                "QZNB.US 2025-05-12`.\n")
        self.assertEqual(self._pending(diag, []),
                         ["RENAME QZOA.US QZNB.US 2025-05-12"])

    def test_extract_and_crypto_lines_are_not_listing_pairs(self):
        # An EXTRACT line creates its symbol (its evidence is the row's
        # description); a CRYPTO line's id is a Yahoo id.
        diag = ("warning: ATTENTION: rbc.csv: QZD reads as the US-dollar "
                "class of a TSX-listed fund. If it trades on the TSX, add "
                "to ticker.map:  EXTRACT QZ US DLR FUND | USD | QZD.U.TO\n"
                "warning: crypto id: QZC has no CRYPTO line. If the "
                "numbered id is your coin, add to ticker.map:\n"
                "    CRYPTO QZC QZC12345\n")
        self.assertEqual(self._pending(diag, []),
                         ["EXTRACT QZ US DLR FUND | USD | QZD.U.TO",
                          "CRYPTO QZC QZC12345"])

    def test_symbol_codes_detail(self):
        from taxjson.lib import symbol_codes as SC
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root / "work"
            work.mkdir()
            (root / "taxjson.toml").write_text(
                _CFG.replace("margin", "qt")
                + '\n[accounts.rrsp]\ntype = "sheltered"\n')
            (work / f"qt{SC.SUFFIX}").write_text(json.dumps({
                "format": SC.FORMAT, "account": "qt", "resolved": {},
                "mapped": {}, "unresolved": {"X000003": {
                    "reason": "no_evidence",
                    "detail": "looks like QZE.TO by name, not applied — "
                              "add `GLOBAL X000003.TO QZE.TO` to "
                              "ticker.map if right"}}}))
            _book(work, "qt_questrade.json", [_tx("X000003.TO")])
            self.assertEqual(TS.pending(root)[0], [])
            _book(work, "rrsp_ib.json", [_tx("QZE.TO")])
            self.assertEqual([s.line for s in TS.pending(root)[0]],
                             ["GLOBAL X000003.TO QZE.TO"])


class TestCoveredHeading(unittest.TestCase):
    def test_superseded_is_not_answered_by_the_map(self):
        from tax_rules.dual import cli
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "work").mkdir()
            # The account's parse: ticker-map wants a run's books in work/
            # (lib/clean holds_books), not only its messages.
            (root / "taxjson.toml").write_text(
                '[settings]\nyear = 2025\ncountry = "canada"\n\n'
                '[accounts.margin]\ntype = "taxable"\n')
            _book(root / "work", "margin_rbc_direct.json", [])
            (root / "work" / "margin_rbc.json.diag").write_text(
                "warning: x: add to ticker.map:  EXTRACT QZ DLR FUND | USD "
                "| QZD.U.TO\n"
                "warning: y: add to ticker.map:  EXTRACT QZ US DLR FUND "
                "UNITS | USD | QZD.U.TO\n")
            offer, skipped = TS.pending(root)
            self.assertEqual(len(offer), 1)
            (s, why), = skipped
            self.assertTrue(TS.covered_by_suggestion(why))
            r = cli(root, "ticker-map", "--suggest")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("Already answered by ticker.map", r.stdout)
            self.assertIn("Covered by another suggestion (1)", r.stdout)
            js = json.loads(cli(root, "ticker-map", "--suggest",
                                "--json").stdout)
            self.assertEqual([k["by"] for k in js["skipped"]],
                             ["suggestion"])
            # A map line answers a suggestion whose words carry its own
            # (it moves every row the suggestion would): "DLR FUND" is
            # in both. "QZ DLR FUND" alone is not in "QZ US DLR FUND
            # UNITS", so it would leave those rows (backlog TJ-0438).
            (root / "ticker.map").write_text(
                "EXTRACT DLR FUND | USD | QZD.U.TO\n")
            r = cli(root, "ticker-map", "--suggest")
            self.assertIn("Already answered by ticker.map (2)", r.stdout)
            self.assertNotIn("Covered by another suggestion", r.stdout)


if __name__ == "__main__":
    unittest.main()
