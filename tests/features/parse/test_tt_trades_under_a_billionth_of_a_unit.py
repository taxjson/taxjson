"""A `.tt` BUYSELL under 1e-9 units: one answer, said on the console
(backlog TJ-6007).

A crypto account's `.tt` BUYSELL of 5e-10 units was booked (the
superficial-loss denial is placed down to the holding's own zero since
TJ-5997), while the sort stage wrote "a trade of quantity 0 ... cannot be
booked; this account's files are not booked until it is fixed" to the
.diag and .sum alone: the console said nothing and `tjs run --strict`
exited 0. A share's was booked with no word anywhere.

Now the quantity is judged by its security's own zero (lib/pool_eps
`pool_qty_eps`; lib/brokerages/schema `no_direction`): at or under it (any
share trade under 1e-9, a coin's float noise) the line has no direction and
is refused, the run stopping on it as on any malformed line (exit 1), and
`tjs opening` writes no such line; over it, a coin's fill, the line is
passed on and said on the console, every run, with what the country's
engine does with it (the Canadian pool holds it; the US lots leave it out,
as their gains file says). A line a person wrote stops `--strict`, which
says how to clear it (fold it into a fill of the same day, or remove it),
and is a run problem (`tt-dust`: `books_state` and the checklist's
run-clean step say the books are not clean). A line `tjs crypto-sends`
writes (a send that arrived short by under 1e-9 units: its network fee)
names the send, and neither stops on it (lib/tt_dust; pipeline/diagnostics
`_echo_tt_dust`). `tjs check-tt` gives the run's answer, a US project's
lines under a heading of their own (lib/check_tt). An export's row under
1e-9 units stays a parse artefact, refused by the row check as before
(lib/brokerages/schema `_dust_trade`).

All data synthetic: the made-up coin ZZC and share ZZQ.TO, made-up Kraken
ledger ids.
"""
import json
import re
import tempfile
import unittest
from pathlib import Path

from _support.cli_inproc import inproc
from _support.suite_projects import accounts_files_project
from taxjson.lib import tt_format as TT
from taxjson.lib.brokerages.schema import validate_transactions
from taxjson.lib.tt_dust import dust_lines

_DUST = "a trade of 5e-10 units of {sym}, under 1e-09 units (the least a broker's row is booked with)"


def _tt(sym, cur="CAD"):
    """TJ-5997's book (a 50.00 loss, its replacement bought back the next
    day, sold in July), the rebuy written as four fills of 5e-10 units."""
    return (f"BUYSELL 2025-01-06 10:00:00 {sym} 0.000001 {cur} 100000000 100.00 0\n"
            f"BUYSELL 2025-04-01 10:00:00 {sym} -0.000001 {cur} 50000000 50.00 0\n"
            + "".join(f"BUYSELL 2025-04-02 10:00:0{i} {sym} 0.0000000005 {cur} 50000000 "
                      f"0.025 0\n" for i in range(4))
            + f"BUYSELL 2025-07-10 10:00:00 {sym} -0.000000002 {cur} 100000000 0.20 0\n")


def _project(td, *, sym="ZZC", country="canada"):
    acct = "crypto" if sym == "ZZC" else "margin"
    cur = "CAD" if country == "canada" else "USD"
    root = accounts_files_project(td, country=country, accounts={acct: "taxable"},
                                  files={f"{acct}/hand.tt": _tt(sym, cur)},
                                  settings='local_timezone = "America/Toronto"')
    if acct == "crypto":
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text() + "crypto = true\n")
    return root


def _total(root, acct):
    code, out, err = inproc(root, "sum")
    assert code == 0, out + err
    return next(ln.split() for ln in out.splitlines() if ln.split()[:1] == [acct])[-1]


class TestCoinFillsUnderABillionth(unittest.TestCase):
    """TJ-6007's repro, a Canadian crypto account: booked, and each line said."""

    def test_booked_and_each_line_said(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td)
            code, out, err = inproc(root, "run", "--no-input")
            self.assertEqual(code, 0, out + err)
            for n in (3, 4, 5, 6):
                self.assertIn(f"inputs/crypto/hand.tt:{n}: {_DUST.format(sym='ZZC')} — check "
                              f"the quantity: 'BUYSELL 2025-04-02 10:00:0{n - 3} ZZC", err)
            self.assertEqual(err.count("Booked as written: the pool holds a coin to its own "
                                       "zero. `tjs run --strict` stops on it."), 1, err)
            # The sort stage's row check says nothing the run does not do.
            said = "".join(f.read_text() for f in [*(root / "work").glob("*.diag"),
                                                   root / "reports" / "crypto.sum"])
            self.assertNotIn("cannot be booked", said)
            # Booked: the one-fill book's figure (TJ-5997), the denial on the fills.
            self.assertEqual(_total(root, "crypto"), "-49.90")

    def test_strict_stops_on_them(self):
        with tempfile.TemporaryDirectory() as td:
            code, out, err = inproc(_project(td), "run", "--no-input", "--strict")
        self.assertEqual(code, 1, out + err)
        self.assertIn("--strict: crypto: inputs/crypto/hand.tt has 4 trade(s) under 1e-09 units "
                      "(warning above) — aborting", err)
        self.assertIn(f"inputs/crypto/hand.tt:3: {_DUST.format(sym='ZZC')}", err)
        # How to clear it, a line a person wrote.
        self.assertIn("Fold each into a fill of the same day (its units and its total added to "
                      "that line's: no cent moves), or remove its line.", " ".join(err.split()))

    def test_folded_into_one_fill_it_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td)
            tt = root / "inputs" / "crypto" / "hand.tt"
            lines = tt.read_text().splitlines()
            tt.write_text("\n".join(lines[:2] + [
                "BUYSELL 2025-04-02 10:00:00 ZZC 0.000000002 CAD 50000000 0.10 0"] + lines[6:])
                + "\n")
            code, out, err = inproc(root, "run", "--no-input", "--strict")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(_total(root, "crypto"), "-49.90")


class TestUsCoinFillsUnderABillionth(unittest.TestCase):
    """The US lots leave such a row out (their own zero, 1e-8): the line
    is said with that, once, and `--strict` stops on it."""

    def test_said_as_left_out(self):
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, country="usa")
            code, out, err = inproc(root, "run", "--no-input")
            self.assertEqual(code, 0, out + err)
            self.assertIn(f"inputs/crypto/hand.tt:6: {_DUST.format(sym='ZZC')}", err)
            self.assertEqual(err.count("Not booked: the US lots leave out a row this small, its "
                                       "money too"), 1, err)
            self.assertNotIn("Booked as written", err)
            code, out, err = inproc(root, "run", "--no-input", "--strict")
            self.assertEqual(code, 1, out + err)
            self.assertIn("--strict: crypto: inputs/crypto/hand.tt has 4 trade(s) under 1e-09 "
                          "units", err)
            # A fold keeps the line under the lots' 1e-8: the real units alone.
            self.assertIn("Enter each trade with its real units.", err)
            self.assertNotIn("Fold", err)
            self.assertNotIn("no cent moves", err)
            self.assertEqual(inproc(root, "run", "--no-input")[0], 0)
            code, out, err = inproc(root, "check-tt", "--json")
        state = json.loads(out)["books_state"]
        self.assertEqual([p["kind"] for p in state["problems"]], ["tt-dust"], state)
        self.assertIn("— enter each trade with its real units", state["problems"][0]["text"])
        self.assertNotIn("no cent moves", state["problems"][0]["text"])


class TestShareTradesUnderABillionth(unittest.TestCase):
    """A share trade under 1e-9 units is under the share pool's zero (a
    millionth): no direction, refused; it was booked with no word."""

    def test_refused_naming_the_line(self):
        with tempfile.TemporaryDirectory() as td:
            code, out, err = inproc(_project(td, sym="ZZQ.TO"), "run", "--no-input")
        self.assertEqual(code, 1, out + err)
        self.assertIn("hand.tt:3: a trade of quantity 0 (5e-10 units of ZZQ.TO: under 1e-09 "
                      "units, and at or under the books' zero for ZZQ.TO, 1e-06) — it has no "
                      "direction (buy or sell is the quantity's sign) and cannot be booked: "
                      "correct the quantity, or delete the line: "
                      "'BUYSELL 2025-04-02 10:00:00 ZZQ.TO 0.0000000005", out + err)

    def test_a_line_of_0_units_too(self):
        # Booked before, a validation ERROR in the merged books that the
        # default run passed at exit 0 (the --strict test's input).
        with tempfile.TemporaryDirectory() as td:
            root = accounts_files_project(
                td, files={"margin/hand.tt": "BUYSELL 2025-03-01 09:30:00 ZZQ.TO 0 CAD 5.0 0.0\n"},
                settings='local_timezone = "America/Toronto"')
            code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 1, out + err)
        self.assertIn("hand.tt:1: a trade of quantity 0 (0 units of ZZQ.TO: under 1e-09 units, "
                      "and at or under the books' zero for ZZQ.TO, 1e-06) — it has no direction",
                      out + err)
        self.assertNotIn("validation ERROR", out + err)

    def test_tjs_opening_writes_none(self):
        # Its read-back applies the .tt reader's check: the file the next
        # run refuses is never written (TJ-0317).
        with tempfile.TemporaryDirectory() as td:
            root = accounts_files_project(Path(td) / "p")
            pos = Path(td) / "positions.toml"
            pos.write_text('[meta]\nas_of = "2025-01-01"\n[[holding]]\nsymbol = "ZZQ.TO"\n'
                           'quantity = 0.0000000005\ncurrency = "CAD"\ntotal_cost = 1\n')
            code, out, err = inproc(root, "opening", "margin", str(pos))
            self.assertEqual(code, 1, out + err)
            self.assertIn("an OPENING line would not read back: opening_2025-01-01.tt:7: a trade "
                          "of quantity 0 (5e-10 units of ZZQ.TO: under 1e-09 units",
                          " ".join(err.split()))
            self.assertEqual(sorted(p.name for p in (root / "inputs" / "margin").iterdir()), [])


class TestOneRuleForEveryReader(unittest.TestCase):
    """The .tt reader and the row check (the parse's and the sort stage's)
    give one answer for one quantity."""

    def _row(self, sym, qty, source="hand.tt"):
        return {"id": "t1", "action": "BUYSELL", "date": "2025-04-02", "time": "10:00:00",
                "symbol": sym, "account": "crypto", "currency": "CAD", "quantity": qty,
                "price": 50000000.0, "net_amount": 0.025, "fee": 0.0,
                "source": source, "line": 3}

    def test_the_row_check(self):
        errors, warnings = validate_transactions([self._row("ZZC", 5e-10)])
        self.assertEqual(errors, [])
        self.assertEqual([w for w in warnings if "units of ZZC" in w],
                         [f"ATTENTION: hand.tt line 3: BUYSELL ZZC 2025-04-02: "
                          f"{_DUST.format(sym='ZZC')} — check the quantity"])
        # At or under the security's own zero: no direction; and an
        # export's row under 1e-9 units, whatever the security (a parse
        # artefact: refused as before).
        for sym, qty, source in (("ZZQ.TO", 5e-10, "hand.tt"), ("ZZC", 1e-15, "hand.tt"),
                                 ("ZZC", 1e-16, "hand.tt"), ("ZZC", 0.0, "hand.tt"),
                                 ("ZZC", 5e-10, "ib.csv"), ("ZZC", 5e-10, "")):
            errors, warnings = validate_transactions([self._row(sym, qty, source)])
            self.assertEqual(len(errors), 1, (sym, qty, source))
            self.assertIn("a trade of quantity 0 (under 1e-09 units) — it has no direction",
                          errors[0])
            self.assertEqual([w for w in warnings if "units of" in w], [], (sym, qty, source))
        # 1e-9 units and over: neither, whatever the security's zero.
        for sym, qty in (("ZZC", 2e-9), ("ZZQ.TO", 1e-7)):
            errors, warnings = validate_transactions([self._row(sym, qty)])
            self.assertEqual(errors, [], (sym, qty))
            self.assertEqual([w for w in warnings if "units of" in w], [], (sym, qty))

    def test_the_tt_reader(self):
        with tempfile.TemporaryDirectory() as td:
            tt = Path(td) / "hand.tt"
            tt.write_text("BUYSELL 2025-04-02 10:00:00 ZZC 0.0000000000000001 CAD 1 0.00 0\n")
            with self.assertRaisesRegex(ValueError, r"hand\.tt:1: a trade of quantity 0 \(1e-16 "
                                                    r"units of ZZC: under 1e-09 units, and at or "
                                                    r"under the books' zero for ZZC, 1e-15\)"):
                TT.tt_to_json(tt, "crypto", equity=False)

    def test_the_run_reads_the_tt_stage_lines(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "crypto_x.json"
            said = f"{_DUST.format(sym='ZZC')} — check the quantity"
            out.with_name(out.name + ".diag").write_text(
                f"warning: hand.tt:3: {said}: 'BUYSELL ...'\n"
                f"note: {said}\n"
                f"warning: hand.tt:4: a trade of 2e-09 units of ZZC: 'BUYSELL ...'\n")
            got = dust_lines(out)
        self.assertEqual(got, [("hand.tt:3", f"{said}: 'BUYSELL ...'")])


class TestCheckTtGivesTheRunsAnswer(unittest.TestCase):
    """`tjs check-tt` reads a line as the run does: a coin's fill a
    warning, a share's an error (it said every line parsed)."""

    def test_coin_and_share(self):
        with tempfile.TemporaryDirectory() as td:
            code, out, err = inproc(_project(td), "check-tt", "--json")
        self.assertEqual(code, 0, out + err)
        doc = json.loads(out)
        self.assertEqual((doc["errors"], doc["warnings"]), (0, 4), doc)
        self.assertEqual([(p["severity"], p["line"]) for p in doc["problems"]],
                         [("warning", n) for n in (3, 4, 5, 6)])
        self.assertTrue(doc["problems"][0]["message"].startswith(_DUST.format(sym="ZZC")),
                        doc["problems"][0])
        with tempfile.TemporaryDirectory() as td:
            code, out, err = inproc(_project(td, sym="ZZQ.TO"), "check-tt", "--json")
        self.assertEqual(code, 1, out + err)
        doc = json.loads(out)
        self.assertEqual([(p["severity"], p["line"]) for p in doc["problems"]],
                         [("error", n) for n in (3, 4, 5, 6)])
        self.assertTrue(doc["problems"][0]["message"].startswith(
            "a trade of quantity 0 (5e-10 units of ZZQ.TO: under 1e-09 units, and at or under "
            "the books' zero for ZZQ.TO, 1e-06)"), doc["problems"][0])

    def test_a_us_projects_lines_headed_as_not_booked(self):
        # The US lots leave such a row out: not "lines the run books as
        # written" (the Canadian heading).
        with tempfile.TemporaryDirectory() as td:
            root = _project(td, country="usa")
            code, out, err = inproc(root, "check-tt")
            self.assertEqual(code, 0, out + err)
            self.assertIn("WARNINGS — lines the run does not book (4)", out)
            self.assertNotIn("lines the run books as written", out)
            # The four lines are no rows of the books: the lots leave them out.
            self.assertIn("CHECK TT — 7 lines in 1 file (3 rows of the books", out)
            code, out, err = inproc(root, "check-tt", "--json")
        doc = json.loads(out)
        self.assertEqual(doc["warnings"], 4)
        self.assertEqual((doc["rows"], doc["files"][0]["rows"]), (3, 3))
        self.assertTrue(doc["problems"][0]["message"].startswith(
            f"{_DUST.format(sym='ZZC')}, not booked: the US lots leave out a row this small, its "
            f"money too — enter the trade with its real units: 'BUYSELL"), doc["problems"][0])
        with tempfile.TemporaryDirectory() as td:
            code, out, err = inproc(_project(td), "check-tt")
        self.assertIn("WARNINGS — lines the run books as written (4)", out)
        self.assertNotIn("does not book", out)
        self.assertIn("CHECK TT — 7 lines in 1 file (7 rows of the books", out)


class TestTheBooksStateSaysIt(unittest.TestCase):
    """A hand line under 1e-9 units is a run problem (`tt-dust`), as
    `--strict` stops on it: `books_state` and the checklist's run-clean
    step say the books are not clean."""

    def test_books_state_and_run_clean(self):
        from datetime import date

        import tomllib
        from taxjson.lib import checklist as cl
        with tempfile.TemporaryDirectory() as td:
            root = _project(td)
            code, out, err = inproc(root, "run", "--no-input")
            self.assertEqual(code, 0, out + err)
            code, out, err = inproc(root, "check-tt", "--json")
            state = json.loads(out)["books_state"]
            ctx = cl.Ctx(root=root, cfg=tomllib.loads((root / "taxjson.toml").read_text()),
                          year=2025, today=date(2026, 3, 1),
                          run_sub=lambda argv, timeout=900: (0, "", ""))
            res = cl.d_run_clean(ctx)
        self.assertFalse(state["clean"], state)
        self.assertEqual([p["kind"] for p in state["problems"]], ["tt-dust"], state)
        self.assertEqual(res.status, "attention", res.detail)
        self.assertIn("4 .tt trade(s) under 1e-09 units: inputs/crypto/hand.tt:3, "
                      "inputs/crypto/hand.tt:4, inputs/crypto/hand.tt:5, inputs/crypto/hand.tt:6 — "
                      "fold each into a fill of the same day", res.detail)


# A send from Kraken that arrived on the other account short by 5e-10 ZZC,
# the coins first bought by a .tt line.
_LEDGER_HEAD = "txid,refid,time,type,subtype,aclass,asset,wallet,amount,fee,balance\n"
_SENT = (_LEDGER_HEAD
         + "LA1AAA,RA1,2025-01-05 12:00:00,deposit,,currency,ZZC,spot,100,0,100\n"
         + "LB1BBB,RB1,2025-03-04 12:00:00,withdrawal,,currency,ZZC,spot,-50.0000000005,0,"
           "49.9999999995\n")
_ARRIVED = _LEDGER_HEAD + "LC1CCC,RC1,2025-03-04 12:10:00,deposit,,currency,ZZC,spot,50,0,50\n"


class TestTheLineCryptoSendsWrites(unittest.TestCase):
    """`tjs crypto-sends` writes the network fee of a send that arrived
    short by 5e-10 units (5e-10 ZZC): its warning names the send it comes
    from, and `--strict` does not stop on a line the run writes again on
    every run."""

    def test_named_and_passed(self):
        with tempfile.TemporaryDirectory() as td:
            root = accounts_files_project(
                td, accounts={"crypto": "taxable", "wallet": "taxable"},
                settings='local_timezone = "America/Toronto"',
                files={"crypto/kr_ledgers.csv": _SENT, "wallet/kr2_ledgers.csv": _ARRIVED,
                       "crypto/buy.tt": "BUYSELL 2025-01-02 12:00:00 ZZC 100 CAD 100 10000 0\n"})
            toml = root / "taxjson.toml"
            toml.write_text(toml.read_text().replace(
                'type = "taxable"\n', 'type = "taxable"\ncrypto = true\n'))
            code, out, err = inproc(root, "run", "--no-input")
            fee = re.search(r"the network fee (kr-\S+-fee) hidden", out + err).group(1)
            code, out, err = inproc(root, "crypto-sends", "crypto", "--set", f"{fee}=fee",
                                    "--price", "100")
            self.assertEqual(code, 0, out + err)
            code, out, err = inproc(root, "run", "--no-input", "--strict")
            self.assertEqual(code, 0, out + err)
            written = (root / "inputs" / "crypto" / "crypto_sends.tt").read_text()
            self.assertIn("ZZC -0.0000000005 CAD 100", written)
            flat = " ".join(err.split())
            self.assertIn("crypto_sends.tt:11: a trade of 5e-10 units of ZZC, under 1e-09 units "
                          "(the least a broker's row is booked with): the line `tjs crypto-sends` "
                          f"writes for {fee}: network fee — Kraken withdrawal 2025-03-04", flat)
            self.assertIn("50 arrived on Kraken — its units are the send's shortfall", flat)
            self.assertIn("Booked as written: the pool holds a coin to its own zero.", flat)
            self.assertNotIn("check the quantity", flat)
            self.assertNotIn("stops on it", flat)
            # Nor is it a problem of the books' state.
            code, out, err = inproc(root, "check-tt", "--json")
            self.assertNotIn("tt-dust", [p["kind"] for p in
                                         json.loads(out)["books_state"]["problems"]], out)
            # `tjs check-tt` names the send too, not a quantity to check.
            code, out, err = inproc(root, "check-tt")
        flat = " ".join(out.split())
        self.assertIn("inputs/crypto/crypto_sends.tt:11: a trade of 5e-10 units of ZZC, under "
                      "1e-09 units (the least a broker's row is booked with): the line `tjs "
                      f"crypto-sends` writes for {fee}: network fee", flat)
        self.assertNotIn("check the quantity", flat)


class TestAHandCopyOfTheSendsFile(unittest.TestCase):
    """A file that starts with the generated mark but is not the one `tjs
    crypto-sends` writes (a copy kept by hand) is a person's: `--strict`
    stops on its line, the books are not clean, and its warning is a hand
    line's."""

    def test_a_hand_line(self):
        from taxjson.lib.crypto_sends import GENERATED_MARK
        with tempfile.TemporaryDirectory() as td:
            root = _project(td)
            tt = root / "inputs" / "crypto" / "hand.tt"
            tt.write_text(GENERATED_MARK + "\n" + tt.read_text())
            code, out, err = inproc(root, "run", "--no-input", "--strict")
            self.assertEqual(code, 1, out + err)
            self.assertIn("--strict: crypto: inputs/crypto/hand.tt has 4 trade(s) under 1e-09 "
                          "units", err)
            self.assertIn(f"inputs/crypto/hand.tt:4: {_DUST.format(sym='ZZC')} — check the "
                          f"quantity", err)
            self.assertNotIn("crypto-sends", err)
            self.assertEqual(inproc(root, "run", "--no-input")[0], 0)
            code, out, err = inproc(root, "check-tt", "--json")
        self.assertEqual([p["kind"] for p in json.loads(out)["books_state"]["problems"]],
                         ["tt-dust"], out)

if __name__ == "__main__":
    unittest.main()
