"""The date-reading tests at the year's edges (backlog TJ-5629).

A test that dates its trades from today, and a command that reads today for
the tax year, a look-back window or a cutoff, can pass every day but the
first of January, 29 February or the last seconds of December. Here a set
of them runs with the clock at each such instant (tests/_clockshift,
TAXJSON_TEST_CLOCK_AT: every Python process of the run reads that instant),
in America/Toronto's local time (31 December 23:59:50 there is already the
next year in UTC), at the next one after today:

  * 1 January, 00:00:05;
  * 29 February of the next leap year, noon;
  * 31 December, 23:59:50;
  * the first business day of January (after New Year's Day and the
    weekday it is observed on), 09:30.

Each runs as the suite runs a module (`python -m unittest _hermetic
MODULE`, in a temporary folder of its own, with a synthetic HOME of its
own whose rates reach the moved today), and must pass with nothing
skipped: a test that skips at an edge tests nothing there. Four runs at a
time (fewer when TAXJSON_TEST_JOBS names fewer for the suite), so the
whole takes about as long as one edge's set: 333 seconds with two at a time
on a machine at a load of 17 to 20 (2026-12-05), about half that with four.

What the clock shim cannot move stays real: a file's mtime, git's commit
dates, a shell script's `date`. A module that compares one of those with
Python's clock is not in the set."""
import calendar
import datetime as dt
import os
import re
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import _paths

ZONE = "America/Toronto"
SHIM = _paths.TESTS / "_clockshift"

# What runs at each edge (a module, or one class of it): trades dated from
# today read back as "this tax year's" last loss (each of these classes
# failed on 1 January before it named the year it means), the radar's and
# harvest's windows counted back from today, `tjs transactions` periods,
# an option expiry against today, a lock of a year that has not ended, the
# roll-ups' default year holding a sale dated from today (test_json_outputs
# failed on the first business day of January before it did), a holding's
# days to long term counted from today (TestHarvest's trades were fixed in
# 2026: it failed at the next 29 February, and would have from September
# 2027).
MODULES = (
    "test_transactions_cmd",
    "test_json_outputs.TestJsonOutputs",
    "features.planning.test_planning_tool_warnings_and_estimates.TestHarvest",
    "features.planning.test_buy_check_and_sell_check_of_an_option_level_alias",
    "features.planning.test_run_core_planning_totals_and_locks.TestWashAdvice",
    "features.planning.test_cross_tool_flow_consistency.TestBuyCheckLastLossLine",
    "features.planning.test_cross_tool_flow_consistency.TestBuyCheckShelteredSide",
    "features.partition.test_country_gates_in_radar_and_recomputes.TestRadarWordingByCountry",
    "rules.ca.rpt.test_planning_checks_harvest_radar_and_option_boundary.TestOptionShareLevelAlias",
    "rules.ca.plan.test_planning_views_and_checks_reading_the_books.TestOptionSpellingThroughShareLines",
    "rules.ca.plan.test_radar_window_edges_and_wording",
    "rules.ca.plan.test_harvest_reads_the_window_as_of_today",
    "rules.ca.date.test_surviving_mutant_pins_outside_the_radar",
    "features.lock.test_partial_lock_hashes_and_thaws.TestPartialLockIsNotFrozen",
)


def _business_day(year: int) -> dt.date:
    """The first business day of `year`: not New Year's Day, not the
    Monday it is observed on when it falls on a weekend, not a weekend."""
    first = dt.date(year, 1, 1)
    closed = {first}
    if first.weekday() >= 5:
        closed.add(first + dt.timedelta(days=7 - first.weekday()))
    d = first
    while d in closed or d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


def edges(today: dt.date) -> dict:
    """Each edge's next instant after `today`, as local times."""
    year = today.year
    leap = next(y for y in range(year, year + 9)
                if calendar.isleap(y) and dt.date(y, 2, 29) > today)
    dec31 = year if dt.date(year, 12, 31) > today else year + 1
    return {
        "new_year": dt.datetime(year + 1, 1, 1, 0, 0, 5),
        "leap_day": dt.datetime(leap, 2, 29, 12, 0, 0),
        "new_years_eve": dt.datetime(dec31, 12, 31, 23, 59, 50),
        "first_business_day": dt.datetime.combine(_business_day(year + 1), dt.time(9, 30)),
    }


def at(local: dt.datetime) -> int:
    """`local` in ZONE as whole seconds since the epoch."""
    return int(local.replace(tzinfo=ZoneInfo(ZONE)).timestamp())


def clock_env(seconds: int, tmp: str) -> dict:
    """A run's environment: the clock at `seconds`, local time in ZONE, its
    own temporary folder, and no synthetic HOME of ours (its _hermetic makes
    one under the moved clock)."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("TAXJSON_TEST_HOME", "TAXJSON_TEST_CLOCK_DAYS")}
    path = [str(SHIM)] + [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p] + [str(_paths.SRC)]
    env.update(PYTHONPATH=os.pathsep.join(path), TAXJSON_TEST_CLOCK_AT=str(seconds), TZ=ZONE,
               TMPDIR=tmp, TMP=tmp, TEMP=tmp, PYTHONUNBUFFERED="1")
    return env


_RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)
_STATUS = re.compile(r"^(OK|FAILED)( \(.*\))?$", re.M)


def _workers() -> int:
    """Four runs at a time; fewer when the suite is told to run on fewer
    processes (TAXJSON_TEST_JOBS, scripts/ci.sh)."""
    try:
        jobs = int(os.environ.get("TAXJSON_TEST_JOBS") or 4)
    except ValueError:
        jobs = 4
    return max(1, min(4, jobs))


def _run(seconds: int, module: str):
    """`python -m unittest _hermetic MODULE` with the clock at `seconds`:
    (exit code, output)."""
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run([sys.executable, "-m", "unittest", "_hermetic", module],
                           cwd=_paths.TESTS, env=clock_env(seconds, tmp),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=900)
    return r.returncode, r.stdout + r.stderr


class TestTheDateReadingTestsAtTheEdges(unittest.TestCase):
    def test_each_passes_at_each_edge(self):
        runs = [(edge, local, module) for edge, local in edges(dt.date.today()).items()
                for module in MODULES]
        with ThreadPoolExecutor(_workers()) as pool:
            results = list(pool.map(lambda run: _run(at(run[1]), run[2]), runs))
        for (edge, local, module), (rc, out) in zip(runs, results):
            with self.subTest(edge=edge, module=module):
                said = f"{module} with the clock at {local} {ZONE}:\n{out[-4000:]}"
                self.assertEqual(rc, 0, said)
                ran = _RAN.findall(out)
                status = _STATUS.findall(out[out.rfind("\nRan "):])
                self.assertTrue(ran and int(ran[-1]) > 0, said)
                self.assertEqual(status[:1], [("OK", "")], "a test skipped at the edge: " + said)


class TestTheEdgesAndTheShim(unittest.TestCase):
    def test_the_next_edges(self):
        got = edges(dt.date(2026, 12, 5))
        self.assertEqual({k: v.isoformat(" ") for k, v in got.items()}, {
            "new_year": "2027-01-01 00:00:05",
            "leap_day": "2028-02-29 12:00:00",
            "new_years_eve": "2026-12-31 23:59:50",
            "first_business_day": "2027-01-04 09:30:00"})       # 1 January 2027: a Friday
        later = edges(dt.date(2028, 2, 29))
        self.assertEqual((later["leap_day"].date(), later["new_years_eve"].date()),
                         (dt.date(2032, 2, 29), dt.date(2028, 12, 31)))
        self.assertEqual(edges(dt.date(2026, 12, 31))["new_years_eve"].date(), dt.date(2027, 12, 31))
        # New Year's Day on a Saturday is observed on the Monday; on a Sunday, too.
        self.assertEqual(_business_day(2028), dt.date(2028, 1, 4))
        self.assertEqual(_business_day(2034), dt.date(2034, 1, 3))
        self.assertEqual(_business_day(2030), dt.date(2030, 1, 2))
        # In Toronto, 23:59:50 on 31 December is already the next year in UTC.
        utc = dt.datetime.fromtimestamp(at(dt.datetime(2026, 12, 31, 23, 59, 50)), dt.timezone.utc)
        self.assertEqual(utc.isoformat(), "2027-01-01T04:59:50+00:00")

    def test_a_child_and_its_child_read_the_moved_clock(self):
        """A test that gives its child PYTHONPATH=src alone: the child keeps
        the moved clock (the shim puts itself back on the child's path)."""
        seconds = at(dt.datetime(2026, 12, 31, 23, 59, 50))
        code = ("import datetime, os, subprocess, sys\n"
                "print(datetime.datetime.now().isoformat())\n"
                "env = dict(os.environ, PYTHONPATH=sys.argv[1])\n"
                "print(subprocess.run([sys.executable, '-c', 'import datetime; "
                "print(datetime.date.today())'], env=env, capture_output=True, "
                "text=True).stdout.strip())\n"
                "print(env['PYTHONPATH'] == sys.argv[1])\n")
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run([sys.executable, "-c", code, str(_paths.SRC)], cwd=tmp,
                               env=clock_env(seconds, tmp), capture_output=True, text=True,
                               timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["2026-12-31T23:59:50", "2026-12-31", "True"])


if __name__ == "__main__":
    unittest.main()
