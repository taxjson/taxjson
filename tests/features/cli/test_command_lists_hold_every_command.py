"""TJ-5675: every list of command names holds every command of
cli/parser `_COMMAND_GROUPS`, or says why it leaves one out. A command
added to the parser fails here, naming each list that has not decided
about it: a mistyped account given to an account-taking command left out
of the dispatcher's check gave an empty report at exit 0 (A2-0684), and
the version command `default` was left out of the unlogged commands
(lib/command_log `UNLOGGED`, now derived from lib/versions `MANAGER_CMDS`).

Each list: its members, and the commands it leaves out, by reason. A reason
whose commands another checked table names is derived from it: a command
that reads one year's books (cli/books_state `BOOKS_STATE`, not NONE; its
own test holds every command to an entry; `update-tobase-map`, which reads
every year's, and `format-map`, which reads them in one mode, are named
as before), a command with no ACCOUNT positional (the parser). The others
are named here.

A list's complement is never a reason: its members and "every other
command" cover every command whatever the list holds, so such a list could
not fail (the review of TJ-5739, 2026-12-11). `_lists()` builds its one
parser-decided reason from the command set it is given, and
`test_a_new_command_fails_each_list` gives it one with a new command, which
every list but `_ACCOUNT_ARG_CMDS` (the parser decides it) must fail.

The dispatcher's exceptions to a house default (TJ-5739): `_DECISION_WRITERS`
(the note after a decision saved into the shared exports) is held here, the
commands that write nothing there named by hand. `_OWN_MESSAGES` (messages
never folded into a count line), and `_refuse_newer_projects`'
`_OWN_SETTING_WARNINGS` and `_EVERY_YEARS_REQUIREMENT`, are exceptions to a
default every other command gets, not a decision each makes: each is pinned
by what it does (`TestTheDefaults`).

Not lists of commands, so not held here: lib/checklist `SLOW` and
`STEP_RULES` (checklist step ids). Held elsewhere: `BOOKS_STATE`
(tests/features/run/test_stale_books_one_table.py) and the `--json`
schemas (tests/test_json_contract.py)."""
import argparse
import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from typing import Dict, FrozenSet, Iterable
from unittest import mock

from _support.cli_inproc import inproc
from _tmpfiles import private_dir
from taxjson.cli import books_state as BS
from taxjson.cli import main as cli_main
from taxjson.cli import parser
from taxjson.lib import command_log, country, requires, versions
from taxjson.lib import out as _out
from taxjson.pipeline import config

ALL = frozenset(c for _title, names in parser._COMMAND_GROUPS for c in names)
# The commands that check books they read, yet need no one year's project:
# named in each list as before, each for its reason.
NOT_ONE_YEARS = {
    "update-tobase-map": "reads the books of every year sharing its tobase.map, from the "
                         "folder holding the years too (backlog TJ-5804)",
    "format-map": "reads books only to move a dated RENAME line; a ticker.map of its own "
                  "is all it needs (backlog TJ-5821)",
}
# A command that reads one year's books: it needs that year's project.
BOOKS = frozenset(c for c, r in BS.BOOKS_STATE.items() if r.state != BS.NONE) - set(NOT_ONE_YEARS)
# The release and version commands: they read the installs or a git
# checkout, never a tax project.
RELEASE = frozenset(cli_main._RELEASE_CMDS)
READS_BOOKS = "reads one year's books (its BOOKS_STATE entry is not NONE)"


def _names(text: str) -> FrozenSet[str]:
    return frozenset(text.split())


def _account_positional() -> FrozenSet[str]:
    """The commands whose parser takes an ACCOUNT positional (`account`,
    or `items`: accounts and symbols in any order)."""
    _p, sub = parser._build_parser()
    return frozenset(name for name, sp in sub.choices.items()
                     if any(not a.option_strings and a.dest in ("account", "items")
                            for a in sp._actions))


# The commands that write a file into an account's folder of the exports
# every year shares, and say so themselves (TJ-5739; fetch, of the downloads
# its fetcher hands back, TJ-5914; run, of an election answered at its
# prompt, the note `elections --set` says, TJ-5951).
SAYS_SHARED_WRITE = _names("opening format-map find-missing-history fetch run")
# The command that makes a new project's folders, which no other year reads
# yet (TJ-5739).
NEW_PROJECT = _names("init")


# The list whose reasons the parser gives: a command added to the parser with
# no ACCOUNT positional needs no decision there (one with an ACCOUNT
# positional is undecided until named).
PARSER_DECIDES = frozenset({"cli/main.py _ACCOUNT_ARG_CMDS"})


# Each list: (its members, {why a command is left out: the commands}).
# `commands`: the parser's commands, of which the parser-decided reason is
# built (`test_a_new_command_fails_each_list` adds one).
def _lists(commands: FrozenSet[str] = ALL) -> Dict[str, tuple]:
    takes_account = _account_positional()
    return {
        "cli/main.py _DECISION_WRITERS": (frozenset(cli_main._DECISION_WRITERS), {
            "writes a file into the shared exports and says so itself, naming the filed "
            "years it does not reach (cli/common `_shared_inputs_note`; run, of an election "
            "answered at its prompt, lib/project_layout `shared_decision_note`)":
                SAYS_SHARED_WRITE,
            "moves a project into year folders or converts its files, saying what stays "
            "shared by every year": _names("migrate"),
            "makes a new project's folders, which no other year reads yet": NEW_PROJECT,
            "reads no project (cli/main `_PROJECTLESS_CMDS`): no exports to write "
            "into": frozenset(cli_main._PROJECTLESS_CMDS),
            "writes a redacted copy beside the input file it is given, which the run warns "
            "of and does not read": _names("redact"),
            "saves no decision or input into an account's folder of the shared exports (a "
            "year's own folders, work/, reports/ or none)": _names(
                "align amt audit buy-check carryover cash ccd-sum check-dates check-filed "
                "check-tt checklist clean close-year compare compare-versions dil dil-sum "
                "div-estimate divs divs-sum edge-cases estimate events fees fees-sum "
                "form-export format fx-cash gains gains-base gains-cra handoff harvest "
                "instalments journals leaps leaps-sum list losers new-year option-boundary "
                "option-yield plot-tax rebuy reconcile-slips renames roc roc-sum "
                "sanity sell-check shares slip-audit snapshot spinoffs splits staking "
                "staking-sum stats stress sum t1135 technicals ticker-map tips trades "
                "trades-sum transfers unclose-year update-tobase-map wash-radar wash-sales "
                "watch win-rates winners years"),
        }),
        "cli/parser.py _DETAILS_CMDS": (parser._DETAILS_CMDS, {
            "a release or version command: no project's report": RELEASE,
            "a help page, printed whole": _names("help tax-logic"),
            "its default view is the whole report: nothing is kept back for --details": _names(
                "align cash ccd-sum check-tt dil dil-sum divs divs-sum events fees fetch "
                "format-map gains leaps leaps-sum losers option-yield plot-tax roc roc-sum "
                "shares snapshot trades trades-sum watch win-rates winners"),
        }),
        "cli/main.py _YEARS_ROOT_CMDS": (cli_main._YEARS_ROOT_CMDS, {
            READS_BOOKS: BOOKS,
            "works on one year's project: refused in the folder of the years, naming "
            "them": _names("checklist align format format-map fetch elections run "
                           "crypto-sends opening unclose-year compare-versions"),
        }),
        "cli/main.py _NO_PROJECT_CMDS": (cli_main._NO_PROJECT_CMDS, {
            READS_BOOKS: BOOKS,
            "needs a project: refused in a folder that is none": _names(
                "align format fetch elections run crypto-sends opening "
                "unclose-year compare-versions"),
        }),
        "cli/main.py _PROJECTLESS_CMDS": (cli_main._PROJECTLESS_CMDS, {
            READS_BOOKS: BOOKS,
            "reads or makes a project: one that needs a newer taxjson stops it": _names(
                "checklist init years new-year align format format-map migrate fetch "
                "elections update-tobase-map run clean crypto-sends opening "
                "unclose-year compare-versions redact"),
        }),
        "cli/main.py _LINK_CHECK_FREE_CMDS": (cli_main._LINK_CHECK_FREE_CMDS, {
            READS_BOOKS: BOOKS,
            "reads or writes the project's folders: one linked out of it stops it": _names(
                "checklist years new-year align format format-map migrate fetch elections "
                "update-tobase-map run clean crypto-sends opening unclose-year "
                "compare-versions"),
        }),
        "cli/main.py _NO_FOLDER_NEEDED_CMDS": (cli_main._NO_FOLDER_NEEDED_CMDS, {
            READS_BOOKS: BOOKS,
            "-C must name a folder that exists": _names(
                "checklist years new-year align format format-map migrate fetch elections "
                "update-tobase-map run clean crypto-sends opening unclose-year "
                "tax-logic compare-versions"),
        }),
        "cli/main.py _LEGACY_FILES_FREE_CMDS": (cli_main._LEGACY_FILES_FREE_CMDS, {
            READS_BOOKS: BOOKS,
            "reads the project: an old per-purpose file stops it, naming `tjs "
            "migrate`": _names("years new-year align format format-map fetch elections "
                               "update-tobase-map run clean crypto-sends opening "
                               "unclose-year compare-versions redact"),
            # (it reads no project, help's page does not stop, but it is
            # stopped there as it always was)
            "stopped by one too, though it reads no project": _names("tax-logic"),
        }),
        "cli/main.py _ACCOUNT_ARG_CMDS": (cli_main._ACCOUNT_ARG_CMDS, {
            "takes no ACCOUNT positional (the parser)": commands - takes_account,
            "checks the name against taxjson.toml's [accounts] itself (exit 1 or 2)": _names(
                "cash check-tt crypto-sends div-estimate elections fetch opening sanity "
                "slip-audit transfers"),
            "refuses a name with no books of its own in work/, `check the name` "
            "(exit 1 or 2)": _names(
                "ccd-sum dil dil-sum divs divs-sum events fees fees-sum find-missing-history "
                "gains gains-base gains-cra list renames roc roc-sum staking staking-sum sum "
                "trades trades-sum wash-sales"),
            "reads a name that is no account as a symbol and says it matched nothing "
            "(`--json`: unmatched_symbols, unmatched_underlyings)": _names(
                "option-yield win-rates"),
        }),
        "lib/command_log.py UNLOGGED": (command_log.UNLOGGED, {
            READS_BOOKS: BOOKS,
            "a project's command: what it showed is kept in the project's logs/ "
            "(outside a project nothing is written)": _names(
                "checklist init years new-year align format format-map migrate fetch "
                "elections update-tobase-map run clean crypto-sends opening "
                "unclose-year tax-logic"),
        }),
        "lib/versions.py MANAGER_CMDS": (frozenset(versions.MANAGER_CMDS), {
            READS_BOOKS: BOOKS,
            "runs in the copy in use (TAXJSON_VERSION names it), not the manager": _names(
                "checklist init years new-year align format format-map migrate fetch "
                "elections update-tobase-map run clean crypto-sends opening "
                "unclose-year tax-logic deploy parser-check redact help"),
        }),
        "pipeline/config.py _ZONE_FREE_CMDS": (frozenset(config._ZONE_FREE_CMDS), {
            READS_BOOKS: BOOKS,
            "where it reads taxjson.toml, a crypto project with no local_timezone stops "
            "it, naming the key": _names(
                "checklist years new-year align fetch elections update-tobase-map run "
                "clean crypto-sends opening unclose-year tax-logic channels deploy "
                "parser-check promote install versions use default upgrade uninstall "
                "compare-versions redact"),
        }),
        "lib/country.py COMMAND_COUNTRY (whole commands and variants)": (
            frozenset(k.split(":")[0] for k in country.COMMAND_COUNTRY), {
                "both countries: the project's country picks the law and the words": _names(
                    "checklist init years new-year align format format-map migrate fetch "
                    "elections ticker-map run compare snapshot clean find-missing-history "
                    "opening div-estimate estimate fx-cash option-yield plot-tax stats sum "
                    "win-rates list shares technicals stress cash dil divs events fees gains "
                    "gains-base leaps roc staking trades transfers ccd-sum dil-sum divs-sum "
                    "fees-sum leaps-sum losers roc-sum staking-sum trades-sum winners "
                    "wash-radar buy-check sell-check rebuy harvest tips watch "
                    "reconcile-slips carryover close-year unclose-year check-filed handoff "
                    "audit wash-sales tax-logic edge-cases check-dates check-tt sanity "
                    "journals renames spinoffs splits compare-versions redact help"),
                "a release or version command: no tax law": RELEASE,
            }),
    }


class TestEveryListHoldsEveryCommand(unittest.TestCase):

    def _complete(self, name: str, members: Iterable[str],
                  out: Dict[str, FrozenSet[str]], commands: FrozenSet[str] = ALL) -> None:
        members = frozenset(members)
        self.assertLessEqual(members, commands, f"{name}: not a command")
        for reason, cmds in out.items():
            self.assertTrue(reason.strip() and cmds, f"{name}: an empty reason or group")
            self.assertLessEqual(cmds, commands, f"{name}: {reason}: not a command")
        seen: Dict[str, int] = {}
        for group in [members, *out.values()]:
            for c in group:
                seen[c] = seen.get(c, 0) + 1
        self.assertEqual(sorted(c for c, n in seen.items() if n > 1), [],
                         f"{name}: in it and left out, or left out twice")
        self.assertEqual(sorted(commands - set(seen)), [],
                         f"{name}: add each to the list, or to a reason here for leaving it out")

    def test_each_list(self):
        for name, (members, out) in _lists().items():
            with self.subTest(name):
                self._complete(name, members, out)

    def test_the_commands_that_read_books_with_no_one_years_project(self):
        # Each checks the books it reads, and runs where no year's project is.
        for c in NOT_ONE_YEARS:
            self.assertNotEqual(BS.BOOKS_STATE[c].state, BS.NONE)
            self.assertIn(c, cli_main._NO_PROJECT_CMDS)

    def test_the_account_check_reads_an_account_positional(self):
        # Each command the dispatcher checks takes the account it checks.
        self.assertLessEqual(cli_main._ACCOUNT_ARG_CMDS, _account_positional())

    def test_the_derived_lists(self):
        # One rule each, not a second hand copy.
        self.assertEqual(cli_main._EVERY_YEARS_REQUIREMENT,
                         cli_main._YEARS_ROOT_CMDS | {"align"})
        self.assertEqual(command_log.UNLOGGED,
                         frozenset({"help", "redact", "deploy", "parser-check"})
                         | frozenset(versions.MANAGER_CMDS))
        self.assertIn("default", command_log.UNLOGGED)      # the copy that left it out
        self.assertEqual(cli_main._LINK_CHECK_FREE_CMDS,
                         cli_main._PROJECTLESS_CMDS | {"init", "redact"})
        self.assertEqual(cli_main._NO_PROJECT_CMDS,
                         cli_main._YEARS_ROOT_CMDS | {"checklist", "format-map"})
        self.assertLessEqual(RELEASE, cli_main._YEARS_ROOT_CMDS & cli_main._PROJECTLESS_CMDS
                             & cli_main._NO_FOLDER_NEEDED_CMDS
                             & cli_main._LEGACY_FILES_FREE_CMDS)

    def test_a_new_command_fails_each_list(self):
        # A command added to the parser: each list names it as undecided, but
        # the one the parser decides, whose reason takes it in (it has no
        # ACCOUNT positional).
        commands = ALL | {"zz-new"}
        lists = _lists(commands)
        self.assertLessEqual(PARSER_DECIDES, set(lists))
        for name, (members, out) in lists.items():
            with self.subTest(name):
                if name in PARSER_DECIDES:
                    self._complete(name, members, out, commands)
                    continue
                with self.assertRaises(AssertionError) as cm:
                    self._complete(name, members, out, commands)
                self.assertIn("'zz-new'", str(cm.exception))

    def test_each_default_names_commands_it_reaches(self):
        # The exceptions to a default (`TestTheDefaults`): commands, each one
        # the default reaches. A command with no --details is never folded,
        # and `_refuse_newer_projects` returns before its warnings for one
        # that reads no project.
        self.assertLessEqual(cli_main._OWN_MESSAGES, parser._DETAILS_CMDS)
        self.assertLessEqual(cli_main._OWN_SETTING_WARNINGS,
                             ALL - cli_main._PROJECTLESS_CMDS)
        self.assertLessEqual(cli_main._EVERY_YEARS_REQUIREMENT, ALL)


def _toml(year: int, extra: str = "") -> str:
    """A made-up Canadian project's taxjson.toml."""
    return (f'[settings]\ncountry = "canada"\nyear = {year}\n{extra}\n'
            f'[accounts.margin]\ntype = "taxable"\n')


def _newer_than_this() -> str:
    """A version this taxjson is older than (lib/requires)."""
    have = requires.version_tuple(requires.running_version() or "0.0.0") or (0, 0, 0)
    top = max(have, requires.newest_read())
    return f"{top[0]}.{top[1]}.{top[2] + 1}"


class TestTheDefaults(unittest.TestCase):
    """The dispatcher's exceptions to a default (TJ-5739), each pinned by what
    it does: a command it names does not do what every other command does, and
    one it leaves out does. A new command gets the default."""

    def test_check_filed_s_messages_are_never_folded(self):
        # `_OWN_MESSAGES`: check-filed's DRIFTED figures are its report, each
        # shown. A command left out that takes --details (sum) says the third
        # message of a kind as a count line in its default view shown to a
        # person (cli/main `_brief_messages`, lib/out `concise_show`).
        def shown(cmd: str) -> str:
            buf = io.StringIO()
            args = argparse.Namespace(cmd=cmd, details=False, json=False)
            with mock.patch.dict(os.environ, {"TAXJSON_WIDTH": "100"}), \
                    mock.patch.dict(_out._FOLD, clear=True), \
                    mock.patch.object(sys, "__stderr__", buf), \
                    contextlib.redirect_stderr(buf):
                with cli_main._brief_messages(args):
                    for sym in ("ZZQA", "ZZQB", "ZZQC"):
                        _out.warn(f"{sym}.TO: a made-up filed figure moved",
                                  prog=f"tjs {cmd}")
            return buf.getvalue()
        filed = shown("check-filed")
        self.assertEqual(filed.count("a made-up filed figure moved"), 3, filed)
        self.assertNotIn("more like", filed)
        self.assertIn('Info: 1 more like "Warning: ZZQA.TO', shown("sum"))

    def test_init_is_not_warned_of_a_key_it_does_not_read(self):
        # `_OWN_SETTING_WARNINGS`: init over a taxjson.toml refuses the file
        # (or replaces it, with --force), never warning of a key in it this
        # taxjson does not read. A command left out (sum) warns of it, once.
        root = Path(private_dir()) / "p"
        (root / "inputs" / "margin").mkdir(parents=True)
        (root / "taxjson.toml").write_text(_toml(2025, "zz_bogus_key = 1\n"))
        said = "unknown [settings] key 'zz_bogus_key' is ignored"
        code, o, err = inproc(root.parent, "init", "--country", "canada", "--single",
                              "--year", "2025", str(root))
        self.assertNotEqual(code, 0, o + err)
        self.assertNotIn(said, o + err)
        _code, o, err = inproc(root, "sum")
        self.assertEqual((o + err).count(said), 1, o + err)

    def test_align_checks_the_years_beside_its_own(self):
        # `_EVERY_YEARS_REQUIREMENT`: align, in a year folder with a
        # taxjson.toml of its own, compares it with another year's, so a year
        # beside it that needs a newer taxjson stops it. A command left out
        # (sum) checks its own project's requirement only.
        newer = _newer_than_this()
        top = Path(private_dir()) / "taxes"
        (top / "inputs" / "margin").mkdir(parents=True)
        for y, extra in ((2024, ""), (2025, f'requires_taxjson = ">={newer}"\n')):
            (top / str(y)).mkdir()
            (top / str(y) / "taxjson.toml").write_text(
                _toml(y, 'inputs_dir = "../inputs"\n' + extra))
            (top / str(y) / "ticker.map").write_text("")
        stop = f"2025/ needs taxjson {newer} or newer"
        code, o, err = inproc(top / "2024", "align", "--from", "2025")
        self.assertEqual(code, 2, o + err)
        self.assertIn(stop, err)
        _code, o, err = inproc(top / "2024", "sum")
        self.assertNotIn(stop, o + err)


if __name__ == "__main__":
    unittest.main()
