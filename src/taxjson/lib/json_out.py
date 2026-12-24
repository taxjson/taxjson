"""The one writer of every `--json` document (backlog TJ-5696): `json_out`
(its public name, imported under it by every view: TJ-5913).

Each document passes through it: its `schema_version` and, for a command
that checked its books, `books_state` (lib/json_contract `versioned`, whose
one caller this is), then its bytes in the form its writer gives (`form`),
written as print() writes the text (it and a newline) to stdout or the
file given. What a command's check of its books found is an argument
(`said`: json_contract `said_of`'s, None when it made none), never state
held here: a writer that is not given it writes no key.

The forms are the byte forms the documents had when their writers dumped
on their own (a form is its writer's argument here, one place to change
it): the keys sorted or in the order the document was built (`sort`), and
an object JSON cannot hold written as its str (`default_str`) or refused
(TypeError). VIEW is the house form, most documents'. A
figure JSON cannot hold (NaN, an infinity) is refused in every form, with
nothing written, naming the document and the figure's key path (lib/
json_input `finite_json_text`, NonFiniteOutputError: exit 2): the owner's
decision of 2026-12-10 (backlog TJ-5889). The forms wrote it three ways
before: null, json.dumps' bare `NaN` token (not JSON), or refused (the
filing documents).

A command another runs in this process for its document (the carryover
ledger, the estimate, the harvest: pipeline/dispatch `run_captured`) gets
it as an object, not as text printed and parsed back: written to a
`DocumentSink`, the document is handed over as `json_value` gives it, the
object json.loads would give of the text, under the same checks (TJ-5921).

tests/test_json_contract.py holds every call to name its output; tests/
features/run/test_one_json_writer.py holds this the only caller of
`versioned`, every call to pass `said`, and each form's exact text."""
import io
import math
import sys
from typing import IO, Any, Dict, List, Mapping, NamedTuple, Optional, Set

from taxjson.lib import out as _out
from taxjson.lib.json_contract import Said, versioned


class Form(NamedTuple):
    """A document's byte form (the module's docstring)."""
    sort: bool
    default_str: bool


# The house form: sorted, an object as its str (the views'; `json_out`'s
# default).
VIEW = Form(True, True)
# Sorted, nothing turned into text: reconcile-slips, harvest, wash-radar
# (its --json and its --json-out file), elections --pending, tips,
# find-missing-history, and the filing documents (gains-cra, t1135,
# carryover, form-export, taxjson-sum-gains, taxjson-sum-income).
SORTED = Form(True, False)
# The keys in the order built: fees-sum, the checklist (in a project, and
# --done/--undo/--reset), versions, default, compare-versions, channels.
ORDERED = Form(False, False)
# The keys in the order built, an object as its str: taxjson-audit.
ORDERED_STR = Form(False, True)
FORMS = (VIEW, SORTED, ORDERED, ORDERED_STR)


def json_out(doc: Mapping[str, Any], schema: Optional[str] = None, *,
              said: Optional[Said], form: Form = VIEW, file: Optional[IO[str]] = None,
              name: Optional[str] = None) -> None:
    """Machine output: `doc` as one `--json` document on stdout (or `file`),
    notes and warnings staying on stderr; never screen-scraped text.
    `schema`: the output's id in lib/json_contract.SCHEMAS, whose
    `schema_version` the doc is given, with `books_state` when `said` (what
    the printing command's check of its books found) is that output's
    command's (json_contract `versioned`); None for a document of no output
    (a sidecar file). `form`: one of FORMS, its writer's bytes (the module's
    docstring). A non-finite figure is refused (json_input
    NonFiniteOutputError) and nothing is written; the refusal names the
    document: `name` (a file's, as its writer says it), else its output's."""
    if form not in FORMS:
        raise ValueError(f"json_out: form {form!r}, one of FORMS")
    payload = doc if schema is None else versioned(doc, schema, said)
    from taxjson.lib.json_input import finite_json_text, refuse_non_finite
    to = sys.stdout if file is None else file
    if isinstance(to, DocumentSink):
        # Handed over, not printed (the module's docstring): the same
        # refusal, then the object the text would parse to.
        refuse_non_finite(payload, name or _document(schema))
        to.documents.append(json_value(payload, form))
        return
    _out.put(finite_json_text(payload, name or _document(schema), indent=2, sort_keys=form.sort,
                              **({"default": str} if form.default_str else {})), file)


class DocumentSink(io.StringIO):
    """A stdout that takes each `--json` document `json_out` writes to it as
    an object (`documents`, `json_value`'s), never as text; whatever else is
    printed to it stays text (pipeline/dispatch `run_captured`: a command
    another runs in this process for its document, TJ-5921)."""

    def __init__(self) -> None:
        super().__init__()
        self.documents: List[Any] = []


def json_value(obj: Any, form: Form = VIEW) -> Any:
    """`obj` as json.loads gives back the text `json_out` writes of it in
    `form`, built without the text (TJ-5921): a dict's keys as JSON's
    strings (a number's, true, false, null), in the text's order (sorted
    when the form sorts; of two keys that read as one string the last
    value, at the first's place); a tuple a list; a str, int or float of a
    subclass as its plain value; an object JSON cannot hold as its str in a
    form that writes it so (`default_str`), else refused with TypeError, as
    json.dumps refuses it; a non-finite float, which json_out refuses
    first (json_input `refuse_non_finite`), a ValueError here too."""
    return _plain(obj, form, set())


def _plain(o: Any, form: Form, seen: Set[int]) -> Any:
    """`json_value`'s walk (json's encoder's order of tests: of a dict's
    item, the key before the value, so a document with two defects raises
    the printed path's exception); `seen`: the containers above `o`, a
    circular one refused as json.dumps refuses it."""
    if isinstance(o, str):
        return str.__str__(o)
    if o is None or o is True or o is False:
        return o
    if isinstance(o, int):
        return int.__int__(o)
    if isinstance(o, float):
        return float.__float__(_finite(o))
    if id(o) in seen:
        raise ValueError("Circular reference detected")
    if isinstance(o, (list, tuple)):
        inner = seen | {id(o)}
        return [_plain(v, form, inner) for v in o]
    if isinstance(o, dict):
        inner = seen | {id(o)}
        items = sorted(o.items(), key=lambda kv: kv[0]) if form.sort else list(o.items())
        out: Dict[str, Any] = {}
        for k, v in items:
            key = _key(k)               # (before the value, as json writes them)
            out[key] = _plain(v, form, inner)
        return out
    if not form.default_str:
        raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")
    return _plain(str(o), form, seen | {id(o)})


def _key(k: Any) -> str:
    """A dict key as the JSON text writes it (json's encoder's rule)."""
    if isinstance(k, str):
        return str.__str__(k)
    if isinstance(k, float):
        return float.__repr__(_finite(k))
    if k is True or k is False or k is None:
        return {True: "true", False: "false", None: "null"}[k]
    if isinstance(k, int):
        return int.__repr__(k)
    raise TypeError(f"keys must be str, int, float, bool or None, not {k.__class__.__name__}")


def _finite(x: float) -> float:
    """`x`, or json.dumps' refusal (allow_nan=False) of a NaN or an infinity."""
    if not math.isfinite(x):
        raise ValueError(f"Out of range float values are not JSON compliant: {x!r}")
    return x


def _document(schema: Optional[str]) -> str:
    """How a refusal names the document of output `schema`: the command (or
    tool) that prints it, its `--json`."""
    if schema is None:
        return "the document"
    cmd = schema if schema.startswith("taxjson-") else f"tjs {schema}"
    return f"`{cmd} --json`"
