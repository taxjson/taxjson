"""`tjs fetch` for Questrade and IBKR Flex — the command half.

Moved out of the core (taxjson.bin.taxjson_run) into the taxjson-fetch
plugin: the Questrade refresh-token file, the union-merge of a re-fetched
window into questrade_<year>.csv, the overlap check and --trim-overlap
for manually exported siblings, the Flex download's span and lost-dates
guard, and live positions (--positions). The HTTP clients and the CSV /
TOML writers are in taxjson_fetch.api; the core's `tjs fetch`
dispatcher calls run() through taxjson_fetch.plugin.
"""
import re
import sys
from datetime import date as date_cls, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from taxjson_fetch import api as F


def _die(msg: str) -> None:
    sys.exit(f"tjs fetch: {msg}")


def _questrade_token_file(cache: Path) -> Path:
    """Where the Questrade refresh token lives, read AND written:
    $QUESTRADE_TOKEN_FILE > ~/.questrade_token — a shared, tool-neutral
    file that other Questrade API tools may use as well, serving every
    taxjson project on the machine.

    Questrade issues ONE rotating chain per API app: every exchange kills
    the previous token, so the token belongs to the APP, not to a single
    tool or project. One shared file means taxjson and any other tool on
    the same app can never rotate each other's copy dead. (`cache` is unused since the
    per-project work/.questrade_refresh_token fallback was removed
    pre-1.0; the parameter stays so call sites read uniformly.)"""
    import os as _os
    del cache
    env = _os.environ.get("QUESTRADE_TOKEN_FILE", "").strip()
    if env:
        return Path(env).expanduser()
    return Path("~/.questrade_token").expanduser()


def _questrade_token_write(tok_cache: Path, token: str) -> None:
    """Persist the ROTATED token atomically, mode 600 — a later failure
    must not lose it, since the old one is already dead. Staged in a
    temp file of this write's own (core safe_write.write_atomic: new,
    owner-only, never through a symlink) and renamed over the token
    file: one fixed `<token>.part` let two overlapping saves publish an
    empty token (GitHub issue #13). The read-refresh-save around it is
    serialized by _qt_open_session."""
    from taxjson.lib.safe_write import write_atomic
    tok_cache.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(tok_cache, token + "\n")


def _questrade_token_target(tok_cache: Path) -> Path:
    """The file the token path names: when the path is a symlink (to a
    token another tool or project shares), its target, so the read, the
    lock and the rotated token's atomic write all address that one
    file. The write replaced the LINK with a regular file of its own,
    and the shared file kept the token the refresh had just killed
    (backlog TJ-0885). A link whose target is missing or is no file, or
    whose folder cannot take the rotated token, is refused (a SystemExit)
    before any token is spent."""
    import os as _os
    if not tok_cache.is_symlink():
        return tok_cache
    try:
        shown = _os.readlink(str(tok_cache))
    except OSError:
        shown = "?"
    try:
        real = tok_cache.resolve(strict=True)
    except (OSError, RuntimeError):
        real = None
    if real is None or not real.is_file():
        _die(f"the Questrade token file {tok_cache} is a link to {shown}, "
             f"which is not a file — point the link at the shared token "
             f"file (or remove it), then fetch again. No token was used.")
    if not _os.access(str(real.parent), _os.W_OK):
        _die(f"the Questrade token file {tok_cache} is a link to {real}, "
             f"whose folder cannot be written — the rotated token could "
             f"not be saved there. No token was used.")
    return real


class QtAuthError(RuntimeError):
    """A Questrade refresh failed; `token` is the one that was tried
    (for _qt_auth_hint — never printed)."""

    def __init__(self, msg: str, token: str):
        super().__init__(msg)
        self.token = token


def _qt_open_session(tok_cache: Path, http, *, explicit: str = "",
                     on_wait=None) -> Tuple[Optional[Dict[str, Any]], str]:
    """Log in to Questrade with the rotating refresh token: read it
    (`explicit` --refresh-token > the token file > $QUESTRADE_REFRESH_
    TOKEN), refresh, and save the rotated token — all under one lock
    beside the token file (`<token file>.lock`). Every refresh kills the
    token it used, so two fetches (two projects share the file) that
    both read the old token before either saved the new one left the
    second with a dead token (GitHub issue #13): the second now waits
    and reads the token the first saved. Returns (session, token used),
    or (None, "") when there is no token; a failed refresh raises
    QtAuthError."""
    import os as _os
    from taxjson.lib.safe_write import file_lock
    tok_cache = _questrade_token_target(tok_cache)    # backlog TJ-0885
    tok_cache.parent.mkdir(parents=True, exist_ok=True)
    lock = tok_cache.with_name(tok_cache.name + ".lock")
    with file_lock(lock, on_wait=on_wait):
        token = (explicit
                 or (tok_cache.read_text(encoding="utf-8").strip()
                     if tok_cache.exists() else "")
                 or _os.environ.get("QUESTRADE_REFRESH_TOKEN", "").strip())
        if not token:
            return None, ""
        try:
            session = F.qt_refresh(token, http)
        except RuntimeError as e:
            raise QtAuthError(str(e), token) from e
        # Persist the ROTATED token immediately — a later failure must
        # not lose it (the old one is now dead).
        _questrade_token_write(tok_cache, session["refresh_token"])
        return session, token


def _token_wait_note(say, tok_cache: Path):
    return lambda: say(f"  waiting for another `tjs fetch` to finish "
                       f"with the Questrade token ({tok_cache.name}) ...")


def _qt_auth_hint(token: str, tok_cache: Path, *,
                  explicit: bool = False) -> str:
    """Recovery advice for a failed Questrade refresh. The cached
    rotating token wins over $QUESTRADE_REFRESH_TOKEN, so a fresh token
    exported over a dead cache failed the same way with no word about
    the env var being skipped (R1-353). Never prints a token."""
    import os as _os
    env = _os.environ.get("QUESTRADE_REFRESH_TOKEN", "").strip()
    cached = (tok_cache.read_text(encoding="utf-8").strip()
              if tok_cache.exists() else "")
    if not explicit and cached and token == cached:
        msg = (f" — the token used is the cached chain in {tok_cache}"
               + (", NOT $QUESTRADE_REFRESH_TOKEN (the cache wins)"
                  if env and env != cached else "")
               + ". If that chain is dead, start a new one: "
                 "`tjs fetch --refresh-token <new token>` (or "
                 f"delete {tok_cache.name} and set "
                 "$QUESTRADE_REFRESH_TOKEN).")
        return msg
    return (" — generate a new refresh token in Questrade's API centre "
            "and pass it once with `tjs fetch --refresh-token`.")


def _qt_live_holdings(root: Path, cache: Path, cfg: Dict[str, Any],
                      wanted: List[str], http, say,
                      holdings: Optional[Path] = None, year: Optional[Tuple[int, Any]] = None) -> Dict[str, Path]:
    """Fetch live Questrade positions for each fetch-enabled account in
    `wanted` and write <holdings>/<account>_live_holdings.toml: the
    year's holdings folder (`holdings`, default root/holdings —
    lib/holdings_dir; one every year shares, `year` set (_live_year): for
    the year the snapshot is of, <account>_live_holdings_<year>.toml), where
    `tjs sanity` and the end of `tjs run` find a [[holding]] file by its
    name with no setting. Returns {account: toml_path}. Shares the
    rotated-token session flow with the activity fetch."""
    from datetime import datetime as _dt
    out_dir = Path(holdings) if holdings is not None else root / "holdings"
    fetch_cfg = _fetch_sources(cfg)
    out: Dict[str, Path] = {}
    qt_session = None
    for a in wanted:
        fc = fetch_cfg.get(a) or {}
        if fc.get("source") != "questrade":
            continue
        number = fc.get("number") or ""
        if not number:
            continue
        try:
            F.qt_account_segment(number)          # before any login (L2)
        except RuntimeError as e:
            _die(f"[accounts.{a}]: {e}")
        if qt_session is None:
            tok_cache = _questrade_token_file(cache)
            try:
                qt_session, _tok = _qt_open_session(
                    tok_cache, http,
                    on_wait=_token_wait_note(say, tok_cache))
            except QtAuthError as e:
                _die(f"Questrade auth failed: {e}"
                     + _qt_auth_hint(e.token, tok_cache))
            if qt_session is None:
                _die("no Questrade refresh token — run `tjs "
                     "fetch --refresh-token ...` once first.")
        try:
            positions = F.qt_positions(qt_session, number, http)
        except RuntimeError as e:
            _die(f"{a}: {e}")
        # The account's BOOK symbols decide a live option's suffix when
        # the books hold that exact contract, and the books' .TO
        # OPTIONS teach Montreal roots (a cash-secured put has no
        # equity leg in the live payload — 2026-09 audit). A .TO
        # EQUITY in the books no longer does: a CDR (SAMPLB.TO) made the
        # account's US SAMPLB option .TO live vs .US in the books, a
        # false verify mismatch every run (S031-12).
        # The books' contract size of each option (backlog TJ-0514): a
        # mini or adjusted contract's live cost is its per-share average
        # times that size, not the standard 100; sizes that disagree
        # leave the cost unknown (None).
        _book_syms = set()
        _sizes: Dict[str, set] = {}
        # What the rows leave of each symbol: zero is a contract the books
        # hold only closed, which says nothing about the listing open now
        # (backlog TJ-1235). A row the sum cannot read, or a split, is no
        # such book.
        _nets: Dict[str, float] = {}
        _unread = set()
        try:
            import json as _json
            _bp = cache / f"{a}_base.json"
            if _bp.exists():
                for _r in (_json.loads(_bp.read_text(encoding="utf-8"))
                           .get("transactions") or []):
                    _sym = str(_r.get("symbol") or "").upper()
                    if _sym:
                        _book_syms.add(_sym)
                        _m = F._finite(_r.get("multiplier"))
                        if _m is not None and _m > 0:
                            _sizes.setdefault(_sym, set()).add(_m)
                        _act = _r.get("action")
                        if _act in ("BUYSELL", "ASSIGN", "TRANSFER",
                                    "OPENING_BALANCE"):
                            _q = F._finite(_r.get("quantity"))
                            if _q is None:
                                _unread.add(_sym)
                            else:
                                _nets[_sym] = _nets.get(_sym, 0.0) + _q
                        elif _act == "SPLIT":
                            _unread.add(_sym)
        except Exception:
            pass
        _closed_syms = {s for s, v in _nets.items()
                        if abs(v) < 1e-9 and s not in _unread}
        _book_mult = {s: (next(iter(v)) if len(v) == 1 else None)
                      for s, v in _sizes.items()}
        # An option the books do not hold yet: the contract size
        # Questrade's symbol lookup states (the positions carry none; a
        # mini contract was costed at 100 shares, backlog TJ-0614). A
        # lookup that fails leaves the standard size assumed, and said.
        _live_sizes: Dict[int, Optional[float]] = {}
        _lookup_err = ""
        _opt_ids = F.qt_unbooked_option_ids(positions, _book_syms,
                                            _closed_syms)
        if _opt_ids:
            try:
                _live_sizes = F.qt_contract_sizes(qt_session, _opt_ids,
                                                  http)
            except RuntimeError as e:
                _lookup_err = str(e)
        # A contract the books hold under both listings (one closed), or
        # under neither on a root a .TO listing teaches as Montreal, or
        # on one listing only closed: the listing open now, from
        # Questrade's symbol lookup (backlog TJ-0880, TJ-1074, TJ-1235).
        _venues: Dict[int, str] = {}
        _venue_err = ""
        _amb_ids = F.qt_ambiguous_option_ids(positions, _book_syms,
                                             _closed_syms)
        if _amb_ids:
            try:
                _venues = F.qt_option_currencies(qt_session, _amb_ids, http)
            except RuntimeError as e:
                _venue_err = str(e)
        _assumed: List[str] = []
        _ambiguous: List[str] = []
        _amb_unbooked: List[str] = []
        _amb_closed: List[str] = []
        try:
            text = F.positions_to_holdings_toml(
                positions, a, number,
                _dt.now().strftime("%Y-%m-%d %H:%M:%S"),
                book_symbols=_book_syms, book_multipliers=_book_mult,
                live_sizes=_live_sizes, assumed=_assumed,
                live_currencies=_venues, ambiguous=_ambiguous,
                ambiguous_unbooked=_amb_unbooked,
                closed_symbols=_closed_syms, ambiguous_closed=_amb_closed)
        except RuntimeError as e:
            _die(f"{a}: {e}")
        out_dir.mkdir(parents=True, exist_ok=True)
        toml_path = out_dir / f"{a}_live_holdings{'' if year is None else f'_{year[0]}'}.toml"
        F.write_private(toml_path, text)
        n = sum(1 for pz in positions if F._open_qty(pz))
        say(f"  {a}: {n} live position(s) -> "
            f"{_shown(toml_path, root)}")
        if _assumed:
            # backlog TJ-0614: the size the snapshot's cost uses, said.
            say(f"  note: {a}: {len(_assumed)} option(s) not in the books "
                f"yet ({', '.join(_assumed[:4])}"
                f"{', ...' if len(_assumed) > 4 else ''}): the contract "
                f"size is ASSUMED to be 100 shares, as Questrade's symbol "
                f"lookup "
                + (f"failed ({_lookup_err})" if _lookup_err else
                   "gave none")
                + "; a mini or an adjusted contract's cost is wrong "
                  "until then. Once `tjs run` has its trade in the "
                  "books, `tjs fetch --positions` takes the books' "
                  "size.")
        if _ambiguous:
            say(f"  note: {a}: the books hold {len(_ambiguous)} option "
                f"contract(s) both Montreal-listed (.TO) and US-listed "
                f"(.US) ({', '.join(_ambiguous[:4])}"
                f"{', ...' if len(_ambiguous) > 4 else ''}), and "
                f"Questrade's symbol lookup "
                + (f"failed ({_venue_err})" if _venue_err else
                   "did not say which is open")
                + ": no currency is written for its cost, and `tjs "
                  "sanity` may name the other listing. Run `tjs fetch "
                  "--positions` again later.")
        if _amb_unbooked:
            # backlog TJ-1074: the books' other series say nothing about
            # this contract.
            say(f"  note: {a}: {len(_amb_unbooked)} option(s) not in the "
                f"books yet ({', '.join(_amb_unbooked[:4])}"
                f"{', ...' if len(_amb_unbooked) > 4 else ''}) on a root "
                f"with a Montreal (.TO) listing in the books or this "
                f"account, and "
                f"Questrade's symbol lookup "
                + (f"failed ({_venue_err})" if _venue_err else
                   "did not say which listing it is")
                + ": no currency is written for its cost. Run `tjs "
                  "fetch --positions` again later.")
        if _amb_closed:
            # backlog TJ-1235: the closed rows say nothing of what is open.
            say(f"  note: {a}: {len(_amb_closed)} open option(s) the books "
                f"hold only closed ({', '.join(_amb_closed[:4])}"
                f"{', ...' if len(_amb_closed) > 4 else ''}), and Questrade's "
                f"symbol lookup "
                + (f"failed ({_venue_err})" if _venue_err else
                   "did not say which listing is open")
                + ": no currency is written for its cost. Run `tjs "
                  "fetch --positions` again later.")
        out[a] = toml_path
    note = _live_year_note(year, _project_year(cfg), _dt.now().year)
    if out and note:
        say(note)
    return out


def _live_year(request) -> Optional[Tuple[int, Any]]:
    """(the year today's positions snapshot is named for, the year
    folders whose `tjs sanity` compares it) when the core says the
    holdings folder is one every year shares (FetchRequest
    `holdings_year`, `holdings_compared_by`), else None (the year's own
    folder, or an older core)."""
    y = getattr(request, "holdings_year", None)
    return None if y is None else (
        y, getattr(request, "holdings_compared_by", None))


def _live_year_note(year: Optional[Tuple[int, Any]], project_year: Any,
                    now: int) -> Optional[str]:
    """The note after a positions snapshot of today written for a project
    of another year, else None. A year folder keeps the snapshot taken at
    its year end (lib/holdings_dir): today's positions belong to this
    year's project. In a folder every year shares (`year`: _live_year)
    the note names the year folders that compare it, when this year's
    is not one of them: never a year with no folder."""
    if not isinstance(project_year, int):
        return None
    if year is not None:
        by = year[1]
        if not isinstance(by, list) or project_year in by:
            return None
        if not by:
            return ("  note: no year folder compares today's positions: "
                    "each year compares the snapshots dated from January "
                    "1 of its year.")
        whose = (f"the {by[0]} project's" if len(by) == 1 else
                 f"the {' and '.join(str(y) for y in by)} projects'")
        return (f"  note: these are today's positions: {whose} `tjs "
                f"sanity` compares them, not {project_year}'s.")
    if project_year < now:
        return (f"  note: these are today's positions, in the "
                f"{project_year} project's holdings folder — keep the "
                f"snapshot taken at the end of {project_year} there, and "
                f"today's in the current year's project.")
    return None


def _shown(path: Path, root: Path) -> str:
    """`path` relative to the project (../inputs/margin/x.csv for the
    shared inputs folder), else as is."""
    import os as _os
    try:
        return _os.path.relpath(str(path), str(root))
    except ValueError:
        return str(path)


# Questrade's numeric columns: compared by value, not spelling.
_QT_NUMERIC_COLUMNS = ("quantity", "price", "gross amount", "commission",
                       "net amount")


def _qt_numeric_cols(header) -> frozenset:
    """Indexes of `header`'s Questrade numeric columns."""
    return frozenset(i for i, h in enumerate(header)
                     if str(h).strip().lstrip("﻿").lower()
                     in _QT_NUMERIC_COLUMNS)


def _qt_row_key(row, cols) -> tuple:
    """A CSV row's identity: its cells, those of the numeric columns
    `cols` by value (Decimal: '10' and '10.0' are one quantity). A
    re-fetch that spelled a number differently was a NEW row and the
    merge counted the trade twice (backlog TJ-0735). A cell that is no
    plain number (blank, '1,000.00') is compared as written."""
    from decimal import Decimal, InvalidOperation
    if not cols:
        return tuple(row)
    out = list(row)
    for i in cols:
        if i < len(out):
            try:
                d = Decimal(out[i].strip())
            except (InvalidOperation, ValueError):
                continue
            if d.is_finite():
                out[i] = d
    return tuple(out)


class _Merged(tuple):
    """`_merge_csv_text`'s (merged text, new row count), with what the
    merge did to the existing file's blank-Symbol rows (backlog
    TJ-4955). `dropped_rows`: those left out, each equal in every other
    cell to a named row the file keeps, as (the row, that row's symbol);
    `dropped` their number. `filled`: those the download's named copy
    replaces in a file that named no symbol for the activity (the copy
    is then not counted as new)."""
    dropped: int = 0
    filled: int = 0
    dropped_rows: tuple = ()

    def __new__(cls, text: str, added: int, dropped_rows=(),
                filled: int = 0) -> "_Merged":
        self = super().__new__(cls, (text, added))
        self.dropped_rows = tuple(dropped_rows)
        self.dropped = len(self.dropped_rows)
        self.filled = filled
        return self


def _qt_symbol_col(header) -> Optional[int]:
    """Index of `header`'s Symbol column, None without one."""
    return next((i for i, h in enumerate(header)
                 if str(h).strip().lstrip("\ufeff").lower() == "symbol"),
                None)


def _qt_drop_blank_copies(ex_rows: list, new_rows: list, key,
                          sym: int) -> Tuple[list, list, int, list]:
    """`ex_rows` and `new_rows` (data rows of the existing fetch file
    and of the new download) without the blank-Symbol rows that are a
    copy of a named row kept: Questrade returns a re-fetched activity
    with its Symbol blank, and the merge kept it as a second trade
    (backlog TJ-4955).

    Rows are grouped by every cell but the Symbol (`key`: numbers by
    value). A group in which neither side names a symbol is left as it
    is (fees, FX conversions, deposits: the larger side's count, as
    before), and so is one neither side holds a blank row of. Otherwise
    the blank rows kept are `qt_blank_copies`' count, the first ones of
    each side: the exact merge that follows then keeps each symbol's
    most copies and that many blank rows. A group the new download
    holds no row of is left as it is: the file alone cannot tell a twin
    from a second fill, and the parser's ATTENTION names the pair.

    Third: how many of the existing rows left out stood for an activity
    the file named no symbol of and the download now names (replaced,
    not dropped). Fourth: the others, each as (the row, a symbol of the
    named rows it equals)."""
    from collections import Counter

    def base_of(r):
        return key(r[:sym] + ("",) + r[sym + 1:]) if sym < len(r) else key(r)

    def is_blank(r):
        return sym < len(r) and not r[sym].strip()
    sides = []
    for rows in (ex_rows, new_rows):
        named: Dict[tuple, Counter] = {}
        blank: Counter = Counter()
        for r in rows:
            if is_blank(r):
                blank[base_of(r)] += 1
            else:
                named.setdefault(base_of(r), Counter())[r[sym] if sym < len(r)
                                                        else ""] += 1
        sides.append((named, blank))
    (ex_named, ex_blank), (new_named, new_blank) = sides
    want: Dict[tuple, int] = {}
    fill: Dict[tuple, int] = {}
    for base in set(ex_blank) | set(new_blank):
        if base in ex_named or base in new_named:
            had = ex_named.get(base, Counter())
            now = new_named.get(base, Counter())
            want[base] = F.qt_blank_copies(had, ex_blank[base], now,
                                           new_blank[base],
                                           kept_exact=False)
            # Only where the file named no symbol is the blank row
            # surely the download's named one and no twin of a file row.
            fill[base] = 0 if had else min(
                max(0, ex_blank[base] - want[base]), sum(now.values()))
    filled = sum(fill.values())
    gone: list = []

    def cut(rows, note=False):
        left = dict(want)
        out = []
        for r in rows:
            base = base_of(r) if is_blank(r) else None
            if base in left:
                if left[base] <= 0:
                    if note and fill[base] > 0:
                        fill[base] -= 1
                    elif note:
                        gone.append((r, next(iter(
                            ex_named.get(base) or new_named[base]))))
                    continue
                left[base] -= 1
            out.append(r)
        return out
    return cut(ex_rows, note=True), cut(new_rows), filled, gone


def _merge_csv_text(existing: str, new: str) -> Tuple[str, int]:
    """Union-merge two same-header CSVs on LOGICAL rows (csv module,
    not text lines — a quoted field may contain newlines, and a
    line-based merge interleaved the fragments of multi-line rows into
    silently-wrong data). Duplicates keep the MAX count seen per side:
    byte-identical rows can be physically distinct split fills (the
    parser's disambiguate_split_fills exists for exactly this), so a
    plain set-union would delete real trades on an overlap re-fetch.
    A row that differs from another only by a blank Symbol is that
    row's copy, not a second trade: the named one is kept
    (`_qt_drop_blank_copies`, backlog TJ-4955).
    Returns (merged_text, new_row_count), a `_Merged` whose `dropped`
    counts the existing rows left out. Merging the same download again
    changes nothing. Refuses on a header
    mismatch — a format change must not silently corrupt the file."""
    import csv as _csv
    import io as _io
    from collections import Counter

    def _rows(text):
        return [tuple(r) for r in _csv.reader(_io.StringIO(text))
                if any(f.strip() for f in r)]
    # A BOM (an Excel re-save of the fetch file) is not part of the
    # header: 'header mismatch' failed every later fetch (A2-1445).
    ex_rows = _rows(existing.removeprefix("\ufeff"))
    new_rows = _rows(new.removeprefix("\ufeff"))
    if not new_rows:
        return _Merged(existing, 0)
    if not ex_rows:
        return _Merged(new, max(0, len(new_rows) - 1))
    if ex_rows[0] != new_rows[0]:
        raise ValueError("header mismatch between the existing fetch "
                         "file and the new download")
    cols = _qt_numeric_cols(ex_rows[0])

    def key(r):
        return _qt_row_key(r, cols)
    ex_data, new_data = ex_rows[1:], new_rows[1:]
    sym = _qt_symbol_col(ex_rows[0])
    filled, gone = 0, []
    if sym is not None:
        ex_data, new_data, filled, gone = _qt_drop_blank_copies(
            ex_data, new_data, key, sym)
    ex_c = Counter(key(r) for r in ex_data)
    new_c = Counter(key(r) for r in new_data)
    added = sum((new_c - ex_c).values()) - filled
    # ORDER (audit A2-0598): rows of one moment keep the export's order
    # (CA-DATE-14 / US-DATE-13) and Questrade stamps every row at
    # midnight, so the row sequence is data. The new download is the
    # API's own order for what it covers; an existing-only row (outside
    # the window, a restated copy, an extra split fill) is slotted in
    # after the row it followed in the existing file. Then a STABLE
    # sort on the trade date keeps the file chronological (the parser
    # reads a newest-first file bottom-up). Sorting the row tuples put
    # every same-day Buy ahead of its Sell.
    merged = list(new_data)
    mkeys = [key(r) for r in merged]
    matched = [False] * len(merged)
    anchor = -1
    for row in ex_data:
        k = key(row)
        hit = next((i for i in range(anchor + 1, len(merged))
                    if not matched[i] and mkeys[i] == k), None)
        if hit is not None:
            matched[hit] = True
            anchor = hit
            continue
        earlier = next((i for i in range(0, anchor + 1)
                        if not matched[i] and mkeys[i] == k), None)
        if earlier is not None:          # same row, other place: a dup
            matched[earlier] = True
            continue
        anchor += 1                      # existing-only: keep it
        merged.insert(anchor, row)
        mkeys.insert(anchor, k)
        matched.insert(anchor, True)
    col = _qt_date_col(list(ex_rows[0]))

    def _day(r):
        try:
            return datetime.strptime(r[col][:10], "%Y-%m-%d").strftime(
                "%Y-%m-%d")
        except (ValueError, IndexError):
            return None
    days = [_day(r) for r in merged]
    if all(days):
        merged = [r for _d, r in sorted(zip(days, merged),
                                        key=lambda p: p[0])]
    buf = _io.StringIO()
    w = _csv.writer(buf, lineterminator="\n")
    w.writerow(ex_rows[0])
    for row in merged:
        w.writerow(row)
    return _Merged(buf.getvalue(), added,
                   [_qt_row_shown(ex_rows[0], r, s) for r, s in gone], filled)


def _qt_row_shown(header, row, symbol: str) -> str:
    """A fetch file's row as a message names it: its trade date, action,
    `symbol` (the named row's, for a blank-Symbol copy) and quantity."""
    def cell(name: str) -> str:
        i = next((i for i, h in enumerate(header) if
                  str(h).strip().lstrip("\ufeff").lower() == name), None)
        return row[i].strip() if i is not None and i < len(row) else ""
    return " ".join(x for x in (cell("transaction date")[:10],
                                cell("action"), symbol.strip(),
                                cell("quantity")) if x)


def _qt_merged(existing: str, new_csv: str
               ) -> Tuple[str, int, Dict[str, int], List[str]]:
    """`_merge_csv_text`'s text and new row count; what it did to the
    existing file's blank-Symbol rows as the `--json` summary names it:
    `dropped` (copies of a named row kept, which an older version wrote
    as second trades, backlog TJ-4955) and `symbol_filled`; and the
    dropped rows as the console names them."""
    merge = _merge_csv_text(existing, new_csv)
    return merge[0], merge[1], {
        "dropped": getattr(merge, "dropped", 0),
        "symbol_filled": getattr(merge, "filled", 0)}, list(
            getattr(merge, "dropped_rows", ()))


_QT_DROPPED_SHOWN = 3     # dropped rows a message names; the rest counted


def _qt_say_merged(request, out: Path, added: int, downloaded: int,
                   blank: Dict[str, int], gone: List[str],
                   backup: Optional[Path] = None) -> None:
    """What `tjs fetch` says (`request.say`) of a merge into the file
    `out`: the rows added, then the blank-Symbol rows it replaced
    (`symbol_filled`) or left out (`gone`: each named, the first
    _QT_DROPPED_SHOWN), with the file. `backup`: the copy of the file as
    it was; None on a dry run, which says what it would do, and where
    (`_dry_run_where`)."""
    say, name = request.say, out.name
    would = backup is None
    if would:
        say(f"  would add {added} row(s) to {name} "
            f"({downloaded} activities downloaded)"
            f"{_dry_run_where(request, out)}")
    else:
        say(f"  {name}: +{added} new row(s) ({downloaded} downloaded)")
    filled = blank["symbol_filled"]
    if filled:
        rows = "1 row" if filled == 1 else f"{filled} rows"
        say(f"  {name}: {rows} with a blank Symbol "
            f"{'would be replaced' if would else 'replaced'} by the "
            f"download's copy that names the symbol (the same activity, "
            f"not a new row).")
    if gone:
        rows = "1 row" if len(gone) == 1 else f"{len(gone)} rows"
        more = len(gone) - _QT_DROPPED_SHOWN
        say(f"  {name}: {'would drop' if would else 'dropped'} {rows} "
            f"with a blank Symbol, "
            f"{'' if len(gone) == 1 else 'each '}equal in every other cell "
            f"to a row kept and read as its copy (the row kept, then the "
            f"quantity): {'; '.join(gone[:_QT_DROPPED_SHOWN])}"
            f"{f'; and {more} more' if more > 0 else ''}."
            + ("" if would else f" The file as it was: {backup.name}. A "
               f"dropped row that was booked counted its trade twice: run "
               f"`tjs run` again and check the account's positions with "
               f"`tjs sanity`."))


def _qt_write_merged(out: Path, merged: str, gone: List[str]) -> Path:
    """Write the merged fetch file; when the merge left rows out, the
    file as it was is kept beside it first (`backup_copy`: <name>.bak,
    as --trim-overlap keeps a trimmed export). Returns the backup's
    path, or `out` when none was needed."""
    bak = out
    if gone and out.exists():
        from taxjson.lib.safe_write import backup_copy
        bak = backup_copy(out)
    F.write_private(out, merged)
    return bak


def _project_year(cfg: Dict[str, Any]) -> Any:
    """`[settings] year` of the project's config. The core hands the table
    over as its typed settings object (read by attribute; it is no mapping);
    a plain table is read as one."""
    st = cfg.get("settings")
    if st is None:
        return None
    if isinstance(st, dict):
        return st.get("year")
    return getattr(st, "year", None)


def _fetch_sources(cfg: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    """{account: {source, number, query_id}} from the `brokerage` +
    `account`/`query_id` keys under [accounts.<name>]."""
    out: Dict[str, Dict[str, str]] = {}
    for a, ac in (cfg.get("accounts") or {}).items():
        b = str((ac or {}).get("brokerage") or "").strip()
        if b:
            out[a] = {"source": b,
                      "number": str((ac or {}).get("account")
                                    or "").strip(),
                      "query_id": str((ac or {}).get("query_id")
                                      or "").strip()}
    return out


def _qt_restatement_suspects(existing_csv: str,
                             new_csv: str) -> List[str]:
    """Rows in the EXISTING fetch file that look like stale copies of a
    broker-restated activity: same (date, symbol, action-ish prefix) as
    a fetched row but different content. The union-merge deliberately
    keeps both (it cannot tell a restatement from a split fill), so a
    corrected dividend/commission would double-count silently — this
    names the suspects so the user can delete the stale copy."""
    import csv as _csv
    import io as _io

    def _rows(text):
        try:
            rows = list(_csv.reader(_io.StringIO(text)))
        except Exception:
            return [], []
        return (rows[0] if rows else []), [r for r in rows[1:] if r]

    hdr, ex_rows = _rows(existing_csv)
    _hdr2, new_rows = _rows(new_csv)
    if not ex_rows or not new_rows:
        return []

    def _key(r):
        # (trade date, symbol, activity type) — colidx by Questrade
        # header names, falling back to positions 0/3/12.
        def _col(name, default):
            try:
                return r[hdr.index(name)] if name in hdr else r[default]
            except (ValueError, IndexError):
                return ""
        return (_col("Transaction Date", 0)[:10],
                _col("Symbol", 3).strip().upper(),
                _col("Activity Type", 12).strip())

    # Rows compared by value (_qt_row_key): '10' and '10.0' are no
    # restatement (backlog TJ-0735).
    ex_cols, new_cols = _qt_numeric_cols(hdr), _qt_numeric_cols(_hdr2)
    new_by_key: Dict[tuple, set] = {}
    for r in new_rows:
        new_by_key.setdefault(_key(r), set()).add(_qt_row_key(r, new_cols))
    out: List[str] = []
    for r in ex_rows:
        k = _key(r)
        if not k[1]:
            continue
        peers = new_by_key.get(k)
        if peers and _qt_row_key(r, ex_cols) not in peers:
            out.append(f"{k[0]} {k[1]} ({k[2] or 'row'})")
    # De-dup while keeping order.
    seen: set = set()
    return [x for x in out if not (x in seen or seen.add(x))]


def _qt_window_overlap(acct_dir: Path, out: Path,
                       start_iso: str, end_iso: str,
                       number: str) -> List[Tuple[Path, int]]:
    """Sibling Questrade CSVs with rows of the fetched account `number`
    dated inside the fetched window. The two sources round price/gross
    differently, so their copies of the same trade hash to DIFFERENT
    ids and never dedup — coexisting coverage double-counts the books.
    Another Questrade account's rows in the folder (its manual export)
    are not this fetch's: counted by date alone, --trim-overlap deleted
    them from the active books (audit 2026-10-24 B28).

    A row the fetch itself wrote (Account Type `API`, qt_to_csv) is not
    counted: API-written rows are formatted identically, hash to the
    same ids, and DO dedup. That is decided by the row, not by the
    file's name: every questrade_YYYY.csv was skipped as a fetch file,
    so a manual export saved under that name was never checked
    (backlog TJ-0516)."""
    hits: List[Tuple[Path, int]] = []
    import csv as _csv
    import io as _io
    from taxjson.pipeline.plugin_api import detect_broker, input_files
    # input_files, not glob("*.csv"): `run` reads QT_MANUAL.CSV too, so
    # a case-sensitive glob let an overlapping upper-case export double
    # the books with no warning (S046-14).
    for sib in input_files(acct_dir, ".csv"):
        if sib == out:
            continue
        try:
            if detect_broker(sib) != "questrade":
                continue
            # Decoded like detection and the parser (UTF-16, UTF-8 BOM):
            # read as UTF-8 a UTF-16 export showed no rows, and the
            # double-count warning was lost (audit A2-0256 / A2-1040).
            rows = list(_csv.reader(_io.StringIO(_qt_sibling_text(sib))))
        except Exception:
            continue
        col = _qt_date_col(rows[0] if rows else [])
        acol = _qt_account_col(rows[0] if rows else [])
        tcol = _qt_type_col(rows[0] if rows else [])
        n = sum(1 for r in rows[1:]
                if len(r) > col
                and _row_date_in_window(r[col], start_iso, end_iso)
                and _row_of_account(r, acol, number)
                and not _row_from_api(r, tcol))
        if n:
            hits.append((sib, n))
    return hits


def _qt_type_col(header: List[str]) -> Optional[int]:
    """Index of Questrade's "Account Type" column, by header name."""
    for i, h in enumerate(header):
        if h.strip().lstrip("﻿").lower() == "account type":
            return i
    return None


def _row_from_api(row: List[str], tcol: Optional[int]) -> bool:
    """Whether a Questrade row is one `tjs fetch` wrote: its Account
    Type cell is `API` (qt_to_csv). A manual export names the plan
    (Margin, TFSA ...)."""
    return (tcol is not None and len(row) > tcol
            and row[tcol].strip() == "API")


def _qt_sibling_text(path: Path) -> str:
    """A Questrade CSV's text, decoded the way detection and the parser
    read it (base.decode_broker_text: UTF-16 by its BOM, else UTF-8
    with an optional BOM)."""
    from taxjson.lib.brokerages.base import decode_broker_text
    return decode_broker_text(path.read_bytes(), path.name)


def _qt_date_col(header: List[str]) -> int:
    """Index of Questrade's "Transaction Date" column, by header name.
    The window is a TRADE-date window (the API's own); reading r[0]
    trimmed by Settlement Date when a manual export had that column
    first, deleting a trade the fetched file does not hold (R1-74)."""
    for i, h in enumerate(header):
        if h.strip().lstrip("\ufeff").lower() == "transaction date":
            return i
    return 0


def _qt_account_col(header: List[str]) -> Optional[int]:
    """Index of Questrade's "Account #" column, by header name; None
    when the header has none (not a Questrade export, then)."""
    for i, h in enumerate(header):
        if h.strip().lstrip("\ufeff").lower() == "account #":
            return i
    return None


def _row_of_account(row: List[str], acol: Optional[int],
                    number: str) -> bool:
    """Whether a Questrade row is the fetched account's: its Account #
    cell holds the same digits. A BLANK cell counts as the account's
    (the parser books the folder's unattributed rows to it, so they
    would double-count against the fetched file and the warning must
    still name them); a cell naming ANOTHER account does not (audit
    2026-10-24 B28). With no Account # column (acol None) every row
    counts: the warning errs towards saying so, and _qt_trim_file
    refuses to trim such a file rather than guess."""
    if acol is None or len(row) <= acol:
        return True
    cell = re.sub(r"\D", "", row[acol])
    return not cell or cell == re.sub(r"\D", "", str(number))


def _row_date_in_window(first_field: str, start_iso: str,
                        end_iso: str) -> bool:
    """True only for rows whose first field carries a REAL date INSIDE
    the fetched window (both ends) — a lexicographic compare counted
    (and trimmed!) disclaimer/stray-header rows, and an open end
    counted (and --trim-overlap DELETED!) sibling rows dated months
    AFTER the window, i.e. real trades the fetched file does not own
    (2026-09 audit)."""
    try:
        datetime.strptime(first_field[:10], "%Y-%m-%d")
    except ValueError:
        return False
    return start_iso <= first_field[:10] <= end_iso


def _qt_trim_file(path: Path, start_iso: str, end_iso: str, number: str, *,
                  backups: Optional[List[Path]] = None, dry: bool = False) -> int:
    """Rewrite a Questrade CSV keeping only rows dated OUTSIDE the
    fetch window (the fetched file owns the window — and nothing
    else) or belonging to ANOTHER Questrade account than `number`
    (_row_of_account; a second account's export in the folder lost its
    rows inside the window, audit 2026-10-24 B28). A file with no
    Account # column is refused (ValueError) rather than trimmed by
    date alone. The original is kept as <name>.bak (or the next free
    <name>.bakN; its path is appended to `backups`). Returns the number
    of rows removed; unparseable rows are kept (safe side). `dry`: the
    same reading, refusals and count, nothing written (a dry run's
    preview, `_qt_say_trim_preview`)."""
    import csv as _csv
    import io as _io
    # Decoded like the parser (A2-1040): a UTF-16 export read as UTF-8
    # matched no row. The trimmed copy is written as UTF-8 (the parser
    # reads both); the original bytes stay in the .bak.
    rows = list(_csv.reader(_io.StringIO(_qt_sibling_text(path))))
    for i, r in enumerate(rows, 1):
        if any("\n" in c or "\r" in c for c in r):
            # An unbalanced quote swallows the following lines into one
            # record; judged by its first date, the swallowed
            # out-of-window trades were deleted with it and the count
            # said 1 (S046-16). Never rewrite such a file.
            raise ValueError(f"{path.name}: record {i} spans several "
                             f"lines (an unbalanced quote?) — not "
                             f"trimmed; fix the file by hand")
    col = _qt_date_col(rows[0] if rows else [])
    acol = _qt_account_col(rows[0] if rows else [])
    if acol is None:
        raise ValueError(
            f"{path.name}: no 'Account #' column — cannot tell which "
            f"rows are account #{F.mask_account_number(number)}'s; not "
            f"trimmed. Remove its rows dated {start_iso}..{end_iso} by "
            f"hand (the fetched file holds them)")
    # The fetch's own rows (Account Type API) dedup: kept, as
    # _qt_window_overlap does not count them (backlog TJ-0516).
    tcol = _qt_type_col(rows[0] if rows else [])
    keep = [rows[0]] + [r for r in rows[1:]
                        if not (len(r) > col
                                and _row_date_in_window(r[col], start_iso,
                                                        end_iso)
                                and _row_of_account(r, acol, number)
                                and not _row_from_api(r, tcol))]
    removed = len(rows) - len(keep)
    if removed and not dry:
        # Never clobber an existing backup: a second --trim-overlap
        # run would replace the FULL original with the already-trimmed
        # copy, silently destroying the only copy of the trimmed rows.
        # backup_copy takes the next free name by lexists — a symlink
        # at a .bak name, dangling or not, is skipped, never written
        # through: Path.exists() is False for a dangling link and
        # shutil.copy2 then copied the CSV to the link's target outside
        # the project (GitHub issue #18) — and writes the copy
        # owner-only. Then the trimmed file is written atomically and
        # private (0600) like every fetched file (R1-74).
        from taxjson.lib.safe_write import backup_copy
        bak = backup_copy(path)
        if backups is not None:
            backups.append(bak)
        buf = _io.StringIO()
        _csv.writer(buf, lineterminator="\n").writerows(keep)
        F.write_private(path, buf.getvalue())
    return removed


# A cell that IS a date or date-time ("2025-03-05", "20250305",
# "2025-03-05, 10:00:00", "20250305;100000"), never digits inside a
# number: "-12.20180315" read as 2018-03-15 and widened the download's
# span so the replace guard stayed silent (audit A2-0083).
_FLEX_DATE_RE = re.compile(r"^\s*(20\d{2})-?(0[1-9]|1[0-2])-?"
                           r"(0[1-9]|[12]\d|3[01])"
                           r"(?:[,; T]\s*\d{1,2}:?\d{2}(?::?\d{2})?)?\s*$")
# Sections whose rows are not activity (statement metadata, summaries,
# performance figures): never dated from.
_FLEX_SKIP_SECTIONS = ("Statement", "Account Information")
# Activity sections whose dates bound what a download covers when its
# Statement section names no Period.
_FLEX_SPAN_SECTIONS = ("Trades", "Dividends", "Transfers")


def _flex_rows(text: str):
    """(section, date-cells) for each Data row of an IB section,Header/
    Data CSV. With a section Header, only its date columns (a header
    holding 'Date' — 'Date/Time', 'Date', 'Settle Date', ...) count;
    without one, every cell that is a whole date counts. A ClosedLot
    row is left out: its date is the open date of a lot a sale closed
    (evidence, never booked), no activity of that day (backlog
    TJ-1032)."""
    import csv as _csv
    import io as _io
    headers: Dict[str, List[str]] = {}
    for row in _csv.reader(_io.StringIO(text)):
        if len(row) < 3:
            continue
        sec, kind = row[0].lstrip("\ufeff").strip(), row[1].strip()
        if kind == "Header":
            headers[sec] = [h.strip() for h in row[2:]]
            continue
        if kind != "Data" or sec in _FLEX_SKIP_SECTIONS:
            continue
        cells = row[2:]
        hdr = headers.get(sec)
        if cells[0].strip() == "ClosedLot" or (hdr and any(
                h == "DataDiscriminator" and c.strip() == "ClosedLot"
                for h, c in zip(hdr, cells))):
            continue
        if hdr:
            cells = [c for h, c in zip(hdr, cells)
                     if "date" in h.lower() and "ex date" not in h.lower()
                     and "pay date" not in h.lower()]
        out = []
        for c in cells:
            m = _FLEX_DATE_RE.match(c)
            if m:
                out.append(f"{m.group(1)}-{m.group(2)}-{m.group(3)}")
        yield sec, out


def _flex_dates(text: str) -> List[str]:
    """Sorted ISO activity dates of an IB statement's data rows (the
    Statement section — generation time, period — is skipped; with a
    section Header only its date columns are read)."""
    return sorted({d for _s, ds in _flex_rows(text) for d in ds})


def _flex_span(text: str) -> Optional[Tuple[str, str]]:
    """(first, last) ISO day a download covers: its Statement Period
    when it names one, else the span of its Trades / Dividends /
    Transfers dates (a late withholding-tax adjustment dated in an
    earlier year does not stretch it). None when nothing is dated."""
    import csv as _csv
    import io as _io
    from taxjson.lib.brokerages.ib_extractor import _ib_period
    for row in _csv.reader(_io.StringIO(text)):
        if (len(row) >= 4 and row[0].lstrip("\ufeff").strip() == "Statement"
                and row[1].strip() == "Data"
                and row[2].strip() == "Period"):
            span = _ib_period(row[3])
            if span:
                return span[0].isoformat(), span[1].isoformat()
    days = sorted({d for s, ds in _flex_rows(text)
                   if s in _FLEX_SPAN_SECTIONS for d in ds})
    if not days:
        days = _flex_dates(text)
    return (days[0], days[-1]) if days else None


# Days after Dec 31 whose activity a tax year's figures still read: a
# repurchase within 30 days after a year-end sale's settlement (T+1 or
# T+2, over the New Year holiday) denies its loss (backlog TJ-0869).
_FLEX_YEAR_TAIL_DAYS = 37


def _flex_year_last_day(year: Any) -> Optional[str]:
    """The last ISO day whose activity `year`'s figures read: Dec 31
    plus _FLEX_YEAR_TAIL_DAYS. None for a year that is not one."""
    from datetime import timedelta
    try:
        end = date_cls(int(year), 12, 31)
    except (TypeError, ValueError):
        return None
    return (end + timedelta(days=_FLEX_YEAR_TAIL_DAYS)).isoformat()


def _flex_lost_dates(existing: str, new: str, year: Any,
                     every_year: bool = False) -> List[str]:
    """Dates the existing ib_flex.csv covers that `year`'s figures read
    but the new download's span (_flex_span) does not: overwriting
    would delete those rows. A Flex query set to 'Year to date'
    re-fetched in January replaced a whole year of activity at exit 0
    (S007-00). The year's figures read more than its own days: the
    history before it (the cost of what it sells) and the days after it
    in which a repurchase denies a December loss (_flex_year_last_day);
    a full calendar-year refresh deleted the next January's repurchase
    with no word (backlog TJ-0869). A date outside the span that the
    download's same section still holds is not lost: a late withholding
    adjustment dated before the period stays in a refresh of the same
    statement (backlog TJ-1032). `every_year` (exports shared by every
    year's project): the dates of ANY year — another year's project
    reads the same file."""
    if (not year and not every_year) or not existing:
        return []
    last = None if every_year else _flex_year_last_day(year)
    if not every_year and last is None:
        return []
    got = _flex_span(new)
    held = {(s, d) for s, ds in _flex_rows(new) for d in ds}
    return sorted({d for s, ds in _flex_rows(existing) for d in ds
                   if (every_year or d <= last)
                   and (s, d) not in held
                   and not (got and got[0] <= d <= got[1])})


def run(request) -> Dict[str, Any]:
    """`tjs fetch` (plugin.BrokerFetcher.fetch): _run, which takes
    the project's fetch lock itself."""
    return _run(request)


def _run(request) -> Dict[str, Any]:
    """One `tjs fetch` per project at a time: the whole command
    (each account's read of its existing CSV, the merge and the write
    back, the backups, --trim-overlap) runs under work/.fetch.lock, so
    a second fetch in the same project waits instead of merging into a
    file the first is rewriting (a lost update; GitHub issue #13). The
    lock is taken HERE, around the read-merge-publish step itself
    (_run_locked), not in a wrapper a caller can skip: entered
    directly, two concurrent fetches each read the old CSV, merged
    their own download into it and both published, and one download
    was lost (audit 2026-10-24 B27)."""
    from taxjson.lib.safe_write import file_lock
    work = Path(request.work)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    with file_lock(work / ".fetch.lock", on_wait=lambda: request.say(
            "waiting for another `tjs fetch` in this project to "
            "finish ...")):
        if not getattr(request, "shared_inputs", False) \
                or getattr(request, "dry_run", False):
            return _run_locked(request)
        # Exports shared by every year's project: a fetch in another
        # year folder writes the same files.
        shared = Path(request.inputs)
        shared.mkdir(parents=True, exist_ok=True)
        with file_lock(shared / ".fetch.lock", on_wait=lambda: request.say(
                "waiting for another `tjs fetch` writing the shared "
                "inputs folder to finish ...")):
            return _run_locked(request)


def _dry_run_where(request, path: Path) -> str:
    """What a dry run's line adds of the file `path` it would write: that it
    is in the exports folder every year's project shares (the request's
    `shared_inputs`), its path from the project; else nothing. A real
    write hands the file to the core (`_wrote`), which says the one note
    of such a file; a dry run writes nothing to hand (TJ-5914)."""
    if not getattr(request, "shared_inputs", False):
        return ""
    return (f", in the exports folder every year's project shares: "
            f"{_shown(path, Path(request.root))}")


def _qt_unusable_why(unusable: List[str]) -> str:
    """Why a download holding activities the strict parser cannot read
    (`F.qt_unusable_activities`) trims no manual export (TJ-0868)."""
    return (f"{len(unusable)} downloaded activit"
            f"{'y' if len(unusable) == 1 else 'ies'} cannot "
            f"be read: " + "; ".join(unusable[:3])
            + ("; ..." if len(unusable) > 3 else ""))


def _qt_say_trim_preview(request, overlap: List[Tuple[Path, int]], acts,
                         start_iso: str, end_iso: str, number: str) -> None:
    """What a dry run says of each sibling export holding rows of the
    fetched account inside the window (`overlap`): without --trim-overlap,
    that it does; with it, the trim the fetch would make, by the same
    checks and count (`_qt_trim_file` with `dry`; a download holding
    activities the parser cannot read trims nothing, `_qt_unusable_why`),
    the file named as the other dry runs name theirs (`_dry_run_where`: in
    the exports folder every year's project shares, TJ-5933)."""
    say, trim = request.say, getattr(request.args, "trim_overlap", False)
    unusable = F.qt_unusable_activities(acts) if trim and overlap else []
    for sib, n in overlap:
        if not trim:
            say(f"  note: {sib.name} has {n} row(s) inside "
                f"the window (see --trim-overlap)")
            continue
        try:
            if unusable:
                raise ValueError(f"{sib.name}: would not be trimmed — "
                                 f"{_qt_unusable_why(unusable)}")
            cut = _qt_trim_file(sib, start_iso, end_iso, number, dry=True)
        except ValueError as e:
            say(f"  {e}")
            continue
        say(f"  would trim {cut} row(s) of {sib.name} inside the fetched "
            f"window (the original kept as a .bak)"
            f"{_dry_run_where(request, sib)}")


def _wrote(request, path: Path) -> None:
    """A download written under the request's `inputs`, or a manual export
    there that --trim-overlap rewrote (TJ-5933), handed to the core
    (FetchRequest `shared_write`): in exports every year's project
    shares, it says the one note of such a file, naming the filed years
    it does not reach (TJ-5914). An older core sends none."""
    note = getattr(request, "shared_write", None)
    if note is not None:
        note(path)


def _run_locked(request) -> Dict[str, Any]:
    """Download every account in request.accounts (each declares
    `brokerage = "questrade"` or `"ibkr_flex"`) into inputs/<account>/:
    questrade_<year>.csv through the Questrade REST API, ib_flex.csv
    through the IBKR Flex Web Service — files the core's existing
    parsers read; hand-exported CSVs keep working side by side.
    Returns {account: result} for `tjs fetch --json`. Moved from
    the core's cmd_fetch, which is now the plugin dispatcher.

    `inputs/` is request.inputs: with `[settings] inputs_dir` the folder
    of exports every year's project shares; an older core sends none
    (root/inputs). Each download written there, and each manual export
    there --trim-overlap rewrites, is handed to the core (`_wrote`), which
    says the one note of a file every year reads."""
    args = request.args
    root = request.root
    cache = request.work
    cfg = request.config
    inputs = Path(getattr(request, "inputs", None) or Path(root) / "inputs")
    shared = bool(getattr(request, "shared_inputs", False))
    holdings = getattr(request, "holdings", None)
    fetch_cfg = _fetch_sources(cfg)
    wanted = list(request.accounts)
    say = request.say
    json_mode = bool(request.json)
    results: Dict[str, Any] = {}

    if getattr(args, "days", None) is not None and args.days <= 0:
        sys.exit(f"tjs fetch: --days must be positive, got "
                 f"{args.days}")
    if getattr(args, "year", None) is not None:
        if getattr(args, "from_date", None) or getattr(args, "days",
                                                       None):
            sys.exit("tjs fetch: --year picks the whole past "
                     "year's window and file — combine it with "
                     "--from/--days and the file name would lie about "
                     "its contents. Use one or the other.")
        from datetime import date as _d
        if not 2000 <= args.year <= _d.today().year:
            sys.exit(f"tjs fetch: --year {args.year} is outside "
                     f"2000..{_d.today().year}.")
    if getattr(args, "from_date", None):
        from datetime import date as _date_cls
        try:
            # Same parser qt_window uses — strptime accepted unpadded
            # dates that fromisoformat then crashed on.
            _f = _date_cls.fromisoformat(args.from_date)
        except ValueError:
            sys.exit(f"tjs fetch: --from {args.from_date!r} is not "
                     f"a valid YYYY-MM-DD date")
        if _f > _date_cls.today():
            sys.exit(f"tjs fetch: --from {args.from_date} is in "
                     f"the future — nothing to fetch.")
    http = F.default_http_get
    qt_session = None
    import os as _os
    for a in wanted:
        fc = fetch_cfg[a]
        source = fc["source"]
        acct_dir = inputs / a
        if source == "questrade":
            number = fc["number"]
            if not number:
                sys.exit(f"tjs fetch: [accounts.{a}] needs "
                         f"`account` (the Questrade account number).")
            try:
                # digits only, checked before the token is spent (L2)
                F.qt_account_segment(number)
            except RuntimeError as e:
                sys.exit(f"tjs fetch: [accounts.{a}]: {e}")
            if qt_session is None:
                tok_cache = _questrade_token_file(cache)
                try:
                    qt_session, _tok = _qt_open_session(
                        tok_cache, http,
                        explicit=getattr(args, "refresh_token", None)
                        or "",
                        on_wait=_token_wait_note(say, tok_cache))
                except QtAuthError as e:
                    sys.exit(f"tjs fetch: Questrade auth failed: "
                             f"{e}" + _qt_auth_hint(
                                 e.token, tok_cache,
                                 explicit=bool(getattr(
                                     args, "refresh_token", None))))
                if qt_session is None:
                    sys.exit("tjs fetch: no Questrade refresh "
                             "token — pass --refresh-token once (or "
                             "set $QUESTRADE_REFRESH_TOKEN); the "
                             "rotating chain then lives in "
                             f"{tok_cache}.")
            _fetch_year = (getattr(args, "year", None)
                           or _project_year(cfg))
            try:
                start, end = F.qt_window(getattr(args, "days", None),
                                         getattr(args, "from_date", None),
                                         year=_fetch_year)
            except ValueError as e:
                sys.exit(f"tjs fetch: {e}")
            if _fetch_year and (getattr(args, "days", None)
                                or getattr(args, "from_date", None)):
                from datetime import date as _dd
                _y = int(_fetch_year)
                if (start < _dd(_y - 1, 12, 1)
                        or end > _dd(_y + 1, 1, 31)):
                    # R1-354: the file is named for the project year
                    # whatever the window; the parser dates each row
                    # itself, so this is only a label — but say so.
                    say(f"  note: the window {start} -> {end} reaches "
                        f"outside tax year {_y}'s (Dec 1 {_y - 1} .. Jan "
                        f"31 {_y + 1}); those rows go into "
                        f"questrade_{_y}.csv too (each row is still "
                        f"dated by its own trade/settle date).")
            say(f"fetch {a}: questrade #{F.mask_account_number(number)} "
                f"{start} -> {end}")
            try:
                acts = F.qt_activities(qt_session, number, start, end,
                                       http)
            except RuntimeError as e:
                sys.exit(f"tjs fetch: {a}: {e}")
            new_csv = F.qt_to_csv(acts, number)
            by_type = F.activity_type_counts(acts)
            if by_type:
                say("  types: " + ", ".join(
                    f"{t} {n}" for t, n in by_type.items()))
            out = acct_dir / (f"questrade_{_fetch_year}.csv"
                              if _fetch_year else "questrade_api.csv")
            try:
                existing = (out.read_text(encoding="utf-8")
                            if out.exists() else "")
                # _blank, _gone: the file's blank-Symbol copies of a named
                # row, replaced or left out (backlog TJ-4955).
                merged, added, _blank, _gone = _qt_merged(existing, new_csv)
            except ValueError as e:
                sys.exit(f"tjs fetch: {a}: {e} — move the old "
                         f"{out.name} aside and re-fetch.")
            overlap_now = _qt_window_overlap(acct_dir, out,
                                             start.isoformat(),
                                             end.isoformat(), number)
            results[a] = {
                "source": "questrade", "file": out.name,
                "window": [start.isoformat(), end.isoformat()],
                "downloaded": len(acts), "added": added, **_blank,
                "by_type": by_type,
                "overlaps": [{"file": sib.name, "rows": n}
                             for sib, n in overlap_now],
            }
            if getattr(args, "dry_run", False):
                _qt_say_merged(request, out, added, len(acts), _blank, _gone)
                _qt_say_trim_preview(request, overlap_now, acts,
                                     start.isoformat(), end.isoformat(), number)
                continue
            _qt_say_merged(request, out, added, len(acts), _blank, _gone,
                           _qt_write_merged(out, merged, _gone))
            _wrote(request, out)
            _restated = _qt_restatement_suspects(existing, new_csv)
            for _line in _restated[:5]:
                say(f"  note: possible broker RESTATEMENT — an "
                    f"existing row matches a fetched row on "
                    f"(date, symbol, action) but differs elsewhere; "
                    f"if Questrade corrected it, delete the stale "
                    f"copy: {_line}")
            if len(_restated) > 5:
                say(f"  note: (+{len(_restated) - 5} more possible "
                    f"restatements)")
            overlap = _qt_window_overlap(acct_dir, out,
                                         start.isoformat(),
                                         end.isoformat(), number)
            # A fetched row the strict parser refuses replaces nothing:
            # trimmed against it, a manual export lost its usable rows
            # (backlog TJ-0868).
            _ledger_only: List[str] = []
            _unusable = (F.qt_unusable_activities(acts, _ledger_only)
                         if overlap and getattr(args, "trim_overlap", False)
                         else [])
            if _unusable:
                results[a]["trimmed"] = []
                _why = _qt_unusable_why(_unusable)
                for sib, n in overlap:
                    results[a]["trimmed"].append(
                        {"file": sib.name, "rows": 0,
                         "refused": f"{sib.name}: not trimmed — {_why}"})
                # (A cash row the parser reads: only the ledger loses it,
                # backlog TJ-1324.)
                _ledger_says = ("the FX-on-cash ledger "
                                '(`fx_cash_ledger = "v2"`) cannot use')
                _reader = (_ledger_says
                           if len(_ledger_only) == len(_unusable) else
                           f"`tjs run` refuses or {_ledger_says}"
                           if _ledger_only else "`tjs run` refuses")
                print(f"tjs fetch: WARNING: {a}: "
                      f"{', '.join(s.name for s, _n in overlap)} not "
                      f"trimmed — {_why}. {out.name} holds them with "
                      f"blank or unreadable cells, which {_reader}; the "
                      f"manual rows are kept. Delete those rows from "
                      f"{out.name} (a later fetch adds them back once "
                      f"Questrade sends them whole), then fetch again "
                      f"with --trim-overlap.", file=sys.stderr)
            elif overlap and getattr(args, "trim_overlap", False):
                results[a]["trimmed"] = []
                for sib, n in overlap:
                    _baks: List[Path] = []
                    try:
                        cut = _qt_trim_file(sib, start.isoformat(),
                                            end.isoformat(), number,
                                            backups=_baks)
                    except ValueError as e:
                        print(f"tjs fetch: WARNING: {a}/{e}",
                              file=sys.stderr)
                        results[a]["trimmed"].append(
                            {"file": sib.name, "rows": 0,
                             "refused": str(e)})
                        continue
                    results[a]["trimmed"].append(
                        {"file": sib.name, "rows": cut})
                    say(f"  {sib.name}: trimmed {cut} row(s) inside "
                        f"the fetched window (original kept as "
                        f"{_baks[0].name if _baks else sib.name + '.bak'})")
                    if cut:
                        # Rewritten: a shared export's note (TJ-5933).
                        _wrote(request, sib)
            elif overlap:
                for sib, n in overlap:
                    print(f"tjs fetch: WARNING: {a}/{sib.name} has "
                          f"{n} row(s) dated on/after {start} — the "
                          f"same trades exported manually round "
                          f"price/gross differently than the API, so "
                          f"they will NOT dedup against {out.name} and "
                          f"the books will double-count. Re-run with "
                          f"--trim-overlap (keeps a .bak), or remove "
                          f"the overlapping rows yourself.",
                          file=sys.stderr)
        elif source == "ibkr_flex":
            query_id = fc["query_id"]
            if not query_id:
                sys.exit(f"tjs fetch: [accounts.{a}] needs "
                         f"`query_id` (the Flex query id).")
            token = (getattr(args, "flex_token", None)
                     or _os.environ.get("IBKR_FLEX_TOKEN", "").strip())
            if not token:
                sys.exit("tjs fetch: no IBKR Flex token — set "
                         "$IBKR_FLEX_TOKEN (or pass --flex-token).")
            say(f"fetch {a}: ibkr flex query {query_id}")
            try:
                raw = F.flex_fetch(token, query_id, http)
            except RuntimeError as e:
                sys.exit(f"tjs fetch: {a}: {e}")
            # Decoded like detection and the parser (UTF-16, a UTF-8
            # BOM dropped): with the BOM kept as U+FEFF the section
            # test refused a download `run` reads (A2-0799, R1-57).
            from taxjson.lib.brokerages.base import (
                BrokerageParseError as _BPE, decode_broker_text as _dbt)
            try:
                text = _dbt(raw, "the Flex download")
            except _BPE:
                text = raw.decode("utf-8-sig", "replace")
            out = acct_dir / "ib_flex.csv"
            _nstmt = F.flex_statement_count(text)
            if _nstmt > 1:
                sys.exit(f"tjs fetch: {a}: the Flex download "
                         f"contains {_nstmt} account statements — a "
                         f"multi-account query would blend books that "
                         f"must stay separate. Scope the Flex query "
                         f"to ONE account (one query per taxjson "
                         f"account; the token is shared).")
            # A combined statement: ONE Statement section, rows of two
            # accounts (backlog TJ-0867).
            _ids = F.flex_account_ids(text)
            if len(_ids) > 1:
                sys.exit(f"tjs fetch: {a}: the Flex download holds "
                         f"the rows of {len(_ids)} broker accounts ("
                         + ", ".join(F.mask_account_number(i)
                                     for i in _ids)
                         + ") — a combined statement would blend books "
                           "that must stay separate; nothing was "
                           "written. Scope the Flex query to ONE account "
                           "(one query per taxjson account; the token "
                           "is shared).")
            if not F.looks_like_ib_statement(text):
                bad = out.with_suffix(".csv.unrecognized")
                saved = ""
                if not getattr(args, "dry_run", False):
                    F.write_private(bad, text)
                    saved = f" — saved to {bad.name}"
                sys.exit(f"tjs fetch: {a}: the Flex download is "
                         f"not in the section,Header/Data CSV shape "
                         f"the IB parser reads{saved}. "
                         f"In the Flex query settings choose format "
                         f"CSV and enable 'include section code and "
                         f"line descriptor', then re-fetch.")
            results[a] = {"source": "ibkr_flex", "file": out.name,
                          "lines": len(text.splitlines())}
            _pyear = _project_year(cfg)
            _existing = (out.read_text(encoding="utf-8", errors="replace")
                         if out.exists() else "")
            _lost = _flex_lost_dates(_existing, text, _pyear,
                                     every_year=shared)
            _got = _flex_span(text)
            _span = f"{_got[0]}..{_got[-1]}" if _got else "no dated rows"
            if _lost:
                _new = out.with_name(out.name + ".new")
                if not getattr(args, "dry_run", False):
                    F.write_private(_new, text)
                _whose = ("" if shared else
                          f" {_pyear}'s figures read (the year, the "
                          f"history before it and the "
                          f"{_FLEX_YEAR_TAIL_DAYS} days after it, where "
                          f"a repurchase denies a December loss)")
                sys.exit(f"tjs fetch: {a}: the Flex download covers "
                         f"{_span}, but {out.name} holds {len(_lost)} "
                         f"activity date(s){_whose} outside it "
                         f"({_lost[0]}..{_lost[-1]}) — replacing it "
                         f"would delete that activity from the books. "
                         + ("" if getattr(args, "dry_run", False) else
                            f"The download was saved as {_new.name} "
                            f"(not read by `tjs run`). ")
                         + f"Set the Flex query's period to cover "
                         f"{_lost[0]}..{_lost[-1]} too, or move "
                         f"{out.name} aside to accept the new file.")
            if getattr(args, "dry_run", False):
                say(f"  would write {out.name} ({len(text.splitlines())} lines, "
                    f"{_span}){_dry_run_where(request, out)}")
                continue
            if _existing and _existing != text:
                # Never lose the previous statement: numbered backups,
                # like --trim-overlap's (not read by `tjs run`),
                # never through a link at a .bak name (#18).
                from taxjson.lib.safe_write import backup_copy
                bak = backup_copy(out)
            # Atomic like the Questrade path: a crash mid-write must
            # not leave a truncated statement for the next run.
            F.write_private(out, text)
            _wrote(request, out)
            say(f"  {out.name}: {len(text.splitlines())} lines, {_span} "
                f"(overwritten — a Flex query re-covers its whole "
                f"configured period"
                + (f"; previous copy kept as {bak.name}"
                   if _existing and _existing != text else "") + ")")
            if (_pyear and _got and int(_pyear) < date_cls.today().year
                    and (_got[0] > f"{_pyear}-01-10"
                         or _got[-1] < f"{_pyear}-12-20")):
                print(f"tjs fetch: WARNING: {a}: the Flex download "
                      f"covers {_span}, not the whole tax year "
                      f"{_pyear} — set the query's period to the full "
                      f"year (Jan 1 to Dec 31, plus January for "
                      f"year-end settlements).", file=sys.stderr)
        else:
            sys.exit(f"tjs fetch: [accounts.{a}] brokerage must be "
                     f"'questrade' or 'ibkr_flex', got {source!r}.")
    if getattr(args, "positions", False) \
            and not getattr(args, "dry_run", False):
        live = _qt_live_holdings(root, cache, cfg, wanted, http, say,
                                 holdings=holdings, year=_live_year(request))
        for a, pth in live.items():
            results.setdefault(a, {})["live_holdings"] = _shown(pth, root)
        if live and not json_mode:
            # sanity finds the holdings folder's files with no argument
            # (lib/holdings_dir).
            print("cross-check after rebuilding: tjs run sanity")
    return results
