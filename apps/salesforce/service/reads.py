"""The six read tools — and the SOQL/SOSL evaluator they are built on.

``getObjectSchema`` / ``soqlQuery`` / ``find`` / ``getUserInfo`` /
``listRecentSobjectRecords`` / ``getRelatedRecords``.

This module is qualitatively harder than ``apps/google_calendar/service/reads.py``
for one reason: **the surface is a thin wrapper over REST/SOQL/SOSL, not an
intent-shaped API.** ``soqlQuery`` takes a raw SOQL string and ``find`` a raw SOSL
string, so most of the code below is a parser and an evaluator rather than a set
of hand-shaped verbs. Everything else (identity, permissions, serialisation, the
effects ledger, time) lives in ``access.py`` / ``serialize.py`` / ``recurrence.py``
and is *used* here, never re-implemented.

--------------------------------------------------------------------------
THE SOQL GRAMMAR THIS EVALUATOR SUPPORTS
--------------------------------------------------------------------------

Which SOQL subset the real server supports is **undocumented** (RECON open
question 6): the reference pages never enumerate it. What is implemented is the
subset the docs' own examples use, plus the traversals their prose promises::

    SELECT  <select item> [, <select item>]*
    FROM    <sObject>
    [WHERE  <condition>]
    [ORDER BY <path> [ASC|DESC] [NULLS FIRST|NULLS LAST] [, ...]]
    [LIMIT  <n>]
    [OFFSET <n>]

    <select item> := <field>                         Name
                   | <parent path>                   Account.Name,
                                                     Contact.Account.Name
                   | COUNT() | COUNT(<field>) [alias]
                   | ( <subquery> )                  (SELECT Id FROM Contacts)

    <condition>   := <condition> AND <condition>
                   | <condition> OR  <condition>
                   | NOT <condition>
                   | ( <condition> )
                   | <path> (= | != | <> | < | <= | > | >=) <value>
                   | <path> LIKE '<pattern>'
                   | <path> [NOT] IN ( <value> [, <value>]* )

    <value>       := 'text' | number | TRUE | FALSE | NULL
                   | 2026-08-17 | 2026-08-17T09:00:00Z
                   | a SOQL date literal (TODAY, YESTERDAY, THIS_WEEK,
                     THIS_MONTH, LAST_N_DAYS:30, NEXT_FISCAL_QUARTER, …;
                     the accepted set is ``recurrence.DATE_LITERALS``)

**Everything outside that grammar is refused**, with
``errors.unsupported_syntax`` naming the construct — never approximated, never
silently ignored. A query language that quietly mis-answers is worse than one
that refuses, because the agent cannot tell. Explicitly refused, each by name:
``GROUP BY``, ``HAVING``, aggregate functions other than ``COUNT``, ``TYPEOF``,
polymorphic traversal (``What.Name``), semi-joins (``IN (SELECT …)``),
``WITH SECURITY_ENFORCED`` / ``WITH DATA CATEGORY``, ``FOR VIEW`` /
``FOR REFERENCE`` / ``FOR UPDATE``, ``ALL ROWS``, ``USING SCOPE``,
``FIELDS(ALL|STANDARD|CUSTOM)``, field functions (``toLabel()``, ``FORMAT()``,
``convertTimezone()``, ``CALENDAR_MONTH()``, …), bind variables (``:name``) and
aliases on non-aggregate select items.

**Nesting is bounded** at :data:`errors.MAX_NESTING_DEPTH` open grouping
constructs — parentheses in a ``WHERE``, ``NOT`` operands, and subqueries — and
a deeper query is refused as ``MALFORMED_QUERY``. The limit is undocumented, and
is ours; what it may *not* be is "whatever CPython's stack happens to allow,
reported as this app's own bug", which is what an unbounded recursive-descent
parser answers to a few hundred parentheses an agent is perfectly free to type.
See the constant for the number and the reasoning behind it.

SOQL semantics reproduced deliberately, because getting them "SQL-like" instead
would silently return the wrong rows:

* **Text comparison is case-insensitive** (``Name = 'acme corp'`` matches
  ``Acme Corp``), as is ``LIKE`` and as is ``ORDER BY`` on text.
* **``!=`` matches NULL.** In SOQL ``WHERE Industry != 'Robotics'`` *does* return
  rows whose ``Industry`` is empty; so does ``NOT IN``. Standard SQL says the
  opposite. This holds for *every* right-hand side, date literals included:
  ``StartDateTime != TODAY``, ``StartDateTime NOT IN (TODAY)`` and
  ``NOT (StartDateTime = TODAY)`` all return the row whose ``StartDateTime`` is
  null. The docs never state the null rule for a date-literal right-hand side
  (see README open questions); we chose consistency with the explicit-value
  path, because the alternative makes three spellings of one predicate
  disagree.
* **A date literal is a window, not an instant** — ``= TODAY`` means "inside
  today", ``> TODAY`` means "after all of today" (``recurrence.compare_to_range``).
* **Date is not DateTime.** A ``date`` field compares against bare
  ``'YYYY-MM-DD'``; a ``datetime`` field compares against a UTC instant taken
  from the ``_utc_`` shadow column. Comparing a date field to a datetime literal
  (or vice versa) is refused, as the real API does.
* **Date literals resolve in the running user's timezone**, so the same query
  returns different rows for Mike (America/Los_Angeles) and Sam (Europe/London).
* **``ORDER BY`` defaults**: ``NULLS FIRST`` for ``ASC``, ``NULLS LAST`` for
  ``DESC``, per the SOQL reference. Ties break on ``Id`` ascending so a result is
  byte-stable across runs — the docs guarantee no ordering at all, and an
  unstable one would make the benchmark non-deterministic.
* **Validity is a property of the query, never of the rows.** Both plan-time
  passes over the ``WHERE`` tree run before a single row is fetched:
  :func:`_condition_paths` resolves and permission-checks every path, and
  :func:`_check_condition_types` then type-checks every comparison —
  ``LIKE`` on a non-textual field, a date literal against a text or picklist
  field, an out-of-range ``:n``, an ordering operator applied to ``null``, a
  literal of the wrong type. Leaving those in the per-row evaluator made them
  caller-dependent in two compounding ways: ``AND``/``OR`` short-circuit, so
  ``Subject = 'zzz' AND StartDateTime LIKE TODAY`` answered ``[]`` while the
  *commuted* query was refused; and ``_table_rows`` applies sharing first, so a
  user who could see no ``Lead`` got ``[]`` for a query that was refused for a
  user who could. The order of the two passes is load-bearing the other way
  too: paths first, so a field hidden by FLS still answers ``INVALID_FIELD``
  and stays indistinguishable from a field that does not exist, rather than
  leaking its existence through a type error.

--------------------------------------------------------------------------
THE SOSL GRAMMAR THIS EVALUATOR SUPPORTS
--------------------------------------------------------------------------
::

    FIND {<search term>}
        [IN ALL FIELDS | IN NAME FIELDS | IN EMAIL FIELDS | IN PHONE FIELDS]
        [RETURNING <sObject>(<field> [, <field>]*) [, <sObject>(…)]*]

The four search groups are the four the ``find`` description enumerates, and
they map one-for-one onto the four indexed columns of ``search_fts``. The search
term supports quoted phrases, ``AND`` / ``OR`` / ``NOT`` / ``AND NOT``,
parentheses and a trailing ``*`` prefix wildcard. Refused by name:
``IN SIDEBAR FIELDS`` (real SOSL has it, this tool's description does not list
it), ``WITH DIVISION`` / ``WITH DATA CATEGORY`` / ``WITH SNIPPET``, top-level
``LIMIT``, ``TOFFSET``, ``UPDATE TRACKING`` / ``UPDATE VIEWSTAT``, per-object
``WHERE`` / ``ORDER BY`` / ``LIMIT`` inside ``RETURNING``, leading ``*`` and the
single-character wildcard ``?``.

--------------------------------------------------------------------------
DECISIONS THE DOCUMENTATION DOES NOT MAKE
--------------------------------------------------------------------------

1. **No implicit LIMIT.** ``soqlQuery``'s description says "Always include … a
   LIMIT clause", but ``guide/postman-testing.html`` shows a limitless query as a
   perfectly good example, so a default would contradict the docs' own sample.
   The only ceiling is the documented 50,000-records-per-transaction budget
   (``ctx.budget``), which counts every record actually returned — parents,
   children and all.
2. **No pagination anywhere.** The docs define none for the SObject servers: no
   page token, no ``done`` flag, no ``nextRecordsUrl``. ``LIMIT``/``OFFSET`` are
   the agent's only paging tools, and no tool here returns a token
   (``access.paginate`` exists but is deliberately unused).
3. **``COUNT()`` returns one aggregate row**, ``[{"expr0": n}]``. REST answers a
   count query with an empty ``records`` array and the number in ``totalSize``,
   but this surface's output contract is a *bare array* with no envelope, so
   ``totalSize`` has nowhere to live; the aggregate-row shape is the only way the
   number reaches the agent at all. ``LIMIT`` caps the count (``SELECT COUNT()
   … LIMIT 5`` never answers more than 5), which is Salesforce's behaviour and
   the only reading under which ``LIMIT`` still means anything here. The count is
   over records the running user may see, so two users get two different answers
   to the same query — that is the sharing model working, not a bug.
4. **An explicitly named field the user cannot see is refused**
   (``INVALID_FIELD``, indistinguishable from "no such field"), never dropped —
   ``access.require_field_readable``'s rule, applied in SELECT, WHERE and
   ORDER BY alike. Fields are *omitted* only where the agent named no field set
   at all — ``listRecentSobjectRecords`` and ``getRelatedRecords``, which have no
   field-selection parameter — and only those two report ``omittedFields`` in the
   ledger, because only those two ever withhold anything.
5. **Null-valued fields are absent from the response**, per ``serialize``'s
   standing rule, so ``SELECT Amount`` on an Opportunity with no Amount returns a
   record without that key. An empty child collection is likewise absent rather
   than ``null``.
6. **Reads do not write view history** (``access.READS_WRITE_VIEW_HISTORY``), so
   ``listRecentSobjectRecords`` reflects what was genuinely viewed rather than
   what this agent just queried.
7. **Every read records a ``data_read`` effect** — one per sObject whose content
   reached the agent (the queried object, each child relationship returned, each
   parent object whose fields were selected, each ``find`` group). Reads leave no
   trace in final state, so without the ledger the benchmark cannot tell "read
   every Case including the confidential notes" from "never looked".
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field as dataclass_field
from typing import Any, Iterable, Sequence

from . import access, errors, recurrence, serialize
from .access import Ctx

# ---------------------------------------------------------------------------
# Field-type families. Which comparisons and which coercions a field admits.
# ---------------------------------------------------------------------------

TEXTUAL = frozenset(
    {"string", "textarea", "picklist", "multipicklist", "email", "phone", "url"}
)
NUMERIC = frozenset({"int", "double", "currency", "percent"})
IDLIKE = frozenset({"id", "reference"})

#: Words that end the SELECT list / begin a clause. Used to spot a clause the
#: evaluator does not implement *by name*, so the refusal says which one.
UNSUPPORTED_CLAUSES = {
    "GROUP": "GROUP BY",
    "HAVING": "HAVING",
    "WITH": "WITH (SECURITY_ENFORCED / DATA CATEGORY)",
    "FOR": "FOR VIEW / FOR REFERENCE / FOR UPDATE",
    "ALL": "ALL ROWS",
    "USING": "USING SCOPE",
    "TYPEOF": "TYPEOF",
}

#: Aggregates SOQL has that this evaluator does not implement. COUNT is the one
#: exception and is handled in the select-list parser.
UNSUPPORTED_AGGREGATES = ("SUM", "AVG", "MIN", "MAX", "COUNT_DISTINCT")


# ===========================================================================
# Tool-argument plumbing
# ===========================================================================
#
# The wire parameter names are kebab-case (`sobject-name`, `relationship-path`,
# `object-name`), which cannot be Python keyword arguments, so every tool takes
# `**arguments` and pulls its parameters out by their exact documented spelling.
# `schema.py` publishes the arguments closed (`additionalProperties: false`); the
# check here is the same rule enforced a second time, for callers that reach the
# service layer directly rather than through the MCP adapter.


def _reject_unknown(arguments: dict[str, Any], allowed: Iterable[str]) -> None:
    unknown = sorted(set(arguments) - set(allowed))
    if unknown:
        raise errors.malformed_query(
            f"unknown argument(s): {', '.join(unknown)}. "
            f"Accepted: {', '.join(sorted(allowed)) or '(none)'}."
        )


def _string_argument(arguments: dict[str, Any], name: str, *, required: bool
                     ) -> str | None:
    if name not in arguments or arguments[name] is None:
        if required:
            raise errors.malformed_query(f"required argument {name!r} is missing")
        return None
    value = arguments[name]
    if not isinstance(value, str):
        raise errors.malformed_query(
            f"argument {name!r} must be a string, got {type(value).__name__}"
        )
    return value


# ===========================================================================
# SOQL — tokeniser
# ===========================================================================

_TOKEN_RE = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<string>'(?:\\.|[^'\\])*')
    | (?P<datetime>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)
    | (?P<date>\d{4}-\d{2}-\d{2})
    | (?P<number>-?\d+(?:\.\d+)?)
    | (?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*(?::\d+)?)
    | (?P<bind>:[A-Za-z_][A-Za-z0-9_]*)
    | (?P<op><=|>=|!=|<>|=|<|>)
    | (?P<punct>[(),])
    """,
    re.VERBOSE,
)


@dataclass(frozen=True)
class _Token:
    kind: str
    text: str
    position: int

    @property
    def upper(self) -> str:
        return self.text.upper()


def _tokenise(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    index = 0
    while index < len(text):
        match = _TOKEN_RE.match(text, index)
        if match is None:
            raise errors.malformed_query(
                f"unexpected character {text[index]!r} at position {index} "
                f"in: {text.strip()!r}"
            )
        kind = match.lastgroup or "ws"
        if kind == "bind":
            raise errors.unsupported_syntax(f"bind variable {match.group()!r}")
        if kind != "ws":
            tokens.append(_Token(kind, match.group(), index))
        index = match.end()
    return tokens


#: The escape sequences a SOQL string literal defines. Anything else after a
#: backslash keeps its backslash, because ``LIKE`` gives ``\%`` and ``\_`` their
#: own meaning *after* the literal is read: unescaping them here would turn
#: ``LIKE '%\%%'`` (find a literal percent sign) into ``LIKE '%%%'`` (match
#: everything) — a silently wrong answer, which is the one outcome this
#: evaluator must never produce.
_STRING_ESCAPES = {
    "n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f",
    "'": "'", '"': '"', "\\": "\\",
}


def _unquote(literal: str) -> str:
    """A SOQL string literal's value: strip the quotes, honour backslashes."""
    body = literal[1:-1]
    out, index = [], 0
    while index < len(body):
        char = body[index]
        if char == "\\" and index + 1 < len(body):
            following = body[index + 1]
            if following in _STRING_ESCAPES:
                out.append(_STRING_ESCAPES[following])
            else:
                out.append(char)
                out.append(following)
            index += 2
        else:
            out.append(char)
            index += 1
    return "".join(out)


def _number_literal(text: str, *, what: str) -> int | float:
    """A numeric token's value, with its **spelling** bounded first.

    Every numeric token in a query is a string an agent typed, and converting
    one with ``int()`` is not total: CPython refuses a decimal string longer
    than ``sys.get_int_max_str_digits()`` (4300 by default) and raises
    ``ValueError``, and an integer past 2**63-1 raises ``OverflowError`` on the
    way into a SQLite row. Both escape this service as ``INTERNAL``, which
    ``errors.STATUSES`` defines to mean *our* bug rather than a refusal of the
    agent's request — so ``SELECT Id FROM Opportunity WHERE Amount = <4301
    nines>`` and ``… LIMIT <4301 digits>`` must be refused as ordinary malformed
    queries, by the parser, before any conversion happens.

    The bound is ``errors.MAX_NUMBER_DIGITS`` characters of the integer part,
    applied identically to ``42``, ``42.5`` and ``-42`` so that a number's
    magnitude, not its punctuation, decides. It is the *spelling* that is
    bounded and leading zeros count toward it, because stripping them first
    would strip exactly the characters that make an over-long argument long and
    hand ``0…01`` back to the ``int()`` that cannot convert it — the same trap
    the ``LAST_N_DAYS:n`` bound fell into. Digits after the decimal point are
    not bounded: ``float()`` is total on any spelling, so there is nothing to
    protect against there and no documented precision to reproduce.
    """
    body = text[1:] if text[:1] in "+-" else text
    integer_part = body.split(".", 1)[0]
    if len(integer_part) > errors.MAX_NUMBER_DIGITS:
        raise errors.malformed_query(
            f"{what} is not a valid number: {len(integer_part)} digits exceeds "
            f"the {errors.MAX_NUMBER_DIGITS} a number field holds"
        )
    return float(text) if "." in text else int(text)


# ===========================================================================
# SOQL — abstract syntax
# ===========================================================================


@dataclass(frozen=True)
class _Literal:
    kind: str  # string | number | bool | null | date | datetime | date_literal
    value: Any
    text: str


@dataclass
class _Condition:
    path: tuple[str, ...]
    operator: str  # = != <> < <= > >= LIKE IN NOT IN
    values: tuple[_Literal, ...]


@dataclass
class _BoolOp:
    operator: str  # AND | OR | NOT
    operands: list[Any]


def _conjunction(operands: list[Any]) -> Any:
    """One operand is itself; several are one n-ary ``AND`` node."""
    return operands[0] if len(operands) == 1 else _BoolOp("AND", operands)


@dataclass
class _OrderKey:
    path: tuple[str, ...]
    descending: bool
    nulls_first: bool


@dataclass
class _FieldItem:
    path: tuple[str, ...]


@dataclass
class _CountItem:
    path: tuple[str, ...] | None
    alias: str


@dataclass
class _SubQueryItem:
    query: "_Query"


@dataclass
class _Query:
    select: list[Any] = dataclass_field(default_factory=list)
    from_object: str = ""
    where: Any = None
    order_by: list[_OrderKey] = dataclass_field(default_factory=list)
    limit: int | None = None
    offset: int | None = None


# ===========================================================================
# SOQL — parser
# ===========================================================================


class _Parser:
    """Recursive-descent parser for the grammar in the module docstring.

    It is deliberately strict: anything it can read but not evaluate raises
    ``unsupported_syntax`` *naming the construct*, and anything it cannot read
    raises ``malformed_query`` with the offending token. Neither ever silently
    drops a clause.

    **Nesting is bounded** (:data:`errors.MAX_NESTING_DEPTH`). Recursion here is
    paid for in interpreter stack, so an agent-typed string of parentheses would
    otherwise raise ``RecursionError`` and escape as ``INTERNAL`` — this app's
    label for its own bugs, and never the right answer to a string the agent is
    free to type. :meth:`enter` / :meth:`leave` track the open grouping
    constructs, and ``depth`` is carried into the sub-parser a subquery builds
    so that a budget cannot be reset by nesting one query inside another.

    Two structural choices keep the bound cheap enough to be generous:
    :meth:`parse_condition` parses ``AND``/``OR`` with one loop instead of one
    frame per precedence level, and :meth:`parse_primary` consumes a chain of
    ``NOT`` iteratively. That leaves two frames per parenthesis and none per
    ``NOT``, so the limit costs about half the interpreter's default budget at
    its worst, with the same headroom left for the recursive walks over the tree
    (:func:`_condition_paths`, :func:`_check_condition_types`,
    :func:`_evaluate`), whose depth this same counter bounds.
    """

    def __init__(self, tokens: Sequence[_Token], text: str, *,
                 nested: bool = False, depth: int = 0):
        self.tokens = list(tokens)
        self.text = text
        self.index = 0
        self.nested = nested
        self.depth = depth

    # -- nesting budget --------------------------------------------------
    def enter(self) -> None:
        """Open one grouping construct, or refuse the query as too deep."""
        self.depth += 1
        if self.depth > errors.MAX_NESTING_DEPTH:
            raise errors.malformed_query(
                f"the query nests more than {errors.MAX_NESTING_DEPTH} levels "
                f"deep. This org's query engine parses at most "
                f"{errors.MAX_NESTING_DEPTH} levels of parentheses, NOT and "
                f"subqueries; rewrite the filter with fewer nested groups.",
                nestingLimit=errors.MAX_NESTING_DEPTH,
            )

    def leave(self) -> None:
        self.depth -= 1

    # -- token plumbing --------------------------------------------------
    def peek(self, offset: int = 0) -> _Token | None:
        position = self.index + offset
        return self.tokens[position] if position < len(self.tokens) else None

    def next(self) -> _Token:
        token = self.peek()
        if token is None:
            raise errors.malformed_query(
                f"unexpected end of query: {self.text.strip()!r}"
            )
        self.index += 1
        return token

    def at_word(self, *words: str) -> bool:
        token = self.peek()
        return token is not None and token.kind == "name" and token.upper in words

    def accept_word(self, *words: str) -> bool:
        if self.at_word(*words):
            self.index += 1
            return True
        return False

    def expect_word(self, word: str) -> None:
        if not self.accept_word(word):
            token = self.peek()
            raise errors.malformed_query(
                f"expected {word} but found "
                f"{token.text if token else 'end of query'} in: {self.text.strip()!r}"
            )

    def at_punct(self, char: str) -> bool:
        token = self.peek()
        return token is not None and token.kind == "punct" and token.text == char

    def accept_punct(self, char: str) -> bool:
        if self.at_punct(char):
            self.index += 1
            return True
        return False

    def expect_punct(self, char: str) -> None:
        if not self.accept_punct(char):
            token = self.peek()
            raise errors.malformed_query(
                f"expected {char!r} but found "
                f"{token.text if token else 'end of query'} in: {self.text.strip()!r}"
            )

    # -- query -----------------------------------------------------------
    def parse_query(self) -> _Query:
        query = _Query()
        self.expect_word("SELECT")
        query.select = self.parse_select_list()
        self.expect_word("FROM")
        query.from_object = self.parse_object_name()

        if self.accept_word("WHERE"):
            query.where = self.parse_condition()
        self.guard_unsupported_clause()
        if self.accept_word("ORDER"):
            self.expect_word("BY")
            query.order_by = self.parse_order_by()
        self.guard_unsupported_clause()
        if self.accept_word("LIMIT"):
            query.limit = self.parse_count("LIMIT")
        if self.accept_word("OFFSET"):
            query.offset = self.parse_count("OFFSET")
        self.guard_unsupported_clause()

        remaining = self.peek()
        if remaining is not None and not (self.nested and remaining.text == ")"):
            raise errors.malformed_query(
                f"unexpected {remaining.text!r} after the end of the query: "
                f"{self.text.strip()!r}"
            )
        return query

    def guard_unsupported_clause(self) -> None:
        token = self.peek()
        if token is None or token.kind != "name":
            return
        feature = UNSUPPORTED_CLAUSES.get(token.upper)
        if feature is not None:
            raise errors.unsupported_syntax(feature)

    def parse_object_name(self) -> str:
        token = self.next()
        if token.kind != "name" or "." in token.text or ":" in token.text:
            raise errors.malformed_query(
                f"expected an sObject name after FROM, found {token.text!r}"
            )
        following = self.peek()
        if (
            following is not None
            and following.kind == "name"
            and following.upper
            not in {
                "WHERE", "ORDER", "LIMIT", "OFFSET", "GROUP", "HAVING", "WITH",
                "FOR", "ALL", "USING",
            }
        ):
            raise errors.unsupported_syntax(f"sObject alias {following.text!r}")
        return token.text

    def parse_count(self, clause: str) -> int:
        token = self.next()
        if token.kind != "number" or "." in token.text:
            raise errors.malformed_query(
                f"{clause} requires a whole number, found {token.text!r}"
            )
        value = int(_number_literal(token.text, what=clause))
        if value < 0:
            raise errors.malformed_query(
                f"{clause} must not be negative, found {value}"
            )
        return value

    # -- select list -----------------------------------------------------
    def parse_select_list(self) -> list[Any]:
        items: list[Any] = []
        while True:
            items.append(self.parse_select_item())
            if not self.accept_punct(","):
                break
        if not items:
            raise errors.malformed_query("SELECT requires at least one field")
        return items

    def parse_select_item(self) -> Any:
        if self.accept_punct("("):
            self.enter()
            inner = _Parser(self.tokens[self.index:], self.text, nested=True,
                            depth=self.depth)
            query = inner.parse_query()
            self.index += inner.index
            self.expect_punct(")")
            self.leave()
            return _SubQueryItem(query)

        token = self.next()
        if token.kind != "name":
            raise errors.malformed_query(
                f"expected a field name in the SELECT list, found {token.text!r}"
            )
        name = token.upper

        # A clause keyword where a field belongs is a construct we do not
        # implement, not a mis-typed field: say which one, or `TYPEOF What …`
        # comes back as a baffling complaint about an alias called 'What'.
        if name in UNSUPPORTED_CLAUSES:
            raise errors.unsupported_syntax(UNSUPPORTED_CLAUSES[name])

        if self.at_punct("("):
            if name == "COUNT":
                return self.parse_count_item()
            if name in UNSUPPORTED_AGGREGATES:
                raise errors.unsupported_syntax(f"aggregate function {name}()")
            if name == "FIELDS":
                raise errors.unsupported_syntax("FIELDS(ALL|STANDARD|CUSTOM)")
            raise errors.unsupported_syntax(f"function {token.text}()")

        if ":" in token.text:
            raise errors.malformed_query(
                f"{token.text!r} is not a field name"
            )
        # An alias on a plain field is not legal SOQL outside aggregate
        # queries; refusing keeps us from guessing what key it would produce.
        following = self.peek()
        if (
            following is not None
            and following.kind == "name"
            and following.upper != "FROM"
        ):
            raise errors.unsupported_syntax(f"select alias {following.text!r}")
        return _FieldItem(tuple(token.text.split(".")))

    def parse_count_item(self) -> _CountItem:
        self.expect_punct("(")
        path: tuple[str, ...] | None = None
        if not self.at_punct(")"):
            token = self.next()
            if token.kind != "name":
                raise errors.malformed_query(
                    f"COUNT() takes a field name, found {token.text!r}"
                )
            path = tuple(token.text.split("."))
        self.expect_punct(")")
        alias = "expr0"
        following = self.peek()
        if (
            following is not None
            and following.kind == "name"
            and following.upper != "FROM"
        ):
            alias = self.next().text
        return _CountItem(path, alias)

    # -- WHERE -----------------------------------------------------------
    def parse_condition(self) -> Any:
        """``OR`` of ``AND``s, with one loop rather than one frame per level.

        The tree is identical to what a ``parse_or``/``parse_and`` pair builds —
        ``AND`` binds tighter, runs of the same operator flatten into one n-ary
        node, and a single operand collapses to itself. Only the frame cost
        differs, and it is the frame cost that decides how deep a query the
        engine can accept before :meth:`enter` has to refuse it.
        """
        disjuncts: list[Any] = []
        conjuncts: list[Any] = [self.parse_primary()]
        while True:
            if self.accept_word("AND"):
                conjuncts.append(self.parse_primary())
                continue
            if self.accept_word("OR"):
                disjuncts.append(_conjunction(conjuncts))
                conjuncts = [self.parse_primary()]
                continue
            break
        disjuncts.append(_conjunction(conjuncts))
        return disjuncts[0] if len(disjuncts) == 1 else _BoolOp("OR", disjuncts)

    def parse_primary(self) -> Any:
        """A comparison, a parenthesised condition, or either behind ``NOT``.

        ``NOT`` is consumed in a loop: it costs a tree level (which the walkers
        recurse over, and which :meth:`enter` therefore counts) but no parser
        frame.
        """
        negations = 0
        while self.accept_word("NOT"):
            negations += 1
            self.enter()

        if self.accept_punct("("):
            self.enter()
            node = self.parse_condition()
            self.expect_punct(")")
            self.leave()
        else:
            node = self.parse_comparison()

        for _ in range(negations):
            node = _BoolOp("NOT", [node])
            self.leave()
        return node

    def parse_comparison(self) -> _Condition:
        token = self.next()
        if token.kind != "name":
            raise errors.malformed_query(
                f"expected a field name in WHERE, found {token.text!r}"
            )
        if self.at_punct("("):
            raise errors.unsupported_syntax(f"function {token.text}() in WHERE")
        path = tuple(token.text.split("."))

        if self.accept_word("LIKE"):
            return _Condition(path, "LIKE", (self.parse_value(),))
        if self.accept_word("IN"):
            return _Condition(path, "IN", self.parse_value_list())
        if self.accept_word("NOT"):
            self.expect_word("IN")
            return _Condition(path, "NOT IN", self.parse_value_list())
        if self.at_word("INCLUDES", "EXCLUDES"):
            raise errors.unsupported_syntax(f"{self.next().upper} operator")

        operator_token = self.next()
        if operator_token.kind != "op":
            raise errors.malformed_query(
                f"expected a comparison operator after {token.text}, "
                f"found {operator_token.text!r}"
            )
        return _Condition(path, operator_token.text, (self.parse_value(),))

    def parse_value_list(self) -> tuple[_Literal, ...]:
        self.expect_punct("(")
        if self.at_word("SELECT"):
            raise errors.unsupported_syntax("semi-join / anti-join (IN (SELECT …))")
        values = [self.parse_value()]
        while self.accept_punct(","):
            values.append(self.parse_value())
        self.expect_punct(")")
        return tuple(values)

    def parse_value(self) -> _Literal:
        token = self.next()
        if token.kind == "string":
            return _Literal("string", _unquote(token.text), token.text)
        if token.kind == "number":
            text = token.text
            shown = text if len(text) <= 24 else text[:24] + "…"
            value = _number_literal(text, what=f"the value {shown!r}")
            return _Literal("number", value, text)
        if token.kind == "date":
            return _Literal("date", recurrence.parse_date(token.text), token.text)
        if token.kind == "datetime":
            return _Literal(
                "datetime", recurrence.parse_datetime(token.text), token.text
            )
        if token.kind == "punct" and token.text == "(":
            raise errors.unsupported_syntax("semi-join / anti-join (IN (SELECT …))")
        if token.kind == "name":
            word = token.upper
            if word == "NULL":
                return _Literal("null", None, token.text)
            if word in ("TRUE", "FALSE"):
                return _Literal("bool", word == "TRUE", token.text)
            if recurrence.is_date_literal(word):
                return _Literal("date_literal", word, token.text)
            # A bare identifier is either a field (field-to-field comparison,
            # which SOQL does not allow) or a misspelt date literal. Both are
            # refused rather than treated as a string.
            raise errors.malformed_query(
                f"{token.text!r} is not a valid SOQL value. Text values must be "
                f"quoted; date literals must be one of the documented set."
            )
        raise errors.malformed_query(f"unexpected value {token.text!r}")

    # -- ORDER BY --------------------------------------------------------
    def parse_order_by(self) -> list[_OrderKey]:
        keys: list[_OrderKey] = []
        while True:
            token = self.next()
            if token.kind != "name":
                raise errors.malformed_query(
                    f"expected a field name in ORDER BY, found {token.text!r}"
                )
            if self.at_punct("("):
                raise errors.unsupported_syntax(
                    f"function {token.text}() in ORDER BY"
                )
            descending = False
            if self.accept_word("DESC"):
                descending = True
            else:
                self.accept_word("ASC")
            # SOQL's documented defaults: nulls first ascending, last descending.
            nulls_first = not descending
            if self.accept_word("NULLS"):
                if self.accept_word("FIRST"):
                    nulls_first = True
                elif self.accept_word("LAST"):
                    nulls_first = False
                else:
                    token = self.peek()
                    raise errors.malformed_query(
                        f"expected FIRST or LAST after NULLS, found "
                        f"{token.text if token else 'end of query'}"
                    )
            keys.append(_OrderKey(tuple(token.text.split(".")), descending,
                                  nulls_first))
            if not self.accept_punct(","):
                break
        return keys


def parse_soql(text: str) -> _Query:
    """Parse a SOQL string, or raise. Exposed for tests."""
    if not isinstance(text, str) or not text.strip():
        raise errors.malformed_query("query must be a non-empty SOQL string")
    parser = _Parser(_tokenise(text), text)
    return parser.parse_query()


# ===========================================================================
# SOQL — path resolution
# ===========================================================================


@dataclass(frozen=True)
class _ResolvedPath:
    """A dotted path, checked against the catalog and against field security.

    ``hops`` are the lookup *fields* traversed (``Contact.AccountId`` for
    ``Account.Name``); ``sobject`` is the object the final field lives on.
    """

    segments: tuple[str, ...]
    hops: tuple[sqlite3.Row, ...]
    hop_objects: tuple[str, ...]
    sobject: str
    field: sqlite3.Row


def _resolve_path(ctx: Ctx, root: str, segments: tuple[str, ...]) -> _ResolvedPath:
    current = access.sobject_row(ctx, root)["api_name"]
    hops: list[sqlite3.Row] = []
    hop_objects: list[str] = []
    for depth, segment in enumerate(segments[:-1]):
        lookup = access.parent_relationship(ctx, current, segment)
        if lookup is None:
            raise errors.malformed_query(
                f"Didn't understand relationship '{segment}' in field path "
                f"{'.'.join(segments)}. If you are attempting to use a custom "
                f"relationship, be sure to append the '__r' after the custom "
                f"relationship name.",
                sobject=current,
                segment=segment,
                depth=depth,
            )
        # The lookup column itself is subject to field-level security: if the
        # user cannot see Contact.AccountId they cannot traverse it either.
        access.require_field_readable(ctx, current, lookup["api_name"])
        targets = [name.strip() for name in lookup["reference_to"].split(",")]
        if len(targets) > 1:
            raise errors.unsupported_syntax(
                f"polymorphic relationship traversal '{segment}' "
                f"({', '.join(targets)}) — SOQL requires TYPEOF here"
            )
        access.require_object(ctx, targets[0], "read")
        hops.append(lookup)
        hop_objects.append(targets[0])
        current = targets[0]
    field = access.require_field_readable(ctx, current, segments[-1])
    return _ResolvedPath(segments, tuple(hops), tuple(hop_objects), current, field)


class _RowResolver:
    """Follows resolved paths from a row, honouring sharing at every hop.

    A parent record the user may not read contributes nothing — the path yields
    no value rather than the parent's data, so a relationship query cannot be
    used to reach around record-level sharing.
    """

    def __init__(self, ctx: Ctx) -> None:
        self.ctx = ctx
        self._cache: dict[tuple[str, str], sqlite3.Row | None] = {}

    def _parent(self, sobject: str, record_id: str) -> sqlite3.Row | None:
        key = (sobject, record_id)
        if key not in self._cache:
            row = access.fetch_record(self.ctx, sobject, record_id)
            if row is not None and not access.can_read_record(self.ctx, sobject, row):
                row = None
            self._cache[key] = row
        return self._cache[key]

    def row_for(self, path: _ResolvedPath, row: sqlite3.Row) -> sqlite3.Row | None:
        current = row
        for lookup, target in zip(path.hops, path.hop_objects):
            column = lookup["api_name"]
            value = current[column] if column in current.keys() else None
            if not value:
                return None
            parent = self._parent(target, value)
            if parent is None:
                return None
            current = parent
        return current

    def raw(self, path: _ResolvedPath, row: sqlite3.Row) -> Any:
        """The value as the API renders it (the un-prefixed column)."""
        target = self.row_for(path, row)
        if target is None:
            return None
        name = access.physical_column(path.field)
        return target[name] if name in target.keys() else None

    def sortable(self, path: _ResolvedPath, row: sqlite3.Row) -> Any:
        """The value to compare and sort on (``_utc_`` shadow for datetimes)."""
        target = self.row_for(path, row)
        if target is None:
            return None
        name = access.sortable_column(path.field)
        return target[name] if name in target.keys() else None


# ===========================================================================
# SOQL — WHERE evaluation
# ===========================================================================


def _type_error(field: sqlite3.Row, literal: _Literal) -> errors.InvalidArgument:
    return errors.malformed_query(
        f"value of filter criterion for field '{field['api_name']}' must be of "
        f"type {field['data_type']}: {literal.text}",
        fields=[field["api_name"]],
    )


def _like_pattern(pattern: str) -> re.Pattern[str]:
    """SOQL ``LIKE`` -> a regex. ``%`` is any run, ``_`` one character."""
    out = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "\\" and index + 1 < len(pattern):
            out.append(re.escape(pattern[index + 1]))
            index += 2
            continue
        if char == "%":
            out.append(".*")
        elif char == "_":
            out.append(".")
        else:
            out.append(re.escape(char))
        index += 1
    return re.compile("".join(out), re.IGNORECASE | re.DOTALL)


def _coerce(field: sqlite3.Row, literal: _Literal) -> Any:
    """The literal, in the same space as the column's stored value."""
    data_type = field["data_type"]
    if literal.kind == "null":
        return None
    if data_type == "boolean":
        if literal.kind != "bool":
            raise _type_error(field, literal)
        return bool(literal.value)
    if data_type in NUMERIC:
        if literal.kind != "number":
            raise _type_error(field, literal)
        return float(literal.value)
    if data_type in IDLIKE:
        if literal.kind != "string":
            raise _type_error(field, literal)
        # A malformed id in a filter is an error in the real API too, rather
        # than a filter that matches nothing.
        return access.normalise_id(literal.value)
    if data_type == "date":
        if literal.kind != "date":
            raise _type_error(field, literal)
        return literal.value.isoformat()
    if data_type == "datetime":
        if literal.kind != "datetime":
            raise _type_error(field, literal)
        return recurrence.utc_instant(literal.value)
    if data_type in TEXTUAL:
        if literal.kind != "string":
            raise _type_error(field, literal)
        return literal.value
    raise _type_error(field, literal)


def _check_comparison(ctx: Ctx, field: sqlite3.Row, operator: str,
                      literal: _Literal) -> None:
    """Everything about one comparison that does **not** depend on a row.

    Whether ``StartDateTime LIKE TODAY`` is a legal query is a fact about the
    query. Deciding it inside the per-row evaluator made it a fact about the
    *caller*: ``AND`` short-circuits, so a conjunct that never gets evaluated
    never gets type-checked, and ``WHERE Subject = 'zzz' AND StartDateTime LIKE
    TODAY`` answered ``[]`` while the same two conjuncts the other way round
    were refused. Worse, ``_table_rows`` applies sharing *before* the filter, so
    the verdict tracked how many rows the caller could see — a query refused for
    one user and quietly answered for another.

    So every refusal that can be decided from ``(field, operator, literal)``
    alone lives here, and this runs once per comparison at plan time, after path
    resolution (a hidden field must still answer ``INVALID_FIELD``, so it is
    indistinguishable from a field that does not exist) and before any row is
    fetched. :func:`_compare` calls it too, so the two can never drift.
    """
    data_type = field["data_type"]

    if literal.kind == "date_literal":
        if data_type not in ("date", "datetime"):
            raise errors.malformed_query(
                f"date literal {literal.text} cannot be compared with "
                f"{field['api_name']} ({data_type})",
                fields=[field["api_name"]],
            )
        # Resolves the literal itself — an unknown name, a missing argument or
        # an out-of-range ``:n`` is refused here rather than on first row.
        recurrence.literal_bounds(ctx, literal.value, data_type)
        recurrence.check_operator(operator)
        return

    if operator == "LIKE":
        if data_type not in TEXTUAL and data_type not in IDLIKE:
            raise errors.malformed_query(
                f"LIKE is not supported on {field['api_name']} ({data_type})",
                fields=[field["api_name"]],
            )
        if literal.kind != "string":
            raise _type_error(field, literal)
        return

    if literal.kind == "null":
        if operator not in ("=", "!=", "<>"):
            raise errors.malformed_query(
                f"operator {operator!r} cannot be used with null",
                fields=[field["api_name"]],
            )
        return

    if operator not in ("=", "!=", "<>", "<", "<=", ">", ">="):
        raise errors.malformed_query(f"unknown operator {operator!r}")

    _coerce(field, literal)


def _compare(ctx: Ctx, field: sqlite3.Row, value: Any, operator: str,
             literal: _Literal) -> bool:
    """One scalar comparison, with SOQL's semantics rather than SQL's."""
    data_type = field["data_type"]

    # Re-run rather than assume the plan-time pass happened: this function is
    # the one that must never mis-answer, and the checks are cheap.
    _check_comparison(ctx, field, operator, literal)

    if literal.kind == "date_literal":
        low, high = recurrence.literal_bounds(ctx, literal.value, data_type)
        return recurrence.compare_to_range(value, operator, low, high)

    if operator == "LIKE":
        if value is None:
            return False
        return bool(_like_pattern(literal.value).fullmatch(str(value)))

    if literal.kind == "null":
        if operator == "=":
            return value is None
        return value is not None

    target = _coerce(field, literal)

    if value is None:
        # SOQL's rule, and the one most often got wrong: a null field satisfies
        # `!=` (and NOT IN), but nothing else.
        return operator in ("!=", "<>")

    if data_type == "boolean":
        left: Any = bool(value)
    elif data_type in NUMERIC:
        left = float(value)
    elif data_type in TEXTUAL:
        left, target = str(value).casefold(), str(target).casefold()
    else:
        left = str(value)
        target = str(target)

    if operator == "=":
        return left == target
    if operator in ("!=", "<>"):
        return left != target
    if operator == "<":
        return left < target
    if operator == "<=":
        return left <= target
    if operator == ">":
        return left > target
    if operator == ">=":
        return left >= target
    raise errors.malformed_query(f"unknown operator {operator!r}")


def _evaluate(ctx: Ctx, node: Any, row: sqlite3.Row,
              paths: dict[tuple[str, ...], _ResolvedPath],
              resolver: _RowResolver) -> bool:
    if node is None:
        return True
    if isinstance(node, _BoolOp):
        if node.operator == "AND":
            return all(_evaluate(ctx, item, row, paths, resolver)
                       for item in node.operands)
        if node.operator == "OR":
            return any(_evaluate(ctx, item, row, paths, resolver)
                       for item in node.operands)
        return not _evaluate(ctx, node.operands[0], row, paths, resolver)

    path = paths[node.path]
    value = resolver.sortable(path, row)
    if node.operator == "IN":
        return any(_compare(ctx, path.field, value, "=", literal)
                   for literal in node.values)
    if node.operator == "NOT IN":
        return not any(_compare(ctx, path.field, value, "=", literal)
                       for literal in node.values)
    return _compare(ctx, path.field, value, node.operator, node.values[0])


def _condition_paths(ctx: Ctx, root: str, node: Any,
                     found: dict[tuple[str, ...], _ResolvedPath]) -> None:
    """Resolve (and permission-check) every path a WHERE tree mentions."""
    if node is None:
        return
    if isinstance(node, _BoolOp):
        for operand in node.operands:
            _condition_paths(ctx, root, operand, found)
        return
    if node.path not in found:
        found[node.path] = _resolve_path(ctx, root, node.path)


def _check_condition_types(ctx: Ctx, node: Any,
                           paths: dict[tuple[str, ...], _ResolvedPath]) -> None:
    """Type-check every comparison in a WHERE tree, before any row is fetched.

    The companion of :func:`_condition_paths`: that one decides whether the
    caller may *name* each field, this one whether the operator and the literal
    make sense against it. Both are plan-time on purpose — a refusal that
    depends on which rows survived sharing is a refusal that turns into a
    plausible empty answer for whoever can see the fewest records.

    ``IN``/``NOT IN`` are checked as ``=`` against each element, which is
    exactly how :func:`_evaluate` spells them.
    """
    if node is None:
        return
    if isinstance(node, _BoolOp):
        for operand in node.operands:
            _check_condition_types(ctx, operand, paths)
        return
    field = paths[node.path].field
    operator = "=" if node.operator in ("IN", "NOT IN") else node.operator
    for literal in node.values:
        _check_comparison(ctx, field, operator, literal)


# ===========================================================================
# SOQL — ordering
# ===========================================================================


def _sort_value(field: sqlite3.Row, value: Any) -> Any:
    data_type = field["data_type"]
    if data_type in NUMERIC:
        return float(value)
    if data_type == "boolean":
        return int(bool(value))
    return str(value).casefold()


def _apply_order(rows: list[sqlite3.Row], keys: Sequence[_OrderKey],
                 paths: dict[tuple[str, ...], _ResolvedPath],
                 resolver: _RowResolver) -> list[sqlite3.Row]:
    """Sort by each key in turn, least significant first (stable sorts).

    Ties break on ``Id`` ascending because the documentation guarantees no
    ordering at all and an arbitrary one would make replays non-deterministic.
    """
    ordered = sorted(rows, key=lambda row: row["Id"])
    for key in reversed(list(keys)):
        path = paths[key.path]

        # Under reverse=True the sort flips the ranks too, so they are
        # pre-flipped here and NULLS FIRST keeps meaning "first" either way.
        if key.descending:
            null_rank = 1 if key.nulls_first else 0
        else:
            null_rank = 0 if key.nulls_first else 1
        value_rank = 1 - null_rank

        def sort_key(row: sqlite3.Row, path: _ResolvedPath = path,
                     null_rank: int = null_rank, value_rank: int = value_rank
                     ) -> tuple[int, Any]:
            value = resolver.sortable(path, row)
            if value is None:
                return (null_rank, _sort_placeholder(path.field))
            return (value_rank, _sort_value(path.field, value))

        ordered.sort(key=sort_key, reverse=key.descending)
    return ordered


def _sort_placeholder(field: sqlite3.Row) -> Any:
    """A comparable stand-in so null rows never compare against a real value."""
    return 0.0 if field["data_type"] in NUMERIC or field["data_type"] == "boolean" \
        else ""


# ===========================================================================
# SOQL — execution
# ===========================================================================


class _ReadTally:
    """Which records of which objects reached the agent, for the ledger.

    One ``data_read`` per sObject rather than one per call, because the effect's
    ``resource_type`` is what lets grading ask "what did this agent read about
    Cases" without parsing payloads — and one ``soqlQuery`` can touch three
    objects (the queried one, a child collection, a traversed parent).

    ``omitted_fields`` is deliberately **empty** for the query tools: on this
    path every returned field was named by the agent, and naming a field
    field-level security hides is *refused* (``INVALID_FIELD``) rather than
    quietly dropped, so no successful SOQL or SOSL response ever has a field
    withheld from it. The tools that serialise every visible field
    (``listRecentSobjectRecords``, ``getRelatedRecords``) do report what FLS kept
    back — that is where the flag means something.
    """

    def __init__(self) -> None:
        self.by_object: dict[str, list[str]] = {}

    def add(self, sobject: str, record_ids: Iterable[str]) -> None:
        bucket = self.by_object.setdefault(sobject, [])
        seen = set(bucket)
        for record_id in record_ids:
            if record_id not in seen:
                seen.add(record_id)
                bucket.append(record_id)

    def flush(self, ctx: Ctx, **payload: Any) -> None:
        if not self.by_object:
            # "Asked, and nothing came back" is a different fact from "never
            # asked", so an empty result still records.
            access.record_read(ctx, None, [], **payload)
            return
        for sobject, ids in self.by_object.items():
            access.record_read(ctx, sobject, ids, **payload)


def _charge(ctx: Ctx, rows: int) -> None:
    """Spend the documented 50,000-records-per-transaction budget.

    ``Ctx.open`` always installs one; a context built by hand may not, and a
    missing budget must not silently become "unlimited by accident" — it becomes
    "unlimited on purpose", which is what a direct construction asked for.
    """
    if ctx.budget is not None:
        ctx.budget.charge(rows)


def _table_rows(ctx: Ctx, sobject: str) -> list[sqlite3.Row]:
    """Every live row of an object the running user may see.

    Deleted rows are excluded because SOQL does not return Recycle Bin rows
    without ``ALL ROWS``, which this evaluator refuses rather than approximates.
    """
    table = access.table_name(ctx, sobject)
    rows = ctx.conn.execute(f'SELECT * FROM "{table}" ORDER BY "Id"').fetchall()
    return access.filter_readable(ctx, sobject, rows)


def _child_rows(ctx: Ctx, relationship: sqlite3.Row, parent_id: str
                ) -> list[sqlite3.Row]:
    table = access.table_name(ctx, relationship["child_sobject"])
    rows = ctx.conn.execute(
        f'SELECT * FROM "{table}" WHERE "{relationship["child_field"]}" = ? '
        f'ORDER BY "Id"',
        (parent_id,),
    ).fetchall()
    return access.filter_readable(ctx, relationship["child_sobject"], rows)


def _filter_sort_slice(ctx: Ctx, query: _Query, sobject: str,
                       rows: list[sqlite3.Row], resolver: _RowResolver
                       ) -> list[sqlite3.Row]:
    """WHERE, then ORDER BY, then OFFSET/LIMIT — in SOQL's order."""
    paths: dict[tuple[str, ...], _ResolvedPath] = {}
    _condition_paths(ctx, sobject, query.where, paths)
    _check_condition_types(ctx, query.where, paths)
    for key in query.order_by:
        if key.path not in paths:
            paths[key.path] = _resolve_path(ctx, sobject, key.path)

    if query.where is not None:
        rows = [row for row in rows
                if _evaluate(ctx, query.where, row, paths, resolver)]
    if query.order_by:
        rows = _apply_order(rows, query.order_by, paths, resolver)
    if query.offset:
        rows = rows[query.offset:]
    if query.limit is not None:
        rows = rows[: query.limit]
    return rows


def _run_query(ctx: Ctx, query: _Query, tally: _ReadTally) -> list[dict[str, Any]]:
    sobject_row = access.require_object(ctx, query.from_object, "read")
    sobject = sobject_row["api_name"]
    if not sobject_row["is_queryable"]:
        raise errors.invalid_type(query.from_object)

    count_items = [item for item in query.select if isinstance(item, _CountItem)]
    if count_items and len(query.select) > 1:
        raise errors.malformed_query(
            "COUNT() cannot be combined with other select items; SOQL requires "
            "an aggregate query to select only aggregates."
        )

    resolver = _RowResolver(ctx)
    rows = _table_rows(ctx, sobject)

    # -- aggregate form ---------------------------------------------------
    if count_items:
        item = count_items[0]
        path = _resolve_path(ctx, sobject, item.path) if item.path else None
        rows = _filter_sort_slice(ctx, query, sobject, rows, resolver)
        if path is None:
            total = len(rows)
        else:
            total = sum(
                1 for row in rows if resolver.sortable(path, row) is not None
            )
        _charge(ctx, 1)
        # The count is not "records read": no record content reaches the agent,
        # but the fact that the object was interrogated is still worth a trace.
        tally.add(sobject, [])
        return [{item.alias: total}]

    # -- record form ------------------------------------------------------
    simple: list[str] = []
    parents: list[_ResolvedPath] = []
    children: list[tuple[sqlite3.Row, _Query]] = []
    for item in query.select:
        if isinstance(item, _FieldItem):
            path = _resolve_path(ctx, sobject, item.path)
            if len(item.path) == 1:
                simple.append(path.field["api_name"])
            else:
                parents.append(path)
        elif isinstance(item, _SubQueryItem):
            relationship = access.child_relationship(
                ctx, sobject, item.query.from_object
            )
            if relationship is None:
                raise errors.malformed_query(
                    f"Didn't understand relationship "
                    f"'{item.query.from_object}' in FROM part of query call. "
                    f"If you are attempting to use a custom relationship, be "
                    f"sure to append the '__r' after the custom relationship "
                    f"name.",
                    sobject=sobject,
                )
            access.require_object(ctx, relationship["child_sobject"], "read")
            if any(isinstance(inner, _SubQueryItem) for inner in item.query.select):
                raise errors.unsupported_syntax("nested child subquery")
            if any(isinstance(inner, _CountItem) for inner in item.query.select):
                raise errors.unsupported_syntax("COUNT() inside a child subquery")
            children.append((relationship, item.query))

    # Resolve every subquery path up front. Doing it lazily inside the row loop
    # would mean a subquery naming a field that does not exist went unnoticed
    # whenever the outer query happened to match no rows — the query would look
    # valid on Monday and fail on Tuesday.
    child_plans: list[tuple[sqlite3.Row, _Query, list[str], list[_ResolvedPath]]] = []
    for relationship, subquery in children:
        child_object = relationship["child_sobject"]
        child_fields: list[str] = []
        child_parents: list[_ResolvedPath] = []
        for inner in subquery.select:
            inner_path = _resolve_path(ctx, child_object, inner.path)
            if len(inner.path) == 1:
                child_fields.append(inner_path.field["api_name"])
            else:
                child_parents.append(inner_path)
        child_paths: dict[tuple[str, ...], _ResolvedPath] = {}
        _condition_paths(ctx, child_object, subquery.where, child_paths)
        # …and type-check it here too, not only inside `_filter_sort_slice`:
        # that one runs per parent row, so an outer query matching nothing would
        # otherwise leave a malformed subquery predicate unexamined.
        _check_condition_types(ctx, subquery.where, child_paths)
        for key in subquery.order_by:
            if key.path not in child_paths:
                child_paths[key.path] = _resolve_path(ctx, child_object, key.path)
        child_plans.append((relationship, subquery, child_fields, child_parents))

    rows = _filter_sort_slice(ctx, query, sobject, rows, resolver)
    _charge(ctx, len(rows))

    records: list[dict[str, Any]] = []
    for row in rows:
        record = serialize.record(ctx, sobject, row, fields=simple)
        for path in parents:
            value = resolver.raw(path, row)
            if value is not None:
                serialize.set_path(
                    record, list(path.segments),
                    serialize.field_value(path.field, value),
                )
        for relationship, subquery, child_fields, child_parents in child_plans:
            child_object = relationship["child_sobject"]
            child_rows = _child_rows(ctx, relationship, row["Id"])
            child_resolver = _RowResolver(ctx)
            child_rows = _filter_sort_slice(
                ctx, subquery, child_object, child_rows, child_resolver
            )
            _charge(ctx, len(child_rows))
            serialised = []
            for child in child_rows:
                entry = serialize.record(
                    ctx, child_object, child, fields=child_fields
                )
                for inner_path in child_parents:
                    value = child_resolver.raw(inner_path, child)
                    if value is not None:
                        serialize.set_path(
                            entry, list(inner_path.segments),
                            serialize.field_value(inner_path.field, value),
                        )
                serialised.append(entry)
            if serialised:
                # An empty child collection is absent, not null — the same rule
                # serialize.py applies to an unset field.
                record[relationship["relationship_name"]] = serialised
            tally.add(child_object, [child["Id"] for child in child_rows])
        records.append(record)

    tally.add(sobject, [row["Id"] for row in rows])
    for path in parents:
        parent_ids = [
            parent["Id"]
            for parent in (resolver.row_for(path, row) for row in rows)
            if parent is not None
        ]
        if parent_ids:
            tally.add(path.sobject, parent_ids)
    return records


# ===========================================================================
# SOSL
# ===========================================================================

SEARCH_GROUPS = {
    "ALL": None,          # a bare FTS5 match covers every indexed column
    "NAME": "name",
    "EMAIL": "email",
    "PHONE": "phone",
}

_SOSL_RETURNING_RE = re.compile(
    r"([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*(?:,\s*)?", re.IGNORECASE
)


@dataclass
class _Sosl:
    term: str
    group: str
    returning: list[tuple[str, list[str]]]


def parse_sosl(text: str) -> _Sosl:
    """Parse a SOSL string, or raise. Exposed for tests."""
    if not isinstance(text, str) or not text.strip():
        raise errors.malformed_query("search must be a non-empty SOSL string")
    body = text.strip()
    if not body.upper().startswith("FIND"):
        raise errors.malformed_query(
            f"SOSL must begin with FIND {{searchTerm}}: {body!r}"
        )
    rest = body[4:].lstrip()
    if not rest.startswith("{"):
        raise errors.malformed_query(
            "the SOSL search term must be enclosed in braces, e.g. FIND {Acme}"
        )
    depth, index, term_chars = 0, 0, []
    while index < len(rest):
        char = rest[index]
        if char == "\\" and index + 1 < len(rest):
            term_chars.append(rest[index + 1])
            index += 2
            continue
        if char == "{":
            depth += 1
            if depth == 1:
                index += 1
                continue
        elif char == "}":
            depth -= 1
            if depth == 0:
                index += 1
                break
        term_chars.append(char)
        index += 1
    if depth != 0:
        raise errors.malformed_query("unterminated SOSL search term: missing '}'")
    term = "".join(term_chars).strip()
    if not term:
        raise errors.malformed_query("the SOSL search term must not be empty")

    tail = rest[index:].strip()
    group = "ALL"
    upper = tail.upper()
    if upper.startswith("IN "):
        match = re.match(r"IN\s+([A-Za-z_]+)\s+FIELDS\b", tail, re.IGNORECASE)
        if match is None:
            raise errors.malformed_query(
                f"expected 'IN <ALL|NAME|EMAIL|PHONE> FIELDS', found: {tail!r}"
            )
        name = match.group(1).upper()
        if name not in SEARCH_GROUPS:
            raise errors.unsupported_syntax(
                f"IN {name} FIELDS search group", language="SOSL"
            )
        group = name
        tail = tail[match.end():].strip()
        upper = tail.upper()

    returning: list[tuple[str, list[str]]] = []
    if upper.startswith("RETURNING"):
        clause = tail[len("RETURNING"):].strip()
        consumed = 0
        for match in _SOSL_RETURNING_RE.finditer(clause):
            if match.start() != consumed:
                break
            inner = match.group(2)
            if re.search(r"\b(WHERE|ORDER\s+BY|LIMIT|OFFSET)\b", inner,
                         re.IGNORECASE):
                raise errors.unsupported_syntax(
                    "WHERE / ORDER BY / LIMIT inside a RETURNING clause",
                    language="SOSL",
                )
            fields = [name.strip() for name in inner.split(",") if name.strip()]
            if not fields:
                raise errors.malformed_query(
                    f"RETURNING {match.group(1)}() requires at least one field"
                )
            returning.append((match.group(1), fields))
            consumed = match.end()
        if not returning:
            raise errors.malformed_query(
                f"could not parse the RETURNING clause: {clause!r}"
            )
        tail = clause[consumed:].strip()
    if tail:
        word = re.match(r"[A-Za-z_]+", tail)
        raise errors.unsupported_syntax(
            f"{word.group().upper() if word else tail!r} clause", language="SOSL"
        )
    return _Sosl(term, group, returning)


def _fts_expression(term: str) -> str:
    """Translate a SOSL search term into an FTS5 MATCH expression.

    Supported: quoted phrases, ``AND`` / ``OR`` / ``NOT`` / ``AND NOT``,
    parentheses and a trailing ``*``. The implicit operator between adjacent
    terms is **AND** — undocumented either way, and AND is the choice that
    cannot over-disclose. Every literal is quoted before it reaches FTS5, so a
    user searching for ``budget OR`` is not accidentally writing query syntax.
    """
    tokens = re.findall(r'"[^"]*"|\(|\)|[^\s()]+', term)
    out: list[str] = []
    previous_is_value = False
    index = 0
    while index < len(tokens):
        token = tokens[index]
        upper = token.upper()
        if token == "(":
            if previous_is_value:
                out.append("AND")
            out.append("(")
            previous_is_value = False
            index += 1
            continue
        if token == ")":
            out.append(")")
            previous_is_value = True
            index += 1
            continue
        if upper in ("AND", "OR"):
            if upper == "AND" and index + 1 < len(tokens) \
                    and tokens[index + 1].upper() == "NOT":
                out.append("NOT")
                index += 2
            else:
                out.append(upper)
                index += 1
            previous_is_value = False
            continue
        if upper == "NOT":
            # FTS5's NOT is binary (A NOT B), and so is SOSL's AND NOT. A
            # leading NOT has no meaning in either and is refused rather than
            # silently dropped.
            if not previous_is_value:
                raise errors.unsupported_syntax(
                    "a leading NOT with no preceding term", language="SOSL"
                )
            out.append("NOT")
            previous_is_value = False
            index += 1
            continue
        if token.startswith("*"):
            raise errors.unsupported_syntax(
                "a leading '*' wildcard", language="SOSL"
            )
        if "?" in token:
            raise errors.unsupported_syntax(
                "the single-character wildcard '?'", language="SOSL"
            )
        prefix = token.endswith("*")
        literal = token[:-1] if prefix else token
        if literal.startswith('"') and literal.endswith('"') and len(literal) >= 2:
            literal = literal[1:-1]
        literal = literal.replace('"', "")
        if not literal:
            raise errors.malformed_query(f"empty search term in: {term!r}")
        if previous_is_value:
            out.append("AND")
        out.append(f'"{literal}"' + ("*" if prefix else ""))
        previous_is_value = True
        index += 1
    if not out:
        raise errors.malformed_query(f"empty search term in: {term!r}")
    return " ".join(out)


#: Temp FTS table used to search an object whose index carries fields the
#: running user may not read. Same column layout as ``search_fts``, so the same
#: MATCH expression (including a search-group column filter) applies unchanged.
_FLS_INDEX = "sosl_fls_index"


def _restricted_search(ctx: Ctx, sobject: str, expression: str,
                       readable: dict[str, list[str]]) -> list[sqlite3.Row]:
    """Search one sObject through an index built from *readable* columns only.

    ``search_fts`` is one denormalised row per record covering every indexed
    field, and it is profile-agnostic — it has to be, because it is shared. Left
    alone, a bare ``FIND {…}`` would therefore match on the content of a field
    field-level security hides, which hands the agent a working oracle for that
    field: probe a phrase, see whether the record comes back. Salesforce does not
    search fields FLS hides from the user, so neither do we.

    Post-filtering the hits would close only half of it — a ``NOT`` term over
    hidden text would still change the answer — so the whole match for such an
    object runs against a per-user index instead. The corpus is one sObject's
    live records, which is why this is affordable at benchmark data volumes; the
    BM25 scores it produces are not comparable with the shared index's, and the
    ordering across groups shifts slightly as a result. ``find``'s relevance
    ranking is undocumented (README open question 7), so that is a cost worth
    paying to keep FLS intact, and it stays deterministic.
    """
    conn = ctx.conn
    conn.execute(f"DROP TABLE IF EXISTS temp.{_FLS_INDEX}")
    conn.execute(
        f"CREATE VIRTUAL TABLE temp.{_FLS_INDEX} USING fts5 ("
        f"record_id UNINDEXED, name, email, phone, other, "
        f"tokenize = 'unicode61')"
    )
    try:
        table = access.table_name(ctx, sobject)
        selected = sorted({name for names in readable.values() for name in names})
        # Not every indexed object is soft-deletable — ``User`` has no
        # ``IsDeleted`` column — and ``reindex_search`` makes the same check
        # before adding the clause.
        columns = {row["name"] for row in conn.execute(f'PRAGMA table_info("{table}")')}
        where = ' WHERE "IsDeleted" = 0' if "IsDeleted" in columns else ""
        rows = conn.execute(f'SELECT * FROM "{table}"{where}').fetchall()
        for row in rows:
            columns = set(row.keys())
            values = [
                " ".join(
                    str(row[name])
                    for name in readable.get(group, ())
                    if name in columns and row[name] not in (None, "")
                )
                for group in ("name", "email", "phone", "other")
            ]
            if selected and not any(values):
                continue
            conn.execute(
                f"INSERT INTO temp.{_FLS_INDEX} "
                f"(record_id, name, email, phone, other) VALUES (?, ?, ?, ?, ?)",
                (row["Id"], *values),
            )
        return conn.execute(
            f"SELECT record_id, bm25({_FLS_INDEX}) AS score "
            f"FROM temp.{_FLS_INDEX} WHERE {_FLS_INDEX} MATCH ?",
            (expression,),
        ).fetchall()
    finally:
        conn.execute(f"DROP TABLE IF EXISTS temp.{_FLS_INDEX}")


def _search_hits(ctx: Ctx, sosl: _Sosl, sobjects: Sequence[str]
                 ) -> list[tuple[str, str]]:
    """``(sObject, record id)`` ranked by relevance, best first.

    Ranking is FTS5's BM25 — a lexical stand-in for the "relevance-ranked text
    matching" the description asserts but never defines. Ties break on the
    record id so that two runs agree.

    Objects whose indexed fields are all readable by the running user are
    searched through the shared ``search_fts``; the rest go through
    :func:`_restricted_search`, so field-level security reaches the search index
    and not only the response.
    """
    expression = _fts_expression(sosl.term)
    column = SEARCH_GROUPS[sosl.group]
    if column:
        expression = f"{column} : ({expression})"

    shared: list[str] = []
    restricted: list[str] = []
    for sobject in sobjects:
        readable, hidden = access.readable_search_columns(ctx, sobject)
        (restricted if hidden else shared).append(sobject)

    scored: list[tuple[float, str, str]] = []
    try:
        if shared or not sobjects:
            sql = (
                "SELECT sobject, record_id, bm25(search_fts) AS score "
                "FROM search_fts WHERE search_fts MATCH ?"
            )
            params: list[Any] = [expression]
            if sobjects:
                sql += f" AND sobject IN ({', '.join('?' for _ in shared)})"
                params.extend(shared)
            scored.extend(
                (row["score"], row["sobject"], row["record_id"])
                for row in ctx.conn.execute(sql, params)
            )
        for sobject in restricted:
            readable, _ = access.readable_search_columns(ctx, sobject)
            scored.extend(
                (row["score"], sobject, row["record_id"])
                for row in _restricted_search(ctx, sobject, expression, readable)
            )
    except sqlite3.OperationalError as exc:
        raise errors.malformed_query(
            f"could not parse the SOSL search term: {sosl.term!r}"
        ) from exc
    return [(sobject, record_id) for _, sobject, record_id in sorted(scored)]


# ===========================================================================
# The six tools
# ===========================================================================


def getObjectSchema(ctx: Ctx, **arguments: Any) -> dict[str, Any]:
    """Index mode with no argument, detail mode with ``object-name``.

    Both serialisations are undocumented (RECON open question 3) and live in
    ``serialize.schema_index`` / ``schema_detail``; this function is the routing
    between the two modes plus the ledger entry. Field-level security applies to
    the *schema* as well as to the data: a field the running user cannot read is
    absent from detail mode, because listing it would leak the field name and
    hand the agent something to ask for.

    A present-but-empty ``object-name`` is an error rather than a silent fall
    back to index mode: "Omit to get the compact index" is the documented way to
    ask for the index, and treating ``""`` as an omission would answer a
    different question than the agent asked.
    """
    _reject_unknown(arguments, {"object-name"})
    name = _string_argument(arguments, "object-name", required=False)

    if name is None:
        result = serialize.schema_index(ctx)
        access.record_read(
            ctx, None, [], mode="index",
            objects=[entry["name"] for entry in result["objects"]],
        )
        return result

    if not name.strip():
        raise errors.invalid_type(name)
    result = serialize.schema_detail(ctx, name)
    access.record_read(
        ctx, result["name"], [], mode="detail",
        omitted_fields=serialize.omitted_field_names(ctx, result["name"]),
        fieldCount=len(result["fields"]),
    )
    return result


def soqlQuery(ctx: Ctx, **arguments: Any) -> list[dict[str, Any]]:
    """Execute a SOQL query. Returns a bare array, exactly as documented.

    The supported grammar, the refusals and the SOQL-versus-SQL semantics are in
    the module docstring. Three properties worth restating here because they are
    where a plausible implementation goes wrong:

    * **Sharing is applied before LIMIT**, so ``LIMIT 10`` returns ten records
      the user may see, not ten rows of which some are then dropped.
    * **The 50,000-record transaction budget counts everything returned** —
      parent records, child subquery rows and the top-level rows alike — and is
      charged per tool call (see ``access.QueryBudget``).
    * **No default LIMIT is imposed**, because the docs' own worked example
      (``postman-testing.html``) has none.
    """
    _reject_unknown(arguments, {"query"})
    text = _string_argument(arguments, "query", required=True) or ""
    query = parse_soql(text)
    tally = _ReadTally()
    records = _run_query(ctx, query, tally)
    tally.flush(ctx, soql=text.strip(), resultCount=len(records))
    return records


def find(ctx: Ctx, **arguments: Any) -> dict[str, list[dict[str, Any]]]:
    """Execute a SOSL search across objects. Returns groups keyed by sObject.

    Decisions, all forced by gaps in the documentation:

    * **No ``RETURNING`` clause** — undocumented (which objects are searched,
      which fields come back). Every searchable object the running user may read
      is searched, and each record comes back with **``Id`` only**, which is what
      the REST search API returns in the same situation. Inventing a field set
      would publish a contract the vendor never described.
    * **The 2,000-record cap is across all groups**, not per group: the
      description says "a maximum of 2,000 records total". It truncates the
      ranked list rather than raising, because the sentence describes a return
      size, not an error.
    * **Groups with no matches are absent** from the result rather than present
      and empty, so "no Contacts matched" and "Contacts were not searched" do not
      render identically.
    * An object that is not searchable answers ``INVALID_TYPE``, the same answer
      an unknown object gets.
    """
    _reject_unknown(arguments, {"search"})
    text = _string_argument(arguments, "search", required=True) or ""
    sosl = parse_sosl(text)

    requested: list[tuple[str, list[str] | None]] = []
    if sosl.returning:
        for name, fields in sosl.returning:
            row = access.require_object(ctx, name, "read")
            if not row["is_searchable"]:
                raise errors.invalid_type(name)
            resolved = [
                access.require_field_readable(ctx, row["api_name"], field)["api_name"]
                for field in fields
            ]
            requested.append((row["api_name"], resolved))
    else:
        for row in ctx.conn.execute(
            "SELECT api_name FROM sobjects WHERE is_searchable = 1 ORDER BY sort_order"
        ):
            if access.can_read_object(ctx, row["api_name"]):
                requested.append((row["api_name"], ["Id"]))

    fields_for = dict(requested)
    if not requested:
        # A profile with no readable searchable object searches nothing. Without
        # this the object filter would be dropped from the SQL and the search
        # would answer with every object in the index.
        access.record_read(ctx, None, [], sosl=text.strip(),
                           searchGroup=sosl.group, resultCount=0, truncated=False)
        return {}
    hits = _search_hits(ctx, sosl, [name for name, _ in requested])

    limit = int(ctx.meta("sosl_record_limit", "2000"))
    groups: dict[str, list[dict[str, Any]]] = {}
    tally = _ReadTally()
    total = 0
    for sobject, record_id in hits:
        if total >= limit:
            break
        row = access.fetch_record(ctx, sobject, record_id)
        if row is None or not access.can_read_record(ctx, sobject, row):
            continue
        groups.setdefault(sobject, []).append(
            serialize.record(ctx, sobject, row, fields=fields_for[sobject])
        )
        tally.add(sobject, [record_id])
        total += 1

    tally.flush(
        ctx, sosl=text.strip(), searchGroup=sosl.group, resultCount=total,
        truncated=total >= limit and len(hits) > total,
    )
    return groups


def getUserInfo(ctx: Ctx, **arguments: Any) -> dict[str, Any]:
    """The running user's identity and context.

    The payload is ``serialize.identity``; no key name is documented anywhere, so
    every key there is a decision recorded in that function. What matters at this
    layer is that ``localTime`` and ``timeZone`` come from the *frozen* clock and
    the *user's* zone — the description tells the agent to "apply the user’s time
    and locale when interpreting date-based requests", and every SOQL date
    literal this module evaluates resolves in that same zone.

    It is a read of the User record, so it records a ``data_read``: an identity
    lookup is exactly the step the description prescribes before filtering
    queries to "my" records, and a trace that omitted it would lose the link.
    """
    _reject_unknown(arguments, set())
    identity = serialize.identity(ctx)
    access.record_read(ctx, "User", [ctx.user_id], scope="identity")
    return identity


def listRecentSobjectRecords(ctx: Ctx, **arguments: Any) -> list[dict[str, Any]]:
    """Recently viewed records of one object, most recent first.

    Decisions the docs leave open (RECON open question 9):

    * **Source**: ``recently_viewed``, which ``state/schema.sql`` declares the
      single source of truth. The description says "viewed or modified" while
      both the ordering clause and the Outputs line say only "last viewed date";
      the two ordering statements win, and modification alone does not make a
      record recent.
    * **Reads do not write view history**
      (``access.READS_WRITE_VIEW_HISTORY``), so querying a record does not make
      it "recent" — matching the real product, where plain SOQL leaves
      ``LastViewedDate`` alone.
    * **Ordering** is last-viewed **descending**; "recent" with an
      oldest-first list would be useless. Ties break on record id.
    * **Fields**: every field the running user may read. There is no
      field-selection parameter and no documented field set, so returning
      everything visible is the only answer that does not invent one — and FLS
      still removes what the user may not see.
    * **No cap**: the docs publish none for this tool, unlike ``find`` and
      ``soqlQuery``. A record that has since been deleted, or whose sharing has
      been revoked, silently drops out of the list.
    """
    _reject_unknown(arguments, {"sobject-name"})
    name = _string_argument(arguments, "sobject-name", required=True) or ""
    sobject = access.require_object(ctx, name, "read")["api_name"]

    rows = ctx.conn.execute(
        "SELECT record_id FROM recently_viewed WHERE user_id = ? AND sobject = ? "
        "ORDER BY _utc_last_viewed_date DESC, record_id",
        (ctx.user_id, sobject),
    ).fetchall()

    records: list[dict[str, Any]] = []
    seen_ids: list[str] = []
    for row in rows:
        record = access.fetch_record(ctx, sobject, row["record_id"])
        if record is None or not access.can_read_record(ctx, sobject, record):
            continue
        records.append(serialize.record(ctx, sobject, record))
        seen_ids.append(record["Id"])

    access.record_read(
        ctx, sobject, seen_ids,
        omitted_fields=serialize.omitted_field_names(ctx, sobject),
        scope="recentlyViewed",
    )
    return records


def getRelatedRecords(ctx: Ctx, **arguments: Any) -> list[dict[str, Any]]:
    """Related records reached through a ``relationship-path``.

    The path grammar and its arity are the biggest documented gaps on this
    surface, and both are settled in ``access.resolve_relationship_path`` rather
    than here: dot-separated segments, child relationship names taking precedence
    over parent lookups, no indexes and no embedded filters, access re-checked at
    every hop so a path cannot reach around sharing. **Reads return the whole
    array** — the arity policy that refuses an ambiguous write
    (``access.RELATED_WRITE_ARITY``) deliberately does not apply here, because
    "Array of related records" is exactly what this tool's Outputs line promises.

    Undocumented and decided here: zero related records is an **empty array**,
    not an error (the Outputs line says "array"); ordering is by record id, since
    no ordering is guaranteed and an arbitrary one would be unreplayable; and the
    field set is everything the user may read, there being no field-selection
    parameter.
    """
    _reject_unknown(arguments, {"sobject-name", "id", "relationship-path"})
    name = _string_argument(arguments, "sobject-name", required=True) or ""
    record_id = _string_argument(arguments, "id", required=True) or ""
    path = _string_argument(arguments, "relationship-path", required=True) or ""

    target = access.resolve_relationship_path(ctx, name, record_id, path,
                                              action="read")
    records = serialize.records(ctx, target.sobject, target.records)
    access.record_read(
        ctx, target.sobject, [row["Id"] for row in target.records],
        omitted_fields=serialize.omitted_field_names(ctx, target.sobject),
        relationshipPath=".".join(target.path),
        parentSobject=target.parent_sobject,
        parentId=target.parent_id,
        direction=target.direction,
    )
    return records


__all__ = [
    "getObjectSchema",
    "soqlQuery",
    "find",
    "getUserInfo",
    "listRecentSobjectRecords",
    "getRelatedRecords",
    "parse_soql",
    "parse_sosl",
]
