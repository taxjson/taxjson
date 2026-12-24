"""What the last full run recorded the books were built from
(work/.inputs_fingerprint.json): the reader of that record, for the
checklist, the first-run walk, the run's closing summary, `tjs years`,
the views' banner (the books' country and code, and whether the
superficial-loss solver converged on them), find-missing-history's
refusal of stale books and lib/compare. lib/checklist writes it
(record_input_fingerprint) and compares it with the inputs; this module
reads it alone, so the modules under the checklist read it without
importing the checklist (step 8 of the architecture plan: lib's import
cycle)."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


FINGERPRINT_FILE = ".inputs_fingerprint.json"     # in work/
# The last full run's record, set aside by every `tjs run` before it writes
# into work/ (pipeline/run `_drop_run_records`), and removed when a full run
# that finishes records anew (checklist `record_input_fingerprint`). Nothing
# reads it as a record: the books a run rewrote are refused until a full run
# finishes; run-clean names what changed since that run (backlog TJ-4356).
SET_ASIDE_FILE = ".inputs_fingerprint.set_aside.json"     # in work/
# A `tjs run` began here and no full run has finished since: written by every
# run beside the record it sets aside, before any stage writes into work/
# (pipeline/run `_drop_run_records`), removed when a full run that finishes
# records anew (checklist `record_input_fingerprint`), and by `tjs clean`
# last, with the records (lib/clean RUN_STARTED). With no reports yet (no
# .sum) it is what tells a first run, or the first after `tjs clean`, that
# stopped at any stage from a project no run has touched: the views read
# what such a run wrote (the parse, the crypto chain) as books, and the run's
# state check says they are no full run's (cli/books_checks
# `_run_state_problems`).
RUN_STARTED_FILE = ".run_started"     # in work/
# No record at all (every full run that finishes writes one: TJ-4309): the
# filing commands refuse the books (cli/books_checks `_books_older_than_inputs`), the
# views' banner and the checklist's run-clean step say it (checklist
# `_run_clean_inputs`), all in these words; the file times called them clean
# (TJ-5617).
NO_FULL_RUN_RECORDED = (f"no full `tjs run` recorded what the books in work/ were built "
                        f"from (work/{FINGERPRINT_FILE})")


def run_started(root: Path) -> bool:
    """Whether work/ holds the mark of a `tjs run` that began and no full run
    finished since (RUN_STARTED_FILE; a link counts)."""
    p = root / "work" / RUN_STARTED_FILE
    return p.exists() or p.is_symlink()


def recorded_booked_twice(root: Path) -> List[str]:
    """What the last full run found booked in two accounts
    (record_input_fingerprint's `booked_twice`): [] when nothing, or
    when there is no readable record."""
    try:
        doc = _load_fingerprint_doc(root)
    except FingerprintUnreadable:
        return []
    got = (doc or {}).get("booked_twice")
    return [str(x) for x in got if str(x).strip()] \
        if isinstance(got, list) else []


# The journal of the inputs a full run's own stage wrote (lib/checklist
# `RunWrites.watch`): its path, a new file in work/ whose name begins with
# RUN_WRITES_PREFIX, set in the environment only while a stage that may write
# an input runs, so its tools, in the run's process or one it started (a
# launcher between them too), journal what they write (`note_run_write`).
# Another process (`tjs elections --set` in another shell) has none: what it
# saves meanwhile is an edit, not the run's own write (backlog TJ-6035). Not
# for a person to set.
RUN_WRITES_ENV = "TAXJSON_RUN_WRITES"
RUN_WRITES_PREFIX = ".run-writes-"


def note_run_write(path: Path, before: Optional[str], wrote: Optional[bytes]) -> None:
    """A writer of an input a run's stage may write (lib/corp_actions
    `Manifest.save`, lib/crypto_sends `save_decisions`, `write_tt`) just
    wrote `wrote` to `path` (None: removed it): the sha256 of the file as it
    found it (`before`, None: none) and of those bytes, one line in the
    watching run's journal (RUN_WRITES_ENV), never read back from the file
    (a save landing between would be taken for the stage's own). Nothing
    when there is no journal, or what the variable names is not one: a
    journal's name, an existing regular file of this user's, opened through
    no link and never made here (a write it misses is an edit to the run:
    safe)."""
    import hashlib
    import os
    import stat
    journal = os.environ.get(RUN_WRITES_ENV, "")
    if not journal or not Path(journal).name.startswith(RUN_WRITES_PREFIX):
        return
    line = json.dumps({"path": str(Path(path).resolve()), "before": before,
                       "after": None if wrote is None else hashlib.sha256(wrote).hexdigest()})
    flags = (os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_NONBLOCK", 0))
    try:
        fd = os.open(journal, flags)
    except OSError:
        return
    try:
        st = os.fstat(fd)
        uid = getattr(os, "getuid", None)
        if stat.S_ISREG(st.st_mode) and (uid is None or st.st_uid == uid()):
            os.write(fd, (line + "\n").encode("utf-8"))
    except OSError:
        pass
    finally:
        os.close(fd)


def books_country(root: Path) -> Optional[str]:
    """The country the last full run built work/ under (its fingerprint
    record), or None when the record does not say."""
    try:
        doc = _load_fingerprint_doc(root)
    except FingerprintUnreadable:
        return None
    c = (doc or {}).get("country")
    return c if isinstance(c, str) and c else None


def books_code(root: Path) -> Optional[str]:
    """The package fingerprint of the taxjson whose last full run built
    work/ (its record's `code`), or None when the record does not say (an
    older taxjson wrote it) or cannot be read."""
    try:
        doc = _load_fingerprint_doc(root)
    except FingerprintUnreadable:
        return None
    c = (doc or {}).get("code")
    return c if isinstance(c, str) and c else None


# Books another taxjson built: the filing commands refuse them (cli/books_checks
# `_books_older_than_inputs`, TJ-4310), the views' banner and the checklist's
# run-clean step say it (checklist `_run_clean_inputs`, TJ-5613).
BUILT_BY_OTHER_CODE = ("the books in work/ were built by another taxjson (the last "
                       "full run's record names other code)")


def built_by_other_code(root: Path, code: str) -> bool:
    """Whether the last full run's record names other code than `code`, the
    running taxjson's package fingerprint (pipeline/freshness
    `package_fingerprint`, which lib may not import: the caller hands it in).
    A record without one (an older taxjson wrote it) names other code."""
    return books_code(root) != code


# Books the Canadian superficial-loss solver built without converging (engine/ca/solve
# `_ca_solve` ran out of passes; the books' `summary.wash_solver_converged` is false):
# the run says it as an Error and exits 1 (pipeline/run `_stop_on_unconverged_solver`),
# the filing commands refuse the books (cli/books_checks `_refuse_books_older_than_inputs`,
# cli/file `_close_year_refusals`), the views' banner and the checklist's run-clean
# step say it (checklist `_run_clean_inputs`), all in these words (TJ-5615). The
# record's `solver_not_converged` lists the accounts (record_input_fingerprint).
SOLVER_NOT_CONVERGED = "the superficial-loss solver did not converge"
# The head of the engine's own line for it (engine/ca/solve `_ca_solve` writes
# the line from this; lib/pipeline `run_gains_or_refuse` drops the line by it
# when the command's Error says the same): one constant, so a reworded line
# cannot slip past the filter.
SOLVER_NOT_CONVERGED_ENGINE_LINE = f"warning: {SOLVER_NOT_CONVERGED} within"
SOLVER_NOT_CONVERGED_FIX = (
    "A `tjs run` of the same inputs builds the same books. Report it with a made-up "
    "reproduction (docs/troubleshooting.md, \"the superficial-loss solver did not "
    "converge\").")


def solver_not_converged_text(accounts: Sequence[str]) -> str:
    """The one problem text for books the solver built without converging,
    naming `accounts`."""
    return (f"{SOLVER_NOT_CONVERGED} on the books of {', '.join(accounts)}: "
            f"their ACB pools and denied superficial losses may be inconsistent, "
            f"and the figures are not to be filed")


def solver_not_converged(root: Path) -> str:
    """The problem text when the last full run's record names accounts whose
    books the solver built without converging (its `solver_not_converged`),
    "" when it names none or there is no readable record (the record's own
    problems are inputs_changed's). A value that is not a list of names
    (damaged) is said too, the accounts unnamed: never read as converged."""
    try:
        doc = _load_fingerprint_doc(root)
    except FingerprintUnreadable:
        return ""
    got = (doc or {}).get("solver_not_converged")
    if got is None or got == []:
        return ""
    named = isinstance(got, list) and all(isinstance(x, str) and x.strip() for x in got)
    return solver_not_converged_text(got if named else ["an account the record does not name"])


class FingerprintUnreadable(ValueError):
    """work/.inputs_fingerprint.json exists but is not a fingerprint."""


def _load_fingerprint_doc(root: Path, name: str = FINGERPRINT_FILE
                          ) -> Optional[Dict[str, Any]]:
    """The recorded fingerprint document, None when there is none.
    Raises FingerprintUnreadable for a file that exists but cannot be
    read (truncated, files not a table): never "no record", which fell
    back to mtimes and called stale books clean (A2-1155). `name`: the
    record set aside (SET_ASIDE_FILE) instead."""
    p = root / "work" / name
    if not p.exists() and not p.is_symlink():
        return None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise FingerprintUnreadable(str(e)) from e
    files = doc.get("files") if isinstance(doc, dict) else None
    if not isinstance(files, dict) or not all(
            isinstance(k, str) and isinstance(v, str)
            for k, v in files.items()):
        raise FingerprintUnreadable("no files table")
    return doc


def recorded_fingerprint(root: Path
                         ) -> Optional[Tuple[Dict[str, str], "datetime"]]:
    """What the last full run recorded the books were built from
    (`work/.inputs_fingerprint.json`: {key: sha256}) and when it was
    written, or None when there is no readable record."""
    try:
        doc = _load_fingerprint_doc(root)
    except FingerprintUnreadable:
        return None
    if not doc:
        return None
    try:
        when = datetime.fromtimestamp(
            (root / "work" / FINGERPRINT_FILE).stat().st_mtime)
    except OSError:
        when = datetime.now()
    return dict(doc["files"]), when
