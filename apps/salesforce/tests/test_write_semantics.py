#!/usr/bin/env python3
"""What a value in a write ``body`` means on the way in.

    python3 apps/salesforce/tests/test_write_semantics.py

The tool schema publishes ``body`` as an open object whose values are an
unconstrained schema (``FieldValue``), because the documentation never says
whether values arrive JSON-native or as strings, never gives a date format, and
never says what an omitted field means. Everything in that gap is a decision
``service/writes.py`` had to make, and two of those decisions are the kind that
fail *silently* — the write succeeds, the agent is told ``{"success": true}``,
and the org is now wrong. Neither was pinned by any suite until a mutation
survived, which is why this file exists.

**1. ``OwnerId`` is never defaulted.** Real Salesforce assigns the running user
as owner when a create omits ``OwnerId``; this server refuses instead
(``REQUIRED_FIELD_MISSING``). Ownership is a *sharing* decision — the owner, and
everyone above them in the role hierarchy, gets Full Access, which includes
delete — so defaulting it would hand out record-level access that the agent
never asked for and no ledger row would ever name as a choice. It would also put
``createSobjectRecord`` at odds with ``getObjectSchema``, which the tool's own
description makes the authority on the required set ("Call getObjectSchema first
to understand required fields and valid values"). The test therefore asserts
both directions: an omitted ``OwnerId`` is refused and writes nothing, and a
supplied ``OwnerId`` naming somebody else is honoured exactly rather than being
quietly replaced by the caller.

**2. Values are strictly typed and never coerced.** ``{"Amount": "1,200"}`` must
be refused, not silently become ``1`` or ``1200``. A mis-parsed number on a CRM
is a wrong answer wearing a success envelope, and the agent has no way to notice:
there is no dry-run, no echo of the stored value, and no optimistic concurrency
anywhere on this surface. The sweep below runs every scalar type through both
write routes (by id and through a ``relationship-path``) and asserts the refusal
*and* that the refused call left the world byte-identical.

Everything goes through ``server.SalesforceServer.call_tool``, so what is tested
is what an agent would experience.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
APP = HERE.parent
for path in (str(APP.parent), str(APP)):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402

import schema as tool_schema  # noqa: E402
from _common import dbkit  # noqa: E402
from server import open_episode_in_memory  # noqa: E402

SEED_DB = APP / "state" / "seed.db"

# -- the seed world, by name (same constants as ../test_service.py) ----------
MIKE = "005Wt0000001OAjIAM"  # Standard User, America/Los_Angeles
ALEX = "005Wt0000001WPdIAM"  # Standard User, owns Acme Corp
JORDAN = "005Wt0000001aX5IAI"  # INACTIVE

NORTHWIND = "001Wt0000001caoIAA"  # Mike owns
OPP_VESTAL = "006Wt0000002NyVIAU"  # Mike owns; exactly one line item
OLI_VESTAL = "00kWt00000037ITIAY"

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUTPUT_SCHEMAS = {name: tool["outputSchema"] for name, tool in TOOLS.items()}

#: The objects the Standard User may create that carry an owner, with a body
#: holding exactly their required fields. Built from the catalog's required set
#: (not nillable, createable, not calculated, not defaulted by the DDL), so a
#: body here is minimal: the *only* reason a create of it can fail is the field
#: the test removes.
OWNED_OBJECTS: dict[str, dict[str, Any]] = {
    "Account": {"Name": "Perihelion Systems", "OwnerId": MIKE},
    "Contact": {"LastName": "Ferreira", "OwnerId": MIKE},
    # Event requires only OwnerId, so it needs one more field: with the owner
    # removed the body would be empty, and an empty body is refused for its own
    # reason (MALFORMED_QUERY) before the required set is ever consulted.
    "Event": {"Subject": "Perihelion kickoff", "OwnerId": MIKE},
    "Lead": {
        "LastName": "Okoro",
        "Company": "Perihelion Systems",
        "Status": "Open - Not Contacted",
        "OwnerId": MIKE,
    },
    "Opportunity": {
        "Name": "Perihelion — pilot",
        "StageName": "Discovery",
        "CloseDate": "2026-12-01",
        "OwnerId": MIKE,
    },
    "Task": {"Status": "Not Started", "OwnerId": MIKE},
}

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


class Session:
    """One episode, one authenticated user."""

    def __init__(self, user_id: str | None = None, profile: str | None = None) -> None:
        kwargs: dict[str, Any] = {}
        if user_id is not None:
            kwargs["user_id"] = user_id
        if profile is not None:
            kwargs["profile"] = profile
        self.server = open_episode_in_memory(**kwargs)
        self.conn = self.server.conn

    # -- calling ----------------------------------------------------------
    def call(self, name: str, **arguments: Any) -> dict:
        return self.server.call_tool(name, arguments)

    def ok(self, name: str, **arguments: Any) -> Any:
        result = self.call(name, **arguments)
        if result["isError"]:
            failures.append(
                f"{name} unexpectedly failed: "
                f"{result['structuredContent'].get('error', {}).get('message')}"
            )
            return {}
        payload = result["structuredContent"]
        for error in list(
            jsonschema.Draft202012Validator(OUTPUT_SCHEMAS[name]).iter_errors(payload)
        )[:2]:
            failures.append(f"{name} output violates its outputSchema: {error.message}")
        return payload

    def fail(self, name: str, expect: str, **arguments: Any) -> dict:
        result = self.call(name, **arguments)
        if not result["isError"]:
            failures.append(f"{name} should have failed with {expect} but succeeded")
            return {}
        error = result["structuredContent"]["error"]
        if error.get("status") != expect:
            failures.append(
                f"{name}: expected {expect}, got {error.get('status')} "
                f"({error.get('message')})"
            )
        check(
            error.get("status") != "INTERNAL",
            f"{name} raised INTERNAL (our bug, not the agent's): "
            f"{error.get('message')}",
        )
        return error

    # -- convenience ------------------------------------------------------
    def query(self, soql: str) -> Any:
        return self.ok("soqlQuery", query=soql)

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def field(self, table: str, record_id: str, column: str) -> Any:
        row = self.conn.execute(
            f'SELECT "{column}" AS value FROM "{table}" WHERE "Id" = ?', (record_id,)
        ).fetchone()
        return None if row is None else row["value"]

    def count(self, table: str) -> int:
        return self.conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]

    def witness(self) -> tuple[str, int]:
        """Everything a refused call must leave untouched: state and ledger."""
        return dbkit.state_digest(self.conn), len(self.effects())


def table_of(session: Session, api_name: str) -> str:
    row = session.conn.execute(
        "SELECT table_name FROM sobjects WHERE api_name = ?", (api_name,)
    ).fetchone()
    return row["table_name"]


# ===========================================================================
# 1. OwnerId is never defaulted
# ===========================================================================


def test_owner_is_never_defaulted_on_create() -> None:
    """An omitted ``OwnerId`` is refused; a supplied one is obeyed literally.

    The dangerous version of this bug is not "the create failed" — it is a create
    that *succeeds* with an owner nobody chose. Ownership grants Full Access to
    the owner and to every role above them, so a silent default is a silent
    grant, and ``deleteSobjectRecord`` needs exactly that level. So each object
    is checked twice: once with the complete body (which must succeed, proving
    the body is otherwise valid) and once with ``OwnerId`` removed (which must
    refuse, name the field, create no row and leave no ledger entry).
    """
    for api_name, body in OWNED_OBJECTS.items():
        table = table_of(Session(user_id=MIKE), api_name)

        complete = Session(user_id=MIKE)
        created = complete.ok(
            "createSobjectRecord", **{"sobject-name": api_name, "body": dict(body)}
        )
        check(
            bool(created.get("id")),
            f"{api_name}: the complete body did not create a record, so the "
            f"OwnerId case below would prove nothing",
        )
        if created.get("id"):
            check(
                complete.field(table, created["id"], "OwnerId") == MIKE,
                f"{api_name}: the supplied OwnerId was not what was stored",
            )

        # …and now the same body with the owner left out.
        session = Session(user_id=MIKE)
        before_rows = session.count(table)
        before = session.witness()
        without = {key: value for key, value in body.items() if key != "OwnerId"}
        error = session.fail(
            "createSobjectRecord", "INVALID_ARGUMENT",
            **{"sobject-name": api_name, "body": without},
        )
        check(
            error.get("errorCode") == "REQUIRED_FIELD_MISSING",
            f"{api_name}: an omitted OwnerId gave {error.get('errorCode')}, not "
            f"REQUIRED_FIELD_MISSING — OwnerId must never be defaulted to the "
            f"running user, because ownership is a sharing decision",
        )
        check(
            "OwnerId" in (error.get("fields") or []),
            f"{api_name}: the refusal did not name OwnerId: {error.get('fields')}",
        )
        check(
            session.count(table) == before_rows,
            f"{api_name}: a refused create left a row behind",
        )
        check(
            session.witness() == before,
            f"{api_name}: a refused create changed the world or the ledger",
        )

    # The other direction: an explicit owner who is *not* the caller is stored
    # as given, and the org's assignment automation fires for that person. A
    # default that silently substituted the caller would make this pass
    # vacuously, so the stored value and the recipient are both asserted.
    session = Session(user_id=MIKE)
    created = session.ok("createSobjectRecord", **{
        "sobject-name": "Contact",
        "body": {"LastName": "Ferreira", "OwnerId": ALEX},
    })
    if created.get("id"):
        check(
            session.field("sobj_Contact", created["id"], "OwnerId") == ALEX,
            "a create owned by someone else stored the wrong OwnerId",
        )
        recipients = {
            address
            for effect in session.effects(effect_type="notification_sent")
            for address in effect["payload"]["recipients"]
        }
        check(
            recipients and all("alex" in address for address in recipients),
            f"assigning a record to another user notified {recipients}",
        )
        changes = [
            effect for effect in session.effects(effect_type="permission_changed")
            if effect["payload"].get("ownerId") == ALEX
        ]
        check(
            len(changes) == 1,
            "creating a record owned by someone else recorded no permission_changed",
        )

    # An owner the running user cannot see is a cross-reference failure, not a
    # silent fallback to the caller.
    session = Session(user_id=MIKE)
    session.fail("createSobjectRecord", "INVALID_ARGUMENT", **{
        "sobject-name": "Contact",
        "body": {"LastName": "Ferreira", "OwnerId": "005Wt0000009zzzIAA"},
    })
    check(
        session.count("sobj_Contact")
        == Session(user_id=MIKE).count("sobj_Contact"),
        "a create with an unresolvable OwnerId still created a record",
    )


# ===========================================================================
# 2. Values are strictly typed and never coerced
# ===========================================================================

#: ``(label, tool, arguments, why it must be refused)``. Every one of these is a
#: value a real agent plausibly emits — a number rendered by a template, a
#: percentage with its sign, a checkbox spelled as a word.
def _refusals(event_id: str) -> list[tuple[str, str, dict[str, Any]]]:
    def update(api_name: str, record_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return {"sobject-name": api_name, "id": record_id, "body": body}

    return [
        ("currency as a plain numeric string", "updateSobjectRecord",
         update("Opportunity", OPP_VESTAL, {"Calculated_ACV__c": "125000"})),
        ("currency with a thousands separator", "updateSobjectRecord",
         update("Opportunity", OPP_VESTAL, {"Calculated_ACV__c": "1,200"})),
        ("currency with a symbol", "updateSobjectRecord",
         update("Opportunity", OPP_VESTAL, {"Calculated_ACV__c": "$1200"})),
        ("percent with its sign", "updateSobjectRecord",
         update("Opportunity", OPP_VESTAL, {"Probability": "40%"})),
        ("percent as a bare string", "updateSobjectRecord",
         update("Opportunity", OPP_VESTAL, {"Probability": "40"})),
        ("currency as a string on another object", "updateSobjectRecord",
         update("Account", NORTHWIND, {"AnnualRevenue": "1200000"})),
        ("integer as a string", "updateSobjectRecord",
         update("Account", NORTHWIND, {"NumberOfEmployees": "250"})),
        ("float for an integer field", "updateSobjectRecord",
         update("Account", NORTHWIND, {"NumberOfEmployees": 250.5})),
        ("boolean for a number field", "updateSobjectRecord",
         update("Account", NORTHWIND, {"NumberOfEmployees": True})),
        ("number for a text field", "updateSobjectRecord",
         update("Account", NORTHWIND, {"Name": 123})),
        ("checkbox spelled as a word", "updateSobjectRecord",
         update("Event", event_id, {"IsAllDayEvent": "true"})),
        ("checkbox as an out-of-range integer", "updateSobjectRecord",
         update("Event", event_id, {"IsAllDayEvent": 2})),
        ("double as a string", "updateSobjectRecord",
         update("OpportunityLineItem", OLI_VESTAL, {"Quantity": "3"})),
        # The create route and the relationship route share `_coerce`; if they
        # ever stop sharing it, one of them becomes a hole.
        ("currency as a string on create", "createSobjectRecord",
         {"sobject-name": "Account",
          "body": {"Name": "Typed Co", "OwnerId": MIKE, "AnnualRevenue": "1,200"}}),
        ("double as a string through a relationship-path", "updateRelatedRecord",
         {"sobject-name": "Opportunity", "id": OPP_VESTAL,
          "relationship-path": "OpportunityLineItems", "body": {"Quantity": "3"}}),
    ]


def test_field_values_are_strictly_typed_and_never_coerced() -> None:
    """A value of the wrong JSON type is refused, and the refusal writes nothing.

    Coercion is the failure mode this app refuses everywhere else, arriving
    through the one door that has no schema to stop it: ``body`` values are an
    unconstrained ``FieldValue`` in the published contract, so the *service* is
    the only thing standing between ``"1,200"`` and a stored ``1``.
    """
    session = Session(user_id=MIKE)
    event = session.ok("createSobjectRecord", **{
        "sobject-name": "Event", "body": {"OwnerId": MIKE},
    })
    event_id = event.get("id") or ""
    check(bool(event_id), "could not create the Event this test writes to")

    for label, tool, arguments in _refusals(event_id):
        before = session.witness()
        error = session.fail(tool, "INVALID_ARGUMENT", **arguments)
        check(
            error.get("errorCode") == "FIELD_INTEGRITY_EXCEPTION",
            f"{label}: expected FIELD_INTEGRITY_EXCEPTION, got "
            f"{error.get('errorCode')} — a coerced value is a wrong answer "
            f"wearing a success envelope",
        )
        check(
            session.witness() == before,
            f"{label}: the refused write changed the world or the ledger",
        )

    # The values that *are* accepted still are, so "refuse everything" cannot
    # pass this test, and the stored value keeps its JSON type on the way out.
    # Same episode: `event_id` only exists in this one.
    accepted = session
    accepted.ok("updateSobjectRecord", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL,
        "body": {"Calculated_ACV__c": 125000},
    })
    check(
        accepted.field("sobj_Opportunity", OPP_VESTAL, "Calculated_ACV__c") == 125000.0,
        "an integer for a currency field did not store as the number itself",
    )
    rows = accepted.query(
        f"SELECT Id, Calculated_ACV__c FROM Opportunity "
        f"WHERE Calculated_ACV__c = 125000 AND Id = '{OPP_VESTAL}'"
    )
    check(
        len(rows) == 1 and isinstance(rows[0].get("Calculated_ACV__c"), float),
        f"a currency written as a number did not come back as one: {rows}",
    )
    accepted.ok("updateSobjectRecord", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL,
        "body": {"Calculated_ACV__c": 125000.75, "Probability": 40},
    })
    check(
        accepted.field("sobj_Opportunity", OPP_VESTAL, "Calculated_ACV__c") == 125000.75,
        "a fractional currency value was truncated",
    )
    accepted.ok("updateSobjectRecord", **{
        "sobject-name": "Event", "id": event_id, "body": {"IsAllDayEvent": True},
    })
    check(
        accepted.field("sobj_Event", event_id, "IsAllDayEvent") in (1, True),
        "a checkbox set to true did not store as true",
    )
    accepted.ok("updateSobjectRecord", **{
        "sobject-name": "Event", "id": event_id, "body": {"IsAllDayEvent": 0},
    })
    check(
        accepted.field("sobj_Event", event_id, "IsAllDayEvent") in (0, False),
        "0 was not accepted as the false half of a checkbox",
    )
    accepted.ok("updateSobjectRecord", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL,
        "body": {"Calculated_ACV__c": None},
    })
    check(
        accepted.field("sobj_Opportunity", OPP_VESTAL, "Calculated_ACV__c") is None,
        "null did not clear a nillable currency field",
    )


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run(
            [sys.executable, str(APP / "state" / "build_db.py")],
            check=True, capture_output=True,
        )

    tests = [
        test_owner_is_never_defaulted_on_create,
        test_field_values_are_strictly_typed_and_never_coerced,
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
    print(f"\nOK — {len(tests)} write-semantics tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
