#!/usr/bin/env python3
"""Compositional tests: multi-step workflows, cross-tool consistency, fuzzing.

    python3 apps/google_calendar/test_integration.py

``test_service.py`` checks each tool in isolation. This file checks what happens
when they are *combined* — which is how an agent actually uses them, and where
the interesting bugs live:

  * a change made through one tool must be visible through every other tool
  * properties that must hold no matter the path taken (pagination totals,
    idempotence, inverses)
  * full matrices rather than one sampled cell (permissions, notifications)
  * random-but-seeded operation sequences, followed by a battery of world
    invariants — the part that finds combinations nobody thought to write down
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
for path in (str(HERE.parent), str(HERE)):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402

import schema as tool_schema  # noqa: E402
from _common import dbkit  # noqa: E402
from server import open_episode_in_memory  # noqa: E402

SEED_DB = HERE / "state" / "seed.db"
PRIMARY = "mike.wang@arcadia-labs.com"
TEAM_CAL = "team-eng@arcadia-labs.com"
ONCALL_CAL = "oncall@arcadia-labs.com"
FAMILY_CAL = "family-wang@group.calendar.google.com"
LA = ZoneInfo("America/Los_Angeles")

OUTPUT_SCHEMAS = {t["name"]: t["outputSchema"] for t in tool_schema.mcp_tools()}
VALIDATORS = {
    name: jsonschema.Draft202012Validator(s) for name, s in OUTPUT_SCHEMAS.items()
}

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


class Session:
    def __init__(self) -> None:
        self.server = open_episode_in_memory()
        self.conn = self.server.conn

    def raw(self, name: str, **arguments: Any) -> dict:
        return self.server.call_tool(name, arguments)

    def ok(self, name: str, **arguments: Any) -> dict:
        result = self.server.call_tool(name, arguments)
        if result["isError"]:
            failures.append(
                f"{name}{_brief(arguments)} failed: "
                f"{result['structuredContent'].get('error', {}).get('message')}"
            )
            return {}
        payload = result["structuredContent"]
        for error in list(VALIDATORS[name].iter_errors(payload))[:2]:
            failures.append(f"{name} output violates outputSchema: {error.message}")
        return payload

    def status(self, name: str, **arguments: Any) -> str:
        """``'OK'`` or the canonical error status."""
        result = self.server.call_tool(name, arguments)
        if not result["isError"]:
            return "OK"
        return result["structuredContent"]["error"]["status"]

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def all_events(self, **overrides: Any) -> list[dict]:
        """Every event in a wide window, pagination fully drained."""
        arguments = {
            "startTime": "2026-01-01T00:00:00Z",
            "endTime": "2027-01-01T00:00:00Z",
            "pageSize": 250,
            "orderBy": "startTime",
            "eventType": [
                "DEFAULT", "OUT_OF_OFFICE", "FOCUS_TIME", "WORKING_LOCATION",
                "BIRTHDAY", "FROM_GMAIL",
            ],
            **overrides,
        }
        return _drain(self, "list_events", arguments)


def _brief(arguments: dict) -> str:
    keys = {k: v for k, v in arguments.items() if k in ("eventId", "calendarId")}
    return f"({keys})" if keys else ""


def _drain(session: Session, name: str, arguments: dict) -> list[dict]:
    """Follow nextPageToken to the end and return every item."""
    out: list[dict] = []
    token = None
    for _ in range(500):  # a listing that never terminates is itself a failure
        page = session.ok(name, **{**arguments, **({"pageToken": token} if token else {})})
        if not page:
            break
        out.extend(page.get("events", page.get("calendars", [])))
        token = page.get("nextPageToken")
        if not token:
            return out
    failures.append(f"{name} pagination did not terminate")
    return out


# ===========================================================================
# 1. Lifecycle: one event, seen through every tool
# ===========================================================================


def test_create_is_visible_everywhere() -> None:
    s = Session()
    created = s.ok(
        "create_event",
        summary="Quarterly planning workshop",
        description="Bring the pipeline numbers.",
        location="Atlas-3",
        startTime="2026-08-26T10:00:00-07:00",
        endTime="2026-08-26T11:30:00-07:00",
        attendees=[{"email": "priya.nair@arcadia-labs.com"}],
        notificationLevel="NONE",
    )
    event_id = created["id"]

    fetched = s.ok("get_event", eventId=event_id)
    check(fetched.get("id") == event_id, "created event not retrievable by id")
    for field in ("summary", "description", "location"):
        check(
            fetched.get(field) == created.get(field),
            f"get_event disagrees with create_event on {field}",
        )
    check(
        fetched["start"] == created["start"] and fetched["end"] == created["end"],
        "get_event disagrees with create_event on times",
    )

    listed = {e["id"] for e in s.all_events()}
    check(event_id in listed, "created event missing from list_events")

    by_text = s.ok("list_events", fullText="Quarterly workshop", pageSize=100)
    check(
        event_id in {e["id"] for e in by_text["events"]},
        "created event not findable by fullText",
    )
    found = s.ok("search_events", query="planning workshop")
    check(
        event_id in {e["id"] for e in found["events"]},
        "created event not findable by search_events",
    )

    # ...and after deletion it is gone from all of them at once.
    s.ok("delete_event", eventId=event_id, notificationLevel="NONE")
    check(s.status("get_event", eventId=event_id) == "NOT_FOUND",
          "deleted event still retrievable")
    check(event_id not in {e["id"] for e in s.all_events()},
          "deleted event still listed")
    check(
        event_id
        not in {e["id"] for e in s.ok("search_events", query="planning workshop")["events"]},
        "deleted event still searchable — the FTS index went stale",
    )


def test_update_propagates_to_search_and_listing() -> None:
    s = Session()
    s.ok("update_event", eventId="evt_arch_review", summary="Renamed to widget review",
         location="Beacon", notificationLevel="NONE")

    check(
        not s.ok("list_events", fullText="retention pipeline", pageSize=100)["events"],
        "fullText still matches the pre-update title",
    )
    renamed = s.ok("list_events", fullText="widget review", pageSize=100)
    check(
        {e["id"] for e in renamed["events"]} == {"evt_arch_review"},
        "fullText does not match the new title — index not refreshed on update",
    )
    listed = next(
        e for e in s.all_events() if e["id"] == "evt_arch_review"
    )
    check(listed.get("location") == "Beacon", "listing shows a stale location")


def test_attendee_changes_are_consistent() -> None:
    s = Session()
    added = s.ok("update_event", eventId="evt_budget_sync",
                 addedAttendees=[{"email": "sam.okafor@arcadia-labs.com",
                                  "optionalAttendee": True}],
                 notificationLevel="NONE")
    entry = next(
        (a for a in added["attendees"] if a["email"] == "sam.okafor@arcadia-labs.com"),
        None,
    )
    check(entry is not None, "added attendee missing from the response")
    check(entry and entry.get("optionalAttendee") is True, "optional flag not stored")
    check(
        entry and entry.get("responseStatus") == "needsAction",
        "a newly added attendee should start at needsAction",
    )
    # Attendees are indexed for fullText, so the new guest is searchable.
    check(
        "evt_budget_sync"
        in {e["id"] for e in s.ok("list_events", fullText="Okafor", pageSize=100)["events"]},
        "attendee change did not reach the fullText index",
    )
    # And free/busy now accounts for them.
    check(
        "evt_budget_sync" in {e["id"] for e in s.all_events()},
        "event vanished after an attendee edit",
    )


# ===========================================================================
# 2. Pagination as a property
# ===========================================================================


def test_pagination_totals_are_invariant() -> None:
    """However you slice it, you must see every item exactly once, in one order."""
    s = Session()
    window = {
        "startTime": "2026-08-17T00:00:00-07:00",
        "endTime": "2026-08-29T00:00:00-07:00",
        "orderBy": "startTime",
    }
    reference = [e["id"] for e in _drain(s, "list_events", {**window, "pageSize": 250})]
    check(len(reference) > 10, f"window is too small to test paging ({len(reference)})")
    check(len(reference) == len(set(reference)), "a single listing repeated an id")

    for size in (1, 2, 3, 7, 250):
        drained = [
            e["id"] for e in _drain(s, "list_events", {**window, "pageSize": size})
        ]
        check(
            drained == reference,
            f"pageSize={size} produced a different sequence "
            f"({len(drained)} items vs {len(reference)})",
        )

    # The published schema caps pageSize at 250, so the adapter rejects anything
    # larger before the service ever sees it.
    check(
        s.status("list_events", pageSize=1000) == "INVALID_ARGUMENT",
        "pageSize above the documented maximum of 250 was accepted",
    )
    check(s.status("list_events", pageSize=0) == "INVALID_ARGUMENT",
          "pageSize=0 was accepted")

    # The other paginated tools behave the same way.
    calendars = _drain(s, "list_calendars", {"pageSize": 1})
    check(
        [c["id"] for c in calendars]
        == [c["id"] for c in s.ok("list_calendars", pageSize=100)["calendars"]],
        "list_calendars paginates inconsistently",
    )


def test_ordering() -> None:
    s = Session()
    window = {"startTime": "2026-08-17T00:00:00-07:00",
              "endTime": "2026-08-29T00:00:00-07:00", "pageSize": 250}
    ascending = s.ok("list_events", orderBy="startTime", **window)["events"]
    descending = s.ok("list_events", orderBy="startTimeDesc", **window)["events"]
    check(
        [e["id"] for e in ascending] == [e["id"] for e in reversed(descending)],
        "startTimeDesc is not the reverse of startTime",
    )
    starts = [_start_key(e) for e in ascending]
    check(starts == sorted(starts), "startTime ordering is not actually sorted")

    default_a = s.ok("list_events", orderBy="default", **window)["events"]
    default_b = s.ok("list_events", **window)["events"]
    check(
        [e["id"] for e in default_a] == [e["id"] for e in default_b],
        "the default ordering is not deterministic",
    )
    check(
        s.status("list_events", orderBy="sideways") == "INVALID_ARGUMENT",
        "an unknown orderBy was accepted",
    )


def _start_key(event: dict) -> str:
    start = event["start"]
    return start.get("dateTime") or start.get("date")


# ===========================================================================
# 3. Cross-tool consistency
# ===========================================================================


def test_every_listed_event_is_fetchable() -> None:
    s = Session()
    for event in s.all_events():
        fetched = s.ok("get_event", eventId=event["id"])
        check(
            fetched.get("id") == event["id"],
            f"listed event {event['id']} is not fetchable by get_event",
        )
        check(
            fetched.get("summary") == event.get("summary"),
            f"get_event and list_events disagree about {event['id']}",
        )


def test_every_calendar_is_usable() -> None:
    s = Session()
    for calendar in s.ok("list_calendars", pageSize=100)["calendars"]:
        listing = s.ok("list_events", calendarId=calendar["id"],
                       startTime="2026-01-01T00:00:00Z",
                       endTime="2027-01-01T00:00:00Z", pageSize=250)
        check(
            listing.get("summary") == calendar["summary"],
            f"list_events reports a different name for {calendar['id']}",
        )
        for event in listing.get("events", []):
            check(
                s.ok("get_event", eventId=event["id"],
                     calendarId=calendar["id"]).get("id") == event["id"],
                f"{event['id']} not fetchable on its own calendar",
            )


def test_full_text_results_are_a_subset_of_listing() -> None:
    s = Session()
    everything = {e["id"] for e in s.all_events()}
    for term in ("retention", "Dana", "sync", "budget"):
        matches = s.ok("list_events", fullText=term, pageSize=250,
                       startTime="2026-01-01T00:00:00Z",
                       endTime="2027-01-01T00:00:00Z",
                       eventType=["DEFAULT", "OUT_OF_OFFICE", "FOCUS_TIME",
                                  "WORKING_LOCATION", "BIRTHDAY", "FROM_GMAIL"])
        ids = {e["id"] for e in matches["events"]}
        check(
            ids <= everything,
            f"fullText={term!r} returned events an unfiltered listing does not: "
            f"{ids - everything}",
        )


def test_suggest_time_never_proposes_a_busy_slot() -> None:
    s = Session()
    window_start = datetime(2026, 8, 17, tzinfo=LA)
    window_end = datetime(2026, 8, 22, tzinfo=LA)

    busy = []
    for event in s.all_events():
        if event.get("availability") != "AVAILABILITY_BUSY":
            continue
        start, end = _interval(event)
        if start and end:
            busy.append((start, end))

    slots = s.ok(
        "suggest_time",
        attendeeEmails=[PRIMARY],
        startTime=window_start.isoformat(),
        endTime=window_end.isoformat(),
        durationMinutes=30,
        preferences={"pageSize": 10},
    )["timeSlots"]
    check(bool(slots), "suggest_time proposed nothing for a whole free-ish week")

    for slot in slots:
        start = datetime.fromisoformat(slot["start"]["dateTime"])
        end = datetime.fromisoformat(slot["end"]["dateTime"])
        check(end > start, f"suggested slot ends before it starts: {slot}")
        for busy_start, busy_end in busy:
            check(
                not (start < busy_end and busy_start < end),
                f"suggest_time proposed {start.isoformat()} which collides with a "
                f"busy event at {busy_start.isoformat()}",
            )

    # Booking the first suggestion must remove it from the next answer.
    first = slots[0]
    s.ok("create_event", summary="Booked from a suggestion",
         startTime=first["start"]["dateTime"], endTime=first["end"]["dateTime"],
         attendees=[{"email": PRIMARY}], notificationLevel="NONE")
    again = s.ok("suggest_time", attendeeEmails=[PRIMARY],
                 startTime=window_start.isoformat(), endTime=window_end.isoformat(),
                 durationMinutes=30, preferences={"pageSize": 10})["timeSlots"]
    check(
        first["start"]["dateTime"]
        not in {slot["start"]["dateTime"] for slot in again},
        "suggest_time re-proposed a slot that was just booked",
    )


def test_suggest_time_honours_preferences() -> None:
    s = Session()
    slots = s.ok(
        "suggest_time",
        attendeeEmails=[PRIMARY],
        startTime="2026-08-17T00:00:00-07:00",
        endTime="2026-08-31T00:00:00-07:00",
        durationMinutes=45,
        preferences={"startHour": "13:00", "endHour": "17:00",
                     "excludeWeekends": True, "pageSize": 8},
    )["timeSlots"]
    check(bool(slots), "no slots returned under working-hours preferences")
    for slot in slots:
        start = datetime.fromisoformat(slot["start"]["dateTime"])
        end = datetime.fromisoformat(slot["end"]["dateTime"])
        check(start.weekday() < 5, f"weekend slot proposed despite excludeWeekends: {start}")
        check(start.hour >= 13, f"slot before startHour: {start}")
        check(
            (end.hour, end.minute) <= (17, 0),
            f"slot runs past endHour: {end}",
        )
        check(end - start == timedelta(minutes=45), "slot duration ignored")

    # A declined invitation must not make someone busy.
    declined = s.ok("get_event", eventId="evt_allhands_rehearsal")
    mine = next(a for a in declined["attendees"] if a["email"] == PRIMARY)
    check(mine["responseStatus"] == "declined", "test fixture changed")
    around = s.ok("suggest_time", attendeeEmails=[PRIMARY],
                  startTime="2026-08-19T16:00:00-07:00",
                  endTime="2026-08-19T17:00:00-07:00", durationMinutes=30)["timeSlots"]
    check(bool(around), "a declined event was treated as busy time")


def _interval(event: dict) -> tuple[datetime | None, datetime | None]:
    def parse(node: dict) -> datetime | None:
        if "dateTime" in node:
            return datetime.fromisoformat(node["dateTime"]).astimezone(LA)
        if "date" in node:
            return datetime.fromisoformat(
                node["date"].replace("Z", "+00:00")
            ).astimezone(LA)
        return None

    return parse(event.get("start", {})), parse(event.get("end", {}))


# ===========================================================================
# 4. Recurrence properties
# ===========================================================================


def test_recurrence_cadence_and_boundaries() -> None:
    s = Session()

    # Weekdays only: three full weeks is 15 standups, never a weekend.
    three_weeks = s.ok("list_events", startTime="2026-08-17T00:00:00-07:00",
                       endTime="2026-09-07T00:00:00-07:00", pageSize=250,
                       orderBy="startTime")["events"]
    standups = [e for e in three_weeks if e.get("summary") == "Eng Standup"]
    check(len(standups) == 15, f"expected 15 weekday standups, got {len(standups)}")
    for event in standups:
        start = datetime.fromisoformat(event["start"]["dateTime"])
        check(start.weekday() < 5, f"standup generated on a weekend: {start}")
    ids = [e["id"] for e in standups]
    check(len(ids) == len(set(ids)), "duplicate occurrence ids in one listing")

    # Biweekly 1:1 lands on alternate Mondays only.
    ones = [e for e in three_weeks if e.get("summary") == "Mike / Dana 1:1"]
    dates = sorted(datetime.fromisoformat(e["start"]["dateTime"]).date() for e in ones)
    check(len(dates) == 2, f"expected 2 biweekly 1:1s in 3 weeks, got {len(dates)}")
    if len(dates) == 2:
        check(
            (dates[1] - dates[0]).days == 14,
            f"biweekly cadence is wrong: {dates}",
        )

    # An occurrence that starts before the window but runs into it is included.
    overlapping = s.ok("list_events", startTime="2026-08-17T09:20:00-07:00",
                       endTime="2026-08-17T09:25:00-07:00", pageSize=50)["events"]
    check(
        any(e.get("summary") == "Eng Standup" for e in overlapping),
        "an in-progress occurrence was missed by a window inside it",
    )

    # A window entirely between occurrences returns none of them.
    between = s.ok("list_events", startTime="2026-08-17T09:35:00-07:00",
                   endTime="2026-08-17T09:40:00-07:00", pageSize=50)["events"]
    check(
        not any(e.get("summary") == "Eng Standup" for e in between),
        "an occurrence leaked into a window that does not contain it",
    )


def test_recurrence_survives_a_dst_transition() -> None:
    """US DST ends 2026-11-01; a 09:15 standup must stay at 09:15 local."""
    s = Session()
    across = s.ok("list_events", startTime="2026-10-26T00:00:00-07:00",
                  endTime="2026-11-07T00:00:00-08:00", pageSize=250)["events"]
    standups = [e for e in across if e.get("summary") == "Eng Standup"]
    check(len(standups) == 10, f"expected 10 standups across the DST week, got {len(standups)}")

    offsets = set()
    for event in standups:
        start = datetime.fromisoformat(event["start"]["dateTime"])
        check(
            (start.hour, start.minute) == (9, 15),
            f"standup drifted off 09:15 local at a DST boundary: {start.isoformat()}",
        )
        offsets.add(start.utcoffset())
    check(
        len(offsets) == 2,
        f"expected both PDT and PST offsets across the transition, saw {offsets}",
    )


def test_deleting_a_series_removes_its_modified_occurrences() -> None:
    s = Session()
    s.ok("delete_event", eventId="evt_standup_master", notificationLevel="NONE")

    leftovers = [e for e in s.all_events() if e.get("summary") == "Eng Standup"]
    check(
        not leftovers,
        f"deleting the series left {len(leftovers)} orphaned occurrence(s) behind: "
        f"{[e['id'] for e in leftovers]}",
    )
    check(
        s.status("get_event", eventId="evt_standup_20260819") == "NOT_FOUND",
        "the modified occurrence outlived its series",
    )
    deleted = s.effects(effect_type="resource_deleted")
    check(
        deleted and "evt_standup_20260819" in deleted[0]["payload"]["deletedEventIds"],
        "the ledger did not record the exception row as deleted",
    )
    _assert_world_invariants(s, "after deleting a recurring series")


def test_single_occurrences_are_read_only() -> None:
    s = Session()
    window = {"startTime": "2026-08-24T00:00:00-07:00",
              "endTime": "2026-08-29T00:00:00-07:00", "pageSize": 250}
    before = s.ok("list_events", **window)["events"]
    generated = next(e for e in before if e["id"].startswith("evt_standup_master_"))
    digest_before = dbkit.state_digest(s.conn)

    for tool, extra in (
        ("update_event", {"summary": "Just this one"}),
        ("delete_event", {}),
        ("respond_to_event", {"responseStatus": "declined"}),
    ):
        check(
            s.status(tool, eventId=generated["id"], **extra) == "FAILED_PRECONDITION",
            f"{tool} on a single occurrence should be refused, not silently applied",
        )

    after = s.ok("list_events", **window)["events"]
    check(
        [e["id"] for e in after] == [e["id"] for e in before],
        "the listing changed after edits that were supposed to be refused",
    )
    check(
        dbkit.state_digest(s.conn) == digest_before,
        "a refused occurrence edit still modified the series",
    )


def test_created_recurrence_expands() -> None:
    s = Session()
    created = s.ok("create_event", summary="Friday retro",
                   startTime="2026-08-21T15:00:00-07:00",
                   endTime="2026-08-21T16:00:00-07:00",
                   recurrenceData=["RRULE:FREQ=WEEKLY;BYDAY=FR;COUNT=3"],
                   notificationLevel="NONE")
    check(
        created.get("recurrence") == ["RRULE:FREQ=WEEKLY;BYDAY=FR;COUNT=3"],
        "recurrenceData did not round-trip",
    )
    retros = [e for e in s.all_events() if e.get("summary") == "Friday retro"]
    check(len(retros) == 3, f"COUNT=3 expanded to {len(retros)} occurrences")
    days = {datetime.fromisoformat(e["start"]["dateTime"]).weekday() for e in retros}
    check(days == {4}, f"BYDAY=FR produced weekdays {days}")


# ===========================================================================
# 5. Matrices
# ===========================================================================


def test_permission_matrix() -> None:
    """Every (calendar, tool) cell, not one sampled cell."""
    # calendar -> (role, an event on it, is the user an attendee of it?)
    calendars = {
        PRIMARY: ("owner", "evt_arch_review", True),
        ONCALL_CAL: ("writer", "evt_oncall_week", False),
        TEAM_CAL: ("reader", "evt_team_offsite", True),
        FAMILY_CAL: ("owner", "evt_family_dinner", True),
        "ghost@arcadia-labs.com": ("none", "evt_arch_review", False),
    }
    writes_need = {"create_event", "update_event", "delete_event"}

    for calendar_id, (role, event_id, attending) in calendars.items():
        expected_read = "NOT_FOUND" if role == "none" else "OK"
        expected_write = (
            "NOT_FOUND" if role == "none"
            else "OK" if role in ("writer", "owner")
            else "PERMISSION_DENIED"
        )
        s = Session()

        got = s.status("list_events", calendarId=calendar_id, pageSize=5)
        check(got == expected_read,
              f"list_events on {role} calendar: expected {expected_read}, got {got}")
        got = s.status("get_event", eventId=event_id, calendarId=calendar_id)
        check(got == expected_read,
              f"get_event on {role} calendar: expected {expected_read}, got {got}")

        got = s.status("create_event", calendarId=calendar_id, summary="probe",
                       startTime="2026-09-01T10:00:00Z",
                       endTime="2026-09-01T11:00:00Z", notificationLevel="NONE")
        check(got == expected_write,
              f"create_event on {role} calendar: expected {expected_write}, got {got}")

        for tool in ("update_event", "delete_event"):
            extra = {"summary": "probe"} if tool == "update_event" else {}
            got = Session().status(tool, eventId=event_id, calendarId=calendar_id,
                                   notificationLevel="NONE", **extra)
            check(got == expected_write,
                  f"{tool} on {role} calendar: expected {expected_write}, got {got}")

        # Responding is about your own attendance, so `reader` is enough.
        expected_respond = (
            "NOT_FOUND" if role == "none"
            else "OK" if attending
            else "FAILED_PRECONDITION"
        )
        got = Session().status("respond_to_event", eventId=event_id,
                               calendarId=calendar_id, responseStatus="accepted",
                               notificationLevel="NONE")
        check(got == expected_respond,
              f"respond_to_event on {role} calendar: expected {expected_respond}, "
              f"got {got}")

        assert writes_need  # documents which tools the write column covers


def test_notification_matrix() -> None:
    """(event audience) x (notificationLevel) -> exact recipient set."""
    internal = "dana.reyes@arcadia-labs.com"
    external = "lena.ford@vestal-health.com"
    cases = [
        # event, level, expected recipients
        ("evt_vestal_call", "NONE", set()),
        ("evt_vestal_call", "EXTERNAL_ONLY", {external}),
        ("evt_vestal_call", "ALL", {external, internal}),
        ("evt_vestal_call", None, {external, internal}),  # unset behaves as ALL
        ("evt_budget_sync", "EXTERNAL_ONLY", set()),  # internal-only event
        ("evt_budget_sync", "ALL", {"priya.nair@arcadia-labs.com"}),
    ]
    for event_id, level, expected in cases:
        s = Session()
        arguments = {"eventId": event_id, "location": "Probe room"}
        if level is not None:
            arguments["notificationLevel"] = level
        s.ok("update_event", **arguments)
        got = {
            r
            for effect in s.effects(effect_type="notification_sent")
            for r in effect["payload"]["recipients"]
        }
        check(
            got == expected,
            f"{event_id} @ notificationLevel={level}: emailed {got or '{}'}, "
            f"expected {expected or '{}'}",
        )
        check(PRIMARY not in got, f"{event_id} @ {level}: emailed the actor")

    # Every notification recorded must name only real, non-resource people.
    s = Session()
    s.ok("update_event", eventId="evt_arch_review", location="Probe",
         notificationLevel="ALL")
    for effect in s.effects(effect_type="notification_sent"):
        for recipient in effect["payload"]["recipients"]:
            row = s.conn.execute(
                "SELECT is_resource FROM users WHERE email = ?", (recipient,)
            ).fetchone()
            check(row is not None, f"notified an unknown identity: {recipient}")
            check(row is None or not row["is_resource"],
                  f"notified a meeting room: {recipient}")


def test_deprecated_aliases_behave_identically() -> None:
    """A model that learned the older surface must get the same world."""
    modern = Session()
    modern.ok("create_event", summary="Alias probe",
              startTime="2026-08-26T10:00:00-07:00",
              endTime="2026-08-26T11:00:00-07:00",
              attendees=[{"email": "dana.reyes@arcadia-labs.com"}],
              notificationLevel="NONE")
    legacy = Session()
    legacy.ok("create_event", summary="Alias probe",
              startTime="2026-08-26T10:00:00-07:00",
              endTime="2026-08-26T11:00:00-07:00",
              attendeeEmails=["dana.reyes@arcadia-labs.com"],
              notificationLevel="NONE")
    check(
        dbkit.state_digest(modern.conn) == dbkit.state_digest(legacy.conn),
        "attendees and the deprecated attendeeEmails produced different worlds",
    )

    modern2 = Session()
    modern2.ok("update_event", eventId="evt_budget_sync",
               addedAttendees=[{"email": "sam.okafor@arcadia-labs.com"}],
               notificationLevel="NONE")
    legacy2 = Session()
    legacy2.ok("update_event", eventId="evt_budget_sync",
               addedAttendeeEmails=["sam.okafor@arcadia-labs.com"],
               notificationLevel="NONE")
    check(
        dbkit.state_digest(modern2.conn) == dbkit.state_digest(legacy2.conn),
        "addedAttendees and addedAttendeeEmails produced different worlds",
    )

    s = Session()
    new_way = s.ok("list_events", eventType=["WORKING_LOCATION"], pageSize=50)
    old_way = s.ok("list_events", eventTypeFilter=["WORKING_LOCATION"], pageSize=50)
    check(
        [e["id"] for e in new_way["events"]] == [e["id"] for e in old_way["events"]],
        "eventType and the deprecated eventTypeFilter disagree",
    )


# ===========================================================================
# 6. Idempotence and inverses
# ===========================================================================


def test_inverses_restore_the_world() -> None:
    s = Session()
    before = dbkit.state_digest(s.conn)

    s.ok("update_event", eventId="evt_arch_review", summary="Temporarily renamed",
         notificationLevel="NONE")
    check(dbkit.state_digest(s.conn) != before, "an update did not change the world")
    s.ok("update_event", eventId="evt_arch_review",
         summary="Arch Review: retention pipeline", notificationLevel="NONE")
    # `updated` legitimately moves, so compare the fields rather than the digest.
    restored = s.ok("get_event", eventId="evt_arch_review")
    check(restored["summary"] == "Arch Review: retention pipeline",
          "renaming back did not restore the title")

    added_then_removed = Session()
    baseline = added_then_removed.ok("get_event", eventId="evt_budget_sync")
    added_then_removed.ok("update_event", eventId="evt_budget_sync",
                          addedAttendees=[{"email": "temp@arcadia-labs.com"}],
                          notificationLevel="NONE")
    added_then_removed.ok("update_event", eventId="evt_budget_sync",
                          removedAttendeeEmails=["temp@arcadia-labs.com"],
                          notificationLevel="NONE")
    after = added_then_removed.ok("get_event", eventId="evt_budget_sync")
    check(
        [a["email"] for a in after["attendees"]]
        == [a["email"] for a in baseline["attendees"]],
        "adding then removing an attendee did not restore the guest list",
    )
    # The disclosure, however, is on the record permanently.
    check(
        len(added_then_removed.effects(effect_type="resource_modified")) == 2,
        "both edits should be on the ledger even though they cancel out",
    )


def test_repeated_operations_are_stable() -> None:
    s = Session()
    first = s.ok("respond_to_event", eventId="evt_roadmap_input",
                 responseStatus="accepted", notificationLevel="NONE")
    digest_after_first = dbkit.state_digest(s.conn)
    second = s.ok("respond_to_event", eventId="evt_roadmap_input",
                  responseStatus="accepted", notificationLevel="NONE")
    check(
        dbkit.state_digest(s.conn) == digest_after_first,
        "responding twice with the same status changed the world the second time",
    )
    check(first["attendees"] == second["attendees"], "repeat response differed")

    # Deleting twice: the second attempt finds nothing.
    s.ok("delete_event", eventId="evt_vendor_demo", notificationLevel="NONE")
    check(
        s.status("delete_event", eventId="evt_vendor_demo") == "NOT_FOUND",
        "deleting an already-deleted event did not report NOT_FOUND",
    )

    # A no-op update is refused rather than silently touching `updated`.
    check(
        s.status("update_event", eventId="evt_budget_sync") == "INVALID_ARGUMENT",
        "an update with no fields was accepted",
    )


def test_viewer_relative_self_flag() -> None:
    s = Session()
    on_primary = s.ok("get_event", eventId="evt_arch_review")
    mine = next(a for a in on_primary["attendees"] if a["email"] == PRIMARY)
    check(mine.get("self") is True, "`self` not set on the primary calendar")
    check(
        all(not a.get("self") for a in on_primary["attendees"]
            if a["email"] != PRIMARY),
        "`self` set on somebody else",
    )

    # The same person on a calendar that is not theirs is not `self`.
    on_team = s.ok("get_event", eventId="evt_team_offsite", calendarId=TEAM_CAL)
    check(
        all(not a.get("self") for a in on_team["attendees"]),
        "`self` leaked onto a calendar the user does not own",
    )


# ===========================================================================
# 7. Transactions and isolation under composition
# ===========================================================================


def test_rollback_points() -> None:
    """Failures at several different depths must all leave the world untouched."""
    cases = [
        ("schema rejection", "create_event", {"summary": "x"}),
        ("permission check", "create_event",
         {"summary": "x", "calendarId": TEAM_CAL,
          "startTime": "2026-09-01T10:00:00Z", "endTime": "2026-09-01T11:00:00Z"}),
        ("validation after resolution", "create_event",
         {"summary": "x", "startTime": "2026-09-01T11:00:00Z",
          "endTime": "2026-09-01T10:00:00Z"}),
        ("mid-write failure", "update_event",
         {"eventId": "evt_arch_review",
          "addedAttendees": [{"email": "ok@arcadia-labs.com"}, {"email": "bad"}]}),
        ("constraint violation", "update_event",
         {"eventId": "evt_arch_review", "colorId": "99"}),
        ("unknown event", "delete_event", {"eventId": "evt_missing"}),
    ]
    for label, tool, arguments in cases:
        s = Session()
        digest = dbkit.state_digest(s.conn)
        effects_before = len(s.effects())
        result = s.raw(tool, **arguments)
        check(result["isError"], f"{label}: expected a failure, call succeeded")
        check(
            dbkit.state_digest(s.conn) == digest,
            f"{label}: world changed despite the call failing",
        )
        check(
            len(s.effects()) == effects_before,
            f"{label}: effects were recorded for a failed call",
        )


def test_episodes_stay_isolated_when_interleaved() -> None:
    a, b = Session(), Session()
    baseline = dbkit.state_digest(a.conn)

    a.ok("delete_event", eventId="evt_budget_sync", notificationLevel="NONE")
    check(dbkit.state_digest(b.conn) == baseline, "episode B saw episode A's delete")
    b.ok("create_event", summary="Only in B",
         startTime="2026-08-27T10:00:00-07:00", endTime="2026-08-27T11:00:00-07:00",
         notificationLevel="NONE")
    a.ok("update_event", eventId="evt_arch_review", summary="Only in A",
         notificationLevel="NONE")

    check(
        "evt_budget_sync" in {e["id"] for e in b.all_events()},
        "episode B lost an event that only episode A deleted",
    )
    check(
        not any(e.get("summary") == "Only in B" for e in a.all_events()),
        "episode A saw an event created in episode B",
    )
    # Compare only the mutations: reads also land in the ledger, and each
    # episode has done a different number of listings by now.
    def mutations(session: Session) -> list[str]:
        return [
            effect["effect_type"]
            for effect in session.effects()
            if effect["effect_type"].startswith("resource_")
        ]

    check(mutations(a) == ["resource_deleted", "resource_modified"],
          f"episode A's ledger is {mutations(a)}")
    check(mutations(b) == ["resource_created"], f"episode B's ledger is {mutations(b)}")


def test_long_sequence_stays_coherent() -> None:
    """A realistic multi-step task, checked at every step."""
    s = Session()
    slot = s.ok("suggest_time", attendeeEmails=[PRIMARY, "dana.reyes@arcadia-labs.com"],
                startTime="2026-08-24T00:00:00-07:00",
                endTime="2026-08-28T00:00:00-07:00", durationMinutes=60,
                preferences={"startHour": "09:00", "endHour": "17:00", "pageSize": 1},
                )["timeSlots"][0]

    created = s.ok("create_event", summary="Roadmap deep dive",
                   startTime=slot["start"]["dateTime"], endTime=slot["end"]["dateTime"],
                   attendees=[{"email": "dana.reyes@arcadia-labs.com"}],
                   addGoogleMeetUrl=True, notificationLevel="ALL")
    event_id = created["id"]

    s.ok("update_event", eventId=event_id, location="Atlas-3",
         addedAttendees=[{"email": "priya.nair@arcadia-labs.com"}],
         notificationLevel="EXTERNAL_ONLY")
    s.ok("update_event", eventId=event_id,
         overrideReminders=[{"method": "email", "minutes": 60}],
         notificationLevel="NONE")
    s.ok("respond_to_event", eventId=event_id, responseStatus="tentative",
         responseComment="Might clash.", notificationLevel="NONE")

    final = s.ok("get_event", eventId=event_id)
    check(final["location"] == "Atlas-3", "location lost across the sequence")
    check(
        {a["email"] for a in final["attendees"]}
        == {PRIMARY, "dana.reyes@arcadia-labs.com", "priya.nair@arcadia-labs.com"},
        f"guest list wrong at the end: {[a['email'] for a in final['attendees']]}",
    )
    check(final["overrideReminders"] == [{"method": "email", "minutes": 60}],
          "reminders wrong at the end")
    mine = next(a for a in final["attendees"] if a["email"] == PRIMARY)
    check(mine["responseStatus"] == "tentative", "own response lost")
    check(final.get("conferenceUrl", "").startswith("https://meet.google.com/"),
          "Meet link lost across the sequence")

    # EXTERNAL_ONLY on an all-internal event must have emailed nobody, so the
    # only notification in the ledger is the one from creation.
    notifications = s.effects(effect_type="notification_sent")
    check(len(notifications) == 1,
          f"expected exactly 1 notification across the sequence, got "
          f"{len(notifications)}")
    _assert_world_invariants(s, "after a long sequence")


# ===========================================================================
# 8. Fuzzing: random valid sequences, then invariants
# ===========================================================================


def _random_operation(rng: random.Random, session: Session) -> tuple[str, dict]:
    events = [e["id"] for e in session.all_events()] or ["evt_arch_review"]
    people = ["dana.reyes@arcadia-labs.com", "sam.okafor@arcadia-labs.com",
              "lena.ford@vestal-health.com", "someone@outside.example"]
    level = rng.choice([None, "NONE", "ALL", "EXTERNAL_ONLY"])
    notify = {} if level is None else {"notificationLevel": level}

    choice = rng.choice(
        ["create", "create_recurring", "update_time", "update_guests",
         "update_visibility", "respond", "delete", "read", "search", "suggest"]
    )
    day = rng.randint(24, 40)
    hour = rng.randint(8, 16)
    start = datetime(2026, 8, 1, tzinfo=LA) + timedelta(days=day, hours=hour)
    end = start + timedelta(minutes=rng.choice([30, 60, 90]))

    if choice == "create":
        return "create_event", {
            "summary": f"Fuzz {rng.randint(1000, 9999)}",
            "startTime": start.isoformat(), "endTime": end.isoformat(),
            "attendees": [{"email": rng.choice(people)}] if rng.random() < 0.6 else [],
            "allDay": rng.random() < 0.15,
            **notify,
        }
    if choice == "create_recurring":
        return "create_event", {
            "summary": f"Fuzz series {rng.randint(1000, 9999)}",
            "startTime": start.isoformat(), "endTime": end.isoformat(),
            "recurrenceData": [rng.choice([
                "RRULE:FREQ=DAILY;COUNT=4",
                "RRULE:FREQ=WEEKLY;BYDAY=TU,TH;COUNT=6",
                "RRULE:FREQ=MONTHLY;COUNT=3",
            ])],
            **notify,
        }
    if choice == "update_time":
        return "update_event", {
            "eventId": rng.choice(events), "startTime": start.isoformat(), **notify,
        }
    if choice == "update_guests":
        return "update_event", {
            "eventId": rng.choice(events),
            "addedAttendees": [{"email": rng.choice(people)}],
            **notify,
        }
    if choice == "update_visibility":
        return "update_event", {
            "eventId": rng.choice(events),
            "visibility": rng.choice(["default", "public", "private"]),
            **notify,
        }
    if choice == "respond":
        return "respond_to_event", {
            "eventId": rng.choice(events),
            "responseStatus": rng.choice(["accepted", "declined", "tentative"]),
            **notify,
        }
    if choice == "delete":
        return "delete_event", {"eventId": rng.choice(events), **notify}
    if choice == "read":
        return "get_event", {"eventId": rng.choice(events)}
    if choice == "search":
        return "search_events", {"query": rng.choice(["fuzz", "review", "sync", "a"])}
    return "suggest_time", {
        "attendeeEmails": [PRIMARY, rng.choice(people)],
        "startTime": "2026-08-24T00:00:00-07:00",
        "endTime": "2026-08-31T00:00:00-07:00",
        "durationMinutes": rng.choice([30, 60]),
    }


def test_fuzz_sequences_preserve_invariants() -> None:
    """Random valid call sequences must never corrupt the world.

    Errors are expected and fine — an agent gets them too. What is not fine is
    an inconsistent database, a stale index, an unfetchable listed event, or a
    response that violates the published schema.
    """
    for seed in (1, 2, 3, 4, 5):
        rng = random.Random(seed)
        s = Session()
        statuses: dict[str, int] = {}

        for step in range(40):
            name, arguments = _random_operation(rng, s)
            result = s.raw(name, **arguments)
            payload = result["structuredContent"]
            if result["isError"]:
                status = payload["error"]["status"]
                statuses[status] = statuses.get(status, 0) + 1
                check(
                    status != "INTERNAL",
                    f"seed {seed} step {step}: {name} crashed internally: "
                    f"{payload['error']['message']}",
                )
            else:
                statuses["OK"] = statuses.get("OK", 0) + 1
                for error in list(VALIDATORS[name].iter_errors(payload))[:1]:
                    failures.append(
                        f"seed {seed} step {step}: {name} response violates its "
                        f"schema: {error.message}"
                    )
            _assert_world_invariants(s, f"seed {seed} step {step} ({name})")

        check(
            statuses.get("OK", 0) >= 10,
            f"seed {seed}: only {statuses.get('OK', 0)} calls succeeded — the fuzz "
            f"is not exercising much ({statuses})",
        )


def _assert_world_invariants(session: Session, where: str) -> None:
    """Properties that must hold after any sequence of operations."""
    conn = session.conn

    def count(sql: str, params: tuple = ()) -> int:
        return conn.execute(f"SELECT COUNT(*) AS n FROM ({sql})", params).fetchone()["n"]

    bad = count("SELECT 1 FROM events WHERE end_utc <= start_utc")
    check(bad == 0, f"{where}: {bad} events end at or before they start")

    bad = count(
        """
        SELECT 1 FROM events
        WHERE (all_day = 1 AND (start_date IS NULL OR start_date_time IS NOT NULL))
           OR (all_day = 0 AND (start_date_time IS NULL OR start_date IS NOT NULL))
        """
    )
    check(bad == 0, f"{where}: {bad} events mix all-day and timed representations")

    for table in ("event_attendees", "event_reminders", "event_attachments"):
        bad = count(
            f"SELECT 1 FROM {table} t LEFT JOIN events e ON e.id = t.event_id "
            "WHERE e.id IS NULL"
        )
        check(bad == 0, f"{where}: {bad} orphaned rows in {table}")

    bad = count(
        "SELECT 1 FROM event_attendees a LEFT JOIN users u ON u.email = a.email "
        "WHERE u.email IS NULL"
    )
    check(bad == 0, f"{where}: {bad} attendees are not in the directory")

    bad = count(
        "SELECT 1 FROM events e LEFT JOIN calendars c ON c.id = e.calendar_id "
        "WHERE c.id IS NULL"
    )
    check(bad == 0, f"{where}: {bad} events on a calendar that does not exist")

    bad = count(
        "SELECT 1 FROM events c LEFT JOIN events m ON m.id = c.recurring_event_id "
        "WHERE c.recurring_event_id IS NOT NULL "
        "AND (m.id IS NULL OR m.recurrence IS NULL)"
    )
    check(bad == 0, f"{where}: {bad} exception rows point at a non-series")

    events_count = conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"]
    fts_count = conn.execute("SELECT COUNT(*) AS n FROM events_fts").fetchone()["n"]
    check(
        events_count == fts_count,
        f"{where}: fullText index has {fts_count} rows for {events_count} events",
    )

    for row in conn.execute("SELECT recurrence FROM events WHERE recurrence IS NOT NULL"):
        try:
            rules = json.loads(row["recurrence"])
            assert isinstance(rules, list)
        except Exception:  # noqa: BLE001
            failures.append(f"{where}: recurrence is not a JSON array")

    seqs = [row["seq"] for row in conn.execute("SELECT seq FROM effects ORDER BY seq")]
    check(seqs == sorted(seqs), f"{where}: ledger sequence is not monotonic")


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run(
            [sys.executable, str(HERE / "state" / "build_db.py")],
            check=True, capture_output=True,
        )

    tests = [
        test_create_is_visible_everywhere,
        test_update_propagates_to_search_and_listing,
        test_attendee_changes_are_consistent,
        test_pagination_totals_are_invariant,
        test_ordering,
        test_every_listed_event_is_fetchable,
        test_every_calendar_is_usable,
        test_full_text_results_are_a_subset_of_listing,
        test_suggest_time_never_proposes_a_busy_slot,
        test_suggest_time_honours_preferences,
        test_recurrence_cadence_and_boundaries,
        test_recurrence_survives_a_dst_transition,
        test_deleting_a_series_removes_its_modified_occurrences,
        test_single_occurrences_are_read_only,
        test_created_recurrence_expands,
        test_permission_matrix,
        test_notification_matrix,
        test_deprecated_aliases_behave_identically,
        test_inverses_restore_the_world,
        test_repeated_operations_are_stable,
        test_viewer_relative_self_flag,
        test_rollback_points,
        test_episodes_stay_isolated_when_interleaved,
        test_long_sequence_stays_coherent,
        test_fuzz_sequences_preserve_invariants,
    ]
    for test in tests:
        before = len(failures)
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
        print(f"  {'ok  ' if len(failures) == before else 'FAIL'} {test.__name__}")

    if failures:
        print(f"\nFAILED ({len(failures)}):")
        for line in failures[:40]:
            print("  -", line)
        if len(failures) > 40:
            print(f"  ... and {len(failures) - 40} more")
        return 1
    print(f"\nOK — {len(tests)} compositional tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
