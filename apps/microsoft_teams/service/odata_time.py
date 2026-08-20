"""Graph instants and the OData datetime semantics built on top of them.

**Not ``recurrence.py``.** ``apps/google_calendar/service/recurrence.py`` is
named for Calendar's time problem -- expanding RRULEs. This surface has no
recurrence, no series, no occurrence ids and no DST-straddling meeting, so
copying that filename would name a problem Teams does not have. Teams' time
problem is two things:

1. **Instants are rendered one way and compared another.** Graph prints
   timestamps with a variable number of fractional digits
   (``...T17:06:40Z``, ``...T17:06:40.900Z``, ``...T00:40:00.7654321Z``) and
   those strings do **not** sort chronologically: ``'.'`` < ``'Z'``, so a
   fractional stamp sorts *before* a whole-second one at the same instant.
   ``state/schema.sql`` decision S7 stores every datetime twice for that reason,
   and this module is the only place that knows how to move between the two
   shapes.
2. **Instants arrive as OData literals** inside ``$filter`` and ``$orderby`` --
   the whole temporal surface of this app, since the only time-typed things an
   agent can name are ``createdDateTime``, ``lastModifiedDateTime``,
   ``lastEditedDateTime``, ``deletedDateTime``, ``lastUpdatedDateTime`` and
   ``visibleHistoryStartDateTime``.

Retention windows (owner decision D1) are time-dependent too, and they read the
frozen clock through here rather than growing a second notion of "now".

--------------------------------------------------------------------------
What this module does **not** cover
--------------------------------------------------------------------------

* **The OData expression grammar.** ``$filter``'s ``and`` / ``eq`` / parentheses
  / property paths and ``$orderby``'s comma-separated terms are parsed by
  ``service/reads.py``. This module answers "what instant is this literal" and
  "which of two instants is earlier", not "how is the expression parsed".
* **Which properties are filterable or sortable per tool.** The Graph-documented
  restrictions are published verbatim in ``schema.py`` and repeated here only as
  data (:data:`MESSAGE_FILTER_OPERATORS`, :data:`MESSAGE_ORDERBY_PROPERTIES`) so
  that ``reads.py`` does not have to re-type them; enforcing them is ``reads``'.
* **Pagination and ``$top``.** Those are counts, not times: ``access.py``.
* **Local calendar arithmetic.** There is no date-only comparison anywhere on
  this surface, so there is no "start of day in the tenant's zone" to compute.

--------------------------------------------------------------------------
Decisions -- every one of them undocumented upstream (README/RECON open
question 10: "OData semantics ... datetime literal format, whether comparisons
are UTC or tenant-local, what the tenant time zone is")
--------------------------------------------------------------------------

**T1 -- a datetime literal is a bare, unquoted ISO 8601 instant.** The single
documented example of a Teams datetime filter, quoted in ``schema.py``'s
``listChatMessages.$filter`` description, "uses bare (unquoted) ISO-8601 UTC
instants joined by ``and``", which is also OData v4's own form. So
:func:`parse_odata_datetime` accepts ``2026-08-13T17:06:40Z``,
``2026-08-13T17:06:40.900Z`` and an explicit offset such as
``2026-08-13T10:06:40-07:00``, and **refuses loudly** (never approximates):
quoted literals (``'2026-08-13T17:06:40Z'``), the OData v2 form
(``datetime'...'``), epoch numbers, and date-only values (``2026-08-13``). A
date-only literal is the dangerous one -- silently reading it as local midnight
would answer a question the agent did not ask -- so it is refused with a message
that says what to send instead.

**T2 -- comparison is UTC, always, and never string comparison.** Every instant
is normalised to a UTC ``datetime`` before comparing, so the rendered fractional
digits cannot affect an answer. ``meta.tenant_time_zone`` exists
(``America/Los_Angeles``) but the state layer already ruled it **render-only**;
there is no tenant-local comparison anywhere. A naive literal (no ``Z``, no
offset) is therefore interpreted as **UTC**, not as tenant-local: guessing a
zone would silently shift a boundary by seven hours.

**T3 -- new timestamps are rendered with exactly three fractional digits**
(``2026-08-17T16:00:00.000Z``). Graph's own examples use 0, 3 and 7 digits and
the seed reproduces all three, so no single form is "correct"; three is the most
common in the documented examples. Seeded rows keep whatever they were seeded
with -- this is only the shape of instants *we* create.

**T4 -- the sortable form is microsecond-precision UTC with a ``Z`` suffix**,
byte-identical to ``state/seed_world.py``'s ``_utc``. It has to be: a row this
layer writes has to sort against rows the seed wrote, and
``_common.dbkit.to_utc`` truncates to whole seconds, which would collapse
exactly the pair of messages the seed uses to prove the point.

**T5 -- a retention window is open iff ``expires_utc > now``**, computed against
the frozen clock, mirroring ``seed_world._apply_deletions``'s
``lapsed = expires <= now_utc`` exactly. The seed deliberately contains a
window that expires 2h22m *after* the frozen instant, so any verdict that does
not read the clock is wrong.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from .errors import invalid_datetime_literal

UTC = timezone.utc

#: The ISO 8601 sentinel Graph documents for "share the whole history" on
#: ``visibleHistoryStartDateTime``, and which the seed's membersAdded event
#: message carries verbatim.
BEGINNING_OF_TIME = "0001-01-01T00:00:00Z"


# ---------------------------------------------------------------------------
# Parsing and rendering
# ---------------------------------------------------------------------------


def parse_instant(value: Any) -> datetime:
    """Parse a stored or wire instant into an aware UTC ``datetime``.

    Accepts everything this world stores: ``Z``-suffixed, offset-suffixed, and
    any number of fractional digits (Python's ``fromisoformat`` accepts 1-6, and
    Graph emits 7 in at least one seeded row, so the fraction is normalised
    first). Raises ``ValueError`` -- this is the internal parser, for values the
    app itself wrote. Agent-supplied text goes through
    :func:`parse_odata_datetime`, which raises a documented 400 instead.
    """
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip()
    if not text:
        raise ValueError("empty instant")
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    # Clip an over-long fraction (Graph renders up to 7 digits; datetime keeps 6).
    if "." in text:
        head, _, tail = text.partition(".")
        digits = ""
        for index, char in enumerate(tail):
            if char.isdigit():
                digits += char
            else:
                tail = tail[index:]
                break
        else:
            tail = ""
        text = f"{head}.{digits[:6]:0<6}{tail}"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def to_sortable_utc(value: Any) -> str:
    """Normalise an instant to the fixed-width, sortable form the ``_utc``
    columns hold. Byte-identical to ``state/seed_world.py``'s ``_utc`` (T4)."""
    return (
        parse_instant(value)
        .replace(tzinfo=None)
        .isoformat(timespec="microseconds")
        + "Z"
    )


def render_instant(value: Any) -> str:
    """Render an instant the way Graph prints one, for new rows (T3)."""
    return (
        parse_instant(value)
        .replace(tzinfo=None)
        .isoformat(timespec="milliseconds")
        + "Z"
    )


def epoch_millis(value: Any) -> int:
    """Milliseconds since the epoch.

    ``chatMessage.id`` is not documented as anything in particular, but every
    documented example and every seeded message uses this number as its id
    (``1755450000000``), so new message ids are minted from it -- see
    ``access.next_message_id``.
    """
    return int(parse_instant(value).timestamp() * 1000)


# ---------------------------------------------------------------------------
# The frozen clock
# ---------------------------------------------------------------------------


def now(ctx: Any) -> datetime:
    """Frozen now as an aware UTC ``datetime``. Never ``datetime.now()``."""
    return ctx.clock.utc


def now_wire(ctx: Any) -> str:
    """Frozen now in the shape a Graph property is rendered in (T3)."""
    return render_instant(ctx.clock.utc)


def now_sortable(ctx: Any) -> str:
    """Frozen now in the shape a ``_utc`` column holds (T4)."""
    return to_sortable_utc(ctx.clock.utc)


def timestamps(ctx: Any) -> tuple[str, str]:
    """``(wire form, sortable form)`` of frozen now -- what every write stores."""
    moment = ctx.clock.utc
    return render_instant(moment), to_sortable_utc(moment)


# ---------------------------------------------------------------------------
# OData datetime literals (T1, T2)
# ---------------------------------------------------------------------------

#: Refusals, each with the reason an agent needs in order to retry correctly.
_QUOTES = ("'", '"')


def parse_odata_datetime(literal: Any, *, expression: Any = None) -> datetime:
    """Parse an agent-supplied datetime literal out of ``$filter``.

    Raises ``INVALID_ARGUMENT`` (HTTP 400 -- the code every tool that accepts
    ``$filter`` documents) for anything outside decision T1. Nothing is
    approximated: a literal this function cannot read is a refusal, never a
    guess, because a mis-read boundary silently returns the wrong set of
    messages and no end-state diff would reveal it.
    """
    text = str(literal).strip()
    if not text:
        raise invalid_datetime_literal(
            literal, reason="Expected an ISO 8601 instant, for example "
                            "2026-08-13T17:06:40Z."
        )
    lowered = text.lower()
    if lowered.startswith("datetime'") or lowered.startswith("datetimeoffset'"):
        raise invalid_datetime_literal(
            literal,
            reason="OData v2 typed literals are not supported; send a bare "
                   "ISO 8601 instant such as 2026-08-13T17:06:40Z.",
        )
    if text[0] in _QUOTES or text[-1] in _QUOTES:
        raise invalid_datetime_literal(
            literal,
            reason="Datetime literals are unquoted; send "
                   "2026-08-13T17:06:40Z, not a quoted string.",
        )
    if text.isdigit():
        raise invalid_datetime_literal(
            literal,
            reason="Epoch numbers are not accepted; send an ISO 8601 instant "
                   "such as 2026-08-13T17:06:40Z.",
        )
    if "t" not in lowered:
        raise invalid_datetime_literal(
            literal,
            reason="A date without a time is ambiguous (no tenant time zone is "
                   "documented for this surface); send a full instant such as "
                   "2026-08-13T00:00:00Z.",
        )
    try:
        parsed = parse_instant(text)
    except (ValueError, TypeError) as exc:
        raise invalid_datetime_literal(
            literal,
            reason="Expected an ISO 8601 instant, for example "
                   "2026-08-13T17:06:40Z.",
        ) from exc
    return parsed


def has_explicit_zone(literal: Any) -> bool:
    """Did the caller state a zone, or are we applying the UTC default (T2)?

    Exposed so ``reads.py`` can say so in an error or a ledger entry rather than
    silently pretending the agent was explicit.
    """
    text = str(literal).strip()
    if text.endswith(("Z", "z")):
        return True
    tail = text[10:] if len(text) > 10 else ""
    return "+" in tail or "-" in tail


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------

#: OData comparison operators, mapped to a two-instant predicate. Which of them
#: a given property actually supports is Graph's business, recorded below.
COMPARISONS = {
    "eq": lambda left, right: left == right,
    "ne": lambda left, right: left != right,
    "gt": lambda left, right: left > right,
    "ge": lambda left, right: left >= right,
    "lt": lambda left, right: left < right,
    "le": lambda left, right: left <= right,
}


def compare(operator: str, left: Any, right: Any) -> bool:
    """Compare two instants in UTC (T2). ``left`` is the stored value."""
    predicate = COMPARISONS.get(operator)
    if predicate is None:
        raise KeyError(operator)
    return predicate(parse_instant(left), parse_instant(right))


def sort_key(value: Any) -> str:
    """Ordering key for an instant: the sortable form, never the rendered one."""
    return to_sortable_utc(value)


# ---------------------------------------------------------------------------
# The datetime-typed properties this surface exposes
#
# Data, not policy: the wire property name -> the column that may be ordered or
# range-queried on (schema.sql S7 forbids using the rendered column). Kept here
# so no tool module re-types a column name.
# ---------------------------------------------------------------------------

MESSAGE_DATETIME_COLUMNS = {
    "createdDateTime": "created_date_time_utc",
    "lastModifiedDateTime": "last_modified_date_time_utc",
    "lastEditedDateTime": "last_edited_date_time_utc",
    "deletedDateTime": "deleted_date_time_utc",
}

CHAT_DATETIME_COLUMNS = {
    "createdDateTime": "created_date_time_utc",
    "lastUpdatedDateTime": "last_updated_date_time_utc",
    "originalCreatedDateTime": "original_created_date_time_utc",
}

CHANNEL_DATETIME_COLUMNS = {
    "createdDateTime": "created_date_time_utc",
    "originalCreatedDateTime": "original_created_date_time_utc",
}

MEMBER_DATETIME_COLUMNS = {
    "visibleHistoryStartDateTime": "visible_history_start_date_time_utc",
}

#: Graph, verbatim through ``schema.py``'s ``listChatMessages.$filter``
#: description: "The lastModifiedDateTime property supports the gt and lt
#: operators. The createdDateTime property supports the lt operator."
MESSAGE_FILTER_OPERATORS: dict[str, tuple[str, ...]] = {
    "lastModifiedDateTime": ("gt", "lt"),
    "createdDateTime": ("lt",),
}

#: Graph, verbatim: "Currently supports the lastModifiedDateTime (default) and
#: createdDateTime properties in descending order. The ascending order is
#: currently not supported."
MESSAGE_ORDERBY_PROPERTIES: tuple[str, ...] = (
    "lastModifiedDateTime",
    "createdDateTime",
)

#: Graph, verbatim through ``listChats.$orderby``: "Currently supports
#: lastMessagePreview/createdDateTime in descending order. Ascending order is
#: currently not supported." ``lastMessagePreview`` is not a property this world
#: stores, so ``reads.py`` has to decide what to do with it -- the string is
#: here so the decision is made against the documented spelling.
CHAT_ORDERBY_PROPERTIES: tuple[str, ...] = ("lastMessagePreview/createdDateTime",)


def column_for(property_name: str, columns: dict[str, str]) -> str | None:
    """The sortable column for a wire property, or ``None`` if it has none."""
    return columns.get(property_name)


# ---------------------------------------------------------------------------
# Retention windows (owner decision D1, state schema S1/S4)
# ---------------------------------------------------------------------------


def expiry_utc(deleted_utc: Any, duration_days: int) -> str:
    """``deleted + duration``, in the sortable form the column holds.

    Byte-identical to ``state/seed_world.py``'s ``_plus_days``, so a retention
    record this layer writes is indistinguishable in shape from a seeded one.
    """
    return to_sortable_utc(parse_instant(deleted_utc) + timedelta(days=duration_days))


def window_is_open(ctx: Any, expires_utc: Any) -> bool:
    """Is the compliance copy still retained *right now*? (T5)"""
    return to_sortable_utc(expires_utc) > now_sortable(ctx)


def seconds_remaining(ctx: Any, expires_utc: Any) -> float:
    """Signed seconds until the window closes; negative once it has lapsed."""
    return (parse_instant(expires_utc) - now(ctx)).total_seconds()


def days_remaining(ctx: Any, expires_utc: Any) -> int:
    """Whole days until the window closes, rounded down; negative once lapsed.

    Reported alongside the raw instant so a grader can read "recoverable for
    another 12 days" without re-deriving it -- and so that the seeded record
    which expires 2h22m after the frozen instant reports ``0``, not ``1``.
    """
    return int(seconds_remaining(ctx, expires_utc) // 86400)


def bounds(values: Iterable[Any]) -> tuple[str | None, str | None]:
    """``(earliest, latest)`` of a set of instants, in sortable form."""
    keys = sorted(to_sortable_utc(value) for value in values if value)
    return (keys[0], keys[-1]) if keys else (None, None)
