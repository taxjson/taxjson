"""`tjs redact FILE...` — strip account numbers, names and contact
details it recognises from a broker export while keeping every row
shape, so a statement can be shared as a parser sample or attached to a
bug report. It is a best-effort pattern matcher, not a guarantee:
REVIEW THE OUTPUT BEFORE SHARING (the report lists the lines to read).

What it changes, and nothing else:
  * account identifiers — IB `U1234567` / `DU…` / `F…` ids, Questrade
    `Account #`, IB `Xfer Account` / `ClientAccountID`, RBC
    `"Account: 12345678 - Margin"` headers, Fidelity/Schwab-style
    `Z12345678` / `1234-5678` values in an account column, alphanumeric
    ids (`Account Number: 5MV07654`), any `account|acct|a/c … <id>` or
    `transfer from|to [acct] <id>` phrase, an 8-digit number after a
    broker's name (`Questrade 12345678`), `account = "<id>"` /
    `broker_account = "<id>"` / `"account_id": "<id>"` keys — each distinct id becomes a
    stable placeholder of the SAME shape (`U99900001`, `99900001`,
    `9990-0002`) and every occurrence in the file, descriptions
    included, is replaced. Ids shorter than five characters and
    date-like numbers are never treated as ids, so quantities, prices
    and dates stay;
  * holder identity — every IB `Account Information` field value
    except a safe list (Account Type, Base Currency, ...; ids get
    placeholders), every value cell after an identity label cell of
    IB's .html statements (inline tags kept), every `Label:` cell of a
    row and its value cells up to the next label, and
    the name/address columns of a columnar or flat AccountInformation
    section,
    `AccountAlias` / `AcctAlias` columns, a `Name` column beside an
    account or alias column (IB Flex `Account` section), `Name:` /
    `Client:` / `Owner:` header lines and Coinbase's `User,<name>,<id>`
    line (quoted or not), names after `Initiated by`,
    `Payee:`, `Beneficiary:` and honorifics (`Mrs. …`), the name after
    an `Account: …,` header, name / street / city lines in a statement
    preamble (Webull), e-mail addresses, phone numbers, US city/state/ZIP
    lines, Canadian postal
    codes, street addresses, SIN-shaped (Luhn-valid) and SSN-shaped
    numbers;
  * crypto — wallet addresses (bc1…, legacy 1…/3… base58, 0x + 40 hex,
    Solana base58, Cardano addr1…, XRP r…, Tron T…, Litecoin L…/M…/
    ltc1…; any other 25+ character base58 / bech32 token is listed
    for review), on-chain transaction hashes and exchange transaction ids (Kraken
    txid/refid, Coinbase ids, UUIDs): each distinct value becomes a
    stable same-shape pseudonym, shared by every file of one run, so
    rows that shared an id still share one (a Kraken trade's txid and
    its ledger refid) and distinct rows stay distinct;
  * anything matching the private denylist (`~/.config/taxjson/
    pii-denylist`, or $TAXJSON_PII_DENYLIST — the same file
    scripts/check-pii.sh uses, matched the same way: case-insensitive,
    a 4+ digit run also matching with spaces or dashes between digits)
    or `--also`, in the text and in the output FILE NAME. An invalid
    pattern, a TAXJSON_PII_DENYLIST naming a missing file, or a
    denylist that is a directory, unreadable or not UTF-8 (a leading
    BOM is fine) FAILS CLOSED on the command line (exit 2, nothing
    written).
Binary input (.xlsx — Questrade's default export — .xls, .pdf, .zip) is
REFUSED: export CSV (or run taxjson-xlsx-to-csv) and redact that.
Encoding: UTF-8 (BOM kept), UTF-16 (BOM or NUL-stuffed; re-written as
UTF-8 with a note), else cp1252 with a note. Line endings are preserved
byte for byte.

Output goes to `<name>.redacted<ext>` beside the input (or --out DIR),
with any id in the NAME itself replaced too; an existing copy is only
overwritten with --force, a symlink never. The input is never modified.
The report shows placeholders and id lengths, never the ids, checks
that no collected id is left in the copy (any left over is counted and
its lines listed for review), and lists
(by line number only) the free-text lines that still hold name-like
words (Title Case, 2-4 upper-case words that are no statement or
security vocabulary, a `LAST, FIRST` cell) or long digit runs it did
not redact. `--check` writes nothing
and exits 1 when it finds anything to redact.

With no FILE (`tjs redact`, in a project or with -C DIR) the whole
inputs/ folder is copied to inputs_redact/ (or --out DIR) and the COPY
is redacted, every text file of it, ids consistent across the tree;
file and folder names holding an id (or an e-mail address) are
renamed, the old -> new map printed on the console only; a name-like
file or folder name is listed to rename by hand. Binary files are not copied (each is
named in a warning). inputs/ is never written; an existing copy is
replaced only with --force. See the "project mode" section below.
"""
from __future__ import annotations

import collections.abc as _cabc

from taxjson.lib.exit_codes import EXIT_FAILURE, EXIT_INPUT, EXIT_OK
from taxjson.project.toml_io import parse_toml, read_toml
from taxjson.lib.out import exit_text
from taxjson.lib import out as _out
import argparse
import csv
import functools
import io
import os
import re
import shlex
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from taxjson.lib import project_layout as _PL

_IB_ID = re.compile(r"(?<![A-Za-z0-9])(?:DU|U|F|I)\d{7,8}(?![0-9])")
# Free text needs 7+ characters (5+ digits) — a 5-digit "id" is too
# often a round quantity elsewhere in the file. Explicit account
# COLUMNS accept 5+. Triggers: account / acct / a/c (+ #, number, no,
# id) and "transfer from|to [acct]" (RBC/Questrade journal lines).
_ACCOUNT_PHRASE = re.compile(
    r"((?:\b(?:account|acct|a/c)\.?(?:\s*(?:#|number|num|no\.?|id))?\s*[:#]?\s*)"
    r"|(?:\btransfer(?:red)?\s+(?:from|to)\s+(?:(?:account|acct|a/c)\.?\s*)?(?:#\s*)?))"
    r"([A-Za-z0-9][A-Za-z0-9-]{4,16}[A-Za-z0-9])(?![A-Za-z0-9]|\.\d)",
    re.IGNORECASE)
# An 8-digit number right after a broker's name is that broker's
# account number ("Transfer from Questrade <8 digits>", "TD <8 digits>"),
# the shape Questrade, RBC, TD and the other Canadian dealers use
# (2026-10 security review M5).
_BROKER_ACCOUNT = re.compile(
    r"\b(?:questrade|rbc(?:\s+direct(?:\s+investing)?)?|td(?:\s+direct"
    r"(?:\s+investing)?|\s+waterhouse)?|bmo(?:\s+investorline)?|cibc"
    r"(?:\s+investor'?s\s+edge)?|scotia(?:\s+itrade)?|itrade|national\s+bank"
    r"(?:\s+direct(?:\s+brokerage)?)?|nbdb|qtrade|wealthsimple|desjardins"
    r"|disnat|interactive\s+brokers|ibkr|webull|fidelity|schwab|vanguard"
    r"|e\*?trade|hsbc(?:\s+investdirect)?|virtual\s+brokers|cibc)"
    r"(?:\s+(?:inc|ltd|canada))?\.?\s*(?:account|acct|a/c)?\s*"
    r"(?:#|no\.?|number)?\s*[:#-]?\s*(\d{8})(?!\d|\.\d)",
    re.IGNORECASE)
# A config / JSON key naming an account: `broker_account = "..."` (the
# live-holdings TOML fetch/verify write), `account = "..."`,
# `"account_id": "..."`. `\baccount` cannot match inside
# broker_account and '=' was not a separator, so the number survived
# with 'account ids: none found' (S036-23). The value must still pass
# _is_id (5+ digits), so `account = "margin"` is left alone.
_KEY_NAME = r'(?:[A-Za-z]+_)*(?:account|acct)(?:_?(?:id|number|num|no))?'
_ACCOUNT_KEY = re.compile(
    r'(?:(?<![A-Za-z0-9_"])' + _KEY_NAME + r'[ \t]*='          # TOML key
    r'|"' + _KEY_NAME + r'"[ \t]*:)'                          # JSON key
    r'[ \t]*"?([A-Za-z0-9][A-Za-z0-9-]{3,16}[A-Za-z0-9])"?'
    r'(?![A-Za-z0-9]|\.\d)', re.IGNORECASE)
# 5+ chars, 5+ digits (checked in _is_id); any letter case — a
# lower-case 'ab55500012' in an account column was never collected
# (A2-1386).
_COL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{3,}[A-Za-z0-9]$")
# An IB id in a FILE NAME or an HTML element id, any case
# ('u1234567_2025.csv', A2-0451). Content keeps the upper-case _IB_ID.
_IB_ID_ANYCASE = re.compile(r"(?<![A-Za-z0-9])(?:DU|U|F|I)\d{7,8}(?![0-9])",
                            re.IGNORECASE)
_DATE8 = re.compile(r"^(19|20)\d{6}$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_ACCOUNT_COLS = ("account #", "account", "xfer account", "account number",
                 "account no", "account no.", "acct", "acct #", "account id",
                 "clientaccountid", "client account id", "acctid",
                 "accountid", "account_number", "accountnumber")
# Other id columns: client / plan / portfolio / customer numbers, and
# the bilingual "Numéro de compte" labels. A header cell (or a
# `Label:` cell) naming one is an account-id column.
_ACCT_COL_RE = re.compile(
    r"(?:account|acct|a/c|client|plan|portfolio|customer|member|contract"
    r"|policy)[ _.-]*(?:#|no\.?|num\.?|nbr|number|id|identifier)"
    r"|(?:num[ée]ro|no\.?|n°)\s*(?:de\s+|du\s+)?(?:compte|client|contrat"
    r"|r[ée]gime|portefeuille)|compte",
    re.IGNORECASE)


def _is_account_col(h: str) -> bool:
    """A header / label naming an account (or client / plan) id."""
    h = h.strip().strip('"').strip().lower()
    if not h:
        return False
    if h in _ACCOUNT_COLS or _ACCT_COL_RE.fullmatch(h):
        return True
    # Bilingual labels: "Account Number / Numéro de compte".
    return "/" in h and h != "a/c" and any(
        p.strip() in _ACCOUNT_COLS or _ACCT_COL_RE.fullmatch(p.strip())
        for p in re.split(r"\s/\s|/(?!c\b)", h) if p.strip())


_ALIAS_COLS = ("accountalias", "account alias", "acctalias", "acct alias",
               "account name", "accountname", "account nickname",
               "nickname", "client name", "holder", "account holder",
               "owner")
# A plain `Name` column is a security name in most layouts; it is the
# HOLDER's name when the same header also carries an account id or an
# alias column (IB Flex `Account` section: AccountNumber, AccountAlias,
# Name).
_HOLDER_NAME_COLS = ("name", "full name", "holder name",
                     "account holder name", "customer name", "user",
                     "user name", "username")
# Columns that always name a person (registered-plan parties, holders):
# RRSP/RRIF annuitant, RESP subscriber and beneficiary, joint holders.
_PERSON_COL_RE = re.compile(
    r".*\b(?:annuitant|subscriber|beneficiar(?:y|ies)|holder|owner"
    r"|contributor|spouse|successor|titulaire|b[ée]n[ée]ficiaire"
    r"|souscripteur|rentier|cotisant)s?\b.*"
    r"|(?:customer|client|member|first|last|full|given|family|middle|legal"
    r"|registered|primary|secondary|joint)[ _]*name",
    re.IGNORECASE)


# Other parties a column or label can name (A2-0764, A2-0460): a fixed
# plan-party list let 'Payee Name', 'Recipient', 'Policyholder',
# 'Trustee', 'Authorized Trader' ... through with no REVIEW line. These
# are blanked too, but (unlike the holder words above) do not make a
# bare `Name` column the holder's name.
_PARTY_COL_RE = re.compile(
    r".*\b(?:payee|recipient|employee|policy[ _-]?holder|(?:co-?)?applicant"
    r"|participant|contact|trustee|guardian|executor|attorney|signatory"
    r"|nominee|remitter|co-?owner|co-?signer|joint[ _]holder"
    r"|authori[sz]ed[ _-](?:trader|person|user|signer|signatory|agent)"
    r"|ordering customer|mandataire|fiduciaire)s?\b.*",
    re.IGNORECASE)
# '<qualifier> Name' labels/columns that do NOT name a person. Any other
# '<x> Name' is a person's name in a label, and a REVIEW column in a
# table.
_NONPERSON_NAME = re.compile(
    r"(?:security|company|asset|instrument|financial instrument|fund"
    r"|product|symbol|issuer|plan|bank|broker|brokerage|institution"
    r"|currency|exchange|coin|token|network|file|event|sector|industry"
    r"|market|contract|option|underlying|strategy|program|report"
    r"|statement|stock|etf|bond|description|display|short|long|trade"
    r"|order|transaction|type|class|series|venue|custodian|dealer|firm"
    r"|branch|office|platform|wallet|chain|pair|sheet|table|column"
    r"|field|section|tag|label|host|domain|server|app|device|model"
    r"|city|street|country|province|state|region)[ _-]*name"
    r"|nom (?:du |de la |de l['’]|des |de )?(?:titre|titres|soci[ée]t[ée]"
    r"|fonds|[ée]metteur|produit|valeur|placement|courtier|instrument"
    r"|fichier|r[ée]gime|march[ée])",
    re.IGNORECASE)


def _is_other_name(h: str) -> bool:
    """'<x> Name' / '<x>name' / 'Nom <x>' that is not a known
    non-person name (security, company, file ...)."""
    return (len(h) > 4 and (h.endswith("name") or h.startswith("nom "))
            and h != "name" and not _NONPERSON_NAME.fullmatch(h))


def _is_holder_col(h: str) -> bool:
    h = h.strip().strip('"').strip().lower()
    return bool(h) and (h in _ALIAS_COLS or bool(_PERSON_COL_RE.fullmatch(h)))


def _is_person_col(h: str) -> bool:
    h = h.strip().strip('"').strip().lower()
    return bool(h) and (_is_holder_col(h) or bool(_PARTY_COL_RE.fullmatch(h)))


# `Label:` cells whose value (the next non-empty cell) is identity.
_IDENTITY_LABELS = ("name", "nom", "full name", "nom complet", "client",
                    "client name", "nom du client", "account holder",
                    "holder", "titulaire", "owner", "primary owner",
                    "customer", "customer name", "user", "user name",
                    "address", "adresse", "mailing address", "street",
                    "rue", "city", "ville", "postal code", "code postal",
                    "zip", "phone", "téléphone", "telephone", "email",
                    "e-mail", "courriel", "tel", "mobile", "cell", "fax",
                    "sin", "s.i.n.", "nas", "ssn", "tin", "tax id",
                    "social insurance number",
                    "numéro d'assurance sociale", "payee", "beneficiary",
                    "bénéficiaire", "remitter", "ordering customer")


def _label_kind(cell: str) -> Optional[str]:
    """'account' / 'identity' for a `Label:` cell (trailing colon), else
    None. Bilingual 'English / Français:' labels match on either half."""
    t = cell.strip().strip('"').strip()
    if not t.endswith(":"):
        return None
    t = t[:-1].strip().lower()
    if _is_account_col(t):
        return "account"
    return "identity" if _is_identity_label(t) else None


def _is_identity_label(t: str) -> bool:
    """A label (CSV `Label:` cell, HTML label cell) whose value is a
    person's identity: the fixed English / French list, any holder /
    party word, and any '<x> Name' that is not a security / company /
    file name (A2-0460, A2-0455). Bilingual 'English / Français' labels
    match on either half."""
    t = t.strip().strip('"').strip().rstrip(":").strip().lower()
    if not t:
        return False
    parts = [t] + [p.strip() for p in t.split("/") if p.strip()]
    return any(p in _IDENTITY_LABELS or p in _IDENTITY_ROWS
               or _is_person_col(p) or _is_other_name(p) for p in parts)


def _is_label_cell(c: str) -> bool:
    """Any `Label:` cell (identity or not): where one label's value
    cells end."""
    t = c.strip().strip('"').strip()
    return t.endswith(":") and len(t) <= 60 and any(ch.isalpha() for ch in t)


_IDENTITY_ROWS = ("name", "account alias", "address", "street", "city",
                  "state", "postal code", "zip", "country", "phone",
                  "email", "customer id", "client name", "holder",
                  "owner", "primary owner", "customer", "province",
                  "address 1", "address 2", "mailing address")
# IB `Account Information` fields whose value is NOT identity. Every
# other field's value is blanked: a fixed identity list let Legal Name,
# Joint Name, Master Name, Account Title, Beneficiary, Trustee, SIN,
# Tax ID, Telephone ... through with no REVIEW line (A2-0046, A2-0455).
# 'Account' / 'Accounts Included' hold ids, which get placeholders.
_IB_INFO_SAFE = ("account", "accounts included", "account type",
                 "customer type", "account capabilities", "capabilities",
                 "trading permissions", "base currency", "currency",
                 "account status", "status", "statement period", "period",
                 "platform", "field name")
# A comma-form identity line ('Name,Jane Sample'): the bilingual set of
# _IDENTITY_LABELS' name labels (A2-1390). Never applied to a column
# header row.
_HEADER_LINE = re.compile(
    r'^(\s*"?)((?:name|nom|nom du client|nom complet|full name|client'
    r'|client name|account holder|holder|titulaire|owner|primary owner'
    r'|customer|customer name|user|user name|payee|beneficiary'
    r'|b[ée]n[ée]ficiaire)\s*"?\s*[:,]\s*)',
    re.IGNORECASE)
# `"Account: 12345678 - Margin, Jane Sample"` (RBC): the text after the
# first comma of an Account: header line is the holder's name.
_ACCOUNT_HEADER_NAME = re.compile(
    r'^(\s*"?(?:account|acct)[^:\r\n"]{0,20}:[^,"\r\n]*,\s*)', re.IGNORECASE)

# Letters, accented ones included (Canada-first: Josée, Hélène, Côté).
_UP = "A-ZÀ-ÖØ-Þ"
_AL = "A-Za-zÀ-ÖØ-öø-ÿ"
# A capitalised name: 1-4 words, Title-case or UPPER, or initials.
_NAME_WORD = rf"(?-i:[{_UP}][{_AL}'’-]+|[{_UP}]\.?)"
_NAME_WORDS = _NAME_WORD + r"(?:[ ]+" + _NAME_WORD + r"){0,3}"
_NAME_AFTER = re.compile(
    r"(\b(?:initiated|requested|authori[sz]ed|ordered)\s+by\s+"
    r"|\b(?:beneficiary|payee|remitter|ordering customer|in favou?r of)\s*[:-]?\s*"
    r"|(?<![A-Za-z])(?-i:Mr|Mrs|Ms|Miss|Mx|Dr|MR|MRS|MS|MISS)\.?\s+)"
    r"(" + _NAME_WORDS + r")", re.IGNORECASE)
# "Wire from Jane Sample" / "E-TRANSFER TO JANE SAMPLE": 2-4 words, none
# of them statement vocabulary or a currency code (checked in code).
_NAME_FROM_TO = re.compile(
    r"(\b(?:wire|e-?transfer|interac|payment|transfer|deposit|withdrawal"
    r"|cheque|check|paid|sent|received|funds)\s+(?:from|to)\s+)"
    r"(" + _NAME_WORD + r"(?:[ ]+" + _NAME_WORD + r"){1,3})",
    re.IGNORECASE)

# Canada Post alphabet: no D F I O Q U anywhere, no W Z as first letter.
# Not inside a longer hyphenated / alphanumeric token.
_POSTAL = re.compile(
    r"(?<![A-Za-z0-9-])[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z][ -]?\d"
    r"[ABCEGHJ-NPRSTV-Z]\d(?![A-Za-z0-9-])")
# A US "City, ST 12345" / "City, ST 12345-6789" line (USPS state and
# territory codes). A bare ZIP is only redacted after a state code: a
# lone 5-digit number is an amount or a quantity far more often.
_US_STATES = ("AL|AK|AZ|AR|CA|CO|CT|DE|DC|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME"
              "|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA"
              "|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|AS|GU|MP|PR|VI|AA|AE"
              "|AP")
_US_ZIP_LINE = re.compile(
    r"(?<![\w-])(?:(?-i:[A-Z][A-Za-z.'’-]*)(?:[ ](?-i:[A-Z][A-Za-z.'’-]*))"
    r"{0,3},?\s+)?(?-i:(?:" + _US_STATES + r"))\s+\d{5}(?:-\d{4})?"
    r"(?![\w-])")
_PHONE = re.compile(
    r"(?<![\w.+-])(?:\+?1[ .-]?)?(?:\(\d{3}\)[ ]?|\d{3}[ .-])\d{3}[ .-]\d{4}(?![\w-])")
_PHONE_CTX = re.compile(
    r"(\b(?:phone|tel|telephone|mobile|cell|fax)\b\.?\s*(?:#|no\.?|number)?\s*[:#]?\s*)"
    r"(\+?[\d][\d ().-]{8,16}\d)", re.IGNORECASE)
_STREET_SUFFIX = (r"street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|court|crt"
                  r"|crescent|cres|lane|ln|way|place|terrace|terr|parkway|pkwy"
                  r"|highway|hwy|circle|cir|square|sq|trail|trl|sideroad|rue"
                  r"|chemin|route|rte|grove|gardens|gdns|heights|hts|mews")
# A unit prefix / suffix joins the street only through a hyphen or a
# comma FOLLOWED BY A SPACE ("<n> <Name> St, Unit <u>"): a bare comma is a
# CSV delimiter, and matching across it swallowed the next field and
# shifted every later column (S036-15).
_STREET = re.compile(
    r"(?<![\w.-])(?:(?:unit|apt|suite|ste)\.?[ \t]*#?[ \t]*\w+"
    r"(?:[ \t]*-[ \t]*|[ \t]*,[ \t]+|[ \t]+))?"
    r"\d{1,6}[A-Za-z]?(?:-\d{1,6})?\s+(?:(?-i:[A-Z][A-Za-z'’.-]*)\s+){1,4}"
    r"(?:" + _STREET_SUFFIX + r")\b\.?"
    r"(?:\s+(?:N|S|E|W|NE|NW|SE|SW|North|South|East|West)\b\.?)?"
    r"(?:(?:[ \t]*,[ \t]+|[ \t]+)(?:unit|apt|suite|ste|#)\.?[ \t]*#?[ \t]*\w+"
    r"|[ \t]*#[ \t]*\w+)?", re.IGNORECASE)
# French order (Québec): number, the generic word first and lower-case,
# then the capitalised name — "1234 rue Saint-Denis", "55 boulevard de
# la Concorde", "10, chemin du Lac".
_STREET_FR = re.compile(
    r"(?<![\w.-])(?:(?:app|apt|bureau|unit|suite)\.?[ \t]*#?[ \t]*\w+"
    r"(?:[ \t]*-[ \t]*|[ \t]*,[ \t]+))?"
    r"\d{1,6}[A-Za-z]?(?:-\d{1,6})?\s*,?\s+"
    r"(?:rue|avenue|av|boulevard|boul|bd|chemin|ch|route|rte|rang|place"
    r"|mont[ée]e|c[ôo]te|all[ée]e|impasse|promenade|croissant|terrasse"
    r"|carr[ée]|autoroute|ruelle|quai|square)\.?\s+"
    r"(?:(?:de\s+la|de\s+l['’]|de|du|des|la|le|les|l['’]|d['’])\s*)?"
    rf"(?-i:[{_UP}][\w'’.-]*)(?:[ -](?-i:[{_UP}][\w'’.-]*)){{0,3}}"
    r"(?:(?:[ \t]*,[ \t]+|[ \t]+)(?:app|apt|bureau|unit|suite|#)\.?[ \t]*#?"
    r"[ \t]*\w+)?",
    re.IGNORECASE)
_PO_BOX = re.compile(r"\b(?:P\.?\s*O\.?\s*Box|Postal Box)\s*#?\s*\d+", re.IGNORECASE)
_SIN_SEP = re.compile(r"(?<![\d-])\d{3}([ -])\d{3}\1\d{3}(?![\d-])")
# After a label, any separator form: a SIN 3-3-3 and an SSN 3-2-4 with
# spaces, dashes, dots or none (a dotted SIN or a spaced / dotted SSN
# were kept, A2-1389).
_SIN_CTX = re.compile(
    r"(\b(?:SIN|S\.I\.N\.?|NAS|social insurance(?: number)?|SSN|TIN|tax id)\b\s*[:#]?\s*)"
    r"(\d{3}([ .-]?)\d{3}\3\d{3}|\d{3}([ .-]?)\d{2}\4\d{4})(?![\d.-]?\d)",
    re.IGNORECASE)
# The label in its own CSV cell, the value in the next one, no colon:
# 'SIN,046…', 'Phone,416…', '"Tax ID","078…"', or both inside one
# quoted cell ('"SIN,046…"') (A2-0456). The label must START the line
# (or the quoted cell): a ticker cell mid-row ('…,USD,QZT,1000.0000')
# is not a label. A date is never a value; digit counts are checked in
# _redact_contact.
_LABEL_NUM_WORDS = (r"(?:(sin|s\.i\.n\.?|nas|ssn|tin|tax id"
                    r"|social insurance(?: number)?)"
                    r"|phone|tel|telephone|mobile|cell|fax)")
_LABEL_NUM_VALUE = (r"(?!\d{4}-\d{2}-\d{2}(?!\d))(\+?\d[\d ().-]{7,16}\d)")
_LABEL_CELL_NUM = re.compile(
    r'(^[ \t]*"?[ \t]*' + _LABEL_NUM_WORDS
    + r'[ \t]*"?[ \t]*,[ \t]*"?[ \t]*)' + _LABEL_NUM_VALUE
    + r'(?=[ \t]*"?[ \t]*(?:,|\r?$))', re.IGNORECASE)
_QUOTED_LABEL_NUM = re.compile(
    r'((?:^|,)[ \t]*"[ \t]*' + _LABEL_NUM_WORDS + r'[ \t]*[:,]?[ \t]*)'
    + _LABEL_NUM_VALUE + r'(?=[ \t]*")', re.IGNORECASE)
# A US address split across cells: 'Springfield,IL,62704' — the
# capitalised city, the state code and the ZIP each a whole cell
# (A2-0763).
_US_ZIP_CELLS = re.compile(
    r'^[ \t]*"?(?-i:[A-Z][A-Za-z.\'’-]*)(?:[ ](?-i:[A-Z][A-Za-z.\'’-]*)){0,3}"?'
    r'[ \t]*,[ \t]*"?(?-i:(?:' + _US_STATES + r'))"?[ \t]*,[ \t]*'
    r'"?\d{5}(?:-\d{4})?"?[ \t]*,*[ \t]*$')
_SSN = re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])")

# Crypto wallets and transaction ids (pseudonymised, stable per value).
# The un-prefixed base58 shapes (XRP r…, Tron T…, Litecoin L…/M…,
# Solana's bare 32-44) are taken only when _plausible_wallet agrees
# (mixed case and a digit), so a long upper-case word is never one
# (2026-10 security review M4).
_B58 = "1-9A-HJ-NP-Za-km-z"
_WALLET = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"(?:bc1|tb1|ltc1)[ac-hj-np-z02-9]{11,87}"                    # bech32
    r"|(?:BC1|TB1|LTC1)[AC-HJ-NP-Z02-9]{11,87}"                   # BECH32 (A2-0452)
    r"|(?:addr1|stake1)[ac-hj-np-z02-9]{40,110}"                  # Cardano
    r"|0x[0-9a-fA-F]{40}(?![0-9a-fA-F])"                          # EVM
    r"|[13][a-km-zA-HJ-NP-Z1-9]{25,34}"                           # base58 BTC
    rf"|[rTLM][{_B58}]{{24,34}}"                                  # XRP/Tron/LTC
    rf"|[{_B58}]{{32,44}}"                                        # Solana
    r")(?![A-Za-z0-9])")
# What still looks like an address after the patterns above: 25+
# base58 characters, or a bech32 string (hrp + '1' + data) — listed
# for REVIEW, never replaced (a wallet of a chain taxjson has no
# pattern for).
_WALLETISH = re.compile(
    rf"(?<![A-Za-z0-9])(?:[{_B58}]{{25,}}"
    r"|[a-z]{1,10}1[ac-hj-np-z02-9]{25,})(?![A-Za-z0-9])")
_BECH32 = re.compile(r"(?:bc1|tb1|ltc1)[ac-hj-np-z02-9]{11,87}", re.IGNORECASE)
_TXID = re.compile(
    r"(?<![A-Za-z0-9-])(?:"
    r"0x[0-9a-fA-F]{64}"                                          # EVM tx hash
    r"|[0-9a-fA-F]{64}"                                           # BTC txid
    r"|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"  # UUID
    r"|[A-Z0-9]{6,7}-[A-Z0-9]{5}-[A-Z0-9]{6}"                     # Kraken txid/refid
    r"|[0-9a-f]{24}"                                              # Coinbase id
    r")(?![A-Za-z0-9-])")
_TXID_COLS = ("txid", "refid", "ref id", "ordertxid", "postxid", "tx id",
              "txhash", "tx hash", "transaction hash", "hash",
              "transaction id", "transaction_id", "transactionid")

# Free text the review pass reads: these columns, and preamble lines.
_FREE_TEXT_COLS = ("description", "notes", "note", "memo", "comment",
                   "comments", "details", "remarks", "payee", "narrative",
                   "particulars", "security description",
                   "transaction description", "activity description")
_REVIEW_NAME = re.compile(
    r"(?-i:(?<![\w])[" + _UP + r"][a-zß-öø-ÿ]+(?:\s+[" + _UP + r"]\.)?\s+["
    + _UP + r"][a-zß-öø-ÿ]+(?![\w]))")
_REVIEW_DIGITS = re.compile(r"(?<![A-Za-z0-9.])\d{7,}(?![A-Za-z0-9])")
# Words that make a capitalised phrase NOT a person's name (preamble
# lines, the review pass). Lower-case; compared case-insensitively.
_VOCAB = frozenset("""
a account accounts accrual ach bill deposited disbursement eft initiated
interac payroll accruals acquisition action actions activity
adjustment adjustments all amount and annual as assigned at balance bank
base bond bonds borrow bought broker brokerage brokers buy by call canada
canadian capital card cash change client code commission company confirmation
contribution corp corporate credit currency data date debit deposit deposits
details direct distribution dividend dividends dollar dollars electronic etf
exchange exercise exercised expired export fee fees field for foreign from fund
funds gross group header history holdings in income inc index information
interactive interest investing investment investments journal lending lieu
limit limited loan long ltd margin market monthly net new of on online option
options order ordinary other paid payment per period portfolio price quarterly
realized received reinvestment report return rrsp resp rrif securities
security sell settle settlement share shares short sold split spinoff statement
statements stock stocks summary tax tfsa the to total trade trades trading
transaction transactions transfer transfers unrealized value webull wire
withdrawal withdrawals withholding year questrade rbc direct fidelity schwab
kraken coinbase wealthsimple td ameritrade vanguard""".split())


class InputRefused(Exception):
    """Raised for input the redactor cannot safely handle (binary)."""


class Pseudonyms:
    """Wallet and transaction-id pseudonyms of one invocation. Per-file
    tables restarted the counter in every file, so two Coinbase exports'
    distinct ids both became ...0001 (and taxjson-sort --dedup dropped a
    real trade) and a Kraken trades txid no longer equalled its ledger
    refid (A2-0454, A2-0766) — the S036-18 fix shared account ids only."""

    def __init__(self) -> None:
        self.wallets: Dict[str, str] = {}
        self.txids: Dict[str, str] = {}
        # slips.toml broker_key values (a hash of a broker account).
        self.keys: Dict[str, str] = {}


# The review reason of an account id still in the copy (counted in
# Report.unreplaced too, so identity_counts leaves these lines out).
UNREPLACED_REASON = "an account id the redactor could not replace"


class Report:
    # Every kind of identity finding a Report records, with how a count
    # of it reads. identity_counts() walks this table and the
    # generate-parser privacy gate reads identity_counts(), so a new
    # kind is counted there too;
    # tests/features/generic_import/test_generate_parser_privacy_gate.py
    # fails when an attribute is in neither this table nor NOT_IDENTITY (GitHub #80:
    # the gate had its own list and missed identity rows and review).
    IDENTITY_KINDS = (
        ("accounts", "account id(s)"),
        ("unreplaced", "account id(s) the redactor could not replace"),
        ("name_ids", "account id(s) in the file name"),
        ("identity_rows", "identity row(s)/cell(s) (name, alias, address)"),
        ("names", "name(s)"),
        ("emails", "e-mail(s)"),
        ("phones", "phone(s)"),
        ("addresses", "address(es)"),
        ("postal_codes", "postal code(s)"),
        ("sins", "SIN(s)"),
        ("wallets", "wallet(s)"),
        ("broker_keys", "broker key(s)"),
        ("paths", "folder path(s) of this computer"),
        ("patterns", "private-denylist match(es)"),
        ("review", "line(s) the redactor could not classify"),
    )
    # Bookkeeping, not identity: transaction ids are pseudonymised but
    # name no person; the rest describe the run.
    NOT_IDENTITY = ("txids", "description_columns", "encoding", "notes",
                    "name_patterns", "known_ids", "pseudonyms", "stand_ins")

    def __init__(self) -> None:
        self.accounts: Dict[str, str] = {}      # original -> placeholder
        self.unreplaced: Dict[str, int] = {}    # original -> occurrences left
        self.identity_rows = 0
        self.emails = 0
        self.names = 0
        self.phones = 0
        self.postal_codes = 0
        self.addresses = 0
        self.sins = 0
        self.wallets: Dict[str, str] = {}       # original -> pseudonym
        self.txids: Dict[str, str] = {}
        self.patterns = 0
        self.broker_keys = 0
        # The line of each folder path of this computer replaced in a
        # project copy's prior-year record (redact_record_paths).
        self.paths: List[int] = []
        self.description_columns: List[str] = []
        self.review: List[Tuple[int, str]] = []  # (line number, reason)
        self.encoding = "utf-8"
        self.notes: List[str] = []
        # Compiled denylist / --also patterns, also applied to the
        # output FILE NAME (check-pii scans names too).
        self.name_patterns: List[re.Pattern] = []
        # original -> placeholder for every id of the whole invocation
        # (content and file names), so two files never share a
        # pseudonym (S036-18). Per-file when redact_text runs alone.
        self.known_ids: Dict[str, str] = {}
        self.pseudonyms = Pseudonyms()
        # Ids found only in the input's FILE NAME (an IB download is
        # named after the account): masked shapes, never the id.
        self.name_ids: List[str] = []
        # A redacted copy checked again (in_redacted_copy): the stand-ins
        # this redactor writes (9990 placeholders, pseudonyms, broker
        # keys) are redacted already, not findings (backlog TJ-0097).
        self.stand_ins = False

    def found_anything(self) -> bool:
        return bool(self.accounts or self.identity_rows or self.emails
                    or self.names or self.phones or self.postal_codes
                    or self.addresses or self.sins or self.wallets
                    or self.txids or self.patterns or self.name_ids
                    or self.broker_keys or self.paths)

    def identity_counts(self, placeholder: Callable[[str], bool] = lambda v: False
                        ) -> List[Tuple[int, str]]:
        """(count, label) of every IDENTITY_KINDS kind found — never a
        value. Ids for which `placeholder` is true (a redacted copy's
        9990 stand-ins) are not counted, and an unreplaced id's review
        line is counted once, under `unreplaced`."""
        out = []
        for attr, label in self.IDENTITY_KINDS:
            v = getattr(self, attr)
            if attr in ("accounts", "unreplaced"):
                n = sum(1 for k in v if not placeholder(k))
            elif attr == "review":
                n = len({ln for ln, why in v if why != UNREPLACED_REASON})
            else:
                n = v if isinstance(v, int) else len(v)
            if n:
                out.append((n, label))
        return out

    @staticmethod
    def masked(s: str) -> str:
        """Never the id: its shape and length only ('U + 8 digits')."""
        digits = sum(c.isdigit() for c in s)
        lead = re.match(r"[A-Za-z]*", s).group(0)
        return f"{lead + ' + ' if lead else ''}{digits} digits"


def _placeholder(orig: str, n: int) -> str:
    """Same shape as the original: letters and punctuation kept in place,
    the digit positions become a 9990-prefixed, zero-padded counter —
    the shape scripts/check-pii.sh recognises as synthetic."""
    digits = sum(c.isdigit() for c in orig)
    body = "9990" + str(n).zfill(max(digits - 4, 1))
    body = body[-digits:] if digits >= 5 else body
    it = iter(body)
    return "".join(next(it) if c.isdigit() else c for c in orig) if digits >= 5 \
        else orig.translate(str.maketrans("0123456789", "9999999999"))


def _pseudonym(orig: str, n: int) -> str:
    """Stable, same-shape stand-in for a wallet / transaction id: the
    type prefix (0x, bc1, the base58 version char) and every separator
    stay; each other letter or digit becomes a digit of a
    9990-prefixed counter — hex-valid, never a real address."""
    keep = 0
    low = orig.lower()
    for pre in ("0x", "bc1", "tb1", "ltc1", "addr1", "stake1"):
        if low.startswith(pre):
            keep = len(pre)
            break
    else:
        if _WALLET.fullmatch(orig) and orig[:1] in "13rTLM" \
                and len(orig) <= 35:
            keep = 1
    body_len = sum(c.isalnum() for c in orig[keep:])
    fill = ("9990" + str(n).zfill(max(body_len - 4, 1)))[-body_len:] if body_len else ""
    it = iter(fill)
    return orig[:keep] + "".join(next(it) if c.isalnum() else c
                                 for c in orig[keep:])


def _emails_found(line: str) -> int:
    """The e-mail addresses of `line`, the redactor's own stand-in
    (redacted@example.com: a copy checked again) not counted."""
    return sum(m.group(0).lower() != "redacted@example.com"
               for m in _EMAIL.finditer(line))


def _is_placeholder_id(v: str) -> bool:
    """An account id in the shape _placeholder writes: its digits a
    9990-prefixed counter (U9990001, 99900001, 9990-0002)."""
    d = re.sub(r"\D", "", v)
    return len(d) >= 5 and d.startswith("9990")


def _is_pseudonym(v: str) -> bool:
    """A wallet / transaction-id stand-in _pseudonym writes: after the
    kept prefix (0x, bc1 ..., a base58 version character) every letter
    or digit is a digit of a 9990-prefixed counter."""
    low = v.lower()
    keeps = [len(p) for p in ("0x", "bc1", "tb1", "ltc1", "addr1", "stake1")
             if low.startswith(p)] or [0]
    if v[:1] in "13rTLM":
        keeps.append(1)
    for k in keeps:
        body = "".join(c for c in v[k:] if c.isalnum())
        if len(body) >= 5 and body.isdigit() and body.startswith("9990"):
            return True
    return False


def in_redacted_copy(path: Path) -> bool:
    """Whether `path` is (in) a copy `tjs redact` wrote: a
    NAME.redacted.EXT file, or a file or folder inside a tree that
    holds its `.taxjson-redacted` marker. `--check` of such a copy takes
    the copy's own placeholders as redacted already (backlog TJ-0097)."""
    if path.is_file() and path.stem.endswith(".redacted"):
        return True
    try:
        here = path.resolve()
    except (OSError, RuntimeError):
        return False
    return any((d / TREE_MARKER).is_file()
               for d in ([here] if here.is_dir() else []) + list(here.parents))


def _plausible_wallet(v: str) -> bool:
    """A base58 match must look like an address (mixed case plus a
    digit), not a long upper-case word that happens to start with 1/3
    (or r / T / L / M, or Solana's bare base58)."""
    low = v.lower()
    if low.startswith(("0x", "bc1", "tb1", "ltc1", "addr1", "stake1")):
        return True
    body = v[1:]
    return (any(c.islower() for c in body) and any(c.isupper() for c in body)
            and any(c.isdigit() for c in body))


def _wallet_like(v: str) -> bool:
    """A _WALLETISH token that is not one of this redactor's stand-ins
    (a prefix kept, the rest 9990-counter digits): a bech32 string, or
    base58 mixing upper case, lower case and digits."""
    if "9990" in v and sum(c.isdigit() for c in v) >= len(v) - 6:
        return False
    if re.fullmatch(r"[a-z]{1,10}1[ac-hj-np-z02-9]{25,}", v):
        return True
    return (any(c.islower() for c in v) and any(c.isupper() for c in v)
            and any(c.isdigit() for c in v))


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _split(line: str, delim: str = ",") -> Optional[List[str]]:
    """The CSV cells of one line (`delim`: a tab- or semicolon-delimited
    table's, _redact_delimited_identity). A line the csv module refuses
    (a field over csv.field_size_limit()) used to return None, so its
    account column was never read and the id stayed in the copy while
    the report said every occurrence was replaced (R1-352): the limit is
    raised to the line's length, and anything else csv refuses is split
    on its unquoted commas."""
    try:
        rows = list(csv.reader(io.StringIO(line), delimiter=delim))
    except csv.Error:
        if len(line) >= csv.field_size_limit():
            csv.field_size_limit(len(line) + 1)
            return _split(line, delim)
        rows = [[_unquote(line[s:e]) for s, e in _field_spans(line, delim)]]
    return rows[0] if rows else []


# The rest of a quoted cell up to its closing quote (a line break in
# it included), else up to the line's end.
_IN_QUOTED_CELL = r'^(?:[^"]*(?=")|[^"\r\n]*)'
# A quoted cell open over more lines than this is read as a stray quote.
_RECORD_SPAN = 50
_PHYSICAL_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")
UNBALANCED_REASON = ("a quote opened and never closed: read line by line, "
                     "so a cell that spans lines may keep part of a name "
                     "or id")


def _open_quote_after(line: str, in_q: bool) -> bool:
    """Whether a quoted cell is still open at the end of `line`, by the
    csv module's rule: a quote opens a cell only at its start, and ""
    inside one is a quote."""
    start = not in_q
    i, n = 0, len(line)
    while i < n:
        ch = line[i]
        if in_q:
            if ch == '"':
                if i + 1 < n and line[i + 1] == '"':
                    i += 2
                    continue
                in_q = False
        elif ch == '"' and start:
            in_q = True
        start = ch == "," and not in_q
        i += 1
    return in_q


def _csv_records(text: str) -> Tuple[List[Tuple[int, str]], List[int]]:
    """(the records of `text`, each with the line it starts on; the
    lines whose quote never closes). A quoted cell that spans lines (a
    Description or an alias with a line break) is one record, as the
    csv module and the parsers read it: a line at a time, its account
    cell was never looked at, and a blanked alias left its second line
    and broke the row (backlog TJ-0414). A quote that never closes (or
    stays open over _RECORD_SPAN lines) cannot be told from a stray
    one: those lines are read one by one, and listed for review."""
    lines = _PHYSICAL_LINE.findall(text)
    records: List[Tuple[int, str]] = []
    unbalanced: List[int] = []
    cur: List[str] = []
    start, in_q = 1, False
    for no, ln in enumerate(lines, start=1):
        if not cur:
            start = no
        cur.append(ln)
        in_q = _open_quote_after(ln, in_q)
        if in_q and len(cur) < _RECORD_SPAN:
            continue
        if in_q:
            records += [(start + k, x) for k, x in enumerate(cur)]
            unbalanced.append(start)
            in_q = False
        else:
            records.append((start, "".join(cur)))
        cur = []
    if cur:
        records += [(start + k, x) for k, x in enumerate(cur)]
        unbalanced.append(start)
    return records, unbalanced


def _line_breaks(text: str) -> int:
    """The physical line breaks in `text` (\\r\\n, \\r or \\n)."""
    return len(re.findall(r"\r\n|\r|\n", text))


def _unquote(field: str) -> str:
    f = field.strip()
    if len(f) >= 2 and f[0] == f[-1] == '"':
        return f[1:-1].replace('""', '"')
    return field


def _is_date(v: str) -> bool:
    return bool(_DATE8.fullmatch(v) or _ISO_DATE.fullmatch(v))


def _is_id(v: str) -> bool:
    """An account-COLUMN value that is an id: 5+ characters, 5+ digits,
    letters/digits/hyphens, not a date."""
    v = v.strip()
    if _IB_ID.fullmatch(v):
        return True
    if _COL_ID.fullmatch(v) and sum(c.isdigit() for c in v) >= 5 and not _is_date(v):
        return True
    return False


def _is_phrase_id(v: str) -> bool:
    """An id found in free text after an account/transfer phrase: 7+
    characters with 5+ digits (a 5-digit quantity is not an id), not a
    date, and — when it has letters — upper-case (a word is not an id)."""
    if len(v) < 7 or sum(c.isdigit() for c in v) < 5 or _is_date(v):
        return False
    return not any(c.islower() for c in v)


def _is_broker_account(v: str) -> bool:
    """8 digits after a broker's name: an account number unless it is a
    real YYYYMMDD date."""
    if not re.fullmatch(r"\d{8}", v):
        return False
    try:
        datetime.strptime(v, "%Y%m%d")
        return not 1900 <= int(v[:4]) <= 2100
    except ValueError:
        return True


def _collect_ids(lines: List[str]) -> List[str]:
    ids: List[str] = []
    seen = set()

    def add(v: str, check: Callable[[str], bool] = _is_id) -> None:
        v = v.strip()
        # One account whatever its case: the replacement is
        # case-insensitive.
        if v and v.upper() not in seen and check(v):
            seen.add(v.upper()); ids.append(v)

    col_idx: Dict[str, List[int]] = {}
    for line in lines:
        for m in _IB_ID.finditer(line):
            add(m.group(0))
        # A lower-case IB id inside an HTML element id
        # (`tblaccountinformation_u1234567body`, A2-0762).
        if "<" in line:
            for m in re.finditer(r"(?:id|name|class)\s*=\s*\"[^\"]*\"",
                                 line, re.IGNORECASE):
                for t in _IB_ID_ANYCASE.finditer(m.group(0)):
                    add(t.group(0))
        for m in _ACCOUNT_PHRASE.finditer(line):
            add(m.group(2), _is_phrase_id)
        for m in _ACCOUNT_KEY.finditer(line):
            add(m.group(1))
        for m in _BROKER_ACCOUNT.finditer(line):
            add(m.group(1), _is_broker_account)
        cells = _split(line.rstrip("\r\n"))
        if not cells:
            continue
        low = [c.strip().lower() for c in cells]
        # `Account Number:,,,,<id>,` (Webull preamble): the id is
        # the next non-empty cell after the label cell.
        labelled = False
        for i, c in enumerate(cells):
            if _label_kind(c) == "account":
                nxt = next((v for v in cells[i + 1:] if v.strip()), "")
                if nxt:
                    add(nxt)
                labelled = True
        if labelled:
            continue
        if len(low) > 1 and low[1] == "header":               # IB sections
            col_idx[low[0]] = [i for i, c in enumerate(low) if _is_account_col(c)]
            continue
        if any(_is_account_col(c) for c in low) and "data" not in low[:2]:
            col_idx["__flat__"] = [i for i, c in enumerate(low) if _is_account_col(c)]
            continue
        if len(low) > 1 and low[1] == "data":
            for i in col_idx.get(low[0], []):
                if i < len(cells):
                    add(cells[i])
            if low[0] == "account information" and len(cells) > 3 \
                    and low[2] in ("account", "accounts included"):
                for tok in re.split(r"[,\s]+", cells[3]):
                    add(tok)
        else:
            for i in col_idx.get("__flat__", []):
                if i < len(cells):
                    add(cells[i])
    return ids


def _field_spans(body: str, delim: str = ",") -> List[Tuple[int, int]]:
    """(start, end) of each `delim`-separated field of one raw CSV line."""
    spans, start, in_q = [], 0, False
    for i, ch in enumerate(body):
        if ch == '"':
            in_q = not in_q
        elif ch == delim and not in_q:
            spans.append((start, i))
            start = i + 1
    spans.append((start, len(body)))
    return spans


def _replace_field(line: str, cells: List[str], idx: int, value: str,
                   delim: str = ",") -> str:
    """Replace one CSV field in the RAW line, leaving every other byte
    (quoting, spacing, line ending) as it was. The field is located by
    POSITION — the same text in an earlier cell (a holder's name in
    both a Subscriber and a Beneficiary column) must not be hit."""
    old = cells[idx]
    if not old:
        return line
    body = line.rstrip("\r\n")
    spans = _field_spans(body, delim)
    if len(spans) == len(cells):
        s, e = spans[idx]
        raw = body[s:e]
        lead = raw[:len(raw) - len(raw.lstrip())]
        rep = f'"{value}"' if raw.strip().startswith('"') else value
        return line[:s] + lead + rep + line[e:]
    # The field may or may not be quoted in the raw text; try both.
    for form in (f'"{old}"', old):
        pos = line.find(form)
        if pos >= 0:
            rep = f'"{value}"' if form.startswith('"') else value
            return line[:pos] + rep + line[pos + len(form):]
    return line


def compile_patterns(pats: List[str]) -> Tuple[List[re.Pattern], List[str]]:
    good, bad = [], []
    for p in pats:
        try:
            good.append(re.compile(p, re.IGNORECASE))
        except re.error as e:
            bad.append(f"{p!r}: {e}")
    return good, bad


def _name_line_kind(text: str) -> Optional[str]:
    """'name' for a line that is nothing but a person's name (2-5
    capitalised words, accented letters included, no statement
    vocabulary); 'mixed' when some — not all — of those words are
    statement vocabulary ("Bill Sample", "Jane Price": a name the
    redactor will not guess at, so the line goes to REVIEW); else None."""
    words = text.split()
    if not 2 <= len(words) <= 5 or ":" in text:
        return None
    vocab = 0
    for w in words:
        core = w.strip(".,'’-")
        if not core or not re.fullmatch(rf"[{_AL}][{_AL}'’.-]*", w.strip(",")):
            return None
        if not core[0].isupper():
            return None
        vocab += core.lower() in _VOCAB
    if not vocab:
        return "name"
    return "mixed" if vocab < len(words) else None


def _looks_like_name_line(text: str) -> bool:
    return _name_line_kind(text) == "name"


def _vocab_split(words: List[str]) -> Tuple[int, int]:
    """(statement-vocabulary words, words) of a candidate name."""
    n = sum(1 for w in words
            if w.lower() in _VOCAB or re.fullmatch(r"[A-Z]{3}", w))
    return n, len(words)


def _blank_cells(line: str) -> str:
    """Every non-empty field of the line becomes REDACTED; quoting,
    commas and the line ending stay."""
    cells = _split(line.rstrip("\r\n")) or []
    for i in range(len(cells)):
        if cells[i].strip():
            line = _replace_field(line, cells, i, "REDACTED")
            cells = _split(line.rstrip("\r\n")) or []
    return line


def _blank_preamble(records: List[Tuple[int, str]], preamble: int,
                    rep: "Report") -> Tuple[List[str], List[Tuple[int, str]]]:
    """(the copy's lines of the first `preamble` records, every cell
    REDACTED and counted as an identity row; the records after them).
    Those are the records no parse reads, a generic export's above its
    mapped header (generic.preamble_records; records, so a quoted cell
    the two readers split into lines otherwise counts alike): a holder's
    name or an account number there was kept when no `Label:` marked it
    (backlog TJ-2612)."""
    out = [_blank_cells(line) for _n, line in records[:preamble]]
    rep.identity_rows += sum(new != old for new, (_n, old) in zip(out, records))
    return out, records[preamble:]


def _pseudo(v: str, shared: Dict[str, str], mine: Dict[str, str]) -> str:
    """The invocation-wide pseudonym of `v` (recorded in this file's
    table for the report). A bech32 address is case-insensitive
    (BIP173): both spellings share one pseudonym, in the input's case."""
    key = v.lower() if _BECH32.fullmatch(v) else v
    if key not in shared:
        shared[key] = _pseudonym(key, len(shared) + 1)
    ph = shared[key]
    if key != v and v.isupper():
        ph = ph.upper()
    mine[key] = ph
    return ph


def _mapper(shared: Dict[str, str], mine: Dict[str, str],
            accept: Callable[[str], bool] = lambda v: True
            ) -> Callable[[re.Match], str]:
    def repl(m: re.Match) -> str:
        v = m.group(0)
        if not accept(v):
            return v
        return _pseudo(v, shared, mine)
    return repl


# An option's expiry right before a "house number": the number is the
# strike and the words after it the issuer ("CALL QZP 09/18/26 40 QZERO
# SQUARE ..." — Questrade's option description; "QZP 18SEP26 40 ..."),
# never a street address. Redacting it took the strike out of the
# description and the parser read the option as shares (a price x
# quantity mismatch stopped the copy's run).
_EXPIRY_BEFORE = re.compile(
    r"(?:\b\d{1,2}/\d{1,2}/\d{2,4}|\b\d{1,2}[A-Za-z]{3}\d{2,4})[ \t]+$")


def _sub_address(rx: re.Pattern, line: str) -> Tuple[str, int]:
    """`rx`'s street addresses in `line` replaced (and counted), except
    a match that starts right after an option's expiry date."""
    n = 0

    def sub(m: re.Match) -> str:
        nonlocal n
        if _EXPIRY_BEFORE.search(line, 0, m.start()):
            return m.group(0)
        n += 1
        return "REDACTED"
    return rx.sub(sub, line), n


# The words of _NAME_AFTER's party triggers: never a name themselves.
_NAME_TRIGGERS = frozenset(("beneficiary", "payee", "remitter", "ordering",
                            "customer"))


def _redact_contact(line: str, rep: Report, lineno: int = 0) -> str:
    """Phones, postal codes, street addresses, SIN/SSN, honorific /
    initiated-by names — anywhere on the line. A candidate name that
    mixes a statement word with other words ("FROM BILL SAMPLE") is
    kept but its line is listed for REVIEW."""
    line, k = _sub_address(_STREET, line)
    rep.addresses += k
    line, k = _sub_address(_STREET_FR, line)
    rep.addresses += k
    line, k = _PO_BOX.subn("REDACTED", line)
    rep.addresses += k
    def label_cell(m: re.Match) -> str:
        v = m.group(3)
        digits = sum(c.isdigit() for c in v)
        if re.fullmatch(r"\d+\.\d+", v):
            return m.group(0)                   # an amount, not a number
        if m.group(2):
            if digits != 9:
                return m.group(0)
            rep.sins += 1
        else:
            if not 10 <= digits <= 15:
                return m.group(0)
            rep.phones += 1
        return m.group(1) + "REDACTED"
    line = _LABEL_CELL_NUM.sub(label_cell, line)
    line = _QUOTED_LABEL_NUM.sub(label_cell, line)
    line, k = _PHONE_CTX.subn(lambda m: m.group(1) + "REDACTED", line)
    rep.phones += k
    line, k = _PHONE.subn("REDACTED", line)
    rep.phones += k
    line, k = _POSTAL.subn("REDACTED", line)
    rep.postal_codes += k
    line, k = _US_ZIP_LINE.subn("REDACTED", line)
    rep.postal_codes += k

    def sin_sep(m: re.Match) -> str:
        d = re.sub(r"\D", "", m.group(0))
        if _luhn_ok(d):
            rep.sins += 1
            return "REDACTED"
        return m.group(0)
    line = _SIN_SEP.sub(sin_sep, line)
    line, k = _SIN_CTX.subn(lambda m: m.group(1) + "REDACTED", line)
    rep.sins += k
    line, k = _SSN.subn("REDACTED", line)
    rep.sins += k

    mixed = []

    def decide(m: re.Match) -> str:
        if all(w.strip(".,") == "REDACTED"
               or w.strip(".,").lower() in _NAME_TRIGGERS
               for w in m.group(2).split()):
            # A copy's own stand-in, or a name replaced after its
            # trigger word ('WIRE TO BENEFICIARY REDACTED').
            return m.group(0)
        v, n = _vocab_split([w.strip(".") for w in m.group(2).split()])
        if v == 0:
            rep.names += 1
            return m.group(1) + "REDACTED"
        if v < n:
            mixed.append(True)
        return m.group(0)
    line = _NAME_AFTER.sub(decide, line)
    line = _NAME_FROM_TO.sub(decide, line)
    if mixed and lineno:
        rep.review.append((lineno, "a name-like phrase containing a "
                                   "statement word (not redacted)"))
    return line


# The currency codes an upper-case phrase of a statement is made of
# ("USD CAD"), never a name.
_CCY = frozenset("usd cad eur gbp jpy chf aud nzd hkd cny sgd mxn sek nok dkk "
                 "btc eth".split())
# Words of a security's name that a person's name does not carry: an
# upper-case run holding one is a description, not a name.
_SECURITY_WORDS = frozenset("""
adr ads ag all-equity balanced bancorp banks bitcoin canada cl class cdn co
covered digital emerging energy enhanced equity equal etn fin financial
gambit global gold growth hedged high holdings hldgs intl international
lp miners mining mgmt nv participation partners plc reit resources sa
silver sponsored sub svgs technologies technology tr uranium units unit
voting vtg weight yield ylt""".split())
_CAPS_WORD = re.compile(rf"[{_UP}][{_UP}'’-]*\.?,?")
# "Sample, Jane" / "SAMPLE, JANE Q": a whole cell that is a surname, a
# comma and a given name (and an initial).
_LAST_FIRST = re.compile(
    rf"[{_UP}][{_AL}'’-]+,[ \t]*[{_UP}][{_AL}'’-]+(?:[ \t]+[{_UP}]\.?)?")


def _caps_name(text: str) -> bool:
    """2-4 upper-case words standing alone ("JANE Q SAMPLE"): none of
    them statement vocabulary or a currency, at least two of 2+ letters,
    and not part of a longer upper-case phrase — a word run joined to a
    ticker, a number or punctuation ("ISHARES CORE S&P 500") is a
    security's description, not a name (2026-10 security review M5)."""
    seg: List[str] = []

    def judge(seg: List[str]) -> bool:
        if not 2 <= len(seg) <= 4 or not all(_CAPS_WORD.fullmatch(t)
                                             for t in seg):
            return False
        words = [t.strip(".,").lower() for t in seg]
        if any(w in _VOCAB or w in _CCY or w in _SECURITY_WORDS
               or w == "redacted" for w in words):
            return False
        return sum(len(w) >= 2 for w in words) >= 2

    for tok in text.split():
        if any(c.islower() for c in tok):
            if judge(seg):
                return True
            seg = []
        else:
            seg.append(tok)
    return judge(seg)


# "FROM SAM SAMPLE" / "TO SAM SAMPLE": free text that starts by naming
# the other party, with no verb before it (_NAME_FROM_TO needs "wire
# from", "transfer to" ...), and "from" is statement vocabulary, so the
# upper-case run was no name either (backlog TJ-0248). Listed for
# review only, never replaced: a description can start the same way.
_FROM_TO_NAME = re.compile(
    r"^\s*(?i:from|to)[ ]+(" + _NAME_WORD + r"(?:[ ]+" + _NAME_WORD
    + r"){1,3})(?![\w'’-])")


def _from_to_name(text: str) -> bool:
    """`text` starts with FROM / TO and 2-4 capitalised words, one of
    them at least not statement vocabulary, a currency or a security's
    word, two of 2+ letters (_FROM_TO_NAME)."""
    m = _FROM_TO_NAME.match(text)
    if not m:
        return False
    words = [w.strip(".,").lower() for w in m.group(1).split()]
    if "redacted" in words or sum(len(w) >= 2 for w in words) < 2:
        return False
    return any(w not in _VOCAB and w not in _CCY and w not in _SECURITY_WORDS
               for w in words)


# "TRANSFER IN FROM PLAN HOLDER JORDAN SAMPLEPERSON": a registered
# plan's party word, then 2-4 capitalised words. Listed for review, not
# replaced: a plan description can go on the same way (backlog TJ-0479).
_PARTY_NAME = re.compile(
    r"(?i:\b(?:annuitant|subscriber|beneficiar(?:y|ies)|holder|owner"
    r"|contributor|spouse|successor|titulaire|b[ée]n[ée]ficiaire"
    r"|souscripteur|rentier|cotisant))[ \t]*[:-]?[ \t]+("
    + _NAME_WORD + r"(?:[ ]+" + _NAME_WORD + r"){1,3})(?![\w'’-])")


def _party_name(text: str) -> bool:
    """`text` has a plan party's word followed by 2-4 capitalised
    words, one at least no statement vocabulary, currency or security
    word (_PARTY_NAME)."""
    for m in _PARTY_NAME.finditer(text):
        words = [w.strip(".,").lower() for w in m.group(1).split()]
        if "redacted" in words or sum(len(w) >= 2 for w in words) < 2:
            continue
        if any(w not in _VOCAB and w not in _CCY
               and w not in _SECURITY_WORDS for w in words):
            return True
    return False


def _review(lineno: int, text: str, where: str, rep: Report) -> None:
    for ph in (*rep.accounts.values(), *rep.wallets.values(), *rep.txids.values()):
        if ph in text:
            text = text.replace(ph, " ")
    reasons = []
    for m in _REVIEW_NAME.finditer(text):
        words = [w.strip(".").lower() for w in m.group(0).split()]
        if not any(w in _VOCAB for w in words):
            reasons.append("name-like words")
            break
    if not reasons:
        last_first = _LAST_FIRST.fullmatch(text.strip())
        if (last_first and not any(
                w.strip(".,").lower() in _VOCAB | _CCY
                for w in text.split())) or _caps_name(text):
            reasons.append("name-like words")
        elif _from_to_name(text):
            reasons.append("name-like words after FROM / TO")
        elif _party_name(text):
            reasons.append("name-like words after a plan holder's word")
    for m in _REVIEW_DIGITS.finditer(text):
        tok = m.group(0)
        if "9990" not in tok[:5] and not _DATE8.fullmatch(tok):
            reasons.append("a 7+ digit number")
            break
    if reasons:
        rep.review.append((lineno, f"{' and '.join(reasons)} in {where}"))


_ADDRESS_COLS = ("street", "street1", "street2", "street 1", "street 2",
                 "address", "address1", "address2", "address 1",
                 "address 2", "address line 1", "address line 2",
                 "addressline1", "addressline2", "city", "state",
                 "province", "country", "postalcode", "postal code",
                 "zip", "zipcode", "zip code", "county")
# Columns that make a header an address block (country/state alone do
# not: a trades file can carry an issuer country).
_ADDRESS_ANCHORS = ("street", "street1", "street 1", "address", "address1",
                    "address 1", "address line 1", "addressline1", "city",
                    "postalcode", "postal code", "zip", "zipcode",
                    "zip code")


def _name_review_cols(cells: List[str], low: List[str],
                      blanked: List[int]) -> List[Tuple[int, str]]:
    """'<x> Name' columns that are neither blanked nor a known non-person
    name ('Agent Name'): their values go through the REVIEW pass, so a
    person's name there is at least listed (A2-0764)."""
    return [(i, cells[i].strip()) for i, c in enumerate(low)
            if i not in blanked and _is_other_name(c)
            and c not in _FREE_TEXT_COLS]


def _identity_cols(low: List[str]) -> List[int]:
    """Header positions holding holder identity: alias columns always;
    a name column only beside an account or alias column; the address
    columns (Street2, City, State, Country ...) of a header that names
    an account and carries an address block — IB Flex
    AccountInformation, columnar or flat. Only the Field Name/Field
    Value layout was covered, so city, province and unit survived
    (S037-03)."""
    cols = [i for i, c in enumerate(low) if _is_person_col(c)]
    if (any(_is_holder_col(c) for c in low)
            or any(_is_account_col(c) for c in low)):
        cols += [i for i, c in enumerate(low) if c in _HOLDER_NAME_COLS]
        if any(c in _ADDRESS_ANCHORS for c in low):
            cols += [i for i, c in enumerate(low) if c in _ADDRESS_COLS]
    return sorted(set(cols))


# Column names of the exports taxjson reads (and their usual spellings):
# with the id, alias, holder, address, free-text and transaction-id
# columns above, what makes a row a flat CSV's header.
_COLUMN_WORDS = frozenset("""
date time datetime timestamp symbol ticker security instrument asset
quantity qty units shares amount price currency action type side total
value cost proceeds commission commissions fee fees net gross balance
status exchange market pair rate fx subtotal tax
""".split()) | frozenset((
    "trade date", "settlement date", "settle date", "transaction date",
    "process date", "activity date", "run date", "date/time",
    "net amount", "gross amount", "activity type", "account type",
    "transaction type", "security type", "asset type", "unit price",
    "price per share", "book value", "market value", "trade id",
    "order id", "exchange rate", "fx rate", "spot price", "realized",
    "withholding tax", "accrued interest", "cusip", "isin"))
# A cell that is data, not a column name: a number (an amount, a
# quantity, an id) or a date.
_DATA_CELL = re.compile(
    r"[-+(]?[$€£¥]?[ \t]*\d[\d,]*(?:\.\d*)?\)?%?"
    r"|\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}(?:[ T].*)?")


def _names_column(cell: str) -> bool:
    """`cell`, whole, names a column: a known export column, or an
    account-id / holder / party label. A holder word inside longer
    text ('WIRE TO BENEFICIARY JORDAN SAMPLEPERSON') is not one
    (backlog TJ-0479)."""
    c = cell.strip().strip('"').strip().lower()
    if not c or len(c) > 40 or len(c.split()) > 4:
        return False
    return (c in _COLUMN_WORDS or c in _HOLDER_NAME_COLS
            or c in _ADDRESS_COLS or _is_person_col(c) or _strong_column(c))


def _strong_column(cell: str) -> bool:
    """`cell`, whole and short, names a column one cell of which makes
    a row a header (an id, alias, holder, free-text or transaction-id
    column); a label such as `User` or `Name` does not (it starts an
    identity line: `User,<name>,<id>`)."""
    c = cell.strip().strip('"').strip().lower()
    if not c or len(c) > 40 or len(c.split()) > 4:
        return False
    return (c in _TXID_COLS or c in _FREE_TEXT_COLS or _is_holder_col(c)
            or _is_account_col(c))


def _is_identity_line(nonempty: List[str]) -> bool:
    """A line of an identity label word ('Name', 'Client', 'Account
    Holder' ...: `_HEADER_LINE`'s words) followed by cells that make up
    a person's name and name no column: 'Name,Jane,Sample'. Its
    digit-free cells passed `_is_flat_header`'s fallback, so the name
    was read as column names and kept (backlog TJ-0608)."""
    if len(nonempty) < 3:
        return False      # 'Name,Jane Sample': the two-cell rule's
    first = nonempty[0].strip().strip('"').strip()
    if not _HEADER_LINE.fullmatch(first + ","):
        return False
    rest = [c.strip().strip('"').strip() for c in nonempty[1:]]
    return (not any(_names_column(c) for c in rest)
            and _name_line_kind(" ".join(rest)) == "name")


def _is_flat_header(cells: List[str], nonempty: List[str],
                    width: Optional[int]) -> bool:
    """Whether a row (not IB's) is a flat CSV's column header. `width`:
    the cell count of the header in effect (None before the first).

    Never a row holding a number or a date, nor a row of `Label:`
    cells. Two cells: both must name columns ('AccountAlias,Symbol';
    'Name,Jane Sample' is an identity line). A row as wide as the
    header in effect is one of its data rows unless most of its cells
    name columns: a digit-free data row ('Sample Person,SYN.TO,
    Dividend') was read as a new header, and its alias kept (backlog
    TJ-0569). Otherwise, as before: three or more cells, one naming an
    id / alias / holder / free-text / transaction-id column (or two any
    column), or none holding a digit."""
    if len(nonempty) < 2 or any(_is_label_cell(c) for c in nonempty):
        return False
    if any(_DATA_CELL.fullmatch(c.strip().strip('"').strip())
           for c in nonempty):
        return False
    if _is_identity_line(nonempty):
        return False
    named = sum(_names_column(c) for c in nonempty)
    if len(nonempty) == 2:
        return named == 2
    if width is not None and len(cells) == width:
        return named >= 2 and 2 * named >= len(nonempty)
    return (named >= 2 or any(_strong_column(c) for c in nonempty)
            or all(not any(ch.isdigit() for ch in c) for c in nonempty))


# HTML statements (IB's .html reports): a label cell naming an identity
# field, then the value cell(s) — on the same line or the next ones.
_HTML_LABEL = re.compile(r"<t([dh])\b[^>]*>\s*([^<>]{1,60}?)\s*:?\s*</t\1>",
                         re.IGNORECASE)
# One value cell: anything but another cell or row boundary inside
# (inline tags like <b>…</b> are kept and their text redacted).
_HTML_VALUE = re.compile(
    r"\s*<td\b[^>]*>((?:(?!</?t[dhr]\b|</?table\b).)*?)</td>",
    re.IGNORECASE | re.DOTALL)
_HTML_TEXT = re.compile(r"(^|>)([^<]*[^<\s][^<]*)(?=<|$)")
_HTML_NOT_PERSONAL = ("country", "state", "province")


def _redact_html_identity(text: str, rep: "Report") -> str:
    """Every value cell after an identity label cell, up to the end of
    the row or the next label, has its text replaced — tags kept. Only
    the first plain-text cell was replaced, so a multi-cell address kept
    its city and province, a <b>name</b> was not replaced at all, and
    the label list missed SIN / Tax ID / Telephone / Legal Name (A2-0457,
    A2-0455, A2-0460)."""
    if "<td" not in text.lower():
        return text
    out: List[str] = []
    pos = 0
    for m in _HTML_LABEL.finditer(text):
        if m.start() < pos:
            continue
        label = " ".join(m.group(2).split()).lower()
        if (label in _HTML_NOT_PERSONAL or _is_account_col(label)
                or not _is_identity_label(label)):
            continue
        out.append(text[pos:m.end()])
        pos = m.end()
        hit = False
        while True:
            v = _HTML_VALUE.match(text, pos)
            if not v:
                break
            inner = v.group(1)
            plain = re.sub(r"<[^>]*>", "", inner).strip()
            if plain and (_is_identity_label(plain) or _is_account_col(plain)
                          or plain.lower() in _IB_INFO_SAFE):
                break                       # the next label/value pair
            if plain:
                new = _HTML_TEXT.sub(lambda t: t.group(1) + "REDACTED", inner)
                hit = hit or new != inner     # (a redacted copy: no hit)
                inner = new
            out.append(text[pos:v.start(1)] + inner + text[v.end(1):v.end()])
            pos = v.end()
        if hit:
            rep.identity_rows += 1
    out.append(text[pos:])
    return "".join(out)


def _id_pattern(orig: str) -> re.Pattern:
    """Where an account id is replaced — the SAME boundaries it was
    collected with. An IB id is found when it is followed by letters
    (`tblAccountInformation_U1234567Heading`), so it is replaced
    there too; other ids keep the strict boundary (not inside a longer
    token or a decimal). Case-insensitive: a lower-case copy of the
    id (`tblaccountinformation_u1234567body`, a description quoting
    `ab55500012`) was left in the copy while the report said every
    occurrence was replaced (A2-0762, A2-1386)."""
    if _IB_ID_ANYCASE.fullmatch(orig):
        return re.compile(r"(?<![A-Za-z0-9])" + re.escape(orig) + r"(?![0-9])",
                          re.IGNORECASE)
    return re.compile(r"(?<![A-Za-z0-9.])" + re.escape(orig)
                      + r"(?![A-Za-z0-9]|\.\d)", re.IGNORECASE)


class IdTable(dict):
    """An invocation's account ids, original -> placeholder, and
    `reserved`: the ids (upper case) found anywhere in what it copies,
    collected before any placeholder is handed out, so no id's
    placeholder is another of them (a project copy's sweep then
    rewrites no placeholder as an id; backlog TJ-0249)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.reserved: set = set()


def _known_placeholder(table: Dict[str, str], orig: str,
                       reserved: Iterable[str] = ()) -> str:
    """The invocation-wide placeholder of an id, matched
    case-insensitively (U1234567 and u1234567 are one account). A new
    one is never a placeholder already handed out nor ANOTHER id of the
    input: an original id, `reserved` (the ids of the text being
    redacted) or the table's own `reserved` (IdTable). Numbered from
    the count handed out, it was: an export holding U1234567 and
    U9990001 gave the first U9990001, and the second's replacement then
    rewrote it, so two accounts became one (backlog TJ-0249). The id
    itself may come out (a copy's U9990001 redacted again stays: the
    generate-parser gate passes a redacted sample)."""
    if orig in table:
        return table[orig]
    up = orig.upper()
    for k, v in table.items():
        if k.upper() == up:
            table[orig] = v
            return v
    taken = {v.upper() for v in table.values()} | (
        ({k.upper() for k in table}
         | {r.upper() for r in reserved}
         | {r.upper() for r in getattr(table, "reserved", ())}) - {up})
    n = len(set(table.values())) + 1
    ph = _placeholder(orig, n)
    for _ in range(100000):
        if ph.upper() not in taken:
            break
        n += 1
        nxt = _placeholder(orig, n)
        if nxt == ph:
            break           # a short id's one shape (all nines)
        ph = nxt
    table[orig] = ph
    return ph


def _id_subber(pairs: Iterable[Tuple[str, str]]
               ) -> Optional[Callable[[str], Tuple[str, Dict[str, int]]]]:
    """A function replacing every id of `pairs` (original, placeholder)
    in a text in ONE pass, each where _id_pattern finds it (longest id
    first at a position), returning the text and the count per id
    (upper case); None with no pairs. One id after another rewrote a
    placeholder that equals a later id (backlog TJ-0249)."""
    by_up: Dict[str, str] = {}
    for o, ph in pairs:
        by_up.setdefault(o.upper(), ph)
    if not by_up:
        return None
    rx = re.compile("|".join(
        f"(?:{_id_pattern(o).pattern})"
        for o in sorted(by_up, key=len, reverse=True)), re.IGNORECASE)

    def sub(text: str) -> Tuple[str, Dict[str, int]]:
        counts: Dict[str, int] = {}

        def one(m: "re.Match") -> str:
            k = m.group(0).upper()
            counts[k] = counts.get(k, 0) + 1
            return by_up[k]
        return rx.sub(one, text), counts
    return sub


_BROKER_KEY_RE = re.compile(
    r"""(?im)^(\s*(?:#\s*)?broker_key\s*=\s*)(["'])([0-9a-f]{10})\2""")


def _redact_broker_keys(text: str, rep: "Report") -> str:
    """slips.toml's `broker_key = "<10 hex>"` (a hash of the broker
    account, lib/slip_audit.broker_key), in a table or commented out:
    replaced by a stand-in, the same one for the same key across the
    copy (`0000000001` ...)."""
    keys = rep.pseudonyms.keys
    n = 0

    def sub(m: "re.Match") -> str:
        nonlocal n
        k = m.group(3).lower()
        if rep.stand_ins and k.startswith("000000"):
            return m.group(0)           # a copy's own stand-in key
        if k not in keys:
            keys[k] = f"{len(keys) + 1:010x}"
        n += 1
        return f"{m.group(1)}{m.group(2)}{keys[k]}{m.group(2)}"
    out = _BROKER_KEY_RE.sub(sub, text)
    rep.broker_keys += n
    return out


# The delimiters of a table that is not comma-separated: an Excel "Text
# (Tab delimited)" save, a CSV of a locale whose decimal mark is a comma.
_OTHER_DELIMITERS = ("\t", ";", "|")


def _redact_delimited_identity(text: str, rep: "Report"
                               ) -> Tuple[str, set, set]:
    """`text` with the identity cells (_identity_cols: an alias column,
    a name column beside an account or alias column, an address block)
    of each tab-, semicolon- or pipe-delimited table blanked, the line
    numbers of those tables' headers, and of all their lines (a line
    after the table, a footer's name, is the preamble rule's again:
    backlog TJ-1100). The rest of redact_text reads
    comma-separated cells, where such a row is one cell: its AccountAlias
    value was only listed for review, never replaced (backlog TJ-0569).
    A header is a line that splits into more cells by that delimiter
    than by commas, is a column header (_is_flat_header) and names an
    identity column; its table runs while a line has its cell count.
    Every other byte of the text is kept."""
    lines = _PHYSICAL_LINE.findall(text)
    headers = set()
    table_lines = set()
    delim: Optional[str] = None
    cols: List[int] = []
    width = 0
    for no, ln in enumerate(lines, start=1):
        body = ln.rstrip("\r\n")
        if delim is not None:
            cells = _split(body, delim) or []
            if len(cells) == width:
                hit = False
                for i in cols:
                    if cells[i].strip():
                        new = _replace_field(ln, cells, i, "REDACTED", delim)
                        hit = hit or new != ln
                        ln = new
                        cells = _split(ln.rstrip("\r\n"), delim) or []
                rep.identity_rows += hit
                lines[no - 1] = ln
                table_lines.add(no)
                continue
            delim = None                # the table ended
        commas = len(_split(body) or [])
        for d in _OTHER_DELIMITERS:
            if d not in body:
                continue
            cells = _split(body, d) or []
            nonempty = [c for c in cells if c.strip()]
            if len(cells) <= max(commas, 1) or not _is_flat_header(
                    cells, nonempty, None):
                continue
            idc = _identity_cols([c.strip().lower() for c in cells])
            if idc:
                delim, cols, width = d, idc, len(cells)
                headers.add(no)
                table_lines.add(no)
                break
    return "".join(lines), headers, table_lines


def redact_text(text: str, extra_patterns: Optional[List[str]] = None,
                known_ids: Optional[Dict[str, str]] = None,
                pseudonyms: Optional[Pseudonyms] = None,
                stand_ins: bool = False, preamble: int = 0
                ) -> Tuple[str, Report]:
    """Redact one export; its first `preamble` records, which no parse
    reads, blanked whole (`_blank_preamble`). `known_ids` (original ->
    placeholder) and `pseudonyms` (wallets, transaction ids) are
    shared by every file of one invocation: a value seen in an earlier
    file keeps its stand-in, and a new one gets the next number — two
    accounts' files used to both become U9990001 (S036-18), two files'
    distinct txids both ...0001 (A2-0454). `stand_ins`: the text is a
    redacted copy checked again — its own placeholders and pseudonyms
    stay, uncounted."""
    rep = Report()
    rep.stand_ins = stand_ins
    if known_ids is not None:
        rep.known_ids = known_ids
    if pseudonyms is not None:
        rep.pseudonyms = pseudonyms
    compiled, bad = compile_patterns(extra_patterns or [])
    rep.name_patterns = compiled
    for b in bad:
        rep.notes.append(f"pattern skipped (not a valid regex): {b}")
    text = _redact_html_identity(text, rep)
    text = _redact_broker_keys(text, rep)
    text, delimited_headers, delimited_lines = _redact_delimited_identity(
        text, rep)
    # One CSV record at a time: a quoted cell may span lines (TJ-0414).
    records, unbalanced = _csv_records(text)
    lines = [r for _n, r in records]
    kept = set()
    collected = _collect_ids(lines)
    for orig in collected:
        if stand_ins and _is_placeholder_id(orig):
            # The copy's own placeholder: kept as it is (and never
            # given to another id of the run).
            kept.add(orig.upper())
            rep.known_ids.setdefault(orig, orig)
            continue
        # Never a placeholder that is another id of this text
        # (backlog TJ-0249).
        rep.accounts[orig] = _known_placeholder(rep.known_ids, orig,
                                                collected)
    acct_upper = {a.upper() for a in rep.accounts} | kept
    ordered = list(rep.accounts.items())
    # Every id at once (longest first at a position, so a shorter id
    # that is a substring of a longer one cannot pre-empt it).
    sub_ids = _id_subber(ordered)
    alias_cols: Dict[str, List[int]] = {}
    txid_cols: Dict[str, List[int]] = {}
    free_cols: Dict[str, List[Tuple[int, str]]] = {}
    in_preamble = True
    # The cell count of the flat header in effect (_is_flat_header).
    flat_width: Optional[int] = None
    wallet_repl = _mapper(rep.pseudonyms.wallets, rep.wallets,
                          lambda v: _plausible_wallet(v) and not (
                              stand_ins and _is_pseudonym(v)))
    txid_repl = _mapper(rep.pseudonyms.txids, rep.txids,
                        lambda v: not (stand_ins and _is_pseudonym(v)))
    out, rest = _blank_preamble(records, preamble, rep)
    # The copy's line numbers (a blanked cell that spanned lines is one
    # line there): what the review list names.
    copy_line = 1 + sum(_line_breaks(x) for x in out)
    unbalanced_at = set(unbalanced)
    for (src_line, line) in rest:
        lineno = copy_line
        if src_line in unbalanced_at:
            rep.review.append((lineno, UNBALANCED_REASON))
        body = line.rstrip("\r\n")
        cells = _split(body)
        low = [c.strip().lower() for c in cells] if cells else []
        nonempty = [c for c in (cells or []) if c.strip()]
        is_ib_row = bool(low and len(low) > 1 and low[1] in ("header", "data"))
        header_row = False
        # A delimited table's own lines neither end the preamble rule nor
        # meet it (and a row's commas make it no flat header): a bare name
        # after the table is still blanked (the main loop has no alias
        # column for it, backlog TJ-1100).
        in_delimited = src_line in delimited_lines
        if low and len(low) > 1 and low[1] == "header":
            header_row = True
            if "description" in low[2:] and low[0] not in rep.description_columns:
                rep.description_columns.append(low[0])
            alias_cols[low[0]] = _identity_cols(low)
            txid_cols[low[0]] = [i for i, c in enumerate(low) if c in _TXID_COLS]
            free_cols[low[0]] = [(i, cells[i].strip()) for i, c in enumerate(low)
                                 if c in _FREE_TEXT_COLS]
            free_cols[low[0]] += _name_review_cols(cells, low, alias_cols[low[0]])
        elif (low and not is_ib_row and not in_delimited
              and _is_flat_header(cells, nonempty, flat_width)):
            # (A row of `Label:,value` pairs is never a header: four
            # digit-free cells were read as one, and the label pass
            # skipped them, A2-0765.)
            # A flat CSV's column header row: the table starts here.
            header_row = True
            flat_width = len(cells)
            in_preamble = False
            alias_cols["__flat__"] = _identity_cols(low)
            txid_cols["__flat__"] = [i for i, c in enumerate(low) if c in _TXID_COLS]
            free_cols["__flat__"] = [(i, cells[i].strip()) for i, c in enumerate(low)
                                     if c in _FREE_TEXT_COLS]
            for _i, _name in free_cols["__flat__"]:
                if _name not in rep.description_columns:
                    rep.description_columns.append(_name)
            free_cols["__flat__"] += _name_review_cols(cells, low,
                                                       alias_cols["__flat__"])
        elif src_line in delimited_headers:
            # A tab- / semicolon-delimited table's header: its identity
            # cells were blanked above (_redact_delimited_identity).
            header_row = True
        # 'Name,Jane,Sample' (backlog TJ-0608): identity, and still the
        # preamble (an address line may follow it).
        identity_line = (not is_ib_row and not header_row
                         and _is_identity_line(nonempty))
        if len(nonempty) >= 3 and not identity_line and not in_delimited:
            in_preamble = False
        sect = low[0] if is_ib_row else "__flat__"
        # Identity rows (IB Account Information) and alias columns.
        if (low and len(low) > 3 and low[0] == "account information"
                and low[1] == "data" and low[2] not in _IB_INFO_SAFE):
            # Every value cell: an unquoted multi-cell address kept its
            # city and province (A2-1391).
            hit = False
            for i in range(3, len(cells)):
                if cells[i].strip() and cells[i].strip().upper() not in acct_upper:
                    new = _replace_field(line, cells, i, "REDACTED")
                    # Counted only when something changed: a redacted
                    # copy's REDACTED is not a finding (GitHub #80).
                    hit = hit or new != line
                    line = new
                    cells = _split(line.rstrip("\r\n")) or []
            rep.identity_rows += hit
        elif low and not header_row:
            for i in alias_cols.get(sect, []):
                # Blanked unless it is a COLLECTED account id (which gets
                # its placeholder below): an id-SHAPED ZIP in a Zip
                # column was skipped as if it were one (A2-0763).
                if (i < len(cells) and cells[i].strip()
                        and cells[i].strip().upper() not in acct_upper):
                    new = _replace_field(line, cells, i, "REDACTED")
                    rep.identity_rows += new != line
                    line = new
                    cells = _split(line.rstrip("\r\n")) or []
            for i in txid_cols.get(sect, []):
                v = cells[i].strip() if i < len(cells) else ""
                if len(v) >= 6 and any(c.isdigit() for c in v) and not (
                        stand_ins and _is_pseudonym(v)):
                    ph = _pseudo(v, rep.pseudonyms.txids, rep.txids)
                    line = _replace_field(line, cells, i, ph)
                    cells = _split(line.rstrip("\r\n")) or []
        label_done = False
        if identity_line:
            # Every cell after the label word is the name (only the
            # first was replaced by the `_HEADER_LINE` pass); the label
            # stays.
            first = next(i for i, c in enumerate(cells) if c.strip())
            hit = False
            for j in range(first + 1, len(cells)):
                v = cells[j].strip()
                if v and v.upper() not in acct_upper:
                    new = _replace_field(line, cells, j, "REDACTED")
                    hit = hit or new != line
                    line = new
                    cells = _split(line.rstrip("\r\n")) or []
            rep.identity_rows += hit
            label_done = True
        elif cells and not is_ib_row and not header_row:
            # Every `Label:` cell of the row, wherever it sits: only the
            # first non-empty cell was looked at, so 'Account Number:,X,
            # Name:,Y' kept the name and 'Contact,Phone:,416…' the phone
            # (A2-0759, A2-0765). An identity label's value is every
            # non-empty cell up to the next `Label:` cell (a multi-cell
            # address), except a collected account id (replaced by its
            # placeholder below). An id-SHAPED phone or SIN after
            # 'Phone:' / 'SIN:' is blanked like any value (S037-08).
            i = 0
            while i < len(cells):
                if cells[i].strip() and _label_kind(cells[i]) == "identity":
                    label_done = True
                    hit = False
                    j = i + 1
                    while j < len(cells) and not _is_label_cell(cells[j]):
                        v = cells[j].strip()
                        if v and v.upper() not in acct_upper:
                            new = _replace_field(line, cells, j, "REDACTED")
                            hit = hit or new != line
                            line = new
                            cells = _split(line.rstrip("\r\n")) or []
                        j += 1
                    rep.identity_rows += hit
                    i = j
                    continue
                i += 1
        m = None if label_done or header_row else _HEADER_LINE.match(line)
        if m and not is_ib_row:
            rest = line[m.end():]
            if rest.startswith('"'):
                # A quoted CSV field (`"User","Jane Sample",...`).
                # (the whole cell, a line break in it included:
                # TJ-0414)
                new_rest = re.sub(r'^"(?:[^"]|"")*"', '"REDACTED"', rest,
                                  count=1)
            elif m.group(1).strip().endswith('"') and '"' not in m.group(2):
                new_rest = re.sub(_IN_QUOTED_CELL, "REDACTED", rest,
                                  count=1)
            else:
                new_rest = re.sub(r'^[^,\r\n]*', "REDACTED", rest, count=1)
            rep.identity_rows += new_rest != rest
            line = line[:m.end()] + new_rest
        m = _ACCOUNT_HEADER_NAME.match(line)
        if m and not is_ib_row and len(nonempty) <= 2:
            rest = line[m.end():]
            pat = (_IN_QUOTED_CELL if m.group(1).lstrip().startswith('"')
                   else r'^[^,\r\n]*')
            tail = re.match(pat, rest).group(0)
            if re.search(r"[A-Za-z]", tail) and tail.strip() != "REDACTED":
                line = line[:m.end()] + "REDACTED" + rest[len(tail):]
                rep.names += 1
        # Statement preamble (before the first table): a line that is a
        # bare name, or that carries a street address / postal code, is
        # identity in its entirety (name, street, "City, PROV <postal code>").
        # A US address split across cells ('Springfield,IL,62704'),
        # wherever it sits — three cells end the preamble (A2-0763).
        if not is_ib_row and not header_row and _US_ZIP_CELLS.match(body):
            new = _blank_cells(line)
            rep.postal_codes += new != line
            line = new
        elif (in_preamble and not in_delimited and not is_ib_row and nonempty
              and not identity_line):
            joined = " ".join(c.strip() for c in nonempty)
            kind = _name_line_kind(joined)
            if (kind == "name" or _STREET.search(joined)
                    or _STREET_FR.search(joined)
                    or _POSTAL.search(joined) or _PO_BOX.search(joined)
                    or _US_ZIP_LINE.search(joined)):
                new = _blank_cells(line)
                rep.identity_rows += new != line
                line = new
            elif kind == "mixed":
                rep.review.append((lineno, "name-like words (one of them a "
                                           "statement word) in a preamble line"))
        lowline = line.lower()
        if sub_ids and any(o.lower() in lowline for o, _ph in ordered):
            line = sub_ids(line)[0]
        if _EMAIL.search(line):
            rep.emails += _emails_found(line)
            line = _EMAIL.sub("redacted@example.com", line)
        line = _WALLET.sub(wallet_repl, line)
        line = _TXID.sub(txid_repl, line)
        if any(_wallet_like(m.group(0)) for m in _WALLETISH.finditer(line)):
            rep.review.append((lineno, "a wallet-like token (25+ base58 / "
                                       "bech32 characters) not replaced"))
        if not header_row:
            line = _redact_contact(line, rep, lineno)
        for pat in compiled:
            line, k = pat.subn("REDACTED", line)
            rep.patterns += k
        # Review pass: free text this line still carries.
        if not header_row:
            new_cells = _split(line.rstrip("\r\n")) or []
            if len([c for c in new_cells if c.strip()]) <= 2 and not is_ib_row:
                _review(lineno, " ".join(new_cells), "a free-text line", rep)
            else:
                for i, name in free_cols.get(sect, []):
                    if i < len(new_cells):
                        _review(lineno, new_cells[i], f"column {name!r}", rep)
        out.append(line)
        copy_line += _line_breaks(line)
    # Verify, never assume: any collected id still in the copy is
    # counted (and its lines listed for review) so the report cannot
    # claim a replacement it did not make.
    copy = "".join(out)
    low_copy = copy.lower()
    for orig in rep.accounts:
        o = orig.lower()
        hits = sorted({1 + _line_breaks(low_copy[:m.start()])
                       for m in re.finditer(re.escape(o), low_copy)})
        if hits:
            rep.unreplaced[orig] = low_copy.count(o)
            for n in hits:
                rep.review.append((n, UNREPLACED_REASON))
    return copy, rep


_BINARY_MAGIC = (
    (b"PK\x03\x04", "a ZIP container (.xlsx / .zip)"),
    (b"PK\x05\x06", "a ZIP container (.xlsx / .zip)"),
    (b"\xd0\xcf\x11\xe0", "an OLE file (old Excel .xls)"),
    (b"%PDF", "a PDF"),
)
_BINARY_EXT = (".xlsx", ".xlsm", ".xls", ".ods", ".numbers", ".pdf", ".zip")


def sniff_binary(raw: bytes, name: str = "") -> Optional[str]:
    """Why this input is not a text export, or None. Magic bytes first;
    then NUL bytes that are not UTF-16's every-other-byte pattern."""
    for magic, what in _BINARY_MAGIC:
        if raw.startswith(magic):
            return what
    if name.lower().endswith(_BINARY_EXT):
        return f"a {Path(name).suffix} file"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None
    head = raw[:4096]
    if b"\x00" in head:
        half = max(len(head) // 2, 1)
        even = sum(1 for b in head[0::2] if b == 0) / half
        odd = sum(1 for b in head[1::2] if b == 0) / half
        if not ((odd > 0.3 and even < 0.05) or (even > 0.3 and odd < 0.05)):
            return "binary data (NUL bytes that are not UTF-16 text)"
    return None


def decode_export(raw: bytes) -> Tuple[str, str, bytes]:
    """(text, encoding-name, bom-to-restore). UTF-16 with or without a
    BOM, else strict UTF-8 (BOM kept), else cp1252."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16", b""
    head = raw[:4096]
    if b"\x00" in head:
        enc = "utf-16-le" if head[1:2] == b"\x00" else "utf-16-be"
        return raw.decode(enc, errors="replace"), enc, b""
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    try:
        return raw[len(bom):].decode("utf-8"), "utf-8", bom
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252", b""


class DenylistError(Exception):
    """The private denylist cannot be used as given — the command must
    stop (exit 2, nothing written) rather than run without it."""


class DenylistMissing(DenylistError):
    """TAXJSON_PII_DENYLIST names a file that does not exist."""

    def __str__(self) -> str:
        return (f"TAXJSON_PII_DENYLIST names {self.args[0]}, which does "
                f"not exist")


class DenylistUnreadable(DenylistError):
    """The denylist exists but is not a readable UTF-8 text file (a
    directory, no permission, UTF-16, cp1252). Read as plain UTF-8
    with errors='replace', a BOM became part of the first pattern and a
    UTF-16 or cp1252 save matched nothing — the guard turned itself off
    without a word (A2-0045, A2-0158)."""


def loosen(pattern: str) -> str:
    """scripts/check-pii.sh's loosen(): every run of 4+ literal digits
    also matches with a space or dash between digits (1234 5678,
    1234-5678). Escapes, bracket expressions and {m,n} are copied
    verbatim, so the result is still a valid pattern."""
    out: List[str] = []
    run = ""
    i, n = 0, len(pattern)

    def flush() -> None:
        nonlocal run
        out.append(run[0] + "".join("[ -]?" + d for d in run[1:])
                   if len(run) >= 4 else run)
        run = ""
    while i < n:
        c = pattern[i]
        if c.isdigit() and c.isascii():
            run += c; i += 1; continue
        flush()
        if c == "\\":
            out.append(pattern[i:i + 2]); i += 2; continue
        if c == "[":
            j = i + 1
            if pattern[j:j + 1] == "^":
                j += 1
            if pattern[j:j + 1] == "]":
                j += 1
            while j < n:
                if pattern[j:j + 2] == "[:":
                    e = pattern.find(":]", j + 2)
                    if e >= 0:
                        j = e + 2; continue
                if pattern[j] == "]":
                    break
                j += 1
            out.append(pattern[i:j + 1]); i = j + 1; continue
        if c == "{":
            j = pattern.find("}", i)
            if j >= 0:
                out.append(pattern[i:j + 1]); i = j + 1; continue
        out.append(c); i += 1
    flush()
    return "".join(out)


def decode_denylist(raw: bytes, where: str) -> str:
    """The denylist's text: UTF-8, a leading BOM stripped. Anything else
    — UTF-16 (BOM or NUL-stuffed), cp1252, binary — raises
    DenylistUnreadable: decoding it with replacement characters
    silently disabled patterns (A2-0045, A2-0158). scripts/check-pii.sh
    reads the same file the same way."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in raw:
        raise DenylistUnreadable(
            f"denylist {where} is UTF-16 (or holds NUL bytes); save it as "
            f"UTF-8 text")
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise DenylistUnreadable(
            f"denylist {where} is not UTF-8 text (byte {e.start + 1}); "
            f"save it as UTF-8") from None


def load_denylist(path: Optional[str] = None) -> List[str]:
    """The private denylist's patterns, digit runs loosened exactly as
    check-pii.sh loosens them. FAILS CLOSED: a TAXJSON_PII_DENYLIST (or
    `path`) that names a missing file raises DenylistMissing, and a
    denylist (explicit or the default path) that is a directory,
    unreadable or not UTF-8 raises DenylistUnreadable — a guard must
    never weaken silently. Only an ABSENT default path means 'no
    denylist'."""
    explicit = path or os.environ.get("TAXJSON_PII_DENYLIST")
    from taxjson.lib.project_layout import user_config_dir
    p = Path(explicit or user_config_dir() / "pii-denylist")
    if not p.exists() and not p.is_symlink():
        if explicit:
            raise DenylistMissing(str(p))
        return []
    if not p.is_file():
        raise DenylistUnreadable(
            f"denylist {p} is not a file (a directory, a dangling link or "
            f"a device)")
    try:
        raw = p.read_bytes()
    except OSError as e:
        raise DenylistUnreadable(
            f"denylist {p} cannot be read: {e.strerror or e}") from None
    pats = []
    for ln in decode_denylist(raw, str(p)).splitlines():
        s = ln.strip()
        if s and not s.startswith("#"):
            pats.append(loosen(s))
    return pats


def redacted_name(src: Path, accounts: Dict[str, str],
                  patterns: Optional[List[re.Pattern]] = None,
                  known_ids: Optional[Dict[str, str]] = None) -> str:
    """The copy's file name: the content's ids get the content's
    placeholders, and an id that appears only in the name (IB names
    downloads after the account) gets the next one. The name-only ids
    are found on the ORIGINAL stem and every id is substituted in one
    pass — scanning after the substitution re-numbered the digits of
    the placeholder itself (U99900001 -> U99900002, R1-352)."""
    stem = _EMAIL.sub("redacted@example.com", src.stem)
    for pat in patterns or []:
        stem = pat.sub("REDACTED", stem)
    table = known_ids if known_ids is not None else dict(accounts)
    subs: Dict[str, str] = dict(accounts)
    for tok in name_only_ids(stem, accounts):
        subs[tok] = _known_placeholder(table, tok)
    if subs:
        # Case-insensitive, like the content (A2-0451): an IB download
        # saved as 'u1234567_2025.csv' kept the id in the copy's name.
        bykey = {o.upper(): ph for o, ph in subs.items()}
        alt = re.compile("|".join(re.escape(o) for o in sorted(
            subs, key=len, reverse=True)), re.IGNORECASE)
        stem = alt.sub(lambda m: bykey[m.group(0).upper()], stem)
    return f"{stem}.redacted{src.suffix}"


def name_only_ids(stem: str, accounts: Dict[str, str]) -> List[str]:
    """Account-id tokens of a file NAME that the content did not
    already supply: an IB id (any case) or an 8+ digit run that is not
    a YYYYMMDD date."""
    known = [o.upper() for o in accounts]
    found: List[str] = []
    for m in (list(_IB_ID_ANYCASE.finditer(stem))
              + list(re.finditer(r"(?<!\d)\d{8,}(?!\d)", stem))):
        tok = m.group(0)
        if (_DATE8.fullmatch(tok) or any(tok.upper() in o for o in known)
                or tok.upper() in (f.upper() for f in found)):
            continue
        found.append(tok)
    return found


def _detected(src: Path):
    """The run's detection of `src` (lib/brokerages/detect), or None when
    it cannot say (ambiguous, unreadable, a detector's own error): read
    once per file, for the preamble and the numbers check alike."""
    from taxjson.lib.brokerages.detect import detect
    try:
        return detect(src)
    except Exception:                                   # noqa: BLE001
        return None


def _preamble(src: Path, text: str, det) -> int:
    """The records above a generic export's header
    (generic.preamble_records), for a file the run reads with a mapping
    (`det`, detection's answer); 0 for a broker's own export, a folder's
    generic.toml or a signature beside it notwithstanding: its parser
    reads the lines above its header (Webull's account line), which the
    redactor's own rules then keep or replace."""
    if det is None or det.broker != "generic":
        return 0
    from taxjson.lib.brokerages import generic
    return generic.preamble_records(src, text)


def redact_file(src: Path, out_dir: Optional[Path], extra: List[str],
                check_only: bool, force: bool = False,
                known_ids: Optional[Dict[str, str]] = None,
                written: Optional[set] = None,
                pseudonyms: Optional[Pseudonyms] = None,
                stand_ins: bool = False
                ) -> Tuple[Optional[Path], Report]:
    """`known_ids` and `written` are shared by the files of one
    invocation: one pseudonym table, and no output path written twice
    — `--force` let a second account's copy (or a second
    `activity.csv`) silently replace the first (S036-18). `stand_ins`:
    `src` is a redacted copy checked again (redact_text)."""
    raw = src.read_bytes()
    why = sniff_binary(raw, src.name)
    if why:
        raise InputRefused(
            f"{src.name} is {why}, not a text export — nothing written. "
            f"Export CSV from the broker (or convert with "
            f"`taxjson-xlsx-to-csv`) and redact the CSV.")
    try:
        text, enc, bom = decode_export(raw)
    except UnicodeDecodeError as e:
        # A truncated UTF-16 file was a traceback that stopped the
        # batch (A2-1392).
        raise InputRefused(
            f"{src.name} starts with a UTF-16 byte-order mark but is not "
            f"valid UTF-16 (byte {e.start}: {e.reason}; a truncated "
            f"file?) — nothing written. Re-export it.") from None
    det = _detected(src)
    new, rep = redact_text(text, extra, known_ids, pseudonyms, stand_ins,
                           _preamble(src, text, det))
    # A denylisted string in the file NAME counts as a finding too.
    rep.patterns += sum(len(p.findall(src.stem)) for p in rep.name_patterns)
    # So does an account id that only the NAME carries: --check said
    # 'account ids: none found' and exited 0 while the write mode
    # renamed the copy (A2-0459).
    rep.name_ids = [Report.masked(t) for t in name_only_ids(src.stem, rep.accounts)
                    if not (stand_ins and _is_placeholder_id(t))]
    # An e-mail address in the NAME gets the content's stand-in; name-
    # like words there are said, never guessed at (backlog TJ-0481).
    rep.emails += _emails_found(src.stem)
    if _name_like_name(src.stem):
        rep.notes.append("the file name holds name-like words: rename "
                         "the copy by hand before sharing it")
    rep.encoding = enc
    if enc != "utf-8":
        rep.notes.append(f"input was {enc}; the copy is written as UTF-8 "
                         f"(the strict UTF-8 parsers would refuse the original — say so in the report)")
    why = numbers_changed(src, text, new, bool(bom), redacted_name(
        src, rep.accounts, rep.name_patterns, rep.known_ids), det) \
        if new != text else None
    if why:
        raise InputRefused(f"{src.name}: a number would change in the "
                           f"redacted copy — {why}; nothing written. "
                           + _NUMBERS_HINT)
    if check_only:
        return None, rep
    dst_dir = out_dir or src.parent
    if dst_dir.exists() and not dst_dir.is_dir():
        raise SystemExit(exit_text(f"tjs redact: --out {dst_dir} is not a directory"))
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / redacted_name(src, rep.accounts, rep.name_patterns,
                                  rep.known_ids)
    if written is not None and dst.resolve() in written:
        raise InputRefused(
            f"{src}: its redacted copy {dst} was already written by this "
            f"run from another input — nothing written. Redact the two "
            f"files into different --out folders (or rename one).")
    if dst.resolve() == src.resolve():
        raise SystemExit(exit_text(f"tjs redact: refusing to overwrite {src}"))
    if dst.is_symlink():
        raise SystemExit(exit_text(f"tjs redact: {dst} is a symlink — refusing to write through it"))
    if dst.exists() and not force:
        raise SystemExit(exit_text(f"tjs redact: {dst} exists (use --force to overwrite)"))
    # The checks above can be raced (a link planted after them): the
    # write itself never follows a symlink. A new copy is created with
    # O_CREAT | O_EXCL | O_NOFOLLOW (anything that appeared at the name
    # refuses); --force replaces the name through a temp file of its own
    # (lib/safe_write), never opening what is there (2026-10 security
    # review LOW g).
    from taxjson.lib import safe_write
    data = ("﻿" if bom else "") + new
    if force:
        safe_write.write_atomic(dst, data, encoding="utf-8", newline="")
    else:
        try:
            fd = os.open(str(dst), os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except FileExistsError:
            raise SystemExit(exit_text(
                f"tjs redact: {dst} appeared while redacting — "
                f"nothing written (use --force to overwrite)")) from None
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(data)
    if written is not None:
        written.add(dst.resolve())
    return dst, rep


def _parse_quiet(broker: str, path: Path) -> List[Dict[str, Any]]:
    """`path` read by the parser `broker` (its messages swallowed)."""
    import contextlib
    from taxjson.parsers.registry import parser_class
    # A bare parse, no sibling finder: numbers_changed writes each copy
    # alone in a folder of its own, so a sibling is in neither.
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        rows = parser_class(broker)().parse_file(path)
    return [r if isinstance(r, dict) else getattr(r, "__dict__", {})
            for r in rows]


def _number_diff(a: Any, b: Any, key: str = "") -> List[str]:
    """The fields of two parsed rows whose numbers differ (a number on
    one side only included); text (ids, names, descriptions) is not
    compared."""
    if isinstance(a, dict) or isinstance(b, dict):
        a = a if isinstance(a, dict) else {}
        b = b if isinstance(b, dict) else {}
        out: List[str] = []
        for k in list(a) + [k for k in b if k not in a]:
            out += _number_diff(a.get(k), b.get(k),
                                f"{key}.{k}" if key else str(k))
        return out
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if len(a) != len(b):
            return [key]
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += _number_diff(x, y, f"{key}[{i}]")
        return out

    def num(v: Any) -> bool:
        from decimal import Decimal
        return isinstance(v, (int, float, Decimal)) \
            and not isinstance(v, bool)
    if (num(a) or num(b)) and a != b:
        return [key]
    return []


class _Unreadable(Exception):
    """A text the parser refuses (numbers_changed)."""


def numbers_changed(src: Path, orig: str, text: str, bom: bool,
                    name: str, det) -> Optional[str]:
    """Why the redacted `text` of the export `src` (its text `orig`;
    the copy named `name`) would not book as the original does, or
    None: each is written alone in a temporary folder under `name` (the
    same context: a sibling file the parser would also read is in
    neither) and read by the parser the run uses (detected from `src`'s
    content), and every number of every row is compared — the row
    count, quantities, prices, amounts. Ids, names and descriptions may
    differ; numbers must not.
    An export no parser reads on its own (a generic mapping, a name-
    routed or undetected file, one the parser refuses as it is) is not
    checked. `det`: `src`'s detection (`_detected`; None: none)."""
    import tempfile
    if det is None:
        return None
    if not det.broker or det.broker == "generic" or det.positions \
            or det.how != "content":
        return None
    def parse(body: str) -> List[Dict[str, Any]]:
        with tempfile.TemporaryDirectory(prefix="taxjson-redact-") as d:
            from taxjson.lib import safe_write
            p = Path(d) / name
            with safe_write.open_new(p, encoding="utf-8",
                                     newline="") as fh:
                fh.write(("\ufeff" if bom else "") + body)
            try:
                return _parse_quiet(det.broker, p)
            except (Exception, SystemExit) as e:        # noqa: BLE001
                raise _Unreadable(" ".join(str(e).replace(
                    str(p), name).split()) or type(e).__name__) from None
    try:
        before = parse(orig)
    except _Unreadable:
        return None
    try:
        after = parse(text)
    except _Unreadable as e:
        return f"the parser refuses the redacted copy ({e})"
    if len(after) != len(before):
        return (f"the redacted copy reads as {len(after)} row(s), the "
                f"original as {len(before)}")
    for i, (a, b) in enumerate(zip(before, after), start=1):
        diff = _number_diff(a, b)
        if diff:
            what = " ".join(str(a.get(k) or "") for k in
                            ("date", "action", "symbol")).strip()
            return (f"row {i} of what the parser reads ({what}): "
                    f"{', '.join(diff)} changed")
    return None


_NUMBERS_HINT = ("A denylist / --also pattern, or a redaction heuristic, "
                 "matched part of a field the parser reads: narrow the "
                 "pattern, or report the row's shape (made-up values) as "
                 "a bug.")


_REVIEW_SHOWN = 25


def print_report(src: Path, dst: Optional[Path], rep: Report) -> None:
    """One file's report in the house layout (docs/output-style.md): the
    file and where its copy went, then what was found as indented lines
    wrapped at the house width, a note or a review list last."""
    from taxjson.lib.out import wrap

    def say(text: str, indent: str = "  ", hang: str = "    ") -> None:
        for ln in wrap(text, None, indent, hang):
            print(ln)
    shown_src = redacted_name(src, rep.accounts, rep.name_patterns,
                              rep.known_ids)
    # (only the `.redacted` it adds: a copy checked again keeps its own)
    shown_src = shown_src[:-len(".redacted" + src.suffix)] + src.suffix
    where = f" -> {dst}" if dst else " (check only)"
    say(f"{shown_src}{where}", "", "  ")
    if rep.accounts and rep.unreplaced:
        left = sum(rep.unreplaced.values())
        say(f"account ids: {len(rep.accounts)} distinct — {left} "
            f"occurrence(s) of {len(rep.unreplaced)} id(s) NOT replaced "
            f"(see REVIEW below; fix by hand or with --also)")
        for orig, ph in rep.accounts.items():
            _out.put(f"    {Report.masked(orig)} -> {ph}")
    elif rep.accounts:
        say(f"account ids: {len(rep.accounts)} distinct, every occurrence "
            f"replaced")
        for orig, ph in rep.accounts.items():
            _out.put(f"    {Report.masked(orig)} -> {ph}")
    else:
        say("account ids: none found")
    if rep.name_ids:
        say(f"account ids in the FILE NAME only: {len(rep.name_ids)} "
            f"({', '.join(rep.name_ids)}) — the copy's name gets a "
            f"placeholder")
    say(f"identity rows/cells (name/alias/address): {rep.identity_rows}")
    say(f"e-mail addresses: {rep.emails}")
    for label, n in (("names in free text", rep.names),
                     ("phone numbers", rep.phones),
                     ("postal codes", rep.postal_codes),
                     ("street addresses", rep.addresses),
                     ("SIN/SSN-shaped numbers", rep.sins),
                     ("wallet addresses (distinct, pseudonymised)", len(rep.wallets)),
                     ("transaction ids (distinct, pseudonymised)", len(rep.txids)),
                     ("denylist / --also matches", rep.patterns)):
        if n:
            say(f"{label}: {n}")
    from taxjson.lib.out import label as _label
    _info = _label("note", stream=sys.stdout)   # `Info: ` shown to a person
    for n in rep.notes:
        say(f"{_info}{n}")
    if rep.description_columns:
        say(f"{_info}free-text Description columns "
            f"({', '.join(rep.description_columns)}) may still name people: "
            f"read them before sharing.")
    if rep.review:
        say(f"REVIEW these lines of the copy before sharing — free text "
            f"the redactor could not classify ({len(rep.review)}):")
        for lineno, why in rep.review[:_REVIEW_SHOWN]:
            say(f"line {lineno}: {why}", "    ", "      ")
        if len(rep.review) > _REVIEW_SHOWN:
            _out.put(f"    … and {len(rep.review) - _REVIEW_SHOWN} more")


def _diag(kind: str, text: str, details=(), file=None) -> None:
    """`tjs redact: <kind>: ...` on stderr (lib/out.message)."""
    from taxjson.lib.out import emit
    emit(kind, text, prog="tjs redact", details=details, file=file)


# --------------------------------------------------------- project mode
# `tjs redact` with no FILE: the whole inputs/ folder of a project is
# copied to inputs_redact/ (or --out DIR) and every text file in the
# COPY is redacted; inputs/ is never written. Design (owner request,
# 2026-10-06):
#   * Every text file is copied redacted, whatever its kind (CSV, .tt,
#     .json / .toml sidecars, README.txt), so the copy is a complete
#     inputs tree `tjs run` can parse. Binary files (.xlsx, .pdf,
#     .zip ...) are NOT copied — the redactor cannot read them, so it
#     cannot vouch for them — and each one is named in a Warning to
#     review by hand. Hidden files and Office lock files (which the run
#     never reads) are left out; a symlinked FILE is read through (the
#     run reads it too) and written as a regular file; a symlinked
#     FOLDER is not followed.
#   * Ids are consistent across the whole tree: one placeholder table
#     for every file (and file name), and a final sweep replaces an id
#     collected in one file wherever it appears in another (a .tt
#     comment, a sends.json). An id the project's taxjson.toml holds
#     (`account`, `broker_accounts`, `query_id`: config_ids) joins that
#     table, so it is replaced even where no export names it.
#   * A year folder's own settings files (taxjson.toml, ticker.map,
#     tobase.map) are not exports: redact_project_text replaces their
#     ids, e-mail addresses and denylist / --also matches, and the
#     contact details of their comments, never reading a rule line as
#     a row; the copied taxjson.toml must read as TOML, or nothing is
#     written (GitHub #22, #26).
#   * The close-year record a year folder's estimate carries from is
#     copied to prior/<name> (backlog TJ-0581), redacted as the settings
#     files are and each string of it naming a folder of this computer
#     (the home folder, a person's name in a path) replaced:
#     redact_record_paths (backlog TJ-0700). It must read as JSON.
#   * File and folder NAMES that carry an account id (IB names
#     downloads after the account) get the same placeholder as the
#     content; names stay unique (`-2` ...). The old -> new map is
#     printed on the console only, never written into the copy.
#   * The copy is built in a fresh temporary sibling folder and renamed
#     into place. An existing copy is replaced only with --force, and
#     only when it is a folder this command made (it holds the
#     `.taxjson-redacted` marker, a fixed text with no ids) — never a
#     symlink, never a folder that holds or sits inside inputs/. The old
#     copy is not kept: it is moved aside, the new one renamed in, then
#     the old one deleted.
TREE_DEFAULT = "inputs_redact"
TREE_MARKER = ".taxjson-redacted"
_MARKER_TEXT = (
    "This folder is a copy of a taxjson inputs/ folder made by "
    "`tjs redact`.\n"
    "Account numbers, names and contact details it recognised are "
    "replaced by placeholders.\n"
    "It is pattern-based, not a guarantee: review every file before "
    "sharing it.\n")
# A token a wallet / transaction-id pseudonym is looked up by in the
# cross-file sweep.
_SWEEP_TOKEN = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")


class _TreeFile:
    """One file of inputs/: its path relative to inputs/, and what was
    done with it (text + report, or why it is skipped)."""

    def __init__(self, rel: Path, src: Optional[Path] = None) -> None:
        self.rel = rel
        # The file read (None: the inputs folder / rel).
        self.src = src
        self.text: Optional[str] = None
        self.bom = b""
        self.rep: Optional[Report] = None
        self.skip: Optional[str] = None
        self.swept = 0
        # An export's text before redaction (its numbers are checked).
        self.orig: Optional[str] = None
        # Its detection (`_detected`), read once for both checks.
        self.det: Any = None


def _inside(p: Path, folder: Path) -> bool:
    """Whether `p` resolves to a place inside `folder`."""
    try:
        p.resolve(strict=True).relative_to(folder.resolve())
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def _walk_inputs(src: Path, prefix: Optional[Path] = None,
                 inside: Optional[Path] = None
                 ) -> Tuple[List[Path], List[_TreeFile], int]:
    """(folders, files, hidden-entry count) of `src`, relative to it,
    sorted. Hidden entries and Office lock files are left out (the run
    never reads them); a symlinked folder is listed as a skipped file
    entry; a dangling link or a special file is skipped. `prefix`: the
    folder the entries go under in the copy (each file then records its
    source); `inside`: the folder a file link may point into (default
    `src`; a multi-year project's shared inputs: the folder holding the
    year folders — lib/project_layout)."""
    inside = inside or src
    dirs: List[Path] = []
    files: List[_TreeFile] = []
    hidden = 0

    def unreadable(e: OSError) -> None:
        # A folder os.walk cannot list was dropped without a word.
        tf = _TreeFile(Path(e.filename).relative_to(src)
                       if e.filename and Path(e.filename) != src
                       else Path("."))
        tf.skip = f"a folder that cannot be read ({e.strerror or e})"
        files.append(tf)
    for dirpath, dirnames, filenames in os.walk(src, onerror=unreadable,
                                                followlinks=False):
        here = Path(dirpath)
        rel_here = here.relative_to(src)
        keep = []
        for n in sorted(dirnames):
            if n.startswith("."):
                hidden += 1
                continue
            if (here / n).is_symlink():
                tf = (_TreeFile(prefix / rel_here / n, here / n)
                      if prefix is not None else _TreeFile(rel_here / n))
                tf.skip = "a symlinked folder (not followed)"
                files.append(tf)
                continue
            keep.append(n)
            dirs.append(rel_here / n if prefix is None
                        else prefix / rel_here / n)
        dirnames[:] = keep
        for n in sorted(filenames):
            if n.startswith((".", "~$")):
                hidden += 1
                continue
            p = here / n
            tf = (_TreeFile(prefix / rel_here / n, p) if prefix is not None
                  else _TreeFile(rel_here / n))
            if p.is_symlink() and not p.exists():
                tf.skip = "a symlink to a file that does not exist"
            elif p.is_symlink() and not _inside(p, inside):
                # Its target is not one of your exports: a link to a
                # private file elsewhere would land in the shared copy
                # (2026-10 security review LOW g).
                tf.skip = "a symlink to a file outside inputs/ (not followed)"
            elif not p.is_file():
                tf.skip = "not a regular file"
            files.append(tf)
    return dirs, files, hidden


def _component_name(name: str, is_file: bool, known_ids: Dict[str, str],
                    patterns: List[re.Pattern]) -> str:
    """One path component of the copy: denylist / --also matches become
    REDACTED, every id of the run's table found in it (and any IB id or
    8+ digit run that is not a date — an id only the name carries) its
    placeholder. The extension is kept."""
    stem, suffix = os.path.splitext(name) if is_file else (name, "")
    # An e-mail address gets the content's stand-in (backlog TJ-0481).
    stem = _EMAIL.sub("redacted@example.com", stem)
    for pat in patterns:
        stem = pat.sub("REDACTED", stem)
    subs: Dict[str, str] = {o: ph for o, ph in list(known_ids.items())
                            if _id_pattern(o).search(stem)}
    placeholders = {v.upper() for v in known_ids.values()}
    for tok in name_only_ids(stem, subs):
        # A placeholder already (a copy's name redacted again) stays.
        if tok.upper() not in placeholders:
            subs[tok] = _known_placeholder(known_ids, tok)
    if subs:
        bykey = {o.upper(): ph for o, ph in subs.items()}
        alt = re.compile("|".join(re.escape(o) for o in sorted(
            subs, key=len, reverse=True)), re.IGNORECASE)
        stem = alt.sub(lambda m: bykey[m.group(0).upper()], stem)
    return stem + suffix


def _name_like_name(stem: str) -> bool:
    """A file or folder name (without its extension) that holds
    name-like words, read as the review pass reads free text (`_`, `.`,
    `+` and `-` as spaces): 'Jordan Sampleperson - Questrade 2024'.
    Listed, never renamed: a guess would rename an account's folder
    (backlog TJ-0481)."""
    rep = Report()
    _review(1, re.sub(r"[_.+-]+", " ", stem), "a name", rep)
    return any("name-like" in why for _n, why in rep.review)


def _name_like_paths(names: Dict[Path, Path], dirs: List[Path]
                     ) -> List[Tuple[str, str]]:
    """(original, copy) relative paths, a folder's ending in `/`, of
    every entry whose own name in the copy holds name-like words
    (_name_like_name): each folder once, not each file in it."""
    folders = set(dirs)
    out = []
    for rel, new in names.items():
        part = new.name
        stem = part if rel in folders else os.path.splitext(part)[0]
        if _name_like_name(stem):
            end = "/" if rel in folders else ""
            out.append((rel.as_posix() + end, new.as_posix() + end))
    return sorted(out)


def _unique(name: str, is_file: bool, used: set) -> str:
    """`name`, or `<stem>-2<ext>`, `-3` ... — never a name already used
    in the folder (compared case-insensitively: the copy may be shared
    to a case-insensitive file system)."""
    stem, suffix = os.path.splitext(name) if is_file else (name, "")
    cand, k = name, 2
    while cand.lower() in used:
        cand = f"{stem}-{k}{suffix}"
        k += 1
    used.add(cand.lower())
    return cand


def _tree_names(dirs: List[Path], files: List[_TreeFile],
                known_ids: Dict[str, str], patterns: List[re.Pattern]
                ) -> Dict[Path, Path]:
    """Original relative path -> the copy's relative path, for every
    folder and every file that is copied. Names that do not change are
    placed first, so a renamed entry never takes an existing name."""
    entries: Dict[Path, List[Tuple[str, bool]]] = {}
    for d in dirs:
        entries.setdefault(d.parent, []).append((d.name, False))
    for f in files:
        if f.skip is None:
            entries.setdefault(f.rel.parent, []).append((f.rel.name, True))
    new_name: Dict[Path, str] = {}
    for parent, kids in entries.items():
        used: set = set()
        wanted = [(n, f, _component_name(n, f, known_ids, patterns))
                  for n, f in kids]
        for n, f, w in wanted:
            if w == n:
                new_name[parent / n] = _unique(w, f, used)
        for n, f, w in wanted:
            if w != n:
                new_name[parent / n] = _unique(w, f, used)
    out: Dict[Path, Path] = {}
    for rel in sorted(new_name, key=lambda p: len(p.parts)):
        parent = rel.parent
        out[rel] = (out[parent] if parent != Path(".") else Path(".")) \
            / new_name[rel]
    return out


def _tree_ids(decoded, dirs: List[Path], files: List["_TreeFile"],
              cfg: List[str]) -> set:
    """The ids (upper case) a project copy holds: each text's (as
    redact_text and redact_project_text collect them), each path
    component's (name_only_ids) and the configuration's id-shaped
    ones (IdTable.reserved)."""
    out = {v.upper() for v in cfg}
    for f, text, _enc in decoded:
        lines = [r for _n, r in _csv_records(text)[0]]
        out.update(v.upper() for v in _collect_ids(lines))
        out.update(v.upper() for v in _text_ids(text))
    for rel in list(dirs) + [f.rel for f in files]:
        for part in Path(rel).parts:
            out.update(t.upper() for t in name_only_ids(
                os.path.splitext(part)[0], {}))
    return out


def _sweep(files: List[_TreeFile], known_ids: Dict[str, str],
           pseudonyms: Pseudonyms) -> None:
    """Replace, in every copied text, any id the run collected anywhere
    (another file's account column, a file name) and any wallet /
    transaction id pseudonymised in another file: each file only knew
    its own ids, so an account number in a .tt comment, or a txid in
    sends.json, stayed in the copy."""
    ids = {}
    for o, ph in known_ids.items():
        if o == ph:
            continue                # a copy's own placeholder (TJ-0097)
        ids.setdefault(o.upper(), (o, ph))
    # Every id in one pass (backlog TJ-0249).
    sub_ids = _id_subber(ids.values())
    tokens = {k.lower(): v for k, v in pseudonyms.wallets.items()}
    tokens.update({k.lower(): v for k, v in pseudonyms.txids.items()})

    def tok(m: re.Match) -> str:
        ph = tokens.get(m.group(0).lower())
        if ph is None:
            return m.group(0)
        f.swept += 1
        return ph
    for f in files:
        if f.text is None:
            continue
        text = f.text
        if sub_ids:
            text, counts = sub_ids(text)
            f.swept += sum(counts.values())
        if tokens:
            text = _SWEEP_TOKEN.sub(tok, text)
        f.text = text


def _plural(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _file_counts(f: _TreeFile) -> str:
    """What was replaced in one file, counts only (never a value)."""
    parts = [_plural(n, one, many) for n, one, many in _count_items(f)]
    return ", ".join(parts) if parts else "nothing to redact"


def _count_items(f: _TreeFile) -> List[Tuple[int, str, str]]:
    """(count, singular, plural) of each kind replaced in one file, the
    nonzero ones, in report order."""
    rep = f.rep
    out: List[Tuple[int, str, str]] = []
    if rep.accounts:
        out.append((len(rep.accounts), "account id", ""))
    for n, one, many in (
            (rep.identity_rows, "identity row/cell", "identity rows/cells"),
            (rep.emails, "e-mail address", "e-mail addresses"),
            (rep.names, "name in free text", "names in free text"),
            (rep.phones, "phone number", ""),
            (rep.postal_codes, "postal code", ""),
            (rep.addresses, "street address", "street addresses"),
            (rep.sins, "SIN/SSN-shaped number", ""),
            (len(rep.wallets), "wallet address", "wallet addresses"),
            (len(rep.txids), "transaction id", ""),
            (rep.patterns, "denylist / --also match", "denylist / --also matches"),
            (rep.broker_keys, "slips.toml broker_key", ""),
            (len(rep.paths), "folder path of this computer",
             "folder paths of this computer"),
            (f.swept, "id found in another file", "ids found in other files")):
        if n:
            out.append((n, one, many))
    return out


def _tree_summary(text_files: List[_TreeFile], names) -> bool:
    """`tjs redact` (no FILE), default view: one line of totals, the
    free text to read as one line, a file whose account id was not
    replaced everywhere as one warning each. True when anything was
    found."""
    totals: Dict[str, List] = {}
    hit = 0
    review = []
    found = False
    for f in text_files:
        items = _count_items(f)
        hit += bool(items)
        for n, one, many in items:
            t = totals.setdefault(one, [0, many])
            t[0] += n
        shown = names[f.rel].as_posix()
        if f.rep.unreplaced:
            lines = [n for n, why in f.rep.review
                     if "could not replace" in why]
            _diag("warning", f"{shown}: "
                  f"{_plural(len(f.rep.unreplaced), 'account id')} not "
                  f"replaced everywhere — fix {_line_list(lines)} of the "
                  f"copy by hand or rerun with --also")
        rv = [n for n, why in f.rep.review if "could not replace" not in why]
        if rv:
            review.append(f"{shown} {_line_list(rv, 3)}")
        found = found or f.rep.found_anything() or bool(f.swept)
    parts = [_plural(n, one, many) for one, (n, many) in totals.items()]
    _diag("note", f"{hit} of {_plural(len(text_files), 'file')} redacted"
          + (f": {', '.join(parts)}" if parts else ""), file=sys.stdout)
    if review:
        _diag("warning", "read the copy's unclassified free text: "
              + review[0]
              + (f" +{len(review) - 1} more (--details)"
                 if len(review) > 1 else ""),
              file=sys.stdout)
    return found


def _line_list(nums: List[int], shown: int = 12) -> str:
    """`line 4` / `lines 4, 9 and 3 more`."""
    nums = sorted(set(nums))
    text = ", ".join(map(str, nums[:shown]))
    return ("line " if len(nums) == 1 else "lines ") + text + (
        f" and {len(nums) - shown} more" if len(nums) > shown else "")


def _replace_ok(dst: Path, inputs: Path) -> Optional[str]:
    """Why `dst` cannot receive the redacted tree, or None."""
    try:
        d, i = dst.resolve(), inputs.resolve()
    except (OSError, RuntimeError) as e:
        return f"{dst} cannot be resolved ({e})"
    if d == i or i in d.parents or d in i.parents:
        return (f"{dst} is inputs/ itself, inside it or holds it — the "
                f"redacted copy goes beside inputs/")
    return None


def _check_dest(dst: Path, inputs: Path, force: bool,
                shown: str = "") -> Optional[str]:
    """Why the tree cannot be written to `dst` (checked before any work,
    and again at the rename); `shown` names it in the message."""
    why = _replace_ok(dst, inputs)
    if why:
        return why
    shown = shown or str(dst)
    if dst.is_symlink():
        return f"{shown} is a symlink — refusing to write through it"
    if not os.path.lexists(dst):
        return None
    if not dst.is_dir():
        return f"{shown} exists and is not a folder"
    if not force:
        return f"{shown} exists (use --force to replace it)"
    if any(dst.iterdir()) and not (dst / TREE_MARKER).is_file():
        return (f"{shown} was not made by tjs redact (it has no "
                f"{TREE_MARKER} file) — move it away yourself")
    return None


def _write_tree(dst: Path, dirs: List[Path], files: List[_TreeFile],
                names: Dict[Path, Path], inputs: Path, force: bool) -> None:
    """Build the copy in a fresh temporary sibling of `dst`, then rename
    it into place (the old copy, with --force, moved aside first and
    deleted after). Every file is created new (lib/safe_write.open_new:
    O_EXCL | O_NOFOLLOW, owner-only) inside folders this run created."""
    import shutil
    import tempfile
    from taxjson.lib import safe_write
    parent = dst.parent
    parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{dst.name}.", suffix=".part",
                                dir=parent))
    try:
        for d in sorted(dirs, key=lambda p: len(p.parts)):
            os.mkdir(tmp / names[d], 0o700)
        for f in files:
            if f.skip is not None:
                continue
            with safe_write.open_new(tmp / names[f.rel], encoding="utf-8",
                                     newline="") as fh:
                if f.bom:
                    fh.write("﻿")
                fh.write(f.text)
        with safe_write.open_new(tmp / TREE_MARKER, encoding="utf-8") as fh:
            fh.write(_MARKER_TEXT)
        why = _check_dest(dst, inputs, force)
        if why:
            raise SystemExit(exit_text(f"tjs redact: {why}"))
        if os.path.lexists(dst):
            trash = Path(tempfile.mkdtemp(prefix=f".{dst.name}.",
                                          suffix=".old", dir=parent))
            os.rename(dst, trash / "old")
            try:
                os.rename(tmp, dst)
            except OSError:
                os.rename(trash / "old", dst)
                raise
            shutil.rmtree(trash, ignore_errors=True)
        else:
            os.rename(tmp, dst)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


# A year's own files the redacted copy of a multi-year project carries,
# beside its inputs/ and holdings/.
_PROJECT_FILES = (_PL.CONFIG, _PL.TICKER_MAP)

# Canada: the interlisted pairs (lib/tobase_map), a year's own file too.
_PROJECT_FILES += (_PL.TOBASE_MAP,)


def _abs(p: Path) -> str:
    """`p` absolute, its `..` resolved without following a link."""
    return os.path.abspath(p)


def _other_years_snapshots(root: Path) -> set:
    """The positions snapshots of a holdings folder every year shares
    (`holdings_dir = "../holdings"`) that the year does not compare
    (lib/holdings_dir `other_years_files`: one an account's `holdings`
    names stays), as absolute paths: the copy leaves them out as the
    year's `tjs sanity` does, and one note counts them (backlog
    TJ-5367)."""
    from taxjson.lib import holdings_dir as _HD
    out = {_abs(q) for q in _HD.other_years_files(root)}
    year = _PL._settings(root).year
    if out and isinstance(year, int):
        span = _HD.window_span(*_HD.window_of(root, year))
        _diag("note", f"{_plural(len(out), 'positions snapshot')} of other "
                      f"years left out of the copy ({year} compares those "
                      f"dated {span})", file=sys.stdout)
    return out


def _project_tree(root: Path, inputs: Path
                  ) -> Tuple[List[Path], List[_TreeFile], int]:
    """(folders, files, hidden count) of a multi-year project's year as
    one single-folder project: inputs/ (the shared folder, a file link
    allowed to point anywhere in the folder holding the years, then the
    year's own inputs/), holdings/, and the year's own files."""
    bound = _PL.write_boundary(root)
    dirs: List[Path] = [Path(_PL.INPUTS)]
    files: List[_TreeFile] = []
    hidden = 0
    seen: set = set()
    walked: set = set()
    theirs = _other_years_snapshots(root)
    for src, prefix, inside in (
            (inputs, Path(_PL.INPUTS), bound),
            (root / _PL.INPUTS, Path(_PL.INPUTS), root / _PL.INPUTS),
            (_PL.holdings_folder(root), Path(_PL.HOLDINGS), bound)):
        if not src.is_dir():
            continue
        try:
            here = src.resolve()
        except (OSError, RuntimeError):
            here = src
        if here in walked:
            continue                # a project copy: inputs/ is its own
        walked.add(here)
        if prefix not in dirs:
            dirs.append(prefix)
        d, f, h = _walk_inputs(src, prefix, inside)
        dirs += [x for x in d if x not in dirs]
        for tf in f:
            if tf.src is not None and _abs(tf.src) in theirs:
                continue
            if tf.rel in seen:
                tf.skip = "a second file of that name (the year's own)"
            seen.add(tf.rel)
            files.append(tf)
        hidden += h
    for name in _PROJECT_FILES:
        q = root / name
        if name == _PL.TOBASE_MAP and _PL.shared_tobase(root):
            # The tobase.map every year shares: the copy's own.
            q = _PL.tobase_map_path(root)
            if q.is_file():
                files.append(_TreeFile(Path(name), q))
            continue
        if q.is_symlink():
            # A link to a file in the folder holding the project (a
            # taxjson.toml kept as config-real.toml) is followed, the
            # copy holding the file itself: it was left out without a
            # word, and the copy said to be runnable had no taxjson.toml
            # (backlog TJ-0580). One pointing elsewhere is named.
            tf = _TreeFile(Path(name), q)
            if not q.exists():
                tf.skip = "a symlink to a file that does not exist"
            elif not _inside(q, bound):
                tf.skip = ("a symlink to a file outside the folder holding "
                           "the project (not followed)")
            elif not q.is_file():
                tf.skip = "not a regular file"
            files.append(tf)
        elif q.is_file():
            files.append(_TreeFile(Path(name), q))
    rec = _prior_record(root)
    if rec is not None:
        dirs.append(Path(PRIOR_DIR))
        files.append(_TreeFile(Path(PRIOR_DIR) / rec.name, rec))
    return dirs, files, hidden


# Where a project copy carries the close-year record of the year before
# (the copy's `prior_year_record` names it).
PRIOR_DIR = "prior"


def _prior_record(root: Path) -> Optional[Path]:
    """The close-year lock the project's estimate reads its carry-
    forwards from (the latest before the project year: filed/<year>.json
    or the one [settings] prior_year_record names), or None. Its
    relative path, kept in the copy, named a file the copy does not
    hold, and the copy's estimate dropped the loss carried in (backlog
    TJ-0581)."""
    from taxjson.lib.carryforward import prior_lock
    settings = _PL.read_config_soft(root).get("settings")
    try:
        lock = prior_lock(root, settings if isinstance(settings, dict)
                          else {})
    except Exception:                                   # noqa: BLE001
        return None
    if lock is None or not Path(lock[1]).is_file():
        return None
    return Path(lock[1])


def _copy_prior_record_setting(files: List[_TreeFile],
                               names: Dict[Path, Path]) -> None:
    """The copied taxjson.toml's `prior_year_record`: the record copied
    into prior/ (by its name in the copy), or, with none copied, the
    key commented out (its path named a file outside the copy)."""
    cfg_tf = next((f for f in files if f.rel == Path(_PL.CONFIG)
                   and f.text is not None), None)
    if cfg_tf is None:
        return
    rec = next((f for f in files if f.rel.parts[:1] == (PRIOR_DIR,)
                and f.text is not None), None)
    key = ("settings", "prior_year_record")
    try:
        doc = _PL.parse_config_text(cfg_tf.text)
    except _PL.LayoutError:
        return                      # (refused by _valid_copy_config)
    if rec is None and not (doc.get("settings") or {}).get(
            "prior_year_record"):
        return
    try:
        cfg_tf.text = _PL.set_key_text(
            cfg_tf.text, key,
            names[rec.rel].as_posix() if rec is not None else None)
    except _PL.LayoutError:
        pass                        # (refused by _valid_copy_config)


def _valid_copy_record(files: List[_TreeFile]) -> Optional[str]:
    """Why the copied prior-year record would not read as JSON, or
    None."""
    import json
    for f in files:
        if f.rel.parts[:1] == (PRIOR_DIR,) and f.text is not None:
            try:
                json.loads(f.text)
            except ValueError as e:
                return f"{f.rel.as_posix()}: {e}"
    return None


# What a folder path of this computer in a copy's prior-year record
# becomes (redact_record_paths); a key's is numbered (a lock's keys are
# unique).
PATH_PLACEHOLDER = "<redacted path>"
# Where an absolute path starts in a string: at its start or after a
# space or `(` — a home folder (`~`, `~user/`), a drive (`C:\`, `C:/`),
# a network share (`\\server`), or `/a/...` (a one-folder `/ES`, a
# futures root, is no path).
_ABS_PATH = re.compile(r"(?<![^\s(])(?:~[A-Za-z0-9._-]*[/\\]|~\Z"
                       r"|[A-Za-z]:[/\\]|[/\\]{2}[^/\\\s]|/[^/\n]+/)")
# A relative path, from the folder of the project that wrote the record.
_UP_PATH = re.compile(r"\.\.(?:[/\\]|\Z)")
# The end of a carry-forward's opening_source naming the record it came
# from (carryforward._from_lock): kept, as later checks read it.
_RECORD_LABEL_END = re.compile(r" \(the \d{4} close-year record\)\Z")
_JSON_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')
_JSON_KEY_END = re.compile(r"\s*:")


def _record_path(value: str) -> Optional[int]:
    """Where the path in a string of a close-year record that names a
    folder of this computer starts, or None: an absolute or home path,
    or a relative one (`../`) that leaves the folder holding the years
    or passes through a folder with name-like words (_name_like_name).
    `../inputs`, a project's own `inputs/<account>/<file>` and a value
    such as `/ESZ4` are kept."""
    m = _ABS_PATH.search(value)
    if m is not None:
        return m.start()
    if not _UP_PATH.match(value):
        return None
    end = _RECORD_LABEL_END.search(value)
    parts = [p for p in re.split(r"[/\\]+", value[:end.start() if end
                                                    else len(value)])
             if p not in ("", ".")]
    ups = 0
    while ups < len(parts) and parts[ups] == "..":
        ups += 1
    if ups > 1 or any(_name_like_name(os.path.splitext(p)[0])
                      for p in parts[ups:]):
        return 0
    return None


def redact_record_paths(text: str, rep: Report) -> str:
    """The close-year record a project copy carries (prior/<name>,
    backlog TJ-0581) with each string that names a folder of this
    computer (_record_path) replaced by PATH_PLACEHOLDER, its line in
    `rep.paths`. The record's `frozen` folders, a carry-forward's
    opening_source and the --filed-dispositions file held the home
    folder or a person's name, and redact said there was nothing to
    redact (backlog TJ-0700). The path runs to the end of the string
    (a `(the <year> close-year record)` after it is kept); a key's
    placeholder is numbered. Nothing the next year reads from the
    record (its figures, its year, its dates) is a path; the rest of
    the text is kept byte for byte."""
    import json
    out: List[str] = []
    last = 0
    line, at = 1, 0
    keys = 0
    for m in _JSON_STRING.finditer(text):
        lit = m.group(0)
        if not any(c in lit for c in "/\\~"):
            continue
        try:
            value = json.loads(lit)
        except ValueError:
            continue
        start = _record_path(value) if isinstance(value, str) else None
        if start is None:
            continue
        if _JSON_KEY_END.match(text, m.end()):
            keys += 1
            new = f"{PATH_PLACEHOLDER[:-1]} {keys}>"
        else:
            end = _RECORD_LABEL_END.search(value, start)
            new = (value[:start] + PATH_PLACEHOLDER
                   + value[end.start() if end else len(value):])
        line += text.count("\n", at, m.start())
        at = m.start()
        rep.paths.append(line)
        out += [text[last:m.start()], json.dumps(new)]
        last = m.end()
    out.append(text[last:])
    return "".join(out)


def _copy_holdings_lists(root: Path, inputs: Path, files: List[_TreeFile],
                         names: Dict[Path, Path]) -> None:
    """The copied taxjson.toml's `holdings = [...]` lists as the
    redacted project finds them: a file copied into it (the year's
    holdings/, the shared inputs/) by its name in the copy (renamed
    when its name held an id), any other file (outside the copy) left
    out — and the key commented out when nothing is left — so the
    redacted project runs."""
    cfg_tf = next((f for f in files if f.rel == Path(_PL.CONFIG)
                   and f.text is not None), None)
    if cfg_tf is None:
        return
    accounts = (_PL.read_config_soft(root).get("accounts") or {})
    hold = _PL.holdings_folder(root)
    text = cfg_tf.text
    for name, acfg in accounts.items():
        if not isinstance(acfg, _cabc.Mapping) or "holdings" not in acfg:
            continue
        h = acfg["holdings"]
        listed = h if isinstance(h, list) else [h]
        out: List[str] = []
        for x in listed:
            if not isinstance(x, str):
                continue
            q = Path(x).expanduser()
            q = q if q.is_absolute() else root / q
            q = Path(os.path.abspath(q))
            for folder, prefix in ((hold, Path(_PL.HOLDINGS)),
                                   (inputs, Path(_PL.INPUTS)),
                                   (root / _PL.INPUTS, Path(_PL.INPUTS))):
                try:
                    rel = prefix / q.relative_to(os.path.abspath(folder))
                except ValueError:
                    continue
                if rel in names:
                    out.append(names[rel].as_posix())
                break
        try:
            text = _PL.set_key_text(
                text, ("accounts", name, "holdings"),
                (out if isinstance(h, list) else out[0]) if out else None)
        except _PL.LayoutError:
            # The redacted copy does not read (a pattern matched part
            # of a setting): _valid_copy_config refuses it.
            break
    cfg_tf.text = text


# A taxjson.toml account's keys that hold the user's broker ids (the
# fetch plugins' `account` and `query_id`, `broker_accounts`): replaced
# in the copy whatever their shape (GitHub #22). Any other key, in any
# table, named like an id (`*_account`, `account_id`, `*_ids`,
# `*_number`) is replaced when its value is id-shaped (_is_id), so a
# `[[capital_gains_dividends]] account = "margin"` label stays.
_CONFIG_ID_KEYS = ("account", "broker_accounts", "query_id")
_CONFIG_ID_KEY_RE = re.compile(
    r"(?:^|_)(?:accounts?|acct|query)(?:_?(?:ids?|numbers?|nums?|no))?$"
    r"|_(?:ids?|numbers?)$", re.IGNORECASE)


def config_ids(root: Path) -> Tuple[List[str], List[str]]:
    """The broker ids `root`'s taxjson.toml holds: (id-shaped ones —
    replaced in every file of the copy, like an export's —, the other
    values of an account's id keys — replaced in the configuration
    only: a 4-digit query id elsewhere is a quantity)."""
    try:
        doc = read_toml(root / _PL.CONFIG)
    except Exception:                                   # noqa: BLE001
        return [], []
    ids: List[str] = []
    local: List[str] = []

    def add(v: Any, explicit: bool) -> None:
        v = str(v).strip() if isinstance(v, (str, int)) \
            and not isinstance(v, bool) else ""
        if not any(c.isdigit() for c in v):
            return
        if _is_id(v) or _IB_ID_ANYCASE.fullmatch(v):
            if v.upper() not in {x.upper() for x in ids}:
                ids.append(v)
        elif explicit and v not in local:
            local.append(v)

    def walk(node: Any, in_account: bool) -> None:
        items = node.items() if isinstance(node, dict) else ()
        for k, v in items:
            explicit = in_account and k in _CONFIG_ID_KEYS
            if explicit or _CONFIG_ID_KEY_RE.search(str(k)):
                for x in (v if isinstance(v, list) else [v]):
                    if not isinstance(x, (dict, list)):
                        add(x, explicit)
            if isinstance(v, dict):
                walk(v, False)
            elif isinstance(v, list):
                for x in v:
                    walk(x, False)
    walk(doc, False)
    accts = doc.get("accounts") if isinstance(doc, dict) else None
    for a in (accts.values() if isinstance(accts, dict) else ()):
        walk(a, True)
    return ids, local


# A basic string's escape that names one character: \uXXXX, \UXXXXXXXX
# and TOML 1.1's \xHH.
_TOML_CHAR_ESCAPE = re.compile(
    r"\\(?:u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})|x([0-9A-Fa-f]{2}))")


def plain_toml_strings(text: str) -> str:
    """A taxjson.toml with each escape of one character in a basic
    string ("..." or \"\"\"...\"\"\", keys included) written as that
    character, where the character needs no escape (printable, not a
    quote or a backslash): the same TOML, read to the same values. An
    id spelled with escapes (`account = "\\u0055..."`) is what
    config_ids reads, but the copy's text never held it as such, so it
    was neither replaced nor found by --check (backlog TJ-0835). Text
    that does not read as TOML, or would read differently, is returned
    as it was; comments and literal strings ('...') are left alone."""
    if "\\" not in text:
        return text
    out: List[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "#":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(text[i:j])
            i = j
            continue
        if c == "'":
            q = "'''" if text.startswith("'''", i) else "'"
            j = text.find(q, i + len(q))
            if j < 0:
                return text
            j += len(q)
            if q == "'''":
                # (up to two more quotes end its text: ''''')
                j += len(text[j:j + 2]) - len(text[j:j + 2].lstrip("'"))
            out.append(text[i:j])
            i = j
            continue
        if c != '"':
            out.append(c)
            i += 1
            continue
        q = '"""' if text.startswith('"""', i) else '"'
        out.append(q)
        k = i + len(q)
        while True:
            if k >= n or (q == '"' and text[k] == "\n"):
                return text                     # (an unclosed string)
            if text[k] == "\\":
                m = _TOML_CHAR_ESCAPE.match(text, k)
                code = (int(next(g for g in m.groups() if g), 16)
                        if m else None)
                if (code is not None and code <= 0x10FFFF
                        and not 0xD800 <= code <= 0xDFFF
                        and chr(code).isprintable()
                        and chr(code) not in "\"\\"):
                    out.append(chr(code))
                    k = m.end()
                else:
                    out.append(text[k:k + 2])
                    k += 2
                continue
            if text.startswith(q, k):
                break
            out.append(text[k])
            k += 1
        i = k + len(q)
        if q == '"""':
            i += len(text[i:i + 2]) - len(text[i:i + 2].lstrip('"'))
        out.append(text[k:i])
    new = "".join(out)
    if new == text:
        return text
    try:
        same = parse_toml(new) == parse_toml(text)
    except Exception:                                   # noqa: BLE001
        same = False
    return new if same else text


# An account id key inside an inline table (`margin = { query_id =
# "2025" }`) and its value.
_INLINE_ID_VALUE = re.compile(
    r"((?<![A-Za-z0-9_-])[\"']?(?:" + "|".join(_CONFIG_ID_KEYS)
    + r")[\"']?[ \t]*=[ \t]*)"
    r"(\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*'|\[[^\]\n]*\]?|[^,}\s#]+)")


def _sub_id_fields(text: str, sub: Callable[[str], Tuple[str, Dict[str, int]]]
                   ) -> Tuple[str, Dict[str, int]]:
    """`sub` (an _id_subber) applied to the values of an account's id
    keys only (config_ids' explicit `account`, `broker_accounts`,
    `query_id` of an [accounts.NAME] table, or inside its inline
    table), every line of a value over several; the rest of the text,
    the comments after a value included, as it was. The text and the
    count per id (upper case)."""
    try:
        statements = _PL.toml_statements(text)
    except Exception:                                   # noqa: BLE001
        statements = []
    lines = text.split("\n")
    counts: Dict[str, int] = {}

    def apply(s: str) -> str:
        new, c = sub(s)
        for k, v in c.items():
            counts[k] = counts.get(k, 0) + v
        return new
    for st in statements:
        path = tuple(st.table) + tuple(st.key)
        if st.kind != "kv" or not path or path[0] != "accounts":
            continue
        for i in range(st.first, min(st.last, len(lines) - 1) + 1):
            ln = lines[i]
            if len(path) == 3 and path[2] in _CONFIG_ID_KEYS:
                start = ln.find("=") + 1 if i == st.first else 0
                end = max(_comment_at(ln), start)
                lines[i] = ln[:start] + apply(ln[start:end]) + ln[end:]
            elif len(path) <= 2:
                end = _comment_at(ln)
                lines[i] = _INLINE_ID_VALUE.sub(
                    lambda m: m.group(1) + apply(m.group(2)),
                    ln[:end]) + ln[end:]
    return "\n".join(lines), counts


def _text_ids(text: str) -> List[str]:
    """The ids the free-text detectors find in a settings file: IB ids,
    `account <id>` / `transfer from <id>` phrases, `account = "<id>"`
    keys, a broker's name and 8 digits — never its rule lines read as
    a CSV's columns."""
    out: List[str] = []

    def add(v: str, ok: Callable[[str], bool]) -> None:
        if ok(v) and v.upper() not in {x.upper() for x in out}:
            out.append(v)
    for m in _IB_ID_ANYCASE.finditer(text):
        add(m.group(0), lambda v: True)
    for m in _ACCOUNT_PHRASE.finditer(text):
        add(m.group(2), _is_phrase_id)
    for m in _ACCOUNT_KEY.finditer(text):
        add(m.group(1), _is_id)
    for m in _BROKER_ACCOUNT.finditer(text):
        add(m.group(1), _is_broker_account)
    return out


def _comment_at(line: str) -> int:
    """Where a settings line's `#` comment starts (outside "..." and
    '...'), or len(line)."""
    q = ""
    i = 0
    while i < len(line):
        c = line[i]
        if q:
            if c == "\\" and q == '"':
                i += 1
            elif c == q:
                q = ""
        elif c in "\"'":
            q = c
        elif c == "#":
            return i
        i += 1
    return len(line)


# Where a folder path of this computer starts in a settings file's
# comment: as _ABS_PATH (a user's home folder `~user/`, a drive, a
# network share, `/a/...`), after anything but a part of a word or of a
# relative path (`# inputs_dir = "/srv/..."`, `# was:/srv/...`), or a
# `file://` URL's own (backlog TJ-1101), but not the placeholder a first
# pass left there (backlog TJ-1236). `~/` names no one (the templates'
# `~/taxes/2024/taxjson.toml`); another URL's `//` (after `:`) and a
# one-folder `/ES` are no path.
_COMMENT_PATH = re.compile(
    r"(?:(?<![\w./~\\-])|(?<=(?i:file://)))([\"']?)"
    r"(?=~[A-Za-z0-9._-]+[/\\]|[A-Za-z]:[/\\]"
    r"|(?:(?<!:)[/\\]{2}|(?<=(?i:file:))//(?!" + re.escape(PATH_PLACEHOLDER)
    + r")|(?<=:)\\\\)[^/\\\s\"']"
    r"|/[^/\s\"']+/)")
_COMMENT_PATH_END = re.compile(r"[\s\"'(),\]]")


def _redact_comment_paths(comment: str) -> Tuple[str, int]:
    """A settings file's comment with each folder path of this computer
    in it (_COMMENT_PATH) replaced by PATH_PLACEHOLDER, and how many: a
    path in quotes runs to the closing quote, else to the next space. A
    lower-case home folder (`/srv/casey/...`) is neither a name-like
    word nor a long number, so a comment such as `# was: inputs_dir =
    "/srv/casey/taxes/inputs"` stayed in the copy and --check passed it
    (backlog TJ-0714)."""
    out: List[str] = []
    last = pos = n = 0
    while True:
        m = _COMMENT_PATH.search(comment, pos)
        if m is None:
            break
        start = m.end()
        q = m.group(1)
        end = comment.find(q, start) if q else -1
        if end < 0:
            e = _COMMENT_PATH_END.search(comment, start)
            end = e.start() if e else len(comment)
        out += [comment[last:start], PATH_PLACEHOLDER]
        last = pos = end
        n += 1
    out.append(comment[last:])
    return "".join(out), n


@functools.lru_cache(maxsize=1)
def _generated_comments() -> frozenset:
    """The comment lines taxjson itself writes in a settings file (the
    ticker.map `tjs init` writes, the tobase.map header): template
    text, never a person's, so never listed for review."""
    lines: List[str] = []
    try:
        from taxjson.lib import ticker_map_format, tobase_map
        lines += ticker_map_format.init_template().splitlines()
        master = tobase_map.load_master()
        for shared in (False, True):
            lines += tobase_map.header(master, shared)
    except Exception:                                   # noqa: BLE001
        pass                        # (each comment is then reviewed)
    return frozenset(ln.strip() for ln in lines
                     if ln.strip().startswith("#"))


def redact_project_text(text: str, compiled: List[re.Pattern],
                        known_ids: Dict[str, str],
                        cfg_ids: Tuple[List[str], List[str]] = ([], []),
                        stand_ins: bool = False
                        ) -> Tuple[str, Report]:
    """A year's own settings file (taxjson.toml, ticker.map, tobase.map)
    as copied by `tjs redact` (GitHub #22): the configuration's ids
    (`cfg_ids`, from config_ids) and any id the free-text detectors find
    get the invocation's placeholders (an id-shaped one the same as in
    the exports); e-mail addresses anywhere; phones, addresses, SINs
    and names after a title or a `transfer from` in its comments; every
    denylist / --also match anywhere. A comment still carrying
    name-like words or a long number is listed for review, as an
    export's free text is (backlog TJ-0098). Its rule and setting lines
    are never read as an export's rows (a `GLOBAL OLD NEW` line is not
    a name)."""
    rep = Report()
    rep.known_ids = known_ids
    rep.name_patterns = compiled
    rep.stand_ins = stand_ins
    glob, local = cfg_ids
    found = list(glob)
    for v in _text_ids(text):
        if stand_ins and _is_placeholder_id(v):
            continue        # a redacted copy's own (backlog TJ-0097)
        if v.upper() not in {x.upper() for x in found}:
            found.append(v)
    subs: List[Tuple[str, str]] = []
    for v in found:
        subs.append((v, _known_placeholder(known_ids, v, found)))
    sub_ids = _id_subber(subs)
    if sub_ids:
        # In one pass (backlog TJ-0249).
        text, counts = sub_ids(text)
        for orig, ph in subs:
            if counts.get(orig.upper()):
                rep.accounts.setdefault(orig, ph)
    # A short id (a 4-digit query id) only in the value of the key it
    # came from: replaced through the whole file, `query_id = "2025"`
    # turned `year = 2025` into 9999 (backlog TJ-0579).
    lsubs = [(v, _placeholder(v, n)) for n, v in enumerate(local, start=1)]
    sub_local = _id_subber(lsubs)
    if sub_local:
        text, counts = _sub_id_fields(text, sub_local)
        for orig, ph in lsubs:
            if counts.get(orig.upper()):
                rep.accounts.setdefault(orig, ph)
    out: List[str] = []
    for lineno, line in enumerate(text.split("\n"), start=1):
        rep.emails += _emails_found(line)
        line = _EMAIL.sub("redacted@example.com", line)
        at = _comment_at(line)
        if at < len(line):
            comment, k = _redact_comment_paths(line[at:])
            rep.paths += [lineno] * k
            line = line[:at] + _redact_contact(comment, rep, lineno)
        for pat in compiled:
            line, k = pat.subn("REDACTED", line)
            rep.patterns += k
        at = _comment_at(line)
        if at < len(line) and line[at:].strip() not in _generated_comments():
            _review(lineno, line[at + 1:], "a comment", rep)
        out.append(line)
    return "\n".join(out), rep


def _valid_copy_config(files: List["_TreeFile"]) -> Optional[str]:
    """Why the copy's taxjson.toml would not read, or None (every edit
    of it — folder settings, holdings lists, placeholders, denylist /
    --also matches — is checked before anything is written)."""
    cfg = next((f for f in files if f.rel == Path(_PL.CONFIG)
                and f.text is not None), None)
    if cfg is None:
        return None
    try:
        parse_toml(cfg.text)
    except Exception as e:                              # noqa: BLE001
        return str(e)
    return None


def _run_output(root: Path, files: List[_TreeFile]) -> List[str]:
    """The top-level entries of a project copy that are not part of it
    (its inputs/, holdings/, prior/, settings files and marker): what a
    run of the copy wrote — work/, reports/, filed/, checklist.json —
    whose files hold this computer's folder paths (backlog TJ-0484)."""
    own = {TREE_MARKER, PRIOR_DIR, _PL.INPUTS, _PL.HOLDINGS,
           _PL.holdings_folder(root).name, *_PROJECT_FILES}
    own |= {f.rel.parts[0] for f in files if f.rel.parts}
    try:
        kids = sorted(root.iterdir())
    except OSError:
        return []
    return [k.name + ("/" if k.is_dir() and not k.is_symlink() else "")
            for k in kids
            if k.name not in own and not k.name.startswith(".")]


def _listing(names: List[str]) -> str:
    """`a`, `a and b`, `a, b and c`."""
    return (names[0] if len(names) == 1
            else ", ".join(names[:-1]) + " and " + names[-1])


def redact_tree(root: Path, out: Optional[Path], extra: List[str],
                check_only: bool, force: bool,
                details: bool = False) -> int:
    """`tjs redact` with no FILE: copy `root`/inputs/ to
    `root`/inputs_redact/ (or `out`), redacted. 0 done (or --check found
    nothing), 1 --check found something, 2 refused."""
    from taxjson.lib.out import relpath
    inputs = _PL.inputs_dir(root)
    shared = _PL.shared_inputs(root)
    if not inputs.is_dir():
        _diag("error", f"no inputs/ folder in {root}",
              ["Run it in a taxjson project (or pass -C DIR), or name the "
               "files to redact: tjs redact FILE ..."])
        return 2
    dst = out if out is not None else root / TREE_DEFAULT
    # The copy as the shell reaches it: inputs_redact/ in the project's
    # own folder; else (-C DIR, --out DIR: a relative DIR is the shell's
    # folder's) its full path — `Review inputs/` named the project's
    # unredacted exports, and `tjs -C inputs_redact/ run` a folder
    # the shell did not have (backlog TJ-0100, TJ-0110).
    try:
        here = Path.cwd().resolve() == root.resolve()
    except (OSError, RuntimeError):
        here = False
    shown_dst = (relpath(dst, root) if out is None and here
                 else os.path.abspath(dst)).rstrip("/") + "/"
    if not check_only:
        why = _check_dest(dst, inputs, force, shown_dst)
        if why:
            _diag("error", why, ["Nothing written."])
            return 2

    def step(text: str) -> None:
        # A step that wraps continues flush-left, a blank line after it
        # (docs/output-style.md, The run's console).
        from taxjson.lib.out import show, wrap
        show(wrap("==> " + text, None, "", "", stream=sys.stdout),
             sys.stdout)
    # `-C inputs_redact redact --check`: a copy laid out as a project
    # (its marker and taxjson.toml at the top) is checked whole — its
    # settings files, holdings/ and prior/ too, as the redact that wrote
    # them reads them; only inputs/ was (backlog TJ-0480).
    copy_project = (check_only and not shared
                    and (root / TREE_MARKER).is_file()
                    and os.path.lexists(root / _PL.CONFIG))
    as_project = shared or copy_project
    if check_only:
        step("Checking the redacted copy (nothing is written)"
             if copy_project else "Checking inputs/ (nothing is written)")
    else:
        step(f"Copying inputs/ to {shown_dst}")
    if as_project:
        # One folder of exports for every year (lib/project_layout): the
        # copy is a single-folder project of this year — the shared
        # exports and the year's own inputs/ (its slips) under inputs/,
        # its holdings/ snapshots, taxjson.toml (the folder settings
        # left out) and ticker.map — written in the year's folder.
        dirs, files, hidden = _project_tree(root, inputs)
    else:
        dirs, files, hidden = _walk_inputs(inputs)
    known_ids = IdTable()
    pseudonyms = Pseudonyms()
    compiled, _ = compile_patterns(extra)
    # The configuration's broker ids (GitHub #22): replaced in its copy
    # and, id-shaped, wherever they appear in the exports and file names.
    cfg_ids = config_ids(root)
    # `--check` of a copy this command wrote (its marker): the copy's
    # own placeholders are redacted already (backlog TJ-0097).
    stand_ins = check_only and in_redacted_copy(inputs)
    if stand_ins:
        for v in cfg_ids[0]:
            if _is_placeholder_id(v):
                known_ids.setdefault(v, v)
        cfg_ids = ([v for v in cfg_ids[0] if not _is_placeholder_id(v)],
                   [v for v in cfg_ids[1]
                    if set(re.sub(r"\D", "", v)) - {"9"}])
    decoded: List[Tuple[_TreeFile, str, str]] = []
    for f in files:
        if f.skip is not None:
            continue
        try:
            raw = (f.src if f.src is not None else inputs / f.rel).read_bytes()
        except OSError as e:
            f.skip = f"it cannot be read ({e.strerror or e})"
            continue
        why = sniff_binary(raw, f.rel.name)
        if why:
            f.skip = f"{why}, not text"
            continue
        try:
            text, enc, f.bom = decode_export(raw)
        except UnicodeDecodeError:
            f.skip = "a UTF-16 byte-order mark on text that is not UTF-16"
            continue
        decoded.append((f, text, enc))
    # Every id the copy holds, in any file or name, before the first
    # placeholder is handed out: none may be one of them, or the sweep
    # below rewrites that placeholder as the id (backlog TJ-0249).
    known_ids.reserved |= _tree_ids(decoded, dirs, files, cfg_ids[0])
    for f, text, enc in decoded:
        if as_project and f.rel == Path(_PL.CONFIG):
            # Its ids as config_ids read them, whatever their spelling
            # (`"U..."`, backlog TJ-0835).
            text = plain_toml_strings(text)
        if shared and f.rel == Path(_PL.CONFIG):
            # The redacted project reads its own inputs/ and holdings/.
            for _k in _PL.FOLDER_KEYS + (_PL.TOBASE_KEY,):
                try:
                    text = _PL.set_key_text(text, f"settings.{_k}", None)
                except _PL.LayoutError:
                    break           # (refused by _valid_copy_config)
        if as_project and (str(f.rel) in _PROJECT_FILES
                           or f.rel.parts[:1] == (PRIOR_DIR,)):
            # Settings and symbol rules (and the prior-year record), not
            # an export: the export heuristics read a rule line such as
            # `GLOBAL OLD NEW` as a name. Their ids, comments and
            # denylist / --also matches are redacted
            # (redact_project_text; they were copied as they were,
            # GitHub #22), and the exports' ids by the sweep.
            f.text, f.rep = redact_project_text(
                text, compiled, known_ids,
                cfg_ids if f.rel == Path(_PL.CONFIG) else ([], []),
                stand_ins)
            if f.rel.parts[:1] == (PRIOR_DIR,):
                # The record's folder paths too (backlog TJ-0700).
                f.text = redact_record_paths(f.text, f.rep)
            continue
        f.orig, f.det = text, _detected(f.src or inputs / f.rel)
        f.text, f.rep = redact_text(text, extra, known_ids, pseudonyms, stand_ins,
                                    _preamble(f.src or inputs / f.rel, text, f.det))
        f.rep.patterns += sum(len(p.findall(f.rel.stem)) for p in compiled)
        if enc != "utf-8":
            f.rep.notes.append(f"The input was {enc}; the copy is UTF-8.")
    for v in cfg_ids[0]:
        # An id only the configuration names (a single-folder project's
        # taxjson.toml is not copied): still replaced in the exports.
        _known_placeholder(known_ids, v)
    names = _tree_names(dirs, files, known_ids, compiled)
    _sweep(files, known_ids, pseudonyms)
    if shared:
        _copy_holdings_lists(root, inputs, files, names)
        _copy_prior_record_setting(files, names)
        why = _valid_copy_config(files)
        if why:
            _diag("error", f"the redacted taxjson.toml would not read as "
                           f"TOML ({why}) — nothing written",
                  ["A denylist / --also pattern that matches part of a "
                   "setting breaks it: narrow the pattern. Else check "
                   "that the project's own taxjson.toml reads (`tjs "
                   "run` says where it does not)."])
            return 2
        why = _valid_copy_record(files)
        if why:
            _diag("error", f"the redacted prior-year record would not "
                           f"read as JSON ({why}) — nothing written",
                  ["A denylist / --also pattern that matches part of it "
                   "breaks it: narrow the pattern."])
            return 2
    # Every redacted export must book as the original does: the parser
    # reads both and every number is compared; any difference refuses
    # the whole copy.
    changed = []
    for f in files:
        if f.text is None or f.orig is None or f.text == f.orig:
            continue
        src = f.src if f.src is not None else inputs / f.rel
        why = numbers_changed(src, f.orig, f.text, bool(f.bom),
                              names[f.rel].name, f.det)
        if why:
            changed.append((f, why))
    sys.stdout.flush()          # the step lines above the errors
    for f, why in changed:
        _diag("error", f"{'' if as_project else 'inputs/'}{f.rel.as_posix()}: "
                       f"a number would change in the redacted copy — "
                       f"{why}; nothing written", [_NUMBERS_HINT])
    if changed:
        return 2
    text_files = [f for f in files if f.text is not None]
    step(f"Redacting {_plural(len(text_files), 'file')}")
    found = False
    if not details:
        # Essentials first (docs/output-style.md): the totals, the lines
        # to read and the warnings; each file's counts with --details.
        found = _tree_summary(text_files, names)
    for f in (text_files if details else ()):
        shown = names[f.rel].as_posix()
        details = list(f.rep.notes)
        if f.rep.unreplaced:
            lines = [n for n, why in f.rep.review if "could not replace" in why]
            sys.stdout.flush()
            _diag("warning", f"{shown}: {_plural(len(f.rep.unreplaced), 'account id')} "
                  f"not replaced everywhere",
                  [f"Fix {_line_list(lines)} of the copy by hand "
                   f"or rerun with --also."])
        review = [n for n, why in f.rep.review if "could not replace" not in why]
        if review:
            details.append(f"Read {_line_list(review)} of the copy: free "
                           f"text it could not classify.")
        _diag("note", f"{shown}: {_file_counts(f)}", details, file=sys.stdout)
        found = found or f.rep.found_anything() or bool(f.swept)
    sys.stdout.flush()          # the warnings (stderr) after the lines above
    for f in files:
        if f.skip is not None:
            _diag("warning", f"{'' if as_project else 'inputs/'}"
                  f"{f.rel.as_posix()} not copied: {f.skip}",
                  ["Review it by hand and add it to the copy yourself if it "
                   "belongs in the sample."])
    if hidden:
        _diag("note", f"{_plural(hidden, 'hidden file or folder', 'hidden files or folders')} "
                      f"not copied (tjs run does not read them)",
              file=sys.stdout)
    renamed = [(rel, new) for rel, new in sorted(names.items())
               if rel.name != new.name]
    if renamed:
        found = True
        verb = "would be renamed" if check_only else "renamed"
        _diag("note", f"{_plural(len(renamed), 'name')} held an account id, "
                      f"an e-mail address or a denylisted word; {verb} in "
                      f"the copy",
              [f"{'' if as_project else 'inputs/'}{r.as_posix()} → "
               f"{shown_dst}{n.as_posix()}"
               for r, n in renamed]
              + ["This map is shown here only, never written into the copy."
                 + (" Rename a renamed account folder in the taxjson.toml you "
                    "share too." if any(r in dirs for r, _ in renamed) else "")],
              file=sys.stdout)
    named = _name_like_paths(names, dirs)
    if named:
        _diag("warning", f"name-like words in "
                         f"{_plural(len(named), 'file or folder name')} of "
                         f"the copy: rename {'it' if len(named) == 1 else 'them'} "
                         f"by hand before sharing it",
              [(f"{'' if as_project else 'inputs/'}{r}" if check_only
                else f"{shown_dst}{n}") for r, n in named],
              file=sys.stdout)
    if copy_project:
        # A folder path of this computer the copy's prior-year record
        # still holds (a copy an older taxjson wrote): named with its
        # line, as the copy is what gets shared (backlog TJ-0700).
        held = [f"{names[f.rel].as_posix()} {_line_list(f.rep.paths, 3)}"
                for f in text_files if f.rep.paths]
        if held:
            n = sum(len(f.rep.paths) for f in text_files)
            sys.stdout.flush()
            _diag("warning", f"{'a folder path' if n == 1 else 'folder paths'}"
                             f" of this computer in the copy: "
                             f"{_listing(held)}")
        ran = _run_output(root, files)
        if ran:
            found = True
            _diag("warning", f"{_listing(ran)} in the copy: not part of "
                             f"it — what a run of the copy wrote (work/ "
                             f"holds this computer's folder paths)",
                  ["Delete them before sharing the copy."])
        step("Done. Nothing to redact; read every file of the copy before "
             "sharing it." if not found else
             "Done. Nothing written; fix what is listed above in the copy "
             "(or redact again with --force) before sharing it.")
        return 1 if found else 0
    if check_only:
        step(f"Done. Nothing written; run tjs redact to write "
             f"{shown_dst}" if found else "Done. Nothing to redact.")
        return 1 if found else 0
    try:
        _write_tree(dst, dirs, files, names, inputs, force)
    except OSError as e:
        _diag("error", f"{dst}: {e.strerror or e} — nothing written")
        return 2
    has_cfg = any(f.rel == Path(_PL.CONFIG) and f.text is not None
                  for f in files)
    prior = next((names[f.rel].as_posix() for f in files
                  if f.rel.parts[:1] == (PRIOR_DIR,) and f.text is not None),
                 None)
    step(f"Done. Review {shown_dst} before sharing it."
         + (f" It is a single-folder project of "
            f"{Path(os.path.abspath(root)).name}: inputs/ "
            f"(the shared exports and the year's own), holdings/, "
            f"taxjson.toml and ticker.map"
            + (f", and {prior} (the close-year record its estimate "
               f"carries from)" if prior else "")
            + (f"; `tjs -C {shlex.quote(shown_dst)} run` runs it (and "
               f"writes work/ and reports/ there, holding this computer's "
               f"folder paths: delete them before sharing the copy)."
               if has_cfg else
               f"; its taxjson.toml was not copied (the warning above): "
               f"add one before running it.") if shared else ""))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    # Redacted copies are still private until reviewed: owner-only.
    os.umask(os.umask(0o077) | 0o077)
    ap = argparse.ArgumentParser(
        prog="tjs redact",
        description="Strip account numbers, names and contact details it "
                    "recognises from broker exports, keeping row shapes. "
                    "Review the output before sharing.")
    ap.add_argument("files", nargs="*", metavar="FILE",
                    help="Exports to redact, each copied beside itself as "
                         "NAME.redacted.EXT. None: copy the project's "
                         "inputs/ folder to inputs_redact/, redacted")
    ap.add_argument("-C", "--dir", default=".",
                    help="Project root, for the no-FILE mode (default: cwd)")
    ap.add_argument("--out", metavar="DIR", help="Write redacted copies here (default: beside each input; "
                                                 "with no FILE, the redacted inputs tree: inputs_redact/)")
    ap.add_argument("--also", action="append", default=[], metavar="REGEX",
                    help="Extra pattern to replace with REDACTED (repeatable, case-insensitive)")
    ap.add_argument("--no-denylist", action="store_true",
                    help="Ignore ~/.config/taxjson/pii-denylist")
    ap.add_argument("--force", action="store_true",
                    help="Overwrite an existing redacted copy (with no FILE: "
                         "replace the existing inputs_redact/)")
    ap.add_argument("--check", action="store_true",
                    help="Report only; write nothing; exit 1 if anything would be redacted")
    ap.add_argument("--details", action="store_true",
                    help="With no FILE: each file's counts and notes")
    args = ap.parse_args(argv)
    # Fail CLOSED on a bad pattern: silently skipping it would publish
    # exactly the string the user asked to remove.
    _, bad_also = compile_patterns(list(args.also))
    try:
        deny = [] if args.no_denylist else load_denylist()
    except DenylistError as e:
        _diag("error", f"{e} — fix it (or pass --no-denylist). Nothing "
                       f"written.")
        return EXIT_INPUT
    bad_deny = [i for i, p in enumerate(deny, 1) if compile_patterns([p])[1]]
    if bad_also or bad_deny:
        for b in bad_also:
            _diag("error", f"--also {b} is not a valid regular expression")
        if bad_deny:
            _diag("error", f"denylist pattern(s) "
                           f"#{', #'.join(map(str, bad_deny))} are not "
                           f"valid regular expressions (fix "
                           f"~/.config/taxjson/pii-denylist or pass "
                           f"--no-denylist)")
        _diag("note", "nothing written.")
        return EXIT_INPUT
    extra = list(args.also) + deny
    if not args.files:
        return redact_tree(Path(args.dir), Path(args.out) if args.out else None,
                           extra, args.check, args.force, args.details)
    rc = EXIT_OK
    known_ids: Dict[str, str] = {}
    pseudonyms = Pseudonyms()
    written: set = set()
    reported = 0
    # One blank line between two files' reports: a live exact Doc, the
    # line written where the print() was.
    d = _out.Doc(exact=True, width_=0, live=True)
    for f in args.files:
        src = Path(f)
        if not src.is_file():
            # A missing input is exit 2, never the `--check` finding
            # code 1 (re-audit A2-0164).
            _diag("error", f"{f}: not a file")
            rc = EXIT_INPUT
            continue
        if src.stem.endswith(".redacted") and not args.check:
            # Never NAME.redacted.redacted.EXT; `--check` reads it
            # (backlog TJ-0097: a leak in the copy passed the check).
            _diag("note", f"{f}: already a redacted copy — skipped")
            continue
        try:
            dst, rep = redact_file(src, Path(args.out) if args.out else None,
                                   extra, args.check, args.force,
                                   known_ids, written, pseudonyms,
                                   args.check and in_redacted_copy(src))
        except InputRefused as e:
            _diag("error", str(e))
            rc = EXIT_INPUT
            continue
        except OSError as e:
            # An unreadable input or an unwritable --out: one line, and
            # the rest of the batch is still redacted (S036-24, S037-01).
            what = e.filename or f
            _diag("error", f"{f}: {e.strerror or e} ({what}) — nothing "
                           f"written for it")
            rc = EXIT_INPUT
            continue
        if reported:
            d.blank()
        reported += 1
        print_report(src, dst, rep)
        if args.check and rep.found_anything():
            rc = max(rc, EXIT_FAILURE)
    return rc


if __name__ == "__main__":
    sys.exit(main())
