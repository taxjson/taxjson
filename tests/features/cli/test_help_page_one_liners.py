"""The grouped help page lists each command on one line; each command's
own -h carries the fuller text (owner request, docs refresh 2026-10).

Formerly: test_fix_docs_refresh"""
import argparse
import contextlib
import io
import re
import unittest

from taxjson.cli.parser import _build_parser
from taxjson.lib.country import COMMAND_COUNTRY

# _CappedHelpFormatter's widest page (78 columns) less argparse's 2-column
# margin, less the help column (max_help_position 24).
_HELP_WIDTH = 78 - 2 - 24
# Words for things that are gone: "phantoms" (now missing history), the
# web UI and `serve`, the GUI, the Seeking Alpha / FastGraph exports.
# (`migrate` still names the removed TradingView export's leftover file.)
_STALE = re.compile(r"\b(phantoms?|web ui|serve|seeking ?alpha|fastgraphs?|"
                    r"gui|portoml)\b", re.I)


def _subparsers():
    _p, sub = _build_parser()
    return sub, {a.dest: a for a in sub._choices_actions}


class TestOneLineHelp(unittest.TestCase):

    def test_every_one_liner_fits_one_line(self):
        _sub, acts = _subparsers()
        for name, act in acts.items():
            owner = COMMAND_COUNTRY.get(name)
            marker = {"canada": "(Canada) ", "usa": "(USA) "}.get(owner, "")
            line = marker + (act.help or "")
            with self.subTest(command=name):
                self.assertTrue(act.help, "no one-liner")
                self.assertLessEqual(len(line), _HELP_WIDTH, line)
                self.assertNotIn("\n", act.help)

    def test_every_command_has_a_fuller_description(self):
        sub, acts = _subparsers()
        for name, act in acts.items():
            desc = sub.choices[name].description or ""
            with self.subTest(command=name):
                self.assertGreater(len(desc), len(act.help or ""),
                                   "the -h text should say more than "
                                   "the one-liner")

    def test_no_stale_wording(self):
        sub, acts = _subparsers()
        for name, act in acts.items():
            sp = sub.choices[name]
            texts = [act.help or "", sp.description or ""] + [
                a.help for a in sp._actions
                if a.help and a.help is not argparse.SUPPRESS]
            with self.subTest(command=name):
                self.assertIsNone(_STALE.search(" ".join(texts)))



class TestHiddenFlags(unittest.TestCase):
    """TJ-5639: each flag hidden from help is here, with why it is hidden; a
    new one fails until it is. `tjs carryover`'s `--filed-net` and
    `--on-books` were close-year's and the estimate's hand-off, a flag that
    changed the ledger's figure; the ledger takes them as arguments now
    (cli/carry_ledger `_ledger_doc`), and `tjs carryover` refuses them.
    `tjs estimate --federal-only` was close-year's hand-off to its nested
    estimate; close-year passes it as an argument (cli/estimate
    `_estimate_doc`, TJ-5915), and `tjs estimate` refuses it."""

    HIDDEN = {
        # Old spellings refused with the one to use (exit 2), no figure.
        ("checklist", "--skip"),
        ("find-missing-history", "--gen-phantoms"),
    }

    def test_each_hidden_flag_is_declared(self):
        sub, _acts = _subparsers()
        hidden = {(name, a.option_strings[0]) for name, sp in sub.choices.items()
                  for a in sp._actions if a.help is argparse.SUPPRESS and a.option_strings}
        self.assertEqual(hidden, self.HIDDEN)

    def test_carryover_takes_no_figure_flag(self):
        p, _sub = _build_parser()
        for flag in ("--on-books", "--filed-net=-30.0"):
            with self.subTest(flag=flag):
                _args, extra = p.parse_known_args(["carryover", "--json", flag])
                self.assertEqual(extra, [flag])

    def test_estimate_takes_no_federal_only_flag(self):
        # An unrecognized argument: argparse's usage error, exit 2 (TJ-5915).
        p, _sub = _build_parser()
        _args, extra = p.parse_known_args(["estimate", "--json", "--federal-only"])
        self.assertEqual(extra, ["--federal-only"])
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            p.parse_args(["estimate", "--json", "--federal-only"])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("unrecognized arguments: --federal-only", err.getvalue())


if __name__ == "__main__":
    unittest.main()
