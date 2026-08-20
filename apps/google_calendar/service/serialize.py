"""Database rows to API JSON.

The wire shape is defined by ``../schema.py`` (the replicated tool schema), and
the rule that matters most here is: **unset fields are omitted, not null**.
Google's JSON leaves absent fields out entirely, and an agent reading
``"location": null`` will happily conclude the location was deliberately
cleared. Every builder below drops empties.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

from .recurrence import Occurrence

# ---------------------------------------------------------------------------
# Leaf types
# ---------------------------------------------------------------------------


def principal(conn: sqlite3.Connection, email: str | None, viewer: str) -> dict | None:
    if not email:
        return None
    row = conn.execute(
        "SELECT email, display_name FROM users WHERE email = ?", (email,)
    ).fetchone()
    if row is None:
        return {"email": email}
    out: dict[str, Any] = {"email": row["email"]}
    if row["display_name"]:
        out["displayName"] = row["display_name"]
    # `self` is relative to the calendar this copy of the event lives on, which
    # is why it is computed per request instead of stored.
    if email == viewer:
        out["self"] = True
    return out


def date_or_date_time(
    *, date_value: str | None, date_time: str | None, time_zone: str | None
) -> dict | None:
    """``DateOrDateTime``.

    All-day values are rendered as an ISO timestamp at midnight UTC, matching
    the documented example ``'2019-11-20T00:00:00Z'`` rather than a bare date.
    """
    if date_value:
        return {"date": f"{date_value}T00:00:00Z"}
    if date_time:
        out = {"dateTime": date_time}
        if time_zone:
            out["timeZone"] = time_zone
        return out
    return None


def _local_to_date_or_date_time(
    moment: datetime, *, all_day: bool, time_zone: str
) -> dict:
    if all_day:
        return {"date": f"{moment.date().isoformat()}T00:00:00Z"}
    return {"dateTime": moment.isoformat(), "timeZone": time_zone}


def attendee(row: sqlite3.Row, viewer: str) -> dict:
    out: dict[str, Any] = {"email": row["email"]}
    if row["display_name"]:
        out["displayName"] = row["display_name"]
    if row["is_organizer"]:
        out["organizer"] = True
    if row["email"] == viewer:
        out["self"] = True
    if row["is_resource"]:
        out["resource"] = True
    if row["is_optional"]:
        out["optionalAttendee"] = True
    out["responseStatus"] = row["response_status"]
    if row["comment"]:
        out["comment"] = row["comment"]
    if row["additional_guests"]:
        out["additionalGuests"] = row["additional_guests"]
    profile = row["profile_id"] if "profile_id" in row.keys() else None
    if profile:
        out["id"] = profile
    return out


def reminder(row: sqlite3.Row) -> dict:
    return {"method": row["method"], "minutes": row["minutes"]}


def attachment(row: sqlite3.Row) -> dict:
    out = {"fileUrl": row["file_url"]}
    if row["title"]:
        out["title"] = row["title"]
    return out


# ---------------------------------------------------------------------------
# Event
# ---------------------------------------------------------------------------


def fetch_event(conn: sqlite3.Connection, event_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()


def event(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    viewer: str,
    occurrence: Occurrence | None = None,
    time_zone: str | None = None,
) -> dict:
    """Render one event.

    ``occurrence`` renders a generated instance of a recurring series: it takes
    the master's content but the instance's identity and times, and gains the
    ``recurringEventId``/``originalStartTime`` pair while losing ``recurrence``
    (an instance is not itself a series).
    """
    event_id = occurrence.instance_id if occurrence else row["id"]
    out: dict[str, Any] = {
        "id": event_id,
        "status": row["status"],
        "htmlLink": f"https://www.google.com/calendar/event?eid={event_id}",
        "created": row["created"],
        "updated": row["updated"],
    }
    for key, column in (
        ("summary", "summary"),
        ("description", "description"),
        ("location", "location"),
    ):
        if row[column]:
            out[key] = row[column]

    creator = principal(conn, row["creator_email"], viewer)
    if creator:
        out["creator"] = creator
    organizer = principal(conn, row["organizer_email"], viewer)
    if organizer:
        out["organizer"] = organizer

    if occurrence:
        zone = time_zone or row["start_time_zone"] or "UTC"
        out["start"] = _local_to_date_or_date_time(
            occurrence.start_local, all_day=occurrence.all_day, time_zone=zone
        )
        out["end"] = _local_to_date_or_date_time(
            occurrence.end_local, all_day=occurrence.all_day, time_zone=zone
        )
        out["recurringEventId"] = row["id"]
        out["originalStartTime"] = _local_to_date_or_date_time(
            occurrence.original_start_local,
            all_day=occurrence.all_day,
            time_zone=zone,
        )
    else:
        start = date_or_date_time(
            date_value=row["start_date"],
            date_time=row["start_date_time"],
            time_zone=row["start_time_zone"],
        )
        end = date_or_date_time(
            date_value=row["end_date"],
            date_time=row["end_date_time"],
            time_zone=row["end_time_zone"],
        )
        if start:
            out["start"] = start
        if end:
            out["end"] = end
        if row["recurrence"]:
            out["recurrence"] = json.loads(row["recurrence"])
        if row["recurring_event_id"]:
            out["recurringEventId"] = row["recurring_event_id"]
            original = date_or_date_time(
                date_value=row["original_start_date"],
                date_time=row["original_start_date_time"],
                time_zone=row["original_start_time_zone"],
            )
            if original:
                out["originalStartTime"] = original

    if row["visibility"] and row["visibility"] != "default":
        out["visibility"] = row["visibility"]

    attendees = conn.execute(
        "SELECT a.*, u.profile_id FROM event_attendees a "
        "LEFT JOIN users u ON u.email = a.email "
        "WHERE a.event_id = ? ORDER BY a.email",
        (row["id"],),
    ).fetchall()
    if attendees:
        out["attendees"] = [attendee(a, viewer) for a in attendees]

    if row["conference_url"]:
        out["conferenceUrl"] = row["conference_url"]
    if row["color_id"]:
        out["colorId"] = row["color_id"]

    reminders = conn.execute(
        "SELECT * FROM event_reminders WHERE event_id = ? ORDER BY method, minutes",
        (row["id"],),
    ).fetchall()
    if reminders:
        out["overrideReminders"] = [reminder(r) for r in reminders]

    attachments = conn.execute(
        "SELECT * FROM event_attachments WHERE event_id = ? ORDER BY file_url",
        (row["id"],),
    ).fetchall()
    if attachments:
        out["attachments"] = [attachment(a) for a in attachments]

    guest_permissions = {
        "guestsCanInviteOthers": row["guests_can_invite_others"],
        "guestsCanModify": row["guests_can_modify"],
        "guestsCanSeeGuests": row["guests_can_see_guests"],
    }
    guest_permissions = {
        key: bool(value)
        for key, value in guest_permissions.items()
        if value is not None
    }
    if guest_permissions:
        out["guestPermissions"] = guest_permissions

    out["eventType"] = row["event_type"]
    if row["working_location_type"]:
        working = {"type": row["working_location_type"]}
        if row["working_location_custom_label"]:
            working["customLocationLabel"] = row["working_location_custom_label"]
        out["workingLocationProperties"] = working

    out["availability"] = row["availability"]
    return out


def calendar_list_item(row: sqlite3.Row) -> dict:
    out = {"id": row["id"], "summary": row["summary_override"] or row["summary"]}
    if row["description"]:
        out["description"] = row["description"]
    if row["time_zone"]:
        out["timeZone"] = row["time_zone"]
    return out
