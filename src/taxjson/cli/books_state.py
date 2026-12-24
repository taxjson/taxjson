"""What each command does about books that are not what a full `tjs run` of the
inputs as they are now builds (backlog TJ-5617): the one table, BOOKS_STATE,
every command of cli/parser `_COMMAND_GROUPS` once.

- REFUSE: books older than the inputs by the last full run's record (cli/
  books_checks `_books_older_than_inputs`: an input changed since, no record, books another
  taxjson built) stop the command before any figure, exit 1, naming `tjs run`;
  the run's other problems (validation ERRORs, a deferred account) then get the
  banner. A command that always reads the cash events refuses through their
  check, which asks the books' age first.
- WARN: the run-state banner on stderr ("these books are not the clean result
  of the current inputs": cli/books_checks `_warn_run_state`), then the figures,
  exit as before.
- NONE: nothing: the command reads no books, builds them, or checks its own way;
  one that reads them with no check says so in its `why` (an open item).

`cash`: when the command also reads the cash events of the last run's parse
(lib/cash_events `collect`), refused when the books are older than the inputs
or the events are missing or not the run's (cli/books_checks
`_refuse_cash_older_than_inputs`): CASH_ALWAYS, CASH_LEDGER_V2 (the FX-on-cash
ledger v2, by `--ledger` or [settings] fx_cash_ledger), CASH_ABROAD (a Canadian
project's taxable cash held outside Canada).

`handler`: the functions (cli module, name) that act themselves; the dispatcher
then does nothing. They act after the command's own input checks, so that a
missing book or a wrong flag keeps its message and exit code, or where what the
command reads decides the check; `why` says which. With no `handler`, the
dispatcher acts before the command runs (cli/command_checks
`_banner_run_state`), when there are books in work/.

`no_books`: functions that make the cash events' check themselves, after the
command's own argument checks, when the dispatcher did not make it: before any
run (no work/) it does not act, and theirs is the refusal (a wrong period or
account says so first there). Where it did, it marks the command's arguments
(CASH_CHECKED), so the events are checked once (TJ-5664).

`no_input`: why the dispatcher does not stop the command when the last run had
no input at all (every account's folder empty, no books: cli/command_checks
`_refuse_no_input_books`, "the last run had no input"), "" when it does: it
stops every entry that is not NONE but these (`no_input_refused`).
`no_input_flag`: the argument (its dest) that makes the command read books: the
dispatcher stops it only with it, so that without it the command's own usage
error comes first.

`write`: what the command's write flags (`write_flags`) do on books older
than the inputs, for every command that has a flag that writes a user file:
REFUSE, it writes nothing and exits 1 (cli/books_checks `_refuse_stale_write`,
which reads this entry: its flags, the answer, the files the write changes
itself; or the command's own check), as a write that carries the books' data
must; WARN, the warning, then written (what it writes reads none of the
books' data, or the owner decided so); NONE, what it writes carries none of
the books' data: it reads no books, or (`elections`) only the last run's
pending events, to check an id and its choices that the next run checks
again. "" for a command with no such flag (the owner's decision of 2026-12-09,
backlog TJ-5854: the three answers are here, not in a docstring).
`write_flags`: the dests of those flags, `--write*` and every other flag
that writes a user file (`elections --set`, `crypto-sends --set`, `checklist
--done`; backlog TJ-5877). `write_keeps`: the files a REFUSE entry's write
changes itself, whose changes do not make its books older than the inputs.

`quiet`: why a WARN entry says the books' state in its documents
(`books_state`) whenever it reads a project's books, and in the lines the
state bears on, never as the views' banner on stderr: a command that prints
no figure of the books.

`unchecked`: the outputs (lib/json_contract SCHEMAS ids) of a mode of a WARN
or REFUSE entry that makes no check of the books because it reads none (`why`
says what it reads instead): no warning, and no `books_state` in its document.

tests/features/run/test_stale_books_one_table.py holds every command to one
entry, every function that calls a check to an entry's `handler`, and each
entry to what it says on books made stale; tests/features/run/
test_unchecked_commands_read_no_books.py runs each NONE entry that gives no
`why`, and each `unchecked` mode, and sees it open no book, and each entry
that is not NONE, and sees it open no file under work/ or reports/ (but a
record) before its check's own first read, each once, on its working path,
on projects that hold what the readers look for (backlog TJ-5850). Pure data:
it imports nothing."""
from typing import Dict, NamedTuple, Tuple

REFUSE, WARN, NONE = "refuse", "warn", "none"
CASH_ALWAYS, CASH_LEDGER_V2, CASH_ABROAD = "always", "ledger v2", "cash abroad"
# The attribute the dispatcher sets on a command's arguments once it has made
# the cash events' check (cli/command_checks `_banner_run_state`): an entry's
# `no_books` functions then do not make it again.
CASH_CHECKED = "books_cash_checked"

# After its own input checks: an input error keeps its message and exit code.
_OWN_CHECKS_FIRST = "after its own input checks"


class BooksState(NamedTuple):
    """One command's row of BOOKS_STATE (the module's docstring)."""
    state: str
    cash: str = ""
    handler: Tuple[str, ...] = ()
    why: str = ""
    no_books: Tuple[str, ...] = ()
    no_input: str = ""
    no_input_flag: str = ""
    unchecked: Tuple[str, ...] = ()
    write: str = ""
    quiet: str = ""
    write_flags: Tuple[str, ...] = ()
    write_keeps: Tuple[str, ...] = ()


_W = BooksState(WARN)
_N = BooksState(NONE)

BOOKS_STATE: Dict[str, BooksState] = {
    # Set up
    "checklist": BooksState(NONE, why="its run-clean step is the check (lib/checklist "
                                      "`d_run_clean`)",
                            write=NONE, write_flags=("done", "undo", "reset")),
    "init": _N, "years": _N, "new-year": _N,
    "align": BooksState(NONE, write=NONE, write_flags=("write",)),
    "format": BooksState(NONE, write=NONE, write_flags=("write",)),
    "format-map": BooksState(
        WARN, handler=("maps.cmd_format_map",),
        write=WARN, write_flags=("write",),
        why="only its move of a dated RENAME line to a .tt file reads the books (lib/"
            "dated_events `home_accounts`, lib/rename_migration `plan_migration`), and a "
            "legacy JOURNAL line's advice the last run's holdings (reports/<account>_"
            "holdings.toml, cli/maps `_journal_gaps`): it warns there and still writes, "
            "the other country's books a problem too: warn and mark (backlog TJ-5821, "
            "TJ-5850)",
        no_input="a map with nothing to move reads no books, a move with none compares "
                 "on every change of its kind (lib/rename_migration), and a JOURNAL line's "
                 "advice reads the holdings an earlier run left, under the books' warning: "
                 "never a stop"),
    "migrate": BooksState(NONE, write=NONE, write_flags=("write",)), "fetch": _N,
    "elections": BooksState(NONE, why="the elections the last run asked for: the next run "
                                      "reads them",
                            write=NONE, write_flags=("set", "redo", "reset")),
    "ticker-map": BooksState(WARN, handler=("maps.cmd_ticker_map",),
                             why="--suggest reads the last run's books, after its "
                                 "--suggest and no-books checks; --write appends their "
                                 "suggestions to ticker.map, which changes the next run's "
                                 "books: refused on books older than the inputs (TJ-5854)",
                             no_input_flag="suggest", write=REFUSE, write_flags=("write",),
                             write_keeps=("ticker.map",)),
    "update-tobase-map": BooksState(
        WARN, handler=("maps.cmd_update_tobase_map",), write=WARN, write_flags=("write",),
        why="after its own checks; it reads the books' symbols (lib/ticker_map_suggest "
            "`books_symbols`) of every year that reads its tobase.map, each year checked "
            "(cli/books_checks `_warn_years_run_state`); its --write warns and writes, "
            "no refusal: what it writes is the master's lines and yours, none of them "
            "read from the books (lib/tobase_map `plan_update` reads no book: TJ-5854)",
        no_input="its own \"The books are not built yet\": what it writes reads no books"),
    # Build the books
    "run": BooksState(NONE, why="builds them"),
    "compare": _W,
    "snapshot": BooksState(
        WARN, handler=("books.cmd_snapshot",),
        why="a backup, never refused (the owner's decision of 2026-12-09, backlog "
            "TJ-5822): it copies the books as they are, with the inputs, to snapshot/ for "
            "`tjs compare` (lib/compare `take_full`), checked first, warned of and their "
            "state recorded in the copy's snapshot.json (`books_state`); the other "
            "country's books one more problem",
        no_input="a backup is never refused"),
    "clean": _N,
    "crypto-sends": BooksState(NONE, why="its own check of the parse's transfers "
                                         "(lib/crypto_sends `stale_evidence`), which "
                                         "refuses its --write and --set on evidence "
                                         "older than the exports",
                               write=REFUSE, write_flags=("write", "set")),
    "find-missing-history": BooksState(WARN, why="--write-missing-history and "
                                                 "--write-purchases refuse by the filing "
                                                 "commands' rule, no record too (cli/books "
                                                 "`_refuse_stale_books_write`)",
                                       write=REFUSE,
                                       write_flags=("write_missing_history", "write_purchases"),
                                       # (it merges missing_history.tt and pins
                                       # requires_taxjson in taxjson.toml)
                                       write_keeps=("missing_history.tt", "taxjson.toml")),
    "opening": _N,
    # Summaries
    "amt": BooksState(REFUSE, handler=("amt_instalments.cmd_amt",),
                      why="through `tjs estimate --json`, whose refusal it relays; an "
                          "earlier year's lock reads no books: what the close-year lock "
                          "recorded",
                      no_input="the estimate it relays says it; an earlier year's lock "
                               "reads no books",
                      unchecked=("amt YEAR",)),
    "div-estimate": _W,
    "estimate": BooksState(REFUSE, CASH_LEDGER_V2, ("estimate._sum_inputs",),
                           why=f"as `tjs sum`, {_OWN_CHECKS_FIRST}"),
    "fx-cash": BooksState(WARN, CASH_LEDGER_V2, why="the ledger v2 refuses through its cash "
                                                   "events' check",
                          no_books=("summaries._cmd_fx_cash_v2",)),
    "instalments": BooksState(REFUSE, handler=("amt_instalments.cmd_instalments",),
                              why="through `tjs estimate --json`, whose refusal it relays"),
    "option-yield": _W,
    "plot-tax": BooksState(WARN, handler=("summaries.cmd_plot_tax",),
                           why="after its config, year and gains-file checks"),
    "stats": _W,
    "sum": BooksState(REFUSE, CASH_LEDGER_V2, ("estimate._sum_inputs",),
                      why=f"{_OWN_CHECKS_FIRST}, its estimate flags too (TJ-4347): "
                          f"`_refuse_sum_books`; the cash in a Canadian project"),
    "win-rates": _W,
    # Positions
    "list": _W, "shares": _W, "technicals": _W, "stress": _W,
    # Row listings
    "cash": BooksState(REFUSE, CASH_ALWAYS, why="through its cash events' check",
                       no_books=("listings.cmd_cash",)),
    "dil": _W, "divs": _W, "events": _W, "fees": _W, "gains": _W,
    "gains-base": BooksState(REFUSE, CASH_LEDGER_V2, ("gains_filing.cmd_gains_base",),
                             why=f"as `tjs sum`, {_OWN_CHECKS_FIRST}"),
    "leaps": _W, "roc": _W, "staking": _W, "trades": _W, "transfers": _W,
    # Totals by type
    "ccd-sum": _W, "dil-sum": _W, "divs-sum": _W, "fees-sum": _W, "leaps-sum": _W,
    "losers": _W, "roc-sum": _W, "staking-sum": _W, "trades-sum": _W, "winners": _W,
    # Before you trade
    "wash-radar": _W, "buy-check": _W, "sell-check": _W, "rebuy": _W, "harvest": _W,
    "tips": BooksState(WARN, no_input="its own \"no account has any input yet\" (exit 2)"),
    "watch": _W,
    # Before you file
    "form-export": BooksState(REFUSE, handler=("file.cmd_form_export", "file._taxable_gains_argv"),
                              why=_OWN_CHECKS_FIRST),
    "gains-cra": BooksState(REFUSE, handler=("gains_filing.cmd_gains_cra",
                                             "file._taxable_gains_argv"),
                            why=_OWN_CHECKS_FIRST),
    "t1135": BooksState(REFUSE, CASH_ABROAD, ("file.cmd_t1135", "file._refuse_t1135_books"),
                        why=_OWN_CHECKS_FIRST),
    "reconcile-slips": _W,
    "slip-audit": BooksState(WARN, handler=("slips.cmd_slip_audit", "slips._import_cra_groups",
                                            "slips._stale_import",
                                            "slips._slip_audit_import_cra"),
                             why="after its usage checks; the audit and --template read the "
                                 "books' income; --import-cra places each slip by the books' "
                                 "income rows and work/<account>_base.json (lib/cra_slips "
                                 "`book_groups`), after its own input checks, and its --write "
                                 "refuses books older than the inputs when it has a slip to "
                                 "add (nothing written), and books it cannot read when it has "
                                 "a slip to place (TJ-5820)",
                             write=REFUSE, write_flags=("write",)),
    "carryover": BooksState(REFUSE, handler=("carry_ledger._carryover_argv",),
                            why=f"{_OWN_CHECKS_FIRST}: a missing base book exits 2 first; "
                                f"before the box 18 and lock readers"),
    "option-boundary": _W,
    "close-year": BooksState(REFUSE, handler=("file._close_year_refusals", "file._close_year"),
                             why="among its own refusals: --force never locks them"),
    "unclose-year": BooksState(NONE, why="with shared exports it compares a frozen generated "
                                         "crypto_sends.tt with the one the run wrote in "
                                         "work/crypto_sends/<account>/ (lib/crypto_sends) and "
                                         "removes the frozen copy only when the bytes are the "
                                         "same, else keeps it: no figure of the books read"),
    "check-filed": BooksState(REFUSE, handler=("file._check_filed",),
                              why="read to the newest lock's year; with no lock nothing is "
                                  "checked",
                              no_input="its own checks, by the locks: with no lock nothing "
                                       "is checked (exit 0)"),
    "handoff": BooksState(REFUSE, handler=("file.cmd_handoff",),
                          why=f"a filing-facing report, {_OWN_CHECKS_FIRST} (the prior "
                              f"record, work/): its carry-back check reads `tjs carryover`"),
    # Explain and check
    "audit": _W, "wash-sales": _W, "tax-logic": _N, "edge-cases": _W, "check-dates": _W,
    "check-tt": BooksState(
        WARN, handler=("explain.cmd_check_tt",),
        why="after its own input checks; it reads a project's books for an option's INKIND "
            "total only: work/'s transfer rows give the contract size (lib/check_tt "
            "`_row_sizes`), which decides whether a total that disagrees is an error (exit "
            "1) or a warning, so each project is checked before that read (backlog TJ-5850); "
            "whether the run read the export by its content (`_sizes_unread`); a file of no "
            "project reads none",
        no_input="it checks the .tt files, and with no books (a run with no input made "
                 "none) it reads none",
        quiet="it prints no figure: the books' state bears on an option's INKIND line "
              "only, which says it in its own warning (lib/check_tt "
              "`_refuse_inkind_total`); its document says `books_state` whenever it "
              "reads a project's books (TJ-5850's review), and on files of no project, "
              "which read none, says none (TJ-5877)"),
    "sanity": _W, "journals": _W, "renames": _W, "spinoffs": _W,
    "splits": _W,
    # Maintainer
    "channels": _N, "deploy": _N, "parser-check": _N, "promote": _N,
    # Tools
    "install": _N, "versions": _N, "use": _N, "default": _N, "upgrade": _N,
    "uninstall": _N, "compare-versions": _N, "redact": _N, "help": _N,
}


def dispatched() -> frozenset:
    """The commands the dispatcher acts for: an entry that is not NONE and
    names no `handler`."""
    return frozenset(c for c, r in BOOKS_STATE.items() if r.state != NONE and not r.handler)


def no_input_refused() -> frozenset:
    """The commands the dispatcher stops when the last run had no input at
    all (cli/command_checks `_refuse_no_input_books`): every entry that reads books (not
    NONE) but those whose `no_input` says why not."""
    return frozenset(c for c, r in BOOKS_STATE.items() if r.state != NONE and not r.no_input)
