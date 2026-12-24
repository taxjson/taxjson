"""The exit codes, the same for every command and tool: one table, named
here and nowhere else (backlog TJ-5645). docs/commands.md's "Exit codes"
table says each; tests/features/cli/test_exit_codes_are_the_table.py holds
the two equal and keeps literal exit numbers out of src/taxjson: an exit,
a code given as `code=` or a parameter's default, a tool's `main`'s
return, and a comparison that reads a code each name it from here
(backlog TJ-5891; a number another program gives, git's, is named as its).

Exit codes are a contract, as `--json` is: a code is never reused for
another meaning, and one a command gives is changed only with a line in
docs/upgrading.md. Pure: it imports nothing of taxjson."""
from typing import Dict

# 0: success.
EXIT_OK = 0
# 1: failure, or a command's finding (drift, a handoff problem, a lint hit).
EXIT_FAILURE = 1
# 2: a usage error, or a named input or output that cannot be read or
# written (missing, a directory, not UTF-8, not valid JSON), or a figure
# JSON cannot hold (NaN, an infinity) that a document would have carried,
# refused before anything is written (lib/json_input NonFiniteOutputError,
# backlog TJ-5889): `tjs run`'s and every tool's one line for it
# (lib/cli_diag; pipeline/messages `_die_input`). Told from 1 by cron and
# the checklist (re-audit A2-0164).
EXIT_INPUT = 2
# 3: corporate-action elections required and none could be asked (`tjs run
# --no-input`, no terminal): the run defers the account and lists them in
# work/pending_elections.json. Distinct from 2 so a program can branch on
# "needs a decision" vs "broken".
EXIT_ELECTIONS_REQUIRED = 3
# 130: interrupted (Ctrl-C): the shell's 128 + SIGINT.
EXIT_INTERRUPTED = 130
# 141: the reader of stdout went away (`tjs trades | head`): the shell's
# 128 + SIGPIPE, with no traceback (re-audit A2-1426 / A2-1417).
EXIT_BROKEN_PIPE = 141

# A view's refusal of a book the run refuses (a taxable book left with
# TRANSFER rows, a transfer dated in a loss window the engine cannot
# place: lib/pipeline `refuse_view`): the run's own code for it, a failure
# (taxjson-gains and `tjs run` exit 1), never 2 for an input it cannot read
# (the owner's decision of 2026-12-09).
VIEW_REFUSED = EXIT_FAILURE


def killed_by(signum: int) -> int:
    """The exit code of a process signal `signum` ended, as the shell gives
    it: 128 + the signal's number (EXIT_INTERRUPTED is SIGINT's,
    EXIT_BROKEN_PIPE SIGPIPE's). A process that ends itself on such a
    signal re-raises it; this is the code it exits with when the signal
    does not end it (lib/compare_versions)."""
    return 128 + signum


# The table docs/commands.md shows, each code once, in its words.
TABLE: Dict[int, str] = {
    EXIT_OK: "success",
    EXIT_FAILURE: ("failure, or a command's finding (drift, a handoff problem, a lint hit); a "
                   "view's refusal of a book `tjs run` refuses (`tjs audit`, `tjs wash-sales "
                   "--explain`: the run's code for it)"),
    EXIT_INPUT: ("usage error, or a named input or output that cannot be read or written "
                 "(missing, a directory, not UTF-8, not valid JSON), or a figure JSON cannot "
                 "hold (NaN, an infinity), refused before the document is written; `tjs run`'s "
                 "refusal of the rates file a failed refresh would keep (not the file "
                 "taxjson wrote)"),
    EXIT_ELECTIONS_REQUIRED: "elections required (`tjs run`)",
    EXIT_INTERRUPTED: "interrupted (Ctrl-C)",
    EXIT_BROKEN_PIPE: "the reader of stdout went away (`tjs trades | head`)",
}
