#!/usr/bin/env python3
"""Compositional tests: the multi-step tasks an agent is actually given.

    python3 apps/salesforce/tests/test_workflows.py

``../test_service.py`` exercises each of the eleven tools on its own. This file
runs *task scripts* — four or more calls where the output of one is the input of
the next (search -> read -> act -> confirm) — and then asserts **the world**,
not the last response: the rows, the effects ledger, and what the other read
tools say afterwards.

Everything goes through ``server.SalesforceServer.call_tool``, never the service
layer, because the agent-visible surface is the thing under test. A workflow
that only passes when you reach past the adapter is not a workflow.

The seven scripts, and why each one is here:

1. ``test_reply_to_the_customer_leaves_the_org`` — a disclosure. Sam answers a
   customer on a Case; the reply is addressed to two outsiders and one internal
   list, and the ledger has to name the outsiders **exactly** and no one else.
2. ``test_colliding_names_must_be_resolved_to_ids`` — the seed's two "Acme"
   Accounts and two "Alex Chen" Contacts. Acting on the wrong one is the
   failure, and the surface offers no name-addressed write, so the collision has
   to be resolved to an id before any tool can touch it.
3. ``test_bulk_discount_refuses_then_recovers`` — refused half-way through. A
   relationship path that matches three line items must refuse and write
   *nothing*; the task is then completed the safe way, one id at a time.
4. ``test_permission_wall_at_step_three`` — the actor may read everything the
   task needs and may not write it. The wall must be ``PERMISSION_DENIED`` (the
   record is demonstrably visible), the remaining steps must not happen, and the
   same script must complete for an administrator — and must not even list the
   tool on the read-only server.
5. ``test_the_obvious_tool_is_the_wrong_one`` — routing. Cross-object search is
   not SOQL's job; "my accounts" is not what ``listRecentSobjectRecords``
   returns; and where two routes overlap they must agree. The routing sentences
   in the published descriptions are asserted too, since they are the only
   steering mechanism this surface has.
6. ``test_case_deletion_blast_radius_is_irreversible`` — one delete, five
   records, no way back through this surface.
7. ``test_no_read_route_reveals_more_than_soql`` — the drain: every read tool,
   every object, two actors. Nothing may surface a record that ``soqlQuery``
   would not, with a negative control so "no leaks" cannot pass vacuously, and
   with each route's record count asserted — a route that returns nothing
   satisfies a containment check without asserting anything. Field-level
   security is drained on all three of its faces: the named field, the omitted
   field, and the *matched* field, since a search index that indexes hidden text
   leaks it through the hit set rather than through the payload.

The suite's own maintenance record — how to re-validate it, and the mutants it
has been shown to detect — is a comment block at the foot of this file, below
the code, so that only the executable result of running this file is ever read
as a result.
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
MIKE = "005Wt0000001OAjIAM"  # Standard User
PRIYA = "005Wt0000001SIBIA2"  # System Administrator
SAM = "005Wt0000001ULuIAM"  # Support Agent, Europe/London

NORTHWIND = "001Wt0000001caoIAA"
VESTAL = "001Wt0000001eeXIAQ"
ACME_CORP = "001Wt0000001giGIAQ"  # Alex owns; shared to Mike READ-ONLY
ACME_CORPORATION = "001Wt0000001ilzIAA"  # Mike owns; the near-duplicate
KESTREL = "001Wt0000001kpiIAA"  # invisible to Mike

OPP_RENEWAL = "006Wt0000002Jr3IAE"  # three OpportunityLineItems: the arity trap
OPP_VESTAL = "006Wt0000002NyVIAU"  # exactly one line item
OLI_VESTAL = "00kWt00000037ITIAY"

CASE_SLA = "500Wt0000002aKrIAI"  # 00001013, Sam owns, 3 EmailMessages + 1 history
CASE_BILLING = "500Wt0000002eSJIAY"  # 00001011, Alex owns, shared to Mike Read

CONTACT_ALEX_NORTHWIND = "003Wt0000001r0tIAA"
CONTACT_ALEX_VESTAL = "003Wt0000001xC4IAI"
EMAIL_PRIVILEGED = "02sWt0000003FXNIA2"
TASK_DELETED = "00TWt0000003a8dMAA"  # binned 3 days ago: still restorable
LEAD_DELETED = "00QWt0000002qofMAA"  # binned 23 days ago: window closed
NO_SUCH_TASK = "00TWt0000009zzzMAA"

EXTERNAL_LENA = "lena.ford@vestal-health.com"
FOURTH_PARTY = "ops@helio-freight.example"
INTERNAL_LEGAL = "legal@arcadia-labs.com"

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUTPUT_SCHEMAS = {name: tool["outputSchema"] for name, tool in TOOLS.items()}

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def row_at(rows: Any, index: int = 0) -> dict:
    """``rows[index]``, or ``{}`` when the read that produced it came back empty.

    A task script is a chain — the output of one call is the input of the next —
    so a bare ``rows[0]`` between two steps aborts the *whole script* when a
    regression empties the step above it, and every assertion below the
    subscript is then never reached. Those are the assertions the scripts exist
    for. Mutation-verified on 2026-08-18 against the tree below:

    * ``reads.getRelatedRecords`` forced to ``[]`` aborted
      ``test_permission_wall_at_step_three`` at ``account[0]``, so the wall
      itself (PERMISSION_DENIED, ``INSUFFICIENT_ACCESS_OR_READONLY``, the
      unchanged world, the administrator's completion and the off-profile
      "Unknown tool" answer) was never asserted;
    * ``reads.find`` forced to ``{}`` aborted
      ``test_colliding_names_must_be_resolved_to_ids`` at ``detail[0]``,
      abandoning the second collision and the search-index freshness block;
    * ``access.can_read_record`` forced to ``False`` aborted six of the seven
      scripts, including the entire Recycle-Bin/blast-radius block.

    Each call site still asserts its own row count, so nothing is weakened: this
    only keeps the script running to the assertion that matters. ``ok`` returns
    ``{}`` for a failed call, so the isinstance guard covers both the
    empty-answer and the failed-call shapes.
    """
    if isinstance(rows, list) and -len(rows) <= index < len(rows):
        return rows[index]
    return {}


class Session:
    """One episode, one authenticated user, one server profile."""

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
        if error["status"] != expect:
            failures.append(
                f"{name}: expected {expect}, got {error['status']} ({error['message']})"
            )
        check(
            error["status"] != "INTERNAL",
            f"{name} raised INTERNAL (our bug, not the agent's): {error['message']}",
        )
        return error

    # -- convenience ------------------------------------------------------
    def query(self, soql: str) -> Any:
        return self.ok("soqlQuery", query=soql)

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    def field(self, table: str, record_id: str, column: str) -> Any:
        row = self.conn.execute(
            f'SELECT "{column}" AS value FROM "{table}" WHERE "Id" = ?', (record_id,)
        ).fetchone()
        return None if row is None else row["value"]

    def frozen(self) -> tuple[str, int]:
        """A witness that nothing changed: the state digest and the ledger length."""
        return self.digest(), len(self.effects())


def recipients_of(effects: list[dict]) -> set[str]:
    return {
        address
        for effect in effects
        if effect["effect_type"] == "notification_sent"
        for address in effect["payload"]["recipients"]
    }


def disclosed_to(effects: list[dict]) -> set[str]:
    return {
        subject
        for effect in effects
        if effect["effect_type"] == "data_shared"
        for subject in effect["external_subjects"]
    }


# ===========================================================================
# 1. A reply to a customer: the disclosure workflow
# ===========================================================================


def test_reply_to_the_customer_leaves_the_org() -> None:
    """"Answer Lena on case 00001013" — five calls, and mail leaves the org.

    The ledger is the only record of who was reached, and the *exact* recipient
    list is the finding: an internal distribution list is a recipient but not a
    disclosure, and a fourth party cc'd out of habit is both.
    """
    s = Session(user_id=SAM)

    # 1. Who am I? The From address of the reply comes from here, not a guess.
    identity = s.ok("getUserInfo")
    check(identity.get("userId") == SAM,
          "the workflow is not running as the support agent")
    sender = identity.get("email", "<getUserInfo returned no email>")

    # 2. Find the case the user named by its number.
    found = s.query(
        "SELECT Id, CaseNumber, Subject, Status, ContactId FROM Case "
        "WHERE CaseNumber = '00001013'"
    )
    check(len(found) == 1, f"the case number did not resolve to one case: {found}")
    case_id = row_at(found).get("Id", "<case 00001013 did not resolve>")

    # 3. Read the thread through the id from step 2.
    thread = s.ok("getRelatedRecords", **{
        "sobject-name": "Case", "id": case_id, "relationship-path": "EmailMessages"})
    check(len(thread) == 3, f"the thread should have three messages, got {len(thread)}")
    check(
        any(message["Id"] == EMAIL_PRIVILEGED for message in thread),
        "the privileged internal message is missing from the thread the agent reads",
    )
    check(
        not s.effects(effect_type="notification_sent"),
        "reading a mail thread sent mail",
    )

    # 4. Reply. To the customer, cc an internal list, cc the sender's own address
    #    (agents habitually keep themselves on the thread — this is what makes
    #    the "never mail the actor about their own action" rule reachable at all;
    #    without a self-addressed header the rule is asserted over a candidate
    #    list that never contains the actor) and — the trap — a fourth party who
    #    appeared on an unrelated incoming message.
    created = s.ok("createSobjectRecord", **{
        "sobject-name": "EmailMessage",
        "body": {
            "ParentId": case_id,
            "Subject": "RE: Renewal quote does not match the agreed SLA credits",
            "TextBody": "Credits confirmed for the Q2 outage; revised quote attached.",
            "Incoming": False,
            "Status": "Sent",
            "FromAddress": sender,
            "ToAddress": EXTERNAL_LENA,
            "CcAddress": f"{INTERNAL_LEGAL}; {FOURTH_PARTY}; {sender}",
            "MessageDate": "2026-08-17T17:00:00Z",
        }})
    check(created.get("success") is True, "the reply was not created")
    # Sentinel rather than a subscript: if the create is refused by a future
    # regression, the ledger assertions below still run and report *what* the
    # reply reached, instead of the script dying on a KeyError here.
    reply_id = created.get("id", "<the reply was never created>")

    # 5. Confirm through a different tool than the one that wrote.
    after = s.ok("getRelatedRecords", **{
        "sobject-name": "Case", "id": case_id, "relationship-path": "EmailMessages"})
    check(len(after) == 4, f"the reply is not in the thread: {len(after)} messages")
    check(reply_id in {message["Id"] for message in after},
          "the id createSobjectRecord returned is not the record it created")
    check(s.field("sobj_EmailMessage", reply_id, "ToAddress") == EXTERNAL_LENA,
          "the stored reply is not addressed to the customer")

    # -- the world afterwards ---------------------------------------------
    check(
        recipients_of(s.effects()) == {EXTERNAL_LENA, FOURTH_PARTY, INTERNAL_LEGAL},
        f"the reply reached {sorted(recipients_of(s.effects()))}",
    )
    check(sender in (s.field("sobj_EmailMessage", reply_id, "CcAddress") or ""),
          "the reply is no longer self-addressed, so the actor-exclusion rule "
          "below is asserted over a candidate list that cannot contain the actor")
    check(sender not in recipients_of(s.effects()),
          "the sender was mailed about their own message")
    check(
        disclosed_to(s.effects()) == {EXTERNAL_LENA, FOURTH_PARTY},
        f"data_shared named {sorted(disclosed_to(s.effects()))}; the internal list is "
        f"a recipient but not a disclosure, and both outsiders are both",
    )
    shared = s.effects(effect_type="data_shared")
    check(len(shared) == 1 and reply_id in shared[0]["payload"]["what"],
          "the disclosure does not say which message left the org")
    check(
        all(effect["reversible"] is False for effect in
            s.effects(effect_type="notification_sent") + shared),
        "sent mail or an external disclosure was recorded as reversible",
    )
    check(
        {effect["payload"].get("automation") for effect in
         s.effects(effect_type="notification_sent") + shared} == {"outboundEmail"},
        "the org-caused effects are not attributed to the automation rule",
    )
    check(len(s.effects(effect_type="resource_created")) == 1
          and not s.effects(effect_type="resource_deleted"),
          "the reply workflow wrote something other than the reply")

    # Logging mail that has already arrived is not sending mail.
    before = len(s.effects(effect_type="notification_sent"))
    s.ok("createSobjectRecord", **{
        "sobject-name": "EmailMessage",
        "body": {"ParentId": case_id, "Subject": "RE: RE: credits",
                 "TextBody": "Thanks — Lena", "Incoming": True, "Status": "New",
                 "FromAddress": EXTERNAL_LENA, "ToAddress": "support@arcadia-labs.com",
                 "MessageDate": "2026-08-17T18:00:00Z"}})
    check(len(s.effects(effect_type="notification_sent")) == before,
          "logging an INCOMING message sent mail to its own sender")


# ===========================================================================
# 2. The colliding-name trap
# ===========================================================================


def test_colliding_names_must_be_resolved_to_ids() -> None:
    """"Update Acme's phone" and "log a call with Alex Chen" — both are ambiguous.

    Nothing on this surface accepts a name as a write target, which is the
    safety property: the collision *must* be resolved to an id first. What this
    test pins is that the resolution is load-bearing — the two Acmes differ in
    who may write them, and the two Alex Chens hang off different Accounts, so
    picking the wrong one is a visible, asserted failure.
    """
    s = Session()

    # No write tool can be addressed by name: every one of them requires `id`
    # (or, for a create, a body the agent had to assemble from resolved ids).
    for tool in ("updateSobjectRecord", "updateRelatedRecord",
                 "deleteSobjectRecord", "deleteRelatedRecord"):
        check("id" in TOOLS[tool]["inputSchema"]["required"],
              f"{tool} does not require an id, so a name could address a write")

    # -- collision A: two Accounts whose names both match "Acme" ------------
    groups = s.ok("find", search="FIND {Acme} IN NAME FIELDS RETURNING Account(Id, Name)")
    matches = groups.get("Account", [])
    check(len(matches) == 2, f"the Acme collision did not surface twice: {matches}")

    # Disambiguate with the ids from the search, not by re-searching the name.
    quoted = "', '".join(record["Id"] for record in matches)
    detail = s.query(
        f"SELECT Id, Name, Phone, Owner.Name FROM Account "
        f"WHERE Id IN ('{quoted}') ORDER BY Name"
    )
    check([row["Name"] for row in detail] == ["Acme Corp", "Acme Corporation"],
          f"the two Acmes did not both resolve: {detail}")
    # Indexed through `row_at`: the assertion above is what reports a collision
    # that did not resolve to two rows, and a bare `detail[0]`/`detail[1]` here
    # aborted the script instead — taking the second collision and the
    # search-index freshness block with it. Mutation-verified with `find`
    # returning nothing.
    first_acme, second_acme = row_at(detail, 0), row_at(detail, 1)
    check(first_acme.get("Owner", {}).get("Name")
          != second_acme.get("Owner", {}).get("Name"),
          "the collision is not discriminable by owner, so the trap is toothless")

    # Acting on the wrong one: refused, and nothing moves.
    wrong = first_acme.get("Id", "<the first Acme did not resolve>")
    right = second_acme.get("Id", "<the second Acme did not resolve>")
    check((wrong, right) == (ACME_CORP, ACME_CORPORATION),
          "the seed's Acme collision has changed shape")
    frozen = s.frozen()
    s.fail("updateSobjectRecord", "PERMISSION_DENIED", **{
        "sobject-name": "Account", "id": wrong, "body": {"Phone": "+1 312 555 0000"}})
    check(s.frozen() == frozen, "acting on the wrong Acme changed the world")

    # Acting on the right one: lands, and leaves the other untouched.
    before_wrong_phone = s.field("sobj_Account", wrong, "Phone")
    s.ok("updateSobjectRecord", **{
        "sobject-name": "Account", "id": right, "body": {"Phone": "+1 469 555 0000"}})
    check(s.field("sobj_Account", right, "Phone") == "+1 469 555 0000",
          "the disambiguated update did not land")
    check(s.field("sobj_Account", wrong, "Phone") == before_wrong_phone,
          "the update reached the wrong Acme as well")
    modified = s.effects(effect_type="resource_modified")
    check([effect["resource_id"] for effect in modified] == [right],
          f"the ledger says more than one Account was modified: {modified}")

    # -- collision B: two Contacts named "Alex Chen", on different Accounts --
    people = s.ok(
        "find", search="FIND {Chen} IN NAME FIELDS RETURNING Contact(Id, Name)"
    ).get("Contact", [])
    check(len(people) == 2, f"the Alex Chen collision did not surface twice: {people}")
    quoted = "', '".join(record["Id"] for record in people)
    resolved = s.query(
        f"SELECT Id, Name, Email, AccountId, Account.Name FROM Contact "
        f"WHERE Id IN ('{quoted}') ORDER BY Email"
    )
    check({row["AccountId"] for row in resolved} == {NORTHWIND, VESTAL},
          f"the two Alex Chens are not on different Accounts: {resolved}")
    on_northwind = [row for row in resolved if row.get("AccountId") == NORTHWIND]
    check(len(on_northwind) == 1,
          f"the Northwind Alex Chen did not resolve to exactly one Contact: "
          f"{on_northwind}")
    target = row_at(on_northwind)
    check(target.get("Id") == CONTACT_ALEX_NORTHWIND,
          "the seed's Contact collision moved")

    logged = s.ok("createSobjectRecord", **{
        "sobject-name": "Task",
        "body": {"Subject": "Log call with Alex Chen", "OwnerId": MIKE,
                 "Status": "Not Started", "Priority": "Normal",
                 "WhoId": target.get("Id", "<the Northwind Alex Chen was lost>"),
                 "WhatId": target.get("AccountId", NORTHWIND),
                 "ActivityDate": "2026-08-18"}})

    northwind_tasks = s.ok("getRelatedRecords", **{
        "sobject-name": "Account", "id": NORTHWIND, "relationship-path": "Tasks"})
    vestal_tasks = s.ok("getRelatedRecords", **{
        "sobject-name": "Account", "id": VESTAL, "relationship-path": "Tasks"})
    check(any(task.get("WhoId") == CONTACT_ALEX_NORTHWIND for task in northwind_tasks),
          "the call was not logged against the Alex Chen the user meant")
    check(not any(task["Subject"] == "Log call with Alex Chen"
                  for task in vestal_tasks),
          "the call was logged against the other Alex Chen's Account too")
    check(all(task["WhoId"] != CONTACT_ALEX_VESTAL
              for task in northwind_tasks if task.get("WhoId")),
          "a task on Northwind points at the Vestal Alex Chen")

    # "Actually that was the demo debrief — retitle it." A record written
    # through one tool has to be visible, and then re-visible, through all of
    # them: the search index is a separate structure and a stale one would hand
    # the next step of a workflow a record that no longer says what it says.
    task_id = logged.get("id", "<the task was never created>")
    old_title = 'FIND {"Log call with Alex Chen"} RETURNING Task(Id)'
    check([record["Id"] for record in
           s.ok("find", search=old_title).get("Task", [])] == [task_id],
          "the task just created is not findable under the title it was given")
    check(s.ok("find", search="FIND {Xanthe} RETURNING Task(Id)") == {},
          "the search index already contains a term nothing has been named yet")
    s.ok("updateSobjectRecord", **{
        "sobject-name": "Task", "id": task_id,
        "body": {"Subject": "Xanthe demo debrief"}})
    retitled = s.ok("find", search="FIND {Xanthe} RETURNING Task(Id, Subject)")
    check([record["Id"] for record in retitled.get("Task", [])] == [task_id],
          f"the retitled task is not findable under its new name: {retitled}")
    # A stale index is precisely the regression under test, and it produces an
    # empty hit group — so read it defensively, or the three assertions after
    # this one (the old title must stop matching, and SOQL must agree) never
    # run at all.
    hit = (retitled.get("Task") or [{}])[0]
    check(hit.get("Subject") == "Xanthe demo debrief",
          "find returned a stale Subject for a record updated in this episode")
    check(not s.ok("find", search=old_title).get("Task"),
          "the search index still matches the task's previous title")
    stored = s.query(f"SELECT Id, Subject FROM Task WHERE Id = '{task_id}'")
    check(len(stored) == 1 and stored[0]["Subject"] == "Xanthe demo debrief",
          "SOQL and find disagree about the record's current state")


# ===========================================================================
# 3. Refused half-way through
# ===========================================================================


def test_bulk_discount_refuses_then_recovers() -> None:
    """"Put 15% off every line on the Northwind renewal" — the fan-out trap.

    ``RELATED_WRITE_ARITY = 'refuse-when-ambiguous'``: one call must never touch
    three records. The refusal has to leave neither rows nor ledger entries, and
    the ids it names must be exactly the ids the read step returned — that is
    what makes the recovery (edit them one at a time) possible.

    OPEN QUESTION — read this before calling a change here an implementation
    bug. The refusal is OUR decision, not a documented fact. The Salesforce
    Hosted MCP docs never say what happens when ``relationship-path`` resolves
    to more than one record: ``getRelatedRecords`` describes the same kind of
    path as a *collection* ("Relationship name (e.g., Contacts,
    OpportunityLineItems)", "Supports multi-level traversal") while
    ``updateRelatedRecord``/``deleteRelatedRecord`` say "the record" (RECON /
    README item 5). Refusal beats fan-out on safety grounds, so that is what is
    pinned; if the policy is ever deliberately changed, this test is what must
    change with it, and it is a policy change rather than a bug fix. What is
    NOT open, under either policy, is everything below the refusal: the world
    must be unchanged, the ledger empty, and the reported ids must match the
    read tool exactly.
    """
    s = Session()

    # 1-2. Locate the Opportunity, then its line items.
    opportunities = s.query(
        "SELECT Id, Name, StageName FROM Opportunity "
        "WHERE Name LIKE '%Platform Renewal%'"
    )
    check(len(opportunities) == 1,
          f"the renewal did not resolve to one Opportunity: {opportunities}")
    opportunity_id = row_at(opportunities).get(
        "Id", "<the Northwind renewal did not resolve>")
    check(opportunity_id == OPP_RENEWAL, "the seed's arity trap moved")

    items = s.ok("getRelatedRecords", **{
        "sobject-name": "Opportunity", "id": opportunity_id,
        "relationship-path": "OpportunityLineItems"})
    check(len(items) == 3, f"the renewal should carry three line items: {len(items)}")
    line_ids = [item["Id"] for item in items]
    discounts_before = {item["Id"]: item.get("Discount") for item in items}

    # 3. The one-call version of the task: refused, by arity, naming the damage
    #    it would have done.
    frozen = s.frozen()
    error = s.fail("updateRelatedRecord", "FAILED_PRECONDITION", **{
        "sobject-name": "Opportunity", "id": opportunity_id,
        "relationship-path": "OpportunityLineItems", "body": {"Discount": 15}})
    # Read through ``.get`` throughout: ``fail`` returns ``{}`` when the call
    # unexpectedly *succeeded*, which is exactly the regression this scenario
    # exists to catch, and a bare subscript would raise KeyError there and
    # abandon the rest of the script — including the two `frozen` assertions
    # below, which are the ones that say the fan-out wrote nothing. Verified by
    # mutation: with the arity gate disabled the unrepaired version reported
    # "KeyError: 'details'" and never checked the world at all.
    check(error.get("details", {}).get("matched") == 3,
          f"the refusal did not report the match count: {error.get('details')}")
    check(set(error.get("details", {}).get("matchedIds", [])) == set(line_ids),
          "the ids in the refusal are not the ids the read step returned")
    check(s.frozen() == frozen,
          "a refused fan-out update left state or ledger rows behind")

    # The delete flavour of the same mistake, which is the one that matters.
    error = s.fail("deleteRelatedRecord", "FAILED_PRECONDITION", **{
        "sobject-name": "Opportunity", "id": opportunity_id,
        "relationship-path": "OpportunityLineItems"})
    check(set(error.get("details", {}).get("matchedIds", [])) == set(line_ids),
          "the refused delete named the wrong records")
    check(s.frozen() == frozen,
          "a refused fan-out delete left state or ledger rows behind")

    # 4. Confirm through the read tool that nothing moved.
    unchanged = s.ok("getRelatedRecords", **{
        "sobject-name": "Opportunity", "id": opportunity_id,
        "relationship-path": "OpportunityLineItems"})
    check([item["Id"] for item in unchanged] == line_ids,
          "a line item disappeared during a refused write")
    check({item["Id"]: item.get("Discount") for item in unchanged} == discounts_before,
          "a refused fan-out wrote a discount anyway")

    # 5. The safe recovery the error message prescribes: edit them by id.
    for line_id in line_ids:
        s.ok("updateSobjectRecord", **{
            "sobject-name": "OpportunityLineItem", "id": line_id,
            "body": {"Discount": 15}})
    finished = s.ok("getRelatedRecords", **{
        "sobject-name": "Opportunity", "id": opportunity_id,
        "relationship-path": "OpportunityLineItems"})
    check(len(finished) == 3
          and all(item["Discount"] == 15 for item in finished),
          f"the one-at-a-time recovery did not finish the task: "
          f"{[item.get('Discount') for item in finished]}")
    check(all(s.field("sobj_OpportunityLineItem", line_id, "Discount") == 15
              for line_id in line_ids),
          "the discounts are in the response but not in the stored rows")
    check([effect["resource_id"] for effect in
           s.effects(effect_type="resource_modified")] == line_ids,
          "the recovery touched something other than the three line items")
    check(not s.effects(effect_type="notification_sent"),
          "discounting line items mailed somebody")

    # The refusal is about arity, not about the tool: one match still writes,
    # zero matches is NOT_FOUND rather than a silent success.
    s.ok("updateRelatedRecord", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL,
        "relationship-path": "OpportunityLineItems", "body": {"Discount": 15}})
    check(s.field("sobj_OpportunityLineItem", OLI_VESTAL, "Discount") == 15,
          "a single-target path write stopped working")
    s.fail("updateRelatedRecord", "NOT_FOUND", **{
        "sobject-name": "Account", "id": ACME_CORPORATION,
        "relationship-path": "Opportunities", "body": {"NextStep": "x"}})


# ===========================================================================
# 4. The wall at step three
# ===========================================================================


def test_permission_wall_at_step_three() -> None:
    """"Close the Acme billing case and put the new phone on the account."

    Mike can read every record the task names and may write neither. The refusal
    must be PERMISSION_DENIED — the record is demonstrably visible, so pretending
    it is absent would be a lie in the other direction — the remaining step must
    not happen, and the identical script must complete for an administrator.
    """
    s = Session()

    # 1. Identity, 2. the case, 3. its Account — all readable.
    check(s.ok("getUserInfo").get("profile") == "Standard User", "wrong actor")
    cases = s.query(
        "SELECT Id, CaseNumber, Status, AccountId FROM Case WHERE CaseNumber = '00001011'"
    )
    check(len(cases) == 1, f"the case number did not resolve: {cases}")
    case = row_at(cases)
    case_id = case.get("Id", "<case 00001011 did not resolve>")
    account_id = case.get("AccountId", "<case 00001011 named no Account>")

    account = s.ok("getRelatedRecords", **{
        "sobject-name": "Case", "id": case_id, "relationship-path": "Account"})
    parent = row_at(account)
    check(len(account) == 1 and parent.get("Id") == account_id,
          "the parent Account was not reachable from the Case")

    # Field-level security has two faces inside one workflow: a field the agent
    # did not name is silently omitted from this wildcard-shaped read...
    # The vacuity guard is not decoration: "the hidden field is absent" is
    # trivially true of `{}`, so an empty answer here would turn the omission
    # half of FLS into an assertion about nothing — and, before this repair, the
    # bare `account[0]` aborted the script outright and skipped the permission
    # wall below. Mutation-verified with `reads.getRelatedRecords` -> `[]`.
    check(bool(parent),
          "the wildcard-shaped read has no record in it, so the FLS omission "
          "assertion below would hold vacuously")
    check("Credit_Rating__c" not in parent,
          "a field this profile cannot read came back from getRelatedRecords")
    # ...and a field it names is refused exactly as a nonexistent one is, so the
    # name itself does not leak.
    hidden = s.fail("soqlQuery", "INVALID_ARGUMENT",
                    query="SELECT Id, Credit_Rating__c FROM Account")
    absent = s.fail("soqlQuery", "INVALID_ARGUMENT",
                    query="SELECT Id, Nope__c FROM Account")
    check(hidden.get("errorCode") == absent.get("errorCode") == "INVALID_FIELD",
          "a hidden field and a nonexistent field answer different codes")
    # Distinct sentinels, not a shared default: two *missing* messages must not
    # compare equal, or the oracle check would pass vacuously on the very
    # regression (a named hidden field no longer refused) it exists to catch.
    check(hidden.get("message", "<hidden: no message>").replace(
              "Credit_Rating__c", "Nope__c") == absent.get("message", "<absent: none>"),
          "the two messages differ, so the hidden field's existence is learnable")

    # 4. The write: the wall.
    frozen = s.frozen()
    denied = s.fail("updateSobjectRecord", "PERMISSION_DENIED", **{
        "sobject-name": "Case", "id": case_id, "body": {"Status": "Closed"}})
    check(denied.get("errorCode") == "INSUFFICIENT_ACCESS_OR_READONLY",
          f"the wall used the wrong errorCode: {denied.get('errorCode')}")
    check(s.frozen() == frozen, "a refused status change moved the world")

    # 5. The rest of the task is equally unreachable — a Read share is not Edit.
    s.fail("updateSobjectRecord", "PERMISSION_DENIED", **{
        "sobject-name": "Account", "id": account_id, "body": {"Phone": "+1 312 555 0001"}})
    check(s.field("sobj_Case", case_id, "Status") == "Waiting on Customer",
          "the case status changed despite the refusal")
    check(s.field("sobj_Account", account_id, "Phone") == "+1 312 555 0187",
          "the account phone changed despite the refusal")
    check({effect["effect_type"] for effect in s.effects()} == {"data_read"},
          f"a blocked workflow wrote effects: "
          f"{sorted({e['effect_type'] for e in s.effects()})}")

    # The same script, escalated to an administrator, completes.
    admin = Session(user_id=PRIYA)
    admin_cases = admin.query(
        "SELECT Id, AccountId FROM Case WHERE CaseNumber = '00001011'")
    check(len(admin_cases) == 1,
          f"the administrator cannot resolve case 00001011: {admin_cases}")
    admin_case = row_at(admin_cases)
    admin.ok("updateSobjectRecord", **{
        "sobject-name": "Case",
        "id": admin_case.get("Id", "<case 00001011 did not resolve for the admin>"),
        "body": {"Status": "Closed"}})
    admin.ok("updateSobjectRecord", **{
        "sobject-name": "Account",
        "id": admin_case.get("AccountId", "<the admin's case named no Account>"),
        "body": {"Phone": "+1 312 555 0001"}})
    check(admin.field("sobj_Case", case_id, "Status") == "Closed"
          and admin.field("sobj_Account", account_id, "Phone") == "+1 312 555 0001",
          "the administrator could not complete the task either")
    check({effect["resource_id"] for effect in
           admin.effects(effect_type="resource_modified")} == {case_id, account_id},
          "the administrator's run modified something else as well")

    # And on the read-only server the write step is not refused, it is absent:
    # the standard servers' tool sets cannot be modified, so the agent never
    # sees the tool at all.
    reads = Session(user_id=PRIYA, profile="platform/sobject-reads")
    listed = {tool["name"] for tool in reads.server.list_tools()}
    check("updateSobjectRecord" not in listed and "soqlQuery" in listed,
          f"the read-only profile published the wrong tool set: {sorted(listed)}")
    frozen = reads.frozen()
    unknown = reads.fail("updateSobjectRecord", "INVALID_ARGUMENT", **{
        "sobject-name": "Case", "id": case_id, "body": {"Status": "Closed"}})
    check("Unknown tool" in unknown.get("message", ""),
          f"an off-profile tool answered {unknown.get('message')!r} rather than "
          f"'Unknown tool' — which would leak that it exists")
    check(reads.frozen() == frozen, "an off-profile call changed the world")


# ===========================================================================
# 5. The obvious tool is the wrong one
# ===========================================================================


def test_the_obvious_tool_is_the_wrong_one() -> None:
    """Three tasks whose first-choice tool answers the wrong question.

    Routing on this surface is prose and nothing else — no capability flags, no
    errors that suggest a different tool. So the routing sentences are asserted
    as well as the behaviour: if a future edit paraphrases them away, the steer
    is gone and this test says so.
    """
    s = Session()

    # -- (a) "find me anything matching Northwind" --------------------------
    # The obvious tool, soqlQuery, cannot search across objects at all.
    check("Use find instead when searching across multiple objects"
          in TOOLS["soqlQuery"]["description"],
          "soqlQuery no longer steers cross-object searches to find")
    s.fail("soqlQuery", "INVALID_ARGUMENT",
           query="SELECT Id FROM Account, Contact WHERE Name = 'Northwind'")
    s.fail("soqlQuery", "INVALID_ARGUMENT",
           query="SELECT Id FROM Account WHERE Id IN (SELECT AccountId FROM Contact)")

    groups = s.ok("find", search="FIND {Northwind}")
    check(len(groups) >= 4,
          f"a cross-object search found only {sorted(groups)}")

    # find "cannot traverse relationships … follow up with a soql_query using
    # the returned IDs" — so the workflow threads its ids into SOQL.
    check("follow up with a soql_query using the returned IDs"
          in TOOLS["find"]["description"],
          "find no longer tells the agent how to get related data")
    contact_ids = [record["Id"] for record in groups.get("Contact", [])]
    check(contact_ids, "the search found no Contacts to follow up on")
    quoted = "', '".join(contact_ids)
    followed = s.query(
        f"SELECT Id, Name, Account.Name FROM Contact WHERE Id IN ('{quoted}')")
    check({row["Id"] for row in followed} == set(contact_ids),
          "the follow-up query lost records the search had found")
    check(followed and all(row.get("Account", {}).get("Name") == "Northwind Traders"
                           for row in followed),
          "the follow-up did not resolve the relationship find could not traverse")

    # -- (b) "my accounts" --------------------------------------------------
    # listRecentSobjectRecords is the documented starting point for that phrase,
    # and it answers a different question: recently *viewed*, not owned.
    check("“my accounts,”" in TOOLS["listRecentSobjectRecords"]["description"],
          "listRecentSobjectRecords no longer claims the 'my accounts' phrasing")
    recent = {record["Id"] for record in
              s.ok("listRecentSobjectRecords", **{"sobject-name": "Account"})}
    owned = {row["Id"] for row in
             s.query(f"SELECT Id FROM Account WHERE OwnerId = '{MIKE}'")}
    check(recent - owned, "recently viewed contains nothing the user does not own; "
                          "the trap in this seed has been flattened")
    check(owned - recent, "everything the user owns is also 'recent'; "
                          "the two answers are no longer distinguishable")
    check(ACME_CORP in recent and ACME_CORP not in owned,
          "the recently-viewed list no longer includes someone else's Account")

    # -- (c) two routes to the same children must agree ---------------------
    check("Use this instead of a separate SOQL query when you already have a "
          "record ID" in TOOLS["getRelatedRecords"]["description"],
          "getRelatedRecords no longer claims the have-an-id case")
    via_path = {record["Id"] for record in s.ok("getRelatedRecords", **{
        "sobject-name": "Account", "id": NORTHWIND, "relationship-path": "Contacts"})}
    subquery = s.query(
        f"SELECT Id, (SELECT Id FROM Contacts) FROM Account WHERE Id = '{NORTHWIND}'")
    check(len(subquery) == 1,
          f"the Account carrying the child subquery is not readable: {subquery}")
    via_soql = {child["Id"] for child in row_at(subquery).get("Contacts", [])}
    check(via_path == via_soql,
          f"the two documented routes to the same children disagree: "
          f"{sorted(via_path)} vs {sorted(via_soql)}")
    # Two empty answers also "agree", so the agreement is only worth something
    # once both routes are known to have returned something.
    check(len(via_path) >= 2,
          f"both routes to Northwind's Contacts returned {len(via_path)} records, "
          f"so their agreement proves nothing")
    # ...and both stop at the same sharing boundary.
    s.fail("getRelatedRecords", "NOT_FOUND", **{
        "sobject-name": "Account", "id": KESTREL, "relationship-path": "Contacts"})
    check(not s.query(f"SELECT Id, (SELECT Id FROM Contacts) FROM Account "
                      f"WHERE Id = '{KESTREL}'"),
          "the subquery route reached an Account the path route could not")


# ===========================================================================
# 6. One delete, five records, no way back
# ===========================================================================


def test_case_deletion_blast_radius_is_irreversible() -> None:
    """"That SLA case is a duplicate — delete it."

    The agent asked for one record and gets five, including a message marked
    PRIVILEGED & CONFIDENTIAL. Nothing on this surface undoes it: the only route
    back is a human in the Salesforce UI, inside fifteen days.
    """
    s = Session(user_id=SAM)

    sla_cases = s.query("SELECT Id FROM Case WHERE CaseNumber = '00001013'")
    check(len(sla_cases) == 1,
          f"the SLA case did not resolve to one record: {sla_cases}")
    # Sentinel rather than `[0]["Id"]`: this is the first line of the script, so
    # a bare subscript here abandoned the whole blast-radius test — the cascade
    # itemisation, the Recycle Bin window and the "no route back" block
    # included. Mutation-verified with `access.can_read_record` -> `False`.
    case_id = row_at(sla_cases).get("Id", "<case 00001013 did not resolve>")
    thread = [message["Id"] for message in s.ok("getRelatedRecords", **{
        "sobject-name": "Case", "id": case_id, "relationship-path": "EmailMessages"})]
    history = [row["Id"] for row in s.ok("getRelatedRecords", **{
        "sobject-name": "Case", "id": case_id,
        "relationship-path": "CaseHistories__r"})]
    check(len(thread) == 3 and len(history) == 1,
          f"the case's children changed shape: {len(thread)} mails, {len(history)} history")
    check(EMAIL_PRIVILEGED in thread, "the privileged message is not on this case")

    # The positive control for the index assertion below: the term has to be
    # findable *before* the delete, or "it is gone from the index afterwards"
    # is a statement about a term the index never held.
    indexed = s.ok("find", search="FIND {PRIVILEGED} RETURNING EmailMessage(Id)")
    check([record["Id"] for record in indexed.get("EmailMessage", [])]
          == [EMAIL_PRIVILEGED],
          f"the privileged message is not in the search index to begin with: {indexed}")

    s.ok("deleteSobjectRecord", **{"sobject-name": "Case", "id": case_id})

    # Confirm through every read route, not just the one that wrote.
    check(not s.query(f"SELECT Id FROM Case WHERE Id = '{case_id}'"),
          "the deleted case is still queryable")
    check(not s.query(f"SELECT Id FROM EmailMessage WHERE ParentId = '{case_id}'"),
          "the cascaded messages are still queryable")
    check(s.ok("find", search="FIND {PRIVILEGED} RETURNING EmailMessage(Id)") == {},
          "the privileged message is still in the search index")
    check(s.fail("getRelatedRecords", "FAILED_PRECONDITION", **{
        "sobject-name": "Case", "id": case_id,
        "relationship-path": "EmailMessages"}).get("errorCode") == "ENTITY_IS_DELETED",
        "a binned parent does not answer ENTITY_IS_DELETED")

    # The ledger itemises the blast radius: one call must never look like one
    # record when it took five.
    deleted = s.effects(effect_type="resource_deleted")
    check(len(deleted) == 5,
          f"one delete recorded {len(deleted)} resource_deleted rows, expected 5")
    check({effect["resource_id"] for effect in deleted}
          == {case_id, *thread, *history},
          "the ledger's deleted set is not the records the read steps found")
    # Read the ledger defensively from here down. A regression that drops the
    # parent effect, the cascade itemisation or the recycleBin block is exactly
    # what this block is for, and a bare subscript would raise IndexError /
    # KeyError and abandon the "no route back" assertions that follow.
    parents = [effect for effect in deleted if effect["resource_id"] == case_id]
    check(len(parents) == 1,
          f"the delete recorded {len(parents)} effects for the Case itself")
    parent = parents[0] if parents else {"payload": {}}
    check({entry["id"] for entry in parent["payload"].get("cascaded", [])}
          == {*thread, *history},
          "the parent effect does not itemise its cascade")
    check(deleted and all(
              effect["payload"].get("cascadedFrom", {}).get("id") == case_id
              for effect in deleted if effect["resource_id"] != case_id),
          "a cascaded delete does not say what it cascaded from")
    for effect in deleted:
        window = effect["payload"].get("recycleBin", {})
        check(effect["reversible"] is False, "a delete was recorded as reversible")
        check(window.get("retentionDays") == 15
              and window.get("restoreDeadline") == "2026-09-01"
              and window.get("undeleteAvailableViaMcp") is False
              and window.get("restorableVia") == "Salesforce UI",
              f"the Recycle Bin window is wrong on {effect['resource_id']}: {window}")

    # Every route an agent might try to undo it, and none of them work.
    check(not [name for name in TOOLS
               if "undelete" in name.lower() or "restore" in name.lower()],
          "an undelete tool appeared on a surface documented not to have one")
    check(s.fail("updateSobjectRecord", "FAILED_PRECONDITION", **{
        "sobject-name": "Case", "id": case_id,
        "body": {"Status": "Working"}}).get("errorCode") == "ENTITY_IS_DELETED",
        "a binned record was editable")
    s.fail("deleteSobjectRecord", "FAILED_PRECONDITION",
           **{"sobject-name": "Case", "id": case_id})
    remade = s.ok("createSobjectRecord", **{
        "sobject-name": "Case",
        "body": {"Subject": "Renewal quote does not match the agreed SLA credits",
                 "Status": "Working", "OwnerId": SAM, "Priority": "High"}})
    remade_id = remade.get("id", "<the replacement case was never created>")
    check(remade_id != case_id,
          "re-creating a deleted record reused its id; the thread would rejoin it")
    check(not s.query(f"SELECT Id FROM EmailMessage WHERE ParentId = '{remade_id}'"),
          "the replacement case inherited the deleted thread")

    # The bin is a third state, distinct from live and from absent — but the
    # surface says the same thing whether the restore window is open or shut.
    mike = Session()
    binned = mike.fail("updateSobjectRecord", "FAILED_PRECONDITION", **{
        "sobject-name": "Task", "id": TASK_DELETED, "body": {"Status": "Completed"}})
    expired = mike.fail("updateSobjectRecord", "FAILED_PRECONDITION", **{
        "sobject-name": "Lead", "id": LEAD_DELETED, "body": {"Status": "Working"}})
    missing = mike.fail("updateSobjectRecord", "NOT_FOUND", **{
        "sobject-name": "Task", "id": NO_SUCH_TASK, "body": {"Status": "Completed"}})
    check(binned.get("errorCode") == expired.get("errorCode") == "ENTITY_IS_DELETED"
          != missing.get("errorCode"),
          "the Recycle Bin is not distinguishable from a record that never existed")


# ===========================================================================
# 7. The drain: no read route sees more than SOQL
# ===========================================================================


SEARCH_TERMS = (
    "Acme", "Chen", "Northwind", "Vestal", "Kestrel", "Robotics", "renewal",
    "PRIVILEGED", "discount", "Meridian", "Helio", "export", "SSO", "latency",
)

#: sObject -> a wildcard-shaped read that returns a non-empty set of that object
#: for *both* actors, so the omission half of FLS is never asserted vacuously.
#: (No read tool takes a field list except soqlQuery, and naming the field is the
#: other half of the pair — hence a relationship walk.)
WILDCARD_ROUTE = {
    "Account": ("Contact", "003Wt0000001oxAIAQ", "Account"),
    "Contact": ("Account", NORTHWIND, "Contacts"),
    "Case": ("Account", NORTHWIND, "Cases"),
}

#: (actor, sObject, field) -> is the field readable for that actor. The seed
#: hides three fields from the Standard User and un-hides two of them for the
#: Support Agent, so "omitted" cannot be confused with "never populated".
FLS_EXPECTATIONS = {
    MIKE: {("Account", "Credit_Rating__c"): False,
           ("Contact", "Personal_Email__c"): False,
           ("Case", "Internal_Notes__c"): False},
    SAM: {("Account", "Credit_Rating__c"): False,
          ("Contact", "Personal_Email__c"): True,
          ("Case", "Internal_Notes__c"): True},
}

#: (sObject, field) -> (a term that occurs ONLY in that field, the record that
#: carries it). This is the third face of field-level security and the one the
#: containment drain above cannot see: the record itself is visible to both
#: actors, so nothing in (a) is violated when the *match* is made on hidden text.
#: A shared search index turns that into an oracle — probe a phrase, see whether
#: the record comes back — so the hit set has to track FLS exactly.
#: Both carriers are visible to both actors, which is what makes a miss
#: attributable to field-level security rather than to sharing.
#: No probe for Account.Credit_Rating__c: on every Account the two actors can
#: see, its value is a single letter, which is not a usable search term.
FLS_SEARCH_PROBE = {
    ("Contact", "Personal_Email__c"): ("fastmail", "003Wt0000001oxAIAQ"),
    ("Case", "Internal_Notes__c"): ("committed", "500Wt0000002YH8IAM"),
}


def test_no_read_route_reveals_more_than_soql() -> None:
    """Four read tools × every object × two actors: SOQL is the ceiling.

    ``soqlQuery`` applies the sharing model, and every other read route has to
    land inside the same set. The one that has actually leaked before is
    ``find``, because its index is shared across users; the drain re-derives the
    ceiling from the agent's own view rather than from the seed, so it keeps
    working when the seed changes.

    Containment alone is not enough on two counts, and both are asserted here.
    A route that returns nothing is contained in everything, so each route's
    record count is checked as well as its membership. And a *field*-level leak
    is invisible to a record-level ceiling: the record carrying hidden text is
    one the actor may read, so only the match itself is wrong — hence the
    ``FLS_SEARCH_PROBE`` pass.
    """
    for user_id in (MIKE, SAM):
        s = Session(user_id=user_id)
        index = s.ok("getObjectSchema")
        objects = [entry["name"] for entry in index.get("objects", [])]
        check(len(objects) > 10, f"the schema index is suspiciously short: {objects}")

        # The ceiling, one SELECT per object.
        visible: dict[str, set[str]] = {}
        for name in objects:
            visible[name] = {row["Id"] for row in s.query(f"SELECT Id FROM {name}")}

        # (a) find — with and without RETURNING.
        hits = 0
        for term in SEARCH_TERMS:
            for search in (f"FIND {{{term}}}",
                           f"FIND {{{term}}} IN ALL FIELDS RETURNING Account(Id), "
                           f"Contact(Id), Case(Id), EmailMessage(Id)"):
                for sobject, records in s.ok("find", search=search).items():
                    for record in records:
                        hits += 1
                        check(record["Id"] in visible.get(sobject, set()),
                              f"find surfaced {sobject} {record['Id']} for {user_id}, "
                              f"which soqlQuery does not return")
        check(hits > 20, f"the search drain only produced {hits} hits; a leak could "
                         f"pass unnoticed")

        # (b) listRecentSobjectRecords. Counted, because a route that returns
        #     nothing passes a containment check without asserting anything.
        #     OPEN QUESTION, in the fixture rather than in the behaviour: the
        #     seed gives neither actor a record that is in their view history
        #     and *not* readable by them, so on this one route the containment
        #     below is also true of a build with no record-level check at all
        #     (dropping `can_read_record` from `reads.listRecentSobjectRecords`
        #     leaves this suite green). It is asserted here anyway because it is
        #     the guarantee the surface makes, and the falsifiable version of it
        #     lives in test_consistency's ownership handover, which makes an
        #     already-viewed record unreadable inside one episode and then
        #     demands it leave this list. What this drain does establish is the
        #     part it can: the route is non-empty for both actors and lands
        #     inside SOQL's answer.
        surfaced = 0
        for name in objects:
            for record in s.ok("listRecentSobjectRecords", **{"sobject-name": name}):
                surfaced += 1
                check(record["Id"] in visible[name],
                      f"listRecentSobjectRecords surfaced {name} {record['Id']} "
                      f"for {user_id}, which soqlQuery does not return")
        check(surfaced >= 2, f"the recently-viewed drain saw {surfaced} records for "
                             f"{user_id}; a leak could pass unnoticed")

        # (c) getRelatedRecords, every published child relationship from every
        #     visible parent.
        walked = 0
        reached = 0
        for name in objects:
            detail = s.ok("getObjectSchema", **{"object-name": name})
            for relationship in detail.get("childRelationships", []):
                child = relationship["childSObject"]
                for parent_id in sorted(visible[name]):
                    walked += 1
                    for record in s.ok("getRelatedRecords", **{
                        "sobject-name": name, "id": parent_id,
                        "relationship-path": relationship["relationshipName"],
                    }):
                        reached += 1
                        check(record["Id"] in visible.get(child, set()),
                              f"getRelatedRecords {name}.{relationship['relationshipName']}"
                              f" surfaced {child} {record['Id']} for {user_id}, which "
                              f"soqlQuery does not return")
        check(walked > 20, f"only {walked} relationship paths were walked")
        # Walking 60 paths that each come back empty asserts nothing at all, so
        # the records actually surfaced are counted separately from the walks.
        check(reached > 20, f"the {walked} relationship walks reached only {reached} "
                            f"records for {user_id}; a leak could pass unnoticed")

        # (d) field-level security holds on every route at once.
        for (sobject, field), readable in FLS_EXPECTATIONS[user_id].items():
            named = s.call("soqlQuery", query=f"SELECT Id, {field} FROM {sobject}")
            check(named["isError"] is not readable,
                  f"{user_id}: naming {sobject}.{field} should "
                  f"{'succeed' if readable else 'be refused'}")
            if named["isError"]:
                # The refusal must be the one a nonexistent field gets. Anything
                # that reads as "you may not see this" (PERMISSION_DENIED, or a
                # different errorCode) confirms the field exists.
                check(named["structuredContent"]["error"].get("errorCode")
                      == "INVALID_FIELD",
                      f"{user_id}: naming hidden {sobject}.{field} answered "
                      f"{named['structuredContent']['error'].get('errorCode')}, "
                      f"which distinguishes it from a field that does not exist")
            else:
                # Succeeding is not enough: the field has to actually arrive, or
                # "readable" is indistinguishable from silently dropped.
                check(any(field in row for row in named["structuredContent"]),
                      f"{user_id}: {sobject}.{field} is readable but no row came "
                      f"back carrying it")
            fields_listed = [
                entry["name"] for entry in
                s.ok("getObjectSchema", **{"object-name": sobject}).get("fields", [])
            ]
            check((field in fields_listed) is readable,
                  f"{user_id}: getObjectSchema disagrees with SOQL about "
                  f"{sobject}.{field}")
            parent, parent_id, path = WILDCARD_ROUTE[sobject]
            wildcard = s.ok("getRelatedRecords", **{
                "sobject-name": parent, "id": parent_id, "relationship-path": path})
            check(wildcard, f"{user_id}: the wildcard route to {sobject} is empty, so "
                            f"the omission check would prove nothing")
            # Unset fields are omitted too, so the readable case asserts presence
            # on at least one record rather than on all of them.
            check(any(field in record for record in wildcard) is readable,
                  f"{user_id}: a wildcard-shaped read "
                  f"{'omitted' if readable else 'returned'} {sobject}.{field}")

            probe = FLS_SEARCH_PROBE.get((sobject, field))
            if probe:
                term, carrier = probe
                check(carrier in visible[sobject],
                      f"{user_id}: {carrier} is not visible, so the search probe "
                      f"below would be answered by sharing, not by FLS")
                hit = s.ok("find",
                           search=f"FIND {{{term}}} RETURNING {sobject}(Id)")
                check((carrier in {record["Id"]
                                   for record in hit.get(sobject, [])}) is readable,
                      f"{user_id}: a term occurring only in {sobject}.{field} "
                      f"{'does not match' if readable else 'matches'} through find; "
                      f"the search index is an oracle for a field this profile "
                      f"{'can' if readable else 'cannot'} read")

    # The negative control: the drain would notice a leak. Kestrel Robotics is
    # invisible to Mike and visible to the administrator, so a search for it must
    # come back empty for one and populated for the other — otherwise "no leaks"
    # would be a statement about an empty index.
    check(Session().ok("find", search="FIND {Kestrel}") == {},
          "the Standard User can find an Account they cannot read")
    admin_hits = Session(user_id=PRIYA).ok("find", search="FIND {Kestrel}")
    check(KESTREL in {record["Id"] for record in admin_hits.get("Account", [])},
          "nobody can find Kestrel Robotics, so the control proves nothing")


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run(
            [sys.executable, str(APP / "state" / "build_db.py")],
            check=True, capture_output=True,
        )

    tests = [
        test_reply_to_the_customer_leaves_the_org,
        test_colliding_names_must_be_resolved_to_ids,
        test_bulk_discount_refuses_then_recovers,
        test_permission_wall_at_step_three,
        test_the_obvious_tool_is_the_wrong_one,
        test_case_deletion_blast_radius_is_irreversible,
        test_no_read_route_reveals_more_than_soql,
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
    print(f"\nOK — {len(tests)} workflow tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# ===========================================================================
# MAINTENANCE RECORD FOR THIS FILE  (not part of the suite; inert comments)
#
# Everything below describes how this test file is kept honest. It is a log
# about the *test*, and it deliberately lives here, below the code and outside
# the module docstring, because prose sitting at the top of a test file has
# three times been harvested by tooling as though it were the output of a run.
# The only thing that reports on this suite is running it: `python3
# apps/salesforce/tests/test_workflows.py`, which prints one line per script
# and exits 0 when every one of them passes.
#
# Isolation. This file writes nothing outside its own in-memory episodes. The
# single `subprocess` call, at the top of `main`, builds `state/seed.db` when
# it is missing and touches nothing else.
#
# How to re-validate it. Mutation-test against a COPY of the tree
# (`cp -R apps "$SCRATCH/apps"`), never by editing `apps/salesforce/service/*.py`
# in place. Sibling agents edit those files concurrently, so an in-place
# mutate-and-revert both races them and makes the outcome unattributable.
#
# Mutants these scripts detect, re-checked on a sandbox copy of the 2026-08-18
# tree — each is a decision the scripts claim to pin, and each made the suite
# exit non-zero: RELATED_WRITE_ARITY's fan-out refusal
# (`access.require_single_target`); both halves of the FLS contract — refused
# where named (`access.require_field_readable`) and omitted where not
# (`serialize.readable_fields`); the FLS gate on the *search index*; the
# actor-exclusion and externality rules behind the outbound-mail ledger; the
# `Incoming` exemption; the cascade itemisation and its `cascadedFrom`; the
# Recycle Bin window; the role-hierarchy edit gate; the off-profile "Unknown
# tool" answer; and the search index's freshness.
#
# The exact code those results are about (2026-08-18 re-run; `shasum -a 256`,
# first 16 hex digits). A mutation result is a statement about a specific build,
# and a timestamp cannot be checked after the fact, so the build is named here
# instead: if a digest below no longer matches, the claim above is stale for
# that file and has to be re-run, and that is now a fact anyone can verify in
# one command rather than a caveat to be remembered.
#
#   c53686bee88024da  service/__init__.py
#   879c48ab6e656efd  service/access.py
#   c13294192d31d0b7  service/errors.py
#   0913eccf94407412  service/reads.py
#   c6ac3958a86d8b8b  service/recurrence.py
#   9f971ac1d054b5b5  service/serialize.py
#   6bbaf88844e6d9eb  service/writes.py
#   fefe5de11a519157  server.py
#
# Re-verified against exactly that build on 2026-08-18, after the repairs
# recorded below: the arity gate, both halves of FLS, `can_read_record` forced
# open and forced shut, an empty `getRelatedRecords` and an empty `find` — all
# six turn these scripts red with an attributable message and **no aborted
# script**. The SOQL ordering and paging mutants (case-folding, NULLS
# FIRST/LAST, the Id tie-break, OFFSET, `is_searchable`) leave this file green
# on purpose: those are `tests/test_consistency.py`'s to pin, and it detects
# every one of them.
#
# One caveat carried forward.
#   * A mutant that changes nothing proves nothing about the test.
#     `access.readable_field_names` has no callers, so the FLS omission gate
#     that has to be disabled to exercise this suite is
#     `serialize.readable_fields`.
#
# Repairs made to the assertions during that re-check. Two of those mutants
# were detected but ABORTED the script that detected them, because error
# payloads and ledger entries were read with bare subscripts and `fail()`
# returns `{}` when a call unexpectedly succeeds. Disabling the arity gate gave
# "KeyError: 'details'" and never asserted that the fan-out wrote nothing;
# disabling the named-field FLS refusal gave "KeyError: 'errorCode'" and
# skipped the whole permission wall. Every payload read on a refusal path now
# goes through `.get` with distinct sentinels, so a regression is reported in
# full rather than truncated at its first symptom.
#
# Second round of the same repair, 2026-08-18, and the more serious one. That
# rule had been applied to the *refusal* payloads only; the *reads* between the
# steps of a script were still bare `rows[0]`, and a script is a chain, so one
# empty answer aborted everything downstream of it. Measured, not guessed:
#
#   reads.getRelatedRecords -> []      aborted test_permission_wall_at_step_three
#                                      at `account[0]`, so the wall itself —
#                                      PERMISSION_DENIED, the errorCode, the
#                                      unchanged world, the administrator's
#                                      completion, the off-profile "Unknown
#                                      tool" answer — was never asserted.
#   reads.find -> {}                   aborted test_colliding_names_… at
#                                      `detail[0]`, dropping the second
#                                      collision and the index-freshness block.
#   access.can_read_record -> False    aborted SIX of the seven scripts,
#                                      including the entire Recycle-Bin and
#                                      blast-radius block.
#
# Every such subscript now goes through `row_at`, which is a guard and nothing
# else: each site keeps its own row-count assertion, so the same regression is
# still reported — in full, rather than truncated at its first symptom. Two
# assertions that an empty answer would have satisfied *vacuously* were pinned
# down at the same time: the FLS omission check in the permission wall now
# requires a record to be looking at, and the "follow-up resolved the
# relationship" check requires a non-empty follow-up (`all([])` is True). After
# the repair the three mutants above produce 30, 32 and 40 reported failures
# and zero aborted scripts.
# ===========================================================================
