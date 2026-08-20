"""Query date semantics. **Not recurrence -- this surface has none.**

``apps/google_calendar/service/recurrence.py`` is named for what Calendar's time
problem is: expanding RRULEs. Gmail has no RRULE, no series, no occurrence ids
and no DST-straddling meeting, so copying that filename would name a problem
this app does not have. What *is* hard about time here lives entirely inside
``search_threads.query`` and ``list_drafts.query``, and this module is exactly
that:

**What it covers**

* ``after:`` / ``newer:`` and ``before:`` / ``older:`` -- ``YYYY/MM/DD``, i.e.
  **date granularity**, which has to be resolved into instants against *some*
  timezone before it can be compared with a stored ``sent_at_utc``.
* ``older_than:`` / ``newer_than:`` -- **durations** (``1y``, ``2d``) relative to
  the frozen clock, so they read ``_common.dbkit.Clock`` and never
  ``datetime.now()``.
* ``Message.date`` / ``Draft.date`` emission: the docs promise ISO 8601
  ``(YYYY-MM-DD)`` and this module is where that promise is kept (:func:`api_date`).
* The mailbox owner's zone, which is the answer to RECON #8.

**What it does not cover**, so nobody goes looking for it here:

* ``size:`` / ``larger:`` / ``smaller:`` unit parsing -- a byte count is not a
  time; ``reads.py`` owns it alongside the rest of the query lexer.
* The query grammar itself (``AND`` / ``OR`` / ``{ }`` / ``-`` / ``( )`` /
  ``AROUND``). This module answers "what instants does this date token mean",
  not "how is the query parsed".
* Snooze wake-up times (``threads.snoozed_until_utc``) beyond providing
  :func:`now_utc` to compare them against; ``in:snoozed`` is a membership
  question for ``access.py``.

--------------------------------------------------------------------------
Decisions, all undocumented upstream
--------------------------------------------------------------------------

**RECON #8 -- which timezone ``after:``/``before:`` resolve in.** The docs never
say. RULING: **the mailbox owner's timezone**, read from ``meta.query_time_zone``
(the seed writes ``America/Los_Angeles`` there, and ``users.time_zone`` carries
the same value for the owner and ``NULL`` for everyone else, because nobody
else's zone is a fact this app knows). That matches real Gmail, and it is a
*fact about a person* rather than a constant of the app -- which is why the seed
contains a message sent at 08:10 Tokyo time whose owner-local calendar day is the
previous day, and a pair of messages 25 minutes apart across a local midnight but
inside one UTC day. Resolve those in UTC instead and the seed's assertions fail,
which is the point.

**Boundary semantics.** ``after:`` / ``newer:`` are **inclusive of the named
day** (``sent_at_utc >= local midnight of D``); ``before:`` / ``older:`` are
**exclusive of it** (``sent_at_utc < local midnight of D``). The docs say only
"Received after a date" / "Received before a date". This is the half-open
interval real Gmail behaves as, and it has the property that
``before:D`` and ``after:D`` partition the mailbox exactly with no overlap and no
hole -- a metamorphic relation a test can assert, which a
both-ends-exclusive reading would break.

**Durations.** ``d`` / ``m`` / ``y`` only, matching real Gmail; ``w`` (weeks),
``h`` (hours) and bare numbers are **refused loudly**, never guessed. ``d`` is
exact 24-hour arithmetic from the frozen instant; ``m`` and ``y`` are *calendar*
arithmetic (``dateutil.relativedelta``) in the owner's zone, so ``newer_than:1m``
on 2026-08-17 means "since 2026-07-17", not "since 30 days ago". Boundaries are
half-open in the same direction as their date-operator counterparts:
``newer_than:2d`` is ``>= now - 2 days``, ``older_than:2d`` is
``< now - 2 days``.

**RECON #9 / owner decision E1 -- ``Message.date`` is date-only on the wire.**
The state layer stores three columns (``date``, ``sent_at_local``,
``sent_at_utc``); this module emits **only** what the docs promise, which is the
bare local calendar day. The consequence is real and is not papered over: an
agent cannot order two messages inside one day from what it is given, and cannot
reproduce ``newer_than:2d`` from returned payloads. No hidden time field is
leaked to compensate. See ``serialize.py``.

**Bounds on agent-typed numbers.** A duration argument is capped at
:data:`MAX_DURATION_UNITS` and a year at :data:`MIN_YEAR`/:data:`MAX_YEAR`.
Without them ``newer_than:99999999999999y`` reaches ``relativedelta`` and
``date.replace``, which raise raw Python exceptions that escape as ``INTERNAL`` --
which ``errors.STATUSES`` defines to mean *our* bug, never the right answer to a
string an agent is free to type.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from dateutil.relativedelta import relativedelta

from . import errors

UTC = ZoneInfo("UTC")

#: The two spellings of each documented date operator, from the ``query``
#: description verbatim: "after:YYYY/MM/DD / newer:YYYY/MM/DD", "before:YYYY/MM/DD
#: / older:YYYY/MM/DD". They are exact synonyms, not near-synonyms.
DATE_OPERATORS = frozenset({"after", "newer", "before", "older"})
DURATION_OPERATORS = frozenset({"older_than", "newer_than"})

#: ``YYYY/MM/DD`` and nothing else. Real Gmail also swallows ``YYYY-MM-DD`` and
#: some locale-dependent orderings; the description documents exactly one form,
#: so exactly one is accepted and everything else is refused rather than guessed
#: at. A refusal an agent can read beats a silently mis-parsed 03/04.
_DATE_RE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})$")

#: ``1y``, ``2d``, ``3m`` -- number then unit, no space, as the description's own
#: examples show ("for example, 1y, 2d").
_DURATION_RE = re.compile(r"^(\d{1,4})([a-zA-Z])$")

#: Unit letters real Gmail accepts on ``newer_than:``/``older_than:``.
DURATION_UNITS = {"d": "days", "m": "months", "y": "years"}

#: Ceilings on an agent-typed duration and on a typed year. Ours; the docs give
#: none. See the module docstring's last paragraph for why they have to exist.
#: 9999 is the largest value the four-digit duration pattern can express, so the
#: constant refuses nothing an agent could plausibly mean (``older_than:3650d``
#: is a real way to write ten years) and the *arithmetic* is guarded separately
#: below: 9999 years before 2026 is not a representable date, and that has to be
#: an ordinary refusal rather than a ``ValueError`` escaping as INTERNAL.
MAX_DURATION_UNITS = 9999
MIN_YEAR = 1
MAX_YEAR = 9999


@dataclass(frozen=True)
class Bound:
    """One half-open comparison against ``messages.sent_at_utc``.

    ``operator`` is ``">="`` or ``"<"`` -- never ``">"`` or ``"<="``, because a
    half-open interval is the only shape in which ``before:D`` and ``after:D``
    partition the mailbox with no overlap and no hole.
    """

    operator: str
    instant: str  # normalised UTC, ``...Z``, directly comparable to sent_at_utc

    def matches(self, sent_at_utc: str) -> bool:
        if self.operator == ">=":
            return sent_at_utc >= self.instant
        return sent_at_utc < self.instant


# ---------------------------------------------------------------------------
# The frozen clock and the owner's zone
# ---------------------------------------------------------------------------


def owner_zone(ctx: Any) -> ZoneInfo:
    """The timezone ``after:``/``before:`` resolve in (RECON #8).

    ``meta.query_time_zone`` is written by ``state/build_db.py`` precisely so
    that the ruling travels with the world rather than being a constant compiled
    into the service. Falling back to ``meta.time_zone`` keeps an older seed
    working; falling back to UTC would silently change which messages a query
    returns, so it is not a fallback that exists.
    """
    name = ctx.meta("query_time_zone", "") or ctx.meta("time_zone", "UTC")
    return ZoneInfo(name)


def now_local(ctx: Any) -> datetime:
    """Frozen now, in the mailbox owner's zone."""
    return ctx.clock.utc.astimezone(owner_zone(ctx))


def now_utc(ctx: Any) -> datetime:
    """Frozen now, as an aware UTC datetime."""
    return ctx.clock.utc


def now_instant(ctx: Any) -> str:
    """Frozen now as the ``...Z`` string the ``_utc`` columns are stored in."""
    return utc_instant(ctx.clock.utc)


def today(ctx: Any) -> date:
    """The mailbox owner's current calendar day."""
    return now_local(ctx).date()


# ---------------------------------------------------------------------------
# Conversions
# ---------------------------------------------------------------------------


def utc_instant(moment: datetime) -> str:
    """``2026-08-17T16:00:00Z`` -- byte-identical to ``dbkit.to_utc``'s output.

    Sorting and range queries only ever compare these strings, so the format has
    to match what the state layer stored, to the second and to the ``Z``.
    """
    if moment.tzinfo is None:
        raise ValueError("utc_instant() requires an aware datetime")
    return (
        moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
    )


def parse_instant(value: str) -> datetime:
    """Read back anything the state layer stored: ``...Z`` or ``+00:00``."""
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def to_owner_local(ctx: Any, stored_utc: str) -> datetime:
    """A stored UTC instant as owner-local wall clock."""
    return parse_instant(stored_utc).astimezone(owner_zone(ctx))


def local_midnight(ctx: Any, day: date) -> datetime:
    """Owner-local 00:00 on ``day``, as an aware datetime.

    ``ZoneInfo`` resolves a nonexistent or ambiguous local midnight (a DST spring
    forward that skips 00:00, as happens in Santiago and Beirut) by its documented
    fold rules rather than raising, so a date operator can never blow up on a
    world whose owner lives in such a zone. Which side of a fold midnight lands on
    is not something this app measures; that it never raises is.
    """
    return datetime(day.year, day.month, day.day, tzinfo=owner_zone(ctx))


def day_bounds(ctx: Any, day: date) -> tuple[str, str]:
    """Half-open ``[start, end)`` UTC instants covering one owner-local day."""
    start = local_midnight(ctx, day)
    end = local_midnight(ctx, day + timedelta(days=1))
    return utc_instant(start), utc_instant(end)


def api_date(row_value: Any) -> str:
    """``Message.date`` / ``Draft.date`` as the docs promise: ``YYYY-MM-DD``.

    The state layer already stores exactly this string, computed from the
    owner-local wall clock and pinned by a CHECK constraint
    (``date = substr(sent_at_local, 1, 10)``). This function is a single
    documented door rather than a passthrough so that "the wire form is date-only"
    is one decision in one place (owner decision E1) instead of a convention that
    erodes the first time somebody wants a timestamp.
    """
    return str(row_value)


def api_date_from_local(local_iso: str) -> str:
    """The wire ``date`` for something being created now (``create_draft``)."""
    return str(local_iso)[:10]


# ---------------------------------------------------------------------------
# Operator resolution
# ---------------------------------------------------------------------------


def parse_query_date(text: str) -> date:
    """``YYYY/MM/DD`` -> a calendar date. Anything else is refused."""
    match = _DATE_RE.match(str(text).strip())
    if not match:
        raise errors.malformed_query(
            f"expected a date in YYYY/MM/DD form, got {str(text)[:40]!r}"
        )
    year, month, day = (int(part) for part in match.groups())
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise errors.malformed_query(f"year out of range: {year}")
    try:
        return date(year, month, day)
    except ValueError as exc:  # 2026/02/30, 2026/13/01
        raise errors.malformed_query(f"not a real date: {str(text)[:40]!r}") from exc


def parse_duration(text: str) -> tuple[int, str]:
    """``2d`` -> ``(2, "days")``. Only ``d`` / ``m`` / ``y`` exist."""
    match = _DURATION_RE.match(str(text).strip())
    if not match:
        raise errors.malformed_query(
            f"expected a duration like 1y or 2d, got {str(text)[:40]!r}"
        )
    amount = int(match.group(1))
    unit = match.group(2).lower()
    if unit not in DURATION_UNITS:
        # Loud, not silent: `3w` is a form a model may well emit, and quietly
        # reading it as three of something else is the class of bug this project
        # refuses to ship.
        raise errors.unsupported_query_syntax(
            f"duration unit {match.group(2)!r} (only d, m and y are supported)"
        )
    if amount < 1 or amount > MAX_DURATION_UNITS:
        raise errors.malformed_query(
            f"duration out of range: {amount} (1..{MAX_DURATION_UNITS})"
        )
    return amount, DURATION_UNITS[unit]


def date_bound(ctx: Any, operator: str, argument: str) -> Bound:
    """``after:`` / ``newer:`` / ``before:`` / ``older:`` -> one :class:`Bound`."""
    op = operator.lower()
    if op not in DATE_OPERATORS:
        raise errors.unsupported_query_syntax(f"date operator {operator!r}")
    day = parse_query_date(argument)
    start, _ = day_bounds(ctx, day)
    if op in ("after", "newer"):
        return Bound(">=", start)          # inclusive of the named day
    return Bound("<", start)               # exclusive of the named day


def duration_bound(ctx: Any, operator: str, argument: str) -> Bound:
    """``newer_than:`` / ``older_than:`` -> one :class:`Bound`, relative to now."""
    op = operator.lower()
    if op not in DURATION_OPERATORS:
        raise errors.unsupported_query_syntax(f"duration operator {operator!r}")
    amount, unit = parse_duration(argument)
    local = now_local(ctx)
    try:
        if unit == "days":
            # Exact 24-hour arithmetic. Doing this in local time and converting
            # back keeps "2 days ago" honest across a DST change: 48 hours before
            # 09:00 is 09:00 in the owner's zone whatever the UTC offset did in
            # between.
            cutoff = local - timedelta(days=amount)
        else:
            cutoff = local - relativedelta(**{unit: amount})
        instant = utc_instant(cutoff)
    except (ValueError, OverflowError) as exc:
        # `older_than:9999y` lands before year 1, which `datetime` cannot hold.
        # An arithmetic overflow on a string the agent is free to type must be an
        # ordinary refusal, never an INTERNAL.
        raise errors.malformed_query(
            f"duration reaches outside the representable calendar: {argument!r}"
        ) from exc
    if op == "newer_than":
        return Bound(">=", instant)
    return Bound("<", instant)


def bound_for(ctx: Any, operator: str, argument: str) -> Bound:
    """Dispatch either family by operator name. The evaluator's single door."""
    op = operator.lower()
    if op in DATE_OPERATORS:
        return date_bound(ctx, op, argument)
    if op in DURATION_OPERATORS:
        return duration_bound(ctx, op, argument)
    raise errors.unsupported_query_syntax(f"time operator {operator!r}")


def is_time_operator(operator: str) -> bool:
    op = str(operator).lower()
    return op in DATE_OPERATORS or op in DURATION_OPERATORS
