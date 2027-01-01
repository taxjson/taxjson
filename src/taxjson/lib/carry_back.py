"""Whether a T1A carry-back's split rests on sales the carryover ledger left out.

One rule for what reads the ledger: the estimate, `close-year`'s stop, handoff's
note and the checklist's carryover step (backlog TJ-1453, TJ-1455, TJ-1469). It
reads a `tjs carryover --json` document, and takes a damaged one: the checklist
reads the child's output as it comes, and `cli.carry_ledger._ledger_doc` refuses it.
"""
from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from taxjson.lib.project_tables import EARLIER_KEY
from taxjson.model import money as M

# In a `claims_met` record: the part of the claim no year is known to have met, and the
# `earlier` amount the person gave for the claim, where they gave one.
OPEN_KEY = "open"
TOLD_KEY = "told"

# What a Canadian ledger's nets leave out of a year's return (the ledger's scope
# note; tax-logic CA-CARRY-04): a balance carried in can't be set against the
# nets of a rebuilt year to say what its return carried back (backlog TJ-4886).
NOT_IN_NETS = ("t3_box_21", "t5_box_18_unnamed", "fx_on_cash")
NOT_IN_NETS_TEXT = (
    "T3 box 21 capital gains, T5 box 18 gains not named in "
    "[[capital_gains_dividends]] and the FX gain or loss on foreign cash "
    "(line 15300)")
GAIN_NOT_IN_NETS_TEXT = (
    "T3 box 21, T5 box 18 not named in [[capital_gains_dividends]], an FX "
    "gain on foreign cash")
LOSS_NOT_IN_NETS_TEXT = "an FX loss on foreign cash"

# How the checklist's carryover step opens when a split rests on left-out sales.
# `close-year` reads it to tell this item, answered yes, from the step's others.
SPLIT_ATTENTION = "[carryover] claimed folds on nets where"
_YEARS_SHOWN = 5


def _is_year(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _count(v: Any) -> int:
    """`v` when it is a count above 0, else 0."""
    return v if _is_year(v) and v > 0 else 0


def _is_amount(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _rows(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = doc.get("rows")
    return [x for x in rows if isinstance(x, dict) and _is_year(x.get("year"))
            ] if isinstance(rows, list) else []


def left_out_marks(doc: Dict[str, Any]) -> Dict[int, Dict[int, List[int]]]:
    """A Canadian ledger's `carry_back_left_out`: {year: {claim year: the
    years of the sales with an unknown cost these nets leave out whose result
    can change what that year carries back to the [carryover] claimed amount
    under it}}: the ledger folded again on the results they can have
    (bin/taxjson_carryover `_left_out_moves`), past a lock too, through a
    claim it leaves pending, and in a gain year whose own sale can make a loss
    (backlog TJ-1487, TJ-1488).
    {} with none; ValueError for an entry that is not whole: `_ledger_doc`
    refuses it, the checklist's reading of the child takes none."""
    marks = doc.get("carry_back_left_out") if isinstance(doc, dict) else None
    if marks is None:
        return {}
    ok = isinstance(marks, dict) and all(
        str(y).isdigit() and isinstance(by, dict) and by and all(
            str(c).isdigit() and isinstance(ys, list) and ys
            and all(_is_year(v) for v in ys) for c, ys in by.items())
        for y, by in marks.items())
    if not ok:
        raise ValueError(f"`tjs carryover --json` gave carry_back_left_out "
                         f"{marks!r}")
    return {int(y): {int(c): sorted(set(ys)) for c, ys in by.items()}
            for y, by in marks.items()}


def left_out_unchecked(doc: Dict[str, Any]) -> Dict[int, int]:
    """A Canadian ledger's `carry_back_left_out_unchecked`: {year: the count
    of years of sales left out}, where they were too many to fold every
    result and `carry_back_left_out` names every claim the year can carry
    back to (bin/taxjson_carryover `_left_out_moves`; backlog TJ-5291). {}
    with none; ValueError for an entry that is not whole."""
    by = doc.get("carry_back_left_out_unchecked") if isinstance(doc, dict) else None
    if by is None:
        return {}
    if not (isinstance(by, dict) and all(str(y).isdigit() and _count(n)
                                         for y, n in by.items())):
        raise ValueError(f"`tjs carryover --json` gave carry_back_left_out_unchecked "
                         f"{by!r}")
    return {int(y): n for y, n in by.items()}


def _marks_of(doc: Dict[str, Any], year: int) -> Dict[int, List[int]]:
    try:
        return left_out_marks(doc).get(year, {})
    except ValueError:
        return {}


def ledger_left_out(doc: Dict[str, Any], year: int) -> Optional[Dict[str, Any]]:
    """{years, sales, `undated` when so, `claims` where the ledger names them,
    and `unchecked` where it named them without every fold} of the sales
    with an unknown cost whose results can still move
    `year`'s figures in this ledger, None when no such sale. A later year's
    cannot. One at or before the last locked year before `year` only where the
    ledger marks it (`left_out_marks`): through a [carryover] claimed amount
    that lock left pending (the balance restarts from the lock, the claim
    survives it), or a lock that records its split rests on it (backlog
    TJ-1487). A sale with no year cannot be cleared by either (backlog
    TJ-1453, TJ-1455)."""
    rows = _rows(doc)
    locked = max((x["year"] for x in rows
                  if x.get("balance_from_lock") and x["year"] < year),
                 default=None)
    marked = {v for ys in _marks_of(doc, year).values() for v in ys}

    def counts(y: int) -> bool:
        return y in marked or (y <= year and (locked is None or y > locked))

    listed = doc.get("incomplete_years")
    years = sorted(
        {y for y in (listed if isinstance(listed, list) else [])
         if _is_year(y) and counts(y)}
        | {x["year"] for x in rows if x.get("incomplete") and counts(x["year"])}
        | {y for y in marked if y <= year})
    excluded = doc.get("excluded_unknown_cost")
    sales = [e for e in (excluded if isinstance(excluded, list) else [])
             if isinstance(e, dict)
             and (not _is_year(e.get("year")) or counts(e["year"]))]
    undated = any(not _is_year(e.get("year")) for e in sales)
    if not years and not undated:
        return None
    # The [carryover] claimed years whose part carried back those sales can
    # move, where the ledger knows: what close-year and handoff name.
    claims = {c: vs for c, ys in _marks_of(doc, year).items()
              if (vs := [v for v in ys if v in years])}
    try:
        unchecked = left_out_unchecked(doc).get(year) if claims else None
    except ValueError:
        unchecked = None
    return {"years": years, "sales": sales,
            **({"undated": True} if undated else {}),
            **({"claims": claims} if claims else {}),
            **({"unchecked": unchecked} if unchecked else {})}


def _claim_pending(doc: Dict[str, Any], year: int, row: bool) -> bool:
    """Whether the ledger has a [carryover] claimed amount still pending that a
    loss of `year` can carry back to: one under the 3 years before it, unmet
    (`claims_waiting`; `claims_beyond`, the 3rd year's, when `year` has a row:
    with none it can hold a claim past its window)."""
    if doc.get("project_year") not in (None, year):
        return False
    waiting = doc.get("claims_waiting")
    beyond = (float(doc["claims_beyond"]) if _is_amount(doc.get("claims_beyond"))
              else 0.0)
    return (isinstance(waiting, dict) and any(
        str(c).isdigit() and year - 3 <= int(c) < year and _is_amount(a) and a > 0.005
        for c, a in waiting.items())) or (row and beyond > 0.005)


def split_left_out(doc: Dict[str, Any], year: int) -> Optional[Dict[str, Any]]:
    """`ledger_left_out`, when there is a split for those sales to move: the
    ledger's row for `year` shows a loss or a carry-back, or the ledger marks
    a claim the sales can move (`left_out_marks`: through a claim a lock
    between them leaves pending, TJ-1487; a gain year's own sale, which can
    make a loss to carry back, TJ-1488), or a sale with no year meets a claim
    still pending (it may be the year's own). A carried-in balance alone is no
    split, but the row can carry back with no loss this year, when the lock
    before it recorded none (backlog TJ-1454). A row on a filed return is
    spared the year's own sales (`filed_left_out`; TJ-1490)."""
    left = ledger_left_out(doc, year)
    if left is None:
        return None
    row = next((x for x in _rows(doc) if x["year"] == year), None)
    x = row or {}
    filed = x.get("net_source") == "filed_return"
    # A figure of another kind is no split; NaN compares False.
    split = ((_is_amount(x.get("carried_back")) and x["carried_back"] > 0.005)
             or (_is_amount(x.get("net_gain")) and x["net_gain"] < -0.005)
             or any(v != year or not filed
                    for ys in _marks_of(doc, year).values() for v in ys)
             or (not filed and bool(left.get("undated"))
                 and _claim_pending(doc, year, row is not None)))
    if not split:
        return None
    return filed_left_out(left, year) if filed else left


def filed_left_out(left: Optional[Dict[str, Any]], year: int
                   ) -> Optional[Dict[str, Any]]:
    """A `split_left_out` result for a year whose net is the filed return's:
    that figure already holds the year's own sales, so a cost found later
    cannot move it, as with a locked year. An earlier year's sale and one with
    no year still can (backlog TJ-1474)."""
    if not left:
        return None
    years = [y for y in left.get("years") or [] if y != year]
    sales = [s for s in left.get("sales") or [] if s.get("year") != year]
    if not years and not left.get("undated"):
        return None
    claims = {c: [v for v in ys if v != year] for c, ys in _claims_of(left).items()}
    out = {**left, "years": years, "sales": sales}
    out.pop("claims", None)
    return {**out, **({"claims": {c: ys for c, ys in claims.items() if ys}}
                      if any(claims.values()) else {})}


def left_out_text(left: Dict[str, Any]) -> str:
    """The years of a `ledger_left_out` result (or of a lock's record of one)
    for a sentence, short enough for a line of its own."""
    years = left.get("years")
    years = [str(y) for y in years] if isinstance(years, list) else []
    if len(years) > _YEARS_SHOWN:
        years[_YEARS_SHOWN:] = [f"and {len(years) - _YEARS_SHOWN} more"]
    if left.get("undated"):
        years.append("undated")
    n = _count(left.get("unchecked"))
    return ", ".join(years) + (f"; {n} years in all, not checked in full" if n else "")


def incomplete_record(left: Dict[str, Any]) -> Dict[str, Any]:
    """What a lock records of a `split_left_out` result
    (`carry_back_incomplete`): the years, `undated` when so, each sale by its
    date, symbol and account, the [carryover] claimed years whose part
    carried back they can move (`claims`, where the ledger said), and the
    count of years when they were too many to check in full (`unchecked`), so
    the next year's handoff can name them (backlog TJ-1487, TJ-1488,
    TJ-5291)."""
    sales = [{k: e[k] for k in ("date", "symbol", "account")
              if isinstance(e.get(k), str) and e[k]}
             for e in left.get("sales") or [] if isinstance(e, dict)]
    claims = _claims_of(left)
    n = _count(left.get("unchecked"))
    return {"years": list(left.get("years") or []),
            **({"undated": True} if left.get("undated") else {}),
            **({"sales": [e for e in sales if e]} if any(sales) else {}),
            **({"claims": {str(c): ys for c, ys in claims.items()}} if claims else {}),
            **({"unchecked": n} if n else {})}


def claims_text(left: Dict[str, Any]) -> str:
    """The [carryover] claimed years a result (or a lock's record of one)
    names as moved, for a sentence; "" with none."""
    return years_text(sorted(_claims_of(left)))


def _claims_of(left: Dict[str, Any]) -> Dict[int, List[int]]:
    """A result's (or a lock's record's) `claims`, {claimed year: sale years},
    the entries that are whole."""
    by = left.get("claims")
    return {int(c): sorted(v for v in ys if _is_year(v))
            for c, ys in (by.items() if isinstance(by, dict) else ())
            if str(c).isdigit() and isinstance(ys, list)}


class SplitWords(NamedTuple):
    """What close-year says of a split resting on sales with an unknown cost:
    the headline, the reasons, what --force locks, and the warning it locks
    with (`split_words`)."""
    head: str
    why: List[str]
    locks: str
    accepted: str


def split_words(left: Dict[str, Any], year: int, loss: bool) -> SplitWords:
    """The words for `left` (a `split_left_out` result) in `year`, each true of
    the row and the sales: "this year's loss" only where the year has one
    (`loss`), the loss a sale can make only for a sale of the year itself (or
    one with no year, which may be), and a sale of an earlier year by the
    [carryover] claimed years whose part still unmet its result can change
    (backlog TJ-1487, TJ-1488)."""
    years = left_out_text(left)
    sold = [y for y in left.get("years") or [] if _is_year(y)]
    earlier = [y for y in sold if y < year]
    own = year in sold or bool(left.get("undated"))
    by_earlier = sorted(c for c, ys in _claims_of(left).items() if any(v < year for v in ys))
    claims = years_text(by_earlier)
    if loss:
        head = f"the split of this year's loss leaves out sales with an unknown cost ({years})"
        accepted = (f"locking a split of this year's loss that leaves out sales with an "
                    f"unknown cost ({years})")
    elif year in sold:
        head = f"this year's gain leaves out sales with an unknown cost ({years})"
        accepted = (f"locking a gain that leaves out sales with an unknown cost ({years}): "
                    f"they can make a loss [carryover] claimed carries back")
    else:
        head = f"this year's carry-back rests on sales with an unknown cost ({years})"
        accepted = f"locking a carry-back that rests on sales with an unknown cost ({years})"
    sales = [e for e in left.get("sales") or [] if isinstance(e, dict)]
    n_own = sum(1 for e in sales if e.get("year") == year or not _is_year(e.get("year")))
    n_earlier = sum(1 for e in sales if _is_year(e.get("year")) and e["year"] < year)
    why = []
    if own:
        what = "Its result" if n_own <= 1 else "Their results"
        why.append(("A sale with no year may be this year's own. " if year not in sold else "")
                   + (f"{what} can change this year's loss, so the part of it [carryover] "
                      f"claimed carries back may change." if loss else
                      f"{what} can make a loss of this year, and [carryover] claimed carries "
                      f"a loss back (T1A): the lock would then carry part of it back."))
    if earlier:
        n = len(by_earlier)
        why.append(f"The result of the {years_text(earlier)} "
                   + ("sale" if n_earlier <= 1 else "sales")
                   + " can change how much of "
                   + (f"[carryover] claimed {claims}" if claims else "[carryover] claimed")
                   + " is still unmet when this year folds, so what this year carries back"
                   + (" to it" if n == 1 else " to them" if n > 1 else "") + " may change.")
    many = _count(left.get("unchecked"))
    if many:
        why.append(f"With {many} years of such sales the ledger does not fold every result "
                   f"they can have: it names every [carryover] claimed year this year can carry "
                   f"back to, so the split may not in fact move.")
    return SplitWords(head, why, "split" if loss else "year", accepted)


def sales_text(left: Dict[str, Any], shown: int = 3) -> str:
    """The sales of a `ledger_left_out` result (or of a lock's record of one)
    for a sentence: "2022-03-01 QZRX.TO in margin", the first `shown` of them;
    "" with none named."""
    names = []
    for e in left.get("sales") or []:
        if not isinstance(e, dict) or not e.get("symbol"):
            continue
        names.append(" ".join(str(e[k]) for k in ("date", "symbol") if e.get(k))
                     + (f" in {e['account']}" if e.get("account") else ""))
    if len(names) > shown:
        names[shown:] = [f"and {len(names) - shown} more"]
    return ", ".join(names)


def years_text(years: List[int]) -> str:
    names = [str(y) for y in years]
    return (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1
            else "".join(names))


def cant_tell(doc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A Canadian ledger's `carry_back_cant_tell`, None when it can tell (or
    the entry is no such thing): {years, books, answered, if_none, if_all}.
    `years` are rebuilt years before the project year that could have carried
    a loss back to a [carryover] claimed amount, with no lock to say what their
    return did; `books` and `least`: {year: the most and the least it carried
    back, by the books and any balance the person gave}; `answered`: the
    [carryover] carried_back entries in use; `if_none` and `if_all` are the
    project year's carried_back and the carryforward its lock would record
    (with `loss_left`, the loss the estimate has to split) at the least and
    at the most. They differ, so the ledger's rows are working, not an answer
    (backlog TJ-1574; bin/taxjson_carryover `_canada_ledger`). `by_books_nets`,
    when a balance the person gave follows those years: what it would say on
    the books' nets alone (`_by_books_text`; backlog TJ-4886). `books_to`:
    {year: {earlier year: amount}} for each of `years` whose carry-back, as the
    books read, could have gone to more than one [carryover] claimed year: the
    split the ledger proposes, the oldest first (backlog TJ-4882). `absent`: those of
    `years` with neither a row nor a lock here, whose most is what is left of the claims
    (backlog TJ-6611).
    `before_books`, where a loss from before the books can have met a claim
    instead: {year: the project's, claims: {claimed year: the part it can have
    met}, earlier: {reading: {claimed year: what the losses of the years before it
    then met of all of its claim}}}. With `years` the project year alone, `if_none`
    is that reading; else `figures` is, a third one. The line for each reading then
    says who met all of each claim: the project year's own carry-back and `earlier`
    too (backlog TJ-6557)."""
    ct = doc.get("carry_back_cant_tell") if isinstance(doc, dict) else None
    if not isinstance(ct, dict):
        return None
    years, books = ct.get("years"), ct.get("books")
    if not (isinstance(years, list) and years and all(_is_year(y) for y in years)
            and isinstance(books, dict)
            and all(_is_amount(books.get(str(y))) for y in years)):
        return None
    answered = ct.get("answered", {})
    if not (isinstance(ct.get("absent", []), list) and all(
            y in years for y in ct.get("absent", []))):
        return None
    if not (isinstance(answered, dict)
            and all(_is_amount(v) or _is_split(v) for v in answered.values())
            and _is_splits(ct.get("books_to", {}))):
        return None
    for side in ("if_none", "if_all"):
        fig = ct.get(side)
        if not (isinstance(fig, dict) and _is_amount(fig.get("carried_back"))
                and _is_amount(fig.get("carryforward"))):
            return None
    early = ct.get("before_books")
    if early is not None and not (
            isinstance(early, dict) and _is_year(early.get("year"))
            and _is_split(early.get("claims")) and _is_split(early.get("old_locks", {}))
            and isinstance(early.get(EARLIER_KEY), dict)
            and all(_is_split(early[EARLIER_KEY].get(k))
                    for k in ("if_none", "if_all", "figures"))
            and (years == [early["year"]] or (
                isinstance(early.get("figures"), dict)
                and all(_is_amount(early["figures"].get(k))
                        for k in ("carried_back", "carryforward"))))):
        return None
    return ct


def _own_claims(ct: Dict[str, Any]) -> bool:
    """Whether a `cant_tell` entry asks about the project year's own carry-back
    alone: its T1A, or a loss from before the books (TJ-6557)."""
    return bool(ct.get("before_books")) and ct["years"] == [ct["before_books"]["year"]]


def readings_when(ct: Dict[str, Any]) -> Tuple[str, str]:
    """The two readings of a `cant_tell` entry, each to follow "if"."""
    if _own_claims(ct):
        claims = years_text(sorted(int(c) for c in ct["before_books"]["claims"]))
        return (f"its T1A met the {claims} claim",
                "a loss from before these books did")
    return (f"{years_text(ct['years'])} carried back "
            + ("all of the claim left" if set(ct["years"]) <= set(ct.get("absent", ()))
               else "what these books show"), "nothing")


def not_in_nets(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A Canadian ledger's `carried_in_not_in_nets`: for each balance the
    person gave that their [carryover] carried_back entries don't leave on the
    books' nets, {into, carried_in, leaves, leaves_least, years, and
    gain_not_in_nets or loss_not_in_nets; carried_in_lock when the balance is
    the opening that year's lock took from [estimate] other_losses, and
    answered_in_lock when the answers are a lock's record, not this
    project's entries}. [] with none; ValueError for an
    entry that is not whole: what reads the ledger says so, never less than
    the ledger did (backlog TJ-4886)."""
    entries = doc.get("carried_in_not_in_nets") if isinstance(doc, dict) else None
    if entries is None:
        return []
    ok = isinstance(entries, list) and all(
        isinstance(h, dict) and _is_year(h.get("into"))
        and isinstance(h.get("years"), list) and h["years"]
        and all(_is_year(y) for y in h["years"])
        and all(_is_amount(h.get(k)) for k in ("carried_in", "leaves", "leaves_least"))
        and (_is_amount(h.get("gain_not_in_nets"))
             != _is_amount(h.get("loss_not_in_nets")))
        for h in entries)
    if not ok:
        raise ValueError(f"`tjs carryover --json` gave carried_in_not_in_nets "
                         f"{entries!r}")
    return entries


def not_in_nets_text(h: Dict[str, Any]) -> str:
    """One `not_in_nets` entry as a sentence. Both figures are the person's,
    from filed forms, and both are used as given: the sentence says what must
    then be true of those returns, and what to check."""
    gain = _is_amount(h.get("gain_not_in_nets"))
    amount = h["gain_not_in_nets"] if gain else h["loss_not_in_nets"]
    one = len(h["years"]) == 1
    answers = (f"the answers {h['answered_in_lock']}'s close-year lock recorded "
               f"(carry_back_stated)" if _is_year(h.get("answered_in_lock"))
               else "your [carryover] carried_back entries")
    balance = (f"{h['carried_in_lock']}'s lock opened with {h['carried_in']:,.2f} "
               f"(its [estimate] other_losses)" if _is_year(h.get("carried_in_lock"))
               else f"you carried in {h['carried_in']:,.2f} ([estimate] other_losses)")
    return (
        f"{answers} leave {h['leaves']:,.2f} "
        f"carried into {h['into']} on these books' nets"
        + (f" ({h['leaves_least']:,.2f} if the gains between took all they "
           f"could)" if h["leaves"] - h["leaves_least"] > 0.005 else "")
        + f"; {balance}, "
        f"{amount:,.2f} {'less' if gain else 'more'}. Both hold only if the "
        f"{'return' if one else 'returns'} of {years_text(h['years'])} had "
        f"{amount:,.2f}"
        + (" or more of capital gains" if gain else " of capital losses")
        + " that are not in these nets ("
        + (GAIN_NOT_IN_NETS_TEXT if gain else LOSS_NOT_IN_NETS_TEXT)
        + "): check " + ("those answers" if _is_year(h.get("answered_in_lock"))
                         else "the entries") + " and that balance against "
        + ("that return" if one else "those returns"))


def _is_split(v: Any) -> bool:
    """A carry-back by the year it went to: {year: amount}."""
    return isinstance(v, dict) and all(
        str(t).isdigit() and _is_amount(a) for t, a in v.items())


def claims_met_read(v: Any, year: int) -> Dict[int, Dict[str, Any]]:
    """`claims_met` (a lock's of `year`, the ledger's, the estimate's: who met how much
    of each [carryover] claimed amount, bin/taxjson_carryover `_WhoMet`) as {claimed
    year: {claimed, earlier, by: {loss year: what its T1A carried back}, open?, told?}},
    `open` the part a year these books hold nothing of can have met, `told` the `earlier`
    amount the person gave; ValueError when it is not whole."""
    out: Dict[int, Dict[str, Any]] = {}
    for c, rec in v.items() if isinstance(v, dict) else [("", v)]:
        by = {k: a for k, a in rec.items() if str(k).isdigit()} if isinstance(rec, dict) else {}
        if not (isinstance(rec, dict) and str(c).isdigit() and year - 3 <= int(c) < year
                and by.keys() | {"claimed", EARLIER_KEY} == set(rec) - {OPEN_KEY, TOLD_KEY}
                and all(_is_amount(a) and 0 <= a < float("inf") for a in rec.values())
                and all(int(c) < int(k) <= year for k in by)):
            raise ValueError(f"claims_met is not {{YEAR: {{claimed, {EARLIER_KEY}, YEAR, open?, told?}}}} "
                             f"under the 3 years before {year}: {v!r}")
        out[int(c)] = {"claimed": float(rec["claimed"]), EARLIER_KEY: float(rec[EARLIER_KEY]),
                       "by": {int(k): float(a) for k, a in by.items()},
                       **{k: float(rec[k]) for k in (OPEN_KEY, TOLD_KEY) if k in rec}}
    return out


def claims_grown(doc: Dict[str, Any]) -> Dict[int, Dict[str, float]]:
    """A Canadian ledger's `claims_grown`: {claimed year: {at_close, now,
    carried_back, carried_back_to?}}, the [carryover] claimed amounts with more than they had when the
    project year was closed, the rest read as its own T1A. {} with none; ValueError
    when it is not whole."""
    v = doc.get("claims_grown", {}) if isinstance(doc, dict) else {}
    if not (isinstance(v, dict) and all(
            str(c).isdigit() and isinstance(g, dict) and all(
                _is_amount(g.get(k)) for k in ("at_close", "now", "carried_back"))
            and _is_split(g.get("carried_back_to", {}))
            for c, g in v.items())):
        raise ValueError(f"`tjs carryover --json` gave claims_grown {v!r}")
    return {int(c): g for c, g in sorted(v.items())}


def grown_acts(doc: Dict[str, Any]) -> List[Tuple[int, str]]:
    """The default view's lines for `claims_grown`: [(the project year, text)]."""
    return [(doc.get("project_year") or 0,
             f"claimed {c} is {g['now'] - g['at_close']:,.2f} more than its lock has, "
             f"read as its own T1A") for c, g in claims_grown(doc).items()]


def grown_texts(doc: Dict[str, Any]) -> List[str]:
    """`claims_grown` in sentences, with the line for the other reading."""
    year = doc.get("project_year") or 0
    return [f"[carryover] claimed {c} is {g['now']:,.2f}; "
            + (f"it was {g['at_close']:,.2f} when {year} was closed. The "
               f"{g['now'] - g['at_close']:,.2f} more is" if g["at_close"] > 0.005 else
               f"{year}'s close-year lock has none of it. It is")
            + f" read as {year}'s own T1A. If a later year's T1A carried it back, say what "
            f"{year}'s did, under [carryover] in taxjson.toml: `carried_back = {{ {year} = "
            f"{entry_text(g.get('carried_back_to') or g['carried_back']) if g['carried_back'] > 0.005 else 0} }}`"
            for c, g in claims_grown(doc).items()]


def earlier_kept(doc: Dict[str, Any]) -> Dict[int, float]:
    """A Canadian ledger's `earlier_from_lock`: {claimed year: the `earlier` amount the project
    year's own lock keeps as the person's, used where their entries have none of it now
    (TJ-6611)}. {} with none; ValueError when it is not whole."""
    v = doc.get("earlier_from_lock", {}) if isinstance(doc, dict) else {}
    if not _is_split(v):
        raise ValueError(f"`tjs carryover --json` gave earlier_from_lock {v!r}")
    return {int(c): a for c, a in sorted(v.items())}


def earlier_kept_act(doc: Dict[str, Any]) -> List[str]:
    """The default view's lines for `earlier_from_lock`."""
    return [f"`{EARLIER_KEY}` for {c}, {a:,.2f}: from {doc.get('project_year')}'s own lock"
            for c, a in earlier_kept(doc).items()]


def earlier_kept_text(doc: Dict[str, Any]) -> str:
    """`earlier_from_lock` in a sentence, with the entry to type where it was wrong. "" with
    none."""
    kept, year = earlier_kept(doc), doc.get("project_year")
    if not kept:
        return ""
    line = ", ".join(f"{c} = {a:.2f}" for c, a in kept.items())
    return (f"{year} was closed on `{EARLIER_KEY} = {{ {line} }}`, and [carryover] carried_back "
            f"has none of it now: it is still used. If it was wrong, type the right amount "
            f"in carried_back's `{EARLIER_KEY}`")


# What a person reads off a form is half of what every amount here is: capital losses are
# kept at 100%, and the forms state them at the 50% inclusion rate.
_TWICE = "line 25300, the T1A and the notice of assessment show half of it, so type twice that"


def _is_gap(v: Any) -> bool:
    """Whether `v` is whole: {lock, balance, years: {year: {applied} or {lost}}, unclaimed,
    whole} (bin/taxjson_carryover `_opening_gap`)."""
    return (isinstance(v, dict) and _is_year(v.get("lock")) and _is_amount(v.get("balance"))
            and isinstance(v.get("years"), dict) and bool(v["years"]) and all(
                str(y).isdigit() and isinstance(g, dict) and len(g) == 1
                and _is_amount(g.get("applied", g.get("lost"))) for y, g in v["years"].items())
            and all(isinstance(v.get(k, []), list) and all(
                how in v["years"].get(str(y), {}) for y in v.get(k, []))
                for k, how in (("unclaimed", "applied"), ("whole", "lost"))))


def opening_gap(doc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A Canadian ledger's `opening_gap` (`_is_gap`): the years after the lock the project
    year opens from whose returns can have moved that balance; of them, those with a gain and
    no [carryover] claimed entry, and those whose whole loss the claims can hold. None with
    none; ValueError when it is not whole."""
    v = doc.get("opening_gap") if isinstance(doc, dict) else None
    if v is not None and not _is_gap(v):
        raise ValueError(f"`tjs carryover --json` gave opening_gap {v!r}")
    return v


def opening_gap_act(gap: Dict[str, Any]) -> str:
    """The default view's line for `opening_gap`."""
    return (f"the year opens on {gap['lock']}'s lock, {gap['balance']:,.2f}: close "
            f"{years_text(sorted(map(int, gap['years'])))} first")


def _gap_here(gap: Dict[str, Any]) -> str:
    """The entries of this project that settle a year of `gap`, each with its case."""
    return "".join([f". If {y}'s return applied none of it, `{y} = 0` in [carryover] claimed here "
                    f"settles {y}" for y in gap.get("unclaimed", [])] + [
        f". If {y}'s T1A carried its whole loss back, `{y} = {gap['years'][str(y)]['lost']:.2f}` in "
        f"[carryover] carried_back here settles {y}" for y in gap.get("whole", [])])


def opening_gap_text(doc: Dict[str, Any]) -> str:
    """Why the balance of a Canadian ledger's `opening_gap` can't be carried or locked,
    and what settles it, the act first: a narrow view cuts the rest. What this project can
    say of a year comes before closing it, and closing one names what its T1A carried back:
    closed without that, a loss used twice is locked (TJ-6610). "" with none."""
    gap = opening_gap(doc)
    if not gap:
        return ""
    did = "; ".join(
        f"{y} has no close-year lock, and "
        + (f"its return can have applied up to {g['applied']:,.2f} of that" if "applied" in g
           else f"lost {g['lost']:,.2f}, not in that") for y, g in sorted(gap["years"].items()))
    one, here = len(gap["years"]) == 1, _gap_here(gap)
    lost = [y for y, g in sorted(gap["years"].items()) if "lost" in g]
    whose = "its" if one else "a year's"
    own = (f". Where {whose} T1A carried a loss back, its "
           f"[carryover] carried_back needs `{lost[0]} = AMOUNT, {EARLIER_KEY} = {{ YEAR = AMOUNT }}` "
           f"too: `{EARLIER_KEY}` is what older losses met of each claim that went to" if lost else "")
    return (f"{opening_gap_act(gap)}{'' if one else ', the oldest first'}. {did}{here}. "
            f"{'Else run' if here else 'Run'} `tjs close-year` in "
            f"{'its project' if one else 'their projects'}, with [carryover] claimed at what "
            f"that year's own return, as first filed, applied, and under each earlier year all "
            f"that was applied to it by then, with what that year's T1A carried back{own}. Name "
            f"the last one's lock in this project's [settings] prior_year_record. Or type the "
            f"balance carried into this year in [estimate] other_losses. Every amount is a 100% one: "
            f"{_TWICE}")


def opening_note(doc: Dict[str, Any], lock: int, year: int) -> str:
    """What to say of a balance carried in from the lock of `lock`, older than last year's,
    where it is used: the years between these books hold no result of, and those they read as
    leaving it as it was (the ledger's `opening_since`; with none, no year between was looked
    at). "" where every one is settled (TJ-6610)."""
    v = doc.get("opening_since", {"unseen": list(range(lock + 1, year))})
    if not (isinstance(v, dict) and all(
            isinstance(v.get(k, []), list) and all(_is_year(y) for y in v.get(k, []))
            for k in ("unseen", "unknown_cost")) and ("years" not in v or _is_gap(v))):
        raise ValueError(f"`tjs carryover --json` gave opening_since {v!r}")
    out = []
    unseen, cost = v.get("unseen", []), v.get("unknown_cost", [])
    if unseen:
        one = len(unseen) == 1
        out.append(f"the net capital loss carried in is {lock}'s lock's: {years_text(unseen)} "
                   f"{'has' if one else 'have'} none, and what {'it' if one else 'they'} used or "
                   f"added is not in it"
                   + (f" ({years_text(cost)}: a sale with an unknown cost)" if cost else ""))
    if v.get("years"):
        one, names = len(v["years"]) == 1, years_text(sorted(map(int, v["years"])))
        did = "; ".join(f"{y} " + (f"applied up to {g['applied']:,.2f}" if "applied" in g else
                                   f"lost {g['lost']:,.2f}") for y, g in sorted(v["years"].items()))
        out.append(f"{names} {'has' if one else 'have'} no close-year lock, and by the sales and "
                   f"[carryover] claimed here {'leaves' if one else 'leave'} the balance of "
                   f"{lock}'s lock, {v['balance']:,.2f}, as it was ({did}). If a return or T1A of "
                   f"{'it' if one else 'theirs'} says otherwise, close {names} first{_gap_here(v)}")
    return ". ".join(out)


def read_empty(doc: Dict[str, Any]) -> Dict[int, List[int]]:
    """A Canadian ledger's `years_read_empty` (bin/taxjson_carryover `_WhoMet.read_empty`):
    {year: the claimed years}. {} with none; ValueError when it is not whole."""
    v = doc.get("years_read_empty", {}) if isinstance(doc, dict) else {}
    if not (isinstance(v, dict) and all(
            str(y).isdigit() and isinstance(cs, list) and cs and all(_is_year(c) for c in cs)
            for y, cs in v.items())):
        raise ValueError(f"`tjs carryover --json` gave years_read_empty {v!r}")
    return {int(y): cs for y, cs in sorted(v.items())}


def empty_act(doc: Dict[str, Any]) -> List[str]:
    """The default view's line for `years_read_empty`."""
    years = read_empty(doc)
    claims = sorted({c for cs in years.values() for c in cs})
    return [f"{years_text(list(years))}: no taxable sale here, read as no T1A to claimed "
            f"{years_text(claims)}"] if years else []


def empty_text(doc: Dict[str, Any]) -> str:
    """`years_read_empty` in a sentence, with the entry for the other case. "" with none
    (TJ-6611)."""
    years, year = read_empty(doc), doc.get("project_year") or 0
    if not years:
        return ""
    one = len(years) == 1
    claims = years_text(sorted({c for cs in years.values() for c in cs}))
    entry = ", ".join(f"{y} = AMOUNT" for y in years)
    return (f"{years_text(list(years))} {'has' if one else 'have'} no lock and no taxable sale in "
            f"these books, so no T1A of {'it' if one else 'theirs'} is read, and {year}'s loss meets "
            f"claimed {claims}. If {'its' if one else 'their'} T1A carried a loss back there, add "
            f"`{entry}` to [carryover] carried_back (a 100% amount, twice the T1A's; 0 if it sent "
            f"none)")


def whole_claims(doc: Dict[str, Any]) -> Dict[int, Dict[str, float]]:
    """A Canadian ledger's `claims_read_whole` (bin/taxjson_carryover `_WhoMet.read_whole`).
    {} with none; ValueError when it is not whole."""
    v = doc.get("claims_read_whole", {}) if isinstance(doc, dict) else {}
    if not (isinstance(v, dict) and all(
            str(c).isdigit() and isinstance(g, dict) and all(
                _is_amount(g.get(k)) for k in ("claimed", "applied", "could"))
            for c, g in v.items())):
        raise ValueError(f"`tjs carryover --json` gave claims_read_whole {v!r}")
    return {int(c): g for c, g in sorted(v.items())}


def whole_act(doc: Dict[str, Any]) -> List[str]:
    """The default view's lines for `claims_read_whole`."""
    year = doc.get("project_year") or 0
    return [f"claimed {c}: {g['applied']:,.2f} read as {c}'s own return's, not {year}'s T1A"
            for c, g in whole_claims(doc).items()]


def whole_text(doc: Dict[str, Any]) -> str:
    """`claims_read_whole` in a sentence, with the entry for the other case: no amounts,
    which only the returns have (TJ-6612). "" with none."""
    claims, year = whole_claims(doc), doc.get("project_year") or 0
    if not claims:
        return ""
    read = " and ".join(f"{g['applied']:,.2f} of [carryover] claimed {c} as applied by {c}'s "
                        f"own return" for c, g in claims.items())
    entry = ", ".join(f"{c} = AMOUNT" for c in claims)
    return (f"these books read {read}. If {year}'s T1A carried part of that back, add under "
            f"[carryover] in taxjson.toml `carried_back = {{ {year} = AMOUNT, {EARLIER_KEY} = "
            f"{{ {entry} }} }}`: {year}'s is its T1A's; {EARLIER_TEXT_SHORT}. Also set [estimate] "
            f"other_losses to the balance carried into {year}. Every amount is a 100% one: {_TWICE}")


def typed_later_text(claimed: Dict[int, float], year: int, applied: bool, loss: bool) -> str:
    """Why a claim this year's figures rest on may hold a later year's T1A: [carryover]
    claimed names a year after this one, so it was typed after that year's return, and an
    amount in it is what stands today. `applied`: this year's return applied its own
    claim; `loss`: it has a loss to carry back to an earlier one. "" with none (TJ-6612)."""
    later = sorted(c for c, a in claimed.items() if c > year and a > 0.005)
    mine = [c for c, a in sorted(claimed.items()) if a > 0.005 and (
        c == year and applied or loss and year - 3 <= c < year)]
    if not later or not mine:
        return ""
    names = years_text(mine)
    return (f"[carryover] claimed names {years_text(later)}, after {year}: if the amount under "
            f"{names} holds a T1A of a year after {year}, take it out in this project")


def _is_splits(v: Any) -> bool:
    return isinstance(v, dict) and all(
        str(y).isdigit() and _is_split(to) for y, to in v.items())


def split_cant_tell(doc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A Canadian ledger's `carry_back_split_cant_tell`, None with none:
    {years, unchecked, readings, answered, more}. `years` are years before the
    project year whose carry-back could have gone to more than one [carryover]
    claimed year (or, those in `unchecked`, may not have happened at all:
    rebuilt years no lock checks), with no record of the years it went to: no
    by-target [carryover] carried_back entry and no lock's `carried_back_to`.
    `readings`: one for each set of figures the project year can have, the
    ledger's own order first: {to: {year: {earlier year: amount}} (what each
    year in question carried back there; {} for nothing), carried_back,
    carryforward, carried_back_to (the project year's own split)}. They
    differ from one another or from the ledger's rows, so those are working,
    not an answer. `more`: there are readings beyond those listed. `answered`:
    the entries in use (bin/taxjson_carryover `_Readings._orders`; backlog
    TJ-4882). ValueError for an entry that is not whole: what reads the ledger
    must not take a figure the ledger said it can't tell."""
    ct = doc.get("carry_back_split_cant_tell") if isinstance(doc, dict) else None
    if ct is None:
        return None
    readings = ct.get("readings") if isinstance(ct, dict) else None
    years = ct.get("years") if isinstance(ct, dict) else None
    ok = (isinstance(years, list) and years and all(_is_year(y) for y in years)
          and isinstance(readings, list) and readings
          and all(isinstance(r, dict) and _is_splits(r.get("to")) and r["to"]
                  and _is_amount(r.get("carried_back"))
                  and _is_amount(r.get("carryforward"))
                  and _is_split(r.get("carried_back_to", {})) for r in readings)
          and isinstance(ct.get("unchecked", []), list)
          and isinstance(ct.get("answered", {}), dict)
          and all(_is_amount(v) or _is_split(v)
                  for v in ct.get("answered", {}).values()))
    if not ok:
        raise ValueError(f"`tjs carryover --json` gave carry_back_split_cant_tell "
                         f"{ct!r}")
    return ct


def entry_text(v: Any) -> str:
    """One year's [carryover] carried_back value as taxjson.toml takes it: a
    total, or `{ YEAR = AMOUNT }` by the year it went to (0 for none)."""
    if isinstance(v, dict):
        named = sorted((int(t), a) for t, a in v.items() if a > 0.005)
        return ("{ " + ", ".join(f"{t} = {a:.2f}" for t, a in named) + " }"
                if named else "0")
    return f"{v:.2f}"


def answer_line(entries: Dict[str, Any]) -> str:
    """The [carryover] carried_back line that says `entries`: {year: total or split,
    `earlier`: {claimed year: amount, 0 too}}."""
    said = {k: v for k, v in entries.items() if k != EARLIER_KEY}
    parts = [f"{y} = {v if isinstance(v, str) else entry_text(v)}" for y, v in sorted(said.items())]
    if entries.get(EARLIER_KEY):
        parts.append(f"{EARLIER_KEY} = {{ " + ", ".join(
            f"{c} = {a:.2f}" if a > 0.005 else f"{c} = 0"
            for c, a in sorted(entries[EARLIER_KEY].items())) + " }")
    return "`carried_back = { " + ", ".join(parts) + " }`"


def split_text(to: Any) -> str:
    """A carry-back by the year it went to, for a sentence: "2020 40.00, 2021
    20.00"; "" with none."""
    named = sorted((int(t), a) for t, a in (to or {}).items() if a > 0.005)
    return ", ".join(f"{t} {a:,.2f}" for t, a in named)


def trim_to(to: Any, amount: float) -> Dict[str, float]:
    """A carry-back by the year it went to, cut to `amount` in all: the
    latest year gives back first, as the ledger's own give-back does."""
    out = {str(t): float(a) for t, a in sorted((to or {}).items(),
                                               key=lambda kv: int(kv[0]))}
    over = sum(out.values()) - amount
    for t in sorted(out, key=int, reverse=True):
        give = min(out[t], max(0.0, over))
        out[t], over = M.shown(out[t] - give, 2), over - give
    return {t: a for t, a in out.items() if a > 0.005}


def went_to(to: Any) -> str:
    """A carry-back by the year it went to, to follow its amount: " to 2021",
    " to 2020 (40.00) and 2021 (20.00)"; "" with none."""
    named = sorted((int(t), a) for t, a in (to or {}).items() if a > 0.005)
    if len(named) < 2:
        return "".join(f" to {t}" for t, _a in named)
    parts = [f"{t} ({a:,.2f})" for t, a in named]
    return " to " + ", ".join(parts[:-1]) + " and " + parts[-1]


def _split_line(ct: Dict[str, Any], reading: Dict[str, Any]) -> str:
    """The exact taxjson.toml line for one reading, the entries in use kept."""
    return answer_line({**ct.get("answered", {}), **reading["to"]})


def reading_when(ct: Dict[str, Any], r: Dict[str, Any]) -> str:
    """One reading of a `split_cant_tell` entry, to follow "if": what each
    year in question carried back, and to which years."""
    parts = []
    for y, to in sorted(r["to"].items()):
        total = sum(a for a in to.values() if a > 0.005)
        parts.append(f"{y} carried back {total:,.2f}{went_to(to)}" if total > 0.005
                     else f"{y} carried nothing back")
    return (", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1
            else "".join(parts))


def _split_cant_tell_text(ct: Dict[str, Any]) -> str:
    """`split_cant_tell` in one line: what is not on record, and the line for
    each reading with the figures it gives."""
    years = years_text(ct["years"])
    parts = [
        f"{_split_line(ct, r)} if {reading_when(ct, r)} (this year then carries "
        f"back {r['carried_back']:,.2f}{went_to(r.get('carried_back_to'))} and "
        f"{r['carryforward']:,.2f} forward)" for r in ct["readings"]]
    one = len(ct["years"]) == 1
    return (f"these books can't tell which [carryover] claimed years the "
            f"carry-back of {years} went to, with more than one in reach"
            + (", or whether it was made" if ct.get("unchecked") else "")
            + f": a T1A names them, and no lock or [carryover] carried_back entry "
            f"records them. What this year carries back, and to which years, "
            f"rests on it. From the T1A of {years}, under [carryover] in "
            f"taxjson.toml add "
            + "; or ".join(parts)
            + f"; or the amounts {'its' if one else 'their'} T1A did carry back, "
              f"under the years it names"
            + (" (there are more readings than these)" if ct.get("more") else ""))


# The ways out, for the views with room for them.
CANT_TELL_WAYS = (
    "Any one of these settles it. In taxjson.toml, `[carryover] carried_back = "
    "{ YEAR = AMOUNT }`: the net capital loss that year's return carried back "
    "on its T1A, 0 for none (any amount up to the claims it could meet). Or "
    "that year's close-year lock in this project's filed/. Or, if the lock is "
    "lost, its folder made again (its year, prior_year_record and the shared "
    "inputs), `tjs run` and `tjs close-year` there. If the return carried "
    "back a loss from an export missing here, adding the export may settle it "
    "too.")
SPLIT_WAYS = (
    "In taxjson.toml, `[carryover] carried_back = { YEAR = { TARGET = AMOUNT } "
    "}`: the net capital loss that year's return carried back on its T1A, by "
    "the year it went to (one of the 3 years before it with a `claimed` "
    "amount; several are `{ 2020 = 10.00, 2021 = 30.00 }`). A plain `YEAR = "
    "AMOUNT` is a total and does not say the years. `tjs close-year` records "
    "the answer, and the next years' projects read it there.")


def asked_claims(doc: Dict[str, Any]) -> Dict[str, float]:
    """{claimed year: amount}: the claims the ledger can't tell what met, a loss
    from before the books or a T1A (`cant_tell`'s `before_books`)."""
    return ((cant_tell(doc) or {}).get("before_books") or {}).get("claims") or {}


# What `earlier` is, in the words of the return it is read off (TJ-6557).
EARLIER_TEXT_SHORT = (
    f"`{EARLIER_KEY}` is what the claimed year's own return, as first filed, applied of "
    f"losses from the years before it, no T1A's part in it")
EARLIER_TEXT = f"{EARLIER_TEXT_SHORT}: change the amounts to your returns'"


def ways_text(doc: Dict[str, Any]) -> str:
    """The ways out of the ledger's open question."""
    ct = cant_tell(doc)
    if not ct:
        return SPLIT_WAYS
    if not _own_claims(ct):
        return CANT_TELL_WAYS
    year = ct["before_books"]["year"]
    return (f"{year}'s amount is the net capital loss its own T1A carries back, 0 if "
            f"you file none; {EARLIER_TEXT}. `tjs close-year` records the answer, and a "
            f"later year asks only about a part it leaves to a year with nothing here. The "
            f"close-year lock of the claimed year, in this project's filed/, settles it too.")


def cant_tell_act(doc: Dict[str, Any]) -> str:
    """The default view's one line."""
    ct = cant_tell(doc)
    if ct and _own_claims(ct):
        early = ct["before_books"]
        return (f"can't tell what met the "
                f"{years_text(sorted(int(c) for c in early['claims']))} claim, an "
                f"earlier loss or {early['year']}'s T1A: set [carryover] carried_back")
    if not ct:
        return (f"can't tell which claimed years "
                f"{years_text((split_cant_tell(doc) or {'years': []})['years'])} "
                f"carried back to (T1A): set [carryover] carried_back by year")
    return (f"can't tell what {years_text(ct['years'])} carried back (T1A): "
            f"set [carryover] carried_back")


def _old_locks(ct: Dict[str, Any]) -> str:
    """What to do first where a lock from before `claims_met` has a carry-back that
    may be no T1A's (TJ-6557). "" with none."""
    return "".join(
        f". {y} was closed by v5.1.0 or older with {a:,.2f} carried back: if its T1A didn't, "
        f"answer this in {y}'s project and close it again first (`tjs close-year --force`)"
        for y, a in sorted((ct["before_books"].get("old_locks") or {}).items()))


def _own_filed(year: int, fig: Dict[str, Any]) -> str:
    """What a line says of the project year's own T1A, to follow "if"."""
    return (f"{year}'s T1A carries back {fig['carried_back']:,.2f}"
            f"{went_to(fig.get('carried_back_to'))}" if fig["carried_back"] > 0.005
            else f"{year} has no T1A")


def _first_filed(met: Dict[str, float]) -> str:
    """What a line's `earlier` says, to follow "if": "2024's return, as first filed,
    applied 100.00 of earlier years' losses"."""
    return " and ".join(
        f"{c}'s return, as first filed, applied "
        + (f"{a:,.2f}" if a > 0.005 else "none") + " of earlier years' losses"
        for c, a in sorted(met.items()))


def _own_entry(ct: Dict[str, Any], fig: Dict[str, Any]) -> str:
    """The project year's own entry for a reading's figures: by the year it goes
    to where more than one claimed year is in reach, as its T1A names them
    (TJ-6557)."""
    if fig["carried_back"] <= 0.005:
        return "0"
    to = fig.get("carried_back_to") or {}
    return entry_text(to if to and ct["before_books"].get("by_target")
                      else fig["carried_back"])


def _answer_line(ct: Dict[str, Any], books: bool, early: bool = False) -> str:
    """The exact taxjson.toml line for one reading, the entries in use kept
    (`early`: a loss from before the books met the claims)."""
    entries: Dict[str, Any] = dict(ct.get("answered", {}))
    own = ct.get("before_books") or {}
    for y in ct["years"]:
        amount = ct["books"][str(y)] if books else float(
            (ct.get("least") or {}).get(str(y)) or 0.0)
        # By the year it went to, where another split was open (TJ-4882).
        to = (ct.get("books_to") or {}).get(str(y)) if books else None
        entries[str(y)] = (entry_text(to) if to and amount > 0.005 else
                           f"{amount:.2f}" if amount > 0.005 else "0")
    if own:
        # Who met all of each claim, so that no later year has to ask (TJ-6557).
        at = "figures" if early else "if_all" if books else "if_none"
        entries[str(own["year"])] = _own_entry(ct, own["figures"] if early else ct[at])
        entries[EARLIER_KEY] = {**entries.get(EARLIER_KEY, {}), **own[EARLIER_KEY][at]}
    return answer_line(entries)


def _by_books_text(ct: Dict[str, Any]) -> str:
    """What a balance the person gave would say of the years asked about, on
    the books' nets, and why the ledger doesn't take it: the nets leave out
    capital gains and losses those returns can hold, so the figure is a hint
    for the answer, never the answer (backlog TJ-4886). "" for an entry with
    none, or one that is not whole."""
    hints = ct.get("by_books_nets")
    out: List[str] = []
    for h in hints if isinstance(hints, list) else []:
        if not (isinstance(h, dict) and isinstance(h.get("years"), list)
                and h["years"] and all(_is_year(y) for y in h["years"])
                and _is_year(h.get("into")) and all(
                    _is_amount(h.get(k)) for k in (
                        "carried_in", "books_leave", "at_least", "at_most"))):
            return ""
        years = years_text(h["years"])
        low, high = h["at_least"], h["at_most"]
        said = (f"{low:,.2f}" if high - low <= 0.005 else
                f"at least {low:,.2f} and at most {high:,.2f}")
        out.append(
            f"On these books' nets alone, the {h['carried_in']:,.2f} you carried "
            f"into {h['into']} ([estimate] other_losses) would mean {years} "
            f"carried back {said}"
            + (" in all" if len(h["years"]) > 1 else "")
            + f" (the nets leave {h['books_leave']:,.2f} with nothing carried "
            f"back). Not in those nets: {NOT_IN_NETS_TEXT}. One of them on the "
            f"{'return' if len(h['years']) == 1 else 'returns'} of {years} "
            f"changes that figure, so the ledger does not take it as the "
            f"answer")
    return ". ".join(out)


def cant_tell_text(doc: Dict[str, Any]) -> str:
    """`cant_tell` (else `split_cant_tell`) in one line, with the lines that
    answer it; "" when the ledger can tell. ValueError for a
    `carry_back_split_cant_tell` that is not whole."""
    ct = cant_tell(doc)
    if not ct:
        split = split_cant_tell(doc)
        return _split_cant_tell_text(split) if split else ""
    if _own_claims(ct):
        return _own_claims_text(ct)
    years = years_text(ct["years"])
    one = len(ct["years"]) == 1
    early = ct.get("before_books")
    gone = years_text(ct.get("absent") or [])
    read = ("all of the claim left" if set(ct["years"]) <= set(ct.get("absent") or ())
            else "as the books read")

    def told(at: str) -> str:
        return f", and {_first_filed(early[EARLIER_KEY][at])}" if early else ""
    # The figure that differs: the carry-back, else the balance carried out.
    key, verb = ("carried_back", "back") if abs(
        ct["if_all"]["carried_back"] - ct["if_none"]["carried_back"]) > 0.005 else (
        "carryforward", "forward")
    return (f"these books can't tell whether the "
            f"{'return' if one else 'returns'} of {years} carried a loss back "
            f"(T1A) to the [carryover] claimed amounts, or this year's does. "
            f"Under [carryover] in taxjson.toml add {_answer_line(ct, True)} "
            f"if {'it' if one else 'they'} did, {read}{told('if_all')} (this year "
            f"then carries {verb} {ct['if_all'][key]:,.2f}), or "
            f"{_answer_line(ct, False)} if not{told('if_none')} (then "
            f"{ct['if_none'][key]:,.2f}); "
            + (f"or {_answer_line(ct, False, early=True)} if no T1A did{told('figures')} (then "
               f"{early['figures'][key]:,.2f}). {EARLIER_TEXT}"
               f"{_old_locks(ct)}; " if early else "") + f"or put "
            f"{'its' if one else 'their'} close-year "
            f"{'lock' if one else 'locks'} in filed/"
            + (f". Where the line names the years the loss went back to, it is "
               f"the oldest claimed year first: write the years and amounts "
               f"{'its' if one else 'their'} T1A names"
               if ct.get("books_to") else "")
            + (f". These books hold no sale and no lock of {gone}: make the amount its T1A's, "
               f"0 if it sent none (a 100% amount: twice what the T1A shows)" if gone else "")
            + (". " + _by_books_text(ct) if _by_books_text(ct) else ""))


def _own_claims_text(ct: Dict[str, Any]) -> str:
    """`cant_tell_text` where only the project year's own carry-back is in
    question (`_own_claims`)."""
    early = ct["before_books"]
    year, claims = early["year"], early["claims"]
    named = split_text(claims)
    every, none = ct["if_all"], ct["if_none"]
    return (f"these books can't tell what met [carryover] claimed {named}: a loss from "
            f"before these books, carried forward, or {year}'s, carried back (T1A). "
            f"Under [carryover] in taxjson.toml add {_answer_line(ct, False)} if "
            f"{_own_filed(year, none)} and {_first_filed(early[EARLIER_KEY]['if_none'])} "
            f"({none['carryforward']:,.2f} is then carried forward), or "
            f"{_answer_line(ct, True)} if {_own_filed(year, every)} and "
            f"{_first_filed(early[EARLIER_KEY]['if_all'])} (then "
            f"{every['carryforward']:,.2f}). {EARLIER_TEXT}; what they leave of the claim is "
            f"another year's T1A{_old_locks(ct)}")


def lock_split(ncl: Dict[str, Any], back: float, to: Any, how: Any,
               stated_to: Any) -> str:
    """Record the years the lock's carry-back goes to (`carried_back_to`; with
    `carried_back_split` "oldest_first" when they are the ledger's proposal and
    another split was open) and the earlier years' carry-backs whose years the
    person gave (`carry_back_stated_to`): the next years' ledgers read both,
    so which [carryover] claimed year a carry-back went to is asked once
    (backlog TJ-4882). Returns why it can't, "" when done: figures that are no
    amounts by year, or years that don't add up to the carry-back. With no
    years given at all (`to` None: an estimate that names none) the lock
    records the total alone, and is read as a lock written before this was: a
    total met the oldest year first, asked about where that matters. The years
    are footed to the carry-back, the oldest taking the cents between the
    ledger's rounded parts and its rounded total."""
    from taxjson.lib.tx_load import finite_num

    def by_year(v: Any) -> bool:
        return isinstance(v, dict) and all(
            str(t).isdigit() and finite_num(a) and a >= 0 for t, a in v.items())

    if stated_to is not None and not (isinstance(stated_to, dict) and all(
            str(y).isdigit() and by_year(v) for y, v in stated_to.items())):
        return f"the estimate gave carry_back_stated_to {stated_to!r}"
    if stated_to:
        ncl["carry_back_stated_to"] = stated_to
    if back <= 0.005 or to is None:
        return ""
    if not by_year(to) or how not in (None, "entry", "oldest_first"):
        return (f"the estimate gave no years for the {M.shown(back, 2):,.2f} "
                f"carried back (losses_carried_back_to {to!r}, carry_back_split "
                f"{how!r})")
    split = trim_to(to, back)
    said = M.shown(sum(to.values()), 2)
    if not split or M.cents_apart(sum(split.values()), back) > len(split) or (
            how == "entry" and M.cents_apart(said, back) > len(split)):
        return (f"the lock carries back {M.shown(back, 2):,.2f}, and the years "
                f"given for it add up to {said:,.2f} ({split_text(to) or 'none'})"
                + (": correct the entry for this year in [carryover] "
                   "carried_back" if how == "entry" else ""))
    first = min(split, key=int)
    split[first] = M.shown(split[first] + M.shown(back, 2) - sum(split.values()), 2)
    ncl["carried_back_to"] = split
    if how == "oldest_first":
        ncl["carried_back_split"] = how
    return ""


def by_year_said(ncl: Dict[str, Any]) -> str:
    """The years the lock's carry-back goes to, where there is more than one
    ("" otherwise: the lock has the year, `carried_back_to`)."""
    to: Any = ncl.get("carried_back_to")
    return (f"; carry-back by year: {split_text(to)}"
            if isinstance(to, dict) and len(to) > 1 else "")


def split_proposed_said(ncl: Dict[str, Any], year: int) -> str:
    """close-year's note when the years the lock's carry-back goes to are the
    ledger's proposal, another split open (`carried_back_split`), "" otherwise:
    the T1A names the years, so the person files these or says their own
    (backlog TJ-4882)."""
    to: Any = ncl.get("carried_back_to")
    if ncl.get("carried_back_split") != "oldest_first" or not isinstance(to, dict):
        return ""
    return (f"the T1A carry-back by year is `tjs carryover`'s proposal, the "
            f"oldest [carryover] claimed year first: {split_text(to)}. The lock "
            f"records it (carried_back_to), and the next years' ledgers read it. "
            f"If the T1A names other years, say so under [carryover] in "
            f"taxjson.toml, with its years and amounts in {answer_line({str(year): to})}, "
            f"and close {year} again (--force).")
