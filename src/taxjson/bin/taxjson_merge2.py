#!/usr/bin/env python3
"""
taxjson_merge2.py

Combined pipeline tool. Replaces a chain like:

    taxjson-merge a.json b.json | taxjson-sort --dedup |
        taxjson-validate | taxjson-ticker-map - ticker.map |
        taxjson-convert-currency --to CAD --rates to_cad.csv

with a single invocation:

    taxjson-merge2 \\
        --sort --dedup --validate \\
        --map ticker.map \\
        --to CAD --rates to_cad.csv \\
        a.json b.json > a.base.json

Each stage runs only when its flag is set (or its input file is given),
in this fixed order: merge → sort/dedup → ticker-map → convert-currency →
validate (last so it sees the final shape that downstream tools will).
The pipeline is best-effort on validate: errors are printed to stderr but
don't halt the run, mirroring `taxjson-validate`'s own behaviour. Pass
`--validate-strict` to make any validation error fail the command.
"""

from taxjson.lib.stage_msg import emit_line
import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from taxjson.lib.cli_diag import guard_main
from taxjson.lib import sum_lines as SL
from taxjson.lib.tx_load import coerce_transaction_row, strip_json_comments
from taxjson.bin.taxjson_sort import (RenameDestinationConflict, deduplicate, drop_instants,
                                      rename_conflicts, sort_transactions,
                                      source_accounts_of, source_brokers_of,
                                      _row_line, source_lines_of, source_listings_of,
                                      tt_files_of)
from taxjson.lib.ticker_map_rules import merge_renames, bare_target_warnings
from taxjson.lib.map_file import load_map_file, parse_map_file
from taxjson.bin.taxjson_ticker_map import (apply_mapping, apply_drops,
                                            guard_option_listing_collisions)
from taxjson.lib.country import country_arg
from taxjson.lib.exchange_rates import load_exchange_rates
from taxjson.bin.taxjson_convert_currency import (abort_if_currency_uncovered,
                                                  emit_fallback_summary, emit_source_summary,
                                                  fallback_validation_issues,
                                                  load_rate_sources,
                                                  process_transactions as convert_transactions,
                                                  positive_rate, reset_fallback_tally,
                                                  resolve_default_rate, describe_default_rate)
from taxjson.bin.taxjson_validate import validate_transactions as _validate_dict_list
from taxjson.lib.corporate_timeline import normalize_symbol_new
from taxjson.lib.trade_cancel import (pair_cancellations, retained_fee,
                                      trade_cancel_what)
from taxjson.lib.corp_actions import drop_broker_cil_pairs
from taxjson.model import money as M
from taxjson.parsers.toolbox.descriptions import FILL_MARK_RE
from taxjson.lib import out as _out
from taxjson.lib.exit_codes import EXIT_FAILURE, EXIT_INPUT


def _duplicate_split_advice(rows, lines, kept=None) -> tuple[bool, str]:
    """(whether there is a line of the user's to delete, what to say) of the
    copies `rows` of one split, applied once. `lines` (`source_lines_of`)
    says which are .tt lines; None: not known, a .tt line assumed. `kept`:
    the date the split is applied on, where the copies' dates differ: a .tt
    line on it is the one applied, and is not to go (TJ-6315)."""
    if lines is None:
        return True, "delete the manual .tt SPLIT line."
    hand = [(t, n) for t in rows if (n := _row_line(t, lines)) is not None]
    names = ", ".join(f"{t.source} line {n}" for t, n in hand)
    if not hand:
        return False, "each row is a broker's."
    if len(hand) == len(rows):
        return True, f"keep one of the .tt lines ({names})."
    if kept and any(t.date == kept for t, _n in hand):
        return False, f"the date of the .tt line ({names})."
    return True, f"delete the .tt line ({names}): the broker's row books the split."


def warn_duplicate_splits(txs, conflicts=None, lines=None) -> int:
    """Say so when ONE account carries the same split twice — typically a
    broker parser that now books the event itself AND a manual .tt SPLIT
    line written as a workaround before it did. Identical rows (same
    symbol, date, ratio and rename target) are applied ONCE by the engines'
    split dedup, so this is a cleanup warning; rows for the same event with
    DIFFERENT ratios are all applied and would scale the pool twice.
    ATTENTION, for the console, where a .tt line of the user's (`lines`,
    `source_lines_of`) is one to delete (TJ-6315).
    Copies whose ratios differ only by rounding (2.333333 next to
    2.333333333), on the same date or within the split-date window, are
    one event applied once — said as ATTENTION, which `tjs run`
    echoes to the console (A2-0070).
    Rows with ratios that really differ are a validation ERROR when the
    caller passes a `conflicts` list (one (context, message) per event):
    one of them is false, so `run --strict` stops, the console says so
    and checklist run-clean is not done (A2-0040).
    Returns the number of duplicated events."""
    from taxjson.lib.corporate_timeline import (SPLIT_DATE_WINDOW_DAYS,
                                                split_ratios_close)
    groups = {}
    for t in txs:
        if t.action != 'SPLIT':
            continue
        key = (t.account, t.symbol, t.date,
               normalize_symbol_new(t.symbol, t.symbol_new))
        groups.setdefault(key, []).append(t)
    n = 0
    for (acct, sym, date, new), rows in sorted(groups.items()):
        if len(rows) < 2:
            continue
        n += 1
        ratios = sorted({M.units(float(r.quantity or 0), 9) for r in rows})
        tgt = f" -> {new}" if new else ""
        if len(ratios) == 1:
            mine, what = _duplicate_split_advice(rows, lines)
            emit_line(f"warning: {'ATTENTION: ' * mine}duplicate split: {sym}{tgt} "
                  f"x{ratios[0]:g} on {date} appears {len(rows)} times in "
                  f"account {acct} — applied ONCE; {what}")
        elif all(split_ratios_close(r, ratios[0]) for r in ratios):
            emit_line(f"warning: ATTENTION: split: {sym}{tgt} on {date} appears "
                  f"{len(rows)} times in account {acct} with ratios "
                  f"{ratios} that differ only by rounding — one event, "
                  f"applied ONCE; delete the manual .tt SPLIT line.")
        else:
            prod = 1.0
            for r in ratios:
                prod *= r
            msg = (f"conflicting splits: {sym}{tgt} on {date} in "
                   f"account {acct} has {len(rows)} SPLIT rows with "
                   f"different ratios {ratios} — EACH is applied "
                   f"(x{prod:g} in total); keep only the right one.")
            # ATTENTION + "split: " — `tjs run` echoes it.
            emit_line(f"warning: ATTENTION: split: {msg}")
            if conflicts is not None:
                conflicts.append((f"SPLIT {sym}{tgt} {date} ({acct})", msg))
    # The same event booked on two dates a few days apart (a .tt line on
    # the ex-date next to the broker's row): applied once, on the earlier
    # date, by the engines' split dedup.
    by_sec = {}
    for (acct, sym, date, new) in groups:
        by_sec.setdefault((acct, sym, new), []).append(date)
    for (acct, sym, new), dates in sorted(by_sec.items()):
        dates.sort()
        for i, d1 in enumerate(dates):
            for d2 in dates[i + 1:]:
                try:
                    gap = (datetime.strptime(d2, "%Y-%m-%d")
                           - datetime.strptime(d1, "%Y-%m-%d")).days
                except ValueError:
                    continue
                if gap > SPLIT_DATE_WINDOW_DAYS:
                    break
                r1 = [float(r.quantity or 0) for r in groups[(acct, sym, d1, new)]]
                r2 = [float(r.quantity or 0) for r in groups[(acct, sym, d2, new)]]
                pair = next(((a, b) for a in r1 for b in r2
                             if split_ratios_close(a, b)), None)
                if pair is None:
                    continue
                n += 1
                tgt = f" -> {new}" if new else ""
                exact = M.units(pair[0], 9) == M.units(pair[1], 9)
                mine, what = _duplicate_split_advice(
                    groups[(acct, sym, d1, new)] + groups[(acct, sym, d2, new)],
                    lines, kept=d1)
                head = (f"warning: {'ATTENTION: ' * mine}duplicate split:" if exact
                        else "warning: ATTENTION: split:")
                emit_line(f"{head} {sym}{tgt} is booked on {d1} (x{pair[0]:.9g}) "
                      f"and {d2} (x{pair[1]:.9g}) in account {acct} — one "
                      f"event, applied ONCE on {d1}; {what}")
    return n


def _refuse_rename_conflicts(txs: list[Any], sources: list[dict[str, Any]],
                             written: dict[int, tuple[Any, str, str]]) -> None:
    """Two rename rows of one holding (one account, one symbol as
    ticker.map maps it) on one day or within the split-date window that
    name different destinations as the map gives them: refused
    (RenameDestinationConflict, exit 2), each row named by its file and,
    for a .tt line, its line (the converter's metadata.source_lines), its
    own spelling beside it where the map changed it. Judged here, after
    the mapping and the dated renames, not in the dedup on the rows as
    read: two destinations the map makes one symbol are one rename (the
    engines apply it once), and two holdings the map makes one are one
    holding (backlog TJ-5283)."""
    lines = source_lines_of(s.get('original_metadata') for s in sources)
    conflicts = rename_conflicts(txs, lines=lines, written=written)
    if conflicts:
        raise RenameDestinationConflict(" ".join(conflicts))


def _ratio_digits(r: float) -> int:
    return len(f"{float(r):.15g}".replace("-", "").replace(".", ""))


def canonicalize_split_ratios(txs) -> int:
    """Copies of one split in one account whose ratios differ only by
    rounding (the broker's 2.333333333 and a hand-typed 2.333333) take
    the most precise ratio, so the engines' split dedup sees ONE event
    and no 0.0001-share residue is left by the rounded copy (A2-0070).
    Mutates the SPLIT rows in place; returns the number changed."""
    from datetime import datetime as _dt
    from taxjson.lib.corporate_timeline import (SPLIT_DATE_WINDOW_DAYS,
                                                split_ratios_close)
    by_sec = {}
    for t in txs:
        if t.action == 'SPLIT' and float(t.quantity or 0):
            by_sec.setdefault((t.account, t.symbol, normalize_symbol_new(
                t.symbol, t.symbol_new)), []).append(t)
    changed = 0
    for rows in by_sec.values():
        if len(rows) < 2:
            continue
        for a in rows:
            for b in rows:
                if a is b or not split_ratios_close(a.quantity, b.quantity):
                    continue
                try:
                    gap = abs((_dt.strptime(a.date[:10], "%Y-%m-%d")
                               - _dt.strptime(b.date[:10], "%Y-%m-%d")).days)
                except (TypeError, ValueError):
                    continue
                if gap > SPLIT_DATE_WINDOW_DAYS:
                    continue
                if _ratio_digits(b.quantity) > _ratio_digits(a.quantity):
                    a.quantity = float(b.quantity)
                    changed += 1
    return changed


def _pairing_core(description: str) -> str:
    """Normalized core of a dividend/withholding description, used to pair
    a DIVIDEND with its withholding TAX row.

    A broker writes the same event two ways — "<TICKER>(<ISIN>) Cash
    Dividend USD 0.555 per Share (Ordinary Dividend)" for the dividend and
    "... Cash Dividend USD 0.555 per Share - US Tax" for the withholding.
    Stripping the ISIN paren, the trailing " - <Tax...>" suffix and the
    trailing " (<qualifier>)" leaves a shared core, so a regular dividend
    and a Payment-in-Lieu on the same ticker/date don't cross-match.
    """
    # The parse's number of a row alike to another ("[fill #2]") first: it
    # ends the line, after the qualifier (TJ-6116).
    s = FILL_MARK_RE.sub('', description or '')
    s = re.sub(r'\([A-Z0-9]+\)', '', s, count=1)      # drop "(ISIN)"
    s = re.split(r'\s+-\s+', s)[0]                     # drop " - US Tax"
    s = re.sub(r'\s*\([^)]*\)\s*$', '', s)             # drop "(Ordinary Dividend)"
    return ' '.join(s.split()).upper()


def _fld(t, k, default=None):
    """A field of a row: a TaxTransaction (or any object) or a JSON
    dict alike."""
    if isinstance(t, dict):
        return t.get(k, default)
    return getattr(t, k, default)


def _set_fld(t, k, v) -> None:
    if isinstance(t, dict):
        t[k] = v
    else:
        setattr(t, k, v)


def _split_by_account(dlist, tlist):
    """[(dividends, taxes)] of one (symbol, date, description) group,
    one pair per account when every row names it: the project account
    (`account`), then the broker account (`source_account`, else
    `broker_account`). One account's withholding used to be shared
    with another account's same-day dividend (backlog TJ-0736). A row
    whose account is unknown keeps the pooled pairing of its level."""
    pairs = [(dlist, tlist)]
    for ident in (lambda t: _fld(t, 'account', '') or '',
                  lambda t: (_fld(t, 'source_account', '')
                             or _fld(t, 'broker_account', '') or '')):
        out = []
        for ds, ts in pairs:
            if not all(ident(t) for t in ds + ts):
                out.append((ds, ts))
                continue
            for name in dict.fromkeys(ident(t) for t in ts):
                sub_d = [d for d in ds if ident(d) == name]
                if sub_d:
                    out.append((sub_d, [t for t in ts if ident(t) == name]))
        pairs = out
    return pairs


def reconcile_dividend_tax(txs, rate=None):
    """Pair each DIVIDEND with its withholding TAX so both records are
    self-describing. Runs post-dedup, so every dividend and every
    withholding row appears exactly once.

      - DIVIDEND.net_amount becomes gross_amount minus the matched
        withholding. A dividend with no withholding row (typically a
        Canadian .TO holding) keeps net_amount equal to gross_amount, and
        one grossed from its net (`withholding_basis`) keeps its net.
      - each matched TAX row inherits the dividend's share count and a
        per-share withholding rate in `price` (in its own currency).

    Matching is on (symbol, date, description-core, withholding mark), so
    a regular dividend and a same-day Payment-in-Lieu reconcile
    independently, and so do a dividend whose gross and tax were inferred
    from its net (`withholding_basis`) and a same-day one with its own
    figures: a `.tt` file's lines have no description to keep them apart
    (backlog TJ-6177); and within that on the account when the rows name it
    (_split_by_account: two accounts' same-day dividends each keep
    their own withholding).
    Totals are unaffected: downstream tools read gross_amount for
    dividends and the TAX rows' net_amount — never DIVIDEND.net_amount.

    A withholding in another currency than its dividend (a .tt USD
    DIVIDEND with a same-day CAD TAX) is converted into the dividend's
    currency at its own date's rate — `rate(currency, day)`: one unit
    in a common currency, None when there is none — before it is
    netted; without a rate it is left out of the net, never subtracted
    unconverted (backlog TJ-0618). Rows are TaxTransaction objects or
    JSON dicts. Returns {"converted": TAX rows converted, "unconverted":
    [(symbol, date, TAX currency, DIVIDEND currency)] left out}."""
    divs = defaultdict(list)
    taxes = defaultdict(list)
    for t in txs:
        action = (_fld(t, 'action', '') or '').upper()
        key = (_fld(t, 'symbol'), _fld(t, 'date'),
               _pairing_core(_fld(t, 'description', '') or ''),
               str(_fld(t, 'withholding_basis', '') or ''))
        if action == 'DIVIDEND':
            divs[key].append(t)
        elif action == 'TAX' or (_fld(t, 'type', '') or '').lower() == 'tax':
            taxes[key].append(t)

    def _cur(t) -> str:
        return str(_fld(t, 'currency', '') or '').upper()

    converted = 0
    unconverted = []
    groups = []
    for key, dlist in divs.items():
        tlist = taxes.get(key)
        if tlist:
            groups.extend(_split_by_account(dlist, tlist))
    for dlist, tlist in groups:
        total_gross = sum(_fld(d, 'gross_amount', 0.0) or 0.0
                          for d in dlist)
        if total_gross <= 0:
            continue
        # Normally a 1:1 pairing; if a payment is split across rows,
        # apportion the withholding pro-rata by gross.
        for d in dlist:
            dcur = _cur(d)
            # Signed sum: TAX rows are positive = withheld (parsers
            # enforce it); a refund/reversal arrives NEGATIVE and must
            # NET against the charge rather than add to it — abs()
            # understated DIVIDEND.net_amount on any charge+refund pair.
            total_tax = 0.0
            for t in tlist:
                amount = _fld(t, 'net_amount', 0.0) or 0.0
                tcur = _cur(t)
                if tcur and dcur and tcur != dcur:
                    day = str(_fld(t, 'date', '') or '')[:10]
                    r_t = rate(tcur, day) if rate else None
                    r_d = rate(dcur, day) if rate else None
                    if not r_t or not r_d:
                        if d is dlist[0]:
                            unconverted.append((_fld(t, 'symbol'), day,
                                                tcur, dcur))
                        continue
                    amount = float(Decimal(str(amount)) * Decimal(str(r_t))
                                   / Decimal(str(r_d)))
                    if d is dlist[0]:
                        converted += 1
                total_tax += amount
            g = _fld(d, 'gross_amount', 0.0) or 0.0
            # A dividend grossed from its net (`withholding_basis`) keeps
            # the net it was grossed from: each has its own TAX row, and
            # sharing a day's tax out by gross moves it off the figures a
            # `.tt` line of it is checked by (TJ-6177).
            if not _fld(d, 'withholding_basis', ''):
                _set_fld(d, 'net_amount',
                         M.units(g - total_tax * (g / total_gross), 8))
        total_qty = sum(_fld(d, 'quantity', 0.0) or 0.0 for d in dlist)
        if total_qty > 0:
            for t in tlist:
                _set_fld(t, 'quantity', total_qty)
                # Signed: a refund row keeps its negative per-share rate.
                _set_fld(t, 'price',
                         M.units((_fld(t, 'net_amount', 0.0) or 0.0)
                                 / total_qty, 8))
    return {"converted": converted, "unconverted": unconverted}


def cancel_trade_pairs(txs):
    """Drop each marked trade cancellation (IB `Ca`) with the original it
    reverses; warn about one whose original is in none of the inputs (it
    stays booked as a reversing trade)."""
    partials: list = []
    overlaps: list = []
    kept, pairs, unmatched = pair_cancellations(txs, partials=partials,
                                                overlaps=overlaps)
    for orig, ca, red in partials:
        emit_line(f"note: the broker cancelled (Ca) {-ca.quantity:g} of the "
              f"{orig.symbol} order of {orig.quantity:g} @ {orig.price:g} "
              f"on {orig.date} (one execution); the order is booked as "
              f"{red.quantity:g}.")
    whole = {id(ca) for _o, ca, _r in overlaps}
    for orig, ca, red in overlaps:
        emit_line(f"note: the broker then cancelled (Ca) the whole "
              f"{orig.symbol} order of {orig.quantity:g} @ {orig.price:g} "
              f"on {orig.date}, which covers the execution cancelled "
              f"before: the order is removed in full (not "
              f"{red.quantity:g} left, and not cancelled twice).")
    for orig, _ca in pairs:
        if id(_ca) in whole:
            continue
        what = trade_cancel_what(orig.quantity, _ca.quantity)
        kf = retained_fee(orig, _ca)
        emit_line(f"note: dropped {what} {orig.symbol} trade of "
              f"{orig.quantity:g} @ {orig.price:g} on {orig.date} and "
              f"its broker cancellation (Ca) from another statement"
              + (f"; the commission the broker kept ({kf.net_amount:g} "
                 f"{kf.currency}) stays, a FEE row." if kf else "."))
    for ca in unmatched:
        emit_line(f"warning: {ca.symbol}: the broker cancelled (Ca) a trade "
              f"of {-ca.quantity:g} @ {ca.price:g} on {ca.date}, but the "
              f"original fill is in none of this account's inputs — the "
              f"cancellation stays booked as a reversing trade. Add the "
              f"statement holding the original (or remove both rows by "
              f"hand) so the pair nets out.")
    return kept


def _load_json_files(paths, require_inputs=False):
    """Read transactions from each path and concatenate. Missing files
    warn-and-skip (same behaviour as the legacy taxjson-merge) so a
    stale shell script with a long file list doesn't fail wholesale on
    the first missing optional input.

    When `require_inputs` is True (the orchestrated pipeline passes it),
    a missing file is FATAL too — those inputs are required, and a
    silent skip would emit a partial merge and understate gains.

    An EXISTING file that cannot be read (malformed JSON, no
    'transactions' list, a row the shared loader refuses) is always
    fatal: the old warn-and-skip turned a `#`-commented input into
    "error reading ... skipping" and an EMPTY merge at exit 0
    (stage-tools audit). Rows go through tx_load.coerce_transaction_row —
    the same funnel as load_transactions — so `#` comments, the
    qty→quantity alias and the type guards behave identically here.
    Returns (TaxTransaction list, sources)."""
    merged = []
    sources = []
    had_error = False
    fatal = False
    for p in paths:
        path = Path(p)
        if not path.exists():
            label = 'error' if require_inputs else 'warning'
            tail = '' if require_inputs else ', skipping'
            emit_line(f"{label}: {p} not found{tail}")
            had_error = True
            continue
        try:
            # utf-8-sig: a BOM is dropped (re-audit A2-1412).
            with path.open('r', encoding='utf-8-sig') as f:
                data = json.loads(strip_json_comments(f.read()))
        except Exception as e:
            emit_line(f"error: reading {p}: {e}")
            had_error = fatal = True
            continue
        txs = data.get('transactions', data) if isinstance(data, dict) else data
        if not isinstance(txs, list):
            emit_line(f"error: {p} has no 'transactions' list")
            had_error = fatal = True
            continue
        try:
            txs = [coerce_transaction_row(t, i, f"taxjson-merge2({p})")
                   for i, t in enumerate(txs)]
        except ValueError as e:
            emit_line(f"error: {e}")
            had_error = fatal = True
            continue
        merged.extend(txs)
        # Preserve each source's own metadata block — the legacy
        # taxjson-merge does this and downstream consumers (e.g. tools
        # surfacing the original brokerage id) rely on it. Dropping it
        # in merge2 silently breaks those callers.
        src_meta = data.get('metadata') if isinstance(data, dict) else None
        sources.append({
            'file': str(path),
            'count': len(txs),
            **({'original_metadata': src_meta} if src_meta else {}),
        })
    if require_inputs and had_error:
        emit_line("error: --require-inputs is set and one or more inputs were "
              "missing or unreadable; refusing to emit a partial merge.")
        sys.exit(EXIT_INPUT)                 # an unreadable input (A2-0164)
    if fatal:
        emit_line("error: one or more inputs exist but could not be read; "
              "refusing to emit a partial merge.")
        sys.exit(EXIT_INPUT)
    if paths and not sources:
        # Every input was missing: an empty merge at exit 0 is the
        # silent-empty-merge hazard in another costume.
        emit_line("error: none of the input files could be read; refusing "
              "to emit an empty merge.")
        sys.exit(EXIT_INPUT)
    return merged, sources


def _two_brokers_rows(txs, sources):
    """The corporate-action rows of an account whose events come from two
    brokers' exports, each stamped with its broker as its broker account for
    the duplicate-rows rule (taxjson_sort `plan_dedup`: rows of two broker
    accounts are never one row). The same holding at Questrade and at RBC
    gives one spin-off's rows twice, field for field, and the second were
    dropped as repeats: half the new shares were gone, and nothing said. A
    SPLIT is not stamped: it is one event, whoever holds the shares. `txs`
    in the order of `sources`, as `_load_json_files` gives them. -> the rows
    stamped; the caller takes the stamp off after the rule (a row written
    with it would read as of an account of its own)."""
    def broker(source):
        meta = source.get('original_metadata')
        return (str(meta.get('brokerage') or '') if isinstance(meta, dict)
                and meta.get('source') == 'taxjson-corp-actions' else '')
    if len({broker(s) for s in sources} - {''}) < 2:
        return []
    stamped, at = [], 0
    for s in sources:
        for t in txs[at:at + s['count']] if broker(s) else ():
            if t.action != 'SPLIT' and not t.source_account:
                t.source_account = f'corp:{broker(s)}'
                stamped.append(t)
        at += s['count']
    return stamped


def _two_accounts_rows(txs):
    """The rows a corporate action gives two accounts of one broker that hold
    as many shares each: taxjson-corp-actions `_tell_holdings_apart` marks
    the second's description (books read back from a `.tt` file are not its)."""
    given = [t for t in txs if t.corp_event_id
             and not str(t.source or '').lower().endswith('.tt')]
    marked = {(t.corp_event_id, t.date) for t in given
              if re.search(r' \(holding \d+\)$', t.description or '')}
    return [t for t in given if (t.corp_event_id, t.date) in marked
            and t.action != 'SPLIT' and (t.quantity or 0) >= 0]


def _say_two_brokers_rows(stamped, txs):
    """A note for each day's rows of `stamped` (`_two_brokers_rows`) that the
    duplicate-rows rule kept beside another broker's equal one (it marks
    their ids `<id>~<n>`), and for those of two accounts at one broker
    (`_two_accounts_rows`). A `.tt` line of `txs` that made up for the row an
    older release dropped now counts it twice: ATTENTION, naming the lines,
    for books that were right before (TJ-6429). So does an elected amount
    given for both brokers' holdings: each moves it; two accounts at one
    broker share it."""
    days = {}
    for t in [t for t in stamped if '~' in t.id] + _two_accounts_rows(txs):
        days.setdefault(t.date, []).append(t)
    for day, kept in sorted(days.items()):
        brokers = any('~' in t.id for t in kept)
        text = (f"the corporate action of {day} "
                f"({', '.join(sorted({t.symbol for t in kept}))}) has the same "
                f"rows {'at two brokers' if brokers else 'in two broker accounts'}"
                f": both are booked, one for each holding")
        amount = '' if not any(
            t.action == 'ADJUST' and t.net_amount for t in kept) else (
            " The amount saved for its election is moved at each broker: check "
            "that it is the amount for one holding." if brokers else
            " The amount saved for its election is moved once, shared by "
            "them: check that it is the amount for all of them.")
        hand = [h for h in txs
                if str(h.source or '').lower().endswith('.tt')
                and any(_same_by_hand(h, t, txs) for t in kept)]
        if hand:
            emit_line(f"warning: ATTENTION: dedup: .tt lines may count a "
                      f"holding twice: {'; '.join(map(_hand_line, hand))}. "
                      f"{text[0].upper()}{text[1:]}. Take out every .tt line "
                      f"that adds the second one by hand.{amount}")
        else:
            emit_line(f"note: {text} (a .tt line that adds the second "
                      f"holding by hand counts it twice).{amount}")


def _same_by_hand(h, t, txs):
    """Whether the hand-kept row `h` can be what made up for the corporate
    action's row `t`: its shares (the whole ones alone too), or its amount (a
    cost added by an ADJUST of its own too). Two accounts at one broker share
    the amount that each moved whole before: the sum of the event's rows like
    `t` in `txs` is then one too."""
    if h.symbol != t.symbol or h.date < _days_before(t.date, 45):
        return False
    if h.action == t.action == 'BUYSELL':
        low = int(t.quantity) if t.quantity >= 1 else t.quantity
        return low - 0.01 < h.quantity < t.quantity + 0.01
    if h.action not in (t.action, 'ADJUST'):
        return False
    amounts = [t.net_amount or 0]
    if '~' not in t.id:
        amounts.append(sum(abs(r.net_amount or 0) for r in txs if (r.quantity or 0) >= 0 and (
            r.corp_event_id, r.date, r.action, r.symbol)
            == (t.corp_event_id, t.date, t.action, t.symbol)))
    return any(a and abs(abs(h.net_amount or 0) - abs(a)) < 0.01 for a in amounts)


def _days_before(day, n):
    """The date `n` days before `day`, `day` itself where it is unreadable."""
    from datetime import date, timedelta
    try:
        return (date.fromisoformat(day) - timedelta(days=n)).isoformat()
    except ValueError:
        return day


def _hand_line(h):
    """A `.tt` row as `_say_two_brokers_rows` names it."""
    what = (f"{h.quantity:g}" if h.action == 'BUYSELL'
            else f"{h.net_amount or 0:.2f}")
    return f"{h.source} {h.date} {h.action} {h.symbol} {what}"


def _to_tax_transactions(items):
    """Coerce rows into TaxTransaction through the shared loader funnel
    (tx_load.coerce_transaction_row): `qty` alias, known-field filtering
    and the type/finite/date guards. Already-TaxTransaction items pass
    through. Raises ValueError on a malformed row."""
    return [coerce_transaction_row(item, i, "taxjson-merge2")
            for i, item in enumerate(items)]


def _hold_openings(args, txs):
    """(rows, held): the merged accounts' .tt `OPENING ... cost=unknown`
    lines among the rows as position rows (--incomplete-history; lib/
    missing_history `hold_declared_openings`), like any other from here
    on: the dated renames see the holding and move it (backlog TJ-5042),
    and the opening cut-off replaces a line dated on or before a snapshot
    as it replaces the earlier purchases (TJ-5007). Working rows only:
    `_release_openings` takes them out before the books are written (the
    stages that compute open each line the cut-off left in). A line that
    cannot be read ends the stage (exit 1)."""
    if not args.incomplete_history:
        return txs, {}
    from taxjson.lib.missing_history import (TtOpeningError,
                                             hold_declared_openings)
    try:
        return hold_declared_openings(txs, Path(args.incomplete_history))
    except TtOpeningError as e:
        emit_line(f"error: {e}")
        sys.exit(EXIT_FAILURE)


def _release_openings(txs, opening_cut, held):
    """The rows without the lines `_hold_openings` put among them, each
    line the cut-off left out said as ATTENTION (never in silence)."""
    if not held:
        return txs
    from taxjson.lib.missing_history import (release_declared_openings,
                                             replaced_opening_messages)
    from taxjson.lib.opening import ATTENTION_OPENING
    for msg in replaced_opening_messages(txs, opening_cut, held):
        emit_line(f"{ATTENTION_OPENING}{msg}")
    return release_declared_openings(txs, held)


# --- The second reading of Questrade split rows (TJ-5947) ---------------
# A block of its own: it reads a copy of the rows and the parse's evidence
# and says what it finds; nothing it does reaches the books.
def _say_questrade_split_readings(args: argparse.Namespace, txs: list[Any],
                                  sources: list[dict[str, Any]], cut: list[Any]) -> None:
    """The findings of the account's Questrade split rows read a second
    time (lib/questrade_split_readings; tax-logic CA-XLIST-02 / US-XLIST-02, backlog
    TJ-5947), written to `--split-findings` (the run, `tjs sum` and `tjs
    form-export` say them): on a deep copy, made only when a sidecar holds
    evidence; what the reused code prints is discarded; a fault of its
    own, an exception or an exit, is one finding that the check did not
    run, and the books are as they were. The findings file that cannot
    be written: its one line in this .diag, the exceptions' names only."""
    if not (args.split_readings and args.split_findings):
        return
    import contextlib
    import copy
    import io
    rid = _xlist_id(args.country)
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            from taxjson.bin.taxjson_sort import _RELABEL
            from taxjson.lib.questrade_split_readings import read_sidecars, readings, write_findings
            entries = read_sidecars(args.split_readings)
            write_findings(args.split_findings, readings(
                copy.deepcopy(txs), evidence=entries, map_file=args.map_file,
                to_base=bool(args.target_currency), country=args.country,
                lines=source_lines_of(s.get('original_metadata') for s in sources),
                cut=cut, unlabel=lambda i: _RELABEL.sub("", i)) if entries else [])
        return
    # Any fault of the check, taxjson's own error classes too (they derive
    # straight from Exception, raised by the base code it calls), and an
    # exit: the check must never stop or change the run.
    except (Exception, SystemExit) as e:   # noqa: BLE001 (the check must never stop or change the run)
        fault = {"head": _READINGS_FAILED.format(type(e).__name__, rid),
                 "detail": ["the books are booked as before; the cause:",
                            " ".join(str(e).split()) or type(e).__name__],
                 "lines": [], "to": ""}
    # The fault's finding, written by this block alone (the check's own
    # code may be what failed); a file that cannot be written: its line
    # here, the exceptions' class names only, never their text (a path or a
    # cause a .diag reader could take a line from, TJ-5947).
    try:
        from taxjson.lib.cli_diag import write_text_atomic
        write_text_atomic(Path(args.split_findings), json.dumps(
            {"kind": _FINDINGS_KIND, "findings": [fault]}, indent=1, sort_keys=True) + "\n")
    except OSError as e:
        from taxjson.lib.stage_msg import SPLIT_READING
        emit_line(SPLIT_READING + fault["head"]
                  + "\n  the findings could not be written: " + type(e).__name__)


# The findings file's kind (lib/questrade_split_readings FINDINGS_KIND).
_FINDINGS_KIND = "split_findings"
# The headline of a second reading that did not run: its exception's name,
# the rule's id (`_xlist_id`).
_READINGS_FAILED = "the Questrade split-row check did not run ({}); books as before ({})"


def _xlist_id(country: str) -> str:
    """The rule the second reading cites: CA-XLIST-02, US-XLIST-02 in a US
    project (the country read through lib/country)."""
    from taxjson.lib.country import is_usa
    from taxjson.rules import ids as R
    return R.US_XLIST_02 if is_usa(country) else R.CA_XLIST_02
# --- end of the second reading ------------------------------------------


@guard_main("taxjson-merge2")
def main():
    args = _parse_args()

    # --- Stage 1: merge ------------------------------------------------
    # _load_json_files already coerces every row to TaxTransaction via
    # the shared loader funnel, so the later stages see one shape.
    txs, sources = _load_json_files(args.files, require_inputs=args.require_inputs)

    # --- Stage 2: sort / dedup ----------------------------------------
    stamped = _two_brokers_rows(txs, sources)
    txs = _sort_dedup(args, txs, sources)
    for t in stamped:
        t.source_account = ''

    # --- Stage 2b: broker trade cancellations -------------------------
    # An IB `Ca` row whose original fill sits in ANOTHER statement of the
    # account (a 2026 statement cancelling a 2025 fill) survives the
    # parse as a marked cancellation leg; drop it with its original here
    # (lib/trade_cancel, audit R1-51). Always on: a no-op without marks.
    txs = cancel_trade_pairs(txs)
    # An s.86.1 spin-off's sale of a fraction paid in cash replaces the
    # broker parser's own pair for that cash (Questrade's $0 buy and its
    # sale; CA-CORP-05): the fraction is sold once. No-op without one.
    txs = drop_broker_cil_pairs(txs)

    # --- Stage 3a: the units held before the data, rows until 3b ------
    txs, held_openings = _hold_openings(args, txs)

    # --- Stage 3: ticker-map ------------------------------------------
    written: dict[int, tuple[Any, str, str]] = {}
    if args.map_file:
        mapped, written = _map_stage(args, txs)
        if mapped is None:
            return EXIT_FAILURE
        txs = mapped
    # After the map: a .tt line may name the symbol the map gives.
    _say_two_brokers_rows(stamped, txs)

    # --- Stage 3b: opening-balance cut-off -----------------------------
    # An OPENING snapshot replaces the account's earlier rows of its
    # symbols (lib/opening, CA-OPEN-03 / US-OPEN-03): on the mapped
    # symbols, so a renamed listing is the snapshot's own. Always on: a
    # no-op without OPENING rows.
    from taxjson.lib.opening import OpeningError, apply_opening_cutoff
    # The rows it leaves out, kept in the output's metadata: the cut-off
    # across accounts walks the whole history back (backlog TJ-1201).
    opening_cut = []
    try:
        txs = apply_opening_cutoff(
            txs, year=args.year, country=args.country,
            base_currency=(args.target_currency or None),
            tax_date=args.tax_date, cut=opening_cut)
    except OpeningError as e:
        emit_line(f"error: {e}")
        return EXIT_FAILURE
    txs = _release_openings(txs, opening_cut, held_openings)
    # (TJ-5947) reads; books nothing
    _say_questrade_split_readings(args, txs, sources, opening_cut)

    # Post-mapping (a DELETE'd or renamed row is judged as the engine will
    # see it): a holding renamed to two symbols is refused, one account
    # carrying the same split twice is said.
    _refuse_rename_conflicts(txs, sources, written)
    split_conflicts = []
    warn_duplicate_splits(txs, split_conflicts, source_lines_of(
        s.get('original_metadata') for s in sources))
    canonicalize_split_ratios(txs)

    # --- Stage 4: currency conversion ---------------------------------
    _stop, _rc, target_currency, fx_issues, txs = _convert_stage(args, txs)
    if _stop:
        return _rc

    # --- Stage 4.5: reconcile dividends with their withholding --------
    # Post-dedup and post-conversion: every dividend and withholding row
    # is unique and, with --to, in the target currency. Without --to (a
    # native-currency merge) a withholding in another currency than its
    # dividend has no rate here: it is left out of the dividend's net
    # (`tjs run` restates it with the run's rates; backlog TJ-0618).
    _rec = reconcile_dividend_tax(txs)
    for _sym, _day, _tcur, _dcur in _rec["unconverted"]:
        emit_line(f"note: {_sym} {_day}: the {_tcur} withholding is left "
                  f"out of the {_dcur} dividend's net_amount (no exchange "
                  f"rate in a merge without --to); the dividend's gross "
                  f"and the TAX row are unchanged.")

    # --- Stage 5: validate --------------------------------------------
    error_count = _validate_stage(args, txs, fx_issues, split_conflicts)

    # --- Emit ----------------------------------------------------------
    # In --validate-strict mode we bail BEFORE writing stdout when there
    # are errors. The old order (write, then exit 1) let shell redirects
    # capture bad JSON alongside the nonzero exit, so a CI step that
    # only checks `$?` would happily publish the file. Refusing to emit
    # makes "broken output" and "nonzero exit" the same observable.
    if args.validate_strict and error_count:
        emit_line(f"error: --validate-strict aborted output emit due to "
            f"{error_count} validation error(s) above.")
        sys.exit(EXIT_FAILURE)

    output = {
        'transactions': [t.to_dict() for t in txs],
        'metadata': {
            # No time stamp: the same inputs give the same bytes (TJ-4267).
            'sources': sources,
            'stages': [
                stage for stage, flag in [
                    ('sort', args.sort or args.dedup),
                    ('dedup', args.dedup),
                    ('ticker_map', bool(args.map_file)),
                    ('convert_currency', bool(target_currency)),
                    ('validate', args.validate or args.validate_strict),
                ] if flag
            ],
            **({'target_currency': target_currency} if target_currency else {}),
            **({'opening_cut': [t.to_dict() for t in opening_cut]}
               if opening_cut else {}),
        },
    }
    json.dump(output, sys.stdout, indent=2, sort_keys=True)
    # A live exact Doc: each line printed when it is added, as the
    # print() it replaces printed it.
    d = _out.Doc(exact=True, width_=0, live=True)
    d.blank()


def _map_stage(args: argparse.Namespace, txs: list[Any]
               ) -> tuple[Optional[list[Any]], dict[int, tuple[Any, str, str]]]:
    """merge2: stage 3, ticker.map applied (`--map`): its DELETE lines,
    its dated renames booked, its renames mapped. Returns the rows (None
    when a dated rename disagrees with the books: said, exit 1) and each
    rename row's own spelling before the map ({id(row): (row, symbol,
    symbol_new)}), which the refusal of a rename to two symbols names."""
    tmap = load_map_file(Path(args.map_file))
    # GLOBAL renames always apply; TOBASE/JOURNAL apply only when
    # converting to base (--to) — pre-conversion they'd merge
    # different-currency legs into one ACB pool.
    renames = merge_renames(tmap, to_base=bool(args.target_currency))
    # DELETE first, then rename — the same order as the standalone
    # taxjson-ticker-map (the crypto path). A DELETE line names the
    # broker's RAW symbol; mapping first meant `GLOBAL FOO BAR` +
    # `DELETE FOO` deleted nothing here while the crypto path
    # deleted FOO, so one map file meant two things (stage-tools
    # audit). DELETE lines nuke a ticker's transactions (audited).
    txs = apply_drops(txs, tmap.delete)
    # Dated RENAME lines are EVENTS (lib/renames): a SPLIT row on the
    # date in every account holding the old symbol, and `late=fold`
    # rows re-booked under the new one — on the RAW symbols, before
    # the undated renames below map both (A2-0197).
    # (this is the securities path: a coin's .tt RENAME — declared
    # in a crypto account — never books here.)
    from taxjson.lib.renames import RenameConflict, apply_dated_renames
    from taxjson.lib.rename_decl import KIND_SECURITIES
    try:
        txs = apply_dated_renames(txs, tmap.dated,
                                  kind=KIND_SECURITIES,
                                  country=args.country or "",
                                  mapping=renames)
    except RenameConflict as e:
        emit_line(f"error: {e}")
        return None, {}
    # An option the underlying rule would move onto a contract the
    # book already trades natively keeps its own symbol (R1-16).
    renames = guard_option_listing_collisions(
        [t.symbol for t in txs], renames, prog="taxjson-merge2")
    # A rename to a bare symbol in a listed book (A2-0304).
    for _w in bare_target_warnings([t.symbol for t in txs], renames):
        emit_line(f"warning: ATTENTION: {_w}")
    # Each rename row's own spelling, before the map changes it (named
    # by `_refuse_rename_conflicts`).
    written = {id(t): (t, t.symbol, t.symbol_new) for t in txs
               if t.action == 'SPLIT' and t.symbol_new}
    # apply_mapping mutates and returns the same tx; that's fine here
    # because we built fresh TaxTransaction instances above.
    txs = [apply_mapping(t, renames) for t in txs]
    return txs, written


def _parse_args() -> argparse.Namespace:
    """merge2: the command line, read (`--rates` needs `--to`)."""
    parser = argparse.ArgumentParser(
        description=(
            "Combined pipeline: merge, sort/dedup, ticker-map, "
            "currency-convert, and validate in one pass."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        'files', nargs='+',
        help="Input JSON files (taxjson schema). Concatenated in order.",
    )
    parser.add_argument(
        '--sort', action='store_true',
        help="Sort merged transactions chronologically by (date, time).",
    )
    parser.add_argument(
        '--dedup', action='store_true',
        help=(
            "Remove duplicate transactions by id (or synthetic UID if no "
            "id is set). Implies --sort."
        ),
    )
    parser.add_argument(
        '--validate', action='store_true',
        help=(
            "Run validation; print issues to stderr after the final stage. "
            "Output is still emitted unless --validate-strict is also set."
        ),
    )
    parser.add_argument(
        '--validate-strict', action='store_true',
        help="Like --validate but exit non-zero if any errors are found.",
    )
    parser.add_argument(
        '--map', dest='map_file', metavar='FILE',
        help="Apply ticker mappings from a `ticker.map` file: one rule "
             "per line, `GLOBAL|TOBASE|JOURNAL FROM TO`, `DELETE SYM` or "
             "`DISTINCT A B`, '#' comments (a line without a keyword is "
             "refused).",
    )
    parser.add_argument(
        '--to', dest='target_currency', metavar='CURR',
        help="Convert all amounts to this target currency (e.g. CAD).",
    )
    parser.add_argument(
        '--rates', dest='rates_file', metavar='FILE',
        help="Historical exchange-rates file consumed by --to.",
    )
    parser.add_argument(
        '--country', type=country_arg, default=None,
        metavar='{canada,ca,usa,us}',
        help="The project's country: required with --to when the book "
             "has futures contracts (their settled P/L follows the "
             "country's lot rule: average cost in Canada, FIFO in the US), "
             "and when a dated RENAME's late rows depend on the "
             "country's engine order (`tjs run` always passes it).",
    )
    parser.add_argument(
        '--default-rate', type=positive_rate, default=None,
        help="Your own fallback rate for a row whose date has no rate "
             "in the rates file, or a currency entirely absent from "
             "--rates. There is no built-in rate: without it such a row "
             "stops the merge, naming its date and currency pair.",
    )
    parser.add_argument(
        '--year', type=int, default=None,
        help="The project's tax year: an opening snapshot (OPENING rows) "
             "that would leave out a sale, a short cover or a return "
             "of capital beyond the cost of this year or later is "
             "refused instead of dropping its gain.",
    )
    parser.add_argument(
        '--tax-date', choices=('settle', 'trade'), default=None,
        help="The project's date basis for --year's refusal (a sale "
             "traded Dec 31 that settles in January is the earlier "
             "year's on trade dates); default: the --country's own "
             "(Canada settle, US trade).",
    )
    parser.add_argument(
        '--require-inputs', action='store_true',
        help="Fail if any input file is missing or unreadable, instead of "
             "warn-and-skip. Use in orchestrated pipelines where every input "
             "is required — a silent skip emits a partial merge and "
             "understates gains.",
    )
    parser.add_argument(
        '--incomplete-history', metavar='DIR', default=None,
        help="The project folder whose accounts' .tt files open units at "
             "an unknown cost (`OPENING <date> <SYMBOL> <qty> "
             "cost=unknown`): the lines of the accounts merged are held "
             "as position rows while the dated renames are booked and "
             "the opening cut-off is applied (a rename moves them, a "
             "later snapshot replaces them), and are not written to the "
             "output: the stages that compute open them.",
    )
    parser.add_argument(
        '--split-readings', metavar='FILE', action='append', default=[],
        help="A Questrade parse's split evidence (taxjson-brokerage "
             "--split-evidence-out), repeatable: the rows are read a second "
             "time, on a copy, by the placement rule (tax-logic CA-XLIST-02 "
             "/ US-XLIST-02), and where it reads a split row otherwise the "
             "finding names both readings (--split-findings). Nothing is "
             "booked by it.",
    )
    parser.add_argument(
        '--split-findings', metavar='FILE', default=None,
        help="With --split-readings (without it nothing is read): where "
             "its findings are written (none: no file); the run, `tjs sum` "
             "and `tjs form-export` say them.",
    )
    args = parser.parse_args()

    if args.rates_file and not args.target_currency:
        parser.error("--rates requires --to to also be set")
    return args


def _renames_to_come(map_file: Optional[str]) -> Optional[list[dict[str, str]]]:
    """The renames of the ticker.map stage 3 applies (`_map_stage`), for the
    order of a day's rows (taxjson_sort `_joined_names`): those of the
    conversion too, so the books with and without one keep one order. None
    for a map that cannot be read: stage 3 says so."""
    if not map_file:
        return []
    try:
        tmap = parse_map_file(Path(map_file))[0]
        return [merge_renames(tmap, to_base=True), *({r.old: r.new} for r in tmap.dated)]
    except (OSError, ValueError):
        return None


def _sort_dedup(args: argparse.Namespace, txs: list[Any],
                sources: list[dict[str, Any]]) -> list[Any]:
    """merge2: stage 2, the rows sorted (`--sort`, `--dedup`) and the
    duplicates dropped, each one named (`--dedup`)."""
    if args.sort or args.dedup:
        txs = sort_transactions(txs)
    if args.dedup:
        # The renames of one holding to two symbols are refused after the
        # ticker.map mapping (`_refuse_rename_conflicts`), not here.
        txs, dropped = deduplicate(
            txs, return_dropped=True, report=sys.stderr, check_renames=False,
            source_accounts=source_accounts_of(
                s.get('original_metadata') for s in sources),
            source_brokers=source_brokers_of(
                s.get('original_metadata') for s in sources),
            # (an older conversion's other lines: what it is told to do, TJ-5214)
            tt_files=tt_files_of(s.get('original_metadata') for s in sources),
            listings=source_listings_of(s.get('original_metadata') for s in sources),
            country=args.country, renames=_renames_to_come(args.map_file))
        if dropped:
            emit_line(f"note: --dedup removed {len(dropped)} duplicate row(s):")
            # One line per dropped row so the user can audit which
            # broker/account/date combinations are colliding. Useful
            # when the count is surprising (e.g. an expected 8 grows
            # to 80 because one parser stopped emitting unique ids).
            for tx in dropped:
                date = getattr(tx, 'date', '?')
                time = getattr(tx, 'time', '') or ''
                action = getattr(tx, 'action', '?')
                symbol = getattr(tx, 'symbol', '?')
                qty = getattr(tx, 'quantity', 0) or 0
                price = getattr(tx, 'price', 0) or 0
                net = getattr(tx, 'net_amount', 0) or 0
                account = getattr(tx, 'account', 'default')
                tx_id = getattr(tx, 'id', '') or ''
                emit_line(f"  {date} {time:<8} {action:<10} {symbol:<16} "
                    f"qty={qty:>10} price={price:>10} net={net:>12} "
                    f"account={account} id={tx_id}"
                    + (f" source={tx.source}" if getattr(tx, 'source', '')
                       else ""))
    return drop_instants(txs)


def _convert_stage(args: argparse.Namespace, txs: list[Any]) -> tuple[Any, ...]:
    """merge2: stage 4, the rows converted to `--to`'s currency, the
    default-rate rows as validation issues, and the rows left in
    another currency refused or warned of."""
    target_currency = (args.target_currency or '').upper() or None
    fx_issues = {}
    if target_currency:
        if not args.rates_file and args.default_rate is not None:
            # Mirror the standalone CLI's loud warning — running merge2's
            # --to without --rates stamps every cross-currency row at the
            # explicit --default-rate (without it such a row stops).
            emit_line(f"warning: --to {target_currency} given without --rates; "
                f"every cross-currency row will be converted with the "
                f"--default-rate ({describe_default_rate(resolve_default_rate(args.default_rate))}). Pass "
                f"--rates rates.csv to use real historical rates.")
        # Per-run reset so a long-lived process doesn't accumulate stale
        # counts. process_transactions appends to the module-level tally;
        # emit_fallback_summary reads it out after we're done.
        reset_fallback_tally()
        try:
            history = load_exchange_rates(
                Path(args.rates_file) if args.rates_file else None,
                target_curr=target_currency,
            )
        except ValueError as e:
            # A refused rates row is a refused input: exit 2.
            emit_line(f"error: {e}")
            return True, EXIT_INPUT, None, None, None
        default_rate = resolve_default_rate(args.default_rate)
        try:
            txs = convert_transactions(txs, target_currency, history,
                                       default_rate, country=args.country)
        except ValueError as e:
            emit_line(f"error: {e}")
            return True, EXIT_FAILURE, None, None, None
        emit_fallback_summary(default_rate)
        if abort_if_currency_uncovered(
                rates_given=bool(args.rates_file),
                default_rate_explicit=args.default_rate is not None):
            return True, EXIT_FAILURE, None, None, None
        emit_source_summary(load_rate_sources(
            Path(args.rates_file) if args.rates_file else None,
            target_currency))
        if args.default_rate is None:
            # Each default-rate row is a validation ERROR (folded into
            # Stage 5's count) unless --default-rate was explicit.
            fx_issues = fallback_validation_issues(target_currency,
                                                   default_rate)
        # Post-conversion INVARIANT: after --to, every row must carry
        # the target currency. A field-conversion failure deliberately
        # leaves the row native (loud stderr) — but letting it flow on
        # meant `tjs sum` flattened a native amount into a
        # base-labeled total and t1135 tested the CAD threshold with a
        # USD number. Residual native rows now FAIL the stage under
        # --validate/--validate-strict (the pipeline passes
        # --validate), and always warn with a count otherwise.
        residual = [t for t in txs
                    if (t.currency or '').upper() not in ('', target_currency)]
        if residual:
            sample = ", ".join(
                f"{t.symbol} {t.date} ({t.currency})"
                for t in residual[:5])
            more = ("" if len(residual) <= 5
                    else f" (+{len(residual) - 5} more)")
            msg = (f"{len(residual)} row(s) still carry a non-"
                   f"{target_currency} currency after conversion: "
                   f"{sample}{more} — their amounts would silently "
                   f"blend into {target_currency}-labeled totals "
                   f"(sum, t1135 threshold). Fix the rates file "
                   f"coverage and re-run.")
            if args.validate or args.validate_strict:
                emit_line(f"error: {msg}")
                return True, EXIT_FAILURE, None, None, None
            emit_line(f"warning: {msg}")
    return False, None, target_currency, fx_issues, txs


def _validate_stage(args: argparse.Namespace, txs: list[Any], fx_issues: dict[str, list[str]],
                    split_conflicts: list[tuple[str, str]]) -> int:
    """merge2: stage 5, `--validate`: the merged rows' errors, the
    conversion's and the split conflicts', counted and listed."""
    error_count = 0
    if args.validate or args.validate_strict:
        # taxjson-validate's validator works on plain dicts and prints to
        # stdout; here we want stderr-only so the JSON pipe stays clean.
        # Adapt by capturing its output via the same defaultdict path.
        dict_txs = [t.to_dict() for t in txs]
        issues, warnings = _validate_dict_list(dict_txs, filename='<merged>')
        for _ctx, _errs in fx_issues.items():
            issues[_ctx].extend(_errs)
        for _ctx, _msg in split_conflicts:
            issues[_ctx].append(_msg)
        error_count = sum(len(v) for v in issues.values())
        if error_count:
            emit_line(SL.errors_line(error_count, len(issues)))
            for ctx, errs in sorted(issues.items()):
                for err in errs:
                    emit_line(f"  {ctx}: {err}")
        else:
            # Positive confirmation so the diagnostics section of a .sum
            # report records that validation actually ran and passed.
            emit_line(SL.passed_line("<merged>", len(txs)))
    return error_count


if __name__ == '__main__':
    sys.exit(main())
