"""Who met how much of each [carryover] claimed amount: the one record the close-year
locks keep (`claims_met`) and every reader takes, over years closed in turn, again and
out of order (TJ-6557, TJ-6559, TJ-6561).

By hand throughout: a loss carried into a year, plus the year's loss, less what its
return applied and what its T1A carried back, is what goes into the next year.

Synthetic data only: made-up tickers, amounts under a thousand.
"""
import argparse
import contextlib
import io
import itertools
import json
import math
import random
import re
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R
from _support.years_carryover_folders import _build_years, _ok, _row
from _support.years_carryover_ledger import _cli

from taxjson.bin import taxjson_carryover as T
from taxjson.lib import carry_back as CB


class _Books:
    """One project folder's ledger, year by year, its locks written and read as
    `tjs close-year` and `tjs carryover` do. `nets` {year: net}; `locks` {year: a
    lock's net_capital_loss block}."""

    def __init__(self, nets):
        self.nets, self.locks, self.err = nets, {}, ""

    def read(self, year, claimed, said="", typed=None, on_books=False, sales=1):
        """(the ledger, the year's figures) for the project of `year`: `said` the
        [carryover] carried_back line, `typed` its [estimate] other_losses."""
        entries = tomllib.loads(f"v = {{ {said} }}")["v"]
        flags = [f"{y}:{t}={a}" for y, v in entries.items() if isinstance(v, dict)
                 for t, a in v.items()] + [
            f"{y}={v}" for y, v in entries.items() if not isinstance(v, dict)]
        info = {y: {**T._canada_lock_carry(Path(f"filed/{y}.json"), ncl, y), "year": y,
                    "figure": float(self.nets[y]), "st": 0.0, "lt": 0.0, "source": "return_row",
                    "dispositions": sales, "realized": self.nets[y], "partial": False,
                    "path": f"filed/{y}.json"} for y, ncl in self.locks.items()}
        last = max((y for y in self.locks if y < year), default=None)
        opening = typed if typed is not None else self.locks[last]["closing"] if last else 0.0
        args = argparse.Namespace(project_year=year, carried_in=opening, filed_net=None,
                                  carried_in_typed=typed is not None, on_books=on_books,
                                  carried_back_year=flags)
        nets = {y: {"net": float(v), "st": 0.0, "lt": 0.0, "dispositions": sales}
                for y, v in self.nets.items() if y <= year}
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                led = T._carryover_ledger([], info, args, "canada", nets, {},
                                          dict(claimed), [], [], {}, [])[4]
        finally:
            self.err = " ".join(err.getvalue().split())
        return led, T._year_figures(
            led, year, opening, *([claimed[year]] if year in claimed else []))

    def close(self, year, claimed, said="", typed=None, on_books=True):
        led, f = self.read(year, claimed, said, typed, on_books)
        assert not _asked(led), CB.cant_tell_text(led)
        opening = typed if typed is not None else self.locks.get(
            year - 1, {}).get("closing", 0.0)
        ncl = {"opening": opening, "closing": f["carryforward"], "carried_back": f["carried_back"],
               "applied": min(max(0.0, self.nets[year]), opening, claimed.get(year, opening)),
               "opening_source": "[estimate] other_losses" if typed is not None else "none"}
        if led.get("claims_met"):
            ncl["claims_met"] = json.loads(json.dumps(led["claims_met"]))
        stated = {str(r["year"]): r["carried_back_stated"] for r in led["rows"]
                  if r["year"] < year and r.get("carried_back_stated") is not None}
        if stated:
            ncl["carry_back_stated"] = stated
        if f["carried_back"] > 0:
            ncl["carried_back_to"] = f["carried_back_to"]
        self.locks[year] = ncl
        return f["carried_back"], f["carryforward"]


def _asked(led):
    return bool(CB.cant_tell(led) or CB.split_cant_tell(led))


def _lines(led):
    """The inside of each `carried_back = { ... }` line the question prints."""
    return re.findall(r"`carried_back = \{ (.*?) \}`", CB.cant_tell_text(led))


class TestAYearClosedAgain(unittest.TestCase):
    """2024 gained 500 and its return applied 300 of a loss from before the books (400
    left, typed). 2025 loses 200, no T1A: 600 goes on. 2026 loses 100, all carried back
    to 2024, whose claim is then 400: 600 goes on."""
    NOTHING = "2025 = 0, earlier = { 2024 = 300.00 }"

    def _books(self):
        b = _Books({2024: 500.0, 2025: -200.0, 2026: -100.0})
        self.assertEqual(_lines(b.read(2025, {2024: 300.0}, typed=400.0)[0])[0], self.NOTHING)
        self.assertEqual(b.close(2025, {2024: 300.0}, self.NOTHING, 400.0), (0.0, 600.0))
        return b

    @rule(R.CA_CARRY_04)
    def test_the_later_t1a_is_not_met_before_the_books(self):
        """The later year is closed, 2025 closed again on the claims of today, with the
        line kept or gone: its record is what it was, and 2026's figures are."""
        for said in (self.NOTHING, ""):
            with self.subTest(said):
                b = self._books()
                self.assertEqual(b.close(2026, {2024: 400.0}, said), (100.0, 600.0))
                self.assertEqual(b.close(2025, {2024: 400.0}, said, 400.0), (0.0, 600.0))
                self.assertEqual(b.locks[2025]["claims_met"], {
                    "2024": {"claimed": 400.0, "earlier": 300.0, "told": 300.0}})
                self.assertEqual(b.close(2026, {2024: 400.0}, said), (100.0, 600.0))
                self.assertEqual(b.locks[2026]["claims_met"], {
                    "2024": {"claimed": 400.0, "earlier": 300.0, "2026": 100.0}})

    @rule(R.CA_CARRY_04)
    def test_years_closed_before_the_record(self):
        """Both years closed up to v5.1.0, each with 200 back that no T1A made, 2026's
        part of the claim or not. Such a lock takes no part of a claim, and nothing in it
        is in a printed line. 2026 asks, and says to answer in 2025's project first;
        there `earlier` is what 2024's return applied, and closed again, the oldest
        first, both are right with no `tjs unclose-year`."""
        old = {"opening": 400.0, "applied": 0.0, "carried_back": 200.0,
               "carried_back_to": {"2024": 200.0}}
        for claim, right in ((400.0, (100.0, 600.0)), (300.0, (0.0, 700.0))):
            for kept in (True, False):
                with self.subTest(claim=claim, kept=kept):
                    b = _Books({2024: 500.0, 2025: -200.0, 2026: -100.0})
                    b.locks = {2025: {**old, "closing": 400.0,
                                      "opening_source": "[estimate] other_losses"},
                               2026: {**old, "closing": 300.0}}
                    text = CB.cant_tell_text(b.read(2026, {2024: claim})[0])
                    self.assertIn("2025 was closed by v5.1.0 or older with 200.00 carried "
                                  "back: if its T1A didn't, answer this in 2025's project "
                                  "and close it again first (`tjs close-year --force`)", text)
                    led, _f = b.read(2025, {2024: claim}, typed=400.0)
                    self.assertEqual(_lines(led), [
                        f"2025 = 0, earlier = {{ 2024 = {claim:.2f} }}",
                        f"2025 = 200.00, earlier = {{ 2024 = {claim - 200:.2f} }}"])
                    self.assertNotIn("v5.1.0", CB.cant_tell_text(led))
                    self.assertEqual(b.close(2025, {2024: claim}, self.NOTHING, 400.0),
                                     (0.0, 600.0))
                    self.assertEqual(b.close(2026, {2024: claim}, self.NOTHING if kept else ""),
                                     right)

    @rule(R.CA_CARRY_04)
    def test_the_claimed_year_s_own_lock_says_it(self):
        """300 carried into 2023, a gain of 100, 50 applied; 2024 loses 200, and its T1A
        carries 50 back: 400 goes on. 2024 was closed before 2023, on the 250 left, with
        100 said to be met by older losses. Then 2023 is closed: its own `applied` is
        what they met, whatever 2024's lock, a later lock or no lock at all says."""
        for stale in ("own", "later", "none"):
            with self.subTest(stale):
                b = _Books({2022: -300.0, 2023: 100.0, 2024: -200.0, 2025: 500.0})
                said = "2024 = 0, earlier = { 2023 = 100 }"
                self.assertEqual(b.close(2024, {2023: 100.0}, said, 250.0), (0.0, 450.0))
                b.locks[2023] = {"opening": 300.0, "applied": 50.0, "closing": 250.0}
                if stale == "later":
                    b.locks[2025] = {"opening": 450.0, "applied": 450.0, "closing": 0.0,
                                     "claims_met": b.locks[2024]["claims_met"]}
                if stale != "own":
                    del b.locks[2024]
                led, f = b.read(2024, {2023: 100.0})
                self.assertFalse(_asked(led))
                self.assertEqual((f["carried_back"], f["carryforward"]), (50.0, 400.0))
                self.assertEqual(b.close(2024, {2023: 100.0}), (50.0, 400.0))
                met = {"2023": {"claimed": 100.0, "earlier": 50.0, "2024": 50.0}}
                self.assertEqual(b.locks[2024]["claims_met"], met)
                led, f = b.read(2025, {2023: 100.0})
                self.assertEqual((f["carried_back"], f["carryforward"]), (0.0, 0.0))
                self.assertEqual(led["claims_met"], met)
                with self.assertRaises(SystemExit):
                    b.read(2024, {2023: 100.0}, said)
                self.assertIn("2023's close-year lock records 50.00", b.err)

    @rule(R.CA_CARRY_04)
    def test_years_closed_out_of_order(self):
        """2023's return applied 30 of 50; 20 of 2024's loss and 10 of 2025's went back to
        it. The three closed in every order, then again in turn: no figure is wrong,
        and the second time nothing is asked."""
        nets = {2022: -50.0, 2023: 100.0, 2024: -40.0, 2025: -40.0}
        used, back = 30.0, {2023: 0.0, 2024: 20.0, 2025: 10.0}
        opening = {2023: 50.0, 2024: 20.0, 2025: 40.0}
        after = {2023: 20.0, 2024: 40.0, 2025: 70.0}
        entry = "2024 = 20, 2025 = 10, earlier = { 2023 = 30 }"
        def claims(y, last):
            return {2023: used + (math.fsum(back[k] for k in back if k <= last)
                                  if y > 2023 else 0.0)}
        for order in itertools.permutations((2023, 2024, 2025)):
            b = _Books(nets)
            for y in order:
                typed = None if y - 1 in b.locks else opening[y]
                line = "" if y == 2023 else entry if y == 2025 else (
                    "2024 = 20, earlier = { 2023 = 30 }")
                got = b.close(y, claims(y, max(y, *b.locks, 0)), line, typed)
                self.assertEqual(got, (back[y], after[y]), (order, y))
            for y in (2023, 2024, 2025):
                got = b.close(y, claims(y, 2025), "",
                              50.0 if y == 2023 else None)
                self.assertEqual(got, (back[y], after[y]), (order, y, "again"))

    @rule(R.CA_CARRY_04)
    def test_a_claim_grown_since_the_close_is_said(self):
        """2026 not closed yet: nothing in the files says whose the 100 more is. It is
        read as 2025's own T1A, said, with the line for the other reading."""
        b = self._books()
        led, f = b.read(2025, {2024: 400.0}, typed=400.0)
        self.assertEqual((f["carried_back"], f["carryforward"]), (100.0, 500.0))
        (text,) = CB.grown_texts({**led, "project_year": 2025})
        self.assertIn("claimed 2024 is 400.00; it was 300.00 when 2025 was closed", text)
        self.assertIn("`carried_back = { 2025 = 0 }`", text)
        led, f = b.read(2025, {2024: 400.0}, "2025 = 0", 400.0)
        self.assertEqual((f["carried_back"], f["carryforward"]), (0.0, 600.0))
        self.assertNotIn("claims_grown", led)

    @rule(R.CA_CARRY_04)
    def test_a_claim_typed_since_the_close_is_said(self):
        """2023 lost 100, no T1A; the claim under 2022, 2024's T1A, is typed after 2023's
        close. And a claim with part of its own year's T1A in it grows."""
        b = _Books({2021: 90.0, 2022: 20.0, 2023: -100.0})
        for y in (2021, 2022, 2023):
            b.close(y, {}, typed=0.0 if y == 2021 else None)
        for said, want in (("", (20.0, 80.0)), ("2023 = 0", (0.0, 100.0))):
            led, f = b.read(2023, {2022: 20.0}, said)
            self.assertEqual((f["carried_back"], f["carryforward"]), want)
            texts = CB.grown_texts({**led, "project_year": 2023})
            self.assertEqual(len(texts), 0 if said else 1)
        self.assertIn("claimed 2022 is 20.00; 2023's close-year lock has none of it. It is "
                      "read as 2023's own T1A",
                      CB.grown_texts({**b.read(2023, {2022: 20.0})[0], "project_year": 2023})[0])
        b = _Books({2024: 500.0, 2025: -200.0})
        b.close(2025, {2024: 300.0}, "2025 = 120, earlier = { 2024 = 180 }", 400.0)
        led, f = b.read(2025, {2024: 350.0}, typed=400.0)
        self.assertEqual((f["carried_back"], f["carryforward"]), (170.0, 430.0))
        self.assertIn("`carried_back = { 2025 = 120.00 }`",
                      CB.grown_texts({**led, "project_year": 2025})[0])

    @rule(R.CA_CARRY_04)
    def test_the_line_for_a_grown_claim_names_the_years(self):
        """50 under 2021 met by older losses; 2023's 20 went back to 2022. 2024's T1A then
        adds 50 to 2021's claim: 2023 read again takes it for its own, the oldest first,
        and says so; the line it prints gives 2022 its 20 back."""
        b = _Books({2021: 100.0, 2022: 90.0, 2023: -20.0})
        said = "2023 = { 2022 = 20 }, earlier = { 2021 = 50, 2022 = 0 }"
        b.close(2023, {2021: 50.0, 2022: 20.0}, said, 0.0)
        led, _f = b.read(2023, {2021: 100.0, 2022: 20.0}, typed=0.0)
        self.assertIn("`carried_back = { 2023 = { 2022 = 20.00 } }`",
                      CB.grown_texts({**led, "project_year": 2023})[0])
        led, f = b.read(2023, {2021: 100.0, 2022: 20.0}, "2023 = { 2022 = 20.00 }", 0.0)
        self.assertEqual((f["carried_back_to"], f["carryforward"]), ({"2022": 20.0}, 0.0))
        self.assertNotIn("claims_grown", led)

    @rule(R.CA_CARRY_04)
    def test_a_larger_loss_meets_what_the_close_ran_out_on(self):
        """40 claimed, a loss of 30, all carried back; the loss is then 50 (another
        return, a corrected export)."""
        b = _Books({2022: 100.0, 2023: -30.0})
        b.close(2022, {}, typed=0.0)
        self.assertEqual(b.close(2023, {2022: 40.0}), (30.0, 0.0))
        b.nets[2023] = -50.0
        led, f = b.read(2023, {2022: 40.0})
        self.assertEqual((f["carried_back"], f["carryforward"]), (40.0, 10.0))
        self.assertNotIn("claims_grown", led)

    @rule(R.CA_CARRY_04)
    def test_folders_made_afterwards(self):
        """The claim is 400 from the start. The person's own amounts settle 2025's part and
        the older losses'; the 100 left is 2026's. `2025 = 0` alone says nothing of who
        met the claim: refused, with the whole line as these books read."""
        b = _Books({2024: 500.0, 2025: -200.0, 2026: -100.0})
        claims = {2024: 400.0}
        b.close(2025, claims, "2025 = 0, earlier = { 2024 = 300 }", 400.0)
        self.assertEqual(b.locks[2025]["claims_met"], {"2024": {
            "claimed": 400.0, "earlier": 300.0, "told": 300.0}})
        self.assertEqual(b.close(2026, claims), (100.0, 600.0))
        b = _Books(b.nets)
        with self.assertRaises(SystemExit):
            b.read(2025, claims, "2025 = 0", 400.0)
        self.assertIn("carried_back says what 2025 carried back, and not what met the rest of "
                      "claimed 2024. As these books read: `carried_back = { 2025 = 0, earlier "
                      "= { 2024 = 400.00 } }`. `earlier` is what the claimed year's own "
                      "return, as first filed, applied", b.err)


class TestAYearAfterItsClose(unittest.TestCase):
    """The ledger, the estimate and a second close read what the close did."""
    def _same(self, b, year, claimed, said, typed=None):
        want = b.close(year, claimed, said, typed)
        met = b.locks[year].get("claims_met")
        for line in {said, ""}:
            for on_books in (False, True):
                led, f = b.read(year, claimed, line, typed, on_books)
                self.assertFalse(_asked(led), (line, on_books))
                self.assertEqual((f["carried_back"], f["carryforward"]), want, (line, on_books))
                self.assertEqual((_row(led, year)["carried_back"], led.get("claims_met")),
                                 (want[0], met), (line, on_books))
        return want

    @rule(R.CA_CARRY_04)
    def test_its_own_carry_back_is_its_own(self):
        """2022's loss of 200 was applied in 2023; 2024 loses 100, no T1A; 2025's loss of
        80 goes back to 2023, whose claim is then 280."""
        b = _Books({2022: -200.0, 2023: 400.0, 2024: -100.0, 2025: -80.0})
        self.assertEqual(self._same(b, 2024, {2023: 200.0}, "", 0.0), (0.0, 100.0))
        self.assertEqual(self._same(b, 2025, {2023: 280.0}, ""), (80.0, 100.0))

    @rule(R.CA_CARRY_04)
    def test_a_total_kept_after_the_close_means_its_years(self):
        """20 of 2023's loss went back to 2021, by a plain amount; 2022 can have
        carried back to 2019, which the total doesn't say. The close did."""
        b = _Books({2019: 50.0, 2021: 40.0, 2022: -40.0, 2023: -50.0})
        self._same(b, 2023, {2019: 40.0, 2021: 20.0},
                   "2023 = 20, earlier = { 2021 = 0 }", 0.0)

    @rule(R.CA_CARRY_04)
    def test_a_return_that_applied_less_than_the_books_allow(self):
        """90 carried into 2022, 50 of it applied to a gain of 100; 50 of 2023's 100 went
        back. The books read 90 applied; `earlier` says the 50."""
        b = _Books({2021: -90.0, 2022: 100.0, 2023: -100.0})
        b.close(2021, {}, typed=0.0)
        with self.assertRaises(SystemExit):
            b.read(2023, {2022: 100.0}, "2023 = 50", 40.0)
        self.assertIn("2023 carries back 10.00", b.err)
        self.assertIn("or say beside it, in `earlier`, what losses of the years before a "
                      "claimed one met of its claim", b.err)
        self.assertEqual(self._same(b, 2023, {2022: 100.0}, "2023 = 50, earlier = { 2022 = 50 }",
                                    40.0), (50.0, 90.0))

    @rule(R.CA_CARRY_04)
    def test_an_amount_of_the_person_s_own(self):
        """300 under 2024, a loss of 200, 120 of it carried back, the rest said. More than
        the year's own loss is refused: a balance carried in is no T1A's."""
        b = _Books({2024: 300.0, 2025: -200.0})
        self.assertEqual(self._same(b, 2025, {2024: 300.0},
                                    "2025 = 120, earlier = { 2024 = 180 }", 400.0),
                         (120.0, 480.0))
        for more in (201, 300):
            b = _Books(b.nets)
            with self.assertRaises(SystemExit):
                b.read(2025, {2024: 300.0}, f"2025 = {more}, earlier = {{ 2024 = 0 }}", 400.0)
            self.assertIn(f"says 2025 carries back {more}.00, but", b.err)

    @rule(R.CA_CARRY_04)
    def test_a_year_with_a_gain_carries_nothing_back(self):
        """500 typed, 2025 gains 101 (100 claimed), 40 claimed under 2024: no T1A of 2025
        met it, so nothing is asked and 400 goes on; an entry that says so is refused."""
        b = _Books({2024: 300.0, 2025: 101.0})
        claims = {2024: 40.0, 2025: 100.0}
        led, f = b.read(2025, claims, typed=500.0)
        self.assertFalse(_asked(led))
        self.assertEqual((f["carried_back"], f["carryforward"]), (0.0, 400.0))
        with self.assertRaises(SystemExit):
            b.read(2025, claims, "2025 = 40, earlier = { 2024 = 0 }", 500.0)
        self.assertIn("2025 carries back 40.00, but 2025 carries back 0.00", b.err)

    @rule(R.CA_CARRY_04)
    def test_the_entry_changed_after_the_close(self):
        """Closed with nothing back, then with 200: the entry is the newer word, in the
        ledger as in the close."""
        b = _Books({2024: 300.0, 2025: -200.0})
        b.close(2025, {2024: 300.0}, "2025 = 0, earlier = { 2024 = 300 }", 400.0)
        for on_books in (False, True):
            _led, f = b.read(2025, {2024: 300.0}, "2025 = 200, earlier = { 2024 = 100 }",
                             400.0, on_books)
            self.assertEqual((f["carried_back"], f["carryforward"]), (200.0, 400.0))

    @rule(R.CA_CARRY_04)
    def test_an_answer_for_a_year_between(self):
        """2023 has no lock: what its T1A carried back was asked, and is kept."""
        b = _Books({2022: 100.0, 2023: -100.0, 2024: -50.0})
        led, _f = b.read(2024, {2022: 60.0}, typed=40.0)
        self.assertTrue(_asked(led))
        line = next(x for x in _lines(led) if x.startswith("2023 = 60.00"))
        self.assertEqual(self._same(b, 2024, {2022: 60.0}, line, 40.0), (0.0, 90.0))


class TestAskedOnce(unittest.TestCase):
    @rule(R.CA_CARRY_04)
    def test_no_line_leaves_a_question(self):
        """300 under 2024, a loss of 200 in 2025. Each line, 2025 closed or not (the
        line kept): 2026's loss is not asked about, whether or not a T1A of its own adds
        to the claim."""
        for closed in (True, False):
            for more in (0.0, 40.0):
                b = _Books({2024: 600.0, 2025: -200.0, 2026: -90.0})
                lines = _lines(b.read(2025, {2024: 300.0}, typed=400.0)[0])
                self.assertEqual(lines, ["2025 = 0, earlier = { 2024 = 300.00 }",
                                         "2025 = 200.00, earlier = { 2024 = 100.00 }"])
                for line, left in zip(lines, (600.0, 400.0)):
                    with self.subTest(closed=closed, more=more, line=line):
                        b.locks = {}
                        if closed:
                            b.close(2025, {2024: 300.0}, line, 400.0)
                        led, f = b.read(2026, {2024: 300.0 + more}, "" if closed else line,
                                        None if closed else left)
                        self.assertFalse(_asked(led))
                        self.assertEqual((f["carried_back"], f["carryforward"]),
                                         (more, left + 90.0 - more))

    @rule(R.CA_CARRY_04)
    def test_two_t1as_to_one_year(self):
        """2023's return applied 100; 150 of 2024's loss and 80 of 2025's went back to it."""
        b = _Books({2023: 400.0, 2024: -150.0, 2025: -80.0})
        line = _lines(b.read(2024, {2023: 250.0}, typed=500.0)[0])[1]
        self.assertEqual(line, "2024 = 150.00, earlier = { 2023 = 100.00 }")
        self.assertEqual(b.close(2024, {2023: 250.0}, line, 500.0), (150.0, 500.0))
        self.assertEqual(b.close(2025, {2023: 330.0}), (80.0, 500.0))

    @rule(R.CA_CARRY_04)
    def test_the_words_of_each_line_are_a_return_s(self):
        """What each line rests on is read on a return: `earlier` on the claimed year's, as
        first filed, before any T1A. Its amounts can be changed."""
        b = _Books({2024: 600.0, 2025: -200.0})
        text = CB.cant_tell_text(b.read(2025, {2024: 300.0}, typed=400.0)[0])
        for words in ("`carried_back = { 2025 = 0, earlier = { 2024 = 300.00 } }` if 2025 has no "
                      "T1A and 2024's return, as first filed, applied 300.00 of earlier years' "
                      "losses (600.00 is then carried forward)",
                      "`carried_back = { 2025 = 200.00, earlier = { 2024 = 100.00 } }` if 2025's "
                      "T1A carries back 200.00 to 2024 and 2024's return, as first filed, "
                      "applied 100.00 of earlier years' losses (then 400.00)",
                      "no T1A's part in it: change the amounts to your returns'; what they "
                      "leave of the claim is another year's T1A"):
            self.assertIn(words, text)
        text = CB.cant_tell_text(b.read(2025, {2024: 200.0}, typed=400.0)[0])
        self.assertIn("applied none of earlier years' losses", text)

    @rule(R.CA_CARRY_04)
    def test_a_year_between_the_line_names(self):
        """40 of 2023's loss and 30 of 2024's went back to 2022, and the books have
        neither a lock nor a row of 2023. 2024's lock keeps what the line says of it."""
        b = _Books({2022: 100.0, 2024: -30.0, 2025: -80.0})
        b.close(2024, {2022: 70.0}, "2023 = 40, 2024 = 30, earlier = { 2022 = 0 }", 0.0)
        self.assertEqual(b.locks[2024]["claims_met"]["2022"], {
            "claimed": 70.0, "earlier": 0.0, "2023": 40.0, "2024": 30.0, "told": 0.0})
        self.assertEqual(b.close(2025, {2022: 70.0}), (0.0, 80.0))

    @rule(R.CA_CARRY_04)
    def test_random_histories(self):
        """Years closed in turn, some again, in one folder: a return applies the most it
        can, a T1A carries back any part. Never a wrong figure, and no claim asked about
        twice."""
        asked = 0
        for seed in range(150):
            r = random.Random(seed)
            years = list(range(2026 - r.randint(3, 6), 2026))
            nets = {y: 10.0 * r.choice((-1, 1)) * r.randint(1, 9) for y in years}
            pool, used, back, carried = 10.0 * r.choice((0, 0, 4, 9)), {}, {}, {}
            opening = {}
            for y in years:
                opening[y] = pool
                used[y] = min(pool, max(0.0, nets[y]))
                left = max(0.0, -nets[y])
                back[y] = {}
                for c in range(max(y - 3, years[0]), y):
                    room = nets[c] - used[c] - sum(b.get(c, 0.0) for b in back.values())
                    took = 10.0 * r.randint(0, max(0, int(min(left, room) // 10)))
                    if took and r.random() < 0.6:
                        back[y][c], left = took, left - took
                pool += left - used[y]
                carried[y] = pool
            first = r.choice(years[:-1])
            plan = [y for y in years if y >= first]
            plan += [r.choice(plan) for _ in range(2)]
            b, said, seen, last = _Books(nets), {}, set(), 0
            for y in plan:
                last = max(last, y)
                claimed = {c: used[c] + sum(back[k].get(c, 0.0) for k in years if k <= last)
                           for c in years if c <= y and nets[c] > 0}
                claimed = {c: a for c, a in claimed.items() if a and (c < y or y == last)}
                typed = opening[y] if y == first else None
                for _again in range(3):
                    line = ", ".join(f"{k} = {v}" for k, v in said.items() if k == "earlier"
                                     or int(k) <= y)
                    led, f = b.read(y, claimed, line, typed)
                    if not _asked(led):
                        break
                    asked += 1
                    claims = set(CB.asked_claims(led))
                    self.assertFalse(claims & seen, (seed, y))
                    seen |= claims
                    asks = CB.cant_tell(led) or CB.split_cant_tell(led)
                    for k in {*asks["years"], *([y] if claims else [])}:
                        said[str(k)] = CB.entry_text(back[k])
                    was = tomllib.loads(f"v = {said.get('earlier', '{}')}")["v"]
                    if claims | set(was):
                        said["earlier"] = "{ " + ", ".join(
                            f"{c} = {used[int(c)]}" for c in sorted(claims | set(was))) + " }"
                got = b.close(y, claimed, line, typed)
                self.assertEqual(got, (sum(back[y].values()), carried[y]), (seed, y, line))
        self.assertGreater(asked, 30)


class TestTheLineARefusalPrints(unittest.TestCase):
    """A project year's entry that doesn't say who met the rest of a claim is refused with
    the line to write: that line is taken as printed, whichever `earlier` amounts the
    person gave, and keeps them. 2023 to 2025 gained, 2026 lost; the returns first applied
    100, 60 and 30 of a loss from before the books, the 2026 T1A went to the rest."""
    EARLIER = {2023: 100.0, 2024: 60.0, 2025: 30.0}
    BACK = {2023: 50.0, 2024: 70.0, 2025: 40.0}

    def _pasted(self, b, claimed, said):
        """(the refusal's line, the figures it gives as printed)."""
        with self.assertRaises(SystemExit):
            b.read(2026, claimed, said)
        line = re.search(r"`carried_back = \{ (.*?) \}`", b.err)[1]
        led, f = b.read(2026, claimed, line)
        self.assertFalse(_asked(led), CB.cant_tell_text(led))
        return tomllib.loads(f"v = {{ {line} }}")["v"], f

    @rule(R.CA_CARRY_04)
    def test_it_is_taken_as_printed(self):
        for n, by_year in itertools.product((1, 2, 3), (False, True)):
            for years in itertools.combinations(self.BACK, n):
                back = math.fsum(self.BACK[c] for c in years)
                b = _Books({2023: 300.0, 2024: 300.0, 2025: 300.0, 2026: -(back + 50.0)})
                claimed = {c: self.EARLIER[c] + self.BACK[c] for c in years}
                own = ("{ " + ", ".join(f"{c} = {self.BACK[c]}" for c in years) + " }"
                       if by_year else f"{back}")
                for k in range(n + 1):
                    for given in itertools.combinations(years, k):
                        says = ", ".join(f"{c} = {self.EARLIER[c]}" for c in given)
                        said = f"2026 = {own}" + (f", earlier = {{ {says} }}" if given else "")
                        with self.subTest(claimed=claimed, said=said):
                            if k == n:
                                led, f = b.read(2026, claimed, said)
                                self.assertFalse(_asked(led), CB.cant_tell_text(led))
                            else:
                                line, f = self._pasted(b, claimed, said)
                                early = line["earlier"]
                                self.assertEqual(sorted(early), [str(c) for c in years])
                                self.assertEqual({c: early[str(c)] for c in given},
                                                 {c: self.EARLIER[c] for c in given})
                            self.assertEqual((f["carried_back"], f["carryforward"]), (back, 50.0))
                            if by_year or k == n:
                                self.assertEqual(f["carried_back_to"],
                                                 {str(c): self.BACK[c] for c in years})

    @rule(R.CA_CARRY_04)
    def test_a_claim_the_t1a_met_whole(self):
        """2022's return applied 100, the 2024 T1A carried 200 to 2022 and 150 to 2023:
        350 back, 50 forward. The line adds 2023's 0 and keeps 2022's 100."""
        b = _Books({2022: 300.0, 2023: 200.0, 2024: -400.0})
        for own in ("350", "{ 2022 = 200, 2023 = 150 }"):
            with self.subTest(own=own):
                with self.assertRaises(SystemExit):
                    b.read(2024, {2022: 300.0, 2023: 150.0},
                           f"2024 = {own}, earlier = {{ 2022 = 100 }}")
                line = re.search(r"`carried_back = \{ (.*?) \}`", b.err)[1]
                self.assertIn("earlier = { 2022 = 100.00, 2023 = 0 }", line)
                led, f = b.read(2024, {2022: 300.0, 2023: 150.0}, line)
                self.assertFalse(_asked(led))
                self.assertEqual((f["carried_back"], f["carryforward"], f["carried_back_to"]),
                                 (350.0, 50.0, {"2022": 200.0, "2023": 150.0}))

    @rule(R.CA_CARRY_04)
    def test_a_t1a_the_books_read_smaller(self):
        """2024's return applied 10 of 2023's 120, where these books read 120: the line's
        `earlier` is the claim less the T1A typed, not less what the books find for it."""
        b = _Books({2023: -120.0, 2024: 200.0, 2025: 200.0, 2026: -300.0})
        line, f = self._pasted(b, {2024: 200.0, 2025: 150.0}, "2026 = { 2024 = 190 }")
        self.assertEqual(line["earlier"], {"2024": 10.0, "2025": 150.0})
        self.assertEqual((f["carried_back"], f["carryforward"], f["carried_back_to"]),
                         (190.0, 110.0, {"2024": 190.0}))


class TestTheEarlierEntry(unittest.TestCase):
    @rule(R.CA_CARRY_04)
    def test_what_it_can_t_be_is_refused(self):
        b = _Books({2024: 500.0, 2025: -200.0, 2026: -100.0})
        for said, why in (("2025 = 200, earlier = { 2024 = 200 }", "2025 carries back 200.00, but"),
                          ("2025 = 200", "not what met the rest of claimed 2024"),
                          ("earlier = { 2024 = 301 }", "more than the 300.00 of [carryover] "
                                                       "claimed 2024")):
            with self.assertRaises(SystemExit):
                b.read(2025, {2024: 300.0}, said, 400.0)
            self.assertIn(why, b.err)
        b.close(2025, {2024: 300.0}, "2025 = 0, earlier = { 2024 = 300 }", 400.0)
        with self.assertRaises(SystemExit):
            b.read(2026, {2024: 300.0}, "earlier = { 2024 = 250 }")
        self.assertIn("2025's close-year lock records 300.00", b.err)

    def test_the_project_file_is_checked(self):
        from taxjson.lib.project_tables import carried_back_stated, earlier_losses
        def cfg(earlier):
            return {"carryover": {"claimed": {"2024": 300}, "carried_back": {
                "2025": 0, "earlier": earlier}}}
        self.assertEqual(earlier_losses(cfg({"2024": 300})), ({2024: 300.0}, []))
        self.assertEqual(carried_back_stated(cfg({"2024": 300})), ({2025: 0.0}, []))
        for bad, why in (({"2024": 301}, "claimed has 300.00 under 2024"),
                         ({"2023": 5}, "claimed has no amount under 2023"),
                         ({"2024": -1}, "must be an amount >= 0"), (5, "must be a table by tax year")):
            self.assertIn(why, " ".join(carried_back_stated(cfg(bad))[1]), bad)

    def test_a_damaged_record_is_no_record(self):
        good = {"2024": {"claimed": 300.0, "earlier": 100.0, "2025": 200.0}}
        self.assertEqual(CB.claims_met_read(good, 2025)[2024]["by"], {2025: 200.0})
        for bad in ([], {"2024": 300.0}, {"2024": {"claimed": 300.0}}, {"2025": good["2024"]},
                    {"2024": {**good["2024"], "2026": 1.0}}, {"2024": {**good["2024"], "x": 1.0}},
                    {"2024": {**good["2024"], "earlier": -1.0}},
                    {"2024": {**good["2024"], "earlier": "1"}},
                    {"2024": {**good["2024"], "not_told": 1.0}}):
            with self.assertRaises(ValueError):
                CB.claims_met_read(bad, 2025)


class TestTheLocksFigures(unittest.TestCase):
    @rule(R.CA_CARRY_04)
    def test_a_busy_locked_year_keeps_the_end_of_a_claim(self):
        """TJ-6561: 2024's return applied 100 of a gain of 400, in 400 sales; the 2 more
        of its claim is 2025's T1A. The lock's figure is the return's, in whole cents."""
        for sales in (1, 4, 400):
            b = _Books({2023: -100.0, 2024: 400.0, 2025: -100.0})
            b.locks = {2023: {"opening": 0.0, "applied": 0.0, "closing": 100.0},
                       2024: {"opening": 100.0, "applied": 100.0, "closing": 0.0}}
            _led, f = b.read(2025, {2024: 102.0}, sales=sales)
            self.assertEqual((f["carried_back"], f["carryforward"]), (2.0, 98.0), sales)


class TestTheCommands(unittest.TestCase):
    """Year folders: 2023 gained 300, 2024 loses 200, 400 typed."""
    def _ncl(self, d, year=None):
        return json.loads((d / "filed" / f"{year or d.name}.json").read_text()
                          )["carryforwards"]["net_capital_loss"]

    def _figures(self, d, year):
        led = json.loads(_ok(_cli(d, "carryover", "--json")).stdout)
        est = json.loads(_ok(_cli(d, "estimate", "--json")).stdout)["estimate"]
        self.assertNotIn("carry_back_unknown", est)
        return (_row(led, year)["carried_back"], _row(led, year)["carryforward_balance"],
                est["losses_carried_back"], est["losses_carried_forward"])

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_after_the_close_and_closed_again(self):
        """120 of 2024's loss goes back; 2025's 50 does too, and the claim is 350. After
        each close the commands read its figures, the line there or not; 2024 closed again
        with 2025's lock beside it keeps its record."""
        sales = {2024: ("ZZQA", 300.0), 2025: ("ZZQB", 450.0)}
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {2024: "2023 = 300.00", 2025: "2023 = 350.00"}, sales,
                         close=(2024, 2025), typed={2024: 400},
                         answers={2024: "2024 = 120, earlier = { 2023 = 180 }"})
            d, later = top / "2024", top / "2025"
            met = {"2023": {"claimed": 300.0, "earlier": 180.0, "2024": 120.0, "told": 180.0}}
            self.assertEqual(self._ncl(d)["claims_met"], met)
            self.assertEqual(self._figures(d, 2024), (120.0, 480.0, 120.0, 480.0))
            self.assertEqual(self._figures(later, 2025), (50.0, 480.0, 50.0, 480.0))
            toml = (d / "taxjson.toml").read_text()
            shutil.copy(later / "filed" / "2025.json", d / "filed")
            (d / "taxjson.toml").write_text("\n".join(
                x for x in toml.replace("2023 = 300.00", "2023 = 350.00").splitlines()
                if not x.startswith("carried_back")) + "\n")
            _ok(_cli(d, "run", "--no-input"))
            self.assertEqual(self._figures(d, 2024), (120.0, 480.0, 120.0, 480.0))
            _ok(_cli(d, "close-year", "--yes", "--force"))
            met["2023"]["claimed"] = 350.0
            self.assertEqual((self._ncl(d)["closing"], self._ncl(d)["claims_met"]), (480.0, met))


if __name__ == "__main__":
    unittest.main()
