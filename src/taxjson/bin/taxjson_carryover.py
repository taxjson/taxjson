#!/usr/bin/env python3
"""
taxjson_carryover.py

Multi-year capital-loss carryforward / carryback ledger.

Runs ONE full-history gains pass through lib/pipeline.run_gains (the same
computation the yearly pipeline uses — wash/superficial-loss adjustments,
missing-history openings, tainted exclusion all included) and buckets the ALLOWED
dispositions by tax year on the country's date basis. Then:

  CANADA  — per year: net capital gain/(loss); a running net-capital-loss
            balance (losses carry forward indefinitely); for each loss
            year, the still-open 3-year T1A carryback candidates, capped
            at each earlier year's remaining net gain.
  USA     — the capital-loss carryover worksheet shape: net short-term and
            long-term per year, the up-to-$3,000 ordinary-income offset
            (assumed used when available; override per year via
            --claimed), and the running ST/LT carryover split, following
            the Schedule D worksheet ordering (cross-netting first, the
            deduction absorbs short-term loss first).

All amounts are 100% capital gains/losses (pre-inclusion-rate). Canada:
apply the 50% inclusion rate on Schedule 3 / T1A, not here.

The ledger computes what the TRANSACTION HISTORY supports. What you
actually claimed on filed returns may differ — record reality in a
`--claimed FILE` (lines of `YEAR AMOUNT`, `#` comments): each line is the
loss amount actually applied against that YEAR's return — Canada: the
100% capital loss (line 25300 divided by the inclusion rate, x2 at 50%);
US: the Schedule D line 21 deduction against ordinary income, as far as
taxable income absorbed it (Capital Loss Carryover Worksheet line 4 —
less than line 21 when taxable income is negative). Claims fold into
the running balance (a claim recorded before the loss exists — e.g. a
carryback entered under the target year — is held pending and consumed
when the loss arrives). In a project the claims are taxjson.toml's
`[carryover] claimed = { 2023 = 4000.00 }`, which `tjs carryover`
passes as --claimed-year YEAR=AMOUNT.

Usage:
    taxjson-carryover margin_base.json [more_base.json ...]
        --country canada [--sheltered sheltered_base.json]
        [--incomplete-history PROJECT_DIR] [--claimed FILE | --claimed-year YEAR=AMOUNT ...]
        [--tax-date settle|trade] [--base-currency CAD] [--json]

Or through the project wrapper: `tjs carryover`.
"""
from taxjson.lib.stage_msg import emit_line
import argparse
import itertools
import json
import math
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple, Union

from taxjson.lib.cli_diag import guard_main, tax_year
from taxjson.lib.country import add_country_argument, refuse_foreign_flags
from taxjson.engine.rows import AmbiguousTransferDateError as _AmbiguousXferErr
from taxjson.lib.pipeline import (GainsRequest, TransferValidationError,
                                  UNCONVERGED_REFUSE, engine_request, run_gains,
                                  run_gains_or_refuse)
from taxjson.lib.report_fmt import fmt_money
from taxjson.lib.row_types import is_opening_row
from taxjson.model.result import GainRow
from taxjson.model import money as M
from taxjson.lib.exchange_rates import norm_currency
# The §1211(b) cap, from the one constant the estimate uses too
# (tax-logic US-RPT-07 states it).
from taxjson.lib.tax_estimate import (
    US_ORDINARY_LOSS_CAP as US_ORDINARY_OFFSET, section_1256_split)
from taxjson.lib.carryover_inputs import (
    CLAIM_MIN_YEAR,
    _claim_max_year,
    _finite,
    _form_lines,
    load_claimed,
    us_lock_1256,
    us_lock_gains,
)
from taxjson.lib import out as _out
from taxjson.lib import carry_back as _CB
from taxjson.lib.exit_codes import EXIT_FAILURE, EXIT_INPUT, EXIT_OK
from taxjson.lib.json_contract import Said, with_said


_INCOME_ACTIONS = ('DIVIDEND', 'DIVIDEND_IN_LIEU', 'TAX', 'INTEREST', 'FEE')


def yearly_nets(results: dict, tax_date: str, s1256: bool = False,
                filed_gap: bool = False) -> Dict[int, Dict[str, float]]:
    """Bucket ALLOWED disposition gains by tax year, using the same
    date-basis rule as the pipeline's --year filter (dispositions key on
    date_settle under the settle basis; income rows are not dispositions
    and are excluded entirely). Tainted rows were already routed to
    manual_reporting_required by run_gains. `s1256` (a US ledger): the
    P/L of §1256 contracts (lib/futures.section_1256_kind) goes 40% to
    the year's short-term and 60% to its long-term net, whatever its
    holding period, as Form 6781 lines 8 and 9 put it on Schedule D
    (US-FUT-03; backlog TJ-0466); `s1256` in the year's dict is its
    net. `filed_gap` (a Canadian ledger): each year's `filed_gap` is its
    net on Schedule 3 less this net: Schedule 3 rounds a gain to the cent
    per row, one row per line and symbol, its gains added exactly as
    Schedule 3 adds them (lib/tax_forms build_schedule3; build_canada_ledger;
    backlog TJ-1195, TJ-5056). The nets add the gains exactly too, each a
    float whose repr is the exact sum (0.1 + 0.7 + 0.005 is 0.805, its
    filed gap 0.81 - 0.805 = 0.005; floats made 0.8049999999999999 and
    0.0050000000000001155, the year's net shown 0.80: TJ-5056); with
    `filed_gap`, `net_exact` is the net as that Decimal (a float holds
    about 15 significant digits)."""
    from taxjson.lib.futures import section_1256_kind
    date_key = 'date_settle' if tax_date == 'settle' else 'date'
    nets: Dict[int, Dict[str, Any]] = {}     # Decimal money until the end
    schedule_rows: Dict[int, Dict[Tuple[str, str], Decimal]] = {}
    from taxjson.lib.tax_forms import (_cents, _line_key, property_class, schedule3_line,
                                       schedule3_period)
    # The gains-row contract (issue #17): a disposition without its gain
    # or units is refused, never left out of a year's net.
    from taxjson.lib.json_input import check_gains_rows, gains_row_kind
    check_gains_rows(results.get('transactions'), "gains results")
    for t in results.get('transactions', []):
        kind = gains_row_kind(t)
        if kind == 'income':
            continue
        if kind == 'manual' and 'gain' not in t:
            continue
        date = t.get(date_key) or t.get('date') or ''
        if len(date) < 4 or not date[:4].isdigit():
            continue
        year = int(date[:4])
        rec = nets.setdefault(year, {'net': Decimal(0), 'st': Decimal(0),
                                     'lt': Decimal(0), 'dispositions': 0,
                                     'subcent': 0})
        exact = M.of(GainRow(t).gain or 0)
        gain = float(exact)
        rec['net'] += exact
        rec['dispositions'] += 1
        # A gain in whole cents rounds to itself on Schedule 3: only a
        # sub-cent one can leave the filed loss apart from the ledger's
        # (build_canada_ledger's slack; backlog TJ-1018).
        if abs(gain * 100.0 - round(gain * 100.0)) > 1e-4:
            rec['subcent'] += 1
        if filed_gap:
            _key = (schedule3_line(_line_key(property_class(t)), year,
                                   schedule3_period(t, year, date_key))['key'],
                    str(t.get('symbol') or '?'))
            _rows = schedule_rows.setdefault(year, {})
            _rows[_key] = _rows.get(_key, Decimal(0)) + exact
        if s1256 and section_1256_kind(str(t.get('symbol') or '')):
            rec['s1256'] = rec.get('s1256', Decimal(0)) + exact
            _st, _lt = section_1256_split(gain)
            rec['st'] += M.of(_st)
            rec['lt'] += M.of(_lt)
        elif t.get('term') == 'SHORT_TERM':
            rec['st'] += exact
        elif t.get('term') == 'LONG_TERM':
            rec['lt'] += exact
    for year, _rows in schedule_rows.items():
        nets[year]['filed_gap'] = float(M.exact_sum(_cents(v) for v in _rows.values())
                                        - nets[year]['net'])
        # The net itself too, for the books' figure beside the RETURN row
        # (`engine_net_gain`), cut from it: a float of 1099511627776.0049
        # is 1099511627776.005, a cent above (TJ-5056).
        nets[year]['net_exact'] = nets[year]['net']
    for rec in nets.values():
        for k in ('net', 'st', 'lt', 's1256'):
            if k in rec:
                rec[k] = float(rec[k])
    return nets


def build_canada_ledger(nets: Dict[int, Dict[str, float]],
                        claimed: Dict[int, float],
                        carried: Optional[Dict[int, float]] = None,
                        locked_back: Optional[Dict[int, float]] = None,
                        locked_applied: Optional[Dict[int, float]] = None,
                        own_year: Optional[int] = None,
                        through_year: Optional[int] = None,
                        locked_opening: Optional[Dict[int, float]] = None,
                        back_caps: Optional[Dict[int, float]] = None,
                        given_back: Optional[Dict[int, float]] = None,
                        stated: Optional[Dict[int, float]] = None,
                        latest_first_before: Optional[int] = None,
                        back_to: Optional[Dict[int, Dict[int, float]]] = None,
                        left_out: Optional[Set[int]] = None,
                        reopen: Optional[Dict[int, Dict[int, List[int]]]] = None,
                        met: Optional[Dict[int, Dict[int, float]]] = None,
                        met_before: Optional[Dict[int, Dict[int, float]]] = None,
                        forward: Optional[Dict[int, float]] = None,
                        later: Optional[Dict[int, float]] = None,
                        out_of_reach: Optional[Dict[int, Dict[int, float]]] = None
                        ) -> Dict[str, Any]:
    """`carried`: {year: balance a close-year lock recorded as carried
    out of that year} — at the end of that year the running balance
    becomes the recorded one (the lock is the record; the books of a
    later project rebuild earlier years only partly). Claims still
    pending stay pending (a T1A carry-back recorded under its target
    year). `locked_back`: {year: the carry-back that lock recorded
    (carried_back; 0 when it records none)} — a locked year meets
    claims under earlier years only up to it, and the rest of those
    claims stays pending for a later year's loss (CA-CARRY-04).
    `locked_applied`: {year: the earlier losses that lock recorded as
    applied on its return} — with no claim under that year, the row's
    APPLIED is it, and that much of the year's gain is used: no
    carryforward left to apply to it, no carry-back room (backlog
    TJ-0052). `own_year`: the project year when `carried` holds its own
    lock's balance (a closed year; backlog TJ-0433): its row shows what
    the lock applied and carried, but its carry-back is the claims'
    (close-year and handoff read it, a re-close included), and a
    carry-back claimed beyond the one the lock took comes off the
    balance it carried. What that return applied comes first: the claims
    under earlier years take what is left, as the lock's split does
    (backlog TJ-1495). In any locked year a [carryover] claimed entry
    under that year is met by what its lock applied. The rest of it takes
    nothing from a balance the lock carried past that year: only a loss of
    a later year can meet it (TJ-1547, TJ-1548, TJ-1549, TJ-1555, TJ-1558,
    TJ-1565). A lock that records no `applied` says nothing of it, so the
    entry folds. `through_year`: the year the claims still unmet are read as
    of, the project's (the last row otherwise; TJ-1557, TJ-1568).
    `locked_opening`: {year: the balance that lock took in from the record before
    it}: opening above what the rebuilt rows before it left, it reads as those rows
    having carried back what the returns didn't, and the ledger folds again with
    `back_caps` ({year: the most that row may carry back}), the latest takes first
    (TJ-1554). The lock's row says how much of the claims still unmet rests on
    that, `claims_given_back` (TJ-1574, TJ-1583, TJ-1584; `given_back`: {year: what
    the refolds gave back at it}); cents between a lock and its rows aren't a
    claim (TJ-1576, TJ-1585). `stated`: {year: what that rebuilt year's return
    carried back}, the person's answer where the books can't tell: the row takes
    that much, from a loss the books don't hold too, as a lock's does, and no
    later lock's opening gives any of it back (TJ-4880). `latest_first_before`:
    the rows before that year meet the latest claimed year first, not the
    oldest, the other end of an open split; `back_to`: {year: {earlier year: what
    its return carried back to it}}, a split on record (`_claim_order`; TJ-4882).
    `met`: {year: {earlier claimed year: how much of its claim was met by the end
    of that year}}, a lock's `claims_met` or the person's answer: only what the
    claim has beyond it waits for a later loss, whatever the rows here rebuild
    (TJ-6557, TJ-6559); `met_before`: the same, by the start of that year.
    `forward`: {claimed year: the most that losses of the years before it met of its
    claim}; `later`: {claimed year: the part of its claim that a year after the
    project's met}, which no row here does (`_WhoMet`). `out_of_reach`: {year:
    {claimed year: the part of its claim that row can't meet}} (`_WhoMet`, `_Readings._left`).
    `left_out`, `reopen`: what sales with an unknown cost can move (`_left_out_moves`)."""
    if left_out or reopen:      # locals(): the arguments, first thing in the function
        kw = {k: v for k, v in locals().items() if k not in ('nets', 'left_out', 'reopen')}
        return _left_out_moves(build_canada_ledger, nets, kw, set(left_out or ()), dict(reopen or {}))
    _again = {k: v for k, v in locals().items() if k not in ('nets', 'left_out', 'reopen')}
    forward, later = _exact(forward), _exact(later)
    nets, claimed, carried, locked_back, locked_applied, locked_opening, back_caps, given_back, \
        stated, back_to = _exact_inputs(nets, claimed, carried, locked_back, locked_applied,
                                        locked_opening, back_caps, given_back, stated, back_to)
    # Union of book years and CLAIM years: a claim is applied on the
    # year of the RETURN it appears on, which may have no dispositions
    # in the broker book at all (T3 distributions, a no-trade year).
    # Iterating only disposition years silently ignored those claims —
    # the carryforward stayed overstated with no warning (REVIEW #23).
    # And the years the person answered for: a T1A of a year these books don't
    # hold still met its claim (TJ-6559).
    years = sorted(set(nets) | set(claimed) | set(carried) | set(stated))
    _ZERO = {'net': _Z, 'dispositions': 0}
    rows: List[Dict[str, Any]] = []
    balance = _Z          # net-capital-loss carryforward (positive)
    # Claims pending consumption, keyed by the year they were RECORDED
    # against (a T1A carryback is entered under its TARGET year, often
    # before the loss exists in the book). The capacity reduction must
    # key on that recorded year too — reducing the year that merely
    # CONSUMED the pending claim (the loss year) left the target year's
    # capacity intact, and the ledger re-suggested a T1A carryback the
    # user had already filed.
    pending_by_year: Dict[int, float] = {}
    # Claims whose carryback window closed before any loss met them.
    expired: Dict[int, float] = {}
    # ...and what `met` says was met that no row here meets.
    met_elsewhere: Dict[int, Decimal] = {}
    # Remaining carryback capacity per gain year (advisory; reduced by
    # claims against that year and by earlier loss-years' suggestions so
    # two loss years never point at the same dollar of gain).
    cb_capacity = {y: max(_Z, nets[y]['net']) for y in sorted(nets)}
    # The return files a loss as the SUM OF PER-ROW-ROUNDED Schedule 3
    # amounts; this ledger sums unrounded gains. A claim equal to the
    # filed loss can differ from the ledger's by up to half a cent per
    # row — a fixed 0.005 slack left a phantom cents carryforward or
    # warned that a correct claim exceeds the losses (S027-10, S028-00).
    # The slack therefore grows with the dispositions behind the
    # balance (an upper bound on its Schedule 3 rows) — only those whose
    # gain is not whole cents: rows in whole cents foot exactly however
    # they are grouped, and a 0.005-per-row slack zeroed the 0.02 left
    # of 100.00 of such losses after a 99.98 claim (backlog TJ-1018).
    # A year with its `filed_gap` (yearly_nets) needs no bound: only that
    # real gap is absorbed, and only on its side, or a partial claim
    # landing within the bound lost what it left (backlog TJ-1195).
    # `filed_over`: the filed loss above the ledger's (below it, when
    # negative). `_EPS` absorbs the float residue of an exact claim.
    slack = filed_over = _Z
    _EPS = Decimal("1e-6")
    # The year before is a lock's record: the balance carried into this
    # one is the record's, not a rebuild (a partial history rebuilds
    # less).
    prev_from_lock = False
    # {loss year: what is left of its loss in the balance}. A claim no balance
    # met in its own year can only be met by the loss of a later one: a take is
    # capped by what those have left, and uses it up for every other claim, the
    # oldest that can go back to its year first (TJ-1565, TJ-6562). The balance
    # is one pool, used oldest first: what a lock carried out beyond these is of
    # years not known here, taken as older than all of them.
    left_of: Dict[int, Decimal] = {}
    # The sub-cent loss rows behind the balance since the last lock, or since
    # it was used up: how far a filed figure can sit from it (TJ-1585).
    cents_behind = 0
    unmet_as_of: Dict[int, float] = {}
    expired_as_of: Dict[int, float] = {}
    left_as_of: Dict[int, Decimal] = {}
    rebuilt_backs: List[Tuple[int, float]] = []
    for y in years:
        net = nets.get(y, _ZERO)['net']
        loss = max(_Z, -net)
        _gap = locked_opening.get(y, _Z) - balance
        if rebuilt_backs and _gap > _HALF * cents_behind + _HALF:
            _given = _Z
            _caps = dict(back_caps)
            for _ry, _back in reversed(rebuilt_backs):
                _give = min(_back, _gap - _given)
                _caps[_ry] = _back - _give
                _given += _give
            _gb = dict(given_back)
            _gb[y] = _gb.get(y, _Z) + _given
            return build_canada_ledger(nets, **dict(_again, back_caps=_caps, given_back=_gb))
        carried_in = balance
        _expired_before = sum(expired.values())
        _rec_y = nets.get(y, _ZERO)
        # The year's rows that aren't whole cents (every row, from a source
        # that doesn't say): how far its filed figures can sit from the books'.
        _rows_y = (int(_rec_y['subcent'] or 0) if 'subcent' in _rec_y
                   else max(1, int(_rec_y['dispositions'] or 0)))
        if loss:
            balance += loss
            left_of[y] = loss
            # A year from another source (a lock, a return row alone)
            # names no sub-cent rows: each of its dispositions counts.
            if 'filed_gap' in _rec_y:
                filed_over -= M.of(_rec_y['filed_gap'])
            else:
                slack += _HALF * _rows_y
                cents_behind += _rows_y
        if claimed.get(y):
            pending_by_year[y] = claimed[y] - later.get(y, _Z)
            # The claim is on that year's return, met yet or not: its gain
            # isn't offered for another carry-back, and meeting it later,
            # or twice over a lock's give-back, doesn't use it again (TJ-1580).
            if y in cb_capacity:
                cb_capacity[y] = max(_Z, cb_capacity[y] - claimed[y])
        # A claim recorded against year C can only be met by a loss
        # of a year up to C+3: a net capital loss carries BACK at most
        # three years (ITA s.111(1)(b); form T1A). Past that window a
        # still-pending claim can never be matched — a later loss must
        # not silently absorb it (S001-03: a pre-book 2021 claim ate
        # 3,000 of a 2025 loss's carryforward).
        _met_elsewhere(pending_by_year, claimed, later, (met_before or {}).get(y), met_elsewhere)
        for _cy in [c for c in pending_by_year if y > c + 3]:
            expired[_cy] = expired.get(_cy, _Z) + pending_by_year.pop(_cy)
        # Fold claims oldest-recorded-first: each consumed dollar
        # shelters the gains of ITS recorded year, whose carryback
        # capacity it therefore consumes.
        applied = _Z
        # What a locked year's return used of the balance, whatever its
        # [carryover] claimed entry says. That entry is the same use, and
        # the rest of it waits for a later loss. The project year's own
        # carry-back is the claims', with no recorded one to cap it: what is
        # left is theirs (TJ-1495); an earlier year's is capped by its
        # lock's below. Two paths: a claim added after that close isn't in
        # its lock's carry-back, and holding out of an earlier year would
        # lower a rebuilt balance on a partial history (TJ-1561).
        return_known = y in carried and y in locked_applied
        return_use = (max(_Z, M.of(locked_applied[y]))
                      if return_known else _Z)
        held_out = entry_met = _Z
        if y in pending_by_year and return_known:
            entry_met = min(pending_by_year[y], return_use)
            pending_by_year[y] -= entry_met
            # The entry is what was filed; the lock's figure differs from it by
            # its rows' cents, or the gain's where it applied the whole gain (as
            # in the fold below; TJ-1567). Not where it used the balance up on a
            # larger gain: a busy year's rows are then no bound, and the rest is
            # a claim (TJ-6561).
            _over = net - return_use
            _cents = _HALF * (0 if loss else max(1, int(_rec_y['dispositions'] or 0)))
            if entry_met and pending_by_year[y] <= _HALF * cents_behind + (
                    max(_HALF * _rows_y, _over) if _over <= _cents else _Z) + _EPS:
                pending_by_year[y] = _Z
        if y == own_year:
            held_out = min(balance, return_use)
            balance -= held_out
            _trim(left_of, balance)
        # The part met from claims recorded against EARLIER years: a
        # T1A carry-back of this year's loss (a claim pending from year
        # C found no balance until now). close-year takes it out of the
        # balance its lock carries forward.
        carried_back = _Z
        backs: List[Tuple[int, float]] = []
        spent: List[List[Tuple[int, Decimal]]] = []     # of which losses, a `backs`
        back_room = stated.get(y, back_caps.get(y))
        _shut = {c: min(pending_by_year[c], M.of(v)) for c, v in
                 (out_of_reach or {}).get(y, {}).items() if c in pending_by_year}
        for _cy, _aside in _shut.items():
            pending_by_year[_cy] -= _aside
        _reach, _order, _latest, _held = _claim_order(
            pending_by_year, y, latest_first_before, (back_to or {}).get(y))
        if not return_known and (y == through_year or net > _Z):
            # The year's own entry first, as its return and its estimate apply
            # it: a carry-back takes what that leaves (TJ-1495, TJ-6558).
            _order = [c for c in _order if c == y] + [c for c in _order if c != y]
        _own = _own_first(left_of, y, pending_by_year, _order, back_room)
        for _cy in _order:
            # An exact half cent is a cent (0.01) to claim (TJ-5056).
            if balance < _HALF:
                break
            take = min(balance, pending_by_year[_cy])
            if _cy < y:
                take = min(take, sum((v for o, v in left_of.items() if o > _cy), _Z))
            elif return_known:
                take = _Z       # met above, by what the lock applied
            elif _cy in forward:
                take = min(take, forward[_cy])
            # The room, by what was taken: the cap above came first (TJ-1588).
            if back_room is not None and _cy < y:
                take = min(take, back_room)
            if take <= _Z:
                continue
            if back_room is not None and _cy < y:
                back_room -= take
            balance -= take
            applied += take
            if _cy < y:
                carried_back += take
                backs.append((_cy, take))
                spent.append(_spend(left_of, take, _cy, _own))
            else:
                _trim(left_of, balance)
            pending_by_year[_cy] -= take
            if _Z < pending_by_year[_cy] <= (slack + max(_Z, filed_over)
                                              + _EPS):
                # The claim is the filed (per-row-rounded) loss and the
                # unrounded ledger came out a few cents short of it.
                pending_by_year[_cy] = _Z
        if applied > _Z and _Z < balance <= (slack + max(_Z, -filed_over)
                                               + _EPS):
            # ...or a few cents over it: the filed claim used it all.
            balance = _Z
        if balance < _HALF:
            slack = filed_over = _Z
        balance += held_out
        if y in carried and y != own_year:
            # The lock is the record of this year's return: of the
            # claims under earlier years, it took only the carry-back it
            # recorded. The rest of a claim (the total applied on that
            # earlier return, `claimed` is one amount per year) is met
            # by a later year's loss — resetting the balance to the
            # lock's dropped it, and the later lock carried it forward
            # (workflow audit 2026-10-23 item 2). The latest claims
            # taken give back first: the fold took the oldest first.
            # The target year's carry-back capacity stays used: the
            # claim is still on its return.
            excess = carried_back - max(_Z, M.of(locked_back.get(y)
                                                   or _Z))
            for _i in range(len(backs) - 1, -1, -1):
                if excess <= 0.005:
                    break
                _cy, take = backs[_i]
                give = min(take, excess)
                pending_by_year[_cy] = pending_by_year.get(_cy, _Z) + give
                _unspend(left_of, spent[_i], give)
                balance += give
                applied -= give
                carried_back -= give
                excess -= give
                backs[_i] = (_cy, take - give)
        if (y in carried and y != own_year) or y in stated:
            # ...and what these rows are short of that (`_met_beyond`). The project
            # year's carry-back is the claims' (TJ-1579).
            _took = _met_beyond(
                M.of(stated.get(y, locked_back.get(y)) or _Z) - carried_back, y,
                pending_by_year, _latest, _HALF * cents_behind + _EPS, left_of, backs)
            applied, carried_back = applied + _took, carried_back + _took
        for _cy, _aside in _shut.items():
            pending_by_year[_cy] = pending_by_year.get(_cy, _Z) + _aside
        pending_by_year = {k: v for k, v in _unheld(pending_by_year, _held).items()
                           if v > 0.005}
        _met_elsewhere(pending_by_year, claimed, later, (met or {}).get(y), met_elsewhere)
        rebuilt_balance = None
        over_balance = None
        if y in carried:
            rebuilt_balance = balance
            balance = max(_Z, M.of(carried[y]))
            if y == own_year:
                balance = max(_Z, balance - max(
                    _Z, carried_back - M.of(locked_back.get(y) or _Z)))
            slack = filed_over = _Z
            # What the row shows, and what's left of the gain to offer: an
            # entry under the year wins over the lock (0 is one, CA-CARRY-04;
            # TJ-0052, TJ-1569). The fold above used the return's.
            shown_use = entry_met if y in claimed else return_use
            applied += shown_use
            if y in cb_capacity and y not in claimed:
                cb_capacity[y] = max(_Z, cb_capacity[y] - shown_use)
            if (prev_from_lock and y not in claimed and return_use > carried_in
                    and M.cents_apart(return_use, carried_in) > 1):
                # The lock applied more than the record before it
                # carries in: that year closed again since (an
                # amendment) and this return is built on its old
                # balance (backlog TJ-0430).
                over_balance = (return_use, carried_in)

        row = {
            'year': y,
            'net_gain': M.json_money(net, 2),
            'dispositions': nets.get(y, _ZERO)['dispositions'],
            'claimed_applied': M.json_money(applied, 2),
            'carried_back': M.json_money(carried_back, 2),
            'carryforward_balance': M.json_money(balance, 2),
            # The gain the year's return already sheltered — by the
            # losses its lock applied, or by its own [carryover]
            # claimed entry (the total applied on that return, met now
            # or by a later year's carry-back) — is not offered again
            # (backlog TJ-0052, TJ-0223).
            'available_to_apply': M.json_money(min(balance, max(
                _Z, net - (max(_Z, M.of(claimed[y] or _Z))
                            if y in claimed else return_use))), 2)
            if net > 0 else 0.0,
            'carryback_candidates': [],
        }
        if rebuilt_balance is not None:
            row['balance_from_lock'] = True
            # The books' balance at the year end, the losses the lock
            # applied taken out as a claim would be.
            row['rebuilt_balance'] = M.json_money(max(
                _Z, rebuilt_balance - return_use), 2)
        if over_balance is not None:
            row['applied_over_balance'] = {
                'applied': M.json_money(over_balance[0], 2),
                'carried_in': M.json_money(over_balance[1], 2)}
        prev_from_lock = y in carried
        if carried_back > 0.005:
            # The carry-back by the year it went to: handoff checks a
            # claim under the closed year less the part this year's loss
            # carries back to it (backlog TJ-0078).
            row.update(_backs_by_year(backs, _reach, pending_by_year, _latest))
        if y in given_back:
            # Of the claims still unmet after this lock's own carry-back, what
            # rests on the give-back: the lock met the rest (TJ-1583, TJ-1584).
            _unmet = (sum(v for c, v in pending_by_year.items() if c < y)
                      + sum(expired.values()) - _expired_before)
            _said = min(given_back[y], _unmet)
            if _said > 0.005:
                row['claims_given_back'] = M.json_money(_said, 2)
        rows.append(row)
        if y in carried or balance < _HALF:
            # The balance restarts, from the lock or from nothing: no row's
            # cents are behind it. After the lock's own snap above.
            cents_behind = 0
        _trim(left_of, balance)
        if y in carried:
            rebuilt_backs = []
        elif carried_back > _Z and y not in stated:
            rebuilt_backs.append((y, carried_back))
        if through_year is None or y <= through_year:
            unmet_as_of, expired_as_of = dict(pending_by_year), dict(expired)
            left_as_of = dict(left_of)
    _offer_backs(rows, left_as_of, cb_capacity)
    out = {'country': 'canada', 'rows': rows,
           'final_carryforward': M.json_money(balance, 2)}
    out.update(_unmet_claims(unmet_as_of, expired_as_of, through_year if through_year is not None
                             else (years[-1] if years else None)))
    _over_gain = _claims_over_gain(nets, claimed)
    if _over_gain:
        out['claims_over_gain'] = _over_gain
    _else = {str(c): M.json_money(v, 2) for c, v in sorted(met_elsewhere.items()) if v > 0.005}
    out.update({'claims_met_elsewhere': _else} if _else else {})
    return M.leave(out)


# The ledger's zero and half cent: its money is Decimal (`_exact_inputs`).
_Z, _HALF = Decimal(0), Decimal("0.005")


def _own_first(left_of: Dict[int, Decimal], y: int, pending: Dict[int, Any],
               order: List[int], room: Any) -> Optional[int]:
    """`y` where its own loss covers every earlier claim its row can meet: its T1A
    carries back that loss, and the older ones stay (TJ-6566)."""
    need = sum((pending[c] for c in order if c < y), _Z)
    return y if left_of.get(y, _Z) >= (need if room is None else min(need, room)) else None


def _spend(left_of: Dict[int, Decimal], amount: Decimal, after: int,
           own: Optional[int] = None) -> List[Tuple[int, Decimal]]:
    """Take `amount` off the losses of the years after `after`: `own` first, then
    the oldest (a newer one can still go back to a newer claim), as far as they
    go: [(loss year, taken)]."""
    out: List[Tuple[int, Decimal]] = []
    for o in sorted((o for o in left_of if o > after), key=lambda o: (o != own, o)):
        took = min(left_of[o], amount)
        if took > _Z:
            left_of[o] -= took
            amount -= took
            out.append((o, took))
    return out


def _unspend(left_of: Dict[int, Decimal], taken: List[Tuple[int, Decimal]],
             amount: Decimal) -> None:
    """Give `amount` of what `_spend` took back to its losses, the latest first."""
    while taken and amount > _Z:
        o, v = taken.pop()
        left_of[o] = left_of.get(o, _Z) + min(v, amount)
        if v > amount:
            taken.append((o, v - amount))
        amount -= min(v, amount)


def _offer_backs(rows: List[Dict[str, Any]], left: Dict[int, Decimal],
                 capacity: Dict[int, Any]) -> None:
    """The rows' T1A offers, once every row is folded: of a loss, what no claim or
    later return used (`left`), a loss carried back in part included (TJ-6565,
    TJ-6566), as far as the gain years' `capacity` goes."""
    for row in rows:
        loss = left.get(row['year'], _Z)
        for target in range(row['year'] - 3, row['year']):
            amt = min(capacity.get(target, _Z), loss)
            if amt > 0.005:
                row['carryback_candidates'].append(
                    {'year': target, 'amount': M.json_money(amt, 2)})
                capacity[target] -= amt
                loss -= amt


def _unmet_claims(unmet: Dict[int, Any], expired: Dict[int, Any],
                  now: Optional[int]) -> Dict[str, Any]:
    """The ledger's figures of the claims no loss met, as of the year `now`."""
    out: Dict[str, Any] = {}
    total = sum(unmet.values()) + sum(expired.values())
    if total > 0.005:
        out['unmatched_claims'] = M.json_money(total, 2)
    # Of those, a claim a later year's loss can still reach (three years, ITA
    # s.111(1)(b)): the entry may be right, or it may not (backlog TJ-1551,
    # TJ-1556). The others, unrounded, so that cents can't make a line of it
    # (TJ-1560). Those past their window have their own line (TJ-1570).
    waits = {c: v for c, v in sorted(unmet.items()) if now is not None and now < c + 3}
    if waits:
        out['claims_waiting'] = {str(c): M.json_money(v, 2) for c, v in waits.items()}
    beyond = sum(v for c, v in unmet.items() if c not in waits)
    if beyond > 0.005:
        out['claims_beyond'] = M.json_money(beyond, 2)
    exp = {str(k): M.json_money(v, 2) for k, v in sorted(expired.items()) if v > 0.005}
    if exp:
        out['expired_claims'] = exp
    return out


def _met_beyond(short: Decimal, y: int, pending: Dict[int, Decimal], latest: bool,
                floor: Decimal, left_of: Dict[int, Decimal],
                backs: List[Tuple[int, Decimal]]) -> Decimal:
    """What a lock's carry-back of `y`, or the person's figure for it, met beyond the
    row's own fold (`short`), on a history that rebuilds too little to reach it: the
    lock still took it, so the claims it met aren't left for a later year's loss to
    meet again (TJ-1554), down to its rows' cents (`floor`; TJ-1577)."""
    took = _Z
    for c in sorted((c for c in pending if c < y), reverse=latest):
        if short - took <= 0.005:
            break
        take = min(short - took, pending[c])
        pending[c] = _Z if pending[c] - take <= floor else pending[c] - take
        _spend(left_of, take, c)
        took += take
        backs.append((c, take))
    return took


def _met_elsewhere(pending: Dict[int, Any], claimed: Dict[int, Any], later: Dict[int, Any],
                   met: Optional[Dict[int, float]], seen: Dict[int, Decimal]) -> None:
    """Leave of each claim `met` names only what is beyond the amount it says was
    met; what no row here met of that goes to `seen`: a loss from before these
    books met it, or one of a year they don't hold (TJ-6557, TJ-6559)."""
    for c, v in (met or {}).items():
        rest = max(_Z, claimed.get(c, _Z) - later.get(c, _Z) - M.of(v))
        if pending.get(c, _Z) > rest:
            seen[c] = seen.get(c, _Z) + pending[c] - rest
            pending[c] = rest
        if pending.get(c, _Z) <= 0.005:
            pending.pop(c, None)


def _trim(left_of: Dict[int, Decimal], balance: Decimal) -> None:
    """The balance is used oldest first: of the losses behind it, the latest are
    what is left."""
    over = sum(left_of.values(), _Z) - balance
    for o in sorted(left_of):
        took = min(left_of[o], max(_Z, over))
        left_of[o] -= took
        over -= took


def _exact(d: Optional[Dict[Any, Any]]) -> Dict[Any, Decimal]:
    """A ledger argument's amounts as Decimals (None as 0)."""
    return {k: M.of(v or 0) for k, v in (d or {}).items()}


def _exact_inputs(nets: Dict[int, Dict[str, Any]], *amounts: Any) -> Tuple[Any, ...]:
    """build_canada_ledger's money as Decimal, each figure cut once where a
    row shows it: a float balance held losses of 0.1, 0.7 and 0.005 as
    0.8049999999999999, whose cut is 0.80 where 0.805's is 0.81 (TJ-5056).
    `nets`' nets, each of `amounts` ({year: amount}), and the last
    (`back_to`: {year: {year: amount}})."""
    *flat, back_to = amounts
    return ({y: dict(r, net=M.of(r.get('net') or 0)) for y, r in nets.items()},
            *(_exact(d) for d in flat), {y: _exact(d) for y, d in (back_to or {}).items()})


def _claims_over_gain(nets: Dict[int, Dict[str, float]],
                      claimed: Dict[int, float]) -> Dict[str, Dict[str, float]]:
    """A claim above its year's net gain: a net capital loss applied in a
    year (carried forward or back) is at most that year's taxable
    capital gains (ITA s.111(1.1)). The ledger applies the claim as
    recorded (slip gains and the FX gain on cash are not in the nets,
    so the return can have more gain), and says so: the estimate caps
    it and carries the rest (backlog TJ-0432). A year with no
    disposition in these books is not judged."""
    over: Dict[str, Dict[str, float]] = {}
    for c, amt in sorted(claimed.items()):
        rec = nets.get(c) or {}
        n_disp = int(rec.get('dispositions') or 0)
        if not n_disp:
            continue
        gain = max(0.0, float(rec.get('net') or 0.0))
        if float(amt or 0.0) > gain + 0.005 * n_disp + 0.005:
            over[str(c)] = {'claimed': M.shown(float(amt), 2),
                            'net_gain': M.shown(gain, 2),
                            'excess': M.shown(float(amt) - gain, 2)}
    return over


# The most years of left-out sales whose results are folded in every
# combination (3**8 folds); past it every claim in reach is named, and the
# ledger says it could not check them in full (`_left_out_moves`; TJ-5291).
_LEFT_OUT_YEARS = 8


def _left_out_moves(fold: Callable[..., Dict[str, Any]], nets: Dict[int, Dict[str, Any]],
                    kw: Dict[str, Any], left_out: Set[int],
                    reopen: Dict[int, Dict[int, List[int]]]) -> Dict[str, Any]:
    """`build_canada_ledger` given `left_out`: the ledger, with
    `carry_back_left_out` ({project year: {[carryover] claimed year: the years
    of the sales}}) where a result of those sales with an unknown cost can
    change what the project year carries back to that claimed year (backlog
    TJ-1487, TJ-1488). Such a sale can only add a loss to its year, or shrink
    or cancel the loss the year shows, and a year's net reaches the fold only
    as its loss: so the ledger is folded again on those results
    (`_folds_that_move`). Past `_LEFT_OUT_YEARS` of them every claim the
    project year can carry back to is named, and `carry_back_left_out_unchecked`
    ({project year: the count of years}) says so. `reopen`: the locks whose
    own split rests on such a sale ({lock year: {claim year: sale years}},
    their `carry_back_incomplete`); a carry-back of the project year to a claim
    one names is named too (TJ-1487). No figure changes."""
    doc = fold(nets, **kw)
    rows = doc.get('rows') or []
    now = kw.get('through_year')
    now = rows[-1]['year'] if now is None and rows else now
    years = sorted(v for v in left_out if now is not None and v <= now)
    claimed = kw.get('claimed') or {}
    if now is None or not years or not claimed:    # no claim: nothing goes back
        return doc
    if len(years) > _LEFT_OUT_YEARS:
        moved = {c: set(years) for c, a in claimed.items()
                 if now - 3 <= c < now and (a or 0.0) > 0.005}
    else:
        moved = _folds_that_move(fold, nets, kw, years, reopen, now)
    to = _carried_to(doc, now)
    for by in reopen.values():
        for c, ys in by.items():
            if to.get(c, 0.0) > 0.005 and set(ys) & set(years):
                moved.setdefault(c, set()).update(set(ys) & set(years))
    if moved:
        doc['carry_back_left_out'] = {str(now): {str(c): sorted(v)
                                                 for c, v in sorted(moved.items())}}
        if len(years) > _LEFT_OUT_YEARS:
            doc['carry_back_left_out_unchecked'] = {str(now): len(years)}
    return doc


def _folds_that_move(fold: Callable[..., Dict[str, Any]], nets: Dict[int, Dict[str, Any]],
                     kw: Dict[str, Any], years: List[int],
                     reopen: Dict[int, Dict[int, List[int]]], now: int) -> Dict[int, Set[int]]:
    """{claimed year: the `years` whose results moved what `now` carries back
    to it}: the ledger folded with each year's loss as it is, at nothing (its
    known loss cancelled) and at more than every figure in the ledger, in
    every combination, one disposition more in each year changed, each year
    alone first. A reopened lock is folded as its re-close would be: its
    carry-back as the books' fold gives it, its balance the lock's with the
    change of the books' own balance there added (a typed balance stays)."""
    # What a reopened lock says was met is its re-close's to say again.
    kw = dict(kw, **{k: {y: v for y, v in (kw.get(k) or {}).items() if y not in reopen}
                     for k in ('met', 'met_before')})
    free = dict(kw)     # the reopened locks dropped: their years fold from the books
    for k in ('carried', 'locked_back', 'locked_applied', 'locked_opening', 'back_to'):
        free[k] = {y: v for y, v in (kw.get(k) or {}).items() if y not in reopen}
    locks = [y for y in reopen if y in (kw.get('carried') or {})]
    books = _at_locks(fold(nets, **free), locks) if locks else {}
    _no = {'net': 0.0, 'dispositions': 0}
    # What the books give at those locks rests only on the years up to the
    # last of them: one fold for each set of results there.
    seen: Dict[Tuple[Tuple[int, float], ...], Dict[int, Tuple[float, float]]] = {}

    def world(n2: Dict[int, Dict[str, Any]], loss_at: Dict[int, float]) -> Dict[int, float]:
        # A year held to its own loss is held to the one tried (TJ-1488).
        for k in (kw, free):
            k['back_caps'] = {y: max(0.0, -(n2.get(y, _no)['net'] or 0.0))
                              for y in k.get('back_caps') or {}}
        if not locks:
            return _carried_to(fold(n2, **kw), now)
        key = tuple(sorted((v, x) for v, x in loss_at.items() if v <= max(locks)))
        if key not in seen:
            seen[key] = _at_locks(fold(n2, **free), locks) if key else books
        got = seen[key]
        return _carried_to(fold(n2, **dict(
            kw, back_to=free['back_to'],
            carried={**kw['carried'], **{y: max(0.0, kw['carried'][y] + got[y][0] - books[y][0])
                                         for y in locks}},
            locked_back={**(kw.get('locked_back') or {}), **{y: got[y][1] for y in locks}})), now)

    base = world(nets, {})
    big = 2.0 * (1.0 + sum(abs(v.get('net') or 0.0) for v in nets.values()) + sum(
        abs(a or 0.0) for k in ('claimed', 'carried', 'locked_back', 'locked_applied',
                                'locked_opening', 'stated')
        for a in (kw.get(k) or {}).values()))
    ends = {v: [x for x in (0.0, big)
                if abs(x - max(0.0, -(nets.get(v, _no)['net'] or 0.0))) > 0.005] for v in years}
    probes = sorted((c for c in ({v: x for v, x in zip(years, combo) if x is not None}
                                 for combo in itertools.product(*([None, *ends[v]] for v in years)))
                     if c), key=len)
    moved: Dict[int, Set[int]] = {}
    for loss_at in probes:
        n2 = {y: dict(v) for y, v in nets.items()}
        for v, x in loss_at.items():
            rec = n2.setdefault(v, dict(_no))
            rec['net'] = -x if x else max(0.0, rec['net'] or 0.0)
            rec['dispositions'] = int(rec.get('dispositions') or 0) + 1   # the sale's row
            if 'subcent' in rec:
                rec['subcent'] = int(rec['subcent'] or 0) + 1
        to = world(n2, loss_at)
        for c in (c for c in set(base) | set(to)
                  if abs(base.get(c, 0.0) - to.get(c, 0.0)) > 0.005):
            if len(loss_at) == 1 or not moved.get(c, set()) & set(loss_at):
                moved.setdefault(c, set()).update(loss_at)
    return moved


def _at_locks(doc: Dict[str, Any], years: List[int]) -> Dict[int, Tuple[float, float]]:
    """{year: (the balance its row carries forward, what it carries back)} in a
    Canadian ledger, 0 with no row."""
    by = {x['year']: (x.get('carryforward_balance') or 0.0, x.get('carried_back') or 0.0)
          for x in doc.get('rows') or []}
    return {y: by.get(y, (0.0, 0.0)) for y in years}


def _carried_to(doc: Dict[str, Any], year: int) -> Dict[int, float]:
    """{claimed year: what `year`'s row carries back to it} in a Canadian ledger."""
    row = next((x for x in doc.get('rows') or [] if x['year'] == year), None)
    to = (row or {}).get('carried_back_to') or {}
    return {int(c): v for c, v in to.items()}


def _claim_order(pending: Dict[int, float], y: int, latest_first_before: Optional[int],
                 to: Optional[Dict[int, float]] = None
                 ) -> Tuple[List[int], List[int], bool, Dict[int, float]]:
    """(the claimed years a loss of `y` can go back to, before it does, where
    the split between them is open; the order `build_canada_ledger` meets the
    pending claims in; whether that is the latest first; the claims held out of
    this row's reach). A T1A names the years a loss goes back to. `to`: {earlier
    year: amount}, that row's split on record (a by-target [carryover]
    carried_back entry, or its lock's `carried_back_to`): the row meets each
    named year by that much and no other, the rest of every earlier claim held
    out of `pending` until `_unheld` puts it back. With none on record the row
    meets the claims under the oldest year first, the ledger's proposal: `claimed`
    is one total per target year, and a lock's `carried_back` or a plain
    [carryover] carried_back amount one total per loss year. The rows before
    `latest_first_before` are folded the other way, the latest year first, the
    other end of that choice, for `_Readings` to compare; the year's own entry is
    met last either way (backlog TJ-4882)."""
    held: Dict[int, Any] = {}
    _z = Decimal(0)
    for c in [c for c in pending if c < y] if to is not None else ():
        held[c] = max(_z, pending[c] - max(_z, (to or {}).get(c, _z)))
        pending[c] -= held[c]
    reach = [c for c, v in sorted(pending.items()) if c < y and v > 0.005]
    latest = latest_first_before is not None and y < latest_first_before
    order = sorted(pending)
    if latest:
        order = reach[::-1] + [c for c in order if c not in reach]
    return ([] if to is not None else reach), order, latest, held


def _unheld(pending: Dict[int, float], held: Dict[int, float]) -> Dict[int, float]:
    """`pending` with the claims `_claim_order` held out of a row's reach back."""
    for c, v in held.items():
        pending[c] = pending.get(c, Decimal(0)) + v
    return pending


def _backs_by_year(backs: List[Tuple[int, float]], reach: List[int],
                   pending: Dict[int, float], latest: bool) -> Dict[str, Any]:
    """A row's `carried_back_to` ({year: the part of its carry-back that went
    to it}), with `carried_back_split` (the order the fold met them in) when
    another split was open to that return and none is on record: more than one
    claimed year was in reach (`reach`, `_claim_order`) and something under
    them is left (`pending`, after the fold) (backlog TJ-4882)."""
    to: Dict[str, Any] = {}
    for cy, take in backs:
        to[str(cy)] = to.get(str(cy), Decimal(0)) + take
    out: Dict[str, Any] = {'carried_back_to': {
        k: M.json_money(v, 2) for k, v in sorted(to.items()) if v > 0.005}}
    if len(reach) > 1 and sum(pending.get(c, Decimal(0)) for c in reach) > 0.005:
        out['carried_back_split'] = 'latest_first' if latest else 'oldest_first'
    return out


def _us_worksheet(st_net: float, lt_net: float, allowed: float):
    """Schedule D carryover worksheet: cross-net first, the ordinary-income
    deduction absorbs short-term loss before long-term. Returns
    (st_carry, lt_carry) as positive loss magnitudes."""
    if st_net < 0 and lt_net > 0:
        combined = st_net + lt_net
        st_after = max(0.0, -combined)
        lt_after = 0.0
    elif lt_net < 0 and st_net > 0:
        combined = st_net + lt_net
        lt_after = max(0.0, -combined)
        st_after = 0.0
    else:
        st_after = max(0.0, -st_net)
        lt_after = max(0.0, -lt_net)
    ded_st = min(allowed, st_after)
    ded_lt = min(allowed - ded_st, lt_after)
    return st_after - ded_st, lt_after - ded_lt


def build_usa_ledger(nets: Dict[int, Dict[str, float]],
                     claimed: Dict[int, float],
                     carried: Optional[Dict[int, Any]] = None,
                     locked_deduction: Optional[Dict[int, float]] = None,
                     through_year: Optional[int] = None
                     ) -> Dict[str, Any]:
    """`carried`: {year: (st, lt) carryover a close-year lock recorded
    out of that year} — the running carryover becomes it at the end of
    that year (US-CARRY-04). The row's 3K OFFSET is then the deduction
    that lock counted as used (`locked_deduction`: {year: amount}), or
    for a lock that records none, what its balance implies (the year's
    loss less the balance carried): the row adds up to the balance it
    shows, never the [carryover] claimed or assumed offset beside a
    balance that did not take it (backlog TJ-0464). `through_year`
    (the project year): the walk goes on to it, so a loss still carried
    after the last year with a sale or a claim takes each later year's
    deduction up to that year (backlog TJ-0896)."""
    carried = carried or {}
    locked_deduction = locked_deduction or {}
    # Every RETURN year matters, not just disposition years: while a
    # carryover exists, each intervening year's return absorbs up to
    # $3,000 against ordinary income (or the [carryover] claimed
    # override, 0 included), so iterating `sorted(nets)` alone silently
    # skipped gap years and overstated the final carryover. Walk the
    # full span of book+claim years; emit a row for a no-disposition
    # year only when it actually does something (carry enters it or a
    # claim targets it). This is the USA twin of the Canada REVIEW #23
    # union fix.
    all_years = set(nets) | set(claimed) | set(carried)
    last = max(all_years) if all_years else None
    if last is not None and through_year is not None:
        # A trailing year with no sale and no claim still takes its
        # deduction while a carryover exists (backlog TJ-0896).
        last = max(last, int(through_year))
    years = list(range(min(all_years), last + 1)) if all_years else []
    _ZERO = {'net': 0.0, 'st': 0.0, 'lt': 0.0, 'dispositions': 0}
    rows: List[Dict[str, Any]] = []
    st_carry = lt_carry = 0.0        # positive loss magnitudes
    for y in years:
        rec = nets.get(y, _ZERO)
        if (y not in nets and y not in claimed and y not in carried
                and st_carry + lt_carry <= 0.005):
            continue
        st_net = rec['st'] - st_carry
        lt_net = rec['lt'] - lt_carry
        combined = st_net + lt_net
        if combined < 0:
            offset_cap = min(US_ORDINARY_OFFSET, -combined)
            if y in claimed:
                # Override the assumed usage with what was actually
                # deducted that year (0 is legitimate: no return filed /
                # no income to offset).
                offset = min(claimed[y], offset_cap)
                if claimed[y] > offset_cap + 0.005:
                    from taxjson.lib.out import warn as _warn
                    _warn(f"claimed {M.shown(claimed[y], 2):,.2f} for {y} exceeds the "
                          f"{M.shown(offset_cap, 2):,.2f} the worksheet supports — "
                          f"capped")
            else:
                offset = offset_cap
            st_carry, lt_carry = _us_worksheet(st_net, lt_net, offset)
        else:
            offset = 0.0
            st_carry = lt_carry = 0.0
        row = {
            'year': y,
            'net_gain': M.shown(rec['net'], 2),
            'net_st': M.shown(rec['st'], 2),
            'net_lt': M.shown(rec['lt'], 2),
            'dispositions': rec['dispositions'],
            'ordinary_income_offset': M.shown(offset, 2),
        }
        if y in carried:
            row['balance_from_lock'] = True
            row['rebuilt_st_carryover'] = M.shown(st_carry, 2)
            row['rebuilt_lt_carryover'] = M.shown(lt_carry, 2)
            st_carry, lt_carry = (max(0.0, float(carried[y][0])),
                                  max(0.0, float(carried[y][1])))
            if y in locked_deduction:
                used = max(0.0, float(locked_deduction[y]))
            else:
                used = max(0.0, min(US_ORDINARY_OFFSET,
                                    -combined - st_carry - lt_carry))
            if abs(used - offset) > 0.005:
                # What [carryover] claimed (claimed_offset) or the
                # assumption would have deducted.
                row['claimed_offset' if y in claimed
                    else 'assumed_offset'] = M.shown(offset, 2)
                row['ordinary_income_offset'] = M.shown(used, 2)
        row['st_carryover'] = M.shown(st_carry, 2)
        row['lt_carryover'] = M.shown(lt_carry, 2)
        if abs(float(rec.get('s1256') or 0.0)) > 0.005:
            # The §1256 net in NET ST / NET LT, and the parts: Form
            # 6781's 40% / 60% (US-FUT-03; backlog TJ-0466), or all
            # short-term where a lock closed before the split carried it
            # so (backlog TJ-0611).
            s = M.shown(float(rec['s1256']), 2)
            row['section_1256'] = s
            if rec.get('s1256_unsplit'):
                row['section_1256_unsplit'] = True
                row['section_1256_short_term'] = s
                row['section_1256_long_term'] = 0.0
            else:
                lt = M.shown(section_1256_split(s)[1], 2)
                row['section_1256_short_term'] = M.shown(s - lt, 2) + 0.0
                row['section_1256_long_term'] = lt + 0.0
        rows.append(row)
    return {'country': 'usa', 'rows': rows,
            'final_carryforward': M.shown(st_carry + lt_carry, 2),
            'final_st_carryover': M.shown(st_carry, 2),
            'final_lt_carryover': M.shown(lt_carry, 2)}


_money = fmt_money                  # shared report-layer formatter


# ------------------------------------------------------- filed-year locks

class LockUnreadable(ValueError):
    """A filed-year lock that could not be read or holds no usable
    figure."""


# The gain lines a return carries (close-year's form_lines keys).
# 10690/10694: the 2024 form's Period 1 lines (A2-0166).
_GAIN_LINES = {'canada': ('13200', '15300', '15301', '10690', '10694'),
               'usa': ('I_gain', 'II_gain')}

# A carry-forward's `opening_source` when the person gave the figure.
TYPED_OPENING = ("[estimate] other_losses", "--other-losses")

LOCK_SOURCE_TEXT = {
    'filed_totals': "the total filed with another tool: filed_totals",
    'return_row': "the RETURN row close-year recorded: return_row",
    'form_lines': "the filed gain lines: form_lines",
    'realized': "the lock's realized total",
}


def _record_closing_now(lock: Path, opening_source: str) -> Optional[float]:
    """The closing the record a lock's opening came from carries now, when it
    can be found and is that year's: `opening_source` is its label, a path
    relative to the lock's project (the folder above filed/) or absolute, then
    " (the YYYY close-year record)". None when it can't be read: the lock's
    word stands (TJ-1587)."""
    from taxjson.lib import filed_locks
    rec = filed_locks.record_of_label(lock, opening_source)
    if rec is None:
        return None
    _year, p = rec
    try:
        doc = filed_locks.load_lock_json(p)
        if int(doc.get('year')) != _year:
            return None
        v = float(doc['carryforwards']['net_capital_loss']['closing'])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return v if math.isfinite(v) else None


def _lock_answers(said: Any) -> Dict[int, float]:
    """A lock's `carry_back_stated` as {year: amount}; ValueError (for
    `lock_figure` to name the lock) when it is no table of years and amounts
    of 0 or more."""
    if not isinstance(said, dict):
        raise ValueError("net_capital_loss.carry_back_stated is no table")
    out = {int(k): _finite(v, 'net_capital_loss.carry_back_stated')
           for k, v in said.items()}
    if any(v < 0 for v in out.values()):
        raise ValueError("net_capital_loss.carry_back_stated holds a negative "
                         "amount")
    return out


def _lock_split(to: Any, key: str, year: int) -> Dict[int, float]:
    """A lock's carry-back of `year` by the year it went to, as {target:
    amount}; ValueError (for `lock_figure` to name the lock) when `key` is no
    table of amounts of 0 or more under the 3 years before it."""
    if not isinstance(to, dict):
        raise ValueError(f"net_capital_loss.{key} is no table")
    out = {int(k): _finite(v, f'net_capital_loss.{key}') for k, v in to.items()}
    if any(v < 0 or not year - 3 <= t < year for t, v in out.items()):
        raise ValueError(f"net_capital_loss.{key} holds a negative amount or a "
                         f"year that is not one of the 3 before {year}")
    return out


def _canada_lock_carry(path: Path, ncl: Dict[str, Any], year: int) -> Dict[str, Any]:
    """`lock_figure`'s part for a Canadian lock's net capital loss block: the
    balance it carried out, its T1A carry-back and the years that went to, what
    it opened with and applied, and the person's answers it rests on."""
    out: Dict[str, Any] = {
        'carried': _finite(ncl['closing'], 'net_capital_loss.closing'),
        # The T1A carry-back close-year took out of it (0 when it records
        # none: build_canada_ledger's locked_back).
        'carried_back': _finite(ncl.get('carried_back') or 0.0,
                                'net_capital_loss.carried_back')}
    # What it took in from the record before it. A figure from elsewhere
    # ([estimate] other_losses, the books) says nothing of what that record's
    # return carried back (TJ-1574).
    _os = str(ncl.get('opening_source') or '')
    if _os.startswith(TYPED_OPENING) and ncl.get('opening') is not None:
        # The person's own figure for the balance carried in: a fact about
        # the years before it (TJ-4885).
        out['opening_typed'] = _finite(ncl['opening'], 'net_capital_loss.opening')
    if 'close-year record)' in _os and ncl.get('opening') is not None:
        _op = _finite(ncl['opening'], 'net_capital_loss.opening')
        _now = _record_closing_now(path, _os)
        if _now is not None and M.cents_apart(_now, _op) > 1:
            # That record was closed again since (TJ-0430): the lock's opening
            # says nothing of what was carried back until this year is closed
            # again (TJ-1587).
            out['opening_stale'] = {'opening': _op, 'record_now': _now}
        else:
            out['opening'] = _op
    # The person's answers that lock's split rested on ([carryover]
    # carried_back of its project, `carry_back_stated`): a later year is not
    # asked again (TJ-4886). Those given by the year a carry-back went to are
    # in `carry_back_stated_to` too, and the lock's own carry-back by year in
    # `carried_back_to` (TJ-4882); a lock written before has neither.
    if ncl.get('carry_back_stated') is not None:
        out['stated'] = _lock_answers(ncl['carry_back_stated'])
    if ncl.get('carry_back_stated_to') is not None:
        said = ncl['carry_back_stated_to']
        if not isinstance(said, dict):
            raise ValueError("net_capital_loss.carry_back_stated_to is no table")
        out['stated_to'] = {int(k): _lock_split(v, 'carry_back_stated_to', int(k))
                            for k, v in said.items()}
    if ncl.get('carried_back_to') is not None:
        to = _lock_split(ncl['carried_back_to'], 'carried_back_to', year)
        if M.cents_apart(math.fsum(to.values()), out['carried_back']) > len(to):
            raise ValueError("net_capital_loss.carried_back_to does not add up to "
                             "carried_back")
        out['back_to'] = to
    if ncl.get('claims_met') is not None:
        # Who met how much of each [carryover] claimed amount under the years
        # before, by that close (`_WhoMet`; TJ-6557, TJ-6559).
        try:
            out['claims_met'] = _CB.claims_met_read(ncl['claims_met'], year)
        except ValueError as e:
            raise ValueError(f"net_capital_loss.{e}") from None
    if ncl.get('carried_back_split') is not None:
        out['back_split'] = str(ncl['carried_back_split'])
    # ...and the earlier losses it applied (locked_applied), if it says.
    if ncl.get('applied') is not None:
        out['applied'] = _finite(ncl['applied'], 'net_capital_loss.applied')
    # The years of the sales with an unknown cost its split was locked past
    # (close-year --force): a later ledger folds it as its re-close would be
    # (`_left_out_years`; backlog TJ-1487).
    inc = ncl.get('carry_back_incomplete')
    if isinstance(inc, dict) and isinstance(inc.get('years'), list):
        out['incomplete'] = sorted({v for v in inc['years']
                                    if isinstance(v, int) and not isinstance(v, bool)})
        by = inc.get('claims')
        out['incomplete_claims'] = {int(c): sorted({v for v in ys if isinstance(v, int)
                                                    and not isinstance(v, bool)})
                                    for c, ys in (by.items() if isinstance(by, dict) else ())
                                    if str(c).isdigit() and isinstance(ys, list)}
    return out


def _recorded_answers(lock_info: Dict[int, Dict[str, Any]], project_year: Optional[int],
                      stated: Any = ()) -> Dict[int, Tuple[float, int]]:
    """{year: (the answer a close before the project year recorded for it,
    that lock's year)}, the latest lock's word standing (`lock_figure`'s
    `stated`; `_canada_ledger`'s `lock_stated`; backlog TJ-4886). The project
    year's own lock too, but for the years the project says itself (`stated`): it
    reads the same after its close as before (TJ-6557)."""
    out: Dict[int, Tuple[float, int]] = {}
    for y, info in sorted(lock_info.items()):
        if project_year is None or y > project_year or info.get('carried') is None:
            continue
        out.update({k: (float(v), y) for k, v in (info.get('stated') or {}).items()
                    if k < y and not (y == project_year and k in stated)})
    return out


def _recorded_splits(lock_info: Dict[int, Dict[str, Any]], project_year: Optional[int],
                     stated: Any = ()) -> Tuple[Dict[int, Tuple[Dict[int, float], int]],
                                Dict[int, Dict[int, float]]]:
    """({year: (the split by target year a close before the project year
    recorded as the person's answer for it, that lock's year)}, {locked year:
    its own carry-back by target year}): `lock_figure`'s `stated_to` and
    `back_to`, for `_canada_ledger`'s `lock_to` (backlog TJ-4882). `stated`:
    `_recorded_answers`'s."""
    said: Dict[int, Tuple[Dict[int, float], int]] = {}
    own: Dict[int, Dict[int, float]] = {}
    for y, info in sorted(lock_info.items()):
        if project_year is None or y > project_year or info.get('carried') is None:
            continue
        said.update({k: (dict(v), y) for k, v in (info.get('stated_to') or {}).items()
                     if k < y and not (y == project_year and k in stated)})
        if info.get('back_to') is not None and y < project_year:
            own[y] = dict(info['back_to'])
    return said, own


def lock_figure(path: Path, country: str) -> Dict[str, Any]:
    """What a close-year lock says was FILED for its year: {figure,
    source, st, lt, dispositions}. The figure is, by preference, the
    gain the return reported with another tool (filed_totals.gain;
    Canada — it has no term split), else (Canada) the RETURN row
    close-year recorded (return_row.realized), else the sum of the
    return's gain lines (form_lines: Schedule 3 13200/15300/15301 and
    2024's Period 1 10690/10694, Form 8949 Part I/II
    — per-row rounded, what the return carries; audit A2-1132), else
    the lock's realized total. A lock that fails the one check every
    reader of a lock applies (filed_locks.read_lock: unreadable,
    damaged — its carryforwards block too — or closed under the other
    country's law), whose filed dispositions hold another year's rows
    (backlog TJ-0347), or whose numbers are missing or not finite (NaN,
    Infinity), raises LockUnreadable naming the lock and the fix — it
    never silently matches (A2-0336, A2-1131; 2026-10-25 audit
    year-end#1, robustness#1)."""
    from taxjson.lib import filed_locks
    try:
        doc = filed_locks.read_lock(Path(path), {"country": country},
                                      prior=True, carried=True)
    except filed_locks.LockProblem as e:
        raise LockUnreadable(str(e)) from None
    try:
        totals = doc.get('totals')
        if not isinstance(totals, dict):
            raise ValueError("no totals table")
        realized = _finite(totals['realized'], 'totals.realized')
        lines = _form_lines(doc)
        ft = doc.get('filed_totals')
        ft_gain = (_finite(ft['gain'], 'filed_totals.gain')
                   if isinstance(ft, dict) and ft.get('gain') is not None
                   else None)
        out: Dict[str, Any] = {
            # The year the lock records (read_lock held it to the
            # file's name): a YEAR=PATH binding is checked against it
            # (backlog TJ-0904).
            'year': (int(doc['year']) if isinstance(doc.get('year'), int)
                     and not isinstance(doc.get('year'), bool)
                     else filed_locks.file_year(Path(path))),
            'dispositions': int(totals.get('dispositions') or 0),
            'realized': realized, 'filed_totals_gain': ft_gain,
            # Taken before its year ended (close-year --force): a
            # snapshot, not the record of a filed return.
            'partial': bool(filed_locks.partial_year_note(
                doc, doc.get('year')))}
        if country == 'usa':
            st, lt, source = us_lock_gains(doc)
            out.update(figure=st + lt, st=st, lt=lt, source=source)
            if source == 'form_lines':
                # The §1256 net in st / lt (TJ-0466, TJ-0611), and
                # whether the lock carried it all short-term.
                s, unsplit = us_lock_1256(doc)
                if abs(s) > 0.005:
                    out['section_1256'] = s
                    if unsplit:
                        out['section_1256_unsplit'] = True
        else:
            # The RETURN row close-year recorded (`tjs sum`'s, all
            # the taxable accounts' Schedule 3 rows together): what
            # close-year and `tjs years` show (TJ-0192, TJ-0208).
            # check-filed does not recompute it, but read_lock refuses
            # one that is not a finite number (lock_shape_problem,
            # backlog TJ-0274); the type check stays for a hand-built
            # document.
            rr = (doc.get('return_row') or {}).get('realized') \
                if isinstance(doc.get('return_row'), dict) else None
            rr_gain = (float(rr) if isinstance(rr, (int, float))
                       and not isinstance(rr, bool)
                       and math.isfinite(float(rr)) else None)
            if ft_gain is not None:
                fig, source = ft_gain, 'filed_totals'
            elif rr_gain is not None:
                fig, source = rr_gain, 'return_row'
            elif lines is not None:
                fig = sum(lines.get(k, 0.0) for k in _GAIN_LINES['canada'])
                source = 'form_lines'
            else:
                fig, source = realized, 'realized'
            out.update(figure=fig, st=0.0, lt=0.0, source=source)
            # The year's slip capital gains (T5 box 18) close-year
            # recorded beside the RETURN row: part of the year's net,
            # the carry-back room it offers (backlog TJ-0898).
            if doc.get('slip_gains') is not None:
                out['slip_gains'] = _finite(doc['slip_gains'], 'slip_gains')
        # The balance close-year recorded as carried into the next year
        # (lib/carryforward.record_block; tax-logic CA-CARRY-04 /
        # US-CARRY-04). None for a lock written before it did.
        cf = doc.get('carryforwards')
        if isinstance(cf, dict):
            if country == 'usa' and isinstance(cf.get('capital_loss'),
                                               dict):
                c = cf['capital_loss']
                out['carried'] = (_finite(c['st_closing'], 'st_closing'),
                                  _finite(c['lt_closing'], 'lt_closing'))
                # The deduction it counted as used (None for a lock
                # written before it recorded one; backlog TJ-0464).
                if c.get('deduction_used') is not None:
                    out['deduction'] = _finite(c['deduction_used'],
                                               'deduction_used')
            elif country != 'usa' and isinstance(
                    cf.get('net_capital_loss'), dict):
                out.update(_canada_lock_carry(Path(path), cf['net_capital_loss'],
                                              out['year']))
    except (KeyError, TypeError, ValueError) as e:
        raise LockUnreadable(
            f"{path}: no usable filed figure ({type(e).__name__}: {e}) — "
            f"{filed_locks.LOCK_FIX}") from None
    return out

# S028-03: what NET GAIN(LOSS) leaves out. A net capital loss nets
# every taxable capital gain of the year (ITA 111(8) "net capital
# loss"), including slip gains and the s.39(1.1) FX gain.
SCOPE_NOTE = {
    'canada': ("NET GAIN(LOSS) counts the dispositions in these books "
               "(plus the T5 box 18 dividends [[capital_gains_dividends]] "
               "names, when `tjs carryover` passes them). Other "
               "capital gains reported on slips (T3 box 21, T5 "
               "box 18 -> lines 17400/17600) and the ITA s.39(1.1) FX "
               "gain or loss on foreign cash (line 15300, `tjs "
               "fx-cash`) are NOT included; in a loss year they change "
               "the net capital loss, so the carryforward and the "
               "carryback caps shown are off by that amount."),
    'usa': ("Net ST/LT count the dispositions in these books only. "
            "Capital gain distributions (1099-DIV box 2a -> Schedule D "
            "line 13) are NOT included; in a loss year they change the "
            "carryover shown."),
}


def _authority(country: str) -> str:
    """Whose carryover balance the filed return feeds (re-audit A2-1246
    / A2-1293: a US ledger named CRA's)."""
    return ("the IRS Schedule D carryover" if country == 'usa'
            else "CRA's loss balance")


# Essentials first (docs/output-style.md): with --brief (what `tjs
# carryover` passes unless --details) a message is its headline and the
# ledger is render_brief; the standalone tool prints everything.
_DETAILS = True


def _dl(lines: List[str]) -> List[str]:
    """A message's detail lines: with --details only."""
    return list(lines) if _DETAILS else []


def _no_rows(ledger: Dict[str, Any]) -> str:
    """The ledger's line when no year has a disposition with a known
    cost: one whose unknown-cost sales were all excluded is not "no
    dispositions" (backlog TJ-0323)."""
    n = len(ledger.get('excluded_unknown_cost') or [])
    if n:
        return (f"No disposition with a known cost: {n} with an unknown "
                f"cost excluded (no purchase in your files).")
    return "No dispositions found."


def _waiting(ledger: Dict[str, Any]) -> List[Tuple[str, Any]]:
    """`claims_waiting`, less the claims the open question is about: whether they
    are beyond the losses there are is what it asks (TJ-6557)."""
    asked = _CB.asked_claims(ledger)
    return [(c, a) for c, a in (ledger.get('claims_waiting') or {}).items()
            if c not in asked]


def _final_line(ledger: Dict[str, Any], final_year: int) -> str:
    """Canada: the balance carried out of the final year, or that the ledger
    can't tell it, when it differs with what a rebuilt year's return carried
    back (`_canada_ledger`; backlog TJ-1574) or with the claimed years an
    earlier carry-back went to (TJ-4882). Two equal amounts are one amount: the
    question is then the year's carry-back alone (`_cant_tell_lines`; backlog
    TJ-4884)."""
    ct = _CB.cant_tell(ledger)
    amount = _money(ledger['final_carryforward'])
    if ct and abs(ct['if_all']['carryforward'] - ct['if_none']['carryforward']) > 0.005:
        every, none = _CB.readings_when(ct)
        amount = (f"can't tell ({_money(ct['if_all']['carryforward'])} if "
                  f"{every}, {_money(ct['if_none']['carryforward'])} if {none}"
                  + _third(ct, 'carryforward') + ")")
    split = None if ct else _CB.split_cant_tell(ledger)
    ends = [r['carryforward'] for r in split['readings']] if split else [0.0]
    if max(ends) - min(ends) > 0.005:
        amount = "can't tell (" + ", ".join(
            f"{_money(r['carryforward'])} if {_CB.reading_when(split, r)}"
            for r in split['readings']) + ")"
    return f"Net-capital-loss carryforward after {final_year}: {amount}"


def _third(ct: Dict[str, Any], key: str) -> str:
    """The figure `key` of a question's third reading, a loss from before the
    books (TJ-6557); "" where that is one of its two, or none."""
    fig = (ct.get('before_books') or {}).get('figures')
    return (f", {_money(fig[key])} if a loss from before these books met the claims"
            if fig else "")


def _cant_tell_lines(ledger: Dict[str, Any], final_year: int) -> List[str]:
    """Canada: the final year's carry-back, when the ledger can't tell it, or
    the years it goes to."""
    ct = _CB.cant_tell(ledger)
    split = None if ct else _CB.split_cant_tell(ledger)
    if split:
        return [f"T1A carry-back of {final_year}'s loss: can't tell (" + ", ".join(
            _money(r['carried_back']) + _CB.went_to(r.get('carried_back_to'))
            + f" if {_CB.reading_when(split, r)}" for r in split['readings']) + ")"]
    if not ct:
        return []
    every, none = _CB.readings_when(ct)
    return [f"T1A carry-back of {final_year}'s loss: can't tell "
            f"({_money(ct['if_all']['carried_back'])} if "
            f"{every}, {_money(ct['if_none']['carried_back'])} if {none}"
            + _third(ct, 'carried_back') + ")"]


def _stated_lines(rows: Any, year: Any = None) -> List[str]:
    """Canada: a carry-back that is the person's figure, said to be, and one
    whose years are (a by-target entry; TJ-4882). (A balance the person gave
    settles none: `_Readings`; backlog TJ-4886.) `year`: the project's."""
    out: List[str] = []
    for r in rows:
        how, lock = r.get('carried_back_to_said'), r.get('carried_back_to_in_lock')
        to = _CB.split_text(r.get('carried_back_to')) if how and lock != r['year'] else ""
        lock = r.get('carried_back_stated_in_lock') or lock
        where = (f"[carryover] carried_back, as {lock}'s close-year lock recorded it"
                 if lock else "[carryover] carried_back")
        if r.get('carried_back_stated') is not None:
            out.append(f"{r['year']}: carried back {_money(r['carried_back_stated'])}"
                       + (f" (to {to})" if to else "")
                       + f", your figure ({where})"
                       + (", not these books'" if r['year'] != year else ""))
        elif to:
            out.append(f"{r['year']}: its carry-back went to {to}, your figures "
                       f"({where})")
    return out


def _proposed_split(r: Dict[str, Any]) -> str:
    """A row's carry-back by year, when it is the ledger's proposal with
    another split open (`carried_back_split`); "" otherwise."""
    return (_CB.split_text(r.get('carried_back_to'))
            if r.get('carried_back_split') and not r.get('after_project_year') else "")


def _before_books_lines(ledger: Dict[str, Any]) -> List[str]:
    """Canada: what the person's entries say a balance they gave holds from
    before the books."""
    return [f"Your [carryover] carried_back entries leave {_money(h['leaves'])} "
            f"carried into {h['into']}; the {_money(h['carried_in'])} you carried "
            f"in holds {_money(h['before_books'])} from before these books"
            for h in ledger.get('carried_in_before_books') or []] + [
        f"{c}: {_money(a)} of its [carryover] claimed was met by a loss these books "
        f"don't hold, carried forward to it or back"
        for c, a in (ledger.get('claims_met_elsewhere') or {}).items()
        if int(c) != ledger.get('project_year')]


def render_brief(ledger: Dict[str, Any], cur: str,
                 first_tx_year: Optional[int]) -> str:
    """The default view: a legend, the table, the balance, then one
    `! ` line per thing to act on and the pointer to --details (the
    NOTES `render` prints)."""
    from taxjson.lib import out as _out
    country = ledger['country']
    rule = 'wash-sale' if country == 'usa' else 'superficial-loss'
    lines = [f"CAPITAL-LOSS CARRYOVER LEDGER — {country}, {cur}"]
    rows = ledger['rows']
    if not rows:
        lines.append(_no_rows(ledger))
        return "\n".join(lines)
    if country == 'canada':
        lines.append(f"100% amounts after the {rule} rule; CARRYFWD "
                     f"BAL: the net capital loss left.")
        header = ("YEAR", "NET GAIN(LOSS)", "APPLIED", "CARRYFWD BAL")
        table = [(str(r['year']), _money(r['net_gain']),
                  _money(r['claimed_applied']),
                  _money(r['carryforward_balance'])) for r in rows]
        aligns = ["<", ">", ">", ">"]
    else:
        lines.append(f"100% amounts, after the {rule} rule; 3K OFFSET: "
                     f"used against ordinary income.")
        header = ("YEAR", "NET ST", "NET LT", "3K OFFSET",
                  "ST CARRY", "LT CARRY")
        table = [(str(r['year']), _money(r['net_st']), _money(r['net_lt']),
                  _money(r['ordinary_income_offset']),
                  _money(r['st_carryover']), _money(r['lt_carryover']))
                 for r in rows]
        aligns = ["<", ">", ">", ">", ">", ">"]
    lines.extend(_out.fit_table(header, table, aligns=aligns))
    lines.append("")
    _final_year = ledger.get('final_year', rows[-1]['year'])
    if country == 'canada':
        lines.append(_final_line(ledger, _final_year))
        lines.extend(_cant_tell_lines(ledger, _final_year) + _stated_lines(rows, ledger.get('project_year'))
                     + _before_books_lines(ledger))
    else:
        _st = ledger['final_st_carryover']
        _lt = ledger['final_lt_carryover']
        lines.append(f"Carryover after {_final_year}: "
                     f"{_money(M.shown(_st + _lt, 2))} (ST {_money(_st)} + "
                     f"LT {_money(_lt)})")
    acts: List[str] = []
    cmd = "tjs carryover --details"
    if country == 'canada':
        if _CB.cant_tell(ledger) or _CB.split_cant_tell(ledger):
            acts.append(_CB.cant_tell_act(ledger))
        else:
            acts += [f"{r['year']}: T1A carry-back by year, oldest first: "
                     f"{_proposed_split(r)} (a proposal)"
                     for r in rows if r['year'] == _final_year and _proposed_split(r)]
        _gap = _CB.opening_gap(ledger)
        acts += [_CB.opening_gap_act(_gap)] if _gap else []
        acts += [f"{_y}: {_g}" for _y, _g in _CB.grown_acts(ledger)]
        acts += _CB.whole_act(ledger) + _CB.empty_act(ledger) + _CB.earlier_kept_act(ledger)
        for _h in _CB.not_in_nets(ledger):
            _gain = _h.get('gain_not_in_nets') is not None
            acts.append(
                f"{_h['into']}: carried in {_money(_h['carried_in'])}, "
                + _money(_h['gain_not_in_nets'] if _gain else _h['loss_not_in_nets'])
                + (" under" if _gain else " over")
                + (f" what the answers in {_h['answered_in_lock']}'s lock leave on "
                   f"these nets" if _h.get('answered_in_lock') else
                   " what your carried_back entries leave on these nets"))
        for r in rows:
            if r['available_to_apply'] > 0.005:
                acts.append(f"{r['year']}: apply up to "
                            f"{_money(r['available_to_apply'])} of the "
                            f"carryforward")
            for cb in r['carryback_candidates']:
                acts.append(f"{r['year']}: {_money(cb['amount'])} can be "
                            f"carried back to {cb['year']} (T1A)")
        for _y, _amt in _waiting(ledger):
            acts.append(f"{_money(_amt)} claimed for {_y} beyond the losses "
                        f"this history supports; a loss by {int(_y) + 3} can "
                        f"still meet it")
        if ledger.get('claims_beyond') and not _CB.asked_claims(ledger):
            acts.append(f"{_money(ledger['claims_beyond'])} claimed "
                        f"beyond the losses this history supports")
        for _y, _amt in (ledger.get('expired_claims') or {}).items():
            acts.append(f"{_money(_amt)} claimed for {_y} met no loss "
                        f"in these books")
        for _y, _c in (ledger.get('claims_over_gain') or {}).items():
            acts.append(f"{_y}: claimed {_money(_c['claimed'])}, "
                        f"{_money(_c['excess'])} above its net gain")
        for r in rows:
            _ob = r.get('applied_over_balance')
            if _ob:
                acts.append(f"{r['year']}: its lock applied "
                            f"{_money(_ob['applied'])}, more than the "
                            f"{_money(_ob['carried_in'])} carried in")
            if _ob:
                pass
            elif (r.get('balance_from_lock')
                  and abs(r['rebuilt_balance']
                          - r['carryforward_balance']) > 0.005):
                acts.append(f"{r['year']}: its lock carried out "
                            f"{_money(r['carryforward_balance'])}; these "
                            f"books, {_money(r['rebuilt_balance'])}")
    if ledger.get('claimed_ignored'):
        acts.append(f"{len(ledger['claimed_ignored'])} claimed line(s) "
                    f"unreadable, not applied")
    for r in rows:
        if r.get('section_1256_unsplit'):
            acts.append(f"{r['year']}: its lock carries "
                        f"{_money(r['section_1256'])} of §1256 P/L all "
                        f"short-term (closed before the 60/40 split)")
    for r in rows:
        if r.get('claimed_offset') is not None:
            acts.append(f"{r['year']}: claimed "
                        f"{_money(r['claimed_offset'])}, its lock "
                        f"deducted {_money(r['ordinary_income_offset'])}")
    after = [r['year'] for r in rows if r.get('after_project_year')]
    if after:
        acts.append(f"Rows after {ledger.get('project_year')} are partial "
                    f"(that year's project has the ledger)")
    prior = [r['year'] for r in rows if r.get('prior_year')]
    if prior:
        acts.append(f"Rows before {ledger.get('project_year')} are "
                    f"rebuilt, maybe partial: check the filed return")
    if (first_tx_year is not None and rows
            and rows[0]['year'] <= first_tx_year
            and not any(r.get('balance_from_lock')
                        and r['year'] >= first_tx_year - 1
                        for r in rows)):
        acts.append(f"History starts in {first_tx_year}: earlier losses "
                    f"are not in the balance")
    if ledger.get('filing_positions'):
        acts.append(f"{len(ledger['filing_positions'])} loss(es) claimed "
                    f"against the {rule} rule (ALLOWLOSS) counted")
    shown = acts[:4]
    lines.append("")
    for a in shown:
        lines.append(_out.act(a, cmd))
    if len(acts) > len(shown):
        lines.append(_out.act(f"{len(acts) - len(shown)} more", cmd))
    lines.append(("Not in the nets: slip capital gains, FX on cash"
                  if country == 'canada' else
                  "Not in the nets: 1099-DIV capital gain distributions")
                 + f" — {cmd}")
    return "\n".join(lines)


def render(ledger: Dict[str, Any], cur: str, first_tx_year: Optional[int],
           claimed_used: bool, in_project: bool = False) -> str:
    """The console ledger in the house style (docs/output-style.md): a
    table fitted to the width, each year's carry notes listed under it,
    then the notes. `--json` is the machine form. `in_project`: run by
    `tjs carryover`, whose claims are taxjson.toml's [carryover]
    claimed — it rejects --claimed FILE (backlog TJ-0145)."""
    from taxjson.lib import out as _out
    lines: List[str] = []
    _claims = ("[carryover] claimed" if in_project else "--claimed")
    # `Warning: ` shown to a person, `warning: ` captured (lib/out.label).
    _W = _out.label("warning", stream=sys.stdout)

    def para(text: str, indent: str = "", hang: Optional[str] = None):
        lines.extend(_out.wrap(text, None, indent,
                               indent if hang is None else hang))

    def item(text: str, indent: str = ""):
        para(text, indent + "- ", indent + "  ")

    country = ledger['country']
    lines.append(f"CAPITAL-LOSS CARRYOVER LEDGER — {country}, {cur}")
    para(f"Amounts are 100% gains and losses, allowed (post-"
         f"{'wash-sale' if country == 'usa' else 'superficial-loss'}).")
    lines.append("")
    rows = ledger['rows']
    if not rows:
        lines.append(_no_rows(ledger))
        return "\n".join(lines)
    year_notes: List[str] = []
    if country == 'canada':
        header = ("YEAR", "NET GAIN(LOSS)", "APPLIED", "CARRYFWD BAL")
        table = []
        for r in rows:
            notes = []
            if r['available_to_apply'] > 0.005:
                notes.append(f"carryforward available: apply up to "
                             f"{_money(r['available_to_apply'])}")
            for cb in r['carryback_candidates']:
                notes.append(f"{_money(cb['amount'])} can be carried back "
                             f"to {cb['year']} via T1A")
            if notes:
                year_notes.append(f"{r['year']}: " + "; ".join(notes))
            table.append((str(r['year']), _money(r['net_gain']),
                          _money(r['claimed_applied']),
                          _money(r['carryforward_balance'])))
        aligns = ["<", ">", ">", ">"]
    else:
        header = ("YEAR", "NET ST", "NET LT", "3K OFFSET",
                  "ST CARRY", "LT CARRY")
        table = [(str(r['year']), _money(r['net_st']), _money(r['net_lt']),
                  _money(r['ordinary_income_offset']),
                  _money(r['st_carryover']), _money(r['lt_carryover']))
                 for r in rows]
        aligns = ["<", ">", ">", ">", ">", ">"]
    lines.extend(_out.fit_table(header, table, aligns=aligns))
    for n in year_notes:
        item(n)
    lines.append("")
    _render_balance(ledger, rows, country, para, in_project, _W, _claims)
    _render_notes(lines, country, item, _claims, claimed_used, in_project, ledger, rows, _W)
    _render_row_notes(rows, item, _W, ledger, country, _claims, first_tx_year)
    return "\n".join(lines)


def _render_balance(ledger: Dict[str, Any], rows: Any, country: Any, para: Any, in_project: bool,
                    _W: str, _claims: str) -> None:
    """carryover: the balance carried out of the final year, and in Canada
    the warnings on claims the history does not support."""
    _final_year = ledger.get('final_year', rows[-1]['year'])
    if country == 'canada':
        para(_final_line(ledger, _final_year))
        for _line in _cant_tell_lines(ledger, _final_year):
            para(_line)
        _check = ("taxjson.toml's [carryover] claimed." if in_project
                  else "the claimed file.")
        for _y, _amt in _waiting(ledger):
            para(f"{_W}{_money(_amt)} of {_claims} amounts under {_y} exceed "
                 f"the losses this history supports. A loss of a year up to "
                 f"{int(_y) + 3} can still carry back to {_y} (T1A); if none "
                 f"will, check {_check}", "", "  ")
        if ledger.get('claims_beyond') and not _CB.asked_claims(ledger):
            para(f"{_W}{_money(ledger['claims_beyond'])} "
                 f"of {_claims} amounts exceed the losses this "
                 f"history supports — check {_check}", "", "  ")
        for _y, _amt in (ledger.get('expired_claims') or {}).items():
            para(f"{_W}{_money(_amt)} claimed for {_y} "
                 f"was never met by a loss of {_y} or earlier "
                 f"in these books, and a later loss can reach "
                 f"back only 3 years (ITA 111(1)(b)) — it came "
                 f"from losses before this history, so it does "
                 f"not reduce the carryforward shown.", "", "  ")
        for _line in (_stated_lines(rows, ledger.get('project_year'))
                      + _before_books_lines(ledger)):
            para(f"- {_line}.", "", "  ")
        for _line in ([_CB.not_in_nets_text(_h) for _h in _CB.not_in_nets(ledger)]
                      + _CB.grown_texts(ledger) + [
                          t for t in (_CB.opening_gap_text(ledger),) if t]):
            para(f"{_W}{_line}.", "", "  ")
        for _line in filter(None, (_CB.whole_text(ledger), _CB.empty_text(ledger),
                                   _CB.earlier_kept_text(ledger))):
            para(f"- {_line}.", "", "  ")
        if _CB.cant_tell(ledger) or _CB.split_cant_tell(ledger):
            para(f"{_W}{_CB.cant_tell_text(ledger)}. The rows above are "
                 f"working, not an answer. "
                 + _CB.ways_text(ledger),
                 "", "  ")
        for _y, _c in (ledger.get('claims_over_gain') or {}).items():
            para(f"{_W}{_claims} for {_y} is {_money(_c['claimed'])}, "
                 f"{_money(_c['excess'])} more than {_y}'s net gain "
                 f"{_money(_c['net_gain'])}: a net capital loss applied "
                 f"in a year is at most its taxable capital gains (ITA "
                 f"s.111(1.1)). The ledger applies the claim as recorded, "
                 f"so its balance is up to {_money(_c['excess'])} below "
                 f"`tjs estimate`'s, which applies no more than the "
                 f"gain. If {_y}'s return had other capital gains (slips, "
                 f"the FX gain on cash: not in the nets), the claim "
                 f"stands; else correct it.", "", "  ")
        for r in rows:
            _ob = r.get('applied_over_balance')
            if _ob:
                para(f"{_W}{r['year']}'s close-year lock applied "
                     f"{_money(_ob['applied'])} of earlier net capital "
                     f"losses, more than the {_money(_ob['carried_in'])} "
                     f"the record before it carries in: that year was "
                     f"closed again since (an amendment). No more than "
                     f"the balance carried in can be applied (ITA "
                     f"s.111(1)(b)): {r['year']}'s return needs a T1-ADJ "
                     f"too, and its lock closed again (`tjs "
                     f"check-filed` in its project names it).", "", "  ")
    else:
        para(f"Carryover after {_final_year}: "
             f"ST {_money(ledger['final_st_carryover'])} + "
             f"LT {_money(ledger['final_lt_carryover'])}")


def _render_notes(lines: List[str], country: Any, item: Any, _claims: str, claimed_used: bool,
                  in_project: bool, ledger: Dict[str, Any], rows: Any, _W: str) -> None:
    """carryover: the NOTES heading and its notes on the ledger, the
    country's rules, filing positions, the scope and unread claims."""
    lines.append("")
    lines.append("NOTES")
    if country == 'usa':
        item("Amounts are 100% capital gains/losses, carried short- and "
             "long-term (Schedule D Capital Loss Carryover Worksheet).")
    else:
        item("Amounts are 100% capital gains/losses. Apply the 50% "
             "inclusion rate on Schedule 3 / T1A: CRA's 'net capital "
             "loss' balance is that figure.")
    item("The ledger is what the transaction history supports"
         + (f" plus your {_claims} records." if claimed_used else
            "; what you claimed on filed returns may differ: "
            + ("record it in taxjson.toml, [carryover] then `claimed = "
               "{ YEAR = AMOUNT }`." if in_project else
               "--claimed FILE (`YEAR AMOUNT` lines).")))
    if country == 'canada':
        item("Carryback candidates are advisory: capped at each earlier "
             "year's remaining net gain, 3 years back (ITA 111(1)(b)).")
        # The project year's net is the RETURN row (TJ-0208).
        for r in ledger['rows']:
            if (r.get('net_source') == 'return_row'
                    and abs(r['net_gain'] - r.get('slip_gains', 0.0)
                            - r['engine_net_gain']) >= 0.005):
                item(f"{r['year']}'s NET GAIN(LOSS) has the RETURN row "
                     f"of `tjs sum` (each Schedule 3 row's cents, as "
                     f"filed); the books' unrounded total is "
                     f"{_money(r['engine_net_gain'])}.")
            elif r.get('net_source') == 'filed_return':
                item(f"{r['year']}'s NET GAIN(LOSS) has the return filed with "
                     f"another tool; the books' total is "
                     f"{_money(r['engine_net_gain'])}.")
        _own = ledger.get('final_year', rows[-1]['year'])
        for r in ledger['rows']:
            if _proposed_split(r):
                # (TJ-4882)
                item(f"{r['year']}: its carry-back is split between the "
                     f"{_claims} years in reach oldest first ({_proposed_split(r)})"
                     + (", the ledger's proposal for its T1A, which `tjs "
                        "close-year` records. If the T1A names other years, say so, under "
                        "[carryover], with its years and amounts in "
                        f"{_CB.answer_line({str(r['year']): r['carried_back_to']})}."
                        if r['year'] == _own else
                        ": a T1A names the years, and nothing on record keeps "
                        "them." + ("" if _CB.cant_tell_text(ledger) else
                                   f" Nothing of {_own} rests on which.")))
    else:
        item("The $3,000 ordinary-income offset is assumed used whenever "
             f"available; a {_claims} "
             + ("entry" if in_project else "line")
             + " overrides a year (0 is valid).")
        for r in rows:
            if r.get('section_1256') is None:
                continue
            if r.get('section_1256_unsplit'):
                # A lock closed before the split (backlog TJ-0611).
                item(f"{_W}{r['year']}'s close-year lock was closed "
                     f"before taxjson split §1256 P/L as Form 6781 does: "
                     f"its carryover, and its row here, count its "
                     f"{_money(r['section_1256'])} of §1256 P/L as "
                     f"short-term, where Form 6781 makes 60% of it "
                     f"({_money(section_1256_split(r['section_1256'])[1])}"
                     f") long-term. Close {r['year']} again with --force "
                     f"in its project.")
                continue
            item(f"{r['year']}: NET ST and NET LT take its "
                 f"{_money(r['section_1256'])} of §1256 P/L (futures, "
                 f"futures options, broad-based index options) as Form "
                 f"6781 splits it, whatever the holding period: "
                 f"{_money(r['section_1256_short_term'])} short-term "
                 f"(40%), {_money(r['section_1256_long_term'])} long-term "
                 f"(60%). Not modelled: a contract still open at Dec 31 "
                 f"is not marked to market, and a net §1256 loss is not "
                 f"carried back (§1212(c)) — docs/limits.md.")
    if ledger.get('filing_positions'):
        _fps = ledger['filing_positions']
        item(f"Includes {len(_fps)} filing position(s) taken against the "
             + ("wash-sale rule (§1091)" if country == 'usa'
                else "superficial-loss rule (s.54)")
             + " (.tt ALLOWLOSS): "
             + "; ".join(f"{fp['date'][:4]} {fp['symbol']} loss "
                         f"{_money(fp['loss'])} claimed, the rule would "
                         f"{'disallow' if country == 'usa' else 'deny'} "
                         f"{_money(fp['would_disallow'])} ({fp['where']})"
                         for fp in _fps)
             + ". The nets above count each loss as allowed; delete the "
               "line to apply the rule.")
    if ledger.get('scope_note'):
        # (the --json note keeps its "->"; a wrapped line must not
        # start with one)
        item(ledger['scope_note'].replace(" -> ", " to "))
    if ledger.get('claimed_ignored'):
        item(f"{_W}{len(ledger['claimed_ignored'])} "
             f"claimed line(s) could not be read and are NOT "
             f"applied, so the carryforward shown is overstated "
             f"by them: "
             + "; ".join(ledger['claimed_ignored'][:3])
             + (" ..." if len(ledger['claimed_ignored']) > 3
                else ""))


def _render_row_notes(rows: Any, item: Any, _W: str, ledger: Dict[str, Any], country: Any,
                      _claims: str, first_tx_year: Optional[int]) -> None:
    """carryover: the notes on particular rows: partial years, filed
    figures and balances from locks, slip gains, prior years, and
    where the history starts."""
    after = [r['year'] for r in rows if r.get('after_project_year')]
    if after:
        # A US individual has no carry-back (no T1A): its ledger's
        # note says only where the carryover stops (backlog TJ-0473).
        item(f"{_W}the rows after {ledger.get('project_year')}"
             f" ({', '.join(str(y) for y in after)}) are partial —"
             f" only the trades of that year this project's inputs"
             f" happen to hold. "
             + ("They offer no T1A carry-back and the carryforward"
                if country == 'canada' else "The carryover")
             + f" above stops at "
             f"{ledger.get('project_year')}; that year's own "
             f"project computes its ledger.")
    seeded = [r for r in rows if r.get('from_lock')]
    if seeded:
        item("; ".join(
            f"{r['year']} is the filed figure from {r['filed_lock']} "
            f"({LOCK_SOURCE_TEXT.get(r['filed_source'], r['filed_source'])})"
            for r in seeded)
            + " — not rebuilt from this project's books.")
    from_lock = [r for r in rows if r.get('balance_from_lock')]
    if from_lock:
        item("; ".join(
            f"the balance carried out of {r['year']} is the one its "
            f"close-year lock recorded"
            + (f" (these books rebuild "
               f"{_money(r['rebuilt_balance'])})"
               if country == 'canada'
               and abs(r['rebuilt_balance'] - r['carryforward_balance'])
               > 0.005 else "")
            + (f", its 3K OFFSET the deduction the lock counted as used "
               f"({_claims} says {_money(r['claimed_offset'])}: close "
               f"{r['year']} again with --force in its project, or fix "
               f"the entry)"
               if r.get('claimed_offset') is not None else
               ", its 3K OFFSET the deduction the lock counted as used"
               if r.get('assumed_offset') is not None else "")
            for r in from_lock)
            + " — the lock is the record of the filed return.")
    slips = [r for r in rows if r.get('slip_gains')]
    if slips:
        item("Includes the capital-gains dividends named in "
             "[[capital_gains_dividends]] (T5 box 18): "
             + ", ".join(f"{r['year']} {_money(r['slip_gains'])}"
                         for r in slips) + ".")
    prior = [r['year'] for r in rows if r.get('prior_year')]
    if prior:
        py = ledger.get('project_year')
        item(f"{_W}the rows before {py} "
             f"({', '.join(str(y) for y in prior)}) are rebuilt "
             f"from this project's books — opening *_start.tt "
             f"lots plus whatever prior-year exports are in "
             f"inputs/ — and may be partial (a missing export "
             f"shows a smaller gain, or a loss that never "
             f"happened). Verify each against the filed return "
             f"({'Schedule D' if country == 'usa' else 'Schedule 3'}"
             f") before trusting a "
             f"carryforward or carryback from it.")
    if (first_tx_year is not None and rows
            and rows[0]['year'] <= first_tx_year
            and not any(r.get('balance_from_lock')
                        and r['year'] >= first_tx_year - 1
                        for r in rows)):
        item(f"{_W}this history starts in {first_tx_year} — "
             f"if you traded before then, earlier gains/losses (and "
             f"any pre-{first_tx_year} carryforward) are NOT "
             f"reflected. Reconcile the opening balance against "
             + ("your prior Schedule D (its Capital Loss "
                "Carryover Worksheet)." if country == 'usa' else
                "your CRA records (Notice of Assessment / My "
                "Account).")
             )


@guard_main("taxjson-carryover", value_errors=True)
def main(argv: Optional[List[str]] = None, *, said: Optional[Said] = None) -> int:
    parser = _carryover_parser()
    _carryover_options(parser)
    args = with_said(parser.parse_args(argv), said)
    global _DETAILS
    _DETAILS = not args.brief
    _stop, _rc = _carryover_check_args(args)
    if _stop:
        return _rc

    from taxjson.lib.json_input import load_transactions_or_exit as _ltx
    # The ledger is labelled in --base-currency and its balance feeds
    # T1A / line 25300: a native USD book (a raw broker file) printed a
    # 5,000 USD loss as a 5,000.00 CAD carryforward (S028-02).  # pii-ok
    from taxjson.lib.country import home_currency as _home_currency
    _home = _home_currency(args.country)
    base_cur = str(args.base_currency or _home).strip().upper()
    if base_cur != _home:
        # A matching --base-currency dodged the row check: a Canada
        # ledger in USD, or the US $3,000 ordinary-income offset applied
        # to CAD amounts, at exit 0 (A2-1118).
        _out.put(f"taxjson-carryover: --base-currency {base_cur} does not "
                 f"match the {args.country} return's currency {_home} — "
                 f"pass the {_home} books (work/<account>_base.json, or "
                 f"`tjs carryover` in the project)", file=sys.stderr)
        return EXIT_INPUT
    args.base_currency = base_cur

    def _load_base(p: Path):
        txs = _ltx("taxjson-carryover", p)
        # metadata.target_currency names the book's currency for rows
        # that carry none (t1135.check_currency honours it; A2-0351).
        try:
            _doc = json.loads(Path(p).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeDecodeError):
            _doc = None
        _meta = _doc.get("metadata") if isinstance(_doc, dict) else None
        _tgt = str((_meta or {}).get("target_currency") or "").strip().upper() \
            if isinstance(_meta, dict) else ""
        if _tgt and _tgt != base_cur:
            raise ValueError(
                f"{p} is in {_tgt} (metadata.target_currency) but "
                f"--base-currency is {base_cur} — pass the base-currency "
                f"books (work/<account>_base.json, or `tjs carryover` "
                f"in the project)")
        bad = sorted({str(t.currency).strip().upper() for t in txs
                      if str(t.currency or "").strip()
                      and str(t.currency).strip().upper() != base_cur})
        if bad:
            raise ValueError(
                f"{p} holds rows in {', '.join(bad)} but --base-currency "
                f"is {base_cur} — pass the base-currency books "
                f"(work/<account>_base.json, or `tjs carryover` in "
                f"the project)")
        return txs

    transactions = []
    try:
        for p in args.files:
            transactions.extend(_load_base(p))
        crypto_loaded = [_load_base(cp) for cp in args.crypto]
    except ValueError as exc:
        emit_line(f"taxjson-carryover: error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    sheltered = []
    for p in args.sheltered:
        sheltered.extend(_ltx("taxjson-carryover", p))

    (_stop, _rc, country, lock_info, locked_years, locked_records, crypto_txs,
     transactions) = _carryover_locks(args, crypto_loaded, transactions)
    if _stop:
        return _rc
    _stop, _rc, req, results, nets, manual = _carryover_gains(args, locked_years, locked_records,
                                                              country, transactions, sheltered,
                                                              crypto_txs)
    if _stop:
        return _rc
    claimed_ignored: List[str] = []
    try:
        claimed = load_claimed(args.claimed, ignored=claimed_ignored)
    except (OSError, UnicodeDecodeError) as exc:
        # A directory or an unreadable file: one line, not a traceback
        # (S027-19).
        _out.put(f"taxjson-carryover: cannot read claimed file "
                 f"{args.claimed}: {exc}", file=sys.stderr)
        return EXIT_INPUT

    def _year_amount(item: str, flag: str):
        try:
            y, v = item.split("=", 1)
            return int(y), _finite(v, flag)
        except ValueError:
            raise ValueError(f"{flag} expects YEAR=AMOUNT (a finite "
                             f"number), got {item!r}") from None

    try:
        slip = [_year_amount(i, "--slip-gains") for i in args.slip_gains]
        for y, v in (_year_amount(i, "--claimed-year")
                     for i in args.claimed_year):
            if v < 0:
                raise ValueError(f"--claimed-year {y}: the amount must be "
                                 f">= 0, got {v!r}")
            # The claimed file's year range (S027-23): a typo such as
            # 2205 ran the ledger through invented returns to 2205 and
            # used the whole loss up (backlog TJ-1002).
            if not CLAIM_MIN_YEAR <= y <= _claim_max_year():
                raise ValueError(f"--claimed-year {y}: {y} is not a "
                                 f"plausible tax year ({CLAIM_MIN_YEAR}.."
                                 f"{_claim_max_year()})")
            claimed[y] = claimed.get(y, 0.0) + v
        filed: Dict[int, float] = dict(
            _year_amount(i, "--filed") for i in args.filed)
        return_row: Dict[int, float] = dict(
            _year_amount(i, "--return-row") for i in args.return_row)
    except ValueError as exc:
        _out.put(f"taxjson-carryover: {exc}", file=sys.stderr)
        return EXIT_INPUT
    args.left_out_years, args.reopen_locks = _left_out_years(manual, req, args, lock_info)
    # The years some row is dated in, a sheltered account's too: their exports are here. (An
    # opening balance shows none.)
    args.row_years = {int(t.date[:4]) for t in [*transactions, *sheltered]
                      if not is_opening_row(t) and t.date[:4].isdigit()}
    (slip_by, seeded, engine_net, filed_net, ledger, first_tx_year) = _carryover_ledger(
        slip, lock_info, args, country, nets, return_row, claimed, transactions, crypto_txs,
        results, claimed_ignored)
    _carryover_rows(args, ledger, seeded, country, slip_by, engine_net, filed_net, lock_info, filed)
    _carryover_manual(manual, req, ledger)

    # A live exact Doc: each line printed when it is added, as the
    # print() it replaces printed it.
    d = _out.Doc(exact=True, width_=0, live=True)
    if args.json:
        ledger["currency"] = args.base_currency.upper()
        # (No `missing_books`: `tjs carryover` stops on a missing base book,
        # exit 2, before it runs this: TJ-5617.)
        from taxjson.lib.json_contract import said_by
        from taxjson.lib.json_out import SORTED, json_out
        json_out(ledger, schema="carryover", said=said_by(args), form=SORTED)
    elif args.brief:
        d.line(render_brief(ledger, args.base_currency.upper(),
                            first_tx_year))
    else:
        d.line(render(ledger, args.base_currency.upper(), first_tx_year,
                      claimed_used=bool(claimed),
                      in_project=args.claims_in_project))
    return EXIT_OK


def _carryover_parser() -> argparse.ArgumentParser:
    """carryover: the parser, with its book, claim, year and lock options."""
    parser = argparse.ArgumentParser(
        description="Multi-year capital-loss carryforward/carryback ledger "
                    "over full-history taxjson books.")
    parser.add_argument("files", nargs="*", type=Path, metavar="FILE",
                        help="TAXABLE <account>_base.json files (full "
                             "history, base currency); a crypto-only "
                             "project passes only --crypto books")
    parser.add_argument("--crypto", action="append", type=Path,
                        default=[], metavar="FILE",
                        help="Crypto base book(s). For USA these run "
                             "in a separate no-wash pass (IRS: §1091 "
                             "does not reach digital assets) matching "
                             "the filing pipeline; for Canada they "
                             "fold into the main run (superficial "
                             "loss covers identical property).")
    parser.add_argument("--sheltered", action="append", type=Path,
                        default=[], help="Sheltered book(s) for wash-window "
                                         "context (repeatable)")
    add_country_argument(parser)
    parser.add_argument("--tax-date", choices=["settle", "trade"],
                        default=None,
                        help="Year-attribution basis (default: country-aware)")
    parser.add_argument("--incomplete-history", type=Path, default=None,
                        metavar="DIR",
                        help="the project folder: its accounts' .tt "
                             "OPENING cost=unknown lines (truncated-history "
                             "openings)")
    parser.add_argument("--claimed", type=Path, default=None,
                        help="`YEAR AMOUNT` lines: losses actually applied "
                             "on filed returns. Canada: the 100%% capital "
                             "loss applied that year — the line 25300 "
                             "amount divided by the inclusion rate (x2 at "
                             "50%%). US: the Schedule D line 21 deduction "
                             "against ordinary income that year, as far "
                             "as taxable income absorbed it (line 4 of "
                             "the next year's Capital Loss Carryover "
                             "Worksheet; 0 when taxable income was "
                             "negative) — not the line 6/14 carryover "
                             "coming in. (`tjs carryover` passes the "
                             "project's [carryover] claimed as "
                             "--claimed-year instead.)")
    parser.add_argument("--claimed-year", action="append", default=[],
                        metavar="YEAR=AMOUNT",
                        help="One year's claimed amount (same meaning as "
                             "a --claimed line); repeatable. The wrapper "
                             "passes taxjson.toml's [carryover] claimed "
                             "this way. Not combined with --claimed.")
    parser.add_argument("--project-year", type=tax_year, default=None,
                        metavar="YEAR",
                        help="The project's tax year: earlier rows are "
                             "flagged as rebuilt from this project's "
                             "books and possibly partial.")
    parser.add_argument("--filed", action="append", default=[],
                        metavar="YEAR=REALIZED",
                        help="A filed year's locked realized total "
                             "(filed/<year>.json; the wrapper passes "
                             "them): a ledger row that disagrees is "
                             "flagged — the return, not this recompute, "
                             "is what the carryover balance (CRA's, or "
                             "the IRS Schedule D worksheet's) is built "
                             "on.")
    parser.add_argument("--filed-lock", action="append", default=[],
                        metavar="YEAR=PATH",
                        help="A filed year's close-year lock (the wrapper "
                             "passes filed/<year>.json and the "
                             "prior_year_record lock). A year before "
                             "--project-year takes the lock's FILED "
                             "figure instead of the rebuilt one; a later "
                             "year is compared with it. An unreadable "
                             "lock is named.")
    parser.add_argument("--filed-net", type=float, default=None,
                        help="Canada: the project year's gain on a return "
                             "filed with another tool, for its NET GAIN(LOSS) "
                             "(close-year, before its lock exists).")
    parser.add_argument("--on-books", action="store_true",
                        help="Canada: fold the project year on its books, "
                             "with its own lock not read at all (`tjs "
                             "estimate`, and so a plain close-year).")
    parser.add_argument("--return-row", action="append", default=[],
                        metavar="YEAR=GAIN",
                        help="Canada: a year's gain as the return files "
                             "it (`tjs sum`'s RETURN row, each "
                             "Schedule 3 row's cents): that year's NET "
                             "GAIN(LOSS) instead of the engine's unrounded "
                             "total (the wrapper passes the project "
                             "year's); a year a lock seeds keeps the "
                             "lock's figure.")
    parser.add_argument("--carried-back-year", action="append", default=[],
                        metavar="YEAR[:TARGET]=AMOUNT",
                        help="Canada: the net capital loss that year's return "
                             "carried back (T1A), where the ledger says it "
                             "can't tell; YEAR:TARGET=AMOUNT, once for each "
                             "year it went to, says which; "
                             "earlier:YEAR=AMOUNT, what losses of the years "
                             "before YEAR met of its claim ([carryover] "
                             "carried_back; the wrapper passes it).")
    parser.add_argument("--carried-in", type=float, default=None, metavar="AMOUNT",
                        help="Canada: the net capital loss the estimate takes "
                             "into the project year (the wrapper passes it).")
    parser.add_argument("--carried-in-typed", action="store_true",
                        help="Canada: --carried-in is the person's own figure "
                             "([estimate] other_losses), not a lock's.")
    parser.add_argument("--slip-gains", action="append", default=[],
                        metavar="YEAR=AMOUNT",
                        help="Canada: capital gains from slips (T5 box 18 "
                             "dividends in [[capital_gains_dividends]]) "
                             "that year — added to the year's net (the "
                             "wrapper passes them).")
    return parser


def _carryover_options(parser: argparse.ArgumentParser) -> None:
    """carryover: the parser's loss-override, income-dating, currency,
    output, option-timing and wrapper options."""
    from taxjson.lib.pipeline import add_loss_override_args
    add_loss_override_args(parser)
    parser.add_argument("--corporate-distribution", action="append",
                        default=None, metavar="SYMBOL",
                        help="Canada: a Canadian issuer whose "
                             "distributions are a corporation's (ROC "
                             "dated when paid); repeatable ([settings] "
                             "corporate_distributions).")
    parser.add_argument("--ric-january-dividend", action="append",
                        default=None, metavar="\"SYMBOL [YYYY-01-DD]\"",
                        help="USA: a January fund/REIT dividend received "
                             "Dec 31 of the prior year; repeatable "
                             "([settings] ric_january_dividends).")
    parser.add_argument("--base-currency", default=None,
                        type=norm_currency,
                        help="The books' currency: must be the country's "
                             "own (CAD for canada, USD for usa — the "
                             "default); any other is refused, as are rows "
                             "in another currency (not just a label)")
    parser.add_argument("--json", action="store_true",
                        help="Emit the report as JSON instead of text")
    # The written-option premium timing the filing pipeline uses (the
    # `tjs carryover` wrapper passes the project's settings): without
    # them the ledger computed every year on close timing while the
    # returns were filed on grant timing (2026-09 audit: filed 2025 -601
    # vs ledger -1,000 on the same book).
    parser.add_argument("--option-premium-timing", choices=["grant", "close"],
                        default=None,
                        help="Canada only: written-option premium timing "
                             "(grant — ITA s.49(1) — or close; default "
                             "close). Refused with --country usa.")
    parser.add_argument("--option-grant-since", type=tax_year, default=None,
                        metavar="YEAR",
                        help="With grant timing: contracts written before "
                             "YEAR keep close timing.")
    parser.add_argument("--transfers-as-acquisitions", action="store_true",
                        help="Count a sheltered account's unmatched TRANSFER rows as "
                             "acquisitions/disposals for the superficial-loss / wash-sale "
                             "window (strict; [settings] transfers_as_acquisitions = true). "
                             "Default: a custody move, held but never a purchase.")
    parser.add_argument("--option-buyback-wash", action="store_true",
                        help="Canada, grant timing: buy-back loss of a "
                             "written option can be superficial.")
    # The wrapper's claims are taxjson.toml's [carryover] claimed: the
    # notes name that, not --claimed FILE, which `tjs carryover`
    # rejects (backlog TJ-0145).
    parser.add_argument("--claims-in-project", action="store_true",
                        help=argparse.SUPPRESS)
    parser.add_argument("--brief", action="store_true",
                        help="The essentials only (what `tjs carryover` prints "
                             "without --details): the notes and each "
                             "message's detail are left out")


def _carryover_ledger(slip: List[Any], lock_info: Dict[int, Dict[str, Any]],
                      args: argparse.Namespace, country: Any, nets: Dict[int, Dict[str, float]],
                      return_row: Dict[int, float], claimed: Dict[int, float],
                      transactions: List[Any], crypto_txs: List[Any], results: Dict[Any, Any],
                      claimed_ignored: List[str]) -> Tuple[
        Dict[int, float], Dict[int, Dict[str, Any]], Dict[int, float], Any, Dict[str, Any],
        Optional[int]]:
    """carryover: the ledger: the nets the locks seed (a year before
    the project year takes its lock's filed figure and balance), the
    RETURN rows, the filed net and the slip gains; with the books' first
    year, the scope note, the filing positions, the claims not read."""
    # --slip-gains in a US ledger is refused up front with the other
    # one-country flags (FLAG_COUNTRY; refuse_foreign_flags).
    _zero = {'net': 0.0, 'st': 0.0, 'lt': 0.0, 'dispositions': 0}
    slip_by: Dict[int, float] = {}
    for y, v in slip:
        slip_by[y] = slip_by.get(y, 0.0) + v
    # The locks read above: a year before the project year takes the
    # lock's filed figure and the balance it carried.
    seeded: Dict[int, Dict[str, Any]] = {}
    carried: Dict[int, Any] = {}
    locked_back: Dict[int, float] = {}
    locked_applied: Dict[int, float] = {}
    locked_opening: Dict[int, float] = {}
    typed_opening: Dict[int, float] = {}
    own_year: Optional[int] = None
    own_filed: Optional[float] = None
    locked_deduction: Dict[int, float] = {}
    for y, info in lock_info.items():
        if (args.project_year is not None and y < args.project_year
                and info.get('carried') is not None):
            carried[y] = info['carried']
            locked_back[y] = float(info.get('carried_back') or 0.0)
            if info.get('applied') is not None:
                locked_applied[y] = float(info['applied'])
            if info.get('opening') is not None:
                locked_opening[y] = float(info['opening'])
            typed_opening.update({y: info['opening_typed']} if 'opening_typed' in info else {})
            if info.get('opening_stale'):
                from taxjson.lib.out import warn as _warn
                _st = info['opening_stale']
                _warn(f"{y}: {info['path']} opened with "
                      f"{M.shown(_st['opening'], 2):,.2f}, but the record it took that "
                      f"from now carries {M.shown(_st['record_now'], 2):,.2f}: {y} was "
                      f"not closed again after that record changed",
                      details=[f"The ledger takes nothing from that opening. "
                               f"Close {y} again in its project, then this "
                               f"year."])
            if info.get('deduction') is not None:
                locked_deduction[y] = float(info['deduction'])
        elif (country == 'canada' and y == args.project_year
              and info.get('carried') is not None
              and not info.get('partial')
              and not args.on_books and args.filed_net is None):
            # The project year closed: its row shows what its lock
            # applied and carried into the next year, as a year before
            # it does — the ledger offered again the loss close-year
            # had used (backlog TJ-0433). Its net is what was filed when the
            # lock records a return filed with another tool, and the books'
            # otherwise (TJ-1473, TJ-1485, TJ-1486): only a lock read here, so
            # never a damaged or partial one, and not by the split a close is
            # about to record, or the lock being replaced would reach it
            # (TJ-1473, TJ-1559).
            own_year = y
            own_filed = info.get('filed_totals_gain')
            carried[y] = info['carried']
            locked_back[y] = float(info.get('carried_back') or 0.0)
            if info.get('applied') is not None:
                locked_applied[y] = float(info['applied'])
        if args.project_year is not None and y < args.project_year:
            rebuilt = dict(nets.get(y, _zero))
            nets[y] = {'net': info['figure'], 'st': info['st'], 'lt': info['lt'],
                       'dispositions': max(int(rebuilt.get('dispositions') or 0),
                                           int(info['dispositions'])),
                       **({} if info['source'] == 'realized' else {'subcent': 0})}   # TJ-6561
            if info.get('section_1256') is not None:
                # The lock's §1256 net, in its st / lt as its carryover
                # took it (TJ-0466, TJ-0611).
                nets[y]['s1256'] = float(info['section_1256'])
                if info.get('section_1256_unsplit'):
                    nets[y]['s1256_unsplit'] = True
            seeded[y] = {'rebuilt': float(rebuilt.get('net') or 0.0),
                         'had_rows': bool(rebuilt.get('dispositions')),
                         **info}
            if info.get('slip_gains') is not None:
                # The slip gains the lock recorded, as filed: this
                # project's inputs seldom hold that year's slips any
                # more (backlog TJ-0898).
                slip_by[y] = float(info['slip_gains'])
    # A year's net as the return files it (`tjs sum`'s RETURN row,
    # each Schedule 3 row's cents), not the engine's unrounded total a
    # cent or two apart: the carryforward balance, and the carry-back
    # close-year records, are built on the return (backlog TJ-0208). A
    # year a lock seeds keeps the lock's filed figure.
    engine_net: Dict[int, Any] = {}
    # The one answer to what the project year's net is. See `tjs tax-logic`
    # CA-CARRY-01 (backlog TJ-1493).
    filed_net = args.filed_net if args.filed_net is not None else (
        None if args.on_books else own_filed)
    if filed_net is not None and args.project_year is not None:
        return_row[args.project_year] = filed_net
        if args.filed_net is None:
            # Its lock's slips too, as a year before it takes them: not a map
            # added after that return was filed (backlog TJ-1494).
            locked_slip = lock_info[args.project_year].get('slip_gains')
            slip_by.pop(args.project_year, None)
            if locked_slip is not None:
                slip_by[args.project_year] = float(locked_slip)
    for y, v in return_row.items():
        if y in seeded:
            continue
        rec = nets.setdefault(y, dict(_zero))
        engine_net[y] = rec.get('net_exact', float(rec.get('net') or 0.0))
        rec['net'] = v
        if 'filed_gap' in rec:
            rec['filed_gap'] = 0.0      # (the filed figure itself)
    for y, v in slip_by.items():
        rec = nets.setdefault(y, dict(_zero))
        rec['net'] = rec.get('net', 0.0) + v

    if country == 'canada':
        _told = [read(lock_info, args.project_year, _stated_backs(args)[0])
                 for read in (_recorded_answers, _recorded_splits)]
        ledger = _canada_ledger(args, nets, claimed, carried, locked_back,
                                locked_applied, own_year, locked_opening, typed_opening,
                                *_told, {y: {**i, **seeded.get(y, {})} for y, i in lock_info.items()})
    else:
        ledger = build_usa_ledger(nets, claimed, carried, locked_deduction,
                                  through_year=args.project_year)

    # Every book's rows, the US crypto pass's too: a crypto-only US
    # ledger said its history started nowhere (TJ-0323).
    tx_years = [int(t.date[:4]) for t in transactions + crypto_txs
                if t.date[:4].isdigit()]
    first_tx_year = min(tx_years) if tx_years else None
    ledger['first_transaction_year'] = first_tx_year
    ledger['scope_note'] = SCOPE_NOTE[country]
    # The .tt ALLOWLOSS filing positions the nets include (CA-SL-18 /
    # US-WASH-25): the ledger counted the claimed losses without a word
    # (pre-release review).
    from taxjson.lib import loss_overrides as _LO
    _fp = _LO.positions(
        [it for it in (results.get('loss_overrides') or [])
         if it.get('status') == _LO.STATUS_APPLIED])
    if _fp:
        ledger['filing_positions'] = [
            {k: v for k, v in fp.items() if k != 'in_year'} for fp in _fp]
    if claimed_ignored:
        ledger['claimed_ignored'] = claimed_ignored
    return slip_by, seeded, engine_net, filed_net, ledger, first_tx_year


def _stated_backs(args: argparse.Namespace) -> Tuple[
        Dict[int, float], Dict[int, Dict[int, float]], Dict[int, float]]:
    """--carried-back-year ([carryover] carried_back): ({year: the net capital
    loss that year's return carried back}, {year: {earlier year: the part that
    went to it}}, {claimed year: what losses of the years before it met of its
    claim}). YEAR=AMOUNT is a total; YEAR:TARGET=AMOUNT, repeated, says
    the years it went to, and the year's total is their sum (backlog TJ-4882);
    earlier:YEAR=AMOUNT is the last (TJ-6557).
    A line that is no such amount stops the ledger."""
    out: Dict[int, float] = {}
    to: Dict[int, Dict[int, float]] = {}
    earlier: Dict[int, float] = {}
    for item in args.carried_back_year:
        try:
            y_s, v_s = item.split("=", 1)
            y_s, _, t_s = y_s.partition(":")
            if y_s == _CB.EARLIER_KEY:
                y_s, t_s, said = t_s, "", earlier
            else:
                said = out
            y, v = int(y_s), _finite(v_s, "--carried-back-year")
            if v < 0 or (y in said and not (t_s and y in to)):
                raise ValueError
            if t_s:
                t = int(t_s)
                if not y - 3 <= t < y or t in to.get(y, {}):
                    raise ValueError
                to.setdefault(y, {})[t] = v
                v = math.fsum(to[y].values())
        except ValueError:
            _out.put(f"taxjson-carryover: --carried-back-year expects "
                     f"YEAR=AMOUNT, an amount >= 0, once a year, or "
                     f"YEAR:TARGET=AMOUNT, once for each of the 3 years before "
                     f"YEAR the loss went back to, got {item!r}",
                     file=sys.stderr)
            raise SystemExit(EXIT_INPUT) from None
        said[y] = v
    return out, to, earlier


def _year_figures(ledger: Dict[str, Any], year: int, carried_in: Optional[float],
                  entry: Optional[float] = None) -> Dict[str, Any]:
    """What a year's close records, read off a Canadian ledger: its carry-back
    and the loss carried out of it, as `tjs estimate` and `tjs close-year`
    split it. `carried_in`: the balance the estimate takes in ([estimate]
    other_losses, else the last lock's); with the year's net (the RETURN row
    and the T5 box 18 gains, the figure the estimate nets too) it gives the
    loss the estimate has left, which caps the row's carry-back: a gain year
    applies the balance to its gain first (the years it goes to cut with it,
    the latest giving back first), as far as the year's own [carryover] claimed
    `entry` when it has one below that (TJ-6558). None (the tool run alone): the
    row's own carry-back and the ledger's balance."""
    upto = [r for r in ledger['rows'] if r['year'] <= year]
    row = upto[-1] if upto and upto[-1]['year'] == year else {}
    back = row.get('carried_back', 0.0)
    if carried_in is None:
        return {'carried_back': back, 'carried_back_to': row.get('carried_back_to', {}),
                'carryforward': upto[-1]['carryforward_balance'] if upto else 0.0}
    net = row.get('net_gain') or 0.0
    used = min(max(0.0, net), carried_in, carried_in if entry is None else entry)
    left = max(0.0, carried_in - used + max(0.0, -net))
    took = min(back, left)
    return {'carried_back': M.shown(took, 2),
            'carried_back_to': _CB.trim_to(row.get('carried_back_to'), took),
            'carryforward': M.shown(left - took, 2), 'loss_left': M.shown(left, 2)}


def _refuse_stated(text: str) -> None:
    from taxjson.lib.out import error as _error
    _error(text, prog="taxjson-carryover")
    raise SystemExit(EXIT_FAILURE)


class _Readings:
    """What a Canadian ledger can and can't tell about the years it rebuilds.

    A year before the project year with no lock is rebuilt, and the fold meets
    a [carryover] claimed amount from its loss or the balance it took in; the
    return may have carried back nothing (the claim was a later year's T1A),
    or the same from a loss these books no longer hold. A lock after it that
    opened from that year's record checks the row, when it opened no higher
    than the row left (`claims_given_back` otherwise); every other rebuilt
    year is unchecked.

    Two readings bracket what the unchecked years could have carried back:
    nothing, and the most the books show (claims met oldest first, the
    earliest year first, as everywhere in the ledger).

    A balance the person gave ([estimate] other_losses of the project year,
    or the typed opening of the first lock after those years) does not narrow
    them. What it implies comes from the nets of the rebuilt years: their
    losses, less what they applied, less what they carried back, plus what
    they started from, leave that balance. Those nets are the books'
    dispositions and the T5 box 18 gains named in the project; a T3 box 21
    gain, an unnamed box 18 gain or the FX gain or loss on foreign cash on one
    of those returns is in none of them (`carry_back.NOT_IN_NETS`), and nothing
    in the project bounds it. So the figure the balance would give is shown
    beside the question as a hint (`_by_books`: at least what the nets leave
    less the balance, since a loss from before the books may be in it and a
    gain year with no [carryover] claimed entry applied anything up to its
    gain; after a lock, at most that too), and the person answers from the
    T1A. Until 2026-11 it was taken as a floor, and a close with nothing asked
    rested on a net the return may not have had (backlog TJ-4886; the floor
    itself was the ruling of 2026-11-21 on TJ-4885).

    A year these books hold nothing of, no row and no lock, after a claimed year can
    have carried a loss back too: nobody said it did not. The most it can have is all
    that is left of the claims in its reach (`absent`; TJ-6611).

    A claim no lock at or before its year covers has a third: a loss from
    before these books, carried forward, met it, and no T1A did, as far as
    nobody has said who met it (`_WhoMet.doubt`; `question`'s `before_books`).
    Whatever balance was typed or not says nothing of it: such a loss used up
    leaves nothing to type (backlog TJ-6557).

    The question is the estimate's: with a loss left to split in the project
    year, does its carry-back differ between the readings? Then the ledger
    says so and its rows are working; otherwise it folds on what the books
    show (backlog TJ-1574, TJ-4880, TJ-4884, TJ-4885)."""

    def __init__(self, build: Any, year: Optional[int], carried: Dict[int, Any],
                 locked_opening: Dict[int, float], typed: Dict[int, float],
                 carried_in: Optional[float], claims: Optional[Dict[int, float]] = None,
                 locked_back: Optional[Dict[int, float]] = None,
                 on_record: Optional[Dict[int, Dict[int, float]]] = None,
                 who: Optional["_WhoMet"] = None) -> None:
        self.build, self.year, self.carried = build, year, carried
        self.locked_opening, self.typed, self.carried_in = locked_opening, typed, carried_in
        # For `_orders`: [carryover] claimed, the locks' carry-backs, and the
        # splits on record (the live table: `_Said.in_force`).
        self.claims, self.locked_back = claims or {}, locked_back or {}
        self.on_record = on_record if on_record is not None else {}
        self.locks = sorted(y for y in carried if year is not None and y < year)
        self.who = who if who is not None else _WhoMet(year, self.claims, {}, {})

    def figures(self, ledger: Dict[str, Any]) -> Dict[str, Any]:
        year = self.year or 0
        return _year_figures(ledger, year, self.carried_in, self.claims.get(year))

    @staticmethod
    def back(ledger: Dict[str, Any], y: int) -> float:
        return next((r['carried_back'] for r in ledger['rows'] if r['year'] == y), 0.0)

    def unchecked(self, given: Dict[int, float]) -> List[int]:
        base, out = self.build(given), []
        for r in base['rows'] if self.year is not None else ():
            y = r['year']
            if y >= self.year or y in self.carried or y in given:
                continue
            after = next((k for k in self.locks if k > y), None)
            if after is None or after not in self.locked_opening or y in self.who.reopened or next(
                    x for x in base['rows'] if x['year'] == after).get('claims_given_back'):
                out.append(y)
        return out

    def absent(self, given: Dict[int, float], own: bool = True) -> List[int]:
        """The years before these books' first sale, with no lock, whose T1A can have met
        a claim: after the claimed year, and after the last lock that records who met it.
        A year with no sale between two that have some had no loss to carry back, nor one
        with other rows here and no taxable sale: that is said, not asked
        (`_WhoMet.read_empty`). Not for a claim in doubt: that question covers it (TJ-6611).
        `own`: `_WhoMet.told_to`'s."""
        if self.year is None:
            return []
        return sorted({y for c in self.who.reach if c not in self.who.doubt
                       for y in range(self.who.told_to(c, own) + 1, min(self.year, self.who.first))
                       if y not in self.carried and y not in given
                       and y not in self.who.rows_in})

    def _most(self, given: Dict[int, float], y: int,
              beside: Optional[Dict[int, float]] = None) -> float:
        """What is left, on `given`, of the claims a year with no row can reach, and
        by the amounts of the years `beside` it."""
        beside = beside or {}
        doc = self.build({**given, **beside, y: 1e15}, {})
        return max(0.0, self.back(doc, y) - math.fsum(
            a - self.back(doc, k) for k, a in beside.items()))

    def _spans(self, free: List[int]) -> List[Tuple[Optional[int], List[int]]]:
        """The unchecked years, grouped by the year they lead into: the first
        lock after them, else the project year."""
        spans: Dict[int, List[int]] = {}
        for y in free:
            into = next((k for k in self.locks if k > y), self.year)
            spans.setdefault(into, []).append(y)
        return sorted(spans.items())

    def _by_books(self, given: Dict[int, float], into: Optional[int], years: List[int],
                  took: Dict[int, float]) -> Optional[Dict[str, Any]]:
        """What the balance the person gave at `into` would say those years
        carried back in all, on the books' nets alone: a hint, never a reading
        (the class's note). With a lock before them the balance they started
        from is known, and the nets give a ceiling as well as a floor; with
        none, a loss from before the books may be in the balance, and only a
        floor. None with no such balance, when it says no more than the two
        readings do, or when no reading of the nets leaves it."""
        fact = self.typed.get(into) if into is not None else None
        if fact is None or into is None:
            return None
        most = sum(took[y] for y in years)
        rows = [r for r in self.build({**given, **dict.fromkeys(years, 0.0)})['rows']
                if r['year'] < into]
        left = rows[-1]['carryforward_balance'] if rows else 0.0
        applied = sum(r['available_to_apply'] for r in rows
                      if r['year'] >= years[0] and r['year'] not in self.carried)
        low = max(0.0, left - fact - applied)
        high = min(most, left - fact) if any(k < years[0] for k in self.locks) else most
        if low > high + 0.005 or (low <= 0.005 and high >= most - 0.005):
            return None
        return {'years': [y for y in years if took[y] > 0.005] or list(years),
                'into': int(into), 'carried_in': M.shown(fact, 2),
                'books_leave': M.shown(left, 2), 'at_least': M.shown(low, 2),
                'at_most': M.shown(max(low, high), 2),
                'ceiling': 'balance' if high < most - 0.005 else 'claims',
                'not_in_nets': list(_CB.NOT_IN_NETS)}

    def _typed_spans(self, ledger: Dict[str, Any], given: Dict[int, float]) -> Any:
        """(into, the balance given, the least and the most `ledger` leaves
        there, whether a lock comes before, the rebuilt years between) for each
        balance the person gave that follows years they answered for."""
        for into, fact in sorted(self.typed.items()):
            before = max((k for k in self.locks if k < into), default=None)
            rows = [r for r in ledger['rows'] if r['year'] < into]
            span = [r for r in rows if (before is None or r['year'] > before)]
            if not rows or not any(r['year'] in given for r in span):
                continue
            left = rows[-1]['carryforward_balance']
            least = max(0.0, left - sum(r['available_to_apply'] for r in span))
            # The years whose nets the balance rests on: from the first loss
            # (after a lock, from the first year: a balance came in).
            years = [r['year'] for r in span]
            if before is None:
                first = next((r['year'] for r in span if r['net_gain'] < -0.005),
                             years[0])
                years = [y for y in years if y >= first]
            yield into, fact, least, left, before is not None, years

    def not_in_nets(self, ledger: Dict[str, Any], given: Dict[int, float]
                    ) -> List[Dict[str, Any]]:
        """A balance the person gave that their [carryover] carried_back
        entries don't leave on the books' nets: [{into, carried_in, leaves,
        leaves_least, years, and gain_not_in_nets (the balance is below what
        they leave, whatever the gains between took) or loss_not_in_nets (above
        it, after a lock)}]. Both are the person's figures, from filed forms,
        and a capital gain or loss of those returns that the nets don't hold
        makes both true, so neither is refused: the ledger says what must then
        be so (backlog TJ-4886). A balance above what they leave with no lock
        before is `before_books`."""
        out = []
        for into, fact, least, left, fixed, years in self._typed_spans(ledger, given):
            entry = {'into': int(into), 'carried_in': M.shown(fact, 2),
                     'leaves': M.shown(left, 2), 'leaves_least': M.shown(least, 2),
                     'years': years}
            if fact < least - 0.005:
                out.append({**entry, 'gain_not_in_nets': M.shown(least - fact, 2)})
            elif fixed and fact > left + 0.005:
                out.append({**entry, 'loss_not_in_nets': M.shown(fact - left, 2)})
        return out

    def before_books(self, ledger: Dict[str, Any], given: Dict[int, float]
                     ) -> List[Dict[str, Any]]:
        """What the person's entries say was in a balance they gave from before
        the books: [{into, carried_in, leaves, before_books}]."""
        return [{'into': into, 'carried_in': M.shown(fact, 2), 'leaves': M.shown(left, 2),
                 'before_books': M.shown(fact - left, 2)}
                for into, fact, _least, left, fixed, _years in self._typed_spans(ledger, given)
                if not fixed and fact > left + 0.005]

    def _ends(self, given: Dict[int, float], free: List[int], gone: List[int]
              ) -> Tuple[Dict[int, float], Dict[int, float], List[Dict[str, Any]]]:
        """({year: the least each unchecked year carried back, nothing}, {year:
        the most, what the books show, or for those `gone` (`absent`) what the others
        leave of the claims}, the hints a balance the person gave adds)."""
        low: Dict[int, float] = {}
        high: Dict[int, float] = {}
        hints: List[Dict[str, Any]] = []
        for into, years in self._spans(free):
            took = {y: self.back(self.build({**given, **high}, {}), y) for y in years}
            for y in [y for y in years if y in gone]:
                took[y] = self._most({**given, **high}, y,
                                     {k: v for k, v in took.items() if k != y})
            hint = self._by_books({**given, **high}, into, years, took)
            hints += [hint] if hint else []
            low.update(dict.fromkeys(years, 0.0))
            high.update(took)
        return low, high, hints

    def before(self, given: Dict[int, float]) -> Dict[str, Any]:
        """The ledger where losses from before these books met what nobody has
        said who met."""
        return self.build(given, shut=self.who.doubt)

    def question(self, given: Dict[int, float]) -> Dict[str, Any]:
        """{asked: the `carry_back_cant_tell` entry or None, split: the
        `carry_back_split_cant_tell` entry or None (`_orders`; never both),
        free: the unchecked years, low and high: {year: what each carried back}
        in the two readings, room: the most the project year can carry back, where its
        own entry can say less (`_Said.own_settles`), the rest another loss's}."""
        gone = self.absent(given)
        free = sorted({*self.unchecked(given), *gone})     # (a claim of 0 makes a row)
        low, high, hints = self._ends(given, free, gone)
        year = self.year or 0
        docs = {'if_none': self.build({**given, **low}),
                'if_all': self.build({**given, **high})}
        docs['figures'] = self.before({**given, **low}) if self.who.doubt else docs['if_none']
        none, every, before = (self.figures(docs[k]) for k in ('if_none', 'if_all', 'figures'))
        out: Dict[str, Any] = {'asked': None, 'split': None, 'free': free,
                               'low': low, 'high': high, 'room': None, 'given': dict(given)}
        if self.carried_in is None:
            # The tool run alone: no estimate to ask; a year with a loss of
            # its own, whose row's carry-back differs.
            if not any(r['year'] == year and r['net_gain'] < -0.005
                       for r in self.build(given)['rows']):
                return out
        elif none['loss_left'] <= 0.005 and every['loss_left'] <= 0.005:
            return out
        open_ = bool(self.who.doubt) and not (
            _same_figures(before, none) and _same_figures(before, every))
        if self.who.less:
            most = max(f['carried_back'] for f in (before, every, none))
            early = self._left(given, low)
            out['several'] = early['by_target'] = early['by_target'] or len(
                {c for f in (before, every, none) for c in f['carried_back_to'] or {}}) > 1
            out['room'] = most if most > 0.005 else None
            early.update({'old_locks': {str(y): M.shown(a, 2) for y, a in self.who.old.items()}}
                         if self.who.old else {})
            early['earlier'] = {k: self.who.earlier_of(doc) for k, doc in docs.items()}
        if gone and out['room'] is None and not self.who.sold & set(free):
            # The year's own entry answers for the rest of the claims (`own_settles`): not
            # for a year with sales here, whose own answer the later years need too.
            most = max(none['carried_back'], every['carried_back'])
            out['room'], out['several'] = most if most > 0.005 else None, len(
                {*(none['carried_back_to'] or {}), *(every['carried_back_to'] or {})}) > 1
        if not free or (_same_figures(none, every) if open_ else
                        abs(none['carried_back'] - every['carried_back']) <= 0.005):
            if open_:   # the year's own claims alone
                early['earlier']['if_none'] = early['earlier']['figures']
                out['asked'] = {
                    'years': [year], 'if_none': before, 'if_all': every,
                    'books': {str(year): every['carried_back']},
                    'least': {str(year): before['carried_back']}, 'answered': {},
                    'before_books': {'year': year, **early}}
                return out
            out['split'] = self._orders(given, free)
            return out
        # The years to ask about: each one that carries back in some reading
        # (with those before it at nothing, the next one can).
        could: List[int] = []
        while True:
            rows = self.build({**given, **dict.fromkeys(could, 0.0)}, {})
            more = [y for y in free if y not in could
                    and (high[y] > 0.005 or self.back(rows, y) > 0.005 or y in gone
                         and self._most({**given, **dict.fromkeys(could, 0.0)}, y) > 0.005)]
            if not more:
                break
            could += more
        out['asked'] = {
            'years': sorted(could), 'if_none': none, 'if_all': every,
            'books': {str(y): M.shown(high[y], 2) for y in sorted(could)},
            'least': {str(y): M.shown(low[y], 2) for y in sorted(could)},
            'answered': {str(y): M.shown(v, 2) for y, v in sorted(given.items())}}
        if set(gone) & set(could):
            out['asked']['absent'] = sorted(set(gone) & set(could))
        if open_:
            # A third reading. Each line says who met all of those claims, the
            # project year's own carry-back too: one line settles it.
            out['asked']['before_books'] = {'year': year, **early, 'figures': before}
        # Where the books' reading could have gone to more than one claimed
        # year, the line for it names them, the oldest first (TJ-4882).
        books_to = {str(r['year']): r['carried_back_to']
                    for r in self.build({**given, **high})['rows']
                    if r['year'] in could and r.get('carried_back_split')}
        if books_to:
            out['asked']['books_to'] = books_to
        told = [h for h in hints if set(h['years']) & set(could)]
        if told:
            out['asked']['by_books_nets'] = told
        return out

    def _left(self, given: Dict[int, float], at: Dict[int, float]) -> Dict[str, Any]:
        """{claims: the part of each claim nobody has said who met, as the rows
        before the project year leave it; by_target: whether it has more than one
        claim in reach, so that an amount alone doesn't say its years}."""
        year = self.year or 0
        reach = {c: a for c, a in self.claims.items() if year - 3 <= c < year}
        doc = self.build({**given, **at}, shut=reach)
        left = _claims_left(doc, year, self.who.own_to(doc))
        return {'claims': {str(c): min(left[c], M.shown(a, 2)) for c, a in
                           self.who.doubt.items() if left.get(c, 0.0) > 0.005},
                'by_target': len(left) > 1}

    def _orders(self, given: Dict[int, float], free: List[int]) -> Optional[Dict[str, Any]]:
        """The `carry_back_split_cant_tell` entry, None when the ledger can
        tell: {years, unchecked, readings, more}. A T1A names the years a loss
        goes back to, the filer's choice; `claimed` is one total per target
        year, and a lock's `carried_back` or a plain [carryover] carried_back
        amount one total per loss year. So a year before the project year with
        no split on record (`on_record`: a by-target entry, a lock's
        `carried_back_to`) has readings: for a year whose amount is known (a
        lock's, an answer's, a rebuilt row a later lock checks), that amount
        met along every order of the claimed years in its reach; for an
        unchecked year, each of those cut after any number of years, down to
        nothing (`_options`: the corners of what its return could have done;
        any split between lies between them). Every combination of the years'
        readings is folded, one year after the other, each on the rows the
        earlier choices leave (`_walk`), up to `MAX_READINGS`. A combination
        that leaves a locked row short of the carry-back its lock records,
        where another does not, is one no return could have had, and is
        dropped (`_short`). If the project year's figures (its carry-back, the
        loss it carries forward, the years its carry-back goes to, which its
        lock records) are the ledger's own in every reading left, nothing
        rests on those years and nothing is asked. Otherwise the ledger says
        it can't tell, with one reading for each set of figures, the ledger's
        own order first: each is a line the ledger takes, and that settles
        it. Past the bound the ledger asks too (`more`), never passes
        (backlog TJ-4882; the owner's rulings of 2026-11-23)."""
        year = self.year or 0
        base = self.build(given)
        mine = self.figures(base)
        cands = sorted({r['year'] for r in base['rows']
                        if r['year'] < year and r['year'] not in self.on_record}
                       | set(self.absent(given)))
        leaves: List[Tuple[Dict[int, Dict[int, float]], Dict[str, Any]]] = []
        more = self._walk(given, free, cands, {}, {}, leaves)
        if not any(choice for choice, _doc in leaves):
            return None
        least = min(self._short(doc) for _c, doc in leaves)
        kept = [(c, doc) for c, doc in leaves if self._short(doc) <= least + 0.005]
        figs = [self.figures(doc) for _c, doc in kept]
        if not more and all(_same_figures(f, mine) for f in figs):
            return None
        readings: List[Dict[str, Any]] = []
        seen: List[Dict[str, Any]] = []
        for (choice, _doc), fig in zip(kept, figs):
            if any(_same_figures(fig, f) for f in seen):
                continue
            seen.append(fig)
            readings.append({
                'to': {str(y): {str(t): M.shown(a, 2) for t, a in sorted(to.items())}
                       for y, to in sorted(choice.items())},
                'carried_back': fig['carried_back'], 'carryforward': fig['carryforward'],
                'carried_back_to': dict(fig['carried_back_to'])})
        years = sorted({int(y) for r in readings for y in r['to']})
        out: Dict[str, Any] = {'years': years, 'unchecked': [y for y in years if y in free],
                               'readings': readings[:self.SHOWN]}
        if more or len(readings) > self.SHOWN:
            # More sets of figures than are shown, or more combinations than
            # were folded: the readings listed are not all there are.
            out['more'] = True
        return out

    MAX_READINGS = 64
    SHOWN = 6

    def _walk(self, given: Dict[int, float], free: List[int], cands: List[int],
              choice: Dict[int, Dict[int, float]], totals: Dict[int, float],
              leaves: List[Any]) -> bool:
        """Fold every combination of the open years' readings into `leaves`
        ([(the choice: {year: {earlier year: amount}}, the ledger)]); True when
        there are more than `MAX_READINGS`. A year with one reading is left to
        the fold."""
        if len(leaves) >= self.MAX_READINGS:
            return True
        if not cands:
            leaves.append((dict(choice), self.build({**given, **totals}, to=choice)))
            return False
        y, rest = cands[0], cands[1:]
        options = self._options(y, {**given, **totals}, choice, y in free)
        if len(options) < 2:
            return self._walk(given, free, rest, choice, totals, leaves)
        more = False
        for to in options:
            said = {**totals, y: math.fsum(to.values())} if y in free else totals
            more = self._walk(given, free, rest, {**choice, y: to}, said, leaves) or more
        return more

    def _options(self, y: int, given: Dict[int, float], choice: Dict[int, Dict[int, float]],
                 unchecked: bool) -> List[Dict[int, float]]:
        """What the return of `y` could have carried back, by target year, on
        the rows `choice` leaves: the corners. The amount, where it is known
        (a lock's carry-back, an answer in `given`, a rebuilt row a later lock
        checks), met along each order of the claimed years in reach; for an
        `unchecked` year, what the books could meet along each order, cut
        after each year, and nothing. Each fill is the fold's own, a year at a
        time: a claim's room and the balance are what the rows before leave.
        Each order is filled twice: to the claims' room, and to the room less
        what the locks after `y` must take from each claim (`_held_for`): the
        most `y` can have carried to a year is short of the claim by what a
        later lock's carry-back needs of it."""
        import itertools
        targets = [c for c in self.claims if y - 3 <= c < y and self.claims[c] > 0.005]
        kw: Dict[str, Any] = {'opening': {}} if unchecked else {}
        if unchecked and not any(r['year'] == y for r in self.build(given)['rows']):
            kw['said'] = {y: 1e15}      # (`absent`: no loss here to bound it)
        total = None
        if not unchecked:
            total = (max(0.0, float(self.locked_back.get(y) or 0.0)) if y in self.carried
                     else self.back(self.build(given, to=choice), y))
            if total <= 0.005:
                return [{}]
        options: List[Dict[int, float]] = []

        def add(to: Dict[int, float]) -> None:
            to = {t: a for t, a in to.items() if a > 0.005}
            if not any(_same_to(to, o) for o in options):
                options.append(to)

        def got(to: Dict[int, float], t: int, **how: Any) -> float:
            """What `y` carries back to `t` after the years of `to` before it:
            its carry-back less theirs (the fold meets the oldest year first,
            whatever the order tried here)."""
            doc = self.build({**given, **how.pop('said', {})}, to={**choice, y: to}, **how)
            before = math.fsum(a for c, a in to.items() if c != t)
            return max(0.0, min(to[t], M.shown(self.back(doc, y) - before, 2)))

        held = {t: self._held_for(t, y) for t in targets}
        for order, keep in itertools.product(itertools.permutations(targets),
                                             (False, True) if any(held.values()) else (False,)):
            fill: Dict[int, float] = {}
            for t in order:
                left = 1e15 if total is None else total - math.fsum(fill.values())
                if left <= 0.005:
                    break
                if keep and held[t] > 0.005:
                    # The claim under t as it stands (a row said to carry back
                    # without limit takes all of it), less what is held.
                    room = got({**fill, t: 1e15}, t, said={y: 1e15})
                    left = min(left, max(0.0, room - held[t]))
                fill[t] = got({**fill, t: left}, t, **kw) if left > 0.005 else 0.0
                if total is None:
                    add(fill)
            if total is not None and abs(math.fsum(fill.values()) - total) <= 0.005 * (
                    len(fill) + 1):
                add(fill)
        if total is None:
            add({})
        return options

    def _held_for(self, t: int, y: int) -> float:
        """What the locks after `y` must take of the claim under `t`: a lock's
        split on record, or its carry-back less all the other claims in its
        reach could hold."""
        held = 0.0
        for k in self.locks:
            if not y < k <= t + 3:
                continue
            if k in self.on_record:
                held += max(0.0, self.on_record[k].get(t, 0.0))
                continue
            others = sum(a for c, a in self.claims.items() if k - 3 <= c < k and c != t)
            held += max(0.0, float(self.locked_back.get(k) or 0.0) - others)
        return held

    def _short(self, doc: Dict[str, Any]) -> float:
        """How far a ledger's locked rows fall short of the carry-backs their
        locks record: a reading short of a lock where another is not is one
        no return could have had."""
        short = 0.0
        for r in doc['rows']:
            y = r['year']
            if y in self.carried and self.year is not None and y < self.year:
                short += max(0.0, float(self.locked_back.get(y) or 0.0) - r['carried_back'])
                short += sum(max(0.0, a - r.get('carried_back_to', {}).get(str(t), 0.0))
                             for t, a in self.on_record.get(y, {}).items())
        return short


def _claims_left(doc: Dict[str, Any], year: int, back_to: Dict[str, float]) -> Dict[int, float]:
    """What is left of each claim in the project year's reach once its row is
    folded: {claimed year: amount}. `back_to`: where the year's carry-back goes
    (`_WhoMet.own_to`); what its row took beyond that is left too."""
    left = {int(c): a for c, a in (doc.get('claims_waiting') or {}).items()
            if year - 3 <= int(c) < year}
    if (doc.get('claims_beyond') or 0.0) > 0.005:
        left[year - 3] = doc['claims_beyond']       # (the 3rd year's: its last loss)
    for c, a in next((r.get('carried_back_to') or {} for r in doc['rows']
                      if r['year'] == year), {}).items():
        if a - back_to.get(c, 0.0) > 0.005:
            left[int(c)] = left.get(int(c), 0.0) + a - back_to.get(c, 0.0)
    return left


class _WhoMet:
    """Who met how much of each [carryover] claimed amount in the project year's
    reach. A claim is one total per year, whoever's loss it was: losses of the years
    before it, carried forward (`earlier`), or a later year's, carried back on its
    T1A. A close records it (`claims_met` in its lock: `record`), and every reader
    takes it from here, the first that says it: the claimed year's own lock, whose
    `applied` is what the losses before it met; [carryover] carried_back's `earlier`
    (`said`); the project year's lock; the latest lock before it (`_kept`; backlog
    TJ-6557, TJ-6559). A lock at or before the claimed year settles its claim: the
    balance is known there.

    `met`, `met_before`, `forward`, `later`: `build_canada_ledger`'s. `later` is what
    a claim has beyond the project year's: met by a later year, as its lock says, or
    left waiting by the year's own close, with a loss left. What a claim grew by after
    that close is read as the year's own T1A, and said (`grown`: {claimed year: the
    claim at the close}). `shut`: its `out_of_reach`. `loose`: the claims no lock
    stands behind; `doubt`: {claimed year: amount} for those nobody has said who met.
    `less`: whether the year's own entry can be below what the books find. `old`:
    {lock year: its carry-back} for those with no `claims_met`. `stated`, `stated_to`:
    [carryover] carried_back's entries; `sold`, `rows_in`: the years with a sale here, and with
    a row of any kind; `typed`: whether the person gave the balance carried in."""

    def __init__(self, year: Optional[int], claimed: Dict[int, float],
                 locks: Dict[int, Dict[str, Any]], said: Dict[int, float],
                 stated: Optional[Dict[int, float]] = None, carried_in: Optional[float] = None,
                 stated_to: Optional[Dict[int, Dict[int, float]]] = None,
                 sold: Iterable[int] = (), rows_in: Iterable[int] = (),
                 typed: bool = False) -> None:
        self.year, self.claimed, self.carried_in = year, claimed, carried_in
        stated = stated or {}
        now, sold, kept = year or 0, set(sold), _kept(locks)
        # A record with a part `open` settles the year of its own lock, where that had a loss
        # left to split, and no other: a later year asks who met the part.
        opened: Dict[int, int] = {}
        for y, c in [(y, c) for y in sorted(kept) if y <= now for c in kept[y]
                     if _CB.OPEN_KEY in locks[y]['claims_met'][c]]:
            if y < now or locks[y]['carried'] + (locks[y].get('carried_back') or 0.0) <= 0.005:
                opened[c] = y
                del kept[y][c]
        before = sorted(y for y, i in locks.items() if y < now and i.get('carried') is not None)
        self.closed = locks.get(now, {})
        # What the person said an older loss met is an answer too: it stands until they give
        # another, where no older lock says it, and it is said beside entries without it.
        # Dropped with the record below, a slip in one entry, put right, lost it for good
        # (TJ-6611).
        self.told = {c: a for c, a in {
            **{c: r[_CB.TOLD_KEY] for c, r in (self.closed.get('claims_met') or {}).items()
               if _CB.TOLD_KEY in r}, **said}.items()
            if a <= claimed.get(c, 0.0) + 0.005 and c not in before
            and not any(c in kept.get(y, {}) for y in before)}
        self.from_lock = {c: a for c, a in self.told.items() if stated and c not in said}
        # An answer changed since the year's own close: the record of who met the claims rested on
        # the old one, all of it, whichever claims name that year, so the year reads as before
        # that close. Kept, a slip put right again closed on the slip's reading (TJ-6611).
        if now in kept and any(y < now and y not in locks and self._changed(
                self.closed, kept[now], now, y, a, (stated_to or {}).get(y)) for y, a in stated.items()):
            said = {**said, **self.from_lock}
            del kept[now]
            self.closed = {}
        self.kept = kept
        self.reach = [c for c, a in sorted(claimed.items())
                      if year is not None and now - 3 <= c < now and a > 0.005]
        self.said = {c: a for c, a in sorted(said.items()) if c in claimed}
        self.locked = {y: locks[y]['carried'] for y in before}
        # The books' first year with a sale, and the years with a row of any kind.
        self.sold, self.first, self.rows_in = sold, min([now, *sold]), set(rows_in)
        # The lock the year opens from, where it carries a balance (`_opening_gap`).
        self.last = max((y for y in locks if y < now), default=0)
        self.last = self.last if self.last in self.locked else 0
        self.loose = [c for c in self.reach if not any(y <= c for y in before)]
        # What of each claim no lock or `earlier` entry says was met: what an unclosed year's T1A
        # can have carried there, however the fold reads the claim (`_opening_gap`; TJ-6610).
        self.free = {c: max(0.0, a - self.said.get(c, locks.get(c, {}).get('applied') or 0.0)
                            - math.fsum((locks[y].get('back_to') or {}).get(c, 0.0) for y in before))
                     for c, a in claimed.items()}
        self.met = {y: {c: _met_by(r) for c, r in kept[y].items()} for y in before if y in kept}
        self.met_before: Dict[int, Dict[int, float]] = {}
        self.forward: Dict[int, float] = {}
        self.later: Dict[int, float] = {}
        self.waiting: Dict[int, float] = {}     # (of `later`, what no year is known to have met)
        self.grown: Dict[int, float] = {}
        self.shut: Dict[int, Dict[int, float]] = {}
        # What the locks after a year with nothing here carried back to its claims: {claimed
        # year: {lock: amount}}, and by that year; and the years a record left a part open to.
        self.took: Dict[int, Dict[int, float]] = {}
        self.on_file: Dict[int, Dict[int, float]] = {}
        self.reopened: Set[int] = set()
        self.less = bool(self.loose)
        own = kept.get(now, {})
        self.recorded = {c: kept[y][c] for y in [*before, now] for c in kept.get(y, {})}
        for c in self.reach:
            if c in self.said:
                lock = next((y for y in reversed(before) if c in kept.get(y, {})), c)
                records = (locks.get(c, {}).get('applied') if c in before
                           else kept[lock][c]['earlier'] if lock > c else None)
                _earlier_checked(c, self.said[c], claimed[c], c if c in before else lock, records)
            if c not in before and (c in self.said or c in self.recorded):
                self.forward[c] = self.said.get(c, self.recorded.get(c, {}).get('earlier'))
                self.met[c] = {c: self.forward[c]}
            last = next((kept[y][c] for y in sorted(kept, reverse=True)
                         if y > now and c in kept[y]), None)
            after = math.fsum(a for y, a in last['by'].items() if y > now) if last else 0.0
            if last:    # (a claim typed before those T1As doesn't hold them)
                after = min(after, max(0.0, claimed[c] - last['claimed'] + after))
            was, waits, held = claimed[c], 0.0, after
            if c in own:
                was = own[c]['claimed']
                own[c] = {**own[c], 'earlier': self.said.get(c, own[c]['earlier'])}
                self.met_before.setdefault(now, {})[c] = _met_by(own[c]) - own[c]['by'].get(now, 0.0)
                if (self.closed['carried'] > 0.005
                        or _CB.OPEN_KEY in self.closed['claims_met'][c]):
                    waits = max(0.0, was - _met_by(self.closed['claims_met'][c]))
                held = max(after, min(waits, claimed[c] - _met_by(own[c])))
            elif self.closed and c not in self.loose and not (self.closed.get('back_to') or {}).get(c):
                was = 0.0
            if claimed[c] - held > was - waits + 0.005:
                self.grown[c] = was
            self.less = self.less or waits > 0.005 or c in self.grown
            if (held := after if now in stated else held) > 0.005:      # (the entry says)
                self.later[c], self.waiting[c] = held, held - after
            # A year between that a record says nothing of carried nothing back there.
            for y in range(c + 1, max((y for y in [*before, now] if c in kept.get(y, {})), default=c)):
                if y not in stated and y not in self.recorded[c]['by']:
                    self.shut.setdefault(y, {})[c] = claimed[c]
            # A year with no sale here, or asked about again, can't take what the locks after
            # it carried back there. An entry beside a balance the person typed stands, and
            # what this year's own close recorded is asked about again only with an entry.
            again = {y for y in range(self.told_to(c, own=False) + 1, opened.get(c, 0))
                     if y not in locks and (c not in own or y in stated)}
            self.reopened |= again
            for y in ({*range(c + 1, now)} - sold | again) - {*locks}:
                took = {k: a for k in before if k > y
                        and (a := (locks[k].get('back_to') or {}).get(c, 0.0)) > 0.005}
                self.took.setdefault(c, {}).update(took)
                if took and not (typed and y in stated):
                    self.shut.setdefault(y, {}).setdefault(c, math.fsum(took.values()))
                    beside = self.on_file.setdefault(y, {})
                    beside.update({k: a + beside.get(k, 0.0) for k, a in took.items()})
        # The locks before `claims_met` (v5.1.0 or older): their carry-back can be one no
        # T1A made.
        self.old = {y: b for y in before if 'claims_met' not in locks[y] and any(
            y - 3 <= c < y for c in self.loose) and (b := locks[y].get('carried_back') or 0.0) > 0.005}
        self.doubt = {c: self.amount(c) for c in self.loose
                      if c not in self.said and c not in self.recorded}

    @staticmethod
    def _changed(lock: Dict[str, Any], recs: Dict[int, Dict[str, Any]], now: int, y: int,
                 total: float, to: Optional[Dict[int, float]]) -> bool:
        """Whether the entry for `y` (`total`; `to`, by the year it went to) is not what the lock
        of `now` closed on: the answer it keeps, by year where both have it, and what its records
        `recs` say `y` carried to each claim. Of an entry the lock does not keep (that close did
        not need it), only what can be a claim's in reach is compared."""
        was_to = (lock.get('stated_to') or {}).get(y)
        if was_to is not None:
            return (abs(total - math.fsum(was_to.values())) > 0.005
                    or to is not None and not _same_to(to, was_to))
        met = {c: r['by'].get(y, 0.0) for c, r in recs.items()}
        was = (lock.get('stated') or {}).get(y)
        if to is not None and any(abs(to.get(c, 0.0) - a) > 0.005 for c, a in met.items()):
            return True
        if was is not None:
            return abs(total - was) > 0.005
        if to is not None:
            return any(a > 0.005 and t >= now - 3 and t not in met for t, a in to.items())
        return y > now - 3 and abs(total - math.fsum(met.values())) > 0.005

    def closed_on(self, balance: float) -> bool:
        """Whether the project year's own lock opened on `balance` and says who met the
        claims: that close looked at the years nobody closed, and with its record nothing is
        asked again, so the fold no longer has the answers it had then. A lock of v5.1.0 or
        older has no such record (TJ-6610)."""
        was = self.closed.get('opening', self.closed.get('opening_typed'))
        return (bool(self.closed.get('claims_met')) and was is not None
                and abs(M.of(was) - M.of(balance)) <= 0.005)

    def told_to(self, c: int, own: bool = True) -> int:
        """The last year a lock says who met the claim under `c` by (`own`: the project
        year's counts): `c` with none."""
        return max((y for y, r in self.kept.items()
                    if c in r and y < (self.year or 0) + own), default=c)

    def amount(self, c: int) -> float:
        """The claim under `c` less what is not the project year's to meet."""
        return self.claimed[c] - self.later.get(c, 0.0)

    def own_answers(self) -> Dict[int, float]:
        """{earlier year with no lock: what the project year's own lock keeps as its T1A}."""
        out = {y: 0.0 for y in self.closed.get('stated') or {} if y not in self.locked}
        for r in self.kept.get(self.year or 0, {}).values():
            for y, a in r['by'].items():
                if y not in self.locked and y != self.year:
                    out[y] = out.get(y, 0.0) + a
        return out

    def answers_kept(self) -> Dict[str, Any]:
        """`carry_back_kept`, for the lock: the answers for the years with no lock that the year's
        own lock keeps and its record still rests on, {year: a total, or by year}. The rows show
        them only where the record leaves them something to meet, and the next close compares its
        entries with them (`_changed`; TJ-6611). And `earlier_from_lock`: {claimed year: the
        `earlier` amount that lock keeps, where the entries have none of it}, to say."""
        said: Dict[int, Any] = {**(self.closed.get('stated') or {}),
                                **(self.closed.get('stated_to') or {})}
        out = {'carry_back_kept': {
            str(y): {str(t): M.shown(a, 2) for t, a in v.items()} if isinstance(v, dict)
            else M.shown(v, 2) for y, v in sorted(said.items())
            if y not in self.locked} if self.closed.get('claims_met') else {},
            'earlier_from_lock': {str(c): M.shown(a, 2) for c, a in self.from_lock.items()
                                  if c in self.reach}}
        return {k: kept for k, kept in out.items() if kept}

    def own_to(self, doc: Dict[str, Any]) -> Dict[str, float]:
        """Where the project year's carry-back goes, as its close records it: the row's,
        cut to the loss the estimate has left."""
        year = self.year or 0
        return _year_figures(doc, year, self.carried_in, self.claimed.get(year))[
            'carried_back_to'] or {}

    def _by_year(self, doc: Dict[str, Any], c: int) -> Dict[int, float]:
        """{loss year: what its T1A carried back to `c`}: a record's, else the row's."""
        year = self.year or 0
        out = {**self.took.get(c, {}), **{
            y: a for y, a in self.recorded.get(c, {'by': {}})['by'].items() if y < year}}
        for r in doc['rows']:
            to = self.own_to(doc) if r['year'] == year else r.get('carried_back_to') or {}
            if c < r['year'] <= year and to.get(str(c), 0.0) > 0.005:
                out.setdefault(r['year'], to[str(c)])
        return out

    def earlier_of(self, doc: Dict[str, Any],
                   own: Optional[Dict[int, float]] = None) -> Dict[str, float]:
        """{claimed year: what the losses of the years before it met}, for the claims
        in doubt, where `doc` is what happened (`own`: the project year's part, as its
        entry names it)."""
        by = {c: {**self._by_year(doc, c), **({self.year: own.get(c, 0.0)} if own else {})}
              for c in self.doubt}
        return {str(c): M.shown(max(0.0, a - math.fsum(by[c].values())), 2)
                for c, a in self.doubt.items()}

    def record(self, doc: Dict[str, Any], unchecked: Set[int],
               absent: Iterable[int] = ()) -> Dict[str, Any]:
        """`claims_met`, for the lock: {claimed year: {claimed, earlier, YEAR: what
        its T1A carried back}} as the ledger settled it. Not in it: a claim in doubt
        that no year here met whole, or one a rebuilt year met with no lock and no
        answer behind it. Nothing of this year rests on those, and a later one asks. A
        part left that a year in `absent` can have met is `open`: this year's figures
        don't rest on it, or its own entry settled them, and a later one asks (TJ-6611).
        `told`: the `earlier` amount the person gave, for a close on a changed answer."""
        left = _claims_left(doc, self.year or 0, self.own_to(doc))
        out = {}
        for c in self.reach:
            by, rest = self._by_year(doc, c), left.get(c, 0.0)
            gap = rest + self.waiting.get(c, 0.0)
            told = set(self.recorded.get(c, {'by': ()})['by'])
            if (c in self.doubt and rest > 0.005) or unchecked & set(by) - told:
                continue
            met = max(0.0, self.amount(c) - rest - math.fsum(by.values()))
            out[str(c)] = {'claimed': M.shown(self.claimed[c], 2), _CB.EARLIER_KEY: M.shown(met, 2),
                           **{str(y): M.shown(a, 2) for y, a in sorted(by.items())},
                           **({_CB.TOLD_KEY: M.shown(self.told[c], 2)} if c in self.told else {}),
                           **({_CB.OPEN_KEY: M.shown(gap, 2)}
                              if gap > 0.005 and any(y > c for y in absent) else {})}
        return out

    def read_whole(self, doc: Dict[str, Any], nets: Dict[int, Dict[str, float]]
                   ) -> Dict[str, Any]:
        """`claims_read_whole`: {claimed year: {claimed, applied, could}} for the claims
        the fold gives to the claimed year's own return with no lock and no answer behind
        it, where the project year has a loss left that a T1A could have carried there
        (`could`, at most). A claim that is part return, part T1A looks the same, so it is
        said and not asked (TJ-6612)."""
        year, rows = self.year or 0, {r['year']: r for r in doc['rows']}
        left = max(0.0, -((nets.get(year) or {}).get('net') or 0.0)) - math.fsum(
            self.own_to(doc).values())
        out = {}
        for c in self.reach:
            row = rows.get(c, {})
            own = row.get('claimed_applied', 0.0) - row.get('carried_back', 0.0)
            if (c not in self.locked and c not in self.said and c not in self.recorded
                    and min(own, left) > 0.005):
                out[str(c)] = {'claimed': M.shown(self.claimed[c], 2), 'applied': M.shown(own, 2),
                               'could': M.shown(min(own, left), 2)}
        return out

    def read_empty(self, doc: Dict[str, Any], nets: Dict[int, Dict[str, float]],
                   told: Iterable[int], left_out: Iterable[int]) -> Dict[str, List[int]]:
        """`years_read_empty`: {year: the claimed years} for the years between a claimed
        year and the project year with no lock and no taxable sale here, whose T1A is read as none
        while the project year's loss meets the claim. An export can be missing, so it is
        said; the books say no loss, so it is not asked (TJ-6611). `told`: the years a
        carry-back is stated for; `left_out`: those with a sale of unknown cost, which has
        its own warning."""
        met = [int(c) for c, a in self.own_to(doc).items() if a > 0.005]
        known = {*self.locked, *told, *left_out, *(
            y for y, n in nets.items() if n.get('dispositions') or abs(n.get('net') or 0.0) > 0.005)}
        out = {str(y): [c for c in met if self.told_to(c) < y]
               for y in range(min(met, default=self.year or 0) + 1, self.year or 0)
               if y not in known}
        return {y: cs for y, cs in out.items() if cs and self.year not in told}

    def grown_over(self, doc: Dict[str, Any]) -> Dict[str, Any]:
        """`claims_grown`: {claimed year: {at_close, now, carried_back: what this
        year's close carried back in all, carried_back_to: the years that went to,
        where more than one is in reach}} for the claims whose growth since that
        close `doc` has this year's loss meet."""
        was, to = self.closed.get('back_to') or {}, self.own_to(doc)
        return {str(c): {'at_close': M.shown(a, 2), 'now': M.shown(self.claimed[c], 2),
                         'carried_back': M.shown(self.closed.get('carried_back') or 0.0, 2),
                         **({'carried_back_to': {str(t): v for t, v in was.items()}}
                            if was and len(self.reach) > 1 else {})}
                for c, a in self.grown.items()
                if to.get(str(c), 0.0) > was.get(c, 0.0) + 0.005}


# What a year between can have moved and still not stop a close: a few cents (a cent off
# is fine, the owner's rule).
_GAP_LEAST = 0.05


def _opening_gap(year: int, carried_in: float, nets: Dict[int, Dict[str, float]],
                 who: _WhoMet, told: Dict[int, float], rows: List[Dict[str, Any]],
                 asked: bool, left_out: Iterable[int] = ()) -> Dict[str, Any]:
    """What the years between the lock the project year opens from and that year can have
    done to its balance, by their rows or claims here: the opening is the lock's, and holds
    nothing of theirs (TJ-6610). {} with no such year. `years`: {year: {applied: the most its
    return can have used} or {lost: what of its loss no T1A is known to have carried back}},
    not one whose return is known to have applied nothing (its claim is 0, or `earlier` says
    so) or to have carried its whole loss back (`told`: an entry, or the answer a close
    recorded, as far as the claims can hold it). `opening_gap`, which stops the close: {lock,
    balance, years, unclaimed (those with a gain and no claim typed), whole (those whose
    whole loss the claims can hold)}.

    Not where the years leave the balance as it was: a loss they had is applied to a gain by
    a return or by a T1A, and the claims say both, so with a claim typed under each gain it
    can reach the fold's balance (`rows`; not while a question is open, `asked`) is the
    year's opening whichever did it. Nor in a year already closed on that balance
    (`_WhoMet.closed_on`), which reads as it did before.
    That rests on the claims, so it is said: `opening_since`, for the note (lib/carry_back
    `opening_note`), has {lock, balance, years, whole} then; with `unseen`, the years these
    books hold no result of, and `unknown_cost`, those of them with a sale of unknown cost."""
    if not who.last or who.last >= year - 1 or abs(
            M.of(who.locked[who.last]) - M.of(carried_in)) > 0.005:
        return {}
    between = range(who.last + 1, year)
    net = {y: (nets.get(y) or {}).get('net') or 0.0 for y in between}
    most, years = max(0.0, who.locked[who.last]), {}
    fold = {r['year']: r for r in rows if r['year'] in between}
    room = {y: math.fsum(who.free.get(c, 0.0) for c in range(y - 3, y)) for y in between}
    for y in between:
        # Its claim is what its return applied and later T1As met: the return's part
        # is known only where the person said it.
        used = min(most, who.said.get(y, who.claimed.get(y, max(0.0, net[y]))))
        # An entry counts as far as the claims had room for it, or the fold took it:
        # the rest of it went to no claim, so the loss is in no balance.
        lost = max(0.0, -net[y]) - min(told.get(y, 0.0), max(
            (fold.get(y) or {}).get('carried_back') or 0.0, room[y]))
        if lost > _GAP_LEAST:
            years[str(y)] = {'lost': M.shown(lost, 2)}
            most += lost
        elif used > _GAP_LEAST:
            years[str(y)] = {'applied': M.shown(used, 2)}
    ways = {'unclaimed': [y for y in between if 'applied' in years.get(str(y), {})
                          and y not in who.claimed],
            'whole': [y for y in between if 'lost' in years.get(str(y), {}) and y not in told
                      and room[y] >= -net[y] - _GAP_LEAST]}
    found = {'lock': who.last, 'balance': M.shown(carried_in, 2)}
    if years:
        found.update(years=years, **{k: v for k, v in ways.items() if v})
        # What the fold has left going into a year: with none, its gain applied none.
        into = {y: next((fold[k]['carryforward_balance'] for k in range(y - 1, who.last, -1)
                         if k in fold), carried_in) for y in ways['unclaimed']}
        if asked or any(v > _GAP_LEAST for v in into.values()) or not fold or abs(
                fold[max(fold)]['carryforward_balance'] - carried_in) > _GAP_LEAST:
            if not who.closed_on(carried_in):
                return {'opening_gap': found}
            found = {k: found[k] for k in ('lock', 'balance')}
    cost = [y for y in between if y in set(left_out) and who.claimed.get(y, 1.0) > 0.005]
    return {'opening_since': {**found, 'unseen': [
        y for y in between if y in cost or not (nets.get(y) or {}).get('dispositions')
        and abs(net[y]) <= 0.005], **({'unknown_cost': cost} if cost else {})}}


def _nobody_closed(doc: Dict[str, Any], told: Dict[int, float], year: int,
                   opens: Optional[float], nets: Dict[int, Dict[str, float]], who: _WhoMet,
                   asked: bool, left_out: Iterable[int]) -> Dict[str, Any]:
    """What the ledger `doc` says of the years nobody closed, on the carry-backs `told`: the
    opening's (`_opening_gap`; `opens` is the balance a lock gave, None with none) and the
    claims' (`_WhoMet.read_empty`)."""
    empty = who.read_empty(doc, nets, told, left_out)
    return {**(_opening_gap(year, opens, nets, who, told, doc['rows'], asked, left_out)
               if opens is not None else {}),
            **({'years_read_empty': empty} if empty else {})}


def _kept(locks: Dict[int, Dict[str, Any]]) -> Dict[int, Dict[int, Dict[str, Any]]]:
    """{lock year: {claimed year: its `claims_met` record}}, every year's part as its
    own lock has it, where there is one: that lock can have been closed since."""
    met = {y: i['claims_met'] for y, i in locks.items() if i.get('claims_met')}
    return {y: {c: {
        'claimed': r['claimed'],
        'earlier': (r['earlier'] if (locks.get(c) or {}).get('applied') is None
                    else min(r['claimed'], locks[c]['applied'])),
        'by': {k: a for k in range(c + 1, y + 1)
               if (a := met.get(k, {}).get(c, r)['by'].get(k, 0.0)) > 0.005}}
        for c, r in recs.items()} for y, recs in met.items()}


def _met_by(rec: Dict[str, Any]) -> float:
    """What of a claim was met by the close that wrote `rec` (`_WhoMet.record`)."""
    return rec['earlier'] + math.fsum(rec['by'].values())


def _earlier_checked(c: int, mine: float, claim: float, lock: int,
                     records: Optional[float]) -> None:
    """Refuse an `earlier` entry above its claim, or one that is not what `lock`
    `records` (None: nothing)."""
    if mine > claim + 0.005:
        why = f"more than the {M.shown(claim, 2):,.2f} of [carryover] claimed {c}"
    elif records is not None and abs(mine - records) > 0.01:
        why = f"but {lock}'s close-year lock records {M.shown(records, 2):,.2f}"
    else:
        return
    _refuse_stated(
        f"[carryover] carried_back's `{_CB.EARLIER_KEY}` says losses of the years before {c} met "
        f"{M.shown(mine, 2):,.2f} of its claim, {why}: correct that entry in taxjson.toml"
        + (f", or close {lock} again on the right one (`tjs close-year --force` in its project)"
           if mine <= claim + 0.005 else ""))


def _same_figures(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Whether two `_year_figures` are one: the carry-back, the loss carried
    forward, and the years the carry-back goes to."""
    to_a, to_b = a.get('carried_back_to') or {}, b.get('carried_back_to') or {}
    return (abs(a['carried_back'] - b['carried_back']) <= 0.005
            and abs(a['carryforward'] - b['carryforward']) <= 0.005
            and all(abs(to_a.get(k, 0.0) - to_b.get(k, 0.0)) <= 0.005
                    for k in set(to_a) | set(to_b)))


class _Said:
    """The answers to what a Canadian ledger can't tell, and which of them it
    takes: [carryover] carried_back's entries (`stated`: {year: total}, a
    by-target entry's sum included; `stated_to`: {year: {earlier year:
    amount}}), the answers earlier closes recorded (`lock_stated`: {year:
    (amount, that lock's year)}; `lock_to`: ({year: (split, that lock's year)},
    {locked year: its own carry-back by year})).

    An entry answers a question: it is used where the ledger asks about its
    year (`take`), noted as no longer needed where a lock or the books say the
    same or nothing rests on it, and refused where it contradicts them, a
    recorded answer, or what that year could carry back (`others`,
    `check_rows`). A recorded answer is the same person's figure: it answers
    where the project has no entry of its own, so a question is asked once
    along a chain of years, and an entry that differs from it is refused,
    naming both. A lock's own `carried_back_to` is the record of that return
    and always stands. The project year's by-target entry says how its own
    carry-back is split (the owner's rulings of 2026-11-21 and 2026-11-23;
    backlog TJ-1574, TJ-4880, TJ-4882, TJ-4886).

    `use`: the totals in force for years with no lock; `in_force`: the splits
    the fold follows; `to_said`: {year: ("entry" or "lock", the lock's year)}
    for each of those; `from_lock`: {year: the lock whose answer is in use}."""

    def __init__(self, year: Optional[int], stated: Dict[int, float],
                 stated_to: Dict[int, Dict[int, float]],
                 lock_stated: Optional[Dict[int, Tuple[float, int]]], lock_to: Any,
                 carried: Dict[int, Any], locked_back: Dict[int, float],
                 who: Optional["_WhoMet"] = None) -> None:
        self.year, self.stated, self.stated_to = year, stated, stated_to
        self.who = who if who is not None else _WhoMet(year, {}, {}, {})
        self.recorded = dict(lock_stated or {})
        self.recorded_to, self.own_to = lock_to or ({}, {})
        self.carried, self.locked_back = carried, locked_back
        self.use: Dict[int, float] = {}
        self.from_lock: Dict[int, int] = {}
        self.in_force: Dict[int, Dict[int, float]] = {
            y: dict(to) for y, to in self.own_to.items()}
        self.to_said: Dict[int, Tuple[str, Optional[int]]] = {
            y: ('lock', y) for y in self.own_to}
        self.notes: Dict[int, str] = {}
        self.assumed: Dict[int, float] = {}
        self.own_total, self.several = 0.0, False

    def own_settles(self, q: Dict[str, Any], build: Any) -> bool:
        """Whether the project year's own entry answers `q`, where another loss can have
        met part of a claim: what it carried back is then on file, whatever the years
        before it did. Those with no answer are read as the books show, or, where that
        leaves the entry no room, as carrying nothing back (`assumed`). Refused where no
        reading allows it, or where it doesn't say who met the rest (TJ-6557)."""
        year = self.year
        if year not in self.stated or q['room'] is None:
            return False
        total, to = self.stated[year], self.stated_to.get(year)
        if total > q['room'] + 0.005:
            _refuse_own(year, total, to, 0.0, q['room'])
        for low in ({}, {y: v for y, v in q['low'].items() if y not in self.use}):
            doc = build({**self.use, **low, **({} if to else {year: total})},
                        to={year: to} if to else None)
            if abs(_Readings.back(doc, year) - total) <= 0.005:
                self.assumed = low
                break
        if (q['asked'] or {}).get('before_books'):
            said = self.answered()      # (their own `earlier` entries stay in the line)
            line = _CB.answer_line({**said, str(year): to or total or "0", _CB.EARLIER_KEY: {
                **said.get(_CB.EARLIER_KEY, {}), **self.who.earlier_of(doc, to)}})
            _refuse_stated(
                f"[carryover] carried_back says what {year} carried back, and not what met the rest "
                f"of claimed {_CB.years_text(sorted(self.who.doubt))}. As these books read: {line}. "
                + _CB.EARLIER_TEXT)
        if to is None and q['split'] and len(self.who.reach) > 1:
            return False    # an amount doesn't say which years an earlier T1A left
        self.several = q['several']
        if to:
            self.in_force[year], self.to_said[year] = to, ('entry', None)
        else:
            self.use[year] = total
        return True

    def _put(self, y: int, to: Dict[int, float], how: str, lock: Optional[int]) -> None:
        self.in_force[y], self.to_said[y] = dict(to), (how, lock)
        if y not in self.carried:
            self.use[y] = math.fsum(to.values())

    def _against_records(self, y: int) -> None:
        """Refuse a by-target entry that differs from a recorded answer, or
        from the total its year's lock records."""
        mine = self.stated_to[y]
        total = math.fsum(mine.values())
        rec_to, rec = self.recorded_to.get(y), self.recorded.get(y)
        if rec_to is not None and not _same_to(mine, rec_to[0]):
            _refuse_stated(
                f"[carryover] carried_back says {y} carried back "
                f"{_by_year(mine)}, but {rec_to[1]}'s close-year lock "
                f"records your answer {_by_year(rec_to[0])} for it "
                f"(carry_back_stated_to): correct that entry in taxjson.toml, or "
                f"close {rec_to[1]} again on the right one (`tjs close-year --force` "
                f"in its project)")
        if rec_to is None and rec is not None and abs(total - rec[0]) > 0.005:
            _refuse_stated(_differs_from_record(y, total, rec))
        locked = float(self.locked_back.get(y) or 0.0)
        if y in self.carried and abs(total - locked) > 0.005:
            _refuse_stated(
                f"[carryover] carried_back says {y} carried back "
                f"{_by_year(mine)}, "
                f"but {y}'s close-year lock records {M.shown(locked, 2):,.2f}: the "
                f"entry says which years that went to; make its amounts add up to "
                f"it in taxjson.toml")

    def take(self, q: Dict[str, Any]) -> bool:
        """Take the entries and recorded answers for the years `q` (a
        `_Readings.question`) asks about; whether any was new. A total answers
        for a year with no lock; a split by target year, for any year."""
        amount = set(q['asked']['years']) if q['asked'] else set()
        split = set(q['split']['years']) if q['split'] else set()
        new = False
        for y in sorted(amount | split):
            if y in self.use or y in self.in_force or y == self.year:
                continue        # (the project year's: `_own_split_checked`)
            total_ok = y not in self.carried and (y in amount or y in q['free'])
            rec_to, rec = self.recorded_to.get(y), self.recorded.get(y)
            if y in self.stated_to:
                self._against_records(y)
                self._put(y, self.stated_to[y], 'entry', None)
            elif y in self.stated and total_ok:
                said = (math.fsum(rec_to[0].values()), rec_to[1]) if rec_to else rec
                if said is not None and abs(self.stated[y] - said[0]) > 0.005:
                    _refuse_stated(_differs_from_record(y, self.stated[y], said))
                if rec_to:      # the years that answer named stand
                    self._put(y, rec_to[0], 'lock', rec_to[1])
                self.use[y] = self.stated[y]
            elif rec_to is not None:
                self._put(y, rec_to[0], 'lock', rec_to[1])
                self.from_lock[y] = rec_to[1]
            elif rec is not None and total_ok:
                self.use[y], self.from_lock[y] = rec
            else:
                continue
            new = True
        return new

    def others(self, first: Dict[str, Any], final: Dict[str, Any],
               known: Dict[str, Any], moves: Any) -> Optional[int]:
        """The entries no question took: refused where they name the project
        year or a later one (a by-target entry for the project year is its own
        split: `_own_split_checked`) or contradict a lock, the books or an
        answer a close recorded (asked about here or not: the record stands),
        else noted as no longer needed (`notes`). Never without folding it:
        `moves(y)` says whether the entry for `y`, folded, changes the project
        year's figures; one that does is an answer to a question the ledger did
        not think to ask, and is taken (the year returned, for the caller to
        ask again; None when none was). `first`: the question with no answer in
        use; `known`: the ledger then."""
        year = self.year
        self.notes = {}
        asking = set(final['split']['years']) if final['split'] else set()
        for y, v in sorted(self.stated.items()):
            if y in self.use or self.to_said.get(y, ('', None))[0] == 'entry':
                continue
            if y == year:
                continue
            if year is None or y > year:
                _refuse_stated(
                    f"[carryover] carried_back names {y}, a year after the "
                    f"project year: its carry-back is what `tjs carryover` "
                    f"computes in its own project; remove that entry from taxjson.toml")
            mine, own = self.stated_to.get(y), self.own_to.get(y)
            if mine is not None and own is not None and not _same_to(mine, own):
                _refuse_stated(
                    f"[carryover] carried_back says {y} carried back "
                    f"{_by_year(mine)}, but {y}'s close-year lock "
                    f"records {_by_year(own)} (carried_back_to): "
                    f"remove that entry from taxjson.toml")
            rec_to, rec = self.recorded_to.get(y), self.recorded.get(y)
            if mine is not None and own is None:
                self._against_records(y)
            elif mine is None and (rec_to or rec) is not None:
                said = (math.fsum(rec_to[0].values()), rec_to[1]) if rec_to else rec
                if abs(v - said[0]) > 0.005:
                    _refuse_stated(_differs_from_record(y, v, said))
            # A year with no row and no lock: these books don't hold it.
            moot = y in first['free'] or (y not in self.carried and not any(
                r['year'] == y for r in known['rows']))
            # The answer a close recorded stands, whatever the rows here can show:
            # a later project seldom holds that year's sales (TJ-6559).
            on_record = y not in self.carried and (rec_to or rec) is not None
            shows = (float(self.locked_back.get(y) or 0.0) if y in self.carried
                     else _Readings.back(known, y))
            by = (f"{y}'s close-year lock records" if y in self.carried
                  else "the books and the lock after it show")
            if not moot and not on_record and abs(v - shows) > 0.005:
                _refuse_stated(
                    f"[carryover] carried_back says {y} carried back "
                    f"{M.shown(v, 2):,.2f}, but {by} {M.shown(shows, 2):,.2f}: the "
                    f"line answers `tjs carryover` only where it can't tell; remove "
                    f"that entry from taxjson.toml")
            # Nothing here rests on it, but a later year's claims can: taken, so that the
            # lock keeps the answer (TJ-6559).
            if own is None and (mine is not None or y not in self.carried) and (moves(
                    y, v, mine) or moot and any(c < y for c in self.who.reach) and next((
                        r['carried_back'] for r in moves(y, v, mine, rows=True)
                        if r['year'] == y), 0.0) >= v - 0.005):
                if on_record:
                    self._as_recorded(y, v, mine, moves, None)
                elif mine is not None:
                    self._put(y, mine, 'entry', None)
                else:
                    self.use[y] = v
                return y
            if y in asking:
                continue    # a total: the question still open says what it needs
            self.notes[y] = (
                f"[carryover] carried_back's entry for {y} is no longer needed: "
                + (f"nothing of {year} rests on it" if moot else
                   f"{by} the same" if mine is None or own is not None else
                   f"{by} the same in all, and nothing of {year} rests on which "
                   f"years it went to")
                + "; it can be removed from taxjson.toml")
        return self._unasked_records(known, moves)

    def _unasked_records(self, known: Dict[str, Any], moves: Any) -> Optional[int]:
        """Take an answer a close recorded for a year whose row here shows less, or
        that has none (a later project seldom holds the older exports): nothing
        asks about it, and the claim it met would be met again. What the claims
        listed here leave of it is all it can say. The year, None when none was
        (TJ-6559)."""
        for y in sorted(set(self.recorded) | set(self.recorded_to)):
            if y in self.use or y in self.in_force or y in self.carried or y in self.stated:
                continue
            to, lock = self.recorded_to.get(y, (None, 0))
            total, lock = (math.fsum(to.values()), lock) if to is not None else self.recorded[y]
            if total - _Readings.back(known, y) <= 0.005 or not moves(y, total, to):
                continue
            self._as_recorded(y, total, to, moves, lock)
            return y
        return None

    def _as_recorded(self, y: int, total: float, to: Optional[Dict[int, float]],
                     moves: Any, lock: Optional[int]) -> None:
        """Put a recorded answer in use, as far as the claims listed here and
        still open leave it: one the project no longer lists is not its matter."""
        row = next(r for r in moves(y, total, to, rows=True) if r['year'] == y)
        if to is not None:
            got = row.get('carried_back_to', {})
            self._put(y, {t: min(a, got.get(str(t), 0.0)) for t, a in to.items()},
                      'entry' if lock is None else 'lock', lock)
        self.use[y] = row['carried_back']
        if lock is not None:
            self.from_lock[y] = lock

    def _recorded_shown(self, r: Dict[str, Any], met: Set[int]) -> None:
        """Say whose figure a row's carry-back is where a close recorded the answer
        and `claims_met`, so nothing asks about it here: the lock the project year
        writes keeps that answer too."""
        y = r['year']
        to, at = self.recorded_to.get(y, ({}, 0))
        total, lock = self.recorded.get(y, (math.fsum(to.values()), at))
        if (total > 0.005 and y not in self.use and y not in self.in_force
                and y not in self.carried and abs(r['carried_back'] - total) <= 0.005
                and any(int(t) in met for t in r.get('carried_back_to') or {})):
            if to:
                r.update(carried_back_to_said='lock', carried_back_to_in_lock=lock)
            else:
                r.update(carried_back_stated=r['carried_back'], carried_back_stated_in_lock=lock)

    def check_rows(self, ledger: Dict[str, Any], settled: bool, met: Set[int]) -> None:
        """Mark the rows whose carry-back is the person's figure, and refuse
        an answer above what its year could carry back: in all, or (`settled`:
        no question is open, so every earlier split is on record) to one of
        the years it names."""
        for r in ledger['rows']:
            y = r['year']
            how, lock = self.to_said.get(y, (None, None))
            got = r.get('carried_back_to', {})
            self._recorded_shown(r, met)
            took = self.who.on_file.get(y, {})
            if 0.005 < self.use.get(y, 0.0) - r['carried_back'] <= math.fsum(took.values()) + 0.005:
                _refuse_stated(_beside_locks(y, self.use[y], r['carried_back'], took))
            if how is not None and lock != y and settled:
                for t, a in sorted(self.in_force[y].items()):
                    if a - got.get(str(t), 0.0) > 0.005:
                        _refuse_stated(_no_room(y, t, a, got.get(str(t), 0.0), lock))
            if y in self.use:
                if self.use[y] - r['carried_back'] > 0.005:
                    _refuse_stated(
                        (f"{self.from_lock[y]}'s close-year lock records your "
                         f"answer that" if y in self.from_lock
                         else "[carryover] carried_back says")
                        + f" {y} carried back "
                        f"{M.shown(self.use[y], 2):,.2f}, more than the "
                        f"{M.shown(r['carried_back'], 2):,.2f} of [carryover] claimed "
                        f"amounts a {y} loss could meet (those under the 3 "
                        f"years before it, not yet met): "
                        + (f"say what {y} carried back under [carryover] "
                           f"carried_back in taxjson.toml, and close "
                           f"{self.from_lock[y]} again on it"
                           if y in self.from_lock else
                           "correct that entry in taxjson.toml"))
                r['carried_back_stated'] = r['carried_back']
                if y in self.from_lock:
                    r['carried_back_stated_in_lock'] = self.from_lock[y]
                if y == self.year and self.several and got:
                    r['carried_back_split'] = 'oldest_first'
            if how is not None and y != self.year or how == 'entry':
                r['carried_back_to_said'] = how
                if lock is not None:
                    r['carried_back_to_in_lock'] = lock

    def answered(self) -> Dict[str, Any]:
        """The answers in use, as the line that keeps them writes them: {year:
        total, or {earlier year: amount}}. A lock's own record is not one."""
        out: Dict[str, Any] = {str(y): M.shown(v, 2) for y, v in self.use.items()}
        out.update({str(y): {str(t): M.shown(a, 2) for t, a in sorted(to.items())}
                    for y, to in self.in_force.items() if self.to_said[y][1] != y})
        if self.who.said:
            out[_CB.EARLIER_KEY] = {str(c): M.shown(a, 2) for c, a in self.who.said.items()}
        return dict(sorted(out.items()))


def _by_year(to: Dict[int, float]) -> str:
    """A carry-back and the years it went to, for a message: "40.00 to 2021",
    "60.00 to 2020 (40.00) and 2021 (20.00)"."""
    return f"{M.shown(math.fsum(to.values()), 2):,.2f}{_CB.went_to(to)}"


def _same_to(a: Dict[int, float], b: Dict[int, float]) -> bool:
    return all(abs(a.get(t, 0.0) - b.get(t, 0.0)) <= 0.005 for t in set(a) | set(b))


def _differs_from_record(y: int, mine: float, rec: Tuple[float, int]) -> str:
    return (f"[carryover] carried_back says {y} carried back "
            f"{M.shown(mine, 2):,.2f}, but {rec[1]}'s close-year lock "
            f"records your answer {M.shown(rec[0], 2):,.2f} for it "
            f"(carry_back_stated): correct that entry in taxjson.toml, or "
            f"close {rec[1]} again on the right one (`tjs close-year "
            f"--force` in its project)")


def _beside_locks(y: int, said: float, left: float, took: Dict[int, float]) -> str:
    """Why an answer for a year with nothing here can't stand beside the locks after it:
    `took` {year: what its T1A carried back to the same claims}. One of the two is wrong,
    and the balance carried in rests on those locks (TJ-6611)."""
    one, names = len(took) == 1, _CB.years_text(sorted(took))
    return (f"[carryover] carried_back says {y} carried back {M.shown(said, 2):,.2f}, but "
            f"{names}'s close-year {'lock' if one else 'locks'} carried back "
            f"{M.shown(math.fsum(took.values()), 2):,.2f} to the same [carryover] claimed amounts, "
            f"which leaves {M.shown(left, 2):,.2f} for {y}: correct that entry in taxjson.toml, "
            f"or, if it is right, close {names} again with it first (`tjs close-year --force` in "
            f"{'its project' if one else 'their projects'})")


def _no_room(y: int, t: int, said: float, room: float, lock: Optional[int]) -> str:
    """Why a split by target year can't be: `y` is said to have carried `said`
    back to `t`, where only `room` of the claim under `t` was left to meet."""
    return ((f"{lock}'s close-year lock records your answer that {y} carried "
             if lock is not None else f"[carryover] carried_back says {y} carried ")
            + f"{M.shown(said, 2):,.2f} back to {t}, more than the "
            f"{M.shown(room, 2):,.2f} of the [carryover] claimed amount under {t} "
            f"that a {y} loss could meet (what the carry-backs before it left of "
            f"it): "
            + (f"say what {y} carried back under [carryover] carried_back in "
               f"taxjson.toml, and close {lock} again on it" if lock is not None
               else f"correct the entry for {y}, the one for an earlier year, or "
                    f"`claimed`, in taxjson.toml"))


def _own_split_checked(said: _Said, build: Any, readings: _Readings) -> None:
    """The project year's own entry where nothing of it is in question: it says
    which of the years in reach its carry-back goes to, the amount the ledger's
    own (the claims in reach no earlier loss met, as far as the loss left goes).
    Any other amount is refused, naming both. Checked once the earlier years are
    settled, against the fold that uses their answers, and only then put in
    force: an entry in force while the earlier years' readings are compared
    would cap every one of them to its own total (backlog TJ-4882)."""
    year = said.year
    if year is None or year not in said.stated:
        return
    own, total = said.stated_to.get(year), said.stated[year]
    fold = build(said.use)
    base = readings.figures(fold)['carried_back']
    if abs(total - base) > 0.005:
        _refuse_own(year, total, own, base, base, [
            r['year'] for r in fold['rows'] if year - 3 <= r['year'] < year
            and r['carried_back'] > 0.005 and r['year'] not in said.carried
            and r['year'] not in said.in_force],
            {y: a for y, a in said.who.own_answers().items() if y not in said.stated})
    if own is not None:
        said.in_force[year], said.to_said[year] = dict(own), ('entry', None)


def _refuse_own(year: int, total: float, to: Optional[Dict[int, float]], least: float,
                most: float, rebuilt: Any = (), kept: Optional[Dict[int, float]] = None) -> None:
    """Refuse the project year's own entry, with what the ledger finds. `rebuilt`:
    the years whose carry-back these books give, with no record of where it went:
    another target there leaves the project year another amount. `kept`: the answers for
    earlier years taken from the year's own lock, which no entry repeats or changes."""
    mine = _by_year(to) if to is not None else f"{M.shown(total, 2):,.2f}"
    one = most - least <= 0.005
    room = (f"{M.shown(most, 2):,.2f}" if one else
            f"between {M.shown(least, 2):,.2f} and {M.shown(most, 2):,.2f}")
    _refuse_stated(
        f"[carryover] carried_back says {year} carries back {mine}, but "
        f"{year} carries back {room}: the [carryover] claimed "
        f"amounts under the 3 years before it that no earlier loss met, as "
        f"far as the loss it has left goes"
        + ("" if one else "; a loss from before these books can have met the rest")
        + ". The entry for the project year says "
        + ("which years that goes to: make its amounts add up to "
           if to is not None else "how much went back: make it ")
        + f"{room} in taxjson.toml" + (", or remove it" if one else "")
        + (f"; or say beside it, in `{_CB.EARLIER_KEY}`, what losses of the years before "
           f"a claimed one met of its claim, if less than these books read"
           if one and total > most + 0.005 else "")
        + ("; or say first, beside it, which years "
           + " and ".join(map(str, rebuilt)) + " carried back to, if not as these "
           "books read" if rebuilt else "")
        + ("; or say beside it what " + " and ".join(
            f"{y} carried back, if not the {M.shown(a, 2):,.2f} that {year}'s own lock keeps "
            f"as your answer" for y, a in sorted(kept.items())) if kept else ""))


def _canada_ledger(args: argparse.Namespace, nets: Dict[int, Dict[str, float]],
                   claimed: Dict[int, float], carried: Dict[int, Any],
                   locked_back: Dict[int, float], locked_applied: Dict[int, float],
                   own_year: Optional[int], locked_opening: Dict[int, float],
                   typed_opening: Optional[Dict[int, float]] = None,
                   lock_stated: Optional[Dict[int, Tuple[float, int]]] = None,
                   lock_to: Any = None,
                   locks: Optional[Dict[int, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """carryover: Canada's ledger, with what it can't tell (`_Readings`) and
    the person's answers (`_Said`). `typed_opening`: {lock year: the opening
    its lock took from [estimate] other_losses}; --carried-in /
    --carried-in-typed: the balance the estimate takes into the project year,
    and whether the person gave it. [carryover] carried_back answers a question
    per year: used where the ledger asks, noted as no longer needed where a
    lock or the books now say the same or nothing rests on it, refused where
    it contradicts them or is more than the year could carry back (the owner's
    ruling of 2026-11-21; backlog TJ-1574, TJ-4880). A balance the person gave
    refuses no entry (`_Readings.not_in_nets`; TJ-4886). `lock_stated` and
    `lock_to` (`_recorded_answers`, `_recorded_splits`): the answers earlier
    closes recorded and the locks' own carry-backs by target year. `locks`:
    every lock's figures, for who met each claim (`_WhoMet`). The answers
    are taken a question at a time: one answer can open the next question (a
    total says how much a year carried back, and which claimed years it went
    to can still matter: `_Readings._orders`; TJ-4882). No entry is set aside
    unfolded: one that changes the project year's figures is taken
    (`_Said.others`)."""
    year, carried_in = args.project_year, getattr(args, 'carried_in', None)
    stated, stated_to, earlier = _stated_backs(args)
    typed = dict(typed_opening or {})
    if year is not None and carried_in is not None and getattr(args, 'carried_in_typed', False):
        typed[year] = carried_in
    who = _WhoMet(year, claimed, {**{y: {'carried': v} for y, v in carried.items()},
                                  **(locks or {})}, earlier, stated, carried_in,
                  stated_to, [y for y, n in nets.items() if n.get('dispositions')
                   and (locks or {}).get(y, {}).get('had_rows', True)],
                  getattr(args, 'row_years', ()), year in typed)
    said = _Said(year, stated, stated_to, lock_stated, lock_to, carried, locked_back, who)

    def build(given: Dict[int, float], opening: Any = locked_opening,
              to: Optional[Dict[int, Dict[int, float]]] = None,
              probe: bool = False, shut: Optional[Dict[int, float]] = None,
              done: Optional[Dict[int, float]] = None) -> Dict[str, Any]:
        """The fold on the answers in use; `to`: more splits to follow (a
        reading `_Readings._orders` tries, an entry `moves` folds); `probe`:
        with what the sales left out can move (`_left_out_moves`), the final
        ledger's; `shut`: {claimed year: the part of its claim the project year's
        row can't meet}; `done`: what of its own claim is met, whatever the rows
        show."""
        totals = {**given, **{y: math.fsum(t.values()) for y, t in said.in_force.items()
                              if y not in carried or y == own_year}}
        return build_canada_ledger(
            nets, claimed, carried, locked_back, locked_applied, own_year=own_year,
            through_year=year, locked_opening=opening, stated=totals,
            back_to={**said.in_force, **(to or {})},
            met={**who.met, **({year: done} if done and year is not None else {})},
            met_before=who.met_before, forward=who.forward, later=who.later,
            out_of_reach={**who.shut, **({year: shut} if shut and year is not None else {})},
            back_caps=({year: max(0.0, -(nets.get(year, {}).get('net') or 0.0))}
                       if who.loose and year is not None else None),
            left_out=getattr(args, 'left_out_years', None) if probe else None,
            reopen=getattr(args, 'reopen_locks', None) if probe else None)

    def moves(y: int, total: float, to: Optional[Dict[int, float]], rows: bool = False) -> Any:
        """Whether an answer for `y`, folded, changes the project year's figures
        (`rows`: the rows with it)."""
        with_it = build({**said.use, **({} if y in carried else {y: total})},
                        to={y: to} if to is not None else None)
        return with_it['rows'] if rows else not _same_figures(
            readings.figures(build(said.use)), readings.figures(with_it))

    readings = _Readings(build, year, carried, locked_opening, typed, carried_in,
                         claimed, locked_back, said.in_force, who)
    first = final = readings.question({})
    known = build({})
    while True:
        while said.take(final):
            final = readings.question(said.use)
        if said.others(first, final, known, moves) is None:
            break
        final = readings.question(said.use)
    from taxjson.lib.out import note as _note
    told = {**{y: math.fsum(to.values()) for y, (to, _at) in said.recorded_to.items()},
            **{y: a for y, (a, _at) in said.recorded.items()}, **stated}
    out_of_nets = getattr(args, 'left_out_years', None) or ()

    def rests(doc: Dict[str, Any], on: Dict[int, float]) -> Dict[str, Any]:
        return _nobody_closed(doc, on, year or 0, None if year in typed else carried_in, nets, who,
                              bool(final['asked'] or final['split']), out_of_nets)
    for y, text in said.notes.items():
        # (one that `rests` on it was called removable, and its removal stopped the close: TJ-6610)
        doc = build(said.use)
        if rests(doc, told) == rests(doc, {k: a for k, a in told.items()
                                           if k != y or k in said.recorded or k in said.recorded_to}):
            _note(text)
    done: Dict[int, float] = {}
    answered = said.own_settles(final, build)
    if answered:
        final = {**final, 'asked': None, 'split': None}
    settled = not (final['asked'] or final['split'])
    if settled and not answered:
        _own_split_checked(said, build, readings)
    if year is not None and year in claimed and carried_in is not None and year not in carried:
        # The balance the estimate takes in meets the year's own entry, though it
        # is not in these books (TJ-6580).
        _row = next((r for r in build(said.use)['rows'] if r['year'] == year), {})
        done[year] = min(claimed[year], carried_in, max(0.0, _row.get('net_gain') or 0.0))
    ledger = build({**said.assumed, **said.use}, probe=True, done=done)
    if done.get(year or 0):
        # (the part no row's balance met: the opening's)
        _row = next(r for r in ledger['rows'] if r['year'] == year)
        _row['claimed_applied'] = M.shown(_row['claimed_applied'] + (
            ledger.get('claims_met_elsewhere') or {}).get(str(year), 0.0), 2)
    said.check_rows(ledger, settled, set(who.recorded))
    if settled and who.reach:
        met = who.record(ledger, set(readings.unchecked(said.use)) - set(stated),
                         set(readings.absent(said.use, own=False)) - set(stated))
        ledger.update({'claims_met': met} if met else {})
        ledger.update(who.answers_kept())
        grown = {} if year in stated else who.grown_over(ledger)
        if grown:
            ledger['claims_grown'] = grown
    left = rests(ledger, told)
    if not settled:
        left.pop('years_read_empty', None)
    whole = (who.read_whole(ledger, nets) if settled and 'opening_gap' not in left
             and year not in stated else {})
    ledger.update({**left, **({'claims_read_whole': whole} if whole else {})})
    off = readings.not_in_nets(ledger, said.use)
    for h in off:
        # Whose figures they are, for the sentence: a balance typed when an
        # earlier year was closed, answers read from a lock (a later project
        # has neither in its taxjson.toml).
        if h['into'] != year:
            h['carried_in_lock'] = h['into']
        asked = [said.from_lock.get(y) for y in said.use if y < h['into']]
        if asked and all(k is not None for k in asked):
            h['answered_in_lock'] = max(k for k in asked if k is not None)
    if off:
        ledger['carried_in_not_in_nets'] = off
    held = readings.before_books(ledger, said.use)
    if held:
        ledger['carried_in_before_books'] = held
    if final['asked']:
        ledger['carry_back_cant_tell'] = {**final['asked'], 'answered': said.answered()}
    elif final['split']:
        ledger['carry_back_split_cant_tell'] = {**final['split'],
                                                'answered': said.answered()}
    return ledger


def _carryover_rows(args: argparse.Namespace, ledger: Dict[str, Any],
                    seeded: Dict[int, Dict[str, Any]], country: Any, slip_by: Dict[int, float],
                    engine_net: Dict[int, float], filed_net: Any,
                    lock_info: Dict[int, Dict[str, Any]], filed: Dict[int, float]) -> None:
    """carryover: the rows marked against the project year (those before
    it rebuilt, those after it partial, the balance stopping there) and
    against the filed figures (a row its lock seeds, or one that
    differs from its lock)."""
    if args.project_year is not None:
        # R1-279: a year before the project's is rebuilt from THIS
        # project's books — opening *_start.tt lots plus whatever
        # prior-year exports sit in inputs/ — and can be partial even
        # when the history starts earlier (a start lot dated 2023 hid
        # a 2024 row that held 52k of a filed 731k).
        ledger['project_year'] = args.project_year
        for r in ledger['rows']:
            r['prior_year'] = (r['year'] < args.project_year
                               and r['year'] not in seeded)
            # A row after the project year holds only the trades this
            # project's inputs happen to carry into it (a few January
            # rows): partial, no T1A suggestion, and the carryforward
            # stops at the project year (audit A2-0665).
            if r['year'] > args.project_year:
                r['after_project_year'] = True
                if 'carryback_candidates' in r:
                    r['carryback_candidates'] = []
        done = [r for r in ledger['rows']
                if r['year'] <= args.project_year]
        if len(done) < len(ledger['rows']):
            last = done[-1] if done else None
            ledger['final_year'] = args.project_year
            if country == 'canada':
                ledger['final_carryforward'] = (
                    last['carryforward_balance'] if last else 0.0)
            else:
                st = last['st_carryover'] if last else 0.0
                lt = last['lt_carryover'] if last else 0.0
                ledger.update(final_st_carryover=st,
                              final_lt_carryover=lt,
                              final_carryforward=M.shown(st + lt, 2))
    for r in ledger['rows']:
        y = r['year']
        if slip_by.get(y):
            r['slip_gains'] = M.shown(slip_by[y], 2)
        if y in engine_net:
            # NET GAIN(LOSS) is the RETURN row; the rebuild's own total
            # beside it (TJ-0208).
            r['net_source'] = ('filed_return' if filed_net is not None
                               and y == args.project_year else 'return_row')
            r['engine_net_gain'] = M.json_money(engine_net[y], 2)
        if y in seeded:
            sd = seeded[y]
            r.update(from_lock=True, filed_lock=sd['path'],
                     filed_source=sd['source'],
                     filed_realized=M.shown(sd['figure'], 2),
                     rebuilt_net_gain=M.shown(sd['rebuilt'], 2))
            if sd.get('opening_stale'):
                r['opening_stale'] = dict(sd['opening_stale'])
            if abs(sd['rebuilt'] - sd['figure']) > 0.01:
                from taxjson.lib.out import note as _note
                _note(f"{y}: the ledger uses the filed figure "
                      f"{M.shown(sd['figure'], 2):,.2f} from {sd['path']}",
                      details=_dl([f"{LOCK_SOURCE_TEXT[sd['source']]}; this "
                               f"project's books rebuild "
                               f"{M.shown(sd['rebuilt'], 2):,.2f} for {y}"
                               + ("" if sd['had_rows'] else
                                  " (no disposition of that year here)")
                               + " — a year before the project year is "
                                 "rebuilt from opening lots and whatever "
                                 "prior exports are in inputs/, so the "
                                 "lock is what " + _authority(country)
                               + " is built on."]))
            if (country == 'usa' and sd.get('filed_totals_gain') is not None
                    and abs(sd['filed_totals_gain'] - sd['figure']) > 0.01):
                from taxjson.lib.out import warn as _warn
                _warn(f"{y}: {sd['path']} records "
                      f"{M.shown(sd['filed_totals_gain'], 2):,.2f} filed with another "
                      f"tool, which has no short/long-term split",
                      details=_dl([f"The ledger uses the lock's own Part "
                                   f"I/II split ({M.shown(sd['figure'], 2):,.2f}) — "
                                   f"enter the filed carryover with "
                                   + ("[carryover] claimed"
                                      if args.claims_in_project
                                      else "--claimed")
                                   + " if they differ."]))
            continue
        if y in lock_info:
            info = lock_info[y]
            fig, src, where = info['figure'], info['source'], info['path']
        elif y in filed:
            fig, src, where = filed[y], 'realized', f"filed/{y}.json"
        else:
            continue
        net = float(r.get('net_gain') or 0.0) - slip_by.get(y, 0.0)
        if src == 'realized' and y in engine_net:
            # The lock's realized is the engine total rounded once:
            # like with like, not the RETURN row's cents (TJ-0208).
            net = M.exact_total((engine_net[y],))
        r['filed_realized'] = M.shown(fig, 2)
        r['filed_source'] = src
        # The return's lines are rounded per row; the ledger is not.
        tol = 0.01 if src == 'realized' else max(
            0.01, 0.005 * int(r.get('dispositions') or 0))
        if abs(net - fig) > tol:
            r['differs_from_filed'] = True
            from taxjson.lib.out import warn as _warn
            _warn(f"{y}: the ledger's net {M.shown(net, 2):,.2f} differs from the "
                  f"filed lock's {M.shown(fig, 2):,.2f}",
                  details=_dl([f"{LOCK_SOURCE_TEXT[src]}"
                           + (", as filed with another tool"
                              if src == 'filed_totals' else "")
                           + f" ({where}). This ledger recomputes "
                           f"every year with this project's settings ("
                           + ("tax_date" if country == 'usa' else
                              "option premium timing and "
                              "option_grant_timing_since, tax_date")
                           + "); the lock is what was filed and what "
                           + _authority(country) + " is built on — check "
                           "the settings or use `tjs check-filed`."]))


def _manual_year(t: Dict[str, Any], req: GainsRequest) -> Optional[int]:
    """The tax year of an unknown-cost disposition the ledger leaves out, by
    the project's date basis; None for a date that names none."""
    d = str(t.get('date_settle' if req.effective_tax_date() == 'settle' else 'date')
            or t.get('date') or '')
    return int(d[:4]) if d[:4].isdigit() else None


def _left_out_years(manual: List[Dict[str, Any]], req: GainsRequest,
                    args: argparse.Namespace, lock_info: Dict[int, Any]
                    ) -> Tuple[Set[int], Dict[int, Dict[int, List[int]]]]:
    """(the years of the unknown-cost sales the ledger leaves out whose result
    can still reach a figure, the locks to fold again as their re-close would
    be: {lock year: {claim year: sale years}}) for `_left_out_moves`. A year
    before the project year a lock seeds is its lock's, unless that lock
    records that its split was locked past such a sale (`carry_back_incomplete`,
    read as `incomplete` and `incomplete_claims`): then that lock is reopened,
    and the years it names that the books still leave out count (backlog
    TJ-1487). The project year's own sales don't count when --filed-net gives
    its net (lib/carry_back `filed_left_out` spares it on a lock's own filed
    figure too). A sale with no year is lib/carry_back's to count
    (`split_left_out`)."""
    py = args.project_year
    sold = {y for y in (_manual_year(t, req) for t in manual) if y is not None}
    reopen = {y: {c: sorted(set(ys) & sold) for c, ys in (info.get('incomplete_claims') or {}).items()
                  if set(ys) & sold}
              for y, info in lock_info.items()
              if py is not None and y < py and info.get('carried') is not None
              and set(info.get('incomplete') or ()) & sold}
    years = {y for y in sold
             if not (py is not None and y < py and y in lock_info and y not in reopen)
             and not (y == py and args.filed_net is not None)}
    return years, reopen


def _carryover_manual(manual: List[Dict[str, Any]], req: GainsRequest,
                      ledger: Dict[str, Any]) -> None:
    """carryover: the unknown-cost dispositions the ledger leaves out,
    listed, their years marked incomplete, and a warning."""
    if manual:
        # Machine-readable too (TJ-0323): each excluded disposition
        # (`excluded_unknown_cost`), and the years whose nets lack them
        # (`incomplete_years`; each such row `incomplete: true`).
        excl: List[Dict[str, Any]] = []
        for t in manual:
            g = GainRow(t)
            excl.append({
                'year': _manual_year(t, req),
                'date': t.get('date'), 'symbol': t.get('symbol'),
                'account': t.get('account'),
                'qty': abs(float(g.quantity or 0.0)),
                'proceeds': M.shown(float(g.proceeds or 0.0), 2)})
        ledger['excluded_unknown_cost'] = excl
        _inc = sorted({e['year'] for e in excl if e['year'] is not None})
        ledger['incomplete_years'] = _inc
        for r in ledger['rows']:
            if r['year'] in _inc:
                r['incomplete'] = True
        from taxjson.lib.out import warn as _warn
        _warn(f"{len(excl)} disposition(s) with an unknown cost (no "
              f"purchase in your files) are EXCLUDED from the ledger"
              + (f" ({', '.join(str(y) for y in _inc)})" if _inc else ""),
              details=_dl(["See manual_reporting_required in the gains "
                           "output; their years' nets are incomplete "
                           "until resolved."]))


def _carryover_check_args(args: argparse.Namespace) -> Tuple[bool, Union[int, Any]]:
    """carryover: the arguments refused before any book is read (the
    other country's flags, a currency that is not the return's, no
    books, a missing file, claims given twice or a claimed file that
    does not exist); the timing note."""
    refuse_foreign_flags(args, "taxjson-carryover")
    # Standalone runs default to close timing while a Canada project
    # uses grant timing: say so, as taxjson-gains does (R1-177, A2-0677).
    from taxjson.bin.taxjson_gains import _timing_default_note
    _timing_default_note(args, "taxjson-carryover")
    from taxjson.lib.country import base_currency_problem, home_currency
    if args.base_currency in (None, ""):
        args.base_currency = home_currency(args.country)
    # A Canada ledger in USD feeds T1A / line 25300 in the wrong
    # currency (audit A2-0351; t1135 refuses the same).
    _bp = base_currency_problem(args.country, args.base_currency)
    if _bp:
        emit_line(f"taxjson-carryover: error: --base-currency "
                  f"{args.base_currency}: "
                  + _bp.replace("[settings] base_currency is", "the books are")
                   .replace('set base_currency', 'pass books converted to')
                  , file=sys.stderr)
        return True, EXIT_INPUT

    if not args.files and not args.crypto:
        # A crypto-only project gives its books as --crypto only: fed
        # positionally they lost the US no-wash pass (US-WASH-13; audit
        # A2-0146, A2-0411, A2-0412).
        emit_line("taxjson-carryover: error: give at least one base book "
                  "(FILE or --crypto FILE)", file=sys.stderr)
        return True, EXIT_INPUT
    for p in args.files + args.crypto + args.sheltered:
        if not p.exists():
            _out.put(f"taxjson-carryover: no such file: {p}", file=sys.stderr)
            return True, EXIT_INPUT
    if args.claimed is not None and args.claimed_year:
        _out.put("taxjson-carryover: give the claimed amounts once — "
                 "--claimed FILE or --claimed-year YEAR=AMOUNT, not both",
                 file=sys.stderr)
        return True, EXIT_INPUT
    if args.claimed is not None and not args.claimed.exists():
        _out.put(f"taxjson-carryover: no such file: {args.claimed}",
                 file=sys.stderr)
        return True, EXIT_INPUT
    return False, None


def _carryover_locks(args: argparse.Namespace, crypto_loaded: List[Any],
                     transactions: List[Any]) -> Tuple[
        bool, Union[int, Any], Any, Any, Any, Any, Any, Any]:
    """carryover: the filed-year locks read (each year's figure, record
    and balance; a malformed YEAR=PATH, an unreadable lock or one for
    another year refused), and Canada's crypto books folded in."""
    country = args.country
    # Filed-year locks: a year before the project year is rebuilt from
    # this project's books and may be partial (a later project holds
    # last year only as a start .tt), so the ledger takes what the lock
    # says was FILED — the return CRA's balance is built on (A2-0121,
    # A2-0338, A2-0666). The project year (and later) is compared.
    # Read before the gains run to compare filed figures with corrected
    # US wash-sale amounts. The adjustment stays in the replacement's
    # legal year; a filed difference needs review and cannot create a
    # later-year loss (US-WASH-22).
    lock_info: Dict[int, Dict[str, Any]] = {}
    lock_years: List[int] = []
    for item in args.filed_lock:
        try:
            y_s, lp = item.split("=", 1)
            y = int(y_s)
        except ValueError:
            _out.put(f"taxjson-carryover: --filed-lock expects YEAR=PATH, got "
                     f"{item!r}", file=sys.stderr)
            return True, EXIT_INPUT, None, None, None, None, None, None
        from taxjson.lib.filed_locks import file_year as _file_year
        if _file_year(Path(lp)) not in (None, y):
            # filed/2024.json given as 2021: the filed return of one
            # year taken for another's (backlog TJ-0904). A lock whose
            # own year field disagrees with its file name is damaged:
            # `tjs carryover` keys a prior_year_record by that field, so
            # the binding is the wrapper's, not the user's — say what
            # read_lock says (restore or re-close), not YEAR=PATH advice
            # (backlog TJ-1075).
            try:
                lock_figure(Path(lp), country)
            except LockUnreadable as exc:
                from taxjson.lib.out import error as _error
                _error(str(exc), prog="taxjson-carryover")
                return True, EXIT_FAILURE, None, None, None, None, None, None
            _out.put(f"taxjson-carryover: --filed-lock {item}: the lock is "
                     f"for {_file_year(Path(lp))}, not {y} — give it as "
                     f"{_file_year(Path(lp))}={lp}", file=sys.stderr)
            return True, EXIT_INPUT, None, None, None, None, None, None
        lock_years.append(y)
        try:
            info = lock_figure(Path(lp), country)
        except LockUnreadable as exc:
            if args.project_year is not None and y < args.project_year:
                # A year before the project year takes the lock's filed
                # figure and the balance it carried: dropping the lock
                # with a warning left the year out and printed a 0.00
                # carryforward at exit 0, where the estimate, amt,
                # handoff and close-year refuse the same lock
                # (2026-10-25 audit robustness#1, year-end#1). The
                # estimate's own words, one message (its last line is
                # what `tjs checklist` shows).
                from taxjson.lib.out import error as _error
                _error(str(exc), prog="taxjson-carryover")
                return True, EXIT_FAILURE, None, None, None, None, None, None
            # The project year (or a later one) is only compared with
            # its lock: the row stands, unchecked.
            from taxjson.lib.out import warn as _warn
            # A warning, not a refusal (backlog TJ-0069): the row is
            # this project's books either way — the lock gives it no
            # figure — and check-filed, the run and `tjs years`
            # report the damage itself.
            _warn(f"{y}: the filed-year lock {lp} could not be read or "
                  f"is damaged — the {y} row is not checked against the "
                  f"filed return",
                  details=_dl([f"{exc}", "`tjs check-filed` checks "
                               "the lock."]))
            continue
        if info.get('year') is not None and info['year'] != y:
            # A lock named anything (a prior_year_record) whose own
            # year is another (backlog TJ-0904).
            _out.put(f"taxjson-carryover: --filed-lock {item}: the lock "
                     f"records year {info['year']}, not {y} — give it as "
                     f"{info['year']}={lp}", file=sys.stderr)
            return True, EXIT_INPUT, None, None, None, None, None, None
        info['path'] = lp
        lock_info[y] = info
    # Every lock the wrapper names, readable or not: the pipeline's
    # --locked-year flags (filed_locks.locked_year_flags) do the same.
    locked_years = (tuple(sorted(set(lock_years))) if country == 'usa'
                    else ())
    # Their files: a basis add a lock's own row already has stays in
    # that sale, as the pipeline keeps it (backlog TJ-0463).
    locked_records = (tuple(str(i.split("=", 1)[1])
                            for i in args.filed_lock if "=" in i)
                      if country == 'usa' else ())
    crypto_txs = [t for txs in crypto_loaded for t in txs]
    if country == 'canada' and crypto_txs:
        # Symbol-global ACB pools: crypto symbols don't collide with
        # equity ones, so one blended run is equivalent to the
        # pipeline's separate crypto pass.
        transactions = transactions + crypto_txs
        crypto_txs = []
    return False, None, country, lock_info, locked_years, locked_records, crypto_txs, transactions


def _carryover_gains(args: argparse.Namespace, locked_years: Tuple[int, ...],
                     locked_records: Tuple[str, ...], country: Any, transactions: List[Any],
                     sheltered: List[Any],
                     crypto_txs: List[Any]) -> Tuple[bool, Union[int, Any], Any, Any, Any, Any]:
    """carryover: the engine run on the filing pipeline's basis, the
    yearly nets and the unknown-cost dispositions, with the US crypto
    books' no-wash pass added in."""
    # Match the FILING pipeline's basis exactly (2026-09 audit: the
    # ledger computed on a different basis than the return — US
    # multi-account books need per-account FIFO lots, and US crypto
    # loses §1091 entirely).
    # The run's request for the flags given (lib/pipeline `engine_request`:
    # the option timing, the transfer policy, the project's income dating
    # (a listed corporation's ROC on its pay date: CA-INC-DATE-ROC; audit
    # A2-0123, A2-0339, A2-0341), the ALLOWLOSS positions; FIFO per account
    # on a US book by the request's own default), with what the ledger
    # walks its own way named: every year in one walk of the taxable books
    # (`year=None`, `taxable=True`), no missing-history hint, and the locks
    # as --filed-lock names them.
    _own = dict(country=country, year=None, taxable=True, phantom_hint=False,
                locked_years=locked_years, locked_records=locked_records)
    req = engine_request(args, **_own)
    try:
        # `tjs carryover` is a filing command (cli/books_state): a walk the
        # solver did not converge on is refused (TJ-5656).
        results = run_gains_or_refuse(transactions, sheltered, req,
                                      "taxjson-carryover")
    except (TransferValidationError, _AmbiguousXferErr) as exc:
        emit_line(f"taxjson-carryover: error: {exc}", file=sys.stderr)
        return True, EXIT_FAILURE, None, None, None, None
    nets = yearly_nets(results, req.effective_tax_date(),
                       s1256=(country == 'usa'),
                       filed_gap=(country == 'canada'))
    # The unknown-cost dispositions every computation left out of the
    # nets (the equity run's and the US crypto pass's): the US crypto
    # pass's were dropped in silence (backlog TJ-0323).
    manual: List[Dict[str, Any]] = list(
        results.get('manual_reporting_required') or [])
    if crypto_txs:                       # USA crypto: no-wash pass
        # (the run's --no-wash on a US crypto book: pipeline/stages
        # `_wash_flags`)
        req_c = engine_request(args, no_wash=True, **_own)
        try:
            # (a filing command refuses; a no-wash pass has no solver
            # today, so this says nothing)
            res_c = run_gains(crypto_txs, sheltered, (), req_c,
                              unconverged=UNCONVERGED_REFUSE,
                              prog="taxjson-carryover")
        except (TransferValidationError, _AmbiguousXferErr) as exc:
            emit_line(f"taxjson-carryover: error: {exc}", file=sys.stderr)
            return True, EXIT_FAILURE, None, None, None, None
        for yr, vals in yearly_nets(
                res_c, req_c.effective_tax_date()).items():
            dst = nets.setdefault(yr, {})
            for k, v in vals.items():
                dst[k] = dst.get(k, 0.0) + v
        manual += list(res_c.get('manual_reporting_required') or [])
    return False, None, req, results, nets, manual


if __name__ == "__main__":
    sys.exit(main())
