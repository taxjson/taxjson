"""`tjs check-tt`: every line of the .tt files read with the parsers
`tjs run` uses (lib/tt_format and the dated-event readers),
and every problem named with its file and line — the run and
`taxjson-convert-tt` stop at the first malformed line; this goes on, so
one pass shows them all.

A line is one of: blank or a comment; a row of the books (BUYSELL,
DIVIDEND, OPENING, an ACQUIRED pair, ...); a dated event or declaration
the run reads but never books as a row (JOURNAL, RENAME, INKIND,
`OPENING ... cost=unknown`, ALLOWLOSS, NOTOWN, the FX-on-cash ledger
lines). An error is a line the run would refuse (a typo'd action, a bad
date or number, an OPENING in a crypto account, two declarations that
disagree);
a warning is what the run would say about the line and book anyway (a
bare symbol in an equity account, an unknown market suffix, a last line
without a line end). Nothing is written.

    check_project(root, accounts)       the project's accounts' .tt files
    check_paths(paths, account=...)     the files named
    render(doc, details=...)            the report
"""
from __future__ import annotations


import contextlib
import io
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple
from taxjson.project.accounts import AccountSettings, configured_accounts, typed_account
from taxjson.lib import out as _out

ERROR = "error"
WARNING = "warning"
# The kinds a line is counted as.
KIND_ROW = "row"
KIND_EVENT = "event"
KIND_BLANK = "blank"


# (an account's files, its name, whether it holds shares) -> what the run says.
Repeats = Callable[[List[Path], str, bool], List[str]]


@dataclass
class Problem:
    severity: str           # ERROR | WARNING
    where: str              # "<file>:<n>" (file as the report names it)
    file: str
    line: int               # 0: the file as a whole
    message: str            # without the `where: ` prefix
    text: str = ""          # the line as written, stripped

    def as_dict(self) -> Dict[str, Any]:
        return {"severity": self.severity, "where": self.where,
                "file": self.file, "line": self.line,
                "message": self.message, "text": self.text}


@dataclass
class FileReport:
    file: str               # as the report names it
    path: Path
    account: str
    lines: int = 0          # lines in the file
    rows: int = 0           # rows of the books (an ACQUIRED pair: 2)
    events: int = 0         # dated events and declarations
    problems: List[Problem] = field(default_factory=list)
    # The rows of the books each line read as: (line, the line as
    # written, stripped, the row) — for the checks across lines
    # (_taxable_transfers).
    txs: List[Tuple[int, str, Dict[str, Any]]] = field(
        default_factory=list)

    @property
    def errors(self) -> int:
        return sum(1 for p in self.problems if p.severity == ERROR)

    @property
    def warnings(self) -> int:
        return sum(1 for p in self.problems if p.severity == WARNING)

    def as_dict(self) -> Dict[str, Any]:
        return {"file": self.file, "account": self.account,
                "lines": self.lines, "rows": self.rows,
                "events": self.events, "errors": self.errors,
                "warnings": self.warnings}


def _strip_where(msg: str, where: str) -> str:
    """The parsers prefix their message with `<where>: `; the report
    prints the place once."""
    msg = str(msg).strip()
    for pfx in (f"{where}: ", f"{where}:"):
        if msg.startswith(pfx):
            return msg[len(pfx):].lstrip()
    return msg


def _captured_warnings(buf: io.StringIO, where: str) -> List[str]:
    """The `warning: ...` lines the parsers print while reading a line
    (bare or unknown suffix, an odd fee), each without its labels."""
    out: List[str] = []
    for raw in buf.getvalue().splitlines():
        s = raw.strip()
        if not s:
            continue
        low = s.lower()
        for label in ("warning:", "note:"):
            if low.startswith(label):
                s = s[len(label):].strip()
                break
        out.append(_strip_where(s, where))
    return out


def _refuse_inkind_total(ln: Dict[str, Any],
                         row_sizes: Optional[Dict[str, List[float]]],
                         unread: Optional[Callable[[str], bool]] = None) -> None:
    """The run's stop on an option's INKIND line whose price and total
    disagree (backlog TJ-1163): at a size the project's transfer rows state,
    which the run values the line at (it outranks 100, backlog TJ-1289), else
    at the contract's size (a MULT line, else 100). (Its "assumed 100" note
    is not this line's.)
    `unread(symbol)` (_sizes_unread, of the line's option) true: a row the
    run has yet to read may state the size, so the line is a warning for
    now (backlog TJ-1288); and a
    line that agrees, at a size the last run's transfer rows state or at
    the contract's own when they state none, is a warning then too, since
    the export may now state another (the line's own word of the books'
    state: TJ-5850's reviews, TJ-5859)."""
    from taxjson.lib import in_kind as IK
    sizes = (row_sizes or {}).get(str(ln.get("symbol")), [])
    with contextlib.redirect_stderr(io.StringIO()):
        bad = IK.line_total_problem(ln, *sizes)
    if bad:
        text = bad.replace(
            f"the INKIND line {ln.get('source') or ''}: ", "INKIND ", 1)
        if unread is not None and unread(str(ln.get("symbol"))):
            _out.put(f"warning: {text}; the broker's transfer row may state "
                     f"another contract size: `tjs run` reads it and checks the "
                     f"line at that size", sys.stderr)
            return
        raise ValueError(text)
    if IK.total_judged(ln) and unread is not None and unread(str(ln.get("symbol"))):
        # (it agreed at a size an export the run has not read may change)
        if sizes:
            at = ("the contract size the last run's transfer rows state ("
                  + "/".join(f"{s:g}" for s in sorted(set(sizes))) + ")")
        else:
            with contextlib.redirect_stderr(io.StringIO()):
                own = IK.contract_size(IK.Leg("", "", {"symbol": str(ln.get("symbol") or "")}, ""))
            at = (f"the contract size {own:g} (no transfer row the last run read "
                  f"states one)")
        _out.put(f"warning: INKIND {ln.get('symbol') or ''}: its total agrees at {at}, but "
                 f"an export the run has not read as it is now may state another: `tjs run` "
                 f"reads it and checks the line at that size", sys.stderr)


def _sized_rows(root: Path, names: Iterable[str]) -> Iterator[Tuple[str, str, str, float]]:
    """(account, broker, symbol, size) of each transfer row in work/ of the
    accounts that states an option's contract size (IB's), when a run has
    parsed them."""
    from taxjson.lib.transfer_in import sidecar_rows
    for a, b, t in sidecar_rows(Path(root) / "work", list(names)):
        try:
            size = float(t.get("multiplier") or 0.0)
        except (TypeError, ValueError):
            continue
        if size > 0 and t.get("contract_size_basis") != "assumed":
            yield a, b, str(t.get("symbol") or "").upper(), size


def _row_sizes(root: Path, names: Iterable[str]) -> Dict[str, List[float]]:
    """symbol -> the contract sizes the accounts' transfer rows in work/
    state (`_sized_rows`)."""
    out: Dict[str, List[float]] = {}
    for _a, _b, sym, size in _sized_rows(root, names):
        out.setdefault(sym, []).append(size)
    return out


def _row_sources(root: Path, names: Iterable[str]) -> Dict[str, Set[Tuple[str, str]]]:
    """symbol -> the (account, broker) whose transfer rows in work/ state
    its contract size (`_sized_rows`): the exports a line of that option is
    judged by (`_export_gone`), keyed as `_row_sizes` keys the sizes."""
    out: Dict[str, Set[Tuple[str, str]]] = {}
    for a, b, sym, _size in _sized_rows(root, names):
        out.setdefault(sym, set()).add((a, b))
    return out


def _sizes_unread(root: Path, names: Iterable[str],
                  relied: Iterable[Tuple[str, str]] = ()) -> bool:
    """An export of the accounts whose transfer rows can state a contract
    size (IB's, a generic mapping's) that the books do not hold as it is
    now, by its content, never by its time alone (backlog TJ-1330, TJ-5850):
    no parsed file in work/; else by the last full run's record of what it
    read (lib/fingerprint_record `recorded_fingerprint`, the record the
    books' check reads: `_recorded_as_now`), added or changed since; a
    record there that cannot be read says nothing of what the run read, so
    every export is unread (A2-1155); with none (no full run, or a run that
    stopped after its parse and set it aside), by the parse's own stamp of
    each file's content (work/<account>_inputs.fingerprint, which the run
    writes before the parse: `_stamped_as_now`), unread too when the
    parse's files are older than that stamp (a run that stopped between
    the two: the stamp holds the new bytes, the parse the old sizes) or the
    account's sources list does not name it; never by the export's time.
    An export the books were built from that is gone from the inputs makes
    them unread too, when it is one of an account and broker whose rows
    state the option's size (`relied`: `_row_sources` of the line's option;
    `_export_gone`: its transfer rows stay in work/). _row_sizes cannot
    know the size."""
    from taxjson.lib.fingerprint_record import FINGERPRINT_FILE, recorded_fingerprint
    work = Path(root) / "work"
    exports = _sized_exports(root, names)
    if any(not list(work.glob(f"{acct}_{b}*.json")) for acct, b, _p in exports):
        return True
    record = recorded_fingerprint(Path(root))
    if _export_gone(root, names, exports, record[0] if record is not None else None, relied):
        return True
    if not exports:
        return False
    if record is not None:
        return not all(_recorded_as_now(record[0], acct, p) for acct, _b, p in exports)
    if (work / FINGERPRINT_FILE).exists() or (work / FINGERPRINT_FILE).is_symlink():
        return True         # (a record that cannot be read: what the run read is unknown)
    for acct, b, p in exports:
        try:
            listed: Optional[List[str]] = (work / f"{acct}_sources.list").read_text(
                encoding="utf-8").splitlines()
        except OSError:
            listed = None
        stamp = work / f"{acct}_inputs.fingerprint"
        if (not _stamped_as_now(stamp, p)
                or (listed is not None and f"{b}/{p.name}" not in listed)
                or _parsed_before(work, acct, b, stamp)):
            return True
    return False


# The brokers whose transfer rows can state an option's contract size
# (`_sized_exports`).
_SIZED_BROKERS = ("ib", "generic")


def _export_gone(root: Path, names: Iterable[str], exports: List[Tuple[str, str, Path]],
                 files: Optional[Dict[str, str]], relied: Iterable[Tuple[str, str]] = ()) -> bool:
    """An export the line's contract size may come from is no longer in the
    inputs (removed, renamed, or now a file the run skips: lib/
    project_layout `input_file_skipped`), while the transfer rows its parse
    wrote stay in work/ (lib/transfer_in `sidecar_rows` reads an account's
    sidecars whatever its inputs hold now): a size they state may have gone
    with it (backlog TJ-5871). Only an export of an account and broker whose
    transfer rows state the option's size (`relied`, `_row_sources`): one of
    another account, or of a broker whose rows state none, moves no size the
    line is judged at (TJ-5897: any removed export of the project made a
    wrong total a warning, exit 0). Asked of the last full run's record
    (`files`: an export's key ends in `<account>/<file name>`, lib/checklist
    `_fp_key`; one the account's sources list names under another broker
    is not the line's, one it does not name may be), of each account's
    sources list (work/<account>_sources.list, `<broker>/<file name>` per
    export its parse read: a run that stopped after it left no record), and
    of each sized broker's transfer rows in work/ with no export of that
    broker in the account now (`exports`: `_sized_exports`)."""
    from taxjson.lib import project_layout as _PL
    work = Path(root) / "work"
    relied = set(relied)
    accts = sorted({a for a, _b in relied} & set(names))
    present = set()
    for acct in accts:
        folder = _PL.inputs_dir(root) / acct
        if folder.is_dir():
            present |= {(acct, p.name) for p in folder.iterdir()
                        if p.is_file() and not _PL.input_file_skipped(p)}
    broker_of: Dict[Tuple[str, str], str] = {}
    for acct in accts:
        try:
            listed = (work / f"{acct}_sources.list").read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            listed = []
        for line in listed:
            broker, sep, name = line.partition("/")
            if not sep:
                continue
            broker_of[(acct, name)] = broker
            if (acct, broker) in relied and (acct, name) not in present:
                return True
    for acct, broker in sorted(relied):
        if broker in _SIZED_BROKERS and not any(a == acct and b == broker
                                                for a, b, _p in exports):
            return True
    for key in files or {}:
        parts = key.split("/")
        if (len(parts) >= 2 and parts[-2] in accts and parts[-1].lower().endswith(".csv")
                and (parts[-2], parts[-1]) not in present):
            broker = broker_of.get((parts[-2], parts[-1]))
            if broker is None or (parts[-2], broker) in relied:
                return True
    return False


def _parsed_before(work: Path, acct: str, broker: str, stamp: Path) -> bool:
    """The parse of the account's `broker` exports (the transfer rows its
    sizes come from, work/<account>_<broker>_transfers.json, else its
    parsed files) was written before the stamp of their content: the run
    that wrote the stamp did not parse them (the stamp is written first)."""
    sidecar = work / f"{acct}_{broker}_transfers.json"
    parsed = [sidecar] if sidecar.is_file() else list(work.glob(f"{acct}_{broker}*.json"))
    try:
        return max(q.stat().st_mtime for q in parsed) < stamp.stat().st_mtime
    except (OSError, ValueError):
        return True


def _stamped_as_now(stamp: Path, p: Path) -> bool:
    """The parse's own stamp of its account's inputs (`stamp`: one line a
    file, `name size sha256`, pipeline/inputs `_inputs_fingerprint`) holds
    the export `p` with its bytes now; an unreadable stamp holds none."""
    import hashlib
    try:
        data = p.read_bytes()
        lines = stamp.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return False
    return f"{p.name} {len(data)} {hashlib.sha256(data).hexdigest()}" in lines


def _recorded_as_now(files: Dict[str, str], acct: str, p: Path) -> bool:
    """The record's `files` ({key: sha256}, lib/checklist
    `input_fingerprint`) hold the export `p` of account `acct` with its
    bytes now: under its key, which ends in `<account>/<file name>` whatever
    the inputs folder is called or where it is (lib/checklist `_fp_key`)."""
    import hashlib
    try:
        now = hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return False
    return any(v == now and k.split("/")[-2:] == [acct, p.name] for k, v in files.items())


def _sized_exports(root: Path, names: Iterable[str]) -> List[Tuple[str, str, Path]]:
    """(account, broker, file) of each export of the accounts whose transfer
    rows can state a contract size (IB's, a generic mapping's: `_sizes_unread`),
    each a file the run reads (lib/project_layout `input_file_skipped`, the
    rule of pipeline/config `input_files`: a redacted copy beside its export
    read as an export the run had not read, for good)."""
    from taxjson.lib import project_layout as _PL
    from taxjson.lib.brokerages.detect import detect_broker
    out: List[Tuple[str, str, Path]] = []
    for acct in names:
        folder = _PL.inputs_dir(root) / acct
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            if not p.is_file() or p.suffix.lower() != ".csv" or _PL.input_file_skipped(p):
                continue
            try:
                b = detect_broker(p)
            except (OSError, ValueError):   # the run names a bad export
                continue
            if b in _SIZED_BROKERS:
                out.append((acct, b, p))
    return out


def _reads_inkind(acfg: Any) -> bool:
    """`tjs run` reads this account's INKIND lines: a taxable equity
    account that keeps its transfer rows out of the books
    (pipeline/stages._in_kind_plans, in_kind_state)."""
    a = typed_account(acfg)
    return a.taxable and not a.transfers and not a.crypto


def parse_line(line: str, where: str, *, account: str, crypto: bool,
               equity: bool, rows: Optional[List[Dict[str, Any]]] = None,
               row_sizes: Optional[Dict[str, List[float]]] = None,
               sizes_unread: Optional[Callable[[str], bool]] = None,
               inkind_read: bool = True
               ) -> Tuple[str, List[str]]:
    """One line through the readers `tjs run` applies, in the run's
    order. Returns (kind, warnings); raises ValueError for a line the
    run would refuse, its message as the run prints it. `rows`, when
    given, receives the rows of the books the line reads as. `row_sizes`:
    the contract sizes the project's transfer rows state (_row_sizes);
    `sizes_unread`: _sizes_unread. `inkind_read` false: the run does not
    read this account's INKIND lines (_reads_inkind), so it refuses no
    total of theirs."""
    from taxjson.lib import tt_format as CT
    from taxjson.lib.cash_lines import CashLineError
    from taxjson.lib.cash_lines import parse_line as _cashline
    from taxjson.lib.row_types import is_opening_row
    from taxjson.lib.loss_override_note import parse_line as _allowloss
    if not CT.strip_tt_comment(line).strip():
        return KIND_BLANK, []
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        inkind = CT.parse_inkind_line(line, where)
        if inkind is not None:
            if inkind_read:
                _refuse_inkind_total(inkind, row_sizes, sizes_unread)
            return KIND_EVENT, _captured_warnings(buf, where)
        j = CT.parse_journal_line(line, where)
        if j is not None:
            if crypto:
                raise ValueError(
                    f"JOURNAL moves units between two listings of a "
                    f"security; account {account} is a crypto account "
                    f"(crypto = true) and has none: {j['line']!r}")
            return KIND_EVENT, _captured_warnings(buf, where)
        if CT.parse_rename_line(line, where) is not None:
            return KIND_EVENT, _captured_warnings(buf, where)
        if CT.parse_unknown_opening_line(line, where) is not None:
            return KIND_EVENT, _captured_warnings(buf, where)
        if _allowloss(line, where) is not None:
            return KIND_EVENT, _captured_warnings(buf, where)
        from taxjson.lib.tt_format import parse_not_own_line
        if parse_not_own_line(line, where) is not None:
            return KIND_EVENT, _captured_warnings(buf, where)
        try:
            if _cashline(line, where) is not None:
                return KIND_EVENT, _captured_warnings(buf, where)
        except CashLineError as e:
            # As tt_to_json says it: read under the v2 ledger only.
            raise ValueError(
                f"{e} — a line of the FX-on-cash ledger v2 only (read "
                f"with fx_cash_ledger = \"v2\" or `tjs fx-cash "
                f"--ledger v2`; the default ledger ignores it): fix it "
                f"to the form shown, or delete it") from e
        expanded = CT.expand_acquired(line)
        n = 0
        for one in (expanded if expanded is not None else [line]):
            tx = CT.parse_tt_line(one, account_name=account, source=where)
            if not tx:
                continue
            n += 1
            # A trade under 1e-9 units: refused, or passed on and said,
            # as tt_to_json judges it (backlog TJ-6007).
            CT._check_dust_trade(tx, one, where)
            if crypto and is_opening_row(tx):
                # The run refuses it after the conversion
                # (pipeline/inputs._refuse_crypto_openings).
                raise ValueError(
                    f"account {account} is a crypto account: an OPENING "
                    f"line is for share accounts only — enter the coins' "
                    f"purchases as BUYSELL lines instead: "
                    f"{line.strip()!r}")
            if equity:
                CT._warn_bare_equity_symbol(tx, one, where)
            if rows is not None:
                rows.append(tx)
    return (KIND_ROW if n else KIND_BLANK), _captured_warnings(buf, where)


def check_file(path: Path, *, file: str, account: str, crypto: bool,
               equity: bool,
               row_sizes: Optional[Dict[str, List[float]]] = None,
               sizes_unread: Optional[Callable[[str], bool]] = None,
               inkind_read: bool = True
               ) -> FileReport:
    """Every line of one file. `row_sizes`, `sizes_unread`, `inkind_read`:
    parse_line."""
    from taxjson.lib.cli_diag import read_text_utf8
    rep = FileReport(file=file, path=Path(path), account=account)
    try:
        text = read_text_utf8(path)
    except (OSError, ValueError) as e:
        rep.problems.append(Problem(ERROR, file, file, 0,
                                    f"cannot be read: {e}"))
        return rep
    # The lines as tt_to_json reads and numbers them, split at a line
    # feed only: str.splitlines numbered every line after a form feed or
    # a U+2028 differently from the run (backlog TJ-0029).
    from taxjson.lib.tt_format import tt_lines
    lines = tt_lines(text)
    rep.lines = len(lines)
    for n, raw in enumerate(lines, 1):
        where = f"{file}:{n}"
        shown = raw.strip()
        txs: List[Dict[str, Any]] = []
        try:
            kind, warns = parse_line(raw, where, account=account,
                                     crypto=crypto, equity=equity,
                                     rows=txs, row_sizes=row_sizes,
                                     sizes_unread=sizes_unread,
                                     inkind_read=inkind_read)
        except ValueError as e:
            rep.problems.append(Problem(ERROR, where, file, n,
                                        _strip_where(e, where), shown))
            continue
        rep.txs.extend((n, shown, tx) for tx in txs)
        if kind == KIND_ROW:
            rep.rows += 1
        elif kind == KIND_EVENT:
            rep.events += 1
        for w in warns:
            rep.problems.append(Problem(WARNING, where, file, n, w, shown))
    # The file's marked dividends and their TAX lines, as tt_to_json checks
    # them (one fact, one answer: TJ-6177), each line it refuses named.
    from taxjson.lib.tt_format import withholding_mark_problems
    shown_at = {n: shown for n, shown, _tx in rep.txs}
    for n, why in withholding_mark_problems(
            [dict(tx, source_line=n) for n, _shown, tx in rep.txs]):
        rep.problems.append(Problem(ERROR, f"{file}:{n}", file, n, why, shown_at.get(n, "")))
    # As tt_to_json warns: a file cut short still parses, its last number
    # possibly truncated.
    if text and not text.endswith(("\n", "\r")):
        from taxjson.lib.tt_format import strip_tt_comment
        last = strip_tt_comment(lines[-1]).strip()
        if last:
            rep.problems.append(Problem(
                WARNING, f"{file}:{len(lines)}", file, len(lines),
                "the last line has no line end — if the file was cut "
                "short, its last number may be truncated; check it", last))
    return rep


def _doc(reports: List[FileReport], extra: List[Problem]) -> Dict[str, Any]:
    problems = [p for r in reports for p in r.problems] + extra
    order = {ERROR: 0, WARNING: 1}
    problems.sort(key=lambda p: (order[p.severity], p.file, p.line))
    return {
        "files": [r.as_dict() for r in reports],
        "problems": [p.as_dict() for p in problems],
        "lines": sum(r.lines for r in reports),
        "rows": sum(r.rows for r in reports),
        "events": sum(r.events for r in reports),
        "errors": sum(1 for p in problems if p.severity == ERROR),
        "warnings": sum(1 for p in problems if p.severity == WARNING),
    }


def _is_crypto(acfg: Any) -> bool:
    return bool(typed_account(acfg).crypto)


def _taxable_transfers(reports: List[FileReport], account: str,
                       acfg: Any) -> None:
    """The run's refusal of TRANSFER rows in a taxable account's books
    (lib/pipeline._handle_transfers, TransferValidationError), read from
    the account's .tt lines: a TRANSFER or ACQUIRED line whose TRANSFER
    row survives what the run nets first — an OPENING snapshot's cut-off
    (lib/opening.apply_opening_cutoff) and the zero-net groups
    (pipeline._drop_self_cancelling_transfers) — is an ERROR of its
    line; check-tt said "Every line parses." and the run stopped
    (backlog TJ-0006). With `transfers = true` the account's exports
    keep their TRANSFER rows in the books, and one may cancel the line:
    a WARNING. A sheltered account's TRANSFER rows are booked. (A broker
    trade inside a pair's span also stops the run; check-tt does not
    read the exports.)"""
    acfg = typed_account(acfg)
    if not acfg.taxable:
        return
    rows = [(r, n, shown, tx) for r in reports for n, shown, tx in r.txs]
    if not any(tx.get("action") == "TRANSFER" for *_x, tx in rows):
        return
    from taxjson.lib.tx_load import coerce_transaction_row
    from taxjson.lib.opening import OpeningError, apply_opening_cutoff
    from taxjson.lib.pipeline import _drop_self_cancelling_transfers
    txs: List[Any] = []
    at: Dict[int, Tuple[FileReport, int, str]] = {}
    for r, n, shown, tx in rows:
        try:
            t = coerce_transaction_row(dict(tx), 0, "check-tt")
        except ValueError:
            continue
        txs.append(t)
        at[id(t)] = (r, n, shown)
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
        try:
            txs = apply_opening_cutoff(txs, report=buf)
        except OpeningError:
            pass            # _opening_snapshots names it (two dates)
        txs, _dropped = _drop_self_cancelling_transfers(txs)
    in_book = bool(acfg.transfers)
    for t in txs:
        if t.action != "TRANSFER" or id(t) not in at:
            continue
        r, n, shown = at[id(t)]
        where = f"{r.file}:{n}"
        if any(p.where == where and p.severity == ERROR
               for p in r.problems):
            continue
        acquired = (shown.split() or [""])[0] == "ACQUIRED"
        what = (f"an ACQUIRED line books a counter-TRANSFER in taxable "
                f"account {account}" if acquired else
                f"a TRANSFER line in taxable account {account}")
        if in_book:
            r.problems.append(Problem(
                WARNING, where, r.file, n,
                f"{what}: `tjs run` refuses it unless it cancels a "
                f"TRANSFER row of the account's exports (transfers = "
                f"true keeps them in the books) — check that it does",
                shown))
            continue
        fix = ("write the purchase as a BUYSELL line dated its true day "
               "instead (the broker's transfer-in is kept out of the "
               "books)" if acquired else
               "replace it with the buy/sell history that established "
               "the position (BUYSELL lines)")
        r.problems.append(Problem(
            ERROR, where, r.file, n,
            f"{what} (type = \"taxable\"): `tjs run` stops on it "
            f"(TRANSFER is not allowed in taxable accounts) — {fix}",
            shown))


def _opening_snapshots(reports: List[FileReport], account: str) -> None:
    """The run's one snapshot date per symbol per account (lib/opening
    .snapshots, which merge2's cut-off applies to the account's books),
    read from the account's known-cost OPENING lines across all its
    files: a symbol with OPENING lines of two dates is an ERROR of the
    first line whose date differs, naming the line it disagrees with.
    check-tt said "Every line parses." and the run stopped on it
    (backlog TJ-0322). One error per symbol."""
    from taxjson.lib.row_types import is_opening_row
    from taxjson.lib.opening import OpeningError, snapshots
    first: Dict[str, Tuple[FileReport, int, Dict[str, Any]]] = {}
    said: set = set()
    for r in reports:
        for n, shown, tx in r.txs:
            if not is_opening_row(tx):
                continue
            sym = str(tx.get("symbol") or "")
            if sym in said:
                continue
            if sym not in first:
                first[sym] = (r, n, tx)
                continue
            r0, n0, tx0 = first[sym]
            try:
                snapshots([dict(tx0, account=account),
                           dict(tx, account=account)])
            except OpeningError as e:
                said.add(sym)
                where = f"{r.file}:{n}"
                r.problems.append(Problem(
                    ERROR, where, r.file, n,
                    f"{e} The other line: {r0.file}:{n0}.", shown))


def _project_openings_rule(root: Path) -> Tuple[Optional[str], Optional[str]]:
    """(country, base currency) of the project at `root` as the run
    passes them to the OPENING cut-off (lib/opening
    .apply_opening_cutoff); (None, None) when taxjson.toml cannot say."""
    from taxjson.lib import project_layout as _PL
    from taxjson.lib.country import (CountryError, home_currency,
                                     settings_country)
    cfg = _PL.read_config_soft(root)
    table = cfg.get("settings") if isinstance(cfg, dict) else None
    if not isinstance(table, dict):
        return None, None
    try:
        country = settings_country(table)
    except CountryError:
        return None, None
    base = table.get("base_currency")
    if not isinstance(base, str) or not base.strip():
        base = home_currency(country)
    return country, base.strip().upper()


def _country_openings(reports: List[FileReport], account: str,
                      country: Optional[str],
                      base_currency: Optional[str]) -> None:
    """The run's per-country refusal of a known-cost OPENING line
    (lib/opening.apply_opening_cutoff with the project's country: a US
    lot without its acquisition date, US-OPEN-01, or in another currency
    than the base, US-OPEN-02), each an ERROR of its line. check-tt said
    "Every line parses." and the run stopped at merging (backlog
    TJ-0831)."""
    if not country:
        return
    from taxjson.lib.row_types import is_opening_row
    from taxjson.lib.opening import OpeningError, apply_opening_cutoff
    for r in reports:
        for n, shown, tx in r.txs:
            if not is_opening_row(tx):
                continue
            where = f"{r.file}:{n}"
            if any(p.where == where and p.severity == ERROR
                   for p in r.problems):
                continue
            try:
                apply_opening_cutoff([dict(tx, account=account)],
                                     country=country,
                                     base_currency=base_currency,
                                     report=io.StringIO())
            except OpeningError as e:
                r.problems.append(Problem(ERROR, where, r.file, n,
                                          str(e), shown))


def _not_own_accounts(reports: List[FileReport], root: Path, acct: str,
                      acfg: Any, accounts: Dict[str, Any]) -> None:
    """A NOTOWN line the run reads and says undoes no pairing, known by
    its accounts alone (lib/transfer_in.not_own_account_problem): in an
    account whose transfer rows are never paired, or naming a
    from-account taxjson.toml does not declare. WARNINGs: the run books
    as without the line and says so (backlog TJ-0075)."""
    if not reports:
        return
    from taxjson.lib.transfer_in import not_own_account_problem, read_not_own
    from taxjson.lib.tt_format import NOTOWN_KEYWORD
    for n in read_not_own(root, [acct]):
        msg = not_own_account_problem(n, accounts)
        if not msg:
            continue
        file, _, num = n.where.rpartition(":")
        rep = next((r for r in reports if r.file == file), None)
        if rep is None or not num.isdigit():
            continue
        rep.problems.append(Problem(
            WARNING, n.where, file, int(num),
            f"this {NOTOWN_KEYWORD} line undoes no pairing: {msg}", n.line))


def check_project(root: Path, accounts: Dict[str, Any],
                  only: Optional[Iterable[str]] = None,
                  before_books: Optional[Callable[[Path], None]] = None,
                  repeats: Optional[Repeats] = None) -> Dict[str, Any]:
    """The .tt files of the project's accounts (`only`: these accounts),
    as `tjs run` finds them (inputs/<account>/*.tt, the shared
    folder with `inputs_dir`), then the checks across lines the run
    makes up front: two declarations of one ticker change that disagree
    (lib/dated_events.read_declarations), a symbol opened twice at an
    unknown cost (lib/missing_history.read_tt_openings), a symbol with
    known-cost OPENING snapshots of two dates (_opening_snapshots), a
    TRANSFER row a taxable account's books cannot hold
    (_taxable_transfers), and a file name the run refuses.
    `before_books`: called with the project's folder before the first
    read of its books (work/'s transfer rows, `_row_sizes`): the
    command's check of them (cli/explain `cmd_check_tt`). `repeats`: the
    run's reader of the files that only repeat another of their account,
    which the run refuses (the command's: lib reads no taxjson.bin; none
    without it)."""
    return _doc(*_project_reports(root, accounts, only, before_books, repeats))


def _project_reports(root: Path, accounts: Dict[str, Any],
                     only: Optional[Iterable[str]] = None,
                     before_books: Optional[Callable[[Path], None]] = None,
                     repeats: Optional[Repeats] = None
                     ) -> Tuple[List[FileReport], List[Problem]]:
    """check_project's file reports and its problems of no one file
    (`before_books`, `repeats`: check_project)."""
    from taxjson.lib import project_layout as _PL
    from taxjson.lib.brokerages.base import shown_name
    from taxjson.lib.config_check import RESERVED_NAME_SUFFIXES
    from taxjson.lib.dated_events import DatedEventError, tt_files
    from taxjson.lib.dated_events import read_declarations
    from taxjson.lib.missing_history import TtOpeningError, read_tt_openings
    from taxjson.lib.pipeline import tt_json_path
    root = Path(root)
    names = sorted(only) if only is not None else sorted(accounts or {})
    reports: List[FileReport] = []
    extra: List[Problem] = []
    country, base_currency = _project_openings_rule(root)
    if before_books is not None:
        before_books(root)
    row_sizes = _row_sizes(root, sorted(accounts or {}))
    row_sources = _row_sources(root, sorted(accounts or {}))

    def unread(symbol: str) -> bool:
        # (an export gone counts when it is one the option's size comes from)
        return _sizes_unread(root, sorted(accounts or {}), row_sources.get(symbol, set()))
    for acct in names:
        acfg = (accounts or {}).get(acct)
        crypto = _is_crypto(acfg)
        by_out: Dict[str, str] = {}
        mine: List[FileReport] = []
        for tt in tt_files(_PL.inputs_dir(root) / acct):
            file = f"inputs/{acct}/{shown_name(tt)}"
            rep = check_file(tt, file=file, account=acct, crypto=crypto,
                             equity=not crypto, row_sizes=row_sizes,
                             sizes_unread=unread,
                             inkind_read=_reads_inkind(acfg))
            reports.append(rep)
            mine.append(rep)
            # The names the run refuses (pipeline/stages.stage_account):
            # problems of the file, counted in its row of the table
            # (backlog TJ-0012: its status said `ok`).
            out = tt_json_path(root / "work", acct, tt.name).name
            if out in by_out:
                rep.problems.append(Problem(
                    ERROR, file, file, 0,
                    f"converts to the same work file as inputs/{acct}/"
                    f"{by_out[out]} ({out}): one would overwrite the "
                    f"other's rows; rename one (or merge the two)"))
            by_out.setdefault(out, shown_name(tt))
            stem = tt.stem.lower()
            clash = next((x for x in RESERVED_NAME_SUFFIXES
                          if stem.endswith(x)), None)
            if clash:
                rep.problems.append(Problem(
                    ERROR, file, file, 0,
                    f"a .tt file name may not end in {clash!r}: its "
                    f"converted JSON would read as a pipeline artifact "
                    f"(a spurious extra account in the reports); rename "
                    f"it, e.g. {tt.stem[:-len(clash)]}"
                    f"{clash.replace('_', '-')}.tt"))
        _taxable_transfers(mine, acct, acfg)
        if not crypto:
            _opening_snapshots(mine, acct)
            _country_openings(mine, acct, country, base_currency)
        _not_own_accounts(mine, root, acct, acfg, accounts or {})
        _dust_of_sends(mine, root, acct)
        _dust_not_booked(mine, country)
        # A file that only repeats another, in the run's words (a file with
        # a line the run refuses stops it before that: TJ-6282).
        whole = [r for r in mine if not r.errors]
        for msg in repeats([r.path for r in whole], acct, not crypto) if repeats and whole[1:] else ():
            rep = next((r for r in whole if msg.startswith(f"dedup: {r.file} ")), whole[0])
            rep.problems.append(Problem(ERROR, rep.file, rep.file, 0, msg))
    # Across lines and files: the run's own up-front readers. A line
    # already refused above is not named twice.
    seen = {p.where for r in reports for p in r.problems
            if p.severity == ERROR}
    sub = {a: (accounts or {}).get(a) for a in names}

    def _add(text: str) -> None:
        for msg in str(text).split("\n"):
            msg = msg.strip()
            if not msg:
                continue
            where, file, n = "", "", 0
            head = msg.split(" ", 1)[0].rstrip(":")
            if head.startswith("inputs/") and ":" in head:
                file, _, num = head.rpartition(":")
                if num.isdigit():
                    where, n = head, int(num)
            if where and where in seen:
                continue
            prob = Problem(ERROR, where or "project", file, n,
                           _strip_where(msg, where) if where else msg)
            rep = next((r for r in reports if r.file == file), None)
            (rep.problems if rep is not None else extra).append(prob)

    try:
        read_declarations(root, sub)
    except DatedEventError as e:
        _add(str(e))
    try:
        read_tt_openings(root, names)
    except TtOpeningError as e:
        _add(str(e))
    # The run's ALLOWLOSS check (lib/loss_overrides.read_project): two
    # lines naming one sale, or a line in a sheltered account, passed
    # here and stopped the run (backlog TJ-0566).
    from taxjson.lib.loss_overrides import LossOverrideError, read_project
    try:
        read_project(root, sub)
    except LossOverrideError as e:
        _add(str(e))
    return reports, extra


def project_root(path: Path) -> Optional[Path]:
    """The project a .tt file sits in: the folder taxjson.toml is in, up
    to three levels above the file (as tt_format._equity_account
    looks), or, in the shared layout (inputs/ beside the year folders),
    the newest year folder. None when there is no project."""
    from taxjson.lib import project_layout as _PL
    for d in list(Path(path).resolve().parents)[:3]:
        if _PL.has_config(d):
            return d
        years = _PL.year_dirs(d)
        if years:
            return years[-1][1]
    return None


def _accounts_of(root: Path) -> Dict[str, AccountSettings]:
    """The project's account tables typed; an entry that is no table (a
    leniently read `margin = 42`) is left out, so its files are checked
    as of an account of unknown kind."""
    from taxjson.lib import project_layout as _PL
    cfg = _PL.read_config_soft(root)
    return configured_accounts(cfg.get("accounts") if isinstance(cfg, dict) else None)


def project_accounts(path: Path) -> Optional[Dict[str, AccountSettings]]:
    """The `[accounts]` of the project a .tt file sits in (project_root);
    None when there is no project."""
    root = project_root(path)
    return None if root is None else _accounts_of(root)


def _reads(root: Path, acct: str, path: Path) -> bool:
    """`path` is one of the .tt files `tjs run` reads for account
    `acct` of the project at `root` (inputs/<acct>/, or the shared
    folder `inputs_dir` names)."""
    from taxjson.lib import project_layout as _PL
    from taxjson.lib.dated_events import tt_files
    try:
        me = Path(path).resolve()
        return any(t.resolve() == me
                   for t in tt_files(_PL.inputs_dir(root) / acct))
    except (OSError, RuntimeError):
        return False


def _as_in_project(root: Path, accounts: Dict[str, Any], acct: str,
                   path: Path, label: str,
                   before_books: Optional[Callable[[Path], None]] = None,
                   repeats: Optional[Repeats] = None
                   ) -> Tuple[FileReport, List[Problem]]:
    """The file as `check_project` checks it in its account — its own
    lines, its name, the checks across its account's lines (a symbol
    opened twice at an unknown cost, two RENAME declarations that
    disagree, a TRANSFER the run does not net) — named `label`; and the
    problems of the account's other files that name it (`before_books`,
    `repeats`: check_project)."""
    reports, loose = _project_reports(root, accounts, only=[acct],
                                      before_books=before_books, repeats=repeats)
    me = Path(path).resolve()
    rep = next(r for r in reports if r.path.resolve() == me)
    old = rep.file
    for p in rep.problems:
        if p.where == old or p.where.startswith(f"{old}:"):
            p.where = label + p.where[len(old):]
        p.file = label
    rep.file = label
    others = [p for r in reports if r is not rep for p in r.problems]
    return rep, [p for p in others + loose
                 if p.severity == ERROR and old in p.message]


def check_paths(paths: Iterable[Path], account: Optional[str] = None,
                crypto: Optional[bool] = None,
                shown: Optional[Iterable[str]] = None,
                root: Optional[Path] = None,
                before_books: Optional[Callable[[Path], None]] = None,
                repeats: Optional[Repeats] = None) -> Dict[str, Any]:
    """The files named, each read as the account `account` (default: the
    name of the folder it sits in, as inputs/<account>/x.tt names it),
    each named in the report as `shown` gives it (default: its path).
    The account's kind (crypto or shares) comes from the project's
    taxjson.toml (`root`, the command's project, when the file is one
    of its account's; else the project above the file) when it declares
    that account; `crypto` overrides it. A file the run reads for that
    account gets the account's checks too, as `check_project` makes
    them (backlog TJ-0007: two OPENING cost=unknown lines of one symbol,
    a file name the run refuses, said "Every line parses."), unless
    `account` or `crypto` reads it as another account or kind. A file in
    no project, or of an account the project does not declare, is
    checked as a share account's without the bare-symbol warning (its
    kind is not known). `before_books`, `repeats`: check_project, for the
    project whose account a file is read in."""
    reports: List[FileReport] = []
    extra: List[Problem] = []
    loose: Dict[str, List[FileReport]] = {}
    paths = [Path(p) for p in paths]
    _accts_of: Dict[Path, Dict[str, AccountSettings]] = {}   # one read per project
    labels = list(shown) if shown is not None else [str(p) for p in paths]
    for p, label in zip(paths, labels):
        acct = account or p.resolve().parent.name or "default"
        proj = root if (root is not None and _reads(root, acct, p)) \
            else project_root(p)
        if proj is not None and proj not in _accts_of:
            _accts_of[proj] = _accounts_of(proj)
        accts = _accts_of[proj] if proj is not None else None
        acfg = (accts or {}).get(acct)
        if crypto is not None:
            is_crypto, equity = crypto, not crypto
        elif acfg is not None:
            is_crypto = _is_crypto(acfg)
            equity = not is_crypto
        else:
            is_crypto, equity = False, False
        if (acfg is not None and is_crypto == _is_crypto(acfg)
                and acct == p.resolve().parent.name
                and _reads(proj, acct, p)):
            rep, more = _as_in_project(proj, accts, acct, p, label, before_books, repeats)
            reports.append(rep)
            extra.extend(x for x in more if x not in extra)
            continue
        rep = check_file(p, file=label, account=acct, crypto=is_crypto,
                         equity=equity)
        reports.append(rep)
        loose.setdefault(acct, []).append(rep)
    # The files named outside their project's account: the snapshot
    # dates across the files read as one account (backlog TJ-0322).
    for acct, reps in loose.items():
        _opening_snapshots(reps, acct)
    return _doc(reports, extra)


def _dust_of_sends(reports: List[FileReport], root: Path, acct: str) -> None:
    """A trade under 1e-9 units in the file `tjs crypto-sends` writes
    (lib/tt_dust `written_by_sends`): its warning names the send, as the
    run's does (`sends_words`), not a quantity to check (backlog TJ-6007)."""
    from taxjson.lib.brokerages.schema import DUST_RE
    from taxjson.lib.tt_dust import sends_words, written_by_sends
    for r in reports:
        if not written_by_sends(r.path, root, acct):
            continue
        for p in (p for p in r.problems if p.severity == WARNING):
            m = DUST_RE.match(p.message)
            if m is not None:
                p.message = sends_words(m.group(0), r.path, str(p.line))


def _dust_not_booked(reports: List[FileReport], country: Optional[str]) -> None:
    """A trade under 1e-9 units in a project whose lots leave such a row
    out (the US: lib/country `dust_row_booked`, backlog TJ-6007): its
    warning says the run does not book it (lib/tt_dust NOT_BOOKED), its
    rows are not counted as rows of the books, and `render` lists it apart
    from the lines the run books as written."""
    from taxjson.lib.brokerages.schema import DUST_RE
    from taxjson.lib.country import dust_row_booked
    from taxjson.lib.tt_dust import NOT_BOOKED
    if not country or dust_row_booked(country):
        return
    for r in reports:
        left_out = set()
        for p in (p for p in r.problems if p.severity == WARNING):
            m = DUST_RE.match(p.message)
            if m is None:
                continue
            left_out.add(p.line)
            p.message = (f"{p.message}, {NOT_BOOKED}" if "`tjs crypto-sends`" in p.message
                         else f"{m.group(0)}, {NOT_BOOKED} — enter the trade with its "
                              f"real units: {p.text!r}")
        r.rows -= len({n for n, _t, _tx in r.txs if n in left_out})


def _status(f: Dict[str, Any]) -> str:
    parts = []
    if f["errors"]:
        parts.append(f"{f['errors']} error{_s(f['errors'])}")
    if f["warnings"]:
        parts.append(f"{f['warnings']} warning{_s(f['warnings'])}")
    return ", ".join(parts) if parts else "ok"


def render(doc: Dict[str, Any], width_: Optional[int] = None) -> List[str]:
    """The report (docs/output-style.md): a title, every file checked
    with its account, counts and status (`ok`, or its errors and
    warnings), then the errors and the warnings, each `file:line:
    message`. The last line says what to do."""
    from taxjson.lib.out import Doc, act
    n_files = len(doc["files"])
    d = Doc(f"CHECK TT — {doc['lines']} line{_s(doc['lines'])} in "
            f"{n_files} file{_s(n_files)} ({doc['rows']} "
            f"row{_s(doc['rows'])} of the books, {doc['events']} "
            f"event{_s(doc['events'])})", width_=width_)
    if doc["files"]:
        d.blank()
        d.table(["FILE", "ACCOUNT", "LINES", "ROWS", "EVENTS", "STATUS"],
                [[f["file"], f["account"], str(f["lines"]), str(f["rows"]),
                  str(f["events"]), _status(f)] for f in doc["files"]],
                indent="  ")
    from taxjson.lib.tt_dust import NOT_BOOKED
    # (a US project's trade under 1e-9 units: `_dust_not_booked`)
    left_out = [p for p in doc["problems"]
                if p["severity"] == WARNING and NOT_BOOKED in p["message"]]
    for head, ps in (
            ("ERRORS — lines the run refuses",
             [p for p in doc["problems"] if p["severity"] == ERROR]),
            ("WARNINGS — lines the run does not book", left_out),
            ("WARNINGS — lines the run books as written",
             [p for p in doc["problems"]
              if p["severity"] == WARNING and p not in left_out])):
        if not ps:
            continue
        d.section(f"{head} ({len(ps)})")
        for p in ps:
            d.item(f"{p['where']}: {p['message']}")
    d.blank()
    if not n_files:
        d.para("No .tt file to check.")
    elif doc["errors"]:
        # Problems, not lines: a file name the run refuses is one too
        # (backlog TJ-0012).
        d.line(act(f"{doc['errors']} problem{_s(doc['errors'])} the run "
                   f"refuses; fix {'it' if doc['errors'] == 1 else 'them'} "
                   f"before `tjs run`"))
    elif doc["warnings"]:
        d.para(f"Every line parses; {doc['warnings']} "
               f"warning{_s(doc['warnings'])} to look at.")
    else:
        d.para("Every line parses.")
    return d.lines()


def _s(n: int) -> str:
    return "" if n == 1 else "s"
