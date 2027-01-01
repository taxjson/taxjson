"""Whether a filing figure is complete: one record the reports carry
(`sum --json`, `form-export --json`) instead of a reader rebuilding it
from scattered keys and stderr (the 2026-10 critique: a command can
finish with plausible figures while something is left out).

`complete` is False while anything the totals do not account for is
open: the books are not the clean result of the current inputs, a sale
with an unknown cost is left out of the totals, a sale with no purchase
is in no total, the engine's conservation check found a cost or a
quantity the books lost track of, or an option assignment's premium
found no stock leg to fold into, or dividend compensation paid on a
short still inside its 45 days has no settled treatment. Each is an `issues` entry with its
`kind` and what to do. The figures themselves are unchanged.

`advisories` (the key only when there is one) qualifies figures that are
complete but rest on an assumption the books could not check: a
dividend whose gross and foreign tax were inferred from its net at an
assumed withholding rate (lib/assumed_withholding; backlog TJ-5548), or a
US basis adjustment the engine did not apply where no filing figure moves
(a sheltered account's, or one only an account's own pass leaves unapplied
where the pass across accounts is the one filed: TJ-6125), or a Canadian
cost row whose purchase is missing where the year's filed figures do not
hold it (`cost_row_advisories`, TJ-6541), or a Canadian
sheltered account's basis left on an empty pool (TJ-6239), where the
other reading of an option assignment's delivery gives another figure than
the books (TJ-3223), a Questrade split row the books read one way and
the account's rows fit another (`questrade_split_advisories`, TJ-5947), or
what the books read one way where the rows allow another
(`other_reading_advisories`: splits booked on one of two readings, a pool
the accounts' splits do not add up to; TJ-6145, TJ-6124). It leaves
`complete` as it is: nothing is left out of the totals."""
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from taxjson.lib import empty_pool as EP
from taxjson.lib.assumed_withholding import READINESS_FIX
from taxjson.lib.out import END_OF_RUN_MARK

CONSERVATION_PREFIX = "warning: conservation: "
# The engine's warning that an ASSIGN option leg's premium found no
# stock leg to fold into: that premium is in no gain
# (engine/rows._warn_undrained_adjustments; backlog TJ-0824).
UNCONSUMED_PREFIX = "warning: "
UNCONSUMED_MARK = "unconsumed option-assignment adjustment(s)"
# The US engine's warning that dividend compensation paid on a short still
# open at the last row, inside its 45 days, has no settled treatment: the
# year's income moves if the short is covered in time (§263(h); backlog
# TJ-1065).
UNSETTLED_COMPENSATION_MARK = "ATTENTION: dividend compensation not settled"


# The per-account mirrors of what the passes across accounts said
# (pipeline/stages `stage_blended_wash_pass`: `<acct>_<tag>.diag`, the same
# text beside each account of the pass, removed where it said nothing): the
# pass that writes the accounts' wash-adjusted files, the one filed.
PASS_ACROSS_MIRRORS = ("_blend.diag", "_cryptoblend.diag")
WASH_SUFFIX = "_gains_wash.json"
# What the pass across accounts says where the other reading of an option
# assignment's delivery gives another figure than the books (engine/ca/
# assign_check, lib/pipeline `_say_assignment_readings`; TJ-3223): its
# lines' start in that pass's .diag (lib/out END_OF_RUN_MARK), and the
# advisory's fix (`assignment_reading_lines`).
ASSIGNMENT_READING_HEAD = f"warning: ATTENTION: {END_OF_RUN_MARK}assignment delivery: "
ASSIGNMENT_READING_FIX = ("no filing figure waits on it; check on the broker's statement which "
                          "trades delivered (or took) the shares; no line is offered for it")
# The words of the line that the check could not run (a fault, text (i)) or
# the other reading's walk is refused (text (h)): no figure was compared
# (`assignment_reading_not_run`), and that advisory's fix.
ASSIGNMENT_NOT_COMPARED = "so the figures are not compared"
ASSIGNMENT_NOT_RUN_FIX = "the check could not run; the books are as computed: report it"
# The Canadian engine's line of basis left on a pool that holds no units, or
# beside a short (engine/ca/pools.py _warn_stranded_basis). Its line of a
# cost row that finds no holding is lib/empty_pool's (`read_line`).
_STRANDED_LINE = re.compile(r"^warning: conservation: (?P<sym>.+?) pool is "
                            r"(?P<state>EMPTY but|SHORT and) carries "
                            r"(?P<amt>-?[0-9.,]+) of stranded basis")
# The US engine's line of a cost row it did not apply (engine/us/walk.py: a
# return of capital or a basis increase that finds no open long lot, or none
# settled by its record date): a cost the totals leave out (`_unapplied_lines`;
# backlog TJ-6125).
_UNAPPLIED_LINE = re.compile(r"^warning: ATTENTION: unapplied basis adjustment: "
                             r"(?P<sym>\S+) ADJUST of (?P<amt>[+-]?[0-9.,]+) on "
                             r"(?P<day>\d{4}-\d\d-\d\d)\b")
# The words of its issue (`_unapplied_lines`) that `build` gives its `fix` by.
UNAPPLIED_SAID = " was NOT applied (an unapplied basis adjustment) "
UNAPPLIED_FIX = ("the line says what the row needs: re-date it, or report the sale's "
                 "adjustment (or the gain) by hand; check the row's date, ticker and "
                 "account; then tjs run")
# The words of its advisories (`unapplied_advisories`): a sheltered account's
# row, in no taxable total, and a row only an account's own pass leaves
# unapplied where the pass across accounts is the one filed (TJ-6125).
UNAPPLIED_SHELTERED = ", a sheltered account: in no taxable total"
UNAPPLIED_OWN_ONLY = (", which is not the one filed: the gains pass across accounts, "
                      "the one filed, applies it")
UNAPPLIED_ADVISORY_FIX = {
    UNAPPLIED_SHELTERED: "no filing figure moves; to keep the account's books right, re-date "
                         "the row, then tjs run",
    UNAPPLIED_OWN_ONLY: "no filing figure moves: the filed figures hold the row; the account's "
                        "own report is a figure short, nothing to do for the filing"}
# The fix of a Canadian sheltered account's basis left on an empty pool
# (`stranded_advisories`, said with UNAPPLIED_SHELTERED; TJ-6239).
STRANDED_SHELTERED_FIX = ("no filing figure moves; to keep the account's books right, re-date "
                          "the ADJUST that posted after the sale (tjs audit), then tjs run")
# The words of a cost row whose purchase is missing from the files, or that
# is on a ticker its units left (`_cost_rows`; TJ-6541), and its fixes.
COST_ROW_SAID = ", and the figures filed book it"
COST_ROW_MOVED = ", and the row belongs there"
COST_ROW_FIX = ("tjs find-missing-history: add the older export, or the purchase as a .tt "
                "BUYSELL line, then tjs run")
COST_ROW_MOVED_FIX = "tjs run --details: its Cost adjustment line says what to enter; then tjs run"
COST_ROW_OTHER_YEAR = ", in another year than "
# An earlier year's gain on a security with no purchase, which the files trade
# in the year or hold into it: that year's figures may hold the hole.
COST_ROW_MAY_MOVE = ", and may move its figures: the files hold the security in it"
COST_ROW_OWN_ONLY = (": its own pass, which is not the one filed (the gains pass across accounts "
                     "is, and pools every account's shares)")
COST_ROW_ADVISORY_FIX = {
    COST_ROW_OTHER_YEAR: "it is that year's return, and a later sale of the same shares, it "
                         "changes: add the older export, or the purchase as a .tt BUYSELL line, "
                         "then tjs run",
    COST_ROW_OWN_ONLY: "if the account held the security, its purchase is missing from the "
                       "files, and the shares pooled across accounts are short by it: add the "
                       "older export, then tjs run; else nothing to do",
    UNAPPLIED_SHELTERED: "no filing figure moves; to keep the account's books right, add the "
                         "older export, or the purchase as a .tt BUYSELL line, then tjs run"}
# The fix of a Questrade split row read two ways (`questrade_split_advisories`,
# TJ-5947).
QUESTRADE_SPLIT_FIX = ("Check the broker's statement for the units on each line after the split; "
                       "tjs run --details shows both readings, the rows and the reason. No line "
                       "is offered for it: the books are booked as before.")
# Said of a row the pass across accounts could not place where an account's
# own pass did (`conservation_lines`): its issue's own `fix` (`build`).
FILED_PASS_ONLY = ("in the gains pass across accounts, the one filed, and in no "
                   "account's own pass")
FILED_PASS_FIX = ("that pass applies a rename, merger or split, and a sale, to every "
                  "account's units of the security: check them in the other accounts. If "
                  "tjs run warned \"<account>'s count leaves out ...\", add the .tt line it "
                  "gives; a sale of units another account holds is a move between them "
                  "(tjs find-missing-history); else check the row's date and ticker. "
                  "docs/troubleshooting.md: \"in no account's own pass\"; then tjs run")


def _diag_lines(gains_paths: Iterable[Any], keep) -> List[str]:
    """The lines `keep` (a line and its gains file) returns a message
    for, captured beside each gains file (its `.diag`, and the account's
    pre-wash `<acct>_gains.json.diag` for a wash file), each once."""
    out: List[str] = []
    seen = set()
    for p in gains_paths:
        p = Path(p)
        cands = [p.with_name(p.name + ".diag")]
        if p.name.endswith("_gains_wash.json"):
            base = p.name[:-len("_gains_wash.json")] + "_gains.json.diag"
            cands.append(p.with_name(base))
        for d in cands:
            try:
                text = d.read_text(errors="replace")
            except OSError:
                continue
            for ln in text.splitlines():
                msg = keep(ln, p)
                if msg and msg not in seen:
                    seen.add(msg)
                    out.append(msg)
    return out


def conservation_lines(gains_paths: Iterable[Any], taxable: Any = None,
                       year: Any = None) -> List[str]:
    """The engine's conservation warnings (engine/ca/pools.py
    _warn_stranded_basis, engine/rows.py _verify_share_conservation)
    captured beside each gains file, each once; and for wash-adjusted files
    the rows the pass across accounts that wrote them (the one filed) could
    not place where the accounts' own passes did (`_filed_pass_lines`): a
    row on a ticker another account's rename retired, or one a sale in
    another account emptied, read complete with a wrong figure (backlog
    TJ-6086); and the US engine's rows it did not apply in the filed pass
    of a taxable account (`_unapplied_lines`; `taxable`: the taxable
    accounts' names, None for every account taxable). A Canadian account's
    basis left on an empty pool (_STRANDED_LINE) is one only where the
    account is taxable: a sheltered account's is an advisory
    (`stranded_advisories`; backlog TJ-6239). A Canadian cost row whose
    purchase is missing is one in the `year` its gain is of (None: any;
    `_cost_rows`, TJ-6541), and the same amount left on its pool is not
    counted beside it; an amount an own pass leaves beside its short is what
    the pass filed says of it (TJ-6414): none where another account's
    purchase takes it there, and one on a pool with no units where one
    covers the short."""
    paths = [Path(p) for p in gains_paths]
    rows, said, _advisories = _cost_rows(paths, taxable, year)

    def keep(ln: str, p: Path) -> str:
        if not ln.startswith(CONSERVATION_PREFIX) or _sheltered_stranded(ln, p, taxable):
            return ""
        x = _STRANDED_LINE.match(ln)
        if x and x.group("state").startswith("SHORT"):
            ln = _filed_basis_line(ln, x.group("sym"), p)
        if not ln or (x and (x.group("sym"), x.group("amt")) in said):
            return ""
        return ln[len(CONSERVATION_PREFIX):].strip()
    return (_diag_lines(paths, keep) + rows + _filed_pass_lines(paths, said)
            + _unapplied_lines(paths, taxable)[0])


def cost_row_fix(detail: str) -> str:
    """What to do on a cost row's issue or advisory (`_cost_rows`)."""
    if COST_ROW_MOVED in detail:
        return COST_ROW_MOVED_FIX
    return next((f for w, f in COST_ROW_ADVISORY_FIX.items() if w in detail), COST_ROW_FIX)


def conservation_command(lines: Iterable[str]) -> str:
    """The command that names what the `conservation_lines` need: the
    one each cost row's own fix starts with where they are one command
    (`_cost_rows`: the missing purchases', the run's own line of a row on an
    old ticker), else the audit."""
    fixes = {cost_row_fix(ln) if COST_ROW_SAID in ln else "" for ln in lines}
    return ("tjs find-missing-history" if fixes == {COST_ROW_FIX}
            else "tjs run --details" if fixes == {COST_ROW_MOVED_FIX} else "tjs audit")


def cost_row_advisories(gains_paths: Iterable[Any], taxable: Any = None,
                        year: Any = None) -> List[str]:
    """Canada: the cost rows whose purchase is missing from the files that
    are in no filed figure of `year` (`_cost_rows`): `readiness`' advisories,
    never issues (TJ-6541)."""
    return _cost_rows([Path(p) for p in gains_paths], taxable, year)[2]


def _cost_rows(paths: List[Path], taxable: Any, year: Any
               ) -> Tuple[List[str], set, List[str]]:
    """(issues, the issues' (symbol, amount) of basis increases, advisories)
    of Canada's cost rows on an empty pool whose purchase is missing from
    the files, or whose units are under another ticker (lib/empty_pool; a
    row after the position's sale is neither: its gain stands). An issue
    where the filed pass (the pass across accounts that wrote the account's
    wash file, else the account's own) books it in `year` (None: any), or an
    earlier one moves the year's figures (lib/empty_pool `Row.moves`). An
    advisory for any other year's row (COST_ROW_MAY_MOVE where it may move
    them), for one an account's own pass alone finds a purchase missing for,
    and for one of an account outside `taxable` (None: every account
    taxable). One an own pass placed and the filed one did not is
    `_filed_pass_lines`', whatever its year (TJ-6232)."""
    issues: List[str] = []
    said: set = set()
    advisories: List[str] = []
    seen: set = set()

    def note(e: EP.Row, rep: str, sheltered: bool) -> None:
        if e.key in seen or not (e.missing or e.how in EP.MOVED):
            return
        seen.add(e.key)
        why = ("a purchase is missing from the files" if e.missing else
               f"its units are {e.now} by then{COST_ROW_MOVED}")
        head = f"{e.symbol}: {e.what} hits an EMPTY pool: {why}"
        if sheltered:
            advisories.append(f"{head} (reports/{rep}.sum){UNAPPLIED_SHELTERED}")
        elif not e.moves(year):
            may = COST_ROW_MAY_MOVE if e.reaches(year) else ""
            advisories.append(f"{head}{COST_ROW_OTHER_YEAR}{year}{may} (reports/{rep}.sum)")
        else:
            held = ("" if e.in_year(year) else
                    f", and units in the {year} books have a cost it makes wrong")
            issues.append(f"{head}{COST_ROW_SAID}{held} (reports/{rep}.sum)")
            if e.kind == EP.ADJUST:
                said.add((e.symbol, e.amount))
    own_of = [(a, p, EP.rows_of(p.with_name(a + "_gains.json.diag")))
              for p, a in ((p, _account_of(p)) for p in paths) if a]
    filed: Dict[Path, List[EP.Row]] = {}
    for a, p, own in own_of:
        if not p.name.endswith(WASH_SUFFIX):
            continue
        for tag in PASS_ACROSS_MIRRORS:
            rows = EP.rows_of(p.with_name(a + tag))
            if not rows:
                continue
            members = sorted(m.name[:-len(tag)] for m in p.parent.glob("*" + tag))
            only = {e.key for e in _only_filed(p.parent, members, rows)}
            filed.setdefault(p, []).extend(rows)
            for e in rows:
                if e.key not in only:
                    note(e, f"{e.account if e.account in members else a}_wash", False)
    for a, p, own in own_of:
        sheltered = taxable is not None and a not in taxable
        if not p.name.endswith(WASH_SUFFIX):
            for e in own:
                note(e, a, sheltered)
            continue
        for e in EP.own_missing_unsaid(own, filed.get(p, ())):
            if e.key not in seen:
                seen.add(e.key)
                advisories.append(f"{e.symbol}: {e.what} hits an EMPTY pool in {a}'s own books "
                                  f"(reports/{a}.sum){COST_ROW_OWN_ONLY}")
    return issues, said, advisories


def _only_filed(work: Path, members: Iterable[str], rows: List[EP.Row]) -> List[EP.Row]:
    """The rows of a pass across accounts (`rows`) that no own pass of its
    `members` says."""
    return EP.only_in(rows, [e for m in members
                             for e in EP.rows_of(work / f"{m}_gains.json.diag")])


def _filed_basis_line(ln: str, symbol: str, p: Path) -> str:
    """What the pass filed says of basis left on `symbol`'s pool, for the
    line `ln` an account's own pass says of it: the pass across accounts'
    that wrote the wash file `p` (its mirror beside the account; '' where it
    leaves none there), `ln` itself for an account's own gains file."""
    if not p.name.endswith(WASH_SUFFIX):
        return ln
    for tag in PASS_ACROSS_MIRRORS:
        try:
            text = p.with_name(_account_of(p) + tag).read_text(errors="replace")
        except OSError:
            continue
        for x in filter(None, map(_STRANDED_LINE.match, text.splitlines())):
            if x.group("sym") == symbol:
                return x.string
    return ""


def _account_of(p: Path) -> str:
    """The account a gains file is of (`<acct>_gains.json`,
    `<acct>_gains_wash.json`)."""
    for suffix in (WASH_SUFFIX, "_gains.json"):
        if p.name.endswith(suffix):
            return p.name[:-len(suffix)]
    return ""


def _sheltered_stranded(ln: str, p: Path, taxable: Any):
    """The match of a Canadian engine line of basis left on an empty pool
    (_STRANDED_LINE) read beside the gains file `p` of an account outside
    `taxable` (None: every account taxable), or None."""
    if taxable is None or _account_of(p) in taxable:
        return None
    return _STRANDED_LINE.match(ln)


def _pool_said(x) -> str:
    """The pool a _STRANDED_LINE match's basis is left on."""
    return "an EMPTY pool" if x.group("state").startswith("EMPTY") else "a SHORT pool"


def stranded_advisories(gains_paths: Iterable[Any], taxable: Any = None) -> List[str]:
    """Canada: each sheltered account's basis left on an empty pool (the
    engine's conservation line, _STRANDED_LINE: a cost row posted after
    the position was sold), in no taxable total. `readiness`' advisories,
    never issues, as the US engine's row of a sheltered account is
    (`unapplied_advisories`): `tjs sum` read the project not ready on it
    and `tjs form-export`, which reads the taxable accounts, ready
    (backlog TJ-6239)."""
    def keep(ln: str, p: Path) -> str:
        x = _sheltered_stranded(ln, p, taxable)
        if not x:
            return ""
        a = _account_of(p)
        return (f"{x.group('sym')}: {a}'s basis of {x.group('amt')} is left on {_pool_said(x)} "
                f"(reports/{a}.sum){UNAPPLIED_SHELTERED}")
    return _diag_lines(gains_paths, keep)


def assignment_reading_lines(gains_paths: Iterable[Any]) -> List[str]:
    """What the pass across accounts that wrote each wash-adjusted file among
    `gains_paths` (its mirrors beside the account, PASS_ACROSS_MIRRORS) says
    where the other reading of an option assignment's delivery gives another
    figure (ASSIGNMENT_READING_HEAD): each line's text, once (every account of
    the pass holds the same mirror). `readiness`' advisories, never issues: the
    books' figures are the ones filed (TJ-3223)."""
    out: List[str] = []
    for p in map(Path, gains_paths):
        if not p.name.endswith(WASH_SUFFIX):
            continue
        for tag in PASS_ACROSS_MIRRORS:
            try:
                text = p.with_name(p.name[:-len(WASH_SUFFIX)] + tag).read_text(errors="replace")
            except OSError:
                continue
            out += [t for t in (ln[len(ASSIGNMENT_READING_HEAD):] for ln in text.splitlines()
                                if ln.startswith(ASSIGNMENT_READING_HEAD))
                    if t not in out]
    return out


def assignment_reading_not_run(text: str) -> bool:
    """Is a line of `assignment_reading_lines` the check's own that it could
    not compare the figures (ASSIGNMENT_NOT_COMPARED), not a difference?"""
    return ASSIGNMENT_NOT_COMPARED in text.split(". ", 1)[0]


# The Canadian engine's Warning where a call series reads another way than
# booked (engine/ca/call_reading `CALL_SERIES_HEAD`, CA-SL-08; TJ-6246): its
# first line, and its settle lines from the first of these words; the words
# shape E (the check could not run) starts with, and its own fix.
CALL_SERIES_LINE = "warning: ATTENTION: [end of run] call series: "
_CALL_SERIES_SETTLE = ("Settle it from ", "No line is offered ")
CALL_SERIES_FIX = "`tjs wash-sales --explain` shows the booked units"
CALL_SERIES_FAILED = "the check for another reading of your call series could not run"
CALL_SERIES_FAILED_FIX = "the check could not run; the books are as computed: report it"


def call_series_failed(detail: str) -> bool:
    """Whether a call series advisory's first line is shape E's: the check
    could not run, no loss read another way (TJ-6246)."""
    return detail.startswith(CALL_SERIES_FAILED)


def call_series_advisories(gains_paths: Iterable[Any]) -> List[Tuple[str, str]]:
    """Canada: each loss sale whose call series read another way gives another
    denial, part lost for good or replacement (engine/ca/call_reading), as
    (its first line, what settles it): `readiness`' advisories, never issues,
    the booked figure being the one filed (TJ-6246). Read beside each gains
    file and, for a wash file, from the pass across accounts that wrote it
    (its mirror beside the account, PASS_ACROSS_MIRRORS), each once. A later
    loss of the same series says its first lines alone: its fix is the
    earlier Warning's whose explanation starts the same. Shape E (the
    check could not run) is one too, with its own fix
    (`CALL_SERIES_FAILED_FIX`)."""
    out: List[Tuple[str, str]] = []
    seen = set()
    by_start: Dict[str, str] = {}
    for p in (Path(x) for x in gains_paths):
        cands = [p.with_name(p.name + ".diag")]
        if p.name.endswith(WASH_SUFFIX):
            acct = p.name[:-len(WASH_SUFFIX)]
            cands += [p.with_name(acct + tag) for tag in PASS_ACROSS_MIRRORS]
        for d in cands:
            try:
                lines = d.read_text(errors="replace").splitlines()
            except OSError:
                continue
            blocks: List[List[str]] = []
            on = False
            for ln in lines:
                if ln.startswith(CALL_SERIES_LINE):
                    blocks.append([ln[len(CALL_SERIES_LINE):].strip()])
                elif on and ln.startswith("  "):
                    blocks[-1].append(ln.strip())
                    continue
                on = ln.startswith(CALL_SERIES_LINE)
            for b in blocks:
                if call_series_failed(b[0]):
                    if b[0] not in seen:
                        seen.add(b[0])
                        out.append((b[0], CALL_SERIES_FAILED_FIX))
                    continue
                text = " ".join(b[1:])
                at = min((text.find(w) for w in _CALL_SERIES_SETTLE if w in text), default=-1)
                start = b[1] if len(b) > 1 else ""
                if at >= 0:
                    fix = text[at:].split(" `tjs wash-sales --explain`")[0].strip().rstrip(";")
                    by_start.setdefault(start, fix)
                else:
                    fix = by_start.get(start, CALL_SERIES_FIX)
                if b[0] not in seen:
                    seen.add(b[0])
                    out.append((b[0], fix))
    return out


def questrade_split_advisories(gains_paths: Iterable[Any], taxable: Any = None) -> List[str]:
    """`<account>: <headline>` of each finding of the account's Questrade
    split rows read a second time (lib/questrade_split_readings `said`, in
    work/<account>_split_findings.state, and a line the merge could only
    leave in work/<account>_base.json.diag: lib/stage_msg SPLIT_READING;
    tax-logic CA-XLIST-02 / US-XLIST-02, backlog TJ-5947), of each account
    of the gains files in `taxable` (None: every account; the taxable
    accounts' books carry one another's splits: `taxable`, else the gains
    files' accounts). `readiness`' advisories, never issues: the books are
    booked as before and both readings are to check against the broker's
    statement."""
    from taxjson.lib.questrade_split_readings import said
    from taxjson.lib.stage_msg import SPLIT_READING
    out: List[str] = []
    accts: List[str] = []
    work = None
    for p in gains_paths:
        p = Path(p)
        a = _account_of(p)
        if not a or a in accts or (taxable is not None and a not in taxable):
            continue
        accts.append(a)
        work = p.parent
        try:
            lines = (p.parent / f"{a}_base.json.diag").read_text(errors="replace").splitlines()
        except OSError:
            lines = []
        for ln in lines:
            t = f"{a}: {ln[len(SPLIT_READING):].strip()}"
            if ln.startswith(SPLIT_READING) and t not in out:
                out.append(t)
    if work is not None:
        out += [f"{a}: {h}" for a, h, _d in said(work, accts, accts if taxable is None
                                                 else [t for t in taxable])]
    return out


def unapplied_advisories(gains_paths: Iterable[Any], taxable: Any = None) -> List[str]:
    """The US engine's rows it did not apply that move no filing figure
    (`_unapplied_lines`): a sheltered account's, and one only an account's
    own pass leaves unapplied where the pass across accounts is the one
    filed. `readiness`' advisories, never issues (backlog TJ-6125)."""
    return _unapplied_lines([Path(p) for p in gains_paths], taxable)[1]


def _unapplied_lines(paths: List[Path], taxable: Any = None) -> Tuple[List[str], List[str]]:
    """(issues, advisories) of the US engine's cost rows it did not apply
    (_UNAPPLIED_LINE): of each account's own pass (`<acct>_gains.json.diag`)
    and of the pass across accounts that wrote a wash file (its mirror
    beside the account, PASS_ACROSS_MIRRORS, read once a pass), one per
    account's row (its symbol, amount and date: two accounts' alike rows
    are two), naming the passes that say it, whose row it is and the
    report that shows it. An issue where the filed pass says it: the
    account's own pass where it is the one filed (no wash file), else the
    pass across accounts (the owner's decision of 2026-12-22, backlog
    TJ-6125: a cost the filed totals leave out, as TJ-6086 reads Canada's
    row on an empty pool). An advisory (UNAPPLIED_SHELTERED,
    UNAPPLIED_OWN_ONLY) for a row of an account outside `taxable` (None:
    every account taxable), or one only an own pass that is not filed
    says: no filing figure moves. A line of the pass across accounts goes
    first to the accounts whose own pass says the same row, then to the
    others whose book holds it (`_whose_rows`); said fewer times than they
    hold it, the rest are one row of them, "one of aaa and bbb (it does
    not say whose)", as are the rows of more own passes than the pass
    says it; a line no book holds and no own pass says names no account."""
    from collections import Counter
    rows: Dict[tuple, Dict[str, Any]] = {}
    across: Dict[str, Path] = {}

    def row(whose: tuple, x, **flags: Any) -> Dict[str, Any]:
        r = rows.setdefault((whose, x.group("sym"), x.group("amt"), x.group("day")),
                            {"rest": x.string[x.end():].strip().rstrip("."),
                             "own": False, "filed": False, "joint": False, "at": ""})
        r.update(flags)
        return r

    def lines(path: Path) -> List[Any]:
        try:
            text = path.read_text(errors="replace")
        except OSError:
            return []
        return [x for x in map(_UNAPPLIED_LINE.match, text.splitlines()) if x]
    for p in paths:
        wash = p.name.endswith(WASH_SUFFIX)
        acct = p.name[:-len(WASH_SUFFIX)] if wash else p.name[:-len("_gains.json")]
        for x in lines(p.with_name(acct + "_gains.json.diag")):
            row((acct,), x, own=True)
        if wash:
            across[acct] = p
    read = set()
    for acct, p in across.items():
        for tag in PASS_ACROSS_MIRRORS:
            mirror = lines(p.with_name(acct + tag))
            if (p.parent, tag) in read or not mirror:
                continue
            read.add((p.parent, tag))
            members = sorted(m.name[:-len(tag)] for m in p.parent.glob("*" + tag))
            said = Counter(x.group(0) for x in mirror)
            for x in {x.group(0): x for x in mirror}.values():
                _filed_rows(rows, row, x, said[x.group(0)], members, p, acct)
    issues: List[str] = []
    advisories: List[str] = []
    for (whose, sym, amt, day), r in rows.items():
        a = whose[0] if whose else r["at"]
        wash_report, own_report = f"reports/{a}_wash.sum", f"reports/{a}.sum"
        both = ", ".join(whose[:-1]) + (" and " if len(whose) > 1 else "") + whose[-1] if whose else ""
        head = (f"{sym}: an ADJUST of {amt} on {day} no account's books hold" if not whose
                else f"{sym}: the ADJUST of {amt} on {day} of one of {both} (it does not say "
                     f"whose)" if r["joint"] else f"{sym}: {a}'s ADJUST of {amt} on {day}")
        if whose and taxable is not None and not any(w in taxable for w in whose):
            advisories.append(f"{head} was not applied in "
                              + (f"the gains pass across accounts ({wash_report})" if r["joint"]
                                 else f"{a}'s books ({own_report})") + UNAPPLIED_SHELTERED)
        elif not r["filed"] and a in across:
            advisories.append(f"{head} was not applied in {a}'s own pass"
                              f" ({own_report}){UNAPPLIED_OWN_ONLY} ({wash_report})")
        else:
            where = (f"{FILED_PASS_ONLY} ({wash_report})" if not r["own"]
                     else f"in {both}'s own pass and the gains pass across accounts, the one "
                          f"filed ({wash_report})" if r["filed"]
                     else f"in {a}'s own pass ({own_report})")
            issues.append(f"{head}{UNAPPLIED_SAID}{where}: {r['rest']}")
    return issues, advisories


def _filed_rows(rows: Dict[tuple, Dict[str, Any]], row, x, said: int, members: List[str],
                path: Path, acct: str) -> None:
    """The rows the pass across accounts leaves unapplied by its line `x`,
    said `said` times (`_unapplied_lines`): first those of the members
    whose own pass says the row, then the other members whose book holds
    it, one each while the line is said as often, else one row of them
    (`joint`: it does not say whose); more own passes than the line is
    said are one such row of theirs; a line no book holds and no own pass
    says is a row of no account (`at`: the account it was read beside)."""
    key = (x.group("sym"), x.group("amt"), x.group("day"))
    claim = [a for a in members if rows.get(((a,),) + key, {}).get("own")]
    rest = [a for a in _whose_rows(path.parent, members, x) if a not in claim]
    if said < len(claim):
        for a in claim:
            del rows[((a,),) + key]
        row(tuple(claim), x, own=True, filed=True, joint=True)
        return
    for a in claim:
        row((a,), x, filed=True)
    said -= len(claim)
    if said and rest:
        for w in ([(a,) for a in rest] if said >= len(rest) else [tuple(rest)]):
            row(w, x, filed=True, joint=len(w) > 1)
    elif said and not claim:
        row((), x, filed=True, at=acct)


def _filed_pass_lines(paths: List[Path], counted: Iterable[Tuple[str, str]] = ()) -> List[str]:
    """For each wash-adjusted file among `paths`, what the pass across
    accounts that wrote it says (its mirror beside the account,
    PASS_ACROSS_MIRRORS) and no own pass of its accounts does (their
    `<acct>_gains.json.diag`): a cost row that hits an empty pool
    (lib/empty_pool), each of the own passes' lines taking one of the pass's
    alike (a return of capital after one account's sale stays out, and
    another account's row of the same text stays in), or basis left on one
    (_STRANDED_LINE) of a symbol no own pass leaves any on (one problem,
    counted once; an own pass that names the row alone gave its amount to a
    later purchase of its own, and the pass filed to none: TJ-6414) and that
    is not in `counted` ((symbol, amount): said by its row, `_cost_rows`).
    One per symbol, saying whose rows (`_whose_rows`, less the
    accounts whose own pass says the line), FILED_PASS_ONLY and the
    account's report. That pass's share-count lines are not read: the US
    one counts a merger's per-account ratios symbol-wide (backlog
    TJ-6123)."""
    from collections import Counter
    out: List[str] = []
    said = set()
    for p in paths:
        if not p.name.endswith(WASH_SUFFIX):
            continue
        for tag in PASS_ACROSS_MIRRORS:
            try:
                text = p.with_name(p.name[:-len(WASH_SUFFIX)] + tag).read_text(errors="replace")
            except OSError:
                continue
            members = sorted(m.name[:-len(tag)] for m in p.parent.glob("*" + tag))
            own_of: Dict[str, Counter] = {}
            for m in members:
                try:
                    own_of[m] = Counter(map(_event, p.with_name(m + "_gains.json.diag")
                                            .read_text(errors="replace").splitlines()))
                except OSError:
                    own_of[m] = Counter()
            own = sum(own_of.values(), Counter())
            # Counted, not compared as a set: two accounts' rows of one text,
            # one an own pass places and one it cannot, are two lines in
            # this pass and one in the own passes (backlog TJ-6086). By the
            # event, not the text: an own pass words the row's reason as its
            # own books' (TJ-6541).
            left = Counter(map(_event, text.splitlines())) - own
            own_syms = {k[1] for k in own if k[0] == "basis"}
            for ln in text.splitlines():
                key = _event(ln)
                row = EP.read_line(ln)
                if not key[0] or (tag, key[1]) in said or not left[key] \
                        or (row is None and (key[1] in own_syms or key[1:] in counted)):
                    continue
                said.add((tag, key[1]))
                x = _STRANDED_LINE.match(ln)
                whose = (_whose_rows(p.parent, members, x) if row is None
                         else [row.account] if row.account in members
                         else _whose_rows(p.parent, members, row))
                out.append(_filed_pass_text(row or x,
                                            [m for m in whose if not own_of[m][key]] or whose,
                                            p.name[:-len(WASH_SUFFIX)]))
    return out


def _event(ln: str) -> Tuple[str, ...]:
    """What an engine line of a row on an empty pool ("row", its event:
    lib/empty_pool `Row.key`), or of basis left on one ("basis", its symbol
    and amount), says, whichever pass says it; ("",) for another line."""
    row = EP.read_line(ln)
    if row:
        return ("row",) + row.key
    x = _STRANDED_LINE.match(ln)
    return ("basis", x.group("sym"), x.group("amt")) if x else ("",)


def _whose_rows(work: Path, members: List[str], x) -> List[str]:
    """The accounts of `members` whose book (`<acct>_base.json`) holds the
    cost row of the line `x` (its symbol, and for a row's line its date and
    amount), sorted; [] where none is found."""
    import json
    from decimal import Decimal
    from taxjson.model import money as M
    sym, day, said = ((x.symbol, x.day, x.amount) if isinstance(x, EP.Row)
                      else (x.group("sym"), x.groupdict().get("day"), x.group("amt")))
    amt, half_cent = abs(M.text_decimal(said.replace(",", ""))), Decimal("0.005")
    def held(t: Any) -> bool:
        return (isinstance(t, dict) and t.get("action") == "ADJUST" and t.get("symbol") == sym
                and (day is None or (day in (str(t.get("date") or "")[:10],
                                             str(t.get("date_settle") or "")[:10])
                                     and abs(abs(M.of(t.get("net_amount") or 0)) - amt)
                                     <= half_cent)))
    out = []
    for m in members:
        try:
            if any(held(t) for t in json.loads((work / f"{m}_base.json").read_text())
                   .get("transactions") or []):
                out.append(m)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return out


def _filed_pass_text(x, whose: List[str], account: str) -> str:
    """The issue's detail of an empty-pool line only the filed pass says (a
    lib/empty_pool `Row`, or a _STRANDED_LINE match), the report of
    `account` that shows it."""
    who = (" and ".join(whose) + "'s ") if whose else ""
    where = f"{FILED_PASS_ONLY} (reports/{account}_wash.sum)"
    if isinstance(x, EP.Row):
        return (f"{x.symbol}: {who}{x.kind} of {x.amount} on "
                f"{x.day} hits an EMPTY pool {where}: that pass holds no "
                f"{x.symbol} then, where an account's own rows do")
    return f"{x.group('sym')}: {who}basis of {x.group('amt')} is left on {_pool_said(x)} {where}"


def unconsumed_premium_lines(gains_paths: Iterable[Any]) -> List[str]:
    """The engine's warnings that an assignment's premium is in no gain
    (engine/rows._warn_undrained_adjustments) captured beside each
    gains file, each once."""
    def keep(ln: str, _p: Path) -> str:
        if not ln.startswith(UNCONSUMED_PREFIX) or UNCONSUMED_MARK not in ln:
            return ""
        return ln[len(UNCONSUMED_PREFIX):].strip()
    return _diag_lines(gains_paths, keep)


def unsettled_compensation_lines(gains_paths: Iterable[Any]) -> List[str]:
    """The US engine's warnings that dividend compensation paid on a
    short has no settled treatment yet (backlog TJ-1065), each once."""
    prefix = f"warning: {UNSETTLED_COMPENSATION_MARK}: "

    def keep(ln: str, _p: Path) -> str:
        return ln[len(prefix):].strip() if ln.startswith(prefix) else ""
    return _diag_lines(gains_paths, keep)


def other_reading_advisories(work: Path, *, accounts: Optional[Iterable[str]] = None
                             ) -> List[Dict[str, Any]]:
    """`build`'s `other`: what the books read one way where the rows allow
    another, each said by the run already and here an advisory, never an
    issue, so `complete` is as it was: the `split-reading` entries of the
    run's state (lib/split_readings `advisories`: splits booked on one of
    two readings, TJ-6145), its `pool-gap` ones (the pass's own warning
    that a pool's units are not its accounts' sum, TJ-6124).
    `accounts`: a report of some accounts only; a split reading of none of
    them is left out. Never a refusal: a state that cannot be read is none
    (lib/split_readings `read_state`)."""
    from taxjson.lib import split_readings as SR
    keep = None if accounts is None else set(accounts)
    out: List[Dict[str, Any]] = []
    try:
        for a in SR.advisories(SR.read_state(Path(work))):
            whose = set(a.get("booked") or {}) | set(a.get("other") or {})
            if keep is not None and a.get("kind") == "split-reading" and whose \
                    and not whose & keep:
                continue
            out.append(a)
    except Exception:                               # noqa: BLE001
        # (the check must never stop or change a command: a state it
        # cannot read has none)
        out = []
    return out


def build(*, run_state: Iterable[Any] = (), unknown_cost: int = 0,
          no_purchase: int = 0,
          conservation: Iterable[str] = (),
          in_kind_unbooked: int = 0,
          unbacked_cover: int = 0,
          covers_by_hand: bool = False,
          unconsumed_premium: Iterable[str] = (),
          unsettled_compensation: Iterable[str] = (),
          assumed_withholding: Iterable[str] = (),
          assumed_fix: str = "",
          unapplied: Iterable[str] = (),
          stranded: Iterable[str] = (),
          cost_rows: Iterable[str] = (),
          assignment_reading: Iterable[str] = (),
          call_series: Iterable[Tuple[str, str]] = (),
          questrade_splits: Iterable[str] = (),
          other: Iterable[Dict[str, Any]] = ()) -> Dict[str, Any]:
    """{"complete": bool, "issues": [{"kind", "detail", "count"?}]},
    and `advisories` when `assumed_withholding` (a line per account of
    the gains files' marked income, lib/assumed_withholding
    `advisories`) holds one: each an
    `assumed-withholding` entry, which leaves `complete` as it is, its
    `fix` `assumed_fix` (the country's READINESS_FIX: only Canada's names
    slip-audit; TJ-5548); an `unapplied-adjustment` entry for each of
    `unapplied` (`unapplied_advisories`, its fix by its words; TJ-6125);
    a `stranded-basis` entry for each of `stranded`
    (`stranded_advisories`; TJ-6239); a `cost-adjustment` entry for each of
    `cost_rows` (`cost_row_advisories`; TJ-6541); an `assignment-reading` entry for
    each of `assignment_reading` (`assignment_reading_lines`; TJ-3223); a
    `call-series-reading` entry for each of `call_series`
    (`call_series_advisories`; TJ-6246); and a `questrade-split-reading` entry for
    each of `questrade_splits` (`questrade_split_advisories`; TJ-5947); then each of `other` as it is
    (`other_reading_advisories`: split-reading, pool-gap).
    `run_state`: the books' run-state problems (lib/run_problems), each a
    `run-state` issue that carries its problem's kind (`problem`, a KINDS
    name: the document's one vocabulary for it, as `books_state.problems`'
    `kind`; TJ-5853's second review); a problem with no kind is refused.
    `covers_by_hand`: the `unbacked_cover` buys are among the
    `unknown_cost` rows (both engines report each by hand: CA-ACB-11,
    CA-OPT-12, US-BASIS-04), so they are said once, as `unbacked-cover`
    (TJ-5437, TJ-5369). Other unknown-cost rows keep their own issue."""
    issues: List[Dict[str, Any]] = []
    if covers_by_hand:
        unknown_cost = max(int(unknown_cost) - int(unbacked_cover), 0)
    from taxjson.lib.run_problems import as_doc
    for t in run_state:
        issues.append({"kind": "run-state", "problem": as_doc(t)["kind"], "detail": str(t),
                       "fix": "tjs run, then tjs checklist --run"})
    if unknown_cost:
        issues.append({
            "kind": "unknown-cost", "count": int(unknown_cost),
            "detail": f"{int(unknown_cost)} sale(s) with an unknown cost "
                      f"are not in the totals",
            "fix": "tjs find-missing-history; report them by hand "
                   "once their cost is known"})
    if no_purchase:
        issues.append({
            "kind": "no-purchase", "count": int(no_purchase),
            "detail": f"{int(no_purchase)} sale(s) with no purchase in "
                      f"the files are in no total",
            "fix": "tjs find-missing-history"})
    if unbacked_cover:
        # A broker-coded closing buy with no short (or written contract)
        # held: what it closed was opened before the files, so its gain
        # or loss is in no total (backlog TJ-0844, TJ-5349).
        issues.append({
            "kind": "unbacked-cover", "count": int(unbacked_cover),
            "detail": f"{int(unbacked_cover)} buy(s) the broker codes as "
                      f"closing a short or a written contract the files "
                      f"do not hold; each one's gain or loss is in no "
                      f"total",
            "fix": "tjs find-missing-history; add the short sale or the "
                   "write, then tjs run"})
    for ln in conservation:
        # A row only the pass across accounts could not place: what moved
        # the units, and what to check (backlog TJ-6086); a row the US
        # engine did not apply, what the line asks (TJ-6125).
        issues.append({"kind": "conservation", "detail": str(ln),
                       "fix": FILED_PASS_FIX if FILED_PASS_ONLY in str(ln)
                       else UNAPPLIED_FIX if UNAPPLIED_SAID in str(ln)
                       else cost_row_fix(str(ln)) if COST_ROW_SAID in str(ln)
                       else "tjs audit; check the account's rows for the symbol"})
    for ln in unconsumed_premium:
        # An assignment's premium no stock leg took: in no gain or
        # cost (backlog TJ-0824).
        issues.append({"kind": "unconsumed-premium", "detail": str(ln),
                       "fix": "add (or correct) the assignment's stock "
                              "delivery rows, then tjs run"})
    for ln in unsettled_compensation:
        # The year's income moves if the short is covered in time.
        issues.append({"kind": "compensation-not-settled", "detail": str(ln),
                       "fix": "add the later rows (the cover, or the 45th "
                              "day passed), then tjs run"})
    if in_kind_unbooked:
        # A contribution's deemed sale (a withdrawal's purchase) the run
        # could not value: missing from the books (backlog TJ-0095).
        issues.append({
            "kind": "in-kind-not-booked", "count": int(in_kind_unbooked),
            "detail": f"{int(in_kind_unbooked)} in-kind move(s) with a "
                      f"registered account are NOT booked",
            "fix": "tjs transfers; value each with a .tt INKIND line, "
                   "then tjs run"})
    doc: Dict[str, Any] = {"complete": not issues, "issues": issues}
    advisories = [{"kind": "assumed-withholding", "detail": str(ln),
                   "fix": READINESS_FIX.get(assumed_fix, READINESS_FIX[""])}
                  for ln in assumed_withholding]
    # A US row the engine did not apply that moves no filing figure: a
    # sheltered account's, or one only an own pass that is not filed says
    # (`unapplied_advisories`, backlog TJ-6125).
    advisories += [{"kind": "unapplied-adjustment", "detail": str(ln),
                    "fix": next((f for w, f in UNAPPLIED_ADVISORY_FIX.items() if w in str(ln)),
                                UNAPPLIED_ADVISORY_FIX[UNAPPLIED_SHELTERED])}
                   for ln in unapplied]
    # A Canadian sheltered account's basis left on an empty pool: in no
    # taxable total (`stranded_advisories`, backlog TJ-6239).
    advisories += [{"kind": "stranded-basis", "detail": str(ln), "fix": STRANDED_SHELTERED_FIX}
                   for ln in stranded]
    # A Canadian cost row whose purchase is missing, in no filed figure of the
    # year (`cost_row_advisories`, backlog TJ-6541).
    advisories += [{"kind": "cost-adjustment", "detail": str(ln), "fix": cost_row_fix(str(ln))}
                   for ln in cost_rows]
    # Where the other reading of an option assignment's delivery gives another
    # figure than the books, which are the ones filed (`assignment_reading_lines`,
    # TJ-3223).
    advisories += [{"kind": "assignment-reading", "detail": str(ln),
                    "fix": ASSIGNMENT_NOT_RUN_FIX if assignment_reading_not_run(str(ln))
                    else ASSIGNMENT_READING_FIX} for ln in assignment_reading]
    # A loss whose call series reads another way than booked (CA-SL-08):
    # the booked figure is filed (`call_series_advisories`, TJ-6246).
    advisories += [{"kind": "call-series-reading", "detail": str(d), "fix": str(f)}
                   for d, f in call_series]
    # A Questrade split row the books read one way and the rows fit
    # another: booked as before, both readings to check (TJ-5947).
    advisories += [{"kind": "questrade-split-reading", "detail": str(ln),
                    "fix": QUESTRADE_SPLIT_FIX} for ln in questrade_splits]
    # What the books read one way where the rows allow another, said by the
    # run (`other_reading_advisories`; TJ-6145, TJ-6124).
    advisories += [dict(a) for a in other]
    if advisories:
        doc["advisories"] = advisories
    return doc
