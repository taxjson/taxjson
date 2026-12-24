#!/usr/bin/env python3
"""
Detect which brokerage parser reads a CSV — by its content first.

Prints the parser id (the name taxjson_brokerage.py takes) on stdout and,
on stderr, the same per-file line `tjs run` prints: how the file was
detected (generic mapping, content signature, or file name fallback).
The rules live in taxjson.lib.brokerages.detect.
"""

from taxjson.lib.stage_msg import emit_line
import sys
from pathlib import Path
from typing import Optional

from taxjson.lib import cli_diag
from taxjson.lib import out as _out
from taxjson.lib.brokerages.base import BrokerageParseError, decode_broker_text
# Re-exported: `tjs fetch` and older callers import them from here.
from taxjson.lib.brokerages.detect import (  # noqa: F401
    IB_SECTIONS, SCAN_ROWS as _SCAN_ROWS, AmbiguousBroker,
    ambiguity_message, content_matches, csv_rows as _csv_rows, detect,
    looks_like_ib_rows, looks_like_ib_text)
from taxjson.lib.exit_codes import EXIT_FAILURE, EXIT_INPUT, EXIT_OK

PROG = "taxjson-detect-brokerage"


def detect_brokerage(file_path: Path) -> Optional[str]:
    """The parser id the CONTENT of `file_path` matches (ib, questrade,
    webull, rbc_direct, coinbase, kraken), or None. No file-name
    fallback and no generic mapping here (`detect` adds those). An
    undecodable file or a file matching two exports is said in one
    error line and returns None."""
    try:
        text = decode_broker_text(Path(file_path).read_bytes(),
                                  Path(file_path).name)
        hits, _near = content_matches(text)
        if len(hits) > 1:
            raise AmbiguousBroker(ambiguity_message(Path(file_path), hits))
        return hits[0][0] if hits else None
    except BrokerageParseError as e:
        cli_diag.error(PROG, str(e))
        return None
    except Exception as e:
        cli_diag.error(PROG, f"detecting brokerage: {e}")
        return None


def cannot_detect_message(det, shown=None) -> str:
    """The advice for a CSV no rule routes (shared with `tjs run`):
    the header first, then a generic mapping, then the rename
    fallback. `shown`: how to name the file. The message goes to the
    person's own terminal, so it names the file as it is on disk (the
    path given, or the run's inputs/<account>/<file>) — a masked name
    could not tell 55500001.csv from 55500001_2.csv; saved diagnostics
    (.diag, .sum) mask account-number-like parts instead (shown_name)."""
    near = f" Closest: {det.hint}." if det.hint else ""
    name = shown if shown is not None else str(det.path)
    tail = Path(name).name
    return (f"cannot detect broker for {name}.{near} Check the header "
            f"first: the file must carry its export's own header row "
            f"(Interactive Brokers, Questrade, Webull, RBC Direct, Coinbase "
            f"or Kraken — docs/brokers.md, \"How a file's broker is detected\"). "
            f"Another broker: add a generic column mapping, "
            f"{tail}.toml (see examples/generic_wealthsimple.toml). "
            f"Last resort for a Coinbase or Kraken export whose header is "
            f"not recognised: rename it to start with cb_ or kr_.")


def main():
    import argparse
    ap = argparse.ArgumentParser(
        prog="taxjson-detect-brokerage",
        description="Print which brokerage parser a CSV resolves to "
                    "(stdout: the parser id; stderr: how it was "
                    "detected — a generic mapping, the content's header "
                    "signature, or the file-name fallback), by the same "
                    "rules `tjs run` uses.")
    ap.add_argument("csv", type=Path, help="CSV file to identify")
    args = ap.parse_args()

    file_path = args.csv
    if not file_path.exists():
        emit_line(f"taxjson-detect-brokerage: error: no such file: "
                  f"{file_path}", file=sys.stderr)
        sys.exit(EXIT_INPUT)                 # a missing input (A2-0164)

    try:
        det = detect(file_path)
    except BrokerageParseError as e:
        cli_diag.error(PROG, str(e))
        sys.exit(EXIT_FAILURE)
    if det.error and det.broker is None:
        cli_diag.error(PROG, det.error)
    # stdout: the parser id, each line written where its print() was
    # (out.put, a live exact Doc); the per-file line on stderr between.
    if det.positions:
        # A positions report: no parser reads it as activity.
        _out.put(f"positions:{det.positions}")
        print(det.line(), file=sys.stderr)
        sys.exit(EXIT_OK)
    if det.broker:
        d = _out.Doc(exact=True, width_=0, live=True)
        d.line(det.broker)
        print(det.line(), file=sys.stderr)
        if det.note:
            emit_line(f"note: {det.note}", file=sys.stderr)
    else:
        _out.put("unknown", sys.stderr)
        if not det.error:
            print(cannot_detect_message(det), file=sys.stderr)
        sys.exit(EXIT_FAILURE)


if __name__ == "__main__":
    main()
