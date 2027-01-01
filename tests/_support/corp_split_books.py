"""Made-up projects whose accounts' books report a split, or two, or a
ticker change (CA-CORP-12, US-CORP-13; backlog TJ-6145, TJ-6305, TJ-6310,
TJ-6311, TJ-6124): `tjs run` and `tjs sum --json` in this process
over the `.tt` files given, and what a test reads of them: the exit code,
the console, the pool across accounts, each account's part of it, the filed
gain, the readiness record, the other split reading's state and every byte
of work/ and reports/ (`snapshot`).

Shared by the tests of the other reading said beside the books
(tests/rules/ca/corp/, tests/rules/us/corp/, tests/features/run/,
tests/features/checks/).
"""
import json
import os
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace

# The build's own files, which a run of the base taxjson never writes.
OWN = ("work/split_readings.state", "work/.deps/split_readings.state.json")


def _inventory(path, pooled=True):
    """(symbol, units) of each position of a gains file, units to 4 places
    (`pooled`: the pool's rows, those naming no account); [] where the file
    is not there."""
    if not path.is_file():
        return []
    rows = json.loads(path.read_text(encoding="utf-8")).get("inventory") or []
    return [(r["symbol"], round(float(r["qty"]), 4)) for r in rows
            if (not pooled or not r.get("account")) and abs(float(r["qty"])) > 1e-9]


_HEX = re.compile(r"^[0-9a-f]{64}$")
_WHEN = re.compile(r'(generated_at\s*=\s*)\S+|("generated_at":\s*)"[^"]*"|(# generated\s+)\S+ \S+')
_TIMES = ("code", "started", "finished", "taken", "mtime_ns", "size")


def _names_only(v):
    """A record (or snapshot list) with its hashes, times and sizes taken
    out, its keys kept: the files it names are compared themselves, and a
    hash is of bytes that hold the project's folder or a time."""
    if isinstance(v, dict):
        return {k: (None if k in _TIMES else "<hash>" if k in ("out", "pending", "sha256")
                    else _names_only(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [_names_only(x) for x in v]
    return "<hash>" if isinstance(v, str) and _HEX.match(v) else v


def snapshot(root, whole=False):
    """{path under the project: bytes} of every file of work/ and reports/
    but the build's own (OWN), with the project's folder and the times a
    file is written at taken out (two projects in two temporary folders);
    reports/run_summary.json (and its copy under work/compare/) without its
    `split_readings` key; the records, the input fingerprints and
    work/compare/prev/snapshot.json by the files they name (`_names_only`;
    an input fingerprint's lines in order: it lists the package's files by
    their paths). `whole`: the build's own files too, and run_summary.json
    as written (a project the build has nothing to say of)."""
    out = {}
    folders = sorted({str(Path(root)), str(Path(root).resolve())}, key=len, reverse=True)
    for top in ("work", "reports"):
        for dp, _dn, fn in os.walk(Path(root, top)):
            for f in fn:
                p = Path(dp, f)
                rel = p.relative_to(root).as_posix()
                if rel in OWN and not whole or f == ".files_written":   # (hashes alone)
                    continue
                data = p.read_bytes()
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    out[rel] = data
                    continue
                for d in folders:
                    text = text.replace(d, "<ROOT>")
                text = _WHEN.sub(lambda m: (m.group(1) or m.group(2) or m.group(3)) + "<T>", text)
                if rel.endswith("reports/run_summary.json") and not whole:
                    doc = json.loads(text)
                    doc.pop("split_readings", None)
                    text = json.dumps(doc, sort_keys=True)
                elif "/.deps/" in rel or "fingerprint" in rel or rel.endswith("prev/snapshot.json"):
                    try:
                        text = json.dumps(_names_only(json.loads(text)), sort_keys=True)
                    except ValueError:
                        text = "\n".join(sorted(text.split("\n")))
                out[rel] = text.encode("utf-8")
    return out


def run_books(files, *, accounts=None, country="canada", settings="", then=(), env=None,
              keep=None):
    """`tjs run --no-input` and `tjs sum --json` over a project of `files`
    ("account/name" to its text; `accounts` {name: type}, each account
    taxable by default): a namespace of `code` (the run's exit code), `out`
    and `err` (its stdout and stderr), `said` (both on one line), `pool` and
    `held` (the pool across accounts, and each account's part of it, as
    (symbol, units)), `gain`, `complete`, `issues` and `advisories` (`sum
    --json`'s; None where the run stopped), `state` (work/split_readings.state
    as JSON, None for none), `summary` (reports/run_summary.json's
    `split_readings`), `files` (`snapshot`) and, for each argv of `then`, its
    (exit code, stdout + stderr on one line, stdout). `env`: set for the
    run (TAXJSON_WIDTH for a terminal's console). `keep(root)`: called
    before the project goes."""
    from unittest import mock
    from taxjson.lib import markets
    from _support.cli_inproc import inproc, inproc_let_go
    from _support.suite_projects import accounts_files_project
    accounts = accounts or {name.split("/")[0]: "taxable" for name in files}
    # (each run as a process of its own: no ticker.map an earlier run in
    # this process named, which a record would name as an input)
    environ = {k: v for k, v in os.environ.items() if k != markets.ENV_TICKER_MAP}
    with tempfile.TemporaryDirectory() as td, \
            mock.patch.object(markets, "_EXPLICIT_MAP", None), \
            mock.patch.dict(os.environ, environ, clear=True):
        root = accounts_files_project(td, country=country, files=files, settings=settings,
                                      accounts=accounts)
        code, out, err = inproc_let_go(root, "run", "--no-input", env=env)
        work = Path(root, "work")
        r = SimpleNamespace(code=code, out=out, err=err, said=" ".join((out + err).split()),
                            gain=None, complete=None, issues=None, advisories=None,
                            pool=_inventory(work / ".blend_gains_wash.json"),
                            held={a: _inventory(work / f"{a}_gains_wash.json", pooled=False)
                                  for a in accounts},
                            state=None, summary=None, files=snapshot(root), then=[])
        st = work / "split_readings.state"
        if st.is_file():
            r.state = json.loads(st.read_text(encoding="utf-8"))
        summ = Path(root, "reports", "run_summary.json")
        if summ.is_file():
            r.summary = json.loads(summ.read_text(encoding="utf-8")).get("split_readings", "absent")
        if code == 0:
            _c, sout, _e = inproc(root, "sum", "--json")
            doc = json.loads(sout)
            ready = doc.get("readiness") or {}
            r.gain = (doc.get("filing") or {}).get("totals", {}).get("gain")
            r.complete = ready.get("complete")
            r.issues = ready.get("issues") or []
            r.advisories = ready.get("advisories") or []
        for argv in then:
            c, o, e = inproc(root, *argv)
            r.then.append((c, " ".join((o + e).split()), o))
        if keep is not None:
            keep(root)
        return r


def run_kept(td, files, kept, *, then=(), accounts=None, country="canada"):
    """`tjs run --no-input` over a project of `files` at TD/p (one path for
    every call: no byte differs by the folder's name), a copy of it kept
    at TD/`kept`, then each argv of `then` over TD/p, which then goes: a
    namespace of `code`, `out`, `err`, `then` [(exit code, stdout,
    stderr)] and `kept` (the copy's path)."""
    import shutil
    from unittest import mock
    from taxjson.lib import markets
    from _support.cli_inproc import inproc, inproc_let_go
    from _support.suite_projects import accounts_files_project
    accounts = accounts or {name.split("/")[0]: "taxable" for name in files}
    environ = {k: v for k, v in os.environ.items() if k != markets.ENV_TICKER_MAP}
    root = Path(td, "p")
    with mock.patch.object(markets, "_EXPLICIT_MAP", None), \
            mock.patch.dict(os.environ, environ, clear=True):
        accounts_files_project(root, country=country, files=files, accounts=accounts)
        code, out, err = inproc_let_go(root, "run", "--no-input")
        shutil.copytree(root, Path(td, kept), symlinks=True)
        got = [inproc(root, *argv) for argv in then]
    shutil.rmtree(root)
    return SimpleNamespace(code=code, out=out, err=err, then=got, kept=Path(td, kept))


def kinds(items):
    """The kinds of a readiness record's issues or advisories, in order."""
    return [i.get("kind") for i in items or []]


def mine_out(text):
    """A run's console with the other split reading's messages taken out:
    a line of its words, to the next labelled line (its detail lines, under
    it or flush-left as a terminal's --details wraps them), with the one
    blank line after a message of more than one line: what the run prints
    without the check."""
    import re
    mark = re.compile(r"split rows of |splits not compared with the other reading|"
                      r"split-reading check could not run|booked on one of two readings|"
                      r": booked as \d+ splits?, may be ")
    label = re.compile(r"^\s*(==> |Info: |Warning: |Error: |! |warning: |info: |error: |"
                       r"note: |tjs: |tjs [a-z][a-z-]*: |ATTENTION)")
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        if mark.search(lines[i]):
            start = i
            i += 1
            while i < len(lines) and lines[i].strip() and not label.match(lines[i]):
                i += 1
            # (the text's end is no blank line: a final newline stays)
            if i > start + 1 and i < len(lines) - 1 and not lines[i].strip():
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


HEAD = "==> Before you trust these numbers"
CLOSE = ("Info: Then `tjs checklist --run`", "Info: Then run `tjs checklist --run`")


def same_console(on, off):
    """Whether the console `on` (the check said) is `off` (not said) with the
    check's lines taken out (`mine_out`); where `off` has no closing block,
    the block's heading is the check's line's, and so is its closing `Info:`
    line where `off` has none."""
    rest = mine_out(on)
    if rest == off:
        return True
    if HEAD in off:
        return False
    lines = [x for x in rest.split("\n") if not x.startswith(HEAD)]
    if "\n".join(lines) == off:
        return True
    if any(x.startswith(CLOSE) for x in off.split("\n")):
        return False
    return "\n".join(x for x in lines if not x.startswith(CLOSE)) == off
