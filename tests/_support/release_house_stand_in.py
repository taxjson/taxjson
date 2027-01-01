"""Shared test helpers: a `house` command for the throwaway repositories, whose `house land` runs house.toml's own land hook and then pushes straight to the bare origin.

The real command is the maintainer's shared tool, with tests of its own: it
opens a pull request on GitHub, which a throwaway origin has not, and it is
on no other machine (the public repo's runners among them). So
scripts/release.sh and scripts/promote.sh run against this one, first on a
test's PATH, never the one a machine may have. What it keeps of the real one
is what the two scripts and scripts/hooks/land rest on: the refusals (off
main, behind origin's main), the hook with what it is told, and the exit
codes (0 landed, 1 failed, 2 refused before a push, 3 still waiting).
"""
import sys

HOUSE_STUB = f"#!{sys.executable}\n" + r'''
import os, shlex, subprocess, sys, tomllib

def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True)

def refuse(why, code=2):
    sys.exit(print("house land (stand-in): " + why, file=sys.stderr) or code)

if sys.argv[1:] != ["land"]:
    refuse(f"the scripts run it as `house land`, not {sys.argv[1:]}")
os.chdir(git("rev-parse", "--show-toplevel").stdout.strip())
if git("symbolic-ref", "--short", "-q", "HEAD").stdout.strip() != "main":
    refuse("Land from main.")
if git("fetch", "-q", "origin", "+refs/heads/main:refs/remotes/origin/main").returncode:
    refuse("Could not fetch main from origin.")
base = git("rev-parse", "refs/remotes/origin/main").stdout.strip()
head = git("rev-parse", "HEAD").stdout.strip()
if base == head:
    sys.exit(print("Nothing to land.") or 0)
if git("merge-base", "--is-ancestor", base, head).returncode:
    refuse("main on GitHub has moved on. Run git pull --rebase, run the gate, then land.")
with open("house.toml", "rb") as f:
    hook = tomllib.load(f)["hooks"]["land"]
told = {"HOUSE_LAND_BASE": base, "HOUSE_LAND_HEAD": head,
        "HOUSE_LAND_BRANCH": "land/20260101-000000-" + head[:9]}
sys.stdout.flush()
if subprocess.run(shlex.split(hook), env=os.environ | told).returncode:
    refuse(f"The land hook failed ({hook}). Nothing was pushed.")
pushed = git("push", "-q", "origin", "main")
if pushed.returncode:
    refuse("Could not push: " + pushed.stderr, 1)
count = git("rev-list", "--count", f"{base}..{head}").stdout.strip()
print(f"Landed {count} commit(s) on main, now at {head[:9]}: (stand-in: a direct push)")
'''


def house_ends(code, said):
    """A `house` whose landing ends with `code`, landing nothing."""
    return f"#!/bin/sh\necho '(stand-in house) {said}'\nexit {code}\n"


LAND_FAILS = house_ends(1, "a check failed")
LAND_WAITS = house_ends(3, "the pull request still waits on its checks")
