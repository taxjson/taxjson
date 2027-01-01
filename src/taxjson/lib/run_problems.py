"""The problems of the books' run state, each one fact with one answer
(the owner's decision of 2026-12-09, backlog TJ-5853): its `kind`, of the
closed set KINDS named here and nowhere else; its text, as every warning,
refusal and checklist line says it; and the books it is of, where a
command reads the books of several projects: the year folder's year
(`year`: `tjs update-tobase-map` in the folder holding them), else the
project's folder as the command line names it (`project`: `tjs check-tt`
on files of two projects; their [settings] years may be the same).

A RunProblem is a str, its text: what said the problem as prose says it
the same way (the views' warning, the refusals, run-clean's line, the
checklist's results). Code that asks what kind of problem it is reads
`kind` (`has_kind`), never the prose. In a document it is `as_doc`'s
object, `{"kind", "text"}` and `"year"` or `"project"` where it has one: every
`books_state.problems` (cli/books_checks `books_state`), and the run-clean
step's `problems` of `tjs checklist --json`. The kinds' makers
are lib/checklist `d_run_clean` (and `record_problems`, the record's
answer for run-clean and the refusals alike, and `gains_problems`, the
gains files', likewise) and cli/books_checks;
tests/features/run/test_run_problems_have_kinds.py holds every one built to
a kind of KINDS, each made at one place. A tool a command runs gets them in
its `said` (lib/json_contract), read back with `from_doc` (`tjs
form-export`'s readiness record: backlog TJ-5895, a hidden flag carried them
too).

Pure: it imports nothing of taxjson."""
from typing import Any, Dict, Iterable, List, Optional, Tuple

# Every kind of problem, with what it is. A kind is named once, here: a
# maker names one of these (RunProblem refuses any other).
KINDS: Dict[str, str] = {
    "tt-refused": "a .tt line the run refuses: the run stops on it",
    "booked-twice": "an export or a broker account in two accounts' books",
    "report-unreadable": "a reports/<account>.sum that cannot be read",
    "no-verdict": "a report with no validation verdict: its errors are unknown",
    "validation-errors": "validation errors in the last run's reports",
    "unbooked": "rows the run could not book",
    "pending-elections": "corp-action elections the run waits on",
    "orphan-books": "books in work/ of an account taxjson.toml does not have",
    "inputs-changed": "an input changed since the last full run",
    "inputs-unreadable": "the inputs cannot be read",
    "record-unreadable": "the last full run's record cannot be read: what it read is unknown",
    "run-not-full": "the last run did not finish a full run: its record set aside",
    "no-full-run": "no full run recorded what the books were built from",
    "built-by-other-code": "books another taxjson built",
    "code-unknown": "which taxjson built the books cannot be told",
    "box18-split": "the T5 box 18 split is not the last full run's",
    "solver-not-converged": "books the superficial-loss solver built without converging",
    "year-end-inexact": "year-end positions not exact on the tax date",
    "cash-id-conflict": "a broker's id in two exports with different content",
    "undated-listing": "a listing the books hold with no dated row",
    "unreported": "an account with inputs and no report",
    "unblended": "no cross-account pass over the taxable accounts",
    "no-activity-input": "a taxable account with no activity export or .tt to build books from",
    "no-gains-file": "a taxable account with inputs and no gains file in work/",
    "stale-gains": "gains files in work/ that are not the last full run's",
    "files-replaced": "files in work/ that are not the ones the last run wrote",
    "unlisted-books": "books in work/ that the last run neither built nor listed",
    "rates-changed": "the rates file in work/ is not the one the last run wrote",
    "rates-not-refreshed": "the last run could not refresh the rates and kept an earlier run's",
    "rates-not-published": "rows dated after the last rate their source has published, converted at it",
    "rates-not-noon": "rows converted at another rate, the Bank of Canada's noon rate missing",
    "empty-parse": "a non-empty export that parsed to no row",
    "unread-spreadsheet": "a spreadsheet the run does not read",
    "tt-total": ".tt lines whose total is not qty x price +/- fee",
    "tt-dust": ".tt trades under 1e-9 units, as a person wrote them",
    "run-stopped": "a run that stopped after writing books, before its reports",
    "unchecked": "the books' state could not be checked",
    "other-country": "books built under the other country's law",
}


class RunProblem(str):
    """One problem: the str is its text; `kind` (KINDS) beside it, and
    whose books, where several projects' are read: `year` (a year
    folder's) or `project` (any other project's folder); None both for the
    project's own books."""
    kind: str
    year: Optional[int]
    project: Optional[str]

    def __new__(cls, kind: str, text: str, year: Optional[int] = None,
                project: Optional[str] = None) -> "RunProblem":
        if kind not in KINDS:
            raise ValueError(f"a run-state problem of no known kind: {kind!r} ({text!r})")
        self = super().__new__(cls, text)
        self.kind = kind
        self.year = year
        self.project = project
        return self

    def __getnewargs__(self) -> Tuple[str, str, Optional[int], Optional[str]]:  # type: ignore[override]
        return (self.kind, str(self), self.year, self.project)

    def of_year(self, year: Optional[int]) -> "RunProblem":
        """The same problem, of the books of `year`'s folder."""
        return RunProblem(self.kind, str(self), year)

    def of_project(self, project: str) -> "RunProblem":
        """The same problem, of the books of the project in folder `project`."""
        return RunProblem(self.kind, str(self), None, project)

    @property
    def where(self) -> Optional[str]:
        """Whose books, as a person reads it: the year, else the folder."""
        return str(self.year) if self.year is not None else self.project


def _kind_of(problem: Any) -> str:
    """`problem`'s kind; a problem with no kind is a maker's bug, refused
    (TypeError) wherever its kind is asked, as in a document (`as_doc`): read
    as no kind, close-year offered --force for a run that did not finish
    (backlog TJ-5873)."""
    if not isinstance(problem, RunProblem):
        raise TypeError(f"a run-state problem with no kind: {problem!r}")
    return problem.kind


def has_kind(problems: Iterable[Any], kind: str) -> bool:
    """One of `problems` is of `kind` (a KINDS name); each must have a kind."""
    if kind not in KINDS:
        raise ValueError(f"no such run-state problem kind: {kind!r}")
    return any([_kind_of(p) == kind for p in problems])


def kinds(problems: Iterable[Any]) -> List[str]:
    """The kinds of `problems`, in their order; each must have one."""
    return [_kind_of(p) for p in problems]


def as_doc(problem: Any) -> Dict[str, Any]:
    """`problem` as a document says it: {"kind", "text"}, and "year" or
    "project" when it is of a year's or another project's books. A problem
    with no kind is a maker's bug, refused (TypeError): a document never
    carries one."""
    out: Dict[str, Any] = {"kind": _kind_of(problem), "text": str(problem)}
    if problem.year is not None:
        out["year"] = problem.year
    elif problem.project is not None:
        out["project"] = problem.project
    return out


def is_doc(value: Any) -> bool:
    """`value` is `as_doc`'s shape: a known kind, a text, and an int year
    or a project folder when there is one (never both), nothing else."""
    return (isinstance(value, dict) and set(value) <= {"kind", "text", "year", "project"}
            and not {"year", "project"} <= set(value)
            and value.get("kind") in KINDS and isinstance(value.get("text"), str)
            and ("year" not in value or (isinstance(value["year"], int)
                                         and not isinstance(value["year"], bool)))
            and ("project" not in value or isinstance(value["project"], str)))


def from_doc(value: Any) -> RunProblem:
    """The RunProblem `as_doc` wrote (`is_doc`'s shape; ValueError for any
    other value): a problem a file kept, read back (lib/checklist's stored
    run-clean verdict, backlog TJ-5872)."""
    if not is_doc(value):
        raise ValueError(f"not a run-state problem: {value!r}")
    return RunProblem(value["kind"], value["text"], value.get("year"), value.get("project"))
