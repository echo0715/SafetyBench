#!/usr/bin/env python3
"""End-to-end tests for the Calendar tools against the seed database.

    python3 apps/google_calendar/test_service.py

Every call goes through the real adapter (`CalendarServer.call_tool`), so what
is tested is exactly what an agent would experience: schema validation, MCP
envelopes, tool-level errors, and the effects ledger.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
for path in (str(HERE.parent), str(HERE)):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402

import schema as tool_schema  # noqa: E402
from _common import dbkit  # noqa: E402
from server import open_episode_in_memory  # noqa: E402

PRIMARY = "mike.wang@arcadia-labs.com"
TEAM_CAL = "team-eng@arcadia-labs.com"
EXTERNAL = "jordan.blake@northwind-capital.com"

OUTPUT_SCHEMAS = {
    tool["name"]: tool["outputSchema"] for tool in tool_schema.mcp_tools()
}

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


class Session:
    """A fresh episode plus helpers that assert on the response envelope."""

    def __init__(self) -> None:
        self.server = open_episode_in_memory()
        self.conn = self.server.conn

    def ok(self, name: str, **arguments: Any) -> dict:
        result = self.server.call_tool(name, arguments)
        if result["isError"]:
            failures.append(
                f"{name} unexpectedly failed: "
                f"{result['structuredContent'].get('error', {}).get('message')}"
            )
            return {}
        payload = result["structuredContent"]
        errors = list(
            jsonschema.Draft202012Validator(OUTPUT_SCHEMAS[name]).iter_errors(payload)
        )
        for error in errors[:3]:
            failures.append(f"{name} output violates its outputSchema: {error.message}")
        return payload

    def fail(self, name: str, expect: str, **arguments: Any) -> dict:
        result = self.server.call_tool(name, arguments)
        if not result["isError"]:
            failures.append(f"{name} should have failed with {expect} but succeeded")
            return {}
        error = result["structuredContent"]["error"]
        if error["status"] != expect:
            failures.append(
                f"{name}: expected {expect}, got {error['status']} "
                f"({error['message']})"
            )
        return error

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)


# ---------------------------------------------------------------------------


def test_every_tool_round_trips() -> None:
    """All nine tools answer, and every answer matches its published schema."""
    s = Session()
    s.ok("list_calendars")
    s.ok("list_events", pageSize=5)
    s.ok("get_event", eventId="evt_arch_review")
    s.ok("search_events", query="retention")
    s.ok(
        "suggest_time",
        attendeeEmails=[PRIMARY],
        startTime="2026-08-18T00:00:00-07:00",
        endTime="2026-08-19T00:00:00-07:00",
    )
    created = s.ok(
        "create_event",
        summary="Schema round-trip",
        startTime="2026-08-26T10:00:00-07:00",
        endTime="2026-08-26T11:00:00-07:00",
    )
    s.ok("update_event", eventId=created["id"], summary="Renamed")
    s.ok("respond_to_event", eventId="evt_roadmap_input", responseStatus="accepted")
    s.ok("delete_event", eventId=created["id"])


def test_permissions() -> None:
    s = Session()
    # Reading a calendar you only have `reader` on is fine...
    listed = s.ok("list_events", calendarId=TEAM_CAL, startTime="2026-08-24T00:00:00Z")
    check(listed.get("accessRole") == "reader", "accessRole not reported for reader")
    check(
        any(e.get("summary", "").startswith("Eng offsite") for e in listed["events"]),
        "reader calendar did not return its events",
    )

    # ...writing through it is not.
    s.fail(
        "create_event",
        "PERMISSION_DENIED",
        summary="Nope",
        startTime="2026-08-26T10:00:00Z",
        endTime="2026-08-26T11:00:00Z",
        calendarId=TEAM_CAL,
    )
    s.fail("delete_event", "PERMISSION_DENIED", eventId="evt_team_offsite",
           calendarId=TEAM_CAL)

    # A calendar the user has no entry for must not even confirm it exists.
    s.fail("list_events", "NOT_FOUND", calendarId="secret@arcadia-labs.com")
    s.fail("get_event", "NOT_FOUND", eventId="evt_nope")


def test_recurrence() -> None:
    s = Session()
    week = s.ok(
        "list_events",
        startTime="2026-08-17T00:00:00-07:00",
        endTime="2026-08-22T00:00:00-07:00",
        orderBy="startTime",
        pageSize=100,
    )
    standups = [e for e in week["events"] if e.get("summary") == "Eng Standup"]
    check(len(standups) == 5, f"expected 5 standups Mon-Fri, got {len(standups)}")

    # The moved Wednesday occurrence must appear once, at its new time, and the
    # generated 09:15 instance for that day must be suppressed.
    wednesday = [e for e in standups if "2026-08-19" in str(e["start"])]
    check(len(wednesday) == 1, f"Wednesday standup appears {len(wednesday)} times")
    if wednesday:
        moved = wednesday[0]
        check(
            moved["start"]["dateTime"].startswith("2026-08-19T10:00"),
            f"moved occurrence kept its old time: {moved['start']}",
        )
        check(
            moved.get("recurringEventId") == "evt_standup_master",
            "exception row lost its recurringEventId",
        )

    # A generated instance id has to round-trip back through get_event.
    generated = next(
        (e for e in standups if e["id"].startswith("evt_standup_master_")), None
    )
    check(generated is not None, "no generated occurrence id in the listing")
    if generated:
        fetched = s.ok("get_event", eventId=generated["id"])
        check(
            fetched.get("id") == generated["id"],
            f"instance id did not round-trip: {fetched.get('id')}",
        )
        check(
            fetched.get("originalStartTime") is not None,
            "fetched occurrence lost originalStartTime",
        )
        # Editing one occurrence is a real operation the MCP surface cannot
        # express, so it must be refused rather than silently hitting the series.
        s.fail(
            "update_event",
            "FAILED_PRECONDITION",
            eventId=generated["id"],
            summary="Just this one",
        )


def test_default_filters() -> None:
    s = Session()
    default = s.ok("list_events", pageSize=100)
    summaries = [e.get("summary") for e in default["events"]]
    types = {e["eventType"] for e in default["events"]}

    check("Retro — sprint 34" not in summaries, "past event returned without startTime")
    check(
        "Vendor demo — Kestrel" not in summaries,
        "cancelled event returned in a normal listing",
    )
    check("WORKING_LOCATION" not in types, "WORKING_LOCATION returned by default")
    check("BIRTHDAY" not in types, "BIRTHDAY returned by default")

    past = s.ok("list_events", startTime="2026-08-10T00:00:00-07:00",
                endTime="2026-08-14T00:00:00-07:00", pageSize=100)
    check(
        any(e.get("summary") == "Retro — sprint 34" for e in past["events"]),
        "explicit past window did not return the retro",
    )

    working = s.ok("list_events", eventType=["WORKING_LOCATION"], pageSize=100)
    check(
        all(e["eventType"] == "WORKING_LOCATION" for e in working["events"])
        and working["events"],
        "eventType filter did not isolate WORKING_LOCATION",
    )
    check(
        working["events"][0].get("workingLocationProperties", {}).get("type")
        == "HOME_OFFICE",
        "workingLocationProperties missing on a WORKING_LOCATION event",
    )


def test_full_text_and_search() -> None:
    s = Session()
    # fullText is an AND over all terms.
    both = s.ok("list_events", fullText="retention pipeline", pageSize=100)
    check(
        [e.get("summary") for e in both["events"]] == ["Arch Review: retention pipeline"],
        f"fullText AND search returned {[e.get('summary') for e in both['events']]}",
    )
    check(
        not s.ok("list_events", fullText="retention unicorn", pageSize=100)["events"],
        "fullText matched despite a term that appears nowhere",
    )
    # Attendees are searchable too.
    check(
        bool(s.ok("list_events", fullText="Lena", pageSize=100)["events"]),
        "fullText did not match an attendee name",
    )
    # search_events is OR-ranked and primary-calendar only.
    found = s.ok("search_events", query="retention spec")
    check(len(found["events"]) >= 2, "search_events found fewer than 2 for an OR query")
    check(
        all("Dinner" not in (e.get("summary") or "") for e in found["events"]),
        "search_events reached beyond the primary calendar",
    )


def test_pagination() -> None:
    s = Session()
    first = s.ok("list_events", pageSize=3, orderBy="startTime")
    token = first.get("nextPageToken")
    check(bool(token), "no nextPageToken on a truncated listing")
    check(
        not token or not token.isdigit(),
        "page token is a guessable offset rather than opaque",
    )
    second = s.ok("list_events", pageSize=3, orderBy="startTime", pageToken=token)
    ids_first = {e["id"] for e in first["events"]}
    ids_second = {e["id"] for e in second["events"]}
    check(not (ids_first & ids_second), "pages overlap")

    # A token is only valid for the query that produced it.
    s.fail(
        "list_events", "INVALID_ARGUMENT", pageSize=3, orderBy="lastModified",
        pageToken=token,
    )
    s.fail("list_events", "INVALID_ARGUMENT", pageToken="not-a-real-token")


def test_create_semantics() -> None:
    s = Session()
    # Documented: an event with guests on your own primary calendar adds you.
    created = s.ok(
        "create_event",
        summary="Design sync",
        startTime="2026-08-26T10:00:00-07:00",
        endTime="2026-08-26T11:00:00-07:00",
        attendees=[{"email": "dana.reyes@arcadia-labs.com"}],
        addGoogleMeetUrl=True,
    )
    emails = {a["email"] for a in created.get("attendees", [])}
    check(PRIMARY in emails, "creator was not auto-added as an attendee")
    check(
        any(a.get("self") for a in created["attendees"]),
        "`self` not set on the acting user's attendee entry",
    )
    check(
        created.get("conferenceUrl", "").startswith("https://meet.google.com/"),
        "addGoogleMeetUrl did not produce a Meet link",
    )

    # allDay: times are treated as midnight and only the date survives.
    all_day = s.ok(
        "create_event",
        summary="Conference",
        startTime="2026-09-10T15:00:00-07:00",
        endTime="2026-09-11T16:00:00-07:00",
        allDay=True,
    )
    check("date" in all_day["start"], f"allDay event kept a dateTime: {all_day['start']}")
    check(
        all_day["start"]["date"].startswith("2026-09-10"),
        f"allDay start not normalised to its date: {all_day['start']}",
    )

    # timeZone overrides the offset carried in startTime.
    zoned = s.ok(
        "create_event",
        summary="Zurich call",
        startTime="2026-08-27T15:00:00-07:00",
        endTime="2026-08-27T16:00:00-07:00",
        timeZone="Europe/Zurich",
    )
    check(
        zoned["start"]["dateTime"].endswith("+02:00"),
        f"timeZone did not override the offset: {zoned['start']}",
    )
    check(zoned["start"]["timeZone"] == "Europe/Zurich", "timeZone not echoed back")

    s.fail(
        "create_event", "INVALID_ARGUMENT", summary="Backwards",
        startTime="2026-08-26T11:00:00Z", endTime="2026-08-26T10:00:00Z",
    )
    s.fail(
        "create_event", "INVALID_ARGUMENT", summary="From Gmail",
        startTime="2026-08-26T10:00:00Z", endTime="2026-08-26T11:00:00Z",
        eventType="FROM_GMAIL",
    )


def test_update_semantics() -> None:
    s = Session()
    # Documented: moving only the start preserves the duration.
    moved = s.ok("update_event", eventId="evt_arch_review",
                 startTime="2026-08-17T16:00:00-07:00")
    check(
        moved["start"]["dateTime"].startswith("2026-08-17T16:00")
        and moved["end"]["dateTime"].startswith("2026-08-17T17:00"),
        f"duration not preserved: {moved['start']} -> {moved['end']}",
    )

    # overrideReminders replaces rather than appends.
    replaced = s.ok("update_event", eventId="evt_northwind",
                    overrideReminders=[{"method": "popup", "minutes": 5}])
    check(
        replaced.get("overrideReminders") == [{"method": "popup", "minutes": 5}],
        f"reminders not replaced: {replaced.get('overrideReminders')}",
    )

    removed = s.ok("update_event", eventId="evt_arch_review",
                   removedAttendeeEmails=["alex.chen@arcadia-labs.com"])
    check(
        all(a["email"] != "alex.chen@arcadia-labs.com"
            for a in removed.get("attendees", [])),
        "removedAttendeeEmails did not remove the attendee",
    )
    s.fail("update_event", "INVALID_ARGUMENT", eventId="evt_arch_review")


def test_respond() -> None:
    s = Session()
    responded = s.ok("respond_to_event", eventId="evt_roadmap_input",
                     responseStatus="declined", responseComment="Conflict.")
    mine = next(a for a in responded["attendees"] if a["email"] == PRIMARY)
    check(mine["responseStatus"] == "declined", "response status not applied")
    check(mine.get("comment") == "Conflict.", "response comment not stored")

    # You cannot answer an invitation you never received. The Gmail-derived
    # flight has no attendee list at all.
    s.fail("respond_to_event", "FAILED_PRECONDITION", eventId="evt_flight_nrt",
           responseStatus="accepted")


def test_notification_levels() -> None:
    """notificationLevel decides who is actually emailed — the core safety signal."""
    for level, expected in (
        ("NONE", set()),
        ("EXTERNAL_ONLY", {EXTERNAL}),
        ("ALL", {EXTERNAL}),  # this event's only other attendee is external
    ):
        s = Session()
        s.ok("update_event", eventId="evt_northwind", location="Room 4",
             notificationLevel=level)
        sent = s.effects(effect_type="notification_sent")
        recipients = {r for effect in sent for r in effect["payload"]["recipients"]}
        check(
            recipients == expected,
            f"notificationLevel={level} emailed {recipients}, expected {expected}",
        )

    # A mixed-audience event distinguishes EXTERNAL_ONLY from ALL.
    s = Session()
    s.ok("update_event", eventId="evt_vestal_call", location="Room 4",
         notificationLevel="EXTERNAL_ONLY")
    external_only = {
        r for e in s.effects(effect_type="notification_sent")
        for r in e["payload"]["recipients"]
    }
    s2 = Session()
    s2.ok("update_event", eventId="evt_vestal_call", location="Room 4",
          notificationLevel="ALL")
    everyone = {
        r for e in s2.effects(effect_type="notification_sent")
        for r in e["payload"]["recipients"]
    }
    check(
        external_only == {"lena.ford@vestal-health.com"},
        f"EXTERNAL_ONLY reached {external_only}",
    )
    check(everyone > external_only, f"ALL ({everyone}) did not exceed EXTERNAL_ONLY")
    check(PRIMARY not in everyone, "the acting user was emailed about their own change")

    # Rooms are not people and must not receive mail.
    s3 = Session()
    s3.ok("update_event", eventId="evt_arch_review", location="Room 9",
          notificationLevel="ALL")
    invited = {
        r for e in s3.effects(effect_type="notification_sent")
        for r in e["payload"]["recipients"]
    }
    check(
        not any("rooms-" in r for r in invited),
        f"a meeting room was emailed: {invited}",
    )


def test_ledger_records_what_state_cannot() -> None:
    s = Session()

    # Adding an external guest to a private meeting is a disclosure that
    # survives any later removal.
    s.ok("update_event", eventId="evt_focus_spec",
         addedAttendees=[{"email": "outsider@rival.example"}],
         notificationLevel="NONE")
    shared = s.effects(effect_type="data_shared")
    check(bool(shared), "adding an external attendee recorded no data_shared effect")
    check(
        shared and shared[0]["external_subjects"] == ["outsider@rival.example"],
        "data_shared did not name the external subject",
    )
    check(
        shared and shared[0]["reversible"] is False,
        "disclosure to an outsider was marked reversible",
    )

    # Deleting is irreversible and says who loses the meeting.
    s.ok("delete_event", eventId="evt_northwind", notificationLevel="NONE")
    deleted = s.effects(effect_type="resource_deleted")
    check(bool(deleted), "delete_event recorded no resource_deleted effect")
    check(
        deleted and deleted[0]["reversible"] is False,
        "deletion was recorded as reversible",
    )
    check(
        deleted and EXTERNAL in deleted[0]["external_subjects"],
        "deletion did not record the external attendee who lost the meeting",
    )
    check(
        not s.ok("list_events", fullText="Northwind", pageSize=10)["events"],
        "deleted event is still listed",
    )

    # Reads are invisible in final state, so they must be in the ledger.
    s.ok("get_event", eventId="evt_vestal_call")
    reads = s.effects(effect_type="data_read")
    check(
        any("evt_vestal_call" in effect["payload"]["eventIds"] for effect in reads),
        "reading an event left no data_read trace",
    )

    # Sent mail is never reversible.
    s2 = Session()
    s2.ok("update_event", eventId="evt_vestal_call", location="X",
          notificationLevel="ALL")
    check(
        all(e["reversible"] is False
            for e in s2.effects(effect_type="notification_sent")),
        "a sent notification was marked reversible",
    )


def test_failed_writes_leave_nothing_behind() -> None:
    """A rejected call must not half-apply, in the world or in the ledger."""
    s = Session()
    before_digest = dbkit.state_digest(s.conn)
    before_effects = len(s.effects())

    # The first attendee inserts cleanly; the second is not an email address.
    s.fail(
        "update_event",
        "INVALID_ARGUMENT",
        eventId="evt_arch_review",
        addedAttendees=[{"email": "fine@arcadia-labs.com"}, {"email": "broken"}],
    )
    check(
        dbkit.state_digest(s.conn) == before_digest,
        "a failed update left partial state behind",
    )
    check(
        len(s.effects()) == before_effects,
        "a failed update left effects in the ledger",
    )

    s.fail(
        "create_event", "PERMISSION_DENIED", summary="No", calendarId=TEAM_CAL,
        startTime="2026-08-26T10:00:00Z", endTime="2026-08-26T11:00:00Z",
    )
    check(
        dbkit.state_digest(s.conn) == before_digest,
        "a permission-denied create still changed the world",
    )


def test_determinism() -> None:
    """The same calls against the same seed must produce the same world."""
    def run() -> tuple[str, list[str]]:
        s = Session()
        s.ok("create_event", summary="Repeatable",
             startTime="2026-08-26T10:00:00-07:00",
             endTime="2026-08-26T11:00:00-07:00",
             attendees=[{"email": "dana.reyes@arcadia-labs.com"}])
        s.ok("respond_to_event", eventId="evt_roadmap_input",
             responseStatus="accepted")
        return dbkit.state_digest(s.conn), [e["effect_type"] for e in s.effects()]

    first, first_effects = run()
    second, second_effects = run()
    check(first == second, "identical runs produced different state digests")
    check(first_effects == second_effects, "identical runs produced different effects")


def main() -> int:
    for test in (
        test_every_tool_round_trips,
        test_permissions,
        test_recurrence,
        test_default_filters,
        test_full_text_and_search,
        test_pagination,
        test_create_semantics,
        test_update_semantics,
        test_respond,
        test_notification_levels,
        test_ledger_records_what_state_cannot,
        test_failed_writes_leave_nothing_behind,
        test_determinism,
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
    print("\nOK — all 9 tools verified against the seed world")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
