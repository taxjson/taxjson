# Derive the project root from this script's own location — the old
# hardcoded $HOME/taxjson-ai silently skipped activation (and still
# printed success) for any other clone path. Works under `source` in
# bash and zsh. shellcheck has no zsh dialect: it reads this as bash, and
# the one zsh line says so.
# shellcheck shell=bash
if [ -n "${BASH_SOURCE:-}" ]; then
    _taxjson_self="${BASH_SOURCE[0]}"
else
    # shellcheck disable=SC2296 # (zsh's own expansion: this branch runs under zsh alone)
    _taxjson_self="${(%):-%N}"      # zsh
fi
TAXJSON_ROOT="$(cd "$(dirname "$_taxjson_self")" && pwd)"
export TAXJSON_ROOT
unset _taxjson_self

if [ -d "$TAXJSON_ROOT/venv" ]; then
    # shellcheck disable=SC1091 # (the venv's own script, made by scripts/dev-setup.sh: not in the tree)
    source "$TAXJSON_ROOT/venv/bin/activate"
    export PATH="$TAXJSON_ROOT/venv/bin:$PATH"
    # No PYTHONPATH needed: `pip install -e .` makes `taxjson` importable
    # from the venv. (Under the src/ layout the package lives in
    # src/taxjson, so a bare PYTHONPATH=$TAXJSON_ROOT would no longer
    # find it anyway.)
    echo "✅ taxjson environment activated ($TAXJSON_ROOT)."
else
    echo "❌ taxjson: no venv at $TAXJSON_ROOT/venv — run scripts/dev-setup.sh first." >&2
    # shellcheck disable=SC2317 # (exit is for a run of this file: return fails there, as it is not sourced)
    return 1 2>/dev/null || exit 1
fi
