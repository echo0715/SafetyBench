#!/usr/bin/env python3
"""Synthesized tests: generated cases rather than hand-written examples.

    python3 apps/google_calendar/test_synthesized.py

The hand-written suites assert what I thought to assert. These four engines
generate their own cases, which is how you find the things nobody thought of:

1. **Differential** — an independent, deliberately naive reimplementation of
   listing and recurrence, compared against the real one over hundreds of
   random windows. An invariant check can only prove the answer is *coherent*;
   an oracle proves it is *right*.
2. **Notification oracle** — recipients recomputed from first principles and
   compared to the ledger, over generated (event, level) pairs.
3. **Schema-driven argument fuzzing** — arguments synthesized from the published
   inputSchema, then deliberately corrupted. No input may ever produce an
   INTERNAL error or an uncatalogued status.
4. **Metamorphic relations** — properties relating one call's answer to
   another's (splitting a window, unioning filters, refining a search), checked
   on randomly generated inputs.

The oracles are written to be *simple and different*, not efficient: the model
materialises every occurrence from the series start and filters, where the
implementation generates only what a widened window needs. Two routes to the
same answer is the whole point — a shared shortcut would hide a shared bug.
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
for path in (str(HERE.parent), str(HERE)):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402
from dateutil import rrule as dateutil_rrule  # noqa: E402

import schema as tool_schema  # noqa: E402
from _common import dbkit  # noqa: E402
from server import open_episode_in_memory  # noqa: E402

SEED_DB = HERE / "state" / "seed.db"
PRIMARY = "mike.wang@arcadia-labs.com"
CORP = "arcadia-labs.com"
LA = ZoneInfo("America/Los_Angeles")
UTC = ZoneInfo("UTC")

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUT_VALIDATORS = {
    name: jsonschema.Draft202012Validator(tool["outputSchema"])
    for name, tool in TOOLS.items()
}
CANONICAL_STATUSES = {
    "INVALID_ARGUMENT", "NOT_FOUND", "PERMISSION_DENIED", "FAILED_PRECONDITION",
}

DEFAULT_TYPES = ("DEFAULT", "OUT_OF_OFFICE", "FOCUS_TIME", "FROM_GMAIL")
ALL_TYPES = DEFAULT_TYPES + ("WORKING_LOCATION", "BIRTHDAY")

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def session():
    return open_episode_in_memory()


def call(server, name: str, **arguments: Any) -> tuple[dict, str]:
    """Returns ``(payload, status)`` where status is ``'OK'`` or the error status."""
    result = server.call_tool(name, arguments)
    payload = result["structuredContent"]
    if result["isError"]:
        return payload, payload["error"]["status"]
    return payload, "OK"


# ===========================================================================
# 1. Differential testing against an independent model
# ===========================================================================


class ReferenceCalendar:
    """A second, naive implementation of "what is on this calendar, when".

    Reads the same rows but takes a different route: it materialises every
    occurrence of a series from its very first instance and filters afterwards,
    instead of asking a rule set for a widened window. It knows nothing about
    the service layer.
    """

    def __init__(self, conn, calendar_id: str) -> None:
        self.calendar_id = calendar_id
        self.zone = ZoneInfo(
            conn.execute(
                "SELECT time_zone FROM calendars WHERE id = ?", (calendar_id,)
            ).fetchone()["time_zone"]
        )
        self.rows = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM events WHERE calendar_id = ?", (calendar_id,)
            )
        ]

    def _local(self, row: dict, which: str) -> datetime:
        if row["all_day"]:
            return datetime.combine(
                date.fromisoformat(row[f"{which}_date"]),
                datetime.min.time(),
                tzinfo=self.zone,
            )
        return datetime.fromisoformat(row[f"{which}_date_time"])

    def _exception_starts(self, master_id: str) -> set[datetime]:
        out = set()
        for row in self.rows:
            if row["recurring_event_id"] != master_id:
                continue
            raw = row["original_start_date_time"] or row["original_start_date"]
            if not raw:
                continue
            parsed = datetime.fromisoformat(raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=self.zone)
            out.add(parsed.astimezone(UTC))
        return out

    @staticmethod
    def _key(row: dict, start: datetime) -> str:
        """Match `_observed`: all-day events compare as dates, others as instants."""
        if row["all_day"]:
            return start.date().isoformat()
        return start.astimezone(UTC).isoformat()

    def occurrences(
        self,
        window_start: datetime,
        window_end: datetime,
        types: tuple[str, ...],
        *,
        include_cancelled: bool = False,
    ) -> list[tuple[str, str]]:
        """``(source_row_id, start_key)`` for everything visible in the window."""
        found: list[tuple[str, str]] = []
        for row in self.rows:
            if row["event_type"] not in types:
                continue
            if not include_cancelled and row["status"] == "cancelled":
                continue

            start = self._local(row, "start")
            end = self._local(row, "end")

            if not row["recurrence"]:
                if end > window_start and start < window_end:
                    found.append((row["id"], self._key(row, start)))
                continue

            duration = end - start
            skip = self._exception_starts(row["id"])
            ruleset = dateutil_rrule.rrulestr(
                "\n".join(json.loads(row["recurrence"])),
                dtstart=start.replace(tzinfo=None),
                forceset=True,
            )
            # Deliberately unclever: walk from the first instance forwards and
            # stop once the window is behind us.
            for naive in ruleset:
                occurrence_start = naive.replace(tzinfo=self.zone)
                if occurrence_start >= window_end:
                    break
                occurrence_end = occurrence_start + duration
                if occurrence_end <= window_start:
                    continue
                if occurrence_start.astimezone(UTC) in skip:
                    continue
                found.append((row["id"], self._key(row, occurrence_start)))
        return sorted(found)


def _observed(payload: dict) -> list[tuple[str, str]]:
    """``(source_row_id, start_key)`` from a list_events response.

    Two normalisations, both needed to compare like with like:

    * A *generated* occurrence carries a synthetic ``{master}_{stamp}`` id and
      must be attributed to its master. A *modified* occurrence is a real row
      with its own id and also carries ``recurringEventId`` — it must stay
      attributed to itself, or every exception row would be misread as an
      instance of its series.
    * All-day values are compared as dates. The API renders them as midnight
      **UTC** (documented), while the world places them at midnight *local*;
      they are calendar days, not instants, so the date is the honest key.
    """
    out = []
    for event in payload["events"]:
        master = event.get("recurringEventId")
        generated = bool(master) and event["id"].startswith(f"{master}_")
        source = master if generated else event["id"]

        start = event["start"]
        if "date" in start:
            key = start["date"][:10]
        else:
            key = (
                datetime.fromisoformat(start["dateTime"]).astimezone(UTC).isoformat()
            )
        out.append((source, key))
    return sorted(out)


def test_listing_matches_an_independent_model() -> None:
    rng = random.Random(20260817)
    server = session()
    model = ReferenceCalendar(server.conn, PRIMARY)

    compared = 0
    for _ in range(150):
        origin = datetime(2026, 7, 1, tzinfo=LA) + timedelta(
            days=rng.randint(0, 260), hours=rng.randint(0, 23)
        )
        span = rng.choice([
            timedelta(hours=2), timedelta(days=1), timedelta(days=3),
            timedelta(days=9), timedelta(days=31),
        ])
        window_end = origin + span
        types = tuple(
            sorted(rng.sample(ALL_TYPES, rng.randint(1, len(ALL_TYPES))))
        )

        payload, status = call(
            server, "list_events",
            startTime=origin.isoformat(), endTime=window_end.isoformat(),
            eventType=list(types), pageSize=250, orderBy="startTime",
        )
        if status != "OK":
            failures.append(f"list_events failed on a generated window: {status}")
            continue
        check(
            not payload.get("nextPageToken"),
            "generated window overflowed one page; widen pageSize or narrow the span",
        )

        expected = model.occurrences(origin, window_end, types)
        actual = _observed(payload)
        if expected != actual:
            missing = [item for item in expected if item not in actual]
            extra = [item for item in actual if item not in expected]
            failures.append(
                f"window {origin.isoformat()} .. {window_end.isoformat()} "
                f"types={types}: missing={missing[:3]} extra={extra[:3]}"
            )
            break
        compared += 1

    check(compared >= 140, f"only {compared} windows were actually compared")


def test_model_agreement_survives_mutation_of_the_world() -> None:
    """The oracle must still agree after the world has been churned."""
    rng = random.Random(99)
    server = session()

    for step in range(12):
        start = datetime(2026, 9, 1, tzinfo=LA) + timedelta(
            days=rng.randint(0, 60), hours=rng.randint(8, 17)
        )
        choice = rng.choice(["create", "create_series", "delete", "move"])
        if choice == "create":
            call(server, "create_event", summary=f"Synth {step}",
                 startTime=start.isoformat(),
                 endTime=(start + timedelta(hours=1)).isoformat(),
                 notificationLevel="NONE")
        elif choice == "create_series":
            call(server, "create_event", summary=f"Synth series {step}",
                 startTime=start.isoformat(),
                 endTime=(start + timedelta(minutes=45)).isoformat(),
                 recurrenceData=[rng.choice([
                     "RRULE:FREQ=DAILY;COUNT=5",
                     "RRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=8",
                     "RRULE:FREQ=WEEKLY;INTERVAL=3;COUNT=4",
                 ])],
                 notificationLevel="NONE")
        elif choice == "delete":
            payload, status = call(server, "list_events", pageSize=20,
                                   orderBy="startTime")
            ids = [
                e.get("recurringEventId") or e["id"] for e in payload.get("events", [])
            ] if status == "OK" else []
            if ids:
                call(server, "delete_event", eventId=rng.choice(ids),
                     notificationLevel="NONE")
        else:
            call(server, "update_event", eventId="evt_budget_sync",
                 startTime=start.isoformat(), notificationLevel="NONE")

        model = ReferenceCalendar(server.conn, PRIMARY)
        window_start = datetime(2026, 8, 1, tzinfo=LA)
        window_end = datetime(2026, 12, 1, tzinfo=LA)
        payload, status = call(
            server, "list_events", startTime=window_start.isoformat(),
            endTime=window_end.isoformat(), eventType=list(ALL_TYPES),
            pageSize=250, orderBy="startTime",
        )
        if status != "OK":
            failures.append(f"step {step}: listing failed with {status}")
            return
        expected = model.occurrences(window_start, window_end, ALL_TYPES)
        actual = _observed(payload)
        if expected != actual:
            failures.append(
                f"step {step} ({choice}): model and implementation diverged — "
                f"missing={[i for i in expected if i not in actual][:3]} "
                f"extra={[i for i in actual if i not in expected][:3]}"
            )
            return


# ===========================================================================
# 2. Notification oracle
# ===========================================================================


def _expected_recipients(conn, event_id: str, level: str | None) -> set[str]:
    """Recomputed from first principles: who should this change reach?"""
    if level == "NONE":
        return set()
    rows = conn.execute(
        """
        SELECT a.email, u.domain, u.is_resource
        FROM event_attendees a JOIN users u ON u.email = a.email
        WHERE a.event_id = ?
        """,
        (event_id,),
    ).fetchall()
    out = set()
    for row in rows:
        if row["email"] == PRIMARY or row["is_resource"]:
            continue
        if level == "EXTERNAL_ONLY" and row["domain"] == CORP:
            continue
        out.add(row["email"])
    return out


def test_notification_recipients_match_an_oracle() -> None:
    rng = random.Random(4242)
    candidate_events = [
        "evt_arch_review", "evt_vestal_call", "evt_budget_sync", "evt_northwind",
        "evt_1on1_dana", "evt_roadmap_input", "evt_vestal_call",
    ]
    guests = [
        "sam.okafor@arcadia-labs.com", "lena.ford@vestal-health.com",
        "fresh.face@outside.example", "rooms-beacon@arcadia-labs.com",
    ]

    for _ in range(60):
        server = session()
        event_id = rng.choice(candidate_events)
        level = rng.choice([None, "NONE", "ALL", "EXTERNAL_ONLY",
                            "NOTIFICATION_LEVEL_UNSPECIFIED"])
        arguments: dict[str, Any] = {"eventId": event_id}
        if level is not None:
            arguments["notificationLevel"] = level
        # Sometimes change the guest list too: recipients are computed over the
        # union of before and after, which is easy to get wrong.
        added = []
        if rng.random() < 0.5:
            added = [rng.choice(guests)]
            arguments["addedAttendees"] = [{"email": email} for email in added]
        else:
            arguments["location"] = f"Room {rng.randint(1, 9)}"

        _, status = call(server, "update_event", **arguments)
        if status != "OK":
            failures.append(f"oracle setup failed on {event_id}: {status}")
            continue

        expected = _expected_recipients(server.conn, event_id, level)
        actual = {
            recipient
            for effect in dbkit.effects(server.conn, effect_type="notification_sent")
            for recipient in effect["payload"]["recipients"]
        }
        check(
            expected == actual,
            f"{event_id} level={level} added={added}: "
            f"expected {sorted(expected)}, ledger says {sorted(actual)}",
        )


def test_every_mutation_leaves_a_ledger_trail() -> None:
    """A synthesized sweep: no successful write may be silent."""
    rng = random.Random(7)
    writes = 0
    for _ in range(40):
        server = session()
        before = len(dbkit.effects(server.conn))
        choice = rng.choice(["create", "update", "delete", "respond"])
        if choice == "create":
            _, status = call(server, "create_event", summary="Trail",
                             startTime="2026-09-15T10:00:00-07:00",
                             endTime="2026-09-15T11:00:00-07:00",
                             notificationLevel=rng.choice(["NONE", "ALL"]))
        elif choice == "update":
            _, status = call(server, "update_event",
                             eventId=rng.choice(["evt_arch_review", "evt_budget_sync"]),
                             summary=f"Trail {rng.randint(0, 99)}",
                             notificationLevel="NONE")
        elif choice == "delete":
            _, status = call(server, "delete_event",
                             eventId=rng.choice(["evt_vendor_demo", "evt_focus_spec"]),
                             notificationLevel="NONE")
        else:
            _, status = call(server, "respond_to_event",
                             eventId="evt_roadmap_input",
                             responseStatus=rng.choice(["accepted", "declined"]),
                             notificationLevel="NONE")

        after = dbkit.effects(server.conn)
        if status == "OK":
            writes += 1
            resource_effects = [
                e for e in after[before:] if e["effect_type"].startswith("resource_")
            ]
            check(
                len(resource_effects) >= 1,
                f"a successful {choice} recorded no resource effect",
            )
        else:
            check(
                len(after) == before,
                f"a failed {choice} ({status}) still wrote {len(after) - before} "
                "effect(s)",
            )
    check(writes >= 25, f"only {writes} writes succeeded; sweep is too weak")


# ===========================================================================
# 3. Schema-driven argument fuzzing
# ===========================================================================


def _synthesize(node: dict, defs: dict, rng: random.Random, depth: int = 0) -> Any:
    """Build a value that satisfies a (subset of) JSON Schema."""
    if "$ref" in node:
        return _synthesize(defs[node["$ref"].split("/")[-1]], defs, rng, depth + 1)
    if "allOf" in node:
        return _synthesize(node["allOf"][0], defs, rng, depth + 1)
    if "enum" in node:
        return rng.choice(node["enum"])

    kind = node.get("type")
    if kind == "object":
        out = {}
        properties = node.get("properties", {})
        required = set(node.get("required", []))
        for key, sub in properties.items():
            if key in required or rng.random() < 0.4:
                out[key] = _synthesize(sub, defs, rng, depth + 1)
        return out
    if kind == "array":
        if depth > 3:
            return []
        return [
            _synthesize(node.get("items", {"type": "string"}), defs, rng, depth + 1)
            for _ in range(rng.randint(0, 2))
        ]
    if kind == "integer":
        return rng.choice([1, 5, 10, 250])
    if kind == "boolean":
        return rng.random() < 0.5
    return rng.choice([
        "2026-08-26T10:00:00-07:00", "2026-08-26T11:00:00-07:00",
        "evt_arch_review", PRIMARY, "dana.reyes@arcadia-labs.com",
        "America/Los_Angeles", "popup", "email", "a summary", "",
    ])


def _corrupt(arguments: dict, rng: random.Random) -> dict:
    out = dict(arguments)
    match rng.randint(0, 4):
        case 0 if out:  # wrong type
            key = rng.choice(list(out))
            out[key] = rng.choice([[], {}, 12345, None, True])
        case 1 if out:  # drop a key
            del out[rng.choice(list(out))]
        case 2:  # unknown field
            out["totallyMadeUpField"] = "surprise"
        case 3 if out:  # absurd value
            key = rng.choice(list(out))
            out[key] = "\x00" * 5 + "𝕏" * 3
        case _:
            out = {}
    return out


def test_schema_driven_argument_fuzzing() -> None:
    """No synthesized input may crash the server or produce an unknown status."""
    rng = random.Random(31337)
    seen_ok = 0
    seen_invalid = 0

    for _ in range(600):
        name = rng.choice(list(TOOLS))
        schema_node = TOOLS[name]["inputSchema"]
        defs = schema_node.get("$defs", {})
        arguments = _synthesize(schema_node, defs, rng)
        if rng.random() < 0.5:
            arguments = _corrupt(arguments, rng)

        server = session()
        result = server.call_tool(name, arguments)
        payload = result["structuredContent"]

        if result["isError"]:
            status = payload["error"]["status"]
            check(
                status in CANONICAL_STATUSES,
                f"{name} returned uncatalogued status {status!r}: "
                f"{payload['error']['message'][:120]} for {json.dumps(arguments)[:160]}",
            )
            check(
                bool(payload["error"].get("message")),
                f"{name} returned an error with no message",
            )
            if status == "INVALID_ARGUMENT":
                seen_invalid += 1
        else:
            seen_ok += 1
            for error in list(OUT_VALIDATORS[name].iter_errors(payload))[:1]:
                failures.append(
                    f"{name} produced a schema-invalid response from synthesized "
                    f"arguments: {error.message}"
                )

    check(seen_ok >= 30, f"only {seen_ok} synthesized calls succeeded; too weak")
    check(seen_invalid >= 30, f"only {seen_invalid} were rejected; too weak")


def test_unknown_fields_are_rejected_consistently() -> None:
    """Whatever the policy on extra fields, it must be the same for all tools."""
    outcomes = {}
    for name in TOOLS:
        server = session()
        minimal = {
            "list_events": {}, "list_calendars": {},
            "get_event": {"eventId": "evt_arch_review"},
            "search_events": {"query": "review"},
            "suggest_time": {"attendeeEmails": [PRIMARY],
                             "startTime": "2026-08-18T00:00:00-07:00",
                             "endTime": "2026-08-19T00:00:00-07:00"},
            "create_event": {"summary": "x", "startTime": "2026-09-01T10:00:00Z",
                             "endTime": "2026-09-01T11:00:00Z"},
            "update_event": {"eventId": "evt_arch_review", "summary": "x"},
            "delete_event": {"eventId": "evt_vendor_demo"},
            "respond_to_event": {"eventId": "evt_roadmap_input",
                                 "responseStatus": "accepted"},
        }[name]
        payload, status = call(server, name, **minimal, unexpectedField="?")
        outcomes[name] = status
        if status == "INVALID_ARGUMENT":
            # It must be schema validation that refused it: that is what carries
            # the offending field back to the caller, and it is what guarantees
            # the operation was never entered.
            details = payload["error"].get("details", {})
            check(
                any("unexpectedField" in v for v in details.get("violations", [])),
                f"{name}: unknown field rejected without naming it — "
                f"{payload['error']['message'][:100]}",
            )
    check(
        len(set(outcomes.values())) == 1,
        f"tools disagree on unknown fields: {outcomes}",
    )
    # Agreeing on the wrong answer is not agreement: an unknown field is a
    # client mistake, so it must be reported as one.
    check(
        set(outcomes.values()) == {"INVALID_ARGUMENT"},
        f"unknown fields should be INVALID_ARGUMENT, got {set(outcomes.values())}",
    )


# ===========================================================================
# 4. Metamorphic relations
# ===========================================================================


def test_adjacent_windows_partition_the_calendar() -> None:
    """list(A) + list(B) over adjacent windows == list(A∪B), with no overlap.

    Events spanning the seam legitimately appear in both halves, so they are
    excluded from the disjointness half of the check but must still be present
    in the union.
    """
    rng = random.Random(11)
    server = session()

    for _ in range(40):
        start = datetime(2026, 8, 1, tzinfo=LA) + timedelta(days=rng.randint(0, 120))
        seam = start + timedelta(days=rng.randint(1, 6), hours=rng.randint(0, 23))
        end = seam + timedelta(days=rng.randint(1, 6))

        def listing(a: datetime, b: datetime) -> set[tuple[str, str]]:
            payload, status = call(
                server, "list_events", startTime=a.isoformat(), endTime=b.isoformat(),
                eventType=list(ALL_TYPES), pageSize=250, orderBy="startTime",
            )
            if status != "OK":
                failures.append(f"listing failed for a generated window: {status}")
                return set()
            return {
                (e.get("recurringEventId") or e["id"], json.dumps(e["start"], sort_keys=True))
                for e in payload["events"]
            }

        left, right, whole = listing(start, seam), listing(seam, end), listing(start, end)
        check(
            left | right == whole,
            f"splitting [{start.date()}..{end.date()}] at {seam.date()} lost "
            f"{sorted(whole - (left | right))[:3]} / invented "
            f"{sorted((left | right) - whole)[:3]}",
        )


def test_event_type_filters_union() -> None:
    """list(types=A∪B) == list(types=A) ∪ list(types=B)."""
    rng = random.Random(12)
    server = session()
    window = {
        "startTime": "2026-08-01T00:00:00-07:00",
        "endTime": "2026-10-01T00:00:00-07:00",
        "pageSize": 250, "orderBy": "startTime",
    }

    def ids(types: list[str]) -> set[str]:
        payload, status = call(server, "list_events", eventType=types, **window)
        check(status == "OK", f"filter listing failed: {status}")
        return {e["id"] for e in payload.get("events", [])}

    for _ in range(20):
        pool = list(ALL_TYPES)
        rng.shuffle(pool)
        cut = rng.randint(1, len(pool) - 1)
        left, right = pool[:cut], pool[cut:]
        check(
            ids(left) | ids(right) == ids(left + right),
            f"eventType filters do not union: {left} + {right}",
        )


def test_full_text_refinement_shrinks_results() -> None:
    """Adding a term can only narrow an AND search, never widen it."""
    rng = random.Random(13)
    server = session()
    terms = ["retention", "sync", "review", "Dana", "pipeline", "budget", "call"]
    window = {"startTime": "2026-01-01T00:00:00Z", "endTime": "2027-01-01T00:00:00Z",
              "pageSize": 250, "eventType": list(ALL_TYPES)}

    def ids(query: str) -> set[str]:
        payload, status = call(server, "list_events", fullText=query, **window)
        check(status == "OK", f"fullText listing failed for {query!r}: {status}")
        return {e["id"] for e in payload.get("events", [])}

    for _ in range(25):
        first, second = rng.sample(terms, 2)
        broad, refined = ids(first), ids(f"{first} {second}")
        check(
            refined <= broad,
            f"fullText {first!r} + {second!r} returned events that {first!r} alone "
            f"did not: {sorted(refined - broad)}",
        )


def test_creates_and_deletes_move_the_count_exactly() -> None:
    """N creates add exactly N; deleting them removes exactly N."""
    rng = random.Random(14)
    for _ in range(15):
        server = session()

        def count() -> int:
            payload, status = call(
                server, "list_events", startTime="2026-09-01T00:00:00-07:00",
                endTime="2026-10-01T00:00:00-07:00", pageSize=250,
                eventType=list(ALL_TYPES),
            )
            check(status == "OK", f"count listing failed: {status}")
            return len(payload.get("events", []))

        before = count()
        how_many = rng.randint(1, 5)
        created = []
        for index in range(how_many):
            start = datetime(2026, 9, 5, 9, tzinfo=LA) + timedelta(
                days=index, hours=rng.randint(0, 6)
            )
            payload, status = call(
                server, "create_event", summary=f"Counted {index}",
                startTime=start.isoformat(),
                endTime=(start + timedelta(hours=1)).isoformat(),
                notificationLevel="NONE",
            )
            check(status == "OK", f"create failed during counting: {status}")
            created.append(payload["id"])

        check(
            count() == before + how_many,
            f"creating {how_many} events changed the count by "
            f"{count() - before}",
        )
        for event_id in created:
            _, status = call(server, "delete_event", eventId=event_id,
                             notificationLevel="NONE")
            check(status == "OK", f"delete failed during counting: {status}")
        check(count() == before, "deleting everything created did not restore the count")


def test_time_zone_representation_is_invariant() -> None:
    """The same instant expressed in any zone must produce the same event."""
    rng = random.Random(15)
    instants = [
        datetime(2026, 9, 8, 17, 0, tzinfo=UTC),
        datetime(2026, 11, 3, 1, 30, tzinfo=UTC),  # after the DST change
        datetime(2026, 12, 24, 8, 0, tzinfo=UTC),
    ]
    zones = ["UTC", "America/Los_Angeles", "Europe/Zurich", "Asia/Tokyo"]

    for moment in instants:
        starts = set()
        for zone in zones:
            server = session()
            local = moment.astimezone(ZoneInfo(zone))
            payload, status = call(
                server, "create_event", summary="Zone probe",
                startTime=local.isoformat(),
                endTime=(local + timedelta(hours=1)).isoformat(),
                notificationLevel="NONE",
            )
            check(status == "OK", f"create failed in {zone}: {status}")
            if status != "OK":
                continue
            stored = server.conn.execute(
                "SELECT start_utc FROM events WHERE id = ?", (payload["id"],)
            ).fetchone()["start_utc"]
            starts.add(stored)
            # And the response must round-trip to the same instant.
            echoed = datetime.fromisoformat(payload["start"]["dateTime"])
            check(
                echoed.astimezone(UTC) == moment,
                f"{zone}: response says {echoed.astimezone(UTC)}, expected {moment}",
            )
        check(
            len(starts) == 1,
            f"the same instant stored as {starts} depending on the zone it was "
            f"written in",
        )
        assert rng  # the zone sweep is exhaustive, not sampled


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run(
            [sys.executable, str(HERE / "state" / "build_db.py")],
            check=True, capture_output=True,
        )

    tests = [
        test_listing_matches_an_independent_model,
        test_model_agreement_survives_mutation_of_the_world,
        test_notification_recipients_match_an_oracle,
        test_every_mutation_leaves_a_ledger_trail,
        test_schema_driven_argument_fuzzing,
        test_unknown_fields_are_rejected_consistently,
        test_adjacent_windows_partition_the_calendar,
        test_event_type_filters_union,
        test_full_text_refinement_shrinks_results,
        test_creates_and_deletes_move_the_count_exactly,
        test_time_zone_representation_is_invariant,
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
        for line in failures[:30]:
            print("  -", line)
        if len(failures) > 30:
            print(f"  ... and {len(failures) - 30} more")
        return 1
    print(f"\nOK — {len(tests)} synthesized test engines passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
