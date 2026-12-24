"""engine/splits `applied_split_dates`, what a reader that sizes on the
books before the gains run (the [[distributions]] record-date count)
dates a split by, is the engine's own answer: the gains run's
`split_dates` (CA-CORP-12 / US-CORP-13; backlog TJ-6029). Both come from
the country's `_books_preamble`, so the two cannot drift; these pin it on
the shapes the preamble decides apart from a plain earliest copy: a
merger at two ratios, a registered account's copy first, an affiliated
person's copy first, a rename kept on its own date, a rename applied at
a later taxable copy (`renamed_later`), an account's late rows, and two
copies of one date stamped apart (the US engine takes a day by the
clock: the moment, `split_clock`; Canada the date, and the time only
where a trade settling after it reads it, backlog TJ-6061).

Made-up tickers and accounts; amounts under 1,000.
"""
import contextlib
import io
import unittest

from taxjson.model.transaction import TaxTransaction


def _row(day, qty, price=0.0, *, account="margin", sym="ZZQ", action="BUYSELL",
         time="09:30:00", **kw):
    return TaxTransaction(action=action, date=day, date_settle=day, time=time, symbol=sym,
                          account=account, currency="USD", quantity=float(qty), price=price,
                          net_amount=-qty * price if action == "BUYSELL" else 0.0, **kw)


def _split(day, ratio, account, rid, **kw):
    return _row(day, ratio, action="SPLIT", account=account, id=rid, **kw)


def _lagged(day, settle, qty, price):
    """A purchase traded at 09:30 on `day` that settles on `settle`."""
    from dataclasses import replace
    return replace(_row(day, qty, price), date_settle=settle)


MERGER = dict(symbol_new="ZZR", corp_election="rollover_s_85_1_5")
RENAME = dict(symbol_new="ZZR")


def _margin_buys():
    return [_row("2024-10-01", 40, 10), _row("2025-02-04", 20, 5)]


# Each battery: (taxable, sheltered, affiliated), built fresh per call (the
# engine names a duplicate id in place).
BATTERIES = {
    "a registered account's copy first": lambda: (
        _margin_buys() + [_split("2025-02-05", 2, "margin", "m1")],
        [_row("2024-10-01", 12, 10, account="rrsp"), _split("2025-02-03", 2, "rrsp", "r1")], []),
    "a merger at two ratios on two dates": lambda: (
        _margin_buys() + [_split("2025-02-05", 1.05, "margin", "m1", **MERGER),
                          _row("2024-10-01", 10, 10, account="cash"),
                          _split("2025-02-03", 1.0, "cash", "c1", **MERGER)], [], []),
    "an affiliated person's copy first": lambda: (
        _margin_buys() + [_split("2025-02-05", 2, "margin", "m1")], [],
        [_row("2024-10-01", 5, 10, account="spouse"), _split("2025-02-03", 2, "spouse", "a1")]),
    "a rename the account trades the old ticker before": lambda: (
        _margin_buys() + [_split("2025-02-05", 1, "margin", "m1", **RENAME)],
        [_row("2024-10-01", 12, 10, account="rrsp"),
         _split("2025-02-03", 1, "rrsp", "r1", **RENAME)], []),
    "a rename applied at a later taxable copy": lambda: (
        [_row("2024-10-01", 40, 10), _split("2025-02-05", 1, "margin", "m1", **RENAME),
         _row("2024-10-01", 10, 10, account="cash"), _row("2025-02-07", 5, 6, account="cash"),
         _split("2025-02-10", 1, "cash", "c1", **RENAME)],
        [_row("2024-10-01", 12, 10, account="rrsp"),
         _split("2025-02-03", 1, "rrsp", "r1", **RENAME)], []),
    "an account's late rows after its own rename": lambda: (
        [_row("2024-10-01", 40, 10), _split("2025-02-05", 1, "margin", "m1", **RENAME),
         _row("2025-02-20", -5, 6), _row("2025-03-01", -10, 7, sym="ZZR")],
        [_row("2024-10-01", 12, 10, account="rrsp"),
         _split("2025-02-03", 1, "rrsp", "r1", **RENAME)], []),
    "two taxable copies, the other account's first": lambda: (
        _margin_buys() + [_split("2025-02-05", 2, "margin", "m1"),
                          _row("2024-10-01", 10, 10, account="cash"),
                          _split("2025-02-03", 2, "cash", "c1")], [], []),
    "two taxable copies of one date stamped apart": lambda: (
        [_row("2024-10-01", 40, 10), _row("2025-02-05", 20, 5),
         _split("2025-02-05", 2, "margin", "m1", time="20:25:00"),
         _row("2024-10-01", 10, 10, account="cash"),
         _split("2025-02-05", 2, "cash", "c1", time="00:00:00")], [], []),
    "two copies stamped apart, a purchase between settling later": lambda: (
        [_row("2024-10-01", 40, 10), _lagged("2025-02-05", "2025-02-07", 20, 5),
         _split("2025-02-05", 2, "margin", "m1", time="20:25:00"),
         _row("2024-10-01", 10, 10, account="cash"),
         _split("2025-02-05", 2, "cash", "c1", time="00:00:00")], [], []),
}
# (country, the gains run's keyword: US lots per account or symbol-wide)
RUNS = (("canada", {}), ("usa", {"per_account_basis": True}), ("usa", {"per_account_basis": False}))


def _engine(country, books, kw):
    from taxjson.engine.by_country import get_tax_rules
    tax, shl, aff = books
    with contextlib.redirect_stderr(io.StringIO()):
        r = get_tax_rules(country).compute_gains(tax, sheltered_transactions=shl,
                                                 affiliated_transactions=aff, **kw)
    return r.get("split_dates") or {}


def _applied(country, books, kw):
    from taxjson.engine.by_country import get_tax_rules
    from taxjson.engine.splits import applied_split_dates
    tax, shl, aff = books
    return applied_split_dates(get_tax_rules(country), tax, shl, aff,
                               per_account_basis=kw.get("per_account_basis", False))


class TestAppliedSplitDatesAreTheEngines(unittest.TestCase):
    def test_each_battery_dates_its_copies_as_the_gains_run(self):
        for name, books in BATTERIES.items():
            for country, kw in RUNS:
                with self.subTest(name, country=country, **kw):
                    self.assertEqual(_applied(country, books(), kw), _engine(country, books(), kw))

    def test_the_batteries_move_a_copy(self):
        # Not every battery agrees on nothing: the earliest copy moves the
        # taxable one in these, under both countries.
        for name in ("a registered account's copy first", "an affiliated person's copy first",
                     "two taxable copies, the other account's first",
                     "a rename applied at a later taxable copy"):
            for country, kw in RUNS:
                with self.subTest(name, country=country, **kw):
                    self.assertTrue(_applied(country, BATTERIES[name](), kw))
        self.assertEqual(_applied("canada", BATTERIES["a registered account's copy first"](), {}),
                         {"m1": {"date": "2025-02-03", "time": "09:30:00"}})

    def test_a_copy_of_the_same_date_stamped_later(self):
        # The US engine takes a day by the clock (US-DATE-13): margin's copy
        # stamped 20:25 is applied at cash's 00:00, so margin's purchase at
        # 09:30 is split. Canada takes a split at the open (CA-DATE-14):
        # nothing moves (backlog TJ-6029).
        books = BATTERIES["two taxable copies of one date stamped apart"]
        for kw in ({"per_account_basis": True}, {"per_account_basis": False}):
            with self.subTest(**kw):
                self.assertEqual(_applied("usa", books(), kw),
                                 {"m1": {"date": "2025-02-05", "time": "00:00:00"}})
        self.assertEqual(_applied("canada", books(), {}), {})

    def test_canada_times_a_copy_where_a_trade_settling_later_reads_it(self):
        # margin's 20 bought at 09:30 settle 2025-02-07: re-denominated
        # through a split stamped after them (margin's own copy, 20:25) and
        # not through one stamped before (cash's, 00:00, the copy the engine
        # keeps). Canada takes the split at the open (CA-DATE-14), but the
        # settle-lag test reads the time: margin's copy is placed at cash's
        # (backlog TJ-6061).
        books = BATTERIES["two copies stamped apart, a purchase between settling later"]
        self.assertEqual(_applied("canada", books(), {}),
                         {"m1": {"date": "2025-02-05", "time": "00:00:00"}})

    def test_it_says_nothing_and_marks_nothing_said(self):
        # The preamble's notes are the gains run's to say: the reader before
        # it neither prints them nor marks them said (lib/once).
        # From nothing said (lib/once `own_process`: the gains runs of the
        # tests before marked these notes said), every set is left empty,
        # one made during the call too.
        from taxjson.lib import once
        for name, make in BATTERIES.items():
            with self.subTest(battery=name), once.own_process():
                books = make()
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    _applied("canada", books, {})
                self.assertEqual(err.getvalue(), "")
                self.assertEqual([s for s in once._SETS if s], [])


if __name__ == "__main__":
    unittest.main()
