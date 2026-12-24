"""Shared test helpers: the checklist's CLI and its checks' stub results.

Shared from: test_checklist_run
"""
import subprocess

from taxjson.lib.dispatch import python_module_argv

from _support.suite_child_env import child_env
import _paths


REPO_ROOT = _paths.REPO

# Every slow sub-command answers cleanly, so the verdicts are stable
# between a serial and a parallel run. The audit and missing-history steps
# read their commands' JSON documents (TJ-5694): text is never clean there,
# so theirs are empty documents.
OK = {sub: (0, "ok\n", "") for sub in (
    "sanity", "find-missing-history", "elections", "audit", "option-boundary",
    "handoff", "reconcile-slips", "form-export", "t1135", "carryover",
    "fx-cash", "amt", "check-filed", "check-dates", "sum")}
OK["audit"] = (0, '{"schema_version": 1, "events": [], "failed": false}\n', "")
OK["find-missing-history"] = (0, '{"schema_version": 1, "year": 2025, "accounts": null, '
                                 '"affects": [], "remove": [], "stale": [], "replaced": [], '
                                 '"not_checked": []}\n', "")


def _cli(root, *a):
    cmd = python_module_argv("taxjson.bin.taxjson_run",
                             ["-C", str(root), "checklist", *a])
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True,
                          text=True, stdin=subprocess.DEVNULL,
                          env=child_env(TAXJSON_WIDTH="0", NO_COLOR="1", PATH="/usr/bin:/bin",
                                          HOME=str(root)))
