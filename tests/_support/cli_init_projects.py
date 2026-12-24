"""Shared test helpers: projects `tjs init` makes, each a builder that test
modules had kept a private, identical copy of (backlog TJ-5630;
scripts/check_architecture.py `project_builders` counts the private
builders left, and the count only falls), and the child-process CLI they
run (`_tjs`, which those modules import too).

Shared from: test_project_commands_outside_a_project,
test_option_boundary_empty_taxable_folder, test_sale_beyond_held_not_in_totals
"""
import os
import re
import subprocess
from pathlib import Path

from taxjson.lib.dispatch import python_module_argv
import _paths

REPO = _paths.REPO


def _tjs(root, *args, cwd=None):
    """The CLI in a child process of this tree's code (stdin closed, width
    0, offline; `-P`, lib/dispatch.py's python_module_argv, so a module in
    the working folder is never imported); `root` None runs it outside any
    project."""
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"),
               TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0")
    argv = python_module_argv("taxjson.bin.taxjson_run")
    if root is not None:
        argv += ["-C", str(root)]
    return subprocess.run(argv + list(args), capture_output=True,
                          text=True, env=env, cwd=cwd,
                          stdin=subprocess.DEVNULL, timeout=600)


def init_project(tmp, *args):
    """`tjs init ARGS` into the folder `tmp`/proj, as written (no account
    cut); the folder it made, or the AssertionError of an init that failed."""
    root = Path(tmp) / "proj"
    r = _tjs(None, "init", *args, str(root))
    assert r.returncode == 0, r.stdout + r.stderr
    return root


def init_single_project(tmp, keep=("margin", "crypto")):
    """`init --single` (Canada, 2025), its accounts cut to `keep`. The
    crypto account `tjs init` writes commented out (TJ-6230) is added as a
    user adds it when `keep` names it: its lines uncommented, and
    inputs/crypto/ holding the README an earlier `tjs init` wrote there."""
    root = Path(tmp) / "proj"
    r = _tjs(None, "init", "--single", "--country", "canada", "--year",
             "2025", str(root))
    assert r.returncode == 0, r.stderr
    cfg = root / "taxjson.toml"
    text = cfg.read_text()
    if "crypto" in keep:
        from taxjson.lib.config_template import CRYPTO_EXAMPLE, input_readme
        for line in CRYPTO_EXAMPLE:
            assert line in text, line
            text = text.replace(line, line[len("# "):], 1)
        (root / "inputs" / "crypto").mkdir()
        (root / "inputs" / "crypto" / "README.txt").write_text(
            input_readme("canada", "crypto", "inputs/slips/"), encoding="utf-8")
    for name in ("margin", "tfsa", "rrsp"):
        if name in keep:
            continue
        text = re.sub(r"\n\[accounts\.%s\]\n(?:[^\n\[]+\n)*" % name, "\n",
                      text)
        d = root / "inputs" / name
        if d.is_dir():
            for f in d.iterdir():
                f.unlink()
            d.rmdir()
    cfg.write_text(text)
    return root
