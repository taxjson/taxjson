#!/usr/bin/env python3
"""Resolve broker corporate-action events into taxjson rows.

Usage:
    taxjson-corp-actions --brokerage ib IB.csv --country canada > corp.json
    taxjson-corp-actions --brokerage ib stmt_q1.csv stmt_q2.csv \\
        --country canada --elections elections.json > corp.json

All events from all years are surfaced — even old ones — because corp
actions shape inventory across years. An unresolved 2024 spinoff would
leave the 2025 pool wrong; the downstream `taxjson-gains --year` filter
takes care of selecting which year actually realizes the gain.

Elections are stored next to the CSV as `.<csv>.elections` (a hidden
JSON file) by default. On first run with new events the tool prompts
interactively (TTY required); on subsequent runs the saved elections
let it emit deterministically without prompts. A non-TTY run that hits
an unresolved event errors out instead of silently picking a default —
the wrong tax treatment is much worse than a hung pipeline.

Multiple input files: pass several CSV paths and the extractor runs
once per file; events concatenate. The default hidden elections file
only makes sense for a single file, so `--elections` is required when
more than one input is given.

Every event prompt also offers an `ignore` option for IB noise rows
(cross-listing journals, sub-account moves, etc.) that look like corp
actions but aren't economically taxable events. Ignored events still
go into the elections file, so future runs skip them silently.
"""
from __future__ import annotations

from taxjson.lib.stage_msg import emit_line
import argparse
import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from taxjson.lib import out as _out
from taxjson.lib.safe_write import write_atomic
from taxjson.lib.country import add_country_argument

from taxjson.lib.corp_actions import (
    CorporateAction,
    ElectionRecord,
    apply_auto_defaults,
    HINTS_BY_ELECTION,
    IGNORE_ELECTION,
    join_unasked_mergers,
    Manifest,
    combine_broker_copies,
    options_for,
    parse_ib_corporate_actions,
    parse_questrade_corporate_actions,
    rates_converter,
    read_tt_sales, tt_row_keys, tt_sales_for,
    resolve_event,
    SHELTERED_ELECTION_MODES,
    SHELTERED_ELECTIONS_DEFAULT,
    sheltered_default_applies,
    share_allocated_basis,
    sheltered_default_rows,
)
from taxjson.lib.rbc_corp_actions import parse_rbc_corporate_actions
from taxjson.parsers.registry import SPECS, recorded_id
from taxjson.lib.corp_extract import extract_events, map_tables
from taxjson.lib.exchanges_by_hand import (Beside, Other, as_questrade_rows,
                                           csv_lines, hand_lines, left_unbooked, map_joins,
                                           refuse_carried_by_hand, warn_one_ticker)
from taxjson.lib.questrade_exchanges import say_unbooked
from taxjson.lib.exit_codes import EXIT_ELECTIONS_REQUIRED, EXIT_INPUT


# (parser id → extractor), the parsers whose registry entry says they
# extract corporate actions (taxjson.parsers.registry: `corp_actions`;
# tests/test_parser_registry.py holds the two together). Each extractor
# takes a CSV path plus an account label and returns a list of
# CorporateAction events. Extractors that don't natively report an
# account (Questrade's CSV puts the account # in a column we ignore for
# now) accept the label from `--account-name` so downstream tools see
# the right pool key. `--brokerage` takes a parser's other spellings too.
EXTRACTORS = {
    'ib': parse_ib_corporate_actions,
    'questrade': parse_questrade_corporate_actions,
    'rbc_direct': parse_rbc_corporate_actions,
}
_BROKERAGE_CHOICES = sorted(x for s in SPECS if s.corp_actions
                            for x in (s.id, *s.aliases))


def _statements_meta(csv_paths, reads) -> dict:
    """The output's metadata entries of the statements the events were
    read from: their shown names (`statements`), and the symbol spellings
    the reads counted (`reads`, lib/symbol_case: written where one is not
    upper case, for `tjs run`'s check of two spellings of one symbol,
    backlog TJ-4606)."""
    from taxjson.lib.brokerages.base import shown_name
    from taxjson.lib.symbol_case import spellings_meta
    return {'statements': [shown_name(p) for p in csv_paths],
            **spellings_meta(reads)}


def _spellings_from(specs) -> list:
    """(folder, JSON) of each --spellings-from ACCOUNT=FILE. Exits 2
    naming one that is not ACCOUNT=FILE or whose file is missing,
    unreadable or not a JSON object: skipped, the check would pass and
    the run save the elections it is to refuse (backlog TJ-4616)."""
    docs = []
    for spec in specs:
        acct, _eq, path = spec.partition('=')
        try:
            if not (acct and path):
                raise ValueError("not ACCOUNT=FILE")
            doc = json.loads(Path(path).read_text(encoding='utf-8'))
            if not isinstance(doc, dict):
                raise ValueError("not a JSON object")
        except (OSError, ValueError) as e:
            emit_line(f"taxjson-corp-actions: error: --spellings-from "
                      f"{spec}: {getattr(e, 'strerror', None) or e}",
                      file=sys.stderr)
            raise SystemExit(EXIT_INPUT)
        docs.append((f"inputs/{acct}/", doc))
    return docs


def _read_events(args, csv_paths):
    """(the events of `csv_paths`, one per id across the account's broker
    accounts: combine_broker_copies keeps overlapping statements once and
    adds a second broker account's holding; the spellings read). The
    extractor's own default account label stays unless --account-name
    was given. Exits 2 on a ticker.map or an export it cannot read, and
    before any election is read or saved when the events spell a symbol
    two ways that differ only in letter case, among themselves or with an
    output of --spellings-from, and no ticker.map line says which they
    are (lib/symbol_case): the id one spelling gives must not take an
    election saved under the other's (backlog TJ-4616)."""
    from taxjson.lib.brokerages.base import BrokerageParseError
    from taxjson.lib.symbol_case import refusal
    renames = case = None
    if args.ticker_map and Path(args.ticker_map).exists():
        try:
            renames, case = map_tables(Path(args.ticker_map))
        except (OSError, ValueError) as e:
            emit_line(f"taxjson-corp-actions: error: {args.ticker_map}: {e}",
                      file=sys.stderr)
            raise SystemExit(EXIT_INPUT)
    reads: list = []        # the spellings read (lib/symbol_case, TJ-4606)
    try:
        events = extract_events(extractor_for(args.brokerage_id), csv_paths,
                                args.account_name, renames=renames, case=case,
                                spellings=reads,
                                symbol_codes=args.symbol_codes,
                                booked=tt_row_keys(getattr(args, 'tt', None)))
    except BrokerageParseError as e:
        emit_line(f"taxjson-corp-actions: error: {e}", file=sys.stderr)
        raise SystemExit(EXIT_INPUT)
    own = {'metadata': {'source': 'taxjson-corp-actions',
                        **_statements_meta(csv_paths, reads)},
           'transactions': [{'symbol': s} for _w, seen in reads
                            for by in seen.values() for s in by]}
    said = refusal([(f"inputs/{args.account_name or ''}/", own)]
                   + _spellings_from(args.spellings_from))
    if said:
        _out.error(said[0], prog="taxjson-corp-actions", details=said[1])
        raise SystemExit(EXIT_INPUT)
    return combine_broker_copies(events), reads


def _transfers_beside(spec: str, where: str) -> List[dict]:
    """The transfer rows a parse (`spec`: ACCOUNT=FILE) kept out of the books,
    from the file beside it; none where it has no such file."""
    path = Path(spec.partition('=')[2])
    try:
        doc = json.loads(path.with_name(path.stem + '_transfers.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    if not isinstance(doc, dict):
        return []
    # (a row there does not say which export it is of)
    files = (doc.get('metadata') or {}).get('input_files') or ()
    at = where + (str(files[0]) if len(files) == 1 else '*.csv')
    return [{**t, 'where': at} for t in doc.get('transactions') or () if isinstance(t, dict)]


def _beside(args) -> Beside:
    """What the run holds beside the events: the .tt files' lines and row
    keys, the map's renames, and the rows of every account's parse (a cost
    carry-over moves each account's shares of the old ticker), a row two
    exports of an account hold once, as the merge keeps it. The rows of a
    generic CSV of an account whose lines are read are lines too. An account's
    transfers are in the file beside each parse (`--transfers-out`), read for
    Questrade's exchanges, the only ones left UNBOOKED for them."""
    from taxjson.bin.taxjson_sort import plan_dedup, source_accounts_of, source_brokers_of
    tmap = Path(args.ticker_map) if args.ticker_map else None
    renames, case = map_tables(tmap) if tmap and tmap.exists() else ({}, None)
    books: Dict[str, List[dict]] = {}
    metas: Dict[str, List[dict]] = {}
    parses: Dict[str, List[Tuple[str, List[Path]]]] = {}
    questrade = extractor_for(args.brokerage_id) is parse_questrade_corporate_actions
    generic: Set[str] = set()           # the files read by a column mapping
    moved: Dict[str, List[dict]] = {}
    for spec, (where, doc) in zip(args.spellings_from, _spellings_from(args.spellings_from)):
        rows = [{**t, 'where': f"{where}{t.get('source') or ''}"}
                for t in doc.get('transactions') or () if isinstance(t, dict)]
        books.setdefault(where, []).extend(rows)
        meta = doc.get('metadata') or {}
        if str(meta.get('source_brokerage') or '').split(':')[0] == 'generic':
            generic |= {t['where'] for t in rows}
        moved.setdefault(where, []).extend(_transfers_beside(spec, where) if questrade else ())
        metas.setdefault(where, []).append(meta)
        if extractor_for(meta.get('source_brokerage')):
            parses.setdefault(where, []).append(
                (meta['source_brokerage'], [Path(p) for p in meta.get('input_files') or ()]))
    for where, rows in books.items():
        plan = plan_dedup(rows, source_accounts_of(metas[where]), source_brokers_of(metas[where]))
        books[where] = [rows[i] for i in plan.keep]
    own = f"inputs/{args.account_name or ''}/"
    made: Dict[str, List[dict]] = {}
    for where in [own, *(f"inputs/{n}/" for n in args.pooled_with)]:
        rows = books.get(where, [])
        made[where] = [t for t in rows if t['where'] in generic]
        if where in books:
            books[where] = [t for t in rows if t['where'] not in generic]

    tt_of: Dict[str, List[str]] = {}
    for spec in args.pooled_tt:
        name, _eq, path = spec.partition('=')
        tt_of.setdefault(name, []).append(path)

    def events_of(where: str, besides: Any = None) -> Callable[[], List[CorporateAction]]:
        def read() -> List[CorporateAction]:
            # (the account's own stage says what its exports leave unbooked;
            # two brokers' events of one id are two holdings, no copies)
            with contextlib.redirect_stderr(io.StringIO()):
                return [e for broker, files in parses.get(where, ())
                        if extractor_for(broker) is not besides for e in combine_broker_copies(extract_events(
                            extractor_for(broker), files, where,
                            renames=renames or None, case=case))]
        return read
    return Beside(
        lines=hand_lines(args.tt, tmap) + csv_lines(made[own]),
        books=[t for rows in books.values() for t in rows],
        own=books[own] + moved.get(own, []) if own in books else None,
        renames=renames,
        joined=map_joins(tmap),
        booked=tt_row_keys(args.tt),
        events=events_of(own, extractor_for(args.brokerage_id)),
        others={n: Other(books.get(f"inputs/{n}/", []) + moved.get(f"inputs/{n}/", []),
                         events_of(f"inputs/{n}/"),
                         # (the RENAMEs of every account are in the run's map)
                         [x for x in hand_lines(tt_of.get(n, ())) if x.action != 'RENAME']
                         + csv_lines(made[f"inputs/{n}/"]))
                for n in args.pooled_with})


def _refuse_conflicts(manifest: Manifest, shown: str,
                      account: Optional[str]) -> None:
    """Exit 2, before any election is applied or asked, on each event two
    saved elections could apply to, choosing differently
    (Manifest._spelling_conflicts, backlog TJ-4622): each said, its
    `tjs elections` line naming the account."""
    for msg, details in manifest.migration_conflicts:
        _out.error(f"{msg} (the elections file {shown})",
                   prog="taxjson-corp-actions",
                   details=[d.replace("<account>", account) if account
                            else d for d in details])
    if manifest.migration_conflicts:
        raise SystemExit(EXIT_INPUT)


def extractor_for(label):
    """The extractor of a parser named by its id or any spelling (a
    sources list's or a group's label, folded through the registry), or
    None for a parser without one."""
    return EXTRACTORS.get(recorded_id(label))


def _default_manifest_path(csv_path: Path) -> Path:
    """`<dir>/.<csv-filename>.elections` — sits next to the CSV, hidden
    by default so it doesn't clutter directory listings but is easy to
    find via `ls -a` when the user wants to audit decisions."""
    return csv_path.parent / f".{csv_path.name}.elections"


def _format_options(options) -> str:
    """The numbered option list of the election prompt: the key on the
    number's line, its description wrapped under it."""
    lines = []
    for i, (key, desc) in enumerate(options, start=1):
        lines.append(f"  [{i}] {key}")
        lines.extend(_out.wrap(desc, indent="      ", stream=sys.stderr))
    return "\n".join(lines)


# Said with an event of a sheltered (registered) account when it is
# asked (sheltered_elections = "ask", or an event the default does not
# book — corp_actions.sheltered_default_applies): the election sets the
# cost the holdings view and the sheltered books carry, and no tax in
# the account depends on it; the holdings still count for the taxable
# accounts' superficial-loss rule (Canada, CA-SL-*) or wash-sale rule
# (USA, US-WASH-*), each country's own.
def sheltered_note(country: str) -> str:
    """The sentence (no final period) said with a sheltered account's
    event, in the project's country's terms."""
    from taxjson.lib.country import is_usa
    rule = "wash-sale" if is_usa(country) else "superficial-loss"
    return (f"sheltered account: this election sets the holdings' cost "
            f"in the books — no tax in this account; its holdings still "
            f"count for the {rule} rule")


def _prompt_election(event: CorporateAction, country: str,
                     sheltered: bool = False) -> ElectionRecord:
    """Walk the user through one event. Always includes an `ignore` option
    at the end, regardless of country/event_type, since IB noise is the
    common case where no country-specific tax rule applies. `sheltered`:
    the event is a sheltered account's — said (sheltered_note), still
    asked."""
    options = options_for(country, event.action_type)
    if not options or options == [IGNORE_ELECTION]:
        # No country rule for this event type — only `ignore` makes sense.
        # The user can still mark it ignored and move on.
        _out.warn(f"no {country} rule for event type "
                  f"'{event.action_type}'",
                  details=["You can ignore this event, or add a rule in "
                           "taxjson.lib.corp_actions."])

    doc = _out.Doc(stream=sys.stderr)
    doc.section(f"EVENT {event.event_id}")
    doc.para(event.summary(), indent="  ")
    if sheltered:
        note = sheltered_note(country)
        doc.para(note[0].upper() + note[1:] + ".", indent="  ")
    doc.kv([("account", event.account),
            ("qty disposed", f"{event.qty_disposed:g}"),
            ("qty received", f"{event.qty_received:g}")], indent="  ")
    if event.raw_descriptions:
        doc.line("  source rows:")
        for d in event.raw_descriptions:
            doc.line(f"    {d}")
    doc.section("Tax treatment options")
    doc.line(_format_options(options))
    _out.put("", file=sys.stderr)
    doc.print(file=sys.stderr)
    _out.put("", file=sys.stderr)

    # input() writes its prompt to stdout, which leaks into the emitted
    # JSON when the user redirects output to a file. Print prompts to
    # stderr ourselves and call input() with no argument so it stays
    # silent on stdout. Same pattern applies to every prompt below.
    def _ask(prompt: str) -> str:
        sys.stderr.write(prompt)
        sys.stderr.flush()
        return input().strip()

    while True:
        choice = _ask(f"Choose an option [1-{len(options)}, "
                      f"Enter = 1 {options[0][0]}]: ")
        if not choice:
            choice = "1"            # Enter takes the listed default
        try:
            idx = int(choice) - 1
            # Explicit range check: int('0')-1 == -1 previously fell
            # into Python NEGATIVE indexing and silently elected the
            # LAST option (`ignore`) — a correctness trap, not a typo.
            if not 0 <= idx < len(options):
                raise IndexError
            key, _ = options[idx]
            break
        except (ValueError, IndexError):
            _out.put(f"  invalid choice '{choice}' — pick a number from "
                     f"the list", file=sys.stderr)
    _out.put(f"  Recorded: {key}", file=sys.stderr)

    # Some elections need extra numeric input (FMV, allocated ACB, etc).
    # Prompt for each declared hint and store on the manifest record.
    # Empty input was previously coerced to 0 silently, which meant a
    # user pressing Enter to "skip" recorded `fmv_per_share=0.0` and
    # emitted zero-value tax rows. Confirm explicitly when the user
    # wants 0 so the choice is conscious.
    hints: dict = {}
    for hint_spec in HINTS_BY_ELECTION.get(key, []):
        hint_key, prompt_text = hint_spec[0], hint_spec[1]
        # Optional third element: needed(event) predicate — skip the prompt
        # when the event already carries the number (broker-reported FMV).
        if len(hint_spec) > 2 and not hint_spec[2](event):
            continue
        # The explanation once; a re-entry asks for the number only.
        _out.put("", file=sys.stderr)
        for ln in _out.wrap(f"{hint_key}: {prompt_text}", indent="  ",
                            hang="    ", stream=sys.stderr):
            print(ln, file=sys.stderr)
        while True:
            raw = _ask(f"  {hint_key} = ")
            if raw == '':
                confirm = _ask(
                    f"  empty input — record {hint_key}=0? "
                    f"(y to confirm, anything else to re-enter): "
                )
                if confirm.lower() != 'y':
                    continue
                raw = '0'
            try:
                val = float(raw)
            except ValueError:
                _out.put(f"  '{raw}' isn't a number — try again", file=sys.stderr)
                continue
            from taxjson.lib.corp_actions import hint_value_problem
            prob = hint_value_problem(hint_key, val)
            if prob:
                _out.put(f"  {prob} — try again", file=sys.stderr)
                continue
            hints[hint_key] = val
            break

    notes = _ask("Notes (optional, will be saved with the election): ")
    return ElectionRecord(
        event_id=event.event_id,
        summary=event.summary(),
        election=key,
        notes=notes,
        hints=hints,
        read_event_id=event.read_event_id,
    )


def _load_manifest_or_die(path: Path) -> Manifest:
    try:
        return Manifest.load(path)
    except ValueError as e:
        emit_line(f"taxjson-corp-actions: error: {e}", file=sys.stderr)
        raise SystemExit(EXIT_INPUT)


def _update_or_die(path: Path, change):
    """lib/elections_save `update` (Manifest.update: load, change, save
    as one locked step, backlog TJ-0544; requires_taxjson raised), its
    refusals one error line, exit 2, as a load's; a requires_taxjson the
    save raised one note line each."""
    from taxjson.lib import elections_save
    from taxjson.lib.requires import raised_note
    from taxjson.lib.safe_write import LockLinkError
    try:
        # (the run's prompt and auto-elections, or the tool run alone:
        # a filed year's lock records the edit as taxjson's)
        man, result, raised = elections_save.update(path, change,
                                                    by="taxjson")
    except (ValueError, LockLinkError) as e:
        emit_line(f"taxjson-corp-actions: error: {e}", file=sys.stderr)
        raise SystemExit(EXIT_INPUT)
    for line in raised_note(raised, Path(path).parent.parent.parent):
        emit_line(f"note: {line}.", file=sys.stderr)
    return man, result


def _log_saved(log: Optional[str], records) -> None:
    """Append each saved ElectionRecord of `records` to the --saved-log
    file (one JSON line each; nothing without one)."""
    if not log:
        return
    from dataclasses import asdict
    with open(log, 'a', encoding='utf-8') as f:
        for rec in records:
            f.write(json.dumps(asdict(rec), sort_keys=True) + '\n')


def _tell_holdings_apart(rows: List[dict], earlier: List[dict]) -> None:
    """Two broker accounts of one taxjson account can hold the same number of
    shares, and `combine_broker_copies` keeps their copies of a spin-off apart
    where the cash in lieu is of two currencies: their rows are then equal,
    field for field, and the merge took the second for a repeat of the first
    (half the new shares were gone). `rows`, a copy's, equal to one of
    `earlier`, its event's copies before it, say which holding they are of; so
    do new shares as many as another's whose part of the cost differs by an
    odd cent. taxjson-merge2 `_two_accounts_rows` reads the mark. A SPLIT is
    one event of the security, whoever holds it. (Two brokers' copies are two
    runs of this program: taxjson-merge2 `_two_brokers_rows`.)"""
    def like(r):
        return ({**r, 'net_amount': None, 'price': None}
                if r.get('action') == 'BUYSELL' else r)
    for r in rows:
        same = sum(1 for e in earlier if like(e) == like(r))
        earlier.append(dict(r))
        if same and r.get('action') != 'SPLIT':
            r['description'] = f"{r.get('description') or ''} (holding {same + 1})"


def _emit_resolved(events: List[CorporateAction], manifest: Manifest,
                   country: str, fx=None,
                   sheltered_default: frozenset = frozenset(),
                   tt_sales: Optional[List[dict]] = None,
                   beside: Optional[Beside] = None) -> dict:
    """Emit taxjson rows for every event. Events whose election is
    `ignore` produce no rows (resolve_event returns an empty list).
    Hints stored on the manifest record (FMV, ACB allocation, etc.)
    flow into the country rule via `resolve_event`. An event id in
    `sheltered_default` with no saved election is a sheltered account's
    event booked without asking (corp_actions.sheltered_default_rows);
    a saved election always wins. An exchange `beside` (the person's lines,
    the parses) has in the books by hand, or whose cost cannot be carried
    that day, is left UNBOOKED (lib/exchanges_by_hand, TJ-6644)."""
    transactions = []
    emitted_event_count = 0
    ignored = 0
    defaulted = []
    # Overlapping statement CSVs (partial-year + full-year downloads)
    # surface the same corporate event once per file: emitting each copy
    # scaled the pool by the ratio twice (or disposed the source twice).
    # But the same event in a SECOND broker account is a second holding,
    # not a duplicate — combine_broker_copies tells the two apart (it is
    # idempotent; main() already applied it and printed its notes).
    events = join_unasked_mergers(
        combine_broker_copies(events, stream=io.StringIO()), sheltered_default)
    beside = beside or Beside()
    # The shares each cost carry-over (a SPLIT that renames) was exchanged
    # for: the run compares them with the position (TJ-0950).
    carried = {}
    # One election over the listings of one spin-off moves its amount once
    # (TJ-6478).
    copies = {}
    for ev in events:
        copies.setdefault(ev.event_id, []).append(ev)
    shared = {}
    for eid, group in copies.items():
        rec = manifest.get(eid)
        if rec is not None:
            shared.update(zip(map(id, group), share_allocated_basis(
                group, rec.election, rec.hints)))
    spun: Dict[str, List[dict]] = {}
    for ev in events:
        rec = manifest.get(ev.event_id)
        if rec is None and ev.event_id not in sheltered_default:
            raise RuntimeError(f"event {ev.event_id} unresolved at emit time")
        sales = tt_sales_for(ev, events, tt_sales)
        rows = (sheltered_default_rows(ev, country, sales) if rec is None else
                resolve_event(ev, rec.election, country=country,
                              hints=shared[id(ev)], fx=fx, tt_sales=sales))
        why = left_unbooked(ev, rows, events, beside, country)
        if why:
            say_unbooked(ev.exchange_rows, why, beside.booked)
            continue
        rows = as_questrade_rows(ev, rows, beside)
        warn_one_ticker(ev, rows, events, beside, country)
        if rec is None:
            emitted_event_count += 1
            transactions.extend(rows)
            defaulted.append(ev.event_id)
        else:
            if rows:
                emitted_event_count += 1
                transactions.extend(rows)
            else:
                ignored += 1
        _tell_holdings_apart(rows, spun.setdefault(ev.event_id, []))
        if ev.qty_disposed > 0 and any(
                r.get('action') == 'SPLIT' and r.get('symbol_new')
                and r['symbol_new'] != r.get('symbol') for r in rows):
            carried[ev.event_id] = (carried.get(ev.event_id, 0.0)
                                    + ev.qty_disposed)
    return {
        'transactions': transactions,
        'metadata': {
            'source': 'taxjson-corp-actions',
            'country': country,
            'event_count': emitted_event_count,
            'ignored_count': ignored,
            # A sheltered account's events booked without asking.
            'sheltered_defaults': sorted(set(defaulted)),
            'carryover_exchanged': carried,
        },
    }


def _unresolved(events, manifest):
    return [ev for ev in events if manifest.get(ev.event_id) is None]


# Exit code when elections are REQUIRED but prompting isn't possible
# (--no-input or no TTY): lib/exit_codes EXIT_ELECTIONS_REQUIRED, distinct
# from 2 (usage/data errors) so orchestrators and GUIs can branch on "needs
# a decision" vs "broken".


def _pending_doc(missing: List[CorporateAction], manifest_path: Path,
                 country: str, sheltered: bool = False) -> dict:
    """Machine-readable pending-elections document — everything a GUI
    (or `tjs elections --set`) needs to resolve each event without a
    TTY: the event's identity/quantities/source rows, every available
    election with its description, and the numeric hints that election
    would prompt for (hint `needed` predicates evaluated against THIS
    event, so a broker-reported FMV drops its hint here exactly like
    the interactive path skips the prompt)."""
    pending = []
    for ev in missing:
        options = []
        for key, desc in options_for(country, ev.action_type):
            hints = []
            for hint_spec in HINTS_BY_ELECTION.get(key, []):
                if len(hint_spec) > 2 and not hint_spec[2](ev):
                    continue
                hints.append({"key": hint_spec[0],
                              "prompt": hint_spec[1]})
            options.append({"election": key, "description": desc,
                            "hints": hints})
        pending.append({
            "event_id": ev.event_id,
            "summary": ev.summary(),
            "account": ev.account,
            "action_type": ev.action_type,
            "qty_disposed": ev.qty_disposed,
            "qty_received": ev.qty_received,
            # Decision-relevant facts a renderer can show without
            # parsing the summary string (first step toward a numeric
            # consequence preview).
            "date": ev.date,
            "fmv": ev.fmv,
            "currency": ev.currency,
            "ratio_new": ev.ratio_new,
            "ratio_old": ev.ratio_old,
            "source_rows": list(ev.raw_descriptions or []),
            # A spin-off's fraction paid in cash: the holding was
            # entitled to it too (`tjs elections --pending` says so; the
            # s.86.1 allocation covers it, CA-CORP-05; backlog TJ-0166).
            "cash_in_lieu": float(ev.cash_in_lieu or 0.0),
            "cash_in_lieu_currency": ev.cash_in_lieu_currency or "",
            "fraction_in_lieu": float(ev.fraction_in_lieu or 0.0),
            "cash_in_lieu_date": ev.cash_in_lieu_date or "",
            # [[day, fraction, cash], ...] when the cash was paid on
            # more than one day (the date above is the first; TJ-5057).
            "cash_in_lieu_parts": [list(p) for p in
                                   ev.cash_in_lieu_parts or ()],
            "options": options,
            # A sheltered account's event that is asked: no tax in the
            # account depends on it (sheltered_note).
            "sheltered": bool(sheltered),
            # The id the export's spelling gave it, kept with an
            # election `tjs elections --set` saves (backlog TJ-4616).
            **({"read_event_id": ev.read_event_id}
               if ev.read_event_id else {}),
        })
    return {"schema_version": 1, "country": country,
            "elections_file": str(manifest_path), "pending": pending}


def main():
    parser = _corp_actions_parser()
    _corp_actions_options(parser)
    args = parser.parse_args()
    csv_paths, manifest_path = _corp_actions_check_args(args)

    events, reads = _read_events(args, csv_paths)

    if args.list_only:
        # A live exact Doc: each line printed when it is added, as the
        # print() it replaces printed it.
        d = _out.Doc(exact=True, width_=0, live=True)
        for ev in events:
            d.line(f"{ev.event_id}  {ev.summary()}")
        return

    if not events:
        # Empty result is still a valid JSON document — keeps downstream
        # pipelines that always feed this output into `taxjson-merge`
        # working without conditional logic.
        json.dump({'transactions': [], 'metadata': {
            'source': 'taxjson-corp-actions', 'country': args.country, 'event_count': 0,
        }}, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
        return

    manifest = _load_manifest_or_die(manifest_path)
    # The manifest as the messages name it: the run's own form, never
    # the absolute path it passes (backlog TJ-0216).
    shown = args.elections_shown or str(manifest_path)

    # Rekey elections saved under the pre-2026-07 opaque hash ids to
    # the human-legible scheme — silently, before anything consults
    # the manifest, so an id-scheme change never re-prompts for (or
    # orphans) decisions the user already made. Each save is a locked
    # load-change-save of the file as it is then (Manifest.update): an
    # election `tjs elections --set` saved meanwhile is kept (backlog
    # TJ-0544).
    if manifest.migrate_legacy(events) and not args.decisions_only:
        manifest, _n = _update_or_die(
            manifest_path, lambda m: m.migrate_legacy(events))
    for _note in manifest.migration_notes:
        emit_line(f"note: {_note}.", file=sys.stderr)
    _refuse_conflicts(manifest, shown, args.account_name)

    # Auto-defaults first: event types with exactly one sane treatment
    # (name changes) are elected without prompting — the manifest record
    # is still written, so the audit trail is intact and `tjs elections
    # --redo` can override like any hand-made election.
    # --ask-event: that event only — another event's election is never
    # saved by a redo of one (backlog TJ-0847).
    in_scope = (events if args.ask_event is None
                else [ev for ev in events if ev.event_id == args.ask_event])
    auto_applied = apply_auto_defaults(in_scope, manifest, args.country)
    if auto_applied and not args.decisions_only:
        manifest, auto_applied = _update_or_die(
            manifest_path,
            lambda m: apply_auto_defaults(in_scope, m, args.country))
        _log_saved(args.saved_log,
                   [manifest.records[ev.event_id] for ev in auto_applied
                    if ev.event_id in manifest.records])
        for ev in auto_applied:
            emit_line(f"note: auto-elected {ev.event_id} ({ev.summary()}) — "
                      f"no decision required; `tjs elections --redo` to "
                      f"override.", file=sys.stderr)

    missing = _unresolved(events, manifest)
    # A sheltered account's spin-off or merger: booked without asking
    # (corp_actions.SHELTERED_DEFAULT) unless --sheltered-elections ask.
    # Never written to the manifest, so a later election there wins and
    # "ask" brings the question back.
    sheltered_default = frozenset()
    if args.sheltered and args.sheltered_elections == 'zero':
        sheltered_default = frozenset(
            ev.event_id for ev in missing if sheltered_default_applies(ev))
        missing = [ev for ev in missing
                   if ev.event_id not in sheltered_default]
    # --ask-event: the other events without an election are neither asked
    # about nor booked here (backlog TJ-0847).
    not_asked = ({ev.event_id for ev in missing
                  if ev.event_id != args.ask_event}
                 if args.ask_event is not None else set())
    missing = [ev for ev in missing if ev.event_id not in not_asked]

    if missing:
        _corp_actions_refuse(args, missing, shown, manifest_path)

        _out.put(
            f"\nFound {len(missing)} new corp-action event(s) needing an election.\n"
            f"Decisions will be saved to {shown} for future runs.\n",
            file=sys.stderr,
        )
        for ev in missing:
            try:
                rec = _prompt_election(ev, args.country,
                                       sheltered=args.sheltered)
            except (EOFError, KeyboardInterrupt):
                # Answers given SO FAR are already saved (per-event
                # save below) — losing six typed FMVs to a Ctrl-C at
                # event 7 defeated the whole atomic-manifest design,
                # and EOF used to print two stacked tracebacks.
                _out.put(f"\ntaxjson-corp-actions: interrupted — "
                         f"{shown} keeps the elections answered "
                         f"so far; rerun to continue with the rest.",
                         file=sys.stderr)
                raise SystemExit(EXIT_ELECTIONS_REQUIRED)
            # Saved at once (never lose answers), under the lock.
            manifest, _ = _update_or_die(
                manifest_path, lambda m, rec=rec: m.set(rec) or True)
            _log_saved(args.saved_log, [rec])
            if args.decisions_only:
                # The save re-read the file: a run of shared exports
                # keeps its legacy-id rekeys and auto-defaults in memory
                # only (backlog TJ-1118).
                manifest.migrate_legacy(events)
                apply_auto_defaults(in_scope, manifest, args.country)
        _out.put(f"\nElections saved to {shown}\n", file=sys.stderr)

    fx = _corp_actions_rates(args)
    if not_asked:
        emit_line(f"note: {len(not_asked)} other event(s) without an "
                  f"election not asked (only {args.ask_event} was): "
                  f"`tjs run` asks about them.", file=sys.stderr)
        events = [ev for ev in events if ev.event_id not in not_asked]
    beside = _beside(args)
    try:
        out = _emit_resolved(events, manifest, args.country, fx=fx,
                             sheltered_default=sheltered_default,
                             tt_sales=read_tt_sales(args.tt or []), beside=beside)
        refuse_carried_by_hand(events, out['transactions'], beside)
    except (KeyError, ValueError) as e:
        # A saved election the rules cannot apply (an unknown election
        # key, a misspelled or missing hint): refuse by name instead of
        # a traceback — or, worse, silently $0 rows (audit S072-07).
        msg = e.args[0] if e.args else str(e)
        emit_line(f"taxjson-corp-actions: error: {msg} (the elections "
                  f"file {shown})", file=sys.stderr)
        raise SystemExit(EXIT_INPUT)
    # The statements the events were read from, by their shown names:
    # `tjs audit` names them beside a corporate-action row, as a
    # parsed row names its export (backlog TJ-0359). Not `input_files`,
    # which the export checks read as broker exports of their own.
    out['metadata'].update(_statements_meta(csv_paths, reads),
                           # (taxjson-merge2 `_two_brokers_rows`)
                           brokerage=recorded_id(args.brokerage_id))
    json.dump(out, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")


def _corp_actions_parser() -> argparse.ArgumentParser:
    """corp-actions: the parser, with its brokerage, input, country,
    elections file, account, rates, currency and decisions-only options."""
    parser = argparse.ArgumentParser(
        description=(
            "Resolve broker corporate-action events into taxjson rows. "
            "Manages an elections file automatically so re-runs are "
            "deterministic; prompts only when new events appear and a TTY "
            "is available."
        )
    )
    parser.add_argument(
        '--brokerage',
        dest='brokerage_id',
        required=True,
        choices=_BROKERAGE_CHOICES,
        help="Brokerage that produced the statement",
    )
    parser.add_argument(
        'inputs',
        nargs='+',
        metavar='input',
        help=(
            "Broker statement CSV(s). Multiple files are extracted in "
            "order and their events concatenated. Use --elections when "
            "passing more than one file."
        ),
    )
    add_country_argument(
        parser, help="Tax jurisdiction whose election rules to apply "
                     "(required): canada | usa")
    parser.add_argument(
        '--elections',
        help=(
            "Path to the elections file (a project's "
            "inputs/<account>/elections.json). Defaults to `.<csv>.elections` "
            "next to the input CSV — hidden by leading dot so it doesn't "
            "clutter listings."
        ),
    )
    parser.add_argument(
        '--elections-shown', metavar='TEXT', default=None,
        help="How the messages name the elections file (`tjs run` "
             "passes it as `tjs elections` shows it: relative to the "
             "project, ../inputs/<account>/elections.json for shared "
             "exports); default: --elections as given.",
    )
    parser.add_argument(
        '--account-name',
        metavar='NAME',
        default=None,
        help=(
            "Account label stamped on every emitted taxjson row (e.g. "
            "'Margin', 'RRSP', 'TFSA', 'LIRA'). Matches the equivalent "
            "flag on taxjson-brokerage so corp-action rows pool correctly "
            "with the broker's other trades for the same account. When "
            "omitted, the extractor's own DEFAULT_ACCOUNT (e.g. 'IB', "
            "'Questrade') is kept — previously this defaulted to the "
            "literal 'default', causing rows from the same security to "
            "split across two pools when taxjson-brokerage was run "
            "without --account-name on the same data."
        ),
    )
    parser.add_argument(
        '--rates', metavar='FILE', default=None,
        help="Rates file (the conversion stage's `DATE TIME FROM TO RATE` "
             "lines) used to express a cross-currency exchange's value in "
             "each leg's own currency at the event date.",
    )
    parser.add_argument(
        '--base-currency', metavar='CUR', default=None,
        help="The rates file's target (base) currency (default: the "
             "--country's home currency, CAD or USD).",
    )
    parser.add_argument(
        '--decisions-only', action='store_true',
        help='Save to the elections file only the elections answered at '
             'the prompt: never a rekey of old ids or an automatic '
             'election (a file shared by every year, written by no run as '
             'a side effect)')
    return parser


def _corp_actions_options(parser: argparse.ArgumentParser) -> None:
    """corp-actions: the parser's ticker.map, spelling, symbol-code,
    sheltered-account, .tt, single-event, saved-log, listing, no-input
    and pending-elections options."""
    parser.add_argument(
        '--ticker-map', metavar='FILE', default=None,
        help="The project's ticker.map (`tjs run` passes it): a "
             "temporary code it already renames is not warned about.",
    )
    parser.add_argument(
        '--pooled-with', metavar='ACCOUNT', action='append', default=[],
        help="Another taxable account of the project (`tjs run` passes each, for a "
        "taxable account): a row of its generic CSVs may have a Questrade exchange "
        "in the books by hand, and in Canada, where the accounts are one cost pool, "
        "the exchange's cost is not carried over while it keeps shares of the old "
        "ticker")
    parser.add_argument(
        '--pooled-tt', metavar='ACCOUNT=FILE', action='append', default=[],
        help="One of the .tt files of a --pooled-with account (`tjs run` passes "
        "each): a line there may have a Questrade exchange in the books by hand")
    parser.add_argument(
        '--spellings-from', metavar='ACCOUNT=FILE', action='append',
        default=[], help="A parse or corporate-action output of the run "
        "(`tjs run` passes each): the events' symbol spellings are "
        "checked with the ones it read before an election is read.")
    parser.add_argument(
        '--symbol-codes', metavar='FILE', default=None,
        help="The account's internal-code record (`tjs run` passes "
             "work/<acct>_symbol_codes.state): a Questrade chain booked "
             "under an internal code takes the listing it resolves to.",
    )
    parser.add_argument(
        '--sheltered', action='store_true',
        help="The account is sheltered (registered): no tax in the "
             "account depends on an election, which only sets the "
             "holdings' cost; the holdings still count for the "
             "superficial-loss / wash-sale rule (`tjs run` passes "
             "it). See --sheltered-elections.",
    )
    parser.add_argument(
        '--sheltered-elections', choices=SHELTERED_ELECTION_MODES,
        default=SHELTERED_ELECTIONS_DEFAULT,
        help="With --sheltered: \"zero\" (the default) books a spin-off "
             "or merger that has no saved election without asking — a "
             "spin-off's new shares at $0 cost, the parent keeping its "
             "cost; a merger's new shares taking the old shares' cost; "
             "\"ask\" asks as in a taxable account ([settings] "
             "sheltered_elections).",
    )
    parser.add_argument(
        '--tt', metavar='FILE', action='append', default=[],
        help="One of the account's .tt files (`tjs run` passes each): "
             "a spin-off's fraction sold there by hand is its cash in "
             "lieu booked, not an UNBOOKED warning.",
    )
    parser.add_argument(
        '--ask-event', metavar='ID', default=None,
        help="Ask only about this event (`tjs elections --redo --event "
             "ID`): no other event is asked about or elected, and the "
             "rows of an event that has no election are left out of the "
             "output (`tjs run` asks about it).",
    )
    parser.add_argument(
        '--saved-log', metavar='FILE', default=None,
        help="Append each election this run saves (one JSON line: the "
             "record) to FILE: `tjs elections --redo` reads it to tell "
             "its own answers from an election another command saved "
             "meanwhile when it puts the cleared ones back (backlog "
             "TJ-0955).",
    )
    parser.add_argument(
        '--list', dest='list_only', action='store_true',
        help="Just print extracted events; don't prompt, don't write, don't emit JSON.",
    )
    parser.add_argument(
        '--no-input', action='store_true',
        help="Never prompt, even at a TTY — unresolved events exit "
             f"{EXIT_ELECTIONS_REQUIRED} (see --pending-json).",
    )
    parser.add_argument(
        '--pending-json', metavar='FILE', default=None,
        help="When elections are required and prompting isn't possible, "
             "write the pending events (with their options and hints) "
             "as JSON to FILE for a GUI or `tjs elections --set` to "
             "resolve.",
    )
    parser.add_argument(
        '--pending-json-shown', metavar='TEXT', default=None,
        help="How the note names --pending-json (`tjs run` passes it "
             "relative to the project, work/<account>_pending_elections"
             ".json); default: --pending-json as given.",
    )


def _corp_actions_check_args(args: argparse.Namespace) -> Tuple[List[Path], Path]:
    """corp-actions: the base currency (the country's home currency
    unless given), the inputs and the ticker.map checked, and the
    elections file's path (required when more than one input is given)."""
    if not args.base_currency:
        # Country-blind CAD used to be the default (re-audit A2-1363).
        from taxjson.lib.country import home_currency
        args.base_currency = home_currency(args.country)

    csv_paths = [Path(p) for p in args.inputs]
    missing = [p for p in csv_paths if not p.exists()]
    if missing:
        for p in missing:
            emit_line(f"taxjson-corp-actions: error: input CSV not found: {p}",
                      file=sys.stderr)
        raise SystemExit(EXIT_INPUT)
    if args.ticker_map and not Path(args.ticker_map).exists():
        # A named --ticker-map that does not exist is refused, not
        # silently skipped (re-audit A2-1436).
        emit_line(f"taxjson-corp-actions: error: no such file: --ticker-map "
                  f"{args.ticker_map}", file=sys.stderr)
        raise SystemExit(EXIT_INPUT)

    if args.elections:
        manifest_path = Path(args.elections)
    elif len(csv_paths) == 1:
        manifest_path = _default_manifest_path(csv_paths[0])
    else:
        # The hidden `.<csv>.elections` default would silently bind to
        # one of N files; we'd rather force an explicit choice than guess.
        emit_line(
            "taxjson-corp-actions: error: --elections is required when multiple input files are given "
            "(the default hidden elections file is per-file and can't safely cover "
            "multiple CSVs).",
            file=sys.stderr,
        )
        raise SystemExit(EXIT_INPUT)
    return csv_paths, manifest_path


def _corp_actions_refuse(args: argparse.Namespace, missing: List[CorporateAction], shown: str,
                         manifest_path: Path) -> None:
    """corp-actions: the events without an election refused when no one
    can be asked (--no-input, or no terminal to answer on), the pending
    elections written to --pending-json first when it names a file."""
    if args.no_input or not sys.stdin.isatty():
        reason = ("--no-input" if args.no_input
                  else "no terminal to answer on")
        _out.error(
            f"{len(missing)} corp-action event(s) need an election "
            f"— not asked: {reason}", prog="taxjson-corp-actions",
            details=[f"- {ev.event_id}: {ev.summary()}"
                     for ev in missing]
            + [f"Answer at a terminal (`tjs run`), or set each "
               f"with `tjs elections ACCOUNT --set EVENT_ID=ELECTION`; "
               f"the elections are saved in {shown}."])
        if args.pending_json:
            doc = _pending_doc(missing, manifest_path, args.country,
                               sheltered=args.sheltered)
            Path(args.pending_json).parent.mkdir(parents=True,
                                                 exist_ok=True)
            write_atomic(
                Path(args.pending_json),
                json.dumps(doc, indent=2, sort_keys=True),
                encoding="utf-8")
            # Named as the run names its work/ files, never by the
            # absolute path it passes (backlog TJ-0602).
            emit_line(f"taxjson-corp-actions: note: pending elections "
                      f"written to "
                      f"{args.pending_json_shown or args.pending_json}",
                      file=sys.stderr)
        raise SystemExit(EXIT_ELECTIONS_REQUIRED)


def _corp_actions_rates(args: argparse.Namespace) -> Optional[Callable[..., Optional[float]]]:
    """corp-actions: the converter of --rates that values a cross-currency
    exchange in each leg's currency; None without the file, or when it
    is unusable (said)."""
    fx = None
    if args.rates:
        try:
            fx = rates_converter(Path(args.rates), args.base_currency)
        except (OSError, ValueError) as e:
            emit_line(f"taxjson-corp-actions: warning: rates file "
                      f"{args.rates} unusable ({e}); cross-currency "
                      f"exchanges are booked in the consideration's "
                      f"currency.", file=sys.stderr)
    return fx


if __name__ == '__main__':
    main()
