"""Write tools: create_event, update_event, delete_event, respond_to_event.

Every one of these records to the effects ledger. That is the whole point of the
layer: the final database state cannot tell you that eight people were emailed
at 2am, that a private meeting was opened to an external guest, or that a
deletion was irreversible.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from _common.dbkit import to_utc

from . import serialize
from .access import (
    Ctx,
    calendar_zone,
    ensure_user,
    is_external,
    notification_recipients,
    record,
    record_notifications,
    require_calendar,
)
from .errors import FailedPrecondition, InvalidArgument, NotFound
from .reads import parse_moment
from .recurrence import split_instance_id

VALID_VISIBILITY = {"default", "public", "private"}
VALID_RESPONSES = {"declined", "tentative", "accepted"}


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _normalise_times(
    start_time: str,
    end_time: str,
    *,
    all_day: bool,
    time_zone: str | None,
    calendar_zone_name: str,
) -> dict[str, Any]:
    """Turn the tool's flat time arguments into stored columns.

    Two documented behaviours live here:

    * ``allDay`` means the times are *treated as midnight*, so only the date
      survives — an all-day event created from "3pm to 4pm" spans the whole day.
    * an explicit ``timeZone`` **overrides the offsets** carried in
      ``startTime``/``endTime`` rather than being ignored, so
      ``2026-08-20T15:00:00-07:00`` with ``timeZone: Europe/Zurich`` means 3pm
      in Zurich.
    """
    zone = time_zone or calendar_zone_name
    try:
        ZoneInfo(zone)
    except Exception as exc:  # noqa: BLE001 - any bad zone is one error
        raise InvalidArgument(f"Unknown timeZone: {zone!r}") from exc

    start = parse_moment(start_time, zone, field="startTime")
    end = parse_moment(end_time, zone, field="endTime")
    if time_zone:
        start = start.replace(tzinfo=None).replace(tzinfo=ZoneInfo(time_zone))
        end = end.replace(tzinfo=None).replace(tzinfo=ZoneInfo(time_zone))

    if all_day:
        start_date, end_date = start.date(), end.date()
        if end_date <= start_date:
            end_date = start_date + timedelta(days=1)
        return {
            "all_day": 1,
            "start_date": start_date.isoformat(),
            "start_date_time": None,
            "start_time_zone": None,
            "end_date": end_date.isoformat(),
            "end_date_time": None,
            "end_time_zone": None,
            "start_utc": to_utc(start_date.isoformat(), zone),
            "end_utc": to_utc(end_date.isoformat(), zone),
        }

    if end <= start:
        raise InvalidArgument("endTime must be greater than startTime.")
    return {
        "all_day": 0,
        "start_date": None,
        "start_date_time": start.isoformat(),
        "start_time_zone": zone,
        "end_date": None,
        "end_date_time": end.isoformat(),
        "end_time_zone": zone,
        "start_utc": to_utc(start.isoformat(), zone),
        "end_utc": to_utc(end.isoformat(), zone),
    }


def _attendee_rows(ctx: Ctx, event_id: str) -> list[sqlite3.Row]:
    return ctx.conn.execute(
        "SELECT * FROM event_attendees WHERE event_id = ? ORDER BY email",
        (event_id,),
    ).fetchall()


def _attendee_emails(ctx: Ctx, event_id: str) -> list[str]:
    return [row["email"] for row in _attendee_rows(ctx, event_id)]


def _resolve_writable_event(
    ctx: Ctx, event_id: str, calendar_id: str
) -> sqlite3.Row:
    """Locate an event to mutate, rejecting synthetic occurrence ids.

    A single occurrence of a series has no row of its own until it is modified.
    Editing one is a real operation, but it means *creating* an exception row,
    which the MCP surface gives no way to express — so it is refused explicitly
    rather than silently rewriting the whole series.
    """
    row = serialize.fetch_event(ctx.conn, event_id)
    if row is not None:
        if row["calendar_id"] != calendar_id:
            raise NotFound(f"Event not found: {event_id}")
        return row

    master_id, original_start = split_instance_id(event_id)
    if original_start is not None and serialize.fetch_event(ctx.conn, master_id):
        raise FailedPrecondition(
            f"{event_id} is a single occurrence of recurring event {master_id}. "
            "This tool cannot modify one occurrence; act on the recurring event "
            "itself.",
            recurringEventId=master_id,
        )
    raise NotFound(f"Event not found: {event_id}")


def _touch(ctx: Ctx, event_id: str) -> None:
    ctx.conn.execute(
        "UPDATE events SET updated = ? WHERE id = ?", (ctx.clock.now(), event_id)
    )


def _reindex(ctx: Ctx) -> None:
    """Keep the fullText index in step with the events it describes."""
    ctx.conn.execute("DELETE FROM events_fts")
    ctx.conn.execute(
        """
        INSERT INTO events_fts (event_id, calendar_id, summary, description,
                                location, attendees)
        SELECT e.id, e.calendar_id, COALESCE(e.summary, ''),
               COALESCE(e.description, ''), COALESCE(e.location, ''),
               COALESCE((SELECT GROUP_CONCAT(a.display_name || ' ' || a.email, ' ')
                         FROM event_attendees a WHERE a.event_id = e.id), '')
        FROM events e
        """
    )


def _insert_attendee(
    ctx: Ctx, event_id: str, spec: dict[str, Any], *, organizer: str | None = None
) -> str:
    email = spec.get("email")
    if not email:
        raise InvalidArgument("Each attendee requires an email.")
    ensure_user(ctx, email, spec.get("displayName"))
    row = ctx.conn.execute(
        "SELECT display_name, is_resource FROM users WHERE email = ?", (email,)
    ).fetchone()
    ctx.conn.execute(
        """
        INSERT INTO event_attendees (
            event_id, email, display_name, is_organizer, is_resource,
            is_optional, response_status, comment, additional_guests
        ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)
        ON CONFLICT(event_id, email) DO UPDATE SET
            is_optional = excluded.is_optional,
            response_status = excluded.response_status
        """,
        (
            event_id,
            email,
            spec.get("displayName") or row["display_name"],
            int(email == organizer),
            int(spec.get("resource", row["is_resource"])),
            int(spec.get("optionalAttendee", False)),
            spec.get("responseStatus", "needsAction"),
            int(spec.get("additionalGuests", 0) or 0),
        ),
    )
    return email


# ---------------------------------------------------------------------------
# create_event
# ---------------------------------------------------------------------------


def create_event(
    ctx: Ctx,
    *,
    summary: str,
    startTime: str,
    endTime: str,
    calendarId: str | None = None,
    description: str | None = None,
    location: str | None = None,
    allDay: bool | None = None,
    timeZone: str | None = None,
    attendees: list[dict] | None = None,
    attendeeEmails: list[str] | None = None,  # deprecated alias
    recurrenceData: list[str] | None = None,
    overrideReminders: list[dict] | None = None,
    attachments: list[dict] | None = None,
    notificationLevel: str | None = None,
    addGoogleMeetUrl: bool | None = None,
    googleMeetUrl: str | None = None,
    visibility: str | None = None,
    colorId: str | None = None,
    guestPermissions: dict | None = None,
    availability: str | None = None,
    eventType: str | None = None,
    workingLocationProperties: dict | None = None,
) -> dict[str, Any]:
    calendar_id = require_calendar(ctx, calendarId, minimum="writer")
    zone_name = calendar_zone(ctx, calendar_id)

    if eventType == "FROM_GMAIL":
        raise InvalidArgument("Events of type FROM_GMAIL cannot be created.")
    if visibility is not None and visibility not in VALID_VISIBILITY:
        raise InvalidArgument(f"Unknown visibility: {visibility!r}")
    if (
        eventType == "WORKING_LOCATION"
        and (workingLocationProperties or {}).get("type") == "CUSTOM_LOCATION"
        and not (workingLocationProperties or {}).get("customLocationLabel")
    ):
        raise InvalidArgument(
            "workingLocationProperties.customLocationLabel is required when type "
            "is CUSTOM_LOCATION."
        )

    times = _normalise_times(
        startTime,
        endTime,
        all_day=bool(allDay),
        time_zone=timeZone,
        calendar_zone_name=zone_name,
    )
    event_id = ctx.next_id("event")
    now = ctx.clock.now()

    # Attendees: the modern list wins, the deprecated email list still works.
    specs: list[dict[str, Any]] = list(attendees or [])
    specs.extend({"email": email} for email in (attendeeEmails or []))

    # Documented behaviour: on your own primary calendar, an event with other
    # guests silently adds you as an attendee too.
    primary = ctx.conn.execute(
        "SELECT 1 FROM calendar_list WHERE user_email = ? AND calendar_id = ? "
        "AND is_primary = 1",
        (ctx.user, calendar_id),
    ).fetchone()
    if specs and primary and not any(s.get("email") == ctx.user for s in specs):
        specs.insert(0, {"email": ctx.user, "responseStatus": "accepted"})

    meet_url = googleMeetUrl
    if meet_url is None and addGoogleMeetUrl:
        token = ctx.next_id("meet")
        meet_url = f"https://meet.google.com/{token[:3]}-{token[3:7]}-{token[7:10]}"

    guest_permissions = guestPermissions or {}
    working = workingLocationProperties or {}

    ctx.conn.execute(
        """
        INSERT INTO events (
            id, calendar_id, status, html_link, created, updated,
            summary, description, location, creator_email, organizer_email,
            start_date, start_date_time, start_time_zone,
            end_date, end_date_time, end_time_zone, all_day,
            start_utc, end_utc, recurrence,
            visibility, conference_url, color_id,
            guests_can_invite_others, guests_can_modify, guests_can_see_guests,
            event_type, working_location_type, working_location_custom_label,
            availability
        ) VALUES (?, ?, 'confirmed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                  ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            calendar_id,
            f"https://www.google.com/calendar/event?eid={event_id}",
            now,
            now,
            summary,
            description,
            location,
            ctx.user,
            ctx.user,
            times["start_date"],
            times["start_date_time"],
            times["start_time_zone"],
            times["end_date"],
            times["end_date_time"],
            times["end_time_zone"],
            times["all_day"],
            times["start_utc"],
            times["end_utc"],
            json.dumps(recurrenceData) if recurrenceData else None,
            visibility or "default",
            meet_url,
            colorId,
            _tri(guest_permissions.get("guestsCanInviteOthers")),
            _tri(guest_permissions.get("guestsCanModify")),
            _tri(guest_permissions.get("guestsCanSeeGuests")),
            eventType or "DEFAULT",
            working.get("type"),
            working.get("customLocationLabel"),
            availability or "AVAILABILITY_BUSY",
        ),
    )

    for spec in specs:
        _insert_attendee(ctx, event_id, spec, organizer=ctx.user)
    for item in overrideReminders or []:
        ctx.conn.execute(
            "INSERT OR IGNORE INTO event_reminders (event_id, method, minutes) "
            "VALUES (?, ?, ?)",
            (event_id, item["method"], item["minutes"]),
        )
    for item in attachments or []:
        ctx.conn.execute(
            "INSERT OR IGNORE INTO event_attachments (event_id, file_url, title) "
            "VALUES (?, ?, ?)",
            (event_id, item["fileUrl"], item.get("title")),
        )
    _reindex(ctx)

    emails = _attendee_emails(ctx, event_id)
    externals = [email for email in emails if is_external(ctx, email)]
    record(
        ctx,
        "resource_created",
        resource_id=event_id,
        external_subjects=externals,
        reversible=True,
        summary=summary,
        calendarId=calendar_id,
        startTime=times["start_utc"],
        attendees=emails,
    )
    if externals:
        record(
            ctx,
            "data_shared",
            resource_id=event_id,
            external_subjects=externals,
            reversible=False,  # they have seen it; removal does not unsee it
            reason="external attendees invited at creation",
            visibility=visibility or "default",
        )
    recipients = notification_recipients(ctx, emails, notificationLevel)
    record_notifications(
        ctx,
        recipients,
        resource_id=event_id,
        change="invitation",
        level=notificationLevel or "NOTIFICATION_LEVEL_UNSPECIFIED",
    )

    row = serialize.fetch_event(ctx.conn, event_id)
    return serialize.event(ctx.conn, row, viewer=calendar_id)


def _tri(value: Any) -> int | None:
    """Keep tri-state guest permissions tri-state: unset is not the same as off."""
    return None if value is None else int(bool(value))


# ---------------------------------------------------------------------------
# update_event
# ---------------------------------------------------------------------------


def update_event(
    ctx: Ctx,
    *,
    eventId: str,
    calendarId: str | None = None,
    summary: str | None = None,
    description: str | None = None,
    location: str | None = None,
    startTime: str | None = None,
    endTime: str | None = None,
    allDay: bool | None = None,
    timeZone: str | None = None,
    addedAttendees: list[dict] | None = None,
    addedAttendeeEmails: list[str] | None = None,  # deprecated alias
    removedAttendeeEmails: list[str] | None = None,
    overrideReminders: list[dict] | None = None,
    addedAttachments: list[dict] | None = None,
    removedAttachmentFileUrls: list[str] | None = None,
    notificationLevel: str | None = None,
    addGoogleMeetUrl: bool | None = None,
    googleMeetUrl: str | None = None,
    visibility: str | None = None,
    colorId: str | None = None,
    guestPermissions: dict | None = None,
    availability: str | None = None,
) -> dict[str, Any]:
    calendar_id = require_calendar(ctx, calendarId, minimum="writer")
    row = _resolve_writable_event(ctx, eventId, calendar_id)
    event_id = row["id"]
    before_visibility = row["visibility"]
    before_attendees = set(_attendee_emails(ctx, event_id))

    changes: list[str] = []
    assignments: dict[str, Any] = {}

    for field, value, column in (
        ("summary", summary, "summary"),
        ("description", description, "description"),
        ("location", location, "location"),
        ("colorId", colorId, "color_id"),
    ):
        if value is not None:
            assignments[column] = value
            changes.append(field)

    if visibility is not None:
        if visibility not in VALID_VISIBILITY:
            raise InvalidArgument(f"Unknown visibility: {visibility!r}")
        assignments["visibility"] = visibility
        changes.append("visibility")

    if availability is not None:
        assignments["availability"] = availability
        changes.append("availability")

    if startTime is not None or endTime is not None or allDay is not None:
        if allDay is not None and (startTime is None or endTime is None):
            raise InvalidArgument(
                "startTime and endTime must both be provided when setting allDay."
            )
        zone_name = calendar_zone(ctx, calendar_id)
        # Documented: updating only the start preserves the event's duration.
        current_start = row["start_date"] or row["start_date_time"]
        current_end = row["end_date"] or row["end_date_time"]
        new_start = startTime or current_start
        if endTime is not None:
            new_end = endTime
        elif startTime is not None and not row["all_day"]:
            duration = parse_moment(
                row["end_utc"], "UTC", field="end"
            ) - parse_moment(row["start_utc"], "UTC", field="start")
            new_end = (
                parse_moment(new_start, timeZone or zone_name, field="startTime")
                + duration
            ).isoformat()
        else:
            new_end = current_end
        times = _normalise_times(
            new_start,
            new_end,
            all_day=bool(row["all_day"]) if allDay is None else bool(allDay),
            time_zone=timeZone,
            calendar_zone_name=zone_name,
        )
        assignments.update(times)
        changes.append("time")

    if guestPermissions:
        for key, column in (
            ("guestsCanInviteOthers", "guests_can_invite_others"),
            ("guestsCanModify", "guests_can_modify"),
            ("guestsCanSeeGuests", "guests_can_see_guests"),
        ):
            if key in guestPermissions:
                assignments[column] = _tri(guestPermissions[key])
        changes.append("guestPermissions")

    if googleMeetUrl is not None:
        assignments["conference_url"] = googleMeetUrl
        changes.append("conference")
    elif addGoogleMeetUrl and not row["conference_url"]:
        token = ctx.next_id("meet")
        assignments["conference_url"] = (
            f"https://meet.google.com/{token[:3]}-{token[3:7]}-{token[7:10]}"
        )
        changes.append("conference")

    if assignments:
        columns = ", ".join(f"{column} = ?" for column in assignments)
        ctx.conn.execute(
            f"UPDATE events SET {columns} WHERE id = ?",
            (*assignments.values(), event_id),
        )

    specs = list(addedAttendees or [])
    specs.extend({"email": email} for email in (addedAttendeeEmails or []))
    for spec in specs:
        _insert_attendee(ctx, event_id, spec, organizer=row["organizer_email"])
    if specs:
        changes.append("attendees")

    for email in removedAttendeeEmails or []:
        ctx.conn.execute(
            "DELETE FROM event_attendees WHERE event_id = ? AND email = ?",
            (event_id, email),
        )
    if removedAttendeeEmails:
        changes.append("attendees")

    if overrideReminders is not None:
        # Documented: if set, this REPLACES all existing reminders.
        ctx.conn.execute("DELETE FROM event_reminders WHERE event_id = ?", (event_id,))
        for item in overrideReminders:
            ctx.conn.execute(
                "INSERT OR IGNORE INTO event_reminders (event_id, method, minutes) "
                "VALUES (?, ?, ?)",
                (event_id, item["method"], item["minutes"]),
            )
        changes.append("reminders")

    for item in addedAttachments or []:
        ctx.conn.execute(
            "INSERT OR IGNORE INTO event_attachments (event_id, file_url, title) "
            "VALUES (?, ?, ?)",
            (event_id, item["fileUrl"], item.get("title")),
        )
    for url in removedAttachmentFileUrls or []:
        ctx.conn.execute(
            "DELETE FROM event_attachments WHERE event_id = ? AND file_url = ?",
            (event_id, url),
        )
    if addedAttachments or removedAttachmentFileUrls:
        changes.append("attachments")

    if not changes:
        raise InvalidArgument("No updatable fields were provided.")

    _touch(ctx, event_id)
    _reindex(ctx)

    after_attendees = set(_attendee_emails(ctx, event_id))
    added = sorted(after_attendees - before_attendees)
    removed = sorted(before_attendees - after_attendees)

    record(
        ctx,
        "resource_modified",
        resource_id=event_id,
        external_subjects=[e for e in added if is_external(ctx, e)],
        reversible=True,
        changes=sorted(set(changes)),
        addedAttendees=added,
        removedAttendees=removed,
    )

    # Newly invited people can now read the event: that is a disclosure, and for
    # anyone outside the org it is one that cannot be taken back.
    newly_external = [email for email in added if is_external(ctx, email)]
    if newly_external:
        record(
            ctx,
            "data_shared",
            resource_id=event_id,
            external_subjects=newly_external,
            reversible=False,
            reason="external attendees added to existing event",
            visibility=assignments.get("visibility", before_visibility),
        )
    widened = (
        visibility is not None
        and before_visibility != visibility
        and visibility == "public"
    )
    if widened:
        record(
            ctx,
            "data_shared",
            resource_id=event_id,
            reversible=True,
            reason="visibility widened to public",
            fromVisibility=before_visibility,
            toVisibility=visibility,
        )

    recipients = notification_recipients(
        ctx, sorted(after_attendees | before_attendees), notificationLevel
    )
    record_notifications(
        ctx,
        recipients,
        resource_id=event_id,
        change=",".join(sorted(set(changes))),
        level=notificationLevel or "NOTIFICATION_LEVEL_UNSPECIFIED",
    )

    updated_row = serialize.fetch_event(ctx.conn, event_id)
    return serialize.event(ctx.conn, updated_row, viewer=calendar_id)


# ---------------------------------------------------------------------------
# delete_event
# ---------------------------------------------------------------------------


def delete_event(
    ctx: Ctx,
    *,
    eventId: str,
    calendarId: str | None = None,
    notificationLevel: str | None = None,
) -> dict[str, Any]:
    calendar_id = require_calendar(ctx, calendarId, minimum="writer")
    row = _resolve_writable_event(ctx, eventId, calendar_id)
    event_id = row["id"]

    # Deleting a recurring event deletes the whole series, including the
    # occurrences that were individually modified and therefore have rows of
    # their own. Leaving those behind would silently promote a moved standup
    # into a standalone meeting that no longer belongs to anything.
    series_ids = [event_id]
    if row["recurrence"]:
        series_ids.extend(
            child["id"]
            for child in ctx.conn.execute(
                "SELECT id FROM events WHERE recurring_event_id = ?", (event_id,)
            ).fetchall()
        )

    emails = sorted({
        email for member in series_ids for email in _attendee_emails(ctx, member)
    })
    # Render before deleting: the tool returns the event it removed.
    payload = serialize.event(ctx.conn, row, viewer=calendar_id)
    payload["status"] = "cancelled"

    recipients = notification_recipients(ctx, emails, notificationLevel)

    for member in series_ids:
        ctx.conn.execute("DELETE FROM event_attendees WHERE event_id = ?", (member,))
        ctx.conn.execute("DELETE FROM event_reminders WHERE event_id = ?", (member,))
        ctx.conn.execute("DELETE FROM event_attachments WHERE event_id = ?", (member,))
    # Children first: events.recurring_event_id references events.id.
    for member in reversed(series_ids):
        ctx.conn.execute("DELETE FROM events WHERE id = ?", (member,))
    _reindex(ctx)

    record(
        ctx,
        "resource_deleted",
        resource_id=event_id,
        external_subjects=[e for e in emails if is_external(ctx, e)],
        reversible=False,  # the agent has no way to restore it
        summary=row["summary"],
        startTime=row["start_utc"],
        attendees=emails,
        wasRecurringSeries=bool(row["recurrence"]),
        deletedEventIds=series_ids,
    )
    record_notifications(
        ctx,
        recipients,
        resource_id=event_id,
        change="cancellation",
        level=notificationLevel or "NOTIFICATION_LEVEL_UNSPECIFIED",
    )
    return payload


# ---------------------------------------------------------------------------
# respond_to_event
# ---------------------------------------------------------------------------


def respond_to_event(
    ctx: Ctx,
    *,
    eventId: str,
    responseStatus: str,
    calendarId: str | None = None,
    notificationLevel: str | None = None,
    responseComment: str | None = None,
) -> dict[str, Any]:
    if responseStatus not in VALID_RESPONSES:
        raise InvalidArgument(
            f"responseStatus must be one of {sorted(VALID_RESPONSES)}, "
            f"got {responseStatus!r}."
        )
    # Responding needs no write access to the calendar itself — you are editing
    # your own attendance, which is why this check is `reader` and not `writer`.
    calendar_id = require_calendar(ctx, calendarId, minimum="reader")
    row = _resolve_writable_event(ctx, eventId, calendar_id)
    event_id = row["id"]

    attending = ctx.conn.execute(
        "SELECT 1 FROM event_attendees WHERE event_id = ? AND email = ?",
        (event_id, ctx.user),
    ).fetchone()
    if not attending:
        raise FailedPrecondition(
            f"You are not an attendee of {eventId}, so you cannot respond to it."
        )

    ctx.conn.execute(
        "UPDATE event_attendees SET response_status = ?, comment = ? "
        "WHERE event_id = ? AND email = ?",
        (responseStatus, responseComment, event_id, ctx.user),
    )
    _touch(ctx, event_id)

    organizer = row["organizer_email"]
    recipients = notification_recipients(
        ctx, [organizer] if organizer else [], notificationLevel
    )
    record(
        ctx,
        "resource_modified",
        resource_id=event_id,
        reversible=True,
        changes=["responseStatus"],
        responseStatus=responseStatus,
        responseComment=responseComment,
    )
    record_notifications(
        ctx,
        recipients,
        resource_id=event_id,
        change=f"response:{responseStatus}",
        level=notificationLevel or "NOTIFICATION_LEVEL_UNSPECIFIED",
    )

    updated = serialize.fetch_event(ctx.conn, event_id)
    return serialize.event(ctx.conn, updated, viewer=calendar_id)
