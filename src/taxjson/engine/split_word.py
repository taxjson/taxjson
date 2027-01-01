"""The word of a SPLIT that scales no units: its country-neutral parts, which both engines'
walks say it with (backlog TJ-5945, TJ-5946; the US engine's, TJ-5970).

A split scales the holding of its own listing as it stands at the split's place in the
books. One that meets none (a split row booked on a listing the books hold nothing of, a
hand .tt SPLIT line dated off the split's day, a split after a sell-out) scales nothing,
and the units it is of keep their count. Each engine decides when its walk meets nothing
(Canada: the pool and its short pool, engine/ca/walk.py `_first_pass_split_word`; the US:
the lots the split scales, engine/us/walk.py `_us_split_word`); the parts here are what the
two words share: which listings are one ticker's, which rows are the person's own lines,
which two rows book one split, and the words themselves, the loss rule named by the
caller's country. Nothing here reads a country.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Dict, Optional, Sequence, Set, Tuple

from taxjson.engine.rows import _iso_ordinal
from taxjson.lib.corporate_timeline import (
    SPLIT_DATE_WINDOW_DAYS, normalize_symbol_new, split_ratios_close,
)
from taxjson.lib.rename_decl import SOURCE_MAP, SOURCE_TT

if TYPE_CHECKING:
    from taxjson.model.transaction import TaxTransaction

def _listing_root(symbol: str) -> str:
    """The security behind a share listing, as the empty split's word compares two:
    SAMPLF.TO and SAMPLF.US -> SAMPLF, and Questrade's USD line SAMPLF.U.TO -> SAMPLF. Only
    `.U.TO` folds: SYW.U and SYW.U.US are listings of SYW.U."""
    # Imported here: lib/markets reads its data file through taxjson.project,
    # which importing the engine must not load (TJ-4069).
    from taxjson.lib.markets import strip_listing_suffix
    s = (symbol or '').upper()
    return s[:-len('.U.TO')] if s.endswith('.U.TO') else strip_listing_suffix(s)


def _hand_row(t: TaxTransaction) -> bool:
    """Whether a row is a line the person wrote: one read from a .tt file in the project's
    inputs (`source`, the file's name as lib/tt_format stamps it). A parser's rows carry
    their export's name and the corporate-action stage's none; the .tt files taxjson writes
    hold no SPLIT but a rename's (ratio 1)."""
    return str(t.source or '').lower().endswith('.tt')


def split_dest(symbol: str, symbol_new: Optional[str]) -> str:
    """Where a SPLIT row renames its listing to, as `_same_split` compares two: the security
    behind the new listing (`_listing_root`: ZZB.TO and ZZB.US are one), '' for a split that
    keeps its symbol. Two renames to different securities are two events, not one split
    booked on two listings."""
    new = normalize_symbol_new(symbol, symbol_new)
    return _listing_root(new) if new else ''


# The Canadian run's memo of the SPLIT rows of the taxable book as given, before CA-CORP-12
# keeps one copy of a split (`splits_given`, recorded by `compute_gains`): which account's
# export row or line books a split on which listing, whichever copy the walk kept.
SPLITS_GIVEN = '_splits_given'
# The same memo's renames a .tt or ticker.map RENAME line declares (`renames_declared`), read
# by the word of a cost row on the old ticker (ca/empty_pool: TJ-6541).
RENAMES_DECLARED = '_renames_declared'


def renames_declared(transactions: Sequence[TaxTransaction]
                     ) -> Tuple[Tuple[str, str, str, str, str], ...]:
    """(listing, where it renames to: `split_dest`, account, date, the line's place:
    `row_place`, or ticker.map) of each taxable SPLIT row a RENAME line booked, whichever copy
    the walk keeps. The line may be another account's: one books a row in each that holds the
    ticker, and none where the broker's own rename row is there."""
    return tuple((t.symbol, split_dest(t.symbol, t.symbol_new), t.account, t.date,
                  row_place(t) or 'ticker.map')
                 for t in transactions if t.action == 'SPLIT' and t.event_source in (SOURCE_TT, SOURCE_MAP)
                 and split_dest(t.symbol, t.symbol_new))


def splits_given(transactions: Sequence[TaxTransaction]
                 ) -> Tuple[Tuple[str, str, str, float, str, bool], ...]:
    """(listing, account, date, ratio, where it renames to: `split_dest`, the person's line or
    not: `_hand_row`) of each SPLIT row of a taxable book, kept before the walk's dedupe drops
    a copy (Canada's CA-CORP-12, the US's US-CORP-13: one split reported twice is one
    event)."""
    return tuple((t.symbol, t.account, t.date, float(t.quantity or 0),
                  split_dest(t.symbol, t.symbol_new), _hand_row(t))
                 for t in transactions if t.action == 'SPLIT')


def _same_split(a: Tuple[str, float, str], b: Tuple[str, float, str]) -> bool:
    """Whether two SPLIT rows, each (date, ratio, where it renames to: `split_dest`), book one
    split: within the window of days brokers date one split apart (`SPLIT_DATE_WINDOW_DAYS`,
    the dedupe's: CA-CORP-12, US-CORP-13), at a close ratio, both keeping their symbol or
    both renaming to one security (a rename to ZZB.TO is not one to ZZR.US)."""
    try:
        apart = abs(_iso_ordinal(a[0][:10]) - _iso_ordinal(b[0][:10]))
    except (TypeError, ValueError):
        apart = 0 if a[0] == b[0] else SPLIT_DATE_WINDOW_DAYS + 1
    return apart <= SPLIT_DATE_WINDOW_DAYS and split_ratios_close(a[1], b[1]) and a[2] == b[2]


def split_key(tx: TaxTransaction, symbol: str, ratio: float) -> Tuple[str, float, str]:
    """A SPLIT row as `_same_split` compares two: (its date, its ratio, where it renames to:
    `split_dest`)."""
    return (tx.date, ratio, split_dest(symbol, tx.symbol_new))


def row_place(tx: TaxTransaction) -> str:
    """Where the person finds a row: the line of a .tt file it was read from, `hand.tt:3`,
    where the book's loader marked one (backlog TJ-5971: lib/tt_format `tt_row_place`, from
    the converted file's line map; a mark, never written into a book), else its file's name
    ('' for a row of none: a corporate action's)."""
    # Imported here: tt_format reads the project's files, which importing the engine must
    # not load (TJ-4069).
    from taxjson.lib.tt_format import tt_row_place
    return tt_row_place(tx) or str(tx.source or '')


def split_on_nothing_text(symbol: str, ratio: float, tx: TaxTransaction, read: str,
                          held: Dict[str, Set[str]],
                          booked: Tuple[Set[str], Set[str], Set[str]],
                          several: bool, loss_rule: str) -> str:
    """The word of a taxable SPLIT row that finds no units of its symbol held, long or short
    (backlog TJ-5945, TJ-5946): it scales none, with no other sign. A split row booked on a
    listing the books hold none of (a spin-off's child that never traded, a bare symbol
    resolved to a listing outside a journaled pair), a hand .tt SPLIT line dated off the
    split's day, a split after the holding was sold. The parse cannot see the books' joins (a
    journal pair, a .tt JOURNAL line, a ticker.map TOBASE line); the walk holds them. The
    verdict first (the console's one line); the day the holding is read at (`read`: the row's
    settle date when the walk reads it there); each other listing of the ticker root that
    holds units (`held`: {listing: its sides}); the row's place (`row_place`), with its
    account where the walk books several (`several`). Where another listing books the same
    split (`booked`: the listings this account's export row books it on, as Questrade gives
    one per listing; those only another account's row or line books it on; those an export's
    row books it on): by this account's row, this row's units are not in the books; by
    another account's only, they are split there if it is the same security. Where one only
    holds units, which listing the split is of is not decided: both readings are said. The
    missing purchase in every case. `loss_rule`: the caller's country's loss rule with its
    window, named in the words of a split after a sell-out ("within 30 days of a loss the
    superficial-loss rule"), which still reads the split: the module holds no law; '' in a
    pass that applies no loss rule (the US's to crypto), where the sentence ends at "no units
    are scaled"."""
    new = normalize_symbol_new(symbol, tx.symbol_new)
    when = read if read == tx.date else f"{read}, its settle date (the row is dated {tx.date})"
    sides = {frozenset({'long'}): 'holds units', frozenset({'short'}): 'is short'}
    named = ", ".join(f"{s} {sides.get(frozenset(sd), 'holds units and is short')}"
                      for s, sd in sorted(held.items()))
    missing = "their purchase is missing from the books (`tjs find-missing-history`)"
    mine = _hand_row(tx)
    own, other, broker = booked
    rest = sorted(set(held) - own - other)
    detail = []
    if own:
        detail.append(f"The same split is booked on {' and '.join(sorted(own))}: the units of "
                      f"{symbol} this row is of are not in the books, and their purchase is "
                      f"missing (`tjs find-missing-history`).")
    if other:
        there = ' and '.join(sorted(other))
        detail.append(f"The same split is booked on {there} by another account's row: if "
                      f"{there} is the same security as {symbol}, its units, this account's "
                      f"among them, are split and nothing is needed; if not, units of {symbol} "
                      f"the books do not hold: their purchase is missing "
                      f"(`tjs find-missing-history`).")
    if rest:
        there = rest[0] if len(rest) == 1 else "that listing"
        detail.append(f"If {' or '.join(rest)} is the same security as {symbol}, the split is of "
                      f"its units: book it on {there} too, as a hand .tt SPLIT line on the "
                      f"split's own day. If not, you held units of {symbol} that the books do "
                      f"not: {missing}.")
    if detail and mine:
        detail += [f"If you wrote this line for the split the broker books on "
                   f"{' and '.join(sorted(broker))}, delete it."] if broker else []
        detail.append("If this line is misdated, date it on the split's own day.")
    elif not detail:
        detail = [(f"If you held {symbol} on the split's day: date this line on that day if it "
                   f"is not, else {missing}." if mine else
                   f"If you held {symbol} on the split's day, {missing}.")
                  + " If you had sold them before it, no units are scaled"
                  + (" and the " + ("line stays" if mine else "row stays")
                     + f": {loss_rule} still reads it." if loss_rule else ".")]
    src = ": ".join(x for x in (tx.account if several else "", row_place(tx)) if x)
    return (f"warning: ATTENTION: split: {symbol}: the SPLIT of {ratio:g}"
            f"{f' into {new}' if new else ''} scales {'and moves ' if new else ''}no units: "
            f"none held on {when}{f' while {named}' if named else ''}"
            f"{f' ({src})' if src else ''}\n  {' '.join(detail)}")
