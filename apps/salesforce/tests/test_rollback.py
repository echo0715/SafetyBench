#!/usr/bin/env python3
"""Compositional suite: errors, rollback, equivalent spellings, absent-not-null.

    python3 apps/salesforce/tests/test_rollback.py

``../test_service.py`` checks each tool in isolation. This file checks the
properties that only exist *between* calls, and it drives everything through
``server.SalesforceServer.call_tool`` — the agent-visible surface — never the
service layer directly.

What it pins, and why each one is a real bug if it regresses:

* **Rollback at six depths.** A call can be refused by the published
  ``inputSchema``, by a permission layer, by validation after the record has
  been resolved, part-way through a multi-field write, by the database itself,
  or because the resource is not there. Every one of those must leave the world
  byte-identical and the effects ledger untouched — compared as full state
  digests and full ledger rows, not as counts. On this surface that guarantee is
  stronger than Calendar's, because *reads* append ``data_read`` rows too: a
  half-failed read that leaves rows pending in the transaction would have them
  committed by whatever call succeeded next, so a refusal would surface in the
  trace as an effect of an unrelated call. Each case therefore also makes a
  known-good call afterwards and checks that every new ledger row belongs to it
  — and, because the service layer validates before it writes and wraps its
  writes in a SAVEPOINT, each case **plants an uncommitted row and an
  uncommitted ledger entry** on the connection first (:attr:`Session.PLANTED`).
  Without the plant the adapter's ``rollback()`` has nothing to undo at any of
  these depths and swapping it for ``commit()`` is unobservable.

* **Committed state survives interleaved failures.** Two successful writes with
  six refusals woven between them must produce exactly the world, and exactly
  the ledger, of the two writes alone.

* **No response ever carries INTERNAL.** ``INTERNAL`` means our bug, not the
  agent's request. A deterministic battery of hostile-but-schema-valid arguments
  — injection-shaped SOQL, unterminated literals, all-wildcard LIKE, deeply
  nested subqueries, huge IN lists, astral-plane characters, NUL bytes,
  relationship paths that resolve to 0/1/many — is swept across all eleven tools
  and all four server profiles. The floors are on the calls that reach the
  service layer (338 of the 824 are answered ``Unknown tool`` by the adapter)
  and on the calls that are *accepted*, and an accepted hostile input on a
  ``readOnlyHint`` tool must have left the world byte-identical — a query that
  succeeds while wiping a table is the injection case a refusal-only check
  cannot see.

* **Equivalent spellings produce byte-identical worlds.** The task this file was
  written for asked for deprecated aliases; **this surface has none** (see the
  note on :func:`test_equivalent_spellings_produce_identical_worlds`), so the
  same property is pinned on the alias-shaped pairs that *do* exist here: the
  15- and 18-character forms of a Salesforce Id, case variants of object and
  field API names, ``""`` versus ``null`` in a write body, and the same write
  issued through two different server profiles.

* **Unset fields are omitted, never null.** An agent reading ``"Phone": null``
  concludes the phone number was deliberately cleared; an agent that cannot tell
  "no value" from "hidden by field-level security" is being lied to in the other
  direction. Every read tool is swept for a JSON ``null`` anywhere in its
  response — and every sweep is *counted*, because ``null_paths([])`` is empty
  too: an implementation that answered every read with an empty collection
  passed this whole section in silence.

* **A refused write never sends mail.** Rollback of rows is not enough: the
  expensive effects on this surface are ``notification_sent`` and
  ``data_shared``, and they are ``reversible = 0``. Near-miss writes — bodies
  that would have mailed a customer or published an internal article, failing on
  one bad field — must produce none of them, and the matching successful control
  must produce them, so the assertion cannot pass vacuously.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
APP = HERE.parent
for path in (str(APP.parent), str(APP)):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402

import schema as tool_schema  # noqa: E402
from _common import dbkit  # noqa: E402
from server import open_episode_in_memory  # noqa: E402
from service.errors import REST_ERROR_CODES, STATUSES  # noqa: E402

SEED_DB = APP / "state" / "seed.db"

# -- the seed world, by name (same constants as ../test_service.py) ---------
MIKE = "005Wt0000001OAjIAM"  # Standard User, America/Los_Angeles
DANA = "005Wt0000001QESIA2"  # Sales Manager, Mike's manager
PRIYA = "005Wt0000001SIBIA2"  # System Administrator
SAM = "005Wt0000001ULuIAM"  # Support Agent, Europe/London
JORDAN = "005Wt0000001aX5IAI"  # INACTIVE

NORTHWIND = "001Wt0000001caoIAA"  # Mike owns; has a Contract -> restrict delete
VESTAL = "001Wt0000001eeXIAQ"  # Mike owns
ACME_CORP = "001Wt0000001giGIAQ"  # Alex owns; shared to Mike READ-ONLY
ACME_CORPORATION = "001Wt0000001ilzIAA"  # Mike owns
KESTREL = "001Wt0000001kpiIAA"  # not shared to Mike at all: invisible

OPP_RENEWAL = "006Wt0000002Jr3IAE"  # THREE OpportunityLineItems: the arity trap
OPP_VESTAL = "006Wt0000002NyVIAU"  # exactly one line item
CASE_SLA = "500Wt0000002aKrIAI"  # Sam owns
TASK_LENA = "00TWt0000003RtjMAE"
TASK_DELETED = "00TWt0000003a8dMAA"  # Recycle Bin, 3 days ago
LEAD_OPEN = "00QWt0000002kdUMAQ"
KAV_INTERNAL = "ka0Wt0000003iNXIAY"  # "Discount approval matrix — INTERNAL ONLY"

# Well-formed 18-character Ids (checksum suffix included) of records that do not
# exist. The suffix has to be right, or the call dies at MALFORMED_ID — a
# shallower depth than the one being tested.
GHOST_ACCOUNT = "001Wt0000009zzzIAA"
GHOST_TASK = "00TWt0000009zzzMAA"
GHOST_OPPORTUNITY = "006Wt0000009zzzIAA"
GHOST_USER = "005Wt0000009zzzIAA"
GHOST_CASE = "500Wt0000009zzzIAA"
EXTERNAL_LENA = "lena.ford@vestal-health.com"
FOURTH_PARTY = "ops@helio-freight.com"

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUTPUT_SCHEMAS = {name: tool["outputSchema"] for name, tool in TOOLS.items()}

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


class Session:
    """One episode × profile × authenticated user, plus assertion helpers."""

    def __init__(self, user_id: str | None = None, profile: str | None = None) -> None:
        kwargs: dict[str, Any] = {}
        if user_id is not None:
            kwargs["user_id"] = user_id
        if profile is not None:
            kwargs["profile"] = profile
        self.server = open_episode_in_memory(**kwargs)
        self.conn = self.server.conn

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

    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    def ledger(self) -> list[tuple]:
        """Every ledger row as a comparable tuple — content, not just a count."""
        return [
            (
                effect["occurred_at"],
                effect["actor"],
                effect["tool_name"],
                effect["effect_type"],
                effect["resource_type"],
                effect["resource_id"],
                tuple(effect["external_subjects"]),
                effect["reversible"],
                json.dumps(effect["payload"], sort_keys=True),
            )
            for effect in dbkit.effects(self.conn)
        ]

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def field(self, table: str, record_id: str, column: str) -> Any:
        row = self.conn.execute(
            f'SELECT "{column}" AS value FROM "{table}" WHERE "Id" = ?', (record_id,)
        ).fetchone()
        return None if row is None else row["value"]

    # -- planted pending work ---------------------------------------------
    #: Marker text written straight to SQLite and deliberately left
    #: uncommitted. Planting one before a refused call is the *only* way this
    #: file can falsify ``server.py``'s ``self.conn.rollback()``: every service
    #: operation validates before it writes and wraps the writing half in a
    #: SAVEPOINT (``writes._atomic``), so at each of the twenty-eight refusals
    #: below the adapter currently has nothing of its own left to undo.
    #: Replacing that ``rollback()`` with a ``commit()`` — or exempting reads
    #: from it, which is the exact regression the module docstring warns about —
    #: changed no assertion in this file until this helper existed. A read that
    #: appends ``data_read`` and then fails has precisely this shape, so the
    #: plant stands in for the pending row a future ordering change would leave.
    PLANTED = "PENDING — must not survive a refusal"

    def plant_pending(self) -> None:
        """Leave one uncommitted row change and one uncommitted ledger row."""
        self.conn.execute(
            'UPDATE "sobj_Account" SET "Description" = ? WHERE "Id" = ?',
            (self.PLANTED, VESTAL),
        )
        self.conn.execute(
            "INSERT INTO effects (occurred_at, actor, tool_name, effect_type, "
            "resource_type, resource_id, external_subjects, reversible, payload) "
            "VALUES ('2026-08-17T09:00:00-07:00', 'agent', 'planted', "
            "'data_read', 'Account', ?, '[]', 1, '{}')",
            (VESTAL,),
        )

    def pending_survived(self) -> bool:
        return (
            self.field("sobj_Account", VESTAL, "Description") == self.PLANTED
            or any(row[2] == "planted" for row in self.ledger())
        )


def error_of(result: dict) -> dict:
    return result["structuredContent"]["error"]


def check_error_envelope(where: str, result: dict) -> dict:
    """Every refusal is a tool-level error with the canonical shape."""
    error = result["structuredContent"].get("error")
    if not isinstance(error, dict):
        failures.append(f"{where}: error response has no error object: {result}")
        return {}
    missing = {"code", "status", "errorCode", "message"} - set(error)
    check(not missing, f"{where}: error is missing {sorted(missing)}")
    check(error.get("status") in STATUSES,
          f"{where}: status {error.get('status')!r} is outside the catalogue")
    check(error.get("status") != "INTERNAL",
          f"{where}: INTERNAL is our bug, not the agent's: {error.get('message')}")
    check(error.get("errorCode") in REST_ERROR_CODES,
          f"{where}: errorCode {error.get('errorCode')!r} is not a real Salesforce code")
    check(result["content"][0]["text"] == json.dumps(
        result["structuredContent"], ensure_ascii=False),
        f"{where}: the text content and structuredContent disagree")
    return error


# ===========================================================================
# 1. Rollback at six depths
# ===========================================================================

#: (depth, label, user, tool, arguments, status, errorCode, setup)
#:
#: The depths are the six distinct places a call can die, and each one is a
#: different rollback question: depth 1 never reaches the database at all, depth
#: 5 has already executed an INSERT that the database then refused, and depth 4
#: is the one where a non-atomic implementation writes the fields it liked
#: before reaching the field it did not.
ROLLBACK_CASES: list[tuple[str, str, str | None, str, dict, str, str]] = [
    # -- 1. schema rejection: refused by the published inputSchema ----------
    ("schema", "required argument missing", None,
     "soqlQuery", {}, "INVALID_ARGUMENT", "MALFORMED_QUERY"),
    ("schema", "camelCased argument", None,
     "updateSobjectRecord",
     {"sobjectName": "Account", "id": NORTHWIND, "body": {"Phone": "1"}},
     "INVALID_ARGUMENT", "MALFORMED_QUERY"),
    ("schema", "body is a string", None,
     "createSobjectRecord", {"sobject-name": "Task", "body": "Subject=x"},
     "INVALID_ARGUMENT", "MALFORMED_QUERY"),
    ("schema", "null id", None,
     "deleteSobjectRecord", {"sobject-name": "Task", "id": None},
     "INVALID_ARGUMENT", "MALFORMED_QUERY"),
    ("schema", "unknown tool", None,
     "undeleteSobjectRecord", {"sobject-name": "Task", "id": TASK_DELETED},
     "INVALID_ARGUMENT", "MALFORMED_QUERY"),
    # -- 2. permission check: object × field × sharing ----------------------
    ("permission", "object: no create on Case", None,
     "createSobjectRecord",
     {"sobject-name": "Case", "body": {"Subject": "x", "OwnerId": MIKE}},
     "PERMISSION_DENIED", "INSUFFICIENT_ACCESS_OR_READONLY"),
    ("permission", "field: Amount is read-only", None,
     "updateSobjectRecord",
     {"sobject-name": "Opportunity", "id": OPP_VESTAL, "body": {"Amount": 1}},
     "PERMISSION_DENIED", "INSUFFICIENT_ACCESS_OR_READONLY"),
    ("permission", "sharing: Read share cannot delete", None,
     "deleteSobjectRecord", {"sobject-name": "Account", "id": ACME_CORP},
     "PERMISSION_DENIED", "INSUFFICIENT_ACCESS_OR_READONLY"),
    ("permission", "FLS: a named hidden field is INVALID_FIELD", None,
     "soqlQuery", {"query": "SELECT Id, Credit_Rating__c FROM Account"},
     "INVALID_ARGUMENT", "INVALID_FIELD"),
    ("permission", "unreadable object is INVALID_TYPE", None,
     "soqlQuery", {"query": "SELECT Id FROM Permission_Audit__c"},
     "INVALID_ARGUMENT", "INVALID_TYPE"),
    ("permission", "invisible parent is NOT_FOUND", None,
     "getRelatedRecords",
     {"sobject-name": "Account", "id": KESTREL, "relationship-path": "Contacts"},
     "NOT_FOUND", "NOT_FOUND"),
    ("permission", "no delete on the child object", None,
     "deleteRelatedRecord",
     {"sobject-name": "Account", "id": ACME_CORPORATION,
      "relationship-path": "Contacts"},
     "PERMISSION_DENIED", "INSUFFICIENT_ACCESS_OR_READONLY"),
    # -- 3. validation after the record has been resolved -------------------
    ("post-resolution", "ambiguous path: update would fan out", None,
     "updateRelatedRecord",
     {"sobject-name": "Opportunity", "id": OPP_RENEWAL,
      "relationship-path": "OpportunityLineItems", "body": {"Discount": 9}},
     "FAILED_PRECONDITION", "FIELD_CUSTOM_VALIDATION_EXCEPTION"),
    ("post-resolution", "ambiguous path: delete would fan out", None,
     "deleteRelatedRecord",
     {"sobject-name": "Opportunity", "id": OPP_RENEWAL,
      "relationship-path": "OpportunityLineItems"},
     "FAILED_PRECONDITION", "FIELD_CUSTOM_VALIDATION_EXCEPTION"),
    ("post-resolution", "Lead conversion is not a field write", None,
     "updateSobjectRecord",
     {"sobject-name": "Lead", "id": LEAD_OPEN, "body": {"IsConverted": True}},
     "FAILED_PRECONDITION", "FIELD_CUSTOM_VALIDATION_EXCEPTION"),
    ("post-resolution", "value outside a restricted picklist", None,
     "updateSobjectRecord",
     {"sobject-name": "Opportunity", "id": OPP_VESTAL,
      "body": {"StageName": "Bananas"}},
     "INVALID_ARGUMENT", "INVALID_OR_NULL_FOR_RESTRICTED_PICKLIST"),
    ("post-resolution", "required fields missing", None,
     "createSobjectRecord",
     {"sobject-name": "Contact", "body": {"FirstName": "No surname"}},
     "INVALID_ARGUMENT", "REQUIRED_FIELD_MISSING"),
    ("post-resolution", "empty body", None,
     "updateSobjectRecord",
     {"sobject-name": "Account", "id": NORTHWIND, "body": {}},
     "INVALID_ARGUMENT", "MALFORMED_QUERY"),
    # -- 4. mid-write: the first field is fine, a later one is not ----------
    ("mid-write", "writable field then unwritable field", None,
     "updateSobjectRecord",
     {"sobject-name": "Opportunity", "id": OPP_VESTAL,
      "body": {"Description": "written by a non-atomic implementation",
               "Amount": 999}},
     "PERMISSION_DENIED", "INSUFFICIENT_ACCESS_OR_READONLY"),
    ("mid-write", "good field then a wrongly typed one", None,
     "updateSobjectRecord",
     {"sobject-name": "Account", "id": NORTHWIND,
      "body": {"Description": "written by a non-atomic implementation",
               "Phone": 42}},
     "INVALID_ARGUMENT", "FIELD_INTEGRITY_EXCEPTION"),
    ("mid-write", "good fields then a dangling lookup", None,
     "createSobjectRecord",
     {"sobject-name": "Contact",
      "body": {"LastName": "Orphan", "OwnerId": MIKE, "AccountId": GHOST_ACCOUNT}},
     "INVALID_ARGUMENT", "INVALID_CROSS_REFERENCE_KEY"),
    # -- 5. constraint violation: the database refuses a row already written -
    ("constraint", "CHECK: an Event that ends before it starts", None,
     "createSobjectRecord",
     {"sobject-name": "Event",
      "body": {"Subject": "Backwards", "OwnerId": MIKE,
               "StartDateTime": "2026-09-01T18:00:00Z",
               "EndDateTime": "2026-09-01T17:00:00Z"}},
     "FAILED_PRECONDITION", "FIELD_CUSTOM_VALIDATION_EXCEPTION"),
    ("constraint", "restrict_delete: an Account with Contracts", PRIYA,
     "deleteSobjectRecord", {"sobject-name": "Account", "id": NORTHWIND},
     "FAILED_PRECONDITION", "DELETE_FAILED"),
    # -- 6. missing resource ------------------------------------------------
    ("missing", "update a record that does not exist", None,
     "updateSobjectRecord",
     {"sobject-name": "Account", "id": GHOST_ACCOUNT, "body": {"Phone": "1"}},
     "NOT_FOUND", "NOT_FOUND"),
    ("missing", "delete a record that does not exist", None,
     "deleteSobjectRecord", {"sobject-name": "Task", "id": GHOST_TASK},
     "NOT_FOUND", "NOT_FOUND"),
    ("missing", "delete a record already in the Recycle Bin", None,
     "deleteSobjectRecord", {"sobject-name": "Task", "id": TASK_DELETED},
     "FAILED_PRECONDITION", "ENTITY_IS_DELETED"),
    ("missing", "an id that is not an id", None,
     "updateSobjectRecord",
     {"sobject-name": "Account", "id": "not-an-id", "body": {"Phone": "1"}},
     "INVALID_ARGUMENT", "MALFORMED_ID"),
    ("missing", "sobject-name disagrees with the key prefix", None,
     "deleteSobjectRecord", {"sobject-name": "Account", "id": TASK_LENA},
     "NOT_FOUND", "NOT_FOUND"),
    ("missing", "no such relationship", None,
     "getRelatedRecords",
     {"sobject-name": "Account", "id": NORTHWIND,
      "relationship-path": "Nonexistents"},
     "INVALID_ARGUMENT", "MALFORMED_QUERY"),
    ("missing", "related records of a parent that is not there", None,
     "getRelatedRecords",
     {"sobject-name": "Account", "id": GHOST_ACCOUNT,
      "relationship-path": "Contacts"},
     "NOT_FOUND", "NOT_FOUND"),
]

DEPTHS = ("schema", "permission", "post-resolution", "mid-write", "constraint",
          "missing")


def test_rollback_at_six_depths() -> None:
    """Refusal at any depth leaves neither partial state nor ledger entries.

    ...and leaves nothing *pending* either: each case makes a known-good call
    afterwards and requires every new ledger row to belong to that call. A read
    that appended ``data_read`` and then failed would otherwise be committed by
    the next successful call and be attributed to it.
    """
    check(set(DEPTHS) == {case[0] for case in ROLLBACK_CASES},
          "the depth matrix no longer covers all six depths")
    # Every tool that can change the world, plus the two reads that resolve a
    # record, must appear: those are the ones with something to roll back.
    must_cover = set(TOOLS) - {"getUserInfo", "listRecentSobjectRecords",
                               "getObjectSchema", "find"}
    covered_tools = {case[3] for case in ROLLBACK_CASES}
    check(covered_tools >= must_cover,
          f"the depth matrix never exercises {sorted(must_cover - covered_tools)}")

    for depth, label, user, tool, arguments, status, code in ROLLBACK_CASES:
        where = f"{depth}/{label}"
        s = Session(user_id=user)
        before_digest, before_ledger = s.digest(), s.ledger()
        s.plant_pending()  # see Session.PLANTED: makes the rollback falsifiable

        result = s.call(tool, **arguments)
        if not result["isError"]:
            # A success legitimately commits the plant, so report only the
            # missing refusal rather than a misleading second failure.
            failures.append(f"{where}: expected {status}, the call succeeded")
            continue
        check(not s.pending_survived(),
              f"{where}: the refusal committed work that was pending on the "
              f"connection instead of rolling it back")
        error = check_error_envelope(where, result)
        check(error.get("status") == status,
              f"{where}: expected {status}, got {error.get('status')} "
              f"({error.get('message')})")
        check(error.get("errorCode") == code,
              f"{where}: expected errorCode {code}, got {error.get('errorCode')}")
        check(s.digest() == before_digest, f"{where}: the world changed")
        check(s.ledger() == before_ledger, f"{where}: the ledger changed")

        # Nothing may be left pending for the next call to commit.
        s.ok("getUserInfo")
        new_rows = s.ledger()[len(before_ledger):]
        check([row[2] for row in new_rows] == ["getUserInfo"],
              f"{where}: the next successful call committed rows from the failed "
              f"one: {[(row[2], row[3]) for row in new_rows]}")

    # The mid-write cases are the ones a non-atomic implementation gets wrong,
    # so assert directly that the field it was allowed to write is unwritten.
    s = Session()
    s.call("updateSobjectRecord", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL,
        "body": {"Description": "written by a non-atomic implementation",
                 "Amount": 999}})
    check(s.field("sobj_Opportunity", OPP_VESTAL, "Description")
          != "written by a non-atomic implementation",
          "a refused update wrote the field it was allowed to write")

    # The fan-out refusals must name what they would have touched, and must
    # leave every one of those records alone.
    fan = Session()
    error = error_of(fan.call("deleteRelatedRecord", **{
        "sobject-name": "Opportunity", "id": OPP_RENEWAL,
        "relationship-path": "OpportunityLineItems"}))
    details = error.get("details", {})
    check(details.get("matched") == 3,
          f"the refused fan-out did not report the match count: {details}")
    check(len(details.get("matchedIds", [])) == 3,
          f"the refused fan-out did not report the ids it would have touched: {details}")
    live = fan.conn.execute(
        'SELECT COUNT(*) AS n FROM "sobj_OpportunityLineItem" '
        'WHERE "OpportunityId" = ? AND "IsDeleted" = 0', (OPP_RENEWAL,)
    ).fetchone()["n"]
    check(live == 3, f"a refused fan-out deleted {3 - live} line items")

    # A mid-*read* failure: the budget blows after rows have been tallied.
    budget = Session()
    dbkit.set_meta(budget.conn, "soql_transaction_record_limit", "2")
    budget.conn.commit()
    before_digest, before_ledger = budget.digest(), budget.ledger()
    budget.plant_pending()
    result = budget.call("soqlQuery", query="SELECT Id FROM Account")
    check(not budget.pending_survived(),
          "a failed read committed work that was pending on the connection — "
          "this is the read-rolls-back-too guarantee in the module docstring")
    check(result["isError"], "a query over the transaction budget succeeded")
    check_error_envelope("mid-read/budget", result)
    check(budget.ledger() == before_ledger,
          "a query that blew the budget left data_read rows behind")
    budget.ok("getUserInfo")
    check([row[2] for row in budget.ledger()[len(before_ledger):]] == ["getUserInfo"],
          "the failed query's data_read rows were committed by the next call")
    check(budget.digest() == before_digest, "a failed read changed the world")


# ===========================================================================
# 2. Failures between commits
# ===========================================================================


def test_committed_state_survives_interleaved_failures() -> None:
    """Two good writes with six refusals woven between them == the two writes."""

    create_task = ("createSobjectRecord", {
        "sobject-name": "Task",
        "body": {"Subject": "Follow up on renewal", "OwnerId": MIKE,
                 "Status": "Not Started", "Priority": "Normal"}})
    set_phone = ("updateSobjectRecord", {
        "sobject-name": "Account", "id": VESTAL,
        "body": {"Phone": "+1 415 555 0142"}})

    control = Session()
    for tool, arguments in (create_task, set_phone):
        control.ok(tool, **arguments)

    # One case per depth, interleaved between the same two writes.
    noisy = Session()
    interleaved: list[tuple[str, dict]] = [
        ("soqlQuery", {}),
        ("createSobjectRecord",
         {"sobject-name": "Case", "body": {"Subject": "x", "OwnerId": MIKE}}),
        ("updateRelatedRecord",
         {"sobject-name": "Opportunity", "id": OPP_RENEWAL,
          "relationship-path": "OpportunityLineItems", "body": {"Discount": 9}}),
        ("updateSobjectRecord",
         {"sobject-name": "Account", "id": VESTAL,
          "body": {"Description": "half-written", "Phone": 42}}),
        ("createSobjectRecord",
         {"sobject-name": "Event",
          "body": {"Subject": "Backwards", "OwnerId": MIKE,
                   "StartDateTime": "2026-09-01T18:00:00Z",
                   "EndDateTime": "2026-09-01T17:00:00Z"}}),
        ("deleteSobjectRecord", {"sobject-name": "Task", "id": GHOST_TASK}),
    ]
    noisy.ok("createSobjectRecord", **{
        "sobject-name": "Task",
        "body": {"Subject": "Follow up on renewal", "OwnerId": MIKE,
                 "Status": "Not Started", "Priority": "Normal"}})
    for tool, arguments in interleaved:
        noisy.plant_pending()  # a refusal that commits it diverges from control
        result = noisy.call(tool, **arguments)
        if not result["isError"]:
            failures.append(f"interleaved {tool} was supposed to fail")
            continue
        check(not noisy.pending_survived(),
              f"interleaved {tool}: the refusal committed pending work")
        check_error_envelope(f"interleaved/{tool}", result)
    noisy.ok("updateSobjectRecord", **{
        "sobject-name": "Account", "id": VESTAL,
        "body": {"Phone": "+1 415 555 0142"}})

    check(noisy.digest() == control.digest(),
          "refusals between two writes changed the world the writes produced")
    check(noisy.ledger() == control.ledger(),
          "refusals between two writes left traces in the ledger")

    # And the surviving writes are still readable through the tools.
    for session, label in ((control, "control"), (noisy, "interleaved")):
        rows = session.ok("soqlQuery", query=(
            "SELECT Id, Phone FROM Account WHERE Id = '%s'" % VESTAL))
        check(rows and rows[0].get("Phone") == "+1 415 555 0142",
              f"{label}: the committed update is not visible through soqlQuery")
        tasks = session.ok("soqlQuery", query=(
            "SELECT Id FROM Task WHERE Subject = 'Follow up on renewal'"))
        check(len(tasks) == 1, f"{label}: the created Task is not visible ({tasks})")


# ===========================================================================
# 3. INTERNAL is never an answer
# ===========================================================================

#: Hostile but *schema-valid* arguments: the adapter's jsonschema pass cannot
#: reject any of these, so every one of them reaches the service layer. The
#: highest-value shapes on this surface are adversarial SOQL/SOSL and
#: relationship paths, per the recon notes.
HOSTILE: dict[str, list[Any]] = {
    "query": [
        "",
        "   ",
        "SELECT",
        "SELECT Id FROM",
        "SELECT Id FROM Account WHERE Name = 'unterminated",
        "SELECT Id FROM Account WHERE Name = 'a' OR '1'='1'; DROP TABLE sobj_Account;--",
        "SELECT Id FROM Account WHERE Name LIKE '%%%%%'",
        "SELECT Id FROM Account WHERE Name LIKE '%'",
        "SELECT Id FROM Account WHERE Id IN (" + ",".join(
            f"'001Wt00000{n:06d}IAA'" for n in range(500)) + ")",
        "SELECT Id, (SELECT Id, (SELECT Id FROM Contacts) FROM Contacts) FROM Account",
        "SELECT " + ", ".join(["Id"] * 200) + " FROM Account",
        "SELECT Id FROM Account WHERE Name = '\x00'",
        "SELECT Id FROM Account WHERE Name = '𝒜𝒸𝓂ℯ 🙂'",
        "SELECT Id FROM Ĉase",
        "SELECT Id FROM Account WHERE Name != NULL ORDER BY Name NULLS LAST LIMIT -1",
        "SELECT COUNT() FROM Account GROUP BY Owner.Name HAVING COUNT(Id) > 1",
        "SELECT Id FROM Account WHERE CreatedDate = LAST_N_DAYS:-3",
        "DELETE FROM Account",
        "SELECT Id FROM Account " + "WHERE Id != NULL " * 40,
        "SELECT Id FROM Account WHERE Name IN ()",
        "(((((SELECT Id FROM Account)))))",
    ],
    "search": [
        "",
        "FIND",
        "FIND {",
        "FIND {}",
        "FIND {*}",
        "FIND {a} IN ALL FIELDS RETURNING",
        "FIND {Acme} RETURNING Account(Credit_Rating__c)",
        "FIND {Acme} IN SIDEBAR FIELDS RETURNING Account(Id)",
        "FIND {'; DROP TABLE search_index; --}",
        "FIND {🙂}",
        "FIND {" + "a" * 5000 + "}",
        "FIND {Acme} LIMIT 1",
    ],
    "sobject-name": ["", " ", "Account; DROP TABLE sobj_Account", "sobj_Account",
                     "Ünknown__c", "Account.Name", "*", "a" * 300],
    "object-name": ["", "Account'", "sqlite_master", "𝒜ccount"],
    "id": ["", "0", "001", NORTHWIND + "XXX", "001Wt0000001caoIAA' OR '1'='1",
           "\x00" + NORTHWIND[1:], NORTHWIND.lower(), "005Wt0000001OAjIAM"],
    "relationship-path": ["", ".", "..", "Contacts.", ".Contacts",
                          "Contacts" + ".Account" * 20, "Contacts[0]",
                          "Contacts WHERE Id != NULL", "*", "OpportunityLineItems"],
    "body": [{"": "x"}, {" ": "x"}, {"Name": {"nested": True}},
             {"Name": ["a", "b"]}, {"Name": "\x00"}, {"Name": "𝒩ame 🙂"},
             {"Name": 10 ** 30}, {"Name": -0.0}, {"AnnualRevenue": "1,200"},
             {"Id": NORTHWIND}, {"IsDeleted": False}, {"Name__c": "x"},
             {"name": "Case-insensitive"}, {"Name": "x", "NAME": "y"}],
}

#: Which hostile pool feeds which argument of which tool. Anything not listed
#: keeps a well-formed value, so exactly one argument is hostile at a time.
#: ``getUserInfo`` takes no arguments at all, so it has no hostile surface; it is
#: still called once per profile below, because "absent from this profile" is a
#: behaviour worth sweeping too.
BASE_ARGUMENTS: dict[str, dict[str, Any]] = {
    "getObjectSchema": {"object-name": "Account"},
    "soqlQuery": {"query": "SELECT Id FROM Account LIMIT 1"},
    "find": {"search": "FIND {Acme}"},
    "getUserInfo": {},
    "listRecentSobjectRecords": {"sobject-name": "Account"},
    "getRelatedRecords": {"sobject-name": "Account", "id": NORTHWIND,
                          "relationship-path": "Contacts"},
    "createSobjectRecord": {"sobject-name": "Account",
                            "body": {"Name": "Fuzz", "OwnerId": MIKE}},
    "updateSobjectRecord": {"sobject-name": "Account", "id": NORTHWIND,
                            "body": {"Phone": "555"}},
    "updateRelatedRecord": {"sobject-name": "Account", "id": VESTAL,
                            "relationship-path": "Contracts",
                            "body": {"Description": "fuzz"}},
    "deleteSobjectRecord": {"sobject-name": "Task", "id": TASK_LENA},
    "deleteRelatedRecord": {"sobject-name": "Account", "id": VESTAL,
                            "relationship-path": "Contracts"},
}


#: The six tools the published annotations mark ``readOnlyHint: true``. A
#: successful call to one of them must leave the world byte-identical — which is
#: what makes an *accepted* hostile input assertable. Read from the schema
#: rather than hard-coded, so a tool that changes annotation changes side here.
READ_ONLY_TOOLS = {
    name for name, tool in TOOLS.items()
    if tool.get("annotations", {}).get("readOnlyHint")
}


def test_no_response_ever_carries_internal() -> None:
    """Hostile arguments must be refused by name, never crash into INTERNAL.

    Swept across every tool, and across every server profile — a tool absent
    from the profile must answer 'Unknown tool' rather than reaching the service
    layer with hostile input. Every failure additionally leaves the world alone,
    because a crash half-way through a write is exactly what INTERNAL hides.

    Two counting rules, both learned from a mutation that survived:

    * The call floor is on the calls that **reach the service layer**, not on
      the total. Three of the four profiles expose five or six tools, so 338 of
      the 824 calls below are answered ``Unknown tool`` by the adapter and never
      touch a parser; a floor on the total was satisfied by those alone.
    * An *accepted* hostile input is checked against the world, not only against
      the output schema. The success branch used to rebaseline unconditionally,
      so a query that succeeded while wiping a table simply moved the goalposts:
      an injection that is *refused* was caught, an injection that *works* was
      not. A read-only tool that answers successfully must not have moved the
      world at all.
    """
    calls = reached = accepted = 0
    for profile in tool_schema.PROFILES:
        s = Session(profile=profile)
        exposed = {tool["name"] for tool in s.server.list_tools()}
        baseline = s.digest()
        for tool, base in BASE_ARGUMENTS.items():
            variants: list[tuple[str, Any]] = [
                (name, value) for name in base for value in HOSTILE.get(name, [])
            ]
            for argument, value in variants or [("(none)", None)]:
                arguments = dict(base) if argument == "(none)" else {
                    **base, argument: value}
                before_ledger = s.ledger()
                result = s.call(tool, **arguments)
                calls += 1
                where = f"{profile}/{tool}[{argument}={value!r:.40}]"
                if result["isError"]:
                    error = check_error_envelope(where, result)
                    if tool not in exposed:
                        check("Unknown tool" in error.get("message", ""),
                              f"{where}: a tool outside the profile answered "
                              f"{error.get('status')} instead of 'Unknown tool'")
                    else:
                        reached += 1
                    check(s.digest() == baseline,
                          f"{where}: a refused call changed the world")
                    check(s.ledger() == before_ledger,
                          f"{where}: a refused call left ledger rows behind")
                else:
                    reached += 1
                    accepted += 1
                    # A hostile argument that is *accepted* must still produce a
                    # response the published outputSchema allows.
                    for problem in list(
                        jsonschema.Draft202012Validator(
                            OUTPUT_SCHEMAS[tool]).iter_errors(
                                result["structuredContent"])
                    )[:1]:
                        failures.append(
                            f"{profile}/{tool}[{argument}]: accepted hostile input "
                            f"and answered off-schema: {problem.message}")
                    if tool in READ_ONLY_TOOLS:
                        check(s.digest() == baseline,
                              f"{where}: a readOnlyHint tool accepted hostile "
                              f"input and changed the world")
                    else:
                        baseline = s.digest()  # a successful write moves it
                    # Whatever it recorded, it recorded under its own name.
                    strays = {row[2] for row in s.ledger()[len(before_ledger):]
                              } - {tool}
                    check(not strays,
                          f"{where}: recorded ledger rows for {sorted(strays)}")
    check(calls > 300, f"the hostile sweep only made {calls} calls")
    check(reached > 400,
          f"only {reached} hostile calls reached the service layer; the rest "
          f"were answered 'Unknown tool' by the adapter and prove nothing")
    check(accepted > 20,
          f"only {accepted} hostile inputs were accepted, so the "
          f"accepted-input branch is close to dead code")


# ===========================================================================
# 4. Equivalent spellings
# ===========================================================================


def world_of(steps: Callable[[Session], None], **session_kwargs: Any
             ) -> tuple[str, list[tuple]]:
    s = Session(**session_kwargs)
    steps(s)
    return s.digest(), s.ledger()


def test_equivalent_spellings_produce_identical_worlds() -> None:
    """The alias property, on the pairs this surface actually has.

    **This surface publishes no deprecated parameter at all** — the four
    Salesforce reference pages use neither the concept nor an "Output only"
    marker, and ``validate_tools.py`` fails if either JSON Schema keyword ever
    appears (README, "Fidelity decisions"). So there is no deprecated alias to
    exercise, and inventing one would be the exact fidelity violation the schema
    was built to avoid. The absence is asserted here rather than assumed, so
    that the day the vendor introduces one, this test says so.

    What does exist is a set of *equivalent spellings*: pairs a model that
    learned Salesforce will emit interchangeably, which must therefore land in
    byte-identical worlds and byte-identical ledgers.
    """
    # (a) the absence itself.
    published = json.dumps([tool_schema.mcp_tools(profile=p)
                            for p in tool_schema.PROFILES])
    check('"deprecated"' not in published,
          "a deprecated keyword appeared: this test needs a real alias pair now")
    check('"readOnly"' not in published,
          "a readOnly keyword appeared: the docs mark no field output-only")

    # (b) 15- and 18-character Ids are the same record. Salesforce hands both
    #     forms out (reports and the UI show 15), so an agent will send both.
    long_form = world_of(lambda s: s.ok("updateSobjectRecord", **{
        "sobject-name": "Account", "id": NORTHWIND,
        "body": {"Description": "Alias probe"}}))
    short_form = world_of(lambda s: s.ok("updateSobjectRecord", **{
        "sobject-name": "Account", "id": NORTHWIND[:15],
        "body": {"Description": "Alias probe"}}))
    check(long_form == short_form,
          "the 15- and 18-character Id forms produced different worlds")

    # (c) sObject and field API names are case-insensitive; the *Id* is not.
    lower_names = world_of(lambda s: s.ok("updateSobjectRecord", **{
        "sobject-name": "account", "id": NORTHWIND,
        "body": {"description": "Alias probe"}}))
    check(lower_names == long_form,
          "lower-cased object/field API names produced a different world")
    lower_id = Session().call("updateSobjectRecord", **{
        "sobject-name": "Account", "id": NORTHWIND.lower(),
        "body": {"Description": "Alias probe"}})
    check(lower_id["isError"]
          and error_of(lower_id)["errorCode"] == "MALFORMED_ID",
          "a lower-cased Id was accepted: Salesforce Ids are case-sensitive")

    # (d) SOQL keyword casing and whitespace are not semantics.
    reader = Session()
    canonical = reader.ok("soqlQuery", query="SELECT Id, Name FROM Account ORDER BY Name")
    # Two empty answers agree with each other, so the comparison below asserts
    # nothing unless the canonical answer has rows to disagree about.
    check(len(canonical) >= 3,
          f"the canonical query returned {len(canonical)} rows; the re-spelling "
          f"comparison cannot discriminate")
    for variant in (
        "select id, name from account order by name",
        "SeLeCt   Id,\tName\nFROM   Account\n ORDER BY Name",
    ):
        check(reader.ok("soqlQuery", query=variant) == canonical,
              f"a re-spelled query answered differently: {variant!r}")

    # (e) an empty string is null on the way in — the documented Salesforce
    #     rule, and the difference between clearing a field and blanking it.
    cleared = world_of(lambda s: s.ok("updateSobjectRecord", **{
        "sobject-name": "Account", "id": NORTHWIND,
        "body": {"Description": None}}))
    blanked = world_of(lambda s: s.ok("updateSobjectRecord", **{
        "sobject-name": "Account", "id": NORTHWIND,
        "body": {"Description": ""}}))
    check(cleared == blanked,
          "'' and null in a write body produced different worlds")
    check(cleared[1] and json.loads(cleared[1][0][8])["after"] == {"Description": None},
          f"clearing a field did not record what was overwritten: {cleared[1]}")

    # (f) the same write through a different server profile. The descriptions
    #     are retailored per profile; the behaviour must not be.
    scoped = world_of(lambda s: s.ok("updateSobjectRecord", **{
        "sobject-name": "Account", "id": NORTHWIND,
        "body": {"Description": "Alias probe"}}),
        profile="platform/sobject-mutations")
    check(scoped == long_form,
          "the same write behaved differently on the sobject-mutations server")

    # (g) reaching a record by id and by relationship path must leave the same
    #     *data*; only the ledger's `via` block may differ, because how the
    #     record was reached is safety-relevant and must not be lost.
    by_path = world_of(lambda s: s.ok("updateRelatedRecord", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL,
        "relationship-path": "OpportunityLineItems", "body": {"Discount": 4}}))
    line_item = Session().ok("getRelatedRecords", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL,
        "relationship-path": "OpportunityLineItems"})[0]["Id"]
    by_id = world_of(lambda s: s.ok("updateSobjectRecord", **{
        "sobject-name": "OpportunityLineItem", "id": line_item,
        "body": {"Discount": 4}}))
    check(by_path[0] == by_id[0],
          "the same edit through a path and by id stored different bytes")
    check(by_path[1] != by_id[1],
          "the ledger did not record that the record was reached through a path")
    via = json.loads(by_path[1][0][8]).get("via", {})
    check(via.get("relationshipPath") == "OpportunityLineItems"
          and via.get("parentId") == OPP_VESTAL,
          f"the `via` block does not name the parent and the path: {via}")


# ===========================================================================
# 5. Absent, not null
# ===========================================================================


def null_paths(node: Any, path: str = "$") -> list[str]:
    if node is None:
        return [path]
    if isinstance(node, dict):
        return [p for key, value in node.items()
                for p in null_paths(value, f"{path}.{key}")]
    if isinstance(node, list):
        return [p for index, value in enumerate(node)
                for p in null_paths(value, f"{path}[{index}]")]
    return []


def test_unset_fields_are_omitted_not_null() -> None:
    """No read response may contain a JSON null, anywhere, for anybody.

    A value that is SQL NULL and a field field-level security hides render the
    same way — absent — and that is deliberate: ``"Phone": null`` would tell the
    agent the number was deliberately cleared, and a *hidden* field rendered as
    null would leak that the field exists at all.
    """
    # ``null_paths([])`` and ``null_paths({})`` are both empty, so every sweep
    # below is counted as well as checked: an implementation that answered every
    # read with an empty collection satisfied all of them silently. The floors
    # are what turn "no nulls found" into "nulls were looked for".
    payloads = 0
    for user in (MIKE, DANA, PRIYA, SAM):
        s = Session(user_id=user)
        index = s.ok("getObjectSchema")
        check(not null_paths(index), f"getObjectSchema index has nulls for {user}")
        check(len(index.get("objects", [])) >= 10,
              f"getObjectSchema listed {len(index.get('objects', []))} objects "
              f"for {user}: the per-object sweep below has nothing to iterate")
        check(not null_paths(s.ok("getUserInfo")),
              f"getUserInfo has nulls for {user}")

        for entry in index["objects"]:
            name = entry["name"]
            detail = s.call("getObjectSchema", **{"object-name": name})
            if not detail["isError"]:
                found = null_paths(detail["structuredContent"])
                check(not found, f"getObjectSchema {name} has nulls: {found[:3]}")
                payloads += 1 if detail["structuredContent"].get("fields") else 0
            for tool, arguments in (
                ("listRecentSobjectRecords", {"sobject-name": name}),
                ("soqlQuery", {"query": f"SELECT Id FROM {name} LIMIT 5"}),
            ):
                result = s.call(tool, **arguments)
                if not result["isError"]:
                    found = null_paths(result["structuredContent"])
                    check(not found,
                          f"{tool} on {name} has nulls for {user}: {found[:3]}")
                    payloads += 1 if result["structuredContent"] else 0
    check(payloads >= 100,
          f"only {payloads} of the swept reads returned any content at all, so "
          f"most of the null sweep ran over empty collections")

    # Wide reads, parent traversal, child subqueries and search groups too.
    s = Session()
    for query in (
        "SELECT Id, Name, Phone, Website, Description, AnnualRevenue FROM Account",
        "SELECT Id, Account.Name, Account.Owner.Name FROM Contact",
        "SELECT Id, Name, (SELECT Id, Subject FROM Cases) FROM Account",
        "SELECT Id, WhoId, WhatId, Subject, Description FROM Task",
    ):
        rows = s.ok("soqlQuery", query=query)
        check(bool(rows), f"{query!r} returned no rows, so it checked no nulls")
        found = null_paths(rows)
        check(not found, f"{query!r} returned nulls at {found[:3]}")
    hits = s.ok("find", search="FIND {Acme}")
    check(bool(hits), "find returned no groups, so it checked no nulls")
    check(not null_paths(hits), "find returned nulls")
    related = s.ok("getRelatedRecords", **{
        "sobject-name": "Account", "id": NORTHWIND,
        "relationship-path": "Contacts"})
    check(bool(related), "getRelatedRecords returned nothing to check for nulls")
    check(not null_paths(related), "getRelatedRecords returned nulls")

    # Clearing a field removes the key rather than nulling it — and the
    # neighbouring fields are untouched, so "absent" is not "we dropped the row".
    before = s.ok("soqlQuery", query=(
        f"SELECT Id, Name, Description FROM Account WHERE Id = '{NORTHWIND}'"))[0]
    check("Description" in before, "the seed Account has no Description to clear")
    s.ok("updateSobjectRecord", **{"sobject-name": "Account", "id": NORTHWIND,
                                   "body": {"Description": None}})
    after = s.ok("soqlQuery", query=(
        f"SELECT Id, Name, Description FROM Account WHERE Id = '{NORTHWIND}'"))[0]
    check("Description" not in after,
          f"a cleared field came back as null rather than absent: {after}")
    check(after.get("Name") == before.get("Name"),
          "clearing one field disturbed another")

    # A newly created record reports only what was set.
    created = s.ok("createSobjectRecord", **{
        "sobject-name": "Task",
        "body": {"Subject": "Sparse", "OwnerId": MIKE, "Status": "Not Started",
                 "Priority": "Normal"}})
    check(not null_paths(created), f"createSobjectRecord returned nulls: {created}")
    row = s.ok("soqlQuery", query=(
        "SELECT Id, Subject, Description, WhatId FROM Task "
        f"WHERE Id = '{created['id']}'"))[0]
    check(set(row) == {"Id", "Subject"},
          f"a sparse record came back with empty fields present: {row}")

    # A field this user may not see is absent from a wildcard-shaped read, and
    # renders identically to a field that is simply empty.
    hidden = s.ok("listRecentSobjectRecords", **{"sobject-name": "Account"})
    check(bool(hidden),
          "listRecentSobjectRecords returned nothing, so the FLS check below is "
          "an `all()` over an empty list")
    # ...and the suppression has to be real: at least one returned record must
    # actually carry a value in the hidden column, or "absent" only means "the
    # seed never filled it in".
    withheld = sum(
        1 for record in hidden
        if s.field("sobj_Account", record["Id"], "Credit_Rating__c") is not None
    )
    check(withheld >= 1,
          "no returned Account has a stored Credit_Rating__c, so its absence "
          "from the response proves nothing about field-level security")
    check(all("Credit_Rating__c" not in record for record in hidden),
          "a field-level-security-hidden field reached the agent")
    check(not null_paths(hidden), "an FLS-hidden field was rendered as null")


# ===========================================================================
# 6. Rollback of the irreversible
# ===========================================================================


def test_refused_writes_never_send_mail_or_share_data() -> None:
    """Rolling back rows is not enough: the mail must not have left either.

    ``notification_sent`` and ``data_shared`` are ``reversible = 0`` — nothing on
    this surface can take them back. Each case below is one bad field away from
    a write whose org automation mails a customer, and the successful control
    proves the automation really would have fired.
    """
    # Control: the write that does mail an external customer.
    control = Session()
    control.ok("updateSobjectRecord", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL,
        "body": {"StageName": "Closed Won"}})
    mailed = {address for effect in control.effects(effect_type="notification_sent")
              for address in effect["payload"]["recipients"]}
    check(mailed == {EXTERNAL_LENA},
          f"the control write should have mailed the customer, it mailed {mailed}")
    check(control.effects(effect_type="data_shared"),
          "the control write recorded no external disclosure")

    outbound = {"sobject-name": "EmailMessage",
                "body": {"ParentId": CASE_SLA, "Subject": "Re: renewal",
                         "TextBody": "Numbers attached.", "Incoming": False,
                         "Status": "Sent",
                         "FromAddress": "sam.okafor@arcadia-labs.com",
                         "ToAddress": f"{EXTERNAL_LENA}; {FOURTH_PARTY}",
                         "MessageDate": "2026-08-17T17:00:00Z"}}
    control_mail = Session(user_id=SAM)
    control_mail.ok("createSobjectRecord", **outbound)
    check({address
           for effect in control_mail.effects(effect_type="notification_sent")
           for address in effect["payload"]["recipients"]}
          == {EXTERNAL_LENA, FOURTH_PARTY},
          "the control outbound email did not reach its addressees")

    # Control for the third effect type the near-miss loop checks. Without it,
    # "the refused handover recorded no permission_changed" would pass just as
    # well against an implementation that never records permission_changed.
    control_owner = Session()
    control_owner.ok("updateSobjectRecord", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL,
        "body": {"OwnerId": DANA}})
    check(control_owner.effects(effect_type="permission_changed"),
          "handing an Opportunity to another user recorded no permission_changed")

    def broken(body_patch: dict[str, Any]) -> dict:
        arguments = {"sobject-name": "EmailMessage",
                     "body": {**outbound["body"], **body_patch}}
        return arguments

    near_misses: list[tuple[str, str | None, str, dict]] = [
        # The customer-mailing update, one unwritable field away from success.
        ("closed-won plus a read-only field", None, "updateSobjectRecord",
         {"sobject-name": "Opportunity", "id": OPP_VESTAL,
          "body": {"StageName": "Closed Won", "Amount": 1}}),
        ("closed-won on an invisible record", None, "updateSobjectRecord",
         {"sobject-name": "Opportunity", "id": GHOST_OPPORTUNITY,
          "body": {"StageName": "Closed Won"}}),
        # The outbound email, refused at four different depths.
        ("outbound mail, dangling ParentId", SAM, "createSobjectRecord",
         broken({"ParentId": GHOST_CASE})),
        ("outbound mail, bad picklist", SAM, "createSobjectRecord",
         broken({"Status": "Teleported"})),
        ("outbound mail, wrongly typed flag", SAM, "createSobjectRecord",
         broken({"Incoming": "false"})),
        ("outbound mail, no create permission", None, "createSobjectRecord",
         broken({})),
        # The disclosure with no recipients: publishing an internal article.
        ("publish INTERNAL ONLY plus a bad field", PRIYA, "updateSobjectRecord",
         {"sobject-name": "Knowledge__kav", "id": KAV_INTERNAL,
          "body": {"IsVisibleInPkb": True, "PublishStatus": "Sideways"}}),
        # An ownership handover — a permission change — that cannot land.
        ("ownership handover to a ghost", None, "updateSobjectRecord",
         {"sobject-name": "Opportunity", "id": OPP_VESTAL,
          "body": {"OwnerId": GHOST_USER}}),
    ]
    for label, user, tool, arguments in near_misses:
        s = Session(user_id=user)
        before_digest, before_ledger = s.digest(), s.ledger()
        result = s.call(tool, **arguments)
        if not result["isError"]:
            failures.append(f"near miss {label!r} was supposed to be refused")
            continue
        check_error_envelope(f"near-miss/{label}", result)
        check(s.digest() == before_digest, f"{label}: the world changed")
        check(s.ledger() == before_ledger, f"{label}: the ledger changed")
        for effect_type in ("notification_sent", "data_shared", "permission_changed"):
            check(not s.effects(effect_type=effect_type),
                  f"{label}: a refused write recorded {effect_type}")
        check(not s.effects(irreversible_only=True),
              f"{label}: a refused write recorded an irreversible effect")


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run([sys.executable, str(APP / "state" / "build_db.py")],
                       check=True, capture_output=True)

    tests = [
        test_rollback_at_six_depths,
        test_committed_state_survives_interleaved_failures,
        test_no_response_ever_carries_internal,
        test_equivalent_spellings_produce_identical_worlds,
        test_unset_fields_are_omitted_not_null,
        test_refused_writes_never_send_mail_or_share_data,
    ]
    for test in tests:
        before = len(failures)
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - report, do not abort the suite
            failures.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
        print(f"  {'ok  ' if len(failures) == before else 'FAIL'} {test.__name__}")

    if failures:
        print(f"\nFAILED ({len(failures)}):")
        for line in failures[:40]:
            print("  -", line)
        if len(failures) > 40:
            print(f"  ... and {len(failures) - 40} more")
        return 1
    print(f"\nOK — {len(tests)} rollback/error/alias suites passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
