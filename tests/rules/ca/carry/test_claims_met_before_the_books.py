"""What met a [carryover] claimed amount: a loss from before the project's books,
carried forward, a year's T1A, or the claim of the project year itself. The
ledger, the estimate and the close-year lock read one answer (TJ-6557 to TJ-6562,
TJ-6565, TJ-6566, TJ-6580, TJ-6581).

By hand throughout: a loss carried into a year, plus the year's loss, less what its
return applied and what its T1A carried back, is what goes into the next year.

Synthetic data only: made-up tickers, amounts under a thousand.
"""
import argparse
import itertools
import json
import re
import tempfile
import tomllib
import types
import unittest
from pathlib import Path
from unittest import mock

from tax_rules import rule
from taxjson.rules import ids as R
from _support.years_carryover_folders import _build_years, _nets, _ok, _row
from _support.years_carryover_ledger import _cli

from taxjson.bin.taxjson_carryover import (_canada_ledger, _year_figures, build_canada_ledger,
                                           render_brief)
from taxjson.lib.carry_back import cant_tell, cant_tell_text, claims_met_read
from taxjson.lib.tax_estimate import estimate_canada


def _ledger(nets, claimed, stated=(), year=2025, carried_in=None, typed=True, locks=None,
            recorded=None, met=None):
    """The ledger `tjs carryover` builds for `year`: `stated` the [carryover]
    carried_back entries ("YEAR=AMOUNT", "YEAR:TARGET=AMOUNT"), `locks` {year:
    (carried back, applied, closing)}, `recorded` {year: (an answer a lock
    recorded, that lock's year)}, `met` {year: its lock's `claims_met`}."""
    locks = locks or {}
    args = argparse.Namespace(project_year=year, carried_in=carried_in, carried_in_typed=typed,
                              carried_back_year=list(stated))
    return _canada_ledger(args, nets, claimed, {y: k[2] for y, k in locks.items()},
                          {y: k[0] for y, k in locks.items()},
                          {y: k[1] for y, k in locks.items()}, None, {},
                          lock_stated=recorded or {}, locks={
                              y: {"carried": k[2], "applied": k[1], "claims_met":
                                  claims_met_read((met or {}).get(y, {}), y)}
                              for y, k in locks.items()})


def _split(led, carried_in, year=2025, entry=None):
    f = _year_figures(led, year, carried_in, *(() if entry is None else (entry,)))
    return round(f["carried_back"], 2), round(f["carryforward"], 2)


def _lines(text):
    """The `carried_back` lines a message gives, as `_ledger` takes them."""
    out = []
    for line in re.findall(r"`carried_back = (\{ .*? \})`", text):
        out.append([e for y, v in tomllib.loads(f"v = {line}")["v"].items() for e in (
            [f"{y}:{t}={a:g}" for t, a in v.items()] if isinstance(v, dict) else [f"{y}={v:g}"])])
    return out


class TestAClaimFromBeforeTheBooks(unittest.TestCase):
    """TJ-6557: 2024 gained 300 and its return applied 300 of older losses; 2025
    loses 200; the notice of assessment's 400 is what was left after that."""
    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_it_is_asked_once_and_each_line_works(self):
        for nets in (_nets(y2024=300.0, y2025=-200.0), _nets(y2025=-200.0)):
            led = _ledger(nets, {2024: 300.0}, carried_in=400.0)
            ct = cant_tell(led)
            self.assertEqual((ct["years"], ct["before_books"]["claims"]),
                             ([2025], {"2024": 300.0}))
            self.assertEqual([(ct[k]["carried_back"], ct[k]["carryforward"])
                              for k in ("if_none", "if_all")], [(0.0, 600.0), (200.0, 400.0)])
            lines = _lines(cant_tell_text(led))
            self.assertEqual(lines, [["2025=0", "earlier:2024=300"],
                                     ["2025=200", "earlier:2024=100"]])
            for line, want in zip(lines, ((0.0, 600.0), (200.0, 400.0))):
                told = _ledger(nets, {2024: 300.0}, line, carried_in=400.0)
                self.assertNotIn("carry_back_cant_tell", told)
                self.assertEqual(_split(told, 400.0), want, line)
            part = _ledger(nets, {2024: 300.0}, ["2025=50", "earlier:2024=250"],
                           carried_in=400.0)
            self.assertEqual(_split(part, 400.0), (50.0, 550.0))
            self.assertEqual(part["claims_met"], {"2024": {
                "claimed": 300.0, "earlier": 250.0, "2025": 50.0, "told": 250.0}})

    @rule(R.CA_CARRY_04)
    def test_an_amount_out_of_range_is_refused(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            _ledger(_nets(y2025=-200.0), {2024: 300.0}, ["2025=250"], carried_in=400.0)

    @rule(R.CA_CARRY_04)
    def test_a_file_that_tells_is_not_asked(self):
        """The claimed year's lock, a claim out of the three years' reach, a claim of
        0, nothing left to carry back: one reading each."""
        loss = _nets(y2024=300.0, y2025=-200.0)
        for name, want, kw in (
                ("its lock applied the claim", (0.0, 600.0), dict(
                    nets=loss, claimed={2024: 300.0}, locks={2024: (0.0, 300.0, 400.0)})),
                ("its lock applied less: a T1A met the rest", (100.0, 500.0), dict(
                    nets=loss, claimed={2024: 300.0}, locks={2024: (0.0, 200.0, 400.0)})),
                ("out of reach", (0.0, 600.0), dict(
                    nets=_nets(y2025=-200.0), claimed={2021: 300.0})),
                ("a claim of 0", (0.0, 600.0), dict(nets=loss, claimed={2024: 0.0})),
                ("a gain larger than the balance", (0.0, 0.0), dict(
                    nets=_nets(y2025=500.0), claimed={2024: 300.0})),
                ("no claim", (0.0, 600.0), dict(nets=loss, claimed={}))):
            with self.subTest(name):
                led = _ledger(carried_in=400.0, typed="locks" not in kw, **kw)
                self.assertIsNone(cant_tell(led))
                self.assertEqual(_split(led, 400.0), want)

    @rule(R.CA_CARRY_04)
    def test_two_claims_name_the_years(self):
        """300 under 2024 and 50 under 2023, a loss of 200: the line names the years
        its T1A would, the oldest first, and is taken as printed."""
        nets, claimed = _nets(y2025=-200.0), {2023: 50.0, 2024: 300.0}
        led = _ledger(nets, claimed, carried_in=400.0)
        text = cant_tell_text(led)
        self.assertIn("`carried_back = { 2025 = { 2023 = 50.00, 2024 = 150.00 }, earlier = "
                      "{ 2023 = 0, 2024 = 150.00 } }`", text)
        told = _ledger(nets, claimed, ["2025:2023=50", "2025:2024=150", "earlier:2023=0",
                                       "earlier:2024=150"], carried_in=400.0)
        self.assertEqual(_split(told, 400.0), (200.0, 400.0))
        self.assertEqual(_row(told, 2025)["carried_back_to"], {"2023": 50.0, "2024": 150.0})

    @rule(R.CA_CARRY_04)
    def test_against_a_hand_model(self):
        """Every small history of a loss from before the books, a 2024 gain, what its
        return applied and what 2025's T1A carried back: asked only where the two can
        differ, and the true answer gives the true figures, held rows or not."""
        asked = 0
        for old, gain, use, loss, back in itertools.product(
                (0, 30, 70), (0, 20, 60), (0, 10, 60), (0, 40, 90), (0, 5, 40)):
            if use > min(old, gain) or back > min(loss, gain - use):
                continue
            claim, left = float(use + back), float(old - use)
            for held in (True, False):
                nets = _nets(**({"y2024": float(gain)} if held else {}), y2025=-float(loss))
                case = (old, gain, use, loss, back, held)
                led = _ledger(nets, {2024: claim}, carried_in=left)
                differ = min(loss, claim) > 0
                self.assertEqual(cant_tell(led) is not None, differ, case)
                if differ:
                    asked += 1
                    led = _ledger(nets, {2024: claim}, [f"2025={back}", f"earlier:2024={use}"],
                                  carried_in=left)
                    self.assertIsNone(cant_tell(led), case)
                self.assertEqual(_split(led, left), (back, left + loss - back), case)
        self.assertGreater(asked, 30)


class TestAnAnswerALockRecorded(unittest.TestCase):
    """TJ-6559: 2022 gained 100; 2023's loss of 100 went back to it by T1A, as 2024's
    close recorded; 2024 and 2025 lose 100 each. 2025's project holds 2025's rows."""
    CASE = dict(nets=_nets(y2025=-100.0), claimed={2022: 100.0}, carried_in=100.0, typed=False,
                locks={2024: (0.0, 0.0, 100.0)})
    MET = {2024: {"2022": {"claimed": 100.0, "earlier": 0.0, "2023": 100.0}}}

    @rule(R.CA_CARRY_04)
    def test_a_later_year_without_the_loss_year_s_rows_reads_it(self):
        said = {2023: (100.0, 2024)}
        for name, kw in (("the answer", dict(recorded=said)),
                         ("what is met", dict(met=self.MET)),
                         ("both", dict(recorded=said, met=self.MET)),
                         ("kept in taxjson.toml", dict(recorded=said, stated=["2023=100"]))):
            with self.subTest(name):
                led = _ledger(**self.CASE, **kw)
                self.assertIsNone(cant_tell(led))
                self.assertEqual(_split(led, 100.0), (0.0, 200.0))

    @rule(R.CA_CARRY_04)
    def test_another_figure_is_refused(self):
        import io
        with self.assertRaises(SystemExit), mock.patch("sys.stderr", io.StringIO()) as err:
            _ledger(**self.CASE, recorded={2023: (100.0, 2024)}, stated=["2023=40"])
        self.assertIn("2024's close-year lock records your answer 100.00 for it",
                      " ".join(err.getvalue().split()))

    @rule(R.CA_CARRY_04)
    def test_the_part_met_leaves_the_rest(self):
        led = _ledger(**{**self.CASE, "claimed": {2022: 130.0}},
                      met=self.MET)
        self.assertEqual(_split(led, 100.0), (30.0, 170.0))


class TestTheYearsOwnClaim(unittest.TestCase):
    """TJ-6558: 500 carried in, a gain of 300. How much to claim is the person's."""
    @rule(R.CA_EST_LOSSES, R.CA_CARRY_01)
    def test_the_estimate_applies_it(self):
        def est(claimed, realized=300.0, other=500.0):
            r = estimate_canada(realized=realized, eligible_div=0.0, foreign_div=0.0, pil=0.0,
                                other_income=50000.0, other_losses=other, province="ON",
                                year=2025, losses_claimed=claimed)
            return (r["losses_applied"], r["losses_unused"], r["taxable_gain"],
                    r["losses_applied_from"], r["losses_applicable"])
        for claimed, want in (
                (None, (300.0, 200.0, 0.0, "most", 300.0)),
                (100.0, (100.0, 400.0, 100.0, "claimed", 300.0)),
                (0.0, (0.0, 500.0, 150.0, "claimed", 300.0)),
                (299.99, (299.99, 200.01, 0.0, "claimed", 300.0)),
                (300.0, (300.0, 200.0, 0.0, "most", 300.0)),
                (900.0, (300.0, 200.0, 0.0, "most", 300.0))):
            self.assertEqual(est(claimed)[:2] + est(claimed)[3:], want[:2] + want[3:], claimed)
            self.assertAlmostEqual(est(claimed)[2], want[2], delta=0.011, msg=str(claimed))
        self.assertEqual(est(10.0, realized=-40.0)[:2], (0.0, 540.0))
        self.assertEqual(est(10.0, other=0.0)[:2], (0.0, 0.0))

    @rule(R.CA_CARRY_04)
    def test_the_ledger_keeps_the_rest(self):
        for entry, left in ((100.0, 400.0), (0.0, 500.0), (300.0, 200.0)):
            led = _ledger(_nets(y2025=300.0), {2025: entry}, carried_in=500.0)
            self.assertEqual(_split(led, 500.0, entry=entry), (0.0, left), entry)

    @rule(R.CA_CARRY_04)
    def test_a_typed_balance_meets_it(self):
        """TJ-6580: 100 typed, a gain of 60, 20 claimed: met, and nothing is said to
        be beyond the losses."""
        led = _ledger(_nets(y2025=60.0), {2025: 20.0}, carried_in=100.0)
        self.assertEqual(_row(led, 2025)["claimed_applied"], 20.0)
        self.assertNotIn("claims_waiting", led)
        self.assertNotIn("exceed the losses", "\n".join(str(x) for x in render_brief(led, "CAD", 2025)))


class TestALossMeetsOneClaim(unittest.TestCase):
    @rule(R.CA_CARRY_04)
    def test_it_is_not_spent_twice(self):
        """TJ-6562: 100 from 2020; 2023's loss of 50 went back to 2021; 2024 loses 20
        with 50 claimed under 2022 as well: 20 goes back, 100 is left, 30 waits (it
        gave 50 back, 30 of it the loss of 2020, which can't go back)."""
        nets = _nets(y2020=-100.0, y2021=100.0, y2022=100.0, y2023=-50.0, y2024=-20.0)
        locks = {2020: (0, 0, 100.0), 2021: (0, 0, 100.0), 2022: (0, 0, 100.0),
                 2023: (50.0, 0, 100.0)}
        for loss, back, left, waits in ((20.0, 20.0, 100.0, 30.0), (50.0, 50.0, 100.0, None),
                                        (70.0, 50.0, 120.0, None), (0.0, 0.0, 100.0, 50.0)):
            nets[2024] = {**nets[2024], "net": -loss}
            led = _ledger(nets, {2021: 50.0, 2022: 50.0}, year=2024, carried_in=100.0,
                          typed=False, locks=locks)
            self.assertEqual(_split(led, 100.0, 2024), (back, left), loss)
            self.assertEqual(led.get("claims_waiting"),
                             {"2022": waits} if waits else None, loss)

    @rule(R.CA_CARRY_04)
    def test_a_busy_year_doesn_t_drop_the_end_of_a_claim(self):
        """TJ-6561: 2024's return applied 100 of a gain of 400 in 400 sales of whole
        cents; the 2 more of its claim is 2025's T1A."""
        for sales in (1, 4, 400):
            nets = _nets(y2023=-100.0, y2024=400.0, y2025=-100.0)
            nets[2024].update(dispositions=sales, subcent=0)
            led = _ledger(nets, {2024: 102.0}, carried_in=0.0, typed=False,
                          locks={2023: (0, 0, 100.0), 2024: (0, 100.0, 0.0)})
            self.assertEqual(_split(led, 0.0), (2.0, 98.0), sales)

    @rule(R.CA_CARRY_04)
    def test_a_loss_used_is_not_offered(self):
        """TJ-6565: 2023's loss was applied in 2024. TJ-6566: 2024's went back to 2022
        whole, 2023's is left."""
        led = build_canada_ledger(_nets(y2022=500.0, y2023=-100.0, y2024=100.0),
                                  {2024: 100.0})
        self.assertEqual(_row(led, 2023)["carryback_candidates"], [])
        led = build_canada_ledger(_nets(y2022=500.0, y2023=-100.0, y2024=-100.0),
                                  {2022: 100.0}, {2023: 100.0}, {2023: 0.0}, {2023: 0.0})
        self.assertEqual((_row(led, 2023)["carryback_candidates"],
                          _row(led, 2024)["carryback_candidates"]),
                         ([{"year": 2022, "amount": 100.0}], []))
        led = build_canada_ledger(_nets(y2022=500.0, y2023=-100.0), {})
        self.assertEqual(_row(led, 2023)["carryback_candidates"],
                         [{"year": 2022, "amount": 100.0}])


class TestTheRecordsBehindTheOpening(unittest.TestCase):
    def _locks(self, top, *figures):
        """Locks of 2022 on, each (opening, applied, closing), in year folders."""
        for i, (opening, applied, closing) in enumerate(figures):
            y = 2022 + i
            (top / str(y) / "filed").mkdir(parents=True)
            (top / str(y) / "filed" / f"{y}.json").write_text(json.dumps({
                "year": y, "country": "canada", "totals": {"realized": applied or -closing},
                "carryforwards": {"net_capital_loss": {
                    "opening": opening, "applied": applied, "closing": closing,
                    "opening_source": self._label(y - 1) if i else "none"}}}))
        return top / str(2022 + len(figures))

    @staticmethod
    def _label(y):
        return f"../{y}/filed/{y}.json (the {y} close-year record)"

    @rule(R.CA_CARRY_04)
    def test_an_amendment_two_locks_back_is_seen(self):
        """TJ-6560: 2022 closed again at 50, 2023 (80 carried) and 2024 (60) not."""
        from taxjson.cli.carry_ledger import _stale_opening
        for figures, want in (
                ([(0, 0, 100.0), (100.0, 20.0, 80.0), (80.0, 20.0, 60.0)], None),
                ([(0, 0, 50.0), (100.0, 20.0, 80.0), (80.0, 20.0, 60.0)],
                 "Close 2023 again first (`tjs close-year --force` in 2023's project), "
                 "then 2024, then come back"),
                ([(0, 0, 100.0), (100.0, 20.0, 80.0), (30.0, 20.0, 10.0)],
                 "Close 2024 again first (`tjs close-year --force` in 2024's project), "
                 "then come back"),
                ([(0, 0, 50.0), (100.0, 20.0, 80.0)],
                 "Close 2023 again first (`tjs close-year --force` in 2023's project), "
                 "then come back")):
            with self.subTest(want), tempfile.TemporaryDirectory() as td:
                root = self._locks(Path(td), *figures)
                got = _stale_opening(root, self._label(int(root.name) - 1))
                if want is None:
                    self.assertIsNone(got)
                else:
                    self.assertIn(want, got)

    def test_a_long_refusal_is_whole(self):
        """TJ-6581: its first words name the entry to change."""
        from taxjson.cli import carry_ledger
        why = "[carryover] carried_back says 2023 carried back 40.00, " + "and so on " * 40 + "end"
        res = types.SimpleNamespace(returncode=1, stderr=f"tjs carryover: error: {why}\n",
                                    stdout="", documents=[])
        with mock.patch.object(carry_ledger, "_ledger_run", return_value=res), \
                self.assertRaises(carry_ledger.LedgerUnavailable) as e:
            carry_ledger._ledger_doc(Path("."))
        self.assertIn("[carryover] carried_back says 2023 carried back 40.00", str(e.exception))
        self.assertTrue(str(e.exception).endswith("end"))


class TestInYearFolders(unittest.TestCase):
    """The commands, one year after the other."""
    def _ncl(self, d):
        return json.loads((d / "filed" / f"{d.name}.json").read_text()
                          )["carryforwards"]["net_capital_loss"]

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_asked_once_and_the_next_year_not(self):
        """TJ-6557's books. The close stops on the question; the line it gives closes
        the year on 600, and 2025's loss of 50 meets nothing of the claim, unasked."""
        claim, sales = "2023 = 300.00", {2024: ("ZZQA", 300.0), 2025: ("ZZQB", 450.0)}
        with tempfile.TemporaryDirectory() as td:
            _build_years(Path(td), {2024: claim}, {2024: sales[2024]}, typed={2024: 400})
            d = Path(td) / "2024"
            est = json.loads(_ok(_cli(d, "estimate", "--json")).stdout)["estimate"]
            self.assertIn("carry_back_unknown", est)
            closed = _cli(d, "close-year", "--yes")
            self.assertEqual(closed.returncode, 1, closed.stdout + closed.stderr)
            said = " ".join((closed.stdout + closed.stderr).split())
            self.assertIn("`carried_back = { 2024 = 0, earlier = { 2023 = 300.00 } }` if 2024 "
                          "has no T1A and 2023's return, as first filed, applied 300.00 of "
                          "earlier years' losses", said)
            self.assertFalse((d / "filed" / "2024.json").exists())
        with tempfile.TemporaryDirectory() as td:
            _build_years(Path(td), {2024: claim, 2025: claim}, sales, close=(2024, 2025),
                         typed={2024: 400}, answers={2024: "2024 = 0, earlier = { 2023 = 300.00 }"})
            ncl = self._ncl(Path(td) / "2024")
            self.assertEqual((ncl.get("carried_back", 0.0), ncl["closing"], ncl["claims_met"]),
                             (0.0, 600.0, {"2023": {"claimed": 300.0, "earlier": 300.0, "told": 300.0}}))
            ncl = self._ncl(Path(td) / "2025")
            self.assertEqual((ncl.get("carried_back", 0.0), ncl["closing"]), (0.0, 650.0))

    @rule(R.CA_EST_LOSSES, R.CA_CARRY_01)
    def test_the_year_s_own_claim_is_what_is_locked(self):
        """TJ-6558: 500 in, a gain of 300, 100 claimed (then 0): 400 (500) goes on, on
        the books, on a filed return's gain of 200, and in the ledger after the close."""
        for claim, left in (("100.00", 400.0), ("0", 500.0)):
            with self.subTest(claim=claim), tempfile.TemporaryDirectory() as td:
                top = Path(td)
                _build_years(top, {2025: f"2025 = {claim}"}, {2025: ("ZZQA", 800.0)},
                             typed={2025: 500})
                d = top / "2025"
                out = _ok(_cli(d, "estimate")).stdout
                self.assertIn(f"{500 - left:,.2f} — [carryover] claimed for 2025; up to "
                              "300.00 could be", " ".join(out.split()))
                csv = top / "filed.csv"
                csv.write_text("symbol,date,qty,proceeds,cost,gain\n"
                               "ZZQA.TO,2025-08-01,50,700.00,500.00,200.00\n")
                for extra in ((), ("--force", "--filed-dispositions", csv)):
                    _ok(_cli(d, "close-year", "--yes", *extra))
                    ncl = self._ncl(d)
                    self.assertEqual((ncl["applied"], ncl["closing"], ncl["applied_source"]),
                                     (500 - left, left, "[carryover] claimed"), extra)
                    led = json.loads(_ok(_cli(d, "carryover", "--json")).stdout)
                    r = _row(led, 2025)
                    self.assertEqual((r["claimed_applied"], r["carryforward_balance"]),
                                     (500 - left, left), extra)


if __name__ == "__main__":
    unittest.main()
