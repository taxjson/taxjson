"""The other split reading said beside the books changes nothing the run
writes or decides (CA-CORP-12, US-CORP-13; backlog TJ-6145, TJ-6305,
TJ-6310, TJ-6311).

`tjs run` with the check against the same run with it switched off
(pipeline/stages `_say_split_readings` a no-op): every byte of work/ and
reports/ but the check's own state (work/split_readings.state, its record,
reports/run_summary.json's `split_readings`), the exit code, the console
with the check's lines taken out, the filed gain and the readiness record
but its new advisories, at the captured width, a terminal's and with
`--details`. A fault in the check is one Warning that it could not run; the
run goes on as computed. The state is read only as the last full run's: a
file it read changed since, or the state itself, and nothing is read; a full
run removes the last run's first, so one that runs no pass across accounts
leaves none. A project it has nothing to say of gains no byte: no state,
no record, no run summary key, and `tjs clean`, `tjs snapshot --json` and
`tjs compare-versions`'s file comparison answer as without the check.

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tax_rules import rule
from taxjson.rules import ids as R
from _support.corp_split_books import OWN, run_books, run_kept, same_console, snapshot

Q, Z = "ZZQ.TO", "ZZR.TO"
NEW = ("split-reading", "pool-gap")


def _buy(day, qty, price=10, sym=Q, cur="CAD"):
    return f"BUYSELL {day} 10:00:00 {sym} {qty} {cur} {price} {-qty * price} 0\n"


def _split(day, ratio, old=Q, new=Q):
    return f"SPLIT {day} 00:00:00 {old} {new} {ratio}\n"


BOOKS = {
    "two ratios (TJ-6145)": (
        {"aaa/a.tt": _buy("2025-01-07", 25) + _split("2025-02-03", 1.48)
         + _buy("2025-03-03", -37, 8),
         "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-03", 1.5)
         + _buy("2025-03-03", -15, 8)}, None),
    "two days (TJ-6305)": (
        {"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 2)
         + _buy("2025-03-03", -20, 6),
         "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-05", 3)
         + _buy("2025-03-03", -30, 6)}, None),
    "a late copy (TJ-6310)": (
        {"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 1.5)
         + _buy("2025-03-03", -15, 8),
         "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-12", 1.5)
         + _buy("2025-03-03", -15, 8)}, None),
    "a ticker change (TJ-6311)": (
        {"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 2)
         + _split("2025-02-06", 1, Q, Z) + _buy("2025-03-03", -20, 6, Z),
         "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-06", 1, Q, Z)
         + _split("2025-02-10", 2, Z, Z) + _buy("2025-03-03", -20, 6, Z)}, None),
    "a registered account's units": (
        {"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 2)
         + _buy("2025-03-03", -20, 8),
         "tfs/t.tt": _buy("2025-01-09", 10) + _split("2025-02-12", 2)},
        {"aaa": "taxable", "tfs": "sheltered"}),
    "one split two brokers": (
        {"aaa/a.tt": _buy("2025-01-07", 10) + _split("2025-02-03", 2)
         + _buy("2025-03-03", -20, 8),
         "bbb/b.tt": _buy("2025-01-09", 10) + _split("2025-02-05", 2)
         + _buy("2025-03-03", -20, 8)}, None),
}


def _off():
    return mock.patch("taxjson.pipeline.stages._say_split_readings",
                      lambda *a, **k: None)


class _Own(Exception):
    """An error class of taxjson's own kind: one deriving straight from
    Exception, as base code the check calls may raise."""


def _base_advisories(r):
    return [a for a in r.advisories or [] if a.get("kind") not in NEW]


class TestTheCheckChangesNoByte(unittest.TestCase):

    def _same(self, on, off, what):
        self.assertEqual(on.code, off.code, what)
        self.assertEqual(sorted(on.files), sorted(off.files), what)
        for rel in on.files:
            self.assertEqual(on.files[rel], off.files[rel], f"{what}: {rel}")
        self.assertTrue(same_console(on.out, off.out), f"{what}:\n{on.out}\n----\n{off.out}")
        self.assertTrue(same_console(on.err, off.err), f"{what}:\n{on.err}\n----\n{off.err}")
        self.assertEqual((on.gain, on.complete, on.issues), (off.gain, off.complete, off.issues),
                         what)
        self.assertEqual(_base_advisories(on), _base_advisories(off), what)

    @rule(R.CA_CORP_12)
    def test_the_captured_console(self):
        for what, (files, accounts) in BOOKS.items():
            with self.subTest(what):
                on = run_books(files, accounts=accounts)
                with _off():
                    off = run_books(files, accounts=accounts)
                # (the one split two brokers report alike: nothing to say, no state)
                self.assertEqual(on.state is None, what == "one split two brokers", what)
                self.assertIsNone(off.state, what)
                self._same(on, off, what)

    @rule(R.CA_CORP_12)
    def test_a_terminal_and_details(self):
        for what in ("two ratios (TJ-6145)", "a late copy (TJ-6310)",
                     "a registered account's units"):
            files, accounts = BOOKS[what]
            for env in ({"TAXJSON_WIDTH": "100"}, {"TAXJSON_WIDTH": "120"}):
                with self.subTest(what, env=env):
                    on = run_books(files, accounts=accounts, env=env)
                    with _off():
                        off = run_books(files, accounts=accounts, env=env)
                    self._same(on, off, what)

    @rule(R.CA_CORP_12)
    def test_details_at_a_terminal(self):
        files, accounts = BOOKS["two days (TJ-6305)"]
        env = {"TAXJSON_WIDTH": "100"}

        def details(root):
            from _support.cli_inproc import inproc_let_go
            got.append(inproc_let_go(root, "run", "--no-input", "--details", env=env))
        got = []
        run_books(files, accounts=accounts, keep=details)
        with _off():
            run_books(files, accounts=accounts, keep=details)
        (c1, o1, e1), (c2, o2, e2) = got
        self.assertIn("Warning: ZZQ.TO: split rows of 2025-02-03 (aaa x2) and 2025-02-05 (bbb x3)",
                      o1)
        self.assertEqual(c1, c2)
        self.assertTrue(same_console(o1, o2), f"{o1}\n----\n{o2}")
        self.assertTrue(same_console(e1, e2))

    @rule(R.US_CORP_13)
    def test_a_us_project(self):
        files = {k: v.replace(" CAD ", " USD ").replace(".TO", "")
                 for k, v in BOOKS["two ratios (TJ-6145)"][0].items()}
        on = run_books(files, country="usa")
        with _off():
            off = run_books(files, country="usa")
        self.assertIn("ZZQ: split rows of 2025-02-03", on.out)
        self._same(on, off, "usa")


def _unstamped(text):
    doc = json.loads(text)
    for k in ("folder", "name", "reports_folder", "taken"):
        doc.pop(k, None)
    return doc


# The final review's h31 and h32 (made up): the splits of two securities read two ways beside one sale
# with no purchase (h32: and one sale at an unknown cost); at width 80 the base's block is 5 and 6 text lines.
_H31 = {"aaa/a.tt": "BUYSELL 2025-01-07 10:00:00 ZZQ.TO 10 CAD 10 -100.00 0\n"
                    "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 2\n"
                    "BUYSELL 2025-06-03 10:00:00 ZZQ.TO -5 CAD 4 20.00 0\n"
                    "BUYSELL 2025-01-07 10:00:00 ZZR.TO 25 CAD 10 -250.00 0\n"
                    "SPLIT 2025-02-03 00:00:00 ZZR.TO ZZR.TO 1.48\n"
                    "BUYSELL 2025-06-03 10:00:00 ZZR.TO -5 CAD 4 20.00 0\n"
                    "BUYSELL 2025-04-01 10:00:00 ZZA.TO -5 CAD 8 40.00 0\n",
        "bbb/b.tt": "BUYSELL 2025-01-09 10:00:00 ZZQ.TO 10 CAD 10 -100.00 0\n"
                    "SPLIT 2025-02-12 00:00:00 ZZQ.TO ZZQ.TO 2\n"
                    "BUYSELL 2025-06-04 10:00:00 ZZQ.TO -5 CAD 4 20.00 0\n"
                    "BUYSELL 2025-01-09 10:00:00 ZZR.TO 10 CAD 10 -100.00 0\n"
                    "SPLIT 2025-02-03 00:00:00 ZZR.TO ZZR.TO 1.5\n"
                    "BUYSELL 2025-06-04 10:00:00 ZZR.TO -5 CAD 4 20.00 0\n"}
_H32 = dict(_H31, **{"aaa/a.tt": _H31["aaa/a.tt"] + "OPENING 2025-01-02 ZZB.TO 10 cost=unknown\n"
                                                  "BUYSELL 2025-04-02 10:00:00 ZZB.TO -5 CAD 8 40.00 0\n"})
OURS = "Warning: splits of "
WIDTHS = (80, 100, 117, 160)


def _block(console):
    """The closing block's text lines (blank lines left out), heading first;
    [] for none."""
    lines = console.split("\n")
    at = [i for i, x in enumerate(lines) if x.startswith("==> Before you trust these numbers")]
    return [x for x in lines[at[-1]:] if x.strip()] if at else []


def _text_lines(blocks):
    """render_blocks' entries as their text lines under the heading."""
    return sum(len(b) for b in blocks if not b[0].startswith("==> "))


class TestTheClosingBlock(unittest.TestCase):
    """docs/output-style.md's cap: the closing block at most six text lines
    at the width. The check's line is said only where it is one line at the
    width and the block with it stays within six text lines (lib/first_run
    `_readings_fit`, counted as render_blocks prints them, not by entries);
    else the block is the one without it. The run's console said each
    finding, and `--details` lists each in the block (TJ-6145's final
    review, P2-1)."""

    ONE = [{"symbol": Q, "text": "ZZQ.TO: split rows of 2025-02-03 (aaa x1.48, bbb x1.5): "
                                 "booked as 2 splits, may be 1"}]
    TWO = ONE + [{"symbol": Z, "text": "ZZR.TO: split rows of 2025-02-03 (aaa x2) and "
                                       "2025-02-12 (bbb x2): booked as 2 splits, may be 1"}]
    # Findings of the books' own, each one line or two at the widths.
    KEYS = {"no_purchase": [{"symbol": "ZZA", "account": "m"}],
            "no_purchase_in_sum": [{"symbol": "ZZB", "account": "m", "booked": "short-cover"}],
            "zero_cost_sold": [{"symbol": "ZZC", "account": "m"}],
            "transfer_in_no_cost": [{"symbol": "ZZD", "account": "m"}],
            "income_not_held": [{"symbol": "ZZE", "account": "m"}]}
    PLAIN = "Info: Then run `tjs checklist --run`: it checks every step and names the next one."

    def _line(self, items, w):
        """The check's closing line as render_blocks prints it at `w`."""
        import re
        from taxjson.lib import out
        from taxjson.lib import split_readings as SR
        ((kind, it),) = SR.closing_items(items, details=False)
        text = f"{kind}: {it}"
        if 0 < w < len(text):
            text = re.sub(r" \([^()]*\)(?= — )", "", text, count=1)
        return out.wrap(text, w, "", "")

    @rule(R.CA_CORP_12)
    def test_the_line_only_where_the_block_keeps_six_lines(self):
        import itertools
        from taxjson.lib import first_run as FR
        from taxjson.lib import out
        self.KEYS["no_purchase_in_sum"][0]["booked"] = FR.BOOKED_SHORT_COVER
        n, said, left = 0, 0, 0
        for k in range(len(self.KEYS) + 1):
            for keys in itertools.combinations(self.KEYS, k):
                doc = {"year": 2025, **{key: self.KEYS[key] for key in keys}}
                for w, hint, items in itertools.product(WIDTHS, (False, True), (self.ONE, self.TWO)):
                    with self.subTest(keys=keys, width=w, hint=hint, n=len(items)):
                        base = FR.render_blocks(doc, concise=True, width_=w, details_hint=hint)
                        mine = FR.render_blocks(dict(doc, split_readings=items), concise=True,
                                                width_=w, details_hint=hint)
                        ours = [b for b in mine if b[0].startswith(OURS)]
                        rest = [b for b in mine if not b[0].startswith(OURS)]
                        used = _text_lines(base) if base else len(out.wrap(self.PLAIN, w, "", ""))
                        line = self._line(items, w)
                        self.assertEqual(bool(ours), len(line) == 1 and used + 1 <= 6)
                        if ours:
                            self.assertEqual(ours, [line])
                            self.assertEqual(_text_lines(mine), used + 1)
                            self.assertLessEqual(_text_lines(mine), 6)
                            # (the base's own lines as they are; the heading the line's where
                            # the base's block has none, and its closing line where it has no block)
                            self.assertEqual([b for b in rest if not b[0].startswith("==> ")],
                                             [b for b in base if not b[0].startswith("==> ")]
                                             if base else [out.wrap(self.PLAIN, w, "", "")])
                            if base and base[0][0].startswith("==> "):
                                self.assertEqual(rest, base)
                            said += 1
                        else:
                            self.assertEqual(mine, base)
                            left += 1
                        n += 1
        self.assertEqual(n, 32 * len(WIDTHS) * 4)
        self.assertTrue(said and left, (said, left))

    @rule(R.CA_CORP_12)
    def test_h31_and_h32_at_each_width(self):
        """The final review's books on the run's console: within six text
        lines where the block without the check is, the base's lines as
        they are; at 80 columns the line, which wraps there, is left out."""
        for name, files in (("h31", _H31), ("h32", _H32)):
            for w in WIDTHS:
                env = {"TAXJSON_WIDTH": str(w)}
                with self.subTest(name, width=w):
                    on = run_books(files, env=env)
                    with _off():
                        off = run_books(files, env=env)
                    got, base = _block(on.out), _block(off.out)
                    self.assertEqual([x for x in got if not x.startswith(OURS)], base)
                    self.assertLessEqual(len(got) - 1, max(6, len(base) - 1))
                    said = [x for x in got if x.startswith(OURS)]
                    self.assertEqual(len(said), 0 if w == 80 else 1, got)
                    for x in said:
                        self.assertLessEqual(len(x), w)
                        self.assertTrue(x.endswith(" — tjs run --details"), x)

    @rule(R.CA_CORP_12)
    def test_details(self):
        """`--details` keeps each finding in the block, after the books' own."""
        from taxjson.lib import first_run as FR
        long = [ln for b in FR.render_blocks({"year": 2025, "split_readings": self.TWO},
                                             width_=0) for ln in b]
        for i in self.TWO:
            self.assertIn(f"Warning: {i['text']}", long)


class TestBesideTheOtherChecks(unittest.TestCase):
    """The closing block with the other three checks of another reading
    (lib/first_run `_checks_fit`): the call series' line (C, TJ-6246), the
    assignment check's (D, TJ-3223) and the Questrade split-row check's (B,
    TJ-5947), each in the room the ones before it leave, then the split
    readings' line in what is left. The order: the heading, the base's own
    lines, C, D, B, the split readings' line, the closing line; every line but
    the split readings' is the one the document renders without its key; the
    line, worked out here apart from the code, is said only where it is one
    line at the width and the block with it keeps within six text lines, and
    is the first to go; with --details its findings come after every other
    entry (the merge's verification, P3-1)."""

    ACCTS = ("aaa", "bbb")
    BASE = {"no_purchase": [{"symbol": "ZZA", "account": "aaa"}],
            "zero_cost_sold": [{"symbol": "ZZC", "account": "aaa"}],
            "transfer_in_no_cost": [{"symbol": "ZZD", "account": "bbb"}],
            "income_not_held": [{"symbol": "ZZE", "account": "aaa"}],
            "unchecked_accounts": [{"account": "bbb", "positions": 2}]}
    BASES = [(), ("no_purchase",), ("no_purchase", "unchecked_accounts"),
             ("no_purchase", "zero_cost_sold", "unchecked_accounts"),
             ("no_purchase", "zero_cost_sold", "transfer_in_no_cost", "unchecked_accounts"),
             tuple(BASE)]
    SYMS = ("ZZQ.TO", "ZZR.TO", "ZZS.TO")
    KIND = (("A", r"Warning: splits of \d+ securit(y|ies) booked on one of two readings"),
            ("B", r"Warning: (\[[^]]*\] )?Split: "), ("C", r"Warning: (\[[^]]+\] )?Call series: "),
            ("D", r"Warning: Assignment delivery: "), ("e", r"Info: Then "), ("h", r"==> "))

    @classmethod
    def _checks(cls, c, d, b):
        """parser_warnings with `c` losses of the call series check, `d`
        underlyings of the assignment check and `b` split-row findings, laid
        out as lib/first_run `parser_warnings` lays them."""
        a = cls.ACCTS
        cs = [{"account": a[i % 2], "text": f"call series: 0 units denied as booked, {10 + i} (50.00) "
               f"read the other way: ZZL.TO loss of 2025-02-1{i} ({a[i % 2]})."} for i in range(c)]
        ds = [{"account": a[0], "text": f"assignment delivery: ZZU{i}.TO in {a[i % 2]}: 2025 gains "
               f"220.00 booked, 370.00 the other way. Also year-end cost 420.00 or 570.00. "
               f"`tjs audit ZZU{i}.TO` shows the rows (CA-OPT-08)."} for i in range(d)]
        bs = [{"account": a[i % 2], "text": f"split: 2025-04-0{i + 1}: booked ZZV{i}.TO 100; could be "
               f"ZZV{i}.TO 150 (CA-XLIST-02)"} for i in range(b)]
        return cs + ds + [x for acct in a for x in bs if x["account"] == acct]

    def _readings(self, n):
        return None if n is None else [
            {"symbol": s, "text": f"{s}: split rows of 2025-02-03 (aaa x1.48, bbb x1.5): booked as 2 "
                                  f"splits, may be 1"} for s in self.SYMS[:n]]

    @staticmethod
    def _rule(n, w):
        """The split readings' line by the rule at `w`, as its text lines."""
        import re
        from taxjson.lib import out
        names = ", ".join(TestBesideTheOtherChecks.SYMS[:min(n, 2)]) + (f", {n - 2} more" if n > 2 else "")
        text = (f"Warning: splits of {n} {'security' if n == 1 else 'securities'} booked on one of two "
                f"readings ({names}) — tjs run --details")
        if len(text) > w:
            text = re.sub(r" \([^()]*\)(?= — )", "", text, count=1)
        return out.wrap(text, w, "", "")

    def _kind(self, entry):
        import re
        return next((k for k, rx in self.KIND if re.match(rx, entry[0])), "b")

    @rule(R.CA_CORP_12)
    def test_the_order_the_others_as_they_are_and_six_lines(self):
        import itertools
        import re
        from taxjson.lib import first_run as FR
        from taxjson.lib import out
        seen, bad = set(), []
        for keys, c, d, b in itertools.product(self.BASES, (0, 1, 2), (0, 1, 2, 4), (0, 1, 3)):
            doc = {"year": 2025, **{k: self.BASE[k] for k in keys}}
            if c or d or b:
                doc["parser_warnings"] = self._checks(c, d, b)
            for w, hint in itertools.product(WIDTHS, (False, True)):
                base = FR.render_blocks(doc, concise=True, width_=w, details_hint=hint)
                used = _text_lines(base) if base else len(out.wrap(TestTheClosingBlock.PLAIN, w, "", ""))
                for n in (1, 2, 3, None):
                    case = (keys, c, d, b, w, hint, n)
                    mine = FR.render_blocks(dict(doc, split_readings=self._readings(n)), concise=True,
                                            width_=w, details_hint=hint)
                    kinds = "".join(self._kind(e) for e in mine)
                    ours = [e for e in mine if self._kind(e) == "A"]
                    rest = [e for e in mine if self._kind(e) != "A"]
                    line = self._rule(n, w) if n else []
                    want = [line] if n and len(line) == 1 and used + 1 <= 6 else []
                    if not re.fullmatch(r"(h?b*C*D*B*A?e)?", kinds):
                        bad.append((case, "order", kinds))
                    if ours != want:
                        bad.append((case, "the line is not the rule's", want, ours))
                    # (each other line as without the key; the heading the line's where the
                    # base's block has none, and its closing line where it has no block)
                    if [e for e in rest if self._kind(e) != "h"] != (
                            [e for e in base if self._kind(e) != "h"] if base or not ours
                            else [out.wrap(TestTheClosingBlock.PLAIN, w, "", "")]):
                        bad.append((case, "another line changed", base, mine))
                    if base and base[0][0].startswith("==> ") and rest != base:
                        bad.append((case, "the heading changed", base, mine))
                    if _text_lines(mine) > max(6, _text_lines(base)) or (
                            ours and _text_lines(mine) != used + 1):
                        bad.append((case, "past six text lines", _text_lines(base), mine))
                    seen.add(("said" if ours else "room" if n and len(line) == 1 else
                              "wraps" if n else "none") + ("" if not ours else
                                                           " beside " + "".join(sorted(set(kinds) & set("BCD")))))
        self.assertEqual(bad[:3], [], f"{len(bad)} cases")
        # (said beside each check and all three, left for the room and for the wrap)
        for s in ("said beside ", "said beside B", "said beside C", "said beside D", "said beside BCD",
                  "room", "wraps", "none"):
            self.assertIn(s, seen)

    @rule(R.CA_CORP_12)
    def test_details_after_every_other_entry(self):
        import itertools
        from taxjson.lib import first_run as FR
        from taxjson.lib import out
        for keys, (c, d, b), w in itertools.product(self.BASES[::2], ((1, 0, 0), (0, 2, 0), (0, 0, 3), (2, 4, 3)),
                                                     (0, 80, 117, 160)):
            with self.subTest(keys=keys, checks=(c, d, b), width=w):
                doc = {"year": 2025, "parser_warnings": self._checks(c, d, b),
                       **{k: self.BASE[k] for k in keys}}
                base = FR.render_blocks(doc, width_=w)
                mine = FR.render_blocks(dict(doc, split_readings=self._readings(3)), width_=w)
                found = [out.wrap(f"Warning: {i['text']}", w, "", "" if w else "  ")
                         for i in self._readings(3)]
                self.assertEqual(mine, base[:-1] + found + base[-1:])


class TestAQuietProjectGainsNoByte(unittest.TestCase):
    """A project the check has nothing to say of (no finding, no pool gap,
    no fault) is byte for byte the project without it, and
    its readers answer as without it (round 2's P1-1)."""

    THEN = (("snapshot", "--json"), ("clean", "--dry-run", "--json"), ("clean", "--dry-run"),
            ("clean",))

    @rule(R.CA_CORP_12)
    def test_no_byte_and_the_readers_answer_as_before(self):
        from taxjson.lib.compare_versions import diff_runs
        for what in ("one split two brokers", "no split"):
            files = (BOOKS[what][0] if what in BOOKS else
                     {"aaa/a.tt": _buy("2025-01-07", 10) + _buy("2025-03-03", -5, 8),
                      "bbb/b.tt": _buy("2025-01-09", 10, sym=Z)})
            with self.subTest(what), tempfile.TemporaryDirectory() as td:
                on = run_kept(td, files, "on", then=self.THEN)
                with _off():
                    off = run_kept(td, files, "off", then=self.THEN)
                self.assertEqual((on.code, on.out, on.err), (off.code, off.out, off.err))
                for rel in OWN:
                    self.assertFalse(Path(on.kept, rel).exists(), rel)
                summary = json.loads(Path(on.kept, "reports", "run_summary.json").read_text())
                self.assertNotIn("split_readings", summary)
                self.assertEqual(snapshot(on.kept, whole=True), snapshot(off.kept, whole=True))
                for argv, a, b in zip(self.THEN, on.then, off.then):
                    if argv[0] == "snapshot":
                        # (the snapshot's name is the time it is taken)
                        a, b = ((c, _unstamped(o), e) for c, o, e in (a, b))
                    self.assertEqual(a, b, argv)
                self.assertEqual(on.then[-1][0], 0, on.then[-1])
                rows, left = diff_runs(on.kept, off.kept, "on", "off")
                self.assertEqual({r["status"] for r in rows}, {"identical"})
                self.assertEqual((rows, left), diff_runs(off.kept, off.kept, "on", "off"))


class TestAFaultIsOneWarning(unittest.TestCase):
    """A fault in the check: one Warning that it could not run, every byte,
    code and verdict as with the check switched off."""

    FILES = BOOKS["two ratios (TJ-6145)"][0]

    def _check(self, where, error=None, files=None):
        error = error or RuntimeError("made-up fault")
        files = files or self.FILES
        name = type(error).__name__
        text = (f"  warning: the split-reading check could not run ({name}: made-up "
                "fault); the books are as computed — tjs splits\n")

        def boom(*a, **k):
            raise error
        with mock.patch(where, boom):
            on = run_books(files)
        with _off():
            off = run_books(files)
        self.assertEqual(on.out.count(text), 1, on.out)
        self.assertNotIn("split rows of", on.out)
        # (the closing block's heading and last line are the Warning's where the run without the
        # check prints no block: `same_console`)
        rest = on.out.replace(text, "", 1)
        self.assertTrue(same_console(rest, off.out), f"{rest}\n----\n{off.out}")
        self.assertEqual((on.code, on.err), (off.code, off.err))
        for rel in off.files:
            self.assertEqual(on.files[rel], off.files[rel], rel)
        self.assertEqual((on.gain, on.complete, on.issues), (off.gain, off.complete, off.issues))
        (adv,) = [a for a in on.advisories if a["kind"] == "split-reading"]
        self.assertEqual(adv["detail"], f"the split-reading check could not run ({name}: "
                                        "made-up fault)")
        # (the closing block says nothing of a check that could not run)
        self.assertIsNone(on.summary)

    def test_the_check_raises(self):
        self._check("taxjson.lib.split_readings.analyze")

    def test_the_check_raises_where_the_pass_said_no_pool_gap(self):
        """A fault alone is something to say: the state keeps it (round 2's
        P1-1), so `tjs sum --json` says the check could not run."""
        self._check("taxjson.lib.split_readings.analyze",
                    files=BOOKS["a late copy (TJ-6310)"][0])

    def test_the_other_reading_raises(self):
        self._check("taxjson.lib.split_identity.split_events")

    def test_the_default_line_keeps_its_command(self):
        """On a terminal the fault's line is one line that ends naming its
        command, the fault itself in --details (the final review's P3-3)."""
        def boom(*a, **k):
            raise RuntimeError("made-up fault " + "x" * 60)
        want = {80: "Warning: the split-reading check could not run — tjs splits",
                117: "Warning: the split-reading check could not run; the books are as computed — "
                     "tjs splits"}
        want[100], want[160] = want[117], want[117]
        for w, line in sorted(want.items()):
            with self.subTest(width=w), mock.patch("taxjson.lib.split_readings.analyze", boom):
                on = run_books(self.FILES, env={"TAXJSON_WIDTH": str(w)})
                self.assertEqual([x for x in on.out.split("\n") if "split-reading check" in x],
                                 [line])
                self.assertLessEqual(len(line), w)

    def test_its_readers_raise(self):
        """The run's readers of the state (the closing block's line, the
        run summary's key, the state's removal at a full run's start) each
        raising an error of taxjson's own kind: the run as with the check
        off, but for the check's own Warning."""
        from taxjson.lib import records
        real = records.drop_note

        def drop(path, *a, **k):
            if Path(path).name == "split_readings.state":
                raise _Own("made-up fault")
            return real(path, *a, **k)

        def boom(*a, **k):
            raise _Own("made-up fault")
        with _off():
            off = run_books(self.FILES)
        for patch in (mock.patch("taxjson.lib.split_readings._closing_items", boom),
                      mock.patch("taxjson.lib.split_readings.summary_items", boom),
                      mock.patch.object(records, "drop_note", drop)):
            with self.subTest(patch.attribute):
                with patch:
                    on = run_books(self.FILES)
                self.assertEqual((on.code, on.err, on.gain), (off.code, off.err, off.gain))
                self.assertEqual(on.files, off.files)
                self.assertTrue(same_console(on.out, off.out), on.out)

    def test_its_own_error_part_way(self):
        """An error of taxjson's own kind raised part-way, after the
        self-check, in the comparison of the security: one Warning too."""
        self._check("taxjson.lib.split_readings._Security.compare", _Own("made-up fault"))

    FULL = ("  warning: the split-reading check could not run (OSError: made-up full "
            "disk); the books are as computed — tjs splits\n")

    def test_writing_the_state_fails(self):
        """Nothing written is no state: the run says the check could not
        run, and the readers say nothing."""
        def boom(*a, **k):
            raise OSError("made-up full disk")
        with mock.patch("taxjson.pipeline.stages._write_split_readings", boom):
            on = run_books(self.FILES)
        with _off():
            off = run_books(self.FILES)
        self.assertEqual(on.out.count(self.FULL), 1, on.out)
        self.assertIsNone(on.state)
        self.assertEqual((on.code, on.err), (off.code, off.err))
        self.assertEqual(_base_advisories(on), on.advisories)

    def test_the_states_record_fails(self):
        """A state written whose record cannot be is removed: none is left
        on disk, and the run says the check could not run; so for an error
        of taxjson's own kind."""
        from taxjson.pipeline import freshness
        real = freshness.mark_built
        with _off():
            off = run_books(self.FILES)
        for error in (OSError("made-up full disk"), _Own("made-up full disk")):
            with self.subTest(type(error).__name__):
                def mark(path, *a, **k):
                    if Path(path).name == "split_readings.state":
                        raise error
                    return real(path, *a, **k)
                left = []
                with mock.patch.object(freshness, "mark_built", mark):
                    on = run_books(self.FILES, keep=lambda root: left.append(
                        Path(root, "work", "split_readings.state").exists()))
                self.assertEqual(left, [False])
                self.assertEqual(on.out.count(self.FULL.replace(
                    "OSError", type(error).__name__)), 1, on.out)
                self.assertEqual((on.code, on.err), (off.code, off.err))
                self.assertEqual(_base_advisories(on), on.advisories)


class TestTheStateIsTheLastFullRuns(unittest.TestCase):

    FILES = BOOKS["two ratios (TJ-6145)"][0]

    def _kept(self, act):
        """`act(root, work)` after the run; then what lib/split_readings
        `read_state` gives."""
        from taxjson.lib import split_readings as SR
        got = []

        def keep(root):
            work = Path(root, "work")
            self.assertIsNotNone(SR.read_state(work))
            act(Path(root), work)
            got.append(SR.read_state(work))
        run_books(self.FILES, keep=keep)
        return got[0]

    def test_a_folder_at_its_place_is_left_as_the_base_leaves_it(self):
        """A folder where the state was (its record still there): `tjs
        clean` exits as without the check, never deleting the folder, and
        names it as one it did not write."""
        from _support.cli_inproc import inproc
        got = []

        def keep(root):
            p = Path(root, "work", "split_readings.state")
            if p.is_file():
                p.unlink()
            p.mkdir()
            code, out, err = inproc(root, "clean")
            got.append((code, p.is_dir(), "work/split_readings.state/" in err))
        run_books(self.FILES, keep=keep)
        with _off():
            run_books(self.FILES, keep=keep)
        self.assertEqual(got, [(0, True, True), (0, True, True)])

    def test_a_file_it_read_changed_since(self):
        def act(root, work):
            p = work / "aaa_gains_wash.json"
            p.write_text(p.read_text() + " ")
        self.assertIsNone(self._kept(act))

    def test_the_state_changed_since(self):
        def act(root, work):
            p = work / "split_readings.state"
            doc = json.loads(p.read_text())
            doc["passes"]["blend"]["readings"] = []
            p.write_text(json.dumps(doc))
        self.assertIsNone(self._kept(act))

    def test_a_run_that_did_not_finish(self):
        """No record vouches for the state: a run that stopped after the pass."""
        def act(root, work):
            from taxjson.pipeline import freshness
            freshness.record_path(work / "split_readings.state").unlink()
        self.assertIsNone(self._kept(act))

    def test_a_full_run_with_no_pass_across_accounts_removes_it(self):
        from _support.cli_inproc import inproc, inproc_let_go
        got = []

        def keep(root):
            toml = Path(root, "taxjson.toml")
            toml.write_text(toml.read_text().replace('type = "taxable"', 'type = "sheltered"'))
            code, _o, _e = inproc_let_go(root, "run", "--no-input")
            got.append((code, Path(root, "work", "split_readings.state").exists(),
                        json.loads(inproc(root, "sum", "--json")[1])))
        r = run_books(self.FILES, keep=keep)
        self.assertIsNotNone(r.state)
        (code, there, doc) = got[0]
        self.assertEqual((code, there), (0, False))
        self.assertEqual([a for a in (doc.get("readiness") or {}).get("advisories") or []
                          if a.get("kind") in NEW], [])


if __name__ == "__main__":
    unittest.main()
