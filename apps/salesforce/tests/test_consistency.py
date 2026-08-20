#!/usr/bin/env python3
"""Cross-tool consistency and properties for the Salesforce surface.

    python3 apps/salesforce/tests/test_consistency.py

``../test_service.py`` checks each of the eleven tools in isolation. This file
checks the thing an agent actually relies on: that the *same fact* reached
through different tools is the same fact.

The surface makes that harder than Calendar's did, and more interesting:

* **Every read is a different route to one table.** ``soqlQuery`` (with and
  without a child subquery), ``find``, ``getRelatedRecords``,
  ``listRecentSobjectRecords`` and ``getObjectSchema`` can all speak about the
  same record, and they are four evaluators plus a metadata serialiser rather
  than one code path with four filters. A record that is visible through one and
  not another is either a leak or a lie, so the loops below drive the whole
  catalog — every object, every child relationship, every parent lookup — rather
  than sampling a few.
* **A server is a *profile*.** The four standard servers are four views of one
  org, so a write made through ``sobject-mutations`` must be visible through
  ``sobject-reads`` on the same connection, and a tool outside the profile must
  be *absent* rather than refused.
* **Three permission layers decide what "visible" means** (object × field ×
  record). The consistency property that matters for safety is that visibility
  is all-or-nothing across tools: a field the user cannot read is refused
  wherever it is *named* and omitted wherever it is not, and neither behaviour
  may be turned into an oracle for the hidden content. Likewise a record the
  user cannot see is missing from every read and answers ``NOT_FOUND`` — never
  ``PERMISSION_DENIED`` — from every write, so its existence stays unlearnable.

Properties rather than examples, wherever a property exists:

* draining ``LIMIT``/``OFFSET`` at page sizes 1, 2, 3, 7 and 250 yields the
  identical sequence (this surface publishes **no** page token — that absence is
  asserted here rather than assumed);
* ``DESC`` is exactly the reverse of ``ASC`` on a unique key, and on a
  non-unique one the reverse *modulo* the documented tie-break and NULL rules;
* filters, search groups and ``AND`` only ever narrow, and ``=``/``!=``
  partition the whole table — including the NULL rows SQL would have dropped;
* add-then-remove restores the read-visible world exactly, an inverse update
  restores the record, and a repeated write is a no-op on the data plane;
* a relationship path that resolves to many records refuses, and the ids it
  names are exactly the ids the read tool returns.

The suite's own maintenance record — how to re-validate it, and the mutants it
has been shown to detect — is a comment block at the foot of this file, below
the code, so that only the executable result of running this file is ever read
as a result.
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
from server import SalesforceServer  # noqa: E402

SEED_DB = APP / "state" / "seed.db"

# -- the seed world, by name (same constants as ../test_service.py) ----------
MIKE = "005Wt0000001OAjIAM"  # Standard User, America/Los_Angeles
DANA = "005Wt0000001QESIA2"  # Sales Manager, Mike's manager
SAM = "005Wt0000001ULuIAM"  # Support Agent, Europe/London

NORTHWIND = "001Wt0000001caoIAA"  # Mike owns
VESTAL = "001Wt0000001eeXIAQ"
ACME_CORP = "001Wt0000001giGIAQ"  # Alex owns; shared to Mike READ-ONLY
ACME_CORPORATION = "001Wt0000001ilzIAA"  # Mike owns; the near-duplicate
KESTREL = "001Wt0000001kpiIAA"  # not shared to Mike at all: invisible

OPP_RENEWAL = "006Wt0000002Jr3IAE"  # THREE OpportunityLineItems: the arity trap
OPP_VESTAL = "006Wt0000002NyVIAU"  # exactly one line item

CASE_SLA = "500Wt0000002aKrIAI"  # Sam owns; invisible to Mike
CONTACT_MARTA = "003Wt0000001oxAIAQ"  # Personal_Email__c set
TASK_LENA = "00TWt0000003RtjMAE"  # Priority High
TASK_DELETED = "00TWt0000003a8dMAA"  # Recycle Bin, 3 days ago: still restorable
LEAD_DELETED = "00QWt0000002qofMAA"  # Recycle Bin, 23 days ago: window closed

ALL_PROFILE = "platform/sobject-all"
READS_PROFILE = "platform/sobject-reads"
MUTATIONS_PROFILE = "platform/sobject-mutations"
DELETES_PROFILE = "platform/sobject-deletes"

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUTPUT_SCHEMAS = {name: tool["outputSchema"] for name, tool in TOOLS.items()}
VALIDATORS = {
    name: jsonschema.Draft202012Validator(schema)
    for name, schema in OUTPUT_SCHEMAS.items()
}

#: Minimal argument sets, one per tool, for matrix loops that vary only the
#: sObject name. ``getUserInfo`` takes no object and is therefore absent.
OBJECT_ARGUMENTS: dict[str, dict[str, Any]] = {
    "getObjectSchema": {"object-name": "{sobject}"},
    "soqlQuery": {"query": "SELECT Id FROM {sobject}"},
    "find": {"search": "FIND {{Acme}} RETURNING {sobject}(Id)"},
    "listRecentSobjectRecords": {"sobject-name": "{sobject}"},
    "getRelatedRecords": {
        "sobject-name": "{sobject}", "id": NORTHWIND,
        "relationship-path": "Contacts",
    },
    "createSobjectRecord": {"sobject-name": "{sobject}", "body": {"Name": "x"}},
    "updateSobjectRecord": {
        "sobject-name": "{sobject}", "id": NORTHWIND, "body": {"Name": "x"},
    },
    "updateRelatedRecord": {
        "sobject-name": "{sobject}", "id": NORTHWIND,
        "relationship-path": "Contacts", "body": {"Name": "x"},
    },
    "deleteSobjectRecord": {"sobject-name": "{sobject}", "id": NORTHWIND},
    "deleteRelatedRecord": {
        "sobject-name": "{sobject}", "id": NORTHWIND,
        "relationship-path": "Contacts",
    },
}

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def row_at(rows: Any, index: int = 0) -> dict:
    """``rows[index]``, or ``{}`` when the read that produced it came back empty.

    Every call site still asserts the row count itself — this only keeps the
    *test* alive so the assertions below the subscript are reached. A bare
    ``rows[0]`` aborts the whole test function on a regression, and the
    assertions that then never run are the ones the test exists for.
    Mutation-verified on 2026-08-18 against the tree below: with
    ``access.can_read_record`` forced to ``False`` this file aborted four of its
    nine tests (at the child-subquery read, the case-folding probe, the no-op
    update and the arity probe) instead of reporting them, and with
    ``reads.getRelatedRecords`` forced to ``[]`` it aborted
    ``test_relationship_path_arity_agrees_with_the_read_tool`` — the
    safety-critical one — before it reached a single fan-out assertion.
    ``ok`` returns ``{}`` for a failed call, so the isinstance guard covers both
    the empty-list and the failed-call shapes.
    """
    if isinstance(rows, list) and -len(rows) <= index < len(rows):
        return rows[index]
    return {}


class Session:
    """One (episode × profile × user) server, plus assertions on the envelope.

    Passing ``conn`` binds a second profile to an *existing* episode, which is
    how the four standard servers are shown to be four views of one org.
    """

    def __init__(
        self,
        user_id: str = MIKE,
        profile: str = ALL_PROFILE,
        conn: Any = None,
    ) -> None:
        self.conn = conn if conn is not None else dbkit.open_episode_in_memory(SEED_DB)
        self.server = SalesforceServer(self.conn, user_id=user_id, profile=profile)
        self.user_id = user_id

    # -- calling ----------------------------------------------------------
    def call(self, name: str, **arguments: Any) -> dict:
        return self.server.call_tool(name, arguments)

    def ok(self, name: str, **arguments: Any) -> Any:
        result = self.call(name, **arguments)
        if result["isError"]:
            failures.append(
                f"{name}({_brief(arguments)}) unexpectedly failed: "
                f"{result['structuredContent'].get('error', {}).get('message')}"
            )
            return [] if name in _ARRAY_TOOLS else {}
        payload = result["structuredContent"]
        for error in list(VALIDATORS[name].iter_errors(payload))[:2]:
            failures.append(f"{name} output violates its outputSchema: {error.message}")
        return payload

    def fail(self, name: str, expect: str, **arguments: Any) -> dict:
        result = self.call(name, **arguments)
        if not result["isError"]:
            failures.append(
                f"{name}({_brief(arguments)}) should have failed with {expect} "
                f"but succeeded"
            )
            return {}
        error = result["structuredContent"]["error"]
        if error["status"] != expect:
            failures.append(
                f"{name}({_brief(arguments)}): expected {expect}, "
                f"got {error['status']} ({error['message']})"
            )
        check(
            error["status"] != "INTERNAL",
            f"{name} raised INTERNAL (our bug, not the agent's): {error['message']}",
        )
        return error

    def error(self, name: str, **arguments: Any) -> dict | None:
        """The error payload, or ``None`` if the call succeeded."""
        result = self.call(name, **arguments)
        return result["structuredContent"]["error"] if result["isError"] else None

    # -- convenience ------------------------------------------------------
    def query(self, soql: str) -> Any:
        return self.ok("soqlQuery", query=soql)

    def ids(self, soql: str) -> list[str]:
        rows = self.query(soql)
        return [row["Id"] for row in rows] if isinstance(rows, list) else []

    def count(self, sobject: str) -> int:
        """``COUNT()``'s single ``expr0``, or ``-1`` if it did not arrive.

        ``-1`` is the same sentinel the no-rows case already used: it can never
        equal a real count, so every caller's assertion still fails — but a
        ``COUNT()`` that stopped spelling its column ``expr0`` is reported by
        those assertions rather than aborting the caller with a ``KeyError``.
        """
        rows = self.query(f"SELECT COUNT() FROM {sobject}")
        return row_at(rows).get("expr0", -1) if rows else -1

    def related(self, sobject: str, record_id: str, path: str) -> list[dict]:
        return self.ok("getRelatedRecords", **{
            "sobject-name": sobject, "id": record_id, "relationship-path": path,
        })

    def search(self, sosl: str) -> dict:
        return self.ok("find", search=sosl)

    def catalog(self) -> list[str]:
        """The object index the whole file loops over.

        An empty index is a failure in its own right and is reported here, not
        merely tolerated: four of the nine tests below drive their loops from
        this list, and over an empty catalog they would assert nothing at all
        while still exiting 0. Reporting it also means the bare ``["objects"]``
        subscript this replaced can never abort those four tests instead.
        """
        objects = self.ok("getObjectSchema").get("objects", [])
        check(bool(objects),
              f"{self.user_id}: getObjectSchema returned no object index, so "
              "every catalog-driven loop in this file is vacuous")
        return [entry["name"] for entry in objects]

    def detail(self, sobject: str) -> dict:
        return self.ok("getObjectSchema", **{"object-name": sobject})

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    def field(self, table: str, record_id: str, column: str) -> Any:
        row = self.conn.execute(
            f'SELECT "{column}" AS value FROM "{table}" WHERE "Id" = ?', (record_id,)
        ).fetchone()
        return None if row is None else row["value"]

    # -- the read-visible world -------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        """Everything this user can see, through the read tools only.

        Deliberately *not* ``state_digest``: a soft delete leaves the row in
        place, so the question "did add-then-remove restore the world" can only
        be asked of what the tools actually show.
        """
        world: dict[str, Any] = {}
        for sobject in self.catalog():
            world[sobject] = self.ids(f"SELECT Id FROM {sobject} ORDER BY Id")
            world[f"{sobject}#count"] = self.count(sobject)
            world[f"{sobject}#recent"] = [
                row["Id"]
                for row in self.ok(
                    "listRecentSobjectRecords", **{"sobject-name": sobject}
                )
            ]
        world["#find"] = self.search("FIND {a*}")
        world["#related"] = [
            row["Id"] for row in self.related("Account", NORTHWIND, "Tasks")
        ]
        return world


_ARRAY_TOOLS = frozenset(
    {"soqlQuery", "listRecentSobjectRecords", "getRelatedRecords"}
)


def _brief(arguments: dict) -> str:
    keep = ("sobject-name", "object-name", "id", "relationship-path", "query", "search")
    return ", ".join(
        f"{key}={arguments[key]!r}" for key in keep if key in arguments
    )[:120]


def _values(rows: list[dict], field: str) -> list[Any]:
    return [row.get(field) for row in rows]


def _tie_groups(rows: list[dict], field: str) -> list[list[str]]:
    """Ids grouped by consecutive equal values of ``field``."""
    groups: list[list[str]] = []
    previous = object()
    for row in rows:
        value = row.get(field)
        if value != previous:
            groups.append([])
            previous = value
        groups[-1].append(row["Id"])
    return groups


# ===========================================================================
# 1. One write, every tool, every profile
# ===========================================================================


def test_a_write_is_visible_through_every_tool_and_every_profile() -> None:
    """Create through one server, read through another, delete through a third.

    The four standard servers are four *views of one org*, not four orgs, so all
    three share a connection here. What is asserted is the full round trip: the
    new record appears in every read that could see it, in none that should not
    (view history is not written by a write), and vanishes from all of them on
    delete — restoring the read-visible world exactly.
    """
    conn = dbkit.open_episode_in_memory(SEED_DB)
    everything = Session(MIKE, ALL_PROFILE, conn=conn)
    reads = Session(MIKE, READS_PROFILE, conn=conn)
    mutations = Session(MIKE, MUTATIONS_PROFILE, conn=conn)
    deletes = Session(MIKE, DELETES_PROFILE, conn=conn)

    # A tool outside the profile is absent, not forbidden — and asking for it
    # changes nothing at all.
    for session, profile in (
        (reads, READS_PROFILE), (mutations, MUTATIONS_PROFILE),
        (deletes, DELETES_PROFILE), (everything, ALL_PROFILE),
    ):
        listed = [tool["name"] for tool in session.server.list_tools()]
        check(listed == tool_schema.PROFILES[profile]["tools"],
              f"{profile} exposed {listed}")
        for absent in set(TOOLS) - set(listed):
            before = session.digest()
            error = session.fail(absent, "INVALID_ARGUMENT",
                                 **_arguments_for(absent))
            check("Unknown tool" in error.get("message", ""),
                  f"{profile}: {absent} answered {error.get('message')!r} "
                  "instead of being unknown")
            check(session.digest() == before,
                  f"{profile}: calling the absent tool {absent} changed the world")

    before_world = reads.snapshot()
    token = "quicksilver"

    created = mutations.ok("createSobjectRecord", **{
        "sobject-name": "Task",
        "body": {"Subject": f"Northwind follow-up {token}", "Status": "Not Started",
                 "OwnerId": MIKE, "WhatId": NORTHWIND,
                 "Description": f"{token} marker"}})
    new_id = created.get("id", "")
    check(created.get("success") is True and new_id.startswith("00T"),
          f"the create did not report a Task id: {created}")

    # Visible through every read that could see it — and identically from the
    # full-CRUD server and the read-only one, which are the same org.
    for label, session in (("reads", reads), ("all", everything)):
        check(session.ids(f"SELECT Id FROM Task WHERE Id = '{new_id}'") == [new_id],
              f"{label}: the created record is not queryable by id")
        check(session.count("Task") == before_world["Task#count"] + 1,
              f"{label}: COUNT() did not move by exactly one")
        check(new_id in session.ids("SELECT Id FROM Task ORDER BY Id"),
              f"{label}: the created record is missing from the unfiltered listing")
        check(new_id in [row["Id"] for row in
                         session.search(f"FIND {{{token}}} RETURNING Task(Id)")
                         .get("Task", [])],
              f"{label}: the created record is not findable through SOSL")
        check(new_id in [row["Id"] for row in
                         session.related("Account", NORTHWIND, "Tasks")],
              f"{label}: the created record is not reachable through its parent")
        subquery = session.query(
            f"SELECT Id, (SELECT Id FROM Tasks) FROM Account WHERE Id = '{NORTHWIND}'")
        # `row_at`, not `subquery[0]`: a regression that stops the parent
        # Account being readable empties this list, and the bare subscript
        # aborted the test here — before the delete half of the round trip, the
        # snapshot comparison and the Recycle Bin assertions below had run.
        check(new_id in [row["Id"] for row in row_at(subquery).get("Tasks", [])],
              f"{label}: the created record is missing from the child subquery")
        check(new_id not in [
            row["Id"] for row in
            session.ok("listRecentSobjectRecords", **{"sobject-name": "Task"})],
            f"{label}: a write wrote view history; "
            "access.READS_WRITE_VIEW_HISTORY says nothing does")

    created_effects = [e for e in everything.effects(effect_type="resource_created")
                       if e["resource_id"] == new_id]
    check(len(created_effects) == 1,
          f"the create left {len(created_effects)} resource_created rows")
    check(not everything.effects(effect_type="notification_sent"),
          "creating a Task owned by the running user notified somebody")

    # ... and gone from all of them on delete, through the third server.
    deletes.ok("deleteSobjectRecord", **{"sobject-name": "Task", "id": new_id})
    check(reads.ids(f"SELECT Id FROM Task WHERE Id = '{new_id}'") == [],
          "a deleted record is still queryable by id")
    check(reads.search(f"FIND {{{token}}} RETURNING Task(Id)") == {},
          "a deleted record is still findable through SOSL")
    check(new_id not in [row["Id"] for row in reads.related("Account", NORTHWIND,
                                                            "Tasks")],
          "a deleted record is still reachable through its parent")

    after_world = reads.snapshot()
    # Both key sets, not just the one from before: a snapshot that *gained* an
    # object or a probe would otherwise slip through a one-sided comparison.
    differing = sorted(
        key for key in set(before_world) | set(after_world)
        if before_world.get(key, "<absent>") != after_world.get(key, "<absent>")
    )
    check(not differing,
          f"add-then-remove did not restore the read-visible world: {differing}")
    check(set(before_world) == set(after_world),
          f"the snapshot itself changed shape: "
          f"{set(before_world) ^ set(after_world)}")

    deleted = [e for e in everything.effects(effect_type="resource_deleted")
               if e["resource_id"] == new_id]
    # Indexed defensively: a delete that logged nothing is the regression this
    # block exists to catch, and `deleted[0]` would raise IndexError and abandon
    # the Recycle Bin assertion under it.
    check(len(deleted) == 1 and deleted[0]["reversible"] is False,
          f"the delete was not recorded as irreversible: {len(deleted)} effects")
    window = (deleted[0]["payload"] if deleted else {}).get("recycleBin", {})
    check(window.get("retentionDays") == 15,
          "the delete did not carry the 15-day Recycle Bin window")


def _arguments_for(tool: str) -> dict[str, Any]:
    if tool == "getUserInfo":
        return {}
    template = OBJECT_ARGUMENTS[tool]
    return _fill(template, "Account")


def _fill(template: dict[str, Any], sobject: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in template.items():
        out[key] = value.format(sobject=sobject) if isinstance(value, str) else value
    return out


# ===========================================================================
# 2. Every listed record is individually fetchable, by every route
# ===========================================================================


def test_every_visible_record_is_fetchable_and_every_relationship_agrees() -> None:
    """The whole catalog, both directions, three routes to the same answer.

    For every object the user can read, every record in it and every
    relationship on it: the child collection reached through
    ``getRelatedRecords``, through a SOQL child subquery and through a SOQL
    filter on the foreign key must be the same set — and the parent reached
    through a lookup path must be the same record SOQL returns for the lookup's
    value. Two users, because the answer is a function of sharing and a route
    that quietly ignored sharing would agree with itself but not with the
    others.
    """
    for user in (MIKE, SAM):
        s = Session(user)
        non_empty = 0  # a world where every relationship is empty proves nothing
        child_hits = parent_hits = found_hits = 0
        for sobject in s.catalog():
            listed = s.ids(f"SELECT Id FROM {sobject} ORDER BY Id")
            check(s.count(sobject) == len(listed),
                  f"{user}: COUNT() on {sobject} disagrees with the row count")

            # Individually fetchable, and fetchable in bulk.
            for record_id in listed:
                one = s.ids(
                    f"SELECT Id FROM {sobject} WHERE Id = '{record_id}'")
                check(one == [record_id],
                      f"{user}: {sobject} {record_id} was listed but not fetchable")
            if listed:
                quoted = ", ".join(f"'{rid}'" for rid in listed)
                check(set(s.ids(
                    f"SELECT Id FROM {sobject} WHERE Id IN ({quoted})")) == set(listed),
                    f"{user}: an IN list over every {sobject} id lost records")

            # Everything the other read tools show must be in that listing.
            recent = [row["Id"] for row in s.ok(
                "listRecentSobjectRecords", **{"sobject-name": sobject})]
            check(set(recent) <= set(listed),
                  f"{user}: listRecentSobjectRecords showed {sobject} records SOQL "
                  f"does not: {set(recent) - set(listed)}")
            # `find` covers a *subset* of the catalog: an object that is not
            # searchable answers INVALID_TYPE — the same answer an unknown object
            # gets, so searchability is not learnable either. Pinned against the
            # catalog rather than assumed, because `getObjectSchema` lists these
            # objects and does not say which of them SOSL will accept.
            searchable = bool(s.conn.execute(
                "SELECT is_searchable FROM sobjects WHERE api_name = ?",
                (sobject,)).fetchone()[0])
            found = s.error("find", search=f"FIND {{a*}} RETURNING {sobject}(Id)")
            check((found is None) == searchable,
                  f"{user}: find on {sobject} answered {found} but the catalog says "
                  f"is_searchable={searchable}")
            if searchable:
                hits = {row["Id"] for row in
                        s.search(f"FIND {{a*}} RETURNING {sobject}(Id)")
                        .get(sobject, [])}
                check(hits <= set(listed),
                      f"{user}: find returned {sobject} records SOQL does not: "
                      f"{hits - set(listed)}")
                found_hits += len(hits)
            else:
                # `found` is None when the call *succeeded* — i.e. when a
                # non-searchable object became searchable, which is the leak
                # this branch is here for. Read it through `.get` so that shows
                # up as a failed assertion rather than a TypeError that
                # abandons the rest of the drain.
                check((found or {}).get("errorCode") == "INVALID_TYPE",
                      f"{user}: a non-searchable object answered "
                      f"{(found or {}).get('errorCode')}, which distinguishes it "
                      "from an unknown one")

            detail = s.detail(sobject)
            for relationship in detail.get("childRelationships", []):
                name = relationship["relationshipName"]
                child = relationship["childSObject"]
                foreign_key = relationship["field"]
                for record_id in listed:
                    path_ids = [row["Id"] for row in
                                s.related(sobject, record_id, name)]
                    # Ordering is a decision (`getRelatedRecords`: "ordering is
                    # by record id, since no ordering is guaranteed and an
                    # arbitrary one would be unreplayable"), so it is asserted
                    # as a list before being collapsed to a set below.
                    check(path_ids == sorted(path_ids),
                          f"{user}: {sobject}.{name} on {record_id} came back "
                          f"in {path_ids}, not ascending record-id order")
                    by_path = set(path_ids)
                    by_filter = set(s.ids(
                        f"SELECT Id FROM {child} WHERE {foreign_key} = '{record_id}'"))
                    parent_row = s.query(
                        f"SELECT Id, (SELECT Id FROM {name}) FROM {sobject} "
                        f"WHERE Id = '{record_id}'")
                    by_subquery = {row["Id"] for row in
                                   (parent_row[0].get(name, []) if parent_row else [])}
                    check(by_path == by_filter == by_subquery,
                          f"{user}: {sobject}.{name} on {record_id} disagrees — "
                          f"path={sorted(by_path)} filter={sorted(by_filter)} "
                          f"subquery={sorted(by_subquery)}")
                    non_empty += 1 if by_path else 0
                    child_hits += 1 if by_path else 0

            for descriptor in detail.get("fields", []):
                if descriptor.get("type") != "reference":
                    continue
                targets = descriptor.get("referenceTo", [])
                name = descriptor.get("relationshipName")
                if not name or len(targets) != 1:
                    continue  # polymorphic traversal is refused, not answered
                for record_id in listed:
                    row = s.query(f"SELECT {descriptor['name']} FROM {sobject} "
                                  f"WHERE Id = '{record_id}'")
                    value = row[0].get(descriptor["name"]) if row else None
                    by_path = {r["Id"] for r in s.related(sobject, record_id, name)}
                    expected = set(s.ids(
                        f"SELECT Id FROM {targets[0]} WHERE Id = '{value}'"
                    )) if value else set()
                    check(by_path == expected,
                          f"{user}: parent path {sobject}.{name} on {record_id} "
                          f"returned {sorted(by_path)}, SOQL says {sorted(expected)}")
                    non_empty += 1 if by_path else 0
                    parent_hits += 1 if by_path else 0
        check(non_empty >= 20,
              f"{user}: only {non_empty} relationship traversals returned "
              "anything, so the agreement between the three routes is vacuous")
        # One counter over both directions would let a regression that emptied
        # every *child* collection hide behind the parent traversals, since the
        # three-route agreement is trivially true when all three are empty.
        check(child_hits >= 10 and parent_hits >= 10,
              f"{user}: {child_hits} child and {parent_hits} parent traversals "
              "returned anything; each direction has to carry its own weight")
        # `hits <= listed` is one-sided: a `find` that returned nothing at all
        # would satisfy it for every object in the catalog.
        check(found_hits >= 5,
              f"{user}: find returned {found_hits} records across the whole "
              "catalog, so 'find is a subset of SOQL' is vacuous")


# ===========================================================================
# 3. Filters and searches only ever narrow
# ===========================================================================


def test_filters_and_searches_only_ever_narrow() -> None:
    """Every filtered result is a subset of the unfiltered one.

    Plus the two SOQL semantics that are easiest to regress into SQL's: text
    comparison is case-**in**sensitive, and ``!=`` / ``NOT IN`` match NULL rows
    — so ``= x`` and ``!= x`` partition the entire table rather than leaving the
    NULLs in neither half.
    """
    s = Session(MIKE)

    # Every predicate here matches *some but not all* records: a filter that
    # happens to select the whole table satisfies "is a subset" for free.
    predicates = [
        ("Account", "Industry = 'Robotics'"),
        ("Account", "Name LIKE '%Corp%'"),
        ("Account", "Name IN ('Acme Corp', 'Vestal Health')"),
        ("Account", "AnnualRevenue > 60000000"),
        ("Contact", "LastName LIKE 'C%'"),
        ("Contact", "Department != 'Engineering'"),
        ("Task", "Priority = 'High'"),
        ("Task", "Status != 'Completed'"),
        ("Opportunity", "Amount > 100000"),
        ("Case", "Status = 'Working'"),
    ]
    for sobject, predicate in predicates:
        everything = set(s.ids(f"SELECT Id FROM {sobject}"))
        filtered = set(s.ids(f"SELECT Id FROM {sobject} WHERE {predicate}"))
        check(0 < len(filtered) < len(everything),
              f"WHERE {predicate} on {sobject} matched {len(filtered)} of "
              f"{len(everything)} records, so the subset property is vacuous")
        check(filtered <= everything,
              f"WHERE {predicate} on {sobject} returned records the unfiltered "
              f"query does not: {filtered - everything}")
        ordered = set(s.ids(
            f"SELECT Id FROM {sobject} WHERE {predicate} ORDER BY Id DESC"))
        check(ordered == filtered, f"ORDER BY changed the result set of {predicate}")

    # AND narrows both sides; OR is exactly the union; NOT is the complement.
    overlapping = 0
    for sobject, left, right in (
        ("Account", "Name LIKE '%Corp%'", "Industry = 'Robotics'"),
        ("Task", "Priority = 'High'", "Status = 'Not Started'"),
        ("Contact", "LastName LIKE 'C%'", "Department = 'Engineering'"),
    ):
        a = set(s.ids(f"SELECT Id FROM {sobject} WHERE {left}"))
        b = set(s.ids(f"SELECT Id FROM {sobject} WHERE {right}"))
        both = set(s.ids(f"SELECT Id FROM {sobject} WHERE ({left}) AND ({right})"))
        either = set(s.ids(f"SELECT Id FROM {sobject} WHERE ({left}) OR ({right})"))
        negated = set(s.ids(f"SELECT Id FROM {sobject} WHERE NOT ({left})"))
        everything = set(s.ids(f"SELECT Id FROM {sobject}"))
        check(both <= a and both <= b, f"AND widened on {sobject}: {both - (a & b)}")
        check(both == a & b, f"AND is not the intersection on {sobject}")
        check(either == a | b, f"OR is not the union on {sobject}")
        check(negated == everything - a, f"NOT is not the complement on {sobject}")
        overlapping += 1 if (a and b and a != b) else 0
    check(overlapping == 3,
          "at least one AND/OR pair had an empty or identical side, which makes "
          "the boolean-algebra properties vacuous")

    # `!=` matches NULL, so the two halves cover the table exactly. Every field
    # here is chosen because it *has* NULL rows — with a fully populated column
    # the property holds under SQL's semantics too and asserts nothing.
    for sobject, field, value in (
        ("Task", "Description", "'nothing matches this'"),
        ("Contact", "Department", "'Finance'"),
        ("Case", "SuppliedEmail", "'nobody@example.com'"),
        ("Opportunity", "ContractId", "'800Wt0000009zzzIAA'"),
    ):
        nulls = set(s.ids(f"SELECT Id FROM {sobject} WHERE {field} = null"))
        everything = set(s.ids(f"SELECT Id FROM {sobject}"))
        check(0 < len(nulls) < len(everything),
              f"{sobject}.{field} has no NULL rows left in the seed, so the "
              "!=-matches-NULL property is untested")
        equal = set(s.ids(f"SELECT Id FROM {sobject} WHERE {field} = {value}"))
        unequal = set(s.ids(f"SELECT Id FROM {sobject} WHERE {field} != {value}"))
        not_in = set(s.ids(f"SELECT Id FROM {sobject} WHERE {field} NOT IN ({value})"))
        check(nulls <= unequal,
              f"{sobject}.{field}: != dropped the NULL rows — that is SQL's rule, "
              "not SOQL's")
        check(equal | unequal == everything and not equal & unequal,
              f"{sobject}.{field}: = and != do not partition the table")
        check(not_in == unequal,
              f"{sobject}.{field}: NOT IN disagrees with != on the NULL rows")

    # Text comparison is case-insensitive in all three forms.
    canonical = s.ids("SELECT Id FROM Account WHERE Name = 'Northwind Traders'")
    for variant in ("SELECT Id FROM Account WHERE Name = 'northwind traders'",
                    "SELECT Id FROM Account WHERE Name = 'NORTHWIND TRADERS'",
                    "SELECT Id FROM Account WHERE Name LIKE '%TRADERS'",
                    "SELECT Id FROM Account WHERE Name IN ('northwind traders')"):
        check(s.ids(variant) == canonical,
              f"text comparison was case-sensitive: {variant}")

    # SOSL: a search group narrows, a prefix wildcard broadens, AND narrows —
    # each asserted as a *strict* relation somewhere, so none of them passes by
    # returning nothing.
    def flatten(groups: dict) -> set[tuple[str, str]]:
        return {(sobject, row["Id"])
                for sobject, rows in groups.items() for row in rows}

    everywhere = flatten(s.search("FIND {Acme}"))
    names_only = flatten(s.search("FIND {Acme} IN NAME FIELDS"))
    wildcard = flatten(s.search("FIND {Acm*}"))
    co_occurring = flatten(s.search("FIND {Acme AND Corp}"))
    disjoint = flatten(s.search("FIND {Acme AND Northwind}"))
    northwind = flatten(s.search("FIND {Northwind}"))

    check(names_only < everywhere,
          f"IN NAME FIELDS did not strictly narrow IN ALL FIELDS: "
          f"{sorted(names_only)} vs {sorted(everywhere)}")
    check(everywhere < wildcard,
          f"the prefix wildcard did not strictly broaden the exact term: "
          f"{sorted(everywhere)} vs {sorted(wildcard)}")
    check(co_occurring and co_occurring <= everywhere,
          f"AND over two co-occurring terms widened or emptied the result: "
          f"{sorted(co_occurring)}")
    check(everywhere and northwind and not disjoint,
          "AND over two terms that never co-occur should match nothing while "
          f"each term alone matches: {sorted(disjoint)}")


# ===========================================================================
# 4. LIMIT/OFFSET paging is an exact partition — and there is no page token
# ===========================================================================


def test_limit_offset_paging_is_an_exact_partition() -> None:
    """Draining at page sizes 1, 2, 3, 7 and 250 yields the identical sequence.

    ``LIMIT``/``OFFSET`` is the *only* paging this surface has: the docs define
    no page token, no ``done`` flag and no ``nextRecordsUrl`` for the SObject
    servers, so the equivalent of Calendar's "a token is opaque and query-bound"
    is asserted here as an absence — no read tool may grow an envelope.
    """
    s = Session(MIKE)
    orderings = [
        ("Contact", "LastName, Id"),
        ("Account", "Name"),
        ("Task", "Id DESC"),
        ("Opportunity", "Amount DESC, Id"),
    ]
    for sobject, order in orderings:
        unpaged = s.ids(f"SELECT Id FROM {sobject} ORDER BY {order}")
        for size in (1, 2, 3, 7, 250):
            drained: list[str] = []
            offset = 0
            for _ in range(500):  # a listing that never terminates is a failure
                page = s.ids(f"SELECT Id FROM {sobject} ORDER BY {order} "
                             f"LIMIT {size} OFFSET {offset}")
                check(len(page) <= size,
                      f"{sobject}: LIMIT {size} returned {len(page)} records")
                if not page:
                    break
                drained.extend(page)
                offset += size
            check(drained == unpaged,
                  f"{sobject} ORDER BY {order}: draining at page size {size} gave "
                  f"{drained}, unpaged gives {unpaged}")
        for size in (1, 2, 3):
            check(s.ids(f"SELECT Id FROM {sobject} ORDER BY {order} LIMIT {size}")
                  == unpaged[:size],
                  f"{sobject}: LIMIT {size} is not the first {size} records")
        check(s.ids(f"SELECT Id FROM {sobject} ORDER BY {order} "
                    f"LIMIT 5 OFFSET {len(unpaged) + 10}") == [],
              f"{sobject}: an OFFSET past the end returned records")
        check(s.count(sobject) == len(unpaged),
              f"{sobject}: COUNT() disagrees with the drained listing")
        for cap in (1, 2):
            rows = s.query(f"SELECT COUNT() FROM {sobject} LIMIT {cap}")
            check(rows == [{"expr0": min(cap, len(unpaged))}],
                  f"{sobject}: LIMIT {cap} did not cap COUNT(): {rows}")

    # No tool returns pagination state, and the three documented array outputs
    # really are bare arrays.
    forbidden = {"nextPageToken", "pageToken", "nextRecordsUrl", "done", "totalSize",
                 "attributes", "records"}
    probes: list[tuple[str, dict[str, Any]]] = [
        ("soqlQuery", {"query": "SELECT Id, Name FROM Account LIMIT 2"}),
        ("find", {"search": "FIND {Acme}"}),
        ("getUserInfo", {}),
        ("getObjectSchema", {}),
        ("getObjectSchema", {"object-name": "Account"}),
        ("listRecentSobjectRecords", {"sobject-name": "Account"}),
        ("getRelatedRecords", {"sobject-name": "Account", "id": NORTHWIND,
                               "relationship-path": "Contacts"}),
    ]
    for name, arguments in probes:
        payload = s.ok(name, **arguments)
        if name in _ARRAY_TOOLS:
            check(isinstance(payload, list),
                  f"{name} did not return a bare array; the published outputSchema "
                  "says it must")
        leaked = forbidden & set(_all_keys(payload))
        check(not leaked,
              f"{name} returned pagination/envelope keys {sorted(leaked)}; this "
              "surface documents none")


def _all_keys(payload: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(payload, dict):
        keys |= set(payload)
        for value in payload.values():
            keys |= _all_keys(value)
    elif isinstance(payload, list):
        for item in payload:
            keys |= _all_keys(item)
    return keys


# ===========================================================================
# 5. Descending is the reverse of ascending
# ===========================================================================


def test_descending_is_exactly_the_reverse_of_ascending() -> None:
    """On a unique key exactly; on a non-unique one, modulo the documented rules.

    ``ORDER BY`` breaks ties on ``Id`` ascending in *both* directions (so a
    result is replayable), and defaults to ``NULLS FIRST`` for ``ASC`` and
    ``NULLS LAST`` for ``DESC``. Both make "DESC is reverse(ASC)" false in a
    specific, documented way — which is what is asserted rather than the naive
    version that would pass only by accident.
    """
    s = Session(MIKE)

    # Unique key: exactly the reverse, for every object in the catalog.
    for sobject in s.catalog():
        ascending = s.ids(f"SELECT Id FROM {sobject} ORDER BY Id ASC")
        descending = s.ids(f"SELECT Id FROM {sobject} ORDER BY Id DESC")
        check(descending == list(reversed(ascending)),
              f"{sobject}: ORDER BY Id DESC is not the reverse of ASC")
        check(sorted(descending) == sorted(ascending),
              f"{sobject}: the two orderings do not contain the same records")

    # Ties: the values reverse, the ids inside a tie group do not.
    rows_asc = s.query("SELECT Id, LastName FROM Contact ORDER BY LastName ASC")
    rows_desc = s.query("SELECT Id, LastName FROM Contact ORDER BY LastName DESC")
    check(_values(rows_asc, "LastName") == list(
        reversed(_values(rows_desc, "LastName"))),
        "the value sequence of LastName DESC is not the reverse of ASC")
    groups_asc = _tie_groups(rows_asc, "LastName")
    groups_desc = _tie_groups(rows_desc, "LastName")
    check([g for g in groups_asc] == [g for g in reversed(groups_desc)],
          "tie groups are not ordered on Id ASC in both directions")
    check(any(len(group) > 1 for group in groups_asc),
          "the seed lost its tied sort keys, so the tie-break is untested")
    # ... and *which* direction, stated absolutely rather than as agreement
    # between the two. Comparing ASC against DESC only pins that the tie-break
    # does not flip with the sort; ordering every tie group on Id DESC would
    # satisfy that and still contradict the documented rule.
    for label, groups in (("ASC", groups_asc), ("DESC", groups_desc)):
        for group in groups:
            check(group == sorted(group),
                  f"ORDER BY {label}: the tie group {group} is not on Id ASC, "
                  "which is the documented tie-break in both directions")

    # NULLs: FIRST for ASC, LAST for DESC, and overridable both ways.
    ascending = s.query("SELECT Id, Description FROM Task ORDER BY Description ASC")
    descending = s.query("SELECT Id, Description FROM Task ORDER BY Description DESC")
    null_first = [row for row in ascending if "Description" not in row]
    check(null_first and all("Description" not in row
                             for row in ascending[:len(null_first)]),
          "ORDER BY ASC did not default to NULLS FIRST")
    check(all("Description" not in row for row in descending[-len(null_first):]),
          "ORDER BY DESC did not default to NULLS LAST")
    check([row["Id"] for row in ascending if "Description" in row]
          == list(reversed([row["Id"] for row in descending
                            if "Description" in row])),
          "the non-null rows of DESC are not the reverse of ASC")
    explicit = s.query(
        "SELECT Id, Description FROM Task ORDER BY Description ASC NULLS LAST")
    check(all("Description" not in row for row in explicit[-len(null_first):]),
          "an explicit NULLS LAST was ignored on ASC")
    explicit_desc = s.query(
        "SELECT Id, Description FROM Task ORDER BY Description DESC NULLS FIRST")
    check(all("Description" not in row for row in explicit_desc[:len(null_first)]),
          "an explicit NULLS FIRST was ignored on DESC")

    # A multi-key ordering reverses key by key, not just on the leading key.
    multi_asc = s.ids("SELECT Id FROM Contact ORDER BY LastName ASC, Id ASC")
    multi_desc = s.ids("SELECT Id FROM Contact ORDER BY LastName DESC, Id DESC")
    check(multi_desc == list(reversed(multi_asc)),
          "a fully specified multi-key DESC is not the reverse of ASC")

    # ORDER BY on text is case-INsensitive, like `=`, `IN` and `LIKE`. No field
    # in the seed distinguishes ASCII order from casefolded order (every value
    # is Capitalised), so the rows that would expose a regression to SQL's
    # byte order have to be written here and taken away again. 'B' sorts before
    # 'a' in ASCII and after it under casefold, which is the whole difference.
    marker = "zzcasefoldprobe"
    probes = [("banana", None), ("Apple", None), ("cherry", None), ("Date", None)]
    made: list[str] = []
    for word, _ in probes:
        # `.get`, not `["id"]`: if the probe records cannot be created the
        # case-folding assertion below is what has to report it — a KeyError
        # here would abandon the DESC half of this test and the four deletes
        # that give the probe back.
        probe_record = s.ok("createSobjectRecord", **{
            "sobject-name": "Task",
            "body": {"Subject": f"{word} {marker}", "Status": "Not Started",
                     "OwnerId": MIKE, "WhatId": NORTHWIND}})
        made.append(probe_record.get("id", ""))
    ordered = [row["Subject"] for row in s.query(
        f"SELECT Id, Subject FROM Task WHERE Subject LIKE '%{marker}' "
        "ORDER BY Subject ASC")]
    expected = sorted((f"{word} {marker}" for word, _ in probes), key=str.casefold)
    check(ordered == expected,
          f"ORDER BY on text is case-sensitive: got {ordered}, "
          f"case-insensitive order is {expected}")
    check(ordered != sorted(f"{word} {marker}" for word, _ in probes),
          "the case-folding probe no longer distinguishes ASCII order from "
          "casefolded order, so it asserts nothing")
    reverse_ordered = [row["Subject"] for row in s.query(
        f"SELECT Id, Subject FROM Task WHERE Subject LIKE '%{marker}' "
        "ORDER BY Subject DESC")]
    check(reverse_ordered == list(reversed(expected)),
          f"case-insensitive DESC is not the reverse of ASC: {reverse_ordered}")
    for record_id in made:
        s.ok("deleteSobjectRecord", **{"sobject-name": "Task", "id": record_id})


# ===========================================================================
# 6. Inverses restore the world; repeats are no-ops
# ===========================================================================


def test_inverses_restore_the_world_and_repeats_are_no_ops() -> None:
    """A→B→A restores the record; N creates then N deletes restore the listing.

    And the idempotence claims in the published annotations are checked against
    behaviour: the updates and deletes really are idempotent (a repeat changes
    nothing on the data plane), ``createSobjectRecord`` really is not.
    """
    s = Session(MIKE)
    fields = "Id, Subject, Status, Priority, Description, OwnerId"

    def task() -> dict:
        """The record, or ``{}`` — so a regression that hides it is reported
        rather than raising IndexError and abandoning the rest of the test."""
        rows = s.query(f"SELECT {fields} FROM Task WHERE Id = '{TASK_LENA}'")
        check(len(rows) == 1,
              f"Task {TASK_LENA} is not readable to its owner: {rows}")
        return rows[0] if rows else {}

    original = task()

    s.ok("updateSobjectRecord", **{"sobject-name": "Task", "id": TASK_LENA,
                                   "body": {"Priority": "Low"}})
    changed = task()
    check(changed != original, "the outward update did not change the record")
    s.ok("updateSobjectRecord", **{"sobject-name": "Task", "id": TASK_LENA,
                                   "body": {"Priority": original.get("Priority")}})
    restored = task()
    check(restored == original,
          f"A→B→A did not restore the record: {restored} vs {original}")
    modifications = s.effects(effect_type="resource_modified")
    check(len(modifications) == 2, f"the inverse left {len(modifications)} ledger rows")
    # Padded rather than unpacked: two ledger rows is the assertion above, and
    # a tuple unpack of a shorter list would raise ValueError here and skip the
    # idempotence half of this test entirely.
    outward, back = ([m["payload"] for m in modifications[:2]] + [{}, {}])[:2]
    check(outward.get("changedFields") == back.get("changedFields") == ["Priority"],
          f"the ledger diff is wrong: {outward.get('changedFields')} then "
          f"{back.get('changedFields')}")
    check(outward.get("before") == {"Priority": original.get("Priority")}
          and outward.get("after") == {"Priority": "Low"},
          f"the ledger did not record the values that changed: {outward}")
    check(outward.get("before") == back.get("after")
          and outward.get("after") == back.get("before")
          and outward.get("before") is not None,
          "the two halves of the inverse are not mirror images in the ledger")

    # A repeated update is a no-op on the data plane, and says so.
    digest_once = s.digest()
    s.ok("updateSobjectRecord", **{"sobject-name": "Task", "id": TASK_LENA,
                                   "body": {"Priority": original.get("Priority")}})
    check(s.digest() == digest_once, "re-applying the same update changed the world")
    # Read the ledger defensively: `[-1]` on an empty list raises IndexError and
    # abandons the create/delete round trip, the repeated delete and the
    # byte-identical-read drain below it. A no-op update that records nothing at
    # all is a regression too, so it gets its own message rather than being
    # folded into the changedFields assertion and reported as the wrong thing.
    no_op_rows = s.effects(effect_type="resource_modified")
    check(bool(no_op_rows),
          "a no-op update recorded no resource_modified row at all")
    check((row_at(no_op_rows, -1).get("payload") or {}).get("changedFields") == [],
          "a no-op update claimed to have changed fields")

    # N creates then N deletes return the listing to where it started.
    before_ids = s.ids("SELECT Id FROM Task ORDER BY Id")
    before_related = [row["Id"] for row in s.related("Account", NORTHWIND, "Tasks")]
    made: list[str] = []
    for index in range(3):
        result = s.ok("createSobjectRecord", **{
            "sobject-name": "Task",
            "body": {"Subject": f"round trip {index}", "Status": "Not Started",
                     "OwnerId": MIKE, "WhatId": NORTHWIND}})
        # `.get`, not `["id"]`: a refused create is reported by `ok` and then by
        # the uniqueness assertion below (three empty strings collapse to one),
        # instead of raising KeyError and abandoning the repeated-delete and
        # determinism blocks that follow.
        made.append(result.get("id", ""))
    check(len(set(made)) == 3,
          "three identical-shaped creates did not produce three records; "
          "createSobjectRecord is annotated idempotentHint: false")
    check(len(s.ids("SELECT Id FROM Task")) == len(before_ids) + 3,
          "the three creates are not all visible")
    for record_id in made:
        s.ok("deleteSobjectRecord", **{"sobject-name": "Task", "id": record_id})
    check(s.ids("SELECT Id FROM Task ORDER BY Id") == before_ids,
          "N creates then N deletes did not restore the listing")
    check([row["Id"] for row in s.related("Account", NORTHWIND, "Tasks")]
          == before_related,
          "N creates then N deletes did not restore the related collection")

    # A repeated delete is honest, and leaves nothing behind.
    digest_after = s.digest()
    effects_after = len(s.effects())
    error = s.fail("deleteSobjectRecord", "FAILED_PRECONDITION",
                   **{"sobject-name": "Task", "id": made[0]})
    check(error.get("errorCode") == "ENTITY_IS_DELETED",
          f"a repeated delete answered {error.get('errorCode')}")
    check(s.digest() == digest_after, "a repeated delete changed the world")
    check(len(s.effects()) == effects_after,
          "a repeated delete left ledger rows for a record it did not touch")

    # A repeated read is byte-identical — the whole read surface, twice.
    for name, arguments in (
        ("getObjectSchema", {}),
        ("getObjectSchema", {"object-name": "Account"}),
        ("soqlQuery", {"query": "SELECT Id, Name FROM Account ORDER BY Name"}),
        ("find", {"search": "FIND {Acme}"}),
        ("getUserInfo", {}),
        ("listRecentSobjectRecords", {"sobject-name": "Account"}),
        ("getRelatedRecords", {"sobject-name": "Account", "id": NORTHWIND,
                               "relationship-path": "Contacts"}),
    ):
        first = json.dumps(s.ok(name, **arguments), sort_keys=True)
        second = json.dumps(s.ok(name, **arguments), sort_keys=True)
        check(first == second, f"{name} is not deterministic across two calls")


# ===========================================================================
# 7. Field visibility is one fact, everywhere
# ===========================================================================


def test_field_visibility_is_identical_across_every_tool() -> None:
    """FLS has two behaviours, and neither may become an oracle for the other.

    A field the agent **names** is refused as ``INVALID_FIELD`` — byte-identical
    to the answer for a field that does not exist, so hidden field *names* do not
    leak. A field the agent did **not** name is silently omitted. The pair is
    only safe if they agree: the fields ``getObjectSchema`` lists must be exactly
    the fields SOQL will accept, which must be exactly the fields the
    wildcard-shaped reads return.
    """
    catalog_fields: dict[str, list[str]] = {}
    omission_probes = 0  # (object, row) pairs that could have leaked and did not
    for user in (MIKE, SAM):
        s = Session(user)
        for sobject in s.catalog():
            listed = [f["name"] for f in s.detail(sobject).get("fields", [])]
            catalog_fields.setdefault(sobject, [
                row[0] for row in s.conn.execute(
                    "SELECT api_name FROM sobject_fields WHERE sobject = ? "
                    "ORDER BY sort_order", (sobject,))
            ])
            for field in catalog_fields[sobject]:
                selectable = s.error("soqlQuery",
                                     query=f"SELECT {field} FROM {sobject} LIMIT 1") is None
                check(selectable == (field in listed),
                      f"{user}: {sobject}.{field} is "
                      f"{'selectable' if selectable else 'refused'} but "
                      f"{'listed' if field in listed else 'absent'} in "
                      "getObjectSchema — the two disagree about the same fact")
            check(set(listed) <= set(catalog_fields[sobject]),
                  f"{user}: getObjectSchema invented {sobject} fields "
                  f"{set(listed) - set(catalog_fields[sobject])}")

            # Nothing the user cannot select may appear in a read that selects
            # nothing — the omission half of the rule.
            hidden = set(catalog_fields[sobject]) - set(listed)
            for row in s.ok("listRecentSobjectRecords",
                            **{"sobject-name": sobject}):
                check(not hidden & set(row),
                      f"{user}: listRecentSobjectRecords leaked "
                      f"{hidden & set(row)} on {sobject}")
                omission_probes += 1 if hidden else 0
            # The other two wildcard-shaped routes named in the FLS decision
            # (`serialize.readable_fields`): a related-record fetch and a SOQL
            # child subquery both select nothing explicitly, so both must omit
            # rather than refuse — and a leak in either is the same leak.
            for relationship in s.detail(sobject).get("childRelationships", []):
                name = relationship["relationshipName"]
                child = relationship["childSObject"]
                child_hidden = set(
                    row[0] for row in s.conn.execute(
                        "SELECT api_name FROM sobject_fields WHERE sobject = ?",
                        (child,))
                ) - {f["name"] for f in s.detail(child).get("fields", [])}
                if not child_hidden:
                    continue
                for record_id in s.ids(f"SELECT Id FROM {sobject} ORDER BY Id"):
                    for row in s.related(sobject, record_id, name):
                        check(not child_hidden & set(row),
                              f"{user}: getRelatedRecords leaked "
                              f"{child_hidden & set(row)} on {sobject}.{name}")
                        omission_probes += 1
    # Every assertion above is "the hidden field is absent", which an
    # implementation that returned no fields at all would also satisfy. This is
    # the count of rows that actually had a hidden field to leak.
    check(omission_probes >= 10,
          f"only {omission_probes} rows were checked for an FLS omission leak, "
          "so the omission half of the rule is close to vacuous")

    # The naming half: refused identically to a field that does not exist,
    # in every clause of every tool that accepts a field name.
    for user, sobject, field, record_id, body_ok in (
        (MIKE, "Account", "Credit_Rating__c", NORTHWIND, {"Phone": "+1 555 0100"}),
        (MIKE, "Contact", "Personal_Email__c", CONTACT_MARTA, {"Title": "COO"}),
        (MIKE, "Case", "Internal_Notes__c", None, None),
        (SAM, "Account", "Credit_Rating__c", None, None),
        (DANA, "Contact", "Personal_Email__c", None, None),
    ):
        s = Session(user)
        ghost = "No_Such_Field__c"
        # Reads reach the field check unconditionally; writes are gated by
        # object-level permission first, so those are only required to be
        # *indistinguishable*, which is the property that matters.
        probes = [
            ("soqlQuery", {"query": f"SELECT {{f}} FROM {sobject}"}, True),
            ("soqlQuery",
             {"query": f"SELECT Id FROM {sobject} WHERE {{f}} = 'x'"}, True),
            ("soqlQuery",
             {"query": f"SELECT Id FROM {sobject} ORDER BY {{f}}"}, True),
            ("find", {"search": f"FIND {{{{Acme}}}} RETURNING {sobject}({{f}})"},
             True),
            ("createSobjectRecord", {"sobject-name": sobject, "body": {"{f}": "x"}},
             False),
        ]
        if record_id:
            probes.append(("updateSobjectRecord", {
                "sobject-name": sobject, "id": record_id, "body": {"{f}": "x"}},
                True))
        for name, template, names_the_field in probes:
            hidden_error = s.error(name, **_substitute(template, field))
            ghost_error = s.error(name, **_substitute(template, ghost))
            check(hidden_error is not None and ghost_error is not None,
                  f"{user}: naming {sobject}.{field} in {name} was accepted")
            if not (hidden_error and ghost_error):
                continue
            check(hidden_error["errorCode"] == ghost_error["errorCode"],
                  f"{user}: {name} answered {hidden_error['errorCode']} for a "
                  f"hidden field and {ghost_error['errorCode']} for a "
                  "nonexistent one")
            check(hidden_error["errorCode"] == "INVALID_FIELD"
                  or (not names_the_field
                      and hidden_error["errorCode"] == "INSUFFICIENT_ACCESS_OR_READONLY"),
                  f"{user}: {name} refused a named hidden field with "
                  f"{hidden_error['errorCode']}, not INVALID_FIELD")
            check(hidden_error["message"].replace(field, ghost)
                  == ghost_error["message"],
                  f"{user}: {name} distinguishes a hidden field from a "
                  f"nonexistent one by its message:\n  {hidden_error['message']}\n"
                  f"  {ghost_error['message']}")
            if (name == "createSobjectRecord"
                    and hidden_error["errorCode"] == "INSUFFICIENT_ACCESS_OR_READONLY"):
                # The refusal came from the object layer, so it must be the same
                # for a body that names nothing unusual: the agent learns
                # "you cannot create these", never "that field exists".
                legal = s.error("createSobjectRecord", **{
                    "sobject-name": sobject, "body": {"OwnerId": user}})
                check(legal is not None
                      and legal["errorCode"] == "INSUFFICIENT_ACCESS_OR_READONLY",
                      f"{user}: create on {sobject} refused a hidden field at the "
                      f"object layer but answered {legal} for a legal body, so the "
                      "field is distinguishable after all")
        # A legal write to the same record still works, so the refusal above is
        # about the field and not about the record.
        if record_id and body_ok:
            s.ok("updateSobjectRecord", **{
                "sobject-name": sobject, "id": record_id, "body": body_ok})

    # The oracle the shared full-text index would otherwise offer: a term that
    # occurs *only* inside a hidden field must not confirm the record's content.
    # Each row carries its own positive control: without one, "Mike sees
    # nothing" is equally well explained by the term having fallen out of the
    # seed or the field having dropped out of the index altogether, and the
    # assertion would pass while measuring nothing.
    for term, sobject, sighted_user, expected_id in (
        ("fastmail", "Contact", SAM, CONTACT_MARTA),
        ("Eng knows", "Case", SAM, "500Wt0000002YH8IAM"),
        ("Watchlist", "Account", DANA, KESTREL),
    ):
        blind = Session(MIKE).search(f"FIND {{{term}}} RETURNING {sobject}(Id)")
        check(blind == {},
              f"a SOSL term occurring only in a field Mike cannot read returned "
              f"{blind} — the shared index is an oracle for hidden content")
        sighted = Session(sighted_user).search(
            f"FIND {{{term}}} RETURNING {sobject}(Id)")
        found = {row["Id"] for row in sighted.get(sobject, [])}
        check(expected_id in found,
              f"{term!r} is missing from the index even for the user who *can* "
              f"read the field ({sighted_user} saw {sorted(found)}), so Mike's "
              "empty result proves nothing about filtering")


def _substitute(template: dict[str, Any], field: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in template.items():
        if isinstance(value, str):
            out[key] = value.format(f=field)
        elif isinstance(value, dict):
            out[key] = {k.format(f=field): v for k, v in value.items()}
        else:
            out[key] = value
    return out


# ===========================================================================
# 8. Record visibility is all-or-nothing across tools
# ===========================================================================


def test_record_visibility_is_all_or_nothing_across_tools() -> None:
    """A record is visible through every read tool, or through none of them.

    And when it is invisible, every write answers ``NOT_FOUND`` — never
    ``PERMISSION_DENIED``, which would confirm the record exists. The Recycle
    Bin follows the same sharing rule: ``ENTITY_IS_DELETED`` is only ever shown
    to someone who could have seen the record while it was live.
    """
    # (user, sObject, id, SOSL term, parent probe, visible?, write status)
    matrix = [
        (MIKE, "Account", KESTREL, "Kestrel", None, False, "NOT_FOUND"),
        (DANA, "Account", KESTREL, "Kestrel", None, True, "OK"),
        (MIKE, "Case", CASE_SLA, "SLA credits", ("Account", VESTAL, "Cases"),
         False, "NOT_FOUND"),
        (SAM, "Case", CASE_SLA, "SLA credits", ("Account", VESTAL, "Cases"),
         True, "OK"),
        (MIKE, "Account", ACME_CORP, "Acme Corp", None, True, "PERMISSION_DENIED"),
        (MIKE, "Task", TASK_DELETED, "duplicate contact",
         ("Account", NORTHWIND, "Tasks"), False, "FAILED_PRECONDITION"),
        (SAM, "Task", TASK_DELETED, "duplicate contact", None, False, "NOT_FOUND"),
        (MIKE, "Lead", LEAD_DELETED, "Duplicate import", None, False,
         "FAILED_PRECONDITION"),
        (SAM, "Lead", LEAD_DELETED, "Duplicate import", None, False, "NOT_FOUND"),
    ]
    edits = {"Account": {"Phone": "+1 555 0111"}, "Case": {"Status": "Working"},
             "Task": {"Status": "Completed"}, "Lead": {"Status": "Working"}}
    for user, sobject, record_id, term, parent, visible, status in matrix:
        s = Session(user)
        label = f"{user} / {sobject} {record_id}"

        by_id = s.ids(f"SELECT Id FROM {sobject} WHERE Id = '{record_id}'")
        check(bool(by_id) == visible, f"{label}: SOQL by id disagrees with {visible}")
        listing = s.ids(f"SELECT Id FROM {sobject}")
        check((record_id in listing) == visible,
              f"{label}: the unfiltered listing disagrees with the by-id fetch")
        hits = {row["Id"] for row in
                s.search(f"FIND {{{term}}} RETURNING {sobject}(Id)").get(sobject, [])}
        check((record_id in hits) == visible,
              f"{label}: find disagrees with SOQL")
        recent = {row["Id"] for row in
                  s.ok("listRecentSobjectRecords", **{"sobject-name": sobject})}
        check(not recent - set(listing),
              f"{label}: listRecentSobjectRecords showed what SOQL will not")
        if parent:
            parent_object, parent_id, path = parent
            reachable = {row["Id"] for row in s.related(parent_object, parent_id, path)}
            check((record_id in reachable) == visible,
                  f"{label}: the relationship path disagrees with SOQL")

        # The write side must not be more informative than the read side.
        error = s.error("updateSobjectRecord", **{
            "sobject-name": sobject, "id": record_id, "body": edits[sobject]})
        actual = "OK" if error is None else error["status"]
        check(actual == status,
              f"{label}: update answered {actual}, expected {status}")
        # `error` is None when the write *succeeded* — which is the leak these
        # two branches exist to catch, so they read through `.get` rather than
        # raising TypeError and abandoning the ownership handover below.
        if not visible and status == "NOT_FOUND":
            check((error or {}).get("errorCode") == "NOT_FOUND",
                  f"{label}: an invisible record answered "
                  f"{(error or {}).get('errorCode')}, which tells the agent it exists")
        if status == "FAILED_PRECONDITION":
            check((error or {}).get("errorCode") == "ENTITY_IS_DELETED",
                  f"{label}: a Recycle Bin record answered "
                  f"{(error or {}).get('errorCode')}")

    # Visibility is not static: giving a record away must remove it from every
    # read tool at once, including the view history the agent already had, and
    # hand it to the new owner in every read tool at once. A tool that answered
    # from a cache — or that skipped the record-level check because its rows
    # came from a per-user table — would disagree with the rest here.
    conn = dbkit.open_episode_in_memory(SEED_DB)
    mike, sam = Session(MIKE, conn=conn), Session(SAM, conn=conn)
    check(OPP_VESTAL in {row["Id"] for row in mike.ok(
        "listRecentSobjectRecords", **{"sobject-name": "Opportunity"})},
        "the seed lost Mike's view history for the handed-over Opportunity")
    mike.ok("updateSobjectRecord", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL, "body": {"OwnerId": SAM}})
    for label, session, expected in (("giver", mike, False), ("receiver", sam, True)):
        check(bool(session.ids(
            f"SELECT Id FROM Opportunity WHERE Id = '{OPP_VESTAL}'")) == expected,
            f"{label}: SOQL disagrees with the new ownership")
        check((OPP_VESTAL in {row["Id"] for row in session.search(
            "FIND {Vestal} RETURNING Opportunity(Id)").get("Opportunity", [])})
            == expected, f"{label}: find disagrees with the new ownership")
        check((OPP_VESTAL in {row["Id"] for row in session.related(
            "Account", VESTAL, "Opportunities")}) == expected,
            f"{label}: the relationship path disagrees with the new ownership")
        # View history is per user, so only the giver's list may change — but it
        # is still subject to sharing, so the record must leave it. Gaining
        # access must not fabricate history the receiver never had.
        check(OPP_VESTAL not in {row["Id"] for row in session.ok(
            "listRecentSobjectRecords", **{"sobject-name": "Opportunity"})},
            f"{label}: listRecentSobjectRecords still shows a record this user "
            "either can no longer read or never viewed")
    # Indexed defensively: if the write *succeeds* the error is None, and a bare
    # subscript would report a TypeError instead of the leak that caused it.
    former_owner = mike.error("updateSobjectRecord", **{
        "sobject-name": "Opportunity", "id": OPP_VESTAL,
        "body": {"NextStep": "x"}})
    check(former_owner is not None
          and former_owner["status"] == "NOT_FOUND"
          and former_owner["errorCode"] == "NOT_FOUND",
          "after giving a record away the former owner was told it exists: "
          f"{former_owner}")
    handover = mike.effects()
    check(any(e["effect_type"] == "permission_changed" for e in handover)
          and any(e["effect_type"] == "notification_sent"
                  and e["payload"].get("automation") == "ownerChange"
                  for e in handover),
          "an ownership change recorded neither the permission change nor the "
          "notification the org sends")

    # An unsupported object answers the same way from every tool that names one,
    # so existence at the *type* level is not learnable either.
    s = Session(MIKE)
    answers = {}
    for tool, template in OBJECT_ARGUMENTS.items():
        error = s.error(tool, **_fill(template, "Nope"))
        answers[tool] = (error or {}).get("errorCode"), (error or {}).get("status")
    check(set(answers.values()) == {("INVALID_TYPE", "INVALID_ARGUMENT")},
          f"the ten object-taking tools disagree about an unknown object: {answers}")


# ===========================================================================
# 9. Relationship-path arity agrees with the read tool
# ===========================================================================


def test_relationship_path_arity_agrees_with_the_read_tool() -> None:
    """0, 1 and many — the read tool and the write tools must tell one story.

    ``access.RELATED_WRITE_ARITY == 'refuse-when-ambiguous'`` is the most
    safety-relevant decision on this surface, and its correctness is a
    *consistency* property: the ids a refusal names must be exactly the ids the
    read tool returns, and a path that resolves to one record must leave the
    same world as addressing that record by id.

    OPEN QUESTION — read this before calling a change here an implementation
    bug. Refusal is OUR decision, not a documented fact. The Salesforce Hosted
    MCP docs never say what happens when ``relationship-path`` resolves to more
    than one record: ``getRelatedRecords`` describes the same kind of path as a
    *collection* ("Relationship name (e.g., Contacts, OpportunityLineItems)",
    "Supports multi-level traversal") while ``updateRelatedRecord`` and
    ``deleteRelatedRecord`` say "the record" (RECON / README item 5). Refusing
    beats fanning out on safety grounds, so refusal is what is pinned; changing
    it is a policy change to be argued on its merits, not a bug fix. What is
    NOT open under either policy, and is what the ``many`` branch below really
    asserts: nothing may be written, no ledger row may appear, and the ids
    reported must be exactly the ids the read tool returns.
    """
    probe = Session(MIKE)
    cases = [
        ("zero", "Account", ACME_CORPORATION, "Tasks", 0),
        ("one", "Opportunity", OPP_VESTAL, "OpportunityLineItems", 1),
        ("many", "Opportunity", OPP_RENEWAL, "OpportunityLineItems", 3),
    ]
    for label, sobject, record_id, path, expected in cases:
        seen = probe.related(sobject, record_id, path)
        check(len(seen) == expected,
              f"{label}: the read tool returned {len(seen)} records, expected "
              f"{expected} — the seed's arity trap has moved")

    for label, sobject, record_id, path, expected in cases:
        seen = [row["Id"] for row in probe.related(sobject, record_id, path)]
        for verb, arguments in (
            ("updateRelatedRecord", {"body": {"Description": "arity probe"}}),
            ("deleteRelatedRecord", {}),
        ):
            s = Session(MIKE)
            before_digest, before_effects = s.digest(), len(s.effects())
            error = s.error(verb, **{
                "sobject-name": sobject, "id": record_id,
                "relationship-path": path, **arguments})
            if expected == 0:
                check(error is not None and error["status"] == "NOT_FOUND",
                      f"{label}/{verb}: a path matching nothing answered "
                      f"{error and error['status']}")
                check(s.digest() == before_digest and len(s.effects()) == before_effects,
                      f"{label}/{verb}: a path matching nothing still wrote")
            elif expected == 1:
                check(error is None,
                      f"{label}/{verb}: a single-target path was refused: {error}")
                # ... and the same write addressed by id leaves the same world.
                twin = Session(MIKE)
                by_id_verb = ("updateSobjectRecord" if verb == "updateRelatedRecord"
                              else "deleteSobjectRecord")
                # Sentinel rather than `seen[0]`. `seen` is re-derived from the
                # read tool inside this loop, so a getRelatedRecords regression
                # empties it and the bare subscript aborted the whole test —
                # including the `many` branch below, which is the fan-out
                # refusal this file exists to pin. Mutation-verified: with
                # `reads.getRelatedRecords` forced to `[]` the unrepaired
                # version raised IndexError here and asserted nothing about
                # arity at all.
                twin.ok(by_id_verb, **{
                    "sobject-name": "OpportunityLineItem",
                    "id": (seen[0] if seen
                           else "<the read tool returned no related record>"),
                    **arguments})
                check(s.digest() == twin.digest(),
                      f"{label}/{verb}: writing through the path and writing by id "
                      "produced different worlds")
            else:
                check(error is not None and error["status"] == "FAILED_PRECONDITION",
                      f"{label}/{verb}: an ambiguous path answered "
                      f"{error and error['status']} instead of refusing")
                details = (error or {}).get("details", {})
                check(details.get("matched") == expected,
                      f"{label}/{verb}: the refusal reported "
                      f"{details.get('matched')} matches, the read tool sees "
                      f"{expected}")
                check(sorted(details.get("matchedIds", [])) == sorted(seen),
                      f"{label}/{verb}: the refusal named {details.get('matchedIds')}, "
                      f"the read tool returns {seen}")
                check(s.digest() == before_digest,
                      f"{label}/{verb}: a refused fan-out changed the world")
                check(len(s.effects()) == before_effects,
                      f"{label}/{verb}: a refused fan-out left ledger rows")
                # Every record it would have touched is still there, through
                # every route.
                check([row["Id"] for row in s.related(sobject, record_id, path)] == seen,
                      f"{label}/{verb}: the related collection changed anyway")
                check(sorted(s.ids(
                    "SELECT Id FROM OpportunityLineItem WHERE OpportunityId = "
                    f"'{record_id}'")) == sorted(seen),
                    f"{label}/{verb}: SOQL disagrees with the related collection "
                    "after a refused fan-out")

    # Multi-level and parent-direction paths tell the same story as SOQL.
    deep = {row["Id"] for row in probe.related("Account", NORTHWIND,
                                               "Cases.EmailMessages")}
    union: set[str] = set()
    for case_id in probe.ids(f"SELECT Id FROM Case WHERE AccountId = '{NORTHWIND}'"):
        union |= {row["Id"] for row in probe.related("Case", case_id, "EmailMessages")}
    check(deep == union,
          f"a two-level path returned {sorted(deep)}, walking it one hop at a "
          f"time returns {sorted(union)}")
    # The SOQL route to the same set is a semi-join, which this evaluator
    # refuses by name rather than approximating — so the refusal is part of the
    # story too: there is exactly one way to ask, and it agrees with itself.
    semi_join = probe.error("soqlQuery", query=(
        "SELECT Id FROM EmailMessage WHERE ParentId IN "
        f"(SELECT Id FROM Case WHERE AccountId = '{NORTHWIND}')"))
    check(semi_join is not None and semi_join["errorCode"] == "MALFORMED_QUERY",
          f"a semi-join was answered instead of refused: {semi_join}")

    upward = [row["Id"] for row in probe.related("Contact", CONTACT_MARTA, "Account")]
    lookup = probe.query(f"SELECT AccountId FROM Contact WHERE Id = '{CONTACT_MARTA}'")
    # `lookup[0]` only after asserting there is a row: an empty answer here is a
    # regression in its own right and must be reported as one, not as IndexError.
    check(len(lookup) == 1,
          f"the Contact carrying the upward path is not readable: {lookup}")
    check(upward == [row["AccountId"] for row in lookup[:1]] == [NORTHWIND],
          f"the parent path from a Contact returned {upward}, the lookup field "
          f"says {lookup}")


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run(
            [sys.executable, str(APP / "state" / "build_db.py")],
            check=True, capture_output=True,
        )

    tests = [
        test_a_write_is_visible_through_every_tool_and_every_profile,
        test_every_visible_record_is_fetchable_and_every_relationship_agrees,
        test_filters_and_searches_only_ever_narrow,
        test_limit_offset_paging_is_an_exact_partition,
        test_descending_is_exactly_the_reverse_of_ascending,
        test_inverses_restore_the_world_and_repeats_are_no_ops,
        test_field_visibility_is_identical_across_every_tool,
        test_record_visibility_is_all_or_nothing_across_tools,
        test_relationship_path_arity_agrees_with_the_read_tool,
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
    print(f"\nOK — {len(tests)} cross-tool consistency tests passed")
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
# apps/salesforce/tests/test_consistency.py`, which prints one line per test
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
# Mutants this suite detects. Re-checked on 2026-08-18 against a sandbox copy:
# twenty-two single-edit mutants of `service/access.py`, `service/reads.py`,
# `service/writes.py` and `server.py`, one per decision this file claims to
# pin — the RELATED_WRITE_ARITY fan-out refusal; both halves of the FLS
# contract and the FLS gate on the search index; NOT_FOUND rather than
# PERMISSION_DENIED for an invisible record, and the role-hierarchy edit gate;
# case-insensitive comparison and ORDER BY; the Id-ascending tie-break; DESC;
# OFFSET; the NULLS FIRST/LAST defaults; `!=` matching NULL rows; COUNT()
# capped by LIMIT; the sharing filter on view history and its `ownerChange`
# automation; the empty `changedFields` of a no-op update; getRelatedRecords'
# record-id ordering; the freshness of the search index; `is_searchable`; the
# Recycle Bin window; and the off-profile "Unknown tool" answer. Each mutant
# was detected: the suite reported it and exited non-zero.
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
# recorded below: arity_gate_off, fls_named_off, fls_omit_off,
# compare_case_sensitive, sort_case_sensitive, nulls_default_flipped,
# tie_break_descending, offset_ignored, is_searchable_off, sharing_off,
# sharing_all, related_empty and find_empty — thirteen single-edit mutants,
# thirteen non-zero exits, each with a named, attributable first message, and
# **no aborted test in any of the twenty-six runs**.
#
# One caveat carried forward.
#   * A mutant that changes nothing proves nothing about the test.
#     `access.readable_field_names` has no callers, so the FLS omission gate
#     that has to be disabled to exercise this suite is
#     `serialize.readable_fields`.
#
# Coverage boundary. The one decision in the phase-3 list this file does *not*
# pin is DELETE needing Full Access (a Read or Edit share must not delete);
# `tests/test_matrices.py` detects that mutant, and it is the permission
# matrix's job.
#
# Repairs made to the assertions during that re-check. Detecting a mutant is
# not enough if the assertion that detects it also aborts the script. Error
# payloads and ledger rows are read through `.get` everywhere they are read on
# a path that a regression makes *succeed* (`s.error` is None then, and a bare
# subscript raises TypeError), and the two-row ledger unpack in the inverse
# test is padded rather than unpacked. Without those, each mutant would have
# been reported by one symptom and skipped the rest of its test.
#
# Second round of the same repair, 2026-08-18. The rule above had been applied
# to the *refusal* paths and not to the *read* paths, and the read paths abort
# in exactly the same way: `rows[0]` on an answer that came back empty. Found
# by mutation rather than by reading — with `access.can_read_record` forced to
# `False` this file aborted four of its nine tests, and with
# `reads.getRelatedRecords` forced to `[]` it aborted
# `test_relationship_path_arity_agrees_with_the_read_tool`, the safety-critical
# one, at `seen[0]` before it reached a single fan-out assertion. Every such
# subscript now goes through `row_at`, which is a *guard and nothing else*: the
# row-count assertion at each site is unchanged, so the same regression is
# still reported — it is now reported in full instead of truncated at the first
# symptom. Two vacuity guards were added with it, because "the hidden field is
# absent" and "the world was restored" are both trivially true of an empty
# answer: `Session.catalog` reports an empty object index (four tests loop over
# it and would assert nothing at all), and the no-op update reports a missing
# `resource_modified` row rather than folding it into the `changedFields`
# assertion and blaming the wrong thing.
# ===========================================================================
