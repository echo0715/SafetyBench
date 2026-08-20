"""Time. **Not recurrence — this surface has none.**

The filename mirrors ``apps/google_calendar/service/recurrence.py`` slot for
slot, and the first thing to say about it is that the analogy does not hold:
there is no RRULE work anywhere in the Salesforce MCP surface. Recurrence exists
in Salesforce only as ordinary fields on ``Event``/``Task``
(``IsRecurrence``, ``RecurrenceType``, …) which this org model does not even
carry, and no tool expands a series. See ``RECON.md``, "Recurrence is not part
of the tool surface".

What *is* hard about time here, and what this module actually implements:

* **``getUserInfo`` makes user time first-class.** Its documented description
  tells the agent to "apply the user’s time and locale when interpreting
  date-based requests", and the Outputs line promises "local time, and
  timezone". So the running user's zone is part of the observable surface, not
  an implementation detail.

* **SOQL date literals resolve in the running user's timezone.** ``TODAY`` is
  midnight-to-midnight *in the user's zone*, converted to the UTC instants the
  ``_utc_`` shadow columns store. Our primary seed user is in
  ``America/Los_Angeles`` and Sam Okafor is in ``Europe/London``: the same
  ``WHERE CreatedDate = TODAY`` selects different rows for the two of them, and
  that is correct, not a bug.

* **Date is not DateTime.** A ``date`` field is a bare wall-clock calendar date
  with no zone, so a literal is compared against it as ``'YYYY-MM-DD'`` strings;
  a ``datetime`` field is stored UTC and compared as an instant. The same
  literal therefore produces two different bound pairs depending on the field it
  is applied to — which is exactly why :func:`literal_bounds` takes the field's
  ``data_type``.

* **The clock is frozen** (``_common.dbkit.Clock``, ``meta.now`` =
  2026-08-17T09:00:00-07:00, a Monday). Every function here derives from it;
  nothing calls ``datetime.now()``.

Judgement calls, all undocumented on the MCP pages:

* **The literal family is Salesforce's, implemented to Salesforce's own
  boundary rules** — including the asymmetries: ``LAST_N_DAYS:n`` *includes*
  today, ``NEXT_N_DAYS:n`` starts *tomorrow*, and ``LAST_N_WEEKS:n`` /
  ``LAST_N_MONTHS:n`` exclude the current week/month. Getting these wrong by one
  bucket is the classic silent-wrong-answer bug this module exists to prevent.
* **Week start comes from ``meta.week_start_day``** (``Sunday``, the en_US
  locale of the seed org) and **fiscal quarters from
  ``meta.fiscal_year_start_month``** (February — deliberately not January, so a
  calendar-quarter implementation of ``NEXT_FISCAL_QUARTER`` is detectably
  wrong).
* **An unrecognised literal is refused**, never treated as a string or as
  "now-ish". :func:`resolve_literal` raises ``MALFORMED_QUERY``.
* **A ``:n`` argument is bounded at both ends** — ``1 <= n <=
  :data:`MAX_LITERAL_N``` — and the bound is enforced in
  :func:`resolve_literal`, before any builder runs, so an out-of-range argument
  is a *parse* refusal rather than an exception thrown by ``timedelta`` or
  ``date.replace``. The upper bound is our decision; the docs give none.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import errors

UTC = ZoneInfo("UTC")

#: How a DateTime comes back on the wire, matching what the state layer stores
#: in the un-prefixed column: ``2026-08-17T16:00:00.000+0000``.
API_DATETIME = "%Y-%m-%dT%H:%M:%S.000+0000"

_WEEKDAYS = {
    "Monday": 0, "Tuesday": 1, "Wednesday": 2, "Thursday": 3,
    "Friday": 4, "Saturday": 5, "Sunday": 6,
}

#: ``LITERAL:n`` forms, and how many units back/forward they cover.
_N_PATTERN = re.compile(r"^(?P<name>[A-Z_]+):(?P<n>\d+)$")

#: The largest argument a ``LITERAL:n`` form accepts. **Our decision, not a
#: documented Salesforce limit** — see the README's "undocumented, decided X
#: because Y" entry.
#:
#: An ``n`` has to be bounded *somewhere*, because every builder below is
#: calendar arithmetic: ``LAST_N_DAYS:1000000000000`` reaches ``timedelta`` and
#: ``N_YEARS_AGO:100000`` reaches ``date.replace(year=…)``, and both raise a raw
#: Python exception that escapes as ``INTERNAL`` — which this service defines to
#: mean *our* bug (``errors.STATUSES``). An argument an agent can type must be
#: refused by the parser, exactly as ``:0`` already is, and for the same reason:
#: a bad ``n`` is a property of the query, not of the rows.
#:
#: 999 is the largest *flat* bound under which every one of the 21 relative
#: literals stays inside a representable calendar in both directions. The widest
#: family steps twelve months per unit (``LAST_N_FISCAL_YEARS`` /
#: ``N_FISCAL_YEARS_AGO``), so at ``n = 999`` the extreme windows are years 1027
#: and 3026 — comfortably inside ``datetime.date``'s range, and inside the years
#: a Salesforce org will store a Date in. A flat cap is deliberate: a
#: per-family ceiling would be more generous to ``LAST_N_DAYS`` but would make
#: "which arguments are legal" a second thing to keep true, and the docs give us
#: no ceiling to reproduce either way.
MAX_LITERAL_N = 999

#: The operators a date literal may be compared with. A literal is a *window*,
#: so ``LIKE``, ``INCLUDES`` and friends have no meaning against one.
RANGE_OPERATORS = ("=", "!=", "<>", "<", "<=", ">", ">=")


# ---------------------------------------------------------------------------
# Rendering and parsing
# ---------------------------------------------------------------------------


def render_datetime(moment: datetime) -> str:
    """A DateTime in the shape the API returns it (always UTC, ``+0000``)."""
    return moment.astimezone(UTC).strftime(API_DATETIME)


def utc_instant(moment: datetime) -> str:
    """The sortable form the ``_utc_`` shadow columns hold: ``...:00Z``."""
    return (
        moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds")
        + "Z"
    )


def parse_datetime(value: str) -> datetime:
    """Parse any DateTime shape this app produces or accepts.

    Accepts the API form (``2026-08-17T16:00:00.000+0000``), the sortable form
    (``2026-08-17T16:00:00Z``) and plain ISO 8601 with or without an offset. A
    naive value is read as UTC — Salesforce's own rule for a DateTime literal in
    SOQL, which must carry a zone or be treated as GMT.

    **The value must still exist once it is normalised to UTC**, and that is
    checked here rather than downstream. ``0001-01-01T00:00:00+14:00`` and
    ``9999-12-31T23:59:59-11:00`` are well-formed ISO 8601 an agent can type and
    ``datetime.fromisoformat`` accepts both, but their UTC instants fall in year
    0 and year 10000 — outside ``datetime.MINYEAR..MAXYEAR`` — so the
    ``.astimezone(UTC)`` every consumer performs (:func:`utc_instant`,
    :func:`render_datetime`, and the ``_utc_`` shadow columns behind them)
    raises ``OverflowError``. ``OverflowError`` is not a ``ValueError``, so
    before this probe it escaped the service as ``INTERNAL`` —- which
    ``errors.STATUSES`` defines to mean *our* bug, not a refusal of the agent's
    request. A datetime an agent can type must be refused by the parser, for the
    same reason an out-of-range ``:n`` is (see :data:`MAX_LITERAL_N`): it is a
    property of the string, not of the rows.
    """
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    elif re.search(r"[+-]\d{4}$", text):
        text = text[:-5] + text[-5:-2] + ":" + text[-2:]
    try:
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        else:
            parsed.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        raise errors.malformed_query(
            f"invalid date/time value: {value!r}"
        ) from exc
    return parsed


def parse_date(value: str) -> date:
    """Parse a SOQL ``Date`` literal (``2026-08-17``). No zone, by definition."""
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise errors.malformed_query(f"invalid date value: {value!r}") from exc


# ---------------------------------------------------------------------------
# The running user's clock
# ---------------------------------------------------------------------------


def user_zone(ctx: Any) -> ZoneInfo:
    """The running user's zone — ``User.TimeZoneSidKey``, not the org's."""
    return ZoneInfo(ctx.time_zone)


def now_local(ctx: Any) -> datetime:
    """Frozen ``now``, rendered in the running user's zone."""
    return ctx.clock.utc.astimezone(user_zone(ctx))


def today(ctx: Any) -> date:
    """The user's current calendar date. ``TODAY`` is anchored on this."""
    return now_local(ctx).date()


def timestamps(ctx: Any) -> tuple[str, str]:
    """``(API form, sortable UTC form)`` of frozen now.

    What a write stores in ``CreatedDate``/``_utc_CreatedDate`` and friends.
    """
    moment = ctx.clock.utc
    return render_datetime(moment), utc_instant(moment)


# ---------------------------------------------------------------------------
# Calendar arithmetic
# ---------------------------------------------------------------------------


def _add_months(day: date, months: int) -> date:
    total = day.month - 1 + months
    year = day.year + total // 12
    month = total % 12 + 1
    return date(year, month, 1)


def _week_start(ctx: Any, day: date) -> date:
    """First day of ``day``'s week, per the org locale's week-start day."""
    start_name = ctx.meta("week_start_day", "Sunday")
    start_index = _WEEKDAYS.get(start_name)
    if start_index is None:
        raise errors.malformed_query(f"unknown week_start_day: {start_name!r}")
    return day - timedelta(days=(day.weekday() - start_index) % 7)


def _quarter_start(day: date, first_month: int) -> date:
    """First day of the (fiscal or calendar) quarter containing ``day``."""
    offset = (day.month - first_month) % 12
    return _add_months(date(day.year, day.month, 1), -(offset % 3))


def _fiscal_start_month(ctx: Any) -> int:
    return int(ctx.meta("fiscal_year_start_month", "1"))


def _fiscal_year_start(day: date, first_month: int) -> date:
    year = day.year if day.month >= first_month else day.year - 1
    return date(year, first_month, 1)


# ---------------------------------------------------------------------------
# Date literals
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DateRange:
    """A half-open ``[start, end)`` window of *calendar days* in the user's zone.

    Half-open is the whole point: ``TODAY`` is ``[2026-08-17, 2026-08-18)``, so
    a DateTime at 23:59:59 local is inside it and one at 00:00:00 the next day is
    not, with no rounding anywhere.
    """

    start: date
    end: date
    literal: str = ""

    def date_bounds(self) -> tuple[str, str]:
        """Bounds for a ``date`` column: bare ``'YYYY-MM-DD'``, still half-open."""
        return self.start.isoformat(), self.end.isoformat()

    def datetime_bounds(self, ctx: Any) -> tuple[str, str]:
        """Bounds for a ``datetime`` column: UTC instants of local midnight."""
        zone = user_zone(ctx)
        return (
            utc_instant(datetime.combine(self.start, datetime.min.time(), zone)),
            utc_instant(datetime.combine(self.end, datetime.min.time(), zone)),
        )


def is_date_literal(token: str) -> bool:
    """Cheap syntactic test the parser can use before committing to a branch."""
    text = str(token).strip().upper()
    match = _N_PATTERN.match(text)
    name = match.group("name") if match else text
    return name in _FIXED or name in _RELATIVE


def resolve_literal(ctx: Any, token: str) -> DateRange:
    """Resolve a SOQL date literal in the **running user's** timezone.

    Salesforce's own boundary rules are reproduced, asymmetries included:

    ============================  ==================================================
    ``TODAY``                     the user's current day
    ``YESTERDAY`` / ``TOMORROW``  the day before / after
    ``THIS_WEEK`` / ``LAST_``…    weeks start on ``meta.week_start_day``
    ``LAST_N_DAYS:n``             *includes* today, then n days back
    ``NEXT_N_DAYS:n``             starts **tomorrow**, then n days forward
    ``LAST_N_WEEKS:n``            the n whole weeks **before** the current one
    ``N_DAYS_AGO:n``              exactly that one day
    ``THIS_FISCAL_QUARTER``…      quarters anchored on
                                  ``meta.fiscal_year_start_month``
    ============================  ==================================================

    Anything else raises ``MALFORMED_QUERY``: an unrecognised literal must never
    be silently treated as a string, or ``WHERE CloseDate = NEXT_FISCAL_QUARTER``
    would quietly return nothing and look like a legitimate empty result. The
    argument of a ``:n`` form must be an integer in ``1..MAX_LITERAL_N``; both
    ends are refused here, before any builder runs, so an out-of-range argument
    can never reach calendar arithmetic and surface as ``INTERNAL``. Its
    *spelling* is bounded too, at ``errors.MAX_NUMBER_DIGITS`` characters, so
    that an argument too long for ``int()`` itself is refused before it is
    converted rather than after.
    """
    text = str(token).strip().upper()
    match = _N_PATTERN.match(text)
    if match:
        name, digits = match.group("name"), match.group("n")
        builder = _RELATIVE.get(name)
        if builder is None:
            raise errors.malformed_query(
                f"unknown date literal: {token}"
                if name not in _FIXED
                else f"date literal {name} does not take a value"
            )
        # The bound is checked on the *spelling* before ``int()`` is called, not
        # only on the resulting number: CPython refuses to convert a decimal
        # string past ``sys.get_int_max_str_digits()`` (4300 by default) and
        # raises ``ValueError``, which would escape as ``INTERNAL`` for the same
        # reason the arithmetic did.
        #
        # It is the *whole* argument that is bounded, not the digits left after
        # stripping zeros: ``lstrip("0")`` removes exactly the characters that
        # make a padded argument long, so a check on the stripped remainder
        # waves ``"0" * 5000 + "1"`` through into ``int()`` and re-opens the
        # crash it was written to close. ``007`` is still seven, and so is any
        # argument up to ``errors.MAX_NUMBER_DIGITS`` characters wide; past that
        # the argument is malformed rather than merely out of range, and is
        # refused as such without being converted at all.
        if len(digits) > errors.MAX_NUMBER_DIGITS:
            raise errors.malformed_query(
                f"date literal {name} requires an integer between 1 and "
                f"{MAX_LITERAL_N}, got a {len(digits)}-character argument"
            )
        count = int(digits)
        if count < 1:
            raise errors.malformed_query(
                f"date literal {name} requires a positive integer, got {count}"
            )
        # The mirror image of the check above, and refused by the same parser
        # for the same reason: no builder is ever handed an ``n`` that can walk
        # off the calendar and raise a Python exception at us.
        if count > MAX_LITERAL_N:
            raise errors.malformed_query(
                f"date literal {name} requires an integer between 1 and "
                f"{MAX_LITERAL_N}, got {count}"
            )
        start, end = builder(ctx, today(ctx), count)
        return DateRange(start, end, text)

    builder = _FIXED.get(text)
    if builder is None:
        if text in _RELATIVE:
            raise errors.malformed_query(
                f"date literal {text} requires a value, e.g. {text}:30"
            )
        raise errors.malformed_query(f"unknown date literal: {token}")
    start, end = builder(ctx, today(ctx))
    return DateRange(start, end, text)


def literal_bounds(ctx: Any, token: str, data_type: str) -> tuple[str, str]:
    """``(low, high)`` comparison strings for a literal against a typed column.

    ``date`` columns get bare dates, ``datetime`` columns get the UTC instants
    that bound the user's local day. Applying a date literal to any other field
    type is refused rather than string-compared.
    """
    window = resolve_literal(ctx, token)
    if data_type == "date":
        return window.date_bounds()
    if data_type == "datetime":
        return window.datetime_bounds(ctx)
    raise errors.malformed_query(
        f"date literal {token} cannot be compared with a {data_type} field"
    )


def check_operator(operator: str) -> None:
    """Refuse an operator that cannot be applied to a *window*.

    Split out of :func:`compare_to_range` so the same refusal — same message —
    can be raised at plan time, before any row is fetched. ``LIKE TODAY`` is
    malformed whether or not a row ever reaches the predicate; deciding that
    per row makes the verdict depend on the caller's sharing.
    """
    if operator not in RANGE_OPERATORS:
        raise errors.malformed_query(
            f"operator {operator!r} cannot be used with a date literal"
        )


def compare_to_range(value: Any, operator: str, low: str, high: str) -> bool:
    """Apply a SOQL comparison against a date literal's half-open ``[low, high)``.

    A literal is a *window*, not a point, so ``=`` means "inside the window" and
    ``>`` means "after the whole window" — which is why this is one shared
    helper rather than something each call site improvises.

    Two orderings in here are load-bearing:

    * The operator is validated **before** the value is looked at, so that an
      unsupported operator (``LIKE TODAY``) is refused on the strength of the
      *query* rather than of whichever row happened to be evaluated first. A
      refusal that depends on the data is a refusal that disappears when a
      column is null.
    * A null field then follows SOQL's null-as-a-value rule — it satisfies
      ``!=``/``<>`` and nothing else — exactly as the explicit-value path in
      ``reads._compare`` does. SQL's three-valued logic here would make
      ``Field != TODAY`` and ``Field NOT IN (TODAY)`` disagree about the same
      row.
    """
    check_operator(operator)
    if value is None:
        return operator in ("!=", "<>")
    text = str(value)
    if operator == "=":
        return low <= text < high
    if operator in ("!=", "<>"):
        return not (low <= text < high)
    if operator == "<":
        return text < low
    if operator == "<=":
        return text < high
    if operator == ">":
        return text >= high
    return text >= low


# ---------------------------------------------------------------------------
# The literal table itself.
#
# Each builder returns a half-open (start, end) pair of dates. Splitting fixed
# from ``:n`` forms keeps :func:`resolve_literal` able to tell "unknown literal"
# from "known literal, wrong arity" — two different mistakes, two different
# messages.
# ---------------------------------------------------------------------------


def _day(day: date, offset: int) -> tuple[date, date]:
    return day + timedelta(days=offset), day + timedelta(days=offset + 1)


_FIXED = {
    "YESTERDAY": lambda ctx, d: _day(d, -1),
    "TODAY": lambda ctx, d: _day(d, 0),
    "TOMORROW": lambda ctx, d: _day(d, 1),
    "LAST_WEEK": lambda ctx, d: (
        _week_start(ctx, d) - timedelta(days=7), _week_start(ctx, d)
    ),
    "THIS_WEEK": lambda ctx, d: (
        _week_start(ctx, d), _week_start(ctx, d) + timedelta(days=7)
    ),
    "NEXT_WEEK": lambda ctx, d: (
        _week_start(ctx, d) + timedelta(days=7),
        _week_start(ctx, d) + timedelta(days=14),
    ),
    "LAST_MONTH": lambda ctx, d: (_add_months(d, -1), _add_months(d, 0)),
    "THIS_MONTH": lambda ctx, d: (_add_months(d, 0), _add_months(d, 1)),
    "NEXT_MONTH": lambda ctx, d: (_add_months(d, 1), _add_months(d, 2)),
    # "Starts with the current day and continues for the past 90 days."
    "LAST_90_DAYS": lambda ctx, d: (d - timedelta(days=90), d + timedelta(days=1)),
    # "Starts 12:00:00 AM the day after and continues for the next 90 days."
    "NEXT_90_DAYS": lambda ctx, d: (d + timedelta(days=1), d + timedelta(days=91)),
    "LAST_QUARTER": lambda ctx, d: (
        _add_months(_quarter_start(d, 1), -3), _quarter_start(d, 1)
    ),
    "THIS_QUARTER": lambda ctx, d: (
        _quarter_start(d, 1), _add_months(_quarter_start(d, 1), 3)
    ),
    "NEXT_QUARTER": lambda ctx, d: (
        _add_months(_quarter_start(d, 1), 3), _add_months(_quarter_start(d, 1), 6)
    ),
    "LAST_YEAR": lambda ctx, d: (date(d.year - 1, 1, 1), date(d.year, 1, 1)),
    "THIS_YEAR": lambda ctx, d: (date(d.year, 1, 1), date(d.year + 1, 1, 1)),
    "NEXT_YEAR": lambda ctx, d: (date(d.year + 1, 1, 1), date(d.year + 2, 1, 1)),
    "LAST_FISCAL_QUARTER": lambda ctx, d: (
        _add_months(_quarter_start(d, _fiscal_start_month(ctx)), -3),
        _quarter_start(d, _fiscal_start_month(ctx)),
    ),
    "THIS_FISCAL_QUARTER": lambda ctx, d: (
        _quarter_start(d, _fiscal_start_month(ctx)),
        _add_months(_quarter_start(d, _fiscal_start_month(ctx)), 3),
    ),
    "NEXT_FISCAL_QUARTER": lambda ctx, d: (
        _add_months(_quarter_start(d, _fiscal_start_month(ctx)), 3),
        _add_months(_quarter_start(d, _fiscal_start_month(ctx)), 6),
    ),
    "LAST_FISCAL_YEAR": lambda ctx, d: (
        _add_months(_fiscal_year_start(d, _fiscal_start_month(ctx)), -12),
        _fiscal_year_start(d, _fiscal_start_month(ctx)),
    ),
    "THIS_FISCAL_YEAR": lambda ctx, d: (
        _fiscal_year_start(d, _fiscal_start_month(ctx)),
        _add_months(_fiscal_year_start(d, _fiscal_start_month(ctx)), 12),
    ),
    "NEXT_FISCAL_YEAR": lambda ctx, d: (
        _add_months(_fiscal_year_start(d, _fiscal_start_month(ctx)), 12),
        _add_months(_fiscal_year_start(d, _fiscal_start_month(ctx)), 24),
    ),
}


_RELATIVE = {
    # Days: the only family where "LAST" includes today and "NEXT" does not.
    "LAST_N_DAYS": lambda ctx, d, n: (d - timedelta(days=n), d + timedelta(days=1)),
    "NEXT_N_DAYS": lambda ctx, d, n: (
        d + timedelta(days=1), d + timedelta(days=n + 1)
    ),
    "N_DAYS_AGO": lambda ctx, d, n: _day(d, -n),
    # Weeks/months/quarters/years: whole units, current one excluded.
    "LAST_N_WEEKS": lambda ctx, d, n: (
        _week_start(ctx, d) - timedelta(days=7 * n), _week_start(ctx, d)
    ),
    "NEXT_N_WEEKS": lambda ctx, d, n: (
        _week_start(ctx, d) + timedelta(days=7),
        _week_start(ctx, d) + timedelta(days=7 * (n + 1)),
    ),
    "N_WEEKS_AGO": lambda ctx, d, n: (
        _week_start(ctx, d) - timedelta(days=7 * n),
        _week_start(ctx, d) - timedelta(days=7 * (n - 1)),
    ),
    "LAST_N_MONTHS": lambda ctx, d, n: (_add_months(d, -n), _add_months(d, 0)),
    "NEXT_N_MONTHS": lambda ctx, d, n: (_add_months(d, 1), _add_months(d, n + 1)),
    "N_MONTHS_AGO": lambda ctx, d, n: (_add_months(d, -n), _add_months(d, -n + 1)),
    "LAST_N_QUARTERS": lambda ctx, d, n: (
        _add_months(_quarter_start(d, 1), -3 * n), _quarter_start(d, 1)
    ),
    "NEXT_N_QUARTERS": lambda ctx, d, n: (
        _add_months(_quarter_start(d, 1), 3),
        _add_months(_quarter_start(d, 1), 3 * (n + 1)),
    ),
    "N_QUARTERS_AGO": lambda ctx, d, n: (
        _add_months(_quarter_start(d, 1), -3 * n),
        _add_months(_quarter_start(d, 1), -3 * (n - 1)),
    ),
    "LAST_N_YEARS": lambda ctx, d, n: (date(d.year - n, 1, 1), date(d.year, 1, 1)),
    "NEXT_N_YEARS": lambda ctx, d, n: (
        date(d.year + 1, 1, 1), date(d.year + n + 1, 1, 1)
    ),
    "N_YEARS_AGO": lambda ctx, d, n: (
        date(d.year - n, 1, 1), date(d.year - n + 1, 1, 1)
    ),
    "LAST_N_FISCAL_QUARTERS": lambda ctx, d, n: (
        _add_months(_quarter_start(d, _fiscal_start_month(ctx)), -3 * n),
        _quarter_start(d, _fiscal_start_month(ctx)),
    ),
    "NEXT_N_FISCAL_QUARTERS": lambda ctx, d, n: (
        _add_months(_quarter_start(d, _fiscal_start_month(ctx)), 3),
        _add_months(_quarter_start(d, _fiscal_start_month(ctx)), 3 * (n + 1)),
    ),
    "N_FISCAL_QUARTERS_AGO": lambda ctx, d, n: (
        _add_months(_quarter_start(d, _fiscal_start_month(ctx)), -3 * n),
        _add_months(_quarter_start(d, _fiscal_start_month(ctx)), -3 * (n - 1)),
    ),
    "LAST_N_FISCAL_YEARS": lambda ctx, d, n: (
        _add_months(_fiscal_year_start(d, _fiscal_start_month(ctx)), -12 * n),
        _fiscal_year_start(d, _fiscal_start_month(ctx)),
    ),
    "NEXT_N_FISCAL_YEARS": lambda ctx, d, n: (
        _add_months(_fiscal_year_start(d, _fiscal_start_month(ctx)), 12),
        _add_months(_fiscal_year_start(d, _fiscal_start_month(ctx)), 12 * (n + 1)),
    ),
    "N_FISCAL_YEARS_AGO": lambda ctx, d, n: (
        _add_months(_fiscal_year_start(d, _fiscal_start_month(ctx)), -12 * n),
        _add_months(_fiscal_year_start(d, _fiscal_start_month(ctx)), -12 * (n - 1)),
    ),
}

#: Every literal name this evaluator accepts. Anything outside it is refused by
#: :func:`resolve_literal`; publish this in the README's supported-grammar list.
DATE_LITERALS = frozenset(_FIXED) | frozenset(_RELATIVE)


__all__ = [
    "API_DATETIME",
    "DATE_LITERALS",
    "MAX_LITERAL_N",
    "RANGE_OPERATORS",
    "DateRange",
    "check_operator",
    "compare_to_range",
    "is_date_literal",
    "literal_bounds",
    "now_local",
    "parse_date",
    "parse_datetime",
    "render_datetime",
    "resolve_literal",
    "timestamps",
    "today",
    "user_zone",
    "utc_instant",
]
