#!/usr/bin/env python3
"""The nightly mutation check: tonight's part of scripts/mutation_audit.py, and what is new.

    scripts/nightly_mutation.py --yes [--state FILE [--first]] [--report FILE] [--day N] [--jobs J]
    scripts/nightly_mutation.py --plan [--day N]     what a night runs, and stop
    scripts/nightly_mutation.py --compare REPORT --state FILE    judge a saved report again

Each night runs one of PARTS interleaved parts of the engine's mutants, so a week covers
them all; every seventh night it samples one importer (`--parser`) instead, a new seed each
time round, whose survivors are listed but never count as new (each sample is its own
baseline). A survivor is a planted bug no test noticed. mutation_triage.py's noise and
float-boundary classes are left out, and a survivor --state holds from an earlier night is
"known": only a new one is reported by name. The first night of each part sets its baseline.
The write-up says which list the night was judged against, and the run that wrote it. With
none, no survivor could be new: a run that finds no list at --state stops before the check,
unless --first says that it starts one (TJ-6616).

It mutates the tree it stands in (mutation_audit.py does), so it refuses a tree with
uncommitted changes: run it in a checkout of its own. .github/workflows/nightly-mutation.yml
does, on the dev repo's runner.

Exit 0: nothing new. Exit 1: new survivors, named. Exit 2: it could not check, or had no list.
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


def _state(path: Optional[str], start: bool = False) -> Dict[str, Any]:
    """The list at `path`; an empty one where `start`. ValueError, saying why, where there is
    none to judge a night against, or where `start` would throw a good one away."""
    empty: Dict[str, Any] = {"parts": [], "known": []}
    if not path:
        return empty
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        if not all(isinstance(state[k], list) for k in empty):
            raise ValueError
        why = ""
    except FileNotFoundError:
        why = "there is no list of known survivors from an earlier night"
    except (OSError, ValueError, LookupError, TypeError):
        why = "the list of known survivors cannot be read"
    if start:
        if not why:
            raise ValueError("there is a list of known survivors already: run it without --first (the "
                             "workflow's `first` input), which would lose it")
        return empty
    if why:
        raise ValueError(f"{why}, so nothing could be told new. To start one, run it with --first "
                         "(the workflow started by hand with its `first` input ticked)")
    return state


def loaded(state: Dict[str, Any]) -> str:
    """Which list a night is judged against, in a sentence."""
    if not state["parts"]:
        return "There was no earlier list to load: nothing here could be new."
    by = f", saved by run {state['run']}" if state.get("run") else ""
    nights = [p for p in state["parts"] if p.startswith("engine")]
    samples = len(state["parts"]) - len(nights)
    nights += [f"{samples} importer sample{'' if samples == 1 else 's'}"] if samples else []
    return (f"Loaded the list of earlier nights{by}: {len(state['known'])} survivors known, "
            f"from {', '.join(nights)}.")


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
             new: List[Dict[str, Any]], against: str) -> str:
    killed = re.search(r"^killed: (\d+)", report, re.M)
    lines = ["# Nightly mutation check", "",
             f"{name}: {killed.group(1) if killed else '?'} planted bugs caught, {len(found)} not "
             f"(noise and float boundaries left out), {0 if first else len(new)} of them new.", "", against, ""]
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
    ap.add_argument("--first", action="store_true", help="start the list at --state: there is none yet")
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
    if not a.compare and not a.yes:
        ap.error("refusing to run without --yes (this mutates the working tree)")
    try:
        state = _state(a.state, a.first)
    except ValueError as e:
        print(f"Error: {e}.", file=sys.stderr)
        if a.report:
            with open(a.report, "a", encoding="utf-8") as f:
                f.write(f"# Nightly mutation check\n\nNot run: {e}.\n")
        return 2
    if not a.compare:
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
    against = loaded(state)
    first, new = judge(name, found, state)
    state["run"] = os.environ.get("GITHUB_RUN_ID", "")
    said = write_up(name, text, found, first, new, against)
    print(said)
    if a.report:
        with open(a.report, "a", encoding="utf-8") as f:
            f.write(said + "\n")
    if a.state:
        _save(a.state, state)
    return 1 if new and not first else 0


if __name__ == "__main__":
    sys.exit(main())
