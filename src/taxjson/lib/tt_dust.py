""".tt trades under 1e-9 units, read back from the .tt stage (backlog TJ-6007).

The .tt reader (lib/tt_format `_check_dust_trade`) refuses a BUYSELL line
at or under its security's own zero (it has no direction) and passes one
over it on, its warning (lib/brokerages/schema `dust_words`) captured in
the .tt stage's .diag. This module reads those warnings back
(`dust_lines`) for the run's console and `--strict` (pipeline/diagnostics
`_echo_tt_dust`) and for the run-clean step's problem `tt-dust`
(`project_dust`, lib/checklist `d_run_clean`: the books' state then
agrees with `--strict`), and says what the country's engine does with such
a line (`dust_fate`).

A line `tjs crypto-sends` writes (`written_by_sends`: the generated file,
at its place, a send that arrived short by under 1e-9 units, its network
fee) is the run's, not a person's: its warning names the send it comes
from (`send_of_line`, `sends_words`), and neither `--strict` nor the
run-clean step stops on it — a person cannot correct a line the run
writes again on every run. A line a person wrote is cleared by folding its
units and its total into a fill of the same day (no cent moves) or by
removing it, in Canada, whose pool books such a line; in the US, whose
lots leave out a row under 1e-8 units, by entering the trade with its real
units (`hand_line_fix`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from taxjson.lib import project_layout as _PL

# How a person clears a hand line under 1e-9 units: the `--strict` stop
# and the run-clean step say it (`hand_line_fix`). A fold keeps the line
# under 1e-8 units in the US, whose lots leave it out: there the trade's
# real units.
HAND_LINE_FIX = ("fold each into a fill of the same day (its units and its total "
                 "added to that line's: no cent moves), or remove its line")
HAND_LINE_FIX_US = "enter each trade with its real units"


def hand_line_fix(country: str) -> str:
    """How a person clears a hand line under 1e-9 units in `country`."""
    from taxjson.lib.country import dust_row_booked
    return HAND_LINE_FIX if dust_row_booked(country) else HAND_LINE_FIX_US
# What the US lots do with such a line, as `tjs check-tt` says it of the
# line (lib/check_tt `_dust_not_booked`, its own heading in `render`).
NOT_BOOKED = "not booked: the US lots leave out a row this small, its money too"


def dust_lines(tt_json: Path) -> List[Tuple[str, str]]:
    """(the line's place as convert-tt names it, what is said) of each
    `.tt` trade under 1e-9 units passed on as written: the `warning:
    <file.tt>:<n>: ...` lines of the .tt stage's .diag beside `tt_json`
    ([] when it has none or it cannot be read)."""
    from taxjson.lib.brokerages.schema import DUST_RE
    p = Path(tt_json).with_name(Path(tt_json).name + ".diag")
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for ln in text.splitlines():
        m = DUST_RE.search(ln)
        if m is None or not ln.startswith("warning: "):
            continue
        out.append((ln[len("warning: "):m.start()].rstrip(": "), ln[m.start():]))
    return out


def dust_fate(country: str, by_hand: bool = True) -> str:
    """What the country's engine does with a coin trade under 1e-9 units
    (lib/country `dust_row_booked`), and, for a line a person wrote
    (`by_hand`), that `tjs run --strict` stops on it."""
    from taxjson.lib.country import dust_row_booked
    if dust_row_booked(country):
        said = "Booked as written: the pool holds a coin to its own zero."
        return said + (" `tjs run --strict` stops on it." if by_hand else "")
    said = (NOT_BOOKED[0].upper() + NOT_BOOKED[1:]
            + " (the gains file's \"rows smaller than ... units are not booked\").")
    return said + (" Enter the trade with its real units; `tjs run --strict` "
                   "stops on it." if by_hand else "")


def written_by_sends(tt: Path, root: Path, account: str) -> bool:
    """Whether the .tt file `tt` of `account` is the one `tjs crypto-sends`
    writes: at its place (lib/crypto_sends `tt_path`) and starting with its
    mark (GENERATED_MARK). A copy kept by hand elsewhere is a person's."""
    from taxjson.lib import crypto_sends as CS
    try:
        if Path(tt).resolve() != CS.tt_path(Path(root), account).resolve():
            return False
        return (CS.read_tt(Path(tt)) or "").startswith(CS.GENERATED_MARK)
    except (OSError, ValueError):
        return False


def sends_words(dust: str, tt: Path, line_no: str) -> str:
    """What is said of a generated line under 1e-9 units (`dust`, its
    DUST_RE words): the send it is written for, and, for a network fee,
    that its units are the send's shortfall."""
    send = send_of_line(tt, int(line_no)) if str(line_no).isdigit() else None
    return (f"{dust}: the line `tjs crypto-sends` writes for {send or 'a send'}"
            + (" — its units are the send's shortfall"
               if send and ": network fee — " in send else ""))


def send_of_line(tt: Path, line_no: int) -> Optional[str]:
    """The send a line of a file `tjs crypto-sends` writes comes from, as
    the comment above the line names it (`<id>: network fee — Kraken
    withdrawal <when> of <sent> <coin>, <arrived> arrived on <exchange>`);
    None when no comment names one."""
    import re
    from taxjson.lib import crypto_sends as CS
    from taxjson.lib.tt_format import tt_lines
    try:
        lines = tt_lines(CS.read_tt(Path(tt)) or "")
    except ValueError:
        return None
    for ln in reversed(lines[:max(line_no - 1, 0)]):
        m = re.match(r"^# ((?:kr|cb|[a-z]{2})-\d{8}T\d{6}-\S+: .+)$", ln)
        if m is not None:
            return m.group(1)
        if not ln.startswith("#"):
            return None
    return None


def project_dust(root: Path, accounts: Iterable[str]) -> List[Tuple[str, str, str]]:
    """[(account, .tt file name, its line)] of every hand line under 1e-9
    units over every configured account's .tt inputs, read from the last
    run's work/ (the run-clean step's `tt-dust`): a file `tjs crypto-sends`
    writes is left out, as `--strict` leaves it."""
    from taxjson.lib.pipeline import tt_json_path
    root = Path(root)
    out: List[Tuple[str, str, str]] = []
    for acct in accounts:
        d = _PL.inputs_dir(root) / str(acct)
        try:
            tts = sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() == ".tt")
        except OSError:
            continue
        for tt in tts:
            found = dust_lines(tt_json_path(root / "work", str(acct), tt.name))
            if found and not written_by_sends(tt, root, str(acct)):
                out += [(str(acct), tt.name, where.rsplit(":", 1)[-1]) for where, _ in found]
    return out
