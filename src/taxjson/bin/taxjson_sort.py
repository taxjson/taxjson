#!/usr/bin/env python3
"""
taxjson_sort.py

Sort transactions by date/time and optionally deduplicate.

Usage:
    python -m taxjson.bin.taxjson_sort input.json [--dedup]

The script reads transactions from JSON, sorts them chronologically, and writes
the result to stdout. Optionally deduplicates by transaction ID or synthetic UID.
"""

from taxjson.lib.stage_msg import emit_line
import argparse
from collections import Counter
import dataclasses
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from taxjson.lib.brokerages.base import source_identity
from taxjson.lib.cli_diag import InputContentError, guard_main
from taxjson.lib.country import is_canada
from taxjson.lib.download_order import (AGAINST, CLASH, INFERRED, MIXED, OLDEST,
                                        UNSHOWN, Listing, moment_order)
from taxjson.lib import out as _out
from taxjson.model.transaction import TaxTransaction
from taxjson.lib.ticker_map_rules import map_symbol
from taxjson.lib.tx_load import load_transactions
from taxjson.model import money as M
from taxjson.lib.exit_codes import EXIT_FAILURE
from taxjson.parsers.toolbox.descriptions import FILL_MARK_RE

PROG = "taxjson-sort"


def generate_uid(tx: TaxTransaction) -> str:
    """The row's dedup identity: its id, else (no id, or a blank one) its
    content id (`compute_id`: action, quantity and money too). The
    account/symbol/date/time fallback made two different trades of one
    moment one (backlog TJ-5041); it is kept for a row with no
    compute_id."""
    _id = getattr(tx, "id", None)
    if _id and str(_id).strip():
        return _id
    if callable(getattr(tx, "compute_id", None)):
        return tx.compute_id()
    parts = [
        getattr(tx, "brokerage", "unknown"),
        getattr(tx, "account", "default"),
        getattr(tx, "symbol", "unknown"),
        getattr(tx, "date", "unknown"),
        getattr(tx, "time", "00:00:00"),
    ]
    return "_".join(str(p) for p in parts)


def validate_transactions(transactions: List[TaxTransaction]) -> Tuple[List[TaxTransaction], List[str]]:
    """Validate with the SHARED schema validator
    (lib/brokerages/schema.validate_transactions) and return
    `(transactions, error_messages)` — every row, always.

    The private validator this replaced required a symbol on EVERY
    action and a currency of exactly 3 characters, then the non-strict
    CLI path silently DROPPED each failing row: a Coinbase row priced
    in 'USDC', or a TAX/INTEREST row without a symbol, vanished from
    the crypto pipeline (which runs `taxjson-sort --dedup` with no
    --strict) — and the "Validation error:" stderr line did not match
    the pipeline's diag-marker format, so the .sum never showed the
    drop (stage-tools audit). Rows are never dropped now; the caller
    decides between warning (default) and abort (--strict)."""
    from taxjson.lib.brokerages.schema import (
        validate_transactions as _schema_validate,
    )
    errors, _warnings = _schema_validate([tx.to_dict() for tx in transactions])
    return list(transactions), errors


def sort_transactions(transactions: List[TaxTransaction]) -> List[TaxTransaction]:
    """Sort transactions by date and time; rows of one local second whose
    exports state their instants, by those (`_by_instant`)."""
    def sort_key(tx):
        date_str = getattr(tx, "date", "9999-99-99")
        time_str = getattr(tx, "time", "00:00:00")
        return (date_str, time_str)

    rows = sorted(transactions, key=sort_key)
    return [rows[i] for i in _by_instant(
        list(range(len(rows))), [sort_key(t) for t in rows],
        [str(getattr(t, "instant", "") or "") for t in rows])]


# A row's `instant` up to its UTC second ("2025-11-02T05:00:01"): two
# exports are compared by it. The fraction after it is read only where every
# row of the second has one (Coinbase states none, a Kraken fill does).
_SECOND = 19


def _by_instant(order: List[int], moments: Sequence[Tuple[str, str]],
                instants: Sequence[str]) -> List[int]:
    """`order` (row numbers, in date and time order) with the rows of one
    (date, time) that carry an instant put in its order, in the places they
    held: a local second can hold two UTC seconds in the hour the clocks
    repeat, and each broker's exports are parsed apart (backlog TJ-1270). A
    row with no instant keeps its place; rows of one UTC second keep their
    order unless each states its fraction."""
    runs: Dict[Tuple[str, str], List[int]] = {}
    for place, i in enumerate(order):
        if instants[i]:
            runs.setdefault(moments[i], []).append(place)
    out = list(order)
    for places in runs.values():
        if len(places) < 2:
            continue
        mine = [order[p] for p in places]
        coarse = {instants[i][:_SECOND] for i in mine if len(instants[i]) <= _SECOND}
        mine.sort(key=lambda i: (instants[i][:_SECOND] if instants[i][:_SECOND] in coarse
                                 else instants[i]))
        for p, i in zip(places, mine):
            out[p] = i
    return out


def drop_instants(transactions: List[TaxTransaction]) -> List[TaxTransaction]:
    """The rows without their `instant`, which the sort alone reads: the
    books are written without it."""
    for t in transactions:
        t.instant = ""
    return transactions


# --------------------------------------------------------------- dedup
#
# The one definition of "duplicate row", shared by the books
# (taxjson-sort --dedup, taxjson-merge2 --dedup) and the fee report
# (taxjson-fees / fees-sum), so the two can never disagree (audit
# R1-296, S031-02).
#
# Rows carry their input file in `source` (taxjson-brokerage, convert-
# tt). Two rows with one content id are:
#   * from ONE file: collapsed (a parser marks a genuine repeated fill
#     "[fill #N]", which changes the id, and a parser that keeps the
#     broker's own id refuses one id on two DIFFERENT rows —
#     brokerages/_crypto_common.RowIds, audit 2026-10-25 robustness#4 —
#     so a same-id pair inside one file is the file repeating itself);
#   * from statements of DIFFERENT broker accounts (the parse records
#     each file's account set, hashed, in metadata.source_accounts):
#     separate trades, both booked;
#   * from two hand-kept .tt files: separate records, both booked, with
#     an ATTENTION line (delete one if it is one trade typed twice);
#   * from two exports that overlap as copies (within the dates both
#     files cover, one file's rows are a subset of the other's, and
#     they share at least two rows): the same row exported twice, kept
#     once;
#   * otherwise (a .tt line equal to an exported row, or two exports
#     whose overlap is too thin to confirm, or that disagree inside it):
#     AMBIGUOUS — kept once, as the re-export reading, with an ATTENTION
#     line naming both files and the row.
# Rows without a `source` (hand-made JSON, generated corp-action rows)
# keep the old id-only rule: the id carries the corporate event and a
# rename's destination (model/transaction `event_identity`), so two
# events' rows are never one id, and the copies of one event still are.
# Two renames of one holding on one day (or within the split-date
# window) to DIFFERENT symbols are no copies and cannot both be right:
# `rename_conflicts`, refused by `deduplicate` (backlog TJ-4985), or by
# taxjson-merge2 after its ticker.map mapping (TJ-5283).

TT_SUFFIX = ".tt"
# ATTENTION lines show this many example rows per file pair.
_DEDUP_EXAMPLES = 3


def _row_get(tx: Any, key: str, default: Any = None) -> Any:
    if isinstance(tx, dict):
        return tx.get(key, default)
    return getattr(tx, key, default)


def _row_uid(tx):
    """The dedup identity: the row's id (a dict row without one, or with
    a blank one, is never collapsed — None)."""
    if isinstance(tx, dict):
        _id = tx.get("id")
        return _id if _id and str(_id).strip() else None
    return generate_uid(tx)


def _row_brief(tx) -> str:
    qty = _row_get(tx, "quantity", 0) or 0
    try:
        qty = f"{float(qty):g}"
    except (TypeError, ValueError):
        pass
    return (f"{_row_get(tx, 'date', '?')} {_row_get(tx, 'action', '?')} "
            f"{_row_get(tx, 'symbol', '') or '-'} {qty}")


def _content_id(t: Any, **over: Any) -> Optional[str]:
    """The content id of row t (model/transaction `compute_id`; a dict
    row's by lib/tt_format `compute_tt_id`, the same hash) with the
    fields in `over` in place of its own; None for a row it cannot be
    made of."""
    try:
        if isinstance(t, dict):
            from taxjson.lib.tt_format import compute_tt_id
            return compute_tt_id({**t, **over})
        if not callable(getattr(t, "compute_id", None)):
            return None
        return (dataclasses.replace(t, **over) if over else t).compute_id()
    except (TypeError, ValueError):
        return None


def _overlap(ia: Dict[str, Set[Any]], ib: Dict[str, Set[Any]]
             ) -> Tuple[str, str, Set[Any], Set[Any]]:
    """The dates both of two files cover (`lo`..`hi`, from their rows'
    {date: ids}) and the ids of each file's rows on them."""
    lo = max(min(ia), min(ib))
    hi = min(max(ia), max(ib))
    in_a = set().union(*(u for d, u in ia.items() if lo <= d <= hi))
    in_b = set().union(*(u for d, u in ib.items() if lo <= d <= hi))
    return lo, hi, in_a, in_b


def _overlap_is_copy(in_a: Set[Any], in_b: Set[Any]) -> bool:
    """Two exports overlap as copies: within the dates both cover, one
    file's rows are a subset of the other's, and they share at least two."""
    return (in_a <= in_b or in_b <= in_a) and len(in_a & in_b) >= 2


# How a parse reads two of its exports (`export_pairs`): copies of one
# broker account's statement, the dedup's own reading (`_overlap_is_copy`);
# one broker account's (or none told) not read as copies, their periods
# overlapping or not known (THIN); one broker account's whose statements'
# periods are known and apart (APART). Anything else is "": two broker
# accounts or brokers, an export the parse did not read.
COPY, THIN, APART = "copy", "thin", "apart"


def export_pairs(text: str, periods: Optional[Dict[str, Tuple[str, str]]] = None
                 ) -> Callable[[str, str], Tuple[str, str]]:
    """How a parse (its stage document's `text`) reads two of its exports,
    each named as the run's row keys name it (base `unique_shown_names`):
    (COPY, ""), (THIN, why), (APART, why) or ("", ""). Two exports are of
    two broker accounts when their broker-account stamps share none
    (metadata.source_accounts and the rows' own `source_account`) or their
    named brokers differ (metadata.source_brokers); else copies when their
    booked rows overlap as copies on the dates both cover, as `plan_dedup`
    reads them; else APART when `periods` ({input path: (first, last)
    ISO date}, the statements' own: lib/export_coverage `export_period`)
    gives both and they do not meet; else THIN, `why` saying what the
    booked rows hold. An export with no booked row is read from the
    metadata's input files. What a `.tt` line that books a row the parse
    left UNBOOKED books in another export too, and what the run says of
    one it does not (lib/booked_rows `booked_text`, backlog TJ-6004)."""
    from taxjson.lib.brokerages.base import source_key, unique_shown_names
    from taxjson.lib.tx_load import strip_json_comments
    try:
        doc = json.loads(strip_json_comments(text))
    except ValueError:
        doc = None
    rows = doc.get("transactions") if isinstance(doc, dict) else None
    meta = doc.get("metadata") if isinstance(doc, dict) else None
    inputs = meta.get("input_files") if isinstance(meta, dict) else None
    inputs = [str(p) for p in inputs] if isinstance(inputs, list) else []
    blocks = _doc_metadata_blocks(text)
    accounts = {k: set(v) for k, v in source_accounts_of(blocks).items()}
    brokers = source_brokers_of(blocks)
    ident: Dict[str, str] = {}
    span: Dict[str, Tuple[str, str]] = {}
    for path, name in unique_shown_names(inputs).items():
        ident[name] = source_identity(name, source_key(path))
        if periods and path in periods:
            span[name] = periods[path]
    index: Dict[str, Dict[str, Set[Any]]] = {}
    for t in rows if isinstance(rows, list) else ():
        name = str(_row_get(t, "source", "") or "")
        uid = _row_uid(t) if isinstance(t, dict) else None
        if not name or uid is None:
            continue
        ident[name] = s = source_identity(name, _row_get(t, "source_key", ""))
        if _row_get(t, "source_account", ""):
            accounts.setdefault(s, set()).add(str(t["source_account"]))
        d = str(_row_get(t, "date", "") or "")
        index.setdefault(s, {}).setdefault(d, set()).add(uid)

    def pair(a: str, b: str) -> Tuple[str, str]:
        ia, ib = ident.get(a), ident.get(b)
        if ia is None or ib is None or ia == ib:
            return "", ""
        acc_a, acc_b = accounts.get(ia, set()), accounts.get(ib, set())
        if acc_a and acc_b and not acc_a & acc_b:
            return "", ""
        bk, bi = brokers.get(ia), brokers.get(ib)
        if bk and bi and bk != bi:
            return "", ""
        in_a: Set[Any] = set()
        in_b: Set[Any] = set()
        if index.get(ia) and index.get(ib):
            in_a, in_b = _overlap(index[ia], index[ib])[2:]
            if _overlap_is_copy(in_a, in_b):
                return COPY, ""
        pa, pb = span.get(a), span.get(b)
        if pa and pb and (pa[1] < pb[0] or pb[1] < pa[0]):
            return APART, (f"their periods do not meet: {a} {pa[0]} to {pa[1]}, "
                           f"{b} {pb[0]} to {pb[1]}")
        if in_a - in_b and in_b - in_a:
            return THIN, "each holds booked rows the other lacks on the dates both cover"
        if in_a & in_b:
            return THIN, "one booked row in common, too few to read them as copies"
        return THIN, "no booked row in common"
    return pair


class DedupPlan:
    """What dedup does to a row list: `keep`/`drop` (indices, input
    order), `relabel` (index -> new id for a row kept although another
    kept row has its id: `<id>~<n>`, the engine's convention), `fill`
    (index -> income facts a dropped copy adds to the kept row), and
    the `attention` / `notes` lines to print."""

    def __init__(self):
        self.keep: List[int] = []
        self.drop: List[int] = []
        # An exported row dropped -> the exported row kept for it.
        self.copy_of: Dict[int, int] = {}
        # Whether two exports overlap as copies (`_overlap_is_copy`): not by
        # one row alike in both, nor where each has rows the other lacks.
        self.copies: Callable[[str, str], bool] = lambda a, b: False
        self.relabel: Dict[int, str] = {}
        self.fill: Dict[int, Dict[str, Any]] = {}
        self.attention: List[str] = []
        self.notes: List[str] = []


def plan_dedup(rows, source_accounts: Optional[Dict[str, Any]] = None,
               source_brokers: Optional[Dict[str, str]] = None,
               tt_files: Optional[Dict[str, Dict[str, Any]]] = None
               ) -> DedupPlan:
    """Decide, for every row (TaxTransaction or dict), whether it is a
    duplicate. See the block comment above for the rules.
    `source_brokers` maps an input file to the broker a generic mapping
    names (`generic:<name>`, metadata.source_brokers). `tt_files`: the
    converted .tt files' lines (`tt_files_of`), for what an older
    conversion's line is told to do (`_older_tt_lines`)."""
    source_accounts = source_accounts or {}
    source_brokers = source_brokers or {}
    plan = DedupPlan()
    uids = [_row_uid(t) for t in rows]
    # One identity per input file: the shown (masked) name plus, when
    # the name was masked, its key — two files whose names differ only
    # in an account-number token are two sources (audit A2-0159). The
    # messages name the shown name only.
    srcs = [source_identity(_row_get(t, "source", ""),
                            _row_get(t, "source_key", "")) for t in rows]
    raccts = [str(_row_get(t, "source_account", "") or "") for t in rows]
    shown = {s: str(_row_get(t, "source", "") or "")
             for s, t in zip(srcs, rows)}

    def is_tt(s: str) -> bool:
        return shown.get(s, s).lower().endswith(TT_SUFFIX)

    def accts_of(i: int) -> Set[str]:
        """The broker accounts row i can belong to: its own (stamped per
        row by taxjson-brokerage), else its file's set."""
        if raccts[i]:
            return {raccts[i]}
        return set(source_accounts.get(srcs[i]) or ())

    groups: Dict[Any, List[int]] = {}
    for i, uid in enumerate(uids):
        if uid is not None:
            groups.setdefault(uid, []).append(i)

    # Per-source (date, uid) index and (source, uid) -> first row, built
    # only when two sources collide.
    _by_src: Dict[str, Dict[str, Set[Any]]] = {}
    _first: Dict[Tuple[str, Any], int] = {}

    def src_index(src):
        if not _by_src:
            for j, s in enumerate(srcs):
                if s and uids[j] is not None:
                    d = str(_row_get(rows[j], "date", "") or "")
                    _by_src.setdefault(s, {}).setdefault(d, set()).add(
                        uids[j])
                    _first.setdefault((s, uids[j]), j)
        return _by_src.get(src, {})

    def only_in(src, uids_only) -> str:
        ex = sorted(_row_brief(rows[_first[(src, u)]]) for u in uids_only
                    if (src, u) in _first)
        more = (f"; +{len(ex) - _DEDUP_EXAMPLES} more"
                if len(ex) > _DEDUP_EXAMPLES else "")
        return "; ".join(ex[:_DEDUP_EXAMPLES]) + more

    verdicts: Dict[Tuple[str, str], Tuple[str, str]] = {}

    def verdict(a: str, b: str) -> Tuple[str, str]:
        key = (a, b) if a <= b else (b, a)
        if key in verdicts:
            return verdicts[key]
        why = ""
        ta, tb = is_tt(a), is_tt(b)
        acc_a = set(source_accounts.get(a) or ())
        acc_b = set(source_accounts.get(b) or ())
        if not a or not b:
            v = "copy"
        elif ta and tb:
            v = "distinct-ambiguous"
        elif acc_a and acc_b and not acc_a & acc_b:
            v = "distinct"
        elif ta or tb:
            v = "copy-ambiguous"
            why = "a hand-kept .tt line equals an exported row"
        else:
            lo, hi, in_a, in_b = _overlap(src_index(a), src_index(b))
            shared = in_a & in_b
            if _overlap_is_copy(in_a, in_b):
                v = "copy"
            elif len(shared) < 2 and not (in_a - in_b and in_b - in_a):
                v = "copy-ambiguous"
                why = (f"the dates both files cover ({lo}..{hi}) hold "
                       f"only this one common row — too little overlap "
                       f"to confirm a re-export")
            else:
                # Each file has rows the other lacks on the dates both
                # cover: name them — a newer statement of one account
                # that RESTATED a row (a commission refund folded into
                # the trade, a Ca-cancelled trade) leaves the older
                # version booked beside it (audit A2-0108).
                x, y = sorted((a, b))
                ix, iy = (in_a, in_b) if x == a else (in_b, in_a)
                v = "copy-ambiguous"
                why = (f"the files disagree on the dates both cover "
                       f"({lo}..{hi}): only in {shown.get(x, x)}: "
                       f"{only_in(x, ix - iy)}; only in {shown.get(y, y)}: "
                       f"{only_in(y, iy - ix)} — those rows are ALL "
                       f"booked. If one file is a newer statement of the "
                       f"same account that restated a row (a commission "
                       f"refund folded in, a cancelled trade), keep only "
                       f"the newer file")
        verdicts[key] = (v, why)
        return v, why

    def row_verdict(k: int, i: int) -> Tuple[str, str]:
        """Rows of two DIFFERENT broker accounts are never one row
        (audit A2-0008): checked per row before the file-level rule."""
        ak, ai = accts_of(k), accts_of(i)
        if ak and ai and not ak & ai and not is_tt(srcs[k]) \
                and not is_tt(srcs[i]):
            return ("distinct", "")
        # Two generic mappings naming different brokers are two
        # sources, whatever account number each prints: equal numbers
        # at two brokers made one broker's trades copies of the
        # other's (backlog TJ-0975).
        bk, bi = source_brokers.get(srcs[k]), source_brokers.get(srcs[i])
        if bk and bi and bk != bi:
            return ("distinct", "")
        if srcs[k] == srcs[i]:
            return ("copy", "")
        return verdict(srcs[k], srcs[i])

    plan.copies = lambda a, b: verdict(a, b)[0] == "copy"
    events: Dict[Tuple[str, str, str], List[int]] = {}   # (a, b, verdict) -> example rows
    keep_set: Set[int] = set()
    # Every id in the book, plus each replacement as it is given: a
    # replacement `<id>~2` that another row already carried (a row
    # relabelled by an earlier pass and written out) made two records
    # one id again (audit 2026-10-24 B29).
    taken: Set[Any] = {u for u in uids if u is not None}
    for uid, idx in groups.items():
        # One canonical order, so the kept set never depends on the
        # order the files were listed in (audit A2-0105, A2-0624):
        # exported rows first (by file name), hand-kept .tt lines last.
        order = sorted(idx, key=lambda i: (is_tt(srcs[i]), srcs[i], i))
        kept: List[int] = []        # exported (or sourceless) rows
        tt_kept: List[int] = []     # .tt lines booked as their own record
        claimed: Dict[int, int] = {}   # exported row -> .tt line it absorbed

        def keep(i: int, against: Optional[int], v: str) -> None:
            n = len(kept) + len(tt_kept)
            if n:
                k = n + 1
                while f"{uid}~{k}" in taken:
                    k += 1
                plan.relabel[i] = f"{uid}~{k}"
                taken.add(plan.relabel[i])
            if against is not None and srcs[against] != srcs[i]:
                events.setdefault((srcs[against], srcs[i], v), []).append(i)

        for i in order:
            s = srcs[i]
            if not is_tt(s):
                found = [(k, row_verdict(k, i)) for k in kept]
                copies = [(k, v) for k, v in found if v[0] in ("copy", "copy-ambiguous")]
                if copies:
                    k, (v, _why) = copies[0]
                    plan.drop.append(i)
                    plan.copy_of[i] = k
                    _fill_income_facts(plan, rows, k, i, shown.get(s, s))
                    if v == "copy-ambiguous":
                        events.setdefault((srcs[k], s, v), []).append(i)
                    continue
                keep(i, found[0][0] if found else None,
                     found[0][1][0] if found else "")
                kept.append(i)
                continue
            # A hand-kept .tt line: the same file repeating itself is
            # one line; otherwise it stands for ONE exported row (a .tt
            # line equal to an exported row is that row) — each exported
            # row absorbs at most one .tt line, and .tt lines left over
            # are records of their own (two .tt files are two records).
            if any(srcs[k] == s for k in tt_kept) or \
                    any(srcs[t] == s for t in claimed.values()):
                plan.drop.append(i)
                continue
            free = [k for k in kept if k not in claimed]
            if free:
                k = free[0]
                claimed[k] = i
                plan.drop.append(i)
                if srcs[k]:     # a row without a source: the id rule
                    verdict(srcs[k], s)
                    events.setdefault((srcs[k], s, "copy-ambiguous"),
                                      []).append(i)
                continue
            other = (tt_kept[0] if tt_kept
                     else next(iter(claimed.values()), None))
            if other is not None:
                verdict(srcs[other], s)
            keep(i, other, "distinct-ambiguous")
            tt_kept.append(i)
        keep_set.update(kept)
        keep_set.update(tt_kept)
    for i, uid in enumerate(uids):
        if uid is None or i in keep_set:
            plan.keep.append(i)
    plan.drop.sort()
    _dedup_messages(plan, rows, events, verdicts, shown)
    plan.attention.extend(_older_tt_lines(rows, uids, srcs, shown, plan.keep, is_tt,
                                          tt_files or {}))
    plan.attention.extend(_tt_near_duplicates(
        rows, [shown.get(x, x) for x in srcs], plan.keep,
        lambda x: x.lower().endswith(TT_SUFFIX)))
    return plan


def _pair_names(shown: Dict[str, str], ka: str, kb: str) -> Tuple[str, str]:
    """Two files as a dedup line names them: two shown alike (masked
    account tokens) told apart."""
    a, b = shown.get(ka, ka), shown.get(kb, kb)
    if a == b:
        a, b = f"{a} (one file)", f"{b} (another file)"
    return a, b


def _examples(rows: Sequence[Any], ex: Sequence[int]) -> str:
    """The first _DEDUP_EXAMPLES rows of `ex` (`_row_brief`), and how many more."""
    more = (f"; +{len(ex) - _DEDUP_EXAMPLES} more"
            if len(ex) > _DEDUP_EXAMPLES else "")
    return "; ".join(_row_brief(rows[i]) for i in ex[:_DEDUP_EXAMPLES]) + more


def _dedup_messages(plan: DedupPlan, rows: Sequence[Any],
                    events: Dict[Tuple[str, str, str], List[int]],
                    verdicts: Dict[Tuple[str, str], Tuple[str, str]],
                    shown: Dict[str, str]) -> None:
    """The ATTENTION and note lines of `plan_dedup`'s file pairs: per
    (file, file, verdict), the rows it read so."""
    # (each .tt file's row of an id, for what one of two such lines alone says)
    of = {(source_identity(_row_get(t, "source", ""), _row_get(t, "source_key", "")), _row_uid(t)): i
          for i, t in reversed(list(enumerate(rows)))} if events else {}
    for (ka, kb, v), ex in events.items():
        a, b = _pair_names(shown, ka, kb)
        sample = _examples(rows, ex)
        n = len(ex)
        if v == "copy-ambiguous":
            plan.attention.append(
                f"dedup: {a} and {b} both hold {n} identical row(s) "
                f"({sample}) — {verdicts[(ka, kb) if ka <= kb else (kb, ka)][1]}. "
                f"Booked ONCE (read as the same row exported twice). If "
                f"they are separate trades, book the missing one as a "
                f".tt line.")
        elif v == "distinct-ambiguous":
            plan.attention.append(
                f"dedup: {a} and {b} both hold {n} identical line(s) "
                f"({sample}). Hand-kept .tt files are separate "
                f"records, so each line is booked. If it is one trade "
                f"entered in both files, delete one line."
                + _facts_apart(rows, [(of[ka, _row_uid(rows[i])], i) for i in ex], (a, b)))
        else:
            plan.notes.append(
                f"dedup: {a} and {b} are statements of different broker "
                f"accounts; {n} identical row(s) in them ({sample}) "
                f"are booked separately.")


def _one_date_ids(t: Any, uid: Any) -> Set[str]:
    """The ids a .tt row with two dates (a line's `settled=` or `traded=`)
    has written with its line's one date as both, as taxjson-convert-tt
    wrote a row before it wrote a second date (the line's date is the
    trade or pay date, or the settlement date: both are tried); none for
    a row with one date, or whose id is not its content id."""
    d = str(_row_get(t, "date", "") or "")
    sd = str(_row_get(t, "date_settle", "") or "")
    if not d or not sd or d == sd or uid is None or _content_id(t) != uid:
        return set()
    return {x for x in (_content_id(t, date=v, date_settle=v) for v in (d, sd)) if x}


# What makes a row's id (model/transaction `compute_id`), and where the row
# was read from: every other field is a fact a line adds to its row.
_ID_AND_SOURCE = frozenset((
    "id", "action", "date", "time", "symbol", "quantity", "currency", "price", "net_amount",
    "gross_amount", "account", "type", "date_settle", "description",
    "source", "source_key", "source_account"))


def _line_facts(t: Any) -> Dict[str, Any]:
    """The facts of a row its id leaves out (a record date, `exercise_of=`,
    a corporate action's election ...), the empty ones left out: two lines
    of one id can book two different figures (backlog TJ-6282)."""
    fields = t if isinstance(t, dict) else vars(t)
    return {k: v for k, v in fields.items()
            if k not in _ID_AND_SOURCE and not k.startswith("_")
            and (v or (k == "withholding_rate" and v is not None))}


def _facts_apart(rows: Sequence[Any], pairs: Iterable[Tuple[int, int]],
                 names: Tuple[str, str]) -> str:
    """What to add to the ATTENTION of lines two .tt files share, as pairs
    of rows (one of each of `names`), where one of a pair says more than
    the other: deleting that one would lose it. '' where none does."""
    from taxjson.lib.tt_format import FACT_TOKENS
    apart = []
    for pair in pairs:
        facts = [_line_facts(rows[i]) for i in pair]
        said = [f"`{FACT_TOKENS.get(k, k)}={mine[k]}` in {name}"
                for name, mine, other in zip(names, facts, facts[::-1])
                for k in sorted(mine) if other.get(k) != mine[k]]
        if said:
            apart.append(f"{_row_brief(rows[pair[0]])}: {', '.join(said)}")
    if not apart:
        return ""
    more = f"; +{len(apart) - _DEDUP_EXAMPLES} more" if len(apart) > _DEDUP_EXAMPLES else ""
    return (f" {len(apart)} of them say more in one file than in the other "
            f"({'; '.join(apart[:_DEDUP_EXAMPLES])}{more}): keep the line that says it, or write it "
            f"on the line you keep.")


def _line_list(nums: Sequence[int]) -> str:
    """Line numbers as runs: `2-5, 8`."""
    runs: List[List[int]] = []
    for n in sorted(set(nums)):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return ", ".join(f"{a}-{b}" if b > a else f"{a}" for a, b in runs)


def tt_files_of(metadata_blocks: Iterable[Any]) -> Dict[str, Dict[str, Any]]:
    """Each converted .tt file the metadata names (`source_file`, with its
    `source_lines`), by its identity as `source_lines_of` gives it:
    `lines`, its rows' lines ({id: line}); `other`, its lines that book
    no row (a RENAME, JOURNAL, ALLOWLOSS, NOTOWN, INKIND, unknown-cost
    OPENING or cash line: the .tt reader's), as (line, text); `texts`,
    every line's text, and how often it is there; `keys`, the lines' `row=`
    keys ({line: key}); `dates`, its rows' lines' first dates ({line:
    date}). Texts without a comment, each run of white space
    one space;
    `other` and `texts` None when the file cannot be read now; `path`;
    `generated`, a crypto_sends.tt taxjson wrote. What
    `_older_tt_lines` tells to do with an older conversion (TJ-5214), and
    `repeated_tt_files` refuses by (TJ-6282)."""
    import io
    from taxjson.lib.brokerages.base import shown_name, source_key
    from taxjson.lib.crypto_sends import GENERATED_MARK
    from taxjson.lib.cli_diag import read_text_utf8
    from taxjson.lib.tt_format import strip_tt_comment, take_row_key
    out: Dict[str, Dict[str, Any]] = {}
    for meta in metadata_blocks:
        if not isinstance(meta, dict):
            continue
        lines, path = meta.get("source_lines"), meta.get("source_file")
        if not isinstance(lines, dict) or not path \
                or not str(path).lower().endswith(TT_SUFFIX):
            continue
        ident = source_identity(shown_name(path), source_key(path))
        rows = {str(k): v for k, v in lines.items()
                if isinstance(v, int) and not isinstance(v, bool)}
        info: Dict[str, Any] = {"lines": rows, "other": None, "texts": None, "path": path,
                                "generated": False, "keys": {}, "dates": {}}
        try:
            text = read_text_utf8(path)
        except (OSError, ValueError):
            out.setdefault(ident, info)
            continue
        held = set(rows.values())
        other: List[Tuple[int, str]] = []
        texts: Counter[str] = Counter()
        with io.StringIO(text) as f:
            for n, line in enumerate(f, 1):
                body = " ".join(strip_tt_comment(line).split())
                if body:
                    texts[body] += 1
                    key = take_row_key(line)[1] if n in held else None
                    if key:
                        info["keys"][n] = key
                    if n in held:
                        info["dates"][n] = body.split()[1]
                    else:
                        other.append((n, body))
        info["other"], info["texts"] = other, texts
        info["generated"] = text.lstrip("\ufeff").startswith(GENERATED_MARK)
        out.setdefault(ident, info)
    return out


def _older_tt_lines(rows: Sequence[Any], uids: Sequence[Any], srcs: Sequence[str],
                    shown: Dict[str, str], keep: Sequence[int],
                    is_tt: Callable[[str], bool],
                    tt_files: Dict[str, Dict[str, Any]]) -> List[str]:
    """An ATTENTION line per two .tt files where one's lines are the
    other's rows as taxjson-convert-tt wrote them before a line gave a
    row its second date (`_one_date_ids`): an old conversion kept beside
    a new one of the same book. Their ids differ (the dates are part of
    them), so the duplicate-rows ATTENTION named only the rows whose ids
    still agree, and each row was booked twice (backlog TJ-5214). Both
    are booked, as two .tt files' identical lines are; the line names
    the rows (their lines, from `tt_files`). It says to delete the older
    file, if each row is one trade in both, only where every row of it is
    in the newer: its other lines (a RENAME, a cash line: `tt_files_of`)
    are each named to copy over first; where its lines cannot be read, or
    a row of it is not the newer file's, it says to delete the rows'
    lines alone. (A file whose other lines are the newer's too is refused
    before this: `repeated_tt_files`.)"""
    by_uid: Dict[Any, List[int]] = {}
    for i in keep:
        if is_tt(srcs[i]) and uids[i] is not None:
            by_uid.setdefault(uids[i], []).append(i)
    pairs: Dict[Tuple[str, str], List[int]] = {}
    newer: Dict[Tuple[str, str], List[Tuple[int, int]]] = {}
    for i in keep:
        if not is_tt(srcs[i]):
            continue
        # (each older file that holds the line: two copies of one, each named)
        for j in (j for alt in sorted(_one_date_ids(rows[i], uids[i]))
                  for j in by_uid.get(alt, ()) if srcs[j] != srcs[i]):
            if j not in pairs.setdefault((srcs[i], srcs[j]), []):
                pairs[(srcs[i], srcs[j])].append(j)
                newer.setdefault((srcs[i], srcs[j]), []).append((i, j))
    out: List[str] = []
    for (ka, kb), olds in pairs.items():
        a, b = _pair_names(shown, ka, kb)
        new_ids = {u for u, x in zip(uids, srcs) if x == ka}
        mine = [j for j, x in enumerate(srcs) if x == kb]
        every = all(j in olds or uids[j] in new_ids for j in mine)
        old, new = tt_files.get(kb), tt_files.get(ka)
        nums = [n for n in ((old or {}).get("lines", {}).get(str(uids[j])) for j in olds)
                if n is not None]
        where = f" ({b}:{_line_list(nums)})" if nums and len(nums) == len(olds) else ""
        to_copy = None
        if old is not None and old["other"] is not None:
            have = (new or {}).get("texts") or {}
            # (one written twice there and once here is to copy once: two INKIND
            # lines alike are two moves)
            seen: Counter[str] = Counter()
            to_copy = []
            for n, t in old["other"]:
                seen[t] += 1
                if seen[t] > have.get(t, 0):
                    to_copy.append((n, t))
        apart = _facts_apart(rows, newer[(ka, kb)], (a, b))
        # (a line's one date is either date of a row of two: two lines can fit one row)
        n_new = len({i for i, _j in newer[(ka, kb)]})
        if n_new < len(olds):
            tail = (f"{a} has {n_new} such row(s) for the {len(olds)} lines: delete from {b}{where} "
                    f"only a line whose trade is in {a}.")
        elif every and to_copy and not apart:
            # (every line to copy named: the first few with their text, TJ-5214)
            shown_lines = "; ".join(f"{b}:{n} `{t}`" for n, t in to_copy[:_DEDUP_EXAMPLES])
            more = (f"; and {b}:{_line_list([n for n, _t in to_copy[_DEDUP_EXAMPLES:]])}"
                    if len(to_copy) > _DEDUP_EXAMPLES else "")
            tail = (f"Every row of {b} is a row of {a}, and {len(to_copy)} other line(s) of "
                    f"{b} are not in {a} ({shown_lines}{more}): if each row is one trade "
                    f"written in both files, copy those lines to {a}, then delete {b}, the "
                    f"older conversion.")
        else:
            tail = (f"If each is one trade written in both files, delete those lines from "
                    f"{b}{where}; keep every other line of it.")
        out.append(
            f"dedup: {len(olds)} line(s) of {b} ({_examples(rows, olds)}) are rows of {a} "
            f"as taxjson-convert-tt wrote them before a row's second date was written on "
            f"its line (`settled=` / `traded=`). Hand-kept .tt files are separate records, "
            f"so both copies are booked: each of those rows twice. {tail}{apart}")
    return out


class RepeatedTtFile(InputContentError):
    """A .tt file only repeats another .tt file of its account."""


def _tt_file_order(name: str) -> Tuple[bool, int, str]:
    """Which of two .tt files of the same lines is kept: one with no "copy"
    in its name, then the one of the shorter name (a copy's name is its
    file's and more: `trades (1).tt`, `trades_old.tt`), then the first in
    order."""
    return "copy" in name.lower(), len(name), name


def repeated_tt_files(rows: Sequence[Any],
                      tt_files: Dict[str, Dict[str, Any]]) -> List[str]:
    """One line per .tt file of an account every line of which another of
    its .tt files holds: its rows, identical or as taxjson-convert-tt
    wrote them before a line gave a row its second date (the other's line
    without its `settled=` / `traded=`), and its other lines
    (`tt_files_of`), the comments aside. A line of one date that is the
    row's other date may be another day's trade: no copy
    (`_older_tt_lines` asks). A row whose line says more than the other's (`_line_facts`, a
    `row=` key) is not in it: the file that says more is the one kept, and
    where each does neither is a copy. Every line is there as often as it
    is written: two alike are two trades, two cash moves, two moves in kind
    (INKIND). Hand-kept .tt files are separate records, each booked, so a
    copy left in the folder booked every trade and income row twice with
    an ATTENTION only (backlog TJ-6282; the owner's ruling). One line is
    enough: a file of one trade is as much a copy as a real second trade
    alike, the two give different figures, and the message says how to
    state two (both lines in one file: the second is another fill). Where
    two files hold the same lines, `_tt_file_order` says which is named;
    never the crypto_sends.tt the run writes again itself (`generated`).

    Not a copy: a file with a line of its own (`_dedup_messages` and
    `_older_tt_lines` name the lines shared), one that cannot be read
    now, one that books nothing twice: no line but comments, or lines two
    files state once all the same (a RENAME, a SPLIT, a cash balance)."""
    from taxjson.lib.brokerages.base import shown_name
    from taxjson.lib.crypto_sends import GENERATED_DIR
    mine: Dict[str, List[int]] = {}
    for i, t in enumerate(rows):
        s = source_identity(_row_get(t, "source", ""), _row_get(t, "source_key", ""))
        if s in tt_files:
            mine.setdefault(s, []).append(i)
    uids = [_row_uid(t) for t in rows]
    known = {s: f for s, f in tt_files.items() if f["texts"] is not None}
    facts = {i: dict(_line_facts(rows[i]), row=known[s]["keys"].get(
                 known[s]["lines"].get(str(uids[i]))))
             for s in known for i in mine.get(s, ())}
    same = {s: {uids[i]: i for i in reversed(mine.get(s, ()))} for s in known}
    older: Dict[str, Dict[str, List[int]]] = {s: {} for s in known}
    for s in known:
        for i in mine.get(s, ()):
            day = known[s]["dates"].get(known[s]["lines"].get(str(uids[i])))
            old = _content_id(rows[i], date=day, date_settle=day) if day else None
            if old in _one_date_ids(rows[i], uids[i]):
                older[s].setdefault(str(old), []).append(i)
    accts = {s: {str(_row_get(rows[i], "account", "") or "") for i in mine.get(s, ())}
             for s in known}

    def doubles(s: str) -> bool:
        return (any(str(_row_get(rows[i], "action", "") or "") != "SPLIT"
                    for i in mine.get(s, ()))
                or any(t.split()[0].upper() in ("FXCONV", "CASHMOVE") for _n, t in known[s]["other"]))

    def says(j: int, i: int) -> bool:
        """Row j's line says all that row i's does."""
        return all(facts[j].get(k) == v for k, v in facts[i].items() if v is not None)

    def within(a: str, b: str) -> bool:
        """Every line of `a` is in `b`."""
        have, its = known[b]["texts"], known[a]["texts"]
        if not (accts[a] <= accts[b]
                and all(have[t] >= its[t] for _n, t in known[a]["other"])):
            return False
        new, old = same[b], [i for i in mine.get(a, ()) if uids[i] not in same[b]]
        if not all(says(new[uids[i]], i) for i in mine.get(a, ()) if uids[i] in new):
            return False
        used = {new[uids[i]] for i in mine.get(a, ()) if uids[i] in new}
        # (two rows of one id and one file are none: no row answers for two lines)
        return all(any(j not in used and says(j, i) for j in older[b].get(str(uids[i]), ())) for i in old)
    order = sorted(known, key=lambda s: (not known[s]["generated"],
                                         _tt_file_order(Path(str(known[s]["path"])).stem), s))
    rank = {s: k for k, s in enumerate(order)}
    holders = {a: [b for b in order if b != a and within(a, b)
                   and (rank[b] < rank[a] or not within(b, a))]
               for a in order if doubles(a) and not known[a]["generated"]}
    copies = {a for a, bs in holders.items() if bs}
    out: List[str] = []
    for a in sorted(copies):
        b = next((x for x in holders[a] if x not in copies), holders[a][0])
        # (a file of cash lines alone has no row to say its account)
        acct = next(iter(sorted(accts[a])), "") or Path(str(known[a]["path"])).parent.name
        na, nb = shown_name(known[a]["path"]), shown_name(known[b]["path"])
        if na == nb:            # (an account number masked in both)
            size = {x: sum(known[x]["texts"].values()) for x in (a, b)}
            alike = sorted(str(f["path"]) for f in known.values()
                           if shown_name(f["path"]) == na
                           and Path(str(f["path"])).parent == Path(str(known[a]["path"])).parent)
            na, nb = (f"{x} (the file of {size[s]} line(s)"
                      + (f", number {alike.index(str(known[s]['path'])) + 1} by name"
                         if size[a] == size[b] else "") + ")" for x, s in ((na, a), (nb, b)))
        fa, fb = f"inputs/{acct}/{na}", f"inputs/{acct}/{nb}"
        ours = known[b]["generated"]
        if ours and Path(str(known[b]["path"])).parent.parent.name == GENERATED_DIR:
            fb = f"work/{GENERATED_DIR}/{acct}/{nb}"        # (shared exports)
        idx = mine.get(a, [])
        n = len(idx) + len(known[a]["other"])
        sample = (_examples(rows, idx) if idx else
                  known[a]["other"][0][1] + ("; ..." if n > 1 else ""))
        its = "its one line is" if n == 1 else f"all its {n} lines are"
        how = ((", as taxjson-convert-tt wrote them before a row's second date was on its line "
                "(`settled=` / `traded=`)") if any(uids[i] not in same[b] for i in idx) else "")
        either = (" The two hold the same lines (comments aside), so either can go: the one "
                  "named has \"copy\" in its name, else the longer name, else the later in order."
                  if within(b, a) and not ours else "")
        keep = (f"taxjson writes {fb} from the sends you classified: to keep your own "
                f"{'line' if n == 1 else 'lines'} instead, record "
                f"{'the send' if n == 1 else 'each send'} as `self` (tjs crypto-sends {acct})."
                if ours else
                f"If they are other trades or payments that are alike in every figure, write "
                f"{'it' if n == 1 else 'them'} into {fb} too (a line twice in one .tt file is two "
                f"trades), then delete {fa}.")
        out.append(
            f"dedup: {fa} only repeats {fb}: delete {fa}, then tjs run. {its[0].upper()}{its[1:]} "
            f"there too ({sample}){how}; two .tt files are separate records, so each would be "
            f"booked twice, and the run stops.{either} {keep}")
    return out


class RenameDestinationConflict(InputContentError):
    """Two rows rename one holding, on one day or within the split-date
    window, to different symbols."""


# A row relabelled by the dedup as a separate record (`<id>~<n>`): its
# file's metadata names it by the plain id.
_RELABEL = re.compile(r"~\d+\Z")


def source_lines_of(metadata_blocks: Iterable[Any]) -> Dict[Tuple[str, str], int]:
    """(file identity, row id) -> line, from the `source_lines` ({id:
    line}) a converted .tt file's metadata holds (taxjson-convert-tt,
    beside its `source_file`). The identity is a row's own
    (`source_identity` of its `source` and `source_key`), so a row is
    joined to the line of ITS file, not to another file's line of the
    same content."""
    from taxjson.lib.brokerages.base import shown_name, source_key
    out: Dict[Tuple[str, str], int] = {}
    for meta in metadata_blocks:
        if not isinstance(meta, dict):
            continue
        lines = meta.get("source_lines")
        path = meta.get("source_file")
        if not isinstance(lines, dict) or not path:
            continue
        ident = source_identity(shown_name(path), source_key(path))
        for rid, line in lines.items():
            if isinstance(line, int) and not isinstance(line, bool):
                out.setdefault((ident, str(rid)), line)
    return out


def _row_line(t: Any, lines: Dict[Tuple[str, str], int]) -> Optional[int]:
    """The .tt line row `t` came from (`source_lines_of`), else None."""
    rid = str(_row_get(t, "id", "") or "")
    if not rid or not lines:
        return None
    ident = source_identity(_row_get(t, "source", ""),
                            _row_get(t, "source_key", ""))
    return lines.get((ident, rid), lines.get((ident, _RELABEL.sub("", rid))))


def _day_number(day: str) -> Optional[int]:
    from datetime import date
    try:
        return date.fromisoformat(day[:10]).toordinal()
    except (TypeError, ValueError):
        return None


def _window_runs(found: List[Tuple[str, str, int]]) -> List[List[Tuple[str, str, int]]]:
    """A holding's rename rows (date, destination, index) in runs: each
    row within SPLIT_DATE_WINDOW_DAYS of the run's previous row (the
    window inside which two dates of a split or rename are ONE event,
    lib/corporate_timeline). A date that does not read joins only rows
    of its own date string."""
    from taxjson.lib.corporate_timeline import SPLIT_DATE_WINDOW_DAYS
    runs: List[List[Tuple[str, str, int]]] = []
    odd: Dict[str, List[Tuple[str, str, int]]] = {}
    last: Optional[int] = None
    for row in sorted(found):
        n = _day_number(row[0])
        if n is None:
            odd.setdefault(row[0], []).append(row)
            continue
        if last is None or n - last > SPLIT_DATE_WINDOW_DAYS:
            runs.append([])
        runs[-1].append(row)
        last = n
    return runs + list(odd.values())


def _written_as(t: Any, written: Dict[int, Tuple[Any, str, str]]) -> Tuple[str, str]:
    """Row t's own (symbol, symbol_new) before ticker.map's mapping
    (`written`), else as it reads."""
    raw = written.get(id(t))
    if raw is not None and raw[0] is t:
        return str(raw[1] or ""), str(raw[2] or "").strip()
    return (str(_row_get(t, "symbol", "") or ""),
            str(_row_get(t, "symbol_new", "") or "").strip())


def _map_lines(sym: str, run: List[Tuple[str, str, int]], rows: Sequence[Any],
               written: Dict[int, Tuple[Any, str, str]]) -> Tuple[List[str], List[str]]:
    """(the symbols the rows were written under, the ticker.map lines that
    make their new symbols one) when each new symbol's rows were written
    under a symbol of its own that ticker.map joins into `sym`: two
    listings the map makes one holding, each renamed by its issuer, so
    both rows can be right (TJ-5283). ([], []) when one written symbol
    names two new symbols (one of those rows is false). The lines map
    each other new symbol to the one the row written as `sym` names (else
    the first), as `GLOBAL RAW CANONICAL`."""
    dest_of: Dict[str, Set[str]] = {}
    for _d, new, i in run:
        dest_of.setdefault(_written_as(rows[i], written)[0], set()).add(new)
    if len(dest_of) < 2 or any(len(v) > 1 for v in dest_of.values()):
        return [], []
    target = (min(dest_of[sym]) if sym in dest_of
              else min(min(v) for v in dest_of.values()))
    news = sorted({new for _d, new, _i in run} - {target})
    return sorted(dest_of), [f"GLOBAL {n} {target}" for n in news]


def _rename_remedy(acct: str, srcs: List[str], maps: List[str], mapped: str) -> str:
    """The ways out of a rename to two symbols: a ticker.map line first when
    the rows were written under symbols the map joined (`_map_lines`: both
    can be right), and deleting or correcting the false row."""
    fix = (f"the file named (a hand-kept .tt line: delete it; a corporate "
           f"action's row: `tjs elections {acct} --set <event id>=ignore`)")
    if not maps:
        return (f"A rename moves the whole holding to one symbol, so only one "
                f"of them can be right: refused.{mapped} Keep the right one: "
                f"delete or correct the other row in {fix}.")
    lines = " and ".join(f"`{m}`" for m in maps)
    head = f"{mapped.strip()} " if mapped else ""
    return (f"{head}The rows were written under different symbols "
            f"({', '.join(srcs)}) that ticker.map makes one holding, so both "
            f"renames can be right (each listing renamed by its issuer): then "
            f"add {lines} to ticker.map, so the new symbols are one holding "
            f"too. Otherwise one row is wrong: delete or correct it in {fix}. "
            f"Refused until then: a rename moves the whole holding to one "
            f"symbol, and taxjson cannot tell which case this is.")


def rename_conflicts(rows: Sequence[Any], *, lines: Optional[Dict[Tuple[str, str], int]] = None,
                     written: Optional[Dict[int, Tuple[Any, str, str]]] = None
                     ) -> List[str]:
    """One line per holding (account, symbol) whose SPLIT rows, on one
    day or within the split-date window (SPLIT_DATE_WINDOW_DAYS: the
    copies of one event), name more than one rename destination: two
    exports that disagree on a ticker change, a hand-kept line beside
    the broker's row. A rename moves the whole holding to one symbol,
    so the engines would apply the first and find nothing for the
    second: one of the rows is false. With one id (the destination was
    no part of it) the second was dropped as an identical row and never
    shown (backlog TJ-4985); copies a few days apart were never compared
    (TJ-5283). A plain split (no destination, or its own symbol) is not
    a rename.

    The rows are judged by the symbols they carry: taxjson-merge2 passes
    them after ticker.map's mapping, so two destinations the map makes
    one symbol are one rename, and two it keeps apart are refused;
    `written` ({id(row): (row, symbol, symbol_new)} before the mapping)
    names a row's own spelling where the map changed it, and two rows
    written under symbols the map joined can both be right: the remedy
    names the ticker.map line first (`_map_lines`, `_rename_remedy`). Each
    row is named by its file as the project holds it (`inputs/<account>/
    <file>`, the audit's and the missing-history writer's form), with its
    line for a .tt line (`lines`: `source_lines_of`), or by the corporate
    action that made it."""
    by_holding: Dict[Tuple[str, str], List[Tuple[str, str, int]]] = {}
    for i, t in enumerate(rows):
        if str(_row_get(t, "action", "") or "") != "SPLIT":
            continue
        sym = str(_row_get(t, "symbol", "") or "")
        new = str(_row_get(t, "symbol_new", "") or "").strip()
        if not new or new == sym:
            continue
        key = (str(_row_get(t, "account", "") or ""), sym)
        by_holding.setdefault(key, []).append(
            (str(_row_get(t, "date", "") or ""), new, i))
    from taxjson.lib.corporate_timeline import SPLIT_DATE_WINDOW_DAYS
    lines = lines or {}
    written = written or {}

    def where(i: int, dated: bool) -> Tuple[str, bool]:
        """Row i named (its date first when the run spans days), and
        whether the mapping changed its spelling."""
        t = rows[i]
        src = str(_row_get(t, "source", "") or "")
        line = _row_line(t, lines) if src else None
        event = str(_row_get(t, "corp_event_id", "") or "")
        said = []
        if src:
            row_acct = str(_row_get(t, "account", "") or "")
            src = f"inputs/{row_acct}/{src}" if row_acct else src
            said.append(f"in {src}:{line}" if line is not None else f"in {src}")
        if event:
            said.append(f"corporate action {event}")
        text = ", ".join(said) or "a row with no source file"
        if dated:
            text = f"on {_row_get(t, 'date', '')} {text}"
        was = " -> ".join(_written_as(t, written))
        if was != f"{_row_get(t, 'symbol', '')} -> {_row_get(t, 'symbol_new', '')}":
            return f"{text}, written {was}", True
        return text, False

    out: List[str] = []
    for (acct, sym), found in sorted(by_holding.items()):
        for run in _window_runs(found):
            by_new: Dict[str, List[int]] = {}
            for _day, new, i in run:
                by_new.setdefault(new, []).append(i)
            if len(by_new) < 2:
                continue
            days = sorted({d for d, _n, _i in run})
            dated = len(days) > 1
            named = {i: where(i, dated) for _d, _n, i in run}
            both = " and ".join(
                f"{new} ({'; '.join(dict.fromkeys(named[i][0] for i in idx))})"
                for new, idx in sorted(by_new.items()))
            when = (days[0] if not dated else
                    ", ".join(days[:-1]) + f" and {days[-1]}")
            within = (f" (rows within {SPLIT_DATE_WINDOW_DAYS} days of each "
                      f"other are one event)" if dated else "")
            mapped = (" Symbols are shown as ticker.map maps them."
                      if any(m for _t, m in named.values()) else "")
            out.append(
                f"dedup: {sym} is renamed on {when} in account {acct} to "
                f"{len(by_new)} different symbols{within}: {both}. "
                + _rename_remedy(acct, *_map_lines(sym, run, rows, written), mapped))
    return out


def _fill_income_facts(plan: DedupPlan, rows, k: int, i: int,
                       src: str) -> None:
    """Row i, a copy of the kept row k, is dropped: an income fact
    (record date, dealer country ...) that only i states is kept on k.
    The content id leaves those facts out, so the copy the file names
    sorted first decided them, and a known Canadian dealer was lost
    when the plainer statement came first (backlog TJ-0980). A fact the
    two copies state differently keeps k's, with a note. So is a gross
    inferred at an assumed withholding rate (backlog TJ-5548)."""
    from taxjson.model.transaction import INCOME_FACT_FIELDS
    have = plan.fill.setdefault(k, {})
    # A gross inferred at an assumed rate (`withholding_basis`), or got at
    # the payer's stated rate, stays said whichever copy is kept (TJ-5548);
    # a stated rate comes with its mark (TJ-6176).
    for f in INCOME_FACT_FIELDS + ('withholding_basis',):
        new = _row_get(rows[i], f, "") or ""
        if not new:
            continue
        cur = have.get(f) or _row_get(rows[k], f, "") or ""
        if not cur:
            have[f] = new
            if f == 'withholding_basis':
                # Its rate, line, symbol and reversal with it (TJ-6176).
                for g in ('withholding_rate', 'withholding_line',
                          'withholding_symbol', 'withholding_reverses'):
                    if _row_get(rows[i], g, None) not in (None, ""):
                        have[g] = _row_get(rows[i], g, None)
        elif str(cur) != str(new):
            plan.notes.append(
                f"dedup: {_row_brief(rows[k])}: its copy in {src} says "
                f"{f} {new!r}, the kept row {cur!r} — the kept row's is "
                f"used")
    if not have:
        plan.fill.pop(k, None)


def _num(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def _tt_near_duplicates(rows, srcs, keep, is_tt) -> List[str]:
    """A hand-kept .tt line that repeats an exported row never has the
    row's id (the export's description, settle date and gross differ),
    so the id rule above never sees the pair and BOTH are booked. Name
    each kept .tt line whose action, symbol, currency, quantity and
    money equal a kept exported row's on the same trade or settle date
    (audit A2-0295) — warn only: the user decides."""
    exports: Dict[Tuple[str, str, str, float], List[int]] = {}
    tts: List[Tuple[int, Tuple[str, str, str, float]]] = []
    for i in keep:
        s = srcs[i]
        if not s:
            continue
        key = (str(_row_get(rows[i], "action", "") or "").upper(),
               str(_row_get(rows[i], "symbol", "") or "").upper(),
               str(_row_get(rows[i], "currency", "") or "").upper(),
               M.units(_num(_row_get(rows[i], "quantity", 0)), 6))
        if is_tt(s):
            tts.append((i, key))
        else:
            exports.setdefault(key, []).append(i)
    out: List[str] = []
    if not exports:
        return out
    for i, key in tts:
        t = rows[i]
        t_dates = {str(_row_get(t, "date", "") or ""),
                   str(_row_get(t, "date_settle", "") or "")} - {""}
        t_net = _num(_row_get(t, "net_amount", 0))
        for j in exports.get(key, ()):
            e = rows[j]
            e_dates = {str(_row_get(e, "date", "") or ""),
                       str(_row_get(e, "date_settle", "") or "")} - {""}
            e_net = _num(_row_get(e, "net_amount", 0))
            if not t_dates & e_dates:
                continue
            if abs(t_net - e_net) > max(0.01, 0.001 * abs(e_net)):
                continue
            out.append(
                f"dedup: {srcs[i]} line ({_row_brief(t)}, "
                f"{M.shown(t_net, 2):,.2f}) repeats the exported row in {srcs[j]} "
                f"({_row_brief(e)}, {M.shown(e_net, 2):,.2f}) — same symbol, "
                f"quantity and money on the same trade/settle date, but "
                f"not the same id, so BOTH are booked. If the .tt line "
                f"is that trade, delete it.")
            break
    return out


# ------------------------------------------- one moment, several downloads

def _linked_exports(rows: Sequence[Any], plan: DedupPlan, srcs: Sequence[str],
                    accounts: Dict[str, Set[str]], brokers: Dict[str, str]
                    ) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Each export -> its group's name: the downloads of one broker account.
    Two are when the duplicate-rows rule found a copy of one's row in the
    other, or when they name one broker account. Then the same of the links
    that leave no doubt: a copy by the broker's own id, or the account they
    name (two accounts can have one trade alike: `_one_account`)."""
    def groups(pairs: Iterable[Tuple[str, str]]) -> Dict[str, str]:
        group: Dict[str, str] = {}

        def of(s: str) -> str:
            while group.setdefault(s, s) != s:
                s = group[s]
            return s
        for a, b in pairs:
            group[of(a)] = of(b)
        return {s: of(s) for s in list(group)}
    copied = [(i, k) for i, k in plan.copy_of.items() if srcs[i] and srcs[k]]
    holder: Dict[Tuple[str, str], str] = {}
    named = [(s, holder.setdefault((a, brokers.get(s, "")), s))
             for s in sorted(accounts) for a in accounts[s]]
    return (groups([*((srcs[i], srcs[k]) for i, k in copied), *named]),
            groups([*((srcs[i], srcs[k]) for i, k in copied
                      if _content_id(rows[i]) != _row_uid(rows[i])), *named]))


def _one_account(files: Iterable[str], sure: Dict[str, str], plan: DedupPlan) -> bool:
    """Whether the downloads `files` are one broker account's for certain:
    joined to each other by an account they name or a broker's id (`sure`),
    or by overlapping as copies. Files that state no account and have one
    trade alike may be two accounts' (backlog TJ-6290)."""
    first, *rest = sorted(files)
    met = [first]
    for a in met:
        near = [b for b in rest if sure.get(a, a) == sure.get(b, b) or plan.copies(a, b)]
        rest = [b for b in rest if b not in near]
        met += near
    return not rest


def _alike(t: Any, uid: Any) -> Tuple[Any, int]:
    """(what row t's alike fills share, its number among them): its content
    id without the parser's "[fill #N]" mark, and N (1 unmarked). A row that
    keeps its broker's own id is alike no other."""
    said = str(_row_get(t, "description", "") or "")
    mark = FILL_MARK_RE.search(said)
    if mark is None or _content_id(t) != uid:
        return uid, 1
    n = int(re.sub(r"\D", "", mark.group(0)))
    return _content_id(t, description=said[:mark.start()]) or uid, n


def _security(t: Any) -> str:
    """The symbol without its listing's suffix, as the export gives it (a
    ticker.map comes later, so two names it joins are two here:
    `_joined_names`)."""
    return _unlisted(_row_get(t, "symbol", ""))


def _unlisted(symbol: Any) -> str:
    return re.sub(r"\.[A-Za-z]+$", "", str(symbol or ""))


def _joined_names(rows: Sequence[Any],
                  renames: Optional[Sequence[Dict[str, str]]]) -> Dict[str, str]:
    """Each security's name (`_security`) -> one name for all that the books
    hold as one: joined by a rename of `renames` (ticker.map's, applied after
    the duplicates are dropped) or by a row that renames one to the other.
    `renames` None: the map is not known here, and any two may be one."""
    if renames is None:
        return {_security(t): "" for t in rows}
    first: Dict[str, str] = {}

    def of(name: str) -> str:
        while first.setdefault(name, name) != name:
            name = first[name]
        return name
    for symbol in sorted({str(_row_get(t, "symbol", "") or "") for t in rows}):
        for mapping in ({}, *renames):
            first[of(_unlisted(symbol))] = of(_unlisted(map_symbol(symbol, mapping)))
    for t in rows:
        if _row_get(t, "symbol_new", ""):
            first[of(_security(t))] = of(_unlisted(_row_get(t, "symbol_new", "")))
    return {name: of(name) for name in list(first)}


def _under_two_names(beside: Iterable[Tuple[Tuple[str, str], str]],
                     one_name: Dict[str, str]) -> Set[Tuple[Tuple[str, str], str]]:
    """The (moment, security) pairs of `beside` whose security has rows at
    that moment under another name too (`one_name`: `_joined_names`)."""
    names: Dict[Tuple[Tuple[str, str], str], Set[str]] = {}
    for at, name in beside:
        names.setdefault((at, one_name[name]), set()).add(name)
    return {(at, name) for (at, _one), held in names.items() if len(held) > 1 for name in held}


class _Trade:
    """What tells whether two trades' order can move a gain (`_order_tells`)."""
    __slots__ = ("qty", "unit")

    def __init__(self, t: Any):
        self.qty = _num(_row_get(t, "quantity", 0))
        self.unit = M.units(abs(_num(_row_get(t, "net_amount", 0)) / self.qty), 6) if self.qty else 0


def _order_tells(a: _Trade, b: _Trade, one_side: bool) -> bool:
    """Whether which of two trades of one security and moment came first can
    move a gain: one buys and the other sells, or (`one_side`) their prices
    differ."""
    if (a.qty > 0) != (b.qty > 0) or not a.qty or not b.qty:
        return True
    return one_side and a.unit != b.unit


# The rows that move neither units nor cost.
_PAID = ("DIVIDEND", "TAX")
# Units below this are none (a sum of fractions).
_UNITS_EPS = 1e-6


def _of_the_second(instant: str, second: str) -> bool:
    """A row's `instant` can be of the UTC `second` ("" where unknown)."""
    return not instant or not second or instant[:_SECOND] == second


def _never_short(rows: Sequence[Any], keep: Sequence[int], when: Sequence[Tuple[str, str]],
                 moment: Tuple[str, str], security: str) -> bool:
    """The account holds enough of the security before the moment for every
    sale in it, by its trades alone: False where any other row of it that
    carries units (a split, a transfer) stands before the moment's end."""
    held = sold = 0.0
    for i in keep:
        if when[i] > moment or _security(rows[i]) != security:
            continue
        qty = _num(_row_get(rows[i], "quantity", 0))
        if str(_row_get(rows[i], "action", "") or "") != "BUYSELL":
            if qty and str(_row_get(rows[i], "action", "") or "") not in _PAID:
                return False
        elif when[i] < moment:
            held += qty
            if held < -_UNITS_EPS:
                return False
        elif qty < 0:
            sold -= qty
    return held >= sold - _UNITS_EPS


# (Not "take the file out": that drops its other days, and nothing would say
# so afterwards.)
_ONE_FOR_THEM = ("put one download from the broker that covers every day and every broker account of "
                 "these files, and at least two days with trades, in their place (a file only taken "
                 "out takes its other days with it).")
_ADD_ONE = ("add one download that covers the whole day and at least one other day with trades, for "
            "every broker account of these files (a row two files hold is booked once). If this line "
            f"stays, {_ONE_FOR_THEM}")


def _order_said(rows: Sequence[Any], doubts: Dict[Tuple[str, str, str], List[Tuple[int, int]]],
                shown: Dict[str, str]) -> List[str]:
    """The ATTENTION lines of the moments whose order the downloads do not
    settle, one per two files and reason: (reason, file, file) -> the pairs
    of rows, as booked."""
    out: List[str] = []
    for (why, ka, kb), pairs in sorted(doubts.items(), key=lambda d: d[0][0] == UNSHOWN):
        a, b = _pair_names(shown, ka, kb)
        ex = "; ".join(f"{_row_brief(rows[x])} at {_num(_row_get(rows[x], 'price', 0)):g}, then "
                       f"{_row_get(rows[y], 'action', '?')} {_num(_row_get(rows[y], 'quantity', 0)):g} "
                       f"at {_num(_row_get(rows[y], 'price', 0)):g}"
                       for x, y in pairs[:_DEDUP_EXAMPLES])
        more = f"; +{len(pairs) - _DEDUP_EXAMPLES} more" if len(pairs) > _DEDUP_EXAMPLES else ""
        lacks = f"{a} and {b} each hold a trade of one moment that the other lacks, and "
        head = (f"{a} and {b} list rows of one moment in two orders (one may have been sorted "
                f"again in a spreadsheet)" if why == AGAINST else
                f"{a} and {b} hold rows of one moment that the downloads give no one order for"
                if why == CLASH else
                f"{shown[ka]} holds rows of one moment, and its dates do not show whether it lists "
                f"the newest first" if why == UNSHOWN else
                f"{lacks}only the days each covers say which came first" if why == INFERRED else
                f"{lacks}neither shows which came first")
        cure = _ONE_FOR_THEM if why in (AGAINST, CLASH) else _ADD_ONE
        out.append(f"dedup: {head}: booked as {ex}{more}. The other order can give another gain. "
                   f"If the order booked is not the true one, {cure}")
    return out


def _doubt_files(why: str, words: Dict[str, List[int]], x: int, y: int,
                 sides: Optional[Tuple[str, str]], unshown: Set[str]) -> Tuple[str, str]:
    """The two files a doubt of rows x and y names; one twice where the
    doubt is that file's own direction."""
    if sides:
        return min(sides), max(sides)
    if why == UNSHOWN:
        f = min((s for s in unshown if x in words[s] or y in words[s]), default=min(unshown))
        return f, f
    a = min(s for s, w in words.items() if x in w)
    b = min((s for s, w in words.items() if y in w and s != a),
            default=min(s for s in words if s != a))
    return min(a, b), max(a, b)


def order_downloads(rows: Sequence[Any], plan: DedupPlan,
                    source_accounts: Optional[Dict[str, Any]] = None,
                    source_brokers: Optional[Dict[str, str]] = None,
                    listings: Optional[Dict[str, Listing]] = None,
                    country: Optional[str] = None,
                    renames: Optional[Sequence[Dict[str, str]]] = None
                    ) -> Tuple[List[int], List[str]]:
    """The rows `plan` keeps, in the order they are booked, and what is said
    of it. The copies kept are the first-named file's, so the rows of one
    date and time that several downloads of one account hold stood in an
    order none of them gives (backlog TJ-6290): they take the order the
    downloads give (lib/download_order `moment_order`), each security's in
    the places its rows held. Every other row keeps its place: a .tt line, a
    row of another broker account, a moment one download alone holds, one
    with two accounts' rows that a file of one of them holds in part, one
    whose files may be two accounts' (`_one_account`), and one the downloads
    do not settle. A security another export has rows of at that moment, or
    one that trades there under two names the books join (`_joined_names`),
    keeps its order whole and nothing is said of it: the downloads cannot
    place the other rows among its own. Where they leave open which of two
    other trades came first, a line says so if it can move a gain.
    `listings`: how each file lists its rows (`source_listings_of`); a file
    it does not name shows its direction by holding two days."""
    keep = list(plan.keep)
    srcs = [source_identity(_row_get(t, "source", ""), _row_get(t, "source_key", ""))
            for t in rows]
    shown = {s: str(_row_get(t, "source", "") or "") for s, t in zip(srcs, rows)}
    exports = {s for s in srcs if s and not shown[s].lower().endswith(TT_SUFFIX)}
    if len(exports) < 2:
        return keep, []
    accounts = {s: set((source_accounts or {}).get(s) or ()) for s in exports}
    for s, t in zip(srcs, rows):
        if s in exports and _row_get(t, "source_account", ""):
            accounts[s].add(str(_row_get(t, "source_account", "")))
    group, sure = _linked_exports(rows, plan, srcs, accounts, source_brokers or {})
    when = [(str(_row_get(t, "date", "") or ""), str(_row_get(t, "time", "") or ""))
            for t in rows]
    # Each kept row's instant, a copy's fraction where its own has none.
    instants = [str(_row_get(t, "instant", "") or "") for t in rows]
    for i, k in plan.copy_of.items():
        if len(instants[k]) <= _SECOND and instants[i].startswith(instants[k] or "-"):
            instants[k] = instants[i]
    keep = _by_instant(keep, when, instants)

    # Each group's moments: file -> its rows there, a copy as the row kept.
    # An export that lists each security apart gives one for each.
    known = listings or {}
    lists: Dict[Tuple[str, str, str, str, str], Dict[str, Dict[int, None]]] = {}
    span: Dict[str, Tuple[Tuple[str, str], Tuple[str, str]]] = {}
    unread: Set[Tuple[str, str, str]] = set()
    for i, s in enumerate(srcs):
        if s not in group:
            continue
        lo, hi = span.get(s, (when[i], when[i]))
        span[s] = (min(lo, when[i]), max(hi, when[i]))
        k = plan.copy_of.get(i, i)
        if when[k] != when[i]:
            continue            # (one id, two times: the kept row's stands)
        part = _security(rows[i]) if s in known and known[s].grouped else ""
        lists.setdefault((group[s], *when[i], instants[k][:_SECOND], part), {}).setdefault(
            s, {})[k] = None
        if s in known and (f"{when[i][0]} {_row_get(rows[i], 'symbol', '')}" if part
                           else when[i][0]) in known[s].unshown:
            unread.add((s, when[i][0], part))
    # The direction the group's downloads that show one share.
    ways: Dict[str, Set[str]] = {}
    for s in group:
        way = known[s].way if s in known else OLDEST if span[s][0][0] != span[s][1][0] else ""
        if way:
            ways.setdefault(group[s], set()).add(way)
    place = {i: p for p, i in enumerate(keep)}
    # The rows of a security at one (date, time) that its gain can turn on,
    # whatever file holds them.
    beside: Dict[Tuple[Tuple[str, str], str], List[int]] = {}
    for i in keep:
        if str(_row_get(rows[i], "action", "") or "") not in _PAID:
            beside.setdefault((when[i], _security(rows[i])), []).append(i)
    two_names = _under_two_names(beside, _joined_names(rows, renames))
    doubts: Dict[Tuple[str, str, str], List[Tuple[int, int]]] = {}
    for (g, day, clock, _sec, part), held in lists.items():
        if len(held) < 2:
            continue
        words = {s: list(w) for s, w in held.items()}
        today = sorted({k for w in words.values() for k in w}, key=place.__getitem__)
        # (Every download lists them all as booked: as one download would.)
        if (len(today) < 2 or all(len(instants[k]) > _SECOND for k in today)
                or all(w == today for w in words.values())):
            continue
        # (An export of one account cannot place another's trades among its
        # own, though a third file of both links the two.)
        held_for = {str(_row_get(rows[k], "source_account", "") or "") for k in today} - {""}
        if len(held_for) > 1 and any(held_for - accounts[s] for s in words):
            continue
        # A download covers one stretch of time: the first and the last day
        # it reaches tell which end of this moment it is cut at.
        ends = frozenset(s for s in words if span[s][0][0] < day and span[s][1] == (day, clock))
        starts = frozenset(s for s in words if span[s][1][0] > day and span[s][0] == (day, clock))
        gaps = frozenset(s for s, w in words.items()
                         if span[s][0][0] < day < span[s][1][0] and len(w) < len(today))
        unshown = {s for s in words if (
            (s, day, part) in unread if s in known else span[s][0][0] == span[s][1][0])}
        security = {k: _security(rows[k]) for k in today}
        # One of this day alone that lacks a row of it was taken during the day.
        midday = frozenset(s for s, w in words.items() if len(w) < len(today)
                           and span[s][0][0] == day and span[s][1] == (day, clock))
        here = set(today)
        # `apart`: securities these downloads alone cannot order; `shared`:
        # those too that a row of another kind of file (.tt) stands among.
        apart: Set[str] = set()
        shared: Set[str] = set()
        for name in set(security.values()):
            places = [place[k] for k in today if security[k] == name]
            others = [i for i in beside.get(((day, clock), name), ())
                      if i not in here and _of_the_second(instants[i], _sec)]
            if (any(srcs[i] in exports for i in others)
                    or ((day, clock), name) in two_names):
                apart.add(name)
            if name in apart or any(places[0] < place[i] < places[-1] for i in others):
                shared.add(name)
        way = ways.get(g, set())
        got = moment_order(today, words, {k: _alike(rows[k], _row_uid(rows[k])) for k in today},
                           ends, starts, gaps, frozenset(unshown),
                           MIXED if len(way) > 1 else next(iter(way), ""), security, midday, shared,
                           _one_account(words, sure, plan))
        for p, k in zip([place[k] for k in today], got.rows):
            keep[p] = k
        trades: Dict[str, List[int]] = {}
        for k in got.rows:
            if (str(_row_get(rows[k], "action", "") or "") == "BUYSELL"
                    and security[k] not in apart):
                trades.setdefault(security[k], []).append(k)
        for name, mine in trades.items():
            facts = {k: _Trade(rows[k]) for k in mine}
            one_side: Optional[bool] = None
            for n, x in enumerate(mine):
                for y in mine[n + 1:]:
                    why = got.doubt(x, y)
                    if not why:
                        continue
                    if one_side is None:
                        # Average cost: two sales in a row, or two purchases, give
                        # one gain in either order unless the account goes short or
                        # another file's row can stand between them.
                        one_side = name in shared or not (
                            country and is_canada(country) and _never_short(
                                rows, plan.keep, when, (day, clock), name))
                    if _order_tells(facts[x], facts[y], one_side):
                        files = _doubt_files(why, words, x, y, got.sides(x, y), unshown)
                        doubts.setdefault((why, *files), []).append((x, y))
    return keep, _order_said(rows, doubts, shown)


def deduplicate(transactions: List[TaxTransaction], return_dropped: bool = False,
                *, source_accounts: Optional[Dict[str, Any]] = None,
                source_brokers: Optional[Dict[str, str]] = None,
                report=None, check_renames: bool = True,
                lines: Optional[Dict[Tuple[str, str], int]] = None,
                tt_files: Optional[Dict[str, Dict[str, Any]]] = None,
                listings: Optional[Dict[str, Listing]] = None,
                country: Optional[str] = None,
                renames: Optional[Sequence[Dict[str, str]]] = None):
    """Remove duplicate transactions (rules: `plan_dedup`), a moment's rows
    in the order the downloads that hold them give (`order_downloads`).

    With `return_dropped=True` returns `(kept, dropped)` so callers can
    report which rows collapsed (useful when --dedup removes more rows
    than expected and the user needs to audit which broker/account/date
    combinations are colliding). The default-False signature preserves
    backwards compatibility with the bare `deduplicate(txs)` callers.
    `report`, when given, is a file the ATTENTION/note lines go to.
    A row kept although another kept row shares its id (separate
    records) gets the id `<id>~<n>`.
    Two renames of one holding to different symbols (one day, or within
    the split-date window) are refused first (`rename_conflicts`:
    RenameDestinationConflict, an InputContentError naming each row,
    with its line for a .tt line: `lines`, `source_lines_of`), before
    any row is dropped — unless `check_renames` is False: taxjson-merge2
    refuses them after its ticker.map mapping instead (backlog TJ-5283).
    So is a .tt file that only repeats another one of its account
    (`repeated_tt_files`: RepeatedTtFile), where the files' lines are
    given (`tt_files`).
    """
    if check_renames:
        conflicts = rename_conflicts(transactions, lines=lines)
        if conflicts:
            raise RenameDestinationConflict(" ".join(conflicts))
    repeated = repeated_tt_files(transactions, tt_files or {})
    if repeated:
        raise RepeatedTtFile(" ".join(repeated))
    plan = plan_dedup(transactions, source_accounts, source_brokers, tt_files)
    for i, new_id in plan.relabel.items():
        transactions[i].id = new_id
    for i, facts in plan.fill.items():
        for f, v in facts.items():
            if isinstance(transactions[i], dict):
                transactions[i][f] = v
            else:
                setattr(transactions[i], f, v)
    order, order_said = order_downloads(transactions, plan, source_accounts, source_brokers,
                                       listings, country, renames)
    kept = [transactions[i] for i in order]
    dropped = [transactions[i] for i in plan.drop]
    if report is not None:
        for line in plan.attention + order_said:
            emit_line(f"warning: ATTENTION: {line}", file=report)
        for line in plan.notes:
            emit_line(f"note: {line}", file=report)

    if return_dropped:
        return kept, dropped
    return kept


def _dict_of(value) -> Dict[Any, Any]:
    return value if isinstance(value, dict) else {}


def source_accounts_of(metadata_blocks) -> Dict[str, List[str]]:
    """Merge the `source_accounts` maps (input file -> hashed broker
    account ids) of parsed-source metadata blocks. An entry of another
    shape is no account list: ignored, as a plain sort or a conversion
    must not stop on it (backlog TJ-1225)."""
    out: Dict[str, List[str]] = {}
    for meta in metadata_blocks:
        if isinstance(meta, dict):
            for f, accts in _dict_of(meta.get("source_accounts")).items():
                if not isinstance(accts, list):
                    continue
                out[str(f)] = sorted(set(out.get(str(f), ())) | {
                    a for a in accts if isinstance(a, str)})
    return out


def source_brokers_of(metadata_blocks) -> Dict[str, str]:
    """Merge the `source_brokers` maps (input file -> `generic:<name>`)
    of parsed-source metadata blocks."""
    out: Dict[str, str] = {}
    for meta in metadata_blocks:
        if isinstance(meta, dict):
            for f, b in _dict_of(meta.get("source_brokers")).items():
                if b:
                    out.setdefault(str(f), str(b))
    return out


def source_listings_of(metadata_blocks) -> Dict[str, Listing]:
    """The `source_listings` maps (input file -> how it lists its rows,
    lib/download_order `Listing`) of parsed-source metadata blocks."""
    out: Dict[str, Listing] = {}
    for meta in metadata_blocks:
        if isinstance(meta, dict):
            for f, said in _dict_of(meta.get("source_listings")).items():
                if isinstance(said, dict):
                    out[str(f)] = Listing(str(said.get("way") or ""),
                                          frozenset(map(str, said.get("unshown") or ())),
                                          bool(said.get("grouped")))
    return out


def _doc_metadata_blocks(text: str) -> List[Any]:
    """The metadata of a stage document and of every source it merged
    (metadata.sources[].original_metadata); [] when absent or
    unreadable."""
    from taxjson.lib.tx_load import strip_json_comments
    try:
        doc = json.loads(strip_json_comments(text))
    except ValueError:
        return []
    meta = doc.get("metadata") if isinstance(doc, dict) else None
    if not isinstance(meta, dict):
        return []
    sources = meta.get("sources")
    return [meta] + [s.get("original_metadata")
                     for s in (sources if isinstance(sources, list) else ())
                     if isinstance(s, dict)]


def _doc_source_accounts(text: str) -> Dict[str, List[str]]:
    """metadata.source_accounts of a stage document and of every source
    it merged (metadata.sources[].original_metadata); {} when absent or
    unreadable (the rows' own source_account still applies). A stage
    that passes rows through (taxjson-sort, taxjson-convert-currency)
    writes it back as its own metadata.source_accounts."""
    return source_accounts_of(_doc_metadata_blocks(text))


@guard_main("taxjson-sort")
def main():
    parser = argparse.ArgumentParser(description="Sort and optionally deduplicate transactions")
    parser.add_argument("input", nargs="?", help="Input JSON file (default: stdin)")
    parser.add_argument("--dedup", action="store_true", help="Remove duplicate transactions")
    parser.add_argument("--strict", action="store_true", help="Fail on validation errors")
    parser.add_argument("--no-validation", action="store_true", help="Skip validation")
    args = parser.parse_args()

    # Load input through the shared loader funnel (file: tx_load.load_
    # transactions; stdin: the pipeline's stdin loader) — `#` comments,
    # qty alias, type guards; a malformed row is a clean error.
    # The per-file broker accounts are read whether or not this pass
    # dedups, and written out again: a plain sort dropped them, and a
    # later dedup took two accounts' identical fills for copies
    # (backlog TJ-0976).
    meta_accounts: Dict[str, List[str]] = {}
    meta_brokers: Dict[str, str] = {}
    meta_lines: Dict[Tuple[str, str], int] = {}
    meta_tt: Dict[str, Dict[str, Any]] = {}
    meta_listings: Dict[str, Listing] = {}
    try:
        if args.input:
            transactions = load_transactions(Path(args.input))
            _text = Path(args.input).read_text(encoding="utf-8")
            meta_accounts = _doc_source_accounts(_text)
            meta_brokers = source_brokers_of(_doc_metadata_blocks(_text))
            meta_lines = source_lines_of(_doc_metadata_blocks(_text))
            meta_tt = tt_files_of(_doc_metadata_blocks(_text))
            meta_listings = source_listings_of(_doc_metadata_blocks(_text))
        else:
            import io
            from taxjson.lib.pipeline import load_stdin_transactions
            from taxjson.lib.cli_diag import read_stdin_utf8
            _stdin = read_stdin_utf8()      # UTF-8 whatever the locale
            transactions = load_stdin_transactions(io.StringIO(_stdin))
            meta_accounts = _doc_source_accounts(_stdin)
            meta_brokers = source_brokers_of(_doc_metadata_blocks(_stdin))
            meta_lines = source_lines_of(_doc_metadata_blocks(_stdin))
            meta_tt = tt_files_of(_doc_metadata_blocks(_stdin))
            meta_listings = source_listings_of(_doc_metadata_blocks(_stdin))
    except ValueError as e:
        emit_line(f"{PROG}: error: {e}")
        sys.exit(EXIT_FAILURE)

    # Validate transactions (unless disabled). NEVER drops a row:
    # without --strict each schema error is a `<prog>: warning:` line
    # (the pipeline's diag-marker format, so it lands in the .sum) and
    # the row flows on; with --strict they are errors and we abort.
    if not args.no_validation:
        transactions, errors = validate_transactions(transactions)
        if errors:
            level = 'error' if args.strict else 'warning'
            for err in errors:
                emit_line(f"{PROG}: {level}: validation: {err}")
            if args.strict:
                emit_line(f"{PROG}: error: aborting due to {len(errors)} "
                          f"validation error(s) (--strict)")
                sys.exit(EXIT_FAILURE)
            emit_line(f"{PROG}: warning: {len(errors)} validation error(s) "
                      f"above; every row was KEPT (no row is dropped by "
                      f"validation) — fix the input or run with --strict "
                      f"to abort.")
    
    # Sort first, then dedup. Dedup keeps the *first* occurrence of each
    # UID — if it ran before sort, the survivor depended on input-file
    # ordering rather than chronology. Re-running over a re-ordered
    # concatenation of the same data could then keep a different row.
    # `taxjson-merge2` has always done sort→dedup; this brings the bare
    # `taxjson-sort --dedup` into the same order.
    transactions = sort_transactions(transactions)

    if args.dedup:
        # The per-file broker accounts the parse recorded (kept by
        # taxjson-merge under metadata.sources[].original_metadata):
        # the same rule merge2 and the fee report apply (A2-0297).
        transactions = deduplicate(transactions, report=sys.stderr,
                                   source_accounts=meta_accounts,
                                   source_brokers=meta_brokers,
                                   lines=meta_lines, tt_files=meta_tt,
                                   listings=meta_listings)

    # Sort is a passthrough — preserve full input precision so downstream
    # calculations don't see truncated values.
    output_data = {"transactions": [tx.to_dict() for tx in drop_instants(transactions)]}
    if meta_accounts or meta_brokers:
        output_data["metadata"] = {k: v for k, v in (
            ("source_accounts", meta_accounts),
            ("source_brokers", meta_brokers)) if v}

    json.dump(output_data, sys.stdout, indent=2, sort_keys=True)
    _out.put("")  # Add final newline


if __name__ == "__main__":
    main()
