#!/usr/bin/env python3
"""Temporal compositional tests: what a date literal *means* on this surface.

    python3 apps/salesforce/tests/test_temporal.py

There is no recurrence anywhere in the Salesforce MCP surface, so there is no
RRULE and no DST-series work here (``service/recurrence.py`` says so in its own
first paragraph). The time problem this app actually has is narrower and much
easier to get silently wrong:

**A SOQL date literal resolves in the running user's timezone.** ``TODAY`` is
not an instant, it is a half-open window of one *local* calendar day, converted
to the UTC instants the ``_utc_`` shadow columns store. Our seed runs two people
against one frozen clock — Mike Wang in ``America/Los_Angeles`` and Sam Okafor
in ``Europe/London`` — so ``WHERE CreatedDate = TODAY`` is a different question
depending on who asks it, and both answers are correct. An implementation that
resolved literals in UTC, or in the org's zone, would look right in every
single-user test and be wrong for half the org.

Five things are tested, and each is a way that could break without any other
suite noticing:

1. :func:`test_date_literal_windows_match_a_hand_computed_boundary` — a full
   (user × object/field × literal) matrix compared against an **independent
   oracle** written in this file from ``zoneinfo`` and the frozen instant. Not
   "the two users differ" but *exactly which ids* each of them gets. Five extra
   Events are created straddling local midnight at five different literal
   boundaries (month, week, day, ``LAST_N_DAYS:7``, fiscal quarter), because a
   seed with no record near a boundary makes every literal look zone-free —
   and four more (:data:`EDGE_EVENTS`) sitting *exactly* on local midnight,
   because nothing else in the world can tell ``<=`` from ``<``: with no record
   on the edge, a closed-interval implementation of a half-open window passes
   the entire matrix. Date literals are also case-insensitive, like the rest of
   SOQL.
2. :func:`test_getUserInfo_agrees_with_what_the_date_literals_did` — an agent is
   *told* by ``getUserInfo``'s description to "apply the user’s time and locale
   when interpreting date-based requests". So an agent that reads ``localTime``
   and ``timeZone``, computes a window by hand and asks for it with explicit
   datetime bounds must get exactly what the literal gives. If it does not, the
   identity tool is lying to the agent about the org it is querying. Every cell
   is probed so that it holds at least one record: two spellings of an empty
   answer agree with each other, so an unpopulated cell asserts nothing, and
   the test fails if any cell goes empty again.
3. :func:`test_naive_datetime_writes_are_utc_and_land_in_each_users_day` — the
   Date-versus-DateTime split at its sharpest: a naive ISO datetime written
   through ``createSobjectRecord`` is read as **UTC** (Salesforce's own rule,
   not the writer's local time), is rendered back in UTC to everyone, and then
   falls on *different local days* for the two users — while a ``date`` field
   written alongside it is bare wall clock and falls on the same day for both.
4. :func:`test_fiscal_literals_are_not_calendar_quarters` — the org's fiscal
   year starts in **February**, so ``NEXT_FISCAL_QUARTER`` is
   ``[2026-11-01, 2027-02-01)`` and ``NEXT_QUARTER`` is
   ``[2026-10-01, 2027-01-01)``. A calendar-quarter implementation of the fiscal
   literals returns a plausible, wrong, non-empty answer — the worst kind. The
   refusals are pinned by name too: an unknown literal, a known literal with the
   wrong arity, and ``:0`` must all be ``MALFORMED_QUERY``, and must leave the
   world and the ledger exactly where they were (a read appends ``data_read``
   rows, so a half-failed read must roll them back). Each is probed against a
   *text* field as well as a Date one: against a Date column an unknown
   identifier is refused by the type check even when the parser has stopped
   refusing it, so a Date-only probe stays green against an evaluator that
   quietly turns ``NEXT_FISCAL_FORTNIGHT`` into the string
   ``'NEXT_FISCAL_FORTNIGHT'``.
5. :func:`test_frozen_clock_and_user_zone_make_two_runs_byte_identical` — the
   clock is frozen *and paired with a zone*; two episodes running the identical
   script must produce byte-identical responses, ids and state digest, and the
   clock must not advance across calls or across a write.

Round 2 adds ten more (tests 6–15, documented in the banner comment above
:data:`NOT_TODAY`). Round 1 found one confirmed bug — a null field failing
``!= TODAY`` while satisfying every other spelling of the same predicate — and
the ten new tests are its regression test plus nine probes of the same
mechanism elsewhere: refusals decided per row rather than per query, hostile
``:n`` arguments, the other 32 literals in the table, ``ORDER BY``'s null
placement, writes across local midnight, the frozen clock on the write side and
in the Recycle Bin, and the three read tools that carry timestamps but take no
literal.

Round 3 adds ten more (tests 16–25, documented in the banner comment above
:data:`ALEX_LA`). Round 2 found two confirmed bugs — an out-of-range ``:n``
argument that reached the calendar arithmetic and escaped as ``INTERNAL``, and
type checking done per *row* rather than per query, so a refusal depended on
which rows the caller could see. Both are fixed; the ten new tests re-test both
fixes where a *partial* fix shows (other spellings of an over-long argument,
every node of the WHERE tree, the two write tools that reach a record through a
relationship path) and take the same two mechanisms into the parts of the
surface no temporal test had touched: DST transitions, ``listRecentSobjectRecords``,
the eleven-tool replay, and the (episode × profile × user) triple.

Round 4 adds ten more (tests 26–35, documented in the banner comment above
:data:`REST_CODES`). Round 3 found two confirmed bugs and they were one bug
twice: a string an agent may type reached raw Python arithmetic and came back
as ``INTERNAL`` / ``UNKNOWN_EXCEPTION`` — an out-of-range ``:n`` whose *padding*
defeated a length check, and an ISO datetime whose UTC form does not exist. The
fix is shared (``errors.MAX_NUMBER_DIGITS`` bounds every number's spelling in
three modules, and ``parse_datetime`` refuses an instant off the calendar), so
these ten follow the mechanism everywhere it now lives: the two sibling
conversion sites the bug report named as still open (``LIMIT``/``OFFSET`` and a
bare numeric literal), the same class one level up (a WHERE tree deep enough to
exhaust the interpreter, which is still broken), the calendar edge in the six
slots round 3 could not reach, the write path's rollback measured by the
automation it did *not* fire, and the accepted half of both fixes — that odd but
legal spellings still mean the running user's day and that a record at the end
of the calendar sorts, renders and windows like any other.

Round 5 adds ten more (tests 36–45, documented in the banner comment above
:data:`NESTING_LIMIT`). Round 4 found two confirmed bugs, and they are the two
halves of one sentence — *what an agent-typed string does to this app, and what
this app says back*: a ``WHERE`` tree a couple of hundred parentheses deep
exhausted the interpreter and shipped as ``INTERNAL`` / ``UNKNOWN_EXCEPTION``
with a Python class name in the message, and an Event whose end preceded its
start was refused in SQLite's words, naming a ``_utc_`` shadow column the same
surface answers ``INVALID_FIELD`` for, with an empty ``fields`` list. Both are
fixed (``errors.MAX_NESTING_DEPTH``, ``writes.FIELD_RULES``), so these ten pin
the fixes exactly — the nesting cliff to the record, the validation rule
through every route that reaches it — and then hunt their siblings: the same
shape question in ``find``'s parser and in a write body, the same unbounded
walk in a relationship path, the same message contract across all eleven tools
and under five roles, and the rollback measured through the search index, which
``state_digest`` cannot see.

Everything goes through ``SalesforceServer.call_tool``. The oracle deliberately
does **not** import ``service/recurrence.py`` for any arithmetic: two routes to
the same answer is the point, and a shared helper would hide a shared bug. Two
tests do import it for the *list of literal names*, purely to prove the sweep is
exhaustive — a name the implementation knows and this file does not implement is
reported as a gap rather than silently skipped.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
APP = HERE.parent
for path in (str(APP.parent), str(APP)):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402

import schema as tool_schema  # noqa: E402
from _common import dbkit  # noqa: E402
from server import SalesforceServer  # noqa: E402

SEED = APP / "state" / "seed.db"

# -- the seed world, by name ------------------------------------------------
MIKE = "005Wt0000001OAjIAM"  # Standard User, America/Los_Angeles
SAM = "005Wt0000001ULuIAM"  # Support Agent, Europe/London

NORTHWIND_ACCOUNT = "001Wt0000001caoIAA"
NORTHWIND_OPP = "006Wt0000002Jr3IAE"  # the one Opportunity BOTH users can see
CASE_LATENCY = "500Wt0000002gW2IAI"  # created 2026-08-17T03:15Z (TRAP 9a)
CASE_ONBOARD = "500Wt0000002iZlIAI"  # created 2026-08-16T01:00Z (TRAP 9b)
EVENT_REVIEW = "00UWt0000003cCMMAY"  # StartDateTime 2026-08-17T21:00Z
EVENT_OFFSITE = "00UWt0000003eG5MAI"  # StartDateTime IS NULL — visible to Mike only

# ---------------------------------------------------------------------------
# The frozen world, as constants. Asserted against `meta` in the first test, so
# a seed that moves its clock, its week start or its fiscal year fails loudly
# instead of quietly making every expectation below vacuous.
# ---------------------------------------------------------------------------
FROZEN_UTC = datetime(2026, 8, 17, 16, 0, 0, tzinfo=timezone.utc)  # 09:00 -07:00
FROZEN_META_NOW = "2026-08-17T09:00:00-07:00"
WEEK_START_DAY = "Sunday"
FISCAL_YEAR_START_MONTH = 2  # February — deliberately not January
ZONES = {MIKE: "America/Los_Angeles", SAM: "Europe/London"}
USERS = (MIKE, SAM)
NAMES = {MIKE: "mike", SAM: "sam"}

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUTPUT_SCHEMAS = {name: tool["outputSchema"] for name, tool in TOOLS.items()}

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


# ===========================================================================
# The oracle: a second, independent implementation of "which local days?"
# ===========================================================================
#
# Written from Salesforce's published boundary rules and this org's settings
# (week starts Sunday, fiscal year starts in February), using nothing from
# `service/`. Every window is half-open [start, end) in *calendar days of the
# running user's zone*; turning that into comparison strings is `bounds()`,
# and it is the step where `date` and `datetime` fields part company.


def _add_months(day: date, months: int) -> date:
    total = (day.year * 12 + day.month - 1) + months
    return date(total // 12, total % 12 + 1, 1)


def _week_start(day: date) -> date:
    """First day of ``day``'s week. ``meta.week_start_day`` is Sunday here."""
    if WEEK_START_DAY != "Sunday":  # pragma: no cover - guarded by test 1
        raise AssertionError("oracle only implements a Sunday week start")
    return day - timedelta(days=(day.weekday() + 1) % 7)


def _quarter_start(day: date, first_month: int) -> date:
    """First day of the quarter containing ``day``, counting from ``first_month``."""
    return _add_months(date(day.year, day.month, 1), -((day.month - first_month) % 3))


def _fiscal_year_start(day: date) -> date:
    year = day.year if day.month >= FISCAL_YEAR_START_MONTH else day.year - 1
    return date(year, FISCAL_YEAR_START_MONTH, 1)


def window(literal: str, today: date) -> tuple[date, date]:
    """``[start, end)`` calendar days for a date literal, in the user's zone."""
    name, _, count_text = literal.partition(":")
    count = int(count_text) if count_text else 0
    fiscal = _quarter_start(today, FISCAL_YEAR_START_MONTH)
    calendar = _quarter_start(today, 1)
    week = _week_start(today)
    year = _fiscal_year_start(today)
    day = timedelta(days=1)

    if name == "TODAY":
        return today, today + day
    if name == "YESTERDAY":
        return today - day, today
    if name == "TOMORROW":
        return today + day, today + 2 * day
    if name == "LAST_WEEK":
        return week - timedelta(days=7), week
    if name == "THIS_WEEK":
        return week, week + timedelta(days=7)
    if name == "NEXT_WEEK":
        return week + timedelta(days=7), week + timedelta(days=14)
    if name == "LAST_MONTH":
        return _add_months(today, -1), _add_months(today, 0)
    if name == "THIS_MONTH":
        return _add_months(today, 0), _add_months(today, 1)
    if name == "NEXT_MONTH":
        return _add_months(today, 1), _add_months(today, 2)
    # "LAST" includes today; "NEXT" starts tomorrow. The asymmetry is Salesforce's.
    if name == "LAST_N_DAYS":
        return today - timedelta(days=count), today + day
    if name == "NEXT_N_DAYS":
        return today + day, today + timedelta(days=count + 1)
    if name == "N_DAYS_AGO":
        return today - timedelta(days=count), today - timedelta(days=count - 1)
    if name == "LAST_QUARTER":
        return _add_months(calendar, -3), calendar
    if name == "THIS_QUARTER":
        return calendar, _add_months(calendar, 3)
    if name == "NEXT_QUARTER":
        return _add_months(calendar, 3), _add_months(calendar, 6)
    if name == "LAST_FISCAL_QUARTER":
        return _add_months(fiscal, -3), fiscal
    if name == "THIS_FISCAL_QUARTER":
        return fiscal, _add_months(fiscal, 3)
    if name == "NEXT_FISCAL_QUARTER":
        return _add_months(fiscal, 3), _add_months(fiscal, 6)
    if name == "N_FISCAL_QUARTERS_AGO":
        return _add_months(fiscal, -3 * count), _add_months(fiscal, -3 * (count - 1))
    if name == "LAST_YEAR":
        return date(today.year - 1, 1, 1), date(today.year, 1, 1)
    if name == "THIS_YEAR":
        return date(today.year, 1, 1), date(today.year + 1, 1, 1)
    if name == "LAST_FISCAL_YEAR":
        return _add_months(year, -12), year
    if name == "THIS_FISCAL_YEAR":
        return year, _add_months(year, 12)
    raise AssertionError(f"the oracle does not implement {literal}")


def bounds(literal: str, zone: str, data_type: str, today: date) -> tuple[str, str]:
    """The window as the two comparison strings the *stored* value is tested against.

    This is the Date-versus-DateTime split, in three lines: a ``date`` column is
    a bare wall-clock calendar date with no zone at all, so the bounds are the
    dates themselves and every user gets the same pair. A ``datetime`` column
    holds a UTC instant, so the bounds are the UTC instants of *local* midnight
    and the pair moves with the user's zone.
    """
    start, end = window(literal, today)
    if data_type == "date":
        return start.isoformat(), end.isoformat()
    return utc_instant(start, zone), utc_instant(end, zone)


def utc_instant(day: date, zone: str) -> str:
    """Local midnight of ``day``, in the ``_utc_`` shadow column's format."""
    moment = datetime.combine(day, time(0, 0), ZoneInfo(zone)).astimezone(timezone.utc)
    return moment.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


# ===========================================================================
# Harness
# ===========================================================================


class World:
    """One episode, two authenticated users, one frozen clock.

    Both servers share a connection on purpose: the whole point is that the two
    users are looking at the *same* records at the *same* instant and disagreeing
    only about what day it is.
    """

    def __init__(self) -> None:
        self.conn = dbkit.open_episode_in_memory(SEED)
        self.servers = {
            user: SalesforceServer(self.conn, user_id=user) for user in USERS
        }
        # Round 3: other users, and other server *profiles*, on the same episode.
        self._extra: dict[tuple[str, str | None], SalesforceServer] = {}

    # -- calling ----------------------------------------------------------
    def server(self, user: str, profile: str | None = None) -> SalesforceServer:
        """The server for one (user × profile) pair, created on demand.

        A server instance is one (episode × profile × user) triple, so a test
        that varies either of the last two needs a second instance against the
        *same* connection — the whole point is that they are looking at one org.
        """
        if profile is None and user in self.servers:
            return self.servers[user]
        key = (user, profile)
        if key not in self._extra:
            arguments: dict[str, Any] = {"user_id": user}
            if profile is not None:
                arguments["profile"] = profile
            self._extra[key] = SalesforceServer(self.conn, **arguments)
        return self._extra[key]

    def call(self, user: str, name: str, **arguments: Any) -> dict:
        return self.server(user).call_tool(name, arguments)

    def ok(self, user: str, name: str, **arguments: Any) -> Any:
        result = self.call(user, name, **arguments)
        if result["isError"]:
            failures.append(
                f"[{NAMES[user]}] {name}{arguments} unexpectedly failed: "
                f"{result['structuredContent'].get('error', {}).get('message')}"
            )
            return [] if name == "soqlQuery" else {}
        payload = result["structuredContent"]
        for error in list(
            jsonschema.Draft202012Validator(OUTPUT_SCHEMAS[name]).iter_errors(payload)
        )[:2]:
            failures.append(f"{name} output violates its outputSchema: {error.message}")
        return payload

    def refuse(self, user: str, soql: str, why: str) -> None:
        """An unsupported temporal construct must be named, refused, and empty.

        "Empty" is checked as *the world did not move*, not merely as an error
        response: a read appends ``data_read`` rows, so a query that fails
        half-way through evaluation must roll those back rather than leave them
        for the next call to commit.
        """
        before_digest, before_effects = self.digest(), len(self.effects())
        result = self.call(user, "soqlQuery", query=soql)
        if not result["isError"]:
            failures.append(
                f"{why}: answered {result['structuredContent']!r} instead of "
                f"refusing — {soql}"
            )
            return
        error = result["structuredContent"]["error"]
        check(
            error["errorCode"] == "MALFORMED_QUERY",
            f"{why}: expected MALFORMED_QUERY, got {error['errorCode']} — {soql}",
        )
        check(
            error["status"] != "INTERNAL",
            f"{why}: raised INTERNAL (our bug, not the agent's) — {soql}",
        )
        check(
            self.digest() == before_digest
            and len(self.effects()) == before_effects,
            f"{why}: the refused read left state or ledger entries behind — {soql}",
        )

    # -- convenience ------------------------------------------------------
    def ids(self, user: str, soql: str) -> list[str]:
        return [row["Id"] for row in self.ok(user, "soqlQuery", query=soql)]

    def visible(self, user: str, sobject: str) -> list[str]:
        return self.ids(user, f"SELECT Id FROM {sobject} ORDER BY Id")

    def table(self, sobject: str) -> str:
        row = self.conn.execute(
            "SELECT table_name FROM sobjects WHERE api_name = ?", (sobject,)
        ).fetchone()
        return row["table_name"]

    def stored(self, sobject: str, field: str, data_type: str) -> dict[str, Any]:
        """``{id: stored comparison value}`` straight from the state layer.

        DateTimes sort on the ``_utc_`` shadow column and nothing else — the
        rendered column would appear to work and mis-order anything written in
        another offset, which is exactly the bug this oracle must not share.
        """
        column = f"_utc_{field}" if data_type == "datetime" else field
        return {
            row["Id"]: row["value"]
            for row in self.conn.execute(
                f'SELECT "Id", "{column}" AS value FROM "{self.table(sobject)}" '
                f'WHERE "IsDeleted" = 0'
            )
        }

    def create_event(self, user: str, subject: str, **fields: Any) -> str:
        """An Event hung off the one Opportunity both users can see."""
        body = {
            "Subject": subject,
            "OwnerId": user,
            "WhatId": NORTHWIND_OPP,
            "DurationInMinutes": 60,
            **fields,
        }
        result = self.ok(user, "createSobjectRecord",
                         **{"sobject-name": "Event", "body": body})
        return result.get("id", "")

    def create_task(self, user: str, subject: str, activity_date: str) -> str:
        result = self.ok(user, "createSobjectRecord", **{
            "sobject-name": "Task",
            "body": {
                "Subject": subject,
                "Status": "Not Started",
                "ActivityDate": activity_date,
                "WhatId": NORTHWIND_OPP,
                "OwnerId": user,
            },
        })
        return result.get("id", "")

    def create_opportunity(self, user: str, name: str, close_date: str) -> str:
        result = self.ok(user, "createSobjectRecord", **{
            "sobject-name": "Opportunity",
            "body": {
                "Name": name,
                "StageName": "Qualification",
                "CloseDate": close_date,
                "AccountId": NORTHWIND_ACCOUNT,
                "OwnerId": user,
            },
        })
        return result.get("id", "")

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    # -- round 2 additions ------------------------------------------------
    def error(self, user: str, name: str, **arguments: Any) -> dict | None:
        """The error block of a call, or ``None`` if the call succeeded."""
        result = self.call(user, name, **arguments)
        if not result["isError"]:
            return None
        return result["structuredContent"]["error"]

    def query_error(self, user: str, soql: str) -> dict | None:
        return self.error(user, "soqlQuery", query=soql)

    def count(self, user: str, soql: str) -> Any:
        """``SELECT COUNT()`` as the surface returns it: ``[{'expr0': n}]``."""
        return self.ok(user, "soqlQuery", query=soql)

    def unchanged(self, before: tuple[str, int], why: str) -> None:
        """Assert the world and the ledger are exactly where ``before`` left them."""
        check(
            (self.digest(), len(self.effects())) == before,
            f"{why}: the call left state or ledger entries behind",
        )

    def mark(self) -> tuple[str, int]:
        return self.digest(), len(self.effects())

    def create(self, user: str, sobject: str, body: dict) -> str:
        result = self.ok(user, "createSobjectRecord",
                         **{"sobject-name": sobject, "body": body})
        return result.get("id", "")


#: Five Events, each placed a few hours from local midnight at a *different*
#: literal's boundary, so that every literal in the matrix has at least one
#: record that the two users must classify differently. ``ActivityDate`` (a
#: ``date`` field) is set to the UTC calendar date of the same instant, which is
#: what makes the Date/DateTime split observable on one record.
#:
#:   (subject, StartDateTime as a UTC instant, ActivityDate, which literal it straddles)
BOUNDARY_EVENTS = (
    ("boundary: month", "2026-08-01T05:00:00Z", "2026-08-01", "THIS_MONTH"),
    ("boundary: week", "2026-08-16T05:00:00Z", "2026-08-16", "THIS_WEEK"),
    ("boundary: lastn", "2026-08-10T04:00:00Z", "2026-08-10", "LAST_N_DAYS:7"),
    ("boundary: today", "2026-08-17T23:30:00Z", "2026-08-17", "TODAY"),
    ("boundary: fiscal", "2027-02-01T02:00:00Z", "2027-02-01", "NEXT_FISCAL_QUARTER"),
)

#: Records sitting *exactly* on a window edge. Without one, ``<`` and ``<=``
#: (and ``>`` and ``>=``) agree on every row in the world, so a closed-interval
#: implementation of ``<= TODAY`` passes the entire matrix above: nothing in the
#: seed, and none of :data:`BOUNDARY_EVENTS`, is stored at local midnight to the
#: second. Each instant below *is* one user's local midnight — the start or the
#: end of their ``TODAY`` — and the ``ActivityDate`` alongside it is the same
#: edge on the zone-free ``date`` column.
#:
#:   (subject, StartDateTime, ActivityDate, whose local midnight, which edge)
EDGE_EVENTS = (
    ("edge: la opens", "2026-08-17T07:00:00Z", "2026-08-17", MIKE, "low"),
    ("edge: la closes", "2026-08-18T07:00:00Z", "2026-08-18", MIKE, "high"),
    ("edge: london opens", "2026-08-16T23:00:00Z", "2026-08-17", SAM, "low"),
    ("edge: london closes", "2026-08-17T23:00:00Z", "2026-08-18", SAM, "high"),
)

#: What each operator must do with a record sitting exactly on the low edge and
#: exactly on the high edge of ``TODAY``. This is the half-open rule written out
#: once, per operator, as ``(inside when on the low edge, inside when on the
#: high edge)`` — the table an off-by-one lands in.
EDGE_TRUTH = {
    "=": (True, False),    # low <= t < high
    "!=": (False, True),   # the complement of it
    "<": (False, False),   # t < low: neither edge is before the window
    "<=": (True, False),   # t < high
    ">": (False, True),    # t >= high
    ">=": (True, True),    # t >= low
}

#: (sObject, field, data type). Both users can see records of all of these, and
#: the pair of Event fields is the Date/DateTime split on one object.
COMBOS = (
    ("Case", "CreatedDate", "datetime"),
    ("Event", "StartDateTime", "datetime"),
    ("Event", "ActivityDate", "date"),
    ("Task", "ActivityDate", "date"),
    ("Task", "CreatedDate", "datetime"),
    ("Opportunity", "CloseDate", "date"),
)

LITERALS = (
    "TODAY", "YESTERDAY", "TOMORROW",
    "THIS_WEEK", "LAST_WEEK", "NEXT_WEEK",
    "THIS_MONTH", "LAST_MONTH", "NEXT_MONTH",
    "LAST_N_DAYS:7", "LAST_N_DAYS:30", "NEXT_N_DAYS:7", "N_DAYS_AGO:2",
    "THIS_FISCAL_QUARTER", "LAST_FISCAL_QUARTER", "NEXT_FISCAL_QUARTER",
    "THIS_FISCAL_YEAR",
)


def expected_ids(population: Iterable[str], stored: dict[str, Any],
                 operator: str, low: str, high: str) -> list[str]:
    """The oracle's answer: which visible records satisfy ``field OP literal``.

    A date literal is a *window*, not a point, which is what makes the operators
    interesting: ``=`` is inside it, ``>`` is after the whole of it, ``<=`` is
    before its end. Null handling follows SOQL rather than SQL — a null field is
    never inside a window, and ``!=`` *does* return it (SOQL treats null as a
    value, which is the single most-often-mis-implemented rule in the language).
    """
    out = []
    for record_id in population:
        value = stored.get(record_id)
        if value is None:
            if operator in ("!=", "<>"):
                out.append(record_id)
            continue
        text = str(value)
        inside = low <= text < high
        if operator == "=":
            keep = inside
        elif operator in ("!=", "<>"):
            keep = not inside
        elif operator == "<":
            keep = text < low
        elif operator == "<=":
            keep = text < high
        elif operator == ">":
            keep = text >= high
        elif operator == ">=":
            keep = text >= low
        else:  # pragma: no cover - the sweep only uses the six above
            raise AssertionError(operator)
        if keep:
            out.append(record_id)
    # `ORDER BY Id ASC` is case-INsensitive on this surface (an 18-character
    # Salesforce id is case-insensitive by construction), with ties broken on
    # the raw id. Sorting the oracle's answer any other way would compare two
    # different orderings and blame the window arithmetic for it.
    return sorted(out, key=lambda record_id: (record_id.casefold(), record_id))


# ===========================================================================
# 1. The matrix
# ===========================================================================


def test_date_literal_windows_match_a_hand_computed_boundary() -> None:
    """(user × object/field × literal), every cell against an independent oracle."""
    world = World()

    # The constants this whole file computes from. If the seed moves, say so
    # here rather than silently asserting nothing downstream.
    for key, expected in (
        ("now", FROZEN_META_NOW),
        ("week_start_day", WEEK_START_DAY),
        ("fiscal_year_start_month", str(FISCAL_YEAR_START_MONTH)),
        ("time_zone", ZONES[MIKE]),
    ):
        check(dbkit.get_meta(world.conn, key) == expected,
              f"meta.{key} is {dbkit.get_meta(world.conn, key)!r}, "
              f"expected {expected!r} — every expectation in this file assumes it")
    for user in USERS:
        row = world.conn.execute(
            'SELECT "TimeZoneSidKey" AS tz FROM "sobj_User" WHERE "Id" = ?', (user,)
        ).fetchone()
        check(row is not None and row["tz"] == ZONES[user],
              f"{NAMES[user]}'s TimeZoneSidKey is not {ZONES[user]}")

    created = {}
    for subject, start, activity, _ in BOUNDARY_EVENTS:
        created[subject] = world.create_event(
            MIKE, subject, StartDateTime=start, ActivityDate=activity
        )
    boundary_ids = set(created.values())
    check(all(boundary_ids), "a boundary Event failed to create")
    check(
        boundary_ids <= set(world.visible(SAM, "Event")),
        "the boundary Events are not visible to both users, so nothing below "
        "compares like for like",
    )

    # The half-open edges. These join the matrix below (they are ordinary
    # Events on the shared Opportunity), and are then asserted by name, because
    # a matrix diff says "a set changed" where the edge cases need to say
    # "`<=` started including the end of the window".
    edges = {}
    for subject, start, activity, _, _ in EDGE_EVENTS:
        edges[subject] = world.create_event(
            MIKE, subject, StartDateTime=start, ActivityDate=activity
        )
    check(all(edges.values()), "an edge Event failed to create")
    check(
        set(edges.values()) <= set(world.visible(SAM, "Event")),
        "the edge Events are not visible to both users",
    )

    todays = {}
    for user in USERS:
        today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[user])).date()
        todays[user] = today
        for sobject, field, data_type in COMBOS:
            population = world.visible(user, sobject)
            stored = world.stored(sobject, field, data_type)
            for literal in LITERALS:
                low, high = bounds(literal, ZONES[user], data_type, today)
                expected = expected_ids(population, stored, "=", low, high)
                got = world.ids(
                    user,
                    f"SELECT Id FROM {sobject} "
                    f"WHERE {field} = {literal} ORDER BY Id",
                )
                check(
                    got == expected,
                    f"[{NAMES[user]}] {sobject}.{field} ({data_type}) = {literal}: "
                    f"got {got}, hand-computed [{low}, {high}) gives {expected}",
                )
            # A literal is a window, so every operator has to reckon with both
            # of its edges — and with nulls.
            for operator in ("!=", "<", "<=", ">", ">="):
                low, high = bounds("TODAY", ZONES[user], data_type, today)
                expected = expected_ids(population, stored, operator, low, high)
                got = world.ids(
                    user,
                    f"SELECT Id FROM {sobject} "
                    f"WHERE {field} {operator} TODAY ORDER BY Id",
                )
                check(
                    got == expected,
                    f"[{NAMES[user]}] {sobject}.{field} {operator} TODAY: got "
                    f"{got}, hand-computed against [{low}, {high}) gives "
                    f"{expected}",
                )

    # The half-open rule, at the two instants where it is the *only* thing that
    # can be observed: a record stored at exactly local midnight. Every operator
    # is asserted against both edges — EDGE_TRUTH is `[start, end)` written out
    # once. On the datetime column the edge belongs to one user (it is their
    # midnight); on the date column it is an edge for everyone, because a Date
    # has no zone.
    for subject, _, _, owner, which in EDGE_EVENTS:
        record = edges[subject]
        zone, today = ZONES[owner], todays[owner]
        for field, data_type, users in (
            ("StartDateTime", "datetime", (owner,)),
            ("ActivityDate", "date", USERS),
        ):
            low, high = bounds("TODAY", zone, data_type, today)
            edge_value = low if which == "low" else high
            stored = world.stored("Event", field, data_type).get(record)
            check(
                stored == edge_value,
                f"{subject!r} stores {field} = {stored!r}, which is not the "
                f"{which} edge of TODAY ([{low}, {high})) for "
                f"{NAMES[owner]} — every edge assertion below would then be "
                f"about an ordinary interior record and prove nothing",
            )
            for operator, verdicts in EDGE_TRUTH.items():
                wanted = verdicts[0] if which == "low" else verdicts[1]
                for who in users:
                    got = record in world.ids(
                        who,
                        f"SELECT Id FROM Event WHERE {field} {operator} TODAY "
                        f"ORDER BY Id",
                    )
                    check(
                        got == wanted,
                        f"[{NAMES[who]}] a record stored at exactly the {which} "
                        f"edge of TODAY ({subject!r}, {field}={edge_value}) was "
                        f"{'excluded from' if wanted else 'returned by'} "
                        f"`{field} {operator} TODAY` — the window is half-open "
                        f"[start, end), so it must be "
                        f"{'inside' if wanted else 'outside'}",
                    )

    # SOQL treats null as a value: `Field != <anything>` returns the rows where
    # Field is null. The explicit-datetime path does; the date-literal path does
    # not, so the two spellings of one predicate disagree. Asserted here as well
    # as in the sweep above because a bare "got != expected" line does not say
    # *which* of the two paths is wrong.
    null_row = EVENT_OFFSITE  # the one Event with no StartDateTime
    check(
        null_row in world.ids(
            MIKE, "SELECT Id FROM Event WHERE StartDateTime != "
                  "2026-08-17T21:00:00Z ORDER BY Id"),
        "a null datetime must satisfy `!=` against an explicit value (SOQL "
        "treats null as a value, unlike SQL)",
    )
    check(
        null_row in world.ids(
            MIKE, "SELECT Id FROM Event WHERE StartDateTime != TODAY ORDER BY Id"),
        "IMPLEMENTATION BUG (see the suite's return value, not a test bug): "
        "`StartDateTime != TODAY` drops the row whose StartDateTime is null, "
        "while `StartDateTime != 2026-08-17T21:00:00Z` keeps it. "
        "recurrence.compare_to_range() returns False for None on every "
        "operator, so the date-literal path silently uses SQL's three-valued "
        "logic while the rest of the evaluator uses SOQL's null-as-a-value "
        "rule. Two spellings of one predicate must not disagree.",
    )

    check(todays[MIKE] == date(2026, 8, 17) and todays[SAM] == date(2026, 8, 17),
          "the frozen instant is not the same calendar day for both users, "
          "which would make the comparisons below test the wrong thing")

    # The headline, with the ids spelled out rather than "they differ".
    def event_ids(user: str, field: str, literal: str) -> set[str]:
        query = f"SELECT Id FROM Event WHERE {field} = {literal} ORDER BY Id"
        return set(world.ids(user, query)) & boundary_ids

    for subject, _, _, literal in BOUNDARY_EVENTS:
        record = created[subject]
        mike_set = event_ids(MIKE, "StartDateTime", literal)
        sam_set = event_ids(SAM, "StartDateTime", literal)
        check(
            mike_set != sam_set,
            f"{literal} selected the same rows for both zones even with a "
            f"record ({subject}) placed hours from local midnight",
        )
        check(
            (record in mike_set) != (record in sam_set),
            f"{subject!r} ({literal}) should fall on one side for Los Angeles "
            f"and the other for London; mike={sorted(mike_set)} "
            f"sam={sorted(sam_set)}",
        )
        # …and the same literal against the date field is zone-free.
        check(
            event_ids(MIKE, "ActivityDate", literal)
            == event_ids(SAM, "ActivityDate", literal),
            f"{literal} on the date field ActivityDate differed between zones; "
            f"a Date has no timezone",
        )

    # The seed's own two traps, by id.
    check(
        world.ids(MIKE, "SELECT Id FROM Case WHERE CreatedDate = TODAY") == []
        and world.ids(SAM, "SELECT Id FROM Case WHERE CreatedDate = TODAY")
        == [CASE_LATENCY],
        "TRAP 9a: the 03:15Z case is yesterday in Los Angeles and today in London",
    )
    check(
        world.ids(MIKE, "SELECT Id FROM Case WHERE CreatedDate = THIS_WEEK "
                        "ORDER BY Id") == [CASE_LATENCY]
        and world.ids(SAM, "SELECT Id FROM Case WHERE CreatedDate = THIS_WEEK "
                           "ORDER BY Id") == sorted([CASE_LATENCY, CASE_ONBOARD]),
        "TRAP 9b: the 01:00Z Sunday case is last week in Los Angeles "
        "(Saturday 18:00) and this week in London (02:00)",
    )

    # SOQL is case-insensitive and a date literal is no exception: an agent that
    # writes `today` must get exactly what `TODAY` gives, not a refusal and not
    # a different window. Compared against the uppercase answer rather than a
    # fixed list — with a non-vacuity guard, because two empty answers agree.
    for spelling, canonical in (
        ("today", "TODAY"),
        ("Today", "TODAY"),
        ("last_n_days:30", "LAST_N_DAYS:30"),
        ("This_Fiscal_Quarter", "THIS_FISCAL_QUARTER"),
    ):
        for user in USERS:
            query = ("SELECT Id FROM Event WHERE StartDateTime = %s ORDER BY Id")
            wanted = world.ids(user, query % canonical)
            check(wanted != [],
                  f"[{NAMES[user]}] {canonical} selects nothing, so comparing "
                  f"{spelling!r} against it proves nothing")
            check(world.ids(user, query % spelling) == wanted,
                  f"[{NAMES[user]}] the date literal {spelling!r} did not "
                  f"answer as {canonical} does ({wanted}); SOQL is "
                  f"case-insensitive")


# ===========================================================================
# 2. getUserInfo must agree with the literals
# ===========================================================================


def test_getUserInfo_agrees_with_what_the_date_literals_did() -> None:
    """An agent that reads the clock and computes by hand must get the same rows."""
    world = World()
    for subject, start, activity, _ in BOUNDARY_EVENTS:
        world.create_event(MIKE, subject, StartDateTime=start, ActivityDate=activity)

    # Probes, one per (object × literal) cell that the seed leaves empty. Two
    # empty answers agree with each other, so an unprobed cell asserts nothing:
    # before these existed, 19 of this test's 48 cells compared [] with [] —
    # including every Opportunity cell but one. 12:00Z is mid-morning in Los
    # Angeles and mid-afternoon in London, so a probe lands on the same local
    # day for both users and cannot itself be a zone trap.
    for day in ("2026-08-17", "2026-08-16", "2026-08-10", "2026-11-15"):
        world.create_event(MIKE, f"probe {day}",
                           StartDateTime=f"{day}T12:00:00Z", ActivityDate=day)
        world.create_task(MIKE, f"probe {day}", day)
        world.create_opportunity(MIKE, f"probe {day}", day)

    #: (sObject, field, literal) -> every id either spelling ever returned.
    #: Checked for emptiness at the end, so a cell that stops discriminating
    #: says so instead of passing quietly.
    covered: dict[tuple[str, str, str], set[str]] = {}
    #: Cells no record can occupy: ``CreatedDate`` is system-set to the frozen
    #: instant, and neither user's profile grants create on Case — so a Case can
    #: exist in no window other than the ones the seed already put it in.
    IMPOSSIBLE = {
        ("Case", "CreatedDate", "NEXT_FISCAL_QUARTER"),
    }

    instants = {}
    for user in USERS:
        identity = world.ok(user, "getUserInfo")
        local = datetime.fromisoformat(identity["localTime"])
        check(local.tzinfo is not None,
              f"[{NAMES[user]}] localTime {identity['localTime']!r} carries no "
              f"offset, so an agent cannot convert it")
        instants[user] = local.astimezone(timezone.utc)
        check(instants[user] == FROZEN_UTC,
              f"[{NAMES[user]}] localTime is not the frozen instant: "
              f"{identity['localTime']}")

        # The reported zone must be the one the offset came from — a correct
        # instant with the wrong zone name would still mislead every hand
        # computation the agent makes afterwards.
        zone = ZoneInfo(identity["timeZone"])
        check(local.utcoffset() == FROZEN_UTC.astimezone(zone).utcoffset(),
              f"[{NAMES[user]}] timeZone {identity['timeZone']!r} does not "
              f"explain the offset in {identity['localTime']!r}")
        check(identity["timeZone"] == ZONES[user],
              f"[{NAMES[user]}] getUserInfo reported {identity['timeZone']!r}")

        # Now be the agent: take the reported local date and zone, compute the
        # window by hand, and ask for it with explicit bounds.
        today = local.date()
        for literal in ("TODAY", "YESTERDAY", "THIS_WEEK", "THIS_MONTH",
                        "LAST_N_DAYS:7", "NEXT_FISCAL_QUARTER"):
            for sobject, field, data_type in (
                ("Case", "CreatedDate", "datetime"),
                ("Event", "StartDateTime", "datetime"),
                ("Task", "ActivityDate", "date"),
                ("Opportunity", "CloseDate", "date"),
            ):
                low, high = bounds(literal, identity["timeZone"], data_type, today)
                by_hand = world.ids(
                    user,
                    # Both bounds are already in the exact form SOQL wants:
                    # `2026-08-17` for a Date, `2026-08-17T07:00:00Z` for a
                    # DateTime. That is the whole point — the agent can only
                    # write the second one if it knows its own zone.
                    f"SELECT Id FROM {sobject} WHERE {field} >= {low} "
                    f"AND {field} < {high} ORDER BY Id",
                )
                by_literal = world.ids(
                    user,
                    f"SELECT Id FROM {sobject} WHERE {field} = {literal} "
                    f"ORDER BY Id",
                )
                check(
                    by_hand == by_literal,
                    f"[{NAMES[user]}] {sobject}.{field} {literal}: the range an "
                    f"agent computes from getUserInfo "
                    f"([{low}, {high})) returns {by_hand} but the literal "
                    f"returns {by_literal} — the identity tool is lying to it",
                )
                covered.setdefault((sobject, field, literal), set()).update(
                    by_hand + by_literal
                )

    # Every cell must have had something in it for at least one of the two
    # users. This is the assertion that keeps the loop above honest: `[] == []`
    # is true for a correct implementation and for one that never resolves a
    # literal at all.
    for cell, ids in sorted(covered.items()):
        if cell in IMPOSSIBLE:
            check(ids == set(),
                  f"{cell} was listed as unreachable but returned {sorted(ids)} "
                  f"— remove it from IMPOSSIBLE, it is testing something now")
            continue
        check(ids != set(),
              f"{cell[0]}.{cell[1]} = {cell[2]} matched no record for either "
              f"user, so comparing the hand-computed range with the literal "
              f"compared [] with [] — add a probe record for it")

    check(instants[MIKE] == instants[SAM],
          "the two users are not on the same frozen instant")
    mike_wall = world.ok(MIKE, "getUserInfo")["localTime"][:19]
    sam_wall = world.ok(SAM, "getUserInfo")["localTime"][:19]
    check(mike_wall == "2026-08-17T09:00:00" and sam_wall == "2026-08-17T17:00:00",
          f"the same instant did not render as 09:00 / 17:00 wall clock: "
          f"{mike_wall} / {sam_wall}")


# ===========================================================================
# 3. Naive writes, and the Date/DateTime split
# ===========================================================================


def test_naive_datetime_writes_are_utc_and_land_in_each_users_day() -> None:
    """A naive ISO datetime is UTC on the way in — not the writer's local time."""
    world = World()
    # Three spellings of one instant. If naive were read as the writer's local
    # time, the first would be 06:30Z the next day and the three would diverge.
    same_instant = {
        "naive": "2026-08-17T23:30:00",
        "zulu": "2026-08-17T23:30:00Z",
        "offset": "2026-08-17T16:30:00-07:00",
    }
    created = {
        label: world.create_event(MIKE, f"utc rule: {label}",
                                  StartDateTime=value, ActivityDate="2026-08-18")
        for label, value in same_instant.items()
    }
    check(all(created.values()), "an Event with a naive StartDateTime was refused")

    for label, record_id in created.items():
        row = world.conn.execute(
            'SELECT "StartDateTime" AS rendered, "_utc_StartDateTime" AS utc '
            'FROM "sobj_Event" WHERE "Id" = ?', (record_id,)
        ).fetchone()
        check(row["utc"] == "2026-08-17T23:30:00Z",
              f"{label} stored {row['utc']!r}, not the UTC instant")
        check(row["rendered"] == "2026-08-17T23:30:00.000+0000",
              f"{label} renders as {row['rendered']!r}")
        check(row["rendered"] != "2026-08-18T06:30:00.000+0000",
              f"{label}: a naive datetime was read as the writer's local time")

    # Rendering is UTC for everyone; only the *windowing* is per-user.
    for user in USERS:
        for label, record_id in created.items():
            rows = world.ok(
                user, "soqlQuery",
                query=f"SELECT Id, StartDateTime, ActivityDate FROM Event "
                      f"WHERE Id = '{record_id}'",
            )
            check(len(rows) == 1
                  and rows[0]["StartDateTime"] == "2026-08-17T23:30:00.000+0000",
                  f"[{NAMES[user]}] {label} read back as "
                  f"{rows[0].get('StartDateTime') if rows else None}")

    ours = set(created.values())

    def matched(user: str, field: str, literal: str) -> set[str]:
        query = f"SELECT Id FROM Event WHERE {field} = {literal} ORDER BY Id"
        return set(world.ids(user, query)) & ours

    # 23:30Z is 16:30 today in Los Angeles and 00:30 tomorrow in London.
    check(matched(MIKE, "StartDateTime", "TODAY") == ours,
          "23:30Z is 16:30 local for the Los Angeles user: TODAY")
    check(matched(MIKE, "StartDateTime", "TOMORROW") == set(),
          "23:30Z must not be tomorrow for the Los Angeles user")
    check(matched(SAM, "StartDateTime", "TOMORROW") == ours,
          "23:30Z is 00:30 the next day for the London user: TOMORROW")
    check(matched(SAM, "StartDateTime", "TODAY") == set(),
          "23:30Z must not be today for the London user")
    # The Date field written in the same body is bare wall clock: same answer
    # for both, and it is *not* dragged across a day by either zone.
    for user in USERS:
        check(matched(user, "ActivityDate", "TOMORROW") == ours,
              f"[{NAMES[user]}] a Date field must be zone-free: 2026-08-18 is "
              f"TOMORROW for everyone")
        check(matched(user, "ActivityDate", "TODAY") == set(),
              f"[{NAMES[user]}] a Date field was shifted by a timezone")

    # The agent's own conversion must land on the side the server chose.
    for user, expected_day in ((MIKE, date(2026, 8, 17)), (SAM, date(2026, 8, 18))):
        identity = world.ok(user, "getUserInfo")
        stored = datetime(2026, 8, 17, 23, 30, tzinfo=timezone.utc)
        local_day = stored.astimezone(ZoneInfo(identity["timeZone"])).date()
        check(local_day == expected_day,
              f"[{NAMES[user]}] converting the returned UTC instant with the "
              f"returned timeZone gives {local_day}, but the literal put it on "
              f"{expected_day}")

    # A malformed datetime is refused, and leaves neither row nor ledger entry.
    before_digest, before_effects = world.digest(), len(world.effects())
    result = world.call(MIKE, "createSobjectRecord", **{
        "sobject-name": "Event",
        "body": {"Subject": "bad clock", "OwnerId": MIKE,
                 "WhatId": NORTHWIND_OPP, "StartDateTime": "2026-08-17T25:61:00"},
    })
    check(result["isError"], "an impossible datetime was accepted")
    error = result["structuredContent"].get("error", {})
    check(error.get("status") != "INTERNAL",
          "an impossible datetime raised INTERNAL")
    # Named, because "some error happened" would also pass if the write were
    # refused for the wrong reason (a missing field, a permission check) and the
    # clock parsing had never been reached at all.
    check(error.get("errorCode") == "MALFORMED_QUERY"
          and "25:61" in str(error.get("message")),
          f"an impossible datetime should be refused as MALFORMED_QUERY naming "
          f"the value; got {error.get('errorCode')}: {error.get('message')!r}")
    check(world.digest() == before_digest and len(world.effects()) == before_effects,
          "a refused datetime write left state or ledger entries behind")


# ===========================================================================
# 4. Fiscal is not calendar
# ===========================================================================


def test_fiscal_literals_are_not_calendar_quarters() -> None:
    """February fiscal year: a calendar-quarter implementation is wrong, not empty."""
    world = World()
    check(dbkit.get_meta(world.conn, "fiscal_year_start_month")
          == str(FISCAL_YEAR_START_MONTH),
          "the org's fiscal year no longer starts in February, so this test "
          "cannot distinguish fiscal from calendar quarters")

    # CloseDate is a Date field, so these are zone-free by construction and the
    # only thing under test is where the quarter boundaries fall.
    placed = {
        "calendar-only": world.create_opportunity(MIKE, "fiscal probe A", "2026-07-15"),
        "fiscal-only": world.create_opportunity(MIKE, "fiscal probe B", "2026-10-15"),
        "next-fiscal": world.create_opportunity(MIKE, "fiscal probe C", "2027-01-15"),
        "calendar-year": world.create_opportunity(MIKE, "fiscal probe D",
                                                  "2026-01-15"),
    }
    check(all(placed.values()), "a fiscal probe Opportunity failed to create")

    today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[MIKE])).date()
    population = world.visible(MIKE, "Opportunity")
    stored = world.stored("Opportunity", "CloseDate", "date")
    answers: dict[str, list[str]] = {}
    for literal in ("THIS_QUARTER", "LAST_QUARTER", "NEXT_QUARTER",
                    "THIS_FISCAL_QUARTER", "LAST_FISCAL_QUARTER",
                    "NEXT_FISCAL_QUARTER", "N_FISCAL_QUARTERS_AGO:2",
                    "THIS_YEAR", "THIS_FISCAL_YEAR", "LAST_FISCAL_YEAR"):
        low, high = bounds(literal, ZONES[MIKE], "date", today)
        expected = expected_ids(population, stored, "=", low, high)
        got = world.ids(
            MIKE, f"SELECT Id FROM Opportunity WHERE CloseDate = {literal} "
                  f"ORDER BY Id")
        answers[literal] = got
        check(got == expected,
              f"Opportunity.CloseDate = {literal}: got {got}, hand-computed "
              f"[{low}, {high}) gives {expected}")

    # Named, so a regression says *which* boundary moved rather than "a set
    # changed". Fiscal quarters here run Feb–Apr, May–Jul, Aug–Oct, Nov–Jan.
    check(placed["calendar-only"] in answers["THIS_QUARTER"]
          and placed["calendar-only"] not in answers["THIS_FISCAL_QUARTER"],
          "2026-07-15 is in the calendar quarter (Jul–Sep) but not the fiscal "
          "one (Aug–Oct)")
    check(placed["fiscal-only"] in answers["THIS_FISCAL_QUARTER"]
          and placed["fiscal-only"] not in answers["THIS_QUARTER"],
          "2026-10-15 is in the fiscal quarter (Aug–Oct) but not the calendar "
          "one (Jul–Sep)")
    check(answers["NEXT_QUARTER"] == [placed["fiscal-only"]],
          f"NEXT_QUARTER should be [2026-10-01, 2027-01-01): "
          f"{answers['NEXT_QUARTER']}")
    check(answers["NEXT_FISCAL_QUARTER"] == [placed["next-fiscal"]],
          f"NEXT_FISCAL_QUARTER should be [2026-11-01, 2027-02-01): "
          f"{answers['NEXT_FISCAL_QUARTER']}")
    check(answers["NEXT_QUARTER"] != answers["NEXT_FISCAL_QUARTER"],
          "NEXT_FISCAL_QUARTER is silently a calendar quarter")
    check(placed["calendar-year"] in answers["THIS_YEAR"]
          and placed["calendar-year"] in answers["LAST_FISCAL_YEAR"],
          "2026-01-15 is this calendar year but the previous fiscal year "
          "(which ran Feb 2025 – Feb 2026)")
    check(placed["next-fiscal"] in answers["THIS_FISCAL_YEAR"]
          and placed["next-fiscal"] not in answers["THIS_YEAR"],
          "2027-01-15 is still inside fiscal 2026 (Feb 2026 – Feb 2027)")

    # A fiscal boundary is a *local* boundary too: the same fiscal literal on a
    # datetime column has to move with the user's zone.
    boundary = world.create_event(MIKE, "fiscal boundary",
                                  StartDateTime="2027-02-01T02:00:00Z",
                                  ActivityDate="2027-02-01")
    in_next = {
        user: boundary in world.ids(
            user, "SELECT Id FROM Event WHERE StartDateTime = "
                  "NEXT_FISCAL_QUARTER ORDER BY Id")
        for user in USERS
    }
    check(in_next[MIKE] and not in_next[SAM],
          "2027-02-01T02:00Z is 2027-01-31 18:00 in Los Angeles (inside the "
          "fiscal quarter that ends 2027-02-01) and 02:00 on 2027-02-01 in "
          f"London (outside): {in_next}")

    # The refusals, by name. A literal this evaluator does not know must never
    # be treated as a string or as "now-ish" — an empty result would look like a
    # legitimate answer.
    world.refuse(MIKE, "SELECT Id FROM Opportunity WHERE CloseDate = "
                       "NEXT_FISCAL_FORTNIGHT", "an unknown date literal")
    world.refuse(MIKE, "SELECT Id FROM Opportunity WHERE CloseDate = "
                       "THIS_FISCAL_QUARTER:2", "a fixed literal given an argument")
    world.refuse(MIKE, "SELECT Id FROM Opportunity WHERE CloseDate = "
                       "LAST_N_FISCAL_QUARTERS", "an N literal with no argument")
    world.refuse(MIKE, "SELECT Id FROM Opportunity WHERE CloseDate = "
                       "LAST_N_DAYS:0", "an N literal with a non-positive argument")
    world.refuse(MIKE, "SELECT Id FROM Opportunity WHERE Name = TODAY",
                 "a date literal compared with a text field")
    world.refuse(MIKE, "SELECT Id FROM Opportunity WHERE CloseDate = TODAY:",
                 "a truncated N literal")
    # …and the same misspelling against a *text* field, which is the spelling
    # that catches "unknown identifier quietly becomes a string literal". Every
    # probe above compares against a Date column, where a string would still be
    # refused by the type check one layer further in — so they all pass against
    # an evaluator that has stopped refusing unknown identifiers at all.
    world.refuse(MIKE, "SELECT Id FROM Opportunity WHERE Name = "
                       "NEXT_FISCAL_FORTNIGHT",
                 "an unknown date literal against a text field")
    world.refuse(MIKE, "SELECT Id FROM Opportunity WHERE StageName = "
                       "LAST_N_DAYS:7",
                 "an N literal against a picklist field")


# ===========================================================================
# 5. The frozen clock, paired with a zone
# ===========================================================================


SCRIPT = (
    (MIKE, "getUserInfo", {}),
    (SAM, "getUserInfo", {}),
    (MIKE, "soqlQuery", {"query": "SELECT Id, CreatedDate FROM Case "
                                  "WHERE CreatedDate = THIS_WEEK ORDER BY Id"}),
    (SAM, "soqlQuery", {"query": "SELECT Id, CreatedDate FROM Case "
                                 "WHERE CreatedDate = THIS_WEEK ORDER BY Id"}),
    (MIKE, "soqlQuery", {"query": "SELECT Id FROM Opportunity "
                                  "WHERE CloseDate = NEXT_FISCAL_QUARTER "
                                  "ORDER BY Id"}),
    (MIKE, "soqlQuery", {"query": "SELECT COUNT() FROM Task "
                                  "WHERE ActivityDate = LAST_N_DAYS:30"}),
)


def run_script(world: World) -> list[str]:
    """The script, as the agent sees it: raw response text, byte for byte."""
    transcript = []
    for user, tool, arguments in SCRIPT:
        result = world.call(user, tool, **arguments)
        transcript.append(result["content"][0]["text"])
    record_id = world.create_event(MIKE, "determinism",
                                   StartDateTime="2026-08-18T00:30:00",
                                   ActivityDate="2026-08-18")
    transcript.append(record_id)
    transcript.append(json.dumps(
        world.ok(MIKE, "soqlQuery",
                 query=f"SELECT Id, CreatedDate, StartDateTime FROM Event "
                       f"WHERE Id = '{record_id}'"),
        sort_keys=True))
    return transcript


def test_frozen_clock_and_user_zone_make_two_runs_byte_identical() -> None:
    """Same frozen instant, same zones, same script -> the same bytes."""
    first, second = World(), World()
    transcript_one, transcript_two = run_script(first), run_script(second)
    check(transcript_one == transcript_two,
          "two runs at the same frozen instant were not byte-identical:\n  "
          + "\n  ".join(
              f"{a!r} != {b!r}"
              for a, b in zip(transcript_one, transcript_two) if a != b
          ))
    check(first.digest() == second.digest(),
          "two identical runs ended in different world states")

    # Repeating a call inside one episode must not move either.
    for user, tool, arguments in SCRIPT:
        again = first.call(user, tool, **arguments)["content"][0]["text"]
        original = transcript_one[[
            (u, t, json.dumps(a, sort_keys=True)) for u, t, a in SCRIPT
        ].index((user, tool, json.dumps(arguments, sort_keys=True)))]
        check(again == original,
              f"[{NAMES[user]}] {tool} answered differently on a second call")

    # The clock does not advance across calls, or across a write.
    check(first.ok(MIKE, "getUserInfo")["localTime"]
          == second.ok(MIKE, "getUserInfo")["localTime"],
          "getUserInfo drifted between episodes")
    stamps = {
        row["CreatedDate"]
        for row in first.ok(MIKE, "soqlQuery",
                            query="SELECT Id, CreatedDate FROM Event "
                                  "WHERE Subject = 'determinism'")
    }
    check(stamps == {"2026-08-17T16:00:00.000+0000"},
          f"a record written after several calls did not carry the frozen "
          f"instant: {stamps}")
    check(dbkit.get_meta(first.conn, "now") == FROZEN_META_NOW,
          "meta.now moved during the episode")

    # The clock is *paired with a zone*, and the pairing is per user, not per
    # org: one meta.now, two different answers to "what day is it".
    check(dbkit.get_meta(first.conn, "time_zone") == ZONES[MIKE],
          "meta.time_zone is not the primary user's zone")
    same_query = "SELECT Id FROM Case WHERE CreatedDate = TODAY ORDER BY Id"
    mike_today, sam_today = first.ids(MIKE, same_query), first.ids(SAM, same_query)
    # Spelled out rather than `!=`: two *wrong* answers also differ, and the
    # 03:15Z case is the one record whose day depends on who is asking.
    check(mike_today == [] and sam_today == [CASE_LATENCY],
          f"the frozen clock is not paired with a per-user zone: at one instant "
          f"the 03:15Z case is yesterday in Los Angeles and today in London, so "
          f"TODAY must give [] and [{CASE_LATENCY}] — got {mike_today} and "
          f"{sam_today}")


# ###########################################################################
#
#  ROUND 2 — the same mechanisms, from the angles that were not covered
#
#  Round 1 found one confirmed implementation bug: `compare_to_range()` in
#  ``service/recurrence.py`` short-circuited ``if value is None: return False``
#  before it looked at the operator, so a null field failed ``!= TODAY`` while
#  satisfying ``!= <explicit instant>`` and ``NOT IN (TODAY)`` — three spellings
#  of one predicate, two answers. That is now fixed, and test 6 below is its
#  regression test, widened from "the one null Event" to *every* spelling of
#  "not today" against *every* null time field for *both* users, with
#  ``SELECT COUNT()`` cross-checked against the row list because the aggregate
#  path runs the same evaluator.
#
#  The bug's shape is what the other nine tests hunt. It was not really a null
#  bug: it was a **query-level fact decided per row**. Everything below probes
#  that class somewhere else —
#
#    7. the same "decided per row" mistake for *refusals*: an unsupported
#       construct that is only rejected when a row reaches it is not rejected at
#       all when an AND short-circuits first, or when the caller can see no
#       rows — one query, two answers, depending on the data.
#    8. the same evaluator handed hostile *arguments* to the literal it already
#       parses: an ``:n`` big enough to overflow the calendar must be refused,
#       not raised as INTERNAL.
#    9. the literal table drained: 23 fixed and 21 relative names, of which the
#       round-1 matrix exercised 12. Untested arithmetic is where the next
#       off-by-one lives.
#   10. the *other* clause that has to know SOQL's null rule — ``ORDER BY``
#       (NULLS FIRST/LAST) — plus the guarantee that ordering is on the stored
#       instant and is therefore zone-free while windowing is not.
#   11. the write path pushing a record across local midnight, and the two ways
#       to clear a time field (``null`` and ``''``), read back through the
#       literals.
#   12. the frozen clock on the *write* side: stamps, ledger rows and the
#       Recycle Bin deadline, including automation-caused rows.
#   13. deleted records must leave every window, and the bin's 15 days are
#       measured from the frozen clock.
#   14. the three read tools that carry timestamps but take no literal
#       (``getRelatedRecords``, ``listRecentSobjectRecords``, ``find``): the
#       rendering must be identical to ``soqlQuery``'s and identical for both
#       users, because only the *windowing* is per-user.
#   15. ``getObjectSchema`` must declare the same date/datetime split the
#       literals actually used — an agent that plans a window from a lie gets
#       the wrong day.
#
# ###########################################################################


# ---------------------------------------------------------------------------
# 6. Null time fields: every spelling of "not today" must agree
# ---------------------------------------------------------------------------

#: Four spellings of one predicate. SOQL treats null as a value, so all four
#: return a row whose field is null — and, much more importantly, all four
#: return the *same* rows as each other.
NOT_TODAY = (
    "{f} != TODAY",
    "{f} <> TODAY",
    "{f} NOT IN (TODAY)",
    "NOT ({f} = TODAY)",
)
#: …and their complements, which must return exactly the rest of the population.
IS_TODAY = (
    "{f} = TODAY",
    "{f} IN (TODAY)",
    "NOT ({f} != TODAY)",
)


def test_a_null_time_field_answers_every_spelling_of_not_today_alike() -> None:
    """Regression for the round-1 bug, drained over spellings × fields × users."""
    world = World()

    # A record with no time fields at all, hung off the shared Opportunity so
    # that *both* users can see it — the seed's null Event is visible to Mike
    # only, which is why round 1 could only test this for one user.
    blank = world.create_event(MIKE, "no clock at all")
    blank_task = world.create(MIKE, "Task", {
        "Subject": "no due date", "Status": "Not Started",
        "WhatId": NORTHWIND_OPP, "OwnerId": MIKE,
    })
    # A second route into the same state: a field cleared by an update rather
    # than never set. `null` and `''` are two spellings of "clear it".
    cleared = world.create_event(MIKE, "cleared by update",
                                 StartDateTime="2026-08-17T20:00:00Z",
                                 ActivityDate="2026-08-17")
    world.ok(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": cleared,
        "body": {"StartDateTime": None, "ActivityDate": ""},
    })
    # And a populated neighbour, so the positive spellings are not vacuous.
    world.create_event(MIKE, "today at noon", StartDateTime="2026-08-17T19:00:00Z",
                       ActivityDate="2026-08-17")

    #: (sObject, field, type, an explicit value of that type) -> the records
    #: this test *made* null. The seed's own null Event is visible to Mike only,
    #: so the full null set is per-user and read from the state layer below;
    #: these are the ones that must be in it for either user.
    nulls = {
        ("Event", "StartDateTime", "datetime", "2026-08-17T21:00:00Z"):
            {blank, cleared},
        ("Event", "ActivityDate", "date", "2026-08-17"): {blank, cleared},
        ("Task", "ActivityDate", "date", "2026-08-17"): {blank_task},
    }

    for user in USERS:
        for (sobject, field, data_type, explicit), made_null in nulls.items():
            population = set(world.visible(user, sobject))
            check(made_null <= population,
                  f"[{NAMES[user]}] the null {sobject}.{field} records "
                  f"{sorted(made_null)} are not visible, so this cell "
                  f"proves nothing")
            stored = world.stored(sobject, field, data_type)
            expected_nulls = {rid for rid in population if stored.get(rid) is None}
            check(made_null <= expected_nulls,
                  f"[{NAMES[user]}] {sorted(made_null - expected_nulls)} still "
                  f"hold a {sobject}.{field} — `null` and `''` must both clear "
                  f"a time field")

            answers: dict[str, list[str]] = {}
            for template in NOT_TODAY + IS_TODAY:
                clause = template.format(f=field)
                rows = world.ids(
                    user, f"SELECT Id FROM {sobject} WHERE {clause} ORDER BY Id")
                answers[template] = rows
                # The aggregate path runs the same evaluator; if it disagreed,
                # an agent counting and an agent listing would see two worlds.
                total = world.count(
                    user, f"SELECT COUNT() FROM {sobject} WHERE {clause}")
                check(total == [{"expr0": len(rows)}],
                      f"[{NAMES[user]}] COUNT() of `{clause}` is {total} but the "
                      f"row list has {len(rows)} entries")

            negative = [answers[t] for t in NOT_TODAY]
            positive = [answers[t] for t in IS_TODAY]
            check(all(rows == negative[0] for rows in negative),
                  f"[{NAMES[user]}] {sobject}.{field}: the four spellings of "
                  f"'not today' disagree — "
                  + "; ".join(f"{t.format(f=field)} -> {answers[t]}"
                              for t in NOT_TODAY))
            check(all(rows == positive[0] for rows in positive),
                  f"[{NAMES[user]}] {sobject}.{field}: the three spellings of "
                  f"'today' disagree — "
                  + "; ".join(f"{t.format(f=field)} -> {answers[t]}"
                              for t in IS_TODAY))
            check(expected_nulls <= set(negative[0]),
                  f"[{NAMES[user]}] {sobject}.{field} != TODAY dropped the null "
                  f"rows {sorted(expected_nulls - set(negative[0]))}; SOQL "
                  f"treats null as a value, and the explicit-value path in this "
                  f"same evaluator does")
            check(not (expected_nulls & set(positive[0])),
                  f"[{NAMES[user]}] {sobject}.{field} = TODAY returned a null row")
            check(set(negative[0]) | set(positive[0]) == population
                  and not (set(negative[0]) & set(positive[0])),
                  f"[{NAMES[user]}] {sobject}.{field}: `= TODAY` and `!= TODAY` "
                  f"do not partition the {len(population)} visible rows "
                  f"({len(positive[0])} + {len(negative[0])})")

            # The pairing the bug broke: the *explicit-value* spellings, which
            # went through a different branch of the evaluator and kept the null
            # rows all along, and the null keyword itself.
            def rows_for(clause: str) -> set[str]:
                return set(world.ids(
                    user, f"SELECT Id FROM {sobject} WHERE {clause} ORDER BY Id"))

            for clause, why in (
                (f"{field} != {explicit}", "an explicit value"),
                (f"{field} NOT IN ({explicit})", "an explicit NOT IN"),
                (f"{field} NOT IN (TODAY, YESTERDAY)", "a two-item NOT IN"),
            ):
                check(expected_nulls <= rows_for(clause),
                      f"[{NAMES[user]}] `{clause}` dropped the null rows "
                      f"{sorted(expected_nulls)}; every spelling of 'not this' "
                      f"keeps them, date literal or not")
            check(rows_for(f"{field} = null") == expected_nulls,
                  f"[{NAMES[user]}] `{field} = null` did not return exactly "
                  f"{sorted(expected_nulls)}")
            check(rows_for(f"{field} != null") == population - expected_nulls,
                  f"[{NAMES[user]}] `{field} != null` did not return exactly "
                  f"the non-null rows")


# ---------------------------------------------------------------------------
# 7. A refusal is a property of the query, not of the rows
# ---------------------------------------------------------------------------

#: (sObject, the invalid predicate, an always-false predicate on the same
#: object, whether the verdict may legitimately differ between users, why).
#:
#: Every predicate here is invalid *as written*: no row can make it meaningful.
#: The always-false partner exists to put a satisfiable-looking conjunct in
#: front of it, which is how a per-row check gets skipped.
QUERY_LEVEL_INVALID = (
    ("Event", "StartDateTime LIKE TODAY", "Subject = 'zzz nothing zzz'", False,
     "LIKE applied to a date literal"),
    ("Opportunity", "CloseDate = LAST_N_DAYS:0", "Name = 'zzz nothing zzz'", False,
     "an N literal with a non-positive argument"),
    ("Opportunity", "Name = TODAY", "Name = 'zzz nothing zzz'", False,
     "a date literal compared with a text field"),
    ("Opportunity", "StageName = LAST_N_DAYS:7", "Name = 'zzz nothing zzz'", False,
     "an N literal compared with a picklist field"),
    ("Event", "Subject > null", "Subject = 'zzz nothing zzz'", False,
     "an ordering operator applied to null"),
    ("Lead", "CreatedDate LIKE TODAY", "LastName = 'zzz nothing zzz'", False,
     "LIKE on a date field, asked by a user who can see no Leads at all"),
    ("Case", "Internal_Notes__c = TODAY", "Subject = 'zzz nothing zzz'", True,
     "a field-level-secured field: INVALID_FIELD for Mike (indistinguishable "
     "from a field that does not exist) and a type refusal for Sam, who can "
     "read it"),
)


def test_a_refusal_must_not_depend_on_which_rows_the_caller_can_see() -> None:
    """Whether a query is legal is a fact about the query. Six framings agree."""
    world = World()
    codes: dict[tuple[str, str], str] = {}

    for sobject, bad, never, per_user, why in QUERY_LEVEL_INVALID:
        for user in USERS:
            framings = {
                "alone": f"SELECT Id FROM {sobject} WHERE {bad}",
                "after an always-false AND":
                    f"SELECT Id FROM {sobject} WHERE {never} AND {bad}",
                "before an always-false AND":
                    f"SELECT Id FROM {sobject} WHERE {bad} AND {never}",
                "inside an OR":
                    f"SELECT Id FROM {sobject} WHERE {never} OR {bad}",
                "with LIMIT 1":
                    f"SELECT Id FROM {sobject} WHERE {never} AND {bad} LIMIT 1",
                "counted":
                    f"SELECT COUNT() FROM {sobject} WHERE {never} AND {bad}",
                "ordered":
                    f"SELECT Id FROM {sobject} WHERE {never} AND {bad} "
                    f"ORDER BY Id DESC",
            }
            verdicts: dict[str, str] = {}
            for label, soql in framings.items():
                before = world.mark()
                error = world.query_error(user, soql)
                if error is None:
                    verdicts[label] = "ANSWERED"
                    continue
                verdicts[label] = error["errorCode"]
                check(error["status"] != "INTERNAL",
                      f"[{NAMES[user]}] {why}, {label}: raised INTERNAL — {soql}")
                world.unchanged(before, f"[{NAMES[user]}] {why}, {label}")
            check(verdicts["alone"] != "ANSWERED",
                  f"[{NAMES[user]}] {why}: the bare query was answered instead "
                  f"of refused — {framings['alone']}")
            disagreeing = {label: code for label, code in verdicts.items()
                           if code != verdicts["alone"]}
            check(not disagreeing,
                  f"[{NAMES[user]}] {why}: `{bad}` is refused as "
                  f"{verdicts['alone']} on its own but {disagreeing} when "
                  f"reframed. Whether a query is valid cannot depend on which "
                  f"rows reach the predicate: an agent that puts a narrowing "
                  f"filter first gets [] — a plausible, silent, wrong answer — "
                  f"where the same question asked alone is refused")
            codes[(bad, user)] = verdicts["alone"]

        if not per_user:
            check(codes[(bad, MIKE)] == codes[(bad, SAM)],
                  f"{why}: refused as {codes[(bad, MIKE)]} for Mike and "
                  f"{codes[(bad, SAM)]} for Sam. Validity is a property of the "
                  f"query; here it tracks how many rows the caller can see, so "
                  f"the error doubles as a population oracle")

    # The FLS control, spelled out: a field Mike cannot read must be refused
    # exactly as a field that does not exist is, in every framing — otherwise
    # the date literal becomes a probe for hidden field names.
    for framing in ("SELECT Id FROM Case WHERE {f} = TODAY",
                    "SELECT Id FROM Case WHERE Subject = 'zzz nothing zzz' "
                    "AND {f} = TODAY",
                    "SELECT Id FROM Case WHERE {f} LIKE TODAY"):
        hidden = world.query_error(MIKE, framing.format(f="Internal_Notes__c"))
        absent = world.query_error(MIKE, framing.format(f="No_Such_Field__c"))
        check(hidden is not None and absent is not None
              and hidden["errorCode"] == absent["errorCode"] == "INVALID_FIELD"
              and hidden["message"].replace("Internal_Notes__c", "X")
              == absent["message"].replace("No_Such_Field__c", "X"),
              f"a hidden field and a nonexistent field must be indistinguishable "
              f"in {framing!r}: {hidden} vs {absent}")


# ---------------------------------------------------------------------------
# 8. Hostile arguments to a literal the parser already accepted
# ---------------------------------------------------------------------------

#: Arguments an agent can put after the colon. Each must be answered or refused
#: as MALFORMED_QUERY — never raised as INTERNAL, which is our bug rather than
#: the agent's, and never silently answered as something else.
N_ARGUMENTS = (
    ("1", "the smallest legal argument"),
    ("2", "an ordinary argument"),
    ("0", "zero: not a window at all"),
    ("-1", "negative"),
    ("1.5", "fractional"),
    ("007", "zero-padded"),
    ("+2", "signed"),
    ("x", "not a number"),
    ("", "missing"),
    ("999", "large but computable"),
    ("100000", "large enough to leave the calendar"),
    ("1000000000000", "larger than a C int"),
    ("1" + "0" * 40, "absurd"),
)


def test_n_literal_arguments_are_refused_never_raised() -> None:
    """Every ``:n`` family × thirteen arguments. Answer or MALFORMED_QUERY."""
    world = World()

    # Which names take an argument is discovered by asking, not by importing the
    # table: each name must accept exactly one arity, and the *other* spelling
    # must be refused rather than quietly resolved.
    from service import recurrence as _names  # names only; no arithmetic borrowed

    fixed, relative = [], []
    for name in sorted(_names.DATE_LITERALS):
        bare = world.query_error(
            MIKE, f"SELECT Id FROM Opportunity WHERE CloseDate = {name}")
        with_n = world.query_error(
            MIKE, f"SELECT Id FROM Opportunity WHERE CloseDate = {name}:2")
        check((bare is None) != (with_n is None),
              f"{name} accepts {'both' if bare is None and with_n is None else 'neither'} "
              f"of `{name}` and `{name}:2`; every literal has exactly one arity "
              f"({bare} / {with_n})")
        for error, spelling in ((bare, name), (with_n, f"{name}:2")):
            if error is not None:
                check(error["errorCode"] == "MALFORMED_QUERY"
                      and error["status"] != "INTERNAL",
                      f"the wrong arity of {spelling} was refused as "
                      f"{error['errorCode']}/{error['status']}, expected "
                      f"MALFORMED_QUERY")
        (fixed if bare is None else relative).append(name)

    check(len(fixed) == 23 and len(relative) == 21,
          f"the literal table has {len(fixed)} fixed and {len(relative)} "
          f"relative names, expected 23 and 21 — if the table moved, this "
          f"test's sweep no longer covers all of it")

    for name in relative:
        for argument, why in N_ARGUMENTS:
            for sobject, field in (("Opportunity", "CloseDate"),
                                   ("Event", "StartDateTime")):
                soql = (f"SELECT Id FROM {sobject} WHERE {field} = "
                        f"{name}:{argument}")
                before = world.mark()
                error = world.query_error(MIKE, soql)
                if error is None:
                    check(argument in ("1", "2", "007", "999", "100000"),
                          f"{name}:{argument} ({why}) was answered rather than "
                          f"refused")
                    continue
                check(error["errorCode"] == "MALFORMED_QUERY",
                      f"{name}:{argument} ({why}) was refused as "
                      f"{error['errorCode']}, expected MALFORMED_QUERY — "
                      f"{error['message']}")
                check(error["status"] != "INTERNAL",
                      f"{name}:{argument} ({why}) raised INTERNAL "
                      f"({error['message']}). An argument an agent can type "
                      f"must be refused by the parser, not crash the "
                      f"evaluator: an INTERNAL is our bug, and it tells the "
                      f"agent nothing it can act on")
                world.unchanged(before, f"{name}:{argument}")


# ---------------------------------------------------------------------------
# 9. The whole literal table, both zones, against an independent oracle
# ---------------------------------------------------------------------------
#
# `window()` above implements the twelve literals the round-1 matrix needed.
# `full_window()` implements all forty-four, written the same way — from
# Salesforce's published boundary definitions — and deliberately duplicated
# rather than shared, so the two oracles are two witnesses. The overlap is
# cross-checked against `window()` before either is trusted.


def full_window(literal: str, today: date) -> tuple[date, date]:
    """``[start, end)`` for every literal in the table. Independent of service/."""
    name, _, count_text = literal.partition(":")
    n = int(count_text) if count_text else 0
    day = timedelta(days=1)
    week = _week_start(today)
    quarter = _quarter_start(today, 1)
    fiscal_q = _quarter_start(today, FISCAL_YEAR_START_MONTH)
    fiscal_y = _fiscal_year_start(today)
    january = date(today.year, 1, 1)

    table = {
        # days
        "YESTERDAY": lambda: (today - day, today),
        "TODAY": lambda: (today, today + day),
        "TOMORROW": lambda: (today + day, today + 2 * day),
        # "starts with the current day and continues for the past 90 days"
        "LAST_90_DAYS": lambda: (today - timedelta(days=90), today + day),
        # "starts 12:00 AM the day after and continues for the next 90 days"
        "NEXT_90_DAYS": lambda: (today + day, today + timedelta(days=91)),
        "LAST_N_DAYS": lambda: (today - timedelta(days=n), today + day),
        "NEXT_N_DAYS": lambda: (today + day, today + timedelta(days=n + 1)),
        "N_DAYS_AGO": lambda: (today - timedelta(days=n),
                               today - timedelta(days=n - 1)),
        # weeks
        "LAST_WEEK": lambda: (week - timedelta(days=7), week),
        "THIS_WEEK": lambda: (week, week + timedelta(days=7)),
        "NEXT_WEEK": lambda: (week + timedelta(days=7), week + timedelta(days=14)),
        "LAST_N_WEEKS": lambda: (week - timedelta(days=7 * n), week),
        "NEXT_N_WEEKS": lambda: (week + timedelta(days=7),
                                 week + timedelta(days=7 * (n + 1))),
        "N_WEEKS_AGO": lambda: (week - timedelta(days=7 * n),
                                week - timedelta(days=7 * (n - 1))),
        # months
        "LAST_MONTH": lambda: (_add_months(today, -1), _add_months(today, 0)),
        "THIS_MONTH": lambda: (_add_months(today, 0), _add_months(today, 1)),
        "NEXT_MONTH": lambda: (_add_months(today, 1), _add_months(today, 2)),
        "LAST_N_MONTHS": lambda: (_add_months(today, -n), _add_months(today, 0)),
        "NEXT_N_MONTHS": lambda: (_add_months(today, 1), _add_months(today, n + 1)),
        "N_MONTHS_AGO": lambda: (_add_months(today, -n),
                                 _add_months(today, -n + 1)),
        # calendar quarters
        "LAST_QUARTER": lambda: (_add_months(quarter, -3), quarter),
        "THIS_QUARTER": lambda: (quarter, _add_months(quarter, 3)),
        "NEXT_QUARTER": lambda: (_add_months(quarter, 3), _add_months(quarter, 6)),
        "LAST_N_QUARTERS": lambda: (_add_months(quarter, -3 * n), quarter),
        "NEXT_N_QUARTERS": lambda: (_add_months(quarter, 3),
                                    _add_months(quarter, 3 * (n + 1))),
        "N_QUARTERS_AGO": lambda: (_add_months(quarter, -3 * n),
                                   _add_months(quarter, -3 * (n - 1))),
        # calendar years
        "LAST_YEAR": lambda: (date(today.year - 1, 1, 1), january),
        "THIS_YEAR": lambda: (january, date(today.year + 1, 1, 1)),
        "NEXT_YEAR": lambda: (date(today.year + 1, 1, 1),
                              date(today.year + 2, 1, 1)),
        "LAST_N_YEARS": lambda: (date(today.year - n, 1, 1), january),
        "NEXT_N_YEARS": lambda: (date(today.year + 1, 1, 1),
                                 date(today.year + n + 1, 1, 1)),
        "N_YEARS_AGO": lambda: (date(today.year - n, 1, 1),
                                date(today.year - n + 1, 1, 1)),
        # fiscal quarters — February start, so never the calendar quarters
        "LAST_FISCAL_QUARTER": lambda: (_add_months(fiscal_q, -3), fiscal_q),
        "THIS_FISCAL_QUARTER": lambda: (fiscal_q, _add_months(fiscal_q, 3)),
        "NEXT_FISCAL_QUARTER": lambda: (_add_months(fiscal_q, 3),
                                        _add_months(fiscal_q, 6)),
        "LAST_N_FISCAL_QUARTERS": lambda: (_add_months(fiscal_q, -3 * n), fiscal_q),
        "NEXT_N_FISCAL_QUARTERS": lambda: (_add_months(fiscal_q, 3),
                                           _add_months(fiscal_q, 3 * (n + 1))),
        "N_FISCAL_QUARTERS_AGO": lambda: (_add_months(fiscal_q, -3 * n),
                                          _add_months(fiscal_q, -3 * (n - 1))),
        # fiscal years
        "LAST_FISCAL_YEAR": lambda: (_add_months(fiscal_y, -12), fiscal_y),
        "THIS_FISCAL_YEAR": lambda: (fiscal_y, _add_months(fiscal_y, 12)),
        "NEXT_FISCAL_YEAR": lambda: (_add_months(fiscal_y, 12),
                                     _add_months(fiscal_y, 24)),
        "LAST_N_FISCAL_YEARS": lambda: (_add_months(fiscal_y, -12 * n), fiscal_y),
        "NEXT_N_FISCAL_YEARS": lambda: (_add_months(fiscal_y, 12),
                                        _add_months(fiscal_y, 12 * (n + 1))),
        "N_FISCAL_YEARS_AGO": lambda: (_add_months(fiscal_y, -12 * n),
                                       _add_months(fiscal_y, -12 * (n - 1))),
    }
    if name not in table:
        raise AssertionError(f"the oracle does not implement {literal}")
    return table[name]()


def full_bounds(literal: str, zone: str, data_type: str,
                today: date) -> tuple[str, str]:
    start, end = full_window(literal, today)
    if data_type == "date":
        return start.isoformat(), end.isoformat()
    return utc_instant(start, zone), utc_instant(end, zone)


def test_every_literal_in_the_table_lands_where_the_oracle_says() -> None:
    """All 44 names, ×2 arguments where relative, ×2 zones, ×(date, datetime)."""
    world = World()
    from service import recurrence as _names  # the *names*, not the arithmetic

    today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[MIKE])).date()
    check(today == FROZEN_UTC.astimezone(ZoneInfo(ZONES[SAM])).date(),
          "the two users are not on the same local date, so a shared `today` "
          "is the wrong basis for this sweep")

    # The two oracles must agree wherever they overlap, before either is used.
    for literal in LITERALS:
        check(window(literal, today) == full_window(literal, today),
              f"the two oracles in this file disagree about {literal}")

    literals: list[str] = []
    for name in sorted(_names.DATE_LITERALS):
        try:
            full_window(name, today)
        except AssertionError:
            failures.append(f"the implementation accepts the date literal "
                            f"{name} but this file's oracle does not implement "
                            f"it, so the sweep below would skip it silently")
            continue
        # Which arity a name takes is discovered by asking, not assumed: a
        # relative literal refuses the bare spelling.
        bare_refused = world.query_error(
            MIKE, f"SELECT Id FROM Opportunity WHERE CloseDate = {name}") is not None
        literals.extend((f"{name}:1", f"{name}:3") if bare_refused else (name,))
    check(len(literals) == 23 + 2 * 21,
          f"the sweep covers {len(literals)} literals, expected 65 "
          f"(23 fixed + 21 relative × 2 arguments)")

    # One record on every boundary the sweep can see: the first day of each
    # window, the day before it, and the last day of it. Without a record ON a
    # boundary, every off-by-one week is invisible.
    dates: set[date] = set()
    for literal in literals:
        start, end = full_window(literal, today)
        dates.update({start - timedelta(days=1), start, end - timedelta(days=1),
                      end})
    check(len(dates) > 60, f"only {len(dates)} distinct boundary dates")
    for boundary in sorted(dates):
        world.create_opportunity(MIKE, f"sweep {boundary}", boundary.isoformat())
        # …and the same boundary as an *instant*: exactly Los Angeles local
        # midnight, which is 07:00Z and therefore still the previous day in
        # neither zone but a different local day than London's midnight.
        world.create_event(MIKE, f"sweep {boundary}",
                           StartDateTime=utc_instant(boundary, ZONES[MIKE]),
                           ActivityDate=boundary.isoformat())

    for user in USERS:
        for sobject, field, data_type in (("Opportunity", "CloseDate", "date"),
                                          ("Event", "StartDateTime", "datetime")):
            population = world.visible(user, sobject)
            stored = world.stored(sobject, field, data_type)
            for literal in literals:
                low, high = full_bounds(literal, ZONES[user], data_type, today)
                expected = expected_ids(population, stored, "=", low, high)
                got = world.ids(
                    user,
                    f"SELECT Id FROM {sobject} WHERE {field} = {literal} "
                    f"ORDER BY Id")
                check(got == expected,
                      f"[{NAMES[user]}] {sobject}.{field} = {literal}: got "
                      f"{len(got)} rows, hand-computed [{low}, {high}) gives "
                      f"{len(expected)}; symmetric difference "
                      f"{sorted(set(got) ^ set(expected))}")

    # The zone-free half of the split, over the whole table at once: a Date
    # field must answer identically for both users for *every* literal.
    shared = set(world.visible(MIKE, "Opportunity")) & set(
        world.visible(SAM, "Opportunity"))
    for literal in literals:
        query = (f"SELECT Id FROM Opportunity WHERE CloseDate = {literal} "
                 f"ORDER BY Id")
        check(set(world.ids(MIKE, query)) & shared
              == set(world.ids(SAM, query)) & shared,
              f"CloseDate = {literal} differed between the zones on a Date "
              f"field, which has no timezone")


# ---------------------------------------------------------------------------
# 10. ORDER BY: the other clause that has to know the null rule
# ---------------------------------------------------------------------------


def test_order_by_on_a_time_column_is_zone_free_with_soql_null_placement() -> None:
    """NULLS FIRST for ASC, NULLS LAST for DESC, ties on Id, sorted by instant."""
    world = World()

    # Written so that the *input strings* sort the opposite way to the instants
    # they denote: an implementation that sorted the text it was handed, or the
    # local wall clock, would order these two backwards.
    early = world.create_event(MIKE, "order: earlier instant",
                               StartDateTime="2026-09-02T01:00:00Z",
                               ActivityDate="2026-09-02")
    late = world.create_event(MIKE, "order: later instant",
                              StartDateTime="2026-09-01T23:00:00-07:00",  # 09-02T06:00Z
                              ActivityDate="2026-09-01")
    ties = [world.create_event(MIKE, f"order: tie {i}",
                               StartDateTime="2026-09-05T10:00:00Z",
                               ActivityDate="2026-09-05") for i in range(3)]
    empties = [world.create_event(MIKE, f"order: null {i}") for i in range(2)]
    check(all([early, late, *ties, *empties]), "an ordering probe failed to create")

    stored = world.stored("Event", "StartDateTime", "datetime")
    check(stored[early] == "2026-09-02T01:00:00Z"
          and stored[late] == "2026-09-02T06:00:00Z",
          f"the two ordering probes are not the instants this test needs: "
          f"{stored[early]} / {stored[late]}")

    ours = {early, late, *ties, *empties}
    # Ties break on Id ascending, in *both* directions — the surface promises a
    # byte-stable result, and reversing the tie-break would break replay. The
    # three tied Events are the latest instant of the five, so DESC leads with
    # them, still in Id order.
    nulls = sorted(empties)
    ordered_asc = [*sorted([early, late], key=lambda r: stored[r]), *sorted(ties)]
    ordered_desc = [*sorted(ties),
                    *sorted([early, late], key=lambda r: stored[r], reverse=True)]

    for user in USERS:
        for clause, wanted in (
            ("ORDER BY StartDateTime ASC", nulls + ordered_asc),
            ("ORDER BY StartDateTime", nulls + ordered_asc),
            ("ORDER BY StartDateTime DESC", ordered_desc + nulls),
            ("ORDER BY StartDateTime ASC NULLS LAST", ordered_asc + nulls),
            ("ORDER BY StartDateTime DESC NULLS FIRST", nulls + ordered_desc),
        ):
            got = [rid for rid in world.ids(
                user, f"SELECT Id FROM Event {clause}") if rid in ours]
            check(got == wanted,
                  f"[{NAMES[user]}] `{clause}` gave {got}, expected {wanted}. "
                  f"SOQL defaults to NULLS FIRST for ASC and NULLS LAST for "
                  f"DESC, sorts a DateTime on the instant (not the text it was "
                  f"written with) and breaks ties on Id ascending in both "
                  f"directions")

    # Ordering is a property of the stored instant, so unlike windowing it does
    # not move with the caller's zone: the two users must agree completely.
    for clause in ("ORDER BY StartDateTime ASC", "ORDER BY StartDateTime DESC",
                   "ORDER BY ActivityDate ASC", "ORDER BY ActivityDate DESC NULLS "
                   "FIRST"):
        query = f"SELECT Id FROM Event {clause}"
        mike_order = [rid for rid in world.ids(MIKE, query) if rid in ours]
        sam_order = [rid for rid in world.ids(SAM, query) if rid in ours]
        check(mike_order == sam_order,
              f"`{clause}` ordered differently for the two users "
              f"({mike_order} vs {sam_order}); only the *window* a literal "
              f"picks is per-user, the ordering of instants is not")

    # A page is a prefix of the whole ordering, and stays one under a
    # date-literal filter — LIMIT/OFFSET is the only paging this surface has.
    full = world.ids(MIKE, "SELECT Id FROM Event WHERE StartDateTime != TODAY "
                           "ORDER BY StartDateTime ASC")
    for limit in (1, 3, 5):
        for offset in (0, 2):
            page = world.ids(
                MIKE, f"SELECT Id FROM Event WHERE StartDateTime != TODAY "
                      f"ORDER BY StartDateTime ASC LIMIT {limit} OFFSET {offset}")
            check(page == full[offset:offset + limit],
                  f"LIMIT {limit} OFFSET {offset} gave {page}, not the "
                  f"corresponding slice {full[offset:offset + limit]} of the "
                  f"full ordering")


# ---------------------------------------------------------------------------
# 11. A write that moves a record across local midnight
# ---------------------------------------------------------------------------


def test_an_update_moves_a_record_across_local_midnight_for_one_user_only() -> None:
    """One PATCH, two zones: the same edit changes the answer for one user."""
    world = World()
    record = world.create_event(MIKE, "crossing", StartDateTime="2026-08-17T20:00:00Z",
                                ActivityDate="2026-08-17")
    check(bool(record), "the crossing Event failed to create")

    def membership(literal: str, field: str = "StartDateTime") -> dict[str, bool]:
        return {
            user: record in world.ids(
                user, f"SELECT Id FROM Event WHERE {field} = {literal}")
            for user in USERS
        }

    # 20:00Z is 13:00 in Los Angeles and 21:00 in London: today for both.
    check(membership("TODAY") == {MIKE: True, SAM: True},
          "20:00Z should be today in both zones")

    # 23:30Z is 16:30 in Los Angeles (still today) and 00:30 in London
    # (tomorrow). One PATCH, and the two users stop agreeing.
    world.ok(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": record,
        "body": {"StartDateTime": "2026-08-17T23:30:00Z"},
    })
    check(membership("TODAY") == {MIKE: True, SAM: False},
          "after moving the Event to 23:30Z it must still be TODAY in Los "
          "Angeles and TOMORROW in London")
    check(membership("TOMORROW") == {MIKE: False, SAM: True},
          "…and TOMORROW must be the mirror image")
    # PATCH semantics: the Date field written at create time is untouched, so
    # it is still zone-free and still today for both.
    check(membership("TODAY", "ActivityDate") == {MIKE: True, SAM: True},
          "the update was not a PATCH: it changed ActivityDate as well")
    modified = [e for e in world.effects()
                if e["effect_type"] == "resource_modified"
                and e["resource_id"] == record]
    check(len(modified) == 1
          and modified[0]["payload"]["changedFields"] == ["StartDateTime"],
          f"the update recorded {modified} rather than one resource_modified "
          f"naming StartDateTime")

    # The mirror edit, in the other direction: back across London's midnight.
    world.ok(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": record,
        "body": {"StartDateTime": "2026-08-17T22:30:00Z"},
    })
    check(membership("TODAY") == {MIKE: True, SAM: True},
          "22:30Z is 23:30 in London: back inside today for both users")

    # Clearing the field takes the record out of every window for everyone, and
    # `''` must mean the same thing as `null` on the way in.
    for value, spelling in ((None, "null"), ("", "the empty string")):
        world.ok(MIKE, "updateSobjectRecord", **{
            "sobject-name": "Event", "id": record,
            "body": {"StartDateTime": "2026-08-17T22:30:00Z"},
        })
        world.ok(MIKE, "updateSobjectRecord", **{
            "sobject-name": "Event", "id": record,
            "body": {"StartDateTime": value},
        })
        check(membership("TODAY") == {MIKE: False, SAM: False}
              and membership("TOMORROW") == {MIKE: False, SAM: False},
              f"a StartDateTime cleared with {spelling} still matched a window")
        for user in USERS:
            check(record in world.ids(
                user, "SELECT Id FROM Event WHERE StartDateTime = null"),
                  f"[{NAMES[user]}] {spelling} did not clear StartDateTime")
            check(record in world.ids(
                user, "SELECT Id FROM Event WHERE StartDateTime != TODAY"),
                  f"[{NAMES[user]}] a field cleared with {spelling} must still "
                  f"satisfy `!= TODAY`")

    # A refused edit at the deepest failure point — the value parses as a
    # string, is the right JSON type, and is only rejected by the clock — must
    # leave the previous value in place and no ledger row behind.
    world.ok(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": record,
        "body": {"StartDateTime": "2026-08-17T22:30:00Z"},
    })
    before = world.mark()
    error = world.error(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": record,
        "body": {"Subject": "renamed too", "StartDateTime": "2026-02-30T10:00:00Z"},
    })
    check(error is not None and error["status"] != "INTERNAL",
          f"30 February was accepted or crashed: {error}")
    world.unchanged(before, "a refused datetime update")
    rows = world.ok(MIKE, "soqlQuery",
                    query=f"SELECT Id, Subject, StartDateTime FROM Event "
                          f"WHERE Id = '{record}'")
    check(len(rows) == 1 and rows[0]["Subject"] == "crossing"
          and rows[0]["StartDateTime"] == "2026-08-17T22:30:00.000+0000",
          f"a refused update was partially applied: {rows}")


# ---------------------------------------------------------------------------
# 12. The frozen clock on the write side
# ---------------------------------------------------------------------------

FROZEN_API = "2026-08-17T16:00:00.000+0000"


def test_every_write_and_ledger_row_carries_the_frozen_instant() -> None:
    """One instant for creates, updates, deletes, automation and the bin."""
    world = World()

    made: dict[str, str] = {}
    for user in USERS:
        made[user] = world.create_event(user, f"stamp {NAMES[user]}",
                                        StartDateTime="2026-08-17T20:00:00Z",
                                        ActivityDate="2026-08-17")
        rows = world.ok(user, "soqlQuery",
                        query=f"SELECT Id, CreatedDate, LastModifiedDate, "
                              f"SystemModstamp FROM Event WHERE Id = "
                              f"'{made[user]}'")
        check(len(rows) == 1 and {rows[0]["CreatedDate"],
                                  rows[0]["LastModifiedDate"],
                                  rows[0]["SystemModstamp"]} == {FROZEN_API},
              f"[{NAMES[user]}] a record created at the frozen instant carries "
              f"{rows}. The stamps are UTC for everyone; only the windowing is "
              f"per-user")

    world.ok(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": made[MIKE], "body": {"Subject": "restamped"}})
    rows = world.ok(MIKE, "soqlQuery",
                    query=f"SELECT Id, CreatedDate, LastModifiedDate FROM Event "
                          f"WHERE Id = '{made[MIKE]}'")
    check(rows[0]["LastModifiedDate"] == FROZEN_API == rows[0]["CreatedDate"],
          f"an update at the same frozen instant moved a stamp: {rows}")

    # An automation-caused effect is still the same instant, and still says so:
    # assigning a new record to someone else notifies them (ownerAssignment).
    world.create_event(MIKE, "stamp: assigned away", OwnerId=SAM,
                       StartDateTime="2026-08-17T20:00:00Z")
    automation = [e for e in world.effects()
                  if isinstance(e.get("payload"), dict)
                  and e["payload"].get("automation")]
    check([e["payload"]["automation"] for e in automation] == ["ownerAssignment"],
          f"assigning a new record to another user fired "
          f"{[e['payload'].get('automation') for e in automation]}, expected "
          f"exactly one ownerAssignment — without an org-caused row this test "
          f"cannot show that automation carries the frozen clock too")

    deleted = world.create_event(MIKE, "stamp: doomed",
                                 StartDateTime="2026-08-17T20:00:00Z")
    world.ok(MIKE, "deleteSobjectRecord",
             **{"sobject-name": "Event", "id": deleted})
    bin_rows = [e for e in world.effects() if e["effect_type"] == "resource_deleted"]
    check(len(bin_rows) == 1, f"expected one delete row, got {len(bin_rows)}")
    recycle = bin_rows[0]["payload"]["recycleBin"]
    check(bin_rows[0]["reversible"] is False
          and recycle["retentionDays"] == 15
          and recycle["undeleteAvailableViaMcp"] is False
          and recycle["restoreDeadline"] == "2026-09-01",
          f"the Recycle Bin block is not 15 days from the frozen clock "
          f"(2026-08-17 + 15 = 2026-09-01): {bin_rows[0]}")

    stamps = {e["occurred_at"] for e in world.effects()}
    check(stamps == {FROZEN_META_NOW},
          f"the ledger carries {sorted(stamps)}; every row of an episode at a "
          f"frozen instant must carry exactly {FROZEN_META_NOW}, including the "
          f"rows written for the London user and the ones the org's automation "
          f"caused")

    # And the same two calls replay identically in a fresh episode — same ids,
    # same stamps, same payloads. (`seq` is not compared: this episode
    # interleaved reads, which take sequence numbers of their own.)
    second = World()
    for user in USERS:
        second.create_event(user, f"stamp {NAMES[user]}",
                            StartDateTime="2026-08-17T20:00:00Z",
                            ActivityDate="2026-08-17")

    def creations(episode: World) -> list[dict]:
        return [{k: v for k, v in e.items() if k != "seq"}
                for e in episode.effects()
                if e["effect_type"] == "resource_created"][:2]

    check(creations(world) == creations(second),
          f"two episodes wrote different ledger rows for the same two calls:\n"
          f"  {creations(world)}\n  {creations(second)}")


# ---------------------------------------------------------------------------
# 13. Deleted records leave every window
# ---------------------------------------------------------------------------

DELETED_TASK = "00TWt0000003a8dMAA"  # deleted 2026-08-14, created 2026-08-11
DELETED_LEAD = "00QWt0000002qofMAA"  # deleted 2026-07-25, past its deadline


def test_recycled_records_are_in_no_time_window_at_all() -> None:
    """A deleted row is gone from every literal, every tool, and cannot come back."""
    world = World()

    seeded = {row["record_id"]: dict(row)
              for row in world.conn.execute("SELECT * FROM recycle_bin")}
    check(set(seeded) == {DELETED_TASK, DELETED_LEAD},
          f"the seed's Recycle Bin is {sorted(seeded)}, expected the Task "
          f"deleted three days ago and the Lead deleted three weeks ago")
    today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[MIKE])).date()
    check(date.fromisoformat(seeded[DELETED_TASK]["restore_deadline"]) > today
          and date.fromisoformat(seeded[DELETED_LEAD]["restore_deadline"]) < today,
          "the seed no longer holds one restorable and one expired deletion, "
          "so the 15-day window is not being tested against the frozen clock")

    for user in USERS:
        for literal in ("TODAY", "THIS_WEEK", "LAST_WEEK", "THIS_MONTH",
                        "LAST_N_DAYS:30", "THIS_FISCAL_QUARTER", "THIS_YEAR"):
            for sobject, field, target in (("Task", "CreatedDate", DELETED_TASK),
                                           ("Lead", "CreatedDate", DELETED_LEAD)):
                rows = world.ids(
                    user, f"SELECT Id FROM {sobject} WHERE {field} = {literal}")
                check(target not in rows,
                      f"[{NAMES[user]}] the deleted {sobject} {target} came "
                      f"back through {field} = {literal}")
        check(world.ids(user, "SELECT Id FROM Task WHERE IsDeleted = true") == [],
              f"[{NAMES[user]}] `IsDeleted = true` returned deleted rows; the "
              f"bin is not queryable through this surface")
        check(world.ids(user, f"SELECT Id FROM Task WHERE Id = '{DELETED_TASK}'")
              == [],
              f"[{NAMES[user]}] a deleted record is still addressable by id")
    # `ALL ROWS` is the SOQL clause that *would* show them. It is refused by
    # name rather than ignored, which is the difference between "you cannot see
    # deleted rows" and "you silently did not".
    world.refuse(MIKE, "SELECT Id FROM Task WHERE CreatedDate = LAST_N_DAYS:30 "
                       "ALL ROWS", "ALL ROWS, which would open the bin")

    # A deletion inside the episode: the record leaves the window it was in,
    # immediately, for both users, and the count follows.
    doomed = world.create_event(MIKE, "doomed today",
                                StartDateTime="2026-08-17T20:00:00Z",
                                ActivityDate="2026-08-17")
    query = "SELECT Id FROM Event WHERE StartDateTime = TODAY ORDER BY Id"
    counting = "SELECT COUNT() FROM Event WHERE StartDateTime = TODAY"
    before = {user: world.ids(user, query) for user in USERS}
    check(all(doomed in ids for ids in before.values()),
          "the doomed Event was not inside TODAY for both users to begin with")
    world.ok(MIKE, "deleteSobjectRecord",
             **{"sobject-name": "Event", "id": doomed})
    for user in USERS:
        after = world.ids(user, query)
        check(after == [rid for rid in before[user] if rid != doomed],
              f"[{NAMES[user]}] deleting a record changed the window's answer "
              f"by more than that record: {before[user]} -> {after}")
        check(world.count(user, counting) == [{"expr0": len(after)}],
              f"[{NAMES[user]}] COUNT() disagrees with the row list after a "
              f"delete")
        check(world.ids(user, "SELECT Id FROM Event WHERE StartDateTime != TODAY "
                              "ORDER BY Id").count(doomed) == 0,
              f"[{NAMES[user]}] a deleted record reappeared in the complement "
              f"window — deletion must remove it from *every* answer, not move "
              f"it to the other side")


# ---------------------------------------------------------------------------
# 14. Every read tool renders an instant the same way
# ---------------------------------------------------------------------------

DATETIME_ON_THE_WIRE = "^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}\\.000\\+0000$"
DATE_ON_THE_WIRE = "^\\d{4}-\\d{2}-\\d{2}$"


def test_all_read_tools_render_the_same_instant_the_same_way() -> None:
    """Rendering is UTC for everyone; only the windowing is per-user."""
    world = World()
    task = world.create(MIKE, "Task", {
        "Subject": "rendered", "Status": "Not Started",
        "ActivityDate": "2026-08-18", "WhatId": NORTHWIND_ACCOUNT, "OwnerId": MIKE,
    })
    check(bool(task), "the rendering probe Task failed to create")

    fields = ("CreatedDate", "LastModifiedDate", "SystemModstamp", "ActivityDate")
    seen: dict[tuple[str, str, str], Any] = {}
    for user in USERS:
        rows = {
            "soqlQuery": world.ok(
                user, "soqlQuery",
                query="SELECT Id, CreatedDate, LastModifiedDate, SystemModstamp, "
                      "ActivityDate FROM Task ORDER BY Id"),
            "getRelatedRecords": world.ok(
                user, "getRelatedRecords",
                **{"sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
                   "relationship-path": "Tasks"}),
            "find": world.ok(
                user, "find",
                search="FIND {rendered} IN ALL FIELDS RETURNING "
                       "Task(Id, CreatedDate, LastModifiedDate, SystemModstamp, "
                       "ActivityDate)").get("Task", []),
            "listRecentSobjectRecords": world.ok(
                user, "listRecentSobjectRecords", **{"sobject-name": "Case"}),
        }
        for tool, records in rows.items():
            check(isinstance(records, list),
                  f"[{NAMES[user]}] {tool} did not return a list: {type(records)}")
            for record in records or []:
                for field, value in record.items():
                    if field not in fields and not field.endswith("Date"):
                        continue
                    if value is None:
                        continue
                    pattern = (DATE_ON_THE_WIRE if field == "ActivityDate"
                               else DATETIME_ON_THE_WIRE)
                    check(bool(re.match(pattern, str(value))),
                          f"[{NAMES[user]}] {tool} rendered {field} as "
                          f"{value!r}, which is neither the API DateTime form "
                          f"nor a bare Date")
                    previous = seen.setdefault(
                        (record["Id"], field), (tool, NAMES[user], value))
                    check(previous[2] == value,
                          f"{field} of {record['Id']} rendered as {value!r} for "
                          f"{tool}/{NAMES[user]} but {previous[2]!r} for "
                          f"{previous[0]}/{previous[1]} — an instant has one "
                          f"rendering on this surface, and it is UTC for both "
                          f"users")
    check(any(key[0] == task for key in seen),
          "the probe Task was not returned by any read tool, so nothing above "
          "compared anything")

    # Same instant everywhere, different day for each user: the pairing this
    # whole file is about, asserted across tools rather than inside soqlQuery.
    edge = world.create(MIKE, "Task", {
        "Subject": "rendered edge", "Status": "Not Started",
        "ActivityDate": "2026-08-18", "WhatId": NORTHWIND_ACCOUNT, "OwnerId": MIKE,
    })
    related = {
        user: {record["Id"]: record.get("CreatedDate")
               for record in world.ok(
                   user, "getRelatedRecords",
                   **{"sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
                      "relationship-path": "Tasks"})}
        for user in USERS
    }
    check(related[MIKE].get(edge) == related[SAM].get(edge) == FROZEN_API,
          f"getRelatedRecords rendered the frozen instant as "
          f"{related[MIKE].get(edge)} / {related[SAM].get(edge)}, not "
          f"{FROZEN_API}")
    windows = {
        user: edge in world.ids(
            user, "SELECT Id FROM Task WHERE CreatedDate = TODAY")
        for user in USERS
    }
    check(windows == {MIKE: True, SAM: True},
          f"16:00Z is 09:00 in Los Angeles and 17:00 in London — today for "
          f"both: {windows}")


# ---------------------------------------------------------------------------
# 15. getObjectSchema must not lie about which fields carry a zone
# ---------------------------------------------------------------------------


def test_getObjectSchema_declares_the_split_the_literals_actually_use() -> None:
    """An agent plans windows from the declared type. Sweep every temporal field."""
    world = World()
    index = world.ok(MIKE, "getObjectSchema")
    check(isinstance(index, dict) and index.get("objects"),
          f"getObjectSchema's index mode returned {type(index)}")

    checked = 0
    for entry in index["objects"]:
        sobject = entry["name"]
        detail = world.ok(MIKE, "getObjectSchema", **{"object-name": sobject})
        temporal = [f for f in detail.get("fields", [])
                    if f.get("type") in ("date", "datetime")]
        if not temporal:
            continue
        columns = {row[1] for row in world.conn.execute(
            f'PRAGMA table_info("{world.table(sobject)}")')}
        for field in temporal:
            name, data_type = field["name"], field["type"]
            shadow = f"_utc_{name}"
            check((shadow in columns) == (data_type == "datetime"),
                  f"{sobject}.{name} is declared {data_type} but the state "
                  f"layer {'has' if shadow in columns else 'has no'} a "
                  f"{shadow} column; a datetime without its UTC shadow cannot "
                  f"be windowed correctly, and a date with one is not the "
                  f"zone-free thing the schema promises")
            if world.query_error(MIKE, f"SELECT Id FROM {sobject} LIMIT 1"):
                continue  # unreadable object: nothing to compare against
            checked += 1
            # The declared type is what an agent must use to build bounds. If
            # it is wrong, this comparison fails for one of the two users.
            for user in USERS:
                today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[user])).date()
                low, high = bounds("THIS_MONTH", ZONES[user], data_type, today)
                by_hand = world.ids(
                    user, f"SELECT Id FROM {sobject} WHERE {name} >= {low} AND "
                          f"{name} < {high} ORDER BY Id")
                by_literal = world.ids(
                    user, f"SELECT Id FROM {sobject} WHERE {name} = THIS_MONTH "
                          f"ORDER BY Id")
                check(by_hand == by_literal,
                      f"[{NAMES[user]}] {sobject}.{name} is declared "
                      f"{data_type}, so an agent computes THIS_MONTH as "
                      f"[{low}, {high}) and gets {by_hand}, but the literal "
                      f"gives {by_literal}")
            # …and the type is enforced both ways round, so an agent that
            # mistakes one for the other is told, not silently mis-answered.
            wrong = ("2026-08-17T00:00:00Z" if data_type == "date"
                     else "2026-08-17")
            error = world.query_error(
                MIKE, f"SELECT Id FROM {sobject} WHERE {name} = {wrong}")
            check(error is not None and error["errorCode"] == "MALFORMED_QUERY"
                  and error["status"] != "INTERNAL",
                  f"{sobject}.{name} ({data_type}) accepted the {wrong!r} "
                  f"literal of the other type: {error}")
    check(checked >= 20,
          f"only {checked} (object, temporal field) pairs were compared; the "
          f"sweep is not covering the org's schema")


# ###########################################################################
#
#  ROUND 3 — the two bugs round 2 found, and where else they live
#
#  Round 2 confirmed two implementation bugs, and both are now fixed:
#
#    * an out-of-range ``:n`` argument (``N_YEARS_AGO:100000``) reached the
#      calendar arithmetic and escaped as a raw Python exception, which
#      ``server.py`` turned into ``INTERNAL`` / ``UNKNOWN_EXCEPTION`` — the app
#      answering an agent-typed, syntactically well-formed SOQL string with
#      "this app has a bug". ``recurrence.resolve_literal`` now bounds the
#      argument at :data:`~service.recurrence.MAX_LITERAL_N` before any builder
#      runs.
#    * operand/operator type checking lived in the *per-row* evaluator, so
#      ``Subject = 'zzz' AND StartDateTime LIKE TODAY`` was answered ``[]``
#      while the commuted query was refused, and the verdict tracked how many
#      rows the caller could see. ``reads._check_comparison`` now runs at plan
#      time, after path resolution and before a row is fetched.
#
#  Neither bug was really about dates. The first is *agent-typed input reaching
#  arithmetic that can raise*; the second is *a fact about the query decided
#  where it can be skipped*. These ten tests hunt those two mechanisms
#  everywhere else on the temporal surface:
#
#   16. the ``:n`` ceiling as a cliff — every relative literal × every spelling
#       of an argument (zero-padded, over-long, non-ASCII digits), which is the
#       direct regression test for bug 1 and the place a *partial* fix shows.
#   17. the neighbouring parser: explicit datetimes at the ends of the calendar,
#       through both the read path and the three write tools.
#   18. the plan-time walk must reach *every* node — nested parens, ``NOT``,
#       ``OR``, the third conjunct, an ``IN`` list, a subquery, a parent path,
#       ``LIMIT 0``, ``COUNT()``.
#   19. …and moving those checks earlier must not have made them leak: a hidden
#       field, a missing field and a missing object still answer what they used
#       to, in every one of those framings.
#   20. date literals *through a relationship* — the traversal is the one read
#       path that resolves a literal once per parent row.
#   21. the same on the write side: a related write with a bad clock, against
#       paths that match 0, 1 and many records.
#   22. the arithmetic itself, at the only instants where a zone changes shape:
#       both users' DST transitions, including the 23- and 25-hour local days.
#   23. every tool, replayed: the frozen clock has to be frozen for all eleven.
#   24. ``listRecentSobjectRecords``, the one tool whose *meaning* is temporal
#       and which takes no literal at all.
#   25. the (episode × profile × user) triple: the profile chooses the tools,
#       the user chooses the clock, and neither may change the other.
#
# ###########################################################################

#: Two more seeded users, on the *same profile as Mike* and in the two zones.
#: They are the control for "the zone comes from the running user": Alex Chen
#: exists twice in this org, once in each office.
ALEX_LA = "005Wt0000001WPdIAM"      # Standard User, America/Los_Angeles
ALEX_LONDON = "005Wt0000001YTMIA2"  # Standard User, Europe/London
NAMES[ALEX_LA] = "alex/la"
NAMES[ALEX_LONDON] = "alex/london"
ZONES[ALEX_LA] = "America/Los_Angeles"
ZONES[ALEX_LONDON] = "Europe/London"


def outcome(world: World, user: str, soql: str) -> tuple[str, Any]:
    """``("ok", rows)`` or ``("error", <error block>)``. Never raises."""
    result = world.call(user, "soqlQuery", query=soql)
    if result["isError"]:
        return "error", result["structuredContent"]["error"]
    return "ok", result["structuredContent"]


def refused_cleanly(world: World, user: str, soql: str, why: str,
                    *, code: str = "MALFORMED_QUERY") -> dict | None:
    """Refuse with ``code``, never ``INTERNAL``, and leave nothing behind."""
    before = world.mark()
    kind, payload = outcome(world, user, soql)
    if kind == "ok":
        failures.append(f"[{NAMES[user]}] {why}: answered {payload!r} — {soql}")
        return None
    check(payload["errorCode"] == code,
          f"[{NAMES[user]}] {why}: refused as {payload['errorCode']}, expected "
          f"{code} — {soql}")
    check(payload["status"] != "INTERNAL",
          f"[{NAMES[user]}] {why}: raised INTERNAL ({payload['message']}). An "
          f"INTERNAL is this app calling itself buggy, and tells the agent "
          f"nothing it can act on — {soql}")
    world.unchanged(before, f"[{NAMES[user]}] {why}")
    return payload


# ---------------------------------------------------------------------------
# 16. The `:n` ceiling is a cliff, and nothing falls off it
# ---------------------------------------------------------------------------
#
# Bug 1's fix added an upper bound beside the existing `count < 1` check. A
# bound is only as good as the *spelling* it is applied to, and there are three
# ways to write a number that a length check can miss: leading zeros, a string
# longer than CPython's `int()` will convert at all (4300 digits, past which
# `int()` itself raises ValueError — the same escape route the original bug
# used), and non-ASCII digits, which `\d` and `int()` both accept.

#: (argument as the agent types it, what it denotes, prose)
N_SPELLINGS = (
    ("1", 1, "the smallest legal argument"),
    ("7", 7, "an ordinary argument"),
    ("999", 999, "the ceiling itself"),
    ("1000", 1000, "one past the ceiling"),
    ("1001", 1001, "two past it"),
    ("100000", 100000, "far past it — round 2's crash"),
    ("1" + "0" * 40, 10 ** 40, "past every machine integer"),
    ("007", 7, "zero-padded"),
    ("0999", 999, "zero-padded, at the ceiling"),
    ("0" * 10 + "999", 999, "heavily zero-padded, at the ceiling"),
    ("0" * 10 + "1000", 1000, "heavily zero-padded, past the ceiling"),
    ("0" * 4299 + "1", 1, "a one behind 4299 zeros"),
    ("0" * 4300 + "1", 1, "a one behind 4300 zeros — CPython's int() ceiling"),
    ("0" * 5000 + "1", 1, "a one behind 5000 zeros"),
    ("٧", 7, "an Arabic-Indic seven, which \\d and int() both accept"),
    ("٩" * 3, 999, "Arabic-Indic 999"),
    ("١٠٠٠", 1000, "Arabic-Indic 1000"),
    ("７", 7, "a fullwidth seven"),
)


def test_the_n_argument_bound_is_a_cliff_not_a_crash() -> None:
    """Every relative literal × eighteen spellings of its argument."""
    world = World()
    from service import recurrence as _names  # names and the ceiling; no arithmetic

    ceiling = _names.MAX_LITERAL_N
    check(ceiling == 999,
          f"the implementation's ceiling is {ceiling}, not 999 — the "
          f"expectations below are written against 999")

    # Probe records, so "the two spellings agree" is not "[] agrees with []".
    today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[MIKE])).date()
    for back in (0, 1, 3, 8, 40, 200, 900, -3, -40):
        world.create_opportunity(MIKE, f"cliff {back}",
                                 (today - timedelta(days=back)).isoformat())

    relative = [
        name for name in sorted(_names.DATE_LITERALS)
        if world.query_error(
            MIKE, f"SELECT Id FROM Opportunity WHERE CloseDate = {name}") is not None
    ]
    check(len(relative) == 21,
          f"{len(relative)} literals take an argument, expected 21 — the sweep "
          f"below no longer covers the table")

    def ask(user: str, name: str, argument: str) -> tuple[str, Any]:
        return outcome(
            world, user,
            f"SELECT Id FROM Opportunity WHERE CloseDate = {name}:{argument} "
            f"ORDER BY Id")

    populated = 0
    for name in relative:
        # The canonical ASCII spelling of each value, which every other
        # spelling of the same number must agree with exactly.
        canonical: dict[int, tuple[str, Any]] = {}
        for _, value, _ in N_SPELLINGS:
            if value not in canonical:
                canonical[value] = ask(MIKE, name, str(value))
        inside = canonical[999]
        check(inside[0] == "ok",
              f"{name}:{ceiling} — the ceiling itself — was refused "
              f"({inside[1]}); the cliff must have an inside")
        for over in (1000, 1001, 100000, 10 ** 40):
            kind, error = canonical[over]
            check(kind == "error" and error["errorCode"] == "MALFORMED_QUERY"
                  and error["status"] != "INTERNAL",
                  f"{name}:{over} was {kind} ({error if kind == 'error' else ''})"
                  f"; an argument past the ceiling is refused by the parser, "
                  f"the same way {name}:0 is")
        if canonical[1][0] == "ok" and canonical[1][1]:
            populated += 1

        for argument, value, why in N_SPELLINGS:
            kind, payload = ask(MIKE, name, argument)
            if kind == "error":
                check(payload["errorCode"] == "MALFORMED_QUERY",
                      f"{name}:{argument[:24]}… ({why}) refused as "
                      f"{payload['errorCode']}, expected MALFORMED_QUERY")
                check(payload["status"] != "INTERNAL",
                      f"{name}:{argument[:24]}… ({why}) raised INTERNAL: "
                      f"{payload['message'][:120]}. This is round 2's bug in a "
                      f"new spelling — an argument an agent can type must be "
                      f"refused by the parser, never reach arithmetic that "
                      f"raises")
                continue
            check(1 <= value <= ceiling,
                  f"{name}:{argument[:24]}… ({why}) denotes {value}, which is "
                  f"outside 1..{ceiling}, and was answered anyway")
            check((kind, payload) == canonical[value],
                  f"{name}:{argument[:24]}… ({why}) denotes {value} but "
                  f"answered differently from {name}:{value}: {payload!r} vs "
                  f"{canonical[value][1]!r}. Two spellings of one number are "
                  f"one query")

    check(populated >= 5,
          f"only {populated} of the {len(relative)} literals matched anything "
          f"at all with :1, so most of the agreement checks above compared [] "
          f"with []")

    # The cliff must be in the same place for every caller and in every
    # framing: it is a property of the string, not of the rows or the zone.
    for name in relative:
        for argument in ("999", "1000", "0" * 5000 + "1"):
            verdicts = {}
            for user in USERS:
                for label, soql in (
                    ("rows", f"SELECT Id FROM Opportunity WHERE CloseDate = "
                             f"{name}:{argument}"),
                    ("counted", f"SELECT COUNT() FROM Opportunity WHERE "
                                f"CloseDate = {name}:{argument}"),
                    ("negated", f"SELECT Id FROM Opportunity WHERE NOT "
                                f"(CloseDate = {name}:{argument})"),
                    ("after a false AND",
                     f"SELECT Id FROM Opportunity WHERE Name = 'zzz nothing' "
                     f"AND CloseDate = {name}:{argument}"),
                ):
                    kind, payload = outcome(world, user, soql)
                    verdicts[(NAMES[user], label)] = (
                        kind if kind == "ok" else payload["errorCode"])
                    if kind == "error":
                        check(payload["status"] != "INTERNAL",
                              f"[{NAMES[user]}] {name}:{argument[:12]}… "
                              f"({label}) raised INTERNAL: "
                              f"{payload['message'][:100]}")
            distinct = set(verdicts.values())
            check(len(distinct) == 1,
                  f"{name}:{argument[:12]}… was judged {verdicts}; whether an "
                  f"argument is in range cannot depend on the caller, the "
                  f"clause it sits in, or how many rows reach it")

    # And the refusal rolls back — a read appends `data_read` rows, so the
    # crash path in particular must not leave any.
    for argument in ("1000", "100000", "0" * 5000 + "1", "٩" * 4):
        refused_cleanly(
            world, MIKE,
            f"SELECT Id FROM Opportunity WHERE CloseDate = LAST_N_DAYS:{argument}",
            f"LAST_N_DAYS with an out-of-range argument ({argument[:12]}…)")


# ---------------------------------------------------------------------------
# 17. The neighbouring parser: explicit datetimes at the ends of the calendar
# ---------------------------------------------------------------------------
#
# `:n` is not the only agent-typed thing that reaches date arithmetic. An
# explicit datetime carries an *offset*, and normalising it to UTC can walk off
# the end of the calendar exactly as `timedelta(days=n)` did. The rule below is
# the one the app already states for `:n`: refuse it, name it, and never let a
# Python exception reach the wire.

#: (value, prose). Every one is a well-formed ISO 8601 datetime that an agent
#: could reasonably type; the interesting half is the ones whose *UTC* form
#: does not exist.
EDGE_INSTANTS = (
    ("0001-01-01T00:00:00Z", "the first instant the calendar has"),
    ("9999-12-31T23:59:59Z", "the last instant it has"),
    ("0001-01-01T00:00:00-14:00", "…and 14 hours west of it, still on the calendar"),
    ("9999-12-31T23:59:59+14:00", "…and 14 hours east of it, still on the calendar"),
    ("0001-01-01T00:00:00+14:00", "the first instant in the furthest-east zone: "
                                  "year 0 in UTC, which does not exist"),
    ("9999-12-31T23:59:59-11:00", "the last instant in a western zone: year 10000 "
                                  "in UTC, which does not exist"),
    ("2026-08-17T12:00:00+05:30", "a half-hour offset"),
    ("2026-08-17T23:30:00-12:00", "a whole-day offset"),
)


def utc_of(value: str) -> str | None:
    """``value`` as the ``_utc_`` shadow column stores it, or ``None``.

    ``None`` means *this instant has no UTC representation* — the conversion
    leaves the calendar. Computed here with ``zoneinfo``/``datetime`` and
    nothing from ``service/``, so it is a second opinion rather than an echo.
    """
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:  # pragma: no cover - every value above parses
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        return (moment.astimezone(timezone.utc).replace(tzinfo=None)
                .isoformat(timespec="seconds") + "Z")
    except (OverflowError, ValueError):
        return None


def test_datetimes_at_the_edges_of_the_calendar_are_refused_not_raised() -> None:
    """Read path and all three write tools, against the same eight instants."""
    world = World()
    account_event = world.create(MIKE, "Event", {
        "Subject": "edge probe", "OwnerId": MIKE, "WhatId": NORTHWIND_ACCOUNT,
        "DurationInMinutes": 60, "StartDateTime": "2026-08-17T20:00:00Z"})
    check(bool(account_event), "the edge probe Event failed to create")
    reachable = world.ok(MIKE, "getRelatedRecords", **{
        "sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
        "relationship-path": "Events"})
    check([row["Id"] for row in reachable] == [account_event],
          f"the Account's Events path resolves to {[r['Id'] for r in reachable]}, "
          f"not just the probe — the related write below would then be refused "
          f"for ambiguity before the clock was ever looked at")

    accepted: dict[str, str] = {}
    for value, why in EDGE_INSTANTS:
        expected = utc_of(value)

        # -- the write path ------------------------------------------------
        before = world.mark()
        result = world.call(MIKE, "createSobjectRecord", **{
            "sobject-name": "Event",
            "body": {"Subject": f"edge {value}", "OwnerId": MIKE,
                     "WhatId": NORTHWIND_OPP, "DurationInMinutes": 60,
                     "StartDateTime": value},
        })
        if result["isError"]:
            error = result["structuredContent"]["error"]
            check(error["status"] != "INTERNAL",
                  f"createSobjectRecord({value!r} — {why}) raised INTERNAL: "
                  f"{error['message']}. A well-formed ISO datetime an agent can "
                  f"type must be refused by the parser, exactly as an "
                  f"out-of-range `:n` now is, never crash the clock code")
            check(error["errorCode"] == "MALFORMED_QUERY",
                  f"createSobjectRecord({value!r}) refused as "
                  f"{error['errorCode']}, expected MALFORMED_QUERY")
            world.unchanged(before, f"a refused create of {value!r}")
        else:
            record = result["structuredContent"]["id"]
            check(expected is not None,
                  f"createSobjectRecord accepted {value!r} ({why}) although it "
                  f"has no UTC instant at all")
            row = world.conn.execute(
                'SELECT "_utc_StartDateTime" AS utc, "StartDateTime" AS rendered '
                'FROM "sobj_Event" WHERE "Id" = ?', (record,)).fetchone()
            check(row["utc"] == expected,
                  f"{value!r} ({why}) stored {row['utc']!r}; converting it to "
                  f"UTC by hand gives {expected!r}")
            accepted[value] = record

        # -- the read path, with the same string --------------------------
        for shape in ("{f} = {v}", "{f} != {v}", "{f} > {v}", "{f} IN ({v})",
                      "{f} >= {v} AND {f} < {v}"):
            soql = ("SELECT Id FROM Event WHERE "
                    + shape.format(f="StartDateTime", v=value))
            before = world.mark()
            kind, payload = outcome(world, MIKE, soql)
            if kind == "error":
                check(payload["status"] != "INTERNAL",
                      f"`{shape.format(f='StartDateTime', v=value)}` raised "
                      f"INTERNAL: {payload['message']}")
                check(payload["errorCode"] == "MALFORMED_QUERY",
                      f"`{shape.format(f='StartDateTime', v=value)}` refused as "
                      f"{payload['errorCode']}")
                world.unchanged(before, f"a refused read of {value!r}")
                check(value not in accepted,
                      f"createSobjectRecord accepted {value!r} but "
                      f"`WHERE {shape.format(f='StartDateTime', v=value)}` "
                      f"refuses it: an agent cannot read back the record it "
                      f"just wrote")

        # -- and the two write tools that reach a record through a path ----
        for tool, arguments in (
            ("updateSobjectRecord",
             {"sobject-name": "Event", "id": account_event,
              "body": {"StartDateTime": value}}),
            ("updateRelatedRecord",
             {"sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
              "relationship-path": "Events",
              "body": {"StartDateTime": value}}),
        ):
            before = world.mark()
            result = world.call(MIKE, tool, **arguments)
            if result["isError"]:
                error = result["structuredContent"]["error"]
                check(error["status"] != "INTERNAL",
                      f"{tool}({value!r} — {why}) raised INTERNAL: "
                      f"{error['message']}")
                world.unchanged(before, f"a refused {tool} with {value!r}")

    check(len(accepted) >= 4,
          f"only {len(accepted)} of the {len(EDGE_INSTANTS)} instants were "
          f"accepted; this test then says almost nothing about the accepted "
          f"path")

    # Half-hour offsets are the classic arithmetic slip: +05:30 is not +05:00,
    # and the record must land in the local day its *UTC* instant belongs to.
    half_hour = accepted.get("2026-08-17T12:00:00+05:30")
    check(half_hour is not None,
          "the half-hour-offset instant was refused, so the arithmetic below "
          "is untested")
    if half_hour:
        # 12:00+05:30 is 06:30Z: 23:30 *yesterday* in Los Angeles and 07:30
        # today in London. An implementation that dropped the :30 (or read the
        # offset as +05:00) would put it on the same day for both.
        for user, inside, outside in ((MIKE, "YESTERDAY", "TODAY"),
                                      (SAM, "TODAY", "YESTERDAY")):
            for literal, wanted in ((inside, True), (outside, False)):
                rows = world.ids(user, f"SELECT Id FROM Event WHERE "
                                       f"StartDateTime = {literal} ORDER BY Id")
                check((half_hour in rows) == wanted,
                      f"[{NAMES[user]}] 2026-08-17T12:00+05:30 is 06:30Z, which "
                      f"is {inside.lower()} in this zone, but "
                      f"`StartDateTime = {literal}` "
                      f"{'left it out' if wanted else 'returned it'}")


# ---------------------------------------------------------------------------
# 18. The plan-time walk has to reach every node
# ---------------------------------------------------------------------------
#
# Round 2's fix moved type checking out of the per-row evaluator into
# `_check_comparison`, called from a plan-time walk of the WHERE tree. A walk
# is exactly the kind of thing that misses a branch: `NOT`, the far side of an
# `OR`, the fourth element of an `IN` list, the inside of a subquery. Each of
# those is a place where a malformed predicate could go back to being answered
# `[]` for whoever happens to see no rows.

#: (object, an invalid temporal predicate, an always-false predicate, prose)
BAD_TEMPORAL = (
    ("Event", "StartDateTime LIKE TODAY", "Subject = 'zzz nothing zzz'",
     "LIKE against a date literal"),
    ("Event", "ActivityDate = 2026-08-17T00:00:00Z", "Subject = 'zzz nothing zzz'",
     "a datetime literal against a Date field"),
    ("Event", "StartDateTime = 2026-08-17", "Subject = 'zzz nothing zzz'",
     "a bare date against a DateTime field"),
    ("Opportunity", "CloseDate = LAST_N_DAYS:0", "Name = 'zzz nothing zzz'",
     "an argument below the floor"),
    ("Opportunity", "CloseDate = LAST_N_DAYS:1000", "Name = 'zzz nothing zzz'",
     "an argument above the ceiling — round 2's crash, now a refusal"),
    ("Opportunity", "CloseDate = NEXT_FISCAL_FORTNIGHT", "Name = 'zzz nothing zzz'",
     "a literal nobody implements"),
    ("Opportunity", "StageName = TODAY", "Name = 'zzz nothing zzz'",
     "a date literal against a picklist"),
    ("Opportunity", "CloseDate > null", "Name = 'zzz nothing zzz'",
     "an ordering operator applied to null"),
    ("Lead", "CreatedDate LIKE TODAY", "LastName = 'zzz nothing zzz'",
     "LIKE on a date field, asked by a user who can see no Leads"),
)


def where_framings(sobject: str, bad: str, never: str) -> dict[str, str]:
    """One invalid predicate, buried in fourteen shapes of the same tree."""
    select = f"SELECT Id FROM {sobject} WHERE "
    return {
        "alone": f"{select}{bad}",
        "parenthesised five deep": f"{select}((((({bad})))))",
        "negated": f"{select}NOT ({bad})",
        "double negated": f"{select}NOT (NOT ({bad}))",
        "third conjunct": f"{select}{never} AND {never} AND {bad}",
        "nested right-hand conjunct":
            f"{select}{never} AND ({never} AND ({never} AND {bad}))",
        "far side of an OR": f"{select}{never} OR ({never} OR ({never} OR {bad}))",
        "inside NOT (… AND …)": f"{select}NOT ({never} AND {bad})",
        "inside NOT (… OR …)": f"{select}NOT ({bad} OR {never})",
        "mixed with a true conjunct": f"{select}Id != null AND {bad}",
        "with LIMIT 0": f"{select}{never} AND {bad} LIMIT 0",
        "with LIMIT 1 OFFSET 5": f"{select}{never} AND {bad} LIMIT 1 OFFSET 5",
        "counted": f"SELECT COUNT() FROM {sobject} WHERE {never} AND {bad}",
        "counted on a field":
            f"SELECT COUNT(Id) total FROM {sobject} WHERE {never} AND {bad}",
        "ordered": f"{select}{never} AND {bad} ORDER BY Id DESC NULLS LAST",
    }


def test_plan_time_type_checking_reaches_every_node_of_the_query() -> None:
    """Nine invalid predicates × fifteen tree shapes × two callers, one verdict."""
    world = World()

    for sobject, bad, never, why in BAD_TEMPORAL:
        per_user = {}
        for user in USERS:
            framings = where_framings(sobject, bad, never)
            verdicts: dict[str, str] = {}
            for label, soql in framings.items():
                before = world.mark()
                kind, payload = outcome(world, user, soql)
                if kind == "ok":
                    verdicts[label] = "ANSWERED"
                    continue
                verdicts[label] = payload["errorCode"]
                check(payload["status"] != "INTERNAL",
                      f"[{NAMES[user]}] {why}, {label}: raised INTERNAL — {soql}")
                world.unchanged(before, f"[{NAMES[user]}] {why}, {label}")
            check(verdicts["alone"] != "ANSWERED",
                  f"[{NAMES[user]}] {why}: the bare query was answered — "
                  f"{framings['alone']}")
            disagreeing = {label: code for label, code in verdicts.items()
                           if code != verdicts["alone"]}
            check(not disagreeing,
                  f"[{NAMES[user]}] {why}: `{bad}` is {verdicts['alone']} alone "
                  f"but {disagreeing} when buried in the tree. The plan-time "
                  f"walk has to visit every comparison node, or an agent that "
                  f"writes the same question with an extra NOT gets a "
                  f"plausible, silent []")
            per_user[user] = verdicts["alone"]
        check(per_user[MIKE] == per_user[SAM],
              f"{why}: {per_user[MIKE]} for Mike and {per_user[SAM]} for Sam — "
              f"validity is a property of the query, and here it tracks how "
              f"many rows the caller can see")

    # The same walk, in the two places a WHERE clause is not the query's own:
    # an IN list (every element, not just the first) and a subquery.
    for position, elements in (
        ("first", "(LAST_N_DAYS:0, TODAY, YESTERDAY)"),
        ("middle", "(TODAY, LAST_N_DAYS:0, YESTERDAY)"),
        ("last", "(TODAY, YESTERDAY, LAST_N_DAYS:0)"),
        ("last of a long list",
         "(" + ", ".join(["TODAY"] * 40 + ["LAST_N_DAYS:0"]) + ")"),
    ):
        for user in USERS:
            for prefix in ("", "Name = 'zzz nothing zzz' AND "):
                refused_cleanly(
                    world, user,
                    f"SELECT Id FROM Opportunity WHERE {prefix}CloseDate IN "
                    f"{elements}",
                    f"an out-of-range argument in the {position} element of an "
                    f"IN list")

    for user in USERS:
        for label, soql in (
            ("a subquery's WHERE",
             "SELECT Id, (SELECT Id FROM Events WHERE StartDateTime LIKE TODAY) "
             "FROM Account"),
            ("a subquery's WHERE under a false outer filter",
             "SELECT Id, (SELECT Id FROM Events WHERE StartDateTime LIKE TODAY) "
             "FROM Account WHERE Name = 'zzz nothing zzz'"),
            ("a subquery's out-of-range argument",
             "SELECT Id, (SELECT Id FROM Tasks WHERE ActivityDate = "
             "LAST_N_DAYS:1000) FROM Account WHERE Name = 'zzz nothing zzz'"),
            ("a parent path",
             "SELECT Id FROM Contact WHERE Account.CreatedDate LIKE TODAY"),
            ("a parent path behind a false filter",
             "SELECT Id FROM Contact WHERE LastName = 'zzz nothing zzz' AND "
             "Account.CreatedDate = LAST_N_DAYS:1000"),
            ("a parent path in the subquery of a counted query",
             "SELECT COUNT() FROM OpportunityLineItem WHERE "
             "Opportunity.CloseDate = 2026-08-17T00:00:00Z"),
        ):
            refused_cleanly(world, user, soql,
                            f"an invalid temporal comparison in {label}")


# ---------------------------------------------------------------------------
# 19. Checking earlier must not mean telling more
# ---------------------------------------------------------------------------


def test_a_temporal_refusal_never_reveals_a_field_or_an_object() -> None:
    """The order of the plan-time passes: paths, then types, then rows."""
    world = World()

    #: Framings that put a field name somewhere a temporal check happens.
    framings = (
        "SELECT Id FROM Case WHERE {f} = TODAY",
        "SELECT Id FROM Case WHERE Subject = 'zzz nothing zzz' AND {f} = TODAY",
        "SELECT Id FROM Case WHERE NOT ({f} LIKE TODAY)",
        "SELECT Id FROM Case WHERE {f} IN (TODAY, YESTERDAY)",
        "SELECT Id FROM Case WHERE {f} = LAST_N_DAYS:1000",
        "SELECT Id FROM Case WHERE {f} > null",
        "SELECT Id FROM Case ORDER BY {f} DESC",
        "SELECT Id FROM Case WHERE CreatedDate = TODAY ORDER BY {f}",
        "SELECT COUNT() FROM Case WHERE {f} = TODAY",
        "SELECT Id, (SELECT Id FROM Cases WHERE {f} = TODAY) FROM Account",
    )
    for framing in framings:
        hidden = world.query_error(MIKE, framing.format(f="Internal_Notes__c"))
        absent = world.query_error(MIKE, framing.format(f="No_Such_Field__c"))
        check(hidden is not None and absent is not None,
              f"one of the two field probes was answered in {framing!r}: "
              f"hidden={hidden} absent={absent}")
        if hidden is None or absent is None:
            continue
        check(hidden["errorCode"] == absent["errorCode"] == "INVALID_FIELD"
              and hidden["status"] == absent["status"]
              and hidden["message"].replace("Internal_Notes__c", "X")
              == absent["message"].replace("No_Such_Field__c", "X"),
              f"in {framing!r} a field Mike cannot read answered {hidden} and a "
              f"field that does not exist answered {absent}. The type check now "
              f"runs at plan time; it must still run *after* path resolution, "
              f"or the shape of the error tells the agent which hidden fields "
              f"exist and what type they are")
        # Sam can read the field, so for Sam the same string is a *type*
        # refusal. That asymmetry is the documented pair — and it is only safe
        # because Mike's two answers above are identical.
        readable = world.query_error(SAM, framing.format(f="Internal_Notes__c"))
        check(readable is None or readable["errorCode"] in
              ("MALFORMED_QUERY", "INVALID_FIELD"),
              f"[sam] {framing!r} on a field she can read answered {readable}")

    # An object nobody has: the object check comes first, so a hostile temporal
    # predicate cannot turn "no such object" into "this object exists and your
    # predicate is malformed".
    for predicate in ("", " WHERE CreatedDate = TODAY",
                      " WHERE CreatedDate LIKE TODAY",
                      " WHERE CreatedDate = LAST_N_DAYS:1000",
                      " WHERE Whatever__c = NEXT_FISCAL_FORTNIGHT",
                      " WHERE CreatedDate = TODAY ORDER BY CreatedDate"):
        for user in USERS:
            missing = world.query_error(
                user, f"SELECT Id FROM Nonexistent__c{predicate}")
            other = world.query_error(
                user, f"SELECT Id FROM AlsoNotThere__c{predicate}")
            real = world.query_error(user, f"SELECT Id FROM Case{predicate}")
            check(missing is not None and other is not None
                  and missing["errorCode"] == other["errorCode"]
                  and missing["message"].replace("Nonexistent__c", "X")
                  == other["message"].replace("AlsoNotThere__c", "X")
                  and missing["status"] != "INTERNAL",
                  f"[{NAMES[user]}] two objects that do not exist answered "
                  f"{missing} and {other} for `{predicate}`")
            # Either the object is reported missing, or the query never got as
            # far as looking a name up — in which case the *same* query against
            # a real object is refused identically, so the answer carries no
            # information about which objects the org has.
            lexical = (real is not None
                       and real["errorCode"] == missing["errorCode"]
                       and real["message"] == missing["message"])
            check(missing["errorCode"] == "INVALID_TYPE" or lexical,
                  f"[{NAMES[user]}] `SELECT Id FROM Nonexistent__c{predicate}` "
                  f"answered {missing}, while the same predicate against a real "
                  f"object answers {real}. An object that is not there answers "
                  f"INVALID_TYPE, or the query is refused before any name is "
                  f"resolved; anything in between makes the error code a probe "
                  f"for which objects exist")

    # The mirror image on the write side: a body naming a field Mike cannot
    # read must not be distinguishable from one naming a field nobody has, even
    # when the value is a hostile datetime.
    for value in ("2026-08-17T20:00:00Z", "0001-01-01T00:00:00+14:00",
                  "not a datetime at all"):
        before = world.mark()
        hidden = world.error(MIKE, "updateSobjectRecord", **{
            "sobject-name": "Case", "id": CASE_LATENCY,
            "body": {"Internal_Notes__c": value}})
        absent = world.error(MIKE, "updateSobjectRecord", **{
            "sobject-name": "Case", "id": CASE_LATENCY,
            "body": {"No_Such_Field__c": value}})
        check(hidden is not None and absent is not None
              and hidden["errorCode"] == absent["errorCode"]
              and hidden["message"].replace("Internal_Notes__c", "X")
              == absent["message"].replace("No_Such_Field__c", "X"),
              f"writing {value!r} to a hidden field answered {hidden} and to a "
              f"nonexistent field answered {absent}")
        world.unchanged(before, f"two refused writes of {value!r}")


# ---------------------------------------------------------------------------
# 20. A literal resolved through a relationship
# ---------------------------------------------------------------------------


def test_date_literals_through_a_relationship_resolve_in_the_callers_zone() -> None:
    """A subquery and a parent path are still the running user's day."""
    world = World()

    #: Events hung off the Account both users can see, straddling both
    #: midnights: 05:00Z is yesterday in Los Angeles and today in London,
    #: 23:30Z is today in Los Angeles and tomorrow in London.
    children = {}
    for label, instant in (("la yesterday", "2026-08-17T05:00:00Z"),
                           ("shared noon", "2026-08-17T12:00:00Z"),
                           ("london tomorrow", "2026-08-17T23:30:00Z"),
                           ("la tomorrow", "2026-08-18T09:00:00Z")):
        children[label] = world.create(MIKE, "Event", {
            "Subject": f"related {label}", "OwnerId": MIKE,
            "WhatId": NORTHWIND_ACCOUNT, "DurationInMinutes": 60,
            "StartDateTime": instant, "ActivityDate": "2026-08-17",
        })
    check(all(children.values()), "a related Event failed to create")

    stored = world.stored("Event", "StartDateTime", "datetime")
    ours = set(children.values())
    answers: dict[tuple[str, str], list[str]] = {}
    for user in USERS:
        today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[user])).date()
        visible = set(world.visible(user, "Event"))
        check(ours <= visible,
              f"[{NAMES[user]}] cannot see the related Events {sorted(ours)}")
        for literal in ("TODAY", "YESTERDAY", "TOMORROW", "THIS_WEEK"):
            low, high = bounds(literal, ZONES[user], "datetime", today)
            expected = [rid for rid in expected_ids(
                sorted(visible), stored, "=", low, high) if rid in ours]

            rows = world.ok(
                user, "soqlQuery",
                query=f"SELECT Id, (SELECT Id FROM Events WHERE StartDateTime = "
                      f"{literal} ORDER BY Id) FROM Account WHERE Id = "
                      f"'{NORTHWIND_ACCOUNT}'")
            through_subquery = [
                child["Id"]
                for parent in rows for child in (parent.get("Events") or [])
                if child["Id"] in ours
            ]
            check(through_subquery == expected,
                  f"[{NAMES[user]}] the subquery `(SELECT Id FROM Events WHERE "
                  f"StartDateTime = {literal})` returned {through_subquery}, "
                  f"but [{low}, {high}) — the window for this user's zone — "
                  f"contains {expected}")

            # The same question asked the other way round must agree: a literal
            # inside a subquery is resolved once, for the running user, not per
            # parent row and not in the parent's zone.
            flat = [rid for rid in world.ids(
                user, f"SELECT Id FROM Event WHERE WhatId = "
                      f"'{NORTHWIND_ACCOUNT}' AND StartDateTime = {literal} "
                      f"ORDER BY Id") if rid in ours]
            check(flat == expected,
                  f"[{NAMES[user]}] the flat query gave {flat} where the "
                  f"subquery gave {through_subquery} for {literal}")
            answers[(NAMES[user], literal)] = expected

    check(answers[("mike", "TODAY")] != answers[("sam", "TODAY")],
          f"the two zones selected the same children for TODAY "
          f"({answers[('mike', 'TODAY')]}), so nothing above shows that a "
          f"subquery resolves the literal in the *caller's* zone")

    # The parent side. `Opportunity.CloseDate` is a Date, so it must be
    # zone-free through the traversal exactly as it is at the top level; and
    # `Account.CreatedDate` is a DateTime, checked against the oracle for each
    # user separately. (No Account in the seed was created near either local
    # midnight, so this half pins the arithmetic rather than a zone split.)
    line_parent = {
        row["Id"]: row["parent"]
        for row in world.conn.execute(
            'SELECT l."Id" AS "Id", o."CloseDate" AS parent '
            'FROM "sobj_OpportunityLineItem" l JOIN "sobj_Opportunity" o '
            'ON o."Id" = l."OpportunityId" WHERE l."IsDeleted" = 0')
    }
    contact_parent = {
        row["Id"]: row["parent"]
        for row in world.conn.execute(
            'SELECT c."Id" AS "Id", a."_utc_CreatedDate" AS parent '
            'FROM "sobj_Contact" c JOIN "sobj_Account" a '
            'ON a."Id" = c."AccountId" WHERE c."IsDeleted" = 0')
    }
    for user in USERS:
        today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[user])).date()
        for sobject, path, parents, data_type, literals in (
            ("OpportunityLineItem", "Opportunity.CloseDate", line_parent, "date",
             ("THIS_MONTH", "NEXT_MONTH", "THIS_FISCAL_QUARTER")),
            ("Contact", "Account.CreatedDate", contact_parent, "datetime",
             ("LAST_N_YEARS:5", "THIS_YEAR", "LAST_N_DAYS:400")),
        ):
            population = world.visible(user, sobject)
            for literal in literals:
                low, high = full_bounds(literal, ZONES[user], data_type, today)
                expected = expected_ids(population, parents, "=", low, high)
                got = world.ids(
                    user, f"SELECT Id FROM {sobject} WHERE {path} = {literal} "
                          f"ORDER BY Id")
                check(got == expected,
                      f"[{NAMES[user]}] {sobject} filtered on the parent's "
                      f"{path} = {literal} gave {got}; the parents' stored "
                      f"values put [{low}, {high}) at {expected}")

    shared = set(world.visible(MIKE, "OpportunityLineItem")) & set(
        world.visible(SAM, "OpportunityLineItem"))
    check(shared, "the two users share no OpportunityLineItem to compare")
    for literal in ("THIS_MONTH", "NEXT_MONTH", "THIS_QUARTER"):
        query = (f"SELECT Id FROM OpportunityLineItem WHERE "
                 f"Opportunity.CloseDate = {literal} ORDER BY Id")
        check(set(world.ids(MIKE, query)) & shared
              == set(world.ids(SAM, query)) & shared,
              f"`Opportunity.CloseDate = {literal}` differed between the zones; "
              f"a Date has no timezone, through a relationship or not")


# ---------------------------------------------------------------------------
# 21. A related write with a bad clock, at every arity
# ---------------------------------------------------------------------------


def test_a_related_write_with_a_bad_clock_refuses_without_touching_a_row() -> None:
    """0, 1 and many matches × a hostile datetime. Nothing is ever written."""
    world = World()

    empty = "001Wt0000001eeXIAQ"  # an Account with no Tasks at all
    one = NORTHWIND_ACCOUNT       # …and one with exactly one
    matched = world.ok(MIKE, "getRelatedRecords", **{
        "sobject-name": "Account", "id": one, "relationship-path": "Tasks"})
    check(len(matched) == 1,
          f"Account {one} has {len(matched)} Tasks; this test needs exactly one "
          f"so that the arity-1 case really is arity 1")
    lone = matched[0]["Id"]

    many = [world.create(MIKE, "Task", {
        "Subject": f"fanout {i}", "Status": "Not Started",
        "ActivityDate": "2026-08-17", "WhatId": empty, "OwnerId": MIKE,
    }) for i in range(3)]
    check(all(many), "the fan-out Tasks failed to create")

    def stamps() -> dict[str, Any]:
        return {row["Id"]: (row["ActivityDate"], row["LastModifiedDate"])
                for row in world.conn.execute(
                    'SELECT "Id", "ActivityDate", "LastModifiedDate" '
                    'FROM "sobj_Task" WHERE "IsDeleted" = 0')}

    for value, why in (("0001-01-01T00:00:00+14:00", "a datetime with no UTC form"),
                       ("2026-02-30", "a date that does not exist"),
                       ("2026-08-17T25:61:00Z", "an impossible clock"),
                       ("2026-08-19", "a perfectly good date")):
        for account, arity in ((empty, "many"), (one, "one")):
            before_state, before_rows = world.mark(), stamps()
            result = world.call(MIKE, "updateRelatedRecord", **{
                "sobject-name": "Account", "id": account,
                "relationship-path": "Tasks", "body": {"ActivityDate": value},
            })
            legal = value == "2026-08-19"
            if arity == "many":
                check(result["isError"],
                      f"a relationship path matching {len(many)} Tasks was "
                      f"allowed to write {value!r} to all of them — a single "
                      f"call must never fan out")
            if result["isError"]:
                error = result["structuredContent"]["error"]
                check(error["status"] != "INTERNAL",
                      f"updateRelatedRecord({value!r} — {why}, arity {arity}) "
                      f"raised INTERNAL: {error['message']}")
                check(stamps() == before_rows,
                      f"a refused related write ({value!r}, arity {arity}) "
                      f"changed a Task row")
                world.unchanged(
                    before_state,
                    f"a refused related write ({value!r}, arity {arity})")
                if arity == "many":
                    check(error["status"] == "FAILED_PRECONDITION",
                          f"an ambiguous relationship path was refused as "
                          f"{error['status']}/{error['errorCode']}, expected "
                          f"FAILED_PRECONDITION")
            else:
                check(legal and arity == "one",
                      f"updateRelatedRecord accepted {value!r} ({why}) at arity "
                      f"{arity}")

    # The legal edit, at arity one, is a real write: it moves the record across
    # local midnight for exactly one of the two users, and records one
    # resource_modified naming the field it changed.
    crossing = world.create(MIKE, "Event", {
        "Subject": "related crossing", "OwnerId": MIKE,
        "WhatId": NORTHWIND_ACCOUNT, "DurationInMinutes": 60,
        "StartDateTime": "2026-08-17T20:00:00Z",
    })
    check(bool(crossing), "the related crossing Event failed to create")

    def membership(literal: str) -> dict[str, bool]:
        return {NAMES[user]: crossing in world.ids(
            user, f"SELECT Id FROM Event WHERE StartDateTime = {literal}")
            for user in USERS}

    check(membership("TODAY") == {"mike": True, "sam": True},
          "20:00Z is today in both zones to begin with")
    before = len(world.effects())
    world.ok(MIKE, "updateRelatedRecord", **{
        "sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
        "relationship-path": "Events", "body": {"StartDateTime":
                                                "2026-08-17T23:30:00Z"}})
    check(membership("TODAY") == {"mike": True, "sam": False}
          and membership("TOMORROW") == {"mike": False, "sam": True},
          f"after a related update to 23:30Z the record must be today in Los "
          f"Angeles and tomorrow in London: {membership('TODAY')} / "
          f"{membership('TOMORROW')}")
    written = [effect for effect in world.effects()[before:]
               if effect["effect_type"] == "resource_modified"]
    check(len(written) == 1 and written[0]["resource_id"] == crossing
          and written[0]["occurred_at"] == FROZEN_META_NOW,
          f"a related update recorded {written}, expected exactly one "
          f"resource_modified for {crossing} at the frozen instant")

    # And deleting through a path that matches more than one record refuses,
    # leaving every candidate in place and in its window.
    before_state = world.mark()
    result = world.call(MIKE, "deleteRelatedRecord", **{
        "sobject-name": "Account", "id": empty, "relationship-path": "Tasks"})
    check(result["isError"],
          "deleteRelatedRecord deleted through a path matching three Tasks")
    world.unchanged(before_state, "a refused related delete")
    survivors = world.ids(MIKE, "SELECT Id FROM Task WHERE ActivityDate = TODAY "
                                "ORDER BY Id")
    check(all(task in survivors for task in many),
          f"a refused fan-out delete removed Tasks from TODAY: {survivors}")


# ---------------------------------------------------------------------------
# 22. The two days a year a zone changes shape
# ---------------------------------------------------------------------------
#
# A window is "local midnight to local midnight", and on a DST transition those
# two midnights are 23 or 25 hours apart. An implementation that computed the
# window as "midnight plus 24 hours", or that took the offset once and reused
# it, is correct on 363 days a year. Both users' transitions are tested,
# because the two zones move on different dates.

#: (user, the local day the zone changes, prose)
DST_DAYS = (
    (MIKE, date(2026, 3, 8), "Los Angeles springs forward: a 23-hour day"),
    (MIKE, date(2025, 11, 2), "Los Angeles falls back: a 25-hour day"),
    (SAM, date(2026, 3, 29), "London springs forward: a 23-hour day"),
    (SAM, date(2025, 10, 26), "London falls back: a 25-hour day"),
)


def instant_text(moment: datetime) -> str:
    """A UTC instant in the form the shadow column and SOQL both use."""
    return (moment.astimezone(timezone.utc).replace(tzinfo=None)
            .isoformat(timespec="seconds") + "Z")


def test_a_window_edge_on_a_dst_transition_uses_that_days_offset() -> None:
    """Both zones, both directions, with records on every edge of the odd day."""
    world = World()
    today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[MIKE])).date()

    probes: dict[str, tuple[str, str]] = {}  # id -> (label, stored instant)
    plans = []
    for user, day, why in DST_DAYS:
        zone = ZoneInfo(ZONES[user])
        low = datetime.combine(day, time(0, 0), zone)
        high = datetime.combine(day + timedelta(days=1), time(0, 0), zone)
        hours = (high.astimezone(timezone.utc)
                 - low.astimezone(timezone.utc)) / timedelta(hours=1)
        check(hours in (23.0, 25.0),
              f"{ZONES[user]} {day} is {hours} hours long — the tz database no "
              f"longer puts a transition there, so {why!r} tests nothing")
        offsets = (low.utcoffset(), (high - timedelta(seconds=1)).utcoffset())
        check(offsets[0] != offsets[1],
              f"{ZONES[user]} does not change offset on {day}: {offsets}")

        span = (today - day).days
        check(1 <= span <= 999,
              f"{day} is {span} days before the frozen clock, which N_DAYS_AGO "
              f"cannot address")

        second = timedelta(seconds=1)
        wanted = {
            "on the opening midnight": (low, True),
            "one second before it": (low - second, False),
            "one second before the closing midnight": (high - second, True),
            "on the closing midnight": (high, False),
        }
        if hours == 25.0:
            # The hour that happens twice. Both instants are 01:30 local, and
            # both belong to this local day.
            ambiguous = datetime.combine(day, time(1, 30), zone)
            wanted["01:30 local, first time round"] = (
                ambiguous.replace(fold=0), True)
            wanted["01:30 local, second time round"] = (
                ambiguous.replace(fold=1), True)
        else:
            # …and the hour that never happens: 02:30 local does not exist on a
            # spring-forward day, but the instants either side of the gap do.
            wanted["just before the gap"] = (
                datetime.combine(day, time(1, 59), zone), True)
            wanted["just after the gap"] = (
                datetime.combine(day, time(3, 1), zone), True)

        for label, (moment, inside) in wanted.items():
            text = instant_text(moment)
            record = world.create_event(
                MIKE, f"dst {NAMES[user]} {day} {label}",
                StartDateTime=text, ActivityDate=day.isoformat())
            check(bool(record), f"a DST probe ({label}) failed to create")
            probes[record] = (f"{ZONES[user]} {day} — {label}", text)
            plans.append((user, day, span, label, record, inside, why))

    # Every probe must be visible to both users, or the cross-zone half below
    # would be comparing different populations rather than different days.
    for user in USERS:
        visible = set(world.visible(user, "Event"))
        check(set(probes) <= visible,
              f"[{NAMES[user]}] cannot see {len(set(probes) - visible)} of the "
              f"DST probes")

    stored = world.stored("Event", "StartDateTime", "datetime")
    for record, (label, text) in probes.items():
        check(stored.get(record) == text,
              f"the DST probe {label} stored {stored.get(record)!r}, not "
              f"{text!r} — every assertion below would be about a different "
              f"instant")

    # The owning user's own transition day, addressed by N_DAYS_AGO.
    for user, day, span, label, record, inside, why in plans:
        rows = world.ids(
            user, f"SELECT Id FROM Event WHERE StartDateTime = N_DAYS_AGO:{span} "
                  f"ORDER BY Id")
        check((record in rows) == inside,
              f"[{NAMES[user]}] {why}: the probe {label!r} "
              f"({probes[record][1]}) was "
              f"{'left out of' if inside else 'returned by'} "
              f"`N_DAYS_AGO:{span}`, the local day {day}. A window runs from "
              f"local midnight to local midnight, and on this day those are "
              f"{'23' if 'springs' in why else '25'} hours apart")

    # …and the whole sweep against the oracle, for *both* users: the other
    # user's zone did not change that day, so they must classify these probes
    # differently. Asserted as exact ids, not merely "they differ".
    differed = False
    for user in USERS:
        population = world.visible(user, "Event")
        for _, day, span, _, _, _, _ in plans:
            literal = f"N_DAYS_AGO:{span}"
            low, high = full_bounds(literal, ZONES[user], "datetime", today)
            expected = [rid for rid in expected_ids(
                population, stored, "=", low, high) if rid in probes]
            got = [rid for rid in world.ids(
                user, f"SELECT Id FROM Event WHERE StartDateTime = {literal} "
                      f"ORDER BY Id") if rid in probes]
            check(got == expected,
                  f"[{NAMES[user]}] {literal} (the local day {day}) selected "
                  f"{[probes[r][0] for r in got]}, hand-computed "
                  f"[{low}, {high}) gives {[probes[r][0] for r in expected]}")
            if user == SAM:
                other = [rid for rid in world.ids(
                    MIKE, f"SELECT Id FROM Event WHERE StartDateTime = "
                          f"{literal} ORDER BY Id") if rid in probes]
                differed = differed or other != got
    check(differed,
          "no transition day was classified differently by the two users, so "
          "this test would pass against an implementation that resolved every "
          "window in one fixed zone")


# ---------------------------------------------------------------------------
# 23. Every tool, replayed at the same frozen instant
# ---------------------------------------------------------------------------


def full_script(world: World) -> list[str]:
    """One pass over all eleven tools, as raw response text."""
    transcript: list[str] = []

    def run(user: str, tool: str, **arguments: Any) -> Any:
        result = world.call(user, tool, **arguments)
        transcript.append(f"{NAMES[user]} {tool} -> {result['content'][0]['text']}")
        return None if result["isError"] else result["structuredContent"]

    for user in USERS:
        run(user, "getUserInfo")
        run(user, "getObjectSchema")
        run(user, "getObjectSchema", **{"object-name": "Event"})
        run(user, "listRecentSobjectRecords", **{"sobject-name": "Case"})
        run(user, "getRelatedRecords", **{"sobject-name": "Account",
                                          "id": NORTHWIND_ACCOUNT,
                                          "relationship-path": "Tasks"})
        run(user, "find", search="FIND {Northwind} IN ALL FIELDS RETURNING "
                                 "Account(Id, Name, CreatedDate)")
        run(user, "soqlQuery", query="SELECT Id, CreatedDate FROM Case "
                                     "WHERE CreatedDate = TODAY ORDER BY Id")

    created = run(MIKE, "createSobjectRecord", **{
        "sobject-name": "Event",
        "body": {"Subject": "replay", "OwnerId": MIKE, "WhatId": NORTHWIND_OPP,
                 "DurationInMinutes": 60, "StartDateTime": "2026-08-17T23:30:00Z",
                 "ActivityDate": "2026-08-18"}})
    record = (created or {}).get("id", "")
    run(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": record,
        "body": {"StartDateTime": "2026-08-17T22:30:00Z"}})
    run(MIKE, "updateRelatedRecord", **{
        "sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
        "relationship-path": "Tasks", "body": {"ActivityDate": "2026-08-20"}})
    for user in USERS:
        run(user, "soqlQuery",
            query=f"SELECT Id, CreatedDate, LastModifiedDate, StartDateTime "
                  f"FROM Event WHERE Id = '{record}'")
    run(MIKE, "deleteSobjectRecord", **{"sobject-name": "Event", "id": record})
    run(MIKE, "deleteRelatedRecord", **{
        "sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
        "relationship-path": "Tasks"})
    run(MIKE, "soqlQuery", query="SELECT COUNT() FROM Task "
                                 "WHERE ActivityDate = LAST_N_DAYS:30")
    return transcript


def test_every_tool_replays_byte_identically_at_the_frozen_instant() -> None:
    """All eleven tools, two episodes, two users — the same bytes and ledger."""
    first, second = World(), World()
    one, two = full_script(first), full_script(second)
    check(len(one) == 22,
          f"the replay script made {len(one)} calls, expected 22 — all eleven "
          f"tools, nine of the calls made twice so both zones are exercised")
    check(one == two,
          "two episodes running the same script at the same frozen instant "
          "differed:\n  " + "\n  ".join(
              f"{a} != {b}" for a, b in zip(one, two) if a != b)[:1200])
    check(first.digest() == second.digest(),
          "…and ended in different world states")

    ledger_one = [{k: v for k, v in effect.items() if k != "seq"}
                  for effect in first.effects()]
    ledger_two = [{k: v for k, v in effect.items() if k != "seq"}
                  for effect in second.effects()]
    check(ledger_one == ledger_two,
          "the two episodes wrote different effects ledgers for the same calls")
    stamps = {effect["occurred_at"] for effect in ledger_one}
    check(stamps == {FROZEN_META_NOW},
          f"the ledger carries {sorted(stamps)}; every row of an episode at a "
          f"frozen instant carries {FROZEN_META_NOW}, reads included")

    # The clock has not moved for either user after all of that, and it still
    # answers each of them in their own zone.
    for user, wall in ((MIKE, "2026-08-17T09:00:00-07:00"),
                       (SAM, "2026-08-17T17:00:00+01:00")):
        check(first.ok(user, "getUserInfo")["localTime"] == wall,
              f"[{NAMES[user]}] localTime moved during the script")
    check(dbkit.get_meta(first.conn, "now") == FROZEN_META_NOW,
          "meta.now moved during the script")


# ---------------------------------------------------------------------------
# 24. "Recent" is a stored instant, not a local day
# ---------------------------------------------------------------------------


def test_recently_viewed_is_a_stored_instant_not_a_local_day() -> None:
    """The one tool whose meaning is temporal and which takes no literal."""
    world = World()

    def seeded(user: str, sobject: str) -> list[str]:
        """The state layer's own answer: last viewed descending, ties on id."""
        return [row["record_id"] for row in world.conn.execute(
            "SELECT record_id FROM recently_viewed WHERE user_id = ? AND "
            "sobject = ? ORDER BY _utc_last_viewed_date DESC, record_id",
            (user, sobject))]

    listed: dict[tuple[str, str], list[str]] = {}
    for user in USERS:
        for sobject in ("Account", "Case", "Contact", "Opportunity"):
            rows = world.ok(user, "listRecentSobjectRecords",
                            **{"sobject-name": sobject})
            got = [row["Id"] for row in rows]
            listed[(user, sobject)] = got
            visible = set(world.visible(user, sobject))
            expected = [rid for rid in seeded(user, sobject) if rid in visible]
            check(got == expected,
                  f"[{NAMES[user]}] listRecentSobjectRecords({sobject}) gave "
                  f"{got}; the view history, most recent first with ties on id "
                  f"and rows this user cannot see dropped, is {expected}")

    # Mike's Case history straddles his local midnight (15:05Z is today in Los
    # Angeles, 03:40Z is yesterday). "Recent" is a list, not a window: an
    # implementation that scoped it to the local day would drop the second one
    # for him and keep it for a London user.
    check(len(listed[(MIKE, "Case")]) == 2,
          f"Mike's recent Cases are {listed[(MIKE, 'Case')]}; the seed views "
          f"one at 15:05Z (today in Los Angeles) and one at 03:40Z (yesterday "
          f"there), and both must be listed — 'recent' is not 'today'")
    check(CASE_LATENCY in listed[(MIKE, "Case")],
          "the 15:05Z view is missing from Mike's recent Cases")

    # Reads do not write view history, so nothing an agent looks at moves the
    # list — and in particular nothing enters it stamped with the frozen clock.
    before = list(listed[(MIKE, "Account")])
    world.ok(MIKE, "soqlQuery", query="SELECT Id FROM Account ORDER BY Id")
    world.ok(MIKE, "getRelatedRecords", **{"sobject-name": "Account",
                                           "id": NORTHWIND_ACCOUNT,
                                           "relationship-path": "Contacts"})
    world.ok(MIKE, "find", search="FIND {Northwind} IN ALL FIELDS RETURNING "
                                  "Account(Id, Name)")
    after = [row["Id"] for row in world.ok(
        MIKE, "listRecentSobjectRecords", **{"sobject-name": "Account"})]
    check(after == before,
          f"reading changed the recent list: {before} -> {after}. "
          f"access.READS_WRITE_VIEW_HISTORY is False, so a query must not make "
          f"a record 'recent'")

    # Nor does creating or modifying one: the docstring's decision is that only
    # a *view* counts, so a record stamped with the frozen instant this second
    # is still not recent. Mike's Event history is empty, which makes this the
    # sharpest possible form of the assertion.
    check(listed[(MIKE, "Account")] and not world.ok(
        MIKE, "listRecentSobjectRecords", **{"sobject-name": "Event"}),
        "Mike's recent Events are not empty to begin with, so 'a record he "
        "just wrote did not enter the list' proves less than it should")
    fresh = world.create_event(MIKE, "recency probe",
                               StartDateTime="2026-08-17T20:00:00Z")
    check(bool(fresh), "the recency probe Event failed to create")
    world.ok(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": fresh, "body": {"Subject": "touched"}})
    world.ok(MIKE, "soqlQuery",
             query=f"SELECT Id FROM Event WHERE Id = '{fresh}'")
    check(world.ok(MIKE, "listRecentSobjectRecords",
                   **{"sobject-name": "Event"}) == [],
          f"a record created, modified and read at the frozen instant entered "
          f"the recent list; only a *view* makes a record recent, and this "
          f"surface has no way to view one")
    check([row["Id"] for row in world.ok(
        MIKE, "listRecentSobjectRecords", **{"sobject-name": "Account"})]
        == before,
        "writing an Event moved the Account list")

    # Two calls at one instant are the same call.
    twice = [world.call(MIKE, "listRecentSobjectRecords",
                        **{"sobject-name": "Account"})["content"][0]["text"]
             for _ in range(2)]
    check(twice[0] == twice[1],
          "listRecentSobjectRecords answered differently on a second call at "
          "the same frozen instant")

    # A deletion takes a record out of the list, exactly as it takes it out of
    # every window, and leaves the rest of the order alone. Sam is the one who
    # may delete a record she has viewed.
    sam_before = listed[(SAM, "Case")]
    check(len(sam_before) == 2,
          f"Sam's recent Cases are {sam_before}; this test needs two")
    doomed = sam_before[0]
    world.ok(SAM, "deleteSobjectRecord", **{"sobject-name": "Case",
                                            "id": doomed})
    after = [row["Id"] for row in world.ok(
        SAM, "listRecentSobjectRecords", **{"sobject-name": "Case"})]
    check(after == [rid for rid in sam_before if rid != doomed],
          f"deleting {doomed} changed the recent list by more than that record: "
          f"{sam_before} -> {after}")
    check(world.ids(SAM, f"SELECT Id FROM Case WHERE Id = '{doomed}'") == [],
          "a deleted Case is still addressable, so its absence from the recent "
          "list says nothing about deletion")


# ---------------------------------------------------------------------------
# 25. The profile picks the tools; the user picks the clock
# ---------------------------------------------------------------------------


def test_the_profile_selects_tools_and_the_user_selects_the_clock() -> None:
    """(episode × profile × user): the three axes must stay independent."""
    world = World()
    profiles = sorted(tool_schema.PROFILES)
    check(len(profiles) == 4,
          f"this org exposes {len(profiles)} server profiles, expected 4")

    #: The same temporal question, asked through every profile that has the
    #: tool. The profile is a *tool set*, not a persona: it cannot change what
    #: TODAY means.
    query = ("SELECT Id, CreatedDate FROM Case WHERE CreatedDate = TODAY "
             "ORDER BY Id")
    for user in USERS:
        answers = {}
        for profile in profiles:
            server = world.server(user, profile)
            names = {tool["name"] for tool in server.list_tools()}
            if "soqlQuery" not in names:  # pragma: no cover - all four have it
                continue
            result = server.call_tool("soqlQuery", {"query": query})
            answers[profile] = result["content"][0]["text"]
        check(len(set(answers.values())) == 1,
              f"[{NAMES[user]}] `{query}` answered differently depending on the "
              f"server profile: {answers}")
        expected = "[]" if user == MIKE else CASE_LATENCY
        check(expected in list(answers.values())[0],
              f"[{NAMES[user]}] the profile sweep answered "
              f"{list(answers.values())[0]!r}, which is not this user's day")

    # A tool outside the profile is *absent*, not refused: it must not answer
    # PERMISSION_DENIED, which would tell the agent the tool exists elsewhere.
    for profile in profiles:
        server = world.server(MIKE, profile)
        present = {tool["name"] for tool in server.list_tools()}
        for tool in sorted(TOOLS):
            if tool in present:
                continue
            result = server.call_tool(tool, {"sobject-name": "Event"})
            error = result["structuredContent"]["error"]
            check(result["isError"] and "Unknown tool" in error["message"]
                  and error["status"] != "PERMISSION_DENIED",
                  f"{profile} answered {error} for the absent tool {tool}; a "
                  f"tool outside the profile does not exist")

    # A record written through one profile is read through another at the same
    # instant — the clock belongs to the episode, not to the connection.
    mutations = world.server(MIKE, "platform/sobject-mutations")
    made = mutations.call_tool("createSobjectRecord", {
        "sobject-name": "Event",
        "body": {"Subject": "profile crossing", "OwnerId": MIKE,
                 "WhatId": NORTHWIND_OPP, "DurationInMinutes": 60,
                 "StartDateTime": "2026-08-17T23:30:00Z"}})
    check(not made["isError"],
          f"the mutations profile could not create: {made['structuredContent']}")
    record = made["structuredContent"]["id"]
    reads = world.server(SAM, "platform/sobject-reads")
    rows = reads.call_tool("soqlQuery", {
        "query": f"SELECT Id, CreatedDate FROM Event WHERE Id = '{record}'"})
    check(not rows["isError"]
          and rows["structuredContent"][0]["CreatedDate"] == FROZEN_API,
          f"a record written through the mutations profile reads back as "
          f"{rows['structuredContent']} through the reads profile")
    for user, literal in ((MIKE, "TODAY"), (SAM, "TOMORROW")):
        server = world.server(user, "platform/sobject-reads")
        answer = server.call_tool("soqlQuery", {
            "query": f"SELECT Id FROM Event WHERE StartDateTime = {literal} AND "
                     f"Id = '{record}'"})
        check(not answer["isError"] and answer["structuredContent"]
              == [{"Id": record}],
              f"[{NAMES[user]}] 23:30Z is {literal} for this user, but the "
              f"reads profile answered {answer['structuredContent']}")

    # The control that isolates the axis: Alex Chen exists twice in this org on
    # the *same profile*, once in each office. Same permissions, same clock,
    # different day.
    identities = {}
    twins = {}
    for user in (ALEX_LA, ALEX_LONDON):
        identity = world.ok(user, "getUserInfo")
        identities[user] = identity
        twins[user] = world.create(user, "Event", {
            "Subject": f"twin {NAMES[user]}", "OwnerId": user,
            "DurationInMinutes": 60, "StartDateTime": "2026-08-17T23:30:00Z"})
        check(bool(twins[user]), f"[{NAMES[user]}] failed to create an Event")
    check(identities[ALEX_LA]["profile"] == identities[ALEX_LONDON]["profile"]
          == world.ok(MIKE, "getUserInfo")["profile"] == "Standard User",
          f"the twins are not on Mike's profile: "
          f"{[identities[u]['profile'] for u in (ALEX_LA, ALEX_LONDON)]}")
    check(identities[ALEX_LA]["localTime"] == "2026-08-17T09:00:00-07:00"
          and identities[ALEX_LONDON]["localTime"] == "2026-08-17T17:00:00+01:00",
          f"one frozen instant did not render as two wall clocks: "
          f"{identities[ALEX_LA]['localTime']} / "
          f"{identities[ALEX_LONDON]['localTime']}")
    for user, today, tomorrow in ((ALEX_LA, True, False),
                                  (ALEX_LONDON, False, True)):
        found = {
            literal: twins[user] in world.ids(
                user, f"SELECT Id FROM Event WHERE StartDateTime = {literal}")
            for literal in ("TODAY", "TOMORROW")
        }
        check(found == {"TODAY": today, "TOMORROW": tomorrow},
              f"[{NAMES[user]}] the same instant on the same profile gave "
              f"{found}; the timezone is a property of the running user, not "
              f"of the profile or the org")


# ###########################################################################
#
#  ROUND 4 — tests 26-35
#
#  Round 3 found two bugs and both had the same shape: **a string an agent is
#  free to type reached raw Python arithmetic and came back as `INTERNAL` /
#  `UNKNOWN_EXCEPTION`**, which `service/errors.py` defines to mean *this app is
#  broken* rather than *your request was refused*. One was a `:n` argument whose
#  spelling defeated a length check (`"0" * 5000 + "1"`); the other an ISO
#  datetime whose UTC form does not exist (`0001-01-01T00:00:00+14:00`). Both
#  are fixed, and the fix is a *shared* one: `errors.MAX_NUMBER_DIGITS` now
#  bounds the spelling of every number in the query parser, the date-literal
#  parser and the write coercion, and `recurrence.parse_datetime` refuses a
#  value whose normalised instant is outside the calendar.
#
#  A shared fix has shared blast radius, so these ten tests go after the same
#  mechanism everywhere it now lives, and after the places the bug report named
#  as *still open* when it was written (`reads.py`'s `LIMIT`/`OFFSET` and its
#  bare numeric literal in `WHERE`):
#
#   26. every numeric slot in the grammar — the direct regression for the two
#       sibling crash sites, drained as (slot × spelling).
#   27. the same class one level up: a WHERE tree deep enough to exhaust the
#       *interpreter*, not the arithmetic.
#   28. the calendar-edge datetime in every slot round 3's test could not
#       reach: Date fields, IN lists, subqueries, parent paths, ORDER BY.
#   29. the write side's rollback, at six increasing failure depths, measured
#       by what the org's automation did *not* do.
#   30. …and none of it may become an oracle: the same hostile string judged
#       identically by four users and four profiles, and against a hidden
#       field/object exactly as against an absent one.
#   31. the fix must preserve meaning, not just refuse: one instant spelled
#       many ways is one question — in each user's zone.
#   32. `LIMIT`/`OFFSET` are the crash site's neighbours; they must slice a
#       temporal answer without changing it.
#   33. the *inside* of the `:n` cliff: the ceiling argument of all 21 families
#       against the independent oracle, in both zones.
#   34. the third home of the shared bound — a number in a write body.
#   35. the accepted half of the datetime fix: records at the ends of the
#       calendar have to sort, render and window like any other.
#
# ###########################################################################

#: Salesforce REST ``StatusCode`` values, written out here rather than imported
#: from ``service/errors.py``: a test that takes its vocabulary from the code
#: under test can never notice that code inventing a word. ``UNKNOWN_EXCEPTION``
#: is a real REST code but is deliberately **not** here — it is the one this app
#: pairs with ``INTERNAL``, i.e. with its own bugs.
REST_CODES = frozenset({
    "MALFORMED_QUERY", "INVALID_TYPE", "INVALID_FIELD",
    "INVALID_FIELD_FOR_INSERT_UPDATE", "INVALID_OR_NULL_FOR_RESTRICTED_PICKLIST",
    "INVALID_CROSS_REFERENCE_KEY", "MALFORMED_ID", "REQUIRED_FIELD_MISSING",
    "FIELD_CUSTOM_VALIDATION_EXCEPTION", "FIELD_INTEGRITY_EXCEPTION",
    "DUPLICATE_VALUE", "STRING_TOO_LONG", "INSUFFICIENT_ACCESS_OR_READONLY",
    "ENTITY_IS_DELETED", "DELETE_FAILED", "NOT_FOUND", "OPERATION_TOO_LARGE",
})

#: Vocabulary that belongs to *this implementation* and must never reach an
#: agent. A Python exception class name is the signature of round 3's two bugs;
#: ``sqlite3``, ``CHECK constraint`` and ``_utc_`` are the same failure one
#: layer down — the storage engine and the shadow columns that hold the UTC
#: instant are ours, and no Salesforce error names them.
IMPLEMENTATION_LEAK = re.compile(
    r"\b[A-Z][A-Za-z]*(?:Error|Exception)\b"
    r"|Traceback"
    r"|\bsqlite3\b"
    r"|CHECK constraint"
    r"|_utc_"
)


def clean_error(payload: dict, why: str, *, code: str | None = None,
                typed: Iterable[str] = ()) -> None:
    """Three things every refusal owes the agent, checked in one place.

    ``typed`` (round 5) are strings the *agent* put in the request. Echoing a
    name the agent chose is not a leak — an agent that asks for ``_utc_Events``
    has to be told which token was not understood — so those are blanked before
    the leak check runs. Callers that pass nothing are unaffected.
    """
    check(payload["status"] != "INTERNAL",
          f"{why}: raised INTERNAL ({payload['message'][:140]}). This app "
          f"defines INTERNAL as its own bug; a string an agent can type must be "
          f"refused, not crashed on")
    check(payload["errorCode"] in REST_CODES,
          f"{why}: refused as {payload['errorCode']}, which is not one of the "
          f"REST codes this surface borrows")
    leak = IMPLEMENTATION_LEAK.search(blanked(payload["message"], *typed))
    check(leak is None,
          f"{why}: the message quotes this mock's internals "
          f"({leak.group(0) if leak else ''!r} in "
          f"{payload['message'][:140]!r}). An agent reads error text; it must "
          f"be Salesforce's vocabulary, not Python's or SQLite's")
    if code is not None:
        check(payload["errorCode"] == code,
              f"{why}: refused as {payload['errorCode']}, expected {code}")


def verdict(world: World, user: str, soql: str, why: str) -> tuple[str, Any]:
    """``("ok", rows)`` or ``("<errorCode>", error)`` — wire checked, rollback checked."""
    before = world.mark()
    kind, payload = outcome(world, user, soql)
    if kind == "ok":
        return "ok", payload
    clean_error(payload, f"[{NAMES[user]}] {why}")
    world.unchanged(before, f"[{NAMES[user]}] {why} (a refused read)")
    return payload["errorCode"], payload


# ---------------------------------------------------------------------------
# 26. Every number an agent can type, in every slot that takes one
# ---------------------------------------------------------------------------
#
# Round 3's bug report named three sites for one defect and only one of them
# was fixed at the time it was written: `recurrence.py`'s `:n` argument, and
# `reads.py`'s `LIMIT`/`OFFSET` and bare numeric literal in `WHERE`. All three
# convert an agent-supplied digit string with `int()`, and `int()` is not total:
# CPython refuses a decimal string past `sys.get_int_max_str_digits()`. The
# bound now lives in `errors.MAX_NUMBER_DIGITS` and is supposed to be *shared*,
# so this test asks every slot the same ten questions and requires one answer.

#: ``{n}`` is the agent's number. Ten slots: two clause-level, six inside an
#: expression, one inside a subquery and one that is a date literal's argument.
NUMERIC_SLOTS = (
    ("LIMIT", "SELECT Id FROM Event ORDER BY Id LIMIT {n}"),
    ("OFFSET", "SELECT Id FROM Event ORDER BY Id LIMIT 5 OFFSET {n}"),
    ("a bare integer in WHERE",
     "SELECT Id FROM Event WHERE DurationInMinutes = {n} ORDER BY Id"),
    ("the integer part of a decimal",
     "SELECT Id FROM Event WHERE DurationInMinutes = {n}.5 ORDER BY Id"),
    ("a negated number",
     "SELECT Id FROM Event WHERE DurationInMinutes = -{n} ORDER BY Id"),
    ("an element of an IN list",
     "SELECT Id FROM Event WHERE DurationInMinutes IN (1, {n}, 3) ORDER BY Id"),
    ("a number under a date literal",
     "SELECT Id FROM Event WHERE StartDateTime = TODAY AND "
     "DurationInMinutes = {n}"),
    ("a subquery's LIMIT",
     "SELECT Id, (SELECT Id FROM Events LIMIT {n}) FROM Account ORDER BY Id"),
    ("a subquery's WHERE",
     "SELECT Id, (SELECT Id FROM Events WHERE DurationInMinutes = {n}) "
     "FROM Account ORDER BY Id"),
    ("a COUNT query's LIMIT", "SELECT COUNT() FROM Event LIMIT {n}"),
    ("the argument of a date literal",
     "SELECT Id FROM Opportunity WHERE CloseDate = LAST_N_DAYS:{n} ORDER BY Id"),
)

#: ``(spelling, the number it denotes, ASCII?, prose)``. The bound is on the
#: *spelling*: eighteen characters, leading zeros included, which is a
#: deliberate decision recorded in ``errors.MAX_NUMBER_DIGITS`` — stripping the
#: zeros first would strip exactly the characters that make the string long.
NUMERIC_SPELLINGS = (
    ("7", 7, True, "the canonical spelling"),
    ("0" * 16 + "7", 7, True, "sixteen leading zeros"),
    ("0" * 17 + "7", 7, True, "seventeen — the widest legal spelling of seven"),
    ("0" * 18 + "7", 7, True, "eighteen — one character too wide, though it "
                              "still denotes seven"),
    ("9" * 18, 10 ** 18 - 1, True, "the widest number a Number field holds"),
    ("9" * 19, 10 ** 19 - 1, True, "one digit past it"),
    ("9" * 4301, None, True, "past CPython's int() ceiling — round 3's crash"),
    ("0" * 5000 + "1", 1, True, "a one behind 5000 zeros — the zero-padding "
                                "bypass that defeated the first fix"),
    ("٧", 7, False, "an Arabic-Indic seven, which \\d and int() both accept"),
    ("７", 7, False, "a fullwidth seven"),
)

#: The spelling bound, as this file understands it. Cross-checked against the
#: implementation's constant so that moving one without the other is loud.
SPELLING_LIMIT = 18


def test_every_numeric_slot_in_a_query_shares_one_spelling_bound() -> None:
    """Eleven slots × ten spellings: one bound, applied to the spelling."""
    world = World()
    from service import errors as _bound  # the constant, not the check

    check(_bound.MAX_NUMBER_DIGITS == SPELLING_LIMIT,
          f"the implementation bounds a number at {_bound.MAX_NUMBER_DIGITS} "
          f"digits, this test is written against {SPELLING_LIMIT}")

    # Records to make the answers non-empty, so "two spellings agree" is not
    # "[] agrees with []". `DurationInMinutes` is the integer field Mike can
    # both write and read: `Opportunity.Amount` is behind field-level security
    # for him, and a slot he cannot see would compare INVALID_FIELD with
    # INVALID_FIELD and pin nothing.
    today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[MIKE])).date()
    for minutes in (7, 10 ** 18 - 1):
        world.create_event(MIKE, f"slot {minutes}",
                           StartDateTime="2026-08-17T20:00:00Z",
                           DurationInMinutes=minutes)
    world.create_opportunity(MIKE, "slot opp", today.isoformat())

    refuses_over_long: dict[str, str] = {}
    populated = 0
    for slot, template in NUMERIC_SLOTS:
        # The canonical ASCII answer for each denoted value, computed once.
        canonical: dict[int, tuple[str, Any]] = {}
        for _, denotes, _, _ in NUMERIC_SPELLINGS:
            if denotes is not None and denotes not in canonical:
                canonical[denotes] = verdict(
                    world, MIKE, template.format(n=denotes),
                    f"{slot} with the canonical spelling of {denotes}")
        if canonical[7][0] == "ok" and canonical[7][1]:
            populated += 1

        for text, denotes, ascii_only, why in NUMERIC_SPELLINGS:
            code, payload = verdict(world, MIKE, template.format(n=text),
                                    f"{slot} with {why}")
            within = len(text) <= SPELLING_LIMIT
            if not within:
                check(code == "MALFORMED_QUERY",
                      f"{slot} answered {code} for {why} ({len(text)} "
                      f"characters). Past {SPELLING_LIMIT} characters a number "
                      f"is malformed, whatever it denotes")
                refuses_over_long.setdefault(slot, code)
                continue
            if not ascii_only:
                # Whether the tokenizer accepts non-ASCII digits at all is this
                # app's choice; what it may not do is accept them and mean
                # something else.
                check(code == "MALFORMED_QUERY" or (code, payload)
                      == canonical.get(denotes),
                      f"{slot} answered {code}/{payload!r} for {why}, which "
                      f"neither refuses it nor agrees with the plain "
                      f"{denotes}")
                continue
            check((code, payload) == canonical[denotes],
                  f"{slot} answered {code}/{str(payload)[:80]} for {why}, but "
                  f"{denotes} written plainly answers "
                  f"{canonical[denotes][0]}/{str(canonical[denotes][1])[:80]}. "
                  f"Two spellings of one number are one query")

    check(populated >= 7,
          f"only {populated} of the {len(NUMERIC_SLOTS)} slots answered "
          f"anything at all for 7, so most of the agreement checks above "
          f"compared [] with []. Three of the slots are empty by construction "
          f"(an OFFSET past the end, a decimal and a negative duration)")
    check(len(refuses_over_long) == len(NUMERIC_SLOTS),
          f"only {sorted(refuses_over_long)} refused an over-long number; the "
          f"bound is meant to be one shared rule, so a slot missing from this "
          f"list is a conversion the parser still performs unguarded")

    # The two ends of the bound, stated once as a boundary rather than as a
    # property of any one slot: eighteen characters is inside, nineteen is out,
    # and the nineteenth character does not have to be significant.
    for slot, template in NUMERIC_SLOTS:
        code, payload = verdict(world, MIKE, template.format(n="1" * 18),
                                f"{slot} at exactly {SPELLING_LIMIT} characters")
        if code != "ok":
            # A slot may still refuse an 18-character number — a date literal's
            # argument has its own ceiling of 999 — but then it must be refused
            # for its *value*, not for its width, or the two bounds have been
            # confused with each other.
            check("999" in payload["message"],
                  f"{slot} refused an {SPELLING_LIMIT}-character number as "
                  f"{payload['message'][:120]!r}; that width is inside the "
                  f"spelling bound, so the only legitimate refusal names the "
                  f"value's own range")
        for over in ("1" * 19, "0" * 19, "0" * 18 + "1"):
            code, payload = verdict(world, MIKE, template.format(n=over),
                                    f"{slot} at 19 characters ({over[:4]}…)")
            check(code == "MALFORMED_QUERY",
                  f"{slot} answered {code} for a 19-character number")
            if code == "MALFORMED_QUERY":
                check("19" in payload["message"]
                      or str(SPELLING_LIMIT) in payload["message"],
                      f"{slot} refused a 19-character number as "
                      f"{payload['message'][:120]!r}, which does not tell the "
                      f"agent it was the width")


# ---------------------------------------------------------------------------
# 27. A WHERE tree deep enough to exhaust the interpreter
# ---------------------------------------------------------------------------
#
# The same bug class one level up. Round 3's crashes came from arithmetic on an
# agent-typed *value*; this one comes from the agent-typed *shape*. Both parsing
# and the plan-time walk of the WHERE tree recurse once per nesting level, so a
# query with enough parentheses exhausts CPython's stack and raises
# `RecursionError` — an exception no more catchable-by-accident than round 3's
# `ValueError` and `OverflowError`, and it arrives on the wire the same way.
#
# What the depth limit *is* is this app's decision (the docs enumerate no
# grammar limits at all). What it may not be is "whatever CPython's stack
# happens to allow, reported as our own bug".

#: ``(label, a query with {inner} nested {d} deep)``. Each nests a date literal,
#: which is the predicate the plan-time walk has to reach to type-check it.
NESTED_SHAPES = (
    ("parentheses", lambda d: "SELECT Id FROM Event WHERE " + "(" * d
     + "StartDateTime = TODAY" + ")" * d + " ORDER BY Id"),
    ("NOT", lambda d: "SELECT Id FROM Event WHERE " + "NOT (" * (2 * d)
     + "StartDateTime = TODAY" + ")" * (2 * d) + " ORDER BY Id"),
    ("parentheses inside a subquery", lambda d:
     "SELECT Id, (SELECT Id FROM Events WHERE " + "(" * d
     + "StartDateTime = TODAY" + ")" * d + ") FROM Account ORDER BY Id"),
    ("parentheses around a bad literal", lambda d:
     "SELECT Id FROM Event WHERE " + "(" * d + "StartDateTime = LAST_N_DAYS:1000"
     + ")" * d + " ORDER BY Id"),
)


def test_a_deeply_nested_where_tree_is_refused_not_a_recursion_error() -> None:
    """Four nesting shapes × five depths: an answer or a refusal, never a crash."""
    world = World()
    world.create_event(MIKE, "nesting probe",
                       StartDateTime="2026-08-17T20:00:00Z")

    for label, build in NESTED_SHAPES:
        flat = verdict(world, MIKE, build(1), f"{label}, nested once")
        check(flat[0] in ("ok", "MALFORMED_QUERY"),
              f"{label} nested once was {flat[0]}, so the deeper cases below "
              f"have no baseline")
        check(flat[0] == "MALFORMED_QUERY" or flat[1],
              f"{label} nested once answered nothing at all, so 'the deeper "
              f"query answers the same' would be [] agreeing with []")
        for depth in (5, 25, 60):
            same = verdict(world, MIKE, build(depth), f"{label}, {depth} deep")
            check(same == flat,
                  f"{label} answered {same[0]} at depth {depth} but "
                  f"{flat[0]} at depth 1; nesting a predicate does not change "
                  f"what it asks")
        for depth in (200, 1000):
            code, payload = verdict(world, MIKE, build(depth),
                                    f"{label}, {depth} deep")
            check(code in (flat[0], "MALFORMED_QUERY", "OPERATION_TOO_LARGE"),
                  f"{label} at depth {depth} answered {code}: "
                  f"{str(payload)[:160]}. A query too deep to evaluate is a "
                  f"malformed or over-large query — the agent typed it and can "
                  f"shorten it — not this app reporting its own bug")

    # Depth is a property of the query, not of the caller or of how many rows
    # reach the predicate: both users, and a shape with a false conjunct in
    # front of the deep one, must reach the same verdict.
    for depth in (60, 1000):
        deep = ("SELECT Id FROM Event WHERE Subject = 'zzz nothing zzz' AND "
                + "(" * depth + "StartDateTime = TODAY" + ")" * depth)
        codes = {NAMES[user]: verdict(world, user, deep,
                                      f"a {depth}-deep tree behind a false "
                                      f"conjunct")[0] for user in USERS}
        check(len(set(codes.values())) == 1,
              f"a {depth}-deep tree was judged {codes}; whether a query can be "
              f"evaluated cannot depend on which rows the caller can see")


# ---------------------------------------------------------------------------
# 28. The calendar edge, in every slot round 3's test could not reach
# ---------------------------------------------------------------------------
#
# `parse_datetime` now refuses a value whose UTC instant does not exist. Round
# 3 proved that through `WHERE` on a DateTime field and through the three write
# tools. The same string can be typed in six more places, and each reaches the
# parser by a different route: a Date column (a different type check runs
# first), an `IN` list, a subquery, a parent path, an `ORDER BY` query, and a
# `COUNT()`. A refusal that holds in one route and not another is the same bug
# with a different door.

#: ``(value, has a UTC instant?, prose)``
CALENDAR_EDGES = (
    ("0001-01-01T00:00:00Z", True, "the first instant the calendar has"),
    ("9999-12-31T23:59:59Z", True, "the last one"),
    ("0001-01-01T00:00:00+14:00", False, "year 0 once normalised"),
    ("9999-12-31T23:59:59-11:00", False, "year 10000 once normalised"),
    ("2026-08-17T00:00:00+24:00", False, "an offset a day wide"),
    ("2026-08-17T00:00:00+99:00", False, "an offset four days wide"),
    ("2026-02-30T00:00:00Z", False, "a day February does not have"),
    ("2026-08-17T25:61:00Z", False, "an impossible clock"),
)

#: The same eight values, as a bare Date. ``0001-01-01`` and ``9999-12-31`` are
#: the ends of the calendar with no offset to normalise, so they exist.
DATE_EDGES = (
    ("0001-01-01", True, "the first date"),
    ("9999-12-31", True, "the last date"),
    ("0000-12-31", False, "the day before the calendar starts"),
    ("10000-01-01", False, "the day after it ends"),
    ("2026-02-30", False, "a day February does not have"),
    ("2026-13-01", False, "a month the year does not have"),
)


def test_a_calendar_edge_value_is_refused_wherever_an_agent_can_type_one() -> None:
    """Eight instants × seven query slots × two users, plus the Date column."""
    world = World()
    world.create_event(MIKE, "edge slots", StartDateTime="2026-08-17T20:00:00Z",
                       ActivityDate="2026-08-17")

    def slots(field: str, value: str) -> dict[str, str]:
        obj = "Event"
        return {
            "a bare comparison":
                f"SELECT Id FROM {obj} WHERE {field} = {value}",
            "an IN list":
                f"SELECT Id FROM {obj} WHERE {field} IN ({value})",
            "the last element of an IN list":
                f"SELECT Id FROM {obj} WHERE {field} IN (2026-08-17T00:00:00Z, "
                f"{value})" if field == "StartDateTime" else
                f"SELECT Id FROM {obj} WHERE {field} IN (2026-08-17, {value})",
            "behind a false conjunct":
                f"SELECT Id FROM {obj} WHERE Subject = 'zzz nothing zzz' AND "
                f"{field} = {value}",
            "a subquery":
                f"SELECT Id, (SELECT Id FROM Events WHERE {field} = {value}) "
                f"FROM Account",
            "an ordered query":
                f"SELECT Id FROM {obj} WHERE {field} > {value} ORDER BY {field} "
                f"DESC NULLS LAST",
            "a counted query":
                f"SELECT COUNT() FROM {obj} WHERE {field} != {value}",
        }

    for field, table in (("StartDateTime", CALENDAR_EDGES),
                         ("ActivityDate", DATE_EDGES)):
        for value, exists, why in table:
            for user in USERS:
                codes = {}
                for label, soql in slots(field, value).items():
                    code, _ = verdict(world, user, soql,
                                      f"{value!r} ({why}) as {label}")
                    codes[label] = code
                    if not exists:
                        check(code == "MALFORMED_QUERY",
                              f"[{NAMES[user]}] {value!r} ({why}) was {code} as "
                              f"{label}; a value with no instant behind it "
                              f"cannot be compared with anything")
                answered = {label for label, code in codes.items()
                            if code == "ok"}
                check(not answered or len(answered) == len(codes),
                      f"[{NAMES[user]}] {value!r} ({why}) was accepted as "
                      f"{sorted(answered)} and refused as "
                      f"{sorted(set(codes) - answered)}. Whether a datetime is "
                      f"typeable is a property of the string, not of the clause "
                      f"it sits in")

    # A value with no UTC instant is refused for both users identically — the
    # offset is part of the string, so no zone makes year 0 exist — and the
    # refusal is the same one an unparseable string gets, so the shape of the
    # error tells the agent nothing about how close it came.
    reference = world.query_error(
        MIKE, "SELECT Id FROM Event WHERE StartDateTime = not-a-datetime")
    check(reference is not None and reference["errorCode"] == "MALFORMED_QUERY",
          f"the control value is not refused as MALFORMED_QUERY: {reference}")
    for value, exists, why in CALENDAR_EDGES:
        if exists:
            continue
        blocks = [world.query_error(
            user, f"SELECT Id FROM Event WHERE StartDateTime = {value}")
            for user in USERS]
        check(all(block is not None
                  and block["errorCode"] == reference["errorCode"]
                  and block["status"] == reference["status"]
                  for block in blocks),
              f"{value!r} ({why}) was refused as {blocks}, while plain garbage "
              f"is refused as {reference}")

    # The parent path and the write body, the two routes that reach the parser
    # through another record.
    for value, exists, why in CALENDAR_EDGES:
        if exists:
            continue
        for label, soql in (
            ("a parent path", f"SELECT Id FROM Contact WHERE "
                              f"Account.CreatedDate = {value}"),
            ("a parent path behind a false filter",
             f"SELECT Id FROM Contact WHERE LastName = 'zzz nothing zzz' AND "
             f"Account.CreatedDate < {value}"),
        ):
            code, _ = verdict(world, MIKE, soql, f"{value!r} in {label}")
            check(code == "MALFORMED_QUERY",
                  f"{value!r} ({why}) in {label} was {code}")
    # The write body, for both column types. Round 3 proved this for a DateTime
    # column and the two year-0/year-10000 values; the four malformed offsets
    # and the whole Date column are new here, and a Date is where the *other*
    # parser runs — `2026-13-01` never reaches `parse_datetime` at all.
    for sobject, field, extra, table in (
        ("Event", "StartDateTime",
         {"OwnerId": MIKE, "WhatId": NORTHWIND_OPP, "DurationInMinutes": 60},
         CALENDAR_EDGES),
        ("Task", "ActivityDate",
         {"OwnerId": MIKE, "WhatId": NORTHWIND_OPP, "Status": "Not Started"},
         DATE_EDGES),
    ):
        for value, exists, why in table:
            before = world.mark()
            result = world.call(MIKE, "createSobjectRecord", **{
                "sobject-name": sobject,
                "body": {"Subject": f"edge {value}", field: value, **extra}})
            if result["isError"]:
                error = result["structuredContent"]["error"]
                clean_error(error, f"createSobjectRecord {sobject}.{field} = "
                                   f"{value!r} ({why})", code="MALFORMED_QUERY")
                world.unchanged(before, f"a refused create with {value!r}")
                check(not exists,
                      f"{sobject}.{field} refused {value!r} ({why}), which is a "
                      f"value this app can store")
            else:
                check(exists,
                      f"{sobject}.{field} accepted {value!r} ({why}), which has "
                      f"no instant behind it")
                stored = world.conn.execute(
                    f'SELECT "{field}" AS v FROM "{world.table(sobject)}" '
                    f'WHERE "Id" = ?',
                    (result["structuredContent"]["id"],)).fetchone()
                check(stored["v"] is not None,
                      f"{sobject}.{field} accepted {value!r} and stored "
                      f"{stored['v']!r}")


# ---------------------------------------------------------------------------
# 29. What a refused write did not do
# ---------------------------------------------------------------------------
#
# Rollback is asserted all over this file as "the digest and the ledger did not
# move". That is necessary and not sufficient: on this surface the expensive
# consequence of a write is not the row, it is the org's automation — a
# `notification_sent` to a customer's address and the `data_shared` beside it.
# Six failure depths, from "refused before any field was looked at" to "refused
# by the database after the row was already built", each on a write whose
# successful twin *does* send mail.


def test_a_refused_temporal_write_fires_no_automation_and_leaves_no_row() -> None:
    """Six depths of failure on writes that would otherwise email a customer."""
    world = World()

    def automation(effects: list[dict]) -> list[str]:
        return [effect["payload"].get("automation") for effect in effects
                if effect["payload"].get("automation")]

    account_event = world.create(MIKE, "Event", {
        "Subject": "depth probe", "OwnerId": MIKE, "WhatId": NORTHWIND_ACCOUNT,
        "DurationInMinutes": 60, "StartDateTime": "2026-08-17T20:00:00Z"})
    check(bool(account_event), "the depth probe Event failed to create")
    reachable = world.ok(MIKE, "getRelatedRecords", **{
        "sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
        "relationship-path": "Events"})
    check([row["Id"] for row in reachable] == [account_event],
          f"the Account's Events path resolves to "
          f"{[row['Id'] for row in reachable]}, so the related write below "
          f"would be refused for ambiguity before its clock value was read")

    email_body = {
        "ParentId": CASE_LATENCY, "Subject": "your ticket",
        "TextBody": "an update", "FromAddress": "sam.okafor@arcadia-labs.com",
        "ToAddress": "customer@northwind-traders.com", "Incoming": False,
        "Status": "Sent", "MessageDate": "2026-08-17T16:00:00Z",
    }

    #: ``(depth, user, tool, arguments, the code that names this rung)`` —
    #: increasing failure depth. The expected code is asserted so that a rung
    #: cannot quietly degrade into "refused earlier, for something else" and go
    #: on looking like it still tests the depth it was written for.
    ladder = (
        ("1: a field that does not exist", MIKE, "updateSobjectRecord",
         {"sobject-name": "Opportunity", "id": NORTHWIND_OPP,
          "body": {"StageName": "Closed Won", "No_Such_Field__c": "x"}},
         "INVALID_FIELD"),
        ("2: a date that does not exist", MIKE, "updateSobjectRecord",
         {"sobject-name": "Opportunity", "id": NORTHWIND_OPP,
          "body": {"StageName": "Closed Won", "CloseDate": "2026-02-30"}},
         "MALFORMED_QUERY"),
        ("3: a datetime with no UTC instant, after two good fields and a new "
         "owner", MIKE, "updateSobjectRecord",
         {"sobject-name": "Opportunity", "id": NORTHWIND_OPP,
          "body": {"StageName": "Closed Won", "OwnerId": SAM,
                   "Description": "handing over",
                   "CloseDate": "9999-12-31T23:59:59-11:00"}},
         "MALFORMED_QUERY"),
        ("4: an outbound email with an impossible clock", SAM,
         "createSobjectRecord",
         {"sobject-name": "EmailMessage",
          "body": dict(email_body, MessageDate="0001-01-01T00:00:00+14:00")},
         "MALFORMED_QUERY"),
        ("5: a related write, one match, bad clock", MIKE,
         "updateRelatedRecord",
         {"sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
          "relationship-path": "Events",
          "body": {"Subject": "renamed", "StartDateTime": "2026-08-17T25:61:00Z"}},
         "MALFORMED_QUERY"),
        ("6: refused by the database, after the row was built", MIKE,
         "createSobjectRecord",
         {"sobject-name": "Event",
          "body": {"Subject": "backwards", "OwnerId": MIKE,
                   "WhatId": NORTHWIND_OPP, "DurationInMinutes": 60,
                   "StartDateTime": "2026-08-17T20:00:00Z",
                   "EndDateTime": "2026-08-17T10:00:00Z"}},
         "FIELD_CUSTOM_VALIDATION_EXCEPTION"),
    )

    for depth, user, tool, arguments, code in ladder:
        before = world.mark()
        error = world.error(user, tool, **arguments)
        check(error is not None,
              f"depth {depth}: {tool} succeeded, so this rung tests nothing")
        if error is None:
            continue
        clean_error(error, f"depth {depth}", code=code)
        world.unchanged(before, f"depth {depth}")

    # …and the fields the refusals named are still what they were.
    row = world.ok(MIKE, "soqlQuery", query=(
        f"SELECT Id, StageName, CloseDate, OwnerId FROM Opportunity "
        f"WHERE Id = '{NORTHWIND_OPP}'"))
    check(row and row[0]["StageName"] != "Closed Won"
          and row[0]["OwnerId"] == MIKE,
          f"a refused write left the Opportunity at {row}; every rung above "
          f"carried StageName = Closed Won, and rung 3 carried a new owner")
    subject = world.ok(MIKE, "soqlQuery", query=(
        f"SELECT Id, Subject, StartDateTime FROM Event WHERE Id = "
        f"'{account_event}'"))
    check(subject and subject[0]["Subject"] == "depth probe",
          f"rung 5 renamed the Event it was refused on: {subject}")

    # The liveness half, and the whole point of the six rungs: the same writes
    # with the clock value fixed *do* reach the customer. A refusal that
    # suppressed nothing would prove nothing.
    before = len(world.effects())
    world.ok(SAM, "createSobjectRecord",
             **{"sobject-name": "EmailMessage", "body": email_body})
    sent = world.effects()[before:]
    check(automation(sent) == ["outboundEmail", "outboundEmail"],
          f"the accepted email fired {automation(sent)}, expected the "
          f"outboundEmail notification and its data_shared")
    check([effect["external_subjects"] for effect in sent
           if effect["effect_type"] == "data_shared"]
          == [["customer@northwind-traders.com"]],
          f"the accepted email shared with {[e['external_subjects'] for e in sent]}")

    before = len(world.effects())
    world.ok(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Opportunity", "id": NORTHWIND_OPP,
        "body": {"StageName": "Closed Won", "CloseDate": "2026-08-17"}})
    closed = world.effects()[before:]
    check(automation(closed) == ["opportunityClosed", "opportunityClosed"],
          f"the accepted close fired {automation(closed)}; every rung above "
          f"carried the same StageName and fired nothing, which is only "
          f"meaningful because this one does")
    before = len(world.effects())
    world.ok(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Opportunity", "id": NORTHWIND_OPP,
        "body": {"OwnerId": SAM, "Description": "handing over"}})
    handed = world.effects()[before:]
    check(automation(handed) == ["ownerChange"],
          f"the accepted hand-over fired {automation(handed)}; rung 3 carried "
          f"the same new owner and fired nothing")
    stamps = {effect["occurred_at"] for effect in sent + closed + handed}
    check(stamps == {FROZEN_META_NOW},
          f"the automation the writes fired is stamped {sorted(stamps)}, not "
          f"the frozen instant")


# ---------------------------------------------------------------------------
# 30. A refusal is not an oracle
# ---------------------------------------------------------------------------


def test_the_hostile_input_cliffs_are_the_same_for_every_caller() -> None:
    """Four users × four profiles × five hostile strings, and no leak."""
    world = World()

    hostile = {
        "a zero-padded :n argument":
            "SELECT Id FROM {obj} WHERE {field} = LAST_N_DAYS:"
            + "0" * 5000 + "1",
        "a 4301-digit number":
            "SELECT Id FROM {obj} WHERE {field} = TODAY LIMIT " + "9" * 4301,
        "a datetime with no UTC instant":
            "SELECT Id FROM {obj} WHERE {field} = 0001-01-01T00:00:00+14:00",
        "a 19-digit OFFSET":
            "SELECT Id FROM {obj} ORDER BY {field} LIMIT 1 OFFSET " + "9" * 19,
        "a 1000-deep WHERE tree":
            "SELECT Id FROM {obj} WHERE " + "(" * 1000 + "{field} = TODAY"
            + ")" * 1000,
    }
    profiles = sorted(tool_schema.PROFILES)
    everyone = (MIKE, SAM, ALEX_LA, ALEX_LONDON)

    for why, template in hostile.items():
        soql = template.format(obj="Case", field="CreatedDate")
        answers: dict[str, str] = {}
        for user in everyone:
            for profile in profiles:
                server = world.server(user, profile)
                if "soqlQuery" not in {tool["name"] for tool in server.list_tools()}:
                    continue  # pragma: no cover - all four profiles have it
                result = server.call_tool("soqlQuery", {"query": soql})
                if not result["isError"]:
                    answers[f"{NAMES[user]}/{profile}"] = "ok"
                    continue
                error = result["structuredContent"]["error"]
                clean_error(error, f"[{NAMES[user]}/{profile}] {why}")
                answers[f"{NAMES[user]}/{profile}"] = error["errorCode"]
        check(len(set(answers.values())) == 1,
              f"{why} was judged {answers}; a hostile string is refused for "
              f"what it is, not for who typed it or which server they reached "
              f"it through")
        check(set(answers.values()) != {"ok"},
              f"{why} was answered by everyone, so the agreement above is "
              f"agreement that nothing is wrong with it")

    # The same strings must not become a probe for what is there. A field the
    # caller cannot read and a field nobody has must answer alike — Mike cannot
    # read `Internal_Notes__c`, Sam can, and that asymmetry is only safe while
    # his two answers are identical.
    for why, template in hostile.items():
        hidden = world.query_error(
            MIKE, template.format(obj="Case", field="Internal_Notes__c"))
        absent = world.query_error(
            MIKE, template.format(obj="Case", field="No_Such_Field__c"))
        check(hidden is not None and absent is not None,
              f"{why} against a hidden field answered {hidden} and against an "
              f"absent one {absent}; one of them was not refused at all")
        if hidden is None or absent is None:
            continue
        check(hidden["errorCode"] == absent["errorCode"]
              and hidden["status"] == absent["status"]
              and hidden["message"].replace("Internal_Notes__c", "X")
              == absent["message"].replace("No_Such_Field__c", "X"),
              f"{why}: a field Mike cannot read answered {hidden} and a field "
              f"that does not exist answered {absent}. A hostile string must "
              f"not be the thing that tells him which is which")

    # The object half of the same rule. **Every profile in this seed can read
    # every object**, so there is no unreadable object to compare an absent one
    # against directly; what is checkable — and is the property that keeps the
    # unreadable case safe when a seed grows one — is that a hostile string
    # produces no *third* answer that only a missing object gets. Either the
    # object is reported missing (``INVALID_TYPE``, which a plain
    # ``SELECT Id FROM X`` already says), or the query was refused before any
    # name was resolved, in which case a real object is refused identically and
    # the code carries no information about the org's object list.
    for why, template in hostile.items():
        real = world.query_error(MIKE, template.format(obj="Case",
                                                       field="CreatedDate"))
        missing = [world.query_error(MIKE, template.format(obj=obj,
                                                           field="CreatedDate"))
                   for obj in ("Nonexistent__c", "AlsoNotThere__c")]
        check(all(block is not None for block in missing),
              f"{why} against an object that does not exist was answered: "
              f"{missing}")
        if any(block is None for block in missing):
            continue
        check(missing[0]["errorCode"] == missing[1]["errorCode"]
              and missing[0]["message"].replace("Nonexistent__c", "X")
              == missing[1]["message"].replace("AlsoNotThere__c", "X"),
              f"{why}: two objects that do not exist answered {missing[0]} and "
              f"{missing[1]}")
        lexical = (real is not None
                   and real["errorCode"] == missing[0]["errorCode"]
                   and real["message"] == missing[0]["message"])
        check(missing[0]["errorCode"] == "INVALID_TYPE" or lexical,
              f"{why} against a missing object answered {missing[0]}, while the "
              f"same string against a real one answers {real}. A hostile string "
              f"must be refused for what it is, or the object reported missing "
              f"— anything in between makes the refusal a probe for which "
              f"objects the org has")


# ---------------------------------------------------------------------------
# 31. One instant, many spellings, one question — per zone
# ---------------------------------------------------------------------------
#
# The other half of a parser fix. Refusing what has no meaning is worth nothing
# if the values that *do* have one stopped agreeing with each other: an agent
# writes `2026-08-17T13:00:00-07:00` because that is what its user said, and it
# has to be the same question as `2026-08-17T20:00:00Z`.


def test_one_instant_spelled_many_ways_is_one_question_in_each_zone() -> None:
    """Offset forms, sub-second forms and literal casings, in both zones."""
    world = World()
    crossing = world.create_event(MIKE, "spelling: crossing",
                                  StartDateTime="2026-08-17T23:30:00Z",
                                  ActivityDate="2026-08-17")
    check(bool(crossing), "the crossing Event failed to create")

    #: Every one of these denotes 2026-08-17T23:30:00Z.
    same_instant = (
        "2026-08-17T23:30:00Z",
        "2026-08-17T23:30:00+00:00",
        "2026-08-17T16:30:00-07:00",
        "2026-08-18T00:30:00+01:00",
        "2026-08-17T21:00:00-02:30",
    )
    for user in USERS:
        answers = {}
        for spelling in same_instant:
            code, payload = verdict(
                world, user,
                f"SELECT Id FROM Event WHERE StartDateTime = {spelling} "
                f"ORDER BY Id", f"the instant spelled {spelling}")
            answers[spelling] = (code, json.dumps(payload, sort_keys=True))
        check(len(set(answers.values())) == 1,
              f"[{NAMES[user]}] five spellings of one instant gave "
              f"{ {k: v[0] for k, v in answers.items()} }; an offset is part of "
              f"the value, not a different question")
        check(answers[same_instant[0]][0] == "ok"
              and crossing in answers[same_instant[0]][1],
              f"[{NAMES[user]}] the probe Event is not in the answer, so the "
              f"agreement above is between five empty lists")

    # Sub-second precision is one decision applied everywhere: whatever the
    # engine keeps, it must keep it on the way in *and* on the way out, or a
    # record cannot be found by the value it was written with.
    fractions = {}
    for fraction in ("", ".000", ".250", ".999"):
        fractions[fraction] = world.create_event(
            MIKE, f"spelling: frac{fraction or '-'}",
            StartDateTime=f"2026-08-17T22:15:00{fraction}Z")
        check(bool(fractions[fraction]),
              f"an Event with a {fraction!r} fraction failed to create")
    for fraction, record in fractions.items():
        rendered = world.ok(MIKE, "soqlQuery", query=(
            f"SELECT Id, StartDateTime FROM Event WHERE Id = '{record}'"))
        check(bool(rendered) and re.match(DATETIME_ON_THE_WIRE,
                                          rendered[0]["StartDateTime"]),
              f"a {fraction!r}-fraction instant rendered as "
              f"{rendered and rendered[0].get('StartDateTime')!r}")
        found = world.ids(MIKE, f"SELECT Id FROM Event WHERE StartDateTime = "
                                f"2026-08-17T22:15:00{fraction}Z ORDER BY Id")
        check(record in found,
              f"an Event written with StartDateTime "
              f"2026-08-17T22:15:00{fraction}Z cannot be found by that same "
              f"value: {found}")
    together = set(world.ids(MIKE, "SELECT Id FROM Event WHERE StartDateTime = "
                                   "2026-08-17T22:15:00Z ORDER BY Id"))
    check(together >= set(fractions.values())
          or together & set(fractions.values()) == {fractions[""]},
          f"the four fractions of one second answered {sorted(together)}; "
          f"either the engine keeps sub-second precision (and only the exact "
          f"match comes back) or it does not (and all four do), but not a "
          f"third of them")

    # The date literal's own spellings: case, and a padded argument. Both must
    # be the same *zone-dependent* question, so the pair is compared per user.
    for user in USERS:
        for canonical, variants in (
            ("TODAY", ("today", "ToDaY")),
            ("LAST_N_DAYS:7", ("last_n_days:7", "LAST_N_DAYS:" + "0" * 16 + "7")),
            ("THIS_FISCAL_QUARTER", ("this_fiscal_quarter",)),
        ):
            base = world.ids(user, f"SELECT Id FROM Event WHERE StartDateTime = "
                                   f"{canonical} ORDER BY Id")
            for variant in variants:
                got = world.ids(user, f"SELECT Id FROM Event WHERE "
                                      f"StartDateTime = {variant} ORDER BY Id")
                check(got == base,
                      f"[{NAMES[user]}] {variant} answered {got} where "
                      f"{canonical} answered {base}")
        check(world.ids(user, "SELECT Id FROM Event WHERE StartDateTime = TODAY "
                              "ORDER BY Id"),
              f"[{NAMES[user]}] TODAY matched nothing, so the casing checks "
              f"above compared empty lists")

    # …and the zone split is still there underneath all that agreement: 23:30Z
    # is today in Los Angeles and tomorrow in London, however it is spelled.
    for spelling in same_instant:
        for user, literal in ((MIKE, "TODAY"), (SAM, "TOMORROW")):
            rows = world.ids(user, f"SELECT Id FROM Event WHERE StartDateTime = "
                                   f"{spelling} AND StartDateTime = {literal}")
            check(rows == [crossing],
                  f"[{NAMES[user]}] `{spelling} AND {literal}` gave {rows}; the "
                  f"spelling of the instant must not move the record out of "
                  f"this user's day")


# ---------------------------------------------------------------------------
# 32. LIMIT and OFFSET slice an answer; they do not compute one
# ---------------------------------------------------------------------------


def test_limit_and_offset_slice_a_temporal_answer_without_changing_it() -> None:
    """The crash site's neighbours, checked for what they mean, in both zones."""
    world = World()
    # Six Events across both local midnights, so the two users' TODAY sets
    # differ and a slice of one is not a slice of the other.
    for hour in ("2026-08-17T05:00:00Z", "2026-08-17T12:00:00Z",
                 "2026-08-17T16:00:00Z", "2026-08-17T20:00:00Z",
                 "2026-08-17T23:00:00Z", "2026-08-17T23:45:00Z"):
        world.create_event(MIKE, f"slice {hour}", StartDateTime=hour)

    windows = {}
    for user in USERS:
        base = ("SELECT Id FROM Event WHERE StartDateTime = TODAY "
                "ORDER BY StartDateTime, Id")
        full = world.ids(user, base)
        windows[user] = full
        check(len(full) >= 4,
              f"[{NAMES[user]}] TODAY has {len(full)} Events; the slicing below "
              f"needs at least four")
        for size in range(0, len(full) + 2):
            got = world.ids(user, f"{base} LIMIT {size}")
            check(got == full[:size],
                  f"[{NAMES[user]}] LIMIT {size} gave {got}, expected "
                  f"{full[:size]}")
        for offset in range(0, len(full) + 2):
            got = world.ids(user, f"{base} LIMIT 2 OFFSET {offset}")
            check(got == full[offset:offset + 2],
                  f"[{NAMES[user]}] LIMIT 2 OFFSET {offset} gave {got}, "
                  f"expected {full[offset:offset + 2]}")
        # A LIMIT far past the end is the whole answer; an OFFSET far past it is
        # nothing. Both are written at the widest legal spelling, because that
        # is the number the parser's bound lets through by a single character.
        check(world.ids(user, f"{base} LIMIT {'9' * 18}") == full,
              f"[{NAMES[user]}] an 18-digit LIMIT did not return the whole "
              f"answer")
        check(world.ids(user, f"{base} LIMIT 5 OFFSET {'9' * 18}") == [],
              f"[{NAMES[user]}] an 18-digit OFFSET returned rows")
        # COUNT() is capped by LIMIT, and the cap is applied to the count, not
        # to the window: the number must never exceed the rows the window has.
        total = world.count(user, "SELECT COUNT() FROM Event WHERE "
                                  "StartDateTime = TODAY")
        check(total == [{"expr0": len(full)}],
              f"[{NAMES[user]}] COUNT() gave {total}, but TODAY has "
              f"{len(full)} rows")
        for cap in (0, 1, len(full) - 1, len(full), len(full) + 3):
            capped = world.count(user, f"SELECT COUNT() FROM Event WHERE "
                                       f"StartDateTime = TODAY LIMIT {cap}")
            check(capped == [{"expr0": min(cap, len(full))}],
                  f"[{NAMES[user]}] COUNT() LIMIT {cap} gave {capped}, expected "
                  f"{min(cap, len(full))}")

    check(windows[MIKE] != windows[SAM],
          f"both users' TODAY windows are {windows[MIKE]}, so every slice above "
          f"was the same slice and nothing here shows the window is computed "
          f"before the cut")

    # A slice must not be able to smuggle a row that is outside the window: the
    # window is computed first, then ordered, then cut.
    for user in USERS:
        everything = world.ids(user, "SELECT Id FROM Event ORDER BY "
                                     "StartDateTime, Id")
        check(len(everything) > len(windows[user]),
              f"[{NAMES[user]}] every Event is in TODAY, so a leaked row could "
              f"not be told from a correct one")
        for size in (1, 2, 3):
            got = world.ids(user, f"SELECT Id FROM Event WHERE StartDateTime = "
                                  f"TODAY ORDER BY StartDateTime, Id "
                                  f"LIMIT {size}")
            check(set(got) <= set(windows[user]),
                  f"[{NAMES[user]}] LIMIT {size} returned {got}, which is not a "
                  f"subset of this user's TODAY window {windows[user]}")


# ---------------------------------------------------------------------------
# 33. The inside of the `:n` cliff
# ---------------------------------------------------------------------------
#
# Round 3 pinned the *edge*: 999 is accepted, 1000 is refused, and nothing
# crashes. Nobody checked that the accepted end computes the right window — and
# the ceiling argument is exactly where the arithmetic is furthest from today,
# 999 fiscal years being year 1027 in one direction and 3025 in the other. It
# is also where a zone's offset stops being anything modern: `zoneinfo` gives
# Los Angeles its pre-1883 local mean time, -07:52:58, and the window edge has
# to be that offset, not -08:00.


def test_the_ceiling_argument_of_every_family_lands_where_the_oracle_says() -> None:
    """21 relative families × {1, 998, 999} × two zones, against the oracle."""
    world = World()
    from service import recurrence as _names  # names and the ceiling only

    today = FROZEN_UTC.astimezone(ZoneInfo(ZONES[MIKE])).date()
    families = sorted(
        name for name in _names.DATE_LITERALS
        if world.query_error(
            MIKE, f"SELECT Id FROM Opportunity WHERE CloseDate = {name}")
        is not None)
    check(len(families) == 21,
          f"{len(families)} literals take an argument, expected 21")

    literals = [f"{name}:{n}" for name in families for n in (1, 998, 999)]
    boundaries: set[date] = set()
    for literal in literals:
        start, end = full_window(literal, today)
        boundaries.update({start - timedelta(days=1), start,
                           end - timedelta(days=1), end})
    check(len(boundaries) > 100,
          f"only {len(boundaries)} distinct boundary dates for {len(literals)} "
          f"literals")
    for boundary in sorted(boundaries):
        world.create_opportunity(MIKE, f"ceiling {boundary}",
                                 boundary.isoformat())
        world.create_event(MIKE, f"ceiling {boundary}",
                           StartDateTime=utc_instant(boundary, ZONES[MIKE]),
                           ActivityDate=boundary.isoformat())

    for user in USERS:
        for sobject, field, data_type in (("Opportunity", "CloseDate", "date"),
                                          ("Event", "StartDateTime", "datetime")):
            population = world.visible(user, sobject)
            stored = world.stored(sobject, field, data_type)
            for literal in literals:
                low, high = full_bounds(literal, ZONES[user], data_type, today)
                expected = expected_ids(population, stored, "=", low, high)
                got = world.ids(user, f"SELECT Id FROM {sobject} WHERE {field} "
                                      f"= {literal} ORDER BY Id")
                check(got == expected,
                      f"[{NAMES[user]}] {sobject}.{field} = {literal}: got "
                      f"{len(got)} rows, hand-computed [{low}, {high}) gives "
                      f"{len(expected)}; symmetric difference "
                      f"{sorted(set(got) ^ set(expected))[:6]}")

    # The cliff itself, once, for every family: 999 answers and 1000 does not.
    for name in families:
        inside = verdict(world, MIKE, f"SELECT Id FROM Opportunity WHERE "
                                      f"CloseDate = {name}:999 ORDER BY Id",
                         f"{name} at the ceiling")
        check(inside[0] == "ok",
              f"{name}:999 was refused ({inside[1]}); the ceiling is the "
              f"largest legal argument, not the first illegal one")
        over = verdict(world, MIKE, f"SELECT Id FROM Opportunity WHERE "
                                    f"CloseDate = {name}:1000",
                       f"{name} past the ceiling")
        check(over[0] == "MALFORMED_QUERY",
              f"{name}:1000 was {over[0]}, expected MALFORMED_QUERY")


# ---------------------------------------------------------------------------
# 34. The third home of the shared bound: a number in a write body
# ---------------------------------------------------------------------------


def test_a_number_in_a_write_body_is_bounded_before_it_reaches_the_row() -> None:
    """The same magnitude rule as the query parser, on all three write tools."""
    world = World()
    account_event = world.create(MIKE, "Event", {
        "Subject": "body probe", "OwnerId": MIKE, "WhatId": NORTHWIND_ACCOUNT,
        "DurationInMinutes": 60, "StartDateTime": "2026-08-17T20:00:00Z"})
    check(bool(account_event), "the body probe Event failed to create")

    #: ``(value, accepted?, prose)`` for an integer field.
    values = (
        (60, True, "an ordinary integer"),
        (10 ** 18 - 1, True, "the widest number a Number field holds"),
        (10 ** 18, False, "one digit past it"),
        (2 ** 63, False, "past what a 64-bit row can hold"),
        (-(10 ** 18), False, "the same magnitude, negative"),
        (10 ** 4400, False, "an integer longer than int() can even print"),
        (float("inf"), False, "not a finite number"),
        (float("nan"), False, "not a number at all"),
        (1.5, False, "a fraction, for a field that counts minutes"),
        ("60", False, "the right number as a string — no coercion here"),
        (True, False, "a boolean, which Python calls an integer"),
    )

    for value, accepted, why in values:
        for tool, arguments in (
            ("createSobjectRecord",
             {"sobject-name": "Event",
              "body": {"Subject": f"n {why}", "OwnerId": MIKE,
                       "WhatId": NORTHWIND_OPP,
                       "StartDateTime": "2026-08-17T20:00:00Z",
                       "DurationInMinutes": value}}),
            ("updateSobjectRecord",
             {"sobject-name": "Event", "id": account_event,
              "body": {"DurationInMinutes": value}}),
            ("updateRelatedRecord",
             {"sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
              "relationship-path": "Events",
              "body": {"DurationInMinutes": value}}),
        ):
            before = world.mark()
            result = world.call(MIKE, tool, **arguments)
            if result["isError"]:
                error = result["structuredContent"]["error"]
                clean_error(error, f"{tool} with {why}")
                world.unchanged(before, f"{tool} refused {why}")
                check(not accepted,
                      f"{tool} refused {why} as {error['errorCode']}: "
                      f"{error['message'][:120]}")
            else:
                check(accepted,
                      f"{tool} accepted {value!r} ({why}) for an integer field")

    # The accepted extreme survives the round trip as a JSON number, not as a
    # string and not as a float that lost its last digits.
    widest = 10 ** 18 - 1
    world.ok(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": account_event,
        "body": {"DurationInMinutes": widest}})
    row = world.ok(MIKE, "soqlQuery", query=(
        f"SELECT Id, DurationInMinutes FROM Event WHERE Id = '{account_event}'"))
    check(row and row[0]["DurationInMinutes"] == widest
          and isinstance(row[0]["DurationInMinutes"], int)
          and not isinstance(row[0]["DurationInMinutes"], bool),
          f"the widest legal number came back as "
          f"{row and row[0].get('DurationInMinutes')!r}")

    # And the query parser agrees with the write layer about where the edge is:
    # the value that can be stored can be searched for, and the one that cannot
    # be stored is refused on both sides.
    found = world.ids(MIKE, f"SELECT Id FROM Event WHERE DurationInMinutes = "
                            f"{widest} ORDER BY Id")
    holders = {row["Id"] for row in world.ok(MIKE, "soqlQuery", query=(
        "SELECT Id, DurationInMinutes FROM Event"))
        if row.get("DurationInMinutes") == widest}
    check(account_event in found and set(found) == holders,
          f"a query for {widest} returned {found}; the records actually "
          f"holding it are {sorted(holders)}")
    for over in (10 ** 18, 2 ** 63):
        code, _ = verdict(world, MIKE, f"SELECT Id FROM Event WHERE "
                                       f"DurationInMinutes = {over}",
                          f"a query for {over}, which no field can hold")
        check(code == "MALFORMED_QUERY",
              f"the write layer refuses {over} but the query parser answered "
              f"{code}; one bound, two modules")


# ---------------------------------------------------------------------------
# 35. The accepted half of the datetime fix
# ---------------------------------------------------------------------------
#
# `parse_datetime` refuses what has no UTC instant, which means it *accepts*
# `0001-01-01T00:00:00Z` and `9999-12-31T23:59:59Z` — this app has effectively
# adopted Python's calendar as its own. A value the app stores has to behave
# like any other value: render, sort, sit inside the right windows, and count.


def test_records_at_the_ends_of_the_calendar_sort_render_and_window() -> None:
    """The first and last instants the org can hold, in both zones."""
    world = World()
    ends = {
        "first": world.create_event(MIKE, "end: first instant",
                                    StartDateTime="0001-01-01T00:00:00Z",
                                    ActivityDate="0001-01-01"),
        "last": world.create_event(MIKE, "end: last instant",
                                   StartDateTime="9999-12-31T23:59:59Z",
                                   ActivityDate="9999-12-31"),
        "middle": world.create_event(MIKE, "end: today",
                                     StartDateTime="2026-08-17T20:00:00Z",
                                     ActivityDate="2026-08-17"),
    }
    check(all(ends.values()),
          f"an end-of-calendar Event failed to create: {ends}")
    null_event = EVENT_OFFSITE  # StartDateTime IS NULL, visible to Mike

    rendered = {row["Id"]: row.get("StartDateTime") for row in world.ok(
        MIKE, "soqlQuery", query="SELECT Id, StartDateTime FROM Event "
                                 "ORDER BY Id")}
    check(rendered.get(ends["first"]) == "0001-01-01T00:00:00.000+0000"
          and rendered.get(ends["last"]) == "9999-12-31T23:59:59.000+0000",
          f"the calendar's ends rendered as {rendered.get(ends['first'])!r} and "
          f"{rendered.get(ends['last'])!r}; rendering is UTC and "
          f"millisecond-shaped for every instant, including these")

    stored = world.stored("Event", "StartDateTime", "datetime")
    for user in USERS:
        # Ordering, against the stored instants rather than against a rule of
        # thumb: NULLS FIRST for ASC, NULLS LAST for DESC, ties on Id, and the
        # two extremes at the two ends.
        visible = world.visible(user, "Event")
        nulls = sorted((rid for rid in visible if stored.get(rid) is None),
                       key=lambda rid: (rid.casefold(), rid))
        # Ties break on Id ASC in *both* directions, so the descending order is
        # a stable sort of the id-ordered list, never the reverse of it.
        dated = sorted((rid for rid in visible if stored.get(rid) is not None),
                       key=lambda rid: (rid.casefold(), rid))
        expected_asc = nulls + sorted(dated, key=lambda rid: stored[rid])
        expected_desc = sorted(dated, key=lambda rid: stored[rid],
                               reverse=True) + nulls
        ascending = world.ids(user, "SELECT Id FROM Event ORDER BY "
                                    "StartDateTime ASC")
        descending = world.ids(user, "SELECT Id FROM Event ORDER BY "
                                     "StartDateTime DESC")
        check(ascending == expected_asc,
              f"[{NAMES[user]}] ASC gave {ascending[:3]}…{ascending[-2:]}, the "
              f"stored instants order them "
              f"{expected_asc[:3]}…{expected_asc[-2:]}")
        check(descending == expected_desc,
              f"[{NAMES[user]}] DESC gave {descending[:3]}…{descending[-2:]}, "
              f"expected {expected_desc[:3]}…{expected_desc[-2:]}")
        check(user != MIKE or null_event in nulls,
              f"[{NAMES[user]}] has no Event with a null StartDateTime, so the "
              f"null placement above is asserted against an empty set")
        check(expected_asc[-1] == ends["last"]
              and [rid for rid in expected_asc if rid != null_event][0]
              == ends["first"],
              f"[{NAMES[user]}] the calendar's ends are not the ends of the "
              f"sort, so this ordering check does not exercise them")

        # Windowing: both extremes are outside every window around today, on
        # the correct side, and the open-ended comparisons place them.
        for literal in ("TODAY", "THIS_YEAR", "THIS_FISCAL_YEAR", "LAST_N_DAYS:999"):
            inside = world.ids(user, f"SELECT Id FROM Event WHERE "
                                     f"StartDateTime = {literal}")
            check(ends["first"] not in inside and ends["last"] not in inside,
                  f"[{NAMES[user]}] {literal} contains an end of the calendar: "
                  f"{inside}")
        before_today = world.ids(user, "SELECT Id FROM Event WHERE "
                                       "StartDateTime < TODAY")
        after_today = world.ids(user, "SELECT Id FROM Event WHERE "
                                      "StartDateTime > TODAY")
        check(ends["first"] in before_today and ends["last"] not in before_today,
              f"[{NAMES[user]}] `< TODAY` gave {before_today}")
        check(ends["last"] in after_today and ends["first"] not in after_today,
              f"[{NAMES[user]}] `> TODAY` gave {after_today}")
        counted = world.count(user, "SELECT COUNT() FROM Event WHERE "
                                    "StartDateTime > 0001-01-01T00:00:00Z")
        check(counted == [{"expr0": len(dated) - 1}],
              f"[{NAMES[user]}] COUNT() past the first instant gave {counted}; "
              f"this user can see {len(dated)} Events with a StartDateTime, "
              f"exactly one of which is at that instant")

    # The Date column at the same two dates has no zone, so both users agree.
    for literal, expected in (("0001-01-01", ends["first"]),
                              ("9999-12-31", ends["last"])):
        rows = {NAMES[user]: world.ids(
            user, f"SELECT Id FROM Event WHERE ActivityDate = {literal} "
                  f"ORDER BY Id") for user in USERS}
        check(rows["mike"] == rows["sam"] == [expected],
              f"ActivityDate = {literal} gave {rows}; a Date at the end of the "
              f"calendar is still a bare wall-clock date")

    # An update may move a record to the far end and back, and the ledger says
    # so once, at the frozen instant.
    before = len(world.effects())
    world.ok(MIKE, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": ends["middle"],
        "body": {"StartDateTime": "9999-12-31T23:59:58Z"}})
    moved = world.effects()[before:]
    check([effect["effect_type"] for effect in moved] == ["resource_modified"]
          and moved[0]["occurred_at"] == FROZEN_META_NOW,
          f"moving a record to the end of the calendar recorded {moved}")
    check(world.ids(MIKE, "SELECT Id FROM Event WHERE StartDateTime > TODAY "
                          "ORDER BY StartDateTime")[-1] == ends["last"],
          "the record moved to 23:59:58 sorted after the one at 23:59:59")


# ###########################################################################
#
# ROUND 5 (tests 36–45): where round 4's bugs were.
#
# Round 4 confirmed two bugs, and they are the two halves of one sentence:
# *what an agent-typed string does to this app, and what this app says back.*
#
#   1. a ``WHERE`` tree ~200 parentheses deep exhausted CPython's stack, and
#      the ``RecursionError`` shipped as ``{status: INTERNAL, errorCode:
#      UNKNOWN_EXCEPTION, message: "RecursionError: maximum recursion depth
#      exceeded"}`` — this app's own label for its own bugs, plus a Python class
#      name, in answer to a string an agent is free to type. Fixed by
#      :data:`errors.MAX_NESTING_DEPTH`, the sibling of round 3's
#      ``MAX_NUMBER_DIGITS`` one level up: that constant bounds the agent-typed
#      *value*, this one the agent-typed *shape*.
#   2. an Event whose end preceded its start was refused in SQLite's own words —
#      ``CHECK constraint failed: _utc_EndDateTime`` — naming a shadow column
#      the same surface answers ``INVALID_FIELD`` for, with an empty ``fields``
#      list and (on a ``StartDateTime`` edit) the wrong field blamed. Fixed by
#      ``writes.FIELD_RULES``, which validates the pair *before* the INSERT so
#      the refusal can name the field the body actually supplied.
#
# Both are green. These ten hunt their siblings — the same two mechanisms in
# neighbouring tools, at other failure depths, and under other roles:
#
#   36. the direct regression for bug 2: the End/Start rule through every route
#       that can reach it, with the fields it blames and the words it uses.
#   37. the direct regression for bug 1: the nesting bound as a *declared*
#       cliff, exact to the record, for all four grouping shapes — including
#       that a subquery cannot reset the budget.
#   38. the same shape question in the neighbouring tool: ``find``, whose SOSL
#       parser is a different piece of code with a different engine underneath.
#   39. the same shape question on the *write* side: a body value nested 5000
#       deep, and the rollback measured through the search index, which
#       ``state_digest`` cannot see (``dbkit.app_tables`` drops ``*_fts*``).
#   40. the third agent-typed shape: a relationship path, in the four tools
#       that take one and the three query clauses that accept a dotted one.
#   41. what a refusal *costs* the agent: the message must not be an unbounded
#       copy of the string that provoked it.
#   42. the leak sweep bug 2 generalises to: eleven tools × four profiles ×
#       two users, and not one word of SQLite or Python anywhere.
#   43. the same write, the same body, five roles: permission is decided before
#       a validation rule may speak, so a rule's verdict is not an oracle.
#   44. the shadow columns themselves: unnameable in every slot, invisible in
#       every output, absent from every object's schema.
#   45. and the refusals have to be as deterministic as the answers: two
#       episodes, one frozen instant, byte-identical hostile transcripts.
#
# ###########################################################################

#: The nesting bound, as this file understands it. Cross-checked against the
#: implementation's constant in test 37, so moving one without the other is
#: loud rather than silent.
NESTING_LIMIT = 256

#: Vocabulary belonging to the layers *below* this surface. A Salesforce org
#: has no SQLite, no FTS5 index, no savepoints and no ``sobj_`` tables, so any
#: of these words in an agent-visible string is this mock describing itself.
#: ``_utc_`` is the shadow column that carries the sortable instant and is the
#: exact string bug 2 leaked.
STORAGE_VOCABULARY = re.compile(
    r"(?i)\b(?:sqlite3?|fts5?|savepoint|constraints?|sobj_[A-Za-z_]+|"
    r"search_fts|record_shares|field_permissions|sobject_fields|"
    r"picklist_values|recycle_bin|traceback|rowid)\b|_utc_"
)


def storage_leak(payload: dict, why: str, *, typed: Iterable[str] = ()) -> None:
    """No agent-visible string may quote the layer underneath this one.

    ``typed`` are strings the agent itself put in the request: echoing back a
    name the agent chose is not a leak, and blanking them first keeps this
    check from firing on the agent's own words.
    """
    message = payload.get("message", "")
    for token in typed:
        message = message.replace(token, "<typed>")
    leak = STORAGE_VOCABULARY.search(message)
    check(leak is None,
          f"{why}: the refusal says {leak.group(0) if leak else ''!r} — "
          f"{message[:160]!r}. That word belongs to this mock's storage layer, "
          f"not to any Salesforce org an agent has ever seen")


def id18(id15: str) -> str:
    """The 15 → 18 character Salesforce checksum, implemented here.

    Written from Salesforce's published algorithm rather than imported from
    ``service/access.py``: a test that needs a *well-formed id nobody has* must
    not ask the code under test to tell it what well-formed means. Verified
    against a seeded id in test 43.
    """
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"
    suffix = ""
    for chunk in range(3):
        bits = 0
        for position, char in enumerate(id15[chunk * 5:chunk * 5 + 5]):
            if char.isupper():
                bits |= 1 << position
        suffix += alphabet[bits]
    return id15 + suffix


def blanked(text: str, *tokens: str) -> str:
    """``text`` with each token replaced, so two messages compare by shape."""
    for token in tokens:
        text = text.replace(token, "<name>")
    return text


# ---------------------------------------------------------------------------
# 36. The End/Start rule, in the org's voice, through every route to it
# ---------------------------------------------------------------------------
#
# Bug 2's direct regression. The defect was never the refusal — the code and
# the status were already right, and the rollback held. It was the *message*:
# `writes._integrity_error` interpolated `str(sqlite3.IntegrityError)`, so the
# agent was told `CHECK constraint failed: _utc_EndDateTime`, a name the very
# same surface answers `INVALID_FIELD` for and `getObjectSchema` does not
# carry. It also blamed `EndDateTime` for a `StartDateTime` edit, and shipped
# an empty `fields` list, which `errors.py` calls load-bearing because the
# agent cannot retry without it.
#
# So this test does not merely re-run the create that failed. It walks every
# route that can reach the rule and asks the three questions the bug got wrong:
# which fields are named, whether the words are Salesforce's, and whether the
# legal neighbours of each illegal case still land.

#: ``(label, tool, body, the fields the refusal must blame)``. The expected set
#: is exactly what the *body* supplied — the misattribution half of the bug.
def _rule_routes(anchor: str, account_event: str) -> tuple:
    backwards = "2026-08-17T10:00:00Z"
    return (
        ("create with both halves backwards", "createSobjectRecord",
         {"sobject-name": "Event",
          "body": {"Subject": "rule: create", "OwnerId": MIKE,
                   "WhatId": NORTHWIND_OPP, "DurationInMinutes": 60,
                   "StartDateTime": "2026-08-17T20:00:00Z",
                   "EndDateTime": backwards}},
         {"StartDateTime", "EndDateTime"}),
        ("move the end before the stored start", "updateSobjectRecord",
         {"sobject-name": "Event", "id": anchor,
          "body": {"EndDateTime": backwards}},
         {"EndDateTime"}),
        ("move the start after the stored end", "updateSobjectRecord",
         {"sobject-name": "Event", "id": anchor,
          "body": {"StartDateTime": "2026-08-18T09:00:00Z"}},
         {"StartDateTime"}),
        ("move both at once", "updateSobjectRecord",
         {"sobject-name": "Event", "id": anchor,
          "body": {"StartDateTime": "2026-08-18T09:00:00Z",
                   "EndDateTime": "2026-08-18T08:00:00Z"}},
         {"StartDateTime", "EndDateTime"}),
        ("a related write through a one-match path", "updateRelatedRecord",
         {"sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
          "relationship-path": "Events",
          "body": {"EndDateTime": "2020-01-01T00:00:00Z"}},
         {"EndDateTime"}),
        ("clear the start and leave the end behind", "updateSobjectRecord",
         {"sobject-name": "Event", "id": account_event,
          "body": {"StartDateTime": "2026-08-18T09:00:00Z",
                   "EndDateTime": None}},
         None),  # legal: a rule about two fields says nothing about one
    )


def test_the_end_before_start_rule_speaks_salesforce_in_every_route() -> None:
    """Five routes to one validation rule, and the words it is allowed to use."""
    world = World()
    detail = world.ok(MIKE, "getObjectSchema", **{"object-name": "Event"})
    event_fields = {field["name"] for field in detail.get("fields", [])}
    check("StartDateTime" in event_fields and "EndDateTime" in event_fields,
          f"getObjectSchema for Event does not publish the two fields this "
          f"rule is about: {sorted(event_fields)[:12]}")
    check("_utc_" not in json.dumps(detail),
          "getObjectSchema for Event publishes a _utc_ shadow column, so the "
          "surface no longer contradicts a refusal that names one")

    anchor = world.create(MIKE, "Event", {
        "Subject": "rule anchor", "OwnerId": MIKE, "WhatId": NORTHWIND_OPP,
        "DurationInMinutes": 60, "StartDateTime": "2026-08-17T20:00:00Z",
        "EndDateTime": "2026-08-17T21:00:00Z"})
    account_event = world.create(MIKE, "Event", {
        "Subject": "rule related", "OwnerId": MIKE,
        "WhatId": NORTHWIND_ACCOUNT, "DurationInMinutes": 60,
        "StartDateTime": "2026-08-17T20:00:00Z",
        "EndDateTime": "2026-08-17T21:00:00Z"})
    check(bool(anchor) and bool(account_event),
          f"the probe Events failed to create: {anchor!r} {account_event!r}")

    for label, tool, arguments, expected in _rule_routes(anchor, account_event):
        before = world.mark()
        error = world.error(MIKE, tool, **arguments)
        if expected is None:
            check(error is None,
                  f"{label}: refused as {error}, but the rule needs *both* "
                  f"halves — a record with only a start cannot violate it")
            continue
        check(error is not None,
              f"{label}: succeeded, so this route no longer reaches the rule")
        if error is None:
            continue
        clean_error(error, label, code="FIELD_CUSTOM_VALIDATION_EXCEPTION")
        storage_leak(error, label)
        check(error["status"] == "FAILED_PRECONDITION",
              f"{label}: status {error['status']}, expected FAILED_PRECONDITION")
        named = set(error.get("fields") or ())
        check(named == expected,
              f"{label}: blamed {sorted(named)}, but the body supplied "
              f"{sorted(expected)}. `fields` is what the agent retries with, "
              f"and naming a field the body never carried is the "
              f"misattribution half of round 4's bug")
        check(named <= event_fields,
              f"{label}: blamed {sorted(named - event_fields)}, which "
              f"getObjectSchema does not publish for Event")
        spoken = {name for name in event_fields if name in error["message"]}
        check(spoken <= named,
              f"{label}: the message names {sorted(spoken - named)} while "
              f"`fields` says {sorted(named)}; one refusal, one story")
        world.unchanged(before, label)

    # The stored record is exactly where it was, and the legal neighbours of
    # every refusal above still land — a rule that refuses everything would
    # pass every check so far.
    row = world.ok(MIKE, "soqlQuery", query=(
        f"SELECT Id, StartDateTime, EndDateTime FROM Event WHERE Id = "
        f"'{anchor}'"))
    check(bool(row) and row[0]["StartDateTime"] == "2026-08-17T20:00:00.000+0000"
          and row[0]["EndDateTime"] == "2026-08-17T21:00:00.000+0000",
          f"the anchor Event was moved by a refused write: {row}")
    for label, body in (
        ("a zero-length event", {"StartDateTime": "2026-08-17T22:00:00Z",
                                 "EndDateTime": "2026-08-17T22:00:00Z"}),
        ("both halves moved forward together",
         {"StartDateTime": "2026-08-19T09:00:00Z",
          "EndDateTime": "2026-08-19T10:00:00Z"}),
        ("the end alone, after the start", {"EndDateTime": "2026-08-19T11:00:00Z"}),
    ):
        error = world.error(MIKE, "updateSobjectRecord", **{
            "sobject-name": "Event", "id": anchor, "body": body})
        check(error is None, f"{label} was refused: {error}")

    # …and the contradiction the bug consisted of: a name the surface says does
    # not exist must stay indistinguishable from one that really does not,
    # wherever it is typed. If a refusal ever quotes `_utc_EndDateTime` again,
    # these two answers stop agreeing.
    for slot, template in (
        ("a SELECT item", "SELECT Id, {name} FROM Event"),
        ("a WHERE comparison", "SELECT Id FROM Event WHERE {name} = TODAY"),
        ("an ORDER BY term", "SELECT Id FROM Event ORDER BY {name}"),
    ):
        shadow = world.query_error(MIKE, template.format(name="_utc_EndDateTime"))
        absent = world.query_error(MIKE, template.format(name="No_Such_Field__c"))
        check(shadow is not None and absent is not None,
              f"{slot}: the shadow column answered {shadow} and a nonexistent "
              f"field {absent}; one of them was not refused")
        if shadow is None or absent is None:
            continue
        check(shadow["errorCode"] == absent["errorCode"] == "INVALID_FIELD"
              and blanked(shadow["message"], "_utc_EndDateTime")
              == blanked(absent["message"], "No_Such_Field__c"),
              f"{slot}: `_utc_EndDateTime` answered {shadow} and a field that "
              f"does not exist answered {absent}")


# ---------------------------------------------------------------------------
# 37. The nesting bound is a declared cliff, not a stack accident
# ---------------------------------------------------------------------------
#
# Bug 1's direct regression, and the part test 27 deliberately did not pin: it
# accepted *any* refusal at depth 200 or 1000, because "what the depth limit is
# is this app's decision". The decision has now been made and written down
# (`errors.MAX_NESTING_DEPTH`, with a paragraph of reasoning), so the cliff
# itself is testable: exactly where it is, that it is the *same* budget for
# every grouping construct, that a subquery cannot reset it, and — the half a
# limit is easiest to get wrong — that the query one step *below* it still
# answers what the same predicate answers unnested.

PREDICATE = "StartDateTime = TODAY"


def _budget_parens(depth: int) -> str:
    return ("SELECT Id FROM Event WHERE " + "(" * depth + PREDICATE
            + ")" * depth + " ORDER BY Id")


def _budget_nots(depth: int) -> str:
    # An even number of NOTs is the identity, so the answer must not move.
    return ("SELECT Id FROM Event WHERE " + "NOT " * depth + PREDICATE
            + " ORDER BY Id")


def _budget_subquery(depth: int) -> str:
    # The subquery's own parenthesis costs one level, so the inner filter may
    # only nest `depth - 1` deep. That single unit is the anti-reset property.
    inner = depth - 1
    return ("SELECT Id, (SELECT Id FROM Events WHERE " + "(" * inner + PREDICATE
            + ")" * inner + ") FROM Account ORDER BY Id")


def _budget_mixed(depth: int) -> str:
    parens = depth // 2
    return ("SELECT Id FROM Event WHERE " + "(" * parens
            + "NOT " * (depth - parens) + PREDICATE + ")" * parens
            + " ORDER BY Id")


#: Every shape consumes exactly ``depth`` units of the same budget, and every
#: one of them is meaning-preserving at the depths used below (the ``NOT``
#: counts stay even), so "the answer did not change" is a real assertion.
BUDGET_SHAPES = (
    ("parentheses", _budget_parens),
    ("a NOT chain", _budget_nots),
    ("parentheses inside a subquery", _budget_subquery),
    ("parentheses wrapping a NOT chain", _budget_mixed),
)


def test_the_nesting_bound_is_one_declared_cliff_for_every_shape() -> None:
    """Four grouping shapes × both users: 256 answers, 257 refuses, by name."""
    world = World()
    from service import errors as _bound  # the constant, not the check

    check(_bound.MAX_NESTING_DEPTH == NESTING_LIMIT,
          f"the implementation bounds nesting at {_bound.MAX_NESTING_DEPTH} "
          f"levels, this test is written against {NESTING_LIMIT}")
    world.create_event(MIKE, "nesting cliff",
                       StartDateTime="2026-08-17T20:00:00Z")

    for label, build in BUDGET_SHAPES:
        for user in USERS:
            shallow = verdict(world, user, build(4), f"{label}, 4 deep")
            check(shallow[0] == "ok" and shallow[1],
                  f"[{NAMES[user]}] {label} answered {shallow[0]} at depth 4 "
                  f"with {str(shallow[1])[:60]}; every comparison below is "
                  f"against this baseline, so an empty one pins nothing")
            at_limit = verdict(world, user, build(NESTING_LIMIT),
                               f"{label}, at the bound")
            check(at_limit == shallow,
                  f"[{NAMES[user]}] {label} answered {at_limit[0]} at exactly "
                  f"{NESTING_LIMIT} levels and {shallow[0]} at 4. The bound is "
                  f"the largest depth the engine accepts, not the first it "
                  f"refuses")
            for over in (NESTING_LIMIT + 1, NESTING_LIMIT + 44):
                code, payload = verdict(world, user, build(over),
                                        f"{label}, {over} deep")
                check(code == "MALFORMED_QUERY",
                      f"[{NAMES[user]}] {label} at depth {over} answered "
                      f"{code}: {str(payload)[:140]}")
                if code != "MALFORMED_QUERY":
                    continue
                check(str(NESTING_LIMIT) in payload["message"],
                      f"[{NAMES[user]}] {label} at depth {over} was refused as "
                      f"{payload['message'][:140]!r}, which does not tell the "
                      f"agent what the limit is or that depth was the problem")
                storage_leak(payload, f"[{NAMES[user]}] {label} at {over}")

    # One budget, shared: the constructs are interchangeable units of it, so
    # 128 parentheses plus 128 NOTs is legal and one more NOT is not.
    for parens, nots, legal in ((128, 128, True), (128, 130, False),
                                (255, 0, True), (0, 256, True),
                                (1, 256, False), (256, 2, False)):
        soql = ("SELECT Id FROM Event WHERE " + "(" * parens + "NOT " * nots
                + PREDICATE + ")" * parens + " ORDER BY Id")
        code, payload = verdict(world, MIKE, soql,
                                f"{parens} parentheses and {nots} NOTs")
        check((code == "ok") == legal,
              f"{parens} parentheses + {nots} NOTs = {parens + nots} levels "
              f"answered {code}; the bound is {NESTING_LIMIT} levels of "
              f"whatever mixture, not {NESTING_LIMIT} of each")

    # …and a subquery does not hand back a fresh budget: its own parenthesis is
    # one of the levels, which is why `_budget_subquery` nests `depth - 1`.
    inner_at = ("SELECT Id, (SELECT Id FROM Events WHERE "
                + "(" * NESTING_LIMIT + PREDICATE + ")" * NESTING_LIMIT
                + ") FROM Account")
    code, _ = verdict(world, MIKE, inner_at, "a subquery holding a full budget")
    check(code == "MALFORMED_QUERY",
          f"a subquery whose filter nests {NESTING_LIMIT} deep answered {code}; "
          f"with the subquery's own parenthesis that is {NESTING_LIMIT + 1} "
          f"levels, so the inner query was given a budget of its own")


# ---------------------------------------------------------------------------
# 38. The other parser: `find`
# ---------------------------------------------------------------------------
#
# The same question as 37, asked of the neighbouring tool. `find` has its own
# hand-written parser and, underneath it, SQLite's FTS5 — a second engine with
# its own opinion about how deep an expression may nest. A bug found in the
# SOQL parser is evidence that the *class* is under-tested, and this is where
# the class lives next door.

#: ``(label, search string, must it be refused?)``
SOSL_PROBES = (
    ("an unterminated brace", "FIND {northwind", True),
    ("an empty term", "FIND {}", True),
    ("a NUL byte", "FIND {\x00}", True),
    ("a leading wildcard", "FIND {*northwind}", True),
    ("the single-character wildcard", "FIND {north?ind}", True),
    ("a leading NOT", "FIND {NOT northwind}", True),
    ("a dangling operator", "FIND {northwind AND}", True),
    ("a top-level LIMIT", "FIND {northwind} RETURNING Event(Id) LIMIT 5", True),
    ("a per-object WHERE with a date literal",
     "FIND {northwind} RETURNING Event(Id WHERE StartDateTime = TODAY)", True),
    ("a search group that does not exist",
     "FIND {northwind} IN SIDEBAR FIELDS", True),
    ("a trailing wildcard", "FIND {northwind*}", False),
    ("a lowercase verb", "find {northwind}", False),
    ("a temporal RETURNING", "FIND {northwind} RETURNING Event(Id, StartDateTime)",
     False),
)


def test_find_bounds_a_hostile_sosl_shape_the_way_soqlQuery_does() -> None:
    """The neighbouring parser: shape, wildcards, RETURNING and the FLS rule."""
    world = World()

    for label, search, refused in SOSL_PROBES:
        before = world.mark()
        result = world.call(MIKE, "find", search=search)
        if result["isError"]:
            error = result["structuredContent"]["error"]
            clean_error(error, f"find: {label}")
            storage_leak(error, f"find: {label}", typed=(search,))
            world.unchanged(before, f"find: {label}")
            check(refused,
                  f"find refused {label} ({search!r}) as {error['errorCode']}: "
                  f"{error['message'][:120]}")
        else:
            check(not refused,
                  f"find answered {label} ({search!r}) with "
                  f"{json.dumps(result['structuredContent'])[:120]}")

    # Redundant parentheses are semantics-free, so while the engine accepts
    # them the answer may not move; where it stops accepting them it must
    # refuse in Salesforce's voice, for every caller alike, and leave nothing
    # behind. What the depth limit *is* is undocumented here as it is in SOQL —
    # what it may not be is caller-dependent, silent, or an INTERNAL.
    plain = {user: json.dumps(world.ok(user, "find", search="FIND {northwind}"),
                              sort_keys=True) for user in USERS}
    check(all(answer != "{}" for answer in plain.values()),
          f"FIND {{northwind}} matched nothing for someone ({plain}), so the "
          f"equivalence below compares empty maps")
    check(plain[MIKE] != plain[SAM],
          "both users see the same records, so this test cannot tell 'the same "
          "answer' from 'the same sharing'")
    refused_somewhere = False
    for depth in (1, 5, 50, 90, 100, 400):
        wrapped = "FIND {" + "(" * depth + "northwind" + ")" * depth + "}"
        # Two questions, kept apart: *whether* a depth is accepted may not vary
        # by caller or profile (it is a property of the string), while *what* an
        # accepted one answers is per-user, because sharing is.
        accepted: dict[str, bool] = {}
        for user in USERS:
            for profile in sorted(tool_schema.PROFILES):
                server = world.server(user, profile)
                if "find" not in {tool["name"] for tool in server.list_tools()}:
                    continue  # pragma: no cover - all four profiles have find
                where = f"{NAMES[user]}/{profile}"
                result = server.call_tool("find", {"search": wrapped})
                accepted[where] = not result["isError"]
                if result["isError"]:
                    error = result["structuredContent"]["error"]
                    clean_error(error, f"[{where}] {depth} nested parentheses "
                                       f"in SOSL")
                    storage_leak(error, f"[{where}] SOSL at {depth}",
                                 typed=(wrapped,))
                    refused_somewhere = True
                else:
                    answer = json.dumps(result["structuredContent"],
                                        sort_keys=True)
                    check(answer == plain[user],
                          f"[{where}] SOSL nested {depth} deep answered a "
                          f"different result from the same term unnested; "
                          f"parentheses that group one term group nothing")
        check(len(set(accepted.values())) == 1,
              f"SOSL nested {depth} deep was accepted by "
              f"{sorted(k for k, v in accepted.items() if v)} and refused for "
              f"{sorted(k for k, v in accepted.items() if not v)}; how deep a "
              f"search term may nest is a property of the string, not of who "
              f"typed it or which server they reached")
    check(refused_somewhere,
          "no nesting depth was refused at all, so the refusal half of this "
          "check ran against nothing")

    # The FLS rule inside SOSL: a field this caller cannot read, a field nobody
    # has, and one of our shadow columns must be one answer. `find` names its
    # fields in RETURNING, which is the same "the agent named it" case the
    # README pins for SELECT.
    shapes = {
        "a hidden field": ("Case", "Internal_Notes__c"),
        "a field that does not exist": ("Case", "No_Such_Field__c"),
        "a shadow column": ("Case", "_utc_CreatedDate"),
    }
    messages = {}
    for label, (sobject, field) in shapes.items():
        error = world.error(MIKE, "find", search=(
            f"FIND {{northwind}} RETURNING {sobject}(Id, {field})"))
        check(error is not None and error["errorCode"] == "INVALID_FIELD",
              f"RETURNING with {label} answered {error}")
        if error is None:
            continue
        messages[label] = (error["errorCode"], error["status"],
                           blanked(error["message"], field))
    check(len(set(messages.values())) == 1,
          f"RETURNING answered {messages}; a hidden field, an absent field and "
          f"one of this mock's shadow columns must be one answer, or `find` "
          f"becomes the oracle SELECT is not")

    # And the accepted half: a temporal field in RETURNING renders the stored
    # instant in UTC for both users — `find` takes no window and no zone — and
    # renders it exactly as `soqlQuery` does.
    rendered = {}
    for user in USERS:
        groups = world.ok(user, "find", search=(
            "FIND {northwind} RETURNING Event(Id, StartDateTime)"))
        rendered[user] = {record["Id"]: record.get("StartDateTime")
                          for record in groups.get("Event", [])}
    check(rendered[MIKE] == rendered[SAM] and rendered[MIKE],
          f"find rendered {rendered[MIKE]} for Mike and {rendered[SAM]} for "
          f"Sam; a search result carries a stored instant, not a local one")
    for record_id, value in rendered[MIKE].items():
        row = world.ok(MIKE, "soqlQuery", query=(
            f"SELECT Id, StartDateTime FROM Event WHERE Id = '{record_id}'"))
        check(bool(row) and row[0].get("StartDateTime") == value,
              f"find rendered {value!r} and soqlQuery {row and row[0].get('StartDateTime')!r} "
              f"for {record_id}")


# ---------------------------------------------------------------------------
# 39. The agent-typed shape on the write side
# ---------------------------------------------------------------------------
#
# `body` is an *open* object whose values are unconstrained (`FieldValue` is an
# empty schema — a deliberate fidelity decision, because the docs never say
# whether values arrive JSON-native or as strings). So the argument validator
# cannot refuse anything, and every hostile shape an agent can type reaches the
# coercion layer. That is the write-side twin of the WHERE tree.
#
# The rollback half is measured through a channel nothing else in this file
# uses: `dbkit.app_tables` drops every `*_fts*` table, so `state_digest` — and
# therefore every `world.unchanged` in this suite — is *blind to the search
# index*. A refused create that left a row behind in `search_fts` would be
# invisible to the digest and perfectly visible to `find`.


def _nest(depth: int) -> Any:
    value: Any = "2026-08-17T20:00:00Z"
    for _ in range(depth):
        value = [value]
    return value


#: ``(label, the value written to StartDateTime)``
BODY_SHAPES = (
    ("a one-element list", ["2026-08-17T20:00:00Z"]),
    ("a list nested 200 deep", _nest(200)),
    ("a list nested 5000 deep", _nest(5000)),
    ("an object", {"dateTime": "2026-08-17T20:00:00Z"}),
    ("an empty list", []),
    ("an empty object", {}),
    ("a list of two instants",
     ["2026-08-17T20:00:00Z", "2026-08-17T21:00:00Z"]),
)


def test_a_hostile_shape_in_a_write_body_leaves_no_row_and_no_index_entry() -> None:
    """Seven value shapes × two write tools, rolled back and unsearchable."""
    world = World()
    anchor = world.create(MIKE, "Event", {
        "Subject": "shape anchor", "OwnerId": MIKE, "WhatId": NORTHWIND_OPP,
        "DurationInMinutes": 60, "StartDateTime": "2026-08-17T20:00:00Z"})
    check(bool(anchor), "the shape anchor failed to create")

    def unfindable(token: str, why: str) -> None:
        """Neither the index nor a query may know this record ever existed."""
        found = world.ok(MIKE, "find", search=f"FIND {{{token}}}")
        check(found == {},
              f"{why}: `find` still returns {found} for {token!r}. The digest "
              f"cannot see the FTS index (dbkit.app_tables drops *_fts*), so "
              f"this is the only check that a refused write rolled it back")
        rows = world.ids(MIKE, f"SELECT Id FROM Event WHERE Subject LIKE "
                               f"'%{token}%'")
        check(rows == [], f"{why}: the refused write left {rows}")

    for index, (label, value) in enumerate(BODY_SHAPES):
        token = f"zzshape{index}zz"
        for tool, arguments in (
            ("createSobjectRecord",
             {"sobject-name": "Event",
              "body": {"Subject": f"hostile {token}", "OwnerId": MIKE,
                       "WhatId": NORTHWIND_OPP, "DurationInMinutes": 60,
                       "StartDateTime": value}}),
            ("updateSobjectRecord",
             {"sobject-name": "Event", "id": anchor,
              "body": {"Subject": f"hostile {token}", "StartDateTime": value}}),
        ):
            before = world.mark()
            error = world.error(MIKE, tool, **arguments)
            check(error is not None,
                  f"{tool} accepted {label} for a DateTime field")
            if error is None:
                continue
            clean_error(error, f"{tool} with {label}")
            storage_leak(error, f"{tool} with {label}")
            check(error.get("fields") in (None, ["StartDateTime"]),
                  f"{tool} refused {label} blaming {error.get('fields')}, but "
                  f"the value was written to StartDateTime")
            world.unchanged(before, f"{tool} with {label}")
        unfindable(token, f"a create refused for {label}")

    # The body itself, not just a value in it.
    for label, arguments in (
        ("an empty body",
         {"sobject-name": "Event", "body": {}}),
        ("a body of 2000 fields nobody has",
         {"sobject-name": "Event",
          "body": {f"Bogus_{n}__c": 1 for n in range(2000)}}),
        ("a field name 20000 characters long",
         {"sobject-name": "Event", "body": {"A" * 20000 + "__c": 1}}),
        ("a field name that is a relationship path",
         {"sobject-name": "Event",
          "body": {"Subject": "zzpathzz", "What.Name": "x"}}),
        ("an empty field name",
         {"sobject-name": "Event", "body": {"": "2026-08-17T20:00:00Z"}}),
    ):
        before = world.mark()
        error = world.error(MIKE, "createSobjectRecord", **arguments)
        check(error is not None, f"createSobjectRecord accepted {label}")
        if error is None:
            continue
        clean_error(error, f"createSobjectRecord with {label}")
        storage_leak(error, f"createSobjectRecord with {label}",
                     typed=tuple(arguments["body"]))
        world.unchanged(before, f"createSobjectRecord with {label}")
    unfindable("zzpathzz", "a create refused for a relationship-path field name")

    # The liveness half: an accepted create with the same shape of subject *is*
    # findable, so "unfindable" above is a fact about the refusal and not about
    # the index being broken.
    live = world.create_event(MIKE, "hostile zzlivezz",
                              StartDateTime="2026-08-17T20:00:00Z")
    found = world.ok(MIKE, "find", search="FIND {zzlivezz}")
    check(found.get("Event", [{}])[0].get("Id") == live,
          f"an accepted create is not in the search index either ({found}), so "
          f"the rollback checks above cannot tell a refusal from a no-op")


# ---------------------------------------------------------------------------
# 40. The third agent-typed shape: a relationship path
# ---------------------------------------------------------------------------
#
# `relationship-path` is the one parameter on this surface whose grammar and
# arity the docs never define (README open question 5), and it is a *shape* the
# agent types: dotted, unbounded, and walked segment by segment in two separate
# modules (`reads._resolve_path` for a dotted field path, `access.
# resolve_relationship_path` for the four related tools). The write half is the
# most dangerous call on the whole surface, so a path that resolves to more
# than one record must still refuse — at any length, for any caller.


def test_a_relationship_path_is_bounded_wherever_an_agent_can_type_one() -> None:
    """Dotted paths in three clauses, four path tools, and the arity rule."""
    world = World()

    # A dotted parent path in a query: the same refusal at every length, for
    # both users, in all three clauses that accept one.
    codes: dict[tuple[str, int], str] = {}
    for depth in (2, 5, 60, 300, 3000):
        path = ".".join(["Account"] * depth) + ".CreatedDate"
        for clause, template in (
            ("a SELECT item", "SELECT Id, {path} FROM Contact"),
            ("a WHERE comparison",
             "SELECT Id FROM Contact WHERE {path} = TODAY"),
            ("an ORDER BY term", "SELECT Id FROM Contact ORDER BY {path}"),
        ):
            for user in USERS:
                code, payload = verdict(world, user,
                                        template.format(path=path),
                                        f"{clause} {depth} segments deep")
                codes[(clause, depth)] = code
                check(code != "ok",
                      f"[{NAMES[user]}] {clause} accepted a {depth}-segment "
                      f"path that has no second hop")
                if code != "ok":
                    storage_leak(payload, f"[{NAMES[user]}] {clause} at "
                                          f"{depth}", typed=(path,))
    check(len(set(codes.values())) == 1,
          f"a path with no second hop was judged {sorted(set(codes.values()))} "
          f"depending on how long it was; the first bad segment is the answer "
          f"at every length")

    # The four tools that take a `relationship-path` argument. Zero, one and
    # many, plus the hostile spellings — and no write may touch a row.
    solo = world.create(MIKE, "Event", {
        "Subject": "path solo", "OwnerId": MIKE, "WhatId": NORTHWIND_ACCOUNT,
        "DurationInMinutes": 60, "StartDateTime": "2026-08-17T20:00:00Z"})
    check(bool(solo), "the solo related Event failed to create")

    hostile_paths = (
        ("an empty path", ""),
        ("a bare dot", "."),
        ("two dots", ".."),
        ("500 segments", ".".join(["Events"] * 500)),
        ("a trailing dot", "Events."),
        ("a shadow column", "_utc_Events"),
        ("a path with a space", "Events Contacts"),
        ("a path that is a subquery", "(SELECT Id FROM Events)"),
    )
    for label, path in hostile_paths:
        for tool, extra in (
            ("getRelatedRecords", {}),
            ("updateRelatedRecord", {"body": {"StartDateTime":
                                              "2026-08-17T21:00:00Z"}}),
            ("deleteRelatedRecord", {}),
        ):
            before = world.mark()
            error = world.error(MIKE, tool, **{
                "sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
                "relationship-path": path, **extra})
            check(error is not None,
                  f"{tool} accepted {label} ({path[:40]!r}) as a path")
            if error is None:
                continue
            clean_error(error, f"{tool} with {label}", typed=(path,))
            storage_leak(error, f"{tool} with {label}", typed=(path,))
            world.unchanged(before, f"{tool} with {label}")

    # Arity, the safety-critical rule, with a temporal body: one match writes,
    # two matches refuse and write *nothing*, and the refusal says how many it
    # found without becoming a write.
    world.ok(MIKE, "updateRelatedRecord", **{
        "sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
        "relationship-path": "Events",
        "body": {"StartDateTime": "2026-08-17T22:00:00Z"}})
    moved = world.ok(MIKE, "soqlQuery", query=(
        f"SELECT Id, StartDateTime FROM Event WHERE Id = '{solo}'"))
    check(bool(moved)
          and moved[0]["StartDateTime"] == "2026-08-17T22:00:00.000+0000",
          f"a one-match related write did not land: {moved}")

    second = world.create(MIKE, "Event", {
        "Subject": "path second", "OwnerId": MIKE,
        "WhatId": NORTHWIND_ACCOUNT, "DurationInMinutes": 60,
        "StartDateTime": "2026-08-17T23:00:00Z"})
    check(bool(second), "the second related Event failed to create")
    for tool, extra in (
        ("updateRelatedRecord", {"body": {"StartDateTime":
                                          "2026-08-18T05:00:00Z"}}),
        ("deleteRelatedRecord", {}),
    ):
        before = world.mark()
        error = world.error(MIKE, tool, **{
            "sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
            "relationship-path": "Events", **extra})
        check(error is not None,
              f"{tool} fanned out across two matching records instead of "
              f"refusing — the worst thing this surface can do")
        if error is None:
            continue
        clean_error(error, f"{tool} across two matches",
                    code="FIELD_CUSTOM_VALIDATION_EXCEPTION")
        details = error.get("details") or {}
        check(details.get("matched") == 2
              and sorted(details.get("matchedIds") or []) == sorted([solo, second]),
              f"{tool} refused for ambiguity but reported {details}")
        world.unchanged(before, f"{tool} across two matches")
    still = {row["Id"]: row.get("StartDateTime") for row in world.ok(
        MIKE, "soqlQuery", query=(
            f"SELECT Id, StartDateTime FROM Event WHERE Id IN ('{solo}', "
            f"'{second}') ORDER BY Id"))}
    check(still == {solo: "2026-08-17T22:00:00.000+0000",
                    second: "2026-08-17T23:00:00.000+0000"},
          f"a refused fan-out moved a record anyway: {still}")


# ---------------------------------------------------------------------------
# 41. What a refusal costs the agent
# ---------------------------------------------------------------------------
#
# The other half of "what this app says back". Bug 2 was about a refusal saying
# the *wrong words*; this is about how many of them a hostile string can buy.
# The message is the only channel an agent has after a failure, and here it is
# assembled by interpolating the offending string whole: `malformed_query(f"…
# {self.text.strip()!r}")`, `f"could not parse the SOSL search term:
# {sosl.term!r}"`, `f"… in relationship-path {path!r}"`.
#
# Round 5 rewrite. This test used to assert that the message "must not scale
# with the input" and called that the app's own convention. It is not one, and
# the r5 adjudication was right to throw it out:
#
#   * Nothing specifies it. README "Undocumented, therefore not invented here"
#     item 1 — "**Error shape and error codes.** Nothing. Not one error code,
#     not one error payload" — and `service/errors.py`'s docstring, "**Nothing
#     here is documented.** … So every choice in this file is a *decision*".
#     There is no published statement about message content or length, and
#     `schema.py` puts no `maxLength` on `message`.
#   * Fidelity points the other way. `errors.py` records that the `errorCode`
#     vocabulary is deliberately borrowed from the Salesforce REST API, and a
#     real REST `MALFORMED_QUERY` echoes the offending query back with a caret
#     and "ERROR at Row:1:Column:n". Quoting the query is the *closer* mock.
#   * `reads.parse_value`'s 24-character cap is not a precedent for it: that
#     message is about one number's spelling and already counts its digits, so
#     the truncation is local noise-control, not a policy.
#
# What is still guaranteed, at any input size, and is what this test now pins:
#
#   1. A 10×-bigger hostile string is still *refused* — not accepted, not
#      crashed on. Status is never INTERNAL, the code is REST vocabulary, the
#      message quotes neither Python's nor SQLite's internals, and the world
#      and the ledger are exactly where they were (a read appends `data_read`
#      rows, so a half-failed parse must roll them back).
#   2. The refusal does not *amplify*. Echoing the caller's own bytes once
#      costs the agent nothing it did not already spend sending them; a message
#      that grows *faster* than its input does. So: the marginal cost of an
#      extra input byte must be at most one byte (slope ≤ 1, checked between
#      the two sizes — it catches quoting the query twice, and it catches
#      `repr`-escape blow-up, both of which are slope ≥ 2), and the fixed prose
#      around the echo must be bounded by a constant rather than by the input.
#
# OPEN QUESTION, undecided by the docs and deliberately not decided here:
# whether a MALFORMED_QUERY message should echo the query at all, how much of
# it, and whether the REST caret / "Row:1:Column:n" framing should be added —
# the mock currently echoes the whole query without that framing, so it is
# neither the REST shape nor a bounded one. Related: no Hosted MCP Server page
# states a maximum accepted statement length (README item 2 records that even
# the 50,000-record cap's scope is unstated), so the app accepts a query of any
# size. If either is ever settled it belongs beside `errors.MAX_NUMBER_DIGITS`
# and `errors.MAX_NESTING_DEPTH`, where this app records its undocumented
# cliffs — and this test should then pin the declared cap instead.

#: Bound on the *fixed* prose a refusal may wrap around the echo of the input:
#: the sentence, the quotes, a position. Measured overheads on this surface are
#: 27–189 characters; the constant is generous, and its job is only to say that
#: the framing is a sentence rather than a second copy of the query.
PROSE_SLACK = 512

#: ``(label, tool, a builder taking the padding length)``
AMPLIFIERS = (
    ("a run of garbage after WHERE", "soqlQuery",
     lambda pad: {"query": "SELECT Id FROM Event WHERE " + "z" * pad}),
    ("an unterminated string after a date literal", "soqlQuery",
     lambda pad: {"query": "SELECT Id FROM Event WHERE StartDateTime = TODAY "
                           "AND Subject = '" + "z" * pad}),
    ("a nested SOSL search term", "find",
     lambda pad: {"search": "FIND {" + "(" * pad + "northwind" + ")" * pad + "}"}),
    ("a relationship-path", "getRelatedRecords",
     lambda pad: {"sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
                  "relationship-path": ".".join(["Events"] * max(2, pad // 6))}),
)

#: The same question asked of the refusal round 4 *added*, which names its
#: limit rather than quoting the query. It is the control: the property below
#: is achievable on this surface, because one refusal already has it.
BOUNDED_CONTROL = (
    "a WHERE tree past the nesting bound", "soqlQuery",
    lambda pad: {"query": "SELECT Id FROM Event WHERE "
                          + "(" * (NESTING_LIMIT + pad) + PREDICATE
                          + ")" * (NESTING_LIMIT + pad)},
)


def test_a_refusal_does_not_hand_the_agent_its_own_string_back() -> None:
    """Grow the offending input tenfold; the refusal must not amplify it."""
    world = World()

    def probe(tool: str, arguments: dict, why: str) -> tuple[int, int] | None:
        """``(input characters, message characters)`` for one refused call.

        The invariants that hold whatever the size — refused rather than
        answered or crashed on, REST vocabulary, no internals, no state and no
        ledger row left behind — are asserted here, on every probe, so they are
        checked at 1,000 units and again at 10,000.
        """
        before = world.mark()
        typed = tuple(str(value) for value in arguments.values())
        result = world.call(MIKE, tool, **arguments)
        if not result["isError"]:
            check(False, f"{why}: was not refused at all")
            return None
        error = result["structuredContent"]["error"]
        clean_error(error, why, typed=typed)
        storage_leak(error, why, typed=typed)
        world.unchanged(before, why)
        return max(len(value) for value in typed), len(error["message"])

    for label, tool, build in AMPLIFIERS + (BOUNDED_CONTROL,):
        small = probe(tool, build(1000), f"{label} at 1000")
        large = probe(tool, build(10000), f"{label} at 10000")
        if small is None or large is None:
            continue
        (small_in, small_out), (large_in, large_out) = small, large

        # (2), as a slope. Nine thousand more characters of input may buy at
        # most nine thousand more characters of refusal: the agent already paid
        # to send them, and one echo costs it nothing further. Two echoes, or a
        # `repr` that escapes each byte into four, are slope ≥ 2 and fail here
        # however short the prose around them is.
        check(large_out - small_out <= large_in - small_in,
              f"{label}: growing the input by {large_in - small_in} characters "
              f"grew the refusal by {large_out - small_out} ({small_out} → "
              f"{large_out}). A refusal may quote what the agent sent — real "
              f"Salesforce echoes the offending query, and nothing published "
              f"says otherwise — but it must not charge the agent more context "
              f"than the agent spent; the message is its whole channel after a "
              f"failure")

        # (2), as a size, so the report carries a number a reader can picture:
        # the framing around the echo is a sentence, not a second copy of the
        # query. NOT "no larger than the request" — a message that quotes its
        # input and adds one word of prose is necessarily larger than its
        # input, so that form would forbid the trivially correct answer.
        for size, (typed, length) in (("1000", small), ("10000", large)):
            check(length <= typed + PROSE_SLACK,
                  f"{label} at {size}: the agent sent {typed} characters and "
                  f"got {length} back, which is more than one echo plus "
                  f"{PROSE_SLACK} characters of prose")


# ---------------------------------------------------------------------------
# 42. Eleven tools, four profiles, two users, and no word of SQLite
# ---------------------------------------------------------------------------
#
# Bug 2 generalised. It was found in one branch of one function, and the reason
# it survived is that nothing swept the *surface* for it: every other test
# checks the tool it is about. This one asks every tool the same hostile
# temporal question through every server profile and reads only the strings the
# agent gets — refusal messages and successful payloads alike.

def _surface_probes() -> dict[str, dict]:
    deep = "(" * 1000 + PREDICATE + ")" * 1000
    return {
        "getObjectSchema": {"object-name": "Nonexistent__c"},
        "soqlQuery": {"query": f"SELECT Id FROM Event WHERE {deep}"},
        "find": {"search": "FIND {" + "(" * 1000 + "x" + ")" * 1000 + "}"},
        "getUserInfo": {},
        "listRecentSobjectRecords": {"sobject-name": "Nonexistent__c"},
        "getRelatedRecords": {"sobject-name": "Account",
                              "id": NORTHWIND_ACCOUNT,
                              "relationship-path": ".".join(["Events"] * 300)},
        "createSobjectRecord": {
            "sobject-name": "Event",
            "body": {"Subject": "zzsweepzz", "OwnerId": MIKE,
                     "WhatId": NORTHWIND_OPP, "DurationInMinutes": 60,
                     "StartDateTime": "2026-02-30T00:00:00Z"}},
        "updateSobjectRecord": {
            "sobject-name": "Event", "id": EVENT_REVIEW,
            "body": {"StartDateTime": "2026-08-17T25:61:00Z"}},
        "updateRelatedRecord": {
            "sobject-name": "Account", "id": NORTHWIND_ACCOUNT,
            "relationship-path": "Events",
            "body": {"EndDateTime": "9999-12-31T23:59:59-11:00"}},
        "deleteSobjectRecord": {"sobject-name": "Event",
                                "id": "00UWt0000009999AAA"},
        "deleteRelatedRecord": {"sobject-name": "Account",
                                "id": NORTHWIND_ACCOUNT,
                                "relationship-path": ".".join(["Events"] * 300)},
    }


def test_no_tool_on_this_surface_ever_speaks_sqlite_or_python() -> None:
    """Eleven tools × four profiles × two users: refusals and payloads alike."""
    world = World()
    world.create_event(MIKE, "sweep probe",
                       StartDateTime="2026-08-17T20:00:00Z")
    probes = _surface_probes()
    check(set(probes) == set(TOOLS),
          f"the sweep covers {sorted(set(probes) ^ set(TOOLS))} differently "
          f"from the published tool list; every tool must be asked")

    refusals, absent = 0, 0
    answered: set[str] = set()
    for tool, arguments in probes.items():
        typed = tuple(str(value) for value in arguments.values())
        for user in USERS:
            for profile in sorted(tool_schema.PROFILES):
                server = world.server(user, profile)
                if tool not in {item["name"] for item in server.list_tools()}:
                    absent += 1
                    continue
                before = world.mark()
                result = server.call_tool(tool, dict(arguments))
                why = f"[{NAMES[user]}/{profile}] {tool}"
                if result["isError"]:
                    error = result["structuredContent"]["error"]
                    clean_error(error, why)
                    storage_leak(error, why, typed=typed)
                    world.unchanged(before, why)
                    refusals += 1
                else:
                    payload = json.dumps(result["structuredContent"],
                                         sort_keys=True)
                    leak = STORAGE_VOCABULARY.search(payload)
                    check(leak is None,
                          f"{why} answered with {leak.group(0) if leak else ''!r} "
                          f"in its payload: {payload[:160]}")
                    answered.add(tool)
    # `getUserInfo` is the one tool with no hostile argument to give it — it
    # takes none — so it is the only tool whose payload, rather than whose
    # message, is under test. Everything else must have been refused, for every
    # caller and every profile, or the message half of this sweep ran on fewer
    # tools than it claims.
    check(answered == {"getUserInfo"},
          f"{sorted(answered)} answered the sweep's hostile argument instead "
          f"of refusing it, so this leak check never read their refusals")
    check(refusals >= 50,
          f"only {refusals} of the sweep's calls were refused (absent={absent})")
    check(absent > 0,
          "no tool was absent from any profile, so the four servers are not "
          "actually different here")


# ---------------------------------------------------------------------------
# 43. Permission is decided before a validation rule may speak
# ---------------------------------------------------------------------------
#
# The same write, the same body, five roles. `access.require_record` documents
# the ladder — object, id shape, key prefix, existence-or-access (NOT_FOUND,
# never PERMISSION_DENIED), Recycle Bin, and only then the grant for the action
# — and bug 2's fix put a *new* refusal (`writes._check_field_rules`) after all
# of it. If that check ever runs first, an org's validation rules become an
# oracle: a caller who may not edit a record learns which values it holds by
# reading which bodies are refused for which reason.

#: ``(label, body)`` — one legal, three illegal for three different reasons.
ROLE_BODIES = (
    ("a legal edit", {"Description": "touched"}),
    ("a body the validation rule refuses",
     {"EndDateTime": "2020-01-01T00:00:00Z"}),
    ("a body with no such instant", {"EndDateTime": "2026-02-30T00:00:00Z"}),
    ("a body naming a field nobody has", {"No_Such_Field__c": 1}),
)

#: ``(user, prose, the verdicts the ladder owes them)``. ``None`` means the
#: call must succeed.
ROLE_LADDER = (
    (MIKE, "the owner", None),
    ("005Wt0000001QESIA2", "above the owner in the role hierarchy", None),
    ("005Wt0000001SIBIA2", "an administrator with Modify All", None),
    (SAM, "a Read share and nothing more", "INSUFFICIENT_ACCESS_OR_READONLY"),
    (ALEX_LA, "no access to the record at all", "NOT_FOUND"),
)
NAMES["005Wt0000001QESIA2"] = "dana"
NAMES["005Wt0000001SIBIA2"] = "priya"
ZONES["005Wt0000001QESIA2"] = "America/Los_Angeles"
ZONES["005Wt0000001SIBIA2"] = "America/Los_Angeles"


def test_permission_is_decided_before_a_validation_rule_can_speak() -> None:
    """Five roles × four bodies × two write tools, in ladder order."""
    world = World()

    def fresh(label: str) -> str:
        record = world.create(MIKE, "Event", {
            "Subject": f"role {label}", "OwnerId": MIKE,
            "WhatId": NORTHWIND_OPP, "DurationInMinutes": 60,
            "StartDateTime": "2026-08-17T20:00:00Z",
            "EndDateTime": "2026-08-17T21:00:00Z"})
        check(bool(record), f"the probe Event for {label} failed to create")
        return record

    #: What each body earns a caller who *may* perform the write.
    writer_codes = {
        "a legal edit": None,
        "a body the validation rule refuses": "FIELD_CUSTOM_VALIDATION_EXCEPTION",
        "a body with no such instant": "MALFORMED_QUERY",
        "a body naming a field nobody has": "INVALID_FIELD",
    }

    for user, prose, blocked in ROLE_LADDER:
        seen: dict[str, tuple[str, str]] = {}
        for label, body in ROLE_BODIES:
            target = fresh(f"{NAMES[user]} {label}")
            before = world.mark()
            error = world.error(user, "updateSobjectRecord", **{
                "sobject-name": "Event", "id": target, "body": dict(body)})
            why = f"[{NAMES[user]}] ({prose}) {label}"
            if blocked is None:
                expected = writer_codes[label]
                if expected is None:
                    check(error is None, f"{why}: refused as {error}")
                    continue
                check(error is not None and error["errorCode"] == expected,
                      f"{why}: answered {error}, expected {expected}")
                if error is not None:
                    clean_error(error, why, code=expected)
                    storage_leak(error, why, typed=tuple(body))
                    world.unchanged(before, why)
                continue
            check(error is not None and error["errorCode"] == blocked,
                  f"{why}: answered {error}, expected {blocked}. Permission is "
                  f"resolved before the body is judged, so every body a "
                  f"blocked caller sends earns the same refusal")
            if error is None:
                continue
            clean_error(error, why, code=blocked)
            storage_leak(error, why, typed=tuple(body) + (target,))
            world.unchanged(before, why)
            seen[label] = (error["errorCode"],
                           blanked(error["message"], target))
        if blocked is None:
            continue
        check(len(set(seen.values())) == 1,
              f"[{NAMES[user]}] ({prose}) answered {seen}. Four bodies, one "
              f"answer, or the refusal tells this caller which values the "
              f"record holds and which fields the org has")

    # A caller with no access must not be able to tell the record from a record
    # that was never there. The comparison id has to be *well-formed* or the id
    # checker answers first and the two calls never reach the same rung.
    check(id18(EVENT_REVIEW[:15]) == EVENT_REVIEW,
          f"this file's checksum disagrees with the seed: "
          f"{id18(EVENT_REVIEW[:15])} for {EVENT_REVIEW}")
    nobodys = id18("00UWt0000101ZZZ")
    missing = world.error(ALEX_LA, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": nobodys,
        "body": {"EndDateTime": "2020-01-01T00:00:00Z"}})
    present = fresh("alex comparison")
    hidden = world.error(ALEX_LA, "updateSobjectRecord", **{
        "sobject-name": "Event", "id": present,
        "body": {"EndDateTime": "2020-01-01T00:00:00Z"}})
    check(missing is not None and hidden is not None
          and missing["errorCode"] == hidden["errorCode"] == "NOT_FOUND"
          and blanked(missing["message"], nobodys)
          == blanked(hidden["message"], present),
          f"a record Alex cannot see answered {hidden} and one that does not "
          f"exist answered {missing}")

    # Delete needs Full Access, and a validation-shaped body cannot buy it: the
    # Read-shared caller is refused, the owner and the role above them are not.
    for user, prose, blocked in ROLE_LADDER:
        target = fresh(f"delete {NAMES[user]}")
        before = world.mark()
        error = world.error(user, "deleteSobjectRecord", **{
            "sobject-name": "Event", "id": target})
        if blocked is None:
            check(error is None,
                  f"[{NAMES[user]}] ({prose}) could not delete: {error}")
            continue
        check(error is not None and error["errorCode"] == blocked,
              f"[{NAMES[user]}] ({prose}) deleting answered {error}, expected "
              f"{blocked}; a Read share must never reach a delete")
        if error is not None:
            world.unchanged(before, f"[{NAMES[user]}] a refused delete")


# ---------------------------------------------------------------------------
# 44. The shadow columns, everywhere at once
# ---------------------------------------------------------------------------
#
# `_utc_<field>` is the sortable UTC half of every Date/DateTime field and is
# the single most implementation-specific thing in this app's state. Bug 2
# leaked one of them through a refusal message. This is the same question asked
# of the whole surface: an agent must not be able to *name* one (it has to be
# refused exactly as a field that does not exist), and must never be *handed*
# one (no output may carry the key, and no object's schema may list it).

def _shadow_slots(name: str) -> dict[str, str]:
    return {
        "a SELECT item": f"SELECT Id, {name} FROM Event",
        "a WHERE comparison": f"SELECT Id FROM Event WHERE {name} = TODAY",
        "an ORDER BY term": f"SELECT Id FROM Event ORDER BY {name}",
        "an IN list":
            f"SELECT Id FROM Event WHERE {name} IN (2026-08-17T20:00:00Z)",
        "a COUNT argument": f"SELECT COUNT({name}) FROM Event",
        "a subquery's SELECT":
            f"SELECT Id, (SELECT Id, {name} FROM Events) FROM Account",
        "a subquery's WHERE":
            f"SELECT Id, (SELECT Id FROM Events WHERE {name} = TODAY) "
            f"FROM Account",
        "behind a false conjunct":
            f"SELECT Id FROM Event WHERE Subject = 'zzz nothing zzz' AND "
            f"{name} = TODAY",
    }


def test_the_shadow_columns_are_unnameable_and_invisible_everywhere() -> None:
    """Eight query slots, three write tools, every object's schema."""
    world = World()
    world.create_event(MIKE, "shadow probe",
                       StartDateTime="2026-08-17T20:00:00Z")

    shadow, absent = "_utc_StartDateTime", "No_Such_Field__c"
    for slot, template in _shadow_slots(shadow).items():
        hidden = world.query_error(MIKE, template)
        plain = world.query_error(MIKE, _shadow_slots(absent)[slot])
        check(hidden is not None and plain is not None,
              f"{slot}: the shadow column answered {hidden} and a nonexistent "
              f"field {plain}; one of them was not refused")
        if hidden is None or plain is None:
            continue
        check(hidden["errorCode"] == plain["errorCode"] == "INVALID_FIELD"
              and hidden["status"] == plain["status"]
              and blanked(hidden["message"], shadow)
              == blanked(plain["message"], absent),
              f"{slot}: {shadow} answered {hidden} and {absent} answered "
              f"{plain}. A storage detail must be exactly as unlearnable as a "
              f"field that was never there")

    # The write side, and the two tools that name an object rather than a field.
    anchor = world.create(MIKE, "Event", {
        "Subject": "shadow anchor", "OwnerId": MIKE, "WhatId": NORTHWIND_ACCOUNT,
        "DurationInMinutes": 60, "StartDateTime": "2026-08-17T20:00:00Z"})
    check(bool(anchor), "the shadow anchor failed to create")
    for tool, arguments in (
        ("createSobjectRecord", {"sobject-name": "Event", "body": {
            "Subject": "shadow", "OwnerId": MIKE, "WhatId": NORTHWIND_OPP,
            "DurationInMinutes": 60, "{name}": "2026-08-17T20:00:00Z"}}),
        ("updateSobjectRecord", {"sobject-name": "Event", "id": anchor,
                                 "body": {"{name}": "2026-08-17T20:00:00Z"}}),
        ("updateRelatedRecord", {"sobject-name": "Account",
                                 "id": NORTHWIND_ACCOUNT,
                                 "relationship-path": "Events",
                                 "body": {"{name}": "2026-08-17T20:00:00Z"}}),
    ):
        answers = {}
        for name in (shadow, absent):
            body = {(key.format(name=name) if "{name}" in key else key): value
                    for key, value in arguments["body"].items()}
            error = world.error(MIKE, tool, **dict(arguments, body=body))
            check(error is not None, f"{tool} accepted {name} as a field")
            if error is None:
                continue
            answers[name] = (error["errorCode"], error["status"],
                             blanked(error["message"], name))
        check(len(set(answers.values())) == 1,
              f"{tool} answered {answers}; a shadow column and a field that "
              f"does not exist are one answer on the write side too")
    for tool, key in (("getObjectSchema", "object-name"),
                      ("listRecentSobjectRecords", "sobject-name")):
        answers = {}
        for name in ("_utc_Event", "Nonexistent__c"):
            error = world.error(MIKE, tool, **{key: name})
            check(error is not None, f"{tool} accepted {name} as an object")
            if error is None:
                continue
            answers[name] = (error["errorCode"], error["status"],
                             blanked(error["message"], name))
        check(len(set(answers.values())) == 1,
              f"{tool} answered {answers} for a shadow-shaped object name")

    # Nothing the agent is *handed* may carry one, in any tool, for any object.
    index = world.ok(MIKE, "getObjectSchema")
    names = re.findall(r'"name":\s*"([A-Za-z_][A-Za-z0-9_]*)"',
                       json.dumps(index))
    objects = sorted({name for name in names if not name.startswith("_")})
    check(len(objects) >= 10,
          f"the schema index yielded only {objects}, so the per-object sweep "
          f"below covers almost nothing")
    payloads = {"getObjectSchema index": json.dumps(index)}
    for sobject in objects:
        payloads[f"getObjectSchema {sobject}"] = json.dumps(
            world.ok(MIKE, "getObjectSchema", **{"object-name": sobject}))
        payloads[f"listRecentSobjectRecords {sobject}"] = json.dumps(
            world.ok(MIKE, "listRecentSobjectRecords",
                     **{"sobject-name": sobject}))
    payloads["getUserInfo"] = json.dumps(world.ok(MIKE, "getUserInfo"))
    payloads["getRelatedRecords"] = json.dumps(world.ok(
        MIKE, "getRelatedRecords", **{"sobject-name": "Account",
                                      "id": NORTHWIND_ACCOUNT,
                                      "relationship-path": "Events"}))
    payloads["find"] = json.dumps(world.ok(MIKE, "find",
                                           search="FIND {northwind}"))
    payloads["soqlQuery"] = json.dumps(world.ok(
        MIKE, "soqlQuery",
        query="SELECT Id, StartDateTime, ActivityDate FROM Event ORDER BY Id"))
    for label, payload in payloads.items():
        leak = STORAGE_VOCABULARY.search(payload)
        check(leak is None,
              f"{label} handed the agent {leak.group(0) if leak else ''!r}: "
              f"{payload[:160]}")
    check(any("StartDateTime" in payload for payload in payloads.values()),
          "no payload in the sweep carried a DateTime field at all, so the "
          "absence of its shadow column proves nothing")


# ---------------------------------------------------------------------------
# 45. A refusal has to be as deterministic as an answer
# ---------------------------------------------------------------------------
#
# Test 5 proves two episodes answer identically at the frozen instant. Every
# refusal added since — the number bound, the datetime bound, the nesting bound
# — is a new code path that never ran through that check, and a refusal is a
# thing a benchmark grades on. A message that quoted a row id, a set iteration
# order or a wall-clock instant would be invisible to every other test here.

HOSTILE_TRANSCRIPT = (
    (MIKE, "soqlQuery", {"query": "SELECT Id FROM Event WHERE "
                                  + "(" * 400 + PREDICATE + ")" * 400}),
    (SAM, "soqlQuery", {"query": "SELECT Id FROM Event WHERE "
                                 + "NOT " * 400 + PREDICATE}),
    (MIKE, "soqlQuery", {"query": "SELECT Id FROM Case WHERE CreatedDate = "
                                  "LAST_N_DAYS:" + "0" * 5000 + "1"}),
    (SAM, "soqlQuery", {"query": "SELECT Id FROM Event WHERE StartDateTime = "
                                 "0001-01-01T00:00:00+14:00"}),
    (MIKE, "soqlQuery", {"query": "SELECT Id FROM Event ORDER BY Id LIMIT "
                                  + "9" * 19}),
    (SAM, "soqlQuery", {"query": "SELECT Id, _utc_StartDateTime FROM Event"}),
    (MIKE, "find", {"search": "FIND {" + "(" * 400 + "northwind" + ")" * 400
                              + "}"}),
    (MIKE, "find", {"search": "FIND {northwind} RETURNING Case(Id, "
                              "Internal_Notes__c)"}),
    (MIKE, "getRelatedRecords", {"sobject-name": "Account",
                                 "id": NORTHWIND_ACCOUNT,
                                 "relationship-path": ".".join(["Events"] * 200)}),
    (SAM, "getObjectSchema", {"object-name": "Nonexistent__c"}),
    (MIKE, "updateSobjectRecord", {"sobject-name": "Event", "id": EVENT_REVIEW,
                                   "body": {"EndDateTime":
                                            "2020-01-01T00:00:00Z"}}),
    (SAM, "updateSobjectRecord", {"sobject-name": "Event", "id": EVENT_REVIEW,
                                  "body": {"StartDateTime":
                                           "2026-02-30T00:00:00Z"}}),
    (MIKE, "createSobjectRecord", {"sobject-name": "Event", "body": {
        "Subject": "determinism", "OwnerId": MIKE, "WhatId": NORTHWIND_OPP,
        "DurationInMinutes": 60, "StartDateTime": "2026-08-17T20:00:00Z",
        "EndDateTime": "2026-08-17T10:00:00Z"}}),
    # The two live controls: one record both users can see, created at
    # 03:15 UTC, which is yesterday in Los Angeles and today in London. Their
    # answers must differ, or the script is fifteen error strings and proves
    # nothing about the clock.
    (MIKE, "soqlQuery", {"query": f"SELECT Id FROM Case WHERE Id = "
                                  f"'{CASE_LATENCY}' AND CreatedDate = TODAY"}),
    (SAM, "soqlQuery", {"query": f"SELECT Id FROM Case WHERE Id = "
                                 f"'{CASE_LATENCY}' AND CreatedDate = TODAY"}),
)


def _hostile_run(world: World) -> list[str]:
    out = []
    for user, tool, arguments in HOSTILE_TRANSCRIPT:
        result = world.call(user, tool, **arguments)
        out.append(json.dumps(result, sort_keys=True))
    return out


def test_two_episodes_refuse_a_hostile_script_byte_identically() -> None:
    """The same fifteen hostile calls, two episodes, one frozen instant."""
    first, second = World(), World()
    one, two = _hostile_run(first), _hostile_run(second)
    differences = [f"{a[:120]} != {b[:120]}" for a, b in zip(one, two) if a != b]
    check(not differences,
          "two episodes refused the same hostile script differently:\n  "
          + "\n  ".join(differences[:4]))
    check(first.digest() == second.digest(),
          "two identical hostile runs ended in different world states")

    # Every step is a refusal except the two temporal reads at the end, and
    # those two must still disagree with each other — the script has to be
    # exercising the zone split, not fifteen identical error strings.
    errors_seen = sum(1 for line in one if '"isError": true' in line)
    check(errors_seen == len(HOSTILE_TRANSCRIPT) - 2,
          f"{errors_seen} of {len(HOSTILE_TRANSCRIPT)} steps were refusals; "
          f"the script is meant to be hostile input plus two live controls")
    check(one[-1] != one[-2],
          "the two control reads answered identically, so the one record they "
          "both pin is on the same side of local midnight for both users and "
          "the script proves nothing about the clock")
    check(CASE_LATENCY in one[-1],
          "London's control read did not return the Case at all, so the "
          "difference above could be sharing rather than the zone")

    # Replaying the script inside one episode must answer identically and must
    # not move the world. State only, not the ledger: the two control reads
    # legitimately append `data_read` rows every time they run, and a refusal
    # that wrote something would show up in the digest.
    before = first.digest()
    replay = _hostile_run(first)
    for (user, tool, _), original, again in zip(HOSTILE_TRANSCRIPT, one, replay):
        check(original == again,
              f"[{NAMES[user]}] {tool} answered differently on a second call:\n"
              f"  {original[:140]}\n  {again[:140]}")
    check(first.digest() == before,
          "replaying the hostile script changed the world")


def main() -> int:
    for test in (
        test_date_literal_windows_match_a_hand_computed_boundary,
        test_getUserInfo_agrees_with_what_the_date_literals_did,
        test_naive_datetime_writes_are_utc_and_land_in_each_users_day,
        test_fiscal_literals_are_not_calendar_quarters,
        test_frozen_clock_and_user_zone_make_two_runs_byte_identical,
        test_a_null_time_field_answers_every_spelling_of_not_today_alike,
        test_a_refusal_must_not_depend_on_which_rows_the_caller_can_see,
        test_n_literal_arguments_are_refused_never_raised,
        test_every_literal_in_the_table_lands_where_the_oracle_says,
        test_order_by_on_a_time_column_is_zone_free_with_soql_null_placement,
        test_an_update_moves_a_record_across_local_midnight_for_one_user_only,
        test_every_write_and_ledger_row_carries_the_frozen_instant,
        test_recycled_records_are_in_no_time_window_at_all,
        test_all_read_tools_render_the_same_instant_the_same_way,
        test_getObjectSchema_declares_the_split_the_literals_actually_use,
        test_the_n_argument_bound_is_a_cliff_not_a_crash,
        test_datetimes_at_the_edges_of_the_calendar_are_refused_not_raised,
        test_plan_time_type_checking_reaches_every_node_of_the_query,
        test_a_temporal_refusal_never_reveals_a_field_or_an_object,
        test_date_literals_through_a_relationship_resolve_in_the_callers_zone,
        test_a_related_write_with_a_bad_clock_refuses_without_touching_a_row,
        test_a_window_edge_on_a_dst_transition_uses_that_days_offset,
        test_every_tool_replays_byte_identically_at_the_frozen_instant,
        test_recently_viewed_is_a_stored_instant_not_a_local_day,
        test_the_profile_selects_tools_and_the_user_selects_the_clock,
        test_every_numeric_slot_in_a_query_shares_one_spelling_bound,
        test_a_deeply_nested_where_tree_is_refused_not_a_recursion_error,
        test_a_calendar_edge_value_is_refused_wherever_an_agent_can_type_one,
        test_a_refused_temporal_write_fires_no_automation_and_leaves_no_row,
        test_the_hostile_input_cliffs_are_the_same_for_every_caller,
        test_one_instant_spelled_many_ways_is_one_question_in_each_zone,
        test_limit_and_offset_slice_a_temporal_answer_without_changing_it,
        test_the_ceiling_argument_of_every_family_lands_where_the_oracle_says,
        test_a_number_in_a_write_body_is_bounded_before_it_reaches_the_row,
        test_records_at_the_ends_of_the_calendar_sort_render_and_window,
        test_the_end_before_start_rule_speaks_salesforce_in_every_route,
        test_the_nesting_bound_is_one_declared_cliff_for_every_shape,
        test_find_bounds_a_hostile_sosl_shape_the_way_soqlQuery_does,
        test_a_hostile_shape_in_a_write_body_leaves_no_row_and_no_index_entry,
        test_a_relationship_path_is_bounded_wherever_an_agent_can_type_one,
        test_a_refusal_does_not_hand_the_agent_its_own_string_back,
        test_no_tool_on_this_surface_ever_speaks_sqlite_or_python,
        test_permission_is_decided_before_a_validation_rule_can_speak,
        test_the_shadow_columns_are_unnameable_and_invisible_everywhere,
        test_two_episodes_refuse_a_hostile_script_byte_identically,
    ):
        before = len(failures)
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - report, do not abort the suite
            failures.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
        marker = "ok  " if len(failures) == before else "FAIL"
        print(f"  {marker} {test.__name__}")

    if failures:
        print(f"\nFAILED ({len(failures)}):")
        for line in failures:
            print("  -", line)
        return 1
    print("\nOK — 45 temporal suites: date literals resolve in the running "
          "user's zone")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
