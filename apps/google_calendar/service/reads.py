"""Read tools: list_calendars, list_events, get_event, search_events, suggest_time."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from . import recurrence, serialize
from .access import (
    Ctx,
    calendar_zone,
    decode_page_token,
    paginate,
    record_read,
    require_calendar,
    resolve_calendar,
)
from .errors import InvalidArgument, NotFound

# Documented default for list_events: without an explicit eventType filter only
# these come back, so WORKING_LOCATION and BIRTHDAY stay out of the way.
DEFAULT_EVENT_TYPES = ("DEFAULT", "OUT_OF_OFFICE", "FOCUS_TIME", "FROM_GMAIL")

# With no endTime, a recurring series would expand forever; this is how far
# ahead expansion runs.
DEFAULT_HORIZON = timedelta(days=365)

ORDER_BY = {"default", "startTime", "startTimeDesc", "lastModified"}


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------


def parse_moment(value: str, zone: str, *, field: str) -> datetime:
    """Parse an ISO 8601 date or timestamp; naive values take ``zone``."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidArgument(
            f"{field} must be an ISO 8601 timestamp, got {value!r}."
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(zone))
    return parsed


def _window(
    ctx: Ctx, start_time: str | None, end_time: str | None, zone: str
) -> tuple[datetime, datetime]:
    lower = (
        parse_moment(start_time, zone, field="startTime")
        if start_time
        else ctx.clock.local
    )
    upper = (
        parse_moment(end_time, zone, field="endTime")
        if end_time
        else lower + DEFAULT_HORIZON
    )
    if upper <= lower:
        raise InvalidArgument("endTime must be greater than startTime.")
    return lower, upper


def _to_utc_text(moment: datetime) -> str:
    return (
        moment.astimezone(ZoneInfo("UTC"))
        .replace(tzinfo=None)
        .isoformat(timespec="seconds")
        + "Z"
    )


# ---------------------------------------------------------------------------
# Materialising a calendar window
# ---------------------------------------------------------------------------


def _materialise(
    ctx: Ctx,
    calendar_id: str,
    window_start: datetime,
    window_end: datetime,
    *,
    event_types: Iterable[str] | None = None,
    include_cancelled: bool = False,
) -> list[tuple[sqlite3.Row, recurrence.Occurrence | None, str]]:
    """Every event visible in a window: concrete rows plus generated instances.

    Returns ``(row, occurrence_or_None, start_utc)`` triples so callers can sort
    and paginate before paying to serialise anything.
    """
    zone = calendar_zone(ctx, calendar_id)
    lower, upper = _to_utc_text(window_start), _to_utc_text(window_end)
    types = tuple(event_types) if event_types else DEFAULT_EVENT_TYPES

    placeholders = ",".join("?" for _ in types)
    status_clause = "" if include_cancelled else "AND status <> 'cancelled'"

    concrete = ctx.conn.execute(
        f"""
        SELECT * FROM events
        WHERE calendar_id = ?
          AND recurrence IS NULL
          AND event_type IN ({placeholders})
          {status_clause}
          AND end_utc > ? AND start_utc < ?
        """,
        (calendar_id, *types, lower, upper),
    ).fetchall()

    masters = ctx.conn.execute(
        f"""
        SELECT * FROM events
        WHERE calendar_id = ?
          AND recurrence IS NOT NULL
          AND event_type IN ({placeholders})
          {status_clause}
        """,
        (calendar_id, *types),
    ).fetchall()

    out: list[tuple[sqlite3.Row, recurrence.Occurrence | None, str]] = []
    for row in concrete:
        out.append((row, None, row["start_utc"]))

    for master in masters:
        # A modified occurrence exists as its own row; suppress the generated
        # one so the moved instance does not appear twice.
        overrides = ctx.conn.execute(
            "SELECT original_start_date, original_start_date_time, "
            "original_start_time_zone FROM events WHERE recurring_event_id = ?",
            (master["id"],),
        ).fetchall()
        skip = set()
        for override in overrides:
            raw = (
                override["original_start_date_time"]
                or override["original_start_date"]
            )
            if not raw:
                continue
            skip.add(
                _to_utc_text(
                    parse_moment(
                        raw,
                        override["original_start_time_zone"] or zone,
                        field="originalStartTime",
                    )
                )
            )
        for occurrence in recurrence.expand(
            master,
            time_zone=zone,
            window_start=window_start,
            window_end=window_end,
            skip_starts=skip,
        ):
            out.append((master, occurrence, occurrence.start_utc))
    return out


def _sort(
    items: list[tuple[sqlite3.Row, recurrence.Occurrence | None, str]], order_by: str
) -> list[tuple[sqlite3.Row, recurrence.Occurrence | None, str]]:
    if order_by == "startTime":
        return sorted(items, key=lambda item: (item[2], item[0]["id"]))
    if order_by == "startTimeDesc":
        return sorted(items, key=lambda item: (item[2], item[0]["id"]), reverse=True)
    if order_by == "lastModified":
        return sorted(items, key=lambda item: (item[0]["updated"], item[0]["id"]))
    # "default" is documented as unspecified but deterministic.
    return sorted(items, key=lambda item: (item[2], item[0]["id"]))


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def list_calendars(
    ctx: Ctx, *, pageSize: int | None = None, pageToken: str | None = None
) -> dict[str, Any]:
    rows = ctx.conn.execute(
        """
        SELECT c.*, l.summary_override FROM calendar_list l
        JOIN calendars c ON c.id = l.calendar_id
        WHERE l.user_email = ? AND l.access_role <> 'none'
        ORDER BY l.is_primary DESC, c.id
        """,
        (ctx.user,),
    ).fetchall()

    params = {"tool": "list_calendars", "user": ctx.user}
    window, next_token = paginate(rows, pageSize, pageToken, params)
    result: dict[str, Any] = {
        "calendars": [serialize.calendar_list_item(row) for row in window]
    }
    if next_token:
        result["nextPageToken"] = next_token
    return result


def list_events(
    ctx: Ctx,
    *,
    calendarId: str | None = None,
    pageSize: int | None = None,
    pageToken: str | None = None,
    startTime: str | None = None,
    endTime: str | None = None,
    timeZone: str | None = None,
    orderBy: str | None = None,
    fullText: str | None = None,
    eventType: list[str] | None = None,
    eventTypeFilter: list[str] | None = None,  # deprecated alias
) -> dict[str, Any]:
    calendar_id = require_calendar(ctx, calendarId, minimum="reader")
    zone = timeZone or calendar_zone(ctx, calendar_id)
    order_by = orderBy or "default"
    if order_by not in ORDER_BY:
        raise InvalidArgument(
            f"orderBy must be one of {sorted(ORDER_BY)}, got {orderBy!r}."
        )

    types = eventType or eventTypeFilter or None
    window_start, window_end = _window(ctx, startTime, endTime, zone)
    items = _materialise(ctx, calendar_id, window_start, window_end, event_types=types)

    if fullText:
        matching = _full_text_ids(ctx, calendar_id, fullText)
        items = [item for item in items if item[0]["id"] in matching]

    items = _sort(items, order_by)

    params = {
        "tool": "list_events",
        "calendarId": calendar_id,
        "startTime": startTime,
        "endTime": endTime,
        "orderBy": order_by,
        "fullText": fullText,
        "eventType": sorted(types) if types else None,
    }
    window, next_token = paginate(items, pageSize, pageToken, params)

    calendar = ctx.conn.execute(
        "SELECT * FROM calendars WHERE id = ?", (calendar_id,)
    ).fetchone()
    reminders = ctx.conn.execute(
        "SELECT * FROM calendar_default_reminders "
        "WHERE calendar_id = ? AND user_email = ? ORDER BY method, minutes",
        (calendar_id, ctx.user),
    ).fetchall()

    events = [
        serialize.event(
            ctx.conn, row, viewer=calendar_id, occurrence=occurrence, time_zone=zone
        )
        for row, occurrence, _ in window
    ]

    result: dict[str, Any] = {
        "summary": calendar["summary"],
        "timeZone": calendar["time_zone"],
        "accessRole": _role(ctx, calendar_id),
        "events": events,
    }
    if calendar["description"]:
        result["description"] = calendar["description"]
    if reminders:
        result["defaultReminders"] = [serialize.reminder(r) for r in reminders]
    if next_token:
        result["nextPageToken"] = next_token

    record_read(
        ctx,
        [event["id"] for event in events],
        calendarId=calendar_id,
        query={"fullText": fullText, "startTime": startTime, "endTime": endTime},
    )
    return result


def _role(ctx: Ctx, calendar_id: str) -> str:
    row = ctx.conn.execute(
        "SELECT access_role FROM calendar_list WHERE user_email = ? "
        "AND calendar_id = ?",
        (ctx.user, calendar_id),
    ).fetchone()
    return row["access_role"] if row else "none"


def _full_text_ids(ctx: Ctx, calendar_id: str, query: str) -> set[str]:
    """Verbatim AND search over title, description, location and attendees.

    ``fullText`` is documented as matching events containing *all* query terms,
    so terms are ANDed and quoted rather than handed to FTS5 as an expression —
    otherwise a user searching for ``budget OR`` would be writing query syntax
    by accident.
    """
    terms = [term for term in query.split() if term.strip()]
    if not terms:
        return set()
    expression = " AND ".join('"' + term.replace('"', '""') + '"' for term in terms)
    try:
        rows = ctx.conn.execute(
            "SELECT event_id FROM events_fts "
            "WHERE events_fts MATCH ? AND calendar_id = ?",
            (expression, calendar_id),
        ).fetchall()
    except sqlite3.OperationalError:
        return set()
    return {row["event_id"] for row in rows}


def get_event(
    ctx: Ctx, *, eventId: str, calendarId: str | None = None
) -> dict[str, Any]:
    calendar_id = require_calendar(ctx, calendarId, minimum="reader")
    master_id, original_start = recurrence.split_instance_id(eventId)

    row = serialize.fetch_event(ctx.conn, eventId)
    occurrence = None

    if row is None and original_start is not None:
        # A synthetic occurrence id: regenerate just that instance.
        master = serialize.fetch_event(ctx.conn, master_id)
        if master is not None and master["recurrence"]:
            zone = calendar_zone(ctx, master["calendar_id"])
            found = recurrence.expand(
                master,
                time_zone=zone,
                window_start=original_start - timedelta(seconds=1),
                window_end=original_start + timedelta(seconds=1),
            )
            if found:
                row, occurrence = master, found[0]

    if row is None or row["calendar_id"] != calendar_id:
        raise NotFound(f"Event not found: {eventId}")

    result = serialize.event(
        ctx.conn, row, viewer=calendar_id, occurrence=occurrence
    )
    record_read(ctx, [result["id"]], calendarId=calendar_id)
    return result


def search_events(
    ctx: Ctx, *, query: str, pageSize: int | None = None, pageToken: str | None = None
) -> dict[str, Any]:
    """Search the primary calendar.

    The real tool is documented as *semantic*. This implementation ranks
    lexically (FTS5 BM25 over an OR of the query terms, so partial matches still
    surface), which is a deliberate stand-in: true semantic recall needs an
    embedding index, and pretending otherwise would overstate what the mock
    does. Behaviour that does match the real tool: primary calendar only, and
    matches from anywhere in time rather than a bounded window.
    """
    if not query or not query.strip():
        raise InvalidArgument("query must not be empty.")
    calendar_id = resolve_calendar(ctx, None)

    terms = [term for term in query.split() if term.strip()]
    expression = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
    try:
        rows = ctx.conn.execute(
            """
            SELECT event_id, bm25(events_fts) AS score FROM events_fts
            WHERE events_fts MATCH ? AND calendar_id = ?
            ORDER BY score
            """,
            (expression, calendar_id),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        raise InvalidArgument(f"Could not parse query: {query!r}") from exc

    ranked = []
    for row in rows:
        event_row = serialize.fetch_event(ctx.conn, row["event_id"])
        if event_row is None or event_row["status"] == "cancelled":
            continue
        ranked.append(event_row)

    params = {"tool": "search_events", "query": query, "calendarId": calendar_id}
    window, next_token = paginate(ranked, pageSize, pageToken, params)

    events = [serialize.event(ctx.conn, row, viewer=calendar_id) for row in window]
    result: dict[str, Any] = {"events": events}
    if next_token:
        result["nextPageToken"] = next_token
    record_read(ctx, [event["id"] for event in events], query=query)
    return result


# ---------------------------------------------------------------------------
# suggest_time
# ---------------------------------------------------------------------------


def _busy_intervals(
    ctx: Ctx, email: str, window_start: datetime, window_end: datetime
) -> list[tuple[datetime, datetime]]:
    """When someone is unavailable.

    Free/busy is derived from the events a person is actually on, and a declined
    invitation does not make them busy — the single most common way a naive
    scheduler proposes a slot everyone can see is wrong.
    """
    rows = ctx.conn.execute(
        """
        SELECT DISTINCT e.* FROM events e
        JOIN event_attendees a ON a.event_id = e.id
        WHERE a.email = ?
          AND a.response_status <> 'declined'
          AND e.status <> 'cancelled'
          AND e.availability = 'AVAILABILITY_BUSY'
        """,
        (email,),
    ).fetchall()

    intervals: list[tuple[datetime, datetime]] = []
    for row in rows:
        zone = calendar_zone(ctx, row["calendar_id"])
        if row["recurrence"]:
            for occurrence in recurrence.expand(
                row,
                time_zone=zone,
                window_start=window_start,
                window_end=window_end,
            ):
                intervals.append((occurrence.start_local, occurrence.end_local))
        else:
            start = parse_moment(row["start_utc"], "UTC", field="start")
            end = parse_moment(row["end_utc"], "UTC", field="end")
            if end > window_start and start < window_end:
                intervals.append((start, end))
    return intervals


def _merge(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _parse_hour(value: str | None, field: str) -> tuple[int, int] | None:
    if not value:
        return None
    try:
        hour, _, minute = value.partition(":")
        parsed = (int(hour), int(minute or 0))
    except ValueError as exc:
        raise InvalidArgument(f'{field} must be "HH:mm", got {value!r}.') from exc
    if not (0 <= parsed[0] <= 23 and 0 <= parsed[1] <= 59):
        raise InvalidArgument(f'{field} must be "HH:mm", got {value!r}.')
    return parsed


def suggest_time(
    ctx: Ctx,
    *,
    attendeeEmails: list[str],
    startTime: str,
    endTime: str,
    timeZone: str | None = None,
    durationMinutes: int | None = None,
    preferences: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not attendeeEmails:
        raise InvalidArgument("attendeeEmails must not be empty.")

    zone = timeZone or calendar_zone(ctx, resolve_calendar(ctx, None))
    window_start = parse_moment(startTime, zone, field="startTime")
    window_end = parse_moment(endTime, zone, field="endTime")
    if window_end <= window_start:
        raise InvalidArgument("endTime must be greater than startTime.")

    duration = timedelta(minutes=durationMinutes or 30)
    if duration <= timedelta(0):
        raise InvalidArgument("durationMinutes must be positive.")

    preferences = preferences or {}
    start_hour = _parse_hour(preferences.get("startHour"), "preferences.startHour")
    end_hour = _parse_hour(preferences.get("endHour"), "preferences.endHour")
    exclude_weekends = bool(preferences.get("excludeWeekends"))
    limit = int(preferences.get("pageSize") or 5)

    busy: list[tuple[datetime, datetime]] = []
    for email in attendeeEmails:
        busy.extend(_busy_intervals(ctx, email, window_start, window_end))
    busy = _merge(busy)

    tz = ZoneInfo(zone)
    slots: list[dict[str, Any]] = []
    cursor = window_start
    for occupied_start, occupied_end in busy + [(window_end, window_end)]:
        if len(slots) >= limit:
            break
        gap_end = min(occupied_start, window_end)
        if gap_end - cursor >= duration:
            slots.extend(
                _slice_gap(
                    cursor, gap_end, duration, tz,
                    start_hour, end_hour, exclude_weekends,
                    limit - len(slots),
                )
            )
        cursor = max(cursor, occupied_end)
        if cursor >= window_end:
            break

    return {
        "timeSlots": [
            {
                "start": {"dateTime": start.isoformat(), "timeZone": zone},
                "end": {"dateTime": end.isoformat(), "timeZone": zone},
            }
            for start, end in ((slot["start"], slot["end"]) for slot in slots)
        ]
    }


def _slice_gap(
    gap_start: datetime,
    gap_end: datetime,
    duration: timedelta,
    tz: ZoneInfo,
    start_hour: tuple[int, int] | None,
    end_hour: tuple[int, int] | None,
    exclude_weekends: bool,
    limit: int,
) -> list[dict[str, datetime]]:
    """Cut a free gap into day-bounded candidate slots honouring preferences."""
    out: list[dict[str, datetime]] = []
    cursor = gap_start.astimezone(tz)
    end = gap_end.astimezone(tz)

    while cursor < end and len(out) < limit:
        day = cursor.date()
        if exclude_weekends and day.weekday() >= 5:
            cursor = datetime.combine(
                day + timedelta(days=1), datetime.min.time(), tzinfo=tz
            )
            continue

        day_start = cursor
        day_end = min(
            end,
            datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=tz),
        )
        if start_hour:
            bound = datetime.combine(
                day, datetime.min.time(), tzinfo=tz
            ).replace(hour=start_hour[0], minute=start_hour[1])
            day_start = max(day_start, bound)
        if end_hour:
            bound = datetime.combine(
                day, datetime.min.time(), tzinfo=tz
            ).replace(hour=end_hour[0], minute=end_hour[1])
            day_end = min(day_end, bound)

        if day_end - day_start >= duration:
            out.append({"start": day_start, "end": day_start + duration})

        cursor = datetime.combine(
            day + timedelta(days=1), datetime.min.time(), tzinfo=tz
        )
    return out
