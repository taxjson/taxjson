"""The replacements a registered account sent on, for the planning views (Canada:
CA-SL-16; backlog TJ-6492).

A share bought in a loss's window and moved to another of your accounts, or to one
the files do not show, is still held. The engine follows such shares through the
window; `tjs wash-radar`, which works without an engine run, asks its walk here, so
that the two cannot come to different answers.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from taxjson.lib.row_types import OWN_MOVE_TYPE, TRANSFER_ANSWERED_TYPE, TRANSFER_CUSTODY_TYPE
from taxjson.model.transaction import TaxTransaction

# (a row, its units, its day, its registered account: '' for a taxable one)
BookRow = Tuple[TaxTransaction, float, str, str]
# Units below this are none.
_NONE = 1e-9


# A holder is ('TAXABLE', '') or ('SHELTERED', account), as the radar's are.
Holder = Tuple[str, str]


class Elsewhere(NamedTuple):
    """Where a holder's replacements are that are not in its own account: `out`, its
    units among those sent outside the files; `moved`, those in another of your accounts;
    `at`, every account of yours that has some of them (its own too); `sent`, {a transfer
    that sent some outside, by its place in the books: (the account that sent it, every
    unit it sent that is still there)}. An account sells its older shares first, so a sale
    that is to leave none of them sells all that `at` or `sent` names."""
    out: float
    moved: float
    at: Tuple[Holder, ...]
    sent: Dict[int, Tuple[Holder, float]]


class Kept(NamedTuple):
    """`held`, {the holder that bought them: units still held}; `own_move`, whether a move
    of your own lies in the window; `elsewhere`, by the same holders, those not all in the
    buyer's account."""
    held: Dict[Holder, float]
    own_move: bool
    elsewhere: Dict[Holder, Elsewhere]


def units_after_transfers(rows: Sequence[BookRow], bought: Dict[int, float],
                          loss_day: str) -> Optional[Kept]:
    """Of `bought` ({id(a purchase of `rows`): its units}), what each holder still has
    at the end of the 30th day after `loss_day`; None without a transfer there. `rows`:
    every row of the security, in the books' order."""
    from taxjson.engine.ca.day_thirty import held_with_transfers

    walk: List[BookRow] = []
    place: Dict[int, int] = {}
    for tx, units, day, account in rows:
        place[id(tx)] = len(walk)
        if tx.action == 'TRANSFER' and account:
            # As the run types them (lib/pipeline): a pair of your own accounts, or one
            # leg alone, which it books at no price.
            own = getattr(tx, '_own_move', False)
            tx = replace(tx, action='TRANSFER' if own else 'BUYSELL',
                         type=OWN_MOVE_TYPE if own else TRANSFER_ANSWERED_TYPE
                         if getattr(tx, '_answered', False) else TRANSFER_CUSTODY_TYPE)
        walk.append((tx, units, day, account))
    found = held_with_transfers(walk, {place[k]: n for k, n in bought.items() if k in place},
                                loss_day)
    if found is None:
        return None
    elsewhere: Dict[Holder, Elsewhere] = {}
    for h in found.held:
        sent = {int(i): (_radar_holder(('other', walk[int(i)][3])), found.sent[i])
                for i, o in found.outside if o == h}
        at = found.at.get(h, {})
        moved = sum(n for x, n in at.items() if x != h)
        if sent or moved > _NONE:
            elsewhere[_radar_holder(h)] = Elsewhere(
                sum(n for (_i, o), n in found.outside.items() if o == h), moved,
                tuple(_radar_holder(x) for x, n in at.items() if n > _NONE), sent)
    return Kept({_radar_holder(h): n for h, n in found.held.items()}, found.own_move, elsewhere)


def _radar_holder(h: Tuple[Any, ...]) -> Holder:
    return ('TAXABLE', '') if h == ('taxable',) else ('SHELTERED', h[1])
