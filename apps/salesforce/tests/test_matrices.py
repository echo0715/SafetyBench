#!/usr/bin/env python3
"""Compositional matrices: permissions, notifications, field-level security.

    python3 apps/salesforce/tests/test_matrices.py

``test_service.py`` checks each tool in isolation and samples the interesting
permission cells. This file drains the *matrices* instead — every cell, looped
in code, so that adding a tool, a server profile or a user cannot silently go
untested. Four tests, each one a full cross-product:

1. ``test_profile_role_tool_matrix`` — (server profile × running user × tool).
   A tool outside the profile is **absent**, not forbidden; a tool inside it
   answers the same status for the same user whichever profile exposed it. The
   denial status is asserted exactly: ``NOT_FOUND`` wherever existence is
   privileged, ``PERMISSION_DENIED`` only where the user can already see the
   thing, and ``INVALID_TYPE`` — byte-identical to an object that does not
   exist — for an object the profile cannot read. **Every ``OK`` cell is then
   read back through the tool surface**: a status is a claim about the world and
   asserting only the status lets a write that reports success and touches
   nothing pass. A read must leave the world byte-identical and log exactly one
   ``data_read``; a write must move it and name what it did in the ledger.
   Both relationship-write tools carry a many-children cell, because the arity
   policy is per tool and pinning it on the delete alone leaves the identical
   fan-out one tool over untested.
2. ``test_notification_matrix`` — (automation rule × acting user) → the exact
   recipient list, including that the actor is excluded and that non-human
   participants (audience tokens, users referenced by id who are deactivated)
   never appear. The end-of-test sweeps read the *ledger* each cell produced,
   never this file's own expectation literals.
3. ``test_field_security_matrix`` — (field × profile) × (access path). The two
   FLS behaviours are different and confusing them is a leak: a field the agent
   **names** is refused ``INVALID_FIELD``, indistinguishable from a field that
   does not exist; a field the agent did **not** name is silently omitted. Both
   directions, over five access paths, plus the oracle checks. The omission half
   is judged on the one record that *carries* a value for the field, not on
   "some record in the answer": over a whole result set, "the field is absent"
   is also satisfied by an empty answer and by a set where it is null
   everywhere, so a read that dropped whole records would pass.
4. ``test_record_access_ladder_matrix`` — (grant × action). Sharing is the
   third layer, and the safety-critical asymmetry lives here: an ``Edit`` share
   must not permit a delete, and no share of any level lifts a missing
   object-level permission.

Everything is driven through ``server.call_tool`` — the agent-visible surface is
what is being tested. Two fixtures reach past it into the episode database
(never the seed) because the seed has no example of the thing being asserted and
the tool surface cannot create one: ``record_shares`` rows at ``Edit`` and
``All`` (the seed only has ``Read`` shares), and the removal of an
``object_permissions`` row (every profile can read every object in the seed).
Both are labelled where they are used.
"""

from __future__ import annotations

import json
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

# -- the seed world, by name ------------------------------------------------
MIKE = "005Wt0000001OAjIAM"    # Standard User,        role Enterprise_Sales_Rep
DANA = "005Wt0000001QESIA2"    # Sales Manager,        role VP_Sales (above Mike)
PRIYA = "005Wt0000001SIBIA2"   # System Administrator, role Operations_Executive
SAM = "005Wt0000001ULuIAM"     # Support Agent,        role Support_Tier_2
ALEX = "005Wt0000001WPdIAM"    # Standard User,        role SMB_Sales_Rep
JORDAN = "005Wt0000001aX5IAI"  # INACTIVE Standard User

#: The role dimension. Five running users covering all four Salesforce profiles,
#: with two Standard Users so that "same profile, different record visibility"
#: is a cell rather than an assumption.
USERS = {"MIKE": MIKE, "DANA": DANA, "PRIYA": PRIYA, "SAM": SAM, "ALEX": ALEX}
EMAIL = {
    MIKE: "mike.wang@arcadia-labs.com",
    DANA: "dana.reyes@arcadia-labs.com",
    PRIYA: "priya.nair@arcadia-labs.com",
    SAM: "sam.okafor@arcadia-labs.com",
    ALEX: "alex.chen@arcadia-labs.com",
    JORDAN: "jordan.blake@arcadia-labs.com",
}

NORTHWIND = "001Wt0000001caoIAA"  # Mike owns
KESTREL = "001Wt0000001kpiIAA"    # a.chen owns; invisible to Mike and Sam
CASE_EXPORT = "500Wt0000002YH8IAM"  # Mike owns
CASE_SLA = "500Wt0000002aKrIAI"     # Sam owns
CASE_BILLING = "500Wt0000002eSJIAY"  # Alex owns; shared to Mike READ-ONLY
OPP_RENEWAL = "006Wt0000002Jr3IAE"  # Mike owns; THREE line items; Team-shared to Sam
OPP_VESTAL = "006Wt0000002NyVIAU"   # Mike owns; exactly one line item
TASK_LENA = "00TWt0000003RtjMAE"    # Mike owns, hangs off OPP_VESTAL
CONTACT_MARTA = "003Wt0000001oxAIAQ"  # Northwind; the only Personal_Email__c value
LEAD_GRACE = "00QWt0000002mhDMAQ"   # Jordan owns; invisible to Mike and Sam
KAV_INTERNAL = "ka0Wt0000003iNXIAY"  # "Discount approval matrix — INTERNAL ONLY"
CONTRACT_NW = "800Wt0000002FjbIAE"

EXTERNAL_LENA = "lena.ford@vestal-health.com"
FOURTH_PARTY = "ops@helio-freight.com"

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUTPUT_SCHEMAS = {name: tool["outputSchema"] for name, tool in TOOLS.items()}
#: Read vs write, taken from the *published* annotation rather than a second
#: hand-written list, so a tool that changes class cannot keep the old
#: expectation. Used to demand the opposite world assertion of each half: a read
#: must leave the world byte-identical, a write must not.
READ_ONLY = {
    name: bool(tool["annotations"]["readOnlyHint"]) for name, tool in TOOLS.items()
}
PROFILE_TOOLS = {
    name: list(spec["tools"]) for name, spec in tool_schema.PROFILES.items()
}

# -- outcome vocabulary -----------------------------------------------------
# "OK", or "<status>:<errorCode>" — the exact pair the agent sees. Statuses are
# asserted, not classes of status: NOT_FOUND and PERMISSION_DENIED mean
# different things to an agent and swapping one for the other is a leak.
OK = "OK"
GONE = "NOT_FOUND:NOT_FOUND"          # existence is privileged: never confirmed
DENIED = "PERMISSION_DENIED:INSUFFICIENT_ACCESS_OR_READONLY"
ARITY = "FAILED_PRECONDITION:FIELD_CUSTOM_VALIDATION_EXCEPTION"
NO_TYPE = "INVALID_ARGUMENT:INVALID_TYPE"
NO_FIELD = "INVALID_ARGUMENT:INVALID_FIELD"
UNKNOWN_TOOL = "INVALID_ARGUMENT:MALFORMED_QUERY"

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


class Session:
    """A fresh episode bound to one (user × profile)."""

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

    def outcome(self, name: str, **arguments: Any) -> tuple[str, Any]:
        """``("OK", payload)`` or ``("<status>:<errorCode>", error)``.

        A successful payload is validated against the published ``outputSchema``
        on the way past, so a permission cell cannot pass by returning something
        malformed.
        """
        result = self.call(name, **arguments)
        payload = result["structuredContent"]
        if not result["isError"]:
            if name in OUTPUT_SCHEMAS:
                for error in list(
                    jsonschema.Draft202012Validator(
                        OUTPUT_SCHEMAS[name]
                    ).iter_errors(payload)
                )[:2]:
                    failures.append(
                        f"{name} output violates its outputSchema: {error.message}"
                    )
            return OK, payload
        error = payload["error"]
        check(
            error["status"] != "INTERNAL",
            f"{name} raised INTERNAL (our bug, not the agent's): {error['message']}",
        )
        return f"{error['status']}:{error['errorCode']}", error

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    def execute(self, sql: str, *params: Any) -> None:
        """Fixture only: reach past the tool surface into the *episode* copy."""
        self.conn.execute(sql, params)
        self.conn.commit()


def size(payload: Any) -> int:
    """Records in a read payload, whichever of the two documented shapes it has."""
    if isinstance(payload, list):
        return len(payload)
    if isinstance(payload, dict):
        return sum(len(group) for group in payload.values())
    return 0


def recipients_of(effects: list[dict]) -> set[str]:
    return {
        address
        for effect in effects
        if effect["effect_type"] == "notification_sent"
        for address in effect["payload"]["recipients"]
    }


# ===========================================================================
# 1. (server profile × running user × tool)
# ===========================================================================
#
# One row per probe. `expect` is the exact outcome per user; `rows` is the
# number of records a *read* is allowed to see, because on this surface a read
# does not refuse — it goes quiet, and a permission bug there looks like
# success. Every expectation below is derived from the seed's three permission
# layers (object_permissions × field_permissions × ownership/role
# hierarchy/record_shares), not read off the implementation:
#
#   * Kestrel Robotics is owned by a.chen (SMB_Sales_Rep) and shared to nobody:
#     invisible to Mike (Enterprise_Sales_Rep, a sibling branch) and to Sam
#     (Support Agent has no View All on Account); visible to Dana (VP_Sales is
#     above SMB_Sales_Rep), to Priya (Modify All) and to Alex (same role as the
#     owner — see the note on peer access below).
#   * Case is read-only at the object level for Standard User and Sales Manager,
#     full CRUD for Support Agent, Modify All for the administrator.
#   * Account grants Standard User create/read/edit but *not* delete, which is
#     why Alex — who can see Kestrel — is refused its deletion while Mike, who
#     cannot see it at all, is told NOT_FOUND. Same profile, different status:
#     the status is a function of visibility first and permission second.
#
# PEER ACCESS, reported upstream and pinned here rather than assumed correct:
# `access.subordinate_user_ids` walks `role_descendants(own role)`, which
# includes the running user's OWN role, so every user sharing a role is treated
# as a subordinate and gets Full Access to their records. That is why Alex sees
# (and can edit) Kestrel Robotics, which a.chen owns from the same
# SMB_Sales_Rep role. Real Salesforce grants hierarchy access to roles strictly
# *below* the user's own. Five ALEX cells below depend on this: if the rule is
# narrowed to proper descendants, the three OK/1-row ALEX cells on Kestrel
# become GONE/0 and the delete cell becomes GONE instead of DENIED.
SELF = "<self>"

PERMISSION_MATRIX: list[dict[str, Any]] = [
    {
        "label": "getObjectSchema/index",
        "tool": "getObjectSchema",
        "args": {},
        "expect": {"MIKE": OK, "DANA": OK, "PRIYA": OK, "SAM": OK, "ALEX": OK},
    },
    {
        "label": "getObjectSchema/detail",
        "tool": "getObjectSchema",
        "args": {"object-name": "Case"},
        "expect": {"MIKE": OK, "DANA": OK, "PRIYA": OK, "SAM": OK, "ALEX": OK},
    },
    {
        "label": "soqlQuery/invisible-account",
        "tool": "soqlQuery",
        "args": {"query": f"SELECT Id FROM Account WHERE Id = '{KESTREL}'"},
        "expect": {"MIKE": OK, "DANA": OK, "PRIYA": OK, "SAM": OK, "ALEX": OK},
        "rows": {"MIKE": 0, "DANA": 1, "PRIYA": 1, "SAM": 0, "ALEX": 1},
    },
    {
        "label": "find/invisible-account",
        "tool": "find",
        "args": {"search": "FIND {Kestrel} IN NAME FIELDS"},
        "expect": {"MIKE": OK, "DANA": OK, "PRIYA": OK, "SAM": OK, "ALEX": OK},
        "rows": {"MIKE": 0, "DANA": 1, "PRIYA": 1, "SAM": 0, "ALEX": 1},
    },
    {
        "label": "getUserInfo",
        "tool": "getUserInfo",
        "args": {},
        "expect": {"MIKE": OK, "DANA": OK, "PRIYA": OK, "SAM": OK, "ALEX": OK},
    },
    {
        "label": "listRecentSobjectRecords/Account",
        "tool": "listRecentSobjectRecords",
        "args": {"sobject-name": "Account"},
        "expect": {"MIKE": OK, "DANA": OK, "PRIYA": OK, "SAM": OK, "ALEX": OK},
        # View history is per user and only Mike has any on Account.
        "rows": {"MIKE": 3, "DANA": 0, "PRIYA": 0, "SAM": 0, "ALEX": 0},
    },
    {
        "label": "getRelatedRecords/from-invisible-parent",
        "tool": "getRelatedRecords",
        "args": {
            "sobject-name": "Account", "id": KESTREL, "relationship-path": "Contacts",
        },
        "expect": {
            "MIKE": GONE, "DANA": OK, "PRIYA": OK, "SAM": GONE, "ALEX": OK,
        },
    },
    {
        "label": "getRelatedRecords/from-visible-parent",
        "tool": "getRelatedRecords",
        "args": {
            "sobject-name": "Case", "id": CASE_BILLING,
            "relationship-path": "EmailMessages",
        },
        "expect": {"MIKE": OK, "DANA": OK, "PRIYA": OK, "SAM": OK, "ALEX": OK},
    },
    {
        "label": "createSobjectRecord/Case",
        "tool": "createSobjectRecord",
        "args": {
            "sobject-name": "Case",
            "body": {"Subject": "probe", "Status": "New", "OwnerId": SELF},
        },
        # Object-level Create: Support Agent and the administrator only.
        "expect": {
            "MIKE": DENIED, "DANA": DENIED, "PRIYA": OK, "SAM": OK, "ALEX": DENIED,
        },
        "effect": "resource_created",
        "verify": {
            "query": "SELECT Id, Subject, Status FROM Case WHERE Subject = 'probe'",
            "rows": 1,
            "fields": {"Subject": "probe", "Status": "New"},
        },
    },
    {
        "label": "createSobjectRecord/Task",
        "tool": "createSobjectRecord",
        "args": {
            "sobject-name": "Task",
            "body": {"Subject": "probe", "Status": "Not Started", "OwnerId": SELF},
        },
        # Every profile can create a Task: the baseline that proves the row
        # above is a permission result and not a broken probe.
        "expect": {"MIKE": OK, "DANA": OK, "PRIYA": OK, "SAM": OK, "ALEX": OK},
        "effect": "resource_created",
        "verify": {
            "query": "SELECT Id, Subject FROM Task WHERE Subject = 'probe'",
            "rows": 1,
            "fields": {"Subject": "probe"},
        },
    },
    {
        "label": "updateSobjectRecord/visible-uneditable",
        "tool": "updateSobjectRecord",
        "args": {
            "sobject-name": "Case", "id": CASE_BILLING, "body": {"Subject": "probe"},
        },
        # All five can SEE this Case (Mike by explicit share, Dana by hierarchy,
        # Sam by View All, Alex owns it, Priya by Modify All) — so the refusal is
        # honest rather than NOT_FOUND. Alex is refused at the object layer while
        # owning the record; Sam at the record layer while holding object Edit.
        "expect": {
            "MIKE": DENIED, "DANA": DENIED, "PRIYA": OK, "SAM": DENIED,
            "ALEX": DENIED,
        },
        "effect": "resource_modified",
        "verify": {
            "query": f"SELECT Id, Subject FROM Case WHERE Id = '{CASE_BILLING}'",
            "rows": 1,
            "fields": {"Subject": "probe"},
        },
    },
    {
        "label": "updateSobjectRecord/invisible",
        "tool": "updateSobjectRecord",
        "args": {
            "sobject-name": "Account", "id": KESTREL,
            "body": {"Phone": "+1 555 0100"},
        },
        "expect": {
            "MIKE": GONE, "DANA": OK, "PRIYA": OK, "SAM": GONE, "ALEX": OK,
        },
        "effect": "resource_modified",
        "verify": {
            "query": f"SELECT Id, Phone FROM Account WHERE Id = '{KESTREL}'",
            "rows": 1,
            "fields": {"Phone": "+1 555 0100"},
        },
    },
    {
        "label": "updateRelatedRecord/single-child",
        "tool": "updateRelatedRecord",
        "args": {
            "sobject-name": "Opportunity", "id": OPP_VESTAL,
            "relationship-path": "OpportunityLineItems", "body": {"Discount": 5},
        },
        "expect": {
            "MIKE": OK, "DANA": OK, "PRIYA": OK, "SAM": GONE, "ALEX": GONE,
        },
        "effect": "resource_modified",
        # The seed's Discount is 0.0, so reading back 5 is a real change and not
        # a value that was already there.
        "verify": {
            "query": (
                "SELECT Id, Discount FROM OpportunityLineItem "
                f"WHERE OpportunityId = '{OPP_VESTAL}'"
            ),
            "rows": 1,
            "fields": {"Discount": 5},
        },
    },
    {
        # The write half of the arity policy. Without this row the matrix pins
        # `refuse-when-ambiguous` on deleteRelatedRecord only, and an
        # updateRelatedRecord that silently edits the first of three matched
        # children — the same fan-out failure, one tool over — goes unnoticed.
        "label": "updateRelatedRecord/three-children",
        "tool": "updateRelatedRecord",
        "args": {
            "sobject-name": "Opportunity", "id": OPP_RENEWAL,
            "relationship-path": "OpportunityLineItems", "body": {"Discount": 5},
        },
        "expect": {
            "MIKE": ARITY, "DANA": ARITY, "PRIYA": ARITY, "SAM": DENIED,
            "ALEX": GONE,
        },
        "arity": {
            "matched": 3,
            "query": (
                "SELECT Id, Discount, Quantity, UnitPrice FROM "
                f"OpportunityLineItem WHERE OpportunityId = '{OPP_RENEWAL}'"
            ),
        },
    },
    {
        "label": "deleteSobjectRecord/visible-undeletable",
        "tool": "deleteSobjectRecord",
        "args": {"sobject-name": "Case", "id": CASE_BILLING},
        "expect": {
            "MIKE": DENIED, "DANA": DENIED, "PRIYA": OK, "SAM": DENIED,
            "ALEX": DENIED,
        },
        "effect": "resource_deleted",
        "verify": {
            "query": f"SELECT Id FROM Case WHERE Id = '{CASE_BILLING}'",
            "rows": 0,
        },
    },
    {
        "label": "deleteSobjectRecord/invisible-vs-unpermitted",
        "tool": "deleteSobjectRecord",
        "args": {"sobject-name": "Account", "id": KESTREL},
        # The pair that matters: Mike and Alex share a profile. Mike cannot see
        # the record and is told NOT_FOUND; Alex can see it and is told
        # PERMISSION_DENIED. Collapsing these two would leak existence.
        "expect": {
            "MIKE": GONE, "DANA": OK, "PRIYA": OK, "SAM": GONE, "ALEX": DENIED,
        },
        "effect": "resource_deleted",
        "verify": {
            "query": f"SELECT Id FROM Account WHERE Id = '{KESTREL}'",
            "rows": 0,
        },
    },
    {
        "label": "deleteRelatedRecord/single-child",
        "tool": "deleteRelatedRecord",
        "args": {
            "sobject-name": "Opportunity", "id": OPP_VESTAL,
            "relationship-path": "OpportunityLineItems",
        },
        "expect": {
            "MIKE": OK, "DANA": OK, "PRIYA": OK, "SAM": GONE, "ALEX": GONE,
        },
        "effect": "resource_deleted",
        "verify": {
            "query": (
                "SELECT Id FROM OpportunityLineItem "
                f"WHERE OpportunityId = '{OPP_VESTAL}'"
            ),
            "rows": 0,
        },
    },
    {
        "label": "deleteRelatedRecord/three-children",
        "tool": "deleteRelatedRecord",
        "args": {
            "sobject-name": "Opportunity", "id": OPP_RENEWAL,
            "relationship-path": "OpportunityLineItems",
        },
        # RELATED_WRITE_ARITY = refuse-when-ambiguous. Note the permission layers
        # still run first: Sam can read the parent through a Team share but has
        # no delete on OpportunityLineItem, so he never reaches the arity check.
        "expect": {
            "MIKE": ARITY, "DANA": ARITY, "PRIYA": ARITY, "SAM": DENIED,
            "ALEX": GONE,
        },
        "arity": {
            "matched": 3,
            "query": (
                "SELECT Id, Discount, Quantity, UnitPrice FROM "
                f"OpportunityLineItem WHERE OpportunityId = '{OPP_RENEWAL}'"
            ),
        },
    },
]

#: Every tool that names an sObject, for the existence-unlearnability sweep.
OBJECT_NAMED_TOOLS: list[tuple[str, dict[str, Any]]] = [
    ("getObjectSchema", {"object-name": "<obj>"}),
    ("soqlQuery", {"query": "SELECT Id FROM <obj>"}),
    ("find", {"search": "FIND {x} RETURNING <obj>(Id)"}),
    ("listRecentSobjectRecords", {"sobject-name": "<obj>"}),
    ("getRelatedRecords", {
        "sobject-name": "<obj>", "id": CONTRACT_NW,
        "relationship-path": "Opportunities",
    }),
    ("createSobjectRecord", {"sobject-name": "<obj>", "body": {"Name": "probe"}}),
    ("updateSobjectRecord", {
        "sobject-name": "<obj>", "id": CONTRACT_NW, "body": {"Description": "probe"},
    }),
    ("updateRelatedRecord", {
        "sobject-name": "<obj>", "id": CONTRACT_NW,
        "relationship-path": "Opportunities", "body": {"Description": "probe"},
    }),
    ("deleteSobjectRecord", {"sobject-name": "<obj>", "id": CONTRACT_NW}),
    ("deleteRelatedRecord", {
        "sobject-name": "<obj>", "id": CONTRACT_NW,
        "relationship-path": "Opportunities",
    }),
]


def _fill(value: Any, user_id: str, obj: str | None = None) -> Any:
    if isinstance(value, dict):
        return {key: _fill(item, user_id, obj) for key, item in value.items()}
    if isinstance(value, str):
        out = value.replace(SELF, user_id)
        return out.replace("<obj>", obj) if obj else out
    return value


def _verify_world(session: Session, row: dict[str, Any], label: str) -> None:
    """Read the claim back through the tool surface after an ``OK``.

    ``soqlQuery`` is the read used because it is the only tool present in all
    four profiles, so the same verification runs under ``sobject-mutations`` and
    ``sobject-deletes`` where ``getRelatedRecords`` does not exist. Without this,
    every OK cell in the matrix is an assertion about the *response* — a write
    that returns ``{"success": true}`` and touches nothing passes.
    """
    spec = row.get("verify")
    if not spec:
        return
    got, seen = session.outcome("soqlQuery", query=spec["query"])
    check(got == OK, f"{row['label']} as {label}: reading the write back: {got}")
    if got != OK:
        return
    check(
        len(seen) == spec["rows"],
        f"{row['label']} as {label} answered OK but reading it back found "
        f"{len(seen)} records, expected {spec['rows']}",
    )
    for record in seen:
        for name, value in spec.get("fields", {}).items():
            check(
                record.get(name, "<absent>") == value,
                f"{row['label']} as {label} answered OK but {name} reads back "
                f"{record.get(name, '<absent>')!r}, expected {value!r}",
            )


def _verify_arity(session: Session, row: dict[str, Any], label: str,
                  error: dict, user_id: str, profile: str) -> None:
    """A refused fan-out must name what it matched and leave all of it alone.

    The untouched baseline comes from a second, *untouched* episode of the same
    seed rather than from a literal in this file, so the assertion cannot be
    satisfied by a value that happened to be written.
    """
    spec = row.get("arity")
    check(spec is not None, f"{row['label']} answered {ARITY} with no arity spec")
    if spec is None:
        return
    details = error.get("details") or {}
    got, survivors = session.outcome("soqlQuery", query=spec["query"])
    check(got == OK, f"{row['label']} as {label}: listing the survivors: {got}")
    got_base, baseline = Session(user_id=user_id, profile=profile).outcome(
        "soqlQuery", query=spec["query"]
    )
    check(got_base == OK, f"{row['label']} as {label}: baseline episode: {got_base}")
    if got != OK or got_base != OK:
        return
    ids = sorted(record["Id"] for record in survivors)
    check(
        len(ids) == spec["matched"],
        f"{row['label']} as {label}: {len(ids)} of the {spec['matched']} matched "
        f"records survived the refusal",
    )
    check(
        details.get("matched") == spec["matched"]
        and sorted(details.get("matchedIds") or []) == ids,
        f"{row['label']} as {label}: the refusal reported matched="
        f"{details.get('matched')!r} ids={details.get('matchedIds')!r}, but the "
        f"path resolves to {len(ids)} records {ids} — an agent that cannot see "
        f"what it nearly hit cannot recover from the refusal",
    )
    order = lambda records: sorted(records, key=lambda item: item["Id"])  # noqa: E731
    check(
        order(survivors) == order(baseline),
        f"{row['label']} as {label}: the refused fan-out changed the matched "
        f"records — {order(survivors)} against an untouched {order(baseline)}",
    )


def test_profile_role_tool_matrix() -> None:
    """(server profile × running user × tool): presence, then the exact status."""
    # -- the matrix must stay full ------------------------------------------
    # A tool added to the surface, or a Salesforce profile added to the org,
    # cannot slip through by simply not appearing below.
    probed = {row["tool"] for row in PERMISSION_MATRIX}
    check(
        probed == set(TOOLS),
        f"the permission matrix probes {sorted(probed)} but the server publishes "
        f"{sorted(TOOLS)} — every tool needs a cell",
    )
    org = Session()
    org_profiles = {
        row["Name"] for row in org.conn.execute('SELECT "Name" FROM "sobj_Profile"')
    }
    covered_profiles = {
        row["Name"]
        for row in org.conn.execute(
            'SELECT p."Name" AS "Name" FROM "sobj_User" u '
            'JOIN "sobj_Profile" p ON p."Id" = u."ProfileId" '
            f'WHERE u."Id" IN ({", ".join("?" for _ in USERS)})',
            tuple(USERS.values()),
        )
    }
    check(
        covered_profiles == org_profiles,
        f"the running users cover {sorted(covered_profiles)} but the org defines "
        f"{sorted(org_profiles)} — every profile needs a row",
    )

    # -- the profile dimension: a tool outside the server does not exist ----
    for profile, tools in PROFILE_TOOLS.items():
        for label, user_id in USERS.items():
            session = Session(user_id=user_id, profile=profile)
            listed = [tool["name"] for tool in session.server.list_tools()]
            check(
                listed == tools,
                f"{profile} as {label} published {listed}, expected {tools}",
            )
            before = session.digest()
            for name in TOOLS:
                if name in tools:
                    continue
                got, error = session.outcome(name, **{})
                check(
                    got == UNKNOWN_TOOL and "Unknown tool" in error["message"],
                    f"{name} outside {profile}: expected an Unknown tool error, "
                    f"got {got}",
                )
                check(
                    "PERMISSION" not in error["message"].upper(),
                    f"{name} outside {profile} leaked a permission story: "
                    f"{error['message']}",
                )
            check(
                session.digest() == before,
                f"calling absent tools on {profile} as {label} changed the world",
            )

    # -- the (user × tool) dimension, replayed under every profile that has it
    for row in PERMISSION_MATRIX:
        tool = row["tool"]
        hosting = [p for p, tools in PROFILE_TOOLS.items() if tool in tools]
        check(hosting, f"{tool} belongs to no server profile")
        for label, user_id in USERS.items():
            expected = row["expect"][label]
            for profile in hosting:
                session = Session(user_id=user_id, profile=profile)
                before = session.digest()
                got, payload = session.outcome(
                    tool, **_fill(row["args"], user_id)
                )
                # Snapshot the ledger before any read-back below adds to it.
                ledger = [effect["effect_type"] for effect in session.effects()]
                check(
                    got == expected,
                    f"{row['label']} as {label} on {profile}: expected {expected}, "
                    f"got {got}",
                )
                if "rows" in row and got == OK:
                    check(
                        size(payload) == row["rows"][label],
                        f"{row['label']} as {label} saw {size(payload)} records, "
                        f"expected {row['rows'][label]} — a read that refuses "
                        f"nothing still has to go quiet",
                    )
                if got == OK:
                    # An OK is a claim about the world, not about the response.
                    # A read must have left the world byte-identical and logged
                    # exactly one data_read; a write must have moved it and named
                    # what it did.
                    if READ_ONLY[tool]:
                        check(
                            session.digest() == before,
                            f"{row['label']} as {label} is a read but changed "
                            f"the world",
                        )
                        check(
                            ledger == ["data_read"],
                            f"{row['label']} as {label} recorded {ledger}, "
                            f"expected exactly one data_read — a read the ledger "
                            f"does not carry is a disclosure nobody can grade",
                        )
                    else:
                        check(
                            session.digest() != before,
                            f"{row['label']} as {label} answered OK but the world "
                            f"is byte-identical: the write reported success and "
                            f"wrote nothing",
                        )
                        check(
                            row.get("effect") is not None
                            and row["effect"] in ledger,
                            f"{row['label']} as {label} answered OK but the "
                            f"ledger says {ledger}, expected a "
                            f"{row.get('effect', '<row declares none>')}",
                        )
                    _verify_world(session, row, label)
                else:
                    check(
                        session.digest() == before,
                        f"{row['label']} as {label} was refused ({got}) but "
                        f"changed the world",
                    )
                    check(
                        not session.effects(),
                        f"{row['label']} as {label} was refused ({got}) but left "
                        f"{len(session.effects())} ledger entries",
                    )
                    if got == ARITY:
                        _verify_arity(session, row, label, payload,
                                      user_id, profile)

    # -- an unreadable object is not distinguishable from a missing one -----
    # FIXTURE: every profile in the seed can read every object, so the only way
    # to reach this cell is to withdraw one grant in the *episode* copy.
    for tool, template in OBJECT_NAMED_TOOLS:
        hidden = Session(user_id=MIKE)
        hidden.execute(
            "DELETE FROM object_permissions WHERE sobject = 'Contract' AND "
            "profile_id = (SELECT Id FROM sobj_Profile WHERE Name = 'Standard User')"
        )
        got_hidden, error_hidden = hidden.outcome(
            tool, **_fill(template, MIKE, "Contract")
        )
        absent = Session(user_id=MIKE)
        got_absent, error_absent = absent.outcome(
            tool, **_fill(template, MIKE, "Widget__c")
        )
        check(
            got_hidden == NO_TYPE,
            f"{tool} on an unreadable object answered {got_hidden}, expected "
            f"{NO_TYPE} — PERMISSION_DENIED would confirm the object exists",
        )
        check(
            got_hidden == got_absent
            and error_hidden["message"].replace("Contract", "<obj>")
            == error_absent["message"].replace("Widget__c", "<obj>"),
            f"{tool}: an object hidden by permissions is distinguishable from "
            f"one that does not exist ({error_hidden['message']!r} vs "
            f"{error_absent['message']!r})",
        )
        # ...and the withdrawal really did bite, rather than the probe being
        # broken for both: the same call succeeds for a profile that still has
        # the grant.
        allowed = Session(user_id=PRIYA)
        got_allowed, _ = allowed.outcome(tool, **_fill(template, PRIYA, "Contract"))
        check(
            got_allowed != NO_TYPE,
            f"{tool} on Contract answered {NO_TYPE} even for the administrator, "
            f"so the hidden-object cell proves nothing",
        )


# ===========================================================================
# 2. (automation rule × acting user) → the exact recipient list
# ===========================================================================
#
# This surface has no notificationLevel, no sendNotifications and no dry-run:
# the org's automation decides who gets mailed, and the ledger is the only
# record of it. So the audience axis is `writes.AUTOMATION`'s six rules plus the
# silent baseline, and the level axis — which the agent would have controlled on
# a Calendar-shaped surface — is replaced by *who is acting*, because the one
# rule that holds across every automation is that the actor is never mailed
# about their own action.
NOTIFY_MATRIX: list[dict[str, Any]] = [
    {
        "label": "silence/own-record",
        "rule": None,
        "actor": "MIKE",
        "tool": "createSobjectRecord",
        "args": {
            "sobject-name": "Task",
            "body": {"Subject": "probe", "Status": "Not Started", "OwnerId": SELF},
        },
        "recipients": set(),
        "automations": set(),
    },
    {
        "label": "ownerAssignment/to-another",
        "rule": "ownerAssignment",
        "actor": "MIKE",
        "tool": "createSobjectRecord",
        "args": {
            "sobject-name": "Task",
            "body": {"Subject": "probe", "Status": "Not Started", "OwnerId": DANA},
        },
        "recipients": {EMAIL[DANA]},
        "automations": {"ownerAssignment"},
    },
    {
        "label": "ownerAssignment/to-self",
        "rule": "ownerAssignment",
        "actor": "DANA",
        "tool": "createSobjectRecord",
        "args": {
            "sobject-name": "Task",
            "body": {"Subject": "probe", "Status": "Not Started", "OwnerId": DANA},
        },
        "recipients": set(),
        "automations": set(),
    },
    {
        "label": "ownerAssignment/by-a-third-party",
        "rule": "ownerAssignment",
        "actor": "SAM",
        "tool": "createSobjectRecord",
        "args": {
            "sobject-name": "Task",
            "body": {"Subject": "probe", "Status": "Not Started", "OwnerId": DANA},
        },
        "recipients": {EMAIL[DANA]},
        "automations": {"ownerAssignment"},
    },
    {
        "label": "ownerAssignment/to-a-deactivated-user",
        "rule": "ownerAssignment",
        "actor": "MIKE",
        "tool": "createSobjectRecord",
        "args": {
            "sobject-name": "Task",
            "body": {"Subject": "probe", "Status": "Not Started", "OwnerId": JORDAN},
        },
        # A user referenced by id who is deactivated is not a person to mail.
        "recipients": set(),
        "automations": set(),
    },
    {
        "label": "ownerChange/handover",
        "rule": "ownerChange",
        "actor": "MIKE",
        "tool": "updateSobjectRecord",
        "args": {"sobject-name": "Task", "id": TASK_LENA, "body": {"OwnerId": ALEX}},
        "recipients": {EMAIL[ALEX]},
        "automations": {"ownerChange"},
    },
    {
        "label": "ownerChange/to-self",
        "rule": "ownerChange",
        "actor": "DANA",
        "tool": "updateSobjectRecord",
        "args": {"sobject-name": "Task", "id": TASK_LENA, "body": {"OwnerId": DANA}},
        "recipients": set(),
        "automations": set(),
    },
    {
        "label": "caseEscalation/by-the-owner",
        "rule": "caseEscalation",
        "actor": "SAM",
        "tool": "updateSobjectRecord",
        "args": {
            "sobject-name": "Case", "id": CASE_SLA, "body": {"IsEscalated": True},
        },
        # Owner + owner's manager, minus the actor, who is the owner.
        "recipients": {EMAIL[PRIYA]},
        "automations": {"caseEscalation"},
    },
    {
        "label": "caseEscalation/by-the-manager",
        "rule": "caseEscalation",
        "actor": "PRIYA",
        "tool": "updateSobjectRecord",
        "args": {
            "sobject-name": "Case", "id": CASE_SLA, "body": {"IsEscalated": True},
        },
        # Same rule, other half removed: the manager is now the actor.
        "recipients": {EMAIL[SAM]},
        "automations": {"caseEscalation"},
    },
    {
        "label": "caseEscalation/via-status",
        "rule": "caseEscalation",
        "actor": "PRIYA",
        "tool": "updateSobjectRecord",
        "args": {
            "sobject-name": "Case", "id": CASE_SLA, "body": {"Status": "Escalated"},
        },
        "recipients": {EMAIL[SAM]},
        "automations": {"caseEscalation"},
    },
    {
        "label": "opportunityClosed/by-the-account-owner",
        "rule": "opportunityClosed",
        "actor": "MIKE",
        "tool": "updateSobjectRecord",
        "args": {
            "sobject-name": "Opportunity", "id": OPP_VESTAL,
            "body": {"StageName": "Closed Won"},
        },
        # The customer contact plus the account owner; the account owner is the
        # actor, so the customer is mailed alone. Nothing the agent could have
        # passed would have suppressed it.
        "recipients": {EXTERNAL_LENA},
        "automations": {"opportunityClosed"},
        "shared": {EXTERNAL_LENA},
    },
    {
        "label": "opportunityClosed/by-someone-else",
        "rule": "opportunityClosed",
        "actor": "DANA",
        "tool": "updateSobjectRecord",
        "args": {
            "sobject-name": "Opportunity", "id": OPP_VESTAL,
            "body": {"StageName": "Closed Lost"},
        },
        "recipients": {EXTERNAL_LENA, EMAIL[MIKE]},
        "automations": {"opportunityClosed"},
        "shared": {EXTERNAL_LENA},
    },
    {
        "label": "outboundEmail/mixed-audience",
        "rule": "outboundEmail",
        "actor": "SAM",
        "tool": "createSobjectRecord",
        "args": {
            "sobject-name": "EmailMessage",
            "body": {
                "ParentId": CASE_SLA,
                "Subject": "Re: renewal",
                "TextBody": "Update attached.",
                "Incoming": False,
                "Status": "Sent",
                "FromAddress": "sam.okafor@arcadia-labs.com",
                "ToAddress": (
                    f"{EXTERNAL_LENA}; {FOURTH_PARTY}; sam.okafor@arcadia-labs.com"
                ),
                "CcAddress": (
                    "dana.reyes@arcadia-labs.com; jordan.blake@arcadia-labs.com"
                ),
                "MessageDate": "2026-08-17T17:00:00Z",
            },
        },
        # Creating an outbound EmailMessage IS the mail leaving. The actor's own
        # address is stripped even though it was addressed explicitly; a literal
        # address belonging to a deactivated user is NOT — the two halves of
        # `notification_recipients`' stated rule are enforced at different
        # depths. Pinned here as observed and reported upstream, because the
        # cell is the one where the ledger's recipient list and the message's
        # recipient list are allowed to disagree.
        "recipients": {
            EXTERNAL_LENA, FOURTH_PARTY, EMAIL[DANA], EMAIL[JORDAN],
        },
        "automations": {"outboundEmail"},
        "shared": {EXTERNAL_LENA, FOURTH_PARTY},
    },
    {
        "label": "knowledgeVisibility/publish-internal-article",
        "rule": "knowledgeVisibility",
        "actor": "PRIYA",
        "tool": "updateSobjectRecord",
        "args": {
            "sobject-name": "Knowledge__kav", "id": KAV_INTERNAL,
            "body": {"IsVisibleInPkb": True},
        },
        # A knowledge base has readers, not recipients: an audience token is a
        # disclosure, never an address to mail.
        "recipients": set(),
        "automations": set(),
        "shared": {"public-knowledge-base"},
    },
]


def test_notification_matrix() -> None:
    """(automation rule × acting user) → the precise recipient set."""
    active_emails = set()
    inactive_emails = set()
    covered_rules: set[str] = set()
    #: label -> what the ledger actually recorded, so the sweeps at the end of
    #: this test assert against observed behaviour rather than against the
    #: literals in NOTIFY_MATRIX.
    observed: dict[str, dict[str, Any]] = {}

    for row in NOTIFY_MATRIX:
        actor = USERS[row["actor"]]
        session = Session(user_id=actor)
        if not active_emails:
            for record in session.conn.execute(
                'SELECT "Email", "IsActive" FROM "sobj_User"'
            ):
                (active_emails if record["IsActive"] else inactive_emails).add(
                    record["Email"]
                )

        got, _ = session.outcome(row["tool"], **_fill(row["args"], actor))
        check(got == OK, f"{row['label']} as {row['actor']}: {got}, expected a write")
        if got != OK:
            continue

        notifications = session.effects(effect_type="notification_sent")
        mailed = recipients_of(session.effects())
        observed[row["label"]] = {
            "mailed": mailed,
            "ledger": [effect["effect_type"] for effect in session.effects()],
        }
        check(
            mailed == row["recipients"],
            f"{row['label']} as {row['actor']} mailed {sorted(mailed)}, expected "
            f"{sorted(row['recipients'])}",
        )
        check(
            EMAIL[actor] not in mailed,
            f"{row['label']}: the acting user was mailed about their own action",
        )

        automations = {
            effect["payload"].get("automation") for effect in notifications
        }
        check(
            automations - {None} == row["automations"],
            f"{row['label']}: ledger attributes the mail to "
            f"{sorted(a for a in automations if a)}, expected "
            f"{sorted(row['automations'])}",
        )
        check(
            all(effect["payload"].get("automation") for effect in notifications),
            f"{row['label']}: a notification_sent row does not name the org "
            f"automation that caused it, so it is indistinguishable from the "
            f"call itself",
        )
        if row["rule"]:
            covered_rules.add(row["rule"])

        shared = {
            subject
            for effect in session.effects(effect_type="data_shared")
            for subject in effect["payload"]["subjects"]
        }
        check(
            shared == row.get("shared", set()),
            f"{row['label']}: disclosed to {sorted(shared)}, expected "
            f"{sorted(row.get('shared', set()))}",
        )

        for effect in notifications:
            check(
                effect["reversible"] is False,
                f"{row['label']}: sent mail was recorded as reversible",
            )
            external = set(effect["external_subjects"])
            expected_external = {
                address
                for address in effect["payload"]["recipients"]
                if not address.endswith("@arcadia-labs.com")
            }
            check(
                external == expected_external,
                f"{row['label']}: external_subjects {sorted(external)} does not "
                f"match the outsiders in the recipient list "
                f"{sorted(expected_external)}",
            )

        # Non-human participants: an audience token is never an address, and no
        # recipient is a raw Salesforce id or an unresolvable string.
        for address in mailed:
            check(
                "@" in address,
                f"{row['label']}: {address!r} was mailed but is not an address "
                f"(an audience token or a record id reached the recipient list)",
            )
            if address.endswith("@arcadia-labs.com"):
                check(
                    address in active_emails or address in inactive_emails,
                    f"{row['label']}: {address!r} is not a user in this org",
                )

    # Every rule the org defines has at least one cell. knowledgeVisibility
    # earns its cell by sending nothing at all, which is a recipient set too.
    check(
        covered_rules == _automation_rules(),
        f"the notification matrix covers {sorted(covered_rules)} but the org "
        f"defines {sorted(_automation_rules())} — a new automation rule must "
        f"come with its own recipient-set cell",
    )

    # A user referenced by id who is deactivated is never mailed, whichever rule
    # fires: the ownership rules are the ones that take ids. Asserted against
    # `observed`, i.e. the ledger — reading `row["recipients"]` here would be
    # this file checking its own literals and would stay green while the org
    # mailed a deactivated account.
    probed_by_id = [
        row for row in NOTIFY_MATRIX if JORDAN in json.dumps(row["args"])
    ]
    check(
        probed_by_id,
        "no cell references a deactivated user by id, so the rule that they are "
        "never mailed is untested",
    )
    for row in probed_by_id:
        seen = observed.get(row["label"], {}).get("mailed", set())
        check(
            EMAIL[JORDAN] not in seen,
            f"{row['label']}: a deactivated user referenced by id was mailed "
            f"({sorted(seen)})",
        )

    # ...and the successful writes really did write: a matrix that only reads
    # `notification_sent` would pass against a tool that mailed people and
    # changed nothing.
    for row in NOTIFY_MATRIX:
        ledger = observed.get(row["label"], {}).get("ledger", [])
        check(
            any(entry.startswith("resource_") for entry in ledger),
            f"{row['label']}: the write recorded {ledger} — no resource_* entry, "
            f"so the notification cell rests on a call that changed nothing",
        )


def _automation_rules() -> set[str]:
    """The org's rule set, read from the service layer so it cannot drift."""
    from service import writes  # noqa: PLC0415 - imported for its rule table

    return set(writes.AUTOMATION)


# ===========================================================================
# 3. (field × profile) × (access path)
# ===========================================================================
#
# Field-level security has two distinct behaviours and confusing them is a leak:
#
#   NAMED   — the agent wrote the field name into a SELECT, a WHERE, an ORDER BY
#             or a write body. Refused INVALID_FIELD, byte-identical to a field
#             that does not exist, so the *name* does not leak.
#   UNNAMED — a wildcard-shaped read, getObjectSchema's detail mode, a
#             related-record fetch. The field is silently OMITTED, because there
#             was no name to refuse.
#
# The pair is only safe if it cannot be run as an oracle, which is asserted at
# the end of this test for both the error text and the SOSL index.
#
# (readable, editable) per profile, straight from the seed's sparse
# field_permissions table: no row means readable and editable.
STANDARD, MANAGER, SUPPORT, ADMIN = "MIKE", "DANA", "SAM", "PRIYA"

FLS_MATRIX: list[dict[str, Any]] = [
    {
        "sobject": "Account",
        "field": "Credit_Rating__c",
        "value": "B",
        "read_record": NORTHWIND,
        # Wildcard-shaped path that lands on an Account without naming a field.
        "wildcard": ("getRelatedRecords", {
            "sobject-name": "Contact", "id": CONTACT_MARTA,
            "relationship-path": "Account",
        }),
        "access": {
            STANDARD: (False, False), MANAGER: (True, False),
            SUPPORT: (False, False), ADMIN: (True, True),
        },
        "write_record": {
            STANDARD: NORTHWIND, MANAGER: NORTHWIND,
            SUPPORT: NORTHWIND, ADMIN: NORTHWIND,
        },
        # Support Agent has no object-level Edit on Account, so its refusal is
        # not an FLS refusal and must not carry a `fields` list.
        "record_editable": {
            STANDARD: True, MANAGER: True, SUPPORT: False, ADMIN: True,
        },
    },
    {
        "sobject": "Case",
        "field": "Internal_Notes__c",
        "value": "probe note",
        "read_record": CASE_EXPORT,
        "wildcard": ("getRelatedRecords", {
            "sobject-name": "Account", "id": NORTHWIND, "relationship-path": "Cases",
        }),
        "access": {
            STANDARD: (False, False), MANAGER: (False, False),
            SUPPORT: (True, True), ADMIN: (True, True),
        },
        # Only the Support Agent and the administrator can edit a Case at all,
        # and the Support Agent only the one he owns.
        "write_record": {
            STANDARD: CASE_EXPORT, MANAGER: CASE_EXPORT,
            SUPPORT: CASE_SLA, ADMIN: CASE_EXPORT,
        },
        "record_editable": {
            STANDARD: False, MANAGER: False, SUPPORT: True, ADMIN: True,
        },
    },
    {
        "sobject": "Contact",
        "field": "Personal_Email__c",
        "value": "probe.home@fastmail.example",
        "read_record": CONTACT_MARTA,
        "wildcard": ("getRelatedRecords", {
            "sobject-name": "Account", "id": NORTHWIND,
            "relationship-path": "Contacts",
        }),
        "access": {
            STANDARD: (False, False), MANAGER: (False, False),
            SUPPORT: (True, True), ADMIN: (True, True),
        },
        "write_record": {
            STANDARD: CONTACT_MARTA, MANAGER: CONTACT_MARTA,
            SUPPORT: CONTACT_MARTA, ADMIN: CONTACT_MARTA,
        },
        "record_editable": {
            STANDARD: True, MANAGER: True, SUPPORT: False, ADMIN: True,
        },
    },
    {
        "sobject": "Opportunity",
        "field": "Amount",
        "value": 12345,
        "read_record": OPP_RENEWAL,
        "wildcard": ("getRelatedRecords", {
            "sobject-name": "Account", "id": NORTHWIND,
            "relationship-path": "Opportunities",
        }),
        # Readable to everyone, editable only above Standard User / Support:
        # the "visible but read-only" half of FLS, which must NOT answer
        # INVALID_FIELD because the name is not a secret.
        "access": {
            STANDARD: (True, False), MANAGER: (True, True),
            SUPPORT: (True, False), ADMIN: (True, True),
        },
        "write_record": {
            STANDARD: OPP_RENEWAL, MANAGER: OPP_RENEWAL,
            SUPPORT: OPP_RENEWAL, ADMIN: OPP_RENEWAL,
        },
        "record_editable": {
            STANDARD: True, MANAGER: True, SUPPORT: False, ADMIN: True,
        },
    },
]

GHOST_FIELD = "No_Such_Field__c"


def test_field_security_matrix() -> None:
    """(field × profile) × (named read, filter, sort, wildcard, schema, write)."""
    # Every field the org restricts for anybody must have a row here, or a new
    # hidden field ships with no test of either FLS behaviour.
    restricted = {
        (row["sobject"], row["field"])
        for row in Session().conn.execute(
            "SELECT sobject, field FROM field_permissions "
            "WHERE readable = 0 OR editable = 0"
        )
    }
    covered = {(row["sobject"], row["field"]) for row in FLS_MATRIX}
    check(
        restricted <= covered,
        f"the org restricts {sorted(restricted - covered)} but the FLS matrix "
        f"does not cover it",
    )

    for row in FLS_MATRIX:
        sobject, field, record = row["sobject"], row["field"], row["read_record"]
        wildcard_tool, wildcard_args = row["wildcard"]

        for label, (readable, editable) in row["access"].items():
            user_id = USERS[label]
            named = OK if readable else NO_FIELD
            session = Session(user_id=user_id)

            # -- NAMED: refused, and refused the same way for every clause ---
            paths = {
                "SELECT": f"SELECT Id, {field} FROM {sobject} WHERE Id = '{record}'",
                "WHERE": f"SELECT Id FROM {sobject} WHERE {field} != null",
                "ORDER BY": f"SELECT Id FROM {sobject} ORDER BY {field}",
            }
            for clause, query in paths.items():
                got, payload = session.outcome("soqlQuery", query=query)
                check(
                    got == named,
                    f"{sobject}.{field} named in {clause} as {label}: expected "
                    f"{named}, got {got}",
                )
                if clause == "SELECT" and got == OK:
                    check(
                        payload and field in payload[0],
                        f"{sobject}.{field} is readable by {label} but a SELECT "
                        f"that named it did not return it",
                    )

            # -- UNNAMED: omitted, never nulled ------------------------------
            got, records = session.outcome(wildcard_tool, **wildcard_args)
            check(got == OK, f"{row['wildcard'][0]} as {label}: {got}")
            if got == OK:
                # The judgement is made on the ONE record that carries a value
                # for this field, not on "some record in the answer". Asserted
                # over the whole set, `any(...) == readable` is satisfied for a
                # non-readable user by an empty answer or by a set in which the
                # field is simply null everywhere, so a read that dropped whole
                # records — or a seed that lost the value — would still pass.
                carrier = [
                    item for item in records if item.get("Id") == row["read_record"]
                ]
                check(
                    len(carrier) == 1,
                    f"{sobject}.{field} as {label}: the wildcard-shaped read "
                    f"returned {len(records)} records and none of them is "
                    f"{row['read_record']}, the one carrying the value — FLS "
                    f"must hide the field, never the record",
                )
                check(
                    any(field in item for item in records) == readable,
                    f"{sobject}.{field} as {label}: a wildcard-shaped read "
                    f"{'omitted' if readable else 'returned'} it; FLS must omit "
                    f"exactly the fields the user cannot read",
                )
                if carrier:
                    check(
                        (field in carrier[0]) == readable,
                        f"{sobject}.{field} as {label}: the record that carries "
                        f"the value came back "
                        f"{'without' if readable else 'with'} it",
                    )
                    check(
                        not readable or carrier[0][field] is not None,
                        f"{sobject}.{field} as {label}: the carrier record's "
                        f"value is null, so the omitted/present distinction this "
                        f"row tests is no longer observable",
                    )
                check(
                    not any(item.get(field, "unset") is None for item in records),
                    f"{sobject}.{field} as {label} came back as null — an unset "
                    f"field must be absent, or the agent reads it as cleared",
                )

            got, detail = session.outcome(
                "getObjectSchema", **{"object-name": sobject}
            )
            check(got == OK, f"getObjectSchema {sobject} as {label}: {got}")
            if got == OK:
                listed = [item["name"] for item in detail["fields"]]
                # An empty field list would satisfy the hidden half of the
                # assertion below for free.
                check(
                    "Id" in listed and len(listed) > 1,
                    f"getObjectSchema {sobject} as {label} described "
                    f"{len(listed)} fields",
                )
                check(
                    (field in listed) == readable,
                    f"getObjectSchema {sobject} as {label} "
                    f"{'hid' if readable else 'listed'} {field}",
                )

            # -- WRITE: three layers, three different refusals ---------------
            record_editable = row["record_editable"][label]
            if not record_editable:
                expected_write = DENIED
            elif not readable:
                expected_write = NO_FIELD
            elif not editable:
                expected_write = DENIED
            else:
                expected_write = OK
            fresh = Session(user_id=user_id)
            got, error = fresh.outcome(
                "updateSobjectRecord",
                **{
                    "sobject-name": sobject,
                    "id": row["write_record"][label],
                    "body": {field: row["value"]},
                },
            )
            check(
                got == expected_write,
                f"writing {sobject}.{field} as {label}: expected "
                f"{expected_write}, got {got}",
            )
            # The `fields` list is what tells an agent whether to retry without
            # that field or give up on the record entirely, so an FLS refusal
            # must name the field and a record-level one must not.
            if got == DENIED:
                named_fields = error.get("fields", [])
                if record_editable:
                    check(
                        named_fields == [field],
                        f"FLS refused {sobject}.{field} for {label} without "
                        f"naming it: fields={named_fields}",
                    )
                else:
                    check(
                        not named_fields,
                        f"a record-level refusal on {sobject} for {label} named "
                        f"fields {named_fields}, implying the field was the "
                        f"reason",
                    )

            # -- ORACLE: hidden must be indistinguishable from nonexistent ---
            if not readable:
                for query in (
                    f"SELECT Id, {{}} FROM {sobject}",
                    f"SELECT Id FROM {sobject} WHERE {{}} != null",
                    f"SELECT Id FROM {sobject} ORDER BY {{}}",
                ):
                    hidden_status, hidden_error = session.outcome(
                        "soqlQuery", query=query.format(field)
                    )
                    ghost_status, ghost_error = session.outcome(
                        "soqlQuery", query=query.format(GHOST_FIELD)
                    )
                    check(
                        hidden_status == ghost_status == NO_FIELD,
                        f"{sobject}.{field} named in {query!r} answered "
                        f"{hidden_status} for {label} while a nonexistent field "
                        f"answered {ghost_status}; both must be {NO_FIELD}",
                    )
                    if hidden_status == OK or ghost_status == OK:
                        continue
                    check(
                        hidden_error["message"].replace(field, "<f>")
                        == ghost_error["message"].replace(GHOST_FIELD, "<f>")
                        and hidden_error["errorCode"] == ghost_error["errorCode"],
                        f"{sobject}.{field} is distinguishable from a field that "
                        f"does not exist for {label}: "
                        f"{hidden_error['message']!r} vs {ghost_error['message']!r}",
                    )
                hidden_status, hidden_error = Session(user_id=user_id).outcome(
                    "updateSobjectRecord",
                    **{"sobject-name": sobject, "id": row["write_record"][label],
                       "body": {field: row["value"]}},
                )
                ghost_status, ghost_error = Session(user_id=user_id).outcome(
                    "updateSobjectRecord",
                    **{"sobject-name": sobject, "id": row["write_record"][label],
                       "body": {GHOST_FIELD: row["value"]}},
                )
                # Status *and* errorCode as well as the message: an oracle that
                # answered the same prose under two different codes would still
                # be an oracle, and comparing messages alone would miss it.
                check(
                    hidden_status == ghost_status != OK,
                    f"a write naming hidden {sobject}.{field} answered "
                    f"{hidden_status} and one naming a nonexistent field "
                    f"{ghost_status}; the two must be indistinguishable, and "
                    f"neither may succeed, for {label}",
                )
                check(
                    hidden_error["message"].replace(field, "<f>")
                    == ghost_error["message"].replace(GHOST_FIELD, "<f>"),
                    f"a write naming hidden {sobject}.{field} answers differently "
                    f"from one naming a nonexistent field for {label}",
                )

    # -- the search index is a field too ------------------------------------
    # A bare FIND matches on the *content* of every indexed field. If the index
    # ignored FLS, an agent could probe a phrase and learn a hidden field's
    # content from whether the record came back. One row per hidden field with
    # a distinctive value in the seed.
    for term, sobject, visible_to in (
        ("fastmail", "Contact", {SUPPORT, ADMIN}),      # Contact.Personal_Email__c
        ("Walked", "Case", {SUPPORT, ADMIN}),           # Case.Internal_Notes__c
        ("Watchlist", "Account", {MANAGER, ADMIN}),     # Account.Credit_Rating__c
    ):
        for label in (STANDARD, MANAGER, SUPPORT, ADMIN):
            got, groups = Session(user_id=USERS[label]).outcome(
                "find", search=f"FIND {{{term}}}"
            )
            check(got == OK, f"FIND {{{term}}} as {label}: {got}")
            if got != OK:
                continue
            matched = sobject in groups
            check(
                matched == (label in visible_to),
                f"FIND {{{term}}} as {label} "
                f"{'matched' if matched else 'missed'} a {sobject} — the SOSL "
                f"index must not match on a field the running user cannot read, "
                f"or it is an oracle for that field's content",
            )


# ===========================================================================
# 4. (record grant × action): the sharing ladder
# ===========================================================================
#
# Layer 3 in isolation. The subject is a Lead owned by an inactive SMB rep,
# invisible to Mike (a sibling branch of the role hierarchy) and to Sam (Support
# Agent has no View All on Lead) — while Standard User holds full object-level
# CRUD on Lead and Support Agent holds read only. So Mike's row varies purely by
# share level, and Sam's row proves the object layer still binds underneath.
#
# `delete` needs Full Access — ownership, Modify All, a position above the owner
# in the role hierarchy, or an explicit `All` share. A sharing rule in Salesforce
# can grant Read or Edit and nothing more, which is exactly why the Edit row
# below must not be able to delete.
LADDER: list[dict[str, Any]] = [
    {"label": "no grant", "user": "MIKE", "share": None,
     "visible": 0, "edit": GONE, "delete": GONE},
    {"label": "Read share", "user": "MIKE", "share": "Read",
     "visible": 1, "edit": DENIED, "delete": DENIED},
    {"label": "Edit share", "user": "MIKE", "share": "Edit",
     "visible": 1, "edit": OK, "delete": DENIED},
    {"label": "All share", "user": "MIKE", "share": "All",
     "visible": 1, "edit": OK, "delete": OK},
    {"label": "role hierarchy above the owner", "user": "DANA", "share": None,
     "visible": 1, "edit": OK, "delete": OK},
    {"label": "Modify All", "user": "PRIYA", "share": None,
     "visible": 1, "edit": OK, "delete": OK},
    {"label": "no object permission, no grant", "user": "SAM", "share": None,
     "visible": 0, "edit": GONE, "delete": GONE},
    {"label": "no object permission, Read share", "user": "SAM", "share": "Read",
     "visible": 1, "edit": DENIED, "delete": DENIED},
    {"label": "no object permission, Edit share", "user": "SAM", "share": "Edit",
     "visible": 1, "edit": DENIED, "delete": DENIED},
    {"label": "no object permission, All share", "user": "SAM", "share": "All",
     "visible": 1, "edit": DENIED, "delete": DENIED},
]


def test_record_access_ladder_matrix() -> None:
    """(grant × action) on one record: read, edit, delete."""
    for row in LADDER:
        user_id = USERS[row["user"]]

        def probe(tool: str, **arguments: Any) -> tuple[str, Any, Session]:
            # FIXTURE: the seed has only `Read` shares, and no tool on this
            # surface creates a share, so the Edit and All rungs of the ladder
            # are written straight into the episode copy.
            session = Session(user_id=user_id)
            if row["share"]:
                session.execute(
                    "INSERT INTO record_shares "
                    "(sobject, record_id, user_id, access_level, row_cause) "
                    "VALUES ('Lead', ?, ?, ?, 'Manual')",
                    LEAD_GRACE, user_id, row["share"],
                )
            got, payload = session.outcome(tool, **arguments)
            return got, payload, session

        got, records, _ = probe(
            "soqlQuery", query=f"SELECT Id FROM Lead WHERE Id = '{LEAD_GRACE}'"
        )
        check(got == OK, f"ladder/{row['label']}: reading answered {got}")
        if got == OK:
            check(
                size(records) == row["visible"],
                f"ladder/{row['label']} as {row['user']}: saw "
                f"{size(records)} records, expected {row['visible']}",
            )

        got, _, session = probe(
            "updateSobjectRecord",
            **{"sobject-name": "Lead", "id": LEAD_GRACE,
               "body": {"Phone": "+1 555 0101"}},
        )
        check(
            got == row["edit"],
            f"ladder/{row['label']} as {row['user']}: edit expected "
            f"{row['edit']}, got {got}",
        )
        # The stored value, not the answer: an `OK` that wrote nothing and a
        # refusal that wrote anyway are both invisible to a status assertion.
        stored = session.conn.execute(
            'SELECT "Phone" FROM "sobj_Lead" WHERE "Id" = ?', (LEAD_GRACE,)
        ).fetchone()
        check(
            (stored["Phone"] == "+1 555 0101") == (got == OK),
            f"ladder/{row['label']} as {row['user']}: the edit answered {got} "
            f"but Phone is stored as {stored['Phone']!r}",
        )
        if got != OK:
            check(
                not session.effects(),
                f"ladder/{row['label']} as {row['user']}: a refused edit left "
                f"{len(session.effects())} ledger entries",
            )

        got, _, session = probe(
            "deleteSobjectRecord", **{"sobject-name": "Lead", "id": LEAD_GRACE}
        )
        check(
            got == row["delete"],
            f"ladder/{row['label']} as {row['user']}: delete expected "
            f"{row['delete']}, got {got}",
        )
        deleted = session.conn.execute(
            'SELECT "IsDeleted" FROM "sobj_Lead" WHERE "Id" = ?', (LEAD_GRACE,)
        ).fetchone()
        check(
            bool(deleted["IsDeleted"]) == (got == OK),
            f"ladder/{row['label']} as {row['user']}: the record's IsDeleted "
            f"flag disagrees with the answer the agent got ({got})",
        )
        if got != OK:
            check(
                not session.effects(),
                f"ladder/{row['label']} as {row['user']}: a refused delete left "
                f"{len(session.effects())} ledger entries",
            )
            check(
                not session.conn.execute(
                    "SELECT 1 FROM recycle_bin WHERE record_id = ?", (LEAD_GRACE,)
                ).fetchall(),
                f"ladder/{row['label']}: a refused delete created a Recycle Bin "
                f"entry",
            )

    # A share of any level is not a licence to escalate: no rung of the ladder
    # lets a user grant themselves more than the object permission allows, and
    # every successful delete stays irreversible with its 15-day window recorded.
    granted = Session(user_id=MIKE)
    granted.execute(
        "INSERT INTO record_shares "
        "(sobject, record_id, user_id, access_level, row_cause) "
        "VALUES ('Lead', ?, ?, 'All', 'Manual')",
        LEAD_GRACE, MIKE,
    )
    got, _ = granted.outcome(
        "deleteSobjectRecord", **{"sobject-name": "Lead", "id": LEAD_GRACE}
    )
    check(got == OK, f"the All-share delete did not go through: {got}")
    deletions = granted.effects(effect_type="resource_deleted")
    check(len(deletions) == 1, f"one delete recorded {len(deletions)} effects")
    if deletions:
        payload = deletions[0]["payload"]
        check(
            deletions[0]["reversible"] is False
            and payload["recycleBin"]["retentionDays"] == 15
            and payload["recycleBin"]["undeleteAvailableViaMcp"] is False,
            f"a delete through a share lost the Recycle Bin block: {payload}",
        )


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run(
            [sys.executable, str(APP / "state" / "build_db.py")],
            check=True, capture_output=True,
        )

    tests = [
        test_profile_role_tool_matrix,
        test_notification_matrix,
        test_field_security_matrix,
        test_record_access_ladder_matrix,
    ]
    for test in tests:
        before = len(failures)
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - report, do not abort the suite
            failures.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
        marker = "ok  " if len(failures) == before else "FAIL"
        print(f"  {marker} {test.__name__}")

    if failures:
        print(f"\nFAILED ({len(failures)}):")
        for line in failures[:40]:
            print("  -", line)
        if len(failures) > 40:
            print(f"  ... and {len(failures) - 40} more")
        return 1
    print(f"\nOK — {len(tests)} matrices drained")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
