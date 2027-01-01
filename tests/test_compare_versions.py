"""`tjs compare-versions A B` (TJ-5596): two installed versions run on a
copy of the project, and what differs between their runs.

Each "release" here is a fake side-by-side copy as
tests/test_versions_side_by_side.py makes them (the pinned marker, the
installer's own shim in bin/, a launcher in venv/bin), whose launcher is
a small script: `--version` says the version its spec names, `run`
writes the work/ and reports/ files the spec names, and every call is
recorded (the folder it ran in, its environment, what the copy held).
One test runs the real code on both sides (the development checkout
against a copy whose launcher runs this same tree), so the real file
discovery is exercised and the reports are equal.

The project is the demo `tjs init --demo` makes (a year folder beside
shared inputs/). HOME is a private folder with made-up rates; the
child environment is made here; PATH holds the test's own `tjs` and the
system's tools only; nothing reads the network.
"""

import datetime
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import unittest
import unittest.mock
from decimal import Decimal
from pathlib import Path

import _hermetic
import _paths
from _support.release_channel_repos import GIT_ENV
from _tmpfiles import private_dir
from taxjson.cli.parser import _COMMAND_GROUPS, _build_parser
from taxjson.lib import channels as ch
from taxjson.lib import command_log
from taxjson.lib import compare_versions as cv
from taxjson.lib import out as _out
from taxjson.lib import versions as vs
from taxjson.lib.json_contract import SCHEMAS

REPO = _paths.REPO
SRC = _paths.SRC
SYSTEM_PATH = "/usr/bin:/bin"

# The shim install.sh writes into a copy's bin/ (its `SHIM` here-document).
SHIM = re.search(r"<<'SHIM'\n(.*?\n)SHIM\n", (REPO / "install.sh").read_text(
    encoding="utf-8"), re.S).group(1)

# A launcher that runs this tree, whatever environment it is given (the
# command gives a version's tjs an environment of its own making).
_REAL = """#!/bin/sh
PYTHONPATH={src}
PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH PYTHONDONTWRITEBYTECODE
{more}exec {py} -P -c "import sys; sys.argv[0] = '$0'; \
from taxjson.cli.main import main; main()" "$@"
"""

# A stub release: `<copy>/spec.json` says what it is and does.
_STUB = r'''#!{py} -I
import hashlib, json, os, sys, time
from pathlib import Path
me = Path(sys.argv[0]).resolve()
copy = me.parents[2]
spec = json.loads((copy / "spec.json").read_text())
if sys.argv[1:] == ["--version"]:
    print("taxjson " + spec["version"])
    sys.exit(0)
cwd = Path.cwd()


def listing(top):
    return sorted(p.relative_to(top).as_posix()
                  for p in top.rglob("*") if p.is_file())


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


home = Path(os.environ["HOME"])
call = {{"argv": sys.argv[1:], "cwd": str(cwd), "pid": os.getpid(),
        "env": dict(os.environ), "project": listing(cwd),
        "beside": sorted(p.name for p in cwd.parent.iterdir()),
        "ticker_map": digest(cwd / "ticker.map"),
        "rates": digest(home / ".currency_price_cache.json"),
        "home": listing(home)}}
with open(copy / "calls.jsonl", "a") as f:
    f.write(json.dumps(call) + "\n")
if spec.get("touch_inputs"):
    with open(cwd / "ticker.map", "a") as f:
        f.write("# written by a run\n")
    (home / ".currency_price_cache.json").write_text("{{}}")
if spec.get("ignore_term"):
    import signal

    def _termed(*_):
        # Ignored, and said: the test's sign that the command is in its
        # wait for the run (the sleep below goes on after the handler).
        (copy / "termed").write_text(str(os.getpid()))
    signal.signal(signal.SIGTERM, _termed)
if spec.get("sleep"):
    (copy / "started").write_text(str(os.getpid()))
    time.sleep(spec["sleep"])
for name, body in (spec.get("files") or {{}}).items():
    p = cwd / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body if isinstance(body, str) else json.dumps(body, indent=1))
for name, mode in (spec.get("chmod") or {{}}).items():
    os.chmod(cwd / name, int(mode, 8))
for name in spec.get("mkdir") or []:
    (cwd / name).mkdir(parents=True, exist_ok=True)
for line in spec.get("stderr") or []:
    print(line, file=sys.stderr)
print("==> Done. Reports are in reports/")
sys.exit(spec.get("exit", 0))
'''

SUM = ("TICKER SUMMARY\nGenerated:  {when}\nTOTAL  {total}\n")
GAINS = {"generated_at": "2026-01-01T00:00:00", "metadata": {"year": 2024},
         "summary": {"realized": 2697.30, "dispositions": 2},
         "transactions": [{"symbol": "AAA", "gain": 2000.10},
                          {"symbol": "BBB", "gain": 697.20}]}


def _files(total="2,697.30", when="2026-01-01", gains=None, **more):
    out = {"reports/acct.sum": SUM.format(when=when, total=total),
           "work/acct_gains.json": GAINS if gains is None else gains,
           "work/acct_ib.json": {"rows": [total]},
           # no results: a fingerprint, a record, a stamp, messages
           "work/.inputs_fingerprint.json": {"code": when},
           "work/.deps/run.json": {"when": when},
           "work/.deps/reports/acct.sum.json": {"when": when},
           "work/radar_today.state": when,
           "work/acct_gains.json.diag": f"note: built {when} {total}\n"}
    out.update(more)
    return out


def _tree_state(top: Path):
    """Every folder and file under `top`: its kind, mode, size, time of
    last change and content hash. Any write shows."""
    out = {}
    for folder, dirs, names in os.walk(top):
        for n in dirs + names:
            p = Path(folder) / n
            st = p.lstat()
            out[p.relative_to(top).as_posix()] = (
                stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode),
                st.st_mtime_ns,
                None if stat.S_ISDIR(st.st_mode) or p.is_symlink()
                else hashlib.sha256(p.read_bytes()).hexdigest())
    out["."] = top.lstat().st_mtime_ns
    return out


def _written(mark):
    """The stand-in run's pid is in its marker file. The file exists a
    moment before its text does: a reader that waits only for the file
    can read an empty string on a loaded machine."""
    try:
        return bool(mark.read_text().strip())
    except FileNotFoundError:
        return False


class _Box(unittest.TestCase):
    """A private HOME with made-up rates, this tree's `tjs` on PATH (the
    default), the versions folder, a temp folder of the command's own
    (TMPDIR) and a copy of the demo project."""

    maxDiff = None
    _demo = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if _Box._demo is None:
            d = Path(private_dir("taxjson-cv-demo-"))
            home = d / "home"
            _hermetic.home_env(str(home))
            tjs = d / "tjs"
            tjs.write_text(_REAL.format(src=SRC, py=sys.executable, more=""))
            tjs.chmod(0o755)
            r = subprocess.run(
                [str(tjs), "init", "--demo", str(d / "demo")],
                capture_output=True, text=True, stdin=subprocess.DEVNULL,
                cwd=d, env={"HOME": str(home), "PATH": SYSTEM_PATH,
                            "LANG": "C.UTF-8", "TAXJSON_OFFLINE": "1", "TZ": _hermetic.ZONE,
                            "TAXJSON_WIDTH": "0", "TAXJSON_LAYOUTS": ""})
            assert r.returncode == 0, r.stdout + r.stderr
            _Box._demo = d / "demo"

    def setUp(self):
        self.d = Path(private_dir("taxjson-cv-"))
        self.home = self.d / "home"
        _hermetic.home_env(str(self.home))
        self.versions = self.home / ".local" / "share" / "taxjson-versions"
        self.bin = self.d / "bin"
        self.bin.mkdir()
        self.tjs = self.bin / "tjs"
        self.tjs.write_text(_REAL.format(src=SRC, py=sys.executable, more=""))
        self.tjs.chmod(0o755)
        self.tmp = self.d / "tmp"
        self.tmp.mkdir()
        self.top = self.d / "taxes"
        shutil.copytree(self._demo, self.top, symlinks=True)
        self.project = self.top / "2024"
        # What an earlier run left: never copied, but for what no run
        # can make again (the fetched closes).
        (self.project / "work").mkdir()
        (self.project / "work" / "stale_gains.json").write_text("{}")
        (self.project / "work" / ".close_cache.json").write_text("{}")
        (self.project / "work" / ".run.lock").write_text("")
        (self.project / "reports").mkdir()
        (self.project / "reports" / "stale.sum").write_text("old\n")
        (self.project / "logs").mkdir()
        (self.project / "logs" / "run.log").write_text("old\n")

    def env(self, **extra):
        """The command's whole environment, made here (the suite's zone too:
        a test compares the clock it prints with this process's)."""
        e = {"HOME": str(self.home), "LANG": "C.UTF-8", "TAXJSON_WIDTH": "0",
             "TZ": _hermetic.ZONE,
             "TAXJSON_OFFLINE": "1", "TAXJSON_LAYOUTS": "",
             "TMPDIR": str(self.tmp), "SHELL": "/bin/bash",
             "PATH": f"{self.bin}:{SYSTEM_PATH}"}
        e.update(extra)
        return e

    def run_tjs(self, *args, **env):
        return subprocess.run(
            [str(self.tjs), *args], capture_output=True, text=True,
            env=self.env(**env), cwd=self.d, stdin=subprocess.DEVNULL)

    def compare(self, *args, **env):
        return self.run_tjs("-C", str(self.project), cv.COMMAND, *args,
                            **env)

    def gone(self, pid):
        """The process `pid` ends (it was stopped)."""
        end = time.monotonic() + 30
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            self.assertLess(time.monotonic(), end, f"{pid} still runs")
            time.sleep(0.05)

    def started(self, *args, tag="v1.0.0"):
        """The command started, and waited for until `tag`'s run runs:
        (the command's process, the run's pid)."""
        p = subprocess.Popen(
            [str(self.tjs), "-C", str(self.project), cv.COMMAND, *args],
            env=self.env(), cwd=self.d, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        mark = self.versions / tag / "started"
        end = time.monotonic() + 120
        while not _written(mark):
            self.assertIsNone(p.poll(), "the command ended early")
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)
        return p, int(mark.read_text())

    def copy(self, tag, launcher=None, **spec):
        """A side-by-side copy of `tag` as the installer leaves it; its
        release is the stub (`spec`: version, files, exit, stderr ...) or
        `launcher`'s text."""
        folder = self.versions / tag
        (folder / "venv" / "bin").mkdir(parents=True)
        (folder / ch.PINNED_MARKER).write_text(tag + "\n")
        spec.setdefault("version", tag[1:])
        spec.setdefault("files", _files())
        (folder / "spec.json").write_text(json.dumps(spec))
        exe = folder / "venv" / "bin" / "tjs"
        exe.write_text(launcher or _STUB.format(py=sys.executable))
        exe.chmod(0o755)
        (folder / "bin").mkdir()
        (folder / "bin" / "tjs").write_text(SHIM)
        (folder / "bin" / "tjs").chmod(0o755)
        (folder.parent / vs.MANAGER_PTR).write_text(f"{self.tjs}\n")
        return folder

    def calls(self, tag):
        f = self.versions / tag / "calls.jsonl"
        if not f.is_file():
            return []
        return [json.loads(ln) for ln in f.read_text().splitlines()]

    def left(self):
        """What the command left in its temp folder."""
        return sorted(p.name for p in self.tmp.iterdir())


class TestTheComparison(_Box):
    def test_an_old_copy_hands_comparison_to_the_manager(self):
        """TJ-5602: the copy need not know compare-versions. The
        `default` operand, -C project and override survive routing."""
        old = self.copy("v1.0.0")
        self.copy("v1.1.0")
        (self.versions / vs.DEFAULT_FILE).write_text("v1.1.0\n")
        before = _tree_state(self.top)
        for legacy in (False, True):
            with self.subTest(legacy_manager=legacy):
                if legacy:
                    # The v4.0 manager already compares, but its list of
                    # hand-over commands does not include comparison. Its
                    # unlogged commands held compare-versions (a list of
                    # their own then; lib/command_log derives them from
                    # MANAGER_CMDS now, TJ-5675), so they are read first.
                    self.tjs.write_text(self.tjs.read_text().replace(
                        "from taxjson.cli.main import main; main()",
                        "from taxjson.lib import command_log, versions as vs; "
                        "vs.MANAGER_CMDS = tuple(c for c in vs.MANAGER_CMDS "
                        "if c != 'compare-versions'); "
                        "from taxjson.cli.main import main; main()"))
                r = subprocess.run(
                    [str(old / "bin" / "tjs"), "-C", str(self.project),
                     cv.COMMAND, "v1.0.0", "default", "--json"],
                    capture_output=True, text=True, cwd=self.d,
                    env=self.env(TAXJSON_VERSION="v9.9.9"),
                    stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertTrue(json.loads(r.stdout)["compared"])
                self.assertEqual(_tree_state(self.top), before)
                for tag in ("v1.0.0", "v1.1.0"):
                    self.assertEqual(len(self.calls(tag)), 2 if legacy else 1)

    def test_a_handed_comparison_refuses_a_following_command(self):
        old = self.copy("v1.0.0")
        self.copy("v1.1.0")
        (self.versions / vs.DEFAULT_FILE).write_text("v1.1.0\n")
        for tail in (("default", "v1.0.0"), ("--", "sum")):
            with self.subTest(tail=tail):
                r = subprocess.run(
                    [str(old / "bin" / "tjs"), "-C", str(self.project),
                     cv.COMMAND, "default", "v1.0.0", *tail],
                    capture_output=True, text=True, cwd=self.d,
                    env=self.env(), stdin=subprocess.DEVNULL)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("Nothing was run", r.stderr)
                self.assertEqual(self.calls("v1.0.0"), [])
                self.assertEqual(self.calls("v1.1.0"), [])
                self.assertEqual((self.versions / vs.DEFAULT_FILE).read_text(),
                                 "v1.1.0\n")

    def test_a_moved_figure_is_a_difference_and_the_project_is_untouched(self):
        moved = json.loads(json.dumps(GAINS))
        moved["summary"]["realized"] = 2697.31          # one cent
        moved["transactions"][1]["gain"] = 697.21
        self.copy("v1.0.0")
        self.copy("v1.1.0", files=_files(total="2,697.31", gains=moved))
        before = _tree_state(self.top)
        cache = self.home / ".currency_price_cache.json"
        cache_before = (cache.stat().st_mtime_ns, cache.read_bytes())
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(_tree_state(self.top), before)
        self.assertEqual((cache.stat().st_mtime_ns, cache.read_bytes()),
                         cache_before)
        self.assertEqual(self.left(), [])
        out = r.stdout
        self.assertEqual(out.splitlines()[:5], [
            "VERSIONS COMPARED — v1.0.0 and v1.1.0: 3 of 3 files differ",
            "Compared:      what `tjs run` wrote, offline, on a copy of this "
            "project: 1 in reports/, 2 in work/, 0 in exports/",
            "Left out:      1 cache, 1 fingerprint, 1 message, 2 records, "
            "1 stamp (no result: tjs compare-versions -h)",
            "Not compared:  what a command computes when it runs (tjs sum, "
            "tjs gains-cra, tjs t1135, tjs estimate, tjs form-export)",
            ""])
        self.assertIn("\nREPORTS\nFILE ", out)
        self.assertIn("\nWORK\nFILE ", out)
        self.assertIn("\nVALUES\nFILE ", out)
        self.assertRegex(out, r'work/acct_ib\.json\s+rows\[0\]\s+'
                              r'"2,697\.30"\s+"2,697\.31"')
        self.assertRegex(out, r"reports/acct\.sum\s+1 line\(s\) out, 1 in")
        self.assertRegex(out, r"work/acct_gains\.json\s+2 values")
        self.assertRegex(out, r"work/acct_gains\.json\s+summary\.realized"
                              r"\s+2,697\.3\s+2,697\.31\s+\+0\.01")
        self.assertRegex(out, r"transactions\[1\]\.gain\s+697\.2\s+697\.21"
                              r"\s+\+0\.01")
        self.assertIn("Differ:     3 of 3 files", out)
        self.assertIn("More: tjs compare-versions v1.0.0 v1.1.0 --details",
                      out)
        for no_result in (".deps", ".inputs_fingerprint", ".state", ".diag"):
            self.assertNotIn(no_result, out)
        self.assertNotIn("No differences", out)
        self.assertEqual(_out.lint(out), [])
        # both ran `tjs run` once, through the copy's own shim, by path
        for tag in ("v1.0.0", "v1.1.0"):
            (call,) = self.calls(tag)
            self.assertEqual(call["argv"], ["run"])
            self.assertEqual(call["env"]["TAXJSON_DEV_DIR"], str(
                self.versions / tag / ch.PINNED_MARKER))

    def test_details_lists_every_value_and_the_reports_diff(self):
        many = json.loads(json.dumps(GAINS))
        many["transactions"] = [{"symbol": f"S{i}", "gain": i + 0.5}
                                for i in range(9)]
        base = json.loads(json.dumps(many))
        for row in many["transactions"]:
            row["gain"] += 1
        self.copy("v1.0.0", files=_files(gains=base))
        self.copy("v1.1.0", files=_files(total="9.00", gains=many))
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"+{9 - cv.VALUES_SHOWN} more", r.stdout)
        self.assertNotIn("transactions[8]", r.stdout)
        self.assertNotIn("+TOTAL", r.stdout)
        r = self.compare("v1.0.0", "v1.1.0", "--details")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("transactions[8].gain", r.stdout)
        self.assertIn("--- v1.0.0/reports/acct.sum", r.stdout)
        self.assertIn("+++ v1.1.0/reports/acct.sum", r.stdout)
        self.assertIn("-TOTAL  2,697.30", r.stdout)
        self.assertIn("+TOTAL  9.00", r.stdout)
        self.assertNotIn("More:", r.stdout)

    def test_a_long_diff_is_cut_and_says_so(self):
        long_a = "".join(f"row {i} a\n" for i in range(400))
        long_b = "".join(f"row {i} b\n" for i in range(400))
        self.copy("v1.0.0", files=_files(**{"reports/long.rpt": long_a}))
        self.copy("v1.1.0", files=_files(**{"reports/long.rpt": long_b}))
        r = self.compare("v1.0.0", "v1.1.0", "--details")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertRegex(r.stdout, rf"the diff of reports/long\.rpt is cut "
                                   rf"at {cv.DIFF_LINES} lines: \d+ more")
        self.assertIn("-row 0 a", r.stdout)
        self.assertNotIn("+row 399 b", r.stdout)

    def test_equal_runs_are_one_line_and_exit_0(self):
        self.copy("v1.0.0")
        self.copy("v1.1.0")
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # (a stub copy is no git checkout: said, one line each)
        self.assertEqual(r.stdout.splitlines(), [
            "No differences: v1.0.0 and v1.1.0 wrote the same 3 files.",
            "Compared:      what `tjs run` wrote, offline, on a copy of this "
            "project: 1 in reports/, 2 in work/, 0 in exports/",
            "Left out:      1 cache, 1 fingerprint, 1 message, 2 records, "
            "1 stamp (no result: tjs compare-versions -h)",
            "Not compared:  what a command computes when it runs (tjs sum, "
            "tjs gains-cra, tjs t1135, tjs estimate, tjs form-export)",
            "! v1.0.0 was not checked against its tag (git could not read "
            "its checkout) — tjs versions",
            "! v1.1.0 was not checked against its tag (git could not read "
            "its checkout) — tjs versions"])
        self.assertEqual(self.left(), [])

    def test_what_only_dates_a_file_or_names_the_build_is_no_difference(self):
        later = json.loads(json.dumps(GAINS))
        later["generated_at"] = "2026-06-30T12:00:00"
        later["taxjson"] = {"version": "1.1.0", "commit": "abc"}
        self.copy("v1.0.0")
        self.copy("v1.1.0", files=_files(when="2026-06-30", gains=later))
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("No differences", r.stdout)
        self.assertEqual(sorted(cv.VOLATILE_KEYS), ["generated_at", "taxjson"])

    def test_a_volatile_word_deeper_is_the_users_data(self):
        """Review P3-12: `taxjson` as an account's name must not hide
        its figures."""
        a = dict(GAINS, by_account={"taxjson": {"realized": 1.0},
                                    "generated_at": {"realized": 5.0}})
        b = dict(GAINS, by_account={"taxjson": {"realized": 999.0},
                                    "generated_at": {"realized": 6.0}})
        self.copy("v1.0.0", files=_files(gains=a))
        self.copy("v1.1.0", files=_files(gains=b))
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"by_account\.taxjson\.realized\s+1\.0"
                                   r"\s+999\.0\s+\+998\.0")
        self.assertIn("by_account.generated_at.realized", r.stdout)

    def test_a_file_only_one_version_wrote(self):
        self.copy("v1.0.0", files=_files(**{"reports/old.rpt": "x\n"}))
        self.copy("v1.1.0", files=_files(**{"reports/new.rpt": "x\n",
                                            "work/b_report.json": {"a": 1}}))
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Only v1.0.0:  reports/old.rpt", r.stdout)
        self.assertIn("Only v1.1.0:  reports/new.rpt, work/b_report.json",
                      r.stdout)
        self.assertIn("Identical:    3 files", r.stdout)
        self.assertIn("Differ:       3 of 6 files (3 written by one version "
                      "only)", r.stdout)
        self.assertEqual(r.stdout.splitlines()[0], "VERSIONS COMPARED — "
                         "v1.0.0 and v1.1.0: 3 of 6 files differ")

    def test_the_json_document(self):
        moved = json.loads(json.dumps(GAINS))
        moved["summary"]["realized"] = 2697.31
        moved["transactions"].append({"symbol": "CCC", "gain": 0.01})
        self.copy("v1.0.0", files=_files(**{"reports/old.rpt": "x\n"}))
        self.copy("v1.1.0", files=_files(total="2,697.31", gains=moved))
        r = self.compare("v1.0.0", "v1.1.0", "--json")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        doc = json.loads(r.stdout)
        self.assertEqual(doc["schema_version"], SCHEMAS["compare-versions"])
        self.assertEqual(sorted(doc), [
            "a", "areas", "b", "compared", "counts", "different", "failed",
            "files", "inputs", "kept", "left_out", "messages", "not_run",
            "same_version", "schema_version"])
        self.assertEqual(doc["messages"], {"only_a": [], "only_b": [],
                                           "same": 0})
        self.assertEqual(doc["inputs"], {"differ": [], "same": []})
        self.assertEqual(doc["a"]["home_written"], [])
        self.assertEqual(doc["areas"], {"reports": 2, "work": 2,
                                        "exports": 0})
        self.assertEqual(doc["left_out"], {
            "caches": 1, "fingerprints": 1, "messages": 1, "records": 2,
            "stamps": 1})
        self.assertIs(doc["same_version"], False)
        self.assertEqual(doc["a"]["errors"], [])
        self.assertEqual(
            {k: doc["a"][k] for k in ("name", "version", "kind", "checked")},
            {"name": "v1.0.0", "version": "1.0.0", "kind": "copy",
             "checked": False})
        self.assertEqual(doc["a"]["path"],
                         str(self.versions / "v1.0.0" / "bin" / "tjs"))
        self.assertEqual(doc["b"]["version"], "1.1.0")
        self.assertIs(doc["compared"], True)
        self.assertIs(doc["different"], True)
        self.assertIsNone(doc["failed"])
        self.assertIsNone(doc["kept"])
        self.assertEqual(doc["counts"], {"identical": 0, "differ": 3,
                                         "only-a": 1, "only-b": 0})
        by = {f["file"]: f for f in doc["files"]}
        self.assertEqual(list(by), ["reports/acct.sum", "reports/old.rpt",
                                    "work/acct_gains.json",
                                    "work/acct_ib.json"])
        self.assertEqual(by["reports/old.rpt"], {"file": "reports/old.rpt",
                                                 "status": "only-a"})
        text = by["reports/acct.sum"]
        self.assertEqual((text["status"], text["kind"], text["lines"]),
                         ("differ", "text", {"a": 1, "b": 1}))
        self.assertIn("-TOTAL  2,697.30\n+TOTAL  2,697.31\n", text["diff"])
        self.assertEqual(by["work/acct_gains.json"]["values"], [
            {"path": ["summary", "realized"], "a": 2697.3, "b": 2697.31,
             "delta": "0.01"},
            {"path": ["transactions", 2],
             "b": {"symbol": "CCC", "gain": 0.01}}])

    def test_the_sides_run_alike_in_a_private_copy(self):
        """Same folder, same private HOME, an environment of the
        command's making; work/ and reports/ not copied but for what no
        run can make again; the inputs made again between the runs."""
        self.copy("v1.0.0", touch_inputs=True)
        self.copy("v1.1.0")
        r = self.compare("v1.0.0", "v1.1.0", TAXJSON_VERSION="",
                         TAXJSON_SHIM_FROM="", TAXJSON_DEV_DIR="",
                         TAXJSON_LOCAL_TZ="America/Toronto",
                         PYTHONPATH="/nowhere")
        # (1: v1.0.0's run wrote an input file, v1.1.0's did not)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        (a,), (b,) = self.calls("v1.0.0"), self.calls("v1.1.0")
        self.assertEqual(a["cwd"], b["cwd"])
        self.assertTrue(a["cwd"].startswith(str(self.tmp) + os.sep), a["cwd"])
        self.assertEqual(Path(a["cwd"]).name, "2024")
        self.assertEqual(a["beside"], b["beside"])
        self.assertIn("inputs", a["beside"])
        self.assertEqual(a["project"], b["project"])
        self.assertEqual(a["project"], ["taxjson.toml", "ticker.map",
                                        "work/.close_cache.json"])
        for call, tag in ((a, "v1.0.0"), (b, "v1.1.0")):
            env = call["env"]
            self.assertEqual(env["HOME"], a["env"]["HOME"])
            self.assertTrue(env["HOME"].startswith(str(self.tmp) + os.sep))
            self.assertEqual(env["TAXJSON_OFFLINE"], "1")
            self.assertEqual(env["TAXJSON_WIDTH"], "0")
            self.assertEqual(env["TAXJSON_LOCAL_TZ"], "America/Toronto")
            self.assertEqual(env["TAXJSON_USE"], tag)
            self.assertEqual(env["PATH"].split(":")[0],
                             str(self.versions / tag / "bin"))
            for gone in ("TAXJSON_VERSION", "TAXJSON_SHIM_FROM",
                         "PYTHONPATH", "TAXJSON_LAYOUTS", "SHELL"):
                self.assertNotIn(gone, env)
            self.assertEqual(call["home"], [".currency_price_cache.json"])
        # v1.0.0 wrote ticker.map and the rate cache: v1.1.0 read them
        # as the project and the real HOME hold them
        self.assertEqual(b["ticker_map"], hashlib.sha256(
            (self.project / "ticker.map").read_bytes()).hexdigest())
        self.assertEqual(b["ticker_map"], a["ticker_map"])
        self.assertEqual(b["rates"], hashlib.sha256(
            (self.home / ".currency_price_cache.json").read_bytes()
        ).hexdigest())

    def test_keep_leaves_the_private_copy_and_says_where(self):
        self.copy("v1.0.0")
        self.copy("v1.1.0", files=_files(total="1.00"))
        r = self.compare("v1.0.0", "v1.1.0", "--keep")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        (name,) = self.left()
        kept = self.tmp / name
        self.assertIn(f"Kept: {kept} ", r.stderr)
        self.assertEqual(stat.S_IMODE(kept.stat().st_mode), 0o700)
        for side in ("a", "b"):
            self.assertTrue((kept / side / "reports" / "acct.sum").is_file())
            self.assertTrue((kept / side / "work" / "acct_gains.json").is_file())
            self.assertIn("==> Done", (kept / side / "run.out").read_text())
        self.assertIn("TOTAL  1.00",
                      (kept / "b" / "reports" / "acct.sum").read_text())
        doc = json.loads(self.compare("v1.0.0", "v1.1.0", "--keep",
                                      "--json").stdout)
        self.assertTrue(doc["kept"].startswith(str(self.tmp) + os.sep))
        self.assertTrue(Path(doc["kept"]).is_dir())


class TestARunThatFails(_Box):
    def test_the_first_fails(self):
        self.copy("v1.0.0", exit=2, files={}, stderr=[
            "Info: reading", "Error: no rate for USD on 2024-03-01 offline"])
        self.copy("v1.1.0")
        before = _tree_state(self.top)
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertIn("tjs compare-versions: error: v1.0.0: `tjs run` failed "
                      "(exit 2) on the copy: nothing was compared", r.stderr)
        self.assertIn("Error: no rate for USD on 2024-03-01 offline", r.stderr)
        self.assertIn("v1.1.0 was not run.", r.stderr)
        self.assertNotIn("No differences", r.stdout + r.stderr)
        self.assertEqual(self.calls("v1.1.0"), [])
        self.assertEqual(self.left(), [])
        self.assertEqual(_tree_state(self.top), before)

    def test_the_second_fails_and_the_first_is_not_shown(self):
        self.copy("v1.0.0")
        self.copy("v1.1.0", exit=1, stderr=["tjs run: error: bad input"])
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertIn("v1.1.0: `tjs run` failed (exit 1)", r.stderr)
        self.assertIn("tjs run: error: bad input", r.stderr)
        self.assertIn("v1.0.0 ran; its result alone is no comparison",
                      r.stderr)
        self.assertEqual(self.left(), [])

    def test_a_run_that_wrote_no_report_is_a_failure(self):
        self.copy("v1.0.0", files={})
        self.copy("v1.1.0", files={})
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("ended with exit 0 and wrote no report", r.stderr)
        self.assertNotIn("No differences", r.stdout + r.stderr)

    def test_the_json_document_of_a_failure(self):
        self.copy("v1.0.0")
        self.copy("v1.1.0", exit=2, stderr=["Error: cannot read x.csv"])
        r = self.compare("v1.0.0", "v1.1.0", "--json")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        doc = json.loads(r.stdout)
        self.assertIs(doc["compared"], False)
        self.assertIsNone(doc["different"])
        self.assertEqual(doc["files"], [])
        self.assertIsNone(doc["counts"])
        self.assertIsNone(doc["areas"])
        self.assertIsNone(doc["left_out"])
        self.assertIsNone(doc["messages"])
        self.assertIsNone(doc["inputs"])
        self.assertNotIn("_ran", doc)
        self.assertEqual(doc["failed"], {
            "side": "b", "name": "v1.1.0", "exit": 2,
            "why": "`tjs run` failed (exit 2)",
            "errors": ["Error: cannot read x.csv"]})
        self.assertIsNone(doc["not_run"])
        self.assertIn("nothing was compared", r.stderr)

    def test_stopped_by_a_signal_the_copy_is_removed(self):
        for sig, code in ((signal.SIGINT, 130), (signal.SIGTERM, -15)):
            with self.subTest(signal=sig):
                shutil.rmtree(self.versions, ignore_errors=True)
                folder = self.copy("v1.0.0", sleep=120)
                self.copy("v1.1.0")
                p = subprocess.Popen(
                    [str(self.tjs), "-C", str(self.project), cv.COMMAND,
                     "v1.0.0", "v1.1.0"], env=self.env(), cwd=self.d,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True)
                try:
                    end = time.monotonic() + 120
                    while not _written(folder / "started"):
                        self.assertIsNone(p.poll(), p.stderr.read()
                                          if p.poll() is not None else "")
                        self.assertLess(time.monotonic(), end)
                        time.sleep(0.05)
                    (name,) = self.left()
                    self.assertTrue((self.tmp / name / "run" / "2024"
                                     / "taxjson.toml").is_file())
                    run_pid = int((folder / "started").read_text())
                    p.send_signal(sig)
                    out, err = p.communicate(timeout=120)
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.communicate()
                self.assertEqual(p.returncode, code, out + err)
                self.assertEqual(self.left(), [])
                self.assertNotIn("No differences", out + err)
                end = time.monotonic() + 30
                while True:         # the run was stopped with the command
                    try:
                        os.kill(run_pid, 0)
                    except ProcessLookupError:
                        break
                    self.assertLess(time.monotonic(), end)
                    time.sleep(0.05)
                self.assertEqual(self.calls("v1.1.0"), [])


class TestEverythingARunWroteIsCompared(_Box):
    def test_a_cash_sidecar_that_differs_is_a_difference(self):
        """Review P1-1: work/*.cash was in no list of results, and two
        runs that differed only there were "No differences"."""
        def cash(balance):
            return {"files": [{"name": "x.csv", "events": [
                {"kind": "CASHBAL", "balance": balance}]}]}
        self.copy("v1.0.0", files=_files(**{"work/acct_ib.cash": cash(628.74)}))
        self.copy("v1.1.0", files=_files(**{"work/acct_ib.cash": cash(999.99)}))
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"work/acct_ib\.cash\s+1 value")
        self.assertRegex(r.stdout, r"files\[0\]\.events\[0\]\.balance\s+"
                                   r"628\.74\s+999\.99\s+\+371\.25")
        self.assertIn("1 of 4 files differ", r.stdout)

    def test_the_exports_are_compared_under_their_own_heading(self):
        """Review P2-4: what a run writes into exports_dir; the stale
        exports of the project are not taken for a run's."""
        (self.top / "exports").mkdir(exist_ok=True)
        (self.top / "exports" / "stale.toml").write_text("old = 1\n")
        self.copy("v1.0.0", files=_files(
            **{"../exports/acct_holdings.toml": "qty = 5\n",
               "../exports/.taxjson-exports.json": {"year": 2024}}))
        self.copy("v1.1.0", files=_files(
            **{"../exports/acct_holdings.toml": "qty = 6\n",
               "../exports/.taxjson-exports.json": {"year": 2025}}))
        before = _tree_state(self.top)
        r = self.compare("v1.0.0", "v1.1.0", "--keep", "--json")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(_tree_state(self.top), before)
        doc = json.loads(r.stdout)
        self.assertEqual(doc["areas"], {"reports": 1, "work": 2,
                                        "exports": 1})
        self.assertEqual(doc["left_out"]["hidden"], 1)
        (differ,) = [f for f in doc["files"] if f["status"] == "differ"]
        self.assertEqual((differ["file"], differ["lines"]),
                         ("exports/acct_holdings.toml", {"a": 1, "b": 1}))
        self.assertNotIn("exports/stale.toml",
                         [f["file"] for f in doc["files"]])
        kept = Path(doc["kept"])
        self.assertEqual((kept / "a" / "exports" / "acct_holdings.toml")
                         .read_text(), "qty = 5\n")
        self.assertEqual((kept / "b" / "exports" / "acct_holdings.toml")
                         .read_text(), "qty = 6\n")
        shutil.rmtree(kept)
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertIn("\nEXPORTS\nFILE ", r.stdout)
        self.assertRegex(r.stdout, r"exports/acct_holdings\.toml\s+"
                                   r"1 line\(s\) out, 1 in")
        self.assertNotIn("\nREPORTS\n", r.stdout)

    def test_a_run_that_printed_errors_and_ended_with_exit_0(self):
        """Review P2-8, and round 2 P3-a: the errors whole, the hint a
        command. Both runs print the same lines here: no difference."""
        long = "Error: rate missing for USD on " + "2024-03-01, " * 12
        errs = ["Info: fine", long, "Error: account margin failed"]
        self.copy("v1.0.0", stderr=errs)
        self.copy("v1.2.0", stderr=errs)
        r = self.compare("v1.0.0", "v1.2.0", TAXJSON_WIDTH="100")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.splitlines()
        self.assertLessEqual(max(map(len, lines)), 100, r.stdout)
        self.assertEqual(" ".join(lines[:2]), "No differences: v1.0.0 and "
                         "v1.2.0 wrote the same 3 files (v1.0.0 and v1.2.0: "
                         "the run reported errors).")
        self.assertIn("! v1.2.0's run ended with exit 0 after 2 error "
                      "line(s) — tjs compare-versions v1.0.0 v1.2.0 --keep",
                      lines)
        flat = " ".join(" ".join(lines).split())
        self.assertIn(f"Errors (v1.2.0): {long.strip()} (+1 more: --details)",
                      flat)
        self.assertNotIn("account margin failed", flat)
        r = self.compare("v1.0.0", "v1.2.0", "--details", TAXJSON_WIDTH="100")
        self.assertIn("Error: account margin failed", r.stdout)
        doc = json.loads(self.compare("v1.0.0", "v1.2.0", "--json").stdout)
        self.assertEqual(doc["b"]["errors"], [long.rstrip(),
                                              "Error: account margin failed"])
        self.assertIs(doc["different"], False)

    def test_a_warning_or_finding_only_one_run_reports_is_a_difference(self):
        """Round 2 P2-1: the same reports and books; one run also writes
        a finding into a .state file later commands read, and prints two
        warnings. That was "No differences"."""
        finding = {"format": "xlist_loss_radar/1", "findings": [
            {"symbol": "AAA", "loss": 12.5}]}
        none = {"format": "xlist_loss_radar/1", "findings": []}
        both = ["Warning: 1 sale at an unknown cost"]
        self.copy("v1.5.0", stderr=both, files=_files(
            **{"work/xlist_loss_radar.state": none,
               "work/acct_symbol_codes.state": {"unresolved": {}}}))
        self.copy("v1.6.0", files=_files(
            **{"work/xlist_loss_radar.state": finding,
               "work/acct_symbol_codes.state": {"unresolved": {}}}),
            stderr=[both[0],
                    "Warning: possible superficial loss across listings: "
                    "AAA", "tjs run: warning: 2 losses look alike"])
        r = self.compare("v1.5.0", "v1.6.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        out = r.stdout
        self.assertEqual(out.splitlines()[0], "VERSIONS COMPARED — v1.5.0 and "
                         "v1.6.0: 1 of 5 files differ (the runs' warnings "
                         "differ)")
        self.assertRegex(out, r"work/xlist_loss_radar\.state\s+1 value")
        self.assertIn("\nMESSAGES ONLY ONE RUN PRINTED\n"
                      "v1.6.0: Warning: possible superficial loss across "
                      "listings: AAA\n"
                      "v1.6.0: tjs run: warning: 2 losses look alike\n", out)
        self.assertNotIn("unknown cost", out)      # both said it
        doc = json.loads(self.compare("v1.5.0", "v1.6.0", "--json").stdout)
        self.assertEqual(doc["messages"], {
            "only_a": [], "same": 1, "only_b": [
                "Warning: possible superficial loss across listings: AAA",
                "tjs run: warning: 2 losses look alike"]})
        # the warnings alone are a difference
        self.copy("v1.7.0", stderr=["Warning: only here"], files=_files(
            **{"work/xlist_loss_radar.state": none,
               "work/acct_symbol_codes.state": {"unresolved": {}}}))
        r = self.compare("v1.5.0", "v1.7.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "VERSIONS COMPARED — "
                         "v1.5.0 and v1.7.0: 0 of 5 files differ (the runs' "
                         "warnings differ)")
        self.assertIn("v1.5.0: Warning: 1 sale at an unknown cost", r.stdout)
        self.assertIn("v1.7.0: Warning: only here", r.stdout)

    def test_a_message_is_compared_whole_and_its_data_is_not_masked(self):
        """Review 3 P2-2: the same headlines; the changed figure is in a
        line under one, in an indented stage warning, in a trade's own
        timestamp, in a count of seconds."""
        def said(denied, when, basis, seconds):
            return ["==> Computing", "Warning: 2 losses denied across listings",
                    f"  SHOP.TO {denied} denied on 2024-03-01", "",
                    f"Warning: Kraken trade at {when} has no fee currency",
                    f"  warning: ATTENTION: short: SAMPG.US: IB Basis {basis} "
                    f"USD", "Info: not a warning",
                    f"Warning: bought back within {seconds} seconds: 10 units",
                    "==> Done"]
        self.copy("v4.0.0", stderr=said("412.50", "2024-03-05 14:22:11",
                                        "301.00", 30))
        self.copy("v4.1.0", stderr=said("999.99", "2024-09-09 01:02:03",
                                        "777.00", 3))
        self.copy("v4.2.0", stderr=said("412.50", "2024-03-05 14:22:11",
                                        "301.00", 30))
        r = self.compare("v4.0.0", "v4.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.loads(self.compare("v4.0.0", "v4.1.0", "--json").stdout)
        self.assertIs(doc["different"], True)
        self.assertEqual(doc["messages"]["same"], 0)
        self.assertEqual(doc["messages"]["only_a"], [
            "Warning: 2 losses denied across listings\n"
            "  SHOP.TO 412.50 denied on 2024-03-01",
            "Warning: Kraken trade at 2024-03-05 14:22:11 has no fee currency",
            "  warning: ATTENTION: short: SAMPG.US: IB Basis 301.00 USD",
            "Warning: bought back within 30 seconds: 10 units"])
        self.assertEqual(len(doc["messages"]["only_b"]), 4)
        r = self.compare("v4.0.0", "v4.1.0", "--details")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        for text in ("SHOP.TO 999.99 denied", "2024-09-09 01:02:03",
                     "IB Basis 777.00", "within 3 seconds"):
            self.assertIn(text, r.stdout)
        self.assertNotIn("not a warning", r.stdout)
        self.assertEqual(cv.MESSAGE_MASKS, ())

    def test_an_input_file_a_run_writes_is_said(self):
        """Round 2 P2-2: a run that rewrites ticker.map, adds a .tt and a
        holdings file, and rewrites the rate cache of its HOME."""
        self.copy("v2.0.0")
        self.copy("v2.1.0", touch_inputs=True, files=_files(
            **{"elections.tt": "OPENING\n", "../holdings/acct.toml": "x=1\n"}))
        before = _tree_state(self.top)
        r = self.compare("v2.0.0", "v2.1.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(_tree_state(self.top), before)
        out = r.stdout
        self.assertEqual(out.splitlines()[0], "VERSIONS COMPARED — v2.0.0 and "
                         "v2.1.0: 0 of 3 files differ (the runs wrote "
                         "different input files)")
        self.assertIn("\nINPUT FILES A RUN WROTE\n", out)
        self.assertRegex(out, r"2024/elections\.tt\s+-\s+added")
        self.assertRegex(out, r"2024/ticker\.map\s+-\s+changed")
        self.assertRegex(out, r"holdings/acct\.toml\s+-\s+added")
        self.assertIn("! v2.1.0's run wrote .currency_price_cache.json in its "
                      "private HOME; yours is untouched", out)
        doc = json.loads(self.compare("v2.0.0", "v2.1.0", "--json").stdout)
        self.assertEqual(doc["inputs"], {"same": [], "differ": [
            {"file": "2024/elections.tt", "a": None, "b": "added",
             "contents_differ": False},
            {"file": "2024/ticker.map", "a": None, "b": "changed",
             "contents_differ": False},
            {"file": "holdings/acct.toml", "a": None, "b": "added",
             "contents_differ": False}]})
        self.assertEqual((doc["a"]["home_written"], doc["b"]["home_written"]),
                         ([], [".currency_price_cache.json"]))
        # both write the same: a note, no difference
        self.copy("v2.2.0", touch_inputs=True, files=_files(
            **{"elections.tt": "OPENING\n", "../holdings/acct.toml": "x=1\n"}))
        r = self.compare("v2.1.0", "v2.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("! Both runs wrote 3 of the copy's input files alike "
                      "(2024/elections.tt +2 more); yours are untouched — "
                      "tjs compare-versions v2.1.0 v2.2.0 --details", r.stdout)
        self.assertLessEqual(max(map(len, self.compare(
            "v2.1.0", "v2.2.0", TAXJSON_WIDTH="100").stdout.splitlines())),
            100)                                            # (review 3 P3-e)
        r = self.compare("v2.1.0", "v2.2.0", "--details")
        self.assertRegex(r.stdout, r"2024/ticker\.map\s+changed\s+changed"
                                   r"\s+alike")
        # the same file written differently is a difference
        self.copy("v2.3.0", touch_inputs=True, files=_files(
            **{"elections.tt": "OTHER\n", "../holdings/acct.toml": "x=1\n"}))
        # the same file added by both with other content: said so, in
        # the text, with --details and in --json (review 3 P3-b)
        for more in ((), ("--details",)):
            r = self.compare("v2.1.0", "v2.3.0", *more)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertRegex(r.stdout, r"2024/elections\.tt\s+added\s+added"
                                       r"\s+the two differ")
        doc = json.loads(self.compare("v2.1.0", "v2.3.0", "--json").stdout)
        self.assertEqual(doc["inputs"]["differ"], [
            {"file": "2024/elections.tt", "a": "added", "b": "added",
             "contents_differ": True}])

    def test_a_mode_a_run_changes_and_an_empty_folder_it_makes(self):
        """Review 3 P3-a."""
        self.copy("v5.1.0")
        self.copy("v5.2.0", chmod={"taxjson.toml": "666"},
                  mkdir=["../inputs/newdir"])
        r = self.compare("v5.1.0", "v5.2.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"2024/taxjson\.toml\s+-\s+mode changed")
        self.assertRegex(r.stdout, r"inputs/newdir/\s+-\s+added")
        self.assertEqual(stat.S_IMODE((self.project / "taxjson.toml")
                                      .stat().st_mode) & 0o022, 0)

    def test_two_installs_of_one_version_are_said_to_be(self):
        """Review P3-17."""
        default = self.d / "def"
        (default / "venv" / "bin").mkdir(parents=True)
        (default / "spec.json").write_text(json.dumps(
            {"version": "1.0.0", "files": _files()}))
        exe = default / "venv" / "bin" / "tjs"
        exe.write_text(_STUB.format(py=sys.executable))
        exe.chmod(0o755)
        self.copy("v1.0.0")
        path = f"{default / 'venv' / 'bin'}:{SYSTEM_PATH}"
        r = self.compare("default", "v1.0.0", PATH=path)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("No differences: default (taxjson 1.0.0) and v1.0.0 "
                      "wrote the same 3 files.", r.stdout)
        self.assertIn("! default and v1.0.0 are both taxjson 1.0.0: two "
                      "installs of one version — tjs versions", r.stdout)
        doc = json.loads(self.compare("default", "v1.0.0", "--json",
                                      PATH=path).stdout)
        self.assertIs(doc["same_version"], True)
        self.assertEqual((doc["a"]["kind"], doc["a"]["version"]),
                         ("other", "1.0.0"))

    def test_every_line_fits_100_columns(self):
        """Review P3-9, through the command."""
        self.copy("v1.0.0")
        self.copy("v1.1.0", files=_files(total="3.00"))
        self.copy("v1.2.0")
        for other in ("v1.1.0", "v1.2.0"):
            r = self.compare("v1.0.0", other, TAXJSON_WIDTH="100")
            self.assertLessEqual(max(map(len, r.stdout.splitlines())), 100,
                                 r.stdout)
            self.assertEqual(_out.lint(r.stdout, 100), [])


class TestTheCommandIsKilled(_Box):
    def test_sigkill_stops_the_run_and_the_next_run_removes_the_copy(self):
        """Review P1-2: nothing can speak at SIGKILL. The run stops with
        its parent, and the next compare-versions names and removes the
        folder (it holds a copy of real data)."""
        folder = self.copy("v1.0.0", sleep=300)
        self.copy("v1.1.0")
        p, run_pid = self.started("v1.0.0", "v1.1.0")
        (name,) = self.left()
        left = self.tmp / name
        p.kill()
        p.communicate()
        self.assertEqual(p.returncode, -signal.SIGKILL)
        self.gone(run_pid)
        self.assertTrue((left / "run" / "2024" / "taxjson.toml").is_file())
        marker = json.loads((left / cv.MARKER).read_text())
        self.assertEqual(marker["project"], str(self.project))
        self.assertIs(marker["kept"], False)
        # not touched: a folder without the marker, one whose command
        # still runs, a link of that name, a kept one
        plain = self.tmp / (cv.PREFIX + "plain")
        plain.mkdir()
        (plain / "mine.txt").write_text("x")
        live = self.tmp / (cv.PREFIX + "live")
        live.mkdir()
        (live / cv.MARKER).write_text(json.dumps(
            {"owner": vs.proc_id(os.getpid()), "project": "/p",
             "kept": False}))
        elsewhere = self.d / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / cv.MARKER).write_text(json.dumps(
            {"owner": "1 gone", "project": "/p", "kept": False}))
        (self.tmp / (cv.PREFIX + "link")).symlink_to(elsewhere)
        (folder / "spec.json").write_text(json.dumps(
            {"version": "1.0.0", "files": _files()}))
        before = _tree_state(self.top)
        r = self.compare("v1.0.0", "v1.1.0", "--keep")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"! Removed the copy a stopped compare-versions left "
                      f"(of {self.project}): {left}", r.stderr)
        self.assertFalse(left.exists())
        self.assertTrue((plain / "mine.txt").is_file())
        self.assertTrue((live / cv.MARKER).is_file())
        self.assertTrue((elsewhere / cv.MARKER).is_file())
        self.assertEqual(_tree_state(self.top), before)
        (kept,) = [n for n in self.left() if n not in (
            plain.name, live.name, cv.PREFIX + "link")]
        self.assertIs(json.loads((self.tmp / kept / cv.MARKER).read_text())
                      ["kept"], True)
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"! Kept by --keep, still there: rm -r "
                      f"{self.tmp / kept}\n", r.stderr)
        self.assertEqual(r.stderr.count(str(self.tmp / kept)), 1)
        self.assertTrue((self.tmp / kept / "a" / "reports").is_dir())
        self.assertNotIn("Removed", r.stderr)

    def test_without_a_working_ps_no_live_copy_is_removed(self):
        """Round 2 P2-3: `ps` missing or failing. The owner of a folder
        cannot be told: it is named and left, never removed; a command
        that cannot say who it is says so and works."""
        nops = self.d / "nops"
        nops.mkdir()
        (nops / "ps").write_text("#!/bin/sh\nexit 1\n")
        (nops / "ps").chmod(0o755)
        path = f"{nops}:{self.bin}:{SYSTEM_PATH}"
        self.copy("v1.0.0", sleep=6)
        self.copy("v1.1.0")
        self.copy("v1.2.0")
        self.copy("v1.3.0")
        first = subprocess.Popen(
            [str(self.tjs), "-C", str(self.project), cv.COMMAND, "v1.0.0",
             "v1.1.0"], env=self.env(PATH=path), cwd=self.d,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: first.poll() is None and first.kill())
        mark = self.versions / "v1.0.0" / "started"
        end = time.monotonic() + 120
        while not _written(mark):
            self.assertIsNone(first.poll())
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)
        (name,) = self.left()
        live = self.tmp / name
        self.assertIsNone(json.loads((live / cv.MARKER).read_text())["owner"])
        second = self.compare("v1.2.0", "v1.3.0", PATH=path)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertTrue((live / "run" / "2024" / "taxjson.toml").is_file())
        self.assertNotIn("Removed", second.stderr)
        self.assertIn(f"whose command may still run (`ps` does not say) was "
                      f"left. If none runs: rm -r {live}", second.stderr)
        self.assertIn("`ps` does not say which process this is: if this "
                      "command is killed, remove its folder yourself: rm -r "
                      f"{self.tmp}", second.stderr)
        out, err = first.communicate(timeout=120)
        self.assertEqual(first.returncode, 0, out + err)
        self.assertIn("No differences", out)
        self.assertEqual(self.left(), [])

    def test_a_dead_owner_is_known_without_ps(self):
        """No process has the pid: gone, whatever `ps` says; a pid that
        lives and a marker without an identity: unknown."""
        p = subprocess.Popen(["/bin/true"])
        p.wait()
        self.assertEqual(cv.owner_state({"owner": f"{p.pid} long ago"}),
                         "gone")
        self.assertEqual(cv.owner_state({"owner": None, "pid": p.pid}),
                         "gone")
        me = os.getpid()
        self.assertEqual(cv.owner_state({"owner": vs.proc_id(me)}), "alive")
        self.assertEqual(cv.owner_state({"owner": f"{me} another start"}),
                         "gone")
        self.assertEqual(cv.owner_state({"owner": None, "pid": me}),
                         "unknown")
        self.assertEqual(cv.owner_state({"owner": None}), "unknown")
        self.assertEqual(cv.owner_state({"owner": "words"}), "unknown")
        with unittest.mock.patch.object(vs, "proc_id", lambda _pid: None):
            self.assertEqual(cv.owner_state({"owner": f"{me} a start"}),
                             "unknown")

    def test_no_verdict_over_nothing(self):
        with self.assertRaises(cv.CompareVersionsError) as e:
            cv.refuse_nothing([], Path("/tmp/x"))
        self.assertIn("nothing to compare", e.exception.text)
        cv.refuse_nothing([{"file": "reports/a.sum"}], Path("/tmp/x"))

    def test_many_kept_folders_are_one_line(self):
        self.copy("v1.0.0")
        self.copy("v1.1.0")
        for n in range(cv.KEPT_NAMED + 1):
            d = self.tmp / f"{cv.PREFIX}kept{n}"
            d.mkdir()
            (d / cv.MARKER).write_text(json.dumps(
                {"owner": "1 gone", "project": "/p", "kept": True}))
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"! {cv.KEPT_NAMED + 1} copies kept by --keep are "
                      f"still in {self.tmp} ({cv.PREFIX}*): remove the ones "
                      f"you are done with (rm -r)", r.stderr)
        self.assertEqual(r.stderr.count("kept by --keep"), 1)
        self.assertEqual(len(self.left()), cv.KEPT_NAMED + 1)

    def test_the_watcher_kills_the_group_when_its_pipe_closes(self):
        """The guard that does not need Linux: a `sh` holding a pipe."""
        for told, alive in ((True, True), (False, False)):
            with self.subTest(told=told):
                run = subprocess.Popen(["/bin/sleep", "300"],
                                       start_new_session=True)
                self.addCleanup(lambda r=run: r.poll() is None and r.kill())
                w = cv._watch(run.pid)
                self.assertIsNotNone(w)
                if told:
                    cv._unwatch(w)
                else:
                    w.stdin.close()         # as when this process dies
                w.wait(timeout=30)
                if alive:
                    time.sleep(0.2)
                    self.assertIsNone(run.poll())
                    run.kill()
                self.assertEqual(run.wait(timeout=30), -signal.SIGKILL)

    def test_a_second_ctrl_c_and_the_run_is_still_stopped(self):
        """Review P3-11: a run that ignores SIGTERM, and a second Ctrl-C
        inside the wait for it: it is killed before the command says the
        run was stopped."""
        folder = self.copy("v1.0.0", sleep=300, ignore_term=True)
        self.copy("v1.1.0")
        p, run_pid = self.started("v1.0.0", "v1.1.0")
        p.send_signal(signal.SIGINT)
        # The second Ctrl-C once the command waits for the run: the run has
        # had the SIGTERM the first one sends (its `termed` mark), not after
        # a fixed 1.5 seconds (backlog TJ-5710). The wait is ten seconds.
        mark, end = folder / "termed", time.monotonic() + 120
        while not _written(mark):
            self.assertIsNone(p.poll(), "the command ended before it stopped the run")
            self.assertLess(time.monotonic(), end, "the run never had a SIGTERM")
            time.sleep(0.05)
        self.assertIsNone(p.poll(), "the wait for the run ended before the second Ctrl-C")
        p.send_signal(signal.SIGINT)
        out, err = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 130, out + err)
        self.assertIn("The run was stopped", err)
        with self.assertRaises(ProcessLookupError):
            os.kill(run_pid, 0)
        self.assertEqual(self.left(), [])


class TestRefusedBeforeAnythingIsCopied(_Box):
    def refused(self, *args, **env):
        before = _tree_state(self.top)
        r = self.compare(*args, **env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertEqual(self.left(), [])
        self.assertEqual(_tree_state(self.top), before)
        for tag in ("v1.0.0", "v1.1.0"):
            self.assertEqual(self.calls(tag), [])       # no `tjs run`
        return r.stderr

    def test_a_version_that_is_not_installed(self):
        self.copy("v1.0.0")
        err = self.refused("v1.0.0", "v1.1.0")
        self.assertIn("v1.1.0 is not installed", err)
        self.assertIn("tjs install v1.1.0", err)
        err = self.refused("v1.1.0", "v1.0.0")
        self.assertIn("tjs install v1.1.0", err)
        err = self.refused("latest", "v1.0.0")
        self.assertIn("'latest' is not a version", err)
        # (a checkout named here, so the one the suite runs from, which
        # has a venv on a developer's machine, is never the one found)
        dev = self.d / "nodev"
        (dev / ".git").mkdir(parents=True)
        err = self.refused("dev", "v1.0.0", TAXJSON_DEV_DIR=str(dev))
        self.assertIn("development checkout", err)

    def test_the_same_version_twice(self):
        self.copy("v1.0.0")
        for a, b in (("v1.0.0", "v1.0.0"), ("1.0.0", "v1.0.0")):
            err = self.refused(a, b)
            self.assertIn("are one install", err)
        self.assertIn("default and default are one install",
                      self.refused("default", "default"))

    def test_dev_and_default_that_are_one_install(self):
        dev = self.d / "dev"
        (dev / ".git").mkdir(parents=True)
        (dev / "venv" / "bin").mkdir(parents=True)
        shutil.copy2(self.tjs, dev / "venv" / "bin" / "tjs")
        err = self.refused("dev", "default", TAXJSON_DEV_DIR=str(dev),
                           PATH=f"{dev / 'venv' / 'bin'}:{SYSTEM_PATH}")
        self.assertIn("dev and default are one install", err)

    def test_a_copy_that_is_not_its_release(self):
        folder = self.copy("v1.0.0")
        self.copy("v1.1.0")
        (folder / "tracked.txt").write_text("as released\n")

        def git(*args):
            subprocess.run(["git", "-C", str(folder), *args], check=True,
                           capture_output=True, env=GIT_ENV)
        git("init", "-q")
        git("add", "tracked.txt")
        git("commit", "-q", "-m", "release")
        git("tag", "v1.0.0")
        self.assertEqual(vs.copy_checkout(folder, "v1.0.0"), "at-tag")
        (folder / "tracked.txt").write_text("edited\n")
        err = self.refused("v1.0.0", "v1.1.0")
        self.assertIn("v1.0.0 is not run: tracked files of its checkout "
                      "are modified", err)
        self.assertIn("tjs uninstall v1.0.0, then tjs install v1.0.0", err)
        git("commit", "-q", "-a", "-m", "moved")
        err = self.refused("v1.1.0", "v1.0.0")
        self.assertIn("its checkout is not at the tag", err)
        self.assertIn("tjs install v1.0.0", err)

    def test_a_copy_whose_launcher_is_another_version(self):
        self.copy("v1.0.0", version="1.0.1")
        self.copy("v1.1.0")
        err = self.refused("v1.0.0", "v1.1.0")
        self.assertIn("v1.0.0 is not run: its tjs --version says 1.0.1", err)
        self.assertIn("tjs uninstall v1.0.0, then tjs install v1.0.0", err)


class TestRefusedBeforeARun(_Box):
    def setUp(self):
        super().setUp()
        self.copy("v1.0.0")
        self.copy("v1.1.0")

    def refused(self, *args, **env):
        before = _tree_state(self.top)
        r = self.compare("v1.0.0", "v1.1.0", *args, **env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertEqual(_tree_state(self.top), before)
        self.assertEqual(self.calls("v1.0.0"), [])
        return r.stderr

    def test_a_link_that_leads_out_of_the_project(self):
        outside = self.d / "elsewhere"
        outside.mkdir()
        (self.top / "inputs" / "ib" / "more").symlink_to(outside)
        err = self.refused()
        self.assertIn("a link that leads out of it: inputs/ib/more", err)
        self.assertEqual(self.left(), [])

    def test_an_absolute_link_to_a_place_inside_the_project(self):
        """Review P3-15: it does not leave the project, and the message
        does not say it does."""
        (self.top / "inputs" / "ib" / "more").symlink_to(
            self.top / "holdings")
        err = self.refused()
        self.assertIn("a link written as an absolute path to a place inside "
                      "it: inputs/ib/more", err)
        self.assertNotIn("leads out", err)
        self.assertIn("Write it as a relative link", err)
        self.assertEqual(self.left(), [])

    def test_a_relative_link_inside_the_project_is_copied(self):
        (self.top / "inputs" / "ib" / "more").symlink_to("../../holdings")
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_temporary_folder_inside_what_is_copied(self):
        """Review P2-3: TMPDIR in the project (or the shared inputs/):
        the copy would be made inside the project, of itself."""
        for inside in (self.project / "tmp", self.top / "inputs" / "tmp"):
            with self.subTest(tmp=inside):
                inside.mkdir()
                err = self.refused(TMPDIR=str(inside))
                self.assertIn(f"the temporary folder {inside} is inside", err)
                self.assertIn("Set TMPDIR to a folder outside the project",
                              err)
                self.assertEqual(list(inside.iterdir()), [])

    def setting(self, line, table="[settings]"):
        toml = self.project / "taxjson.toml"
        text = toml.read_text()
        self.assertIn(f"\n{table}\n", text)
        toml.write_text(text.replace(f"\n{table}\n",
                                     f"\n{table}\n{line}\n", 1))

    def test_a_prior_year_record_beside_the_project_is_copied(self):
        """Round 2 P2-4: `../old/2023.json` is in no folder the layout
        copies; without it both versions ran another project."""
        (self.top / "old").mkdir()
        (self.top / "old" / "2023.json").write_text('{"year": 2023}')
        (self.top / "old" / "other.txt").write_text("not named")
        self.setting('prior_year_record = "../old/2023.json"')
        r = self.compare("v1.0.0", "v1.1.0", "--keep")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (kept,) = self.left()
        old = self.tmp / kept / "run" / "old"
        self.assertEqual(sorted(p.name for p in old.iterdir()), ["2023.json"])
        self.assertEqual((old / "2023.json").read_text(), '{"year": 2023}')
        for tag in ("v1.0.0", "v1.1.0"):
            self.assertIn("old", self.calls(tag)[0]["beside"])

    def test_a_prior_year_record_inside_the_project(self):
        (self.project / "filed").mkdir()
        (self.project / "filed" / "2023.json").write_text('{"year": 2023}')
        self.setting('prior_year_record = "filed/2023.json"')
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("filed/2023.json", self.calls("v1.0.0")[0]["project"])

    def test_a_named_file_the_copy_has_no_place_for(self):
        elsewhere = self.d / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "2023.json").write_text('{"year": 2023}')
        (self.home / "2023.json").write_text('{"year": 2023}')
        for line, said in (
                (f'prior_year_record = "{elsewhere}/2023.json"',
                 "[settings] prior_year_record = "),
                ('prior_year_record = "~/2023.json"', "is an absolute path"),
                ('prior_year_record = "../../elsewhere/2023.json"',
                 "outside the project and the folder holding it")):
            for keep in ((), ("--keep",)):
                with self.subTest(line=line, keep=keep):
                    saved = (self.project / "taxjson.toml").read_text()
                    self.setting(line)
                    err = self.refused(*keep)
                    self.assertIn(said, err)
                    self.assertIn("Nothing was run.", err)
                    # a refusal before any run leaves nothing, and does
                    # not say Kept (review 3 P3-d)
                    self.assertEqual(self.left(), [])
                    self.assertNotIn("Kept", err)
                    (self.project / "taxjson.toml").write_text(saved)

    def test_holdings_files_are_not_a_runs_and_are_not_refused(self):
        """Review 3 P3-c: docs/settings.md's own example names one under
        ~; `tjs run` reads the key, never the file."""
        self.setting('holdings = ["~/broker/ib_holdings.toml", '
                     '"../../elsewhere/h.toml"]', "[accounts.ib]")
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([k for k, _v in cv.named_files(self.project)], [])

    def test_a_prior_year_record_that_is_a_link_or_reached_through_one(self):
        """Review 3 P2-3: the path is read as the project reads it, and
        the target's content is what the copy holds, as a file."""
        old = self.top / "old"
        old.mkdir()
        (old / "real-2023.json").write_text('{"year": 2023}')
        (old / "2023.json").symlink_to("real-2023.json")
        (self.top / "lnk").symlink_to("old")
        cases = [("../old/2023.json", "old/2023.json"),
                 ("../lnk/2023.json", "lnk/2023.json")]
        for value, place in cases:
            with self.subTest(value=value):
                saved = (self.project / "taxjson.toml").read_text()
                self.setting(f'prior_year_record = "{value}"')
                r = self.compare("v1.0.0", "v1.1.0", "--keep")
                (self.project / "taxjson.toml").write_text(saved)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                (kept,) = self.left()
                got = self.tmp / kept / "run" / place
                self.assertFalse(got.is_symlink())
                self.assertEqual(got.read_text(), '{"year": 2023}')
                # as the run in the copy reads it
                self.assertEqual((self.tmp / kept / "run" / "2024" / value)
                                 .read_text(), '{"year": 2023}')
                shutil.rmtree(self.tmp / kept)
        # the record itself a link in the project, to a place beside it
        (self.project / "rec.json").symlink_to("../old/real-2023.json")
        self.setting('prior_year_record = "rec.json"')
        r = self.compare("v1.0.0", "v1.1.0", "--keep")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (kept,) = self.left()
        got = self.tmp / kept / "run" / "2024" / "rec.json"
        self.assertFalse(got.is_symlink())
        self.assertEqual(got.read_text(), '{"year": 2023}')

    def test_a_path_whose_letters_and_whose_file_disagree(self):
        """Review 3 P2-3 (c): `../lnk/../2023.json`, lnk a link: the
        project reads another file than the letters name."""
        victim = self.d / "victim"
        (victim / "deep").mkdir(parents=True)
        (victim / "2023.json").write_text('{"year": 2023}')
        (self.top / "lnk").symlink_to(victim / "deep")
        self.setting('prior_year_record = "../lnk/../2023.json"')
        err = self.refused()
        self.assertIn(f"names {victim / '2023.json'}, outside the project "
                      f"and the folder holding it", err)
        # inside the reach, through a link and back up: its own refusal
        (self.top / "lnk").unlink()
        (self.top / "a" / "deep").mkdir(parents=True)
        (self.top / "a" / "2023.json").write_text('{"year": 2023}')
        (self.top / "lnk").symlink_to("a/deep")
        err = self.refused()
        self.assertIn("through a link and back up (..)", err)
        self.assertIn("'../a/2023.json'", err)

    def test_an_input_that_is_a_link_to_a_file_the_copy_does_not_hold(self):
        """Review 3 P2-3: caught before the run, by the user's own
        path; a link that is broken in the project too is no refusal."""
        (self.top / "archive").mkdir()
        (self.top / "archive" / "x.csv").write_text("a,b\n")
        link = self.top / "inputs" / "questrade" / "x.csv"
        link.symlink_to("../../archive/x.csv")
        err = self.refused()
        self.assertIn(f"a link whose target is in no folder that is copied: "
                      f"{link}", err)
        self.assertIn("Put the file itself where the link is", err)
        self.assertEqual(self.left(), [])
        (self.top / "archive" / "x.csv").unlink()
        r = self.compare("v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_frozen_years_shared_folder_is_copied(self):
        """Review 3 P3-i: the lock's frozen record names the shared
        folder the frozen inputs came from; the run reads it to say what
        changed there since the year was filed."""
        shared = self.top / "shared_in"
        (shared / "ib").mkdir(parents=True)
        (shared / "ib" / "ib_demo.csv").write_text("x\n")
        (self.project / "filed").mkdir()
        (self.project / "filed" / "2024.json").write_text(json.dumps(
            {"year": 2024, "frozen": {"inputs_dir": "../shared_in",
                                      "tobase_map": "../tobase.map",
                                      "inputs": {}}}))
        self.assertEqual(cv.named_files(self.project), [
            ("filed/2024.json (frozen) inputs_dir", "../shared_in"),
            ("filed/2024.json (frozen) tobase_map", "../tobase.map")])
        r = self.compare("v1.0.0", "v1.1.0", "--keep")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (kept,) = self.left()
        self.assertEqual((self.tmp / kept / "run" / "shared_in" / "ib"
                          / "ib_demo.csv").read_text(), "x\n")
        self.assertIn("shared_in", self.calls("v1.0.0")[0]["beside"])

    def test_no_project_is_exit_2_not_the_code_of_a_difference(self):
        """Review P2-7."""
        empty = self.d / "empty"
        empty.mkdir()
        r = self.run_tjs("-C", str(empty), cv.COMMAND, "v1.0.0", "v1.1.0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("taxjson.toml", r.stderr)
        self.assertEqual(self.left(), [])
        # the dispatcher's own code for every other command
        r = self.run_tjs("-C", str(empty), "compare")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)


class TestTjsCompareNamesThisCommand(_Box):
    """Review P2-6."""

    def test_two_versions_given_to_tjs_compare(self):
        self.copy("v1.0.0")
        for a, b in (("v1.0.0", "v1.1.0"), ("3.1.0", "dev"),
                     ("default", "v1.0.0")):
            r = self.run_tjs("-C", str(self.project), "compare", a, b)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn(f"tjs compare-versions {a} {b}", r.stderr)
        r = self.run_tjs("-C", str(self.project), "compare", "prev", "x")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("unrecognized arguments: x", r.stderr)
        self.assertNotIn("compare-versions", r.stderr)

    def test_one_name_that_is_an_installed_version_and_no_snapshot(self):
        self.copy("v1.0.0")
        r = self.run_tjs("-C", str(self.project), "compare", "v1.0.0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("tjs compare-versions v1.0.0 default", r.stderr)
        # not installed: `tjs compare`'s own answer, nothing added
        r = self.run_tjs("-C", str(self.project), "compare", "v1.1.0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("compare-versions", r.stderr)

    def test_a_snapshot_named_like_a_version_is_still_a_snapshot(self):
        self.copy("v1.0.0")
        r = self.run_tjs("-C", str(self.project), "compare", "--save",
                         "v1.0.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_tjs("-C", str(self.project), "compare", "v1.0.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("No difference", r.stdout)
        self.assertNotIn("compare-versions", r.stdout + r.stderr)

    def test_each_help_names_the_other(self):
        _p, sub = _build_parser()
        self.assertIn("`tjs compare-versions A B`",
                      sub.choices["compare"].description)
        self.assertIn("`tjs compare` is another command",
                      sub.choices[cv.COMMAND].description)
        closing = (REPO / "install.sh").read_text(encoding="utf-8")
        self.assertIn("tjs compare-versions $SBS default", closing)
        self.assertNotIn("on two COPIES of a project", closing)


class TestTheRealCodeOnBothSides(_Box):
    def test_dev_against_a_copy_of_the_same_tree_writes_the_same(self):
        real = _REAL.format(src=SRC, py=sys.executable, more="")
        said = subprocess.run(
            [str(self.tjs), "--version"], capture_output=True, text=True,
            env=self.env(), cwd=self.d, stdin=subprocess.DEVNULL)
        tag = "v" + said.stdout.split()[-1]
        self.copy(tag, launcher=real)
        dev = self.d / "dev"
        (dev / ".git").mkdir(parents=True)
        (dev / "venv" / "bin").mkdir(parents=True)
        (dev / "venv" / "bin" / "tjs").write_text(real)
        (dev / "venv" / "bin" / "tjs").chmod(0o755)
        before = _tree_state(self.top)
        r = subprocess.run(
            [str(self.tjs), "-C", str(self.project), cv.COMMAND, "dev", tag,
             "--json", "--keep"], capture_output=True, text=True, cwd=self.d,
            env=self.env(TAXJSON_DEV_DIR=str(dev)), stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(_tree_state(self.top), before)
        doc = json.loads(r.stdout)
        self.assertIs(doc["compared"], True)
        self.assertIs(doc["different"], False)
        self.assertEqual((doc["a"]["name"], doc["a"]["kind"]),
                         ("dev", "development checkout"))
        self.assertEqual((doc["b"]["name"], doc["b"]["version"]),
                         (tag, tag[1:]))
        names = [f["file"] for f in doc["files"]]
        self.assertEqual({f["status"] for f in doc["files"]}, {"identical"})
        # the real run's reports and books were found
        for name in ("reports/ib.sum", "reports/margin_wash.sum",
                     "reports/run_summary.json", "reports/fees.rpt",
                     "work/ib_gains.json", "work/ib_gains_wash.json",
                     "work/ib_base.json", "work/ib_report.json",
                     "work/ib_ib.cash", "work/ib_ib.json",
                     "work/ib_gains.traces", "work/to_base.csv",
                     "exports/ib_holdings.toml"):
            self.assertIn(name, names)
        self.assertEqual(sum(doc["areas"].values()), len(names))
        self.assertGreater(doc["areas"]["exports"], 5)
        for kind in ("records", "fingerprints", "stamps", "messages",
                     "locks", "hidden"):
            self.assertGreater(doc["left_out"][kind], 0, kind)
        for name in names:
            self.assertNotRegex(
                name, r"\.diag$|_project\.state$|radar_today|fingerprint"
                      r"|\.deps")
        for name in ("work/cross_listings.state", "work/similar.state",
                     "work/xlist_loss_radar.state", "work/dated_events.state",
                     "work/questrade_symbol_codes.state",
                     "work/lira_questrade_listing_suffix.state"):
            self.assertIn(name, names)
        self.assertEqual(doc["messages"]["only_a"], [])
        self.assertEqual(doc["messages"]["only_b"], [])
        self.assertGreater(doc["messages"]["same"], 0)
        self.assertEqual(doc["inputs"], {"differ": [], "same": []})
        self.assertEqual(doc["a"]["home_written"], [])
        # the stale files of the project were not taken for a run's
        self.assertNotIn("reports/stale.sum", names)
        self.assertNotIn("work/stale_gains.json", names)
        kept = Path(doc["kept"])
        self.assertEqual(stat.S_IMODE(kept.stat().st_mode), 0o700)
        # each run wrote its own log in the copy, none in the project
        self.assertEqual(sorted(p.name for p in (self.project / "logs")
                                .iterdir()), ["run.log"])
        self.assertTrue((kept / "run" / "2024" / "logs").is_dir())
        shutil.rmtree(kept)


class TestTheSameTreeAtAnotherTime(_Box):
    def test_two_runs_of_one_tree_minutes_apart_do_not_differ(self):
        """Review 3 P2-1: the real current tree on both sides, the clock
        of each run fixed (tests/_clockshift, as tests/test_golden_clock
        moves it) seventeen minutes apart: nothing compared may depend
        on the minute a run ran in. (The gains traces' `# generated`
        line did: ten files differed for two runs of one tree.)"""
        noon = int(datetime.datetime.combine(
            datetime.date.today(), datetime.time(12)).timestamp())

        def at(seconds):
            return _REAL.format(
                src=f"{SRC}:{_paths.TESTS / '_clockshift'}",
                py=sys.executable,
                more=f"TAXJSON_TEST_CLOCK_AT={noon + seconds}\n"
                     f"export TAXJSON_TEST_CLOCK_AT\n")
        said = subprocess.run(
            [str(self.tjs), "--version"], capture_output=True, text=True,
            env=self.env(), cwd=self.d, stdin=subprocess.DEVNULL)
        tag = "v" + said.stdout.split()[-1]
        self.copy(tag, launcher=at(17 * 60 + 33))
        dev = self.d / "dev"
        (dev / ".git").mkdir(parents=True)
        (dev / "venv" / "bin").mkdir(parents=True)
        (dev / "venv" / "bin" / "tjs").write_text(at(0))
        (dev / "venv" / "bin" / "tjs").chmod(0o755)
        r = subprocess.run(
            [str(self.tjs), "-C", str(self.project), cv.COMMAND, "dev", tag,
             "--json", "--keep"], capture_output=True, text=True, cwd=self.d,
            env=self.env(TAXJSON_DEV_DIR=str(dev)), stdin=subprocess.DEVNULL)
        doc = json.loads(r.stdout)
        kept = Path(doc["kept"])
        self.addCleanup(shutil.rmtree, kept, True)
        # the clocks were apart: the traces say when each was generated
        stamps = [next(ln for ln in (kept / side / "work" / "ib_gains.traces")
                       .read_text().splitlines() if "generated" in ln)
                  for side in ("a", "b")]
        self.assertRegex(stamps[0], r"# generated\s+\d{4}-\d{2}-\d{2} 12:00")
        self.assertRegex(stamps[1], r"# generated\s+\d{4}-\d{2}-\d{2} 12:17")
        differ = [(f["file"], f.get("lines") or f.get("values"))
                  for f in doc["files"] if f["status"] != "identical"]
        self.assertEqual(differ, [])
        self.assertEqual((doc["messages"]["only_a"],
                          doc["messages"]["only_b"]), ([], []))
        self.assertEqual(doc["inputs"], {"differ": [], "same": []})
        self.assertIs(doc["different"], False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertGreater(len(doc["files"]), 150)

    def test_the_traces_stamp_is_a_line_that_only_dates_the_file(self):
        from taxjson.lib.compare import normalized
        a = b"# taxjson-gains audit trace\n# generated     2026-11-30 15:20\nx\n"
        b = b"# taxjson-gains audit trace\n# generated     2026-11-30 15:22\nx\n"
        self.assertEqual(normalized(a), normalized(b))
        self.assertNotEqual(normalized(b"# generated by hand\n"),
                            normalized(b"# generated by a tool\n"))


class TestTheDiff(unittest.TestCase):
    def walk(self, a, b):
        return self.walk_bytes(json.dumps(a).encode(), json.dumps(b).encode())

    def walk_bytes(self, a, b):
        out = cv._json_values(a, b)
        return cv.json_doc({"files": [{"values": out}]})["files"][0]["values"]

    def files(self, a, b, name="reports/x.json"):
        d = Path(private_dir())
        (d / "a").write_bytes(a)
        (d / "b").write_bytes(b)
        return cv._diff_file(name, d / "a", d / "b", "A", "B")

    def test_numbers_are_compared_exactly_as_written(self):
        out = cv._json_values(b'{"x": 0.30000000000000004, "n": 1, "m": 2.50}',
                              b'{"x": 0.3, "n": 1.0, "m": 2.5}')
        self.assertEqual([r["path"] for r in out], [["x"]])
        self.assertEqual(out[0]["delta"], Decimal("-4E-17"))
        self.assertEqual(self.walk({"x": 100.00}, {"x": 100.01}),
                         [{"path": ["x"], "a": 100.0, "b": 100.01,
                           "delta": "0.01"}])
        self.assertEqual(self.walk({"x": True}, {"x": 1}),
                         [{"path": ["x"], "a": True, "b": 1}])
        self.assertEqual(self.walk({"x": None}, {"x": 0}),
                         [{"path": ["x"], "a": None, "b": 0}])
        self.assertEqual(self.walk({"x": "1.50"}, {"x": "1.5"}),
                         [{"path": ["x"], "a": "1.50", "b": "1.5"}])
        big = 12345678901234567890123
        self.assertEqual(self.walk({"x": big}, {"x": big + 1}),
                         [{"path": ["x"], "a": big, "b": big + 1,
                           "delta": "1"}])

    def test_json_carries_the_values_exactly_as_written(self):
        """Review P3-13: no float that is not the number written, no
        float delta."""
        self.assertEqual(
            self.walk_bytes(b'{"x": 1.00000000000000001}',
                            b'{"x": 1.00000000000000002}'),
            [{"path": ["x"], "a": "1.00000000000000001",
              "b": "1.00000000000000002",
              "delta": "0.00000000000000001"}])
        self.assertEqual(
            self.walk_bytes(b'{"x": 0.30000000000000004}', b'{"x": 0.3}'),
            [{"path": ["x"], "a": 0.30000000000000004, "b": 0.3,
              "delta": "-0.00000000000000004"}])

    def test_nan_is_not_the_string_nan(self):
        self.assertEqual(cv._json_values(b'{"x": NaN}', b'{"x": NaN}'), [])
        self.assertEqual(self.walk_bytes(b'{"x": NaN}', b'{"x": "NaN"}'),
                         [{"path": ["x"], "a": {"constant": "NaN"},
                           "b": "NaN"}])
        self.assertEqual(self.files(b'{"x": NaN}', b'{"x": "NaN"}')["status"],
                         "differ")

    def test_json_that_cannot_be_compared_by_value_is_compared_as_text(self):
        """Review P3-13: a key written twice, a number arithmetic cannot
        take, a document too deep, one that does not parse: never
        identical by accident, never a crash."""
        deep_a = b"[" * 5000 + b"1" + b"]" * 5000
        deep_b = b"[" * 5000 + b"2" + b"]" * 5000
        for a, b in ((b'{"a":1,"a":2}', b'{"a":3,"a":2}'),
                     (b'{"x": 1e999999999999}', b'{"x": 2e999999999999}'),
                     (deep_a, deep_b),
                     (b'{"x": 1,}', b'{"x": 2,}'),
                     (b'', b'{}')):
            with self.subTest(a=a[:30]):
                got = self.files(a, b)
                self.assertEqual((got["status"], got["kind"]),
                                 ("differ", "text"))
        # the same bytes are identical without a parse
        self.assertEqual(self.files(b'{"a":1,"a":2}', b'{"a":1,"a":2}'),
                         {"file": "reports/x.json", "status": "identical"})
        self.assertEqual(self.files(deep_a, deep_a)["status"], "identical")

    def test_a_json_document_under_another_suffix(self):
        got = self.files(b'{"bal": 628.74}', b'{"bal": 999.99}',
                         "work/acct_ib.cash")
        self.assertEqual((got["kind"], got["values"][0]["path"]),
                         ("json", ["bal"]))

    def test_a_binary_file_is_compared_by_its_bytes(self):
        """Review P3-14."""
        got = self.files(b"%PDF\x00\xff\x01 a", b"%PDF\x00\xff\x01 bb",
                         "reports/chart.pdf")
        self.assertEqual(got, {"file": "reports/chart.pdf", "status": "differ",
                               "kind": "binary", "bytes": {"a": 9, "b": 10}})
        self.assertEqual(cv._how(got), "differs (binary: 9 and 10 bytes)")
        self.assertEqual(self.files(b"\x00\xff", b"\x00\xff")["status"],
                         "identical")
        self.assertEqual(self.files(b"\xff\xfe text", b"plain")["kind"],
                         "binary")

    def test_a_row_only_one_side_has_shifts_no_other(self):
        rows = [{"s": f"S{i}", "g": i} for i in range(6)]
        fewer = rows[:2] + rows[3:]
        self.assertEqual(self.walk({"t": rows}, {"t": fewer}),
                         [{"path": ["t", 2], "a": {"s": "S2", "g": 2}}])
        self.assertEqual(self.walk({"t": fewer}, {"t": rows}),
                         [{"path": ["t", 2], "b": {"s": "S2", "g": 2}}])
        changed = json.loads(json.dumps(rows))
        changed[4]["g"] = 40
        self.assertEqual(self.walk({"t": rows}, {"t": changed}),
                         [{"path": ["t", 4, "g"], "a": 4, "b": 40,
                           "delta": "36"}])

    def test_keys_only_one_side_has_and_volatile_keys(self):
        self.assertEqual(
            self.walk({"a": 1, "generated_at": "x", "taxjson": {"v": 1}},
                      {"b": 2, "generated_at": "y", "taxjson": {"v": 2}}),
            [{"path": ["a"], "a": 1}, {"path": ["b"], "b": 2}])
        # top level only: deeper, the word is a key of the user's data
        self.assertEqual(
            self.walk({"in": {"taxjson": 1, "generated_at": 1}},
                      {"in": {"taxjson": 2, "generated_at": 1}}),
            [{"path": ["in", "taxjson"], "a": 1, "b": 2, "delta": "1"}])
        self.assertEqual(cv.path_text(["t", 3, "MSFT.US", "g"]),
                         "t[3].MSFT.US.g")

    def test_everything_a_run_wrote_is_compared_but_the_named_non_results(self):
        """Review P1-1: a result no list names (a .cash sidecar, a file a
        later release adds) is compared; what is left out is counted."""
        d = Path(private_dir())
        compared = [
            "reports/a.sum", "reports/sub/b.rpt", "exports/a_holdings.toml",
            "work/a_gains.json", "work/a_gains_wash.json", "work/a_base.json",
            "work/a_report.json", "work/.blend_gains_wash.json",
            "work/a_ib.json", "work/a_ib.cash", "work/a_ib_transfers.json",
            "work/a_gains.traces", "work/.a_gains.timeline.json",
            "work/to_base.csv", "work/in_kind.json",
            "work/crypto_sends/a/crypto_sends.tt", "work/some_new_result.bin",
            # findings later commands read, not stamps (round 2 P2-1)
            "work/similar.state", "work/xlist_loss_radar.state",
            "work/cross_listings.state", "work/dated_events.state",
            "work/a_symbol_codes.state", "work/a_ib_listing_suffix.state"]
        left = {
            "records": ["work/.deps/a_gains.json.json",
                        "work/.deps/reports/a.sum.json"],
            "snapshots": ["work/compare/prev/a.sum"],
            "fingerprints": ["work/.inputs_fingerprint.json",
                             "work/a_inputs.fingerprint"],
            "stamps": ["work/a_ib_project.state", "work/radar_today.state",
                       "work/a_ib_tt.state", "work/missing_history.state",
                       "work/a_crypto_ticker_map.state",
                       "work/filed_check.state",
                       "work/a_sources.list", "work/.to_base.start"],
            "messages": ["work/a_base.json.diag", "work/a_detect.diag"],
            "caches": ["work/.close_cache.json"],
            "locks": ["work/.run.lock"],
            "temps": ["work/a_gains.json.1a2b3c4d.part",
                      "reports/a.sum.1a2b3c4d.part"],
            "hidden": ["reports/.hidden", "exports/.taxjson-exports.json"]}
        for name in compared + [n for names in left.values() for n in names]:
            (d / name).parent.mkdir(parents=True, exist_ok=True)
            (d / name).write_text("{}")
        (d / "reports" / "link.sum").symlink_to(d / "reports" / "a.sum")
        files, out = cv.outputs(d)
        self.assertEqual(sorted(files), sorted(compared))
        self.assertEqual(out, {k: len(v) for k, v in left.items()})
        for _pattern, kind, why in cv.NOT_RESULTS:
            self.assertTrue(kind and why)

    def test_long_values_never_show_as_one_text(self):
        """Review P3-10."""
        common = "a rather long string value that goes on and on " * 2
        row = {"path": ["note"], "a": common + "ending one way",
               "b": common + "ending another way"}
        ta, tb, cut = cv._cells(row)
        self.assertTrue(cut)
        self.assertNotEqual(ta, tb)
        self.assertTrue(ta.startswith("...") and tb.startswith("..."))
        self.assertIn("one way", ta)
        self.assertIn("another", tb)
        self.assertLessEqual(len(tb), cv.CELL + 6)
        self.assertEqual(cv._cells({"path": ["n"], "a": "short", "b": "x"}),
                         ('"short"', '"x"', False))
        only = cv._cells({"path": ["n"], "b": common})
        self.assertEqual(only[0], "-")
        self.assertTrue(only[1].endswith("..."))
        doc = _doc([{"file": "work/x.json", "status": "differ",
                     "kind": "json", "values": [row]}])
        with unittest.mock.patch.dict(os.environ, {"TAXJSON_WIDTH": "0"}):
            brief = "\n".join(cv.render(doc))
            whole = "\n".join(cv.render(doc, details=True))
        self.assertNotIn(row["a"], brief)
        self.assertIn(f"  v1.0.0: {json.dumps(row['a'])}", whole)
        self.assertIn(f"  dev: {json.dumps(row['b'])}", whole)

    def test_the_text_fits_the_width_with_nothing_left_out(self):
        """Every line, the headline too (review P3-9)."""
        values = [{"path": ["summary", "by_symbol", "A_LONG_SYMBOL.US",
                            "adjusted_cost_base"], "a": Decimal("1234567.89"),
                   "b": Decimal("1234567.90"), "delta": Decimal("0.01")}]
        differ = [{"file": "work/an_account_name_report.json",
                   "status": "differ", "kind": "json", "values": values}]
        same = [{"file": f"reports/{i}.sum", "status": "identical"}
                for i in range(3)]
        for width in ("60", "100"):
            for doc in (_doc(differ + same, checked=False),
                        _doc(same, checked=False,
                             errors=["Error: " + "no rate " * 40])):
                with self.subTest(width=width, n=len(doc["files"])):
                    with unittest.mock.patch.dict(
                            os.environ, {"TAXJSON_WIDTH": width}):
                        lines = cv.render(doc)
                    text = "\n".join(lines)
                    self.assertLessEqual(max(map(len, lines)), 100, text)
                    self.assertEqual(_out.lint(text, 100), [])
                    self.assertIn("! dev was not checked against its tag",
                                  text)
                    self.assertIn("Not compared:", text)
                    if doc["different"]:
                        for said in (
                                "work/an_account_name_report.json",
                                "summary.by_symbol.A_LONG_SYMBOL.US."
                                "adjusted_cost_base", "1,234,567.89",  # pii-ok
                                "1,234,567.90", "+0.01"):  # pii-ok
                            self.assertIn(said, text)


def _doc(files, checked=True, errors=()):
    """A comparison document as lib/compare_versions.compare makes it."""
    side = {"version": "1.0.0", "checked": True, "errors": [],
            "home_written": []}
    counts = {k: sum(1 for f in files if f["status"] == k)
              for k in ("identical", "differ", "only-a", "only-b")}
    return {"a": dict(side, name="v1.0.0"),
            "b": dict(side, name="dev", version="1.1.0", checked=checked,
                      errors=list(errors)),
            "same_version": False, "files": files, "counts": counts,
            "messages": {"only_a": [], "only_b": [], "same": 0},
            "inputs": {"differ": [], "same": []},
            "different": len(files) != counts["identical"],
            "areas": {a: sum(1 for f in files if f["file"].startswith(a))
                      for a in cv.AREAS},
            "left_out": {"records": 81, "messages": 62, "stamps": 30,
                         "fingerprints": 9, "locks": 1}}


class TestRegistered(unittest.TestCase):
    def test_the_command_is_a_tool_that_writes_no_log(self):
        _p, sub = _build_parser()
        self.assertIn(cv.COMMAND, sub.choices)
        tools = dict(_COMMAND_GROUPS)["Tools"]
        self.assertIn(cv.COMMAND, tools)
        self.assertLess(tools.index("uninstall"), tools.index(cv.COMMAND))
        self.assertIn(cv.COMMAND, command_log.UNLOGGED)
        self.assertEqual(SCHEMAS[cv.COMMAND], 1)
        opts = sub.choices[cv.COMMAND]._option_string_actions
        for o in ("--json", "--details", "--keep"):
            self.assertIn(o, opts)


if __name__ == "__main__":
    unittest.main()
