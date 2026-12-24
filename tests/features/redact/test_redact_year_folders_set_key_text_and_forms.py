"""GitHub issues #22, #26, #27, #29 (synthetic data only).

- #22: `tjs redact` of a year folder with shared exports copies the
  year's taxjson.toml, ticker.map and tobase.map: an account id found
  only in the config (account, broker_accounts, query_id), a denylist /
  --also match found only in a project file, and contact details in
  their comments are redacted too, with the same placeholder as the
  exports, and `--check` reports them. A single-folder project's
  exports get the config's ids too.
- #26: project_layout.set_key_text replaces (or comments out) the WHOLE
  value of a key — a multi-line array or string included; redact,
  align and migrate --to-years write a taxjson.toml that reads.
- #27: `new-year` knows a quoted (`[accounts."margin-main"]`) or
  hyphenated (`[accounts.margin-main]`) account table.
- #29: cra_slips._read_capped's one deadline covers the reading AND the
  process's exit.

Formerly: test_fix_issues_cfg
"""
import signal
import subprocess
import sys
import unittest
from pathlib import Path

from _style import CapturedWidth
from _support.years_multi_projects import multi, run_ok, single, tjs

from taxjson.lib import project_layout as PL
import tomllib

_WIDTH = CapturedWidth()

IB = "U5550001"                                     # pii-ok
BROKER = "55500001"                                 # pii-ok
QUERY = "555123"                                    # pii-ok


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


def _year(extra_account: str = "", tail: str = "") -> Path:
    """A shared-exports project's 2024 folder whose margin account
    carries `extra_account` lines."""
    top = multi("canada", years=(2024,))
    y = top / "2024"
    t = (y / "taxjson.toml").read_text().replace(
        '[accounts.margin]\ntype = "taxable"\n',
        '[accounts.margin]\ntype = "taxable"\n' + extra_account)
    (y / "taxjson.toml").write_text(t + tail)
    return y


def _all_text(folder: Path) -> str:
    return "\n".join(p.read_text(errors="replace") for p in
                     sorted(folder.rglob("*")) if p.is_file())


class TestRedactProjectFiles(unittest.TestCase):
    """#22."""

    def test_config_only_ids(self):
        y = _year(f'account = "{IB}"\nbroker_accounts = ["{BROKER}"]\n'
                  f'query_id = "{QUERY}"\n')
        # Each file's counts: --details (docs/output-style.md, Essentials
        # first; the default view has the totals).
        r = tjs("-C", str(y), "redact", "--check", "--details")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("Nothing to redact", r.stdout)
        self.assertIn("taxjson.toml: 3 account ids", r.stdout)
        r = tjs("-C", str(y), "redact")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        red = y / "inputs_redact"
        text = (red / "taxjson.toml").read_text()
        for v in (IB, BROKER, QUERY):
            self.assertNotIn(v, _all_text(red))
            self.assertNotIn(v, r.stdout + r.stderr)
        acct = tomllib.loads(text)["accounts"]["margin"]
        self.assertTrue(acct["account"].startswith("U999"), acct)
        self.assertRegex(acct["broker_accounts"][0], r"^9990\d{4}$")
        run_ok(self, red)

    def test_config_id_matches_the_exports_placeholder(self):
        # The same id in an export's comment and in broker_accounts: one
        # placeholder, so the copy's broker_accounts still names the
        # copy's statements.
        y = _year(f'broker_accounts = ["{BROKER}"]\n')
        tt = y.parent / "inputs" / "margin" / "trades.tt"
        tt.write_text(f"# account {BROKER}\n" + tt.read_text())
        r = tjs("-C", str(y), "redact")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        red = y / "inputs_redact"
        ph = tomllib.loads((red / "taxjson.toml").read_text())[
            "accounts"]["margin"]["broker_accounts"][0]
        self.assertIn(f"# account {ph}",
                      (red / "inputs" / "margin" / "trades.tt").read_text())
        self.assertNotIn(BROKER, _all_text(red))

    def test_also_matches_only_in_project_files(self):
        y = _year(tail="# Synthetic Secret Marker\n")
        (y / "ticker.map").write_text(
            "# Synthetic Secret Marker\nGLOBAL QZA.TO QZB.TO\n")
        (y / "tobase.map").write_text("# Synthetic Secret Marker\n")
        r = tjs("-C", str(y), "redact", "--check", "--details", "--also",
                "Synthetic Secret Marker")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("taxjson.toml: 1 denylist / --also match", r.stdout)
        self.assertIn("ticker.map: 1 denylist / --also match", r.stdout)
        r = tjs("-C", str(y), "redact", "--also", "Synthetic Secret Marker")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        red = y / "inputs_redact"
        self.assertNotIn("Secret", _all_text(red))
        self.assertIn("GLOBAL QZA.TO QZB.TO", (red / "ticker.map").read_text())
        tomllib.loads((red / "taxjson.toml").read_text())

    def test_comment_text(self):
        y = _year(tail=f"# questions: jane.sample@example.org, "
                       f"phone 416-555-0199\n# old IB account {IB}\n")
        (y / "ticker.map").write_text(
            f"# from Questrade {BROKER}, ask jane.sample@example.org\n"
            "GLOBAL QZA.TO QZB.TO\n")
        r = tjs("-C", str(y), "redact")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        red = y / "inputs_redact"
        out = _all_text(red)
        for v in ("jane.sample", "416-555-0199", IB, BROKER):
            self.assertNotIn(v, out)
        self.assertIn("GLOBAL QZA.TO QZB.TO", (red / "ticker.map").read_text())

    def test_rule_lines_are_not_read_as_names(self):
        # A map's rule lines are settings, not an export: no name or
        # address heuristics on them.
        y = _year()
        rules = "GLOBAL QZA.TO QZB.TO\nGLOBAL ZZA ZZB.TO\n"
        (y / "ticker.map").write_text(rules)
        r = tjs("-C", str(y), "redact", "--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Nothing to redact", r.stdout)

    def test_single_folder_config_ids_reach_the_exports(self):
        root = single("canada", 2024)
        t = (root / "taxjson.toml").read_text().replace(
            '[accounts.margin]\ntype = "taxable"\n',
            f'[accounts.margin]\ntype = "taxable"\n'
            f'broker_accounts = ["{BROKER}"]\n')
        (root / "taxjson.toml").write_text(t)
        tt = root / "inputs" / "margin" / "trades.tt"
        tt.write_text(f"# statement {BROKER} Synthetic Secret Marker\n"
                      + tt.read_text())
        r = tjs("-C", str(root), "redact", "--check", "--also",
                "Synthetic Secret Marker")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        r = tjs("-C", str(root), "redact", "--also",
                "Synthetic Secret Marker")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = _all_text(root / "inputs_redact")
        self.assertNotIn(BROKER, out)
        self.assertNotIn("Secret", out)

    def test_invalid_copy_is_refused(self):
        # An --also pattern that breaks the copied configuration: refused,
        # nothing written.
        y = _year()
        r = tjs("-C", str(y), "redact", "--also", r"\[accounts")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("would not read", r.stdout + r.stderr)
        self.assertFalse((y / "inputs_redact").exists())


_QT_HEAD = ("Transaction Date,Settlement Date,Action,Symbol,Description,"
            "Quantity,Price,Gross Amount,Commission,Net Amount,Currency,"
            "Activity Type,Account #,Account Type\n")
# A Questrade option row whose description reads like a street address
# ("<strike> <NAME> SQUARE"): synthetic.
_QT_ROWS = (
    "2026-03-02,2026-03-03,Buy,,CALL QZP 09/18/26 40 QZERO SQUARE TONTINE "
    "WE ACTED AS AGENT,2,1.40,-280.00,-9.95,-289.95,USD,Trades,"
    "55500001,Individual RRSP\n"                       # pii-ok
    "2026-06-01,2026-06-02,Sell,,CALL QZP 09/18/26 40 QZERO SQUARE TONTINE "
    "WE ACTED AS AGENT,-2,2.00,400.00,-9.95,390.05,USD,Trades,"
    "55500001,Individual RRSP\n")                      # pii-ok


def _qt_parse(path: Path):
    import contextlib
    import io
    from taxjson.parsers.registry import parser_class
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        return parser_class("questrade")().parse_file(path)


class TestRedactKeepsNumbers(unittest.TestCase):
    """The coordinator's follow-up to #22: an option description that
    looks like an address is not one, and a redacted export whose
    parsed numbers differ from the original's is never published."""

    def _project(self) -> Path:
        root = single("canada", 2026)
        (root / "inputs" / "margin" / "questrade.csv").write_text(
            _QT_HEAD + _QT_ROWS)
        return root

    def test_strike_and_name_are_not_an_address(self):
        from taxjson.bin import taxjson_redact as R
        rep = R.Report()
        line = "CALL QZP 09/18/26 40 QZERO SQUARE TONTINE WE ACTED AS AGENT"
        self.assertEqual(R._redact_contact(line, rep), line)
        self.assertEqual(rep.addresses, 0)
        self.assertEqual(R._redact_contact("QZP 18SEP26 40 Pine Square",
                                           R.Report()),
                         "QZP 18SEP26 40 Pine Square")
        # A real address is still one.
        rep = R.Report()
        self.assertEqual(R._redact_contact("Mail: 40 Pine Square", rep),
                         "Mail: REDACTED")
        self.assertEqual(rep.addresses, 1)

    def test_redacted_copy_parses_to_the_same_numbers(self):
        root = self._project()
        r = tjs("-C", str(root), "redact")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        red = root / "inputs_redact" / "margin" / "questrade.csv"
        self.assertIn("40 QZERO SQUARE", red.read_text())
        a = _qt_parse(root / "inputs" / "margin" / "questrade.csv")
        b = _qt_parse(red)
        self.assertEqual(len(a), len(b))
        for x, y in zip(a, b):
            for k in ("quantity", "price", "net_amount", "multiplier",
                      "symbol"):
                self.assertEqual(x.get(k), y.get(k), k)

    def test_a_changed_number_is_refused(self):
        root = self._project()
        r = tjs("-C", str(root), "redact", "--also", r"1\.40")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("margin/questrade.csv", r.stderr)
        self.assertIn("nothing written", r.stderr)
        self.assertFalse((root / "inputs_redact").exists())
        r = tjs("-C", str(root), "redact", "--check", "--also", r"1\.40")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        # One FILE too.
        src = root / "inputs" / "margin" / "questrade.csv"
        r = tjs("redact", str(src), "--also", r"1\.40")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("questrade.csv", r.stderr)
        self.assertFalse(list(src.parent.glob("*.redacted.*")))
        # A rate in a description is no number the parser reads: fine.
        r = tjs("redact", str(src), "--also", "TONTINE")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


_MULTI = """\
[settings]
year = 2024  # the tax year
note = \"\"\"
a line with ] and # and key = 1
\"\"\"
lit = '''
x = ]
'''

[accounts."margin-main"]
type = "taxable"
holdings = [
  "holdings/a.toml",  # the first
  "holdings/b]#.toml",
]
# a comment that stays

[accounts.tfsa]
type = "sheltered"
"""


class TestSetKeyText(unittest.TestCase):
    """#26."""

    def test_multiline_array_replaced(self):
        out = PL.set_key_text(_MULTI, ("accounts", "margin-main", "holdings"),
                              ["holdings/c.toml"])
        doc = tomllib.loads(out)
        self.assertEqual(doc["accounts"]["margin-main"]["holdings"],
                         ["holdings/c.toml"])
        self.assertEqual(doc["accounts"]["tfsa"]["type"], "sheltered")
        self.assertIn("# a comment that stays", out)
        self.assertNotIn("b]#.toml", out)

    def test_multiline_array_removed(self):
        out = PL.set_key_text(_MULTI, "accounts.margin-main.holdings", None)
        doc = tomllib.loads(out)
        self.assertNotIn("holdings", doc["accounts"]["margin-main"])
        self.assertIn('#   "holdings/b]#.toml",', out)
        self.assertEqual(doc["settings"]["note"],
                         "a line with ] and # and key = 1\n")

    def test_multiline_strings(self):
        out = PL.set_key_text(_MULTI, "settings.note", "short")
        doc = tomllib.loads(out)
        self.assertEqual(doc["settings"]["note"], "short")
        self.assertEqual(doc["settings"]["lit"], "x = ]\n")
        out = PL.set_key_text(out, "settings.lit", None)
        doc = tomllib.loads(out)
        self.assertNotIn("lit", doc["settings"])
        self.assertEqual(doc["settings"]["year"], 2024)
        # A key that only looks set inside a string is not one.
        out = PL.set_key_text(_MULTI, "settings.key", 2)
        self.assertEqual(tomllib.loads(out)["settings"]["key"], 2)

    def test_new_key_in_a_quoted_table(self):
        out = PL.set_key_text(_MULTI, "accounts.margin-main.plan", "x")
        doc = tomllib.loads(out)
        self.assertEqual(doc["accounts"]["margin-main"]["plan"], "x")
        out = PL.set_key_text(_MULTI, ("accounts", "new.one", "type"),
                              "taxable")
        self.assertEqual(tomllib.loads(out)["accounts"]["new.one"]["type"],
                         "taxable")

    def test_redact_multiline_holdings(self):
        y = _year('holdings = [\n  "holdings/demo.toml",\n]\n')
        (y / "holdings").mkdir()
        (y / "holdings" / "demo.toml").write_text(
            '[meta]\nas_of = "2024-12-31"\n\n[[holding]]\n'
            'symbol = "QZQ.TO"\nquantity = 1\n')
        r = tjs("-C", str(y), "redact")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = tomllib.loads((y / "inputs_redact" / "taxjson.toml")
                            .read_text())
        self.assertEqual(doc["accounts"]["margin"]["holdings"],
                         ["holdings/demo.toml"])

    def test_align_multiline_value(self):
        top = multi("canada", years=(2024, 2025))
        for y, v in (("2024", '[\n  "USD",\n  "EUR",\n]'),
                     ("2025", '[\n  "USD",\n]')):
            p = top / y / "taxjson.toml"
            p.write_text(p.read_text().replace(
                'source_currencies = ["USD"]', f"source_currencies = {v}"))
        r = tjs("-C", str(top / "2025"), "align", "--from", "2024",
                "--write", "--all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = tomllib.loads((top / "2025" / "taxjson.toml").read_text())
        self.assertEqual(doc["settings"]["source_currencies"],
                         ["USD", "EUR"])

    def test_migrate_to_years_multiline_holdings(self):
        root = single("canada", 2024)
        (root / "holdings").mkdir()
        (root / "holdings" / "demo.toml").write_text("[meta]\n")
        p = root / "taxjson.toml"
        p.write_text(p.read_text().replace(
            '[accounts.margin]\ntype = "taxable"\n',
            '[accounts.margin]\ntype = "taxable"\nholdings = [\n'
            '  "inputs/margin/x.toml",\n  "holdings/demo.toml",\n]\n'))
        r = tjs("-C", str(root), "migrate", "--to-years")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = tomllib.loads((root / "2024" / "taxjson.toml").read_text())
        # (holdings/ stays at the top, every year's: backlog TJ-5367)
        self.assertEqual(doc["accounts"]["margin"]["holdings"],
                         ["../inputs/margin/x.toml", "../holdings/demo.toml"])


class TestNewYearHeaders(unittest.TestCase):
    """#27: through the real new-year command."""

    def _new_year(self, header: str) -> str:
        top = multi("canada", years=(2024,))
        p = top / "2024" / "taxjson.toml"
        p.write_text(p.read_text().replace(
            "[accounts.margin]\n",
            "[estimate]\nother_income = 5\n\n"
            f"{header}\n").replace(
            'type = "taxable"\n',
            'type = "taxable"\nholdings = ["../2024/holdings/old.toml"]\n',
            1))
        r = tjs("-C", str(top), "new-year", "2025")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return (top / "2025" / "taxjson.toml").read_text()

    def _check(self, text: str, name: str) -> None:
        doc = tomllib.loads(text)
        acct = doc["accounts"][name]
        self.assertEqual(acct["type"], "taxable")
        self.assertNotIn("holdings", acct)
        self.assertIn('# holdings = ["../2024/holdings/old.toml"]', text)
        self.assertNotIn("estimate", doc)

    def test_quoted_account_table(self):
        self._check(self._new_year('[accounts."margin-main"]'),
                    "margin-main")

    def test_hyphenated_account_table(self):
        self._check(self._new_year("[accounts.margin-main]"), "margin-main")

    def test_spaced_dotted_header(self):
        self._check(self._new_year("[ accounts . 'margin' ]  # main"),
                    "margin")


def _child(code: str) -> "subprocess.Popen":
    return subprocess.Popen([sys.executable, "-c", code],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)


class TestReadCapped(unittest.TestCase):
    """#29. One deadline covers the reading and the child's exit. What a
    10-second bound on the call stood for (backlog TJ-5710), read from the
    waits instead of timed: `_read_capped` runs on a clock of the test's
    own (it starts at T0 and moves by the time each wait took), and every
    wait it makes while the child runs, before it is killed, is handed a
    timeout that ends by T0 + `timeout`: a deadline of any other length, a
    wait given a budget of its own, or an unbounded wait fails, however
    fast or loaded the machine. Each child sleeps 30 seconds: one that
    ends killed (SIGKILL) was stopped, not waited for; one waited for
    would have ended on its own, exit 0."""

    T0 = 1000.0

    def _read(self, p, cap, timeout):
        """`_read_capped(p, cap, timeout)` on the test's clock: its result;
        the waits are checked against the deadline here."""
        import threading
        import time
        from unittest import mock
        from taxjson.lib.cra_slips import _read_capped
        real_now, real_join = time.monotonic, threading.Thread.join
        real_wait, real_kill = p.wait, p.kill
        clock, waits, killed = [self.T0], [], []

        def waited(how, timeout_given, call):
            # (a wait for a child already killed, or reaped, is its
            # reaping: no part of the deadline)
            if not killed and p.returncode is None:
                waits.append((how, clock[0], timeout_given))
            start = real_now()
            try:
                return call()
            finally:
                clock[0] += real_now() - start

        def join(thread, timeout=None):
            return waited("join", timeout, lambda: real_join(thread, timeout))

        def wait(timeout=None):
            return waited("wait", timeout, lambda: real_wait(timeout=timeout))

        def kill():
            killed.append(True)
            return real_kill()
        with mock.patch.object(time, "monotonic", lambda: clock[0]), \
                mock.patch.object(threading.Thread, "join", join), \
                mock.patch.object(p, "wait", wait), mock.patch.object(p, "kill", kill):
            got = _read_capped(p, cap, timeout)
        self.assertTrue(waits)
        for how, at, given in waits:
            self.assertIsNotNone(given, f"an unbounded {how} while the child runs")
            self.assertLessEqual(at + given, self.T0 + timeout + 1e-9,
                                 f"a {how} that ends past the deadline: {waits}")
        return got

    def test_child_closes_stdout_then_runs_on(self):
        p = _child("import os, time; os.close(1); time.sleep(30)")
        out = self._read(p, 100, 0.5)
        self.assertEqual(out, (None, False))
        self.assertEqual(p.returncode, -signal.SIGKILL)     # killed and reaped
        self.assertTrue(p.stdout.closed)

    def test_blocked_reader(self):
        p = _child("import time; time.sleep(30)")
        self.assertEqual(self._read(p, 100, 0.5), (None, False))
        self.assertEqual(p.returncode, -signal.SIGKILL)
        self.assertTrue(p.stdout.closed)

    def test_oversize_output(self):
        p = _child("import sys, time\nsys.stdout.write('x' * 300000)\n"
                   "sys.stdout.flush()\ntime.sleep(30)")
        out, over = self._read(p, 1000, 20)
        self.assertTrue(over)
        self.assertEqual(len(out), 1000)
        self.assertEqual(p.returncode, -signal.SIGKILL)
        self.assertTrue(p.stdout.closed)

    def test_normal_exit(self):
        p = _child("print('slip')")
        self.assertEqual(self._read(p, 1000, 20), (b"slip\n", False))
        self.assertEqual(p.returncode, 0)
        self.assertTrue(p.stdout.closed)


if __name__ == "__main__":
    unittest.main()
