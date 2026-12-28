"""`tjs sum`'s checks of another reading, each a word on what the books read one
way where the rows allow another, never a figure: the other reading of an option
assignment's delivery (`_assignment_reading_check`, TJ-3223), the Questrade split rows
read a second time (`_split_check`, TJ-5947), the superficial losses whose call
series reads another way (`_call_series_check`, TJ-6246) and the splits the run
booked on one of two readings (`_other_reading_check`, TJ-6145). Each puts one `! `
line in `tjs sum`'s list, or with `--details` (under `--json`, or captured) warns on
stderr, and returns its readiness advisories (cli/estimate `build_sum`)."""
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from taxjson.pipeline.diagnostics import _count_noun


def _assignment_reading_check(files: Dict[str, Path], _full_msgs: bool, _acts: List[str],
                              _prog: str) -> List[str]:
    """Where the other reading of an option assignment's delivery gives other
    figures than the books (the pass across accounts' lines, lib/readiness
    `assignment_reading_lines`; TJ-3223), or the check could not compare
    them (`assignment_reading_not_run`): an `! ` line each in `_acts`, or
    with `_full_msgs` a warning listing them. Returns the lines (the JSON's
    readiness advisories). The books' figures are the ones filed."""
    from taxjson.lib import out as _out
    from taxjson.lib import readiness as _RD
    lines = _RD.assignment_reading_lines(files.values())
    # (the check's own line that it could not run: no figure was compared)
    differ = [ln for ln in lines if not _RD.assignment_reading_not_run(ln)]
    heads = ([(f"{_count_noun(len(differ), 'underlying', 'underlyings')} whose option "
               f"assignments give other figures read the other way", differ)] if differ else []
             ) + ([("the check of option assignments could not run; the books are as computed",
                    [ln for ln in lines if ln not in differ])]
                  if len(differ) < len(lines) else [])
    for head, said in heads:
        if not _full_msgs:
            _acts.append(_out.act(head, "tjs sum --details"))
        else:
            _out.warn(head, prog=_prog, details=said)
    return lines


def _split_check(files: Dict[str, Path], taxable_accounts: Any, _full_msgs: bool,
                 _acts: List[str], _prog: str) -> List[str]:
    """The Questrade split rows the books read one way and the account's
    rows fit another (lib/readiness `questrade_split_advisories`; backlog
    TJ-5947): one `! ` line in `_acts`, the count and the command, or with
    `_full_msgs` a warning on stderr naming each and where its rows and
    reason are. Returns them (the JSON's readiness advisories)."""
    from taxjson.lib import out as _out
    from taxjson.lib import readiness as _RD
    found = _RD.questrade_split_advisories(files.values(), taxable_accounts)
    if not found:
        return found
    head = f"{_count_noun(len(found), 'split')} to check against the broker's statement"
    if not _full_msgs:
        _acts.append(_out.act(head, "tjs sum --details"))
    else:
        _out.warn(head, prog=_prog, details=found + [
            "Both readings, the rows and the reason of each: tjs run --details."])
    return found


def _call_series_check(files: Dict[str, Path], _full_msgs: bool, _acts: List[str],
                       _prog: str) -> List[Tuple[str, str]]:
    """`tjs sum`'s word on the superficial losses whose call series reads
    another way than booked (CA-SL-08, engine/ca/call_reading): one `! `
    line, or with `_full_msgs` a warning listing each loss's first line;
    where the check could not run, a line of its own that counts no loss.
    Returns them with their fixes (the JSON's readiness advisories; the
    booked figure is the one filed: TJ-6246)."""
    from taxjson.lib import out as _out
    from taxjson.lib import readiness as _RD
    found = _RD.call_series_advisories(files.values())
    losses = [d for d, _f in found if not _RD.call_series_failed(d)]
    failed = [d for d, _f in found if _RD.call_series_failed(d)]
    head = (_count_noun(len(losses), "superficial loss", "superficial losses")
            + (" has" if len(losses) == 1 else " have") + " another reading of a call series")
    # (shape E: no loss read another way, the check could not run; TJ-6246)
    for h, lines in ((head, losses), ("the check for another reading of a call series could not run", failed)):
        if lines and not _full_msgs:
            _acts.append(_out.act(h, "tjs sum --details"))
        elif lines:
            _out.warn(h, prog=_prog, details=lines)
    return found


def _other_reading_check(cache: Path, names: Optional[Tuple[str, ...]], files: Dict[str, Path],
                         _full_msgs: bool, _acts: List[str], _prog: str) -> List[Dict[str, Any]]:
    """`tjs sum`'s word on the splits the run booked on one of two readings
    the rows allow (lib/split_readings, CA-CORP-12 / US-CORP-13; TJ-6145):
    one `! ` line, or with `_full_msgs` a warning with each finding's lines;
    the pool gaps the run said are --json's alone (TJ-6124). It reads the
    run's state alone: no walk of the books, so no note of theirs is marked
    said here (lib/once). Returns the readiness advisories (`other_reading_advisories`): no
    figure, issue or `complete` reads them."""
    from taxjson.lib import out as _out
    from taxjson.lib import readiness as _RD
    keep = None if names is None else list(files)
    found = _RD.other_reading_advisories(cache, accounts=keep)
    said = [a for a in found if a.get("kind") == "split-reading" and a.get("taxable")
            and a.get("compared")]
    syms = list(dict.fromkeys(str(a.get("symbol")) for a in said))
    if not syms:
        return found
    head = (f"splits of {_count_noun(len(syms), 'security', 'securities')} booked on one of "
            f"two readings the rows allow")
    if not _full_msgs:
        _acts.append(_out.act(head, "tjs sum --details"))
    else:
        _out.warn(head, prog=_prog, details=[str(a.get("detail")) for a in said])
    return found
