"""TJ-6106: the rows a [[capital_gains_dividends]] entry names whole
(`amount = "all"`, or an amount of at least their total) are box 18 in
whole cents of the base currency, the year's once: per tax year over every
such row (the taxable accounts apart), the exact total rounded once and
shared by largest remainder over the accounts, then each account's rows
(cg_dividends `_whole_base_cents`); in their own currency each stays
whole. Each row was kept unrounded, so two accounts' USD 10.01 at 1.35
(13.5135 each, 27.027) read 13.51 + 13.51 = 27.02 in `tjs sum` and the
estimate's totals, and 27.03 in the estimate and the carryover's slip
gains. A row named whole counts at its part in its account's gross
(cg_dividends `counted_dividend`), from the gains file's row in `tjs sum`,
the `.sum`, close-year's lock and check-filed's recompute alike: the
account that takes the cent left (13.52) would read a gross of 13.51 and
-0.01 of ordinary dividends. Synthetic data only: made-up tickers and
accounts, amounts under 1,000."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import _hermetic
import _paths
from _support.cli_inproc import inproc
from _support.suite_projects import accounts_files_project
from tax_rules import rule
from taxjson.lib import cg_dividends as CGD
from taxjson.lib.dispatch import python_module_argv
from taxjson.rules import ids as R

K = "capital_gains_dividends"
MONTHS = [f"2025-{m:02d}-12" for m in (1, 2, 3, 5, 6, 8, 9, 11)]


def _div(account, amount="10.01", day="2025-05-12", sym="ZZQ.US", cur="USD"):
    return f"DIVIDEND {day} 09:30:00 {sym} 0 {cur} 0 {amount}\n# {account}\n"


def _entry(sym="ZZQ.US", when="year = 2025", amount='"all"'):
    return f'[[{K}]]\nsymbol = "{sym}"\n{when}\namount = {amount}\n'


def _make(root, files, entries, accounts=("aaa", "bbb")):
    """A project of taxable `accounts` (`files`: "account/name" to its
    rows), `entries` its [[capital_gains_dividends]], USD a source
    currency."""
    root = accounts_files_project(root, accounts={a: "taxable" for a in accounts},
                                  files=files, settings='province = "ON"\n' + entries)
    toml = root / "taxjson.toml"
    toml.write_text(toml.read_text().replace("source_currencies = []",
                                             'source_currencies = ["USD"]'))
    return root


class _Project(unittest.TestCase):
    def setUp(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def project(self, amount='"all"', name="p"):
        """Two taxable accounts, each USD 10.01 of ZZQ.US dividends on May
        12 (13.5135 CAD at 1.35), one entry naming them `amount`."""
        return self.built(_make(self.tmp / name, {f"{a}/d.tt": _div(a) for a in ("aaa", "bbb")},
                                _entry(amount=amount)))

    def built(self, root):
        self.cmd(root, "run", "--no-input")
        return root

    def cmd(self, root, *args):
        code, out, err = inproc(root, *args)
        self.assertEqual(code, 0, out[-1000:] + err[-1000:])
        return out

    def doc(self, root, view):
        return json.loads(self.cmd(root, view, "--json"))

    def views(self, root):
        """The entry's figure in `tjs sum`'s and the estimate's totals, the
        estimate's own and the carryover's slip gains; each account row's
        (DIVIDEND, CG-DIV, TOTAL) and the totals'."""
        s, e, c = (self.doc(root, v) for v in ("sum", "estimate", "carryover"))
        return ((s["totals"][K], e["totals"][K], e["estimate"][K], c["rows"][0]["slip_gains"]),
                {r["account"]: (r["dividend"], r[K], r["total"]) for r in s["accounts"]},
                (s["totals"]["dividend"], s["totals"]["total"]))

    def locked(self, root):
        """close-year's Income line and the lock's (dividend, income, box
        18) of each account; check-filed's word on it."""
        out = self.cmd(root, "close-year", "--yes", "--details")
        lock = json.loads((root / "filed" / "2025.json").read_text())
        return ([ln.split()[1] for ln in out.splitlines() if ln.strip().startswith("Income:")],
                {a: (v["dividend"], v["income"], v[K]) for a, v in lock["accounts"].items()},
                "OK (matches" in self.cmd(root, "check-filed"))

    @staticmethod
    def dividends(root, account):
        """The figures other than 0 of the account's .sum's ZZQ.US and box
        18 lines: its ticker's DIVIDEND, TOTAL and box 18, its income
        summary's GROSS DIV, NET INCOME and box 18."""
        lines = (root / "reports" / f"{account}.sum").read_text().splitlines()
        return {x for ln in lines if ln.startswith(("ZZQ.US", "  of which T5"))
                for x in ln.split() if "." in x and x[0].isdigit() and float(x)}


class TestAWholeEntryInAnotherCurrency(_Project):

    @rule(R.CA_INC_06)
    def test_one_figure_and_each_account_adds_up(self):
        root = self.project()
        self.assertEqual(self.views(root), (
            (27.03,) * 4,
            {"aaa": (0.0, 13.52, 13.52), "bbb": (0.0, 13.51, 13.51)},
            (0.0, 27.03)))
        # The .sum's gross and its box 18 line, its income summary's too.
        self.assertEqual((self.dividends(root, "aaa"), self.dividends(root, "bbb")),
                         ({"13.52"}, {"13.51"}))
        split = CGD.read_split(root / "work" / CGD.SPLIT_FILE)
        self.assertEqual(sorted((r.account, r.box18, r.whole) for r in split.rows.values()),
                         [("aaa", 13.52, True), ("bbb", 13.51, True)])
        self.assertEqual(sorted((r.account, r.box18) for r in split.native.values()),
                         [("aaa", 10.01), ("bbb", 10.01)])

    @rule(R.CA_INC_06)
    def test_an_amount_of_the_whole_is_the_same(self):
        self.assertEqual(self.views(self.project("20.02")), (
            (27.03,) * 4,
            {"aaa": (0.0, 13.52, 13.52), "bbb": (0.0, 13.51, 13.51)},
            (0.0, 27.03)))

    @rule(R.CA_INC_06)
    def test_sum_reading_the_gains_file(self):
        # A report that is not the run's (TJ-6051): `tjs sum` reads the
        # gains file, and counts the row at its part as the report did.
        root = self.project()
        report = root / "work" / "aaa_report.json"
        report.write_text(json.dumps(json.loads(report.read_text()), indent=3))
        self.assertEqual(self.views(root)[1:], (
            {"aaa": (0.0, 13.52, 13.52), "bbb": (0.0, 13.51, 13.51)}, (0.0, 27.03)))

    @rule(R.CA_INC_06)
    def test_the_lock_records_it_and_check_filed_matches(self):
        # Each account's gross and income at its part too: close-year's
        # Income (the gross less box 18) said -0.01 beside 13.51 + 13.51.
        root = self.project()
        out = self.cmd(root, "close-year", "--yes", "--details")
        self.assertRegex(out, r"Income: +0\.00\n")
        self.assertRegex(out, r"Box 18: +27\.03 ")
        lock = json.loads((root / "filed" / "2025.json").read_text())
        self.assertEqual({a: (v["dividend"], v["income"], v[K])
                          for a, v in lock["accounts"].items()},
                         {"aaa": (13.52, 13.52, 13.52), "bbb": (13.51, 13.51, 13.51)})
        # check-filed recomputes each account with the run's split, so the
        # match is exact, not a cent inside its tolerance.
        from unittest import mock
        from taxjson.bin import taxjson_filed as F
        seen, real = [], F.aggregates_from_gains

        def spy(doc, **kw):
            got = real(doc, **kw)
            seen.append((kw.get("account"), got["dividend"]))
            return got
        with mock.patch.object(F, "aggregates_from_gains", spy):
            self.assertIn("OK (matches", self.cmd(root, "check-filed"))
        self.assertEqual(sorted(set(seen)), [("aaa", 13.52), ("bbb", 13.51)])

    @rule(R.CA_INC_06)
    def test_check_filed_recomputes_at_the_part(self):
        # check-filed's recompute counts a row named whole at its part, as
        # close-year did, for a lock that records box 18 (its tolerance of a
        # cent hides the difference: pinned here), and the gross as it is
        # for a lock closed before.
        from taxjson.bin import taxjson_filed as F
        from taxjson.lib import filed_locks as FL
        from taxjson.pipeline.config import load_config
        root = self.project()
        work, cfg = root / "work", load_config(root)
        docs = [json.loads((work / f"{a}_gains_wash.json").read_text()) for a in ("aaa", "bbb")]
        both = dict(docs[0], transactions=[t for d in docs for t in d["transactions"]])

        def one(cmd, out):
            shutil.copy(work / "aaa_gains_wash.json", out)

        def blended(cmd, out):
            Path(out).write_text(json.dumps(both))
        settings = {"country": "canada", "year": 2025}
        for lock, want in (({"accounts": {"aaa": {"dividend": 13.51}}}, (13.51, 13.51)),
                           ({"accounts": {"aaa": {K: 13.52}}}, (13.52, 13.51))):
            with self.subTest(lock=lock):
                split = FL.run_parts(cfg, work, lock)
                self.assertIs(split is None, K not in lock["accounts"]["aaa"])
                got = F.recompute_year(work, "aaa", 2025, settings, "", one, box18=split)
                self.assertEqual((got["dividend"], got["income"]), (want[0],) * 2)
                got = F.recompute_accounts(work, ["aaa", "bbb"], [], 2025, settings, "", blended,
                                           box18=split)
                self.assertEqual((got["aaa"]["dividend"], got["bbb"]["dividend"]), want)


class TestSeveralWholeEntries(_Project):
    """The year's whole rows are rounded once however many entries name
    them: eight dated entries of one USD 10.01 dividend each (13.5135, the
    year 108.108), four issuers named for the year (54.054). Each entry's
    rows rounded on their own read 108.08 and 54.04, the account's gross
    with them, and a year locked at 108.11 read DRIFTED."""

    @rule(R.CA_INC_06)
    def test_dated_entries_and_issuers(self):
        syms = ("ZZQ.US", "ZZX.US", "ZZV.US", "ZZW.US")
        for name, files, entries, want in (
                ("dated", {"aaa/d.tt": "".join(_div("aaa", day=d) for d in MONTHS)},
                 "".join(_entry(when=f"date = {d}") for d in MONTHS), 108.11),
                ("issuers", {"aaa/d.tt": "".join(_div("aaa", sym=s, day=f"2025-05-{12 + i}")
                                                 for i, s in enumerate(syms))},
                 "".join(_entry(sym=s) for s in syms), 54.05)):
            with self.subTest(name=name):
                root = self.built(_make(self.tmp / name, files, entries, accounts=("aaa",)))
                self.assertEqual(self.views(root), ((want,) * 4, {"aaa": (0.0, want, want)},
                                                    (0.0, want)))
                # The lock a year closed before this change wrote holds the
                # same figures: check-filed reads it OK.
                self.assertEqual(self.locked(root), (["0.00"], {"aaa": (want,) * 3}, True))


class TestOddWholeRows(_Project):

    @rule(R.CA_INC_06)
    def test_a_fraction_of_a_cent_stays_whole(self):
        # USD 10.005 in each of two accounts (13.50675 each, 27.0135): the
        # year 27.01, aaa 13.51 and bbb 13.50, none of it an ordinary
        # dividend; in its own currency each row is its amount: divs-sum
        # says 0.00, never -0.00 (a row's part taken as 10.01 read -0.00
        # there and left bbb DIVIDEND 0.01).
        root = self.built(_make(self.tmp / "p", {f"{a}/d.tt": _div(a, "10.005")
                                                 for a in ("aaa", "bbb")}, _entry()))
        self.assertEqual(self.views(root), (
            (27.01,) * 4, {"aaa": (0.0, 13.51, 13.51), "bbb": (0.0, 13.5, 13.5)}, (0.0, 27.01)))
        self.assertEqual(self.locked(root), (["0.00"], {"aaa": (13.51,) * 3,
                                                        "bbb": (13.5,) * 3}, True))
        for args in (("divs-sum",), ("divs-sum", "--json")):
            with self.subTest(args=args):
                self.assertNotIn("-0.0", self.cmd(root, *args))
        cad = self.built(_make(self.tmp / "cad", {"aaa/d.tt": _div("aaa", "10.005", sym="ZZQ.TO",
                                                                   cur="CAD")},
                               _entry(sym="ZZQ.TO"), accounts=("aaa",)))
        self.assertEqual(self.views(cad)[1], {"aaa": (0.0, 10.01, 10.01)})
        self.assertNotIn("-0.0", self.cmd(cad, "divs-sum", "--json"))

    @rule(R.CA_INC_06)
    def test_rows_below_zero_share_their_cents_too(self):
        # aaa USD 10.01 and a reversal of 20.03 (-13.527), bbb 5.01
        # (6.7635): -6.7635 rounded once, -6.76 in every view; each account
        # rounded on its own read -13.53 + 6.76 = -6.77 in `tjs sum`.
        root = self.built(_make(self.tmp / "p", {
            "aaa/d.tt": _div("aaa") + _div("aaa", "-20.03", day="2025-06-12"),
            "bbb/d.tt": _div("bbb", "5.01")}, _entry()))
        self.assertEqual(self.views(root), (
            (-6.76,) * 4, {"aaa": (0.0, -13.53, -13.53), "bbb": (0.0, 6.77, 6.77)},
            (0.0, -6.76)))


class TestFourPlaceRates(unittest.TestCase):
    """The tests' four-place rates (fx4, USD 1.3457): a converted dividend
    carries six places in the base book and four in the gains file
    (13.510828, 13.5108). A row named whole counts at its part from the
    gains file's row in `tjs sum` and in the lock alike: with the shift
    taken from the base book's six places the lock read 14.77 and Income
    1.26 beside `tjs sum`'s 14.78 and DIVIDEND 1.27."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.env = dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
                        **_hermetic.home_env(str(self.tmp / "home"), "fx4"))
        self.env["PYTHONPATH"] = os.pathsep.join(
            [str(_paths.SRC)] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))

    def child(self, root, *args):
        """`tjs -C root ARGS` in a child under the fx4 HOME (the rate file
        is read where the process starts): its stdout, exit 0."""
        r = subprocess.run(python_module_argv("taxjson.bin.taxjson_run", ["-C", str(root), *args]),
                           capture_output=True, text=True, env=self.env,
                           stdin=subprocess.DEVNULL, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout[-1000:] + r.stderr[-1000:])
        return r.stdout

    @rule(R.CA_INC_06)
    def test_one_gross_in_the_views_and_the_lock(self):
        # USD 10.04 named whole (13.510828; its part 13.51) and an ordinary
        # USD 0.94 (1.264958; 1.2650 in the gains file).
        root = _make(self.tmp / "p", {"aaa/d.tt": _div("aaa", "10.04")
                                      + _div("aaa", "0.94", sym="ZZX.US", day="2025-06-12")},
                     _entry(), accounts=("aaa",))
        self.child(root, "run", "--no-input")
        s = json.loads(self.child(root, "sum", "--json"))
        self.assertEqual([(r["dividend"], r[K], r["total"]) for r in s["accounts"]],
                         [(1.27, 13.51, 14.78)])
        # The .sum's ticker table TOTAL and its TOTAL DIVIDENDS / STAKING.
        words = [ln.split() for ln in (root / "reports" / "aaa.sum").read_text().splitlines()]
        self.assertEqual([w[1] for w in words if w[:1] == ["TOTAL"] and w[1][0].isdigit()]
                         + [w[4] for w in words if w[:4] == ["TOTAL", "DIVIDENDS", "/", "STAKING:"]],
                         ["14.78", "14.78"])
        out = self.child(root, "close-year", "--yes", "--details")
        self.assertRegex(out, r"Income: +1\.27\n")
        lock = json.loads((root / "filed" / "2025.json").read_text())
        self.assertEqual({a: (v["dividend"], v["income"], v[K]) for a, v in lock["accounts"].items()},
                         {"aaa": (14.78, 14.78, 13.51)})
        self.assertIn("OK (matches", self.child(root, "check-filed"))


class TestWholeShares(unittest.TestCase):
    """cg_dividends `box18_split` of the rows an entry names whole."""

    @staticmethod
    def _row(rid, amount, currency="USD", day="2025-05-12", sym="ZZQ.US"):
        return {"id": rid, "action": "DIVIDEND", "symbol": sym, "date": day,
                "currency": currency, "net_amount": amount}

    def _split(self, entries, natives, base, accounts=None):
        """box18_split over `natives` ({account: rows}), `base` the base
        books' rows ({account: rows}), `entries` the table; the accounts
        taxable but those `accounts` types otherwise."""
        types = {a: "taxable" for a in natives}
        types.update(accounts or {})
        cfg = {"accounts": {a: {"type": t} for a, t in types.items()}, K: entries}
        with tempfile.TemporaryDirectory() as td:
            for a, rows in base.items():
                (Path(td) / f"{a}_base.json").write_text(json.dumps({"transactions": rows}))
            return CGD.box18_split(cfg, natives, date_of=lambda t: t["date"],
                                   base_books=Path(td))

    def _converted(self, natives, rate=1.35):
        return {a: [dict(t, currency="CAD", net_amount=round(t["net_amount"] * rate, 6))
                    for t in rows] for a, rows in natives.items()}

    @rule(R.CA_INC_06)
    def test_the_year_once_over_entries_and_accounts(self):
        # aaa: two dated entries of one USD 10.01 row each; bbb: another
        # issuer named for the year. 3 x 13.5135 = 40.5405: 40.54, aaa
        # 27.03 (its earlier row the odd cent), bbb 13.51.
        natives = {"aaa": [self._row("a1", 10.01, day="2025-05-12"),
                           self._row("a2", 10.01, day="2025-06-12")],
                   "bbb": [self._row("b1", 10.01, sym="ZZX.US")]}
        entries = [{"symbol": "ZZQ.US", "date": "2025-05-12", "amount": "all"},
                   {"symbol": "ZZQ.US", "date": "2025-06-12", "amount": "all"},
                   {"symbol": "ZZX.US", "year": 2025, "amount": "all"}]
        s = self._split(entries, natives, self._converted(natives))
        self.assertEqual({k: (r.box18, r.whole) for k, r in s.rows.items()},
                         {("aaa", "a1"): (13.52, True), ("aaa", "a2"): (13.51, True),
                          ("bbb", "b1"): (13.51, True)})
        self.assertEqual({k: r.box18 for k, r in s.native.items()},
                         {("aaa", "a1"): 10.01, ("aaa", "a2"): 10.01, ("bbb", "b1"): 10.01})

    @rule(R.CA_INC_06)
    def test_each_tax_year_its_own(self):
        # A 2024 and a 2025 dividend named whole: each year's 13.5135
        # rounded on its own (one pool would give a year 13.52).
        natives = {"aaa": [self._row("a1", 10.01, day="2024-05-13"), self._row("a2", 10.01)]}
        entries = [{"symbol": "ZZQ.US", "year": 2024, "amount": "all"},
                   {"symbol": "ZZQ.US", "year": 2025, "amount": "all"}]
        s = self._split(entries, natives, self._converted(natives))
        self.assertEqual({k[1]: r.box18 for k, r in s.rows.items()}, {"a1": 13.51, "a2": 13.51})
        self.assertEqual(s.by_year(), {2024: 13.51, 2025: 13.51})

    @rule(R.CA_INC_06)
    def test_another_account_kind_apart(self):
        # An entry naming the registered account: its rows a pool of their
        # own, so the taxable account's year is its 13.5135 rounded once
        # (one pool of both, 27.03, would give aaa the odd cent: 13.52).
        natives = {a: [self._row(f"{a}1", 10.01)] for a in ("aaa", "reg")}
        entries = [{"symbol": "ZZQ.US", "year": 2025, "amount": "all"},
                   {"symbol": "ZZQ.US", "year": 2025, "amount": "all", "account": "reg"}]
        s = self._split(entries, natives, self._converted(natives), {"reg": "sheltered"})
        self.assertEqual({k[0]: r.box18 for k, r in s.rows.items()}, {"aaa": 13.51, "reg": 13.51})

    @rule(R.CA_INC_06)
    def test_a_total_below_zero_or_nothing(self):
        for name, rows, want in (
                ("below", {"aaa": [self._row("a1", 10.01), self._row("a2", -20.03, day="2025-06-12")],
                           "bbb": [self._row("b1", 5.01)]},
                 {("aaa", "a1"): 13.51, ("aaa", "a2"): -27.04, ("bbb", "b1"): 6.77}),
                ("nothing", {"aaa": [self._row("a1", 10.01)], "bbb": [self._row("b1", -10.01)]},
                 {("aaa", "a1"): 13.51, ("bbb", "b1"): -13.51})):
            with self.subTest(name=name):
                s = self._split([{"symbol": "ZZQ.US", "year": 2025, "amount": "all"}],
                                rows, self._converted(rows))
                self.assertEqual({k: r.box18 for k, r in s.rows.items()}, want)

    @rule(R.CA_INC_06)
    def test_whole_is_the_entrys_word(self):
        # 15.00 of 10.00 + 5.01: the 5.01 row's cents are its amount, but
        # its entry names an amount, not the rows whole: its gross is the
        # broker's, not its part.
        natives = {"aaa": [self._row("a1", 10.0), self._row("a2", 5.01, day="2025-05-13")]}
        entries = [{"symbol": "ZZQ.US", "year": 2025, "amount": 15.0}]
        s = self._split(entries, natives, self._converted(natives))
        self.assertEqual({k[1]: (r.box18, r.whole) for k, r in s.native.items()},
                         {"a1": (9.99, False), "a2": (5.01, False)})
        parts = s.of_account("aaa")
        self.assertEqual(parts.whole, frozenset())
        self.assertEqual(CGD.counted_dividend(parts, "a2", 6.7635), 6.7635)
        whole = self._split([{"symbol": "ZZQ.US", "year": 2025, "amount": "all"}], natives,
                            self._converted(natives)).of_account("aaa")
        self.assertEqual((dict(whole), whole.whole), ({"a1": 13.5, "a2": 6.76},
                                                      frozenset({"a1", "a2"})))
        self.assertEqual([CGD.counted_dividend(p, "a2", 6.7635) for p in (whole, None, dict(whole))],
                         [6.76, 6.7635, 6.7635])


if __name__ == "__main__":
    unittest.main()
