"""Shared test helpers: the environment of a child process that runs
taxjson with an environment of its own (none of os.environ): the tree
under test's src first on PYTHONPATH, no bytecode written.

A child given only {TAXJSON_WIDTH, NO_COLOR, PATH, HOME} imported the dev
venv's editable install, a developer's own checkout: the test ran that
checkout's code, not the tree's (in the gate's fresh clone too), and wrote
its .pyc there (backlog TJ-5899). `child_env` gives the tree; tests/_hermetic
`child_imports_elsewhere` stops, before it starts, any child of the tests
that would import another taxjson, and
tests/features/suite/test_children_import_the_tree.py holds both. Such a
child does not inherit the runner's PYTHONDONTWRITEBYTECODE either, and
wrote `__pycache__` folders into src/ (TJ-5922): `child_env` gives it, and
tests/test_test_layout.py `bytecode_children` holds every child built afresh
to it.

Shared from: filing_checklist_cli (its `_cli`)
"""
import _paths


def child_env(**env: str) -> dict:
    """`env` with the tree's src on PYTHONPATH and PYTHONDONTWRITEBYTECODE,
    for a child that runs taxjson with no os.environ of its own."""
    return {"PYTHONPATH": str(_paths.SRC), "PYTHONDONTWRITEBYTECODE": "1", **env}
