"""A year between a close-year lock and the project year that nobody closed: what its
return applied of the balance that lock carried out (TJ-6610), what its T1A carried back
where these books hold nothing of it (TJ-6611), and a claim read as its own return's with
no record behind it (TJ-6612).

By hand throughout: a loss carried into a year, plus the year's loss, less what its
return applied and what its T1A carried back, is what goes into the next year.

Synthetic data only: made-up tickers, amounts under a thousand.
"""
import argparse
import contextlib
import io
import json
import random
import re
import tempfile
import tomllib
import unittest
from pathlib import Path

from tax_rules import rule
from taxjson.rules import ids as R
from _support.years_carryover_folders import _build_years, _ok, _one_year, _row
from _support.years_carryover_ledger import _cli

from taxjson.bin import taxjson_carryover as T
from taxjson.lib import carry_back as CB


def _lock(closing, applied=0.0, back=None, met=None):
    """A lock's net_capital_loss block."""
    return {"opening": 0.0, "opening_source": "none", "applied": applied, "closing": closing,
            **({"carried_back": sum(back.values()),
                "carried_back_to": {str(c): a for c, a in back.items()}} if back else {}),
            **({"claims_met": met} if met else {})}


def _read(year, nets, claimed, locks, said="", typed=None, was=None, rows_in=(), cost=(),
          heard=None):
    """The ledger of the project of `year` as the estimate and the close read it: `nets`
    {year: the net of the rows here}, `locks` {year: `_lock`}, `said` the inside of the
    [carryover] carried_back line, `typed` its [estimate] other_losses, `was` {year: the
    net its lock filed} where the rows are not here, `rows_in` the years with a row here,
    `cost` those with a sale of unknown cost, `heard` a list its messages are added to."""
    entries = tomllib.loads(f"v = {{ {said} }}")["v"]
    flags = [f"{y}:{t}={a}" for y, v in entries.items() if isinstance(v, dict)
             for t, a in v.items()] + [
        f"{y}={v}" for y, v in entries.items() if not isinstance(v, dict)]
    info = {y: {**T._canada_lock_carry(Path(f"filed/{y}.json"), ncl, y), "year": y,
                "figure": float({**nets, **(was or {})}.get(y, 0.0)), "st": 0.0, "lt": 0.0,
                "source": "return_row", "dispositions": 1, "partial": False,
                "realized": float({**nets, **(was or {})}.get(y, 0.0)),
                "path": f"filed/{y}.json"} for y, ncl in locks.items()}
    last = max((y for y in locks if y < year), default=None)
    opening = typed if typed is not None else locks[last]["closing"] if last else 0.0
    args = argparse.Namespace(project_year=year, carried_in=opening, filed_net=None,
                              carried_in_typed=typed is not None, on_books=True,
                              carried_back_year=flags, row_years=set(rows_in),
                              left_out_years=set(cost))
    books = {y: {"net": float(v), "st": 0.0, "lt": 0.0, "dispositions": 1}
             for y, v in nets.items() if y <= year and v}
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            led = T._carryover_ledger([], info, args, "canada", books, {}, dict(claimed),
                                      [], [], {}, [])[4]
    finally:
        if heard is not None:
            heard.append(" ".join(err.getvalue().split()))
    return {**led, "project_year": year}


def _asked(led):
    return bool(CB.cant_tell(led) or CB.split_cant_tell(led))


def _back(led, year):
    r = _row(led, year)
    return round(r["carried_back"], 2), round(r["carryforward_balance"], 2)


class TestTheBalanceOfAnOlderLock(unittest.TestCase):
    """TJ-6610: the opening is the last lock's, and a year since has none."""
    def _gap(self, *a, **kw):
        return (CB.opening_gap(_read(*a, **kw)) or {}).get("years")

    @rule(R.CA_CARRY_03)
    def test_the_year_to_close_is_named(self):
        """2022 carried 300 out and 2023's return applied it all: 2024 opens on 0, not 300."""
        led = _read(2024, {2023: 300, 2024: 50}, {2023: 300}, {2022: _lock(300.0)},
                    was={2022: -300})
        self.assertEqual(CB.opening_gap(led), {
            "lock": 2022, "balance": 300.0, "years": {"2023": {"applied": 300.0}}})
        said = CB.opening_gap_text(led)
        self.assertTrue(said.startswith(
            "the year opens on 2022's lock, 300.00: close 2023 first. 2023 has no "
            "close-year lock, and its return can have applied up to 300.00 of that."), said)
        self.assertIn("[estimate] other_losses", said)

    @rule(R.CA_CARRY_03)
    def test_what_each_year_between_can_have_done(self):
        gain, loss = {2023: 70, 2024: 10}, {2023: -40, 2024: 10}
        lock = {2022: _lock(50.0)}
        for name, want, args in (
                ("a claim, its rows not here", {"2023": {"applied": 30.0}},
                 ({2024: 10}, {2023: 30}, lock)),
                ("a gain with no claim typed", {"2023": {"applied": 50.0}}, (gain, {}, lock)),
                ("a claim over the balance", {"2023": {"applied": 50.0}},
                 (gain, {2023: 70}, lock)),
                ("a loss of its own", {"2023": {"lost": 40.0}}, (loss, {}, lock)),
                ("nothing carried out, a loss since", {"2023": {"lost": 40.0}},
                 (loss, {}, {2022: _lock(0.0)})),
                ("nothing carried out, a gain", None, (gain, {}, {2022: _lock(0.0)})),
                ("a claim of 0: its return applied none", None, (gain, {2023: 0}, lock)),
                ("nothing of it here", None, ({2024: 10}, {}, lock)),
                ("closed", None, (gain, {2023: 50}, {**lock, 2023: _lock(0.0, 50.0)}))):
            with self.subTest(name):
                self.assertEqual(self._gap(2024, *args, was={2022: -50}), want)

    @rule(R.CA_CARRY_03)
    def test_two_years_and_a_loss_between(self):
        """0 carried out of 2021; 2022 lost 40 and 2023 gained 30: both can have moved it."""
        led = _read(2024, {2022: -40, 2023: 30, 2024: 50}, {}, {2021: _lock(0.0)})
        self.assertEqual(CB.opening_gap(led)["years"],
                         {"2022": {"lost": 40.0}, "2023": {"applied": 30.0}})
        self.assertIn("close 2022 and 2023 first, the oldest first", CB.opening_gap_text(led))

    @rule(R.CA_CARRY_03)
    def test_a_balance_typed_is_the_person_s(self):
        """2023 closed on 50; 2024 gained 70 and its return applied 40; 2025 loses 40, its T1A
        carries 30 back: 10 is carried in, 20 forward."""
        nets, lock = {2024: 70, 2025: -40}, {2023: _lock(50.0)}
        self.assertEqual(self._gap(2025, nets, {2024: 70}, lock, was={2023: -50}),
                         {"2024": {"applied": 50.0}})
        led = _read(2025, nets, {2024: 70}, lock, "2025 = 30, earlier = { 2024 = 40 }", 10.0,
                    was={2023: -50})
        self.assertIsNone(CB.opening_gap(led))
        self.assertFalse(_asked(led))
        self.assertEqual(_back(led, 2025), (30.0, 20.0))

    @rule(R.CA_CARRY_03)
    def test_years_that_leave_the_balance_as_it_was_do_not_stop(self):
        """2022 closed on a gain of 30, applied 0; 2023 lost 30, its T1A carried it all to
        2022; 2024 gains 50: 0 in, 0 out. The balance stands, and it is said with the entry
        that settles it. A claim of 20 leaves 10 of the loss: that stops."""
        nets, lock, was = {2023: -30, 2024: 50}, {2022: _lock(0.0)}, {2022: 30}
        led = _read(2024, nets, {2022: 30}, lock, was=was)
        self.assertIsNone(CB.opening_gap(led))
        self.assertEqual(led["opening_since"], {
            "lock": 2022, "balance": 0.0, "years": {"2023": {"lost": 30.0}}, "whole": [2023],
            "unseen": []})
        note = CB.opening_note(led, 2022, 2024)
        self.assertIn("2023 has no close-year lock, and by the sales and [carryover] claimed here "
                      "leaves the balance of 2022's lock, 0.00, as it was (2023 lost 30.00)", note)
        self.assertIn("`2023 = 30.00` in [carryover] carried_back here settles 2023", note)
        told = _read(2024, nets, {2022: 30}, lock, "2023 = 30", was=was)
        self.assertEqual(CB.opening_note(told, 2022, 2024), "")
        self.assertEqual(self._gap(2024, nets, {2022: 20}, lock, was=was), {"2023": {"lost": 30.0}})
        # 2022 closed on 0; 2023 lost 40 and 2024's return applied it, or 2024 lost it and its
        # T1A carried it to 2023: 0 goes into 2025 either way. A claim not typed stops.
        for y23, y24, claimed in ((-40, 90, {2024: 40}), (90, -40, {2023: 40})):
            nets = {2023: y23, 2024: y24, 2025: 50}
            led = _read(2025, nets, claimed, lock, was=was)
            self.assertIsNone(CB.opening_gap(led))
            self.assertIn("2022's lock, 0.00, as it was", CB.opening_note(led, 2022, 2025))
            self.assertTrue(self._gap(2025, nets, {}, lock, was=was))
        # The claims leave nothing for 2024's gain, so it needs none typed.
        self.assertIsNone(self._gap(2025, {2023: -30, 2024: 40, 2025: 50}, {2022: 30}, lock, was=was))

    @rule(R.CA_CARRY_03)
    def test_the_stop_names_the_entries_that_settle_it(self):
        """2021 closed with 100 to carry and a gain of 30 it applied nothing to; 2022 lost 30,
        all carried back to 2021; 2023 gained 40 and applied none: 100 is still what 2024
        opens on, and the two entries the stop writes say so."""
        nets, lock, was = {2022: -30, 2023: 40, 2024: 50}, {2021: _lock(100.0)}, {2021: 30}
        text = CB.opening_gap_text(_read(2024, nets, {2021: 30}, lock, was=was))
        for part in ("close 2022 and 2023 first",
                     "If 2023's return applied none of it, `2023 = 0` in [carryover] claimed here",
                     "If 2022's T1A carried its whole loss back, `2022 = 30.00` in [carryover] "
                     "carried_back here",
                     "under each earlier year all that was applied to it by then, with what that "
                     "year's T1A carried back"):
            self.assertIn(part, text)
        led = _read(2024, nets, {2021: 30, 2023: 0}, lock, "2022 = 30", was=was)
        self.assertIsNone(CB.opening_gap(led))
        # A claim typed is no 0 to offer, and a loss the claims can't hold no whole one.
        text = CB.opening_gap_text(_read(2024, nets, {2021: 20, 2023: 40}, lock, was=was))
        self.assertIn("close 2022 and 2023 first", text)
        self.assertNotIn("settles", text)

    @rule(R.CA_CARRY_03)
    def test_a_loss_the_claims_can_hold_has_its_entry_named(self):
        """2020 lost 80. 2022 closed with 60 to carry and its own 20 applied; 2023 lost 20, all
        carried back to 2021, whose claim of 20 these books read as its own return's; 2024 loses
        40: 60 is still what it opens on. The entry is named where the claims have room for it."""
        nets, was = {2020: -80, 2021: 20, 2023: -20, 2024: -40}, {2022: 20}
        locks = {2022: _lock(60.0, applied=20.0)}
        claimed = {2021: 20, 2022: 20}
        led = _read(2024, nets, claimed, locks, was=was)
        self.assertEqual(CB.opening_gap(led)["whole"], [2023])
        text = CB.opening_gap_text(led)
        self.assertIn("If 2023's T1A carried its whole loss back, `2023 = 20.00` in [carryover] "
                      "carried_back here settles 2023. Else run", text)
        # Closed without this, 2023 locks its loss forward as well.
        self.assertIn("Where its T1A carried a loss back, its [carryover] carried_back needs "
                      "`2023 = AMOUNT, earlier = { YEAR = AMOUNT }` too", text)
        led = _read(2024, nets, claimed, locks, "2023 = 20", was=was)
        self.assertIsNone(CB.opening_gap(led))
        self.assertEqual(_back(led, 2024)[0], 0.0)
        # 2022's claim is its own return's, as its lock says: no room with 2021's gone.
        for claim, said in (({2021: 15, 2022: 20}, ""), ({2022: 20}, ""),
                            (claimed, "earlier = { 2021 = 10 }")):
            led = _read(2024, nets, claim, locks, said, was=was)
            self.assertNotIn("whole", CB.opening_gap(led), claim)
        # A year that gained has no T1A to speak of.
        self.assertNotIn("carried a loss back", CB.opening_gap_text(
            _read(2024, {2023: 50, 2024: 40}, {}, locks, was=was)))

    @rule(R.CA_CARRY_03, R.CA_CARRY_04)
    def test_the_words_say_the_forms_show_half(self):
        half = "line 25300, the T1A and the notice of assessment show half of it"
        self.assertIn(half, CB.opening_gap_text(_read(
            2024, {2023: 100, 2024: 50}, {}, {2022: _lock(300.0)}, was={2022: -300})))
        whole = CB.whole_text(_read(2023, {2021: -100, 2022: 100, 2023: -100}, {2022: 100}, {}))
        self.assertIn(half, whole)
        # (without it, 60 back and 40 forward were locked where 100 goes forward)
        self.assertIn("set [estimate] other_losses to the balance carried into 2023", whole)
        self.assertIn("twice what the T1A shows", CB.cant_tell_text(_read(
            2024, {2024: -100}, {2022: 100}, {2022: _lock(0.0)}, was={2022: 100})))

    @rule(R.CA_CARRY_03)
    def test_a_few_cents_do_not_stop(self):
        for net in (0.01, -0.01, 0.05, -0.05):
            led = _read(2024, {2023: net, 2024: 50}, {}, {2022: _lock(300.0)}, was={2022: -300})
            self.assertIsNone(CB.opening_gap(led), net)
            self.assertEqual(CB.opening_note(led, 2022, 2024), "", net)
        self.assertEqual(self._gap(2024, {2023: 0.4, 2024: 50}, {}, {2022: _lock(300.0)},
                                   was={2022: -300}), {"2023": {"applied": 0.4}})

    @rule(R.CA_CARRY_03)
    def test_a_year_answered_for_is_not_said_again(self):
        """The note names the years these books hold no result of, and a sale of unknown cost."""
        lock, was = {2022: _lock(300.0)}, {2022: -300}
        for name, want, args, kw in (
                ("a claim of 0", [], ({2023: 300, 2024: 50}, {2023: 0}, lock), {}),
                ("0 carried out, a gain since", [], ({2023: 30, 2024: 50}, {}, {2022: _lock(0.0)}), {}),
                ("nothing here", [2023], ({2024: 50}, {}, lock), {}),
                ("a sale of unknown cost", [2023], ({2024: 50}, {}, lock), {"cost": [2023]}),
                ("the same beside a gain, 0 carried out", [2023],
                 ({2023: 30, 2024: 50}, {}, {2022: _lock(0.0)}), {"cost": [2023]})):
            with self.subTest(name):
                led = _read(2024, *args, was=was, **kw)
                self.assertEqual(led["opening_since"]["unseen"], want)
                note = CB.opening_note(led, 2022, 2024)
                self.assertEqual("2023 has none, and what it used or added" in note, bool(want))
                self.assertEqual("(2023: a sale with an unknown cost)" in note, bool(kw))

    @rule(R.CA_CARRY_03, R.CA_CARRY_04)
    def test_an_entry_the_opening_rests_on_is_not_called_removable(self):
        """2020 closed on a gain of 30; 2021 lost 30, all carried back; 2024 gains 50. The
        entry was said to be removable, and removing it stopped the close."""
        kw = dict(nets={2021: -30, 2024: 50}, claimed={2020: 30}, was={2020: 30})
        heard = []
        led = _read(2024, locks={2020: _lock(0.0)}, said="2021 = 30", heard=heard, **kw)
        self.assertNotIn("removed", heard[0])
        self.assertNotIn("years", led["opening_since"])
        # Where a balance is typed nothing rests on it, and it is.
        _read(2024, locks={2020: _lock(0.0)}, said="2021 = 30", typed=0.0, heard=heard, **kw)
        self.assertIn("entry for 2021 is no longer needed", heard[1])

    @rule(R.CA_CARRY_03)
    def test_an_entry_no_claim_can_hold_settles_nothing(self):
        # No year before 2023 had a gain here: a T1A of 50 went to none, and
        # the close went on with the 50 in no balance and nothing said. With
        # a claim it can have gone to, the entry is the person's answer.
        nets, locks = {2022: -300, 2023: -50, 2024: 50}, {2022: _lock(300.0)}
        for said in ("", "2023 = 50.0"):
            led = _read(2024, nets, {}, locks, said)
            self.assertEqual(led["opening_gap"]["years"], {"2023": {"lost": 50.0}}, said)
        nets = {2021: 400, 2022: -300, 2023: -50, 2024: 50}
        led = _read(2024, nets, {2021: 50.0}, locks, "2023 = 50.0")
        self.assertNotIn("opening_gap", led)

    @rule(R.CA_CARRY_03)
    def test_an_answer_a_close_recorded_settles_it(self):
        """2023 lost 30 and carried it all back to 2022; the year's own close recorded that,
        and the line has gone from taxjson.toml since."""
        lock = {2022: _lock(0.0), 2024: {**_lock(50.0), "carry_back_stated": {"2023": 30.0}}}
        led = _read(2024, {2023: -30, 2024: -50}, {2022: 30}, lock, was={2022: 30})
        self.assertIsNone(CB.opening_gap(led))
        self.assertNotIn("years", led["opening_since"])

    @rule(R.CA_CARRY_03, R.CA_CARRY_04)
    def test_a_year_already_closed_on_that_balance_does_not_stop(self):
        """2020 closed on a gain of 150; 2021 lost 60, which 2022's return applied; 2023 lost
        150, all carried back to 2020; 2024 loses 40. Its lock says who met the claims, so
        the answers are not asked for again, and the fold reads 2021's 60 as 2024's."""
        kw = dict(nets={2021: -60, 2022: 60, 2023: -150, 2024: -40},
                  claimed={2020: 150, 2022: 60}, was={2020: 150})
        said = "2021 = 0, 2023 = 150"
        from_2020 = {"opening_source": "../2020/filed/2020.json (the 2020 close-year record)"}
        mine = {**_lock(40.0, met={"2022": {"claimed": 60.0, "earlier": 60.0}}), **from_2020,
                "carry_back_stated": {"2021": 0.0, "2023": 150.0}}
        for line in (said, ""):
            led = _read(2024, locks={2020: _lock(0.0), 2024: mine}, said=line, **kw)
            self.assertIsNone(CB.opening_gap(led), line)
            self.assertEqual(CB.opening_note(led, 2020, 2024), "", line)
        # Not with no record of who met the claims (a lock of v5.1.0 or older), nor where the
        # year had opened on another balance.
        sales = dict(kw, nets={**kw["nets"], 2023: -90}, claimed={2020: 90, 2022: 60})
        for other in ({**_lock(40.0), **from_2020}, {**mine, "opening": 25.0}):
            led = _read(2024, locks={2020: _lock(0.0), 2024: other}, said="2021 = 0, 2023 = 50",
                        **sales)
            self.assertEqual(CB.opening_gap(led)["lock"], 2020)
        # Nor where an entry says another amount than that lock has: 2022 closed with 2021's
        # 10 to 2019 as the answer, and the entry now says 0, so 2021's 40 are left.
        was = {**_lock(0.0, met={"2019": {"claimed": 30.0, "earlier": 20.0, "2021": 10.0}}),
               "opening_source": "../2018/filed/2018.json (the 2018 close-year record)"}
        kw = dict(nets={2021: -40, 2022: 50}, claimed={2019: 30},
                  locks={2018: _lock(0.0), 2022: was}, was={2018: 50})
        self.assertIsNone(CB.opening_gap(_read(2022, said="2021 = 10", **kw)))
        self.assertIn("2021", CB.opening_gap(_read(2022, said="2021 = 0", **kw))["years"])

    def test_a_damaged_ledger_document_is_refused(self):
        for v in ("x", {"unseen": 2023}, {"unseen": ["2023"]}, {"unseen": [], "years": {}}):
            with self.subTest(since=v), self.assertRaises(ValueError):
                CB.opening_note({"opening_since": v}, 2022, 2024)
        for v in ("x", {"2023": []}, {"2023": "2022"}):
            with self.subTest(empty=v), self.assertRaises(ValueError):
                CB.read_empty({"years_read_empty": v})
        for v in ("x", {}, {"lock": 2022, "balance": 1.0, "years": {}},
                  {"lock": 2022, "balance": 1.0, "years": {"2023": {"used": 1.0}}},
                  {"lock": 2022, "balance": 1.0, "years": {"2023": {"lost": 1.0}}, "whole": [2021]}):
            with self.subTest(v=v), self.assertRaises(ValueError):
                CB.opening_gap({"opening_gap": v})


class TestALossYearTheseBooksDoNotHold(unittest.TestCase):
    """TJ-6611: 2022 closed on a gain of 100, applied 0; 2023 lost 100 and its T1A carried
    it back to 2022, with no row and no lock of 2023 here; 2024 loses 100."""
    LOCKS = {2022: _lock(0.0)}

    def _led(self, said="", claim=100, loss=-100, older=0, **kw):
        return _read(2024, {2022: older, 2024: loss}, {2022: claim}, kw.pop("locks", self.LOCKS), said,
                     was={2022: 100}, **kw)

    @rule(R.CA_CARRY_04)
    def test_it_is_asked_and_each_line_settles_it(self):
        led = self._led()
        ct = CB.cant_tell(led)
        self.assertEqual((ct["years"], ct["absent"], ct["books"]),
                         ([2023], [2023], {"2023": 100.0}))
        text = CB.cant_tell_text(led)
        self.assertIn("These books hold no sale and no lock of 2023", text)
        lines = re.findall(r"`carried_back = \{ (.*?) \}`", text)
        self.assertEqual(lines, ["2023 = 100.00", "2023 = 0"])
        for line, want in (*zip(lines, ((0.0, 100.0), (100.0, 0.0))),
                           ("2023 = 70", (30.0, 70.0))):
            told = self._led(line)
            self.assertFalse(_asked(told), line)
            self.assertEqual(_back(told, 2024), want, line)

    @rule(R.CA_CARRY_04)
    def test_what_is_not_asked(self):
        """What 2022's return applied, 2023's lock or a later record settles it."""
        met = {"2022": {"claimed": 100.0, "earlier": 0.0, "2023": 100.0}}
        for name, want, kw in (
                ("the return applied it all", (0.0, 100.0),
                 dict(locks={2022: _lock(0.0, 100.0)})),
                ("2023's lock met it", (0.0, 100.0),
                 dict(locks={**self.LOCKS, 2023: _lock(0.0, back={2022: 100.0}, met=met)})),
                ("2023's lock carried nothing back", (100.0, 0.0),
                 dict(locks={**self.LOCKS, 2023: _lock(0.0)})),
                ("2022's sales are here, and none of 2023", (100.0, 0.0), dict(older=100)),
                ("no claim", (0.0, 100.0), dict(claim=0))):
            with self.subTest(name):
                led = self._led(**kw)
                self.assertFalse(_asked(led), CB.cant_tell_text(led))
                self.assertEqual(_back(led, 2024), want)

    @rule(R.CA_CARRY_04)
    def test_a_year_the_books_show_no_loss_in_is_said_not_asked(self):
        """2023 has a purchase here and no sale, or lies between two years with sales: the
        books say it had no loss, so 2024's meets the claim, as it did; an export can be
        missing, so it is said, and each answer settles it."""
        for kw in ({"rows_in": [2023]}, {"older": 100}):
            with self.subTest(**kw):
                led = self._led(**kw)
                self.assertFalse(_asked(led))
                self.assertEqual(_back(led, 2024), (100.0, 0.0))
                self.assertEqual(led["years_read_empty"], {"2023": [2022]})
                self.assertIn("If its T1A carried a loss back there, add `2023 = AMOUNT` to "
                              "[carryover] carried_back (a 100% amount, twice the T1A's; 0 if it "
                              "sent none)", CB.empty_text(led))
                self.assertEqual(len(CB.empty_act(led)), 1)
                for line, want in (("2023 = 0", (100.0, 0.0)), ("2023 = 100", (0.0, 100.0))):
                    heard = []
                    told = self._led(line, heard=heard, **kw)
                    self.assertNotIn("years_read_empty", told)
                    self.assertEqual(CB.empty_text(told), "")
                    self.assertEqual(_back(told, 2024), want)
                    self.assertNotIn("removed", heard[0])
        self.assertEqual(CB.cant_tell(self._led(rows_in=[2022]))["absent"], [2023])
        for kw in (dict(loss=100), dict(claim=0), dict(cost=[2023]),
                   dict(locks={**self.LOCKS, 2023: _lock(0.0)})):
            self.assertNotIn("years_read_empty", self._led(older=100, **kw), kw)

    @rule(R.CA_CARRY_04)
    def test_two_years_with_nothing_here(self):
        """2021 closed; 2022 and 2023 are on no file: both are named, and an answer for
        one leaves the other's question."""
        kw = dict(nets={2024: -100}, claimed={2021: 100}, locks={2021: _lock(0.0)},
                  was={2021: 100})
        self.assertEqual(CB.cant_tell(_read(2024, **kw))["absent"], [2022, 2023])
        self.assertEqual(CB.cant_tell(_read(2024, said="2022 = 40", **kw))["absent"], [2023])
        led = _read(2024, said="2022 = 40, 2023 = 0", **kw)
        self.assertFalse(_asked(led))
        self.assertEqual(_back(led, 2024), (60.0, 40.0))
        # A claim of 0 typed for one of them gives it a row: it is still named once.
        led = _read(2024, **{**kw, "claimed": {2021: 100, 2022: 0, 2023: 0}})
        self.assertEqual(CB.cant_tell(led)["years"], [2022, 2023])

    @rule(R.CA_CARRY_04)
    def test_a_year_with_a_loss_here_beside_one_with_nothing(self):
        """2019 closed; 2020 is on no file; 2021 and 2022 lost 30 each. The 30 claimed is
        offered once, and every line offered is taken."""
        def led(said=""):
            return _read(2022, {2021: -30, 2022: -30}, {2019: 30}, {2019: _lock(0.0)}, said,
                         was={2019: 50})
        lines = re.findall(r"`carried_back = \{ (.*?) \}`", CB.cant_tell_text(led()))
        self.assertEqual(lines, ["2020 = 0, 2021 = 30.00", "2020 = 0, 2021 = 0"])
        for line, back in (*zip(lines, (0.0, 30.0)), ("2020 = 30, 2021 = 0", 0.0)):
            self.assertFalse(_asked(led(line)), line)
            self.assertEqual(_row(led(line), 2022)["carried_back"], back, line)


class TestWhatALockKeepsOfSuchAYear(unittest.TestCase):
    """TJ-6611: 2022 closed on a gain of 100 that applied nothing, 2024 closed with its own
    T1A to it, and nothing of 2023 is here. The locks bound what 2023's can have carried."""
    @staticmethod
    def _back_60(**met):
        return {2022: _lock(0.0), 2024: _lock(0.0, back={2022: 60.0}, met={
            "2022": {"claimed": 100.0, "earlier": 0.0, "2024": 60.0, **met}})}

    def _2025(self, said="", locks=None, **kw):
        return _read(2025, {2025: -50}, {2022: 100}, locks or self._back_60(), said,
                     was={2022: 100, 2024: -60}, **kw)

    @staticmethod
    def _own_lock(led, closing, back=None):
        """The lock its close writes of `led`."""
        return _lock(closing, back=back, met=led["claims_met"])

    @rule(R.CA_CARRY_04)
    def test_a_claim_a_close_settled_is_not_asked_about(self):
        """2024's project had 2023's purchases, so nothing was asked; 2025's has none of them.
        100 less 2024's 60 is 40: 2025's 50 carries 40 back, 10 forward."""
        led = _read(2024, {2024: -60}, {2022: 100}, {2022: _lock(0.0)}, was={2022: 100},
                    rows_in=[2023])
        self.assertEqual(_back(led, 2024), (60.0, 0.0))
        led = self._2025(locks={2022: _lock(0.0), 2024: self._own_lock(led, 0.0, {2022: 60.0})})
        self.assertFalse(_asked(led), CB.cant_tell_text(led))
        self.assertEqual(_back(led, 2025), (40.0, 10.0))

    @rule(R.CA_CARRY_04)
    def test_the_amount_is_what_the_later_locks_leave(self):
        """2024's answer left 40 to a year it does not know: 40 is offered, and no more taken."""
        locks = self._back_60(open=40.0)
        led = self._2025(locks=locks)
        self.assertEqual(CB.cant_tell(led)["books"], {"2023": 40.0})
        lines = re.findall(r"`carried_back = \{ (.*?) \}`", CB.cant_tell_text(led))
        self.assertEqual(lines, ["2023 = 40.00", "2023 = 0"])
        for line, want in (*zip(lines, ((0.0, 50.0), (40.0, 10.0))), ("2023 = 15", (25.0, 25.0))):
            told = self._2025(line, locks)
            self.assertFalse(_asked(told), line)
            self.assertEqual(_back(told, 2025), want, line)
        for line in ("2023 = 100", "2023 = { 2022 = 100 }"):
            for kept in (locks, self._back_60()):
                heard = []
                with self.assertRaises(SystemExit):
                    self._2025(line, kept, heard=heard)
                self.assertIn("2024's close-year lock carried back 60.00 to the same [carryover] "
                              "claimed amounts, which leaves 40.00 for 2023: correct that entry "
                              "in taxjson.toml, or, if it is right, close 2024 again", heard[0])

    @rule(R.CA_CARRY_04)
    def test_beside_a_balance_typed_the_answer_stands(self):
        """The person gave both figures, and the balance does not rest on 2024's lock."""
        led = self._2025("2023 = 100", typed=60)
        self.assertEqual((_row(led, 2023)["carried_back"], _back(led, 2025)),
                         (100.0, (0.0, 50.0)))

    @rule(R.CA_CARRY_04)
    def test_any_change_of_an_answer_voids_the_year_s_own_record(self):
        """2021 closed; 2022's 100 all went there; 2023 gained 40; 2024 lost 20, for 2023. Each
        slip left a record of 2023's claim as its own return's, which names no T1A of 2022: the
        right answer is another than the one that lock keeps, and is read anew. The same answer,
        in either form, keeps the record."""
        kw = dict(nets={2022: -100, 2023: 40, 2024: -20}, claimed={2021: 100, 2023: 20},
                  was={2021: 150})
        own = {"2023": {"claimed": 20.0, "earlier": 20.0}}
        slips = [{"carry_back_stated": {"2022": v}} for v in (25.0, 0.0, 99.99)] + [
            {"carry_back_stated": {"2022": 25.0}, "carry_back_stated_to": {"2022": {"2021": 25.0}}},
            {"carry_back_stated": {"2022": 100.0}, "carry_back_stated_to": {"2022": {"2020": 100.0}}},
            {}]
        for slip in slips:
            locks = {2021: _lock(0.0), 2024: {**_lock(20.0, met=own), **slip}}
            for said in ("2022 = 100", "2022 = { 2021 = 100 }"):
                if said == "2022 = 100" and slip.get("carry_back_stated_to", {}).get(
                        "2022", {}).get("2020"):
                    continue        # (a total leaves the years that lock was told)
                led = _read(2024, locks=locks, said=said, **kw)
                self.assertEqual(_back(led, 2024), (20.0, 0.0), (slip, said))
                self.assertNotIn("carry_back_kept", led)
        kept = {"2021": {"claimed": 100.0, "earlier": 0.0, "2022": 100.0},
                "2023": {"claimed": 20.0, "earlier": 0.0, "2024": 20.0}}
        for to in ({}, {"carry_back_stated_to": {"2022": {"2021": 100.0}}}):
            locks = {2021: _lock(0.0), 2024: {**_lock(0.0, back={2023: 20.0}, met=kept),
                                              "carry_back_stated": {"2022": 100.0}, **to}}
            for said in ("2022 = 100", "2022 = { 2021 = 100 }", ""):
                led = _read(2024, locks=locks, said=said, **kw)
                self.assertEqual(_back(led, 2024), (20.0, 0.0), (to, said))
                self.assertEqual(led["carry_back_kept"], {"2022": {"2021": 100.0} if to else 100.0})

    @rule(R.CA_CARRY_04)
    def test_an_answer_changed_after_the_close(self):
        """2025 closed on 40 for 2023, then 0: 40 back and 10 forward, whatever its lock has."""
        locks = self._back_60(open=40.0)
        locks[2025] = self._own_lock(self._2025("2023 = 40", locks), 50.0)
        self.assertEqual(_back(self._2025("2023 = 0", locks), 2025), (40.0, 10.0))
        self.assertEqual(_back(self._2025("2023 = 40", locks), 2025), (0.0, 50.0))
        self.assertEqual(_back(self._2025("", locks), 2025), (0.0, 50.0))

    def _2024(self, said="", locks=None):
        """60 carried in, a loss of 160: its T1A sends nothing to the 40 claimed under 2022."""
        return _read(2024, {2024: -160}, {2022: 40}, locks or {2022: _lock(60.0)}, said,
                     was={2022: 40})

    @rule(R.CA_CARRY_04)
    def test_the_year_s_own_answer_stays_in_its_lock(self):
        """Closed on 0 back, 220 forward; the line removed, it closes the same. 2025 asks who
        met the 40, for 2024's answer does not say."""
        for own, want in ((0, (0.0, 220.0)), (15, (15.0, 205.0))):
            with self.subTest(own):
                led = self._2024(f"2024 = {own}, earlier = {{ 2022 = 0 }}")
                self.assertEqual(_back(led, 2024), want)
                self.assertEqual(led["claims_met"]["2022"]["open"], 40.0 - own)
                locks = {2022: _lock(60.0), 2024: self._own_lock(
                    led, want[1], {2022: float(own)} if own else None)}
                for said in ("", f"2024 = {own}, earlier = {{ 2022 = 0 }}"):
                    again = self._2024(said, locks)
                    self.assertFalse(_asked(again), CB.cant_tell_text(again))
                    self.assertEqual(_back(again, 2024), want)
                    self.assertEqual(again["claims_met"], led["claims_met"])
                kw = dict(nets={2025: -50}, claimed={2022: 40}, locks=locks,
                          was={2022: 40, 2024: -160})
                self.assertTrue(_asked(_read(2025, **kw)))
                told = _read(2025, rows_in=[2023], **kw)      # (no sale in 2023: it is said)
                self.assertFalse(_asked(told))
                self.assertEqual(told["years_read_empty"], {"2023": [2022]})
                kw["nets"] = {2023: -90, 2025: -50}
                self.assertTrue(_asked(_read(2025, **kw)))

    @rule(R.CA_CARRY_04)
    def test_the_years_the_answer_names_stay_too(self):
        """2024's 30 went to 2022, not to the older 2021 that is open as well."""
        kw = dict(nets={2024: -30}, claimed={2021: 75, 2022: 45},
                  was={2021: 75, 2022: 100})
        locks = {2021: _lock(0.0), 2022: _lock(0.0)}
        led = _read(2024, locks=locks, said="2024 = { 2022 = 30 }", **kw)
        self.assertEqual(led["claims_met"]["2021"]["open"], 75.0)
        locks[2024] = self._own_lock(led, 0.0, {2022: 30.0})
        again = _read(2024, locks=locks, **kw)
        self.assertFalse(_asked(again), again)
        self.assertEqual(_row(again, 2024)["carried_back_to"], {"2022": 30.0})

    @rule(R.CA_CARRY_04)
    def test_the_same_lines_closed_again_are_taken(self):
        """2023's record holds the split its lines gave; the same lines change nothing."""
        kw = dict(nets={2023: -40}, claimed={2019: 32, 2021: 100}, typed=8, was={2020: -40},
                  said="2021 = 0, 2022 = { 2019 = 32, 2021 = 60 }")
        locks = {2020: _lock(40.0)}
        led = _read(2023, locks=locks, **kw)
        locks[2023] = self._own_lock(led, 48.0 - _back(led, 2023)[0])
        self.assertEqual(_back(_read(2023, locks=locks, **kw), 2023), _back(led, 2023))

    def test_the_open_part_of_a_record_is_an_amount(self):
        met = {"2022": {"claimed": 40.0, "earlier": 0.0, "2024": 15.0, "open": 25.0}}
        self.assertEqual(CB.claims_met_read(met, 2024)[2022]["open"], 25.0)
        for bad in (-1, "x", True, float("nan")):
            with self.assertRaises(ValueError):
                CB.claims_met_read({"2022": {**met["2022"], "open": bad}}, 2024)
            with self.assertRaises(ValueError):
                CB.claims_met_read({"2022": {**met["2022"], "told": bad}}, 2024)

    @rule(R.CA_CARRY_04)
    def test_the_earlier_amount_a_close_was_given(self):
        """2021 closed on 0; 2022 lost 60 and 2023's gain of 60 applied none of it; 2024's 40
        all goes to 2023. `told` is the 0 typed for 2023. 2022's entry changed, it is used, and
        said; another typed, a claim below it or a lock of 2023 since comes first; a record
        without it is read as before."""
        rec = {"claimed": 40.0, "earlier": 0.0, "2024": 40.0}
        mine, whole = {**rec, "told": 0.0}, {"claimed": 40.0, "earlier": 40.0, "told": 40.0}
        for name, said, kept, claim, since, want, used in (
                ("kept", "2022 = 10", mine, 40, {}, (40.0, 60.0), {2023: 0.0}),
                ("none typed then", "2022 = 10", rec, 40, {}, (0.0, 100.0), {}),
                ("another typed", "2022 = 10, earlier = { 2023 = 20 }", mine, 40, {},
                 (20.0, 80.0), {}),
                ("above the claim", "2022 = 10", whole, 20, {}, (0.0, 100.0), {}),
                ("2023 closed since", "2022 = 10", mine, 40, {2023: _lock(40.0, 20.0)},
                 (20.0, 80.0), {})):
            with self.subTest(name):
                back = {2023: kept["2024"]} if "2024" in kept else None
                own = {**_lock(60.0 if back else 100.0, back=back, met={"2023": kept}),
                       "opening": 60.0}
                led = _read(2024, {2022: -60, 2023: 60, 2024: -40}, {2023: claim},
                            {2021: _lock(0.0), **since, 2024: own}, said, 60.0, {2021: 100})
                self.assertEqual(_back(led, 2024)[0], want[0])
                self.assertEqual(100 - _back(led, 2024)[0], want[1])
                self.assertEqual(CB.earlier_kept(led), used)
                self.assertEqual(bool(CB.earlier_kept_text(led)), bool(used))
                self.assertEqual(led["claims_met"]["2023"].get("told"),
                                 {"kept": 0.0, "another typed": 20.0}.get(name))
        # An entry that changes nothing takes none of the record, and the amount is said too.
        own = {**_lock(60.0, back={2023: 40.0}, met={"2023": mine}), "opening": 60.0}
        for said, used in (("2022 = 0", {2023: 0.0}), ("", {}),
                           ("2022 = 0, earlier = { 2023 = 0 }", {})):
            led = _read(2024, {2022: -60, 2023: 60, 2024: -40}, {2023: 40},
                        {2021: _lock(0.0), 2024: own}, said, 60.0, {2021: 100})
            self.assertEqual((_back(led, 2024)[0], CB.earlier_kept(led)), (40.0, used), said)

    def test_the_amount_from_the_lock_is_an_amount(self):
        for bad in ([], {"2023": "x"}, {"y": 1.0}, {"2023": None}):
            with self.assertRaises(ValueError):
                CB.earlier_kept({"earlier_from_lock": bad})


class TestAClaimReadWhole(unittest.TestCase):
    """TJ-6612: no lock; 2021 lost 100, 2022 gained 100 and its return applied 40, 2023
    lost 100 and its T1A carried 60 to 2022. The files are those of a return that applied
    the whole 100, so it is said, not asked."""
    NETS = {2021: -100, 2022: 100, 2023: -100}

    @rule(R.CA_CARRY_04)
    def test_it_is_said_with_the_entry(self):
        led = _read(2023, self.NETS, {2022: 100}, {})
        self.assertFalse(_asked(led))
        self.assertEqual(_back(led, 2023), (0.0, 100.0))
        self.assertEqual(led["claims_read_whole"], {
            "2022": {"claimed": 100.0, "applied": 100.0, "could": 100.0}})
        self.assertIn("`carried_back = { 2023 = AMOUNT, earlier = { 2022 = AMOUNT } }`",
                      CB.whole_text(led))
        told = _read(2023, self.NETS, {2022: 100}, {}, "2023 = 60, earlier = { 2022 = 40 }",
                     60.0)
        self.assertNotIn("claims_read_whole", told)
        self.assertEqual(_back(told, 2023), (60.0, 100.0))      # 60 in, 100 lost, 60 back

    @rule(R.CA_CARRY_04)
    def test_where_nothing_rests_on_it_nothing_is_said(self):
        for name, year, nets, claimed, locks in (
                ("a gain", 2023, {**self.NETS, 2023: 100}, {2022: 100}, {}),
                ("out of a T1A's reach", 2026, {**self.NETS, 2026: -100}, {2022: 100}, {}),
                ("the claimed year's lock", 2023, self.NETS, {2022: 100},
                 {2021: _lock(100.0), 2022: _lock(0.0, 100.0)}),
                ("no claim", 2023, self.NETS, {}, {})):
            with self.subTest(name):
                led = _read(year, nets, claimed, locks)
                self.assertNotIn("claims_read_whole", led)
                self.assertEqual(CB.whole_text(led), "")

    @rule(R.CA_CARRY_04)
    def test_a_table_typed_after_a_later_return(self):
        """`claimed` names 2025: 2023's amount is what stands after 2024 and 2025."""
        said = CB.typed_later_text({2023: 90.0, 2025: 10.0}, 2023, True, False)
        self.assertIn("claimed names 2025, after 2023", said)
        self.assertIn("under 2023", said)
        self.assertTrue(CB.typed_later_text({2022: 90.0, 2025: 10.0}, 2023, False, True))
        for claimed, applied, loss in (({2023: 90.0}, True, False),
                                       ({2023: 90.0, 2025: 0.0}, True, False),
                                       ({2023: 90.0, 2025: 10.0}, False, False),
                                       ({2019: 90.0, 2025: 10.0}, False, True)):
            self.assertEqual(CB.typed_later_text(claimed, 2023, applied, loss), "")


class TestRandomHistories(unittest.TestCase):
    """Years closed in turn, some never, against the law written out here: a return applies
    any part of the losses it has, a T1A carries any part of the year's loss to a gain of the
    3 years before. Questions are answered from the returns, a refused opening is typed."""
    def _history(self, r):
        years = range(2020 - r.randint(0, 2), 2025)
        net = {y: 10 * r.choice((-1, -1, 0, 1, 1)) * r.randint(1, 9) for y in years}
        pool, opening, used, back, closing = 0, {}, {}, {}, {}
        for y in years:
            opening[y] = pool
            most = min(pool, max(0, net[y]))
            used[y] = most if r.random() < 0.6 else 10 * r.randint(0, most // 10)
            left, back[y] = max(0, -net[y]), {}
            for c in range(max(y - 3, years[0]), y):
                room = max(0, net[c]) - used[c] - sum(b.get(c, 0) for b in back.values())
                took = 10 * r.randint(0, min(left, room) // 10) if r.random() < 0.5 else 0
                if took:
                    back[y][c], left = took, left - took
            pool += left - used[y]
            closing[y] = pool
        return net, opening, used, back, closing

    @rule(R.CA_CARRY_04, R.CA_CARRY_03)
    def test_no_figure_is_wrong_and_unsaid(self):
        seen = {"right": 0, "said": 0, "gap": 0, "asked": 0}
        for seed in range(400):
            r = random.Random(seed)
            net, opening, used, back, closing = self._history(r)
            years = list(net)
            skip, keep = r.choice(years[1:]), r.random() < 0.6
            locks, told, first = {}, {}, True
            for y in (y for y in years if y != skip):
                claimed = {c: used[c] + sum(back[k].get(c, 0) for k in years if k <= y)
                           for c in years if c <= y}
                claimed = {c: a for c, a in claimed.items() if a or (c == y and net[c] > 0)}
                nets = {k: v for k, v in net.items() if k <= y and (keep or k == y)}
                typed, line = opening[y] if first else None, ""
                for _turn in range(6):
                    led = _read(y, nets, claimed, locks, line, typed, was=net)
                    if CB.opening_gap(led):
                        seen["gap"] += 1
                        typed = opening[y]
                        continue
                    if not _asked(led):
                        break
                    seen["asked"] += 1
                    asks = CB.cant_tell(led) or CB.split_cant_tell(led)
                    claims = CB.asked_claims(led)
                    for k in {*asks["years"], *([y] if claims else [])}:
                        told[str(k)] = CB.entry_text(back[k])
                    if claims:
                        told["earlier"] = "{ " + ", ".join(
                            f"{c} = {used[int(c)]}" for c in sorted(claims)) + " }"
                    line = ", ".join(f"{k} = {v}" for k, v in told.items())
                last = max(locks, default=None)
                start = typed if typed is not None else locks[last]["closing"] if last else 0
                apply = min(start, max(0, net[y]), claimed.get(y, start))
                split = _row(led, y).get("carried_back_to", {}) if net[y] < 0 else {}
                got = (apply, {int(c): a for c, a in split.items() if a},
                       start - apply + max(0, -net[y]) - sum(split.values()))
                unsaid = not (CB.whole_text(led) or CB.empty_text(led) or typed is None and last
                              and last < y - 1 and CB.opening_note(led, last, y))
                right = got == (used[y], back[y], closing[y])
                seen["right" if right else "said"] += 1
                self.assertTrue(right or not unsaid, (seed, y, got, used[y], back[y],
                                                      closing[y], line))
                if not right:
                    break       # (the years after rest on it)
                locks[y] = {**_lock(closing[y], used[y], back[y], led.get("claims_met")),
                            "opening": start}
                first = False
        self.assertGreater(min(seen["gap"], seen["asked"]), 20, seen)
        self.assertGreater(seen["right"], 20 * seen["said"], seen)


class TestTheCommands(unittest.TestCase):
    def _ncl(self, d):
        return json.loads((d / "filed" / f"{d.name}.json").read_text()
                          )["carryforwards"]["net_capital_loss"]

    @rule(R.CA_CARRY_03, R.CA_CARRY_01)
    def test_a_year_between_with_no_lock(self):
        """2022 closed on 300; 2023 gained 300 and applied it; 2024 gains 50. The estimate
        gives no carry-forward, the close stops and writes nothing; 0 typed settles both.
        With nothing of 2023 here the balance is used, and both commands say so."""
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2022: ("ZZQA", 200.0)}, close=(2022,))
            both = {2023: ("ZZQB", 800.0), 2024: ("ZZQC", 550.0)}
            d = _one_year(top, 2024, both, 2022, "claimed = { 2023 = 300 }")
            est = _ok(_cli(d, "estimate"))
            self.assertIn("the carry-forward is unknown", est.stdout)
            self.assertIn("close 2023 first", " ".join(est.stderr.split()))
            self.assertIn("close 2023 first", _ok(_cli(d, "carryover")).stdout)
            shut = _cli(d, "close-year", "--yes")
            self.assertEqual(shut.returncode, 1)
            self.assertIn("Nothing was written", " ".join(shut.stderr.split()))
            self.assertFalse((d / "filed" / "2024.json").exists())
            d = _one_year(top, 2024, both, 2022, "claimed = { 2023 = 300 }", typed=0)
            _ok(_cli(d, "close-year", "--yes"))
            self.assertEqual((self._ncl(d)["applied"], self._ncl(d)["closing"]), (0.0, 0.0))

            d = _one_year(top, 2024, {2024: both[2024]}, 2022)
            said = "the net capital loss carried in is 2022's lock's: 2023 has none"
            self.assertIn(said, " ".join(_ok(_cli(d, "estimate")).stderr.split()))
            again = _ok(_cli(d, "close-year", "--yes", "--force"))
            self.assertIn(said, " ".join((again.stdout + again.stderr).split()))
            self.assertEqual((self._ncl(d)["applied"], self._ncl(d)["closing"]), (50.0, 250.0))

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_a_t1a_of_a_year_on_no_file(self):
        """2022 closed on a gain of 100; 2023 is on no file; 2024 loses 100. The close stops,
        each answer locks its figures, and the answer can change when it is closed again."""
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2022: ("ZZQA", 600.0)}, close=(2022,))
            sales, claim = {2024: ("ZZQC", 400.0)}, "claimed = { 2022 = 100 }\n"
            d = _one_year(top, 2024, sales, 2022, claim)
            self.assertIn("the carry-forward is unknown", _ok(_cli(d, "estimate")).stdout)
            self.assertEqual(_cli(d, "close-year", "--yes").returncode, 1)
            for said, want in (("100", (0.0, 100.0)), ("0", (100.0, 0.0)), ("100", (0.0, 100.0))):
                d = _one_year(top, 2024, sales, 2022,
                                 f"{claim}carried_back = {{ 2023 = {said} }}")
                _ok(_cli(d, "close-year", "--yes", "--force"))
                ncl = self._ncl(d)
                self.assertEqual((ncl.get("carried_back", 0.0), ncl["closing"]), want, said)

    @rule(R.CA_CARRY_03, R.CA_CARRY_01)
    def test_a_loss_all_carried_back_closes_as_it_did(self):
        """2022 closed on a gain of 30; 2023 lost 30, its T1A carried it back, nobody closed
        it; 2024 gains 50: 0 in, 0 applied, 0 out, with the reading said."""
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2022: ("ZZQA", 530.0)}, close=(2022,))
            sales = {2023: ("ZZQB", 470.0), 2024: ("ZZQC", 550.0)}
            d = _one_year(top, 2024, sales, 2022, "claimed = { 2022 = 30 }")
            shut = _ok(_cli(d, "close-year", "--yes"))
            self.assertIn("leaves the balance of 2022's lock, 0.00, as it was (2023 lost 30.00)",
                          " ".join((shut.stdout + shut.stderr).split()))
            self.assertEqual([self._ncl(d)[k] for k in ("opening", "applied", "closing")],
                             [0.0, 0.0, 0.0])

    @rule(R.CA_CARRY_03, R.CA_CARRY_04)
    def test_a_year_closed_on_its_answers_closes_again(self):
        """2020's gain closed. 2021's loss of 60 was applied by 2022's return and 2023's all
        carried back to 2020: nothing comes in. Closed on the answers, the year reads the same
        after it, closed again on the same lines or with them gone."""
        for year, gain, lost, last, claim, said, want in (
                (2024, 150, 150, {2024: ("ZZQE", 460.0)}, "2020 = 150, 2022 = 60",
                 "2021 = 0, 2023 = 150", (0.0, 0.0, 40.0)),
                (2025, 60, 60, {2024: ("ZZQE", 520.0), 2025: ("ZZQF", 460.0)},
                 "2020 = 60, 2022 = 60, 2024 = 20", "2021 = 0, 2023 = 60", (0.0, 20.0, 20.0))):
            with self.subTest(year=year), tempfile.TemporaryDirectory() as td:
                top = Path(td)
                _build_years(top, {}, {2020: ("ZZQA", 500.0 + gain)}, close=(2020,))
                sales = {2021: ("ZZQB", 440.0), 2022: ("ZZQC", 560.0),
                         2023: ("ZZQD", 500.0 - lost), **last}
                line = f"\ncarried_back = {{ {said} }}"
                for answers in (line, line, line, "", ""):
                    d = _one_year(top, year, sales, 2020, f"claimed = {{ {claim} }}{answers}")
                    _ok(_cli(d, "close-year", "--yes", "--force"))
                    ncl = self._ncl(d)
                    self.assertEqual((ncl["opening"], ncl.get("carried_back", 0.0), ncl["closing"]),
                                     want)
                    est = _ok(_cli(d, "estimate"))
                    self.assertNotIn("carry-forward is unknown", est.stdout)
                    self.assertNotIn("2020's lock", est.stderr)
                    self.assertNotIn("2020's lock", _ok(_cli(d, "carryover")).stdout)

    @rule(R.CA_CARRY_03)
    def test_a_close_taken_back_looks_at_the_years_between_anew(self):
        """2022 lost 300 and was closed; 2024 was closed with nothing of 2023 here. 2023's
        sales are added since: closed again the year keeps what it opened on, as it did; with
        that close taken back it stops and names 2023."""
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {2022: "2021 = 50"}, {2021: ("ZZQA", 550.0), 2022: ("ZZQB", 200.0)},
                         close=(2021, 2022), typed={2021: 50}, answers={2022: "2022 = 0"})
            last = {2024: ("ZZQD", 550.0)}
            d = _one_year(top, 2024, last, 2022, "claimed = { 2021 = 50 }")
            _ok(_cli(d, "close-year", "--yes"))
            self.assertIn("claims_met", self._ncl(d))
            d = _one_year(top, 2024, {2023: ("ZZQC", 800.0), **last}, 2022,
                          "claimed = { 2021 = 50, 2023 = 300 }")
            _ok(_cli(d, "close-year", "--yes", "--force"))
            self.assertEqual(self._ncl(d)["closing"], 250.0)
            _ok(_cli(d, "unclose-year"))
            shut = _cli(d, "close-year", "--yes")
            self.assertEqual(shut.returncode, 1)
            self.assertIn("close 2023 first", " ".join(shut.stderr.split()))

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_an_answer_corrected_after_the_close_reads_as_the_first(self):
        """2018's gain closed. 2020's 20 went to 2018 and 2022's 30 to 2019; 10 of 2022's were
        left, and 2023's return applied them; 2024's 40 carries 30 back to 2021. Closed first
        on 10 of 2022's to 2021, which leaves 2023's claim to 2024 and a record of it."""
        sales = {2018: ("ZZQA", 550.0), 2019: ("ZZQB", 530.0), 2020: ("ZZQC", 480.0),
                 2021: ("ZZQD", 530.0), 2022: ("ZZQE", 460.0), 2023: ("ZZQF", 510.0),
                 2024: ("ZZQG", 460.0)}
        claim = "claimed = { 2018 = 20, 2019 = 30, 2021 = 30, 2023 = 10 }\n"
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2018: sales[2018]}, close=(2018,))
            for said, want in (("2019 = 30, 2021 = 10", {"2021": 20.0, "2023": 10.0}),
                               ("2019 = 30", {"2021": 30.0}), ("2019 = 30", {"2021": 30.0})):
                d = _one_year(top, 2024, sales, 2018, f"{claim}carried_back = {{ 2020 = {{ 2018 = "
                              f"20 }}, 2022 = {{ {said} }}, 2023 = 0 }}")
                _ok(_cli(d, "close-year", "--yes", "--force"))
                self.assertEqual(self._ncl(d)["carried_back_to"], want)
                self.assertEqual(self._ncl(d)["closing"], 10.0)

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_an_answer_typed_wrong_and_put_right_reads_as_the_first(self):
        """2021's gain of 150 closed; 2022's 100 all went there; 2024's 20 goes to 2023, whose
        return applied nothing: 20 back and 0 forward. Closed on a wrong amount first or after
        the right one, or on 0, the right one gives the same, and so does its line gone."""
        sales = {2021: ("ZZQB", 650.0), 2022: ("ZZQC", 400.0), 2023: ("ZZQD", 540.0),
                 2024: ("ZZQE", 480.0)}
        right, by_year = "2022 = 100", "2022 = { 2021 = 100 }"
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2021: sales[2021]}, close=(2021,))
            met = {"2021": {"claimed": 100.0, "earlier": 0.0, "2022": 100.0},
                   "2023": {"claimed": 20.0, "earlier": 0.0, "2024": 20.0}}

            def close(said):
                line = f"\ncarried_back = {{ {said} }}" if said else ""
                d = _one_year(top, 2024, sales, 2021, f"claimed = {{ 2021 = 100, 2023 = 20 }}{line}")
                _ok(_cli(d, "close-year", "--yes", "--force"))
                return self._ncl(d)
            for said in ("2022 = 0", right, "2022 = 25", "2022 = 25", by_year, "2022 = { 2021 = 25 }",
                         right, right, ""):
                with self.subTest(said=said):
                    ncl = close(said)
                    if said not in (right, by_year, ""):
                        continue
                    self.assertEqual((ncl.get("carried_back_to"), ncl["closing"]),
                                     ({"2023": 20.0}, 0.0))
                    self.assertEqual(ncl["claims_met"], met)
                    self.assertEqual(ncl["carry_back_stated"], {"2022": 100.0})

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_a_slip_in_one_entry_keeps_what_an_older_loss_met(self):
        """2021's gain closed. 2022 lost 60, nothing carried back; 2023's return applied none of
        it to its 60; 2024's 40 all goes to 2023: 60 in, 40 back, 60 forward. That 2023's claim
        is no older loss's is typed once; a slip in 2022's entry, closed and put right, or an
        entry left out and typed again, gives the same, and the estimate says what it used."""
        sales = {2022: ("ZZQB", 440.0), 2023: ("ZZQC", 560.0), 2024: ("ZZQD", 460.0)}
        full, used = "2022 = 0, earlier = { 2023 = 0 }", "2024 was closed on `earlier = { 2023 = 0.00 }`"
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2021: ("ZZQA", 600.0)}, close=(2021,))
            for said, heard in ((full, False), ("2022 = 0", True), ("2022 = 10", True),
                                ("2022 = 0", True), ("2022 = 0", True), ("", False),
                                ("2022 = 10", True), (full, False)):
                with self.subTest(said=said):
                    line = f"\ncarried_back = {{ {said} }}" if said else ""
                    d = _one_year(top, 2024, sales, 2021, f"claimed = {{ 2023 = 40 }}{line}", 60)
                    self.assertEqual(used in " ".join(_ok(_cli(d, "estimate")).stderr.split()), heard)
                    shut = _ok(_cli(d, "close-year", "--yes", "--force"))
                    self.assertEqual(used in " ".join((shut.stdout + shut.stderr).split()), heard)
                    ncl = self._ncl(d)
                    self.assertEqual((ncl["opening"], ncl["carried_back"], ncl["closing"]),
                                     (60.0, 40.0, 60.0))
                    self.assertEqual(ncl["claims_met"], {
                        "2023": {"claimed": 40.0, "earlier": 0.0, "2024": 40.0, "told": 0.0}})

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_an_entry_typed_again_keeps_what_an_older_loss_met(self):
        """2019's gain closed, 2021 closed with 100 forward. 2022's 60 went to 2019; 2023's return
        applied the 100; 2024 loses 150 and sends nothing back: 150 forward, also where the
        entries are left out at one close and 2022's alone is typed at the next."""
        full = "2022 = 60, 2023 = 0, earlier = { 2023 = 100 }"
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2019: ("ZZQA", 650.0)}, close=(2019,))
            d = _one_year(top, 2021, {2021: ("ZZQB", 400.0)}, 2019, "claimed = { 2019 = 0 }")
            _ok(_cli(d, "close-year", "--yes"))
            for said in (full, "", "2022 = 60", "2022 = 60, 2023 = 0"):
                with self.subTest(said=said):
                    line = f"\ncarried_back = {{ {said} }}" if said else ""
                    d = _one_year(top, 2024, {2024: ("ZZQE", 350.0)}, 2021,
                                  f"claimed = {{ 2019 = 60, 2023 = 100 }}{line}", 0)
                    _ok(_cli(d, "close-year", "--yes", "--force"))
                    ncl = self._ncl(d)
                    self.assertEqual((ncl.get("carried_back", 0.0), ncl["closing"]), (0.0, 150.0))

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_the_lock_keeps_its_answers_at_every_close(self):
        """2020's gain of 150 closed; 2021's 60 was applied by 2022's return; 2023's 190 went to
        2020 (150) and 2022 (40). One of the two lines is removed and the year closed again,
        twice: who met 2022's claim stays 60 and 40, and both answers stay in the lock."""
        sales = {2021: ("ZZQB", 440.0), 2022: ("ZZQC", 600.0), 2023: ("ZZQD", 310.0),
                 2024: ("ZZQE", 460.0)}
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2020: ("ZZQA", 650.0)}, close=(2020,))
            for said in ("2021 = 0, 2023 = 190", "2021 = 0, 2023 = 190", "2023 = 190", "2023 = 190"):
                d = _one_year(top, 2024, sales, 2020, "claimed = { 2020 = 150, 2022 = 100 }\n"
                              f"carried_back = {{ {said} }}")
                _ok(_cli(d, "close-year", "--yes", "--force"))
                ncl = self._ncl(d)
                self.assertEqual(ncl["closing"], 40.0)
                self.assertEqual(ncl["claims_met"], {
                    "2022": {"claimed": 100.0, "earlier": 60.0, "2023": 40.0}}, said)
                self.assertEqual(ncl["carry_back_stated"], {"2021": 0.0, "2023": 190.0}, said)

    @rule(R.CA_CARRY_03, R.CA_CARRY_01)
    def test_the_close_the_stop_words_gives_the_right_balance(self):
        """2020 closed on 80; 2022 applied 20 of it; 2023's 20 all went to 2021. 2024 stops on
        2022's 60. 2023 closed as the stop says: 20 back and 60 forward, and 2024's 40 makes
        100. The entry named here gives the same."""
        sales = {2020: ("ZZQA", 420.0), 2021: ("ZZQB", 520.0), 2022: ("ZZQC", 520.0),
                 2023: ("ZZQD", 480.0), 2024: ("ZZQE", 460.0)}
        claim = "claimed = { 2021 = 20, 2022 = 20 }\n"

        def upto(year):
            return {y: s for y, s in sales.items() if y <= year}
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, upto(2020), close=(2020,))
            d = _one_year(top, 2022, upto(2022), 2020, "claimed = { 2021 = 0, 2022 = 20 }", typed=80)
            _ok(_cli(d, "close-year", "--yes"))
            d = _one_year(top, 2024, sales, 2022, claim)
            shut = _cli(d, "close-year", "--yes")
            self.assertEqual(shut.returncode, 1)
            self.assertIn("`2023 = 20.00` in [carryover] carried_back here settles 2023",
                          " ".join(shut.stderr.split()))
            d = _one_year(top, 2024, sales, 2022, claim + "carried_back = { 2023 = 20 }")
            _ok(_cli(d, "close-year", "--yes"))
            self.assertEqual((self._ncl(d)["opening"], self._ncl(d)["closing"]), (60.0, 100.0))
            (d / "filed" / "2024.json").unlink()
            d = _one_year(top, 2023, upto(2023), 2022, "claimed = { 2021 = 20, 2022 = 20, 2023 = 0 }\n"
                          "carried_back = { 2023 = 20, earlier = { 2021 = 0 } }")
            _ok(_cli(d, "close-year", "--yes"))
            self.assertEqual((self._ncl(d)["carried_back"], self._ncl(d)["closing"]), (20.0, 60.0))
            d = _one_year(top, 2024, sales, 2023, claim)
            _ok(_cli(d, "close-year", "--yes"))
            self.assertEqual((self._ncl(d)["opening"], self._ncl(d)["closing"]), (60.0, 100.0))

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_a_year_with_a_purchase_only_closes_as_it_did(self):
        """2022 closed on a gain of 100; shares bought in 2023 are sold at a loss of 100 in
        2024, whose T1A carries it back: not asked about 2023, and said."""
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2022: ("ZZQA", 600.0)}, close=(2022,))
            d = _one_year(top, 2024, {}, 2022, "claimed = { 2022 = 100 }", rows=(
                "BUYSELL 2023-02-01 09:30:00 ZZQC.TO 50 CAD 10.00 -500.00 0.00\n"
                "BUYSELL 2024-08-01 09:30:00 ZZQC.TO -50 CAD 8.00 400.00 0.00\n"))
            shut = _ok(_cli(d, "close-year", "--yes"))
            self.assertIn("2023 has no lock and no taxable sale in these books",
                          " ".join((shut.stdout + shut.stderr).split()))
            self.assertEqual((self._ncl(d)["carried_back"], self._ncl(d)["closing"]), (100.0, 0.0))

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_a_year_with_other_rows_only_closes_as_it_did(self):
        """2022 closed on a gain of 100; 2023 has a dividend, a split, interest or a sheltered
        account's sale here, so its export is, and no taxable sale: 2024's loss of 100 goes
        back whole, with 2023 said and not asked about."""
        held = ("BUYSELL 2022-02-01 09:30:00 ZZQC.TO 50 CAD 10.00 -500.00 0.00\n"
                "BUYSELL 2024-08-01 09:30:00 ZZQC.TO -50 CAD 8.00 400.00 0.00\n")
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2022: ("ZZQA", 600.0)}, close=(2022,))
            for name, row in (
                    ("dividend", "DIVIDEND 2023-07-15 10:00:00 ZZQC.TO 0 CAD 0 60.00 0\n"),
                    ("split", "SPLIT 2023-06-01 09:00:00 ZZQC.TO ZZQC.TO 1\n"),
                    ("interest", "INTEREST 2023-01-02 09:30:00 CAD 38.00\n"),
                    ("a sheltered sale", None)):
                with self.subTest(name):
                    d = _one_year(top, 2024, {}, 2022, "claimed = { 2022 = 100 }",
                                  rows=held + (row or ""))
                    if row is None:
                        (d / "inputs" / "tfsa").mkdir()
                        (d / "inputs" / "tfsa" / "t.tt").write_text(
                            "BUYSELL 2023-02-01 09:30:00 ZZQD.TO 5 CAD 10.00 -50.00 0.00\n"
                            "BUYSELL 2023-08-01 09:30:00 ZZQD.TO -5 CAD 9.00 45.00 0.00\n")
                        with (d / "taxjson.toml").open("a") as f:
                            f.write('\n[accounts.tfsa]\ntype = "sheltered"\n')
                        _ok(_cli(d, "run", "--no-input"))
                    shut = _ok(_cli(d, "close-year", "--yes", "--force"))
                    self.assertIn("2023 has no lock and no taxable sale in these books",
                                  " ".join((shut.stdout + shut.stderr).split()))
                    self.assertEqual((self._ncl(d)["carried_back"], self._ncl(d)["closing"]),
                                     (100.0, 0.0))
                    (d / "filed" / "2024.json").unlink()

    @rule(R.CA_CARRY_04, R.CA_CARRY_01)
    def test_the_answer_a_close_was_given_outlives_its_line(self):
        """2022 closed on 40 gained; 2024 loses 160 and sends nothing back. Closed on its
        line, then without it: 160 forward both times, and `tjs carryover` agrees."""
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2022: ("ZZQA", 540.0)}, close=(2022,))
            claim = "claimed = { 2022 = 40 }\n"
            for said in ("carried_back = { 2024 = 0, earlier = { 2022 = 0 } }", ""):
                d = _one_year(top, 2024, {2024: ("ZZQC", 340.0)}, 2022, claim + said)
                _ok(_cli(d, "close-year", "--yes", "--force"))
                self.assertNotIn("carried_back", self._ncl(d), said)
                self.assertEqual(self._ncl(d)["closing"], 160.0, said)
                doc = json.loads(_ok(_cli(d, "carryover", "--json")).stdout)
                self.assertEqual(_back(doc, 2024), (0.0, 160.0), said)

    @rule(R.CA_CARRY_03)
    def test_the_note_is_not_the_reason_an_estimate_failed(self):
        with tempfile.TemporaryDirectory() as td:
            top = Path(td)
            _build_years(top, {}, {2022: ("ZZQA", 200.0)}, close=(2022,))
            d = _one_year(top, 2024, {2024: ("ZZQC", 550.0)}, 2022)
            with (d / "taxjson.toml").open("a") as f:
                f.write('\n[instalments]\nbasis = "current"\n')
            for cmd in (("amt",), ("close-year", "--yes")):
                r = _cli(d, *cmd)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("basis must be one of", " ".join(r.stderr.split()))
                self.assertNotIn("lock's: 2023 has none", " ".join(r.stderr.split()), cmd)

    @rule(R.CA_CARRY_04)
    def test_a_claim_read_whole_is_said_at_the_close(self):
        with tempfile.TemporaryDirectory() as td:
            sales = {2021: ("ZZQA", 400.0), 2022: ("ZZQB", 600.0), 2023: ("ZZQC", 400.0)}
            d = _one_year(Path(td), 2023, sales, None, "claimed = { 2022 = 100 }")
            said = "these books read 100.00 of [carryover] claimed 2022 as applied by 2022's own"
            for cmd in (("estimate",), ("close-year", "--yes")):
                r = _ok(_cli(d, *cmd))
                self.assertIn(said, " ".join((r.stdout + r.stderr).split()), cmd)


if __name__ == "__main__":
    unittest.main()
