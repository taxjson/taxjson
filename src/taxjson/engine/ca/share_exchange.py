"""Replacement facts from the denial pass's actual split transitions.

The accounting row remains a SPLIT. Its received shares are an acquisition
only when its corporate election declares an exchange (ITA s.85.1(5), s.54).
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, AbstractSet, Any, Callable, Dict, Iterable, List, Optional, Tuple

from taxjson.lib.corporate_timeline import (
    DELIVERED_ELECTIONS, DELIVERED_MOMENTS, DELIVERED_RATIOS, Handovers, SplitTimeline,
    delivered_election, delivered_moment, delivered_ratio, event_sort_key, held_before_own_row,
    normalize_symbol_new)
from taxjson.lib.stage_msg import emit_line
from taxjson.rules.corporate import is_share_exchange
from taxjson.engine.rows import _iso_ordinal
from taxjson.engine.ca.run_helpers import (
    _ca_ev_key, _ca_row_pool_key, _futures_names, _sl_rename_chain,
)

if TYPE_CHECKING:
    from taxjson.engine.ca.holders import _CanadaIteration, _CanadaRun
    from taxjson.engine.ca.run_helpers import _Renames
    from taxjson.engine.rows import RowId
    from taxjson.model.transaction import TaxTransaction


# A loss's window is 30 days after it (CA-SL-01); a few more for a rename whose
# settle date is not its trade date.
_NEAR_DAYS = 35
_TAXABLE = '\x00taxable'


def exchange_for(row: TaxTransaction, account: Optional[str]) -> bool:
    """Is `row`'s event a share exchange for `account` (None: the taxable
    pool, which reads the row's own election)? A registered or affiliated
    account reads its own row's (`delivered_election`): its merger
    acquires the shares it received beside a taxable row that names no
    election (CA-SL-07; backlog TJ-6030)."""
    return is_share_exchange(row, None if account is None
                             else delivered_election(row, account))


def holder_timelines(all_txs: Iterable[TaxTransaction],
                     get_sort_date: Callable[[TaxTransaction], str],
                     holders: AbstractSet[str],
                     handovers: Handovers) -> Dict[str, SplitTimeline]:
    """{account: the events as it received them}, for each of `holders` (the
    registered and affiliated accounts; a taxable account's units are the
    pool's, `_sl_view`) whose own row of a booked event gave another ratio
    (DELIVERED_RATIOS) or named an election that makes it an exchange where
    the event's row does not, or the other way round (DELIVERED_ELECTIONS):
    its old and new shares apart where it exchanged them, its units at its
    own ratio (CA-SL-07, "in the units actually received"; backlog
    TJ-6030). The pool's events are the run's (`_SLIndexes.exchange_identity`,
    or the split timeline): an account whose view is the pool's is not
    listed. A rename stays on the event's date in every view (its split
    window too); a holder's rows of the old ticker up to its own row, where
    that row dates its exchange, read as on that date (`holder_rows_at_event`,
    TJ-6099)."""
    splits = [t for t in all_txs if t.action == 'SPLIT']
    accounts = sorted({a for t in splits
                       for a in (*(getattr(t, DELIVERED_RATIOS, None) or {}),
                                 *(getattr(t, DELIVERED_ELECTIONS, None) or {}))} & set(holders))
    out: Dict[str, SplitTimeline] = {}
    for account in accounts:
        view: List[TaxTransaction] = []
        differs = False
        for t in splits:
            if exchange_for(t, account):
                differs = differs or not is_share_exchange(t)
                continue
            differs = differs or is_share_exchange(t)
            ratio = delivered_ratio(t, account)
            if ratio != float(t.quantity or 0):
                differs = True
                t = replace(t, quantity=ratio)
            view.append(t)
        if differs:
            out[account] = SplitTimeline.from_transactions(
                view, date_of=get_sort_date, handovers=handovers)
    return out


def holder_rows_at_event(all_txs: Iterable[TaxTransaction],
                         holders: AbstractSet[str]) -> Dict[RowId, str]:
    """{id of a row of one of `holders` (the registered and affiliated accounts) of an
    event's old ticker, traded from the event's date and before the account's own row
    of it, where that row dates its exchange (`delivered_moment`; the bounds
    `held_before_own_row`: a row on its own row's day is after the exchange, its late
    row): the event's date}. The account still held the old shares there, so the
    identical-property test reads such a row as on the event's date
    (`_SLIndexes.at_event`: a row of the old ticker after a rename is otherwise another
    security, CA-ACB-04), its units are converted from that date (`_sl_row_loss_units`)
    and its exchange is at its own row's moment (`replacement_balances`; CA-CORP-12,
    backlog TJ-6099)."""
    rows = list(all_txs)
    out: Dict[RowId, str] = {}
    for r in rows:
        for account, (day, _tm) in sorted((getattr(r, DELIVERED_MOMENTS, None) or {}).items()):
            for t in rows:
                if (t.action != 'SPLIT' and t.account in holders and t.account == account
                        and t.symbol == r.symbol and held_before_own_row(t, r.date, day)):
                    out[t.id] = r.date
    return out


def holder_renames(run: _CanadaRun, renames: _Renames, account: Optional[str]) -> _Renames:
    """The rename chain `account`'s shares follow (None: the taxable pool's,
    `renames`): its own where its row of an event elects an exchange and the event's
    does not, or the other way round (`exchange_for`, `_SLIndexes.holder_identity`):
    an exchanged holding leaves by its fact, never by the pool's rename, which kept
    it as older units a later sale drew first (TJ-6379)."""
    if account is None or account not in run._sl_idx.holder_identity:
        return renames
    memo = run._sl_idx.renames_of
    if account not in memo:
        memo[account] = _sl_rename_chain(run, sorted(
            (t for t in run.all_txs if t.action == 'SPLIT' and not exchange_for(t, account)),
            key=lambda t: _ca_ev_key(run, t)))
    return memo[account]


def holder_row_class(timeline: SplitTimeline, all_txs: Iterable[TaxTransaction],
                     holders: AbstractSet[str]) -> Callable[[TaxTransaction], str]:
    """`timeline.class_of_row`, but a row `holder_rows_at_event` names in the class of
    its symbol on the event's date: the old shares the account still held there, not
    a late row of a renamed ticker (CA-ACB-04; backlog TJ-6099)."""
    at_event = holder_rows_at_event(all_txs, holders)
    if not at_event:
        return timeline.class_of_row
    return lambda t: (timeline.class_at(t.symbol, at_event[t.id]) if t.id in at_event
                      else timeline.class_of_row(t))


def one_day_rows(books: List[List[TaxTransaction]], days: AbstractSet[str], two: bool
                 ) -> Optional[List[List[TaxTransaction]]]:
    """`books` with the renames of each of `days` in the order another reading applies
    them, from the day's open (copies). `two`: a ticker is taken away before it is given,
    two companies'; False: only one the books name on another day too, any other given
    before it is taken away, one company's name of a moment. None: they have no such
    order (two tickers swapped)."""
    traded = {t.symbol for rows in books for t in rows if t.action != 'SPLIT'}
    # {(book, place): (its day, its old ticker, its new one)}, each rename row's
    renames = {(b, i): (str(t.date or '')[:10], t.symbol, normalize_symbol_new(t.symbol, t.symbol_new))
               for b, rows in enumerate(books) for i, t in enumerate(rows)
               if t.action == 'SPLIT' and normalize_symbol_new(t.symbol, t.symbol_new)}
    out = [list(rows) for rows in books]
    for day in days:
        at = {k: (old, new) for k, (d, old, new) in renames.items() if d == day}
        known = traded | {new for d, _old, new in renames.values() if two or d != day}
        settle = min((books[b][i].date_settle or day for b, i in at), default=day)
        rank: Dict[Tuple[str, str], int] = {}
        left = sorted(set(at.values()))
        while left:
            # (a rename waits for one that takes its new ticker away, or gives it its old one)
            free = [p for p in left if not any((q[0] == p[1] and p[1] in known) or (q[1] == p[0] and p[0] not in known)
                                               for q in left if q != p)]
            if not free:
                return None
            for p in free:
                rank[p] = len(rank)
            left = [p for p in left if p not in rank]
        for (b, i), pair in at.items():
            out[b][i] = replace(books[b][i], time=f'00:00:{min(rank[pair], 59):02d}', date_settle=settle)
    return out


def loss_reading(books: Any, run: _CanadaRun, days: AbstractSet[str]
                 ) -> Dict[Any, Tuple[bool, Dict[Any, Any]]]:
    """{disposition id: (a loss?, {its gain, its denied amount, the part lost for good and
    each addition to a cost, by the ticker it joins and which of `days` it is after:
    amount})} of a converged run's `books`. A ticker before its day and after it may be two
    companies'."""
    out: Dict[Any, Tuple[bool, Dict[Any, Any]]] = {}
    for g in books.final_realized_gains:
        rid = g['id' if 'id' in g else 'tx_id']
        out[rid] = (g['gain'] < 0, {'gain': g['gain'], 'denied': g['disallowed'],
                                    'for good': run.permanent_by_loss.get(rid, 0)})
    for w in books.final_wash_sales:
        said = out[w['loss_tx_id']][1] if w['loss_tx_id'] in out else {}
        for a in w['adjusts']:
            to = (a['symbol'], *(a['date'] >= d for d in sorted(days)))
            said[to] = said.get(to, 0) + a['amount']
    return out


def one_day_losses(run: _CanadaRun, books: Any) -> Dict[Tuple[str, str, str, str], List[Dict[str, Any]]]:
    """{a day's rename the rows leave open (`Handovers.unsure`): the dispositions of its
    names settled after it or no more than a window before it, by date}."""
    out: Dict[Tuple[str, str, str, str], List[Dict[str, Any]]] = {}
    for h in run.split_timeline.handovers.unsure:
        first = _iso_ordinal(h[1]) - _NEAR_DAYS
        near = [g for g in books.final_realized_gains if run.alias_of(g['symbol']) == run.alias_of(h[0])
                and _iso_ordinal(str(g.get('date_settle') or g['date'])[:10]) >= first]
        if near:
            out[h] = sorted(near, key=lambda g: str(g.get('date_settle') or g['date']))
    return out


def warn_one_day_renames(near: Dict[Tuple[str, str, str, str], List[Dict[str, Any]]],
                         booked: Dict[Any, Tuple[bool, Dict[Any, Any]]],
                         others: List[Dict[Any, Tuple[bool, Dict[Any, Any]]]]) -> None:
    """One Warning for each day a ticker was renamed away and given to another name
    where the rows leave open whether that is one company or two (`near`:
    `one_day_losses`) and a loss turns on it: its figures (`loss_reading`) as `booked`,
    one company's, and in one of the other readings (`others`; none could be walked: every
    loss may turn on it) differ (CA-SL-01, CA-ACB-RENAME; backlog TJ-6410)."""
    from taxjson.model import money as M

    def turns(g: Dict[str, Any]) -> bool:
        rid = g['id' if 'id' in g else 'tx_id']
        lost, a = booked[rid]
        return lost if not others else any(
            (lost or lost2) and any(M.cents_apart(a.get(k, 0), b.get(k, 0)) > 1 for k in {*a, *b})
            for lost2, b in (other.get(rid, (True, {})) for other in others))
    for (sym, day, new, old), sold in near.items():
        said = [g for g in sold if turns(g)]
        if said:
            g, n = said[0], len(said) - 1
            word = 'loss' if g['gain'] < 0 else 'gain'
            emit_line(
                f"warning: ATTENTION: two renames: {g['symbol']} {word} settled "
                f"{str(g.get('date_settle') or g['date'])[:10]} may be wrong ({sym})\n"
                f"  On {day} {sym} was renamed {new} and {old} was renamed {sym}: one company renamed twice, or two "
                f"companies. The rows do not say, and this {word}{f' (and {n} more)' if n else ''} turns on it: it is "
                f"worked out as for one, the renames in the order listed.\n"
                f"  Nothing you can write in the project settles which. Check the companies' notices of the change: if "
                f"it is one, `tjs list` shows all its shares under {new}; if two, work the {word} out by hand (an "
                f"ALLOWLOSS line keeps a loss denied wrongly) (CA-ACB-RENAME).")


def given_ratios(row: TaxTransaction) -> List[float]:
    """The ratios the accounts' own rows of `row`'s merger gave, lowest first, where they
    differ (engine/splits `_folded_row`: DELIVERED_RATIOS, CA-CORP-13); [] for any other
    row."""
    own = getattr(row, DELIVERED_RATIOS, None) or {}
    ratios = sorted({float(r or 0) for r in own.values()})
    return ratios if len(ratios) > 1 else []


class UnknownDeliveryError(ValueError):
    """A registered or affiliated account held the shares of a merger whose accounts'
    rows give different ratios, with no row of its own, where a loss's units for it
    differ at the lowest and the highest of those ratios: the shares it received decide
    the figure, and no row states them (CA-SL-07, CA-SL-08; backlog TJ-6030)."""


def unread_deliveries(run: _CanadaRun) -> List[Tuple[TaxTransaction, str]]:
    """(the merger's row, account) for each merger whose accounts' rows give different
    ratios (`given_ratios`) and each registered or affiliated account with no row of
    the event (DELIVERED_RATIOS) that held the old shares at it (`_SLIndexes.held_at`,
    its units the replacement walk moved there): those are counted at the event's
    holdings-weighted ratio (CA-CORP-13), what it received unknown (backlog TJ-6030).
    An account that held none received none: its rows of the new shares are its own
    purchases, read as before."""
    from taxjson.lib.pool_eps import pool_qty_eps
    holders = {t.account for t in run.all_txs
               if t.id in run.sheltered_ids or t.id in run.affiliated_ids}
    out: List[Tuple[TaxTransaction, str]] = []
    for m in run.all_txs:
        if m.action != 'SPLIT' or not given_ratios(m):
            continue
        for a in sorted(holders - set(getattr(m, DELIVERED_RATIOS, None) or {})):
            n = run._sl_idx.held_at.get((m.id, a), 0.0)
            if n > pool_qty_eps(m.symbol, n):
                out.append((m, a))
    return out


def delivery_row(m: TaxTransaction, account: str, ratio: float) -> TaxTransaction:
    """`account`'s own row of merger `m` (the folded row: the event's moment) at `ratio`,
    naming no election (the event's is read): a probe's row, never booked (backlog
    TJ-6030)."""
    return replace(m, account=account, quantity=ratio, corp_election='',
                   id=f"{m.id}#delivery:{account}:{ratio:g}")


def holder_counts(run: _CanadaRun, account: str) -> Dict[RowId, float]:
    """{loss row id: the units `account` backs it with} of the run's denial passes: the
    least of its units acquired in the loss's window and held at day 30 (CA-SL-08;
    `_SLIndexes.counted`)."""
    return {lid: n for (lid, h), n in run._sl_idx.counted.items() if h == ('other', account)}


# What a run files, figure by figure (`filed_figures`), in the order a refusal names
# the first that differs.
_FILED = ('denied', 'lost for good', 'denied units', 'gain')


def filed_figures(books: Any, run: _CanadaRun) -> Dict[Tuple[str, Any], Any]:
    """{(figure, disposition id): value} of what `books` (a converged run's
    `_CanadaBooks`) file: each disposition's gain and denied amount, each loss's
    denied units and the part lost for good (backlog TJ-6030)."""
    out: Dict[Tuple[str, Any], Any] = {}
    for g in books.final_realized_gains:
        rid = g['id' if 'id' in g else 'tx_id']
        out[('gain', rid)] = g['taxable_gain']
        out[('denied', rid)] = g['disallowed']
    for w in books.final_wash_sales:
        k = ('denied units', w['loss_tx_id'])
        out[k] = out.get(k, 0.0) + w['disallowed_qty']
    for lid, v in run.permanent_by_loss.items():
        out[('lost for good', lid)] = v
    return out


def filed_difference(run: _CanadaRun, walks: List[Dict[Tuple[str, Any], Any]]
                     ) -> Optional[Tuple[str, Any, List[Any]]]:
    """The first figure the two walks file differently, (figure, disposition id, [its
    value in each]), the dispositions in the books' order: money to the cent
    (`cents_apart`), units to the pool's zero; None where they file alike."""
    from taxjson.lib.pool_eps import pool_qty_eps
    from taxjson.model import money as M
    pos = {t.id: i for i, t in enumerate(run.all_txs)}
    sym = {t.id: t.symbol for t in run.all_txs}
    rows = sorted({k[1] for w in walks for k in w}, key=lambda r: pos.get(r, len(pos)))
    for rid in rows:
        for f in _FILED:
            vals = [w.get((f, rid), 0) for w in walks]
            if f == 'denied units':
                if abs(vals[0] - vals[1]) > pool_qty_eps(sym.get(rid, ''), *vals):
                    return f, rid, vals
            elif M.cents_apart(vals[0], vals[1]):
                return f, rid, vals
    return None


def unknown_delivery_line(m: TaxTransaction, account: str, run: _CanadaRun,
                          found: Optional[Tuple[str, Any, List[Any]]],
                          counts: List[Optional[Dict[RowId, float]]]) -> str:
    """The refusal: the first figure `found` the merger's lowest and highest ratios
    file differently with `account`'s row at each (`filed_difference`; None: the walk
    at one of them stops, `counts` None there), `account`'s units in that loss at each
    (`holder_counts`, where they differ), and the `.tt` line to add (backlog TJ-6030)."""
    from taxjson.model import money as M
    lo, hi = given_ratios(m)[0], given_ratios(m)[-1]
    if found is None:
        what = (f"{account}'s books stop at " + " and at ".join(
            f"{r:g}" for c, r in zip(counts, (lo, hi)) if c is None) + " with its row there")
    else:
        f, rid, vals = found
        row = next((t for t in run.all_txs if t.id == rid), None)
        sale = (f"the {'superficial loss' if f != 'gain' else 'sale'} of {row.symbol} sold "
                f"{row.date} ({row.account})" if row is not None else f"the sale {rid}")
        shown = [f"{v:g} units" if f == 'denied units' else str(M.present(v, 2)) for v in vals]
        verb = {'denied': 'is denied', 'lost for good': 'loses for good',
                'denied units': 'is denied', 'gain': 'gains'}[f]
        what = f"{sale} {verb} {shown[0]} at {lo:g} and {shown[1]} at {hi:g}"
        units = [c.get(rid, 0.0) if c is not None else None for c in counts]
        if None not in units and units[0] != units[1]:
            what += f" ({account}'s {units[0]:g} units and {units[1]:g})"
    return (f"{m.symbol} to {m.symbol_new} on {m.date}: the accounts' rows give {lo:g} to {hi:g} "
            f"new shares for one old, {account}'s books none, and {what}: the shares it "
            f"received decide it (CA-SL-07). Add its row at the ratio its statement gives (new "
            f"shares received / old shares held) to a .tt file of {account}'s books: "
            f"SPLIT {m.date} {m.time or '09:30:00'} {m.symbol} {m.symbol_new} RATIO")


def ratio_bound_timeline(rows: Iterable[TaxTransaction],
                         get_sort_date: Callable[[TaxTransaction], str], end: int,
                         only: Optional[TaxTransaction] = None) -> SplitTimeline:
    """The events of `rows` with each merger whose accounts' rows gave different ratios
    (`given_ratios`; `only`: that one alone) at the lowest of them (`end` 0) or the
    highest (`end` -1), for a count that reads the pool's ratio to say where the one
    ratio decides it (backlog TJ-6144)."""
    def bound(t: TaxTransaction) -> TaxTransaction:
        ratios = given_ratios(t) if t.action == 'SPLIT' and (only is None or t is only) else []
        return replace(t, quantity=ratios[end]) if ratios else t
    return SplitTimeline.from_transactions([bound(t) for t in rows], date_of=get_sort_date)


def _acquisition(run: _CanadaRun, source: TaxTransaction, holder: str,
                 old_units: float, units: float, destination_before: float,
                 scope: Dict[str, str], anchor: Optional[TaxTransaction] = None) -> None:
    """Keep the received opening units and their source, once per holder.

One corporate SPLIT is deduplicated across books before the walk. It can
therefore acquire shares for several holders. Facts have distinct IDs,
all placed after the actual event; none is an accounting purchase. A
holder whose own row dates its exchange (`delivered_moment`, backlog
TJ-6099) receives them on that row's date, placed after `anchor`, the row
walked before it.
"""
    if not old_units:
        return
    if holder == _TAXABLE and source.id not in run.taxable_ids:
        raise ValueError(
            f"Share exchange {source.symbol} to {source.symbol_new} on {source.date}: "
            "the taxable books hold the old shares but contain no exchange row. "
            "Supply that account's corporate action before computing the loss; "
            "the registered or affiliated account's row cannot carry its taxable cost.")
    identity = f"{source.id}#received:{holder if holder != _TAXABLE else 'taxable'}"
    account = source.account if holder == _TAXABLE else holder
    moment = None if holder == _TAXABLE else delivered_moment(source, holder)
    dated = (replace(source, date=moment[0], date_settle=moment[0], time=moment[1])
             if moment is not None else source)
    fact = replace(dated, symbol=source.symbol_new, symbol_new='', quantity=units,
                   account=account, id=identity, price=0.0)
    departed = replace(dated, symbol_new='', quantity=-old_units,
                       account=account, id=identity + ':out', price=0.0)
    for row in (departed, fact):
        run._sl_idx.exchange_balances[row.id] = row
        run._sl_idx.exchange_sources[row.id] = source
        if moment is not None and anchor is not None:
            run._sl_idx.exchange_anchors[row.id] = anchor
        if holder != _TAXABLE:
            ids = run.sheltered_ids if scope[holder] == 'sheltered' else run.affiliated_ids
            ids.add(row.id)
    opening = max(0.0, units - max(0.0, -destination_before))
    if opening > 0:
        run._sl_idx.exchanges[identity] = fact
        run._sl_idx.exchange_opening[identity] = opening


def _sold_out_that_day(run: _CanadaRun, source: TaxTransaction, held: float,
                       later: Iterable[TaxTransaction]) -> bool:
    """Do the taxable books' own rows of the exchange's date, those after it in the
    walk (`later`), sell every old share the pool holds (`held`) at the exchange? A
    part sold leaves old shares with no exchange row: that stays refused."""
    sold = False
    for t in later:
        if t.date != source.date:
            break
        if (t.id in run.taxable_ids and _ca_row_pool_key(run, t) == source.symbol
                and t.action in ('BUYSELL', 'ASSIGN', 'TRANSFER', 'OPENING_BALANCE')):
            held += t.quantity
            sold = sold or (t.action == 'BUYSELL' and t.quantity < 0)
    return sold and abs(held) < 1e-9


def replacement_balances(run: _CanadaRun, it: _CanadaIteration) -> Dict[RowId, float]:
    """The pass's existing balance walk, also retaining exchange receipts.

Balance transitions are unchanged: taxable positions share one pool;
registered and affiliated holders stay separate; a SPLIT moves the source
units to its destination, a folded merger's at each holder's own delivered
ratio (`delivered_ratio`), an exchange for a holder whose own row elects
one (`exchange_for`), a holder's at its own row's moment where that row
dates its exchange (`delivered_moment`, backlog TJ-6099). The receipt is
captured at that transition, never by a second interpretation of the book.
"""
    before: Dict[RowId, float] = {}
    running: Dict[Tuple[str, str], float] = {}
    short, _fut_key = _futures_names()
    scope = {t.account: ('sheltered' if t.id in run.sheltered_ids else 'affiliated')
             for t in run.all_txs
             if t.id in run.sheltered_ids or t.id in run.affiliated_ids}

    def key_of(t: TaxTransaction) -> Any:
        return event_sort_key(t, profile='ca_balance', date_of=run.get_sort_date)
    ordered = sorted(it.current_tx_list, key=key_of)
    # (a holder's transition at its own moment: (its key, the row, the holder))
    later: List[Tuple[Any, TaxTransaction, str]] = []
    for at, row in enumerate(ordered):
        while later and later[0][0] < key_of(row):
            _k, src, h = later.pop(0)
            _move(run, src, (h, src.symbol), running, scope, ordered[at - 1])
        holder = row.account if (row.id in run.sheltered_ids
                                 or row.id in run.affiliated_ids) else _TAXABLE
        key = (holder, _ca_row_pool_key(run, row))
        before[row.id] = running.get(key, 0.0)
        if row.action in ('BUYSELL', 'ASSIGN', 'TRANSFER', 'OPENING_BALANCE'):
            running[key] = running.get(key, 0.0) + row.quantity
        elif row.action == 'SPLIT':
            own = getattr(row, DELIVERED_MOMENTS, None) or {}
            for h, (d, tm) in sorted(own.items()):
                later.append((key_of(replace(row, date=d, date_settle=d, time=tm, account=h)),
                              row, h))
            later.sort(key=lambda x: x[0])
            for old in list(running):
                if old[1] == row.symbol + short:
                    # A marked short moves at the row's ratio, as its pool does
                    # (router `split`): unscaled, the cover of a short a split
                    # doubled read as shares bought past it (TJ-6495).
                    at_new = (old[0], ((row.symbol_new or '').strip() or row.symbol) + short)
                    owed = running.pop(old) * row.quantity
                    running[at_new] = running.get(at_new, 0.0) + owed
                    continue
                if old[1] != row.symbol or old[0] in own:
                    continue
                if (old[0] == _TAXABLE and row.id not in run.taxable_ids
                        and is_share_exchange(row)
                        and _sold_out_that_day(run, row, running[old], ordered[at + 1:])):
                    # Another holder's exchange row, and the taxable books
                    # sell every old share that day themselves (a taxable
                    # disposition, or rows written by hand): their own sale
                    # and purchase move their units, this row only its holder's.
                    continue
                _move(run, row, old, running, scope)
    for _k, src, h in later:
        _move(run, src, (h, src.symbol), running, scope, ordered[-1])
    return before


def _move(run: _CanadaRun, row: TaxTransaction, old: Tuple[str, str],
          running: Dict[Tuple[str, str], float], scope: Dict[str, str],
          anchor: Optional[TaxTransaction] = None) -> None:
    """SPLIT `row` moves holder `old[0]`'s units of `old[1]` to its target (the
    replacement walk's transition, `replacement_balances`): the taxable pool at
    the event's ratio (a folded merger's holdings-weighted one, CA-CORP-13);
    another holder at its own account's delivered ratio (CA-SL-07, TJ-5996), its
    receipt kept where it is an exchange for it (`_acquisition`; `anchor`, the
    row walked before a holder's own moment, TJ-6099)."""
    old_units = running.pop(old, 0.0)
    run._sl_idx.held_at[(row.id, old[0])] = old_units      # (held at the event, TJ-6030)
    account = None if old[0] == _TAXABLE else old[0]
    moved = old_units * (row.quantity if account is None
                         else delivered_ratio(row, account))
    new = (old[0], (row.symbol_new or '').strip() or row.symbol)
    if run._sl_idx.trg is None and exchange_for(row, account):
        _acquisition(run, row, old[0], old_units, moved,
                     running.get(new, 0.0), scope, anchor)
    running[new] = running.get(new, 0.0) + moved


def place_acquisition_facts(run: _CanadaRun, it: _CanadaIteration) -> Dict[int, float]:
    """Share the source event's position (a holder's own moment's: the row walked
    before it, backlog TJ-6099) and precomputed opening quantity."""
    opening: Dict[int, float] = {}
    for identity, fact in run._sl_idx.exchange_balances.items():
        source = run._sl_idx.exchange_anchors.get(identity, run._sl_idx.exchange_sources[identity])
        it._pos[id(fact)] = it._pos[id(source)]
        opening[id(fact)] = run._sl_idx.exchange_opening.get(identity, 0.0)
    return opening


def acquisition_scope(run: _CanadaRun, identity: RowId) -> str:
    """Taxable receipt units are pooled; the account names its source event."""
    return ('sheltered' if identity in run.sheltered_ids else
            'affiliated' if identity in run.affiliated_ids else 'taxable_pool')
