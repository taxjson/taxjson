"""The carryover ledger: `tjs carryover`'s arguments for taxjson-carryover
(`_carryover_argv`, with what was filed: `_carryover_filing_flags`, the project
year's RETURN row `_project_return_row`), and the ledger as the other commands
read it, a function call, whole or LedgerUnavailable (`_ledger_doc`, the year's
net its argument: TJ-5639), with what it finds carried back (`_carry_back`,
`CarryBack`), carried in (`_carried_in`) and left out (`_gain_left_out`)."""
import argparse
import contextlib
import sys
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from taxjson.project.accounts import account_of, accounts_of, estimate_of
from taxjson.project.settings import Settings, settings_of
from taxjson.lib import out as _out
from taxjson.lib.engine_flags import engine_flags
from taxjson.lib.exit_codes import EXIT_INPUT
from taxjson.lib.json_contract import said_by
from taxjson.model import money as M

from taxjson.cli.books_checks import (
    _artifact_year_mismatch, _rebuild_first, _refuse_books_older_than_inputs,
    _refuse_other_country_books, _warn_run_state, note_books,
)
from taxjson.cli.common import (
    _accounts_skipped_for_no_inputs, _box18_split, _child_error, _CHILD_ERROR_LINE)
from taxjson.pipeline import run_state
from taxjson.pipeline.config import _country, load_config
from taxjson.pipeline.dispatch import Captured
from taxjson.pipeline.inputs import _base
from taxjson.pipeline.messages import _cmd_prog, _details, _die, _die_input
from taxjson.pipeline.run import _grant_since_warning
from taxjson.pipeline.stages import _missing_history_arg, _tax_date_basis


class LedgerUnavailable(Exception):
    """`tjs carryover --json` gave no ledger to go by (a missing base book
    stops it: TJ-5617); str() says why, in one line. No ledger is not "no
    carry-back": whoever reads one says it could not be used (TJ-1422)."""


class CarryBack(NamedTuple):
    """The part of a year's net capital loss `tjs carryover` finds carried
    back by [carryover] claimed. `incomplete` (lib/carry_back.py): the ledger
    says it left sales out, so `amount` may change (backlog TJ-1436).
    `unknown`: why the ledger could not be used, `amount` then meaning nothing
    (backlog TJ-1422)."""
    amount: float = 0.0
    incomplete: Optional[Dict[str, Any]] = None
    unknown: Optional[str] = None
    # {year: amount} of the earlier years' carry-backs that are the person's
    # own figures ([carryover] carried_back; backlog TJ-4880).
    stated: Optional[Dict[str, float]] = None
    # {earlier year: the part of `amount` carried back to it}, the row's
    # `carried_back_to`; `to_split`: "entry" when the person's by-target
    # [carryover] carried_back entry for the year says it, "oldest_first"
    # when it is the ledger's proposal and another split was open, else None;
    # `stated_to`: {year: {earlier year: amount}} of the earlier years'
    # carry-backs whose years are the person's figures (backlog TJ-4882).
    to: Optional[Dict[str, float]] = None
    to_split: Optional[str] = None
    stated_to: Optional[Dict[str, Dict[str, float]]] = None
    # The ledger's `carried_in_not_in_nets`: the balance carried in and the
    # [carryover] carried_back entries hold only with a gain or loss the nets
    # don't have (lib/carry_back `not_in_nets`; backlog TJ-4886).
    not_in_nets: Optional[List[Dict[str, Any]]] = None
    # {claimed year: who met how much of its claim by the end of the year}, losses
    # from before the books too: what the lock tells the later years (TJ-6557).
    claims_met: Optional[Dict[str, Any]] = None
    # What to say of a claim with more than it had at the year's close, read as its
    # own T1A (lib/carry_back `grown_texts`).
    grown: Optional[List[str]] = None
    # What to say of a claim read as its own return's, none of it this year's T1A
    # (lib/carry_back `whole_text`; TJ-6612).
    whole: str = ""
    # What to say of a year with no sale and no lock here, read as sending no T1A to a
    # claim this year's loss meets (lib/carry_back `empty_text`; TJ-6611).
    empty: str = ""
    # What to say of an `earlier` amount taken from the year's own lock, where the entries
    # have none of it now (lib/carry_back `earlier_kept_text`; TJ-6611).
    from_lock: str = ""


def _ledger_amount(row: Dict[str, Any], key: str) -> float:
    """A money figure of a ledger row: 0.0 when null or absent, and only
    then. A default ahead of this check read false as 0.00 and true as
    1.00 (backlog TJ-1440)."""
    from taxjson.lib.tx_load import finite_num
    v = row.get(key)
    if v is None:
        return 0.0
    if not finite_num(v):
        raise LedgerUnavailable(f"`tjs carryover --json` gave {key} {v!r} "
                                f"for {row.get('year')}")
    return float(v)


def _carried_back_to(row: Dict[str, Any]) -> Dict[int, float]:
    """A ledger row's {earlier year: the part of its loss carried back to
    that year}."""
    from taxjson.lib.tx_load import finite_num
    to = row.get("carried_back_to")
    if to is None:
        return {}
    try:
        if not all(finite_num(a) for a in to.values()):
            raise ValueError
        return {int(y): float(a) for y, a in to.items()}
    except (AttributeError, TypeError, ValueError):
        raise LedgerUnavailable(f"`tjs carryover --json` gave carried_back_to "
                                f"{to!r} for {row.get('year')}") from None


def _good_left_out_sale(e: Any) -> bool:
    """An `excluded_unknown_cost` entry a message can print: no year is real
    (a date that names none), a year or proceeds of another kind is not."""
    from taxjson.lib.tx_load import finite_num
    return (isinstance(e, dict)
            and (e.get("year") is None
                 or (isinstance(e["year"], int)
                     and not isinstance(e["year"], bool)))
            and (e.get("proceeds") is None or finite_num(e["proceeds"])))


def _ledger_run(root: Path, *, filed_net: Optional[float] = None,
                on_books: bool = False) -> Captured:
    """The ledger `tjs carryover --json` prints for the project `root`, run
    in this process as cli/main's dispatcher runs the command: `_carryover_main`
    under the command's guard, its
    document handed over as an object (TJ-5921) and its stderr captured,
    never wrapped, its exit code (pipeline/dispatch `run_captured`); what
    the caller said is not said again, and what it
    says counts as said for no one (pipeline/run_state `nested_command`)
    until its caller shows it (the result's `said`, run_state `relayed`).
    The dispatcher's checks before the command are the caller's, made of the
    same project. `filed_net`, `on_books`: `_carryover_argv`'s, arguments
    where they were hidden flags of `tjs carryover` (TJ-5639)."""
    from taxjson.lib.cli_diag import error, guard_main
    from taxjson.lib.corp_actions import ManifestError
    from taxjson.lib.json_input import InputFileError
    from taxjson.pipeline.dispatch import run_captured
    args = argparse.Namespace(dir=str(root), cmd="carryover", json=True, details=False)

    def _command() -> Any:
        # (cli/main `_guarded_func`, and `_main`'s word for a manifest)
        try:
            return guard_main("tjs carryover")(_carryover_main)(
                args, filed_net=filed_net, on_books=on_books)
        except InputFileError as e:
            error("tjs carryover", str(e))
            raise SystemExit(EXIT_INPUT)
        except ManifestError as e:
            _out.show([_out.exit_text(f"tjs carryover: error: {e}")], sys.stderr)
            raise SystemExit(EXIT_INPUT)

    outer = run_state.current_cmd, run_state.current_details
    try:
        with run_state.nested_command() as said:
            run_state.current_cmd, run_state.current_details = "carryover", False
            run_state.begin_command()
            res = run_captured(_command)
        return res._replace(said=said)
    finally:
        run_state.current_cmd, run_state.current_details = outer


def _ledger_doc(root: Path, *, filed_net: Optional[float] = None,
                on_books: bool = False) -> Dict[str, Any]:
    """The carryover ledger (`tjs carryover --json`), read once and whole: every
    caller gets a ledger whose rows, figures and completeness signals are good,
    or LedgerUnavailable. Raises when the ledger fails (a missing base book
    too: it exits 2, TJ-5617), prints something else or a figure that is no
    number. `incomplete_years` is not a failure: see lib/carry_back.py.
    `filed_net`, `on_books`: the project year's net the fold takes
    (`_carryover_argv`), arguments where they were hidden flags of `tjs
    carryover` (TJ-5639). The document as an object, never its text
    (TJ-5921): one, and nothing else printed."""
    res = _ledger_run(root, filed_net=filed_net, on_books=on_books)
    if res.returncode != 0:
        why = " ".join(_child_error(res.stderr).split()) \
            if (res.stderr or "").strip() else (
                f"`tjs carryover --json` exited {res.returncode} with no "
                f"error output")
        # One line: every reader puts it in a sentence (backlog TJ-1444). A
        # refusal of the ledger's own is whole: the entry to change comes first
        # in it (TJ-6581).
        said = any(_CHILD_ERROR_LINE.match(x) for x in (res.stderr or "").splitlines())
        raise LedgerUnavailable(why if said or len(why) <= 240 else
                                f"... {why[-236:]}")
    doc = res.documents[0] if len(res.documents) == 1 and not res.stdout.strip() else None
    rows = doc.get("rows") if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not all(
            isinstance(x, dict) and isinstance(x.get("year"), int)
            and not isinstance(x["year"], bool) for x in rows):
        raise LedgerUnavailable("`tjs carryover --json` printed no ledger")
    for x in rows:
        _ledger_amount(x, "carried_back")
        _ledger_amount(x, "carryforward_balance")
        _carried_back_to(x)
    inc = doc.get("incomplete_years")
    if inc is not None and not (isinstance(inc, list) and all(
            isinstance(y, int) and not isinstance(y, bool) for y in inc)):
        raise LedgerUnavailable(f"`tjs carryover --json` gave "
                                f"incomplete_years {inc!r}")
    excl = doc.get("excluded_unknown_cost")
    if excl is not None and not (isinstance(excl, list) and all(
            _good_left_out_sale(e) for e in excl)):
        raise LedgerUnavailable("`tjs carryover --json` gave an "
                                "excluded_unknown_cost that is no list of "
                                "sales")
    from taxjson.lib.carry_back import left_out_marks, left_out_unchecked
    try:
        left_out_marks(doc)     # which claims those sales can move (TJ-1487)
        left_out_unchecked(doc)     # ...named without every fold (TJ-5291)
    except ValueError as e:
        raise LedgerUnavailable(str(e)) from None
    return doc


def _typed_opening(source: Any) -> bool:
    """Whether a carry-forward's source label says the person gave the figure
    ([estimate] other_losses, --other-losses), not a lock."""
    from taxjson.bin.taxjson_carryover import TYPED_OPENING
    return str(source or "").startswith(TYPED_OPENING)


def _carried_in(root: Path, cfg: Dict[str, Any]) -> Optional[Tuple[float, bool]]:
    """(the net capital loss a plain `tjs estimate` takes into the project
    year, whether the person gave it) for a Canadian project: [estimate]
    other_losses, else the latest lock's balance, else 0 (CA-CARRY-02). `tjs
    carryover` asks on it, as the estimate does. None when it can't be told
    (another country, no year, a lock that can't be read)."""
    from taxjson.lib import carryforward as CF
    settings = settings_of(cfg)
    if _country(settings) != "canada" or settings.year is None:
        return None
    est = estimate_of(cfg)
    try:
        if est.has("other_losses"):
            return 0.0 + (est.other_losses or 0.0), True
        took = CF.resolve_losses(root, settings, "canada", False)
    except (CF.CarryInputError, TypeError, ValueError):
        return None
    return 0.0 + (took.get("other_losses") or 0.0), False


def _carry_back(root: Path, year: int, created: float = 0.0,
                filed_net: Optional[float] = None, balance: float = 0.0,
                opening: Optional[float] = None, typed: bool = False) -> CarryBack:
    """How much of `year`'s net capital loss `tjs carryover` finds carried
    back by [carryover] claimed (lines under earlier years). No row is an
    answer when a year has no dispositions, but not when `created`, a loss:
    its sales have nets, so the ledger has a row (backlog TJ-1424, TJ-1442);
    and not with a `balance` to split, the loss the year has left or took in: a
    carried-in balance can carry back in a year with no loss (TJ-1454), and only
    a row says whether it did (backlog TJ-1484).
    `filed_net`: the gain the filed return shows, for the ledger to fold on
    in place of the books' (backlog TJ-1452); without one, the books', whatever
    the year's own lock records (backlog TJ-1493). Raises LedgerUnavailable
    (`_ledger_doc`), also when the ledger can't tell whether an earlier return
    met a claim (lib/carry_back `cant_tell`) or which claimed years an earlier
    carry-back went to (`split_cant_tell`): the split would rest on a guess
    (backlog TJ-1574, TJ-4882)."""
    from taxjson.lib.carry_back import (cant_tell_text, claims_met_read, earlier_kept_text, empty_text,
                                        grown_texts, not_in_nets, split_left_out, whole_text)
    if not year:
        return CarryBack()
    # `opening`: the balance the caller's estimate took in, `typed` when the
    # person gave it. The ledger asks on the project's own (`_carried_in`): an
    # estimate run on another balance (--other-losses) has no split to read
    # off it (backlog TJ-4885).
    cfg = {} if opening is None else load_config(root, missing_ok=True)
    mine = _carried_in(root, cfg) if cfg else None
    if opening is not None and mine is not None and (
            abs(mine[0] - opening) > 0.005 or mine[1] != typed):
        raise LedgerUnavailable(
            f"`tjs carryover` folds [carryover] claimed on the balance this "
            f"project carries in ({M.shown(mine[0], 2):,.2f}), not on the "
            f"{M.shown(opening, 2):,.2f} given here (--other-losses): set "
            f"[estimate] other_losses to see this split")
    doc = _ledger_doc(root, filed_net=filed_net, on_books=filed_net is None)
    rows = [x for x in doc["rows"] if x["year"] == year]
    if not rows and (created > 0.005 or balance > 0.005):
        raise LedgerUnavailable(
            f"`tjs carryover --json` has no row for {year}, a year with a loss"
            + ("" if created > 0.005 else " carried in or left to carry"))
    try:
        why, off, grown = cant_tell_text(doc), not_in_nets(doc), grown_texts(doc)
        whole, empty, older = whole_text(doc), empty_text(doc), earlier_kept_text(doc)
    except ValueError as e:
        raise LedgerUnavailable(str(e)) from None
    if why:
        raise LedgerUnavailable(why)
    stated = {str(x["year"]): _ledger_amount(x, "carried_back_stated")
              for x in doc["rows"]
              if x["year"] < year and x.get("carried_back_stated") is not None}
    # The years a carry-back went to: this year's, and the earlier years' the
    # person gave (a lock's own record of its year is the lock's).
    to: Dict[str, float] = {}
    for x in rows:
        for t, a in _carried_back_to(x).items():
            to[str(t)] = M.shown(to.get(str(t), 0.0) + a, 2)
    met = doc.get("claims_met")
    try:
        claims_met_read(met or {}, year)
    except ValueError as e:
        raise LedgerUnavailable(f"`tjs carryover --json`: {e}") from None
    said = [x.get("carried_back_to_said") or x.get("carried_back_split") for x in rows]
    stated_to = {str(x["year"]): {str(t): a for t, a in _carried_back_to(x).items()}
                 for x in doc["rows"]
                 if x["year"] < year and x.get("carried_back_to_said")
                 and x.get("carried_back_to_in_lock") != x["year"]}
    # Those the year's own lock keeps, whatever the rows show of them: a close on the same
    # lines lost them, and the next one could not tell a changed entry (TJ-6611).
    kept = doc.get("carry_back_kept") or {}
    if not isinstance(kept, dict):
        raise LedgerUnavailable(f"`tjs carryover --json` gave carry_back_kept {kept!r}")
    for y, v in kept.items():
        by = _carried_back_to({"year": y, "carried_back_to": v}) if isinstance(v, dict) else None
        stated[y] = (M.shown(sum(by.values()), 2) if by is not None
                     else _ledger_amount({"year": y, "kept": v}, "kept"))
        if by is not None:
            stated_to[y] = {str(t): a for t, a in by.items()}
    return CarryBack(sum(_ledger_amount(x, "carried_back") for x in rows),
                     split_left_out(doc, year), stated=stated or None,
                     not_in_nets=off or None, to=to or None,
                     to_split=next((s for s in said if s), None),
                     stated_to=stated_to or None, claims_met=met or None,
                     grown=grown or None, whole=whole, empty=empty, from_lock=older)


def _stale_opening(root: Path, source: Any) -> Optional[str]:
    """Why the net capital loss a Canadian estimate took in can't be carried
    or locked: the close-year lock it came from (`source`, the estimate's
    `carry_sources` label) opened from an earlier record that was closed again
    since (`tjs close-year --force`), so its closing is built on a balance that
    record no longer carries. None when the figure is typed in, the lock names
    no record, or the record still carries what the lock opened with (backlog
    TJ-4883; `tjs carryover` warns of the same lock, TJ-1587). Each record
    behind that lock is read too: with 2022 closed again and 2023 not, 2024's
    lock agrees with 2023's and all three are wrong. The oldest is named, the
    first to close again (backlog TJ-6560)."""
    from taxjson.bin import taxjson_carryover as _co
    from taxjson.lib import filed_locks
    from taxjson.lib.carry_back import years_text
    rec = filed_locks.record_of_label(root / "filed" / "lock.json", source)
    found: Optional[Tuple[Tuple[int, Path], Dict[str, Any]]] = None
    chain: Dict[Path, int] = {}
    while rec is not None and rec[1] not in chain:
        chain[rec[1]] = rec[0]
        try:
            stale = _co.lock_figure(rec[1], "canada").get("opening_stale")
            label = filed_locks.load_lock_json(rec[1])[
                "carryforwards"]["net_capital_loss"].get("opening_source")
        except (_co.LockUnreadable, OSError, ValueError, TypeError, KeyError,
                AttributeError):
            break
        found = (rec, stale) if stale else found
        rec = filed_locks.record_of_label(rec[1], label)
    if found is None:
        return None
    rec, stale = found
    after = sorted(y for y in chain.values() if y > rec[0])
    return (f"{rec[0]}'s close-year lock opened with "
            f"{M.shown(stale['opening'], 2):,.2f}, but the record it took that "
            f"from now carries {M.shown(stale['record_now'], 2):,.2f}: {rec[0]} "
            f"was not closed again after that record changed. Close {rec[0]} "
            f"again first (`tjs close-year --force` in {rec[0]}'s project), "
            + (f"then {years_text(after)}, " if after else "")
            + "then come back to this year")


def _lock_gap(root: Path, year: Any, source: Any, asks: bool = False
              ) -> Tuple[Optional[str], Optional[str]]:
    """(why the net capital loss a Canadian estimate took in can't be carried or locked,
    what to say of it otherwise) where the lock it came from (`source`, as
    `_stale_opening`'s) is older than last year's. The years between have none: by their
    rows or claims here one can have used that balance or added to it, and the opening
    holds nothing of it (lib/carry_back `opening_gap`; backlog TJ-6610). With nothing of
    them here the balance is used, and said (`opening_note`; not of a year the person
    answered for). `asks`: the caller asks the ledger's own
    question next (`_carry_back`), so an open one comes first: its answer can be that a
    year between carried its whole loss back, and then the opening stands."""
    from taxjson.lib import filed_locks
    from taxjson.lib.carry_back import cant_tell_text, opening_gap_text, opening_note
    rec = filed_locks.record_of_label(root / "filed" / "lock.json", source)
    if rec is None or year is None or rec[0] >= int(year) - 1:
        return None, None
    try:
        doc = _ledger_doc(root, on_books=True)
        why = opening_gap_text(doc)
        if why and asks and cant_tell_text(doc):
            return None, None
        return why or None, opening_note(doc, rec[0], int(year)) or None
    except (LedgerUnavailable, ValueError) as e:
        return (f"the year opens on {rec[0]}'s lock, and what the years since did to that "
                f"balance could not be checked: {e}"), None


def _claims_back(cfg: Dict[str, Any], year: Any) -> bool:
    from taxjson.lib.project_tables import claims_back
    return claims_back(cfg, year)


def _gain_left_out(root: Path, cfg: Dict[str, Any], settings: Settings,
                   ncl: Dict[str, Any], accepted: Optional[str]) -> None:
    """close-year (cli/file `_carryforwards_for_lock`): a lock with no loss to
    split whose split can still move: a gain on books that leave out a sale
    of the year with an unknown cost is no proof there is no loss, and a loss
    [carryover] claimed carries back (T1A); the ledger marks it where a result
    of such a sale can move what the year carries back. So the stop and the record of
    `_split_for_lock` follow, on the ledger's own rule (lib/carry_back
    `split_left_out`; backlog TJ-1488). Only with a claim in reach; the
    books' net, as the estimate's ledger folds it (a filed return's holds the
    year's sales: no call). A ledger that can't be used checks nothing here,
    and says so: no carry-back of the lock rests on it."""
    from taxjson.lib.carry_back import incomplete_record, split_left_out
    if not _claims_back(cfg, settings.year):
        return
    try:
        left = split_left_out(_ledger_doc(root, on_books=True),
                              int(settings.year or 0))
    except LedgerUnavailable as e:
        _out.warn("could not check whether this year's sales with an unknown "
                  "cost can make a loss that [carryover] claimed carries back "
                  "(`tjs carryover`): the carryover ledger could not be used",
                  prog=_cmd_prog(), details=[str(e)])
        return
    if left:
        _stop_on_incomplete_split(left, accepted, int(settings.year or 0), False)
        ncl["carry_back_incomplete"] = incomplete_record(left)


def _stop_on_incomplete_split(incomplete: Dict[str, Any], accepted: Optional[str],
                              year: int, loss: bool) -> None:
    """close-year (cli/file `_split_for_lock`, `_gain_left_out`): the year's
    T1A carry-back rests on a ledger that left sales with an unknown cost out:
    stop, or, `accepted` (how: --force, or the yes of close-year's question),
    lock it and say so, naming them in the default view too. A stop with a way
    past it: an unknown cost can be settled, and no hand-reported result can
    be entered in the ledger (the owner's decisions, backlog TJ-1436, TJ-1460,
    TJ-1463). The words follow the year's row (`loss`: the year has a loss of
    its own) and the sales (lib/carry_back `split_words`; TJ-1487, TJ-1488)."""
    from taxjson.lib.carry_back import split_words
    sales = [f"- {s.get('date')} {s.get('symbol')}"
             + (f" ({s['account']})" if s.get("account") else "")
             + f": proceeds {M.shown(s.get('proceeds') or 0.0, 2):,.2f}"
             for s in incomplete.get("sales") or [] if _good_left_out_sale(s)]
    if len(sales) > 5:
        sales[5:] = [f"- and {len(sales) - 5} more (`tjs carryover --json`)"]
    said = split_words(incomplete, year, loss)
    if accepted:
        _out.show(_out.message(
            "warning", f"{said.accepted} ({accepted})",
            prog=_cmd_prog(), details=sales, stream=sys.stderr), sys.stderr)
        return
    _die(said.head, *sales, *said.why,
         "Give them a cost (`tjs find-missing-history`), `tjs run`, then "
         "close; or, if the cost stays unknown, pass --force to lock the "
         f"{said.locks} as computed. Nothing was written.")


def _box18_by_year(root: Path, accounts, *, refuse: bool) -> Dict[int, float]:
    """{tax year: T5 box 18 capital-gains dividends} named in
    [[capital_gains_dividends]] of `accounts`, in the base currency, from
    the run's split the estimate takes (cli/common `_box18_split`: one
    figure, TJ-5621, TJ-5674; `refuse` its caller's). {} without the
    map."""
    split = _box18_split(root, refuse=refuse)
    return split.by_year(accounts) if split else {}


def _carryover_argv(args: argparse.Namespace, *, filed_net: Optional[float] = None,
                    on_books: bool = False) -> List[str]:
    """`tjs carryover`'s taxjson-carryover arguments for the project
    `args.dir`, before its output flags (`--json`, `--brief`): every taxable
    account's full-history book, the combined sheltered book for wash-window
    context, the run's engine flags and what was filed (`_carryover_filing_flags`:
    taxjson.toml's [carryover] claimed, each filed-year lock, box 18, the RETURN
    row). Its stops come first (no taxable account, a missing base book, books
    of the other country or older than the inputs, a prior_year_record that
    cannot be used), then its warnings (deferred books, the run state).
    `filed_net`, `on_books`: the project year's net the fold takes, for
    close-year and the estimate (`_ledger_doc`, TJ-5639): a return filed with
    another tool's gain, or the books' with the year's own lock not read at
    all; with neither, the lock's when it records a filed return (backlog
    TJ-1452, TJ-1493, TJ-1573)."""
    root = Path(args.dir).resolve()
    cache = root / "work"
    cfg = load_config(root)
    settings = settings_of(cfg)

    taxable = [n for n, c in accounts_of(cfg).items()
               if c.taxable]
    if not taxable:
        _die("no taxable accounts in taxjson.toml")
    _acct_cfg = accounts_of(cfg)
    base_argv: List[str] = []
    crypto_argv: List[str] = []
    missing: List[str] = []
    for name in taxable:          # taxjson.toml order (CA-DATE-14)
        base = cache / f"{name}_base.json"
        if not base.exists():
            missing.append(name)
        elif account_of(_acct_cfg, name).crypto:
            crypto_argv += ["--crypto", str(base)]
        else:
            base_argv.append(str(base))
    # An account the last run skipped for having no inputs has no books
    # to miss — the warning fired for the scaffold's empty `crypto`
    # account on every carryover (R1-264), unlike t1135 and the rest.
    missing = [n for n in missing
               if n not in _accounts_skipped_for_no_inputs(root)]
    if missing:
        # Exit 2 with or without a payment in [[capital_gains_dividends]] (TJ-5617), before
        # an entry the books cannot apply (TJ-5664); box 18 is the run's split, which reads
        # no base book (TJ-5674); the fix as sum gives it (a deferred account: elections first).
        _die_input(f"no base file for taxable account(s) {', '.join(missing)} in work/",
                   "The ledger would leave out the sales in a missing book.",
                   _rebuild_first(root, cfg))
    # A balance that goes on a return: the other country's books, then stale ones (read
    # to the project's year: TJ-5617), refused before the box 18 and lock readers, and
    # before no input at all: a taxable account with none is said in `tjs sum`'s one
    # sentence (TJ-6002).
    _refuse_other_country_books(root, cfg)
    _refuse_books_older_than_inputs(root, cfg, read_upto=settings.year)
    if not base_argv and not crypto_argv:
        _die(f"no taxable account has inputs: inputs/<account>/ holds no export or "
             f".tt file for {', '.join(taxable)}", "Add their exports, then `tjs run`.")
    # A crypto-only project passes its books as --crypto only: fed as
    # positional FILEs they lost the US no-wash pass (US-WASH-13; audit
    # A2-0146, A2-0411, A2-0412).
    argv = base_argv + crypto_argv + [
        "--country", _country(settings),
        "--base-currency", str(_base(settings)),
        # The same year attribution as run / close-year (R1-192).
        "--tax-date", _tax_date_basis(settings),
    ]
    if settings.year is not None:
        # Rows before the project year are flagged as possibly partial.
        argv += ["--project-year", str(int(settings.year))]
    sheltered_base = cache / "sheltered_base.json"
    if sheltered_base.exists():
        argv += ["--sheltered", str(sheltered_base)]
    # The run's flags (lib/engine_flags `engine_flags`, the one builder): the
    # same option timing as the returns, the same income dating (a listed
    # corporation's ROC on its pay date: audit A2-0123, A2-0339, A2-0341,
    # A2-1141), the .tt ALLOWLOSS positions and the missing history.
    # `account=None`: every taxable book, the equity ones and the crypto
    # ones each in their own pass (taxjson-carryover says their loss rule);
    # `root=None`: the filed years reach it as `_carryover_filing_flags`'
    # --filed-lock flags below, with the records behind them.
    argv += engine_flags(settings, None, root=None, cache=cache,
                         mh=_missing_history_arg(root))
    argv += _carryover_filing_flags(root, cfg, settings, taxable)
    # close-year's and the estimate's: the net the fold takes. Either flag and
    # the engine doesn't read the year's own lock at all; with neither it reads
    # it, for that net too (backlog TJ-1493, TJ-1573).
    if filed_net is not None:
        argv += [f"--filed-net={filed_net!r}"]
    _in = _carried_in(root, cfg)
    if _in is not None:
        # The balance a plain estimate takes in: the ledger asks what the
        # estimate would (backlog TJ-4885).
        argv += [f"--carried-in={_in[0]!r}"] + (["--carried-in-typed"] if _in[1] else [])
    if on_books:
        argv.append("--on-books")
    # Deferred / failed / validation-ERROR books drive it too, said (S048-21).
    _w = _grant_since_warning(settings, root, accounts_of(cfg))
    if _w:
        from taxjson.lib.out import warn as _warn
        _warn(_w, prog="tjs carryover")
    note_books(args, _warn_run_state(root, cfg))
    return argv


def _carryover_main(args: argparse.Namespace, *, filed_net: Optional[float] = None,
                    on_books: bool = False) -> Any:
    """`tjs carryover` (cli/file `cmd_carryover`) and the ledger the other
    commands read (`_ledger_run`): taxjson-carryover over `_carryover_argv`,
    --json or, without --details, its default view (--brief); its exit
    code."""
    from taxjson.bin import taxjson_carryover
    argv = _carryover_argv(args, filed_net=filed_net, on_books=on_books)
    if args.json:
        argv.append("--json")
    if not _details(args) and not getattr(args, "json", False):
        # Essentials first (docs/output-style.md): the stage's default
        # view; --details prints its whole report.
        argv.append("--brief")
    return taxjson_carryover.main(argv, said=said_by(args))


def _carryover_filing_flags(root: Path, cfg: Dict[str, Any], settings: Settings,
                            taxable: List[str]) -> List[str]:
    """`tjs carryover`'s flags for what was filed: the losses [carryover] claimed
    applied and carried back, each filed-year lock (with the records behind
    them), the T5 box 18 capital gains of each year and the project year's
    RETURN row. A prior_year_record that cannot be used stops the command, and
    box 18's reader can (`_box18_by_year`)."""
    from taxjson.bin import taxjson_carryover
    argv: List[str] = []
    # [carryover] claimed (taxjson.toml): the losses actually applied
    # on filed returns (checked with the rest of the config).
    from taxjson.lib.project_tables import claimed_losses
    for _y, _amt in sorted(claimed_losses(cfg)[0].items()):
        argv += ["--claimed-year", f"{_y}={_amt!r}"]
    if _country(settings) == "canada":
        # A total, or by the year it went to (YEAR:TARGET=AMOUNT; TJ-4882).
        from taxjson.lib.project_tables import carried_back_entries, earlier_losses
        _backs, _to, _ = carried_back_entries(cfg)
        for _y, _amt in sorted(_backs.items()):
            argv += [a for _t, _a in sorted(_to.get(_y, {}).items())
                     for a in ("--carried-back-year", f"{_y}:{_t}={_a!r}")] or [
                "--carried-back-year", f"{_y}={_amt!r}"]
        for _y, _amt in sorted(earlier_losses(cfg)[0].items()):
            argv += ["--carried-back-year", f"earlier:{_y}={_amt!r}"]
    argv.append("--claims-in-project")      # the notes name the toml
    # Each filed-year lock — this project's filed/<year>.json and the
    # prior_year_record lock of the per-year layout (A2-0338, A2-0121):
    # a year before the project year takes what the lock says was
    # filed; a later one is compared (S047-21, S048-20). An unreadable
    # lock is named, never skipped (A2-0336).
    from taxjson.lib import filed_locks
    try:
        _locks = filed_locks.project_locks(root, settings)
    except filed_locks.PriorRecordError as e:
        _die(str(e))
    if _country(settings) == "canada" and settings.year is not None:
        # ...and the records those locks opened from: what a rebuilt year's
        # return carried back is in its own lock (backlog TJ-1574).
        def _usable(p: Path, y: int) -> bool:
            try:
                return taxjson_carryover.lock_figure(p, "canada").get("year") == y
            except taxjson_carryover.LockUnreadable:
                return False
        _locks = filed_locks.records_behind(_locks, int(settings.year), _usable)
    for _yr, _lp, _where in _locks:
        argv += ["--filed-lock", f"{_yr}={_lp}"]
    # The prior_year_record lock deleted after its year was closed: named
    # as a lock that cannot be read (backlog TJ-0272).
    _mp = filed_locks.missing_prior_lock(root, settings)
    if _mp is not None and _mp[0] not in {y for y, _p, _w in _locks}:
        import os as _os
        argv += ["--filed-lock", f"{_mp[0]}={_os.path.normpath(_mp[1])}"]
    # T5 box 18 capital-gains dividends named in
    # [[capital_gains_dividends]] are capital gains of their year: the
    # estimate nets them, so the ledger does too (A2-0678).
    # (carryover, this function's one command, refuses stale books)
    for _y, _amt in sorted(_box18_by_year(root, taxable, refuse=True).items()):
        argv += ["--slip-gains", f"{_y}={_amt!r}"]
    _ret = _project_return_row(root, cfg, taxable)
    if _ret is not None:
        # The project year's net as the return files it (backlog
        # TJ-0208): what close-year records and the estimate taxes.
        argv += ["--return-row",
                 f"{int(settings.year)}={_ret['realized']!r}"]
    return argv


def _return_row_totals(cfg: Dict[str, Any], files: Dict[str, Path],
                       year: int) -> Optional[Dict[str, float]]:
    """`realized` and `disallowed` as `tjs sum`'s FOR THE RETURN row
    files them, for the taxable gains `files`: its one computation
    (lib/filing_figures `return_figures`, read off by `lock_return_row`;
    Canada: Schedule 3's gain and denied; USA: Form 8949's (h) and (g),
    the §1256 net of Form 6781 added to the gain), never a second sum of
    the lines (TJ-5910). The lock's `totals` round the engine's unrounded
    sum once, a cent or two apart on a large year: close-year and `tjs
    years` show these, check-filed compares the totals (backlog TJ-0192).
    None when the dispositions cannot be read."""
    import io
    from taxjson.lib.filing_figures import DispositionsRefused, lock_return_row, return_figures
    settings = settings_of(cfg)
    try:
        # (Form 8949's warnings are the filing commands' to say, not the lock's)
        with contextlib.redirect_stderr(io.StringIO()):
            (_y, is_us, _dk, _rows, _lines, _6781, total, *_gaps) = return_figures(
                {a: Path(p) for a, p in files.items()}, accounts_of(cfg), set(files), {},
                False, year=year, country=_country(settings),
                tax_date=_tax_date_basis(settings))
    except (DispositionsRefused, OSError, ValueError, KeyError, TypeError, SystemExit):
        return None
    return lock_return_row(total, is_us)


def _project_return_row(root: Path, cfg: Dict[str, Any],
                        taxable: List[str]) -> Optional[Dict[str, float]]:
    """The project year's RETURN row (`_return_row_totals`) over the
    taxable accounts' gains files in work/, for `tjs carryover`'s
    ledger (Canada: its net is one figure; backlog TJ-0208). None in a
    US project, with no year, or when a taxable account with books has
    no gains file of the year (a partial RETURN row is no figure)."""
    from taxjson.lib.report_model import resolve_gains_files
    settings = settings_of(cfg)
    if _country(settings) in ("us", "usa") or settings.year is None:
        return None
    cache = Path(root) / "work"
    files = {a: p for a, p in resolve_gains_files(cache).items()
             if a in taxable}
    books = {a for a in taxable if (cache / f"{a}_base.json").exists()}
    if not files or not books <= set(files) \
            or _artifact_year_mismatch(files, settings.year):
        return None
    return _return_row_totals(cfg, files, int(settings.year))
