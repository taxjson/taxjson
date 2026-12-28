#!/usr/bin/env python3
"""The nightly mutation check: tonight's part of scripts/mutation_audit.py, and what is new.

    scripts/nightly_mutation.py --yes [--state FILE] [--report FILE] [--day N] [--jobs J]
    scripts/nightly_mutation.py --plan [--day N]     what a night runs, and stop
    scripts/nightly_mutation.py --compare REPORT --state FILE    judge a saved report again

Each night runs one of PARTS interleaved parts of the engine's mutants, so a week covers
them all; every seventh night it samples one importer (`--parser`) instead, a new seed each
time round, whose survivors are listed but never count as new (each sample is its own
baseline). A survivor is a planted bug no test noticed. mutation_triage.py's noise and
float-boundary classes are left out, and a survivor --state holds from an earlier night is
"known": only a new one is reported by name. The first night of each part sets its baseline.

It mutates the tree it stands in (mutation_audit.py does), so it refuses a tree with
uncommitted changes: run it in a checkout of its own. .github/workflows/nightly-mutation.yml
does, on the dev repo's runner.

Exit 0: nothing new. Exit 1: new survivors, named. Exit 2: it could not check.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

import mutation_triage

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

REPORT = os.path.join(REPO, "mutation_report.txt")
PARTS = 6            # engine nights; the seventh is an importer's
SAMPLE = 30          # an importer's mutants a night (mutation_audit.py's MIN_SAMPLE)
PARSERS = ("rbc_direct", "questrade", "webull", "ib", "coinbase", "generic", "kraken")
_SURVIVOR = re.compile(r"\s+(\S+\.py):(\d+) \[(\w+)\]")


def plan(day: int) -> Tuple[str, List[str]]:
    """(name, mutation_audit.py's arguments) of the night `day` (days since 1970)."""
    week, night = divmod(day, PARTS + 1)
    if night < PARTS:
        return f"engine {night + 1}/{PARTS}", ["--shard", f"{night + 1}/{PARTS}"]
    turn, which = divmod(week, len(PARSERS))
    # --no-record: a sample for the night, not the run a moved parser owes.
    return f"importer {PARSERS[which]}, sample {turn}", ["--parser", PARSERS[which], "--sample", str(SAMPLE),
                                          "--seed", str(turn), "--no-record"]


def survivors(report: str) -> Optional[List[Dict[str, Any]]]:
    """The survivors a report names, noise left out; None when the run did not finish."""
    head, found, tail = report.partition("SURVIVED:")
    if not found:
        return None
    out: List[Dict[str, Any]] = []
    for line in tail.splitlines()[1:]:
        m = _SURVIVOR.match(line)
        if not m:
            continue
        rel, ln, kind = m.group(1), int(m.group(2)), m.group(3)
        src = mutation_triage._lines(rel)
        text = src[ln - 1].strip() if 0 < ln <= len(src) else "?"
        if mutation_triage.NOISE.search(text) or (
                kind in ("cmp", "const") and mutation_triage.EPS.search(text)):
            continue
        # No line number in the key: it moves with every edit above it.
        out.append({"at": f"{rel}:{ln}", "kind": kind, "text": text,
                    "key": f"{rel} | {kind} | {text}"})
    return out


def _state(path: Optional[str]) -> Dict[str, Any]:
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {"parts": [], "known": []}


def judge(name: str, found: List[Dict[str, Any]], state: Dict[str, Any]
          ) -> Tuple[bool, List[Dict[str, Any]]]:
    """(is this the part's first night, the survivors `state` does not hold); records both."""
    first = name not in state["parts"]
    known = set(state["known"])
    new = [s for s in found if s["key"] not in known]
    state["parts"] = sorted({*state["parts"], name})
    state["known"] = sorted(known | {s["key"] for s in found})
    return first, new


def _save(path: str, state: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(path + ".new", path)


def write_up(name: str, report: str, found: List[Dict[str, Any]], first: bool,
             new: List[Dict[str, Any]]) -> str:
    killed = re.search(r"^killed: (\d+)", report, re.M)
    lines = ["# Nightly mutation check", "",
             f"{name}: {killed.group(1) if killed else '?'} planted bugs caught, {len(found)} not "
             f"(noise and float boundaries left out), {0 if first else len(new)} of them new.", ""]
    if new:
        lines += [f"## {'Not caught (the baseline for this part)' if first else 'New: no test noticed'}",
                  "", "Each is a question, not yet a bug: write the test if the rule matters, or "
                  "leave it if the change makes no difference.", ""]
        lines += [f"- `{s['at']}` [{s['kind']}] `{s['text'][:120].replace('`', chr(39))}`" for s in new]
        lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Run tonight's part of the mutation harness and "
                                             "report the survivors not seen before.")
    ap.add_argument("--yes", action="store_true", help="run it (an hour or more; mutates this tree)")
    ap.add_argument("--plan", action="store_true", help="print what the night runs, and exit")
    ap.add_argument("--compare", metavar="REPORT", help="judge a saved report; run nothing")
    ap.add_argument("--state", metavar="FILE", help="the survivors seen on earlier nights (JSON)")
    ap.add_argument("--report", metavar="FILE", help="append the write-up (Markdown) to FILE too")
    ap.add_argument("--day", type=int, metavar="N", help="the night, in days since 1970 (default: today)")
    ap.add_argument("--jobs", type=int, default=4, metavar="J", help="an importer night's jobs (default 4)")
    a = ap.parse_args(argv)
    day = a.day if a.day is not None else (datetime.date.today() - datetime.date(1970, 1, 1)).days
    name, args = plan(day)
    if a.plan:
        print(f"{name}: scripts/mutation_audit.py {' '.join(args)}")
        return 0
    path = a.compare or REPORT
    if not a.compare:
        if not a.yes:
            ap.error("refusing to run without --yes (this mutates the working tree)")
        dirty = subprocess.run(["git", "-C", REPO, "status", "--porcelain"], capture_output=True, text=True)
        if dirty.returncode or dirty.stdout.strip():
            print("Error: the tree has uncommitted changes: run this in a checkout of its own.", file=sys.stderr)
            return 2
        if "--parser" in args:
            args += ["--jobs", str(a.jobs)]
        if os.path.exists(REPORT):
            os.remove(REPORT)       # never an earlier night's
        r = subprocess.run([sys.executable, os.path.join(HERE, "mutation_audit.py"), "--yes", *args])
        if r.returncode:
            print(f"Error: mutation_audit.py stopped (exit {r.returncode}): nothing was judged.", file=sys.stderr)
            return 2
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        print(f"Error: cannot read {path}: {e.strerror or e}", file=sys.stderr)
        return 2
    found = survivors(text)
    if found is None:
        print(f"Error: {path} has no result: the run did not finish.", file=sys.stderr)
        return 2
    state = _state(a.state)
    first, new = judge(name, found, state)
    said = write_up(name, text, found, first, new)
    print(said)
    if a.report:
        with open(a.report, "a", encoding="utf-8") as f:
            f.write(said + "\n")
    if a.state:
        _save(a.state, state)
    return 1 if new and not first else 0


if __name__ == "__main__":
    sys.exit(main())
