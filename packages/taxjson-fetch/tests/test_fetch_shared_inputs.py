"""tjs fetch in a year folder whose exports are shared by every year
(`[settings] inputs_dir`): downloads go to the shared folder the run
reads (with a note), `--positions` to the year's holdings folder.
Offline: the downloads are faked."""
# First: puts the plugin, the core and its test helpers on sys.path.
import _bootstrap
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from taxjson_fetch import api as F
from taxjson_fetch import command as C
from _questrade_fetch import NUMBER, SESSION, _act

# A synthetic IB statement (section,Header/Data shape) covering 2025.
_FLEX_2025 = (
    "Statement,Header,Field Name,Field Value\n"
    "Statement,Data,Period,\"January 1, 2025 - December 31, 2025\"\n"
    "Account Information,Header,Field Name,Field Value\n"
    "Account Information,Data,Name,synthetic\n")
_FLEX_2024 = _FLEX_2025.replace("2025", "2024")


def _cfg(year=2025):
    return {"settings": {"year": year, "country": "canada"},
            "accounts": {"ib": {"type": "taxable",
                                "brokerage": "ibkr_flex",
                                "query_id": "123456"}}}


def _args(**kw):
    base = dict(days=None, year=None, from_date=None,
                flex_token="SYNTHFLEX", positions=False, dry_run=False,
                trim_overlap=False)
    base.update(kw)
    return SimpleNamespace(**base)


def _request(top: Path, year=2025, shared=True, **kw):
    root = top / str(year)
    root.mkdir(parents=True, exist_ok=True)
    said = []
    req = SimpleNamespace(
        args=_args(**kw), root=root, work=root / "work", config=_cfg(year),
        accounts=["ib"], say=said.append, json=False, dry_run=False,
        inputs=(top / "inputs") if shared else root / "inputs",
        holdings=root / "holdings", shared_inputs=shared, shared_write=[].append)
    return req, said


class TestSharedInputs(unittest.TestCase):
    def test_download_goes_to_the_shared_inputs_with_a_note(self):
        """The download is handed back to the core (the request's
        `shared_write`), which says the one note of a file every year reads,
        naming the filed years it does not reach; the plugin says none of
        its own (TJ-5914)."""
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            req, said = _request(top)
            wrote = []
            req.shared_write = wrote.append
            with mock.patch.object(F, "flex_fetch",
                                   lambda *a, **k: _FLEX_2025.encode()), \
                    redirect_stdout(io.StringIO()), \
                    redirect_stderr(io.StringIO()):
                C.run(req)
            self.assertEqual(
                (top / "inputs" / "ib" / "ib_flex.csv").read_text(),
                _FLEX_2025)
            self.assertFalse((top / "2025" / "inputs").exists())
            self.assertEqual(wrote, [top / "inputs" / "ib" / "ib_flex.csv"])
            self.assertFalse(any("every year" in m for m in said), said)

    def test_a_dry_run_writes_nothing_and_names_the_folder(self):
        """A dry run writes nothing, so it hands nothing back; its own line
        says the statement would go to the folder every year reads
        (TJ-5914)."""
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            req, said = _request(top, dry_run=True)
            wrote = []
            req.shared_write = wrote.append
            with mock.patch.object(F, "flex_fetch",
                                   lambda *a, **k: _FLEX_2025.encode()), \
                    redirect_stdout(io.StringIO()), \
                    redirect_stderr(io.StringIO()):
                C.run(req)
            self.assertFalse((top / "inputs" / "ib" / "ib_flex.csv").exists())
            self.assertEqual(wrote, [])
            self.assertIn("in the exports folder every year's project shares: "
                          "../inputs/ib/ib_flex.csv",
                          next(m for m in said if "would write" in m))
            # (a single-folder project's dry run: the file alone, as before)
            req, said = _request(top / "own", shared=False, dry_run=True)
            with mock.patch.object(F, "flex_fetch",
                                   lambda *a, **k: _FLEX_2025.encode()), \
                    redirect_stdout(io.StringIO()), \
                    redirect_stderr(io.StringIO()):
                C.run(req)
            self.assertFalse(any("every year" in m for m in said), said)

    def test_an_older_core_without_the_fields_writes_root_inputs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "p"
            req = SimpleNamespace(
                args=_args(), root=root, work=root / "work",
                config=_cfg(), accounts=["ib"], say=lambda m: None,
                json=False)
            with mock.patch.object(F, "flex_fetch",
                                   lambda *a, **k: _FLEX_2025.encode()), \
                    redirect_stdout(io.StringIO()), \
                    redirect_stderr(io.StringIO()):
                C.run(req)
            self.assertTrue((root / "inputs" / "ib" / "ib_flex.csv")
                            .is_file())

    def test_replacing_another_years_statement_is_refused(self):
        # The shared ib_flex.csv holds 2024 (read by the 2024 project):
        # the 2025 project's download covering only 2025 would delete it.
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            (top / "inputs" / "ib").mkdir(parents=True)
            out = top / "inputs" / "ib" / "ib_flex.csv"
            dated = _FLEX_2024 + "Trades,Header,Date/Time,Symbol\n" \
                "Trades,Data,2024-06-03,QZQ\n"
            out.write_text(dated)
            req, _said = _request(top)
            with mock.patch.object(F, "flex_fetch",
                                   lambda *a, **k: _FLEX_2025.encode()), \
                    redirect_stdout(io.StringIO()), \
                    redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as cm:
                C.run(req)
            self.assertIn("2024-06-03", str(cm.exception))
            self.assertEqual(out.read_text(), dated)
        # A single-folder project's 2025 figures read the history
        # before 2025 too (its cost; backlog TJ-0869), but no later year.
        self.assertEqual(C._flex_lost_dates(dated, _FLEX_2025, 2025),
                         ["2024-06-03"])
        self.assertEqual(C._flex_lost_dates(dated, _FLEX_2025, 2023), [])
        self.assertEqual(C._flex_lost_dates(dated, _FLEX_2025, 2025,
                                            every_year=True),
                         ["2024-06-03"])


class TestQuestradeHandBack(unittest.TestCase):
    """The Questrade download (`command.py` `_run_locked`, its merged CSV)
    goes to the shared inputs and is handed back to the core (`_wrote`: the
    request's `shared_write`), which says the one note; a dry run writes
    nothing and hands nothing back, its own line naming the folder
    (TJ-5914)."""

    def setUp(self):
        # The plugin under test is this tree's (packages/taxjson-fetch/src
        # first on PYTHONPATH, as scripts/ci.sh's fetch-plugin stage runs
        # it): a developer's installed copy lacks the hand-back.
        self.assertTrue(Path(C.__file__).resolve().is_relative_to(_bootstrap.PLUGIN_SRC),
                        f"the plugin imported is {C.__file__}, not this tree's "
                        f"{_bootstrap.PLUGIN_SRC}: put its src first on PYTHONPATH")

    def _fetch(self, top: Path, **kw):
        root = top / "2025"
        root.mkdir(parents=True, exist_ok=True)
        said, wrote = [], []
        args = dict(refresh_token="", dry_run=False, days=None, year=None,
                    from_date="2025-06-01", positions=False, trim_overlap=False)
        args.update(kw)
        req = SimpleNamespace(
            args=SimpleNamespace(**args), root=root, work=root / "work",
            config={"settings": {"year": 2025, "country": "canada"},
                    "accounts": {"margin": {"type": "taxable",
                                            "brokerage": "questrade",
                                            "account": NUMBER}}},
            accounts=["margin"], say=said.append, json=False,
            dry_run=args["dry_run"], inputs=top / "inputs",
            holdings=root / "holdings", shared_inputs=True,
            shared_write=wrote.append)
        acts = [_act("2025-06-02", "2025-06-03", 10, 10)]
        with mock.patch.object(C, "_qt_open_session",
                               return_value=(dict(SESSION), "x")), \
                mock.patch.object(F, "qt_activities", return_value=acts), \
                mock.patch.object(F, "qt_window",
                                  return_value=(date(2025, 6, 1),
                                                date(2025, 6, 30))), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            C.run(req)
        return said, wrote

    def test_the_merged_csv_is_handed_back(self):
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            said, wrote = self._fetch(top)
            out = top / "inputs" / "margin" / "questrade_2025.csv"
            self.assertTrue(out.is_file())
            self.assertFalse((top / "2025" / "inputs").exists())
            self.assertEqual(wrote, [out])
            self.assertFalse(any("every year" in m for m in said), said)

    def test_a_dry_run_hands_nothing_back(self):
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            said, wrote = self._fetch(top, dry_run=True)
            self.assertFalse((top / "inputs" / "margin" / "questrade_2025.csv").exists())
            self.assertEqual(wrote, [])
            self.assertIn("  would add 1 row(s) to questrade_2025.csv (1 activities "
                          "downloaded), in the exports folder every year's project "
                          "shares: ../inputs/margin/questrade_2025.csv", said)

    # `--trim-overlap` rewrites a manual Questrade export beside the
    # download, in the shared folder a file every open year reads: it is
    # handed back to the core as the download is (`_wrote`), which says the
    # one note; nothing trimmed, nothing handed back. A dry run writes
    # nothing: its line says the trim it would make, naming the folder as
    # the other dry runs do, or why it would make none (TJ-5933).
    WOULD = ("  would trim 1 row(s) of manual.csv inside the fetched window (the "
             "original kept as a .bak), in the exports folder every year's project "
             "shares: ../inputs/margin/manual.csv")

    def _manual(self, top: Path, description: str = "SYNTHETIC CORP") -> Path:
        """A manual export of the download's purchase (inside the window),
        its Description cell `description` (written as it is)."""
        folder = top / "inputs" / "margin"
        folder.mkdir(parents=True, exist_ok=True)
        text = F.qt_to_csv([_act("2025-06-02", "2025-06-03", 10, 10)],
                           NUMBER).replace(",API\n", ",Margin\n")
        (folder / "manual.csv").write_text(text.replace("SYNTHETIC CORP", description))
        return folder / "manual.csv"

    def test_the_trimmed_export_is_handed_back(self):
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            manual = self._manual(top)
            said, wrote = self._fetch(top, trim_overlap=True)
            out = top / "inputs" / "margin" / "questrade_2025.csv"
            self.assertIn("  manual.csv: trimmed 1 row(s) inside the fetched window "
                          "(original kept as manual.csv.bak)", said)
            self.assertEqual(wrote, [out, manual])
            self.assertTrue((manual.parent / "manual.csv.bak").is_file())
            # Fetched again: nothing left to trim, only the download handed back.
            said, wrote = self._fetch(top, trim_overlap=True)
            self.assertEqual(wrote, [out])

    def test_an_export_the_trim_leaves_as_it_was_is_not_handed_back(self):
        # (counted as overlapping, but no row of it removed: not rewritten,
        # no backup made)
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            manual = self._manual(top)
            text = manual.read_text().replace("2025-06-02", "2024-06-02")
            manual.write_text(text)
            with mock.patch.object(C, "_qt_window_overlap", return_value=[(manual, 1)]):
                said, wrote = self._fetch(top, trim_overlap=True)
            self.assertTrue(any(m.startswith("  manual.csv: trimmed 0 row(s) inside the "
                                             "fetched window") for m in said), said)
            self.assertEqual(wrote, [top / "inputs" / "margin" / "questrade_2025.csv"])
            self.assertEqual(manual.read_text(), text)
            self.assertEqual(sorted(p.name for p in manual.parent.iterdir()),
                             ["manual.csv", "questrade_2025.csv"])

    def test_a_dry_run_names_the_folder_of_the_file_it_would_trim(self):
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            manual = self._manual(top)
            before = manual.read_bytes()
            said, wrote = self._fetch(top, trim_overlap=True, dry_run=True)
            self.assertEqual(wrote, [])
            self.assertIn(self.WOULD, said)
            self.assertEqual(manual.read_bytes(), before)
            self.assertFalse((manual.parent / "manual.csv.bak").exists())
            # Without --trim-overlap: the note naming the flag, as before.
            said, _wrote = self._fetch(top, dry_run=True)
            self.assertIn("  note: manual.csv has 1 row(s) inside the window "
                          "(see --trim-overlap)", said)
            self.assertNotIn(self.WOULD, said)

    def test_a_dry_run_says_why_it_would_trim_nothing(self):
        # (the refusals of the real trim: a record over several lines, a
        # download holding an activity the parser cannot read)
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            manual = self._manual(top, description='"SYNTHETIC\nCORP"')
            said, wrote = self._fetch(top, trim_overlap=True, dry_run=True)
            self.assertEqual(wrote, [])
            self.assertIn("  manual.csv: record 2 spans several lines (an unbalanced "
                          "quote?) — not trimmed; fix the file by hand", said)
            self.assertFalse(any("would trim" in m for m in said), said)
            self.assertFalse((manual.parent / "manual.csv.bak").exists())
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            self._manual(top)
            with mock.patch.object(F, "qt_unusable_activities",
                                   return_value=["a synthetic activity"]):
                said, _wrote = self._fetch(top, trim_overlap=True, dry_run=True)
            self.assertIn("  manual.csv: would not be trimmed — 1 downloaded activity "
                          "cannot be read: a synthetic activity", said)


class TestPositionsIntoHoldings(unittest.TestCase):
    _POS = [{"symbol": "XEI.TO", "openQuantity": 100.0,
             "averageEntryPrice": 10.0}]

    def test_positions_land_in_the_years_holdings_and_are_claimed(self):
        from taxjson.lib.holdings_dir import discover
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict("os.environ", {"HOME": td}, clear=False):
            import os
            os.environ.pop("QUESTRADE_TOKEN_FILE", None)
            root = Path(td) / "2025"
            cache = root / "work"
            cache.mkdir(parents=True)
            (Path(td) / ".questrade_token").write_text("OLD\n")
            cfg = {"settings": {"year": 2025},
                   "accounts": {"lira": {"type": "sheltered",
                                         "brokerage": "questrade",
                                         "account": "55500001"}}}  # pii-ok

            def http(url):
                import json
                if "oauth2" in url:
                    return json.dumps(
                        {"api_server": "https://api01.iq.questrade.com/",
                         "access_token": "AT",
                         "refresh_token": "NEW"}).encode()
                return json.dumps({"positions": self._POS}).encode()
            said = []
            out = C._qt_live_holdings(root, cache, cfg, ["lira"], http,
                                      said.append,
                                      holdings=root / "holdings")
            self.assertEqual(out["lira"],
                             root / "holdings" / "lira_live_holdings.toml")
            self.assertTrue(out["lira"].is_file())
            self.assertFalse((cache / "lira_live_holdings.toml").exists())
            # The year folder of a past year: today's positions are said
            # to belong to the current year's project.
            self.assertTrue(any("today's positions" in m for m in said),
                            said)
            found, notes = discover(root / "holdings", cfg["accounts"])
            self.assertEqual(found, {"lira": [str(out["lira"])]})
            self.assertEqual(notes, [])

    def test_a_folder_every_year_shares_gets_a_file_named_for_its_year(self):
        # (`holdings_dir = "../holdings"`: the core sends the year a
        # snapshot of today is of, so one year's never replaces
        # another's; backlog TJ-5367)
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict("os.environ", {"HOME": td}, clear=False):
            import json
            import os
            os.environ.pop("QUESTRADE_TOKEN_FILE", None)
            root = Path(td) / "2025"
            cache = root / "work"
            cache.mkdir(parents=True)
            shared = Path(td) / "holdings"
            (Path(td) / ".questrade_token").write_text("OLD\n")
            cfg = {"settings": {"year": 2025},
                   "accounts": {"lira": {"type": "sheltered",
                                         "brokerage": "questrade",
                                         "account": "99900001"}}}

            def http(url):
                if "oauth2" in url:
                    return json.dumps(
                        {"api_server": "https://api01.iq.questrade.com/",
                         "access_token": "AT",
                         "refresh_token": "NEW"}).encode()
                return json.dumps({"positions": self._POS}).encode()
            said = []
            out = C._qt_live_holdings(root, cache, cfg, ["lira"], http,
                                      said.append, holdings=shared,
                                      year=(2026, [2026]))
            self.assertEqual(out["lira"],
                             shared / "lira_live_holdings_2026.toml")
            self.assertTrue(out["lira"].is_file())
            self.assertFalse((root / "holdings").exists())
            self.assertTrue(any("the 2026 project's `tjs sanity` compares "
                                "them, not 2025's" in m for m in said), said)

    def test_the_note_names_only_year_folders_that_compare_it(self):
        # (the core sends the year folders whose window holds today:
        # never a year with no folder; backlog TJ-5400)
        self.assertIsNone(C._live_year_note((2026, [2025, 2026]), 2025,
                                            2026))
        self.assertIn("no year folder compares today's positions",
                      C._live_year_note((2026, []), 2024, 2026))
        self.assertIn("the 2025 and 2026 projects' `tjs sanity`",
                      C._live_year_note((2026, [2025, 2026]), 2024, 2026))
        # (an older core sends no years: no note naming one)
        self.assertIsNone(C._live_year_note((2026, None), 2025, 2026))
        self.assertIsNone(C._live_year(SimpleNamespace(holdings_year=None)))
        self.assertEqual(C._live_year(SimpleNamespace(
            holdings_year=2026, holdings_compared_by=[2026])), (2026, [2026]))


if __name__ == "__main__":
    unittest.main()
