"""The lines a run's stages write that the run-state check counts in each
account's reports/<account>.sum (lib/checklist `d_run_clean`: `tjs
checklist`'s run-clean step, the views' warning, every `books_state` key,
close-year's refusal): one definition of each, which its writer formats and
its readers parse, so a line reworded on one side cannot read as clean on
the other.

- The validation verdict. Every account's .sum holds one (the run folds a
  stage's `validation:`, `OK:` and `error:` lines into it: pipeline/
  diagnostics `collect_diagnostics`). merge2 `--validate` (an equity
  account's merged books) writes ERRORS, its conversion's default-rate rows
  counted in it, or PASSED; taxjson-convert-currency writes ERRORS for a
  crypto account's default-rate rows; taxjson-validate (a crypto account's
  books, and the tool run on its own) writes PASSED, or FAILED as its last
  line on stderr. `validation_errors` reads them, and a text that holds
  none reads as a count unknown (None), never as no error: a verdict
  reworded on one side is a problem of the books, not a clean run.
- A non-empty export that parsed to nothing (taxjson-brokerage): ZERO_ROWS,
  read by `empty_exports`, a file name with a space in it too.

It holds these two families only: the check counts two more from the same
reports, each one constant beside its writer and not here, a row the run
could not book (parsers/protocol UNBOOKED_PREFIX, read by lib/brokerages/base
`count_unbooked`) and the year-end and undated-listing ATTENTION lines
(lib/stage_msg YEAR_END_INEXACT, UNDATED_LISTING_GAIN).

Pure: it imports nothing of taxjson."""
import re
from typing import List, Optional, Pattern

ERRORS = "validation: {errors} error(s) across {transactions} transaction(s):"
PASSED = "OK: {source}: {transactions} transactions validated."
FAILED = "validation failed with {errors} total errors"
ZERO_ROWS = "warning: {file} parsed to 0 transactions"

# What each field of a template reads as, back from the text.
_FIELDS = {"errors": r"(?P<errors>\d+)", "transactions": r"\d+",
           "source": r"[^\n]+?", "file": r"(?P<file>[^\n]+?)"}


def _pattern(template: str) -> Pattern[str]:
    """The template read back: its words as written, each field as
    `_FIELDS` reads it."""
    rx = re.escape(template)
    for name, part in _FIELDS.items():
        rx = rx.replace(re.escape("{" + name + "}"), part)
    return re.compile(rx)


_ERRORS, _PASSED, _FAILED, _ZERO_ROWS = (
    _pattern(t) for t in (ERRORS, PASSED, FAILED, ZERO_ROWS))


def errors_line(errors: int, transactions: int) -> str:
    """merge2's (and convert-currency's) header of the errors it lists."""
    return ERRORS.format(errors=errors, transactions=transactions)


def passed_line(source: str, transactions: int) -> str:
    """The rows of `source` passed (merge2: `<merged>`; taxjson-validate:
    the file's name)."""
    return PASSED.format(source=source, transactions=transactions)


def failed_text(errors: int) -> str:
    """taxjson-validate's error message when rows failed (said as
    `taxjson-validate: error: ...`)."""
    return FAILED.format(errors=errors)


def zero_rows_line(file: str) -> str:
    """The start of taxjson-brokerage's warning for a non-empty export
    that parsed to no row (`file`: its shown name)."""
    return ZERO_ROWS.format(file=file)


def validation_errors(text: str) -> Optional[int]:
    """The validation errors `text` (a .sum, or a stage's .diag) says: the
    largest count of its ERRORS and FAILED lines (a crypto account's
    default-rate rows are counted by both its conversion and its
    validation: once), 0 when it holds a PASSED line and none of those,
    None when it holds no verdict at all: unknown, never 0."""
    counts = [int(m.group("errors")) for rx in (_ERRORS, _FAILED)
              for m in rx.finditer(text)]
    if counts:
        return max(counts)
    return 0 if _PASSED.search(text) else None


def empty_exports(text: str) -> List[str]:
    """The exports `text` says parsed to no row (ZERO_ROWS), each once, in
    order."""
    out: List[str] = []
    for m in _ZERO_ROWS.finditer(text):
        if m.group("file") not in out:
            out.append(m.group("file"))
    return out
