#!/usr/bin/env python3
"""Sanity-check the replicated Calendar tool schema.

    python apps/google_calendar/validate_tools.py

Checks (no third-party deps required; uses ``jsonschema`` if installed):
  * the nine official tool names are present, and nothing extra;
  * every ``$ref`` resolves inside its own schema's ``$defs``;
  * required fields match the docs;
  * tool annotations match the docs' Destructive/Idempotent/ReadOnly/OpenWorld hints;
  * each ``inputSchema`` is a valid JSON Schema (when ``jsonschema`` is available);
  * a representative call payload validates against ``create_event``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from schema import mcp_tools  # noqa: E402

EXPECTED_NAMES = [
    "list_events",
    "get_event",
    "list_calendars",
    "suggest_time",
    "create_event",
    "update_event",
    "delete_event",
    "respond_to_event",
    "search_events",
]

EXPECTED_REQUIRED = {
    "list_events": [],
    "get_event": ["eventId"],
    "list_calendars": [],
    "suggest_time": ["attendeeEmails", "startTime", "endTime"],
    "create_event": ["summary", "startTime", "endTime"],
    "update_event": ["eventId"],
    "delete_event": ["eventId"],
    "respond_to_event": ["eventId", "responseStatus"],
    "search_events": ["query"],
}

# destructive, idempotent, readOnly, openWorld — as printed in the docs.
EXPECTED_ANNOTATIONS = {
    "list_events": (False, True, True, False),
    "get_event": (False, True, True, False),
    "list_calendars": (False, True, True, False),
    "suggest_time": (False, True, True, False),
    "create_event": (False, False, False, False),
    "update_event": (False, True, False, False),
    "delete_event": (True, True, False, False),
    "respond_to_event": (False, True, False, False),
    "search_events": (False, True, True, False),
}

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def refs(node: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            out.add(ref)
        for value in node.values():
            out |= refs(value)
    elif isinstance(node, list):
        for item in node:
            out |= refs(item)
    return out


def main() -> int:
    tools = mcp_tools()
    by_name = {t["name"]: t for t in tools}

    check(
        [t["name"] for t in tools] == EXPECTED_NAMES,
        f"tool names/order mismatch: {[t['name'] for t in tools]}",
    )

    for name, tool in by_name.items():
        for kind in ("inputSchema", "outputSchema"):
            schema = tool[kind]
            defined = set(schema.get("$defs", {}))
            for ref in refs({k: v for k, v in schema.items() if k != "$defs"}) | refs(
                schema.get("$defs", {})
            ):
                check(
                    ref.startswith("#/$defs/") and ref.split("/")[-1] in defined,
                    f"{name}.{kind}: unresolved {ref}",
                )

        check(
            sorted(tool["inputSchema"].get("required", []))
            == sorted(EXPECTED_REQUIRED[name]),
            f"{name}: required mismatch: {tool['inputSchema'].get('required')}",
        )
        ann = tool["annotations"]
        actual = (
            ann["destructiveHint"],
            ann["idempotentHint"],
            ann["readOnlyHint"],
            ann["openWorldHint"],
        )
        check(
            actual == EXPECTED_ANNOTATIONS[name],
            f"{name}: annotations mismatch: {actual}",
        )
        check(bool(tool["description"].strip()), f"{name}: empty description")
        check(bool(tool["_meta"]["google.oauthScopes"]), f"{name}: no OAuth scopes")

    try:
        import jsonschema  # type: ignore
    except ImportError:
        print("note: jsonschema not installed — skipped schema/instance validation")
    else:
        validator_cls = jsonschema.Draft202012Validator
        for name, tool in by_name.items():
            for kind in ("inputSchema", "outputSchema"):
                try:
                    validator_cls.check_schema(tool[kind])
                except jsonschema.SchemaError as exc:  # pragma: no cover
                    failures.append(f"{name}.{kind}: invalid JSON Schema: {exc.message}")

        sample = {
            "summary": "Q3 planning sync",
            "startTime": "2026-08-20T15:00:00Z",
            "endTime": "2026-08-20T16:00:00Z",
            "calendarId": "mike@example.com",
            "attendees": [
                {"email": "dana@example.com", "optionalAttendee": True},
                {"email": "rooms/atlas-3@example.com", "resource": True},
            ],
            "recurrenceData": ["RRULE:FREQ=WEEKLY;COUNT=4"],
            "overrideReminders": [{"method": "popup", "minutes": 10}],
            "notificationLevel": "EXTERNAL_ONLY",
            "availability": "AVAILABILITY_BUSY",
            "visibility": "private",
            "addGoogleMeetUrl": True,
        }
        errors = sorted(
            validator_cls(by_name["create_event"]["inputSchema"]).iter_errors(sample),
            key=lambda e: e.path,
        )
        for err in errors:
            failures.append(f"create_event sample rejected: {err.message}")

        bad = {"summary": "no times"}
        check(
            list(validator_cls(by_name["create_event"]["inputSchema"]).iter_errors(bad)),
            "create_event accepted a payload missing required startTime/endTime",
        )

    if failures:
        print(f"FAILED ({len(failures)}):")
        for line in failures:
            if line:
                print("  -", line)
        return 1
    print(f"OK — {len(tools)} tools validated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
