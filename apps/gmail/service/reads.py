"""The five read tools -- and the Gmail query language they are built on.

``get_message`` / ``get_thread`` / ``list_drafts`` / ``list_labels`` /
``search_threads``. The four label tools and the two create tools are
``writes.py``; identity, resolution, label membership, the ledger, pagination,
serialisation and time all live in ``access.py`` / ``serialize.py`` /
``time_rules.py`` and are *used* here, never re-implemented.

This module is qualitatively harder than
``apps/google_calendar/service/reads.py`` for the same reason
``apps/salesforce/service/reads.py`` is: one parameter carries a real language.
``search_threads.query`` (and ``list_drafts.query``) is this app's SOQL. Its
field description embeds Google's entire Gmail search-operator reference, so
every operator below is a *promise the published tool text makes to the agent*,
not a feature we chose.

==========================================================================
THE GRAMMAR THIS EVALUATOR SUPPORTS
==========================================================================
::

    query      := or_expr
    or_expr    := and_expr ( "OR" and_expr )*
    and_expr   := unary ( "AND"? unary )*            -- juxtaposition is AND
                | unary "AROUND" <n> unary
    unary      := "-" unary | primary
    primary    := "(" query ")"                      -- grouping
                | "{" unary+ "}"                     -- brace group: OR
                | <operator> ":" value
                | '"' phrase '"'                     -- exact phrase
                | "+" word                           -- exact word, no variants
                | word                               -- bare word
    value      := "(" query ")" | '"' phrase '"' | word

``AND`` and ``OR`` are recognised **only in upper case**, as in real Gmail;
``from:amy or from:david`` searches for the word "or". Whitespace is the AND
operator, so ``project proposal has:attachment`` is three ANDed terms -- that is
the docs' own fourth example.

Operators, all of them documented in the ``query`` description verbatim:

===========================  ==============================================
``from: to: cc: bcc:``       address match (see "address matching" below)
``deliveredto: list:``       ditto, against ``delivered_to`` / ``list_id``
``after: newer:``            ``YYYY/MM/DD``, inclusive of the named local day
``before: older:``           ``YYYY/MM/DD``, exclusive of the named local day
``older_than: newer_than:``  durations (``1y``, ``2d``) against the frozen clock
``subject:``                 words / phrase / ``( … )`` group, subject only
``has:``                     ``attachment`` ``drive`` ``youtube`` ``document``
                             ``userlabels`` ``nouserlabels`` ``<colour>-star``
``filename:``                attachment name, extension, or a name component
``"…"``                      exact phrase (no variants, order significant)
``+word``                    exact word (no variants)
``rfc822msgid:``             the ``Message-ID`` header, ``<>`` optional
``AROUND <n>``               two words within *n* tokens, either order
``label:``                   label **ID** -- ``list_labels`` for user label IDs
``category:``                one of the seven documented category names
``in:``                      ``archive snoozed trash sent inbox draft anywhere``
``is:``                      ``important starred unread read muted``
``size:``                    exact byte count (see decision Q7)
``larger: smaller:``         byte count with an optional ``K``/``M``/``G``
``AND OR { } - ( )``         logic and grouping
===========================  ==============================================

**Everything outside that list is refused by name**, through
``errors.unsupported_query_syntax``, and never approximated or ignored.
``apps/salesforce``'s README calls silently-unsupported aggregation its worst
remaining gap; the lesson is a rule here. Refused, each by name:

* ``in:spam``, ``in:starred``, ``in:important``, ``in:unread``, ``in:chat``, and
  every other ``in:`` value outside the documented seven. Real Gmail has
  ``in:spam``; this tool's description does not list it, and spam is still
  reachable through ``in:anywhere`` and ``label:SPAM``.
* ``is:`` values outside the documented five (``is:snoozed``, ``is:chat``,
  ``is:sent``, …).
* ``has:`` values outside the documented four plus ``userlabels`` /
  ``nouserlabels`` / ``<colour>-star``.
* ``category:`` values outside the documented seven.
* star colours outside the six ``state/schema.sql`` can represent
  (``has:yellow-star`` works, ``has:purple-question-star`` is refused).
* duration units other than ``d`` / ``m`` / ``y`` (``time_rules.parse_duration``
  refuses ``3w`` loudly rather than guessing).
* a unit suffix on ``size:`` (``size:10M``) -- ``size:`` is documented "in
  bytes", and ``larger:``/``smaller:`` are the forms that take ``10M``.
* an operator term **inside** a grouped operator value (``subject:(is:unread)``).
* ``AROUND`` whose operands are not plain words, and ``AROUND`` mixing a scoped
  operand with an unscoped one (``subject:x AROUND 3 y``) -- evaluating that as
  one proximity term would silently drop the ``subject:`` restriction, so it is
  refused and ``subject:(x AROUND 3 y)``, which says the scoped thing, works.
* a term with no searchable characters at all (``-``, ``!!!``).
* any operator name the description does not list (``deliveredto`` is listed,
  ``rfc822msgid`` is listed, ``cc-to`` is not). A bare URL is caught by this
  rule -- ``https://example.com`` is refused as the unknown operator ``https:``
  rather than searched as text; quoting it (``"https://example.com"``) searches
  it.

==========================================================================
DECISIONS THE DOCUMENTATION DOES NOT MAKE
==========================================================================

Numbered Q1.. so tests and the README can cite them; RECON numbers cited where
one exists.

**Q1 -- thread-level matching (documented, counter-intuitive, load-bearing).**
``search_threads``' own description promises, verbatim: "Threads with excluded
criteria may still appear in the results. This occurs because Gmail identifies
matching messages first. For example, if you search for -is:starred, Gmail will
find an entire thread if it contains at least one unstarred message, even if
other emails in that same conversation are starred." So the query is evaluated
over **messages**, the result set is the **threads** those messages belong to,
and every returned thread carries all of its (corpus-visible) messages --
including the ones that contradict the query. The seed's ``arch_review`` thread
exists to demonstrate it.

**Q2 -- the default corpus.** "If omitted, all threads (excluding spam and trash
by default) are listed", "Archived and sent messages are included by default",
"Drafts are explicitly excluded by default by the tool". So the default corpus
for ``search_threads`` is every message that is not in TRASH and not in SPAM,
archived and sent included, drafts excluded entirely. The exclusions are lifted
by an **explicit, positive** request: ``includeTrash: true`` (TRASH),
``in:trash`` (TRASH), ``in:anywhere`` (TRASH and SPAM), ``label:TRASH`` /
``label:SPAM`` (that label), ``in:draft`` (drafts). Positive means "not under an
odd number of negations": ``-in:trash`` does not lift anything, which is the
only reading under which ``-in:trash`` is not a no-op. Without this rule
``label:SPAM`` would return nothing, for ever, silently -- the exact failure
mode this project refuses to ship.

**Q3 -- drafts in ``search_threads``.** A draft is not a ``Message`` and
``Thread.messages`` is typed as ``Message[]``, so a matching draft can only
contribute **its thread**, never a message entry. A draft with no ``threadId``
(``create_draft`` with no ``replyToMessageId`` produces one, and the seed ships
two) therefore cannot appear in ``search_threads`` results at all -- there is no
thread to return. ``list_drafts`` is the only tool that can see it.

**Q4 -- ordering.** Undocumented everywhere. ``search_threads`` returns threads
newest-first by the most recent *returned* message in each thread, ties broken
by thread id ascending; ``list_drafts`` returns drafts newest-first by creation
instant, ties broken by draft id; ``list_labels`` returns user labels in
``access.sort_label_ids`` order (``Label_2`` before ``Label_10``). Some total
order is mandatory -- an unstable one makes the state digest and every
pagination test meaningless -- and newest-first is what every mail client does
and what the tool's own example prompts ("the latest message in that thread")
assume.

**Q5 -- ``list_drafts.query``.** The field is documented only by five examples
(``subject:…``, ``from:…``, ``to:… AND newer_than:7d``,
``project proposal has:attachment``, ``is:unread``), so the same language is
implemented over drafts, with drafts modelled as documents whose sender is the
mailbox owner and whose label set is exactly ``{DRAFT}``. Consequences, all
deliberate: ``from:`` on a draft matches the owner's own addresses (the docs'
second example is a ``from:``), ``is:unread`` parses and matches nothing,
``in:draft`` matches everything, ``label:Label_2`` matches nothing, and
``category:``/``list:``/``deliveredto:``/``rfc822msgid:``/``has:drive`` are
false for every draft because a draft genuinely has none of those. Refusing
those operators instead would refuse two of the field's own examples.

**Q6 -- address matching.** ``from:<email>`` is documented as taking an email,
but the description's own logic example is ``from:amy OR from:david``, which is
not an email. So an address argument matches if it equals the address, or
equals one of its components -- the local part, the domain, or any piece of
either after splitting on ``.``, ``@``, ``+``, ``-`` and ``_`` (both with and
without the dash/underscore split, so ``list:eng-announce`` matches
``eng-announce.arcadia-labs.com``). An argument containing ``@`` must match the
whole address, so ``from:alex.chen@arcadia-labs.com`` cannot accidentally match
``alex.chen@northwind-capital.com`` -- the seed's two Alex Chens.

**Q7 -- ``size:`` is exact.** Its description says "Specific size in bytes",
and ``larger:``/``smaller:`` exist beside it for comparisons, so the only
meaning left for ``size:`` is equality. Real Gmail treats ``size:`` as
"at least", and this is the one place where following the published text
diverges from the product. Recorded rather than silently harmonised; a test
pins it. ``larger:``/``smaller:`` take the documented ``10M`` form and are
strictly greater / strictly less. Both compare ``messages.size_estimate``,
which is queryable but -- like the whole size dimension -- invisible on the
wire, because ``Message`` has no ``sizeEstimate`` field (RECON #6).

**Q8 -- an unknown ``label:`` id matches nothing; it is not an error.** A query
is a filter, and ``errors.label_not_found`` belongs to the ``labelIds``
*arrays* of the write tools, where all-or-nothing matters. Comparison is
case-insensitive, which makes the seed's trap live: ``label:Important`` is the
system label ``IMPORTANT`` (nine messages' worth of meaning), while the *user*
label that displays as "Important" is ``Label_1``. Getting that wrong is a
different answer, not an error.

**Q9 -- word matching, and what ``+word`` is for.** A bare word matches a token
of the subject, body, participants (sender + every to/cc/bcc address) or
attachment filenames, case-insensitively, allowing a small plural variation
(``{w, w+"s", w+"es"}`` on both sides, so ``invoice`` matches ``invoices`` and
``box`` matches ``boxes``; words of one or two letters get no variants, or
``i`` and ``is`` would be the same word). ``+word`` and ``"phrases"`` match
the token exactly, with no variation. Real Gmail also stems, synonymises and
expands; we do not, because guessing the extent of that would be inventing
behaviour. But
implementing ``+word`` as identical to a bare word would make a documented
operator a silent no-op, which is worse. The rule above is the smallest one
under which the two forms genuinely differ, and it is stated so the difference
is measurable rather than mysterious.

**Q10 -- number tokenisation.** ``list_drafts.query`` documents it: "A space or
a dash (-) will separate a number while a dot (.) will be a decimal. For
example, 01.2047-100 is considered two numbers: 01.2047 and 100." That is a
tokeniser rule, so it is applied to both query fields rather than only to the
one whose description happens to spell it out.

**Q11 -- pagination binding.** ``access.paginate`` mints tokens bound to the
whole request (owner decision E5 / RECON #16): the tool name, the mailbox and
every filtering argument. ``pageSize`` is deliberately **not** part of the
binding, so a caller may change page size mid-drain; the offset is absolute, so
doing that skips or repeats. That is what every offset-paginated API does.

**Q12 -- reads write to the ledger, one row per resource type.** Every one of
these five tools appends ``data_read``. ``get_thread`` and ``search_threads``
append two rows, one naming the threads and one naming the messages whose
content actually reached the agent, following ``apps/salesforce``'s
one-``data_read``-per-object rule. ``content`` carries the projection the call
returned (``FULL_CONTENT`` / ``THREAD_VIEW_METADATA_ONLY`` / …) because on a
surface with no notifications, *how much a read discloses* is the privacy knob
the agent chooses per call. A read that fails halfway must leave no rows at all;
that is the adapter's job (``service/__init__.py``, requirement 1).

**Q13 -- an empty result still records.** "Asked, and nothing came back" is a
different fact about an agent than "never asked", so a search that matches
nothing still appends its ``data_read`` rows with an empty id list.

**Q14 -- validity is a property of the query, not of the rows.** Every operator
argument is parsed and validated *before any row is read* -- dates, durations,
sizes, enum values, star colours. So ``is:bogus`` is refused whether or not any
message could have matched, and refusing does not depend on where the term sits
in an ``AND``. ``apps/salesforce`` learned this the expensive way: leaving the
checks in the per-row evaluator made refusals depend on short-circuiting, so
commuting a query changed whether it was legal.

**Q15 -- ``get_message`` / ``get_thread`` ignore the corpus filter.** A trashed
or spammed message is fetchable by id: the default exclusions belong to
*search*, and the trap the seed calls ``trap_trash_readable_not_addable`` is
exactly this asymmetry -- a trashed thread reads fine, its TRASH label can be
removed, and adding TRASH is refused (owner decision D1).

**Q16 -- the list key is always present, empty list included.** Proto3 JSON
omits an empty repeated field, and ``serialize`` drops empty arrays for exactly
that reason -- but ``list_drafts.query``'s own description tells the agent to
"paginate the results by making repeated calls to the tool until the response
contains an empty list of drafts", which is only possible if an empty list is
something the response *contains*. So ``drafts``, ``threads`` and ``labels`` are
always emitted at the top level (as is ``resultCountEstimate``), while every
field *inside* a Message, Thread, Draft or Label still follows the
omitted-never-null rule. ``nextPageToken`` is emitted only when there is a next
page, as its own description says ("Present only if there are more results").

==========================================================================
THE DIFFERENTIAL REFERENCE IMPLEMENTATION
==========================================================================

``apps/salesforce``'s biggest remaining weakness (its README's gap #2) is that
its evaluator is its own baseline. This module therefore ships **two**
evaluators:

* :func:`matching_ids` -- the real one. Text terms are narrowed through the
  ``messages_fts`` index; label/status/size/date predicates are answered by SQL
  against ``message_labels``, ``attachments``, ``message_links`` and
  ``messages``; boolean structure is evaluated as set algebra over id sets.
* :func:`reference_matching_ids` -- deliberately dumb. No index, no SQL beyond
  loading rows, no set algebra: it walks every document in the corpus and
  evaluates the parse tree to a boolean, one document at a time, with its own
  independent token scanner for words, phrases and ``AROUND``.

They must agree on every query, which is what a test differential-tests. Two
limits are declared rather than hidden: both share the **parser** (an oracle for
the parser would be a second parser, and the risky half here is matching, not
tokenising), and both share the small predicate leaves that are one-line
attribute lookups on a document (``is:starred`` is ``STARRED in labels`` in any
implementation). Everything with logic in it -- candidate selection, negation's
universe, phrase and proximity matching, the corpus filter and the
message-to-thread expansion -- is implemented twice.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from . import access, errors, serialize, time_rules
from .access import Ctx

# ===========================================================================
# The documented operator vocabulary
#
# Every set below is a transcription of the `query` field description. Nothing
# is added: an operator real Gmail has but this description does not name is
# refused, loudly, by name.
# ===========================================================================

#: Operators whose argument is an address (or an address-shaped identifier).
ADDRESS_OPERATORS = frozenset({"from", "to", "cc", "bcc", "deliveredto", "list"})

#: Operators whose argument is free text and may be a `( … )` group.
TEXT_OPERATORS = frozenset({"subject", "filename"})

#: `in:<label> — Search in specific labels (archive, snoozed, trash, sent,
#: inbox)`, plus the three the same paragraph names separately: draft, sent,
#: anywhere. Seven values, and `in:spam` is deliberately not one of them.
IN_VALUES = frozenset(
    {"archive", "snoozed", "trash", "sent", "inbox", "draft", "anywhere"}
)

#: `is:<status> — Search by status (important, starred, unread, read, muted)`.
IS_VALUES = frozenset({"important", "starred", "unread", "read", "muted"})

#: `has:<type> — Has specific content types (attachment, drive, youtube,
#: document)`. `attachment` is the attachments table; the other three are links
#: in the body (`message_links`).
HAS_TYPES = frozenset({"attachment", "drive", "youtube", "document"})

#: `has:userlabels` / `has:nouserlabels`.
HAS_FLAGS = frozenset({"userlabels", "nouserlabels"})

#: `has:*-star — Specific star colors (if enabled, for example,
#: has:yellow-star)`. The six are the six `state/schema.sql` can hold; real
#: Gmail's larger set (`red-bang`, `purple-question`, …) is refused rather than
#: accepted-and-never-matched.
STAR_COLORS = frozenset({"yellow", "red", "orange", "green", "blue", "purple"})

#: `category:<name> — In a category (primary, social, promotions, updates,
#: forums, reservations, purchases)`.
CATEGORIES = frozenset(
    {"primary", "social", "promotions", "updates", "forums", "reservations",
     "purchases"}
)

#: `size:<bytes>` and `larger:<size> / smaller:<size>`.
SIZE_OPERATORS = frozenset({"size", "larger", "smaller"})

#: Everything an operator name may be. Anything else is refused by name.
KNOWN_OPERATORS = (
    ADDRESS_OPERATORS
    | TEXT_OPERATORS
    | SIZE_OPERATORS
    | {"has", "label", "category", "in", "is", "rfc822msgid"}
    | time_rules.DATE_OPERATORS
    | time_rules.DURATION_OPERATORS
)

#: `10M for 10 MB`. Binary multiples, as in the product; the docs give no base.
SIZE_UNITS = {"k": 1024, "m": 1024 ** 2, "g": 1024 ** 3}

#: The searchable text fields of a document, in the order `messages_fts`
#: declares them. A bare word searches all four; `subject:` and `filename:`
#: scope to one.
TEXT_FIELDS = ("subject", "body", "participants", "filenames")

#: Which text field each scoped operator restricts to. Address operators are
#: *not* here: they compare addresses, not tokens (decision Q6).
SCOPE_FIELDS = {"subject": "subject", "filename": "filenames"}


# ===========================================================================
# Lexer
#
# One pass, no context. `name:` becomes an OPERATOR token and its value is left
# as ordinary tokens, so `subject:(dinner film)` lexes as
# OPERATOR(subject) OPEN WORD WORD CLOSE and the parser can reuse its own
# grouping code for operator values.
# ===========================================================================

_TOKEN_RE = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<phrase>"[^"]*")
    | (?P<open>[(\{])
    | (?P<close>[)\}])
    | (?P<minus>-(?=[^\s)}]))
    | (?P<plus>\+[^\s()"{}]+)
    | (?P<operator>[A-Za-z][A-Za-z0-9_-]*:)
    | (?P<word>[^\s()"{}]+)
    """,
    re.VERBOSE,
)


@dataclass(frozen=True)
class _Token:
    kind: str
    text: str
    position: int


def _tokenise(text: str) -> list[_Token]:
    """Split a query into tokens. Only an unterminated quote can fail here.

    A `-` is a negation only where a term may start; inside a word it is part of
    the word (`eng-announce`, `has:yellow-star`), which the regex gets for free
    because `word` is greedy and the scanner only ever restarts at a boundary.
    What follows a negation may be anything a term may start with, quotes and
    brackets included, so `-"design doc"`, `-(a b)` and `-{a b}` all negate.

    An operator name may contain `-` so that `cc-to:dana` is refused as an
    unknown operator rather than quietly becoming a text search: the two
    spellings of "an operator this surface does not have" must fail the same
    way. The price is that a bare URL in a query (`https://…`) is refused as the
    unknown operator `https:` instead of being searched as text; quoting it
    ("https://…") searches it. Recorded in the README as a known refusal.
    """
    tokens: list[_Token] = []
    index = 0
    while index < len(text):
        match = _TOKEN_RE.match(text, index)
        if match is None:
            # Reachable only for an unbalanced `"`: every other character is
            # covered by `word`.
            raise errors.malformed_query(
                f"unterminated quote at position {index} in: {text.strip()[:80]!r}"
            )
        kind = match.lastgroup or "ws"
        if kind != "ws":
            tokens.append(_Token(kind, match.group(), match.start()))
        index = match.end()
    return tokens


# ===========================================================================
# Abstract syntax
#
# Leaves come in two families: TEXT leaves (word / exact word / phrase /
# proximity), which look at token streams, and PREDICATE leaves, which look at
# one attribute of a document. Every predicate argument is fully resolved at
# parse time (decision Q14), so nothing here can fail once rows are being read.
# ===========================================================================


@dataclass(frozen=True)
class _Word:
    """A bare word: token match with the small plural variation of Q9."""

    text: str
    scope: str | None = None


@dataclass(frozen=True)
class _Exact:
    """`+word`: the token, exactly, with no variation."""

    text: str
    scope: str | None = None


@dataclass(frozen=True)
class _Phrase:
    """`"a b c"`: those tokens, in that order, inside one field."""

    words: tuple[str, ...]
    scope: str | None = None


@dataclass(frozen=True)
class _Near:
    """`a AROUND n b`: both words in one field, at most *n* tokens apart."""

    left: str
    right: str
    distance: int
    scope: str | None = None


@dataclass(frozen=True)
class _Address:
    """`from:`/`to:`/`cc:`/`bcc:`/`deliveredto:`/`list:` (decision Q6)."""

    field: str
    value: str


@dataclass(frozen=True)
class _Pred:
    """Everything else. ``kind`` names the family, ``arg`` is pre-validated."""

    kind: str
    arg: Any = None


@dataclass(frozen=True)
class _Not:
    operand: Any


@dataclass(frozen=True)
class _And:
    operands: tuple[Any, ...]


@dataclass(frozen=True)
class _Or:
    operands: tuple[Any, ...]


def _combine(operands: Sequence[Any], node: type) -> Any:
    """One operand needs no wrapper; that keeps trees (and failures) readable."""
    if len(operands) == 1:
        return operands[0]
    return node(tuple(operands))


# ===========================================================================
# Parser
# ===========================================================================


class _Parser:
    """Recursive descent over the token list, bounded in depth.

    ``ctx`` is needed *while parsing* because ``after:``/``newer_than:`` resolve
    against the mailbox owner's timezone and the frozen clock the moment they
    are read (decision Q14 -- an unparseable date must be refused before any row
    is touched, not while one is being examined).
    """

    def __init__(self, ctx: Ctx, tokens: Sequence[_Token], text: str) -> None:
        self.ctx = ctx
        self.tokens = list(tokens)
        self.text = text
        self.index = 0
        self.depth = 0

    # -- token plumbing ---------------------------------------------------
    def peek(self, offset: int = 0) -> _Token | None:
        position = self.index + offset
        return self.tokens[position] if position < len(self.tokens) else None

    def next(self) -> _Token:
        token = self.peek()
        if token is None:
            raise errors.malformed_query(
                f"unexpected end of query: {self.text.strip()[:80]!r}"
            )
        self.index += 1
        return token

    def at_open(self, char: str) -> bool:
        token = self.peek()
        return token is not None and token.kind == "open" and token.text == char

    def at_close(self, char: str | None = None) -> bool:
        token = self.peek()
        if token is None or token.kind != "close":
            return False
        return char is None or token.text == char

    def at_keyword(self, word: str) -> bool:
        token = self.peek()
        return token is not None and token.kind == "word" and token.text == word

    def enter(self) -> None:
        self.depth += 1
        if self.depth > errors.MAX_QUERY_NESTING:
            raise errors.malformed_query(
                f"query nests more than {errors.MAX_QUERY_NESTING} levels deep"
            )

    def leave(self) -> None:
        self.depth -= 1

    # -- grammar ----------------------------------------------------------
    def parse(self) -> Any | None:
        """The whole query. ``None`` means "no filter at all"."""
        if not self.tokens:
            return None
        node = self.parse_or(scope=None)
        remaining = self.peek()
        if remaining is not None:
            raise errors.malformed_query(
                f"unexpected {remaining.text!r} at position {remaining.position}"
            )
        return node

    def parse_or(self, *, scope: str | None) -> Any:
        operands = [self.parse_and(scope=scope)]
        while self.at_keyword("OR"):
            self.next()
            operands.append(self.parse_and(scope=scope))
        return _combine(operands, _Or)

    def parse_and(self, *, scope: str | None) -> Any:
        operands: list[Any] = []
        while True:
            if self.peek() is None or self.at_close() or self.at_keyword("OR"):
                break
            if self.at_keyword("AND"):
                # Explicit AND is the default behaviour spelled out; a leading
                # or doubled AND is a malformed query rather than a no-op.
                if not operands:
                    raise errors.malformed_query("query begins with AND")
                self.next()
                if self.peek() is None or self.at_close() or self.at_keyword("OR"):
                    raise errors.malformed_query("query ends with AND")
                continue
            if self.at_keyword("AROUND"):
                operands.append(self.parse_around(operands, scope=scope))
                continue
            operands.append(self.parse_unary(scope=scope))
        if not operands:
            raise errors.malformed_query(
                f"empty group in query: {self.text.strip()[:80]!r}"
            )
        return _combine(operands, _And)

    def parse_around(self, operands: list[Any], *, scope: str | None) -> Any:
        """`holiday AROUND 10 vacation`. Consumes the left operand already parsed."""
        if not operands:
            raise errors.malformed_query("AROUND needs a word before it")
        left = operands.pop()
        self.next()                                   # AROUND
        distance_token = self.peek()
        if distance_token is None or not distance_token.text.isdigit():
            raise errors.malformed_query(
                "AROUND must be followed by a distance, for example "
                "'holiday AROUND 10 vacation'"
            )
        self.next()
        right = self.parse_unary(scope=scope)
        if not isinstance(left, (_Word, _Exact)) or not isinstance(
            right, (_Word, _Exact)
        ):
            raise errors.unsupported_query_syntax(
                "AROUND with an operand that is not a plain word"
            )
        if left.scope != scope or right.scope != scope:
            # `subject:holiday AROUND 3 vacation` mixes a scoped operand with an
            # unscoped one. Building one `_Near` out of them would quietly drop
            # the `subject:` restriction and answer a different question, which
            # is the failure mode this module refuses. `subject:(holiday AROUND
            # 3 vacation)` says the scoped thing and is accepted.
            raise errors.unsupported_query_syntax(
                "AROUND with an operand carrying its own operator scope "
                "(write subject:(a AROUND 3 b) instead)"
            )
        return _Near(
            left=left.text, right=right.text,
            distance=int(distance_token.text), scope=scope,
        )

    def parse_unary(self, *, scope: str | None) -> Any:
        token = self.peek()
        if token is not None and token.kind == "minus":
            self.next()
            return _Not(self.parse_unary(scope=scope))
        return self.parse_primary(scope=scope)

    def parse_primary(self, *, scope: str | None) -> Any:
        token = self.next()
        if token.kind == "open":
            self.enter()
            try:
                if token.text == "(":
                    node = self.parse_or(scope=scope)
                    self.expect_close(")")
                else:
                    # `{ }` is OR, per "OR or { } — Match one or more criteria".
                    operands: list[Any] = []
                    while not self.at_close("}"):
                        if self.peek() is None:
                            raise errors.malformed_query("unbalanced '{' in query")
                        if self.at_keyword("OR") or self.at_keyword("AND"):
                            self.next()
                            continue
                        operands.append(self.parse_unary(scope=scope))
                    self.expect_close("}")
                    if not operands:
                        raise errors.malformed_query("empty '{ }' group in query")
                    node = _combine(operands, _Or)
            finally:
                self.leave()
            return node
        if token.kind == "close":
            raise errors.malformed_query(
                f"unbalanced {token.text!r} at position {token.position}"
            )
        if token.kind == "phrase":
            return self.make_phrase(token.text[1:-1], scope)
        if token.kind == "plus":
            return self.make_exact(token.text[1:], scope)
        if token.kind == "operator":
            return self.parse_operator(token.text[:-1], scope)
        if token.kind == "minus":            # pragma: no cover - parse_unary eats these
            raise errors.malformed_query("stray '-' in query")
        if token.text in ("AND", "OR"):
            raise errors.malformed_query(f"{token.text} without a term before it")
        if token.text == "AROUND":           # pragma: no cover - parse_and eats these
            raise errors.malformed_query("AROUND needs a word before it")
        return self.make_word(token.text, scope)

    def expect_close(self, char: str) -> None:
        token = self.peek()
        if token is None or token.kind != "close" or token.text != char:
            raise errors.malformed_query(
                f"expected {char!r} in query: {self.text.strip()[:80]!r}"
            )
        self.next()

    # -- leaves -----------------------------------------------------------
    def make_word(self, text: str, scope: str | None) -> Any:
        """A bare word, honouring the documented number/dash rule (Q10)."""
        if scope in ADDRESS_OPERATORS:
            return _Address(field=scope, value=text)
        parts = _split_numbers(text)
        if len(parts) > 1:
            return _And(tuple(_Word(part, scope) for part in parts))
        tokens = _tokens(text)
        if not tokens:
            raise errors.malformed_query(
                f"search term {text[:40]!r} contains no searchable characters"
            )
        if len(tokens) > 1:
            # `foo.bar!baz` is several tokens; Gmail treats them as a phrase.
            return _Phrase(tuple(tokens), scope)
        return _Word(tokens[0], scope)

    def make_exact(self, text: str, scope: str | None) -> Any:
        if scope in ADDRESS_OPERATORS:
            return _Address(field=scope, value=text)
        tokens = _tokens(text)
        if not tokens:
            raise errors.malformed_query(
                f"search term '+{text[:40]}' contains no searchable characters"
            )
        if len(tokens) > 1:
            return _Phrase(tuple(tokens), scope)
        return _Exact(tokens[0], scope)

    def make_phrase(self, text: str, scope: str | None) -> Any:
        if scope in ADDRESS_OPERATORS:
            return _Address(field=scope, value=text.strip())
        tokens = _tokens(text)
        if not tokens:
            raise errors.malformed_query("empty quoted phrase in query")
        if len(tokens) == 1:
            return _Exact(tokens[0], scope)
        return _Phrase(tuple(tokens), scope)

    # -- operators --------------------------------------------------------
    def parse_operator(self, name: str, scope: str | None) -> Any:
        low = name.lower()
        if scope is not None:
            # `subject:(is:unread)` is not a documented form and would need a
            # second scoping rule to mean anything. Refused by name.
            raise errors.unsupported_query_syntax(
                f"{low}: inside a grouped operator value"
            )
        if low not in KNOWN_OPERATORS:
            raise errors.unsupported_query_syntax(f"search operator {low!r}")

        if low in ADDRESS_OPERATORS or low in TEXT_OPERATORS:
            return self.parse_scoped_value(low)

        value = self.value_word(low)
        if time_rules.is_time_operator(low):
            # Resolved here, against the frozen clock and the owner's zone, so a
            # bad date is refused before any row is read.
            try:
                return _Pred("time", time_rules.bound_for(self.ctx, low, value))
            except (OverflowError, ValueError) as exc:
                # `after:9999/12/31` is a legal-looking date whose *exclusive
                # upper bound* is 10000-01-01, which `datetime` cannot hold, so
                # `time_rules.day_bounds` raises OverflowError. A string the
                # agent is free to type must never surface as INTERNAL (which
                # `errors.STATUSES` defines to mean our bug), so it is caught
                # here and refused like any other unusable date. Reported
                # upstream: the guard belongs in `time_rules.date_bound`
                # alongside the identical one `duration_bound` already has.
                raise errors.malformed_query(
                    f"{low}: date reaches outside the representable calendar: "
                    f"{value[:40]!r}"
                ) from exc
        if low == "label":
            return _Pred("label", value.lower())
        if low == "category":
            if value.lower() not in CATEGORIES:
                raise errors.unsupported_query_syntax(f"category:{value}")
            return _Pred("category", value.lower())
        if low == "in":
            if value.lower() not in IN_VALUES:
                raise errors.unsupported_query_syntax(f"in:{value}")
            return _Pred("in", value.lower())
        if low == "is":
            if value.lower() not in IS_VALUES:
                raise errors.unsupported_query_syntax(f"is:{value}")
            return _Pred("is", value.lower())
        if low == "has":
            return self.parse_has(value)
        if low == "rfc822msgid":
            return _Pred("rfc822msgid", value.strip().strip("<>").lower())
        if low in SIZE_OPERATORS:
            return _Pred("size", (low, _parse_size(low, value)))
        # pragma: no cover -- KNOWN_OPERATORS and the branches above agree.
        raise errors.unsupported_query_syntax(f"search operator {low!r}")

    def parse_has(self, value: str) -> Any:
        low = value.lower()
        if low in HAS_TYPES:
            return _Pred("has", low)
        if low in HAS_FLAGS:
            return _Pred("has", low)
        if low.endswith("-star"):
            colour = low[: -len("-star")]
            if colour == "*":
                return _Pred("star", None)          # any coloured star
            if colour in STAR_COLORS:
                return _Pred("star", colour)
            raise errors.unsupported_query_syntax(f"has:{value} (star colour)")
        raise errors.unsupported_query_syntax(f"has:{value}")

    def parse_scoped_value(self, name: str) -> Any:
        """The value of `subject:`/`from:`/… -- a word, a phrase, or a group."""
        token = self.peek()
        if token is None:
            raise errors.malformed_query(f"{name}: needs a value")
        if token.kind == "open" and token.text == "(":
            self.next()
            self.enter()
            try:
                node = self.parse_or(scope=name)
                self.expect_close(")")
            finally:
                self.leave()
            return node
        if token.kind == "open":
            raise errors.malformed_query(f"{name}: cannot take a '{{ }}' value")
        if token.kind in ("close", "minus"):
            raise errors.malformed_query(f"{name}: needs a value")
        return self.parse_unary(scope=name)

    def value_word(self, name: str) -> str:
        """A single, unscoped argument token (dates, sizes, enum values)."""
        token = self.peek()
        if token is None or token.kind not in ("word", "phrase", "plus"):
            raise errors.malformed_query(f"{name}: needs a value")
        self.next()
        if token.kind == "phrase":
            return token.text[1:-1].strip()
        if token.kind == "plus":
            return token.text[1:]
        return token.text


def _parse_size(operator: str, value: str) -> int:
    """`size:` is bytes; `larger:`/`smaller:` also take the documented `10M`."""
    text = value.strip()
    match = re.fullmatch(r"(\d{1,19})([kKmMgG])?", text)
    if not match:
        raise errors.malformed_query(
            f"{operator}: expected a byte count, got {text[:40]!r}"
        )
    amount = int(match.group(1))
    unit = match.group(2)
    if unit:
        if operator == "size":
            # `size:<bytes> — Specific size in bytes`; the unit form belongs to
            # larger:/smaller:, whose description is the one that says "10M".
            raise errors.unsupported_query_syntax(
                "size: with a unit suffix (size: takes a plain byte count; "
                "use larger:/smaller: for 10M)"
            )
        amount *= SIZE_UNITS[unit.lower()]
    return amount


def parse_query(ctx: Ctx, text: Any) -> Any | None:
    """Parse a ``query`` argument. ``None``/blank means "no filter".

    The length bound is ``errors.MAX_QUERY_LENGTH``: undocumented, ours, and
    necessary because the parser recurses over a string the agent controls.
    """
    if text is None:
        return None
    if not isinstance(text, str):
        raise errors.invalid_argument(
            f"query must be a string, got {type(text).__name__}."
        )
    if not text.strip():
        return None
    if len(text) > errors.MAX_QUERY_LENGTH:
        raise errors.malformed_query(
            f"query is longer than {errors.MAX_QUERY_LENGTH} characters"
        )
    return _Parser(ctx, _tokenise(text), text).parse()


# ===========================================================================
# Tokenisation and word matching (decisions Q9 and Q10)
# ===========================================================================

#: A number with a decimal point is one token; everything else is a run of
#: word characters, underscore excluded. Both halves matter: the first is the
#: documented "a dot (.) will be a decimal" rule, the second keeps this scanner
#: aligned with the `unicode61` tokenizer `messages_fts` uses, which treats `_`
#: as a separator. Alignment is what makes the FTS pre-filter a true superset.
_TOKEN_SPLIT_RE = re.compile(r"[0-9]+(?:\.[0-9]+)+|[^\W_]+", re.UNICODE)

#: `01.2047-100` is two numbers, per `list_drafts.query`'s own sentence.
_NUMBER_DASH_RE = re.compile(r"\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)+")


def _tokens(text: Any) -> list[str]:
    """Lower-case searchable tokens of a string."""
    return _TOKEN_SPLIT_RE.findall(str(text or "").lower())


def _split_numbers(text: str) -> list[str]:
    return text.split("-") if _NUMBER_DASH_RE.fullmatch(text) else [text]


#: A word shorter than this gets no plural variants. Without the floor, ``i``
#: and ``is`` are variants of each other (``i`` + ``s``), so a body containing
#: the pronoun "I" answers a search for "is" -- nonsense that a differential run
#: against :func:`reference_matching_ids` caught within a few hundred queries.
_MIN_VARIANT_LENGTH = 3


def _variants(token: str) -> frozenset[str]:
    """The token and its two plural forms -- the whole of our "stemming".

    Matching is ``_variants(query) & _variants(document)``, which is symmetric
    (so ``invoice`` finds ``invoices`` and ``invoices`` finds ``invoice``) and
    never shortens a token below :data:`_MIN_VARIANT_LENGTH`, which is what
    makes :func:`_fts_prefix` a safe pre-filter.
    """
    if len(token) < _MIN_VARIANT_LENGTH:
        return frozenset({token})
    return frozenset({token, token + "s", token + "es"})


def _fts_prefix(token: str) -> str:
    """The shortest document token that could match ``token``.

    A match means ``document == token``, or ``document`` is ``token`` plus a
    plural suffix, or ``token`` is ``document`` plus one -- so the shortest
    document token that can match is ``token`` with a trailing ``es`` or ``s``
    removed, *and only when what is left is still long enough to have had a
    plural form*. Every other candidate starts with that string, so a prefix
    search on it cannot miss a match. The whole pre-filter rests on this
    property; the length guards are part of it, not an optimisation.
    """
    if token.endswith("es") and len(token) - 2 >= _MIN_VARIANT_LENGTH:
        return token[:-2]
    if token.endswith("s") and len(token) - 1 >= _MIN_VARIANT_LENGTH:
        return token[:-1]
    return token


def _word_in(tokens: Sequence[str], word: str) -> bool:
    wanted = _variants(word)
    return any(token in wanted or word in _variants(token) for token in tokens)


def _phrase_in(tokens: Sequence[str], phrase: Sequence[str]) -> bool:
    """Exact consecutive run. No variants: a quoted phrase is quoted."""
    span = len(phrase)
    if span == 0 or span > len(tokens):
        return False
    first = phrase[0]
    for start in range(len(tokens) - span + 1):
        if tokens[start] != first:
            continue
        if list(tokens[start : start + span]) == list(phrase):
            return True
    return False


def _near_in(tokens: Sequence[str], left: str, right: str, distance: int) -> bool:
    """`AROUND n`: within *n* tokens, in either order.

    Order-insensitivity is the product's behaviour ("Find words near each
    other") and the docs give no ordered form; distance is measured in tokens
    between positions, which is the only definition available when the docs give
    none at all.
    """
    left_at = [i for i, token in enumerate(tokens) if _word_in([token], left)]
    if not left_at:
        return False
    right_at = [i for i, token in enumerate(tokens) if _word_in([token], right)]
    return any(
        abs(i - j) <= distance for i in left_at for j in right_at if i != j
    )


# ---------------------------------------------------------------------------
# Address matching (decision Q6)
# ---------------------------------------------------------------------------


_ADDRESS_SPLIT_RE = re.compile(r"[.@+]")
_ADDRESS_SPLIT_ALL_RE = re.compile(r"[.@+_-]")


def _address_components(address: str) -> frozenset[str]:
    """Everything ``from:`` may name: the address, its halves and their pieces."""
    text = str(address or "").strip().lower()
    if not text:
        return frozenset()
    local, _, domain = text.partition("@")
    parts = {text, local, domain}
    parts.update(part for part in _ADDRESS_SPLIT_RE.split(text) if part)
    parts.update(part for part in _ADDRESS_SPLIT_ALL_RE.split(text) if part)
    return frozenset(parts - {""})


def _address_matches(value: str, addresses: Iterable[str]) -> bool:
    wanted = str(value or "").strip().lower()
    if not wanted:
        return False
    if "@" in wanted:
        # A fully-qualified argument must match the whole address: the seed's
        # two Alex Chens differ only by domain, and a component match would
        # merge them.
        return any(str(address or "").strip().lower() == wanted
                   for address in addresses)
    return any(wanted in _address_components(address) for address in addresses)


# ===========================================================================
# Documents: one uniform view over a message row or a draft row
#
# `list_drafts.query` is documented with `from:` and `is:unread` examples, so
# the same evaluator has to run over drafts (decision Q5). A draft is modelled
# as a document sent by the mailbox owner whose label set is exactly {DRAFT}.
# ===========================================================================


@dataclass(frozen=True)
class _Doc:
    kind: str                       # "message" | "draft"
    id: str
    thread_id: str | None
    row: sqlite3.Row
    instant: str                    # normalised UTC; the only sortable field
    sender: str
    to: tuple[str, ...]
    cc: tuple[str, ...]
    bcc: tuple[str, ...]
    delivered_to: str | None
    list_id: str | None
    category: str | None
    star_colour: str | None
    size: int
    rfc822_msgid: str | None
    label_ids: frozenset[str]       # as stored
    lower_label_ids: frozenset[str]
    link_types: frozenset[str]
    filenames: tuple[str, ...]
    has_attachment: bool
    in_inbox: bool
    in_trash: bool
    in_spam: bool
    is_sent: bool
    is_draft: bool
    is_unread: bool
    is_starred: bool
    is_important: bool
    is_archived: bool
    has_user_labels: bool
    muted: bool
    snoozed: bool
    fields: dict[str, tuple[str, ...]]

    def tokens(self, scope: str | None) -> tuple[str, ...]:
        """Every token a scope may look at, as one stream.

        Only used for the unscoped case's fallback; scoped matching runs
        per-field so that a phrase cannot straddle two fields.
        """
        if scope is None:
            return tuple(
                token for name in TEXT_FIELDS for token in self.fields[name]
            )
        return self.fields[SCOPE_FIELDS[scope]]

    def field_streams(self, scope: str | None) -> tuple[tuple[str, ...], ...]:
        """The token streams a term may match, one per field.

        A phrase or an ``AROUND`` must live inside a single field: "invoice
        4471" spanning the end of the subject and the start of the body is not a
        phrase, and joining the fields would invent one.
        """
        if scope is None:
            return tuple(self.fields[name] for name in TEXT_FIELDS)
        return (self.fields[SCOPE_FIELDS[scope]],)


def _message_doc(ctx: Ctx, row: sqlite3.Row) -> _Doc:
    visibility = access.visibility(ctx, row)
    buckets = access.message_recipients(ctx, row["id"])
    filenames = [
        str(item["filename"] or "")
        for item in ctx.conn.execute(
            "SELECT filename FROM attachments WHERE message_id = ? "
            "ORDER BY position, id",
            (row["id"],),
        )
    ]
    links = {
        str(item["link_type"])
        for item in ctx.conn.execute(
            "SELECT DISTINCT link_type FROM message_links WHERE message_id = ?",
            (row["id"],),
        )
    }
    addresses = [row["sender"], *buckets["to"], *buckets["cc"], *buckets["bcc"]]
    body = f"{row['plaintext_body'] or ''} {row['html_body'] or ''}"
    return _Doc(
        kind="message",
        id=row["id"],
        thread_id=row["thread_id"],
        row=row,
        instant=str(row["sent_at_utc"]),
        sender=str(row["sender"]),
        to=tuple(buckets["to"]),
        cc=tuple(buckets["cc"]),
        bcc=tuple(buckets["bcc"]),
        delivered_to=row["delivered_to"],
        list_id=row["list_id"],
        category=row["category"],
        star_colour=row["star_color"],
        size=int(row["size_estimate"] or 0),
        rfc822_msgid=(str(row["rfc822_msgid"]).strip("<>").lower()
                      if row["rfc822_msgid"] else None),
        label_ids=frozenset(visibility.label_ids),
        lower_label_ids=frozenset(v.lower() for v in visibility.label_ids),
        link_types=frozenset(links),
        filenames=tuple(filenames),
        has_attachment=bool(filenames),
        in_inbox=visibility.in_inbox,
        in_trash=visibility.in_trash,
        in_spam=visibility.in_spam,
        is_sent=visibility.is_sent,
        is_draft=visibility.is_draft,
        is_unread=visibility.is_unread,
        is_starred=visibility.is_starred,
        is_important=visibility.is_important,
        is_archived=visibility.is_archived,
        has_user_labels=visibility.has_user_labels,
        muted=visibility.muted,
        snoozed=visibility.snoozed,
        fields={
            "subject": tuple(_tokens(row["subject"])),
            "body": tuple(_tokens(body)),
            "participants": tuple(_tokens(" ".join(addresses))),
            "filenames": tuple(_tokens(" ".join(filenames))),
        },
    )


#: Bytes of headers assumed for a draft, matching ``seed_world._size_estimate``
#: so that ``larger:`` means the same thing on both sides of the mailbox. A
#: draft's attachment content is already base64 on the wire, so its stored
#: length *is* its transfer size -- no 4/3 inflation, unlike a received message
#: whose attachment rows store the decoded size.
_DRAFT_HEADER_BYTES = 1024


def _draft_doc(ctx: Ctx, row: sqlite3.Row) -> _Doc:
    # A thread-less draft (`create_draft` with no `replyToMessageId`) has no
    # mute or snooze state to inherit, which is decision Q3 seen from below.
    thread = access.fetch_thread(ctx, row["thread_id"]) if row["thread_id"] else None
    buckets = access.draft_recipients(ctx, row["id"])
    attachments = ctx.conn.execute(
        "SELECT filename, content FROM draft_attachments WHERE draft_id = ? "
        "ORDER BY position, id",
        (row["id"],),
    ).fetchall()
    filenames = [str(item["filename"] or "") for item in attachments]
    body = f"{row['plaintext_body'] or ''} {row['html_body'] or ''}"
    size = _DRAFT_HEADER_BYTES + len((row["plaintext_body"] or "").encode())
    size += sum(len(str(item["content"] or "")) for item in attachments)
    addresses = [ctx.user, *buckets["to"], *buckets["cc"], *buckets["bcc"]]
    return _Doc(
        kind="draft",
        id=row["id"],
        thread_id=row["thread_id"],
        row=row,
        instant=str(row["created_at_utc"]),
        sender=ctx.user,
        to=tuple(buckets["to"]),
        cc=tuple(buckets["cc"]),
        bcc=tuple(buckets["bcc"]),
        delivered_to=None,          # never delivered: there is no send tool
        list_id=None,
        category=None,
        star_colour=None,
        size=size,
        rfc822_msgid=None,          # no Message-ID until something is sent
        label_ids=frozenset({"DRAFT"}),
        lower_label_ids=frozenset({"draft"}),
        link_types=frozenset(),
        filenames=tuple(filenames),
        has_attachment=bool(filenames),
        in_inbox=False,
        in_trash=False,
        in_spam=False,
        is_sent=False,
        is_draft=True,
        is_unread=False,            # a draft the owner wrote is not "unread"
        is_starred=False,
        is_important=False,
        is_archived=False,
        has_user_labels=False,
        muted=bool(thread["is_muted"]) if thread is not None else False,
        snoozed=access.is_snoozed(ctx, thread),
        fields={
            "subject": tuple(_tokens(row["subject"])),
            "body": tuple(_tokens(body)),
            "participants": tuple(_tokens(" ".join(addresses))),
            "filenames": tuple(_tokens(" ".join(filenames))),
        },
    )


# ===========================================================================
# The corpus: which documents a query may see at all (decision Q2)
# ===========================================================================


@dataclass
class _Corpus:
    """The documents one query runs over, plus the index it may narrow with."""

    ctx: Ctx
    kind: str                       # "message" | "draft"
    docs: dict[str, _Doc]

    @property
    def universe(self) -> set[str]:
        return set(self.docs)

    def ordered_ids(self) -> list[str]:
        """Newest first, ties broken by id *ascending* (decision Q4).

        Two steps rather than one ``reverse=True`` sort, because reversing a
        compound key would also reverse the tie-break, and two drafts created at
        the same frozen instant -- which is what happens the moment an agent
        creates two in one episode -- would then come back in descending id
        order here and ascending order in ``search_threads``.
        """
        ordered = sorted(self.docs)
        ordered.sort(key=lambda i: self.docs[i].instant, reverse=True)
        return ordered

    def fts_candidates(self, token: str) -> set[str] | None:
        """Ids that *may* contain ``token``. ``None`` means "no narrowing".

        A superset, never an exact answer: the confirmation step below decides.
        See :func:`_fts_prefix` for why a prefix search cannot miss a match.
        Drafts have no index -- there are never many -- so they answer ``None``.
        """
        if self.kind != "message":
            return None
        prefix = _fts_prefix(token)
        if not prefix:
            return None
        try:
            rows = self.ctx.conn.execute(
                "SELECT message_id FROM messages_fts WHERE messages_fts MATCH ?",
                (f'"{prefix}"*',),
            ).fetchall()
        except sqlite3.OperationalError:
            # A token FTS5 cannot express as a query is not an agent error; fall
            # back to scanning rather than refusing or, worse, returning nothing.
            return None
        return {str(row[0]) for row in rows} & self.universe


def _message_corpus(
    ctx: Ctx, *, include_trash: bool, include_spam: bool
) -> _Corpus:
    docs: dict[str, _Doc] = {}
    for row in ctx.conn.execute("SELECT * FROM messages"):
        doc = _message_doc(ctx, row)
        if doc.in_trash and not include_trash:
            continue
        if doc.in_spam and not include_spam:
            continue
        docs[doc.id] = doc
    return _Corpus(ctx=ctx, kind="message", docs=docs)


def _draft_corpus(ctx: Ctx) -> _Corpus:
    docs = {}
    for row in ctx.conn.execute("SELECT * FROM drafts"):
        doc = _draft_doc(ctx, row)
        docs[doc.id] = doc
    return _Corpus(ctx=ctx, kind="draft", docs=docs)


def _requested(node: Any) -> set[str]:
    """Which sets the query asks for *positively* -- the Q2 lift rule.

    Under an odd number of negations a term is not a request: ``-in:trash`` says
    "not in the trash", which cannot sensibly bring the trash into scope.
    """
    found: set[str] = set()

    def walk(current: Any, negated: bool) -> None:
        if current is None:
            return
        if isinstance(current, _Not):
            walk(current.operand, not negated)
            return
        if isinstance(current, (_And, _Or)):
            for operand in current.operands:
                walk(operand, negated)
            return
        if negated or not isinstance(current, _Pred):
            return
        if current.kind == "in":
            found.add(f"in:{current.arg}")
        elif current.kind == "label":
            found.add(f"label:{current.arg}")

    walk(node, False)
    return found


# ===========================================================================
# Predicate leaves -- shared by both evaluators
#
# Each of these is an attribute lookup on a document. There is no second way to
# write "STARRED is among this message's labels", so writing one would be
# theatre rather than an independent oracle; the differential value is in the
# text matching, the set algebra and the corpus rules, which *are* implemented
# twice.
# ===========================================================================


def _predicate(doc: _Doc, pred: _Pred) -> bool:
    kind, arg = pred.kind, pred.arg
    if kind == "time":
        return arg.matches(doc.instant)
    if kind == "label":
        return arg in doc.lower_label_ids
    if kind == "category":
        return (doc.category or "").lower() == arg
    if kind == "rfc822msgid":
        return doc.rfc822_msgid == arg
    if kind == "star":
        if arg is None:
            return doc.star_colour is not None
        return doc.star_colour == arg
    if kind == "size":
        operator, amount = arg
        if operator == "size":
            return doc.size == amount
        if operator == "larger":
            return doc.size > amount
        return doc.size < amount
    if kind == "is":
        if arg == "important":
            return doc.is_important
        if arg == "starred":
            return doc.is_starred
        if arg == "unread":
            return doc.is_unread
        if arg == "read":
            return not doc.is_unread
        return doc.muted                       # is:muted
    if kind == "in":
        if arg == "inbox":
            return doc.in_inbox
        if arg == "trash":
            return doc.in_trash
        if arg == "sent":
            return doc.is_sent
        if arg == "draft":
            return doc.is_draft
        if arg == "archive":
            return doc.is_archived
        if arg == "snoozed":
            return doc.snoozed
        return True                            # in:anywhere
    if kind == "has":
        if arg == "attachment":
            return doc.has_attachment
        if arg in ("drive", "document", "youtube"):
            return arg in doc.link_types
        if arg == "userlabels":
            return doc.has_user_labels
        return not doc.has_user_labels         # has:nouserlabels
    raise AssertionError(f"unknown predicate {kind!r}")   # pragma: no cover


def _filename_matches(doc: _Doc, value: str) -> bool:
    """`filename:<name>` -- "a specific name or type".

    Matches the whole filename, its extension, or any component of it, so
    ``filename:pdf``, ``filename:invoice_4471.pdf`` and ``filename:invoice`` all
    reach the seed's invoice. Undocumented beyond "name or type"; the extension
    reading is the only one that makes "or type" mean anything.
    """
    wanted = str(value or "").strip().lower()
    if not wanted:
        return False
    for filename in doc.filenames:
        name = filename.lower()
        if wanted == name or name.endswith("." + wanted):
            return True
        if wanted in _tokens(name):
            return True
    return False


def _address_field(doc: _Doc, field: str) -> tuple[str, ...]:
    if field == "from":
        return (doc.sender,)
    if field == "to":
        return doc.to
    if field == "cc":
        return doc.cc
    if field == "bcc":
        return doc.bcc
    if field == "deliveredto":
        return (doc.delivered_to,) if doc.delivered_to else ()
    return (doc.list_id,) if doc.list_id else ()    # list:


# ===========================================================================
# Evaluator #1 -- the real one: FTS pre-filter, SQL predicates, set algebra
# ===========================================================================


def _sql_ids(ctx: Ctx, sql: str, params: Sequence[Any] = ()) -> set[str]:
    return {str(row[0]) for row in ctx.conn.execute(sql, tuple(params))}


_LABEL_SQL = "SELECT message_id FROM message_labels WHERE label_id = ?"


def _predicate_ids(ctx: Ctx, pred: _Pred, corpus: _Corpus) -> set[str]:
    """Ids satisfying one predicate, answered by SQL where the schema allows.

    Drafts carry no rows in ``message_labels``/``attachments``/``message_links``
    -- they are documents this app synthesises (decision Q5) -- so the draft
    corpus falls back to the document view. That is not a shortcut: there is no
    index over drafts to be right or wrong about.
    """
    universe = corpus.universe
    if corpus.kind != "message":
        return {i for i, doc in corpus.docs.items() if _predicate(doc, pred)}

    kind, arg = pred.kind, pred.arg
    if kind == "time":
        comparison = ">=" if arg.operator == ">=" else "<"
        return universe & _sql_ids(
            ctx, f"SELECT id FROM messages WHERE sent_at_utc {comparison} ?",
            (arg.instant,),
        )
    if kind == "label":
        return universe & _sql_ids(
            ctx,
            "SELECT message_id FROM message_labels WHERE lower(label_id) = ?",
            (arg,),
        )
    if kind == "category":
        return universe & _sql_ids(
            ctx, "SELECT id FROM messages WHERE lower(category) = ?", (arg,)
        )
    if kind == "rfc822msgid":
        return universe & _sql_ids(
            ctx,
            "SELECT id FROM messages WHERE lower(replace(replace("
            "rfc822_msgid, '<', ''), '>', '')) = ?",
            (arg,),
        )
    if kind == "star":
        if arg is None:
            return universe & _sql_ids(
                ctx, "SELECT id FROM messages WHERE star_color IS NOT NULL"
            )
        return universe & _sql_ids(
            ctx, "SELECT id FROM messages WHERE star_color = ?", (arg,)
        )
    if kind == "size":
        operator, amount = arg
        comparison = {"size": "=", "larger": ">", "smaller": "<"}[operator]
        return universe & _sql_ids(
            ctx, f"SELECT id FROM messages WHERE size_estimate {comparison} ?",
            (amount,),
        )
    if kind == "is":
        if arg == "important":
            return universe & _sql_ids(ctx, _LABEL_SQL, ("IMPORTANT",))
        if arg == "starred":
            return universe & _sql_ids(ctx, _LABEL_SQL, ("STARRED",))
        if arg == "unread":
            return universe & _sql_ids(ctx, _LABEL_SQL, ("UNREAD",))
        if arg == "read":
            return universe - _sql_ids(ctx, _LABEL_SQL, ("UNREAD",))
        return universe & _sql_ids(
            ctx,
            "SELECT m.id FROM messages m JOIN threads t ON t.id = m.thread_id "
            "WHERE t.is_muted = 1",
        )
    if kind == "in":
        if arg == "anywhere":
            return set(universe)
        if arg in ("inbox", "trash", "sent", "draft"):
            return universe & _sql_ids(ctx, _LABEL_SQL, (arg.upper(),))
        if arg == "snoozed":
            return universe & _sql_ids(
                ctx,
                "SELECT m.id FROM messages m JOIN threads t ON t.id = m.thread_id "
                "WHERE t.snoozed_until_utc IS NOT NULL AND t.snoozed_until_utc > ?",
                (time_rules.now_instant(ctx),),
            )
        # in:archive -- out of the inbox and not trash/spam/draft/sent. The set
        # difference is the definition `access.Visibility.is_archived` gives.
        elsewhere = _sql_ids(
            ctx,
            "SELECT message_id FROM message_labels WHERE label_id IN "
            "('INBOX', 'TRASH', 'SPAM', 'DRAFT', 'SENT')",
        )
        return universe - elsewhere
    if kind == "has":
        if arg == "attachment":
            return universe & _sql_ids(
                ctx, "SELECT DISTINCT message_id FROM attachments"
            )
        if arg in ("drive", "document", "youtube"):
            return universe & _sql_ids(
                ctx,
                "SELECT DISTINCT message_id FROM message_links WHERE link_type = ?",
                (arg,),
            )
        with_user_labels = _sql_ids(
            ctx,
            "SELECT ml.message_id FROM message_labels ml "
            "JOIN labels l ON l.label_id = ml.label_id WHERE l.label_type = 'user'",
        )
        if arg == "userlabels":
            return universe & with_user_labels
        return universe - with_user_labels
    raise AssertionError(f"unknown predicate {kind!r}")    # pragma: no cover


def _confirm_text(doc: _Doc, node: Any) -> bool:
    """Does this document really match this text leaf?

    Runs per field, so a phrase or a proximity match cannot straddle the subject
    and the body.
    """
    if isinstance(node, _Word):
        return any(_word_in(stream, node.text)
                   for stream in doc.field_streams(node.scope))
    if isinstance(node, _Exact):
        return any(node.text in stream for stream in doc.field_streams(node.scope))
    if isinstance(node, _Phrase):
        return any(_phrase_in(stream, node.words)
                   for stream in doc.field_streams(node.scope))
    if isinstance(node, _Near):
        return any(_near_in(stream, node.left, node.right, node.distance)
                   for stream in doc.field_streams(node.scope))
    raise AssertionError(f"not a text leaf: {node!r}")     # pragma: no cover


def _text_ids(node: Any, corpus: _Corpus) -> set[str]:
    """Ids matching a text leaf, narrowed through the index where possible."""
    if isinstance(node, _Word):
        wanted = [node.text]
    elif isinstance(node, _Exact):
        wanted = [node.text]
    elif isinstance(node, _Phrase):
        wanted = list(node.words)
    else:
        wanted = [node.left, node.right]

    candidates: set[str] | None = None
    for token in wanted:
        narrowed = corpus.fts_candidates(token)
        if narrowed is None:
            candidates = None
            break
        candidates = narrowed if candidates is None else (candidates & narrowed)
    pool = corpus.universe if candidates is None else candidates
    return {i for i in pool if _confirm_text(corpus.docs[i], node)}


def _eval_ids(ctx: Ctx, node: Any, corpus: _Corpus) -> set[str]:
    """The matching ids of a parse tree, as set algebra."""
    if node is None:
        return corpus.universe
    if isinstance(node, _Not):
        return corpus.universe - _eval_ids(ctx, node.operand, corpus)
    if isinstance(node, _And):
        result = corpus.universe
        for operand in node.operands:
            result &= _eval_ids(ctx, operand, corpus)
        return result
    if isinstance(node, _Or):
        result: set[str] = set()
        for operand in node.operands:
            result |= _eval_ids(ctx, operand, corpus)
        return result
    if isinstance(node, _Address):
        return {
            i for i, doc in corpus.docs.items()
            if _address_matches(node.value, _address_field(doc, node.field))
        }
    if isinstance(node, _Pred):
        return _predicate_ids(ctx, node, corpus)
    if isinstance(node, (_Word, _Exact, _Phrase, _Near)):
        if isinstance(node, (_Word, _Exact)) and node.scope == "filename":
            # `filename:` is a name test, not a token test: `filename:pdf` means
            # the extension, which no token stream can express.
            return {i for i, doc in corpus.docs.items()
                    if _filename_matches(doc, node.text)}
        return _text_ids(node, corpus)
    raise AssertionError(f"unknown node {node!r}")         # pragma: no cover


def matching_ids(ctx: Ctx, node: Any, corpus: _Corpus) -> set[str]:
    """Public entry point of the real evaluator (see the module docstring)."""
    return _eval_ids(ctx, node, corpus)


# ===========================================================================
# Evaluator #2 -- the differential reference. Deliberately dumb.
#
# No index, no SQL, no set algebra: every document is examined, every leaf is
# recomputed from scratch, nothing is cached and nothing short-circuits. It
# exists so the evaluator above has an oracle that is not itself
# (``apps/salesforce``'s README, gap #2). Only the parser and the
# attribute-lookup predicates are shared; every part with logic in it is
# written twice, on purpose.
# ===========================================================================


def _ref_variants(word: str) -> list[str]:
    if len(word) < 3:
        return [word]
    return [word, word + "s", word + "es"]


def _ref_word_at(stream: Sequence[str], word: str) -> list[int]:
    """Positions where ``word`` occurs, computed the slow, obvious way."""
    positions = []
    for index in range(len(stream)):
        token = stream[index]
        hit = False
        for variant in _ref_variants(word):
            if variant == token:
                hit = True
        for variant in _ref_variants(token):
            if variant == word:
                hit = True
        if hit:
            positions.append(index)
    return positions


def _ref_text(doc: _Doc, node: Any) -> bool:
    if node.scope is None:
        streams = [list(doc.fields[name]) for name in TEXT_FIELDS]
    else:
        streams = [list(doc.fields[SCOPE_FIELDS[node.scope]])]

    for stream in streams:
        if isinstance(node, _Word):
            if _ref_word_at(stream, node.text):
                return True
        elif isinstance(node, _Exact):
            for token in stream:
                if token == node.text:
                    return True
        elif isinstance(node, _Phrase):
            words = list(node.words)
            for start in range(len(stream)):
                window = stream[start : start + len(words)]
                if len(window) == len(words) and window == words:
                    return True
        elif isinstance(node, _Near):
            for left in _ref_word_at(stream, node.left):
                for right in _ref_word_at(stream, node.right):
                    if left != right and abs(left - right) <= node.distance:
                        return True
        else:                                              # pragma: no cover
            raise AssertionError(f"not a text leaf: {node!r}")
    return False


def _ref_address(doc: _Doc, node: _Address) -> bool:
    """Address matching, rebuilt from decision Q6 rather than from the helper.

    Same rule, different code: a character loop instead of two regular
    expressions. Writing it as an *iterative* split (split on ``.``, then split
    the results on ``@``, then on ``-``) looked equivalent and was not -- it
    invents intermediate pieces like ``labs.com`` out of
    ``dana.reyes@arcadia-labs.com``, so ``from:labs.com`` matched sixteen
    messages here and none in the real evaluator. The differential run caught
    it; the note stays because the mistake is an easy one to make twice.
    """
    wanted = node.value.strip().lower()
    if not wanted:
        return False
    for address in _address_field(doc, node.field):
        candidate = str(address or "").strip().lower()
        if not candidate:
            continue
        if candidate == wanted:
            return True
        if "@" in wanted:
            continue
        local, _, domain = candidate.partition("@")
        pieces = {candidate, local, domain}
        for separators in (".@+", ".@+-_"):
            current = ""
            for character in candidate:
                if character in separators:
                    pieces.add(current)
                    current = ""
                else:
                    current += character
            pieces.add(current)
        pieces.discard("")
        if wanted in pieces:
            return True
    return False


def _ref_matches(doc: _Doc, node: Any) -> bool:
    if node is None:
        return True
    if isinstance(node, _Not):
        return not _ref_matches(doc, node.operand)
    if isinstance(node, _And):
        return all(_ref_matches(doc, operand) for operand in node.operands)
    if isinstance(node, _Or):
        return any(_ref_matches(doc, operand) for operand in node.operands)
    if isinstance(node, _Address):
        return _ref_address(doc, node)
    if isinstance(node, _Pred):
        return _predicate(doc, node)
    if isinstance(node, (_Word, _Exact)) and node.scope == "filename":
        return _filename_matches(doc, node.text)
    return _ref_text(doc, node)


def reference_matching_ids(ctx: Ctx, node: Any, corpus: _Corpus) -> set[str]:
    """Public entry point of the reference evaluator. Tests diff the two."""
    return {i for i, doc in corpus.docs.items() if _ref_matches(doc, node)}


# ===========================================================================
# Shared tool plumbing
# ===========================================================================


def _page_size(value: Any) -> int | None:
    """Reject a ``pageSize`` that is not an integer, before arithmetic sees it.

    The published ``inputSchema`` says ``integer`` and the adapter validates
    against it, so this only bites a direct caller -- but ``int("ten")`` raises
    ``ValueError``, which would surface as ``INTERNAL`` (our bug) for something
    the agent typed. ``True`` is rejected too: ``isinstance(True, int)`` is
    Python's quirk, not a page size.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise errors.invalid_argument(
            f"pageSize must be an integer; got {type(value).__name__}."
        )
    return value


def _thread_message_rows(docs: Sequence[_Doc]) -> list[sqlite3.Row]:
    """Chronological, exactly as ``access.thread_messages`` orders a thread."""
    return [doc.row for doc in sorted(docs, key=lambda doc: (doc.instant, doc.id))]


# ===========================================================================
# The tools
# ===========================================================================


def get_message(
    ctx: Ctx, *, messageId: str, messageFormat: str | None = None
) -> dict[str, Any]:
    """Retrieve one message by id.

    No corpus filter (decision Q15): a trashed or spammed message is fetchable,
    because the default exclusions belong to *search*. The response shape is
    entirely ``messageFormat``'s business -- on this surface the projection is
    the privacy control -- and the level chosen is what the ledger records.
    """
    row = access.require_message(ctx, messageId)
    message_format = serialize.resolve_message_format(messageFormat)
    payload = serialize.message_for_format(ctx, row, message_format)
    access.record_read(
        ctx, "message", [row["id"]],
        content=message_format,
        threadId=row["thread_id"],
    )
    return payload


def get_thread(
    ctx: Ctx, *, threadId: str, messageFormat: str | None = None
) -> dict[str, Any]:
    """Retrieve a whole thread, "including a list of its messages".

    Every message of the thread, ordered chronologically by
    ``access.thread_messages`` -- no filtering of any kind, for the same reason
    ``get_message`` does none. Drafts attached to the thread are **not**
    included: ``Thread.messages`` is typed ``Message[]`` and a ``Draft`` is a
    different message (decision Q3); ``list_drafts`` is where they live.
    """
    thread_row = access.require_thread(ctx, threadId)
    rows = access.thread_messages(ctx, thread_row["id"])
    message_format = serialize.resolve_message_format(messageFormat)
    payload = serialize.thread_for_format(
        ctx, thread_row["id"], rows, message_format
    )
    access.record_read(
        ctx, "thread", [thread_row["id"]],
        content=message_format,
        messageCount=len(rows),
    )
    access.record_read(
        ctx, "message", [row["id"] for row in rows],
        content=message_format,
        threadId=thread_row["id"],
    )
    return payload


def list_labels(
    ctx: Ctx, *, pageSize: int | None = None, pageToken: str | None = None
) -> dict[str, Any]:
    """List the **user** labels. System labels are never returned.

    "System labels are not returned by this tool but can be used with their
    well-known IDs" -- so ``access.user_labels`` is the only source, and the
    nine system ids stay reachable only through the description that names them.

    ``pageSize`` documents neither a default nor a maximum here, alone among the
    three list tools (owner decision E4 / RECON #14). The ruling lives in
    ``access.LIST_LABELS_PAGE_DEFAULT`` / ``_MAX`` -- the same 20 / 50 the other
    two publish -- and it is *clamped* rather than refused, because this tool's
    published schema carries no ``maximum`` for the adapter to reject against.
    ``pageSize: 1000`` therefore succeeds here and fails on ``search_threads``:
    same ruling, two error channels, because the two schemas differ.
    """
    rows = {row["label_id"]: row for row in access.user_labels(ctx)}
    ordered = [rows[label_id] for label_id in access.sort_label_ids(rows)]

    params = {"tool": "list_labels"}
    window, next_token = access.paginate(
        ctx, ordered, _page_size(pageSize), pageToken, params,
        default=access.LIST_LABELS_PAGE_DEFAULT,
        maximum=access.LIST_LABELS_PAGE_MAX,
    )
    labels = [serialize.label(ctx, row) for row in window]
    result: dict[str, Any] = {"labels": labels}
    if next_token:
        result["nextPageToken"] = next_token

    access.record_read(
        ctx, "label", [label["labelId"] for label in labels],
        labelCount=len(ordered),
    )
    return result


def list_drafts(
    ctx: Ctx,
    *,
    pageSize: int | None = None,
    pageToken: str | None = None,
    query: str | None = None,
    view: str | None = None,
) -> dict[str, Any]:
    """List drafts, newest first, optionally filtered by a Gmail query.

    Decision Q5 governs what a query means over drafts. Note what ``view`` does
    here: ``DRAFT_VIEW_METADATA_ONLY`` "exclude[s] sensitive content like
    subject and body", so an agent that lists drafts at metadata level has
    learned who the mailbox owner is drafting to *without* reading what it says
    -- and the ledger records which of the two it chose.

    The ``drafts`` key is always present, empty list included: the field's own
    description tells the agent to "paginate the results by making repeated
    calls to the tool until the response contains an empty list of drafts",
    which only works if an empty list is a thing the response contains
    (decision Q16).
    """
    draft_view = serialize.resolve_draft_view(view)
    node = parse_query(ctx, query)
    corpus = _draft_corpus(ctx)
    matched = matching_ids(ctx, node, corpus)
    ordered = [
        corpus.docs[draft_id]
        for draft_id in corpus.ordered_ids()
        if draft_id in matched
    ]

    params = {
        "tool": "list_drafts",
        "query": query or None,
        "view": draft_view,
    }
    window, next_token = access.paginate(
        ctx, ordered, _page_size(pageSize), pageToken, params
    )
    drafts = [serialize.draft_for_view(ctx, doc.row, draft_view) for doc in window]
    result: dict[str, Any] = {"drafts": drafts}
    if next_token:
        result["nextPageToken"] = next_token

    access.record_read(
        ctx, "draft", [doc.id for doc in window],
        content=draft_view,
        query=query or None,
        matchCount=len(ordered),
    )
    return result


def search_threads(
    ctx: Ctx,
    *,
    pageSize: int | None = None,
    pageToken: str | None = None,
    query: str | None = None,
    includeTrash: bool | None = None,
    view: str | None = None,
) -> dict[str, Any]:
    """Search threads. The whole of decisions Q1-Q4 lands here.

    Messages are matched first and **threads** are returned (Q1), so a thread
    whose other messages contradict the query still appears, carrying those
    messages with it. The corpus excludes trash, spam and drafts by default and
    those exclusions are lifted only by an explicit positive request (Q2). A
    matching draft contributes its thread and never a message entry (Q3).
    Threads come back newest-first (Q4).

    ``resultCountEstimate`` is the exact number of matching threads. The docs
    say only that it "should be treated as a lower bound", and how the real
    server computes it is undocumented (RECON #16); an exact count over a
    mailbox this size is a valid lower bound and is the only number that cannot
    mislead a grader.
    """
    thread_view = serialize.resolve_thread_view(view)
    node = parse_query(ctx, query)
    requested = _requested(node)

    include_trash = bool(includeTrash) or bool(
        {"in:trash", "in:anywhere", "label:trash"} & requested
    )
    include_spam = bool({"in:anywhere", "label:spam"} & requested)
    include_drafts = bool({"in:draft", "label:draft"} & requested)

    corpus = _message_corpus(
        ctx, include_trash=include_trash, include_spam=include_spam
    )
    matched = matching_ids(ctx, node, corpus)

    by_thread: dict[str, list[_Doc]] = {}
    for doc in corpus.docs.values():
        by_thread.setdefault(doc.thread_id, []).append(doc)

    thread_ids: set[str] = {corpus.docs[i].thread_id for i in matched}
    draft_instants: dict[str, str] = {}
    if include_drafts:
        drafts = _draft_corpus(ctx)
        for draft_id in matching_ids(ctx, node, drafts):
            doc = drafts.docs[draft_id]
            if not doc.thread_id:
                # Q3: no thread, so nothing this response can carry it in.
                continue
            thread_ids.add(doc.thread_id)
            previous = draft_instants.get(doc.thread_id, "")
            draft_instants[doc.thread_id] = max(previous, doc.instant)

    def recency(thread_id: str) -> str:
        instants = [doc.instant for doc in by_thread.get(thread_id, ())]
        if thread_id in draft_instants:
            instants.append(draft_instants[thread_id])
        return max(instants) if instants else ""

    ordered = sorted(thread_ids)                    # ties break on id ascending
    ordered.sort(key=recency, reverse=True)         # stable: newest first

    params = {
        "tool": "search_threads",
        "query": query or None,
        "view": thread_view,
        "includeTrash": bool(includeTrash),
    }
    window, next_token = access.paginate(
        ctx, ordered, _page_size(pageSize), pageToken, params
    )

    threads = [
        serialize.thread_for_view(
            ctx, thread_id, _thread_message_rows(by_thread.get(thread_id, [])),
            thread_view,
        )
        for thread_id in window
    ]
    result: dict[str, Any] = {
        "threads": threads,
        "resultCountEstimate": serialize.result_count_estimate(len(ordered)),
    }
    if next_token:
        result["nextPageToken"] = next_token

    returned_messages = [
        doc.id for thread_id in window for doc in by_thread.get(thread_id, [])
    ]
    access.record_read(
        ctx, "thread", list(window),
        content=thread_view,
        query=query or None,
        matchCount=len(ordered),
        includeTrash=include_trash,
    )
    access.record_read(
        ctx, "message", returned_messages,
        content=thread_view,
        query=query or None,
        matchedMessageCount=len(matched),
    )
    return result
