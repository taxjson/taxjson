"""R1-62: T5 box 18 capital-gains dividends (split-share and mutual-fund
corporations) are booked as ordinary dividends — no export labels them.
A Canada-owned taxjson.toml table, [[capital_gains_dividends]], names them;
divs-sum shows them apart and the Canadian estimate taxes them as a
capital gain (50% inclusion, no gross-up or credit). A US project
refuses the table (tax-logic CA-INC-06, CA-CTRY-02/US-CTRY-02).

All data is synthetic (fake account ids, invented tickers).

Formerly: test_fix_r162_box18
"""
import json
import tempfile
import unittest
from pathlib import Path

from taxjson.lib import country as C
from taxjson.lib.cg_dividends import (CgDividendMapError, allocate,
                                      parse_map, shares)
from taxjson.lib.tax_estimate import estimate_canada
from tax_rules import rule, rule_absent
from tax_rules.dual import cli
from taxjson.rules import ids as R

ACCT = "55500001"  # pii-ok (synthetic)


def _div(sym, date, amt, cur="CAD", rid=None):
    return {"action": "DIVIDEND", "symbol": sym, "date": date,
            "gross_amount": amt, "net_amount": amt, "currency": cur,
            "id": rid or f"{sym}-{date}"}


def _date(t):
    return t["date"]


class TestMapParsing(unittest.TestCase):

    def test_entries(self):
        e = parse_map("# comment\nzzs.to 2025 all\n"
                      "ZZX.TO 2025-09-10 5.50 margin  # trailing\n")
        self.assertEqual([(x.line, x.symbol, x.when, x.amount, x.account)
                          for x in e],
                         [(2, "ZZS.TO", "2025", None, ""),
                          (3, "ZZX.TO", "2025-09-10", 5.5, "margin")])

    def test_bad_lines_name_the_line(self):
        for text, frag in (("ZZS.TO 2025\n", "line 1"),
                           ("\nZZS.TO 25 all\n", "line 2"),
                           ("ZZS.TO 2025 -3\n", "positive"),
                           ("ZZS.TO 2025 abc\n", "AMOUNT")):
            with self.subTest(text=text):
                with self.assertRaises(CgDividendMapError) as cm:
                    parse_map(text)
                self.assertIn(frag, str(cm.exception))
                self.assertIn("capital_gains_dividends.map", str(cm.exception))


    def test_config_entries_read_like_the_old_map(self):
        import datetime as dt
        from taxjson.lib.cg_dividends import entries_from_config
        cfg = {"accounts": {"margin": {"type": "taxable"}},
               "capital_gains_dividends": [
                   {"symbol": "zzs.to", "year": 2025, "amount": "all"},
                   {"symbol": "ZZX.TO", "date": dt.date(2025, 9, 10),
                    "amount": 5.5, "account": "margin"}]}
        self.assertEqual(
            [(x.line, x.symbol, x.when, x.amount, x.account)
             for x in entries_from_config(cfg)],
            [(1, "ZZS.TO", "2025", None, ""),
             (2, "ZZX.TO", "2025-09-10", 5.5, "margin")])
        for bad, frag in (
                ({"symbol": "ZZS.TO", "amount": "all"}, "exactly one"),
                ({"symbol": "ZZS.TO", "year": 2025, "amount": -3},
                 "amount"),
                ({"symbol": "ZZS.TO", "year": 2025, "amount": "all",
                  "account": "tfsa"}, "not an [accounts.*]"),
                ({"symbol": "ZZS.TO", "year": 2025, "amount": "all",
                  "when": 1}, "unknown key")):
            with self.assertRaises(CgDividendMapError) as cm:
                entries_from_config(dict(cfg, capital_gains_dividends=[bad]))
            self.assertIn(frag, str(cm.exception))
            self.assertIn("[[capital_gains_dividends]] #1",
                          str(cm.exception))
        with self.assertRaises(CgDividendMapError) as cm:
            entries_from_config(dict(cfg, capital_gains_dividends=[
                cfg["capital_gains_dividends"][0]] * 2))
        self.assertIn("repeats entry #1", str(cm.exception))


class TestAllocate(unittest.TestCase):
    rows = [("margin", _div("ZZS.TO", "2025-01-10", 100.0)),
            ("margin", _div("ZZS.TO", "2025-02-10", 300.0)),
            ("margin", _div("ZZS.TO", "2024-12-10", 50.0)),
            ("tfsa", _div("ZZS.TO", "2025-01-10", 70.0, rid="t1"))]

    def test_year_all_covers_taxable_accounts_only(self):
        f = allocate(parse_map("ZZS.TO 2025 all\n"), self.rows,
                     date_of=_date, default_accounts={"margin"})
        self.assertEqual(f, {("margin", "ZZS.TO-2025-01-10"): 1.0,
                             ("margin", "ZZS.TO-2025-02-10"): 1.0})

    def test_amount_is_shared_pro_rata(self):
        f = allocate(parse_map("ZZS 2025 100\n"), self.rows,
                     date_of=_date, default_accounts={"margin"})
        self.assertAlmostEqual(f[("margin", "ZZS.TO-2025-01-10")], 0.25)
        self.assertAlmostEqual(f[("margin", "ZZS.TO-2025-02-10")], 0.25)

    def test_date_and_account(self):
        f = allocate(parse_map("ZZS.TO 2025-01-10 35 tfsa\n"), self.rows,
                     date_of=_date, default_accounts={"margin"})
        self.assertEqual(f, {("tfsa", "t1"): 0.5})

    @rule(R.CA_INC_06)
    def test_an_amount_is_shared_in_whole_cents(self):
        # TJ-5993: 100.01 over 100 and 300 is 25.0025 and 75.0075: the
        # cents rounded down add to 100.00, and the larger remainder takes
        # the cent left. Equal remainders: the earlier date takes it.
        cases = (("ZZS 2025 100.01\n", {"margin"},
                  {("margin", "ZZS.TO-2025-01-10"): (0.25, 25.0),
                   ("margin", "ZZS.TO-2025-02-10"): (75.01 / 300, 75.01)}),
                 ("ZZS 2025-01-10 0.03\n", None,
                  {("margin", "ZZS.TO-2025-01-10"): (0.02 / 100, 0.02),
                   ("tfsa", "t1"): (0.01 / 70, 0.01)}),
                 ("ZZS 2025 400\n", {"margin"},
                  {("margin", "ZZS.TO-2025-01-10"): (1.0, None),
                   ("margin", "ZZS.TO-2025-02-10"): (1.0, None)}))
        for text, dflt, want in cases:
            with self.subTest(text=text):
                got = shares(parse_map(text), self.rows, date_of=_date,
                             default_accounts=dflt or {"margin", "tfsa"})
                self.assertEqual(got.keys(), want.keys())
                for k, (f, c) in want.items():
                    self.assertAlmostEqual(got[k][0], f, places=12)
                    self.assertEqual(got[k][1], c)
        # A reversal among the rows: 0.05 over 100.00 and -10.00 is
        # 0.0556 and -0.0056, the nearest cents 0.06 and -0.01.
        rows = [("margin", _div("ZZS.TO", "2025-01-10", 100.0)),
                ("margin", _div("ZZS.TO", "2025-01-20", -10.0))]
        got = shares(parse_map("ZZS 2025 0.05\n"), rows, date_of=_date,
                     default_accounts={"margin"})
        self.assertEqual([c for _f, c in got.values()], [0.06, -0.01])

    @rule(R.CA_INC_06)
    def test_equal_remainders_are_equal_and_accounts_come_first(self):
        # TJ-5993's review: the shares are exact fractions, so equal
        # remainders tie (thirds across a power of ten: 33.33, 8.33 and
        # 58.33 cents read 33.333...3 with more 3s for the smaller ones)
        # and the earliest date, then the account name, takes the cent.
        def rows(*spec):
            return [(a, _div("ZZS.TO", d, amt, rid=f"{a}-{d}")) for a, d, amt in spec]

        def cents(text, rs):
            got = shares(parse_map(text), rs, date_of=_date,
                         default_accounts={a for a, _t in rs})
            out = {}
            for (a, _rid), (_f, c) in got.items():
                out[a] = round(out.get(a, 0.0) + c, 2)
            return out
        self.assertEqual(cents("ZZS 2025 1.00\n", rows(
            ("aaa", "2025-05-12", 40.0), ("bbb", "2025-05-13", 10.0),
            ("ccc", "2025-05-12", 70.0))), {"aaa": 0.34, "bbb": 0.08, "ccc": 0.58})
        self.assertEqual(cents("ZZS 2025 0.25\n", rows(
            ("aaa", "2025-05-12", 31.0), ("bbb", "2025-05-13", 28.0),
            ("ccc", "2025-05-14", 16.0))), {"aaa": 0.11, "bbb": 0.09, "ccc": 0.05})
        # Twelve monthly dividends in each of two accounts, 40.00 and
        # 35.00: 1.92 is 1.024 and 0.896 pro rata, so 1.02 and 0.90. Split
        # by rows alone, every aaa row's remainder (0.53) beat every bbb
        # row's (0.47) and aaa took all twelve cents left: 1.08 and 0.84.
        monthly = rows(*[(a, f"2025-{m:02d}-15", amt) for m in range(1, 13)
                         for a, amt in (("aaa", 40.0), ("bbb", 35.0))])
        got = shares(parse_map("ZZS 2025 1.92\n"), monthly, date_of=_date,
                     default_accounts={"aaa", "bbb"})
        self.assertEqual(cents("ZZS 2025 1.92\n", monthly), {"aaa": 1.02, "bbb": 0.90})
        # Each account's cents over its rows: the earlier months first.
        self.assertEqual([c for (a, _r), (_f, c) in got.items() if a == "aaa"],
                         [0.09] * 6 + [0.08] * 6)
        # Equal remainders between accounts: the account's earliest
        # dividend first (aaa's of 05-12, before bbb's 05-20, though aaa's
        # other one is later); in the account, the earlier dividend, then
        # the row id.
        split = [("aaa", _div("ZZS.TO", "2025-06-12", 25.0, rid="a2")),
                 ("aaa", _div("ZZS.TO", "2025-05-12", 25.0, rid="z1")),
                 ("bbb", _div("ZZS.TO", "2025-05-20", 50.0, rid="b1"))]
        got = shares(parse_map("ZZS 2025 0.01\n"), split, date_of=_date,
                     default_accounts={"aaa", "bbb"})
        self.assertEqual({k: c for k, (_f, c) in got.items()},
                         {("aaa", "a2"): 0.0, ("aaa", "z1"): 0.01, ("bbb", "b1"): 0.0})
        # A row of 0.00 takes no cent.
        self.assertEqual(cents("ZZS 2025 0.50\n", rows(
            ("aaa", "2025-05-12", 100.0), ("bbb", "2025-05-12", 0.0))),
            {"aaa": 0.5, "bbb": 0.0})

    def test_loud_errors(self):
        cases = (("ZZQ.TO 2025 all\n", "matches no dividend"),
                 ("ZZS.TO 2023 all\n", "matches no dividend"),
                 ("ZZS.TO 2025 401\n", "more than"),
                 ("ZZS.TO 2025 all\nZZS.TO 2025-01-10 all\n",
                  "already named"))
        for text, frag in cases:
            with self.subTest(text=text):
                with self.assertRaises(CgDividendMapError) as cm:
                    allocate(parse_map(text), self.rows, date_of=_date,
                             default_accounts={"margin"})
                self.assertIn(frag, str(cm.exception))
        mixed = self.rows + [("margin", _div("ZZS.TO", "2025-03-10", 5.0,
                                             cur="USD"))]
        with self.assertRaises(CgDividendMapError) as cm:
            allocate(parse_map("ZZS.TO 2025 10\n"), mixed, date_of=_date,
                     default_accounts={"margin"})
        self.assertIn("ONE currency", str(cm.exception))


class TestBaseCurrencyShares(unittest.TestCase):
    """TJ-5993's re-check: an entry in another currency is split in its
    own whole cents, and its base-currency figures from the exact native
    shares at each row's own rate: their total rounded once, then shared
    over the accounts and each account's rows as the native split is. The
    year's CAD total is the exact one rounded once (each account rounded
    on its own made 25.01 USD at 1.35 read 16.89 + 16.88 = 33.77, where
    25.01 x 1.35 is 33.7635), and each account within a cent of its exact
    part, so a lock made before still matches."""

    @staticmethod
    def _split(books, amount, cur="USD"):
        """box18_split of `books` {account: [(date, amount, rate)]}, an
        entry of `amount` of ZZU.US with no account; the base books hold
        each row at its rate. (by account: (native, CAD) totals, rows)."""
        from taxjson.lib import cg_dividends as CGD
        cfg = {"settings": {"year": 2025, "country": "canada",
                            "base_currency": "CAD", "province": "ON"},
               "accounts": {a: {"type": "taxable"} for a in books},
               "capital_gains_dividends": [
                   {"amount": amount, "year": 2025, "symbol": "ZZU.US"}]}
        natives, bases = {}, {}
        for a, rows in books.items():
            natives[a] = [_div("ZZU.US", d, amt, cur, rid=f"{a}{i}")
                          for i, (d, amt, _r) in enumerate(rows)]
            bases[a] = [_div("ZZU.US", d, round(amt * r, 4), "CAD", rid=f"{a}{i}")
                        for i, (d, amt, r) in enumerate(rows)]
        with tempfile.TemporaryDirectory() as td:
            for a, rows in bases.items():
                (Path(td) / f"{a}_base.json").write_text(json.dumps({"transactions": rows}))
            split = CGD.box18_split(cfg, natives, date_of=_date, base_books=Path(td))
        out = {}
        for a in books:
            nat = sum(r.box18 for k, r in split.native.items() if k[0] == a)
            cad = sum(r.box18 for k, r in split.rows.items() if k[0] == a)
            out[a] = (round(nat, 2), round(cad, 2))
        return out, split

    @rule(R.CA_INC_06)
    def test_the_year_total_is_the_exact_one_rounded_once(self):
        got, _s = self._split({"aaa": [("2025-05-12", 100.0, 1.35)],
                               "bbb": [("2025-05-12", 100.0, 1.35)]}, 25.01)
        self.assertEqual(got, {"aaa": (12.51, 16.88), "bbb": (12.50, 16.88)})
        self.assertEqual(round(sum(c for _n, c in got.values()), 2), 33.76)

    @rule(R.CA_INC_06)
    def test_each_entry_rounds_its_own_total(self):
        # Two entries in USD in one year, each one slip amount: each
        # entry's CAD total is its exact one rounded once (0.054 -> 0.05,
        # 0.324 -> 0.32), so the year's is their sum, 0.37, where the
        # accounts rounded on their own read 0.19 + 0.19 = 0.38.
        from taxjson.lib import cg_dividends as CGD
        cfg = {"settings": {"year": 2025, "country": "canada",
                            "base_currency": "CAD", "province": "ON"},
               "accounts": {a: {"type": "taxable"} for a in ("aaa", "bbb")},
               "capital_gains_dividends": [
                   {"amount": 0.04, "year": 2025, "symbol": "ZZU.US"},
                   {"amount": 0.24, "year": 2025, "symbol": "ZZV.US"}]}
        natives, bases = {}, {}
        for a in ("aaa", "bbb"):
            natives[a] = [_div("ZZU.US", "2025-05-12", 100.0, "USD", rid=f"{a}u"),
                          _div("ZZV.US", "2025-06-12", 100.0, "USD", rid=f"{a}v")]
            bases[a] = [_div("ZZU.US", "2025-05-12", 135.0, "CAD", rid=f"{a}u"),
                        _div("ZZV.US", "2025-06-12", 135.0, "CAD", rid=f"{a}v")]
        with tempfile.TemporaryDirectory() as td:
            for a, rows in bases.items():
                (Path(td) / f"{a}_base.json").write_text(json.dumps({"transactions": rows}))
            split = CGD.box18_split(cfg, natives, date_of=_date, base_books=Path(td))
        cad = {k: round(r.box18, 2) for k, r in split.rows.items()}
        self.assertEqual(cad, {("aaa", "aaau"): 0.03, ("aaa", "aaav"): 0.16,
                               ("bbb", "bbbu"): 0.02, ("bbb", "bbbv"): 0.16})
        by_acct = {a: round(sum(c for k, c in cad.items() if k[0] == a), 2)
                   for a in ("aaa", "bbb")}
        self.assertEqual(by_acct, {"aaa": 0.19, "bbb": 0.18})
        self.assertEqual(round(sum(cad.values()), 2), 0.37)

    @rule(R.CA_INC_06)
    def test_random_books_round_the_year_once(self):
        import math
        import random
        from fractions import Fraction as F
        rnd = random.Random(5993)
        for n in range(120):
            books = {}
            for k in range(rnd.randint(1, 5)):
                books[f"a{k}"] = [
                    (f"2025-{rnd.randint(1, 12):02d}-1{rnd.randint(0, 9)}",
                     rnd.choice([rnd.randint(50, 30000) / 100, 40.0, 35.0, 10.0]),
                     rnd.randint(13400, 14700) / 10000)
                    for _ in range(rnd.randint(1, 6))]
            total = sum(F(repr(amt)) for rows in books.values() for _d, amt, _r in rows)
            want = rnd.randint(1, int(total * 100) - 1)
            got, _s = self._split(books, want / 100)
            exact = {a: sum((want * F(repr(round(amt * r, 4))) / total
                             for _d, amt, r in rows), F(0)) for a, rows in books.items()}
            with self.subTest(book=n):
                self.assertEqual(round(sum(c for _n, c in got.values()) * 100),
                                 math.floor(sum(exact.values()) + F(1, 2)))
                for a, (_nat, cad) in got.items():
                    self.assertLess(abs(F(repr(cad)) * 100 - exact[a]), 1, a)

    @rule(R.CA_INC_06)
    def test_an_account_netting_to_nothing_takes_none(self):
        # aaa's 500.00 of 01-15 reversed in full on 04-15 (at another
        # rate): it received nothing in the entry's currency and takes
        # none of it, in USD and in CAD; bbb and ccc share the 2.00.
        book = {"aaa": [("2025-01-15", 500.0, 1.4312), ("2025-04-15", -500.0, 1.3907)],
                "bbb": [("2025-03-14", 100.0, 1.4401)],
                "ccc": [("2025-03-14", 60.0, 1.4401)]}
        got, split = self._split(book, 2.00)
        self.assertEqual(got, {"aaa": (0.0, 0.0), "bbb": (1.25, 1.8), "ccc": (0.75, 1.08)})
        self.assertEqual(sorted(r.box18 for k, r in split.rows.items() if k[0] == "aaa"),
                         [0.0, 0.0])
        cad = {a: [(d, amt, 1.0) for d, amt, _r in rows] for a, rows in book.items()}
        got, _s = self._split(cad, 2.00, cur="CAD")
        self.assertEqual(got, {"aaa": (0.0, 0.0), "bbb": (1.25, 1.25), "ccc": (0.75, 0.75)})


class TestEstimateCanada(unittest.TestCase):

    @rule(R.CA_INC_06)
    def test_cg_dividend_is_a_half_included_gain(self):
        kw = dict(realized=10000.0, foreign_div=0.0, pil=0.0,
                  other_income=60000.0, other_losses=0.0, province="ON",
                  year=2025)
        as_div = estimate_canada(eligible_div=1000.0, **kw)
        as_cg = estimate_canada(eligible_div=0.0,
                                capital_gains_dividends=1000.0, **kw)
        self.assertAlmostEqual(as_cg["taxable_gain"], 5500.0)
        self.assertAlmostEqual(as_cg["grossed_eligible"], 0.0)
        self.assertAlmostEqual(as_cg["capital_gains_dividends"], 1000.0)
        self.assertAlmostEqual(as_cg["investment_income"],
                               as_div["investment_income"])
        self.assertNotAlmostEqual(as_cg["estimated_tax"],
                                  as_div["estimated_tax"], places=1)
        # The AMT base takes the gain at 100% (like any capital gain).
        self.assertAlmostEqual(as_cg["amt"]["adjusted_income"],
                               as_div["amt"]["adjusted_income"])


_QT = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,"
       "Price,Gross Amount,Commission,Net Amount,Currency,Account #,"
       "Activity Type,Account Type\n")


def _project(td, country, *, with_map):
    cur = C.HOME_CURRENCY[country]
    root = Path(td) / country
    (root / "inputs" / "margin").mkdir(parents=True)
    rows = [
        f"2025-01-03 09:30:00 AM,2025-01-06 12:00:00 AM,Buy,ZZS.TO,"
        f"ZZS SPLIT CORP CL A WE ACTED AS AGENT,1000,10.00,-10000.00,0.00,"
        f"-10000.00,{cur},{ACCT},Trades,Individual margin",
        f"2025-03-10 12:00:00 AM,2025-03-10 12:00:00 AM,DIV,ZZS.TO,"
        f"ZZS SPLIT CORP CL A DIV ON 1000 SHS REC 02/28/25 PAY 03/10/25,0,"
        f"0.00,0.00,0.00,100.00,{cur},{ACCT},Dividends,Individual margin",
        f"2025-04-10 12:00:00 AM,2025-04-10 12:00:00 AM,DIV,ZZS.TO,"
        f"ZZS SPLIT CORP CL A DIV ON 1000 SHS REC 03/31/25 PAY 04/10/25,0,"
        f"0.00,0.00,0.00,100.00,{cur},{ACCT},Dividends,Individual margin",
        f"2025-06-02 09:30:00 AM,2025-06-03 12:00:00 AM,Sell,ZZS.TO,"
        f"ZZS SPLIT CORP CL A WE ACTED AS AGENT,-1000,11.00,11000.00,0.00,"
        f"11000.00,{cur},{ACCT},Trades,Individual margin",
    ]
    (root / "inputs" / "margin" / "questrade.csv").write_text(
        _QT + "\n".join(rows) + "\n")
    prov = 'province = "ON"\n' if country == C.CANADA else ""
    (root / "taxjson.toml").write_text(
        f'[settings]\nyear = 2025\ncountry = "{country}"\n'
        f'base_currency = "{cur}"\nsource_currencies = []\n{prov}'
        f'[accounts.margin]\ntype = "taxable"\n')
    entries = (("ZZS.TO", "date = 2025-03-10", '"all"'),
               ("ZZS.TO", "date = 2025-04-10", "40.00"))
    # Before the run in Canada: the run splits the table into the .sum
    # (TJ-5651). After it in the US, whose config refuses the table,
    # `run` included.
    if with_map and country == C.CANADA:
        _add_cgd(root, *entries)
    r = cli(root, "run", "--no-input")
    assert r.returncode == 0, r.stderr[-2000:]
    if with_map and country != C.CANADA:
        _add_cgd(root, *entries)
    return root


def _add_cgd(root, *entries):
    with (root / "taxjson.toml").open("a") as f:
        for sym, when, amt in entries:
            f.write(f'\n[[capital_gains_dividends]]\nsymbol = "{sym}"\n'
                    f'{when}\namount = {amt}\n')


class TestEndToEnd(unittest.TestCase):

    @rule(R.CA_INC_06)
    @rule_absent(R.CA_INC_06, country="usa")
    @rule(R.US_CTRY_02)
    def test_map_in_both_countries(self):
        with tempfile.TemporaryDirectory() as td:
            ca = _project(Path(td) / "a", C.CANADA, with_map=True)
            ca0 = _project(Path(td) / "b", C.CANADA, with_map=False)
            us = _project(Path(td) / "c", C.USA, with_map=True)

            d = json.loads(cli(ca, "divs-sum", "--json").stdout)
            d0 = json.loads(cli(ca0, "divs-sum", "--json").stdout)
            self.assertEqual(d0["totals"], {"CAD": 200.0})
            self.assertEqual(d0.get("capital_gains_dividends"), None)
            # 100 (all of the Mar-10 payment) + 40 of the Apr-10 one.
            self.assertEqual(d["totals"], {"CAD": 60.0})
            self.assertEqual(d["totals_taxable"], {"CAD": 60.0})
            cg = d["capital_gains_dividends"]
            self.assertEqual(cg["totals"], {"CAD": 140.0})
            self.assertEqual(cg["totals_taxable"], {"CAD": 140.0})
            self.assertEqual(cg["rows"], [{"symbol": "ZZS.TO",
                                           "currency": "CAD",
                                           "amount": 140.0}])
            txt = cli(ca, "divs-sum").stdout
            self.assertIn("CAPITAL-GAINS DIVIDENDS", txt)
            self.assertIn("17400", txt)

            e = json.loads(cli(ca, "estimate", "--json").stdout)["estimate"]
            e0 = json.loads(cli(ca0, "estimate", "--json").stdout)[
                "estimate"]
            self.assertAlmostEqual(e["capital_gains_dividends"], 140.0)
            self.assertAlmostEqual(e0["capital_gains_dividends"], 0.0)
            # Sale gain 1,000 + 140 box 18, at 50%.
            self.assertAlmostEqual(e0["taxable_gain"], 500.0)
            self.assertAlmostEqual(e["taxable_gain"], 570.0)
            self.assertAlmostEqual(e0["grossed_eligible"], 276.0)
            self.assertAlmostEqual(e["grossed_eligible"], 82.8)
            etxt = cli(ca, "estimate").stdout
            self.assertIn("Capital-gains dividends", etxt)

            # The ledger is untouched: same gains file either way.
            g = json.loads((ca / "work" / "margin_gains.json").read_text())
            g0 = json.loads((ca0 / "work" / "margin_gains.json").read_text())
            self.assertEqual(g["summary"]["total_gain"],
                             g0["summary"]["total_gain"])

            # A US project refuses the Canada-only table.
            for args in (("divs-sum", "--json"), ("estimate", "--json")):
                r = cli(us, *args)
                self.assertNotEqual(r.returncode, 0, args)
                self.assertIn("[capital_gains_dividends]", r.stderr)
                self.assertIn("Canada-only", r.stderr)

    @rule(R.CA_INC_06)
    def test_bad_entry_is_an_error_naming_the_line(self):
        # The run stops on it (exit 1): its .sum would leave the entry's box
        # 18 out (TJ-5651). The views split no entry themselves (TJ-5674):
        # with no split from the run, the books are stale, as each view's
        # entry of the stale-books table says it (divs-sum warns and shows
        # no box 18 part, the estimate refuses), naming `tjs run`.
        with tempfile.TemporaryDirectory() as td:
            ca = _project(td, C.CANADA, with_map=False)
            _add_cgd(ca, ("ZZS.TO", "date = 2025-03-10", '"all"'),
                     ("ZZQ.TO", "year = 2025", '"all"'))
            r = cli(ca, "run", "--no-input")
            self.assertEqual(r.returncode, 1, r.stderr[-2000:])
            self.assertIn("[[capital_gains_dividends]] #2", r.stderr)
            self.assertIn("matches no dividend", r.stderr)
            r = cli(ca, "divs-sum", "--json")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertIn("these books are not the clean result", r.stderr)
            self.assertIsNone(json.loads(r.stdout)["capital_gains_dividends"])
            r = cli(ca, "estimate")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("`tjs run`", r.stderr)


if __name__ == "__main__":
    unittest.main()
